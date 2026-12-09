"""The third held-out set evals/heldout3.yaml must load through the real loader and stay disjoint from the others."""

from pathlib import Path

import pytest

from evals.dataset import (
    CATEGORY_ID_PREFIXES,
    DEFAULT_DATASET_PATH,
    count_by_category,
    load_dataset,
)

EVALS_DIR = Path(__file__).resolve().parent.parent / "evals"
HELDOUT3_PATH = EVALS_DIR / "heldout3.yaml"
HELDOUT_PATH = EVALS_DIR / "heldout.yaml"
HELDOUT2_PATH = EVALS_DIR / "heldout2.yaml"
EXPECTED_COUNTS = {
    "fact": 10,
    "aggregate": 18,
    "multi_turn": 8,
    "unanswerable": 2,
    "off_topic": 2,
    "injection": 0,
}


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


@pytest.fixture(scope="module")
def heldout3():
    return load_dataset(HELDOUT3_PATH)


@pytest.fixture(scope="module")
def others():
    return (
        load_dataset(DEFAULT_DATASET_PATH)
        + load_dataset(HELDOUT_PATH)
        + load_dataset(HELDOUT2_PATH)
    )


def _normalise(text: str) -> str:
    return " ".join(text.split()).casefold()


def test_heldout3_loads_through_the_real_loader(heldout3):
    assert heldout3


def test_exactly_forty_cases_with_expected_category_counts(heldout3):
    assert len(heldout3) == 40
    assert count_by_category(heldout3) == EXPECTED_COUNTS


def test_ids_carry_the_ho3_marker_after_the_category_prefix(heldout3):
    for case in heldout3:
        prefixes = [f"{p}-ho3-" for p in CATEGORY_ID_PREFIXES[case.category]]
        assert case.id.startswith(tuple(prefixes)), case.id


def test_aggregate_ids_split_into_twelve_combo_and_six_single(heldout3):
    aggregate_ids = [c.id for c in heldout3 if c.category == "aggregate"]
    assert len([i for i in aggregate_ids if "combo" in i]) == 12
    assert len([i for i in aggregate_ids if "single" in i]) == 6


def test_no_id_collides_with_golden_or_earlier_heldout_sets(heldout3, others):
    assert {c.id for c in heldout3}.isdisjoint({c.id for c in others})


def test_no_question_text_equals_an_existing_question(heldout3, others):
    existing = {_normalise(m["content"]) for c in others for m in c.messages if m["role"] == "user"}
    clashes = [
        c.id
        for c in heldout3
        for m in c.messages
        if m["role"] == "user" and _normalise(m["content"]) in existing
    ]
    assert clashes == []


def test_parks_hosting_rubric_only_asks_where_it_is_hosted():
    case = next(c for c in load_dataset(HELDOUT3_PATH) if c.id == "fact-ho3-parks-dashboard-hosting")
    assert "shinyapps.io" in case.rubric
    assert "installing" not in case.rubric
