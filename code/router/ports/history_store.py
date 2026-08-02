from __future__ import annotations

from abc import ABC, abstractmethod

from router.core.envelope import NormalizedMessage
from router.core.models import MessageEvent


class HistoryStore(ABC):
    @abstractmethod
    def get_for_user(self, user_id: str) -> tuple[NormalizedMessage, ...]:
        """All message_history.csv rows received by this user (evidence pool)."""
        raise NotImplementedError

    @abstractmethod
    def get_by_id(self, message_id: str) -> NormalizedMessage | None:
        """Look up a single historical message by its message_XXXX id."""
        raise NotImplementedError

    @abstractmethod
    def get_event(self, message_id: str) -> MessageEvent | None:
        """How the recipient reacted to a historical message, if recorded."""
        raise NotImplementedError
