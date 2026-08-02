"""Validates output.csv against the submission contract in problem_statement.md.

Runnable standalone:
    python scripts/validate_submission.py [--data-dir PATH] [--out PATH]

Also used as a library by run.py's `validate` subcommand.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in (None, ""):
    # Allow `python scripts/validate_submission.py` to find the `router` package,
    # since a directly-run script's sys.path[0] is its own directory, not code/.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from router.core.enums import ACTION_VALUES, EVIDENCE_NONE_LITERAL, EVIDENCE_SEPARATOR, MESSAGE_TYPE_VALUES

EXPECTED_COLUMNS = ["message_id", "action", "message_type", "reason", "confidence", "evidence_message_ids"]
EVIDENCE_ID_PATTERN = re.compile(r"^message_\d+$")


@dataclass
class ValidationResult:
    row_count: int
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def validate(output_path: Path, data_dir: Path) -> ValidationResult:
    messages = _read_csv_rows(data_dir / "messages.csv")
    expected_ids_in_order = [row["message_id"] for row in messages]
    recipient_by_message_id = {row["message_id"]: row["user_id"] for row in messages}

    history = _read_csv_rows(data_dir / "message_history.csv")
    history_owner_by_id = {row["message_id"]: row["user_id"] for row in history}

    if not output_path.exists():
        return ValidationResult(row_count=0, errors=[f"{output_path} does not exist"])

    with output_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            return ValidationResult(row_count=0, errors=["output.csv is empty (no header row)"])
        raw_rows = list(reader)

    errors: list[str] = []

    if header != EXPECTED_COLUMNS:
        errors.append(f"header mismatch: expected {EXPECTED_COLUMNS}, got {header}")

    rows = [dict(zip(header, r)) for r in raw_rows]
    row_count = len(rows)

    if row_count != len(expected_ids_in_order):
        errors.append(
            f"row count mismatch: expected {len(expected_ids_in_order)} rows "
            f"(from messages.csv), got {row_count}"
        )

    actual_ids_in_order = [row.get("message_id", "") for row in rows]
    expected_set = set(expected_ids_in_order)
    actual_set = set(actual_ids_in_order)

    missing = [m for m in expected_ids_in_order if m not in actual_set]
    extra = [m for m in actual_ids_in_order if m not in expected_set]
    if missing:
        shown = missing[:10]
        errors.append(
            f"{len(missing)} message_id(s) from messages.csv missing in output.csv: "
            f"{shown}{' ...' if len(missing) > 10 else ''}"
        )
    if extra:
        shown = extra[:10]
        errors.append(
            f"{len(extra)} unexpected message_id(s) in output.csv not present in "
            f"messages.csv: {shown}{' ...' if len(extra) > 10 else ''}"
        )
    if not missing and not extra and actual_ids_in_order != expected_ids_in_order:
        first_mismatch = next(
            i for i, (a, b) in enumerate(zip(actual_ids_in_order, expected_ids_in_order)) if a != b
        )
        errors.append(
            f"row order mismatch: first divergence at row {first_mismatch} "
            f"(expected {expected_ids_in_order[first_mismatch]!r}, "
            f"got {actual_ids_in_order[first_mismatch]!r})"
        )

    for i, row in enumerate(rows):
        message_id = row.get("message_id", "<missing>")
        row_label = f"row {i} (message_id={message_id!r})"

        action = row.get("action", "")
        if action not in ACTION_VALUES:
            errors.append(f"{row_label}: action {action!r} not in taxonomy {sorted(ACTION_VALUES)}")

        message_type = row.get("message_type", "")
        if message_type not in MESSAGE_TYPE_VALUES:
            errors.append(
                f"{row_label}: message_type {message_type!r} not in taxonomy {sorted(MESSAGE_TYPE_VALUES)}"
            )

        confidence_raw = row.get("confidence", "")
        try:
            confidence = float(confidence_raw)
            if not (0.0 <= confidence <= 1.0):
                errors.append(f"{row_label}: confidence {confidence_raw!r} out of range [0,1]")
        except ValueError:
            errors.append(f"{row_label}: confidence {confidence_raw!r} is not a number")

        evidence_raw = row.get("evidence_message_ids", "")
        recipient = recipient_by_message_id.get(message_id)
        if evidence_raw != EVIDENCE_NONE_LITERAL:
            if evidence_raw != evidence_raw.strip() or " " in evidence_raw:
                errors.append(f"{row_label}: evidence_message_ids {evidence_raw!r} contains whitespace")

            ids = evidence_raw.split(EVIDENCE_SEPARATOR)
            if any(not eid for eid in ids):
                errors.append(
                    f"{row_label}: evidence_message_ids {evidence_raw!r} has an empty "
                    f"entry (check separators)"
                )

            for eid in ids:
                if not eid:
                    continue
                if not EVIDENCE_ID_PATTERN.match(eid):
                    errors.append(f"{row_label}: evidence id {eid!r} is not in the message_XXXX namespace")
                    continue
                owner = history_owner_by_id.get(eid)
                if owner is None:
                    errors.append(f"{row_label}: evidence id {eid!r} not found in message_history.csv")
                    continue
                if owner != recipient:
                    errors.append(
                        f"{row_label}: evidence id {eid!r} belongs to user {owner!r}, "
                        f"not recipient {recipient!r}"
                    )

    return ValidationResult(row_count=row_count, errors=errors)


def _default_data_dir() -> Path:
    return (Path(__file__).resolve().parent.parent / ".." / "dataset").resolve()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate an output.csv submission against the spec.")
    parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    parser.add_argument("--out", type=Path, default=None, help="Path to output.csv (default: <data-dir>/output.csv)")
    args = parser.parse_args(argv)

    data_dir = args.data_dir.resolve()
    output_path = (args.out or (data_dir / "output.csv")).resolve()

    result = validate(output_path=output_path, data_dir=data_dir)

    if result.ok:
        print(f"PASS: {result.row_count} rows in {output_path} satisfy the submission contract.")
        return 0

    print(f"FAIL: {len(result.errors)} error(s) found in {output_path} ({result.row_count} rows read).")
    for error in result.errors:
        print(f"  - {error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
