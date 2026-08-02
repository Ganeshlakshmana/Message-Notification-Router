from __future__ import annotations

from abc import ABC, abstractmethod

from router.core.models import DailySummary, UserProfile


class UserStore(ABC):
    @abstractmethod
    def get_user(self, user_id: str) -> UserProfile | None:
        raise NotImplementedError

    @abstractmethod
    def get_daily_summaries(self, user_id: str) -> tuple[DailySummary, ...]:
        """Every daily_notification_summary.csv row for this user, any order."""
        raise NotImplementedError
