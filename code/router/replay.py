"""Offline substitutes for Reasoner and MediaEnricher: same public interface,
but never make a live call. Both serve exclusively from a pre-populated,
committed cache directory (tests/fixtures/replay_cache/) and raise a clear
error on any miss, instead of silently falling through to a network call that
would fail anyway without a client. Used only by `run.py demo`, so the demo
works with ANTHROPIC_API_KEY unset and no network access at all -- not even
the one-time faster-whisper model download voice transcription would
otherwise trigger on a machine that's never run it before.

Routing logic itself (T0/T1/T3/arbitration) is completely unchanged; this only
substitutes where T3's verdicts and media-enrichment results come from. Both
classes subclass the real Reasoner/MediaEnricher and inherit their cache-read
logic unmodified -- reason()/enrich_image()/enrich_voice() still check the
cache first, exactly as in a live run; only the on-miss fallback differs.
"""
from __future__ import annotations

from pathlib import Path

from router.media import MediaEnricher
from router.reasoner import Reasoner


class ReplayMissError(RuntimeError):
    """A demo message needed a T3 verdict or media-enrichment result that
    wasn't in the committed replay cache. Means the demo fixtures changed
    without regenerating the cache -- see tests/fixtures/replay_cache/."""


class ReplayReasoner(Reasoner):
    def __init__(self, cache_dir: Path, model: str = "claude-sonnet-4-6") -> None:
        super().__init__(client=None, cache_dir=cache_dir, model=model)  # type: ignore[arg-type]

    def _call_model(self, messages: list[dict]) -> tuple[str | None, str | None]:
        raise ReplayMissError(
            "No cached T3 verdict for this prompt in the replay cache. If you changed the "
            "demo fixtures or any prompt-building code (features, evidence, SYSTEM_PROMPT), "
            "regenerate tests/fixtures/replay_cache/ against a live API key first."
        )


class ReplayMediaEnricher(MediaEnricher):
    def __init__(self, cache_dir: Path) -> None:
        super().__init__(client=None, cache_dir=cache_dir)  # type: ignore[arg-type]

    def _analyze_image(self, data: bytes):
        raise ReplayMissError(
            "No cached image-enrichment result for this file in the replay cache. "
            "Regenerate tests/fixtures/replay_cache/ if the demo image fixtures changed."
        )

    def _transcribe(self, path: Path):
        raise ReplayMissError(
            "No cached transcription for this file in the replay cache. "
            "Regenerate tests/fixtures/replay_cache/ if the demo audio fixtures changed."
        )
