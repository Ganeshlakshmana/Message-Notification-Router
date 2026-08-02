from __future__ import annotations

from abc import ABC, abstractmethod

from router.core.models import GroupMembership, GroupProfile


class ConversationStore(ABC):
    @abstractmethod
    def get_group(self, group_id: str) -> GroupProfile | None:
        raise NotImplementedError

    @abstractmethod
    def get_membership(self, group_id: str, user_id: str) -> GroupMembership | None:
        raise NotImplementedError
