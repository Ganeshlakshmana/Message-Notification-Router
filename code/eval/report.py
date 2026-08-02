"""Human-readable formatting for an EvalReport. No computation here -- see
metrics.py and harness.py.
"""
from __future__ import annotations

from eval.harness import EvalReport
from eval.metrics import ACTIONS, MESSAGE_TYPES


def print_report(report: EvalReport) -> None:
    print(f"=== Eval report ({report.label}) -- {report.total} sample rows ===")

    print("\n-- Action --")
    print(f"  accuracy:      {report.action_accuracy:.1%}")
    print(f"  macro-F1:      {report.action_macro_f1:.3f}")
    print(f"  mean regret:   {report.mean_regret:.3f}  <- headline metric")
    print("  distribution:  " + ", ".join(f"{a}={report.action_distribution.get(a, 0)}" for a in ACTIONS))
    _print_confusion("action", ACTIONS, report.action_confusion)
    notify_to_mute = report.action_confusion["notify"]["mute"]
    mute_to_notify = report.action_confusion["mute"]["notify"]
    print(f"  >> notify->mute (5.0-cost, missed urgent message):    {notify_to_mute}")
    print(f"  >> mute->notify (5.0-cost, unwanted interruption):    {mute_to_notify}")

    print("\n-- Message type --")
    print(f"  accuracy:      {report.message_type_accuracy:.1%}")
    print(f"  unknown rate:  {report.unknown_rate:.1%}")
    _print_confusion("message_type", MESSAGE_TYPES, report.message_type_confusion)
    print("  most-confused types (true label, total errors, top mispredictions):")
    for true_label, count, breakdown in _worst_message_types(MESSAGE_TYPES, report.message_type_confusion):
        if count == 0:
            continue
        breakdown_str = ", ".join(f"{pred}={n}" for pred, n in breakdown)
        print(f"    {true_label:<16} {count:>2} wrong  ({breakdown_str})")

    print("\n-- Evidence citation validity (structural) --")
    print("  Is what we cited well-formed? Existence/namespace/ownership/topical-relevance, self-scored")
    print("  against evidence.py's own similarity bar -- NOT a comparison to gold citations (see below).")
    if report.evidence_precision is None:
        print("  no evidence cited in this run")
    else:
        valid = sum(c.valid for c in report.evidence_checks)
        cited = len(report.evidence_checks)
        print(f"  {valid}/{cited} citations valid ({report.evidence_precision:.1%})")
        for c in report.evidence_checks:
            if not c.valid:
                print(
                    f"    INVALID {c.message_id} -> {c.evidence_id}: "
                    f"exists={c.exists} namespace={c.correct_namespace} "
                    f"owned_by_recipient={c.belongs_to_recipient} topically_related={c.topically_related}"
                )

    print("\n-- Evidence vs gold (sample_messages.csv) --")
    print("  Did we cite the same evidence the graders did?")
    agreement = report.evidence_gold_agreement
    if agreement is not None:
        print(f"  exact match rate:  {agreement.exact_match_rate:.1%}  ({agreement.total} rows)")
        over = f"{agreement.over_cite_rate:.1%}" if agreement.over_cite_rate is not None else "n/a (gold never says none)"
        under = (
            f"{agreement.under_cite_rate:.1%}" if agreement.under_cite_rate is not None else "n/a (gold always says none)"
        )
        print(f"  over-cite rate:    {over}   (we cited something, gold said none)")
        print(f"  under-cite rate:   {under}   (we cited nothing, gold cited something)")
        if agreement.mismatches:
            print("  mismatches (message_id: gold -> predicted):")
            for m in agreement.mismatches:
                gold = ";".join(m.gold) if m.gold else "none"
                predicted = ";".join(m.predicted) if m.predicted else "none"
                print(f"    {m.message_id}: {gold} -> {predicted}")

    print("\n-- Calibration --")
    print(f"  Brier score:   {report.brier_score:.4f}  (0 = perfect, 0.25 = uninformative)")
    print(f"  ECE:           {report.ece:.4f}")
    print("  reliability curve (predicted confidence -> observed accuracy):")
    for row in report.reliability_curve:
        print(
            f"    conf={row['predicted_confidence']:.2f}  n={row['count']:>3}  "
            f"observed_acc={row['observed_accuracy']:.1%}  gap={row['gap']:+.2f}"
        )

    print("\n-- By modality --")
    print(f"  enrichment degraded (overall): {report.enrichment_degraded_rate:.1%}")
    header = f"  {'modality':<8}{'n':>4}  {'action_acc':>10}  {'regret':>7}  {'type_acc':>9}  {'unknown':>8}  {'evid_prec':>10}  {'degraded':>9}"
    print(header)
    for modality in ("text", "image", "voice"):
        s = report.by_modality.get(modality)
        if s is None:
            continue
        evid = f"{s.evidence_precision:.1%}" if s.evidence_precision is not None else "n/a"
        print(
            f"  {s.modality:<8}{s.total:>4}  {s.action_accuracy:>10.1%}  {s.mean_regret:>7.3f}  "
            f"{s.message_type_accuracy:>9.1%}  {s.unknown_rate:>8.1%}  {evid:>10}  {s.enrichment_degraded_rate:>9.1%}"
        )


def _print_confusion(name: str, labels: tuple[str, ...], matrix: dict[str, dict[str, int]]) -> None:
    print(f"  {name} confusion (rows=true, cols=predicted):")
    width = max(len(l) for l in labels) + 1
    header = " " * width + "".join(f"{l[:8]:>9}" for l in labels)
    print("    " + header)
    for true_label in labels:
        row = "".join(f"{matrix[true_label][pred_label]:>9}" for pred_label in labels)
        print(f"    {true_label:<{width}}{row}")


def _worst_message_types(
    labels: tuple[str, ...], matrix: dict[str, dict[str, int]]
) -> list[tuple[str, int, list[tuple[str, int]]]]:
    """(true_label, total_wrong, [(predicted_label, count), ...]) sorted by
    total_wrong descending, for the "which types do we get wrong most" view."""
    rows = []
    for true_label in labels:
        row = matrix[true_label]
        wrong = {pred: n for pred, n in row.items() if pred != true_label and n > 0}
        total_wrong = sum(wrong.values())
        breakdown = sorted(wrong.items(), key=lambda kv: kv[1], reverse=True)
        rows.append((true_label, total_wrong, breakdown))
    return sorted(rows, key=lambda r: r[1], reverse=True)


def print_errors(report: EvalReport) -> None:
    """Every action error and every message_type error, with the message text
    the router actually judged, the tier that decided it, and the gold label --
    for reading failures by hand, not for aggregate scoring."""
    action_errors = [r for r in report.row_results if r.action_true != r.action_pred]
    type_errors = [r for r in report.row_results if r.type_true != r.type_pred]

    print(f"\n=== Action errors ({len(action_errors)}/{report.total}) ===")
    for r in action_errors:
        print(f"\n{r.message_id}  [{r.modality}]  tier={r.tier}  confidence={r.confidence:.2f}")
        print(f"  gold={r.action_true}  predicted={r.action_pred}  (message_type: true={r.type_true} pred={r.type_pred})")
        print(f"  text: {_indent(r.message_text)}")

    print(f"\n=== Message-type errors ({len(type_errors)}/{report.total}) ===")
    for r in type_errors:
        print(f"\n{r.message_id}  [{r.modality}]  tier={r.tier}  confidence={r.confidence:.2f}")
        print(f"  gold={r.type_true}  predicted={r.type_pred}  (action: true={r.action_true} pred={r.action_pred})")
        print(f"  text: {_indent(r.message_text)}")


def _indent(text: str) -> str:
    return text.replace("\n", "\n        ")
