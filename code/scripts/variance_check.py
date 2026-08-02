"""One-off measurement script: quantifies run-to-run variance of the shipped
config (current reasoner.py/evidence.py, unmodified) against sample_messages.csv,
to put a number on the spread the A/B/C/D and ablation tables in EVALUATION.md
are being read against.

Two phases:

1. Five independent cold-cache runs of the exact shipped configuration
   (max_workers=8, same as `route`/`eval`), each with sample-row reasoner/media
   cache entries cleared first via ablation.py's _clear_sample_caches() -- so
   every one of the 5 runs makes real API calls for every row, none of them
   reading a previous run's cached verdict. Reports action accuracy, message-type
   accuracy, and mean regret per run, plus min/max/mean across the 5, plus which
   specific message_ids flip action or type prediction across runs.

2. Two additional cold runs at max_workers=1 (fully serial -- deterministic call
   order, no ThreadPoolExecutor scheduling variance) to test whether concurrency
   ordering is a contributor: if serial runs still disagree with each other by a
   similar margin, ordering is not the explanation and it's down to per-call
   model nondeterminism at temperature=0 (or cache-warmth, which this script
   also controls out by clearing every time).

Does not modify router/reasoner.py or router/evidence.py -- pure measurement,
same pattern as scripts/ablation.py.

Runnable standalone (spends real API tokens -- ~30 T3 calls + ~5 image calls
per run, 7 runs total):
    python scripts/variance_check.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from statistics import mean

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.harness import evaluate
from run import _build_client, _build_media_enricher, _build_router
from scripts.ablation import _clear_sample_caches

_HERE = Path(__file__).resolve().parent.parent
_DATA_DIR = _HERE.parent / "dataset"


def _run_once(client, max_workers: int) -> dict:
    _clear_sample_caches()
    router = _build_router(client, enable_t3=True)
    media_enricher = _build_media_enricher(client, enable=True)
    start = time.monotonic()
    report = evaluate(_DATA_DIR, router=router, label="shipped", media_enricher=media_enricher, max_workers=max_workers)
    elapsed = time.monotonic() - start
    row_actions = {r.message_id: r.action_pred for r in report.row_results}
    row_types = {r.message_id: r.type_pred for r in report.row_results}
    return {
        "action_accuracy": report.action_accuracy,
        "type_accuracy": report.message_type_accuracy,
        "regret": report.mean_regret,
        "elapsed_s": elapsed,
        "row_actions": row_actions,
        "row_types": row_types,
    }


def _print_table(title: str, runs: list[dict]) -> None:
    print(f"\n=== {title} ===")
    print(f"{'run':<6}{'action_acc':>12}{'type_acc':>10}{'regret':>9}{'elapsed_s':>11}")
    for i, r in enumerate(runs, 1):
        print(f"{i:<6}{r['action_accuracy']:>11.1%} {r['type_accuracy']:>9.1%} {r['regret']:>8.3f} {r['elapsed_s']:>10.1f}")

    for metric in ("action_accuracy", "type_accuracy", "regret"):
        vals = [r[metric] for r in runs]
        print(f"  {metric:<16} min={min(vals):.3f}  max={max(vals):.3f}  mean={mean(vals):.3f}  spread={max(vals) - min(vals):.3f}")


def _print_flips(runs: list[dict]) -> None:
    print("\n-- Per-row flips across runs (action) --")
    message_ids = sorted(runs[0]["row_actions"])
    any_flip = False
    for mid in message_ids:
        values = [r["row_actions"][mid] for r in runs]
        if len(set(values)) > 1:
            any_flip = True
            print(f"  {mid}: {values}")
    if not any_flip:
        print("  none -- every row predicted the same action in all runs")

    print("\n-- Per-row flips across runs (message_type) --")
    any_flip = False
    for mid in message_ids:
        values = [r["row_types"][mid] for r in runs]
        if len(set(values)) > 1:
            any_flip = True
            print(f"  {mid}: {values}")
    if not any_flip:
        print("  none -- every row predicted the same message_type in all runs")


def main() -> int:
    client = _build_client()

    print("Phase 1: 5 cold runs, shipped config, max_workers=8 (matches route/eval)")
    concurrent_runs = [_run_once(client, max_workers=8) for _ in range(5)]
    _print_table("Phase 1 -- concurrent (max_workers=8)", concurrent_runs)
    _print_flips(concurrent_runs)

    print("\nPhase 2: 2 cold runs, shipped config, max_workers=1 (serial, deterministic call order)")
    serial_runs = [_run_once(client, max_workers=1) for _ in range(2)]
    _print_table("Phase 2 -- serial (max_workers=1)", serial_runs)
    _print_flips(serial_runs)

    return 0


if __name__ == "__main__":
    sys.exit(main())
