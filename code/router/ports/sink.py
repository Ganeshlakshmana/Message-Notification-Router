from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from router.core.envelope import Decision


class Sink(ABC):
    @abstractmethod
    def write(self, decisions: Sequence[Decision]) -> None:
        raise NotImplementedError
