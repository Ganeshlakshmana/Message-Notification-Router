from __future__ import annotations

import csv
from pathlib import Path

from router.adapters._csv_utils import parse_normalized_message
from router.core.envelope import NormalizedMessage
from router.ports.message_source import MessageSource


class WhatsAppCsvSource(MessageSource):
    """Reads messages.csv (or any CSV with the same schema) in file order."""

    def __init__(self, csv_path: Path) -> None:
        self._csv_path = csv_path

    def load(self) -> tuple[NormalizedMessage, ...]:
        with self._csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            return tuple(parse_normalized_message(row) for row in reader)
