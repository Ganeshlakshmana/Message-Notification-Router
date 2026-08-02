"""Smoke-tests T3 (router/reasoner.py) against a single live message: prints the
raw model response and how _parse_and_validate() handled it, before a full `route`
or `eval` run spends a call per message.

Uses the same cache_dir as run.py's _build_router(), so a successful call here is
not wasted -- a later `route`/`eval` run over the same message_id hits the cache.

Runnable standalone:
    python scripts/verify_t3.py [--data-dir PATH] [--message-id ID]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import anthropic
from dotenv import load_dotenv

from router.adapters._csv_utils import parse_normalized_message
from router.adapters.store.csv_store import CsvStore
from router.core.context import ContextAssembler
from router.evidence import retrieve_evidence
from router.features import extract_features, load_scam_patterns
from router.reasoner import Reasoner, _parse_and_validate


def _default_data_dir() -> Path:
    return (Path(__file__).resolve().parent.parent / ".." / "dataset").resolve()


def _pick_row(data_dir: Path, message_id: str | None) -> dict[str, str]:
    import csv

    with (data_dir / "messages.csv").open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if message_id is None:
        return rows[0]
    for row in rows:
        if row["message_id"] == message_id:
            return row
    raise SystemExit(f"message_id {message_id!r} not found in {data_dir / 'messages.csv'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify one live T3 call end-to-end.")
    parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    parser.add_argument("--message-id", default=None, help="Defaults to the first row in messages.csv")
    args = parser.parse_args(argv)

    load_dotenv()
    data_dir = args.data_dir.resolve()
    here = Path(__file__).resolve().parent.parent

    row = _pick_row(data_dir, args.message_id)
    print(f"Message: {row['message_id']}  (media_type={row['media_type'] or 'text'!r})")

    store = CsvStore(data_dir)
    assembler = ContextAssembler(store, store, store, store)
    message = parse_normalized_message(row)
    context = assembler.build(message)
    patterns = load_scam_patterns(here / "config" / "scam_patterns.yaml")
    features = extract_features(context, patterns)
    evidence = retrieve_evidence(context)
    candidate_ids = {c.message_id for c in evidence}

    reasoner = Reasoner(client=anthropic.Anthropic(), cache_dir=here / ".cache" / "reasoner")

    captured: list[tuple[str | None, str | None]] = []
    original_call_model = reasoner._call_model

    def _capturing_call_model(messages):
        raw_text, error = original_call_model(messages)
        captured.append((raw_text, error))
        return raw_text, error

    reasoner._call_model = _capturing_call_model  # type: ignore[method-assign]

    verdict = reasoner.reason(context, features, evidence)

    # The cache key is a hash of the full prompt payload (see reasoner._cache_key),
    # so a cache hit is simplest to detect after the fact: _call_model is only
    # ever invoked on a miss.
    print(f"\nServed from cache: {len(captured) == 0}")
    print(f"Model calls made this run: {len(captured)}")

    for i, (raw_text, error) in enumerate(captured, start=1):
        print(f"\n--- Raw response, call {i} ---")
        if raw_text is None:
            print(f"(no text; transport/API error: {error})")
            continue
        print(raw_text)
        try:
            pretty = json.dumps(json.loads(raw_text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()), indent=2)
            print(f"\n--- Parsed as JSON ---\n{pretty}")
        except json.JSONDecodeError as exc:
            print(f"\n(raw text is not valid JSON on its own: {exc})")

        _, validation_error = _parse_and_validate(raw_text, candidate_ids)
        print(f"\nSchema validation: {'OK' if validation_error is None else 'FAILED -> ' + validation_error}")

    print("\n--- Final Verdict (post-validation, post-retry) ---")
    if verdict is None:
        print("None -- T3 abstained (arbitration.py will fall back to T1 or digest)")
    else:
        print(f"action={verdict.action.value}")
        print(f"message_type={verdict.message_type.value}")
        print(f"reason={verdict.reason!r}")
        print(f"evidence_message_ids={verdict.evidence_message_ids}")
        print(f"tier={verdict.tier}")
        print(f"(evidence candidates offered: {sorted(candidate_ids) or 'none'})")

    return 0


if __name__ == "__main__":
    sys.exit(main())
