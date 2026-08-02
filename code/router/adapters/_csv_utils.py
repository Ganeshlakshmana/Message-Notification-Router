"""Shared row-parsing helpers for CSV adapters. Internal to the adapters layer --
not a port, not core domain logic."""
from __future__ import annotations

from datetime import datetime

from router.core.envelope import NormalizedMessage
from router.core.quarantine import quarantine

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M"


def none_if_empty(value: str) -> str | None:
    return value if value != "" else None


def parse_bool01(value: str) -> bool:
    if value not in ("0", "1"):
        raise ValueError(f"expected '0' or '1', got {value!r}")
    return value == "1"


def parse_int(value: str) -> int:
    return int(value)


def parse_optional_int(value: str) -> int | None:
    return int(value) if value != "" else None


def parse_timestamp(value: str) -> datetime:
    return datetime.strptime(value, TIMESTAMP_FORMAT)


def parse_normalized_message(row: dict[str, str]) -> NormalizedMessage:
    """messages.csv, message_history.csv, and sample_messages.csv all share this
    input schema -- one parser for all three."""
    return NormalizedMessage(
        message_id=row["message_id"],
        user_id=row["user_id"],
        conversation_type=row["conversation_type"],
        group_id=none_if_empty(row["group_id"]),
        business_id=none_if_empty(row["business_id"]),
        sender_user_id=none_if_empty(row["sender_user_id"]),
        created_at=parse_timestamp(row["created_at"]),
        message_text=quarantine(row["message_text"], source="message_text"),
        media_type=none_if_empty(row["media_type"]),
        media_id=none_if_empty(row["media_id"]),
        forwarded_count=parse_int(row["forwarded_count"]),
    )
