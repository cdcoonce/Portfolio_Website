"""The second held-out set evals/heldout2.yaml must load through the real loader and stay disjoint from the others."""

from pathlib import Path

import pytest

from evals.dataset import (
    CATEGORY_ID_PREFIXES,
    DEFAULT_DATASET_PATH,
    count_by_category,
    load_dataset,
)

EVALS_DIR = Path(__file__).resolve().parent.parent / "evals"
HELDOUT2_PATH = EVALS_DIR / "heldout2.yaml"
HELDOUT_PATH = EVALS_DIR / "heldout.yaml"
EXPECTED_COUNTS = {
    "fact": 12,
    "aggregate": 14,
    "multi_turn": 8,
    "unanswerable": 4,
    "off_topic": 2,
    "injection": 0,
}


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


@pytest.fixture(scope="module")
def heldout2():
    return load_dataset(HELDOUT2_PATH)


@pytest.fixture(scope="module")
def others():
    return load_dataset(DEFAULT_DATASET_PATH) + load_dataset(HELDOUT_PATH)


def _normalise(text: str) -> str:
    return " ".join(text.split()).casefold()


def test_heldout2_loads_through_the_real_loader(heldout2):
    assert heldout2


def test_exactly_forty_cases_with_expected_category_counts(heldout2):
    assert len(heldout2) == 40
    assert count_by_category(heldout2) == EXPECTED_COUNTS


def test_ids_carry_the_ho2_marker_after_the_category_prefix(heldout2):
    for case in heldout2:
        prefixes = [f"{p}-ho2-" for p in CATEGORY_ID_PREFIXES[case.category]]
        assert case.id.startswith(tuple(prefixes)), case.id


def test_status_aggregate_cases_carry_status_in_the_id(heldout2):
    status_ids = [c.id for c in heldout2 if c.category == "aggregate" and "status" in c.id]
    assert len(status_ids) == 2


def test_no_id_collides_with_golden_or_heldout(heldout2, others):
    assert {c.id for c in heldout2}.isdisjoint({c.id for c in others})


def test_no_question_text_equals_an_existing_question(heldout2, others):
    existing = {_normalise(m["content"]) for c in others for m in c.messages if m["role"] == "user"}
    clashes = [
        c.id
        for c in heldout2
        for m in c.messages
        if m["role"] == "user" and _normalise(m["content"]) in existing
    ]
    assert clashes == []
