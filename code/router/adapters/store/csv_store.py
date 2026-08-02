"""Joins every context CSV file (users, groups, group_members, business_accounts,
user_business_history, message_history, message_events, daily_notification_summary,
images, voice_notes) into in-memory indexes, keyed for O(1) lookup. Implements
UserStore, ConversationStore, SenderStore, HistoryStore, and MediaStore -- one
adapter backing all five context ports, since they're all just views over the
same dataset/ directory.
"""
from __future__ import annotations

import csv
from pathlib import Path

from router.adapters._csv_utils import (
    none_if_empty,
    parse_bool01,
    parse_int,
    parse_normalized_message,
    parse_optional_int,
)
from router.core.envelope import NormalizedMessage
from router.core.models import (
    BusinessProfile,
    DailySummary,
    GroupMembership,
    GroupProfile,
    MessageEvent,
    RelationshipStatus,
    UserBusinessRecord,
    UserBusinessRelationship,
    UserProfile,
)
from router.ports.conversation_store import ConversationStore
from router.ports.history_store import HistoryStore
from router.ports.media_store import MediaStore
from router.ports.sender_store import SenderStore
from router.ports.user_store import UserStore


class CsvStore(UserStore, ConversationStore, SenderStore, HistoryStore, MediaStore):
    def __init__(self, data_dir: Path) -> None:
        self._users = self._load_users(data_dir / "users.csv")
        self._daily_summaries_by_user = self._load_daily_summaries(data_dir / "daily_notification_summary.csv")
        self._groups = self._load_groups(data_dir / "groups.csv")
        self._memberships = self._load_memberships(data_dir / "group_members.csv")
        self._businesses = self._load_businesses(data_dir / "business_accounts.csv")
        self._relationships = self._load_relationships(data_dir / "user_business_history.csv")
        self._history_by_id, self._history_by_user = self._load_history(data_dir / "message_history.csv")
        self._events = self._load_events(data_dir / "message_events.csv")
        self._image_paths = self._load_media_paths(data_dir, data_dir / "images.csv", "image_id")
        self._voice_paths = self._load_media_paths(data_dir, data_dir / "voice_notes.csv", "voice_note_id")

    # ---- UserStore ----

    def get_user(self, user_id: str) -> UserProfile | None:
        return self._users.get(user_id)

    def get_daily_summaries(self, user_id: str) -> tuple[DailySummary, ...]:
        return tuple(self._daily_summaries_by_user.get(user_id, ()))

    # ---- ConversationStore ----

    def get_group(self, group_id: str) -> GroupProfile | None:
        return self._groups.get(group_id)

    def get_membership(self, group_id: str, user_id: str) -> GroupMembership | None:
        return self._memberships.get((group_id, user_id))

    # ---- SenderStore ----

    def get_business(self, business_id: str) -> BusinessProfile | None:
        return self._businesses.get(business_id)

    def get_relationship(self, user_id: str, business_id: str) -> UserBusinessRelationship:
        record = self._relationships.get((user_id, business_id))
        if record is None:
            return UserBusinessRelationship(status=RelationshipStatus.ABSENT, record=None)
        status = (
            RelationshipStatus.PRESENT_ACTIVE
            if record.activity_count_180d > 0
            else RelationshipStatus.PRESENT_INACTIVE
        )
        return UserBusinessRelationship(status=status, record=record)

    # ---- HistoryStore ----

    def get_for_user(self, user_id: str) -> tuple[NormalizedMessage, ...]:
        return tuple(self._history_by_user.get(user_id, ()))

    def get_by_id(self, message_id: str) -> NormalizedMessage | None:
        return self._history_by_id.get(message_id)

    def get_event(self, message_id: str) -> MessageEvent | None:
        return self._events.get(message_id)

    # ---- MediaStore ----

    def get_image_path(self, image_id: str) -> Path | None:
        return self._image_paths.get(image_id)

    def get_voice_note_path(self, voice_note_id: str) -> Path | None:
        return self._voice_paths.get(voice_note_id)

    # ---- loaders ----

    @staticmethod
    def _rows(path: Path):
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)

    @classmethod
    def _load_users(cls, path: Path) -> dict[str, UserProfile]:
        return {
            row["user_id"]: UserProfile(
                user_id=row["user_id"],
                do_not_disturb_window=row["do_not_disturb_window"],
                messages_opened_30d=parse_int(row["messages_opened_30d"]),
                messages_replied_30d=parse_int(row["messages_replied_30d"]),
                notifications_dismissed_30d=parse_int(row["notifications_dismissed_30d"]),
                messages_reported_30d=parse_int(row["messages_reported_30d"]),
            )
            for row in cls._rows(path)
        }

    @classmethod
    def _load_daily_summaries(cls, path: Path) -> dict[str, list[DailySummary]]:
        by_user: dict[str, list[DailySummary]] = {}
        for row in cls._rows(path):
            summary = DailySummary(
                user_id=row["user_id"],
                date=row["date"],
                notifications_sent=parse_int(row["notifications_sent"]),
                notifications_dismissed=parse_int(row["notifications_dismissed"]),
            )
            by_user.setdefault(summary.user_id, []).append(summary)
        return by_user

    @classmethod
    def _load_groups(cls, path: Path) -> dict[str, GroupProfile]:
        return {
            row["group_id"]: GroupProfile(
                group_id=row["group_id"],
                group_name=row["group_name"],
                group_type=row["group_type"],
                member_count=parse_int(row["member_count"]),
                admin_count=parse_int(row["admin_count"]),
                created_at=row["created_at"],
                messages_30d=parse_int(row["messages_30d"]),
            )
            for row in cls._rows(path)
        }

    @classmethod
    def _load_memberships(cls, path: Path) -> dict[tuple[str, str], GroupMembership]:
        return {
            (row["group_id"], row["user_id"]): GroupMembership(
                group_id=row["group_id"],
                user_id=row["user_id"],
                role=row["role"],
                joined_at=row["joined_at"],
                messages_sent_30d=parse_int(row["messages_sent_30d"]),
                messages_read_30d=parse_int(row["messages_read_30d"]),
                replies_sent_30d=parse_int(row["replies_sent_30d"]),
                notifications_dismissed_30d=parse_int(row["notifications_dismissed_30d"]),
                group_muted_by_user=parse_bool01(row["group_muted_by_user"]),
            )
            for row in cls._rows(path)
        }

    @classmethod
    def _load_businesses(cls, path: Path) -> dict[str, BusinessProfile]:
        return {
            row["business_id"]: BusinessProfile(
                business_id=row["business_id"],
                display_name=row["display_name"],
                brand_name=row["brand_name"],
                category=row["category"],
                verified=parse_bool01(row["verified"]),
                official_domain=none_if_empty(row["official_domain"]),
                domain_used_by_sender=none_if_empty(row["domain_used_by_sender"]),
                account_age_days=parse_int(row["account_age_days"]),
                messages_sent_30d=parse_int(row["messages_sent_30d"]),
                user_reports_30d=parse_int(row["user_reports_30d"]),
                domain_used_by_sender_age_days=parse_int(row["domain_used_by_sender_age_days"]),
            )
            for row in cls._rows(path)
        }

    @classmethod
    def _load_relationships(cls, path: Path) -> dict[tuple[str, str], UserBusinessRecord]:
        # A pair with no row here means "no relationship" -- callers must go through
        # get_relationship(), which distinguishes that from present-but-inactive.
        return {
            (row["user_id"], row["business_id"]): UserBusinessRecord(
                user_id=row["user_id"],
                business_id=row["business_id"],
                why_user_knows_account=row["why_user_knows_account"],
                last_activity_at=row["last_activity_at"],
                allows_promotions=parse_bool01(row["allows_promotions"]),
                promotions_opted_out_at=none_if_empty(row["promotions_opted_out_at"]),
                activity_count_180d=parse_int(row["activity_count_180d"]),
                messages_opened_30d=parse_int(row["messages_opened_30d"]),
                messages_dismissed_30d=parse_int(row["messages_dismissed_30d"]),
                messages_replied_30d=parse_int(row["messages_replied_30d"]),
                last_reply_at=none_if_empty(row["last_reply_at"]),
            )
            for row in cls._rows(path)
        }

    @classmethod
    def _load_history(
        cls, path: Path
    ) -> tuple[dict[str, NormalizedMessage], dict[str, list[NormalizedMessage]]]:
        by_id: dict[str, NormalizedMessage] = {}
        by_user: dict[str, list[NormalizedMessage]] = {}
        for row in cls._rows(path):
            message = parse_normalized_message(row)
            by_id[message.message_id] = message
            by_user.setdefault(message.user_id, []).append(message)
        return by_id, by_user

    @classmethod
    def _load_media_paths(cls, data_dir: Path, path: Path, id_column: str) -> dict[str, Path]:
        return {row[id_column]: data_dir / row["file_path"] for row in cls._rows(path)}

    @classmethod
    def _load_events(cls, path: Path) -> dict[str, MessageEvent]:
        return {
            row["message_id"]: MessageEvent(
                user_id=row["user_id"],
                message_id=row["message_id"],
                message_opened=parse_bool01(row["message_opened"]),
                message_replied=parse_bool01(row["message_replied"]),
                reaction_time_minutes=parse_optional_int(row["reaction_time_minutes"]),
                notification_dismissed=parse_bool01(row["notification_dismissed"]),
                muted_after_message=parse_bool01(row["muted_after_message"]),
                message_reported=parse_bool01(row["message_reported"]),
            )
            for row in cls._rows(path)
        }
