from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class MediaStore(ABC):
    @abstractmethod
    def get_image_path(self, image_id: str) -> Path | None:
        """Resolved on-disk path for an images.csv row, or None if unknown."""
        raise NotImplementedError

    @abstractmethod
    def get_voice_note_path(self, voice_note_id: str) -> Path | None:
        """Resolved on-disk path for a voice_notes.csv row, or None if unknown."""
        raise NotImplementedError
