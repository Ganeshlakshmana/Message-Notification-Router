"""Core message envelope types, shared by every rule/model tier and every adapter.

NormalizedMessage is the parsed, typed form of one messages.csv / message_history.csv /
sample_messages.csv row. Verdict is what a single rule or model contributes for one
message -- every field may be None, meaning that rule abstains on that field (e.g. it
decides `action` but leaves `message_type` for another rule to fill in). Decision is the
fully-resolved, output-ready result for one message: no field may be None. Trace records
every Verdict that contributed to a Decision, for debugging and future evaluation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from router.core.enums import Action, MessageType, Tier
from router.core.quarantine import UntrustedText


@dataclass(frozen=True, slots=True)
class NormalizedMessage:
    message_id: str
    user_id: str
    conversation_type: str
    group_id: str | None
    business_id: str | None
    sender_user_id: str | None
    created_at: datetime
    message_text: UntrustedText | None
    media_type: str | None
    media_id: str | None
    forwarded_count: int


@dataclass(frozen=True, slots=True)
class Verdict:
    action: Action | None = None
    message_type: MessageType | None = None
    reason: str | None = None
    confidence: float | None = None
    evidence_message_ids: tuple[str, ...] | None = None
    tier: Tier | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    message_id: str
    action: Action
    message_type: MessageType
    reason: str
    confidence: float
    evidence_message_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Trace:
    message_id: str
    verdicts: tuple[Verdict, ...]
    decision: Decision
    enrichment_degraded: bool = False
