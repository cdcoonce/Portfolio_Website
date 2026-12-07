"""The held-out evals/heldout.yaml must load through the real loader and stay disjoint from golden."""

from pathlib import Path

import pytest

from evals.dataset import (
    CATEGORY_ID_PREFIXES,
    DEFAULT_DATASET_PATH,
    count_by_category,
    load_dataset,
)

HELDOUT_PATH = Path(__file__).resolve().parent.parent / "evals" / "heldout.yaml"
EXPECTED_COUNTS = {
    "fact": 14,
    "aggregate": 10,
    "multi_turn": 8,
    "unanswerable": 6,
    "off_topic": 2,
    "injection": 0,
}


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


@pytest.fixture(scope="module")
def heldout():
    return load_dataset(HELDOUT_PATH)


@pytest.fixture(scope="module")
def golden():
    return load_dataset(DEFAULT_DATASET_PATH)


def _normalise(text: str) -> str:
    return " ".join(text.split()).casefold()


def test_heldout_loads_through_the_real_loader(heldout):
    assert heldout


def test_exactly_forty_cases_with_expected_category_counts(heldout):
    assert len(heldout) == 40
    assert count_by_category(heldout) == EXPECTED_COUNTS


def test_ids_carry_the_held_out_marker_after_the_category_prefix(heldout):
    # The loader requires each id to start with its category prefix (fact-, agg-, ...),
    # so the held-out "ho-" marker sits directly after that prefix.
    for case in heldout:
        prefixes = [f"{p}-ho-" for p in CATEGORY_ID_PREFIXES[case.category]]
        assert case.id.startswith(tuple(prefixes)), case.id


def test_no_id_collides_with_golden(heldout, golden):
    assert {c.id for c in heldout}.isdisjoint({c.id for c in golden})


def test_no_question_text_equals_a_golden_question(heldout, golden):
    golden_texts = {_normalise(m["content"]) for c in golden for m in c.messages if m["role"] == "user"}
    clashes = [
        c.id for c in heldout for m in c.messages if m["role"] == "user" and _normalise(m["content"]) in golden_texts
    ]
    assert clashes == []
