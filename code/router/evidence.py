"""Retrieves and ranks historical-message evidence candidates for one message, from
this recipient's own history only. Rank = topical similarity * outcome salience --
a historical message the recipient dismissed, got muted after, or reported is much
stronger evidence than one merely opened, regardless of which way the final action
goes; salience measures how much signal an outcome carries, not its direction. T3
reads the outcome text and decides what it implies for this decision.

Hard filters, applied before scoring: the candidate must be owned by this
recipient (context.history already guarantees this, since it comes from
HistoryStore.get_for_user, but it's re-checked here as defense in depth), its ID
must be in the message_XXXX namespace matching the same pattern the submission
validator checks, and it must share this message's counterparty (same
business/group/sender, per features.counterparty_matches) -- retrieval ranks
within that set, never across the recipient's whole history, so a textually
similar message from an unrelated sender can't outcompete a weaker match from the
right one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from router.core.context import RoutingContext
from router.core.envelope import NormalizedMessage
from router.core.models import MessageEvent
from router.features import counterparty_matches
from router.media import strip_enrichment_labels

EVIDENCE_ID_PATTERN = re.compile(r"^message_\d+$")
_WORD_PATTERN = re.compile(r"[a-z0-9']+")
_MAX_CANDIDATES = 2
_MIN_SCORE = 0.3

# A second candidate is only kept alongside the top one if it scores within this
# margin of it. Deliberately loose (0.1, not the 0.02 tried and reverted -- see
# below): "also plausible" is enough to offer a second candidate to T3; T3's own
# prompt instruction ("cite one by default, a second only if the first is
# insufficient") is what does the precision work, not a tight retrieval margin.
#
# History, so this isn't re-litigated blind: tightening this to 0.02 alongside a
# stricter evidence-citation prompt instruction and a reworded event/urgent type
# boundary (both landed the same round) raised evidence exact-match 3.3%->16.7%
# but dropped action accuracy 93.3%->90.0%. A 4-way isolation (A: tight-margin
# alone, B: type-rewrite alone, C: both, D: both merged into one tightened prompt
# block, to test whether two separate instruction sections were competing for
# attention) found A and B tied on action accuracy/regret -- so the regression
# was an interaction between the two prompt changes, not either alone -- and D
# (the merge) made action accuracy *worse* (86.7%), not better. Per the decision
# rule that action accuracy (weighted up to 5x per error) outranks evidence
# exact-match, B won: keep the type-boundary rewrite, revert this margin and the
# evidence-citation instruction below to their pre-tightening form.
_SECOND_CANDIDATE_MARGIN = 0.1

# Same bar retrieve_evidence() uses to admit a candidate, exposed for the eval
# harness's evidence-precision check (code/eval/metrics.py) so "topically related"
# means exactly what the retriever itself already trusts -- not a second, drifting
# definition.
TOPICAL_RELEVANCE_THRESHOLD = _MIN_SCORE


@dataclass(frozen=True, slots=True)
class EvidenceCandidate:
    message_id: str
    outcome: str
    score: float


def retrieve_evidence(context: RoutingContext) -> tuple[EvidenceCandidate, ...]:
    message = context.message
    scored: list[EvidenceCandidate] = []

    for historical in context.history:
        if historical.user_id != message.user_id:
            continue
        if not EVIDENCE_ID_PATTERN.match(historical.message_id):
            continue
        if not counterparty_matches(historical, message):
            continue

        similarity = _similarity(historical, message)
        event = context.events_by_message_id.get(historical.message_id)
        salience, outcome = _salience(event)
        score = similarity * salience
        if score >= _MIN_SCORE:
            scored.append(EvidenceCandidate(message_id=historical.message_id, outcome=outcome, score=score))

    scored.sort(key=lambda c: c.score, reverse=True)
    if not scored:
        return ()
    if len(scored) > 1 and scored[1].score >= scored[0].score - _SECOND_CANDIDATE_MARGIN:
        return tuple(scored[:_MAX_CANDIDATES])
    return (scored[0],)


def topical_relevance(candidate: NormalizedMessage, message: NormalizedMessage) -> float:
    """Public wrapper around the same scoring retrieve_evidence() uses to rank
    candidates -- for the eval harness, not the routing path."""
    return _similarity(candidate, message)


def _similarity(historical: NormalizedMessage, message: NormalizedMessage) -> float:
    score = 0.0
    if message.business_id is not None and historical.business_id == message.business_id:
        score += 0.5
    elif message.group_id is not None and historical.group_id == message.group_id:
        score += 0.5
    elif message.sender_user_id is not None and historical.sender_user_id == message.sender_user_id:
        score += 0.5

    a = _tokens(strip_enrichment_labels(message.message_text.raw) if message.message_text else "")
    b = _tokens(strip_enrichment_labels(historical.message_text.raw) if historical.message_text else "")
    if a and b:
        overlap = len(a & b) / len(a | b)
        score += 0.5 * overlap
    return min(score, 1.0)


def _tokens(text: str) -> set[str]:
    return set(_WORD_PATTERN.findall(text.lower()))


def _salience(event: MessageEvent | None) -> tuple[float, str]:
    if event is None:
        return 0.2, "no recorded reaction"
    if event.message_reported:
        return 1.0, "reported"
    if event.muted_after_message:
        return 0.9, "muted after this message"
    if event.notification_dismissed and not event.message_opened:
        return 0.7, "dismissed without opening"
    if event.message_replied:
        return 0.5, "replied"
    if event.message_opened:
        return 0.4, "opened, no reply"
    return 0.2, "no recorded reaction"
