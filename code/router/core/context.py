"""Assembles a RoutingContext for one NormalizedMessage by joining every context
port. This is the single place that decides which lookups apply to which message
(e.g. group lookups only when group_id is set)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from router.core.envelope import NormalizedMessage, Trace
from router.core.models import (
    BusinessProfile,
    DailySummary,
    GroupMembership,
    GroupProfile,
    MessageEvent,
    UserBusinessRelationship,
    UserProfile,
)
from router.ports.conversation_store import ConversationStore
from router.ports.history_store import HistoryStore
from router.ports.sender_store import SenderStore
from router.ports.user_store import UserStore


@dataclass(frozen=True, slots=True)
class RoutingContext:
    message: NormalizedMessage
    recipient: UserProfile | None
    daily_summaries: tuple[DailySummary, ...]
    group: GroupProfile | None
    membership: GroupMembership | None
    sender_membership: GroupMembership | None
    business: BusinessProfile | None
    relationship: UserBusinessRelationship | None
    sender: UserProfile | None
    history: tuple[NormalizedMessage, ...]
    events_by_message_id: dict[str, MessageEvent]
    enrichment_degraded: bool = False


class Router(Protocol):
    """Anything that can turn a RoutingContext into a Trace. Not a port -- this is
    core domain logic (rules, models, ensembles), not an I/O boundary."""

    def decide(self, context: RoutingContext) -> Trace: ...


class ContextAssembler:
    def __init__(
        self,
        user_store: UserStore,
        conversation_store: ConversationStore,
        sender_store: SenderStore,
        history_store: HistoryStore,
    ) -> None:
        self._users = user_store
        self._conversations = conversation_store
        self._senders = sender_store
        self._history = history_store

    def build(self, message: NormalizedMessage) -> RoutingContext:
        group = None
        membership = None
        if message.group_id is not None:
            group = self._conversations.get_group(message.group_id)
            membership = self._conversations.get_membership(message.group_id, message.user_id)

        sender_membership = None
        if message.group_id is not None and message.sender_user_id is not None:
            sender_membership = self._conversations.get_membership(message.group_id, message.sender_user_id)

        business = None
        relationship = None
        if message.business_id is not None:
            business = self._senders.get_business(message.business_id)
            relationship = self._senders.get_relationship(message.user_id, message.business_id)

        sender = None
        if message.sender_user_id is not None:
            sender = self._users.get_user(message.sender_user_id)

        history = self._history.get_for_user(message.user_id)
        events_by_message_id = {
            historical.message_id: event
            for historical in history
            if (event := self._history.get_event(historical.message_id)) is not None
        }

        return RoutingContext(
            message=message,
            recipient=self._users.get_user(message.user_id),
            daily_summaries=self._users.get_daily_summaries(message.user_id),
            group=group,
            membership=membership,
            sender_membership=sender_membership,
            business=business,
            relationship=relationship,
            sender=sender,
            history=history,
            events_by_message_id=events_by_message_id,
        )
