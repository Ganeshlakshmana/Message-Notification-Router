"""Five-configuration ablation against the 30 sample rows: T0+T1 only -> +evidence
retrieval -> +T3 reasoner -> +media enrichment -> final shipped. Every row is
actually executed against the current, fully-hardened codebase (not a historical
checkout) -- only which capabilities are wired in changes per row; T0/T1/T3's own
logic is identical across all five.

Row 2 ("+ evidence retrieval") is mechanically identical to row 1: retrieve_evidence()
is only ever called when T3 is enabled (arbitration.py), so there is no code path
where evidence retrieval runs without a consumer. It's still executed for real
(not skipped) -- the identical numbers ARE the finding, not an assumption.

Instruments API call counts via the same monkeypatch pattern as
scripts/full_run_report.py (patches the class methods, not the shared
llm_client.call_model free function -- see that module's docstring for why).

Runnable standalone:
    python scripts/ablation.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
import threading
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from router.arbitration import Arbitrator
from router.features import load_scam_patterns
from router.media import MediaEnricher
from router.reasoner import Reasoner

from eval.harness import evaluate
from run import _build_client

_HERE = Path(__file__).resolve().parent.parent
_DATA_DIR = _HERE.parent / "dataset"

# ---- instrumentation ----

_thread_local = threading.local()
_call_counts: dict[str, int] = {}
_call_counts_lock = threading.Lock()

_original_reason = Reasoner.reason
_original_call_model_method = Reasoner._call_model
_original_analyze_image = MediaEnricher._analyze_image


def _counting_reason(self, context, features, evidence):
    _thread_local.calls = 0
    verdict = _original_reason(self, context, features, evidence)
    with _call_counts_lock:
        _call_counts[context.message.message_id] = _call_counts.get(context.message.message_id, 0) + _thread_local.calls
    return verdict


def _counting_call_model_method(self, messages):
    _thread_local.calls = getattr(_thread_local, "calls", 0) + 1
    return _original_call_model_method(self, messages)


def _counting_analyze_image(self, data):
    with _call_counts_lock:
        _call_counts["__image__"] = _call_counts.get("__image__", 0) + 1
    return _original_analyze_image(self, data)


def _clear_sample_caches() -> None:
    """Removes cache entries specific to sample_messages.csv's rows/images so
    each ablation row's api_calls_per_message reflects that row's own standalone
    cold-cache cost -- not a discount from a previous row's warm cache. Without
    this, cumulative rows sharing one cache_dir make later (more capable) rows
    look artificially cheaper than earlier ones, which is backwards.
    """
    reasoner_cache = _HERE / ".cache" / "reasoner"
    if reasoner_cache.exists():
        for f in reasoner_cache.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if data.get("message_id", "").startswith("sample_msg_"):
                f.unlink()

    with (_DATA_DIR / "sample_messages.csv").open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    image_ids = {r["media_id"] for r in rows if r["media_type"] == "image"}

    with (_DATA_DIR / "images.csv").open("r", encoding="utf-8-sig", newline="") as f:
        image_paths = {r["image_id"]: r["file_path"] for r in csv.DictReader(f)}

    media_cache = _HERE / ".cache" / "media"
    for image_id in image_ids:
        path = _DATA_DIR / image_paths[image_id]
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        cache_file = media_cache / f"image_{digest}.json"
        if cache_file.exists():
            cache_file.unlink()


def main() -> int:
    Reasoner.reason = _counting_reason
    Reasoner._call_model = _counting_call_model_method
    MediaEnricher._analyze_image = _counting_analyze_image

    try:
        client = _build_client()
        patterns = load_scam_patterns(_HERE / "config" / "scam_patterns.yaml")

        configs = [
            ("T0+T1 only (no API)", False, False),
            ("+ evidence retrieval", False, False),
            ("+ T3 reasoner", True, False),
            ("+ media enrichment", True, True),
            ("final shipped", True, True),
        ]

        results = []
        previous_config = None
        for label, enable_t3, enable_media in configs:
            _call_counts.clear()
            # Only clear the cache on a genuine capability change, not between two
            # rows with an identical config ("+ media enrichment" -> "final
            # shipped" are the same pipeline) -- clearing there would just measure
            # T3 run-to-run noise at temperature=0, not any capability's cost, and
            # a cache hit on an unchanged config is itself the honest signal:
            # re-running the same shipped configuration is free and reproducible.
            if enable_t3 and (enable_t3, enable_media) != previous_config:
                _clear_sample_caches()
            previous_config = (enable_t3, enable_media)
            reasoner = Reasoner(client=client, cache_dir=_HERE / ".cache" / "reasoner") if enable_t3 else None
            router = Arbitrator(reasoner=reasoner, scam_patterns=patterns, enable_t3=enable_t3)
            media_enricher = MediaEnricher(client=client, cache_dir=_HERE / ".cache" / "media") if enable_media else None

            report = evaluate(_DATA_DIR, router=router, label=label, media_enricher=media_enricher)

            total_calls = sum(v for k, v in _call_counts.items() if k != "__image__") + _call_counts.get("__image__", 0)
            api_calls_per_message = total_calls / report.total if report.total else 0.0
            n2m = report.action_confusion["notify"]["mute"]
            evid = report.evidence_gold_agreement.exact_match_rate if report.evidence_gold_agreement else 0.0

            results.append(
                {
                    "label": label,
                    "action_accuracy": report.action_accuracy,
                    "type_accuracy": report.message_type_accuracy,
                    "regret": report.mean_regret,
                    "evidence_exact_match": evid,
                    "notify_to_mute": n2m,
                    "api_calls_per_message": api_calls_per_message,
                }
            )
    finally:
        Reasoner.reason = _original_reason
        Reasoner._call_model = _original_call_model_method
        MediaEnricher._analyze_image = _original_analyze_image

    header = f"{'config':<24}{'action_acc':>12}{'type_acc':>10}{'regret':>9}{'evid_exact':>12}{'n2m':>6}{'api/msg':>10}"
    print(header)
    for r in results:
        print(
            f"{r['label']:<24}{r['action_accuracy']:>11.1%} {r['type_accuracy']:>9.1%} "
            f"{r['regret']:>8.3f} {r['evidence_exact_match']:>11.1%} {r['notify_to_mute']:>6} "
            f"{r['api_calls_per_message']:>9.2f}"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
