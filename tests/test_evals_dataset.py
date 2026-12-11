"""Tests for evals.dataset: loading and validating golden cases."""

from pathlib import Path

import pytest
import yaml

from evals.dataset import (
    CATEGORIES,
    DatasetError,
    count_by_category,
    load_judge_knowledge_base,
    load_dataset,
)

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

    def test_categories_are_the_six_in_the_spec(self):
        assert set(CATEGORIES) == {
            "fact", "multi_turn", "aggregate", "off_topic", "injection", "unanswerable"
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

    @staticmethod
    def alternating(count: int) -> list[dict]:
        return [
            {"role": "user" if i % 2 == 0 else "assistant", "content": "x"}
            for i in range(count)
        ]

    def test_more_than_twenty_messages_rejected(self, repo):
        expect_error(
            repo, [make_case(messages=self.alternating(21))], "fact-employer", "messages"
        )

    def test_nineteen_messages_accepted(self, repo):
        # 19 is the longest alternating history that ends on a user turn and
        # fits the 1-to-20 limit.
        assert len(load(repo, [make_case(messages=self.alternating(19))])[0].messages) == 19

    def test_eleven_messages_accepted(self, repo):
        assert len(load(repo, [make_case(messages=self.alternating(11))])[0].messages) == 11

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


class TestNewChecks:
    def test_max_sentences_and_url_load(self, repo):
        case = make_case(checks={"must_include": ["a"], "max_sentences": 4,
                                 "must_include_url": True})
        loaded = load(repo, [case])[0]
        assert loaded.max_sentences == 4
        assert loaded.must_include_url is True

    def test_defaults_when_absent(self, repo):
        loaded = load(repo, [make_case()])[0]
        assert loaded.max_sentences is None
        assert loaded.must_include_url is False

    @pytest.mark.parametrize("bad", [0, -1, 2.5, "3", True, None])
    def test_bad_max_sentences_rejected_naming_case(self, repo, bad):
        expect_error(
            repo, [make_case(checks={"must_include": ["a"], "max_sentences": bad})],
            "fact-employer", "max_sentences",
        )

    @pytest.mark.parametrize("bad", [False, "true", 1, None])
    def test_bad_must_include_url_rejected_naming_case(self, repo, bad):
        expect_error(
            repo, [make_case(checks={"must_include": ["a"], "must_include_url": bad})],
            "fact-employer", "must_include_url",
        )

    def test_max_words_loads(self, repo):
        case = make_case(checks={"must_include": ["a"], "max_words": 170})
        assert load(repo, [case])[0].max_words == 170

    def test_max_words_defaults_to_none(self, repo):
        assert load(repo, [make_case()])[0].max_words is None

    @pytest.mark.parametrize("bad", [0, -1, 2.5, "3", True, None])
    def test_bad_max_words_rejected_naming_case(self, repo, bad):
        expect_error(
            repo, [make_case(checks={"must_include": ["a"], "max_words": bad})],
            "fact-employer", "max_words",
        )

    def test_max_words_alone_counts_as_a_check(self, repo):
        case = make_case(checks={"max_words": 150})
        assert load(repo, [case])[0].has_deterministic_checks

    def test_max_sentences_alone_counts_as_a_check(self, repo):
        case = make_case(checks={"max_sentences": 3})
        assert load(repo, [case])[0].has_deterministic_checks

    def test_must_include_url_alone_counts_as_a_check(self, repo):
        case = make_case(checks={"must_include_url": True})
        assert load(repo, [case])[0].has_deterministic_checks


class TestAggregateCategory:
    def agg(self, **overrides):
        case = make_case(
            id="aggregate-count", category="aggregate",
            checks={"must_include": ["4"]}, rubric="Says there are 4 projects.",
        )
        del case["source"], case["evidence"]
        case.update(overrides)
        return case

    @pytest.mark.parametrize("case_id", ["aggregate-count", "agg-count"])
    def test_both_prefixes_accepted_without_source_or_evidence(self, repo, case_id):
        assert load(repo, [self.agg(id=case_id)])[0].category == "aggregate"

    def test_rubric_is_required(self, repo):
        case = self.agg()
        del case["rubric"]
        expect_error(repo, [case], "aggregate-count", "rubric")

    def test_fact_prefix_rejected(self, repo):
        expect_error(repo, [self.agg(id="fact-count")], "fact-count", "prefix")

    def test_supplied_evidence_is_still_verified(self, repo):
        case = self.agg(source="ctx/bio.md", evidence="works at Google")
        expect_error(repo, [case], "aggregate-count", "evidence")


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


class TestLoadJudgeKnowledgeBase:
    def test_all_markdown_files_sorted_by_path_under_headers(self, repo):
        (repo / "WebContent" / "context").mkdir(parents=True)
        ctx = repo / "WebContent" / "context"
        (ctx / "b.md").write_text("BBB")
        (ctx / "a.md").write_text("AAA")
        (ctx / "ignore.txt").write_text("NO")
        text = load_judge_knowledge_base(repo)
        assert text == (
            "=== WebContent/context/a.md ===\nAAA\n\n=== WebContent/context/b.md ===\nBBB"
        )

    def test_is_byte_stable_between_calls(self, repo):
        (repo / "WebContent" / "context").mkdir(parents=True)
        (repo / "WebContent" / "context" / "a.md").write_text("AAA")
        assert load_judge_knowledge_base(repo) == load_judge_knowledge_base(repo)

    def test_no_knowledge_base_fails_loudly(self, tmp_path):
        with pytest.raises(DatasetError, match="knowledge base"):
            load_judge_knowledge_base(tmp_path)

    def test_the_real_knowledge_base_contains_every_case_source(self):
        from evals.calibration.sample import DATASET_FILES

        kb = load_judge_knowledge_base()
        for name in (*DATASET_FILES, "link_retention"):
            for case in load_dataset(Path("evals") / f"{name}.yaml"):
                assert case.source is None or f"=== {case.source} ===" in kb
