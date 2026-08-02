from __future__ import annotations

from abc import ABC, abstractmethod

from router.core.envelope import NormalizedMessage


class MessageSource(ABC):
    """Provides the messages to be routed, in their original input order."""

    @abstractmethod
    def load(self) -> tuple[NormalizedMessage, ...]:
        raise NotImplementedError
