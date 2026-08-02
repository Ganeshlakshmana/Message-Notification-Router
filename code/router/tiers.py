"""T0 (safety, non-overridable) and T1 (deterministic state) rule tiers. Each
function returns a Verdict or None (abstain) -- no guessing, no model call.

T0's mute decisions are enforced as final by arbitration.py -- nothing downstream
can override them. T1 resolves `action` only and deliberately leaves
`message_type` as None; per the spec, message_type is T3's job because it's
coupled to the full message content, which T1 never reads. When T1 fires but T3
later succeeds, T3's judgment is used instead (T1 is a fallback path, not a vote
that competes with T3) -- see arbitration.py for the exact precedence.

T1 checks its six conditions in a fixed priority order and returns the first
match: a previously-reported sender outranks everything else T1 knows, a direct
mention beats a muted conversation (explicit spec requirement -- "A muted family
group can still contain an urgent direct mention"), and a muted conversation is
the lowest-priority signal since it's the only one arguing for anything less than
notify.

T0 signals split into two classes:

  Hard signals fire alone, no corroboration needed: credential_request_signal
  (asking for a password/OTP/CVV/card number is almost never legitimate
  regardless of sender reputation, and a compromised or spoofed "verified"
  account phishing for credentials is a real, common attack) and the
  first-contact payment lure (a payment request from a sender with zero message
  history is unambiguously suspicious on its own).

  Soft signals -- scam_signal, phishing_signal, lookalike_domain_signal,
  payment_signal -- are each individually false-positive-prone: a keyword list
  collides with an unrelated benign message ("security alert" in a building
  notice), a verified business sends through a legitimate link-shortener domain
  that isn't its own, a genuine payment reminder uses urgent phrasing. None of
  those, alone, distinguishes a false positive from real fraud. Two or more of
  them together, independently arrived at, is a much stronger signal than any
  one alone -- see _t0_soft_signal_count(). Below that threshold, T0 abstains;
  the message still gets a full T1/T3 pass, it just doesn't get the
  non-overridable safety-tier mute. This is a demotion, not an exoneration.

T0 negative evidence (_t0_negative_evidence()): even when soft signals
corroborate each other, countervailing evidence can still hold T0 back --
verified status, an established relationship, a low report count, and a known
legitimate messaging-platform shortener domain. All four are platform-side
facts from our own records, not attacker-controlled message content, so none
can be spoofed by writing different message text -- and deliberately not tied
to any one message's content type (marketing vs. transactional vs. survey),
since the same sender reputation is real evidence regardless of what a
particular message happens to be about. Same corroboration principle as the
positive side: at least two of the four, since any one alone (e.g. "verified"
on a compromised account) isn't enough to clear a soft signal either.

The shortener-domain check reads context.business.domain_used_by_sender
directly, not a Features field, deliberately: Features is what gets rendered
into T3's prompt (see reasoner.py's "Deterministic features" section), and this
value has no business being there -- it's T0-only plumbing. Measured: adding it
as a Features field once made it visible in every business-context message's
prompt, not just the ones near a T0 decision, and flipped two unrelated
borderline T3 verdicts on the sample set. Reading it off `context` instead of
`features` keeps T0's inputs from leaking into what T3 sees, with identical T0
behavior.
"""
from __future__ import annotations

from router.core.context import RoutingContext
from router.core.enums import Action, MessageType, Tier
from router.core.envelope import Verdict
from router.core.models import RelationshipStatus
from router.features import Features, ScamPatterns

T0_REASON_CREDENTIAL = "The message asks for credentials or account details, a pattern associated with takeover attempts."
T0_REASON_UNKNOWN_PAYMENT = "The message requests payment from a sender with no prior relationship on file."

_SOFT_SIGNAL_LABELS = {
    "keyword": "scam or phishing language",
    "domain": "a sending domain that doesn't match the business's official one",
    "payment": "payment-lure language",
}

T1_REASON_BLOCKED = "The recipient has previously reported this sender, so further messages from them are muted."
T1_REASON_MENTION = "The sender directly mentions this recipient in the message."
T1_REASON_DEADLINE = "The message carries urgent, time-bound language from an admin or a verified business."
T1_REASON_ADMIN = "The sender is an admin of this group, so their messages carry more weight."
T1_REASON_OPTED_OUT = "The recipient has opted out of promotional messages from this business."
T1_REASON_MUTED = "The recipient has muted this conversation, so the message is held for later."


def evaluate_t0_safety(context: RoutingContext, features: Features, patterns: ScamPatterns) -> Verdict | None:
    content = features.content

    if content.credential_request_signal:
        return _safety_verdict(Action.MUTE, MessageType.SCAM, T0_REASON_CREDENTIAL)

    soft_signal_count = _t0_soft_signal_count(features)
    if soft_signal_count >= 2 and not _t0_negative_evidence(context, features, patterns):
        return _safety_verdict(Action.MUTE, MessageType.SCAM, _t0_soft_signal_reason(features))

    if content.payment_signal and features.relationship.first_contact:
        return _safety_verdict(Action.MUTE, MessageType.SPAM, T0_REASON_UNKNOWN_PAYMENT)
    return None


def _t0_soft_signal_count(features: Features) -> int:
    content = features.content
    return sum(
        (
            bool(content.scam_signal or content.phishing_signal),
            bool(content.lookalike_domain_signal),
            bool(content.payment_signal),
        )
    )


def _t0_soft_signal_reason(features: Features) -> str:
    content = features.content
    present = []
    if content.scam_signal or content.phishing_signal:
        present.append(_SOFT_SIGNAL_LABELS["keyword"])
    if content.lookalike_domain_signal:
        present.append(_SOFT_SIGNAL_LABELS["domain"])
    if content.payment_signal:
        present.append(_SOFT_SIGNAL_LABELS["payment"])
    joined = present[0] if len(present) == 1 else ", ".join(present[:-1]) + f", and {present[-1]}"
    return f"The message combines {joined} -- independent fraud indicators that corroborate each other, so it is muted regardless of sender history."


def _t0_negative_evidence(context: RoutingContext, features: Features, patterns: ScamPatterns) -> bool:
    business = features.business
    if business is None:
        return False
    established = business.relationship_status is not None and business.relationship_status is not RelationshipStatus.ABSENT
    low_reports = (
        business.user_reports_30d is not None
        and business.user_reports_30d <= patterns.negative_evidence_low_report_threshold
    )
    domain_used_by_sender = context.business.domain_used_by_sender if context.business else None
    known_shortener = bool(
        domain_used_by_sender
        and any(
            domain_used_by_sender.lower().endswith(domain)
            for domain in patterns.negative_evidence_legitimate_shorteners
        )
    )
    return sum((bool(business.verified), established, low_reports, known_shortener)) >= 2


def evaluate_t1_state(context: RoutingContext, features: Features) -> Verdict | None:
    relationship = features.relationship
    engagement = features.engagement
    business = features.business
    content = features.content

    if engagement.report_rate is not None and engagement.report_rate > 0:
        return _partial_verdict(Action.MUTE, T1_REASON_BLOCKED)
    if relationship.direct_mention:
        return _partial_verdict(Action.NOTIFY, T1_REASON_MENTION)
    # A stranger's first message never earns an automatic notify from these two
    # heuristic branches (explicit @mention above is exempt -- that's a
    # deliberate, unambiguous signal, not an inference from admin/verified
    # status), and explicit de-escalation language ("nothing urgent", "no rush")
    # suppresses both regardless of contact history.
    if (
        content.urgency_signal
        and not content.de_escalation_signal
        and not relationship.first_contact
        and (relationship.sender_is_group_admin or business.verified)
    ):
        return _partial_verdict(Action.NOTIFY, T1_REASON_DEADLINE)
    if relationship.sender_is_group_admin and not content.de_escalation_signal and not relationship.first_contact:
        return _partial_verdict(Action.NOTIFY, T1_REASON_ADMIN)
    if business.allows_promotions is False and content.promo_signal:
        return _partial_verdict(Action.MUTE, T1_REASON_OPTED_OUT)
    if relationship.group_muted_by_recipient:
        return _partial_verdict(Action.DIGEST, T1_REASON_MUTED)
    return None


def _safety_verdict(action: Action, message_type: MessageType, reason: str) -> Verdict:
    return Verdict(
        action=action,
        message_type=message_type,
        reason=reason,
        confidence=None,
        evidence_message_ids=(),
        tier=Tier.SAFETY,
    )


def _partial_verdict(action: Action, reason: str) -> Verdict:
    """Action resolved; message_type deliberately left None for T3 to fill in."""
    return Verdict(
        action=action,
        message_type=None,
        reason=reason,
        confidence=None,
        evidence_message_ids=None,
        tier=Tier.RULE,
    )
