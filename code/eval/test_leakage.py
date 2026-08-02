"""Guards against sample_messages.csv label columns (action, message_type, reason,
confidence, evidence_message_ids) leaking into anything the router or T3 sees:
the parsed message, deterministic features, evidence retrieval, the T3 prompt, or
the T3 cache key.

Differential test: for every sample row, everything downstream of parsing is built
twice -- once from the row as given, once with every label column replaced by an
adversarial sentinel string. If a label reached any of those paths, mutating it
would change the output; byte-identical output across both runs proves it didn't.

Run with:
    pytest eval/test_leakage.py
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from router.adapters._csv_utils import parse_normalized_message
from router.adapters.store.csv_store import CsvStore
from router.core.context import ContextAssembler
from router.evidence import retrieve_evidence
from router.features import extract_features, load_scam_patterns
from router.reasoner import _build_user_prompt, _cache_key

LABEL_COLUMNS = ("action", "message_type", "reason", "confidence", "evidence_message_ids")
SENTINEL = "LEAK_SENTINEL_{col}_DO_NOT_APPEAR"

_HERE = Path(__file__).resolve().parent
DATA_DIR = _HERE.parent.parent / "dataset"
SCAM_PATTERNS_PATH = _HERE.parent / "config" / "scam_patterns.yaml"


def _sample_rows() -> list[dict[str, str]]:
    """[] when dataset/ is absent (excluded from the submitted zip) rather than
    raising at collection time -- an empty parametrize list means pytest collects
    zero instances of the test below and never touches the store/assembler/
    patterns fixtures, which themselves eagerly read dataset/ files."""
    sample_path = DATA_DIR / "sample_messages.csv"
    if not sample_path.exists():
        return []
    with sample_path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _mutated(row: dict[str, str]) -> dict[str, str]:
    mutated = dict(row)
    for col in LABEL_COLUMNS:
        if col in mutated:
            mutated[col] = SENTINEL.format(col=col.upper())
    return mutated


def _build(row, store, assembler, patterns):
    message = parse_normalized_message(row)
    context = assembler.build(message)
    features = extract_features(context, patterns)
    evidence = retrieve_evidence(context)
    prompt = _build_user_prompt(context, features, evidence)
    return message, features, evidence, prompt


@pytest.fixture(scope="module")
def store() -> CsvStore:
    return CsvStore(DATA_DIR)


@pytest.fixture(scope="module")
def assembler(store: CsvStore) -> ContextAssembler:
    return ContextAssembler(store, store, store, store)


@pytest.fixture(scope="module")
def patterns():
    return load_scam_patterns(SCAM_PATTERNS_PATH)


@pytest.mark.parametrize("row", _sample_rows(), ids=lambda r: r["message_id"])
def test_labels_do_not_reach_features_evidence_prompt_or_cache_key(row, store, assembler, patterns):
    orig_message, orig_features, orig_evidence, orig_prompt = _build(row, store, assembler, patterns)
    mut_message, mut_features, mut_evidence, mut_prompt = _build(_mutated(row), store, assembler, patterns)

    assert orig_message == mut_message, "mutating label columns changed the parsed NormalizedMessage"
    assert orig_features == mut_features, "mutating label columns changed deterministic Features"
    assert orig_evidence == mut_evidence, "mutating label columns changed retrieved evidence candidates"
    assert orig_prompt == mut_prompt, "mutating label columns changed the T3 prompt text sent to the model"

    # The cache key is a hash of (message_id, model, prompt) -- since the prompt
    # is already proven label-free above, the key must be too, but check directly
    # rather than relying on that being obvious from the hash implementation.
    orig_key = _cache_key(row["message_id"], "claude-sonnet-4-6", orig_prompt)
    mut_key = _cache_key(row["message_id"], "claude-sonnet-4-6", mut_prompt)
    assert orig_key == mut_key, "mutating label columns changed the T3 cache key"


def test_cache_key_changes_when_the_prompt_payload_changes():
    """The bug this guards against: caching by message_id alone silently reuses a
    stale verdict after prompt-building changes (e.g. media enrichment landing) --
    hit exactly once already, see conversation history. The key must track the
    payload, not just message_id."""
    key_a = _cache_key("msg_1", "claude-sonnet-4-6", "prompt A")
    key_b = _cache_key("msg_1", "claude-sonnet-4-6", "prompt B")
    assert key_a != key_b


def test_cache_key_is_deterministic():
    key_a = _cache_key("msg_1", "claude-sonnet-4-6", "same prompt")
    key_b = _cache_key("msg_1", "claude-sonnet-4-6", "same prompt")
    assert key_a == key_b
