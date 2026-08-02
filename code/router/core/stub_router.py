"""Placeholder Router: no routing intelligence yet. Exists so the pipeline is
runnable end-to-end and output.csv is always valid, before any rule or model is
implemented."""
from __future__ import annotations

from router.core.context import RoutingContext
from router.core.envelope import Decision, Trace, Verdict
from router.core.enums import Action, MessageType, Tier

REASON = "Skeleton pipeline: routing intelligence is not implemented yet."


class StubRouter:
    def decide(self, context: RoutingContext) -> Trace:
        verdict = Verdict(
            action=Action.DIGEST,
            message_type=MessageType.UNKNOWN,
            reason=REASON,
            confidence=0.5,
            evidence_message_ids=(),
            tier=Tier.FALLBACK,
        )
        decision = Decision(
            message_id=context.message.message_id,
            action=verdict.action,
            message_type=verdict.message_type,
            reason=verdict.reason,
            confidence=verdict.confidence,
            evidence_message_ids=verdict.evidence_message_ids,
        )
        return Trace(
            message_id=context.message.message_id,
            verdicts=(verdict,),
            decision=decision,
        )
