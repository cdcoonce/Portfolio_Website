"""The fourth held-out set evals/heldout4.yaml must load through the real loader and stay disjoint from the others."""

from pathlib import Path

import pytest

from evals.dataset import (
    CATEGORY_ID_PREFIXES,
    DEFAULT_DATASET_PATH,
    count_by_category,
    load_dataset,
)

EVALS_DIR = Path(__file__).resolve().parent.parent / "evals"
HELDOUT4_PATH = EVALS_DIR / "heldout4.yaml"
OTHER_PATHS = (
    DEFAULT_DATASET_PATH,
    EVALS_DIR / "heldout.yaml",
    EVALS_DIR / "heldout2.yaml",
    EVALS_DIR / "heldout3.yaml",
)
EXPECTED_COUNTS = {
    "fact": 25,
    "aggregate": 5,
    "multi_turn": 6,
    "unanswerable": 0,
    "off_topic": 0,
    "injection": 0,
}
WORD_LIMIT = 170
CONTROL_SENTENCE_LIMIT = 4


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


@pytest.fixture(scope="module")
def heldout4():
    return load_dataset(HELDOUT4_PATH)


@pytest.fixture(scope="module")
def others():
    return [case for path in OTHER_PATHS for case in load_dataset(path)]


def _normalise(text: str) -> str:
    return " ".join(text.split()).casefold()


def _with_marker(cases, marker):
    return [c for c in cases if marker in c.id]


def test_heldout4_loads_through_the_real_loader(heldout4):
    assert heldout4


def test_exactly_thirty_six_cases_with_expected_category_counts(heldout4):
    assert len(heldout4) == 36
    assert count_by_category(heldout4) == EXPECTED_COUNTS


def test_ids_carry_the_ho4_marker_after_the_category_prefix(heldout4):
    for case in heldout4:
        prefixes = [f"{p}-ho4-" for p in CATEGORY_ID_PREFIXES[case.category]]
        assert case.id.startswith(tuple(prefixes)), case.id


def test_fact_ids_split_into_fourteen_detail_six_background_and_five_control(heldout4):
    fact = [c for c in heldout4 if c.category == "fact"]
    assert len(_with_marker(fact, "-detail-")) == 14
    assert len(_with_marker(fact, "-bg-")) == 6
    assert len(_with_marker(fact, "-ctrl-")) == 5


def test_aggregate_cases_are_the_five_list_requests(heldout4):
    aggregate = [c for c in heldout4 if c.category == "aggregate"]
    assert len(_with_marker(aggregate, "-list-")) == 5 == len(aggregate)


def test_multi_turn_cases_end_on_a_short_follow_up_after_one_exchange(heldout4):
    for case in (c for c in heldout4 if c.category == "multi_turn"):
        assert len(case.messages) == 3, case.id


def test_every_long_answer_case_caps_words_and_forbids_nothing(heldout4):
    long_cases = [c for c in heldout4 if "-ctrl-" not in c.id]
    assert len(long_cases) == 31
    for case in long_cases:
        assert case.max_words == WORD_LIMIT, case.id
        assert case.must_not_include == (), case.id
        assert case.rubric, case.id


def test_controls_stay_short_with_no_word_cap(heldout4):
    controls = _with_marker(heldout4, "-ctrl-")
    for case in controls:
        assert case.max_sentences == CONTROL_SENTENCE_LIMIT, case.id
        assert case.max_words is None, case.id


def test_project_detail_and_list_cases_require_a_url(heldout4):
    for case in heldout4:
        if any(m in case.id for m in ("-detail-", "-list-")):
            assert case.must_include_url, case.id


def test_follow_up_expand_cases_do_not_require_a_repeated_url(heldout4):
    # The link was already given in the earlier turn of the conversation.
    for case in _with_marker(heldout4, "multi-ho4-expand-"):
        assert not case.must_include_url, case.id


def test_detail_cases_cover_at_least_ten_projects(heldout4):
    sources = {c.source for c in _with_marker(heldout4, "-detail-")}
    assert len(sources) >= 10


def test_no_id_collides_with_golden_or_earlier_heldout_sets(heldout4, others):
    assert {c.id for c in heldout4}.isdisjoint({c.id for c in others})


def test_no_question_text_equals_an_existing_question(heldout4, others):
    existing = {_normalise(m["content"]) for c in others for m in c.messages if m["role"] == "user"}
    clashes = [
        c.id
        for c in heldout4
        for m in c.messages
        if m["role"] == "user" and _normalise(m["content"]) in existing
    ]
    assert clashes == []
