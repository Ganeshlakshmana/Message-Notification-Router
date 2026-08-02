"""Runs a Router over sample_messages.csv -- the 30 solved examples -- and scores
it against ground truth using every metric in metrics.py. Orchestration only; see
metrics.py for the computations and report.py for formatting.

Runnable via:
    python run.py eval --tiers {rules,full}
"""
from __future__ import annotations

import csv
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from router.adapters._csv_utils import parse_normalized_message
from router.adapters.store.csv_store import CsvStore
from router.core.context import ContextAssembler, Router
from router.core.envelope import NormalizedMessage, Trace
from router.core.enums import Tier
from router.media import MediaEnricher, enrich_message, strip_enrichment_labels

from eval.metrics import (
    ACTIONS,
    MESSAGE_TYPES,
    EvidenceCheck,
    EvidenceGoldAgreement,
    ModalitySlice,
    brier_score,
    check_evidence,
    confusion_matrix,
    expected_calibration_error,
    macro_f1,
    mean_regret,
    parse_gold_evidence_ids,
    reliability_curve,
    score_evidence_against_gold,
    slice_metrics,
)

# Deciding tier is the highest-precedence tier present on the Trace, mirroring
# arbitration.py's own precedence exactly (SAFETY beats MODEL beats RULE beats
# FALLBACK) -- Decision itself carries no tier field, so this is the only way to
# recover which tier actually produced it (confidence isn't reliable once the
# enrichment-degraded cap can flatten several tiers to the same 0.80 value).
_TIER_PRECEDENCE = (Tier.SAFETY, Tier.MODEL, Tier.RULE, Tier.FALLBACK)


def _deciding_tier(trace: Trace) -> Tier:
    present = {v.tier for v in trace.verdicts if v.tier is not None}
    for tier in _TIER_PRECEDENCE:
        if tier in present:
            return tier
    return Tier.FALLBACK


@dataclass(frozen=True, slots=True)
class RowResult:
    """Per-row detail for error inspection -- not used by any aggregate metric,
    only by report.py's error listing. message_text is the *effective* text the
    router judged (enriched, boilerplate-stripped for readability), not the raw
    CSV column, since for voice notes the raw column is always empty."""

    message_id: str
    modality: str
    tier: str
    message_text: str
    action_true: str
    action_pred: str
    type_true: str
    type_pred: str
    confidence: float


@dataclass
class EvalReport:
    label: str
    total: int

    action_accuracy: float
    action_macro_f1: float
    action_confusion: dict[str, dict[str, int]]
    mean_regret: float
    action_distribution: Counter = field(default_factory=Counter)

    message_type_accuracy: float = 0.0
    message_type_confusion: dict[str, dict[str, int]] = field(default_factory=dict)
    unknown_rate: float = 0.0

    evidence_checks: list[EvidenceCheck] = field(default_factory=list)
    evidence_precision: float | None = None
    evidence_gold_agreement: EvidenceGoldAgreement | None = None

    brier_score: float = 0.0
    ece: float = 0.0
    reliability_curve: list[dict] = field(default_factory=list)

    enrichment_degraded_rate: float = 0.0
    by_modality: dict[str, ModalitySlice] = field(default_factory=dict)

    row_results: list[RowResult] = field(default_factory=list)


def _modality_of(row: dict[str, str]) -> str:
    media_type = row.get("media_type", "")
    return media_type if media_type in ("image", "voice") else "text"


def evaluate(
    data_dir: Path,
    router: Router,
    label: str,
    media_enricher: MediaEnricher | None = None,
    max_workers: int = 8,
) -> EvalReport:
    store = CsvStore(data_dir)
    assembler = ContextAssembler(store, store, store, store)

    with (data_dir / "sample_messages.csv").open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    messages = [parse_normalized_message(row) for row in rows]

    def _enrich(message: NormalizedMessage) -> tuple[NormalizedMessage, bool]:
        return enrich_message(message, store, media_enricher)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        enriched = list(executor.map(_enrich, messages))
    enriched_messages = [m for m, _degraded in enriched]
    degraded_flags = [degraded for _m, degraded in enriched]

    contexts = [
        replace(assembler.build(enriched_message), enrichment_degraded=degraded)
        for enriched_message, degraded in enriched
    ]

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        traces = list(executor.map(router.decide, contexts))
    decisions = [trace.decision for trace in traces]

    action_true = [row["action"] for row in rows]
    action_pred = [d.action.value for d in decisions]
    type_true = [row["message_type"] for row in rows]
    type_pred = [d.message_type.value for d in decisions]
    correctness = [t == p for t, p in zip(action_true, action_pred)]
    confidences = [d.confidence for d in decisions]

    evidence_checks_per_row: list[list[EvidenceCheck]] = [
        check_evidence(decision.message_id, message.user_id, list(decision.evidence_message_ids), store, message)
        for message, decision in zip(enriched_messages, decisions)
    ]
    evidence_checks = [c for checks in evidence_checks_per_row for c in checks]

    gold_evidence = [parse_gold_evidence_ids(row["evidence_message_ids"]) for row in rows]
    predicted_evidence = [frozenset(d.evidence_message_ids) for d in decisions]
    evidence_gold_agreement = score_evidence_against_gold(
        [row["message_id"] for row in rows], gold_evidence, predicted_evidence
    )

    curve = reliability_curve(confidences, correctness)
    total = len(rows)

    row_results = [
        RowResult(
            message_id=row["message_id"],
            modality=_modality_of(row),
            tier=_deciding_tier(trace).value,
            message_text=strip_enrichment_labels(message.message_text.raw) if message.message_text else "",
            action_true=at,
            action_pred=ap,
            type_true=tt,
            type_pred=tp,
            confidence=d.confidence,
        )
        for row, message, trace, d, at, ap, tt, tp in zip(
            rows, enriched_messages, traces, decisions, action_true, action_pred, type_true, type_pred
        )
    ]

    modalities = [_modality_of(row) for row in rows]
    by_modality: dict[str, ModalitySlice] = {}
    for modality in ("text", "image", "voice"):
        idxs = [i for i, m in enumerate(modalities) if m == modality]
        if not idxs:
            continue
        core = slice_metrics(
            [action_true[i] for i in idxs],
            [action_pred[i] for i in idxs],
            [type_true[i] for i in idxs],
            [type_pred[i] for i in idxs],
            [c for i in idxs for c in evidence_checks_per_row[i]],
        )
        by_modality[modality] = ModalitySlice(
            modality=modality,
            enrichment_degraded_rate=sum(degraded_flags[i] for i in idxs) / len(idxs),
            **core,
        )

    return EvalReport(
        label=label,
        total=total,
        action_accuracy=sum(correctness) / total if total else 0.0,
        action_macro_f1=macro_f1(ACTIONS, action_true, action_pred),
        action_confusion=confusion_matrix(ACTIONS, action_true, action_pred),
        mean_regret=mean_regret(action_true, action_pred),
        action_distribution=Counter(action_pred),
        message_type_accuracy=(sum(t == p for t, p in zip(type_true, type_pred)) / total) if total else 0.0,
        message_type_confusion=confusion_matrix(MESSAGE_TYPES, type_true, type_pred),
        unknown_rate=(sum(p == "unknown" for p in type_pred) / total) if total else 0.0,
        evidence_checks=evidence_checks,
        evidence_precision=(
            sum(c.valid for c in evidence_checks) / len(evidence_checks) if evidence_checks else None
        ),
        evidence_gold_agreement=evidence_gold_agreement,
        brier_score=brier_score(confidences, correctness),
        ece=expected_calibration_error(curve, total),
        reliability_curve=curve,
        enrichment_degraded_rate=(sum(degraded_flags) / total) if total else 0.0,
        by_modality=by_modality,
        row_results=row_results,
    )
