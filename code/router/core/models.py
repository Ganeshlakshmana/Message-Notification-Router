"""Typed records for the context (non-message) CSV files. Mostly 1:1 with columns;
see code/docs/DATA_CONTRACT.md for the underlying schema and null semantics."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True, slots=True)
class UserProfile:
    user_id: str
    do_not_disturb_window: str
    messages_opened_30d: int
    messages_replied_30d: int
    notifications_dismissed_30d: int
    messages_reported_30d: int


@dataclass(frozen=True, slots=True)
class DailySummary:
    user_id: str
    date: str
    notifications_sent: int
    notifications_dismissed: int


@dataclass(frozen=True, slots=True)
class GroupProfile:
    group_id: str
    group_name: str
    group_type: str
    member_count: int
    admin_count: int
    created_at: str
    messages_30d: int


@dataclass(frozen=True, slots=True)
class GroupMembership:
    group_id: str
    user_id: str
    role: str
    joined_at: str
    messages_sent_30d: int
    messages_read_30d: int
    replies_sent_30d: int
    notifications_dismissed_30d: int
    group_muted_by_user: bool


@dataclass(frozen=True, slots=True)
class BusinessProfile:
    business_id: str
    display_name: str
    brand_name: str
    category: str
    verified: bool
    official_domain: str | None
    domain_used_by_sender: str | None
    account_age_days: int
    messages_sent_30d: int
    user_reports_30d: int
    domain_used_by_sender_age_days: int


class RelationshipStatus(Enum):
    """user_business_history.csv carries three distinct states, not two: a missing
    row ("no relationship") is not the same as a present row with zero activity."""

    ABSENT = "absent"
    PRESENT_INACTIVE = "present_inactive"
    PRESENT_ACTIVE = "present_active"


@dataclass(frozen=True, slots=True)
class UserBusinessRecord:
    user_id: str
    business_id: str
    why_user_knows_account: str
    last_activity_at: str
    allows_promotions: bool
    promotions_opted_out_at: str | None
    activity_count_180d: int
    messages_opened_30d: int
    messages_dismissed_30d: int
    messages_replied_30d: int
    last_reply_at: str | None


@dataclass(frozen=True, slots=True)
class UserBusinessRelationship:
    status: RelationshipStatus
    record: UserBusinessRecord | None

    def __post_init__(self) -> None:
        is_absent = self.status is RelationshipStatus.ABSENT
        if is_absent != (self.record is None):
            raise ValueError(
                "UserBusinessRelationship.record must be None if and only if "
                "status is RelationshipStatus.ABSENT"
            )


@dataclass(frozen=True, slots=True)
class MessageEvent:
    user_id: str
    message_id: str
    message_opened: bool
    message_replied: bool
    reaction_time_minutes: int | None
    notification_dismissed: bool
    muted_after_message: bool
    message_reported: bool
