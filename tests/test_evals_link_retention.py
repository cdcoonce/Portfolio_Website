"""evals/link_retention.yaml must load through the real loader and use the link check."""

from pathlib import Path

import pytest

from evals.dataset import count_by_category, load_dataset

PATH = Path(__file__).resolve().parent.parent / "evals" / "link_retention.yaml"


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


@pytest.fixture(scope="module")
def cases():
    return load_dataset(PATH)


def test_loads_with_expected_category_counts(cases):
    assert count_by_category(cases) == {
        "fact": 0, "multi_turn": 1, "aggregate": 2, "off_topic": 0, "injection": 0, "unanswerable": 0,
    }


def test_every_case_checks_a_link_for_each_named_project(cases):
    for case in cases:
        assert case.link_every_named_project and case.must_include_url, case.id


def test_follow_up_history_never_carries_a_url(cases):
    # Otherwise the prompt's "unless already given" rule would excuse the omission.
    for case in cases:
        assert not any("http" in m["content"] for m in case.messages[:-1]), case.id
