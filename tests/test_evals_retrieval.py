"""Tests for evals.retrieval: project documents, BM25 ranking, RAG prompt, recall report."""

import math
from pathlib import Path

import pytest

from evals.dataset import Case
from evals.retrieval import (
    SYSTEM_SPLIT_SENTINEL,
    Bm25Index,
    ProjectIndex,
    build_rag_prompt,
    retrieval_query,
    retrieval_report,
    tokenise,
)
from evals.runner import load_lambda_function


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


@pytest.fixture(scope="module")
def lambda_module():
    return load_lambda_function()


@pytest.fixture(scope="module")
def real_kb(lambda_module) -> dict:
    return lambda_module.load_knowledge_base()


def project(title: str, summary: str, tech: str, **extra) -> dict:
    return {
        "title": title,
        "type": "Independent",
        "featured": False,
        "date": extra.pop("date", "Jan 2025"),
        "summary": summary,
        "key_results": extra.pop("key_results", ""),
        "technologies": [tech],
        "url": extra.pop("url", f"https://example.test/{title.lower().replace(' ', '-')}"),
        "skills_demonstrated": extra.pop("skills_demonstrated", []),
        **extra,
    }


@pytest.fixture
def tiny_kb() -> dict:
    return {
        "person": {"name": "Pat Doe", "title": "Engineer", "bio": "Pat builds pipelines."},
        "skills": [{"category": "Orchestration", "tools": ["Dagster", "Prefect"]}],
        "projects": [
            project("Sleep Study", "Statistics on sleep deprivation.", "**Stats:** statsmodels"),
            project("Oura Pipeline", "Ring data ingestion with Dagster assets.", "**Orchestration:** Dagster"),
            project("Pivot Report", "Excel pivot tables for sales.", "**Excel:** pivot tables"),
        ],
        "testimonials": [
            {"quote": "Great colleague.", "author": "Sam", "title": "Lead", "company": "Acme"}
        ],
    }


def user(text: str) -> dict:
    return {"role": "user", "content": text}


def assistant(text: str) -> dict:
    return {"role": "assistant", "content": text}


class TestTokenise:
    def test_lowercases_and_splits_on_non_alphanumerics(self):
        assert tokenise("Dagster-powered, ETL (2026)!") == ["dagster", "powered", "etl", "2026"]

    def test_drops_stopwords_but_keeps_content_words(self):
        assert tokenise("What are the tools used in it?") == ["tools", "used"]


class TestBm25Index:
    def test_score_matches_the_okapi_formula_with_k1_1_5_and_b_0_75(self):
        index = Bm25Index({"a": "xray yankee", "b": "zulu"})
        ((best_id, best_score), _) = index.rank("xray")
        idf = math.log(1 + (2 - 1 + 0.5) / (1 + 0.5))
        avgdl = 1.5
        expected = idf * (1 * 2.5) / (1 + 1.5 * (1 - 0.75 + 0.75 * 2 / avgdl))
        assert best_id == "a"
        assert best_score == pytest.approx(expected)

    def test_higher_term_frequency_in_a_shorter_document_ranks_first(self):
        index = Bm25Index(
            {
                "a": "dagster pipeline oura ring",
                "b": "excel pivot tables",
                "c": "dagster dagster sensors",
            }
        )
        assert [doc for doc, _ in index.rank("dagster")] == ["c", "a", "b"]

    def test_rare_terms_outweigh_common_terms(self):
        index = Bm25Index({"a": "python common", "b": "python common", "c": "python rare"})
        assert index.rank("common rare python")[0][0] == "c"

    def test_ties_break_by_doc_id_and_all_documents_are_ranked(self):
        index = Bm25Index({"b": "same", "a": "same", "c": "other"})
        ranked = index.rank("same")
        assert [doc for doc, _ in ranked] == ["a", "b", "c"]
        assert ranked[0][1] == ranked[1][1] > ranked[2][1] == 0.0

    def test_query_with_no_known_terms_ranks_by_doc_id_with_zero_scores(self):
        index = Bm25Index({"b": "one", "a": "two"})
        assert index.rank("nothing here") == [("a", 0.0), ("b", 0.0)]

    def test_stopword_only_query_scores_zero(self):
        index = Bm25Index({"a": "one"})
        assert index.rank("the and of") == [("a", 0.0)]


class TestRetrievalQuery:
    def test_single_user_message_is_the_query(self):
        assert retrieval_query([user("Tell me about Oura")]) == "Tell me about Oura"

    def test_includes_the_previous_user_message_so_follow_ups_keep_their_topic(self):
        messages = [
            user("Tell me about the Oura pipeline"),
            assistant("It ingests ring data. See the repo."),
            user("what tools did it use?"),
        ]
        query = retrieval_query(messages)
        assert "what tools did it use?" in query
        assert "Oura pipeline" in query

    def test_only_the_last_two_user_messages_count(self):
        messages = [user("first"), assistant("a"), user("second"), assistant("b"), user("third")]
        query = retrieval_query(messages)
        assert "second" in query and "third" in query and "first" not in query

    def test_includes_the_assistant_message_immediately_before_the_last_user_message(self):
        messages = [user("the last one"), assistant("Synthetic Signal Observatory"), user("tools?")]
        assert retrieval_query(messages) == "the last one\nSynthetic Signal Observatory\ntools?"

    def test_older_assistant_messages_are_not_part_of_the_query(self):
        messages = [
            user("q1"), assistant("old-assistant-words"), user("q2"),
            assistant("recent-assistant-words"), user("q3"),
        ]
        query = retrieval_query(messages)
        assert "recent-assistant-words" in query
        assert "old-assistant-words" not in query

    def test_single_message_has_no_assistant_part(self):
        assert retrieval_query([user("only")]) == "only"


class TestProjectIndex:
    def test_one_document_per_project_in_knowledge_base_order(self, lambda_module, real_kb):
        index = ProjectIndex.from_knowledge_base(lambda_module, real_kb)
        assert [d.title for d in index.docs] == [p["title"] for p in real_kb["projects"]]
        assert len({d.doc_id for d in index.docs}) == len(real_kb["projects"])

    def test_concatenated_documents_reproduce_the_production_projects_section(
        self, lambda_module, real_kb
    ):
        prompt = lambda_module.build_system_prompt(real_kb)
        start = prompt.index("## Projects (")
        start = prompt.index("\n", start) + 1
        end = prompt.index("\n\n## Technology Index")
        index = ProjectIndex.from_knowledge_base(lambda_module, real_kb)
        assert "\n".join(d.text for d in index.docs) == prompt[start:end]

    def test_ids_are_title_slugs(self, lambda_module, tiny_kb):
        index = ProjectIndex.from_knowledge_base(lambda_module, tiny_kb)
        assert [d.doc_id for d in index.docs] == ["sleep-study", "oura-pipeline", "pivot-report"]

    def test_top_ids_follow_the_bm25_ranking_of_the_conversation_query(
        self, lambda_module, tiny_kb
    ):
        index = ProjectIndex.from_knowledge_base(lambda_module, tiny_kb)
        assert index.top_ids([user("Which project uses Dagster?")], 2)[0] == "oura-pipeline"

    def test_follow_up_retrieves_the_project_under_discussion(self, lambda_module, tiny_kb):
        index = ProjectIndex.from_knowledge_base(lambda_module, tiny_kb)
        messages = [
            user("Tell me about the sleep study"),
            assistant("It analyses sleep deprivation."),
            user("which tools did it use?"),
        ]
        assert index.top_ids(messages, 1) == ["sleep-study"]
        # Alone, the follow-up matches nothing and ties break by doc id.
        assert index.top_ids([user("which tools did it use?")], 1) == ["oura-pipeline"]


def production_section(prompt: str, heading: str, next_heading: str) -> str:
    start = prompt.index(heading)
    return prompt[start : prompt.index(next_heading)]


class TestBuildRagPrompt:
    def build(self, lambda_module, kb, messages=None, **kwargs):
        kwargs.setdefault("top_k", 1)
        kwargs.setdefault("include_index", False)
        return build_rag_prompt(
            lambda_module, kb, messages or [user("Which project uses Dagster?")], **kwargs
        )

    def test_instructions_are_last_and_byte_identical_to_production(self, lambda_module, real_kb):
        prompt = lambda_module.build_system_prompt(real_kb)
        instructions = prompt[prompt.index("## Instructions") :]
        prefix, suffix = self.build(lambda_module, real_kb, [user("Tell me about Oura")])
        assembled = prefix + "\n\n" + suffix
        assert assembled.endswith("\n\n" + instructions)
        assert assembled.count("## Instructions") == 1
        assert instructions not in prefix

    def test_sections_follow_production_order_with_retrieved_projects_before_instructions(
        self, lambda_module, real_kb
    ):
        prefix, suffix = self.build(
            lambda_module, real_kb, [user("Tell me about Oura")], include_index=True
        )
        assembled = prefix + "\n\n" + suffix
        headings = [
            "## Skills (",
            "## Project Catalogue (",
            "## Technology Index",
            "## Project Index",
            "## Testimonials from Colleagues",
            "## Retrieved Projects",
            "## Instructions",
        ]
        positions = [assembled.index(h) for h in headings]
        assert positions == sorted(positions)
        assert "## Retrieved Projects" not in prefix
        assert suffix.startswith("## Retrieved Projects")

    def test_prefix_holds_bio_skills_testimonials_and_catalogue_of_all_projects(
        self, lambda_module, tiny_kb
    ):
        prefix, _ = self.build(lambda_module, tiny_kb)
        assert "Pat builds pipelines." in prefix
        assert "- Orchestration: Dagster, Prefect" in prefix
        assert '"Great colleague." -- Sam, Lead, Acme' in prefix
        for p in tiny_kb["projects"]:
            assert p["title"] in prefix and p["url"] in prefix and p["date"] in prefix

    def test_prefix_has_no_project_detail(self, lambda_module, tiny_kb):
        prefix, _ = self.build(lambda_module, tiny_kb)
        for p in tiny_kb["projects"]:
            assert p["summary"] not in prefix

    def test_prefix_does_not_depend_on_the_question(self, lambda_module, tiny_kb):
        a, _ = self.build(lambda_module, tiny_kb, [user("Dagster?")])
        b, _ = self.build(lambda_module, tiny_kb, [user("Excel pivot tables?")])
        assert a == b

    def test_technology_index_is_in_the_prefix_only_when_requested(self, lambda_module, real_kb):
        prompt = lambda_module.build_system_prompt(real_kb)
        index_section = production_section(
            prompt, "## Technology Index", "\n\n## Testimonials from Colleagues"
        )
        without, _ = self.build(lambda_module, real_kb, include_index=False)
        with_index, _ = self.build(lambda_module, real_kb, include_index=True)
        assert "## Technology Index" not in without
        assert index_section in with_index

    @pytest.mark.parametrize("include_index", [False, True])
    def test_project_index_is_in_the_prefix_for_both_arms_and_identical_to_production(
        self, lambda_module, real_kb, include_index
    ):
        prompt = lambda_module.build_system_prompt(real_kb)
        section = production_section(
            prompt, "## Project Index", "\n\n## Testimonials from Colleagues"
        )
        prefix, suffix = self.build(lambda_module, real_kb, include_index=include_index)
        assert section in prefix
        assert "## Project Index" not in suffix
        assert prefix.index("## Project Index") < prefix.index("## Testimonials from Colleagues")

    def test_technology_index_precedes_the_project_index_in_the_prefix(
        self, lambda_module, real_kb
    ):
        prefix, _ = self.build(lambda_module, real_kb, include_index=True)
        assert prefix.index("## Technology Index") < prefix.index("## Project Index")

    def test_project_index_heading_missing_from_production_is_rejected(
        self, lambda_module, real_kb
    ):
        class Stripped:
            @staticmethod
            def build_system_prompt(kb):
                return lambda_module.build_system_prompt(kb).replace(
                    "## Project Index", "## Renamed"
                )

        with pytest.raises(ValueError, match="Project Index"):
            build_rag_prompt(
                Stripped, real_kb, [user("x")], top_k=1, include_index=False
            )

    def test_suffix_has_the_top_k_documents_in_rank_order_and_no_others(
        self, lambda_module, tiny_kb
    ):
        index = ProjectIndex.from_knowledge_base(lambda_module, tiny_kb)
        messages = [user("Dagster sleep statistics")]
        ranked = index.top_ids(messages, 2)
        _, suffix = self.build(lambda_module, tiny_kb, messages, top_k=2)
        docs = {d.doc_id: d for d in index.docs}
        assert suffix.startswith("## Retrieved Projects")
        first, second = (suffix.index(docs[i].text) for i in ranked)
        assert first < second
        (excluded,) = [d for d in index.docs if d.doc_id not in ranked]
        assert excluded.text not in suffix

    def test_suffix_says_other_projects_exist_but_are_not_shown(self, lambda_module, tiny_kb):
        _, suffix = self.build(lambda_module, tiny_kb)
        assert "most relevant" in suffix
        assert "Project Catalogue" in suffix and "not shown" in suffix

    def test_retrieved_document_text_is_identical_to_the_production_rendering(
        self, lambda_module, real_kb
    ):
        prompt = lambda_module.build_system_prompt(real_kb)
        _, suffix = self.build(lambda_module, real_kb, [user("oura ring sleep")], top_k=3)
        index = ProjectIndex.from_knowledge_base(lambda_module, real_kb)
        for doc_id in index.top_ids([user("oura ring sleep")], 3):
            (doc,) = [d for d in index.docs if d.doc_id == doc_id]
            assert doc.text in prompt and doc.text in suffix

    def test_top_k_larger_than_the_catalogue_returns_every_project(self, lambda_module, tiny_kb):
        _, suffix = self.build(lambda_module, tiny_kb, top_k=99)
        for p in tiny_kb["projects"]:
            assert p["summary"] in suffix

    def test_top_k_below_one_is_rejected(self, lambda_module, tiny_kb):
        with pytest.raises(ValueError):
            self.build(lambda_module, tiny_kb, top_k=0)

    def test_the_split_sentinel_never_appears_in_either_half(self, lambda_module, tiny_kb):
        prefix, suffix = self.build(lambda_module, tiny_kb)
        assert SYSTEM_SPLIT_SENTINEL not in prefix
        assert SYSTEM_SPLIT_SENTINEL not in suffix


@pytest.fixture
def report_repo(tmp_path: Path) -> Path:
    context = tmp_path / "WebContent" / "context"
    context.mkdir(parents=True)
    (context / "oura.md").write_text("# Oura Pipeline\n\n## Summary\nx\n")
    (context / "sleep.md").write_text("# Sleep Study\n\n## Summary\nx\n")
    (context / "bio.md").write_text("# Pat Doe\n\n## Bio\nx\n")
    return tmp_path


def case(case_id: str, question: str, source: str | None, category: str = "fact") -> Case:
    return Case(
        id=case_id,
        category=category,
        messages=({"role": "user", "content": question},),
        must_include=("x",),
        source=source,
    )


class TestRetrievalReport:
    def build(self, lambda_module, tiny_kb, report_repo, cases, top_k=1):
        index = ProjectIndex.from_knowledge_base(lambda_module, tiny_kb)
        return retrieval_report(
            cases, index, lambda_module=lambda_module, top_k=top_k, repo_root=report_repo
        )

    def test_marks_hits_and_misses_and_computes_recall(self, lambda_module, tiny_kb, report_repo):
        cases = [
            case("fact-hit", "Which project uses Dagster assets?", "WebContent/context/oura.md"),
            case("fact-miss", "Dagster assets ring ingestion", "WebContent/context/sleep.md"),
        ]
        report = self.build(lambda_module, tiny_kb, report_repo, cases)
        by_id = {row.case_id: row for row in report.rows}
        assert by_id["fact-hit"].hit is True
        assert by_id["fact-hit"].retrieved == ["oura-pipeline"]
        assert by_id["fact-miss"].hit is False
        assert report.recall == pytest.approx(0.5)
        assert report.top_k == 1

    def test_cases_without_a_project_source_are_excluded_and_counted(
        self, lambda_module, tiny_kb, report_repo
    ):
        cases = [
            case("fact-bio", "Where does Pat work?", "WebContent/context/bio.md"),
            case("unanswerable-x", "Salary?", None, category="unanswerable"),
            case("fact-oura", "Oura Dagster", "WebContent/context/oura.md"),
        ]
        report = self.build(lambda_module, tiny_kb, report_repo, cases)
        assert [row.case_id for row in report.rows] == ["fact-oura"]
        assert report.excluded == ["fact-bio", "unanswerable-x"]
        assert report.recall == 1.0

    def test_recall_is_none_when_no_case_has_a_project_source(
        self, lambda_module, tiny_kb, report_repo
    ):
        report = self.build(lambda_module, tiny_kb, report_repo, [case("fact-bio", "q", None)])
        assert report.recall is None

    def test_retrieval_uses_the_conversation_not_just_the_last_message(
        self, lambda_module, tiny_kb, report_repo
    ):
        follow_up = Case(
            id="multi-turn-follow-up",
            category="multi_turn",
            messages=(
                {"role": "user", "content": "Tell me about the Oura pipeline"},
                {"role": "assistant", "content": "It ingests ring data."},
                {"role": "user", "content": "which tools did it use?"},
            ),
            must_include=("x",),
            source="WebContent/context/oura.md",
        )
        report = self.build(lambda_module, tiny_kb, report_repo, [follow_up])
        assert report.rows[0].hit is True

    def test_format_lists_each_case_and_the_recall_line(self, lambda_module, tiny_kb, report_repo):
        cases = [
            case("fact-hit", "Dagster assets", "WebContent/context/oura.md"),
            case("fact-bio", "Where?", "WebContent/context/bio.md"),
        ]
        text = self.build(lambda_module, tiny_kb, report_repo, cases).format()
        assert "fact-hit" in text and "HIT" in text and "oura-pipeline" in text
        assert "recall@1: 1/1 = 100.0%" in text
        assert "excluded (no project source): 1" in text
