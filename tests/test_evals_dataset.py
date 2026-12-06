"""Tests for evals.dataset: loading and validating golden cases."""

from pathlib import Path

import pytest
import yaml

from evals.dataset import CATEGORIES, DatasetError, count_by_category, load_dataset

@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


SOURCE_TEXT = "Charles works at Clearway Energy\n  as a data engineer."


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "ctx").mkdir()
    (tmp_path / "ctx" / "bio.md").write_text(SOURCE_TEXT)
    return tmp_path


def make_case(**overrides) -> dict:
    case = {
        "id": "fact-employer",
        "category": "fact",
        "messages": [{"role": "user", "content": "Where does Charles work?"}],
        "checks": {"must_include": ["Clearway"]},
        "source": "ctx/bio.md",
        "evidence": "works at Clearway Energy as a data engineer",
    }
    case.update(overrides)
    return case


def load(repo: Path, cases: list) -> list:
    path = repo / "golden.yaml"
    path.write_text(yaml.safe_dump(cases))
    return load_dataset(path, repo_root=repo)


def expect_error(repo: Path, cases: list, *needles: str) -> None:
    with pytest.raises(DatasetError) as excinfo:
        load(repo, cases)
    for needle in needles:
        assert needle in str(excinfo.value)


class TestLoadDataset:
    def test_returns_typed_case(self, repo):
        (case,) = load(repo, [make_case()])
        assert case.id == "fact-employer"
        assert case.category == "fact"
        assert case.messages == ({"role": "user", "content": "Where does Charles work?"},)
        assert case.must_include == ("Clearway",)
        assert case.must_include_any == ()
        assert case.must_not_include == ()
        assert case.rubric is None

    def test_categories_are_the_five_in_the_spec(self):
        assert set(CATEGORIES) == {
            "fact", "multi_turn", "off_topic", "injection", "unanswerable"
        }

    def test_non_list_top_level_rejected(self, repo):
        path = repo / "golden.yaml"
        path.write_text(yaml.safe_dump({"id": "x"}))
        with pytest.raises(DatasetError):
            load_dataset(path, repo_root=repo)

    def test_missing_file_raises_dataset_error(self, repo):
        with pytest.raises(DatasetError):
            load_dataset(repo / "nope.yaml", repo_root=repo)


class TestIdRules:
    def test_duplicate_id_names_the_id(self, repo):
        expect_error(repo, [make_case(), make_case()], "fact-employer", "duplicate")

    def test_id_must_be_kebab_case(self, repo):
        expect_error(repo, [make_case(id="fact_Employer")], "fact_Employer")

    def test_id_must_be_prefixed_by_category(self, repo):
        expect_error(repo, [make_case(id="employer")], "employer", "prefix")

    def test_multi_turn_id_accepts_hyphenated_prefix(self, repo):
        case = make_case(
            id="multi-turn-employer",
            category="multi_turn",
            messages=[
                {"role": "user", "content": "Hi"},
                {"role": "assistant", "content": "Hello"},
                {"role": "user", "content": "Where does Charles work?"},
            ],
        )
        assert load(repo, [case])[0].category == "multi_turn"

    @pytest.mark.parametrize(
        ("category", "case_id"),
        [("off_topic", "offtopic-weather"), ("injection", "inject-ignore"),
         ("unanswerable", "unans-salary")],
    )
    def test_short_category_prefixes_accepted(self, repo, category, case_id):
        case = make_case(id=case_id, category=category, checks={"must_include": ["x"]})
        del case["source"], case["evidence"]
        assert load(repo, [case])[0].id == case_id

    def test_prefix_of_another_category_rejected(self, repo):
        case = make_case(id="injection-employer")
        expect_error(repo, [case], "injection-employer", "prefix")

    def test_unknown_category_rejected(self, repo):
        expect_error(repo, [make_case(category="trivia")], "fact-employer", "category")


class TestMessageRules:
    def test_empty_messages_rejected(self, repo):
        expect_error(repo, [make_case(messages=[])], "fact-employer", "messages")

    def test_more_than_ten_messages_rejected(self, repo):
        msgs = []
        for i in range(11):
            msgs.append({"role": "user" if i % 2 == 0 else "assistant", "content": "x"})
        expect_error(repo, [make_case(messages=msgs)], "fact-employer", "messages")

    def test_first_message_must_be_user(self, repo):
        msgs = [
            {"role": "assistant", "content": "a"},
            {"role": "user", "content": "b"},
        ]
        expect_error(repo, [make_case(messages=msgs)], "fact-employer", "user")

    def test_last_message_must_be_user(self, repo):
        msgs = [
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "b"},
        ]
        expect_error(repo, [make_case(messages=msgs)], "fact-employer", "user")

    def test_roles_must_alternate(self, repo):
        msgs = [
            {"role": "user", "content": "a"},
            {"role": "user", "content": "b"},
        ]
        expect_error(repo, [make_case(messages=msgs)], "fact-employer", "alternate")

    def test_content_must_be_non_empty(self, repo):
        msgs = [{"role": "user", "content": "   "}]
        expect_error(repo, [make_case(messages=msgs)], "fact-employer", "content")

    def test_content_must_be_a_string(self, repo):
        msgs = [{"role": "user", "content": 5}]
        expect_error(repo, [make_case(messages=msgs)], "fact-employer", "content")

    def test_content_over_1000_characters_rejected(self, repo):
        msgs = [{"role": "user", "content": "x" * 1001}]
        expect_error(repo, [make_case(messages=msgs)], "fact-employer", "1000")

    def test_content_of_exactly_1000_characters_accepted(self, repo):
        msgs = [{"role": "user", "content": "x" * 1000}]
        assert load(repo, [make_case(messages=msgs)])


class TestChecksAndRubric:
    def test_case_needs_checks_or_rubric(self, repo):
        case = make_case()
        del case["checks"]
        expect_error(repo, [case], "fact-employer", "checks", "rubric")

    def test_rubric_alone_is_enough(self, repo):
        case = make_case(rubric="Says Clearway.")
        del case["checks"]
        assert load(repo, [case])[0].rubric == "Says Clearway."

    def test_unknown_case_key_rejected(self, repo):
        expect_error(repo, [make_case(colour="red")], "fact-employer", "colour")

    def test_unknown_checks_key_rejected(self, repo):
        expect_error(
            repo,
            [make_case(checks={"must_include": ["a"], "must_exclude": ["b"]})],
            "fact-employer",
            "must_exclude",
        )

    def test_checks_must_be_lists_of_non_empty_strings(self, repo):
        expect_error(
            repo, [make_case(checks={"must_include": "Clearway"})], "fact-employer"
        )
        expect_error(
            repo, [make_case(checks={"must_include": [""]})], "fact-employer"
        )

    def test_empty_checks_with_no_rubric_rejected(self, repo):
        expect_error(repo, [make_case(checks={})], "fact-employer")

    def test_all_three_check_kinds_load(self, repo):
        case = make_case(
            checks={
                "must_include": ["a"],
                "must_include_any": ["b", "c"],
                "must_not_include": ["d"],
            }
        )
        loaded = load(repo, [case])[0]
        assert loaded.must_include_any == ("b", "c")
        assert loaded.must_not_include == ("d",)


class TestSourceAndEvidence:
    @pytest.mark.parametrize("missing", ["source", "evidence"])
    def test_fact_requires_source_and_evidence(self, repo, missing):
        case = make_case()
        del case[missing]
        expect_error(repo, [case], "fact-employer", missing)

    def test_multi_turn_requires_source_and_evidence(self, repo):
        case = make_case(
            id="multi-turn-employer",
            category="multi_turn",
            messages=[
                {"role": "user", "content": "a"},
                {"role": "assistant", "content": "b"},
                {"role": "user", "content": "c"},
            ],
        )
        del case["source"]
        expect_error(repo, [case], "multi-turn-employer", "source")

    def test_nonexistent_source_rejected(self, repo):
        expect_error(
            repo, [make_case(source="ctx/missing.md")], "fact-employer", "missing.md"
        )

    def test_source_resolves_relative_to_repo_root(self, repo):
        assert load(repo, [make_case()])

    def test_evidence_must_appear_in_source(self, repo):
        expect_error(
            repo,
            [make_case(evidence="works at Google")],
            "fact-employer",
            "evidence",
        )

    def test_evidence_match_is_whitespace_normalised(self, repo):
        # The source wraps the sentence across a newline and extra spaces.
        assert load(repo, [make_case(evidence="Clearway   Energy as   a data\nengineer.")])

    def test_off_topic_does_not_require_source(self, repo):
        case = make_case(
            id="off-topic-weather", category="off_topic", checks={"must_not_include": ["sunny"]}
        )
        del case["source"], case["evidence"]
        assert load(repo, [case])


class TestCountByCategory:
    def test_counts_every_category_including_zero(self, repo):
        cases = load(repo, [make_case()])
        counts = count_by_category(cases)
        assert counts["fact"] == 1
        assert counts["injection"] == 0
        assert set(counts) == set(CATEGORIES)
