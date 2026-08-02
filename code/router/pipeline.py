"""Wires ports together and runs every message through a Router. `store` implements
all five context ports (UserStore, ConversationStore, SenderStore, HistoryStore,
MediaStore) since CsvStore is the only adapter for any of them today, but the type
stays structural (via Protocol) so a future split -- e.g. a separate HistoryStore
backed by a vector index -- doesn't require touching this file.

Two thread-pool phases: media enrichment first (router/media.py; a no-op per
message when `media_enricher` is None), then `router.decide()` -- both run
concurrently across messages rather than one at a time. `ThreadPoolExecutor.map`
preserves input order in its results, which is what keeps output.csv in the same
row order as messages.csv without any extra bookkeeping here.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from router.core.context import ContextAssembler, Router
from router.core.envelope import Decision, NormalizedMessage
from router.core.models import (
    BusinessProfile,
    DailySummary,
    GroupMembership,
    GroupProfile,
    MessageEvent,
    UserBusinessRelationship,
    UserProfile,
)
from router.media import MediaEnricher, enrich_message
from router.ports.message_source import MessageSource
from router.ports.sink import Sink


class ContextStore(Protocol):
    """Structural union of UserStore + ConversationStore + SenderStore + HistoryStore + MediaStore."""

    def get_user(self, user_id: str) -> UserProfile | None: ...
    def get_daily_summaries(self, user_id: str) -> tuple[DailySummary, ...]: ...
    def get_group(self, group_id: str) -> GroupProfile | None: ...
    def get_membership(self, group_id: str, user_id: str) -> GroupMembership | None: ...
    def get_business(self, business_id: str) -> BusinessProfile | None: ...
    def get_relationship(self, user_id: str, business_id: str) -> UserBusinessRelationship: ...
    def get_for_user(self, user_id: str) -> tuple: ...
    def get_by_id(self, message_id: str) -> object | None: ...
    def get_event(self, message_id: str) -> MessageEvent | None: ...
    def get_image_path(self, image_id: str) -> Path | None: ...
    def get_voice_note_path(self, voice_note_id: str) -> Path | None: ...


@dataclass
class Pipeline:
    source: MessageSource
    store: ContextStore
    sink: Sink
    router: Router
    media_enricher: MediaEnricher | None = None
    max_workers: int = 8

    def run(self) -> tuple[Decision, ...]:
        messages = self.source.load()
        assembler = ContextAssembler(self.store, self.store, self.store, self.store)

        def _enrich(message: NormalizedMessage) -> tuple[NormalizedMessage, bool]:
            return enrich_message(message, self.store, self.media_enricher)

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            enriched = list(executor.map(_enrich, messages))

        contexts = [
            replace(assembler.build(message), enrichment_degraded=degraded) for message, degraded in enriched
        ]

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            traces = list(executor.map(self.router.decide, contexts))

        decisions = tuple(trace.decision for trace in traces)
        self.sink.write(decisions)
        return decisions
