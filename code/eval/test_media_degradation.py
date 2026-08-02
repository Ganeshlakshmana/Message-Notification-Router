"""Offline unit tests (no network, no model calls) for the two media-enrichment
failure-handling guarantees stated in router/media.py's docstring:

1. enrich_message() degrades to a null_media result -- degraded=True, empty
   content -- when the underlying file can't be resolved, instead of raising.
2. arbitration.py caps the final decision's confidence at 0.80 whenever
   context.enrichment_degraded is set, regardless of which tier produced it, and
   records the flag on the Trace.

Run with:
    pytest eval/test_media_degradation.py
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from router.arbitration import DEGRADED_MEDIA_CONFIDENCE_CAP, Arbitrator
from router.core.context import RoutingContext
from router.core.enums import Action, MessageType
from router.core.envelope import Decision, NormalizedMessage
from router.media import enrich_message


def _message(**overrides) -> NormalizedMessage:
    base = dict(
        message_id="msg_test",
        user_id="u_test",
        conversation_type="personal",
        group_id=None,
        business_id=None,
        sender_user_id=None,
        created_at=datetime(2026, 1, 1, 9, 0),
        message_text=None,
        media_type=None,
        media_id=None,
        forwarded_count=0,
    )
    base.update(overrides)
    return NormalizedMessage(**base)


def _context(message: NormalizedMessage, enrichment_degraded: bool) -> RoutingContext:
    return RoutingContext(
        message=message,
        recipient=None,
        daily_summaries=(),
        group=None,
        membership=None,
        sender_membership=None,
        business=None,
        relationship=None,
        sender=None,
        history=(),
        events_by_message_id={},
        enrichment_degraded=enrichment_degraded,
    )


class _EmptyMediaStore:
    """Every media_id is unresolvable -- mirrors a media_id with no matching
    images.csv/voice_notes.csv row."""

    def get_image_path(self, image_id: str) -> Path | None:
        return None

    def get_voice_note_path(self, voice_note_id: str) -> Path | None:
        return None


class _UnusedEnricher:
    """Fails the test if actually called -- enrich_message() should short-circuit
    to the null_media fallback before ever reaching the enricher when the store
    can't resolve a path, so these should never fire."""

    def enrich_image(self, path):
        raise AssertionError("enrich_image called despite an unresolvable path")

    def enrich_voice(self, path):
        raise AssertionError("enrich_voice called despite an unresolvable path")


def test_enrich_message_degrades_when_image_path_unresolvable():
    message = _message(media_type="image", media_id="img_missing", message_text=None)
    enriched, degraded = enrich_message(message, _EmptyMediaStore(), _UnusedEnricher())

    assert degraded is True
    assert enriched.message_text is not None
    assert "enrichment failed" in enriched.message_text.raw


def test_enrich_message_degrades_when_voice_path_unresolvable():
    message = _message(media_type="voice", media_id="vn_missing", message_text=None)
    enriched, degraded = enrich_message(message, _EmptyMediaStore(), _UnusedEnricher())

    assert degraded is True
    assert "enrichment failed" in enriched.message_text.raw


def test_enrich_message_is_noop_for_text_messages():
    message = _message(media_type=None, media_id=None)
    enriched, degraded = enrich_message(message, _EmptyMediaStore(), _UnusedEnricher())

    assert degraded is False
    assert enriched is message


def test_enrich_message_is_noop_when_enricher_disabled():
    """enricher=None is how the rules-only eval tier runs -- no model calls
    anywhere, including media enrichment."""
    message = _message(media_type="image", media_id="img_001")
    enriched, degraded = enrich_message(message, _EmptyMediaStore(), None)

    assert degraded is False
    assert enriched is message


def test_finish_caps_confidence_when_degraded():
    message = _message()
    decision = Decision(
        message_id=message.message_id,
        action=Action.NOTIFY,
        message_type=MessageType.URGENT,
        reason="test",
        confidence=0.90,  # T0-tier confidence, above the cap
    )
    trace = Arbitrator._finish(_context(message, enrichment_degraded=True), (), decision)

    assert trace.decision.confidence == DEGRADED_MEDIA_CONFIDENCE_CAP
    assert trace.enrichment_degraded is True


def test_finish_leaves_confidence_alone_below_cap():
    message = _message()
    decision = Decision(
        message_id=message.message_id,
        action=Action.DIGEST,
        message_type=MessageType.UNKNOWN,
        reason="test",
        confidence=0.78,  # fallback-tier confidence, already below the cap
    )
    trace = Arbitrator._finish(_context(message, enrichment_degraded=True), (), decision)

    assert trace.decision.confidence == 0.78


def test_finish_leaves_confidence_alone_when_not_degraded():
    message = _message()
    decision = Decision(
        message_id=message.message_id,
        action=Action.NOTIFY,
        message_type=MessageType.URGENT,
        reason="test",
        confidence=0.90,
    )
    trace = Arbitrator._finish(_context(message, enrichment_degraded=False), (), decision)

    assert trace.decision.confidence == 0.90
    assert trace.enrichment_degraded is False
