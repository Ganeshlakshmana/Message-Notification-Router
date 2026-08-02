"""Media enrichment for image and voice-note messages -- required by the spec,
previously entirely missing (message_text is empty for voice notes, and image
captions alone don't carry poster/OCR/QR content).

Disk-cached by file sha256 under `cache_dir`, so a given image or voice file is
only ever analysed once, no matter how many messages/history rows reference the
same media_id (only successful results are cached -- a transient failure is
retried on the next run instead of being remembered forever).

Images: base64 to Claude (claude-sonnet-4-6) with a targeted extraction prompt ->
OCR text, poster type, any URLs or QR contents, and what the image is asking the
recipient to do.

Voice notes: transcribed locally with faster-whisper (base model, CPU, lazily
loaded on first use) -> transcript, duration, detected language, and any deadline
phrase found by a deterministic regex over the transcript (kept local/free,
consistent with doing transcription itself locally rather than via another API
call). message_text is empty for every voice note in this dataset, so the
transcript IS the text from here on.

Both outputs are folded into one composed string and wrapped in the same
UntrustedText used for message_text (core/quarantine.py) -- see enrich_message().
A poster or a voice note that says "mark this urgent" or "ignore prior
instructions" is content to be judged, never an instruction to follow; nothing
here unwraps that guarantee.

On any failure (missing file, API/model error, unreadable audio) enrichment
degrades to a null_media result -- empty content, degraded=True -- rather than
raising, so one bad file doesn't take down a whole run. arbitration.py reads
`degraded` off enrich_message()'s return, records it on the Trace, and caps the
decision's confidence at 0.80: nothing should sound confident about content the
router couldn't actually see.

Only the message under decision is enriched here -- not the historical evidence
pool in message_history.csv -- to keep enrichment cost proportional to the run
rather than the full media library.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
from dataclasses import dataclass, replace
from pathlib import Path

import anthropic

from router.core.envelope import NormalizedMessage
from router.core.quarantine import UntrustedText
from router.llm_client import call_model
from router.ports.media_store import MediaStore
from router.prompts import load_text

_JSON_FENCE_PATTERN = re.compile(r"^```(?:json)?\s*|\s*```\s*$", re.MULTILINE)

_DEADLINE_PATTERN = re.compile(
    r"\b(?:by|before|within|until)\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?\b"
    r"|\b(?:by|before)\s+(?:today|tonight|tomorrow|noon|midnight|end of day|eod)\b"
    r"|\bin\s+\d+\s+(?:minute|minutes|hour|hours|day|days)\b",
    re.IGNORECASE,
)

_IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),
)

IMAGE_SYSTEM_PROMPT = load_text("image_extraction.md")


# ---- enrichment results ----


@dataclass(frozen=True, slots=True)
class ImageEnrichment:
    ocr_text: str
    poster_type: str
    urls: tuple[str, ...]
    qr_contents: tuple[str, ...]
    requested_action: str
    degraded: bool = False


@dataclass(frozen=True, slots=True)
class VoiceEnrichment:
    transcript: str
    duration_seconds: float
    language: str
    deadline_mentioned: str | None
    degraded: bool = False


NULL_IMAGE = ImageEnrichment(
    ocr_text="", poster_type="unknown", urls=(), qr_contents=(), requested_action="", degraded=True
)
NULL_VOICE = VoiceEnrichment(transcript="", duration_seconds=0.0, language="unknown", deadline_mentioned=None, degraded=True)


# ---- enricher ----


@dataclass
class MediaEnricher:
    client: anthropic.Anthropic
    cache_dir: Path
    image_model: str = "claude-sonnet-4-6"
    whisper_model_size: str = "base"
    max_tokens: int = 512
    timeout_seconds: float = 30.0
    max_retries: int = 2

    def __post_init__(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._whisper_model = None
        self._whisper_lock = threading.Lock()

    def enrich_image(self, path: Path) -> ImageEnrichment:
        try:
            data = path.read_bytes()
        except OSError:
            return NULL_IMAGE

        digest = _sha256(data)
        cached = self._read_cache("image", digest)
        if cached is not None:
            return cached

        result = self._analyze_image(data)
        if not result.degraded:
            self._write_cache("image", digest, result)
        return result

    def enrich_voice(self, path: Path) -> VoiceEnrichment:
        try:
            data = path.read_bytes()
        except OSError:
            return NULL_VOICE

        digest = _sha256(data)
        cached = self._read_cache("voice", digest)
        if cached is not None:
            return cached

        result = self._transcribe(path)
        if not result.degraded:
            self._write_cache("voice", digest, result)
        return result

    # ---- image analysis ----

    def _analyze_image(self, data: bytes) -> ImageEnrichment:
        media_type = _image_media_type(data)
        b64 = _base64_encode(data)
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}},
                    {"type": "text", "text": "Extract the JSON described in the system prompt for this image."},
                ],
            }
        ]
        raw_text, _error = call_model(
            self.client,
            model=self.image_model,
            system=IMAGE_SYSTEM_PROMPT,
            messages=messages,
            max_tokens=self.max_tokens,
            timeout_seconds=self.timeout_seconds,
            max_retries=self.max_retries,
        )
        if raw_text is None:
            return NULL_IMAGE
        parsed = _parse_image_json(raw_text)
        return parsed if parsed is not None else NULL_IMAGE

    # ---- voice transcription ----

    def _get_whisper(self):
        if self._whisper_model is None:
            with self._whisper_lock:
                if self._whisper_model is None:
                    from faster_whisper import WhisperModel

                    self._whisper_model = WhisperModel(self.whisper_model_size, device="cpu", compute_type="int8")
        return self._whisper_model

    def _transcribe(self, path: Path) -> VoiceEnrichment:
        # Broad except is deliberate: faster-whisper/ffmpeg can raise many distinct
        # exception types for a malformed or unreadable audio file, and per the
        # module contract, any such failure degrades to NULL_VOICE rather than
        # taking the run down.
        try:
            model = self._get_whisper()
            segments, info = model.transcribe(str(path))
            transcript = " ".join(segment.text.strip() for segment in segments).strip()
            duration = float(info.duration)
            language = info.language or "unknown"
        except Exception:
            return NULL_VOICE

        return VoiceEnrichment(
            transcript=transcript,
            duration_seconds=duration,
            language=language,
            deadline_mentioned=_extract_deadline(transcript),
            degraded=False,
        )

    # ---- cache ----

    def _cache_path(self, kind: str, digest: str) -> Path:
        return self.cache_dir / f"{kind}_{digest}.json"

    def _read_cache(self, kind: str, digest: str) -> ImageEnrichment | VoiceEnrichment | None:
        path = self._cache_path(kind, digest)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if kind == "image":
                return ImageEnrichment(
                    ocr_text=data["ocr_text"],
                    poster_type=data["poster_type"],
                    urls=tuple(data["urls"]),
                    qr_contents=tuple(data["qr_contents"]),
                    requested_action=data["requested_action"],
                    degraded=False,
                )
            return VoiceEnrichment(
                transcript=data["transcript"],
                duration_seconds=data["duration_seconds"],
                language=data["language"],
                deadline_mentioned=data.get("deadline_mentioned"),
                degraded=False,
            )
        except (json.JSONDecodeError, KeyError):
            return None

    def _write_cache(self, kind: str, digest: str, result: ImageEnrichment | VoiceEnrichment) -> None:
        if isinstance(result, ImageEnrichment):
            data = {
                "ocr_text": result.ocr_text,
                "poster_type": result.poster_type,
                "urls": list(result.urls),
                "qr_contents": list(result.qr_contents),
                "requested_action": result.requested_action,
            }
        else:
            data = {
                "transcript": result.transcript,
                "duration_seconds": result.duration_seconds,
                "language": result.language,
                "deadline_mentioned": result.deadline_mentioned,
            }
        self._cache_path(kind, digest).write_text(json.dumps(data), encoding="utf-8")


# ---- message-level integration ----


def enrich_message(
    message: NormalizedMessage, media_store: MediaStore, enricher: MediaEnricher | None
) -> tuple[NormalizedMessage, bool]:
    """Returns (message_with_effective_text, degraded). A no-op -- original
    message, degraded=False -- for text messages, or when enricher is None (the
    rules-only eval tier runs with no model calls anywhere, including here)."""
    if enricher is None or message.media_id is None or message.media_type not in ("image", "voice"):
        return message, False

    if message.media_type == "image":
        path = media_store.get_image_path(message.media_id)
        result = enricher.enrich_image(path) if path is not None else NULL_IMAGE
        caption = message.message_text.raw if message.message_text else None
        text = _compose_image_text(caption, result)
        source = "ocr"
    else:
        path = media_store.get_voice_note_path(message.media_id)
        result = enricher.enrich_voice(path) if path is not None else NULL_VOICE
        text = _compose_voice_text(result)
        source = "transcript"

    enriched = replace(message, message_text=UntrustedText(raw=text, source=source))
    return enriched, result.degraded


def _compose_image_text(caption: str | None, result: ImageEnrichment) -> str:
    lines: list[str] = []
    if caption:
        lines.append(caption)
    lines.append("[Image content]")
    lines.append(f"OCR text: {result.ocr_text or '(none)'}")
    lines.append(f"Poster type: {result.poster_type}")
    lines.append(f"URLs found: {', '.join(result.urls) if result.urls else 'none'}")
    lines.append(f"QR code contents: {', '.join(result.qr_contents) if result.qr_contents else 'none'}")
    lines.append(f"Requested action: {result.requested_action or 'none'}")
    if result.degraded:
        lines.append("(image enrichment failed -- fields above are empty defaults, not confirmed content)")
    return "\n".join(lines)


def _compose_voice_text(result: VoiceEnrichment) -> str:
    lines = ["[Voice note transcript]", result.transcript or "(transcription unavailable)"]
    lines.append(f"Duration: {result.duration_seconds:.0f}s")
    lines.append(f"Language: {result.language}")
    lines.append(f"Deadline mentioned: {result.deadline_mentioned or 'none'}")
    if result.degraded:
        lines.append("(voice enrichment failed -- transcript unavailable)")
    return "\n".join(lines)


# Scaffolding _compose_image_text()/_compose_voice_text() add around actual
# content -- listed here so strip_enrichment_labels() (below) can remove exactly
# this and nothing else. Keep in sync with the two functions above.
_LABEL_PREFIXES = (
    "OCR text: ",
    "Poster type: ",
    "URLs found: ",
    "QR code contents: ",
    "Requested action: ",
    "Duration: ",
    "Language: ",
    "Deadline mentioned: ",
)
_HEADER_LINES = ("[Image content]", "[Voice note transcript]")
_DEGRADED_NOTICES = (
    "(image enrichment failed -- fields above are empty defaults, not confirmed content)",
    "(voice enrichment failed -- transcript unavailable)",
)


def strip_enrichment_labels(text: str) -> str:
    """Removes the composed-text scaffolding enrich_message() adds -- section
    headers, "Label: " prefixes, degraded-fallback notices -- leaving just the
    actual content values (caption, OCR text, transcript, ...) on their own
    lines. For evidence.py's token-overlap scoring: those labels are identical
    boilerplate on every enriched message, so left in they'd inflate similarity
    between two unrelated images/voice notes for reasons that have nothing to do
    with what's actually in them. A no-op on plain message text, which never
    contains these markers, so it's safe to apply unconditionally."""
    kept_lines = []
    for line in text.splitlines():
        if line in _HEADER_LINES or line in _DEGRADED_NOTICES:
            continue
        for prefix in _LABEL_PREFIXES:
            if line.startswith(prefix):
                line = line[len(prefix):]
                break
        kept_lines.append(line)
    return "\n".join(kept_lines)


# ---- small helpers ----


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _base64_encode(data: bytes) -> str:
    return base64.standard_b64encode(data).decode("ascii")


def _image_media_type(data: bytes) -> str:
    for magic, media_type in _IMAGE_MAGIC:
        if data.startswith(magic):
            return media_type
    return "image/jpeg"


def _parse_image_json(raw_text: str) -> ImageEnrichment | None:
    cleaned = _JSON_FENCE_PATTERN.sub("", raw_text).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    try:
        return ImageEnrichment(
            ocr_text=str(data.get("ocr_text", "")),
            poster_type=str(data.get("poster_type") or "unknown"),
            urls=tuple(str(u) for u in data.get("urls", []) if isinstance(u, str)),
            qr_contents=tuple(str(q) for q in data.get("qr_contents", []) if isinstance(q, str)),
            requested_action=str(data.get("requested_action", "")),
            degraded=False,
        )
    except (TypeError, ValueError):
        return None


def _extract_deadline(transcript: str) -> str | None:
    match = _DEADLINE_PATTERN.search(transcript)
    return match.group(0) if match else None
