"""Runs the real `route` pipeline -- same Arbitrator/MediaEnricher construction as
`run.py route`, same output.csv -- against the full dataset/messages.csv, then runs
the validator, then reports on what happened along the way: fallback rate, schema-
repair rate, media-enrichment degradation, evidence citation rate, tier
distribution, per-message errors, wall time, and total API call count.

Purely observational: it monkeypatches call counters onto Reasoner.reason,
Reasoner._call_model, and MediaEnricher._analyze_image (the class methods, not
the shared llm_client.call_model free function -- both reasoner.py and media.py
did `from router.llm_client import call_model`, which binds a local name in each
module's namespace at import time, so patching the attribute on router.llm_client
itself would NOT intercept calls made through those already-bound local names;
the class methods are the correct patch point since attribute lookup on `self` is
resolved at call time). router/ source is untouched for the duration of this
process only, and the routing behavior is byte-identical to `run.py route` (same
helpers, same config, same code paths). This is diagnostic tooling, not a fix.

Runnable standalone:
    python scripts/full_run_report.py [--data-dir PATH] [--out PATH]
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from router.adapters.sink.csv_sink import CsvSink
from router.adapters.source.whatsapp_csv import WhatsAppCsvSource
from router.adapters.store.csv_store import CsvStore
from router.core.context import ContextAssembler
from router.core.enums import Tier
from router.core.envelope import Decision, NormalizedMessage, Trace
from router.media import MediaEnricher, enrich_message
from router.reasoner import Reasoner
from scripts.validate_submission import validate

from run import _build_client, _build_media_enricher, _build_router

# ---- instrumentation: monkeypatches on the class methods, restored at the end;
# router/ source on disk is untouched. See module docstring for why the class
# methods are patched rather than the shared llm_client.call_model function. ----

_thread_local = threading.local()
_reason_call_counts: dict[str, int] = {}
_reason_call_counts_lock = threading.Lock()

_image_call_lock = threading.Lock()
_image_call_count = 0

_original_reason = Reasoner.reason
_original_call_model_method = Reasoner._call_model
_original_analyze_image = MediaEnricher._analyze_image


def _counting_reason(self, context, features, evidence):
    _thread_local.calls = 0
    verdict = _original_reason(self, context, features, evidence)
    with _reason_call_counts_lock:
        _reason_call_counts[context.message.message_id] = _thread_local.calls
    return verdict


def _counting_call_model_method(self, messages):
    _thread_local.calls = getattr(_thread_local, "calls", 0) + 1
    return _original_call_model_method(self, messages)


def _counting_analyze_image(self, data):
    global _image_call_count
    with _image_call_lock:
        _image_call_count += 1
    return _original_analyze_image(self, data)


@dataclass
class RowDiagnostic:
    message_id: str
    tier: str | None = None
    enrichment_degraded: bool = False
    t3_invoked: bool = False
    t3_call_count: int = 0
    t3_abstained: bool = False
    evidence_cited: bool = False
    error: str | None = None


_TIER_PRECEDENCE = (Tier.SAFETY, Tier.MODEL, Tier.RULE, Tier.FALLBACK)


def _deciding_tier(trace: Trace) -> Tier:
    present = {v.tier for v in trace.verdicts if v.tier is not None}
    for tier in _TIER_PRECEDENCE:
        if tier in present:
            return tier
    return Tier.FALLBACK


def _default_data_dir() -> Path:
    return (Path(__file__).resolve().parent.parent / ".." / "dataset").resolve()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run route against the full dataset with diagnostics.")
    parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    data_dir: Path = args.data_dir.resolve()
    out_path: Path = (args.out or (data_dir / "output.csv")).resolve()

    Reasoner.reason = _counting_reason
    Reasoner._call_model = _counting_call_model_method
    MediaEnricher._analyze_image = _counting_analyze_image

    diagnostics: dict[str, RowDiagnostic] = {}
    diagnostics_lock = threading.Lock()

    wall_start = time.perf_counter()
    try:
        client = _build_client()
        store = CsvStore(data_dir)
        assembler = ContextAssembler(store, store, store, store)
        router = _build_router(client, enable_t3=True)
        media_enricher = _build_media_enricher(client, enable=True)

        messages = WhatsAppCsvSource(data_dir / "messages.csv").load()
        print(f"Loaded {len(messages)} rows from {data_dir / 'messages.csv'}")

        def _enrich(message: NormalizedMessage) -> tuple[NormalizedMessage, bool, str | None]:
            try:
                enriched, degraded = enrich_message(message, store, media_enricher)
                return enriched, degraded, None
            except Exception as exc:  # noqa: BLE001 -- diagnostic run must not crash on one bad row
                return message, False, f"enrichment error: {exc}"

        with ThreadPoolExecutor(max_workers=8) as executor:
            enrich_results = list(executor.map(_enrich, messages))

        contexts = []
        for message, (enriched_message, degraded, enrich_error) in zip(messages, enrich_results):
            diag = RowDiagnostic(message_id=message.message_id, enrichment_degraded=degraded, error=enrich_error)
            with diagnostics_lock:
                diagnostics[message.message_id] = diag
            context = assembler.build(enriched_message)
            contexts.append(replace(context, enrichment_degraded=degraded))

        def _decide(context) -> Trace | None:
            message_id = context.message.message_id
            try:
                return router.decide(context)
            except Exception as exc:  # noqa: BLE001 -- same: isolate failures per row
                with diagnostics_lock:
                    diagnostics[message_id].error = (diagnostics[message_id].error or "") + f" | decide error: {exc}"
                traceback.print_exc()
                return None

        with ThreadPoolExecutor(max_workers=8) as executor:
            traces = list(executor.map(_decide, contexts))

        decisions: list[Decision] = []
        for context, trace in zip(contexts, traces):
            message_id = context.message.message_id
            diag = diagnostics[message_id]
            if trace is None:
                continue  # error already recorded; no decision to emit for this row (see report below)
            decisions.append(trace.decision)
            diag.tier = _deciding_tier(trace).value
            diag.evidence_cited = bool(trace.decision.evidence_message_ids)
            t3_calls = _reason_call_counts.get(message_id, 0)
            diag.t3_invoked = message_id in _reason_call_counts
            diag.t3_call_count = t3_calls
            diag.t3_abstained = diag.t3_invoked and not any(v.tier == Tier.MODEL for v in trace.verdicts)

        wall_seconds = time.perf_counter() - wall_start

        missing_ids = {m.message_id for m in messages} - {d.message_id for d in decisions}
        if missing_ids:
            print(f"WARNING: {len(missing_ids)} row(s) produced no decision due to an error: {sorted(missing_ids)}")
            # Fill with a safe placeholder so output.csv still has one row per message_id,
            # satisfying the row-count/order contract even when a row errored.
            from router.core.enums import Action, MessageType

            by_id = {m.message_id: m for m in messages}
            for mid in missing_ids:
                decisions.append(
                    Decision(
                        message_id=mid,
                        action=Action.DIGEST,
                        message_type=MessageType.UNKNOWN,
                        reason="Diagnostic run: this row raised an exception; see full_run_report.py output.",
                        confidence=0.0,
                        evidence_message_ids=(),
                    )
                )
            decisions.sort(key=lambda d: [m.message_id for m in messages].index(d.message_id))

        CsvSink(out_path).write(decisions)
        print(f"Wrote {len(decisions)} rows -> {out_path}")

    finally:
        Reasoner.reason = _original_reason
        Reasoner._call_model = _original_call_model_method
        MediaEnricher._analyze_image = _original_analyze_image

    # ---- validator ----
    result = validate(output_path=out_path, data_dir=data_dir)
    print()
    if result.ok:
        print(f"VALIDATOR: PASS ({result.row_count} rows)")
    else:
        print(f"VALIDATOR: FAIL -- {len(result.errors)} error(s) in {result.row_count} rows")
        for error in result.errors:
            print(f"  - {error}")

    # ---- report ----
    rows = list(diagnostics.values())
    total = len(rows)
    errored = [d for d in rows if d.error]
    t3_invoked = [d for d in rows if d.t3_invoked]
    t3_abstained = [d for d in rows if d.t3_abstained]
    schema_repaired = [d for d in rows if d.t3_call_count == 2]
    media_degraded = [d for d in rows if d.enrichment_degraded]
    evidence_cited = [d for d in rows if d.evidence_cited]
    tier_dist = Counter(d.tier for d in rows if d.tier is not None)

    action_dist = Counter(d.action.value for d in decisions)
    type_dist = Counter(d.message_type.value for d in decisions)

    t3_api_calls = sum(_reason_call_counts.values())
    total_api_calls = t3_api_calls + _image_call_count

    print()
    print(f"=== Full run report ({total} rows, {wall_seconds:.1f}s wall time, {total_api_calls} API calls) ===")
    print(f"  ({t3_api_calls} T3 + {_image_call_count} image-enrichment; voice transcription is local, not an API call)")
    print()
    print("-- Action distribution (full 110) --")
    for action in ("notify", "digest", "mute"):
        print(f"  {action:<8} {action_dist.get(action, 0):>3}  ({action_dist.get(action, 0) / total:.1%})")
    print()
    print("-- Message type distribution (full 110) --")
    for mt, count in type_dist.most_common():
        print(f"  {mt:<16} {count:>3}  ({count / total:.1%})")
    print()
    print("-- Tier that decided each row --")
    for tier in ("safety", "model", "rule", "fallback"):
        print(f"  {tier:<10} {tier_dist.get(tier, 0):>3}  ({tier_dist.get(tier, 0) / total:.1%})")
    print()
    print(f"-- Fallback / repair / degradation --")
    print(f"  T3 invoked (T0 didn't short-circuit):  {len(t3_invoked)}/{total}")
    print(f"  T3 abstained (fell back to T1/digest): {len(t3_abstained)}/{total}")
    print(f"  T3 schema-repair fired (2nd call):     {len(schema_repaired)}/{total}")
    print(f"  Media enrichment degraded:             {len(media_degraded)}/{total}")
    print()
    print(f"-- Evidence citation --")
    print(f"  cited >=1 id:  {len(evidence_cited)}/{total}")
    print(f"  cited none:    {total - len(evidence_cited)}/{total}")
    print()
    print(f"-- Errors / unusual paths --")
    if errored:
        for d in errored:
            print(f"  {d.message_id}: {d.error}")
    else:
        print("  none")

    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
