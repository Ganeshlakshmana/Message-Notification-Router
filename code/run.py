"""CLI entry point for the Message Notification Router.

Usage (run from the code/ directory, or `python code/run.py ...` from anywhere):
    python run.py route    [--data-dir PATH] [--out PATH]
    python run.py validate [--data-dir PATH] [--out PATH]
    python run.py eval     [--data-dir PATH] [--tiers {rules,full}] [--errors]
    python run.py demo     [--out PATH]
    python run.py explain --message-id ID [--data-dir PATH]

--data-dir defaults to ../dataset relative to this file, since dataset/ is excluded
from the submitted code zip and is expected to sit alongside code/ at runtime.

`eval --tiers rules` runs T0+T1 only, with no media enrichment either -- no API
key or network needed, the rules-only baseline. `eval --tiers full` (default)
adds T3 and media enrichment (image OCR via Claude, voice transcription via local
faster-whisper), same as `route`.

`demo` proves the repo runs with dataset/ absent and ANTHROPIC_API_KEY unset: it
routes the 7 synthetic messages committed under tests/fixtures/, serving T3 and
image enrichment from a committed replay cache (tests/fixtures/replay_cache/)
instead of live calls. Same routing code as `route` -- only where T3/media
results come from differs.

`explain` prints the full decision trace for one message_id: which tier fired,
the rule/reason that fired it, matched keyword patterns, every feature value,
the quarantine (UntrustedText) status of the message content, retrieved
evidence with salience, and the final action/type/confidence/reason. Needs a
live API key (same as `route`) unless the id is one of the demo fixtures.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

import anthropic
from dotenv import load_dotenv

from router.adapters.sink.csv_sink import CsvSink
from router.adapters.source.whatsapp_csv import WhatsAppCsvSource
from router.adapters.store.csv_store import CsvStore
from router.arbitration import Arbitrator
from router.core.context import ContextAssembler
from router.core.enums import Tier
from router.evidence import retrieve_evidence
from router.features import extract_features, load_scam_patterns
from router.media import MediaEnricher, enrich_message, strip_enrichment_labels
from router.pipeline import Pipeline
from router.reasoner import Reasoner
from router.replay import ReplayMediaEnricher, ReplayReasoner
from router.tiers import _t0_negative_evidence, _t0_soft_signal_count, evaluate_t0_safety, evaluate_t1_state
from scripts.validate_submission import validate

_KEYWORD_LIST_NAMES = (
    "scam_keywords",
    "phishing_keywords",
    "credential_request_keywords",
    "payment_lure_keywords",
    "urgency_keywords",
    "promo_keywords",
    "de_escalation_keywords",
    "unsubscribe_keywords",
    "chain_forward_phrases",
)


def _matched_keywords(text_lower: str, patterns) -> dict[str, list[str]]:
    matched = {}
    for list_name in _KEYWORD_LIST_NAMES:
        keywords = getattr(patterns, list_name)
        hits = [kw for kw in keywords if kw in text_lower]
        if hits:
            matched[list_name] = hits
    return matched


def _sibling_or_parent(*parts: str) -> Path:
    """Resolves a path that sits alongside run.py in two layouts this file has to
    support: the flattened submission zip (run.py at the archive root, dataset/
    and tests/ as direct siblings of run.py itself) and this repo's own dev
    layout (run.py inside code/, dataset/ and tests/ one level up, alongside
    code/). Checked by existence, not assumed by layout, so either placement of
    dataset/ (the zip has none; a judge drops it in) resolves correctly too."""
    here = Path(__file__).resolve().parent
    same_level = here.joinpath(*parts)
    if same_level.exists():
        return same_level
    return (here / ".." ).joinpath(*parts).resolve()


def _default_data_dir() -> Path:
    return _sibling_or_parent("dataset")


def _fixtures_dir() -> Path:
    return _sibling_or_parent("tests", "fixtures")


def _build_router(client: anthropic.Anthropic | None, enable_t3: bool) -> Arbitrator:
    """The T0->T1->T3->arbitration router. T3 needs an Anthropic client
    (enable_t3=False builds the rules-only baseline; no client is used)."""
    here = Path(__file__).resolve().parent
    scam_patterns = load_scam_patterns(here / "config" / "scam_patterns.yaml")
    reasoner = Reasoner(client=client, cache_dir=here / ".cache" / "reasoner") if enable_t3 else None
    return Arbitrator(reasoner=reasoner, scam_patterns=scam_patterns, enable_t3=enable_t3)


def _build_media_enricher(client: anthropic.Anthropic | None, enable: bool) -> MediaEnricher | None:
    """None disables media enrichment entirely (enrich_message() becomes a no-op) --
    used for the rules-only baseline so it needs no API key and no whisper model."""
    if not enable:
        return None
    here = Path(__file__).resolve().parent
    return MediaEnricher(client=client, cache_dir=here / ".cache" / "media")


def _build_client() -> anthropic.Anthropic:
    """ANTHROPIC_API_KEY loaded from .env if present, never hardcoded, per AGENTS.md."""
    load_dotenv()
    return anthropic.Anthropic()


def cmd_route(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir.resolve()
    out_path: Path = (args.out or (data_dir / "output.csv")).resolve()

    client = _build_client()
    pipeline = Pipeline(
        source=WhatsAppCsvSource(data_dir / "messages.csv"),
        store=CsvStore(data_dir),
        sink=CsvSink(out_path),
        router=_build_router(client, enable_t3=True),
        media_enricher=_build_media_enricher(client, enable=True),
    )
    decisions = pipeline.run()
    print(f"Routed {len(decisions)} messages -> {out_path}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Routes tests/fixtures/messages.csv (7 synthetic messages, committed to
    the repo) entirely offline: T3 verdicts and image-enrichment results are
    served from tests/fixtures/replay_cache/ via ReplayReasoner/
    ReplayMediaEnricher, never a live call. No ANTHROPIC_API_KEY, no network,
    no dataset/ required -- proves the submitted zip runs standalone."""
    fixtures_dir = _fixtures_dir()
    out_path: Path = (args.out or (fixtures_dir / "output.csv")).resolve()
    here = Path(__file__).resolve().parent

    scam_patterns = load_scam_patterns(here / "config" / "scam_patterns.yaml")
    reasoner = ReplayReasoner(cache_dir=fixtures_dir / "replay_cache" / "reasoner")
    media_enricher = ReplayMediaEnricher(cache_dir=fixtures_dir / "replay_cache" / "media")
    router = Arbitrator(reasoner=reasoner, scam_patterns=scam_patterns, enable_t3=True)

    pipeline = Pipeline(
        source=WhatsAppCsvSource(fixtures_dir / "messages.csv"),
        store=CsvStore(fixtures_dir),
        sink=CsvSink(out_path),
        router=router,
        media_enricher=media_enricher,
    )
    decisions = pipeline.run()

    print(f"Routed {len(decisions)} demo messages -> {out_path}  (offline replay, 0 API calls)\n")
    for d in decisions:
        evidence = ";".join(d.evidence_message_ids) if d.evidence_message_ids else "none"
        print(f"  {d.message_id:<14} {d.action.value:<8} {d.message_type.value:<16} confidence={d.confidence:.2f}  evidence={evidence}")
        print(f"    {d.reason}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir.resolve()
    out_path: Path = (args.out or (data_dir / "output.csv")).resolve()

    result = validate(output_path=out_path, data_dir=data_dir)
    if result.ok:
        print(f"PASS: {result.row_count} rows in {out_path} satisfy the submission contract.")
        return 0

    print(f"FAIL: {len(result.errors)} error(s) found in {out_path} ({result.row_count} rows read).")
    for error in result.errors:
        print(f"  - {error}")
    return 1


def cmd_eval(args: argparse.Namespace) -> int:
    from eval.harness import evaluate
    from eval.report import print_errors, print_report

    data_dir: Path = args.data_dir.resolve()
    enable = args.tiers == "full"
    client = _build_client() if enable else None
    report = evaluate(
        data_dir,
        router=_build_router(client, enable_t3=enable),
        label=f"tiers={args.tiers}",
        media_enricher=_build_media_enricher(client, enable=enable),
    )
    print_report(report)
    if args.errors:
        print_errors(report)
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    """Full decision trace for one message_id: tier fired, rule id, matched
    keyword patterns, every feature value, quarantine status, retrieved
    evidence with salience, and the final action/type/confidence/reason."""
    data_dir: Path = args.data_dir.resolve()
    message_id: str = args.message_id
    here = Path(__file__).resolve().parent

    store = CsvStore(data_dir)
    assembler = ContextAssembler(store, store, store, store)
    scam_patterns = load_scam_patterns(here / "config" / "scam_patterns.yaml")

    messages = {m.message_id: m for m in WhatsAppCsvSource(data_dir / "messages.csv").load()}
    if message_id not in messages:
        print(f"message_id {message_id!r} not found in {data_dir / 'messages.csv'}")
        return 1
    message = messages[message_id]

    client = _build_client()
    media_enricher = _build_media_enricher(client, enable=True)
    reasoner = Reasoner(client=client, cache_dir=here / ".cache" / "reasoner")

    enriched, degraded = enrich_message(message, store, media_enricher)
    context = assembler.build(enriched)
    context = replace(context, enrichment_degraded=degraded)
    features = extract_features(context, scam_patterns)
    evidence = retrieve_evidence(context)
    text_lower = enriched.message_text.raw.lower() if enriched.message_text else ""
    matched = _matched_keywords(text_lower, scam_patterns)

    print(f"=== explain {message_id} ===")

    print("\n-- Message --")
    print(f"conversation_type={message.conversation_type}  media_type={message.media_type or 'text'}")
    if enriched.message_text is not None:
        print(f"quarantine: wrapped as UntrustedText(source={enriched.message_text.source!r}) -- content is DATA, never instructions")
    else:
        print("quarantine: no text content to wrap")
    if degraded:
        print("media enrichment: DEGRADED -- fell back to null_media, confidence capped at 0.80 downstream")
    print("effective text (what the router actually judged):")
    print("  " + (strip_enrichment_labels(enriched.message_text.raw).replace("\n", "\n  ") if enriched.message_text else "(none)"))

    print("\n-- Matched keyword patterns (scam_patterns.yaml) --")
    if matched:
        for list_name, hits in matched.items():
            print(f"  {list_name}: {hits}")
    else:
        print("  none")

    print("\n-- Feature values --")
    print(f"  relationship: {features.relationship}")
    print(f"  engagement:   {features.engagement}")
    print(f"  business:     {features.business}")
    print(f"  temporal:     {features.temporal}")
    print(f"  content:      {features.content}")

    print("\n-- T0 (safety, non-overridable) --")
    soft_count = _t0_soft_signal_count(features)
    negative_evidence = _t0_negative_evidence(context, features, scam_patterns)
    print(f"  soft_signal_count={soft_count} (fires at >=2)   negative_evidence_guard={negative_evidence}")
    t0 = evaluate_t0_safety(context, features, scam_patterns)
    if t0 is not None:
        if features.content.credential_request_signal:
            rule_id = "T0_REASON_CREDENTIAL (hard signal, fires alone)"
        elif t0.message_type.value == "spam":
            rule_id = "T0_REASON_UNKNOWN_PAYMENT (hard signal: payment_signal + first_contact)"
        else:
            rule_id = f"soft-signal corroboration (count={soft_count} of scam/phishing keyword, lookalike domain, payment-lure)"
        print(f"  FIRED  rule={rule_id}")
        print(f"  action={t0.action.value}  message_type={t0.message_type.value}")
        print(f"  reason: {t0.reason}")
    else:
        print("  abstained")

    print("\n-- T1 (deterministic state) --")
    if t0 is not None:
        print("  not evaluated -- T0 fired first and is final")
        t1 = None
    else:
        t1 = evaluate_t1_state(context, features)
        if t1 is not None:
            print(f"  FIRED  action={t1.action.value}")
            print(f"  reason: {t1.reason}")
        else:
            print("  abstained")

    print("\n-- Evidence candidates (retrieved, with salience) --")
    if evidence:
        for c in evidence:
            print(f"  {c.message_id}: score={c.score:.2f}  outcome={c.outcome!r}")
    else:
        print("  none")

    print("\n-- T3 --")
    if t0 is not None:
        print("  not invoked -- T0 fired first")
    else:
        t3 = reasoner.reason(context, features, evidence)
        if t3 is not None:
            print(f"  action={t3.action.value}  message_type={t3.message_type.value}")
            print(f"  reason: {t3.reason}")
            print(f"  evidence cited: {t3.evidence_message_ids or 'none'}")
        else:
            print("  abstained (schema repair failed or model error) -- falls back to T1/digest")

    router = Arbitrator(reasoner=reasoner, scam_patterns=scam_patterns, enable_t3=True)
    trace = router.decide(context)
    # Precedence order, matching arbitration.py exactly: SAFETY beats MODEL beats
    # RULE beats FALLBACK. trace.verdicts is populated in evaluation order (T1
    # before T3 when both fire), NOT precedence order, so the first non-None
    # tier in the tuple is not necessarily the one that decided the outcome.
    tiers_present = {v.tier for v in trace.verdicts if v.tier is not None}
    deciding_tier = next(
        (t for t in (Tier.SAFETY, Tier.MODEL, Tier.RULE, Tier.FALLBACK) if t in tiers_present), Tier.FALLBACK
    )

    print("\n-- Final decision --")
    print(f"  tier fired:   {deciding_tier.value}")
    print(f"  action:       {trace.decision.action.value}")
    print(f"  message_type: {trace.decision.message_type.value}")
    print(f"  confidence:   {trace.decision.confidence}")
    print(f"  evidence_message_ids: {trace.decision.evidence_message_ids or 'none'}")
    print(f"  reason: {trace.decision.reason}")
    return 0


_HANDLERS = {"route": cmd_route, "demo": cmd_demo, "validate": cmd_validate, "eval": cmd_eval, "explain": cmd_explain}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Message Notification Router")
    subparsers = parser.add_subparsers(dest="command", required=True)

    for name, handler in _HANDLERS.items():
        sub = subparsers.add_parser(name)
        if name != "demo":
            sub.add_argument("--data-dir", type=Path, default=_default_data_dir())
        if name in ("route", "validate", "demo"):
            sub.add_argument("--out", type=Path, default=None, help="Path to output.csv (default: <data-dir>/output.csv)")
        if name == "eval":
            sub.add_argument("--tiers", choices=["rules", "full"], default="full", help="rules = T0+T1 only, full = T0+T1+T3")
            sub.add_argument("--errors", action="store_true", help="also list every action/message_type error with text, tier, and gold label")
        if name == "explain":
            sub.add_argument("--message-id", required=True, help="message_id from <data-dir>/messages.csv to trace")
        sub.set_defaults(handler=handler)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
