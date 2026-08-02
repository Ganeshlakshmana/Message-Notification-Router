"""One-off measurement script: isolates the two changes from the last round (evidence
citation restraint vs. the event/urgent purpose-test rewrite) that landed together, so
the action-accuracy regression can be attributed to one, the other, or both.

Does NOT modify router/reasoner.py or router/evidence.py on disk -- it monkeypatches
the module-level SYSTEM_PROMPT / _SECOND_CANDIDATE_MARGIN in memory for the duration of
each run, in this process only. The shipped code is untouched; this is measurement, not
a change.

Runs four configurations against sample_messages.csv, full tier:
  A) evidence fix only   -- new evidence-citation prompt + tight margin (0.02), OLD event/urgent prompt
  B) type fix only       -- new event/urgent purpose-test prompt, OLD evidence-citation prompt + margin (0.1)
  C) both (current code) -- exactly what's shipped, unmodified
  D) both, merged        -- same semantics as C, but the evidence-citation instruction
                             and the type-boundary guidance are one coherent block
                             instead of two separate sections, tightened to reduce
                             prompt bloat -- tests whether C's regression was the two
                             instruction blocks competing for attention rather than
                             either fix's content.

Runnable standalone:
    python scripts/isolate_experiment.py
"""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import router.evidence as evidence_module
import router.reasoner as reasoner_module
from eval.harness import evaluate
from run import _build_client, _build_media_enricher, _build_router

OLD_EVIDENCE_BLOCK = (
    'evidence_message_ids must be chosen only from the candidate IDs listed under '
    '"Evidence candidates" in the user message -- at most 2, or an empty array if none '
    'of them are genuinely useful for this decision. Only use message_type "unknown" '
    'when the message is genuinely indeterminate; prefer a specific category whenever '
    'the content and context support one.'
)

OLD_EVENT_BLOCK = (
    '- event vs urgent: event is a schedule, logistics, or plan change, even when '
    "it's time-sensitive (a bus leaving early, a meeting moved up). Reserve urgent "
    'for content that itself demands the recipient act right now -- a safety issue, '
    'a hard deadline with real consequences. A schedule change alone is event, not '
    "urgent, unless the message's own framing makes it a demand for immediate "
    'action.'
)

OLD_MARGIN = 0.1
NEW_MARGIN = 0.02

# Same semantic content as C's evidence-citation paragraph + "Type boundaries"
# section, merged into one block and tightened: no separate header, no "use these
# to break close calls, not as a checklist" framing sentence, redundant examples
# trimmed. Every rule from C survives -- cite-one-by-default, second-only-if-
# insufficient, promotion incl. peer-to-peer, business_update non-selling,
# spam-vs-scam, event's purpose test, urgent's immediate-action test (including
# "urgent wins" when a message is both), forward-vs-greeting, and the
# prefer-a-specific-category-over-unknown guidance -- just reorganized as one
# continuous decision-guidance block instead of two visually and structurally
# separate instruction sections.
MERGED_BLOCK_D = (
    'evidence_message_ids must be chosen only from the candidate IDs listed under '
    '"Evidence candidates" in the user message. Cite one -- the strongest candidate '
    "-- by default; add a second only if the first alone can't justify the decision. "
    "Cite none if nothing is useful. Never more than two.\n\n"
    "message_type, when it's a close call, follow these tests: promotion is selling "
    "or marketing -- a business campaign and a peer-to-peer/marketplace listing count "
    "equally. business_update is a brand's non-selling notice (service advisory, "
    "order/delivery status, feedback request); not promotion unless it asks the "
    "recipient to buy, redeem, or spend. spam is unwanted bulk contact with no fraud "
    "intent; scam is fraud intent specifically (impersonation, phishing, fake prizes, "
    "payment lures) -- annoying or repetitive alone is spam, not scam. event applies a "
    "purpose test: the schedule or logistics change must BE the point of the message, "
    "not merely mentioned while the message is really about something else. urgent is "
    "decided by whether the content demands the recipient act right now, not by how "
    "time-sensitive it sounds -- a schedule change that also demands action before a "
    "deadline is urgent, not event. forward is passed along with no personal framing; "
    "a forwarded well-wish is greeting, not forward -- content decides the type, "
    "delivery mechanism doesn't. Use \"unknown\" only when the message is genuinely "
    "indeterminate; prefer a specific category whenever the content and context "
    "support one."
)


def _extract(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start)
    return text[start:end]


def _build_variants() -> dict[str, str]:
    current = reasoner_module.SYSTEM_PROMPT  # config C, as shipped -- untouched

    new_evidence_block = _extract(current, "evidence_message_ids must be chosen only", "\n\nType boundaries")
    new_event_block = _extract(current, "- event: apply a purpose test.", "\n- forward: a chain")

    prompt_a = current.replace(new_event_block, OLD_EVENT_BLOCK)
    prompt_b = current.replace(new_evidence_block, OLD_EVIDENCE_BLOCK)

    ev_start = current.index("evidence_message_ids must be chosen only")
    prompt_d = current[:ev_start] + MERGED_BLOCK_D

    assert prompt_a != current and OLD_EVENT_BLOCK in prompt_a and new_event_block not in prompt_a
    assert prompt_b != current and OLD_EVIDENCE_BLOCK in prompt_b and new_evidence_block not in prompt_b
    assert prompt_d != current and "Type boundaries" not in prompt_d

    return {"A": prompt_a, "B": prompt_b, "C": current, "D": prompt_d}


def main() -> int:
    data_dir = Path(__file__).resolve().parent.parent.parent / "dataset"
    prompts = _build_variants()
    margins = {"A": NEW_MARGIN, "B": OLD_MARGIN, "C": NEW_MARGIN, "D": NEW_MARGIN}
    labels = {
        "A": "evidence fix only, old type prompt",
        "B": "type fix only, old evidence settings",
        "C": "both (current shipped state)",
        "D": "both, merged into one tightened block",
    }

    client = _build_client()
    media_enricher = _build_media_enricher(client, enable=True)

    original_prompt = reasoner_module.SYSTEM_PROMPT
    original_margin = evidence_module._SECOND_CANDIDATE_MARGIN

    results = {}
    try:
        for config in ("A", "B", "C", "D"):
            reasoner_module.SYSTEM_PROMPT = prompts[config]
            evidence_module._SECOND_CANDIDATE_MARGIN = margins[config]

            router = _build_router(client, enable_t3=True)
            report = evaluate(data_dir, router=router, label=labels[config], media_enricher=media_enricher)
            results[config] = report
    finally:
        reasoner_module.SYSTEM_PROMPT = original_prompt
        evidence_module._SECOND_CANDIDATE_MARGIN = original_margin

    print(f"{'config':<8}{'action_acc':>12}{'regret':>10}{'type_acc':>10}{'evid_exact':>12}{'notify->mute':>14}")
    for config in ("A", "B", "C", "D"):
        r = results[config]
        n2m = r.action_confusion["notify"]["mute"]
        evid = r.evidence_gold_agreement.exact_match_rate if r.evidence_gold_agreement else 0.0
        print(
            f"{config:<8}{r.action_accuracy:>11.1%} {r.mean_regret:>9.3f} "
            f"{r.message_type_accuracy:>9.1%} {evid:>11.1%} {n2m:>14}"
        )
        print(f"         ({labels[config]})")

    return 0


if __name__ == "__main__":
    sys.exit(main())
