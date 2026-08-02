from __future__ import annotations

from abc import ABC, abstractmethod

from router.core.models import BusinessProfile, UserBusinessRelationship


class SenderStore(ABC):
    @abstractmethod
    def get_business(self, business_id: str) -> BusinessProfile | None:
        raise NotImplementedError

    @abstractmethod
    def get_relationship(self, user_id: str, business_id: str) -> UserBusinessRelationship:
        """Always returns a UserBusinessRelationship, never None -- check `.status`.
        RelationshipStatus.ABSENT means no user_business_history.csv row exists for
        this pair (no known relationship). Implementations must not collapse that
        into a zero-activity record; ABSENT and PRESENT_INACTIVE are distinct."""
        raise NotImplementedError
