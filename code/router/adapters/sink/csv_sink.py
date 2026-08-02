from __future__ import annotations

import csv
from pathlib import Path
from typing import Sequence

from router.core.enums import EVIDENCE_NONE_LITERAL, EVIDENCE_SEPARATOR
from router.core.envelope import Decision
from router.ports.sink import Sink

FIELDNAMES = ["message_id", "action", "message_type", "reason", "confidence", "evidence_message_ids"]


class CsvSink(Sink):
    def __init__(self, output_path: Path) -> None:
        self._output_path = output_path

    def write(self, decisions: Sequence[Decision]) -> None:
        self._output_path.parent.mkdir(parents=True, exist_ok=True)
        with self._output_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(FIELDNAMES)
            for decision in decisions:
                evidence = (
                    EVIDENCE_SEPARATOR.join(decision.evidence_message_ids)
                    if decision.evidence_message_ids
                    else EVIDENCE_NONE_LITERAL
                )
                writer.writerow(
                    [
                        decision.message_id,
                        decision.action.value,
                        decision.message_type.value,
                        decision.reason,
                        decision.confidence,
                        evidence,
                    ]
                )
