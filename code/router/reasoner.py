"""T3: one Claude call per message, judging action, message_type, reason, and
evidence together -- they're coupled, since message_type constrains what a
defensible action looks like (a "scam" is never a notify, a "greeting" is rarely
urgent). claude-sonnet-4-6, temperature 0.

Structured outputs (`output_config.format`) aren't documented as supported on this
model, so this asks for strict JSON via the prompt instead, parses and validates
it against the taxonomy and the retrieved evidence-candidate set, and allows
exactly one repair retry (re-sent with the validation error) before abstaining --
arbitration.py then falls back to T1's verdict or a plain digest.

Disk-cached under `cache_dir`, so re-running `route` or `eval` never re-spends
tokens on a message it already judged. The cache key is a hash of the full
request payload (model + system prompt + the exact user prompt sent) -- not
message_id alone -- so any change to prompt-building (new context fields,
different evidence, enriched media text replacing raw, feature-extraction
changes, ...) invalidates stale entries automatically instead of silently
reusing a verdict that was judged on different input. (message_id is folded into
the hash too, purely for extra collision-safety -- it does not weaken the
above.) Safe to call from multiple threads (see router/pipeline.py for the
concurrent pool): each call only touches its own cache file.

SYSTEM_PROMPT (loaded from prompts/t3_system.md) has an evidence-citation
instruction that's deliberately the pre-tightening form ("at most 2"), not the
stricter "cite one by default" wording -- see router/evidence.py's
_SECOND_CANDIDATE_MARGIN comment for why: a 4-way isolation
(scripts/isolate_experiment.py) found the stricter instruction, combined with
the reworded event/urgent type boundary in that same file, cost more action
accuracy than either change alone, and action accuracy outranks
evidence-citation precision in this system's scoring. The type boundary
rewrite is kept; the evidence instruction is not.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import anthropic

from router.core.enums import ACTION_VALUES, MESSAGE_TYPE_VALUES, Action, MessageType, Tier
from router.core.context import RoutingContext
from router.core.envelope import Verdict
from router.evidence import EvidenceCandidate
from router.features import Features
from router.llm_client import call_model
from router.prompts import load_text, render_dossier

_JSON_FENCE_PATTERN = re.compile(r"^```(?:json)?\s*|\s*```\s*$", re.MULTILINE)

SYSTEM_PROMPT = load_text("t3_system.md")

REPAIR_INSTRUCTION = (
    "Your previous response could not be parsed or did not match the required "
    "shape. Error: {error}\n\nRespond again with ONLY the corrected JSON object, "
    "no markdown fences, no commentary."
)


@dataclass
class Reasoner:
    client: anthropic.Anthropic
    cache_dir: Path
    model: str = "claude-sonnet-4-6"
    max_tokens: int = 512
    timeout_seconds: float = 30.0
    max_retries: int = 2

    def __post_init__(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def reason(
        self,
        context: RoutingContext,
        features: Features,
        evidence: tuple[EvidenceCandidate, ...],
    ) -> Verdict | None:
        user_prompt = _build_user_prompt(context, features, evidence)
        cache_key = _cache_key(context.message.message_id, self.model, user_prompt)

        cached = self._read_cache(cache_key)
        if cached is not None:
            return cached

        candidate_ids = {c.message_id for c in evidence}
        messages: list[dict] = [{"role": "user", "content": user_prompt}]

        raw_text, error = self._call_model(messages)
        verdict: Verdict | None = None
        if raw_text is not None:
            verdict, error = _parse_and_validate(raw_text, candidate_ids)

        if verdict is None and raw_text is not None:
            messages.append({"role": "assistant", "content": raw_text})
            messages.append({"role": "user", "content": REPAIR_INSTRUCTION.format(error=error)})
            raw_text2, _ = self._call_model(messages)
            if raw_text2 is not None:
                verdict, _ = _parse_and_validate(raw_text2, candidate_ids)

        if verdict is not None:
            self._write_cache(cache_key, context.message.message_id, verdict)
        return verdict

    def _call_model(self, messages: list[dict]) -> tuple[str | None, str | None]:
        return call_model(
            self.client,
            model=self.model,
            system=SYSTEM_PROMPT,
            messages=messages,
            max_tokens=self.max_tokens,
            timeout_seconds=self.timeout_seconds,
            max_retries=self.max_retries,
        )

    def _cache_path(self, cache_key: str) -> Path:
        return self.cache_dir / f"{cache_key}.json"

    def _read_cache(self, cache_key: str) -> Verdict | None:
        path = self._cache_path(cache_key)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return Verdict(
                action=Action(data["action"]),
                message_type=MessageType(data["message_type"]),
                reason=data["reason"],
                confidence=data.get("confidence"),
                evidence_message_ids=tuple(data["evidence_message_ids"]),
                tier=Tier(data["tier"]) if data.get("tier") else None,
            )
        except (json.JSONDecodeError, KeyError, ValueError):
            return None

    def _write_cache(self, cache_key: str, message_id: str, verdict: Verdict) -> None:
        data = {
            "message_id": message_id,  # not part of the key -- kept for humans browsing the cache dir
            "action": verdict.action.value if verdict.action else None,
            "message_type": verdict.message_type.value if verdict.message_type else None,
            "reason": verdict.reason,
            "confidence": verdict.confidence,
            "evidence_message_ids": list(verdict.evidence_message_ids or ()),
            "tier": verdict.tier.value if verdict.tier else None,
        }
        self._cache_path(cache_key).write_text(json.dumps(data), encoding="utf-8")


def _cache_key(message_id: str, model: str, user_prompt: str) -> str:
    """Hash of the full request payload (system prompt is a module-level constant,
    so it's included implicitly by identity -- SYSTEM_PROMPT changing is a code
    change, not a per-message variable). message_id is folded in too, purely for
    collision-safety; it is not sufficient on its own to determine the key."""
    payload = "\x1e".join((message_id, model, SYSTEM_PROMPT, user_prompt))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _parse_and_validate(raw_text: str, candidate_ids: set[str]) -> tuple[Verdict | None, str | None]:
    cleaned = _JSON_FENCE_PATTERN.sub("", raw_text).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return None, f"invalid JSON: {exc}"

    if not isinstance(data, dict):
        return None, "top-level JSON value must be an object"

    action_raw = data.get("action")
    message_type_raw = data.get("message_type")
    reason = data.get("reason")
    evidence_raw = data.get("evidence_message_ids")

    if action_raw not in ACTION_VALUES:
        return None, f"action {action_raw!r} not in {sorted(ACTION_VALUES)}"
    if message_type_raw not in MESSAGE_TYPE_VALUES:
        return None, f"message_type {message_type_raw!r} not in {sorted(MESSAGE_TYPE_VALUES)}"
    if not isinstance(reason, str) or not (5 <= len(reason.split()) <= 30):
        return None, "reason must be a string of roughly 10-20 words"
    if not isinstance(evidence_raw, list) or not all(isinstance(e, str) for e in evidence_raw):
        return None, "evidence_message_ids must be a list of strings"

    evidence_ids = tuple(e for e in evidence_raw if e in candidate_ids)[:2]

    return (
        Verdict(
            action=Action(action_raw),
            message_type=MessageType(message_type_raw),
            reason=reason.strip(),
            confidence=None,
            evidence_message_ids=evidence_ids,
            tier=Tier.MODEL,
        ),
        None,
    )


def _build_user_prompt(
    context: RoutingContext, features: Features, evidence: tuple[EvidenceCandidate, ...]
) -> str:
    return render_dossier(
        message=context.message,
        recipient=context.recipient,
        business=context.business,
        relationship=context.relationship,
        sender=context.sender,
        group=context.group,
        membership=context.membership,
        sender_membership=context.sender_membership,
        features=features,
        evidence=evidence,
    )
