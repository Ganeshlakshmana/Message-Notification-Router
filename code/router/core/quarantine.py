"""UntrustedText wraps any text whose origin is attacker-influenced -- raw message
text today, OCR output and audio transcripts once those pipelines exist. Wrapped at
ingestion (see adapters/_csv_utils.parse_normalized_message) and stays wrapped
through the pipeline: nothing downstream can accidentally treat it as a plain
string. It is unwrapped in exactly two ways -- `.raw` for our own deterministic
regex/keyword matching (features.py), and `.render()` for inclusion in an LLM
prompt inside an explicit untrusted-data delimiter (reasoner.py). Neither path lets
the content be read as instructions by the model; render() only marks the span so
the prompt can say so.
"""
from __future__ import annotations

from dataclasses import dataclass

_OPEN_TAG = '<untrusted_user_content source="{source}">'
_CLOSE_TAG = "</untrusted_user_content>"


@dataclass(frozen=True, slots=True)
class UntrustedText:
    raw: str
    source: str  # "message_text" | "ocr" | "transcript"

    def render(self) -> str:
        return f"{_OPEN_TAG.format(source=self.source)}\n{self.raw}\n{_CLOSE_TAG}"

    def __repr__(self) -> str:
        return f"UntrustedText(source={self.source!r}, length={len(self.raw)})"


def quarantine(value: str | None, source: str) -> UntrustedText | None:
    if not value:
        return None
    return UntrustedText(raw=value, source=source)
