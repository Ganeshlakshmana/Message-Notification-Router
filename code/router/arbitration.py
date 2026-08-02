"""Merges T0 -> T1 -> T3 into a final Decision. Implements the Router protocol
(core/context.py), so an Arbitrator instance is what gets wired into Pipeline.

Precedence, in order:
  1. T0 fires -> its verdict wins outright, confidence 0.90. Nothing overrides it.
  2. T3 succeeds -> T3's judgment (action + message_type + reason + evidence,
     judged together) is the decision, confidence 0.85. T1's verdict, if any, was
     only ever a fallback for when T3 fails -- it is not merged against a
     successful T3 result. The one exception: if message_type resolves to scam or
     spam, action is forced to mute regardless of what T3 said, as a consistency
     guard.
  3. T3 abstains but T1 fired -> use T1's action, confidence 0.88, message_type
     unknown (T1 never judges type).
  4. Neither fired -> digest, confidence 0.78, message_type unknown. Uncertainty
     always resolves to digest, never notify or mute.

`enable_t3=False` skips the reasoner call entirely (evidence retrieval too, since
its only consumer is T3) -- this is the T0+T1-only rules baseline the eval harness
uses to isolate what T3 adds. `reasoner` may be None in that mode, since no API key
or network access is needed to run rules-only.

If `context.enrichment_degraded` is set (router/media.py couldn't analyse this
message's image/voice attachment), the final confidence is capped at 0.80
regardless of which tier produced it, and the cap's application is recorded on
the returned Trace -- nothing should sound confident about content the router
couldn't actually see.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from router.core.enums import Action, MessageType, Tier
from router.core.context import RoutingContext
from router.core.envelope import Decision, Trace, Verdict
from router.evidence import retrieve_evidence
from router.features import ScamPatterns, extract_features
from router.reasoner import Reasoner
from router.tiers import evaluate_t0_safety, evaluate_t1_state

CONFIDENCE_BY_TIER = {
    Tier.SAFETY: 0.90,
    Tier.RULE: 0.88,
    Tier.MODEL: 0.85,
    Tier.FALLBACK: 0.78,
}

DEGRADED_MEDIA_CONFIDENCE_CAP = 0.80

FALLBACK_REASON = "No tier produced a confident verdict, so the message is routed to digest by default."


@dataclass
class Arbitrator:
    reasoner: Reasoner | None
    scam_patterns: ScamPatterns
    enable_t3: bool = True

    def decide(self, context: RoutingContext) -> Trace:
        features = extract_features(context, self.scam_patterns)

        t0 = evaluate_t0_safety(context, features, self.scam_patterns)
        if t0 is not None:
            decision = _to_decision(context.message.message_id, t0, Tier.SAFETY)
            return self._finish(context, (t0,), decision)

        verdicts: list[Verdict] = []
        t1 = evaluate_t1_state(context, features)
        if t1 is not None:
            verdicts.append(t1)

        t3 = None
        if self.enable_t3 and self.reasoner is not None:
            evidence = retrieve_evidence(context)
            t3 = self.reasoner.reason(context, features, evidence)
        if t3 is not None:
            verdicts.append(t3)
            action = t3.action
            if t3.message_type in (MessageType.SCAM, MessageType.SPAM):
                action = Action.MUTE
            decision = Decision(
                message_id=context.message.message_id,
                action=action,
                message_type=t3.message_type,
                reason=t3.reason,
                confidence=CONFIDENCE_BY_TIER[Tier.MODEL],
                evidence_message_ids=t3.evidence_message_ids or (),
            )
            return self._finish(context, tuple(verdicts), decision)

        if t1 is not None:
            decision = _to_decision(context.message.message_id, t1, Tier.RULE)
            return self._finish(context, tuple(verdicts), decision)

        fallback = Verdict(
            action=Action.DIGEST,
            message_type=MessageType.UNKNOWN,
            reason=FALLBACK_REASON,
            confidence=None,
            evidence_message_ids=(),
            tier=Tier.FALLBACK,
        )
        verdicts.append(fallback)
        decision = _to_decision(context.message.message_id, fallback, Tier.FALLBACK)
        return self._finish(context, tuple(verdicts), decision)

    @staticmethod
    def _finish(context: RoutingContext, verdicts: tuple[Verdict, ...], decision: Decision) -> Trace:
        if context.enrichment_degraded and decision.confidence > DEGRADED_MEDIA_CONFIDENCE_CAP:
            decision = replace(decision, confidence=DEGRADED_MEDIA_CONFIDENCE_CAP)
        return Trace(
            message_id=context.message.message_id,
            verdicts=verdicts,
            decision=decision,
            enrichment_degraded=context.enrichment_degraded,
        )


def _to_decision(message_id: str, verdict: Verdict, tier: Tier) -> Decision:
    return Decision(
        message_id=message_id,
        action=verdict.action,
        message_type=verdict.message_type or MessageType.UNKNOWN,
        reason=verdict.reason or FALLBACK_REASON,
        confidence=CONFIDENCE_BY_TIER[tier],
        evidence_message_ids=verdict.evidence_message_ids or (),
    )
