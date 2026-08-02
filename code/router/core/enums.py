"""Action, MessageType, and Tier enums, checked against config/taxonomy.yaml at import
time so the code and the config can never silently drift apart."""
from __future__ import annotations

from enum import Enum
from pathlib import Path

import yaml

_TAXONOMY_PATH = Path(__file__).resolve().parents[2] / "config" / "taxonomy.yaml"


def _load_taxonomy() -> dict:
    with _TAXONOMY_PATH.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


class Action(str, Enum):
    NOTIFY = "notify"
    DIGEST = "digest"
    MUTE = "mute"


class MessageType(str, Enum):
    PERSONAL = "personal"
    URGENT = "urgent"
    EVENT = "event"
    PAYMENT = "payment"
    BUSINESS_UPDATE = "business_update"
    PROMOTION = "promotion"
    GREETING = "greeting"
    FORWARD = "forward"
    SPAM = "spam"
    SCAM = "scam"
    UNKNOWN = "unknown"


class Tier(Enum):
    """Precedence tier of whatever produced a Verdict. Not part of the output
    taxonomy — purely internal, for merging multiple verdicts on one message
    (e.g. a SAFETY verdict should win over a lower-precedence RULE verdict)."""

    SAFETY = "safety"
    RULE = "rule"
    MODEL = "model"
    FALLBACK = "fallback"


ACTION_VALUES: frozenset[str] = frozenset(a.value for a in Action)
MESSAGE_TYPE_VALUES: frozenset[str] = frozenset(m.value for m in MessageType)

_taxonomy = _load_taxonomy()

EVIDENCE_NONE_LITERAL: str = _taxonomy["evidence_message_ids"]["none_literal"]
EVIDENCE_SEPARATOR: str = _taxonomy["evidence_message_ids"]["separator"]

if ACTION_VALUES != set(_taxonomy["actions"]):
    raise ValueError(
        f"Action enum {sorted(ACTION_VALUES)} is out of sync with "
        f"config/taxonomy.yaml actions {sorted(_taxonomy['actions'])}"
    )

if MESSAGE_TYPE_VALUES != set(_taxonomy["message_types"]):
    raise ValueError(
        f"MessageType enum {sorted(MESSAGE_TYPE_VALUES)} is out of sync with "
        f"config/taxonomy.yaml message_types {sorted(_taxonomy['message_types'])}"
    )
