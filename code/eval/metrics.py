"""Pure scoring functions for the eval harness -- no I/O, no model calls. See
harness.py for orchestration (running a Router and calling these) and report.py
for formatting.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from router.core.enums import EVIDENCE_NONE_LITERAL, EVIDENCE_SEPARATOR, Action, MessageType
from router.core.envelope import NormalizedMessage
from router.evidence import EVIDENCE_ID_PATTERN, TOPICAL_RELEVANCE_THRESHOLD, topical_relevance

ACTIONS: tuple[str, ...] = tuple(a.value for a in Action)
MESSAGE_TYPES: tuple[str, ...] = tuple(m.value for m in MessageType)

# Regret cost of (true_action, predicted_action). Diagonal (correct predictions)
# and any pair not listed here cost 0. Every off-diagonal action pair is listed
# explicitly -- direction matters: under-notifying (notify -> mute/digest) and
# over-notifying (mute/digest -> notify) are scored asymmetrically on purpose,
# since missing/delaying urgent content and being pestered by unwanted content are
# not equally bad.
REGRET_COSTS: dict[tuple[str, str], float] = {
    ("notify", "mute"): 5.0,
    ("mute", "notify"): 5.0,
    ("notify", "digest"): 2.5,
    ("digest", "mute"): 1.5,
    ("digest", "notify"): 1.0,
    ("mute", "digest"): 0.5,
}


def confusion_matrix(labels: Sequence[str], true: Sequence[str], pred: Sequence[str]) -> dict[str, dict[str, int]]:
    """matrix[true_label][predicted_label] = count."""
    matrix = {t: {p: 0 for p in labels} for t in labels}
    for t, p in zip(true, pred):
        matrix[t][p] += 1
    return matrix


def macro_f1(labels: Sequence[str], true: Sequence[str], pred: Sequence[str]) -> float:
    """Unweighted mean of per-label F1, zero_division=0, averaged over every label
    in `labels` regardless of support -- matches sklearn's default macro average."""
    scores = []
    for label in labels:
        tp = sum(1 for t, p in zip(true, pred) if t == label and p == label)
        fp = sum(1 for t, p in zip(true, pred) if t != label and p == label)
        fn = sum(1 for t, p in zip(true, pred) if t == label and p != label)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        scores.append(f1)
    return sum(scores) / len(scores) if scores else 0.0


def mean_regret(true_actions: Sequence[str], pred_actions: Sequence[str]) -> float:
    costs = [REGRET_COSTS.get((t, p), 0.0) for t, p in zip(true_actions, pred_actions)]
    return sum(costs) / len(costs) if costs else 0.0


@dataclass(frozen=True, slots=True)
class ModalitySlice:
    """Same headline numbers as the overall report, restricted to one modality
    (text/image/voice) -- lets you see what media enrichment adds without diffing
    two full reports by hand."""

    modality: str
    total: int
    action_accuracy: float
    mean_regret: float
    message_type_accuracy: float
    unknown_rate: float
    evidence_precision: float | None
    enrichment_degraded_rate: float


def slice_metrics(
    action_true: Sequence[str],
    action_pred: Sequence[str],
    type_true: Sequence[str],
    type_pred: Sequence[str],
    evidence_checks: Sequence["EvidenceCheck"],
) -> dict:
    """The subset of ModalitySlice fields computable from parallel true/pred
    arrays -- shared by the overall report and each per-modality slice so the two
    can't drift apart in how they're computed. Caller adds `modality` and
    `enrichment_degraded_rate`."""
    total = len(action_true)
    if total == 0:
        return {
            "total": 0,
            "action_accuracy": 0.0,
            "mean_regret": 0.0,
            "message_type_accuracy": 0.0,
            "unknown_rate": 0.0,
            "evidence_precision": None,
        }
    correctness = [t == p for t, p in zip(action_true, action_pred)]
    return {
        "total": total,
        "action_accuracy": sum(correctness) / total,
        "mean_regret": mean_regret(action_true, action_pred),
        "message_type_accuracy": sum(t == p for t, p in zip(type_true, type_pred)) / total,
        "unknown_rate": sum(p == "unknown" for p in type_pred) / total,
        "evidence_precision": (sum(c.valid for c in evidence_checks) / len(evidence_checks)) if evidence_checks else None,
    }


@dataclass(frozen=True, slots=True)
class EvidenceCheck:
    message_id: str
    evidence_id: str
    exists: bool
    correct_namespace: bool
    belongs_to_recipient: bool
    topically_related: bool

    @property
    def valid(self) -> bool:
        return self.exists and self.correct_namespace and self.belongs_to_recipient and self.topically_related


def check_evidence(
    message_id: str,
    recipient_id: str,
    evidence_ids: Sequence[str],
    history_store,
    query_message: NormalizedMessage,
) -> list[EvidenceCheck]:
    """One EvidenceCheck per cited id: exists in message_history.csv, is in the
    message_XXXX namespace, is owned by the recipient the decision was made for,
    and is topically related to the message it was cited for (same bar
    retrieve_evidence() uses to admit a candidate in the first place)."""
    checks: list[EvidenceCheck] = []
    for eid in evidence_ids:
        correct_namespace = bool(EVIDENCE_ID_PATTERN.match(eid))
        historical = history_store.get_by_id(eid) if correct_namespace else None
        exists = historical is not None
        belongs = exists and historical.user_id == recipient_id
        related = belongs and topical_relevance(historical, query_message) >= TOPICAL_RELEVANCE_THRESHOLD
        checks.append(EvidenceCheck(message_id, eid, exists, correct_namespace, belongs, related))
    return checks


def parse_gold_evidence_ids(raw: str) -> frozenset[str]:
    """Parses sample_messages.csv's evidence_message_ids column (semicolon-
    separated, literal "none" for empty) into a set, same serialization
    validate_submission.py expects on output.csv."""
    if raw == EVIDENCE_NONE_LITERAL:
        return frozenset()
    return frozenset(raw.split(EVIDENCE_SEPARATOR))


@dataclass(frozen=True, slots=True)
class EvidenceMismatch:
    message_id: str
    gold: tuple[str, ...]
    predicted: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvidenceGoldAgreement:
    """Scores predicted evidence_message_ids against sample_messages.csv's own
    gold citations -- i.e. did we point at the same evidence the graders did, not
    just "is what we cited structurally well-formed" (see EvidenceCheck for that;
    the two measure different things and are reported side by side)."""

    total: int
    exact_match_rate: float
    over_cite_rate: float | None  # P(we cited something | gold says none); None if gold never says none
    under_cite_rate: float | None  # P(we cited nothing | gold cites something); None if gold always says none
    mismatches: tuple[EvidenceMismatch, ...]


def score_evidence_against_gold(
    message_ids: Sequence[str],
    gold_evidence: Sequence[frozenset[str]],
    predicted_evidence: Sequence[frozenset[str]],
) -> EvidenceGoldAgreement:
    total = len(message_ids)
    exact_matches = sum(1 for g, p in zip(gold_evidence, predicted_evidence) if g == p)

    gold_empty_idxs = [i for i, g in enumerate(gold_evidence) if not g]
    gold_nonempty_idxs = [i for i, g in enumerate(gold_evidence) if g]

    over_cite_rate = (
        sum(1 for i in gold_empty_idxs if predicted_evidence[i]) / len(gold_empty_idxs)
        if gold_empty_idxs
        else None
    )
    under_cite_rate = (
        sum(1 for i in gold_nonempty_idxs if not predicted_evidence[i]) / len(gold_nonempty_idxs)
        if gold_nonempty_idxs
        else None
    )

    mismatches = tuple(
        EvidenceMismatch(message_ids[i], tuple(sorted(gold_evidence[i])), tuple(sorted(predicted_evidence[i])))
        for i in range(total)
        if gold_evidence[i] != predicted_evidence[i]
    )

    return EvidenceGoldAgreement(
        total=total,
        exact_match_rate=exact_matches / total if total else 0.0,
        over_cite_rate=over_cite_rate,
        under_cite_rate=under_cite_rate,
        mismatches=mismatches,
    )


def brier_score(confidences: Sequence[float], outcomes: Sequence[bool]) -> float:
    """Mean squared error between predicted confidence and binary correctness
    (1.0 if the decision's action matched ground truth, else 0.0)."""
    if not confidences:
        return 0.0
    return sum((c - float(o)) ** 2 for c, o in zip(confidences, outcomes)) / len(confidences)


def reliability_curve(confidences: Sequence[float], outcomes: Sequence[bool]) -> list[dict]:
    """Groups rows by predicted confidence -- today a small fixed set of per-tier
    constants (CONFIDENCE_BY_TIER in arbitration.py), so this doubles as a per-tier
    calibration breakdown -- and reports observed accuracy per group. This is the
    measurement that shows whether those constants are actually calibrated, rather
    than assuming the placeholder numbers are right."""
    groups: dict[float, list[bool]] = {}
    for c, o in zip(confidences, outcomes):
        groups.setdefault(c, []).append(o)

    curve = []
    for conf in sorted(groups):
        outs = groups[conf]
        observed = sum(outs) / len(outs)
        curve.append(
            {
                "predicted_confidence": conf,
                "observed_accuracy": observed,
                "count": len(outs),
                "gap": conf - observed,
            }
        )
    return curve


def expected_calibration_error(curve: Sequence[dict], total: int) -> float:
    if not total:
        return 0.0
    return sum(row["count"] / total * abs(row["gap"]) for row in curve)
