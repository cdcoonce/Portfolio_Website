"""The real evals/golden.yaml must load, validate and cover every category."""

import pytest

from evals.dataset import CATEGORIES, DEFAULT_DATASET_PATH, count_by_category, load_dataset

MINIMUM_CASES = 60


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


@pytest.fixture(scope="module")
def cases():
    if not DEFAULT_DATASET_PATH.exists():
        pytest.skip(f"{DEFAULT_DATASET_PATH} has not been written yet")
    return load_dataset()


def test_golden_dataset_validates_with_enough_cases(cases):
    assert len(cases) >= MINIMUM_CASES


def test_every_category_is_present(cases):
    counts = count_by_category(cases)
    missing = [category for category in CATEGORIES if counts[category] == 0]
    assert missing == []
    assert set(CATEGORIES) == {
        "fact", "multi_turn", "aggregate", "off_topic", "injection", "unanswerable"
    }
