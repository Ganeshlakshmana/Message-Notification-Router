"""Investigates the scam/T0 rate on the full 110-row run: for every message_type=scam
row and every T0 (safety-tier) short-circuit, dumps the deciding tier, the specific
scam_patterns.yaml keyword(s) that matched (not just the boolean signal), sender/
business context, and whether the T0 negative-evidence guard (see tiers.py) was
evaluated and what it returned -- everything needed to tell unambiguous fraud apart
from a legitimate business tripping a heuristic, by hand.

Purely observational, no monkeypatching of routing logic needed here (unlike
full_run_report.py) -- this reads router/config directly and reuses the warm
reasoner/media caches, so it costs ~0 new API calls on a repeat run.

Runnable standalone:
    python scripts/scam_investigation.py
"""
from __future__ import annotations

import csv
import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from router.adapters.source.whatsapp_csv import WhatsAppCsvSource
from router.adapters.store.csv_store import CsvStore
from router.core.context import ContextAssembler
from router.core.enums import Tier
from router.core.envelope import Trace
from router.features import extract_features, load_scam_patterns
from router.media import enrich_message, strip_enrichment_labels
from router.tiers import _t0_negative_evidence, _t0_soft_signal_count

from run import _build_client, _build_media_enricher, _build_router

_TIER_PRECEDENCE = (Tier.SAFETY, Tier.MODEL, Tier.RULE, Tier.FALLBACK)


def _deciding_tier(trace: Trace) -> Tier:
    present = {v.tier for v in trace.verdicts if v.tier is not None}
    for tier in _TIER_PRECEDENCE:
        if tier in present:
            return tier
    return Tier.FALLBACK


def _matched_keywords(text_lower: str, keywords: tuple[str, ...]) -> list[str]:
    return [kw for kw in keywords if kw in text_lower]


def _t0_matched_branch(content, first_contact: bool, soft_count: int, negative_evidence: bool) -> str | None:
    """Replicates evaluate_t0_safety()'s branch order to name which one fired, since
    the function itself only returns a Verdict, not which condition matched."""
    if content.credential_request_signal:
        return "credential_request_signal"
    if soft_count >= 2 and not negative_evidence:
        soft = []
        if content.scam_signal or content.phishing_signal:
            soft.append("keyword")
        if content.lookalike_domain_signal:
            soft.append("domain")
        if content.payment_signal:
            soft.append("payment")
        return f"soft_signals[{'+'.join(soft)}]"
    if content.payment_signal and first_contact:
        return "payment_signal+first_contact"
    return None


@dataclass
class RowRecord:
    message_id: str
    tier: str
    action: str
    message_type: str
    t0_branch: str | None
    matched_scam_keywords: list[str]
    matched_phishing_keywords: list[str]
    matched_credential_keywords: list[str]
    negative_evidence: bool
    unsubscribe_footer: bool
    lookalike_domain_signal: bool | None
    text: str
    business_verified: bool | None
    relationship_status: str | None
    official_domain: str | None
    domain_used_by_sender: str | None
    account_age_days: int | None
    user_reports_30d: int | None
    first_contact: bool


def main() -> int:
    data_dir = Path(__file__).resolve().parent.parent.parent / "dataset"
    here = Path(__file__).resolve().parent.parent

    client = _build_client()
    store = CsvStore(data_dir)
    assembler = ContextAssembler(store, store, store, store)
    router = _build_router(client, enable_t3=True)
    media_enricher = _build_media_enricher(client, enable=True)
    patterns = load_scam_patterns(here / "config" / "scam_patterns.yaml")

    messages = WhatsAppCsvSource(data_dir / "messages.csv").load()

    records: list[RowRecord] = []
    for message in messages:
        enriched, degraded = enrich_message(message, store, media_enricher)
        context = assembler.build(enriched)
        context = replace(context, enrichment_degraded=degraded)
        features = extract_features(context, patterns)

        trace = router.decide(context)
        tier = _deciding_tier(trace)

        text_lower = (enriched.message_text.raw.lower() if enriched.message_text else "")
        negative_evidence = _t0_negative_evidence(context, features, patterns)
        soft_count = _t0_soft_signal_count(features)
        t0_branch = _t0_matched_branch(features.content, features.relationship.first_contact, soft_count, negative_evidence)

        business = context.business
        record = RowRecord(
            message_id=message.message_id,
            tier=tier.value,
            action=trace.decision.action.value,
            message_type=trace.decision.message_type.value,
            t0_branch=t0_branch if tier == Tier.SAFETY else None,
            matched_scam_keywords=_matched_keywords(text_lower, patterns.scam_keywords),
            matched_phishing_keywords=_matched_keywords(text_lower, patterns.phishing_keywords),
            matched_credential_keywords=_matched_keywords(text_lower, patterns.credential_request_keywords),
            negative_evidence=negative_evidence,
            unsubscribe_footer=features.content.unsubscribe_footer_signal,
            lookalike_domain_signal=features.content.lookalike_domain_signal,
            text=strip_enrichment_labels(enriched.message_text.raw) if enriched.message_text else "(no text)",
            business_verified=business.verified if business else None,
            relationship_status=(context.relationship.status.value if context.relationship else None),
            official_domain=business.official_domain if business else None,
            domain_used_by_sender=business.domain_used_by_sender if business else None,
            account_age_days=business.account_age_days if business else None,
            user_reports_30d=business.user_reports_30d if business else None,
            first_contact=features.relationship.first_contact,
        )
        records.append(record)

    scam_rows = [r for r in records if r.message_type == "scam"]
    t0_rows = [r for r in records if r.tier == "safety"]

    print(f"Total rows: {len(records)}")
    print(f"message_type=scam: {len(scam_rows)}")
    print(f"tier=safety (T0): {len(t0_rows)}")
    print(f"  T0 rows also typed scam: {len([r for r in t0_rows if r.message_type == 'scam'])}")
    print(f"  T0 rows typed spam:      {len([r for r in t0_rows if r.message_type == 'spam'])}")

    out = {
        "scam_rows": [r.__dict__ for r in scam_rows],
        "t0_rows": [r.__dict__ for r in t0_rows],
    }
    out_path = Path(__file__).resolve().parent / "_scam_investigation_data.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"Wrote raw data -> {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
