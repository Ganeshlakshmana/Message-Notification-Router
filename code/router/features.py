"""Deterministic features computed from a RoutingContext -- no model calls, no
randomness. Every field stays None when the underlying data is absent; a null is
never coerced to 0 or False, since "we don't know" and "we know it's zero/false"
mean different things to the tiers that read these (see core/models.py's
RelationshipStatus for the canonical example of this rule).

Five tiers, one dataclass each, combined into `Features`:
  relationship -- group role, admin status, mute state, direct mention, first contact
  engagement   -- this recipient's open/reply/dismiss/mute/report rates with this
                   specific counterparty (business/group/sender), from message_events.csv
  business     -- the three-state user_business_history relationship, verification,
                   account age, reports
  temporal     -- quiet hours, notification load vs this user's own baseline, recency
  content      -- lexicon-based urgency/payment/credential/promo/chain-forward/scam/
                   phishing/lookalike-domain/unsubscribe-footer/de-escalation signals,
                   plus forwarded_count
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path

import yaml

from router.core.context import RoutingContext
from router.core.envelope import NormalizedMessage
from router.core.models import BusinessProfile, RelationshipStatus

_MENTION_PATTERN = re.compile(r"@\S+")
_WORD_PATTERN = re.compile(r"[a-z0-9']+")
_CHAIN_FORWARD_COUNT_THRESHOLD = 5


# ---- scam_patterns.yaml ----


@dataclass(frozen=True, slots=True)
class ScamPatterns:
    scam_keywords: tuple[str, ...]
    phishing_keywords: tuple[str, ...]
    credential_request_keywords: tuple[str, ...]
    payment_lure_keywords: tuple[str, ...]
    urgency_keywords: tuple[str, ...]
    promo_keywords: tuple[str, ...]
    chain_forward_phrases: tuple[str, ...]
    lookalike_suspicious_tlds: tuple[str, ...]
    lookalike_brand_keywords: tuple[str, ...]
    unsubscribe_keywords: tuple[str, ...]
    de_escalation_keywords: tuple[str, ...]
    negative_evidence_low_report_threshold: int
    negative_evidence_legitimate_shorteners: tuple[str, ...]


def load_scam_patterns(path: Path) -> ScamPatterns:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    lookalike = data.get("lookalike_domain", {})
    negative_evidence = data.get("negative_evidence", {})
    return ScamPatterns(
        scam_keywords=tuple(data.get("scam_keywords", [])),
        phishing_keywords=tuple(data.get("phishing_keywords", [])),
        credential_request_keywords=tuple(data.get("credential_request_keywords", [])),
        payment_lure_keywords=tuple(data.get("payment_lure_keywords", [])),
        urgency_keywords=tuple(data.get("urgency_keywords", [])),
        promo_keywords=tuple(data.get("promo_keywords", [])),
        chain_forward_phrases=tuple(data.get("chain_forward_phrases", [])),
        lookalike_suspicious_tlds=tuple(lookalike.get("suspicious_tlds", [])),
        lookalike_brand_keywords=tuple(lookalike.get("brand_keywords", [])),
        negative_evidence_low_report_threshold=int(negative_evidence.get("low_report_threshold", 10)),
        negative_evidence_legitimate_shorteners=tuple(negative_evidence.get("legitimate_shortener_domains", [])),
        unsubscribe_keywords=tuple(data.get("unsubscribe_keywords", [])),
        de_escalation_keywords=tuple(data.get("de_escalation_keywords", [])),
    )


# ---- feature tiers ----


@dataclass(frozen=True, slots=True)
class RelationshipFeatures:
    recipient_group_role: str | None  # this recipient's own role, if a group message
    sender_group_role: str | None  # the sender's role in the same group
    sender_is_group_admin: bool | None
    group_muted_by_recipient: bool | None
    direct_mention: bool  # "@" token present in message text (WhatsApp mention convention)
    first_contact: bool  # no prior message in history from this counterparty


@dataclass(frozen=True, slots=True)
class EngagementFeatures:
    history_count: int
    open_rate: float | None
    reply_rate: float | None
    dismiss_rate: float | None
    mute_rate: float | None
    report_rate: float | None
    avg_reaction_time_minutes: float | None


@dataclass(frozen=True, slots=True)
class BusinessFeatures:
    """Deliberately excludes domain_used_by_sender: this dataclass gets rendered
    into T3's prompt (see reasoner.py's "Deterministic features" section), and
    that field is T0-only plumbing for the negative-evidence guard's shortener
    check (tiers.py reads it off RoutingContext.business directly instead).
    Adding it here once made it visible to T3 for every business-context
    message, not just T0-relevant ones, and measurably flipped unrelated
    borderline verdicts -- keep T0's inputs out of what T3 sees."""

    relationship_status: RelationshipStatus | None
    allows_promotions: bool | None
    verified: bool | None
    account_age_days: int | None
    user_reports_30d: int | None


@dataclass(frozen=True, slots=True)
class TemporalFeatures:
    in_quiet_hours: bool | None
    notification_load_ratio: float | None  # today's notifications_sent / this user's own mean
    recency_minutes_since_last_from_counterparty: float | None


@dataclass(frozen=True, slots=True)
class ContentFeatures:
    urgency_signal: bool
    payment_signal: bool
    credential_request_signal: bool
    promo_signal: bool
    chain_forward_signal: bool
    scam_signal: bool
    phishing_signal: bool
    lookalike_domain_signal: bool | None  # None when there's no business to check
    forwarded_count: int
    unsubscribe_footer_signal: bool  # legitimate bulk-marketing convention; T0 negative evidence
    de_escalation_signal: bool  # sender explicitly says this isn't urgent; T1 notify suppressor


@dataclass(frozen=True, slots=True)
class Features:
    relationship: RelationshipFeatures
    engagement: EngagementFeatures
    business: BusinessFeatures
    temporal: TemporalFeatures
    content: ContentFeatures


def extract_features(context: RoutingContext, patterns: ScamPatterns) -> Features:
    message = context.message
    text_raw = message.message_text.raw if message.message_text is not None else None
    text_lower = text_raw.lower() if text_raw else ""

    counterparty_history = tuple(m for m in context.history if counterparty_matches(m, message))

    relationship = RelationshipFeatures(
        recipient_group_role=context.membership.role if context.membership else None,
        sender_group_role=context.sender_membership.role if context.sender_membership else None,
        sender_is_group_admin=(context.sender_membership.role == "admin") if context.sender_membership else None,
        group_muted_by_recipient=context.membership.group_muted_by_user if context.membership else None,
        direct_mention=bool(_MENTION_PATTERN.search(text_raw)) if text_raw else False,
        first_contact=len(counterparty_history) == 0,
    )

    engagement = _extract_engagement(context, counterparty_history)

    business = BusinessFeatures(
        relationship_status=context.relationship.status if context.relationship else None,
        allows_promotions=(
            context.relationship.record.allows_promotions
            if context.relationship and context.relationship.record
            else None
        ),
        verified=context.business.verified if context.business else None,
        account_age_days=context.business.account_age_days if context.business else None,
        user_reports_30d=context.business.user_reports_30d if context.business else None,
    )

    temporal = _extract_temporal(context, counterparty_history)

    content = ContentFeatures(
        urgency_signal=_contains_any(text_lower, patterns.urgency_keywords),
        payment_signal=_contains_any(text_lower, patterns.payment_lure_keywords),
        credential_request_signal=_contains_any(text_lower, patterns.credential_request_keywords),
        promo_signal=_contains_any(text_lower, patterns.promo_keywords),
        chain_forward_signal=(
            _contains_any(text_lower, patterns.chain_forward_phrases)
            or message.forwarded_count >= _CHAIN_FORWARD_COUNT_THRESHOLD
        ),
        scam_signal=_contains_any(text_lower, patterns.scam_keywords),
        phishing_signal=_contains_any(text_lower, patterns.phishing_keywords),
        lookalike_domain_signal=_lookalike_domain_signal(context.business, patterns),
        forwarded_count=message.forwarded_count,
        unsubscribe_footer_signal=_contains_any(text_lower, patterns.unsubscribe_keywords),
        de_escalation_signal=_contains_any(text_lower, patterns.de_escalation_keywords),
    )

    return Features(relationship=relationship, engagement=engagement, business=business, temporal=temporal, content=content)


def counterparty_matches(historical: NormalizedMessage, message: NormalizedMessage) -> bool:
    """Same business/group/sender as `message` -- public because evidence.py's
    retrieve_evidence() anchors retrieval to this exact definition of
    "counterparty" before ranking candidates, so the two can't drift apart."""
    if message.business_id is not None:
        return historical.business_id == message.business_id
    if message.group_id is not None:
        return historical.group_id == message.group_id
    if message.sender_user_id is not None:
        return historical.sender_user_id == message.sender_user_id
    return False


def _extract_engagement(
    context: RoutingContext, counterparty_history: tuple[NormalizedMessage, ...]
) -> EngagementFeatures:
    if not counterparty_history:
        return EngagementFeatures(
            history_count=0,
            open_rate=None,
            reply_rate=None,
            dismiss_rate=None,
            mute_rate=None,
            report_rate=None,
            avg_reaction_time_minutes=None,
        )

    events = [
        context.events_by_message_id[m.message_id]
        for m in counterparty_history
        if m.message_id in context.events_by_message_id
    ]
    if not events:
        return EngagementFeatures(
            history_count=len(counterparty_history),
            open_rate=None,
            reply_rate=None,
            dismiss_rate=None,
            mute_rate=None,
            report_rate=None,
            avg_reaction_time_minutes=None,
        )

    n = len(events)
    reaction_times = [e.reaction_time_minutes for e in events if e.reaction_time_minutes is not None]
    return EngagementFeatures(
        history_count=len(counterparty_history),
        open_rate=sum(e.message_opened for e in events) / n,
        reply_rate=sum(e.message_replied for e in events) / n,
        dismiss_rate=sum(e.notification_dismissed for e in events) / n,
        mute_rate=sum(e.muted_after_message for e in events) / n,
        report_rate=sum(e.message_reported for e in events) / n,
        avg_reaction_time_minutes=(sum(reaction_times) / len(reaction_times)) if reaction_times else None,
    )


def _extract_temporal(
    context: RoutingContext, counterparty_history: tuple[NormalizedMessage, ...]
) -> TemporalFeatures:
    message = context.message

    in_quiet_hours = None
    if context.recipient is not None:
        in_quiet_hours = _in_dnd_window(context.recipient.do_not_disturb_window, message.created_at.time())

    today = message.created_at.date().isoformat()
    todays_summary = next((s for s in context.daily_summaries if s.date == today), None)
    load_ratio = None
    if todays_summary is not None and context.daily_summaries:
        counts = [s.notifications_sent for s in context.daily_summaries]
        mean = sum(counts) / len(counts)
        if mean > 0:
            load_ratio = todays_summary.notifications_sent / mean

    prior = [m for m in counterparty_history if m.created_at < message.created_at]
    recency_minutes = None
    if prior:
        most_recent = max(m.created_at for m in prior)
        recency_minutes = (message.created_at - most_recent).total_seconds() / 60

    return TemporalFeatures(
        in_quiet_hours=in_quiet_hours,
        notification_load_ratio=load_ratio,
        recency_minutes_since_last_from_counterparty=recency_minutes,
    )


def _in_dnd_window(window: str, moment: time) -> bool | None:
    try:
        start_str, end_str = window.split("-")
        start = datetime.strptime(start_str, "%H:%M").time()
        end = datetime.strptime(end_str, "%H:%M").time()
    except ValueError:
        return None
    if start <= end:
        return start <= moment < end
    return moment >= start or moment < end  # window wraps past midnight


def _contains_any(text_lower: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text_lower for keyword in keywords)


def _lookalike_domain_signal(business: BusinessProfile | None, patterns: ScamPatterns) -> bool | None:
    if business is None:
        return None
    official = business.official_domain
    used = business.domain_used_by_sender

    if official and used and official.lower() != used.lower():
        return True

    if used:
        used_lower = used.lower()
        if any(used_lower.endswith(tld) for tld in patterns.lookalike_suspicious_tlds):
            return True
        official_lower = (official or "").lower()
        if any(brand in used_lower and brand not in official_lower for brand in patterns.lookalike_brand_keywords):
            return True

    if official or used:
        return False
    return None
