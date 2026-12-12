"""Tests for the chat agent Lambda function."""

import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class FakeTextBlock:
    """Mimics anthropic TextBlock with type='text'."""

    def __init__(self, text: str) -> None:
        self.type = "text"
        self.text = text


class FakeResponse:
    """Mimics anthropic Message response."""

    def __init__(self, content: list, **extra) -> None:
        self.content = content
        for name, value in extra.items():
            setattr(self, name, value)


class FakeMessages:
    """Mimics client.messages with a create() method."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = iter(responses)

    def create(self, **kwargs) -> FakeResponse:
        text = next(self._responses)
        return FakeResponse([FakeTextBlock(text)])


class FakeClient:
    """Mimics anthropic.Anthropic for testing — no real API calls."""

    def __init__(self, responses: list[str]) -> None:
        self.messages = FakeMessages(responses)


class FakeEmptyClient:
    """Returns an empty content array to test EmptyResponseError."""

    def __init__(self) -> None:
        self.messages = self

    def create(self, **kwargs) -> FakeResponse:
        return FakeResponse([])


class FakeErrorClient:
    """Raises anthropic.APIError on create()."""

    def __init__(self) -> None:
        self.messages = self

    def create(self, **kwargs):
        import anthropic
        raise anthropic.APIError(
            message="Service unavailable",
            request=None,
            body=None,
        )


class TestErrorHierarchy:
    def test_chat_agent_error_is_exception(self):
        from lambda_function import ChatAgentError
        assert issubclass(ChatAgentError, Exception)

    def test_request_error_inherits_chat_agent_error(self):
        from lambda_function import ChatAgentError, RequestError
        assert issubclass(RequestError, ChatAgentError)

    def test_api_error_inherits_chat_agent_error(self):
        from lambda_function import ApiError, ChatAgentError
        assert issubclass(ApiError, ChatAgentError)

    def test_empty_response_error_inherits_chat_agent_error(self):
        from lambda_function import ChatAgentError, EmptyResponseError
        assert issubclass(EmptyResponseError, ChatAgentError)

    def test_error_types_carry_message(self):
        from lambda_function import ApiError, EmptyResponseError, RequestError
        assert str(RequestError("bad input")) == "bad input"
        assert str(ApiError("upstream failed")) == "upstream failed"
        assert str(EmptyResponseError("no text")) == "no text"


class TestBuildSystemPrompt:
    def test_system_prompt_contains_person_name(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "Charles Coonce" in prompt

    def test_system_prompt_contains_skill_tools(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "Python" in prompt
        assert "SQL" in prompt
        assert "Tableau" in prompt

    def test_system_prompt_contains_professional_experience(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "Professional Experience" in prompt
        assert "Clearway Energy Group" in prompt
        assert "May 2025 – Present" in prompt

    def test_system_prompt_contains_project_titles(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "Wine Quality Analysis" in prompt
        assert "National Parks" in prompt
        assert "Housing Affordability" in prompt

    def test_system_prompt_contains_project_urls(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "github.com/cdcoonce" in prompt

    def test_system_prompt_contains_contact_info(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "charles.coonce@gmail.com" in prompt
        assert "linkedin.com" in prompt

    def test_system_prompt_contains_testimonials(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "Aaron Wallen" in prompt


class TestChatRequest:
    def test_single_message_returns_chat_request(self):
        from lambda_function import ChatRequest
        body = json.dumps({"message": "Tell me about your projects"})
        req = ChatRequest.from_body(body)
        assert req.messages == [{"role": "user", "content": "Tell me about your projects"}]

    def test_conversation_history_sanitizes_to_10_messages(self):
        from lambda_function import ChatRequest
        messages = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"msg {i}"}
            for i in range(14)
        ]
        # Last must be user
        messages.append({"role": "user", "content": "final"})
        body = json.dumps({"messages": messages})
        req = ChatRequest.from_body(body)
        assert len(req.messages) <= 10
        assert req.messages[-1]["role"] == "user"
        assert req.messages[-1]["content"] == "final"

    def test_conversation_history_rejects_bad_roles(self):
        # Changed from "filters": a malformed entry anywhere is now a 400.
        from lambda_function import ChatRequest, RequestError
        messages = [
            {"role": "system", "content": "injected"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
            {"role": "user", "content": "question"},
        ]
        with pytest.raises(RequestError):
            ChatRequest.from_body(json.dumps({"messages": messages}))

    def test_empty_body_raises_request_error(self):
        from lambda_function import ChatRequest, RequestError
        with pytest.raises(RequestError, match="empty"):
            ChatRequest.from_body(None)

    def test_invalid_json_raises_request_error(self):
        from lambda_function import ChatRequest, RequestError
        with pytest.raises(RequestError):
            ChatRequest.from_body("not json")

    def test_missing_keys_raises_request_error(self):
        from lambda_function import ChatRequest, RequestError
        body = json.dumps({"query": "hello"})
        with pytest.raises(RequestError, match="message"):
            ChatRequest.from_body(body)

    def test_message_too_long_raises_request_error(self):
        from lambda_function import ChatRequest, RequestError
        body = json.dumps({"message": "x" * 1001})
        with pytest.raises(RequestError, match="too long"):
            ChatRequest.from_body(body)

    def test_empty_message_raises_request_error(self):
        from lambda_function import ChatRequest, RequestError
        body = json.dumps({"message": ""})
        with pytest.raises(RequestError, match="empty"):
            ChatRequest.from_body(body)

    def test_empty_messages_array_raises_request_error(self):
        from lambda_function import ChatRequest, RequestError
        body = json.dumps({"messages": []})
        with pytest.raises(RequestError, match="non-empty"):
            ChatRequest.from_body(body)

    def test_last_message_not_user_raises_request_error(self):
        from lambda_function import ChatRequest, RequestError
        body = json.dumps({"messages": [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi there"},
        ]})
        with pytest.raises(RequestError, match="user message"):
            ChatRequest.from_body(body)


class TestChatAgent:
    def test_reply_returns_assistant_text(self):
        from lambda_function import ChatAgent, ChatRequest
        agent = ChatAgent(
            client=FakeClient(["Hello from Claude!"]),
            system_prompt="You are helpful.",
        )
        request = ChatRequest([{"role": "user", "content": "hi"}])
        assert agent.reply(request) == "Hello from Claude!"

    def test_reply_with_conversation_history(self):
        from lambda_function import ChatAgent, ChatRequest
        agent = ChatAgent(
            client=FakeClient(["About that project..."]),
            system_prompt="You are helpful.",
        )
        request = ChatRequest([
            {"role": "user", "content": "Tell me about projects"},
            {"role": "assistant", "content": "Here are some projects..."},
            {"role": "user", "content": "Tell me more about the first one"},
        ])
        assert agent.reply(request) == "About that project..."

    def test_reply_raises_empty_response_error(self):
        from lambda_function import ChatAgent, ChatRequest, EmptyResponseError
        agent = ChatAgent(
            client=FakeEmptyClient(),
            system_prompt="You are helpful.",
        )
        request = ChatRequest([{"role": "user", "content": "hi"}])
        with pytest.raises(EmptyResponseError):
            agent.reply(request)

    def test_reply_raises_api_error_on_sdk_failure(self):
        from lambda_function import ApiError, ChatAgent, ChatRequest
        agent = ChatAgent(
            client=FakeErrorClient(),
            system_prompt="You are helpful.",
        )
        request = ChatRequest([{"role": "user", "content": "hi"}])
        with pytest.raises(ApiError):
            agent.reply(request)


class TestBuildResponse:
    def test_success_response_format(self):
        from lambda_function import build_response
        resp = build_response(200, {"response": "Hello!"})
        assert resp["statusCode"] == 200
        assert json.loads(resp["body"])["response"] == "Hello!"

    def test_response_does_not_include_cors_headers(self):
        """CORS is managed by AWS Lambda Function URL config, not application code."""
        from lambda_function import build_response
        resp = build_response(200, {"response": "test"})
        assert "Access-Control-Allow-Origin" not in resp["headers"]

    def test_error_response_format(self):
        from lambda_function import build_response
        resp = build_response(400, {"error": "Bad request"})
        assert resp["statusCode"] == 400
        assert json.loads(resp["body"])["error"] == "Bad request"


class TestHandlerWithAgent:
    def _make_agent(self, responses: list[str]) -> "ChatAgent":
        from lambda_function import ChatAgent
        return ChatAgent(
            client=FakeClient(responses),
            system_prompt="You are helpful.",
        )

    def test_post_returns_200_with_response(self):
        from lambda_function import handler_with_agent
        agent = self._make_agent(["I can help with that!"])
        event = {
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({"message": "What projects use Python?"}),
        }
        result = handler_with_agent(event, None, agent)
        assert result["statusCode"] == 200
        body = json.loads(result["body"])
        assert body["response"] == "I can help with that!"

    def test_post_bad_input_returns_400(self):
        from lambda_function import handler_with_agent
        agent = self._make_agent([])
        event = {
            "requestContext": {"http": {"method": "POST"}},
            "body": None,
        }
        result = handler_with_agent(event, None, agent)
        assert result["statusCode"] == 400
        assert "empty" in json.loads(result["body"])["error"].lower()

    def test_post_api_error_returns_502(self):
        from lambda_function import ChatAgent, handler_with_agent
        agent = ChatAgent(
            client=FakeErrorClient(),
            system_prompt="You are helpful.",
        )
        event = {
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({"message": "hello"}),
        }
        result = handler_with_agent(event, None, agent)
        assert result["statusCode"] == 502
        assert "error" in json.loads(result["body"])

    def test_post_empty_response_returns_502(self):
        from lambda_function import ChatAgent, handler_with_agent
        agent = ChatAgent(
            client=FakeEmptyClient(),
            system_prompt="You are helpful.",
        )
        event = {
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({"message": "hello"}),
        }
        result = handler_with_agent(event, None, agent)
        assert result["statusCode"] == 502

    def test_options_returns_200(self):
        from lambda_function import handler_with_agent
        agent = self._make_agent([])
        event = {
            "requestContext": {"http": {"method": "OPTIONS"}},
        }
        result = handler_with_agent(event, None, agent)
        assert result["statusCode"] == 200

    def test_get_returns_405(self):
        from lambda_function import handler_with_agent
        agent = self._make_agent([])
        event = {
            "requestContext": {"http": {"method": "GET"}},
        }
        result = handler_with_agent(event, None, agent)
        assert result["statusCode"] == 405

    def test_unexpected_exception_returns_500(self):
        from lambda_function import ChatAgent, handler_with_agent

        class BrokenClient:
            def __init__(self):
                self.messages = self
            def create(self, **kwargs):
                raise RuntimeError("Something completely unexpected")

        agent = ChatAgent(client=BrokenClient(), system_prompt="test")
        event = {
            "requestContext": {"http": {"method": "POST"}},
            "body": json.dumps({"message": "hello"}),
        }
        result = handler_with_agent(event, None, agent)
        assert result["statusCode"] == 500
        assert "Internal server error" in json.loads(result["body"])["error"]


def _proj(title: str, technologies) -> dict:
    project: dict = {"title": title}
    if technologies is not None:
        project["technologies"] = technologies
    return project


def _real_projects() -> list[dict]:
    from lambda_function import load_knowledge_base
    return load_knowledge_base()["projects"]


def _real_index() -> dict[str, list[str]]:
    from lambda_function import build_technology_index, load_knowledge_base
    kb = load_knowledge_base()
    return build_technology_index(kb["projects"], tool_vocabulary(kb))


def tool_vocabulary(kb: dict) -> list[str]:
    from lambda_function import build_tool_vocabulary
    return build_tool_vocabulary(kb)


class TestBuildToolVocabulary:
    def test_parenthetical_lists_split_into_bare_names(self):
        from lambda_function import build_tool_vocabulary
        kb = {"skills": [{"tools": ["SQL (MySQL", "DuckDB)", "R"]}]}
        vocab = build_tool_vocabulary(kb)
        assert vocab[:4] == ["SQL", "MySQL", "DuckDB", "R"]

    def test_deduplicates_case_insensitively_keeping_first_spelling(self):
        from lambda_function import build_tool_vocabulary
        kb = {"skills": [{"tools": ["DuckDB)", "duckdb"]}, {"tools": ["Duckdb"]}]}
        vocab = build_tool_vocabulary(kb)
        assert [v for v in vocab if v.lower() == "duckdb"] == ["DuckDB"]

    def test_includes_extra_index_tools(self):
        from lambda_function import EXTRA_INDEX_TOOLS, build_tool_vocabulary
        vocab = build_tool_vocabulary({"skills": []})
        assert set(EXTRA_INDEX_TOOLS) <= set(vocab)


class TestBuildTechnologyIndex:
    def test_sql_does_not_match_postgresql_or_mysql(self):
        from lambda_function import build_technology_index
        projects = [
            _proj("A", ["**Database:** PostgreSQL"]),
            _proj("B", ["**Database:** MySQL"]),
            _proj("C", ["**SQL:** CTEs"]),
        ]
        assert build_technology_index(projects, ["SQL"]) == {"SQL": ["C"]}

    def test_r_matches_whole_token_only(self):
        from lambda_function import build_technology_index
        projects = [
            _proj("Rank", ["**SQL:** RANK, Random Forest, R-squared"]),
            _proj("Shiny", ["**Data processing:** R (dplyr, tidyr)"]),
            _proj("Label", ["**R:** dplyr"]),
        ]
        assert build_technology_index(projects, ["R"]) == {"R": ["Shiny", "Label"]}

    def test_short_names_are_case_sensitive(self):
        from lambda_function import build_technology_index
        projects = [_proj("A", ["**Stats:** regression"]), _proj("B", ["**Env:** UV"])]
        assert build_technology_index(projects, ["R", "uv"]) == {}

    def test_long_names_are_case_insensitive(self):
        from lambda_function import build_technology_index
        projects = [_proj("A", ["**Warehouse:** snowflake"])]
        assert build_technology_index(projects, ["Snowflake"]) == {"Snowflake": ["A"]}

    def test_neighbours_plus_hash_dash_underscore_dot_block_a_match(self):
        from lambda_function import build_technology_index
        projects = [_proj("A", ["**X:** C++, Dagster-cloud, my_dbt, .dbt, dbt.io"])]
        assert build_technology_index(projects, ["dbt", "Dagster"]) == {}

    def test_titles_keep_project_order_without_duplicates(self):
        from lambda_function import build_technology_index
        projects = [
            _proj("Zed", ["**SQL:** a", "**Also:** SQL"]),
            _proj("Alpha", ["**SQL:** c"]),
        ]
        assert build_technology_index(projects, ["SQL"]) == {"SQL": ["Zed", "Alpha"]}

    def test_tools_with_no_project_are_omitted(self):
        from lambda_function import build_technology_index
        projects = [_proj("A", ["**SQL:** a"])]
        assert build_technology_index(projects, ["SQL", "Tableau"]) == {"SQL": ["A"]}

    def test_missing_or_empty_technologies(self):
        from lambda_function import build_technology_index
        projects = [_proj("A", None), _proj("B", []), _proj("C", ["**R:** dplyr"])]
        assert build_technology_index(projects, ["R"]) == {"R": ["C"]}

    def test_summary_text_is_not_searched(self):
        from lambda_function import build_technology_index
        project = {"title": "A", "summary": "Uses Tableau", "technologies": []}
        assert build_technology_index([project], ["Tableau"]) == {}


class TestTechnologyIndexInPrompt:
    def _kb(self) -> dict:
        from lambda_function import load_knowledge_base
        kb = dict(load_knowledge_base())
        kb["skills"] = [{"category": "c", "tools": ["Excel", "SQL", "apples"]}]
        kb["projects"] = [
            _proj("Beta", ["**Excel:** a"]),
            _proj("Alpha", ["**excel:** b", "**SQL:** c"]),
            _proj("Gamma", ["**Fruit:** apples"]),
        ]
        return kb

    def test_section_sits_between_projects_and_testimonials(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        projects = prompt.index("## Projects (")
        index = prompt.index("## Technology Index")
        testimonials = prompt.index("## Testimonials from Colleagues")
        assert projects < index < testimonials

    def test_section_has_explanatory_sentence(self):
        from lambda_function import build_system_prompt
        assert (
            "## Technology Index\n"
            "Each tool below lists every project whose Technologies line names it. "
            "For a tool listed here, these are the only projects that use it.\n"
        ) in build_system_prompt()

    def test_lines_are_sorted_case_insensitively_with_counts(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt(self._kb())
        section = prompt.split("## Technology Index\n")[1].split("## Project Index")[0]
        lines = [ln for ln in section.splitlines() if ln.startswith("- ")]
        assert lines == [
            "- apples (1): Gamma",
            "- Excel (2): Beta; Alpha",
            "- SQL (1): Alpha",
        ]


class TestRealKnowledgeBaseIndex:
    def test_excel(self):
        assert sorted(_real_index()["Excel"]) == sorted([
            "Motor Vehicle Thefts Analysis",
            "Manufacturing Downtime Analysis",
            "NYC Collision Analysis",
        ])

    def test_dagster(self):
        assert sorted(_real_index()["Dagster"]) == sorted([
            "Oura Ring Health Data Pipeline",
            "Renewable Asset Performance Pipeline",
            "Energy Analytics Pipeline with Dagster",
        ])

    def test_tableau(self):
        assert _real_index()["Tableau"] == ["Global CO\u2082 Emissions Analysis"]

    def test_r(self):
        assert sorted(_real_index()["R"]) == sorted([
            "National Parks Visitation Dashboard",
            "World Happiness Dashboard",
            "National Parks Visitation Analysis",
        ])

    def test_scikit_learn_includes_ml_projects(self):
        titles = _real_index()["scikit-learn"]
        for expected in (
            "Ames Housing Price Prediction",
            "Spaceship Titanic Classification",
            "Wine Quality Analysis",
        ):
            assert expected in titles

    def test_baby_names_only_under_sql(self):
        under = [t for t, ps in _real_index().items() if "Baby Names Analysis" in ps]
        assert under == ["SQL"]


class TestInstructionWording:
    def test_prompt_points_tool_questions_at_the_index(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "Technology Index above" in prompt
        assert "When referencing a project, include its URL" in prompt
        assert "2-3 sentences maximum" in prompt

    def test_length_limits_close_the_instructions(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        block = prompt[prompt.index("- LENGTH LIMITS"):]
        assert prompt.index("- LENGTH LIMITS") > prompt.index("- Be friendly and professional.")
        assert "never more than 120 words" in block
        assert "The link is never what you cut" in block
        assert "ONE paragraph" in block
        assert "do not raise this limit" in block
        assert "No headings, no bold text" in block
        assert "one line per item" in block
        assert prompt.rstrip().endswith("even if every fact in it is right.")

    def test_link_rule_is_per_project(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        block = prompt[prompt.index("- LENGTH LIMITS"):]
        assert "Every project you name gets its own link right after its name" in prompt
        assert "ends with that project's link" not in block
        assert "on its own line" in block
        assert "never one paragraph" in block
        assert "unless that link already appeared earlier in the conversation" in block


class TestIndexExcludedTools:
    def test_python_is_not_indexed(self):
        """Python is under-listed in Technologies lines, so the index omits it."""
        from lambda_function import build_system_prompt, build_tool_vocabulary

        vocab = build_tool_vocabulary(
            {"skills": [{"tools": ["Python (pandas", "scipy)", "Dagster"]}]}
        )
        assert "Python" not in vocab
        assert {"pandas", "scipy", "Dagster"} <= set(vocab)
        index_section = build_system_prompt().split("## Technology Index")[1].split("## ")[0]
        assert "- Python (" not in index_section
        assert "- Polars (" in index_section



def _dated(title: str, date_sort: str | None, date: str | None = None, **extra) -> dict:
    project: dict = {"title": title, **extra}
    if date_sort is not None:
        project["date_sort"] = date_sort
    if date is not None:
        project["date"] = date
    return project


def _index_lines(section: str) -> list[str]:
    return [ln for ln in section.splitlines() if ln.startswith("- ")]


class TestBuildProjectIndex:
    def _section(self, projects: list[dict]) -> str:
        from lambda_function import build_project_index
        return build_project_index(projects)

    def test_starts_with_the_heading_and_an_explanatory_sentence(self):
        section = self._section([_dated("A", "2025-02", "Feb 2025")])
        assert section.startswith("## Project Index\nEach line below lists every project")

    def test_months_are_newest_first_by_date_sort_with_counts(self):
        projects = [
            _dated("Old", "2024-08", "Aug 2024"),
            _dated("New", "2026-07", "Jul 2026"),
            _dated("Mid1", "2025-02", "Feb 2025"),
            _dated("Mid2", "2025-02", "Feb 2025"),
        ]
        section = self._section(projects)
        by_month = section.split("By month")[1].split("By year")[0]
        assert _index_lines(by_month) == [
            "- Jul 2026 (1): New",
            "- Feb 2025 (2): Mid1; Mid2",
            "- Aug 2024 (1): Old",
        ]

    def test_months_sort_chronologically_not_alphabetically(self):
        projects = [
            _dated("Apr", "2025-04", "Apr 2025"),
            _dated("Dec", "2024-12", "Dec 2024"),
            _dated("Feb", "2025-02", "Feb 2025"),
        ]
        by_month = self._section(projects).split("By month")[1].split("By year")[0]
        assert [ln.split(" (")[0] for ln in _index_lines(by_month)] == [
            "- Apr 2025",
            "- Feb 2025",
            "- Dec 2024",
        ]

    def test_years_are_newest_first_with_counts_and_titles(self):
        projects = [
            _dated("A", "2024-12", "Dec 2024"),
            _dated("B", "2025-02", "Feb 2025"),
            _dated("C", "2025-06", "Jun 2025"),
        ]
        by_year = self._section(projects).split("By year")[1].split("By type")[0]
        assert _index_lines(by_year) == ["- 2025 (2): B; C", "- 2024 (1): A"]

    def test_malformed_date_sort_falls_back_to_the_date_text(self):
        projects = [
            _dated("Bad", "garbage", "Mar 2025"),
            _dated("Month13", "2025-13", "Jan 2025"),
            _dated("Missing", None, "Feb 2025"),
        ]
        by_month = self._section(projects).split("By month")[1].split("By year")[0]
        assert _index_lines(by_month) == [
            "- Mar 2025 (1): Bad",
            "- Feb 2025 (1): Missing",
            "- Jan 2025 (1): Month13",
        ]

    def test_unparseable_and_absent_dates_go_last_under_their_label(self):
        projects = [
            _dated("Odd", None, "Spring"),
            _dated("Dated", "2025-02", "Feb 2025"),
            _dated("Nodate", None),
        ]
        section = self._section(projects)
        by_month = section.split("By month")[1].split("By year")[0]
        assert _index_lines(by_month) == [
            "- Feb 2025 (1): Dated",
            "- Spring (1): Odd",
            "- No date (1): Nodate",
        ]
        by_year = section.split("By year")[1].split("By type")[0]
        assert _index_lines(by_year) == [
            "- 2025 (1): Dated",
            "- Spring (1): Odd",
            "- No date (1): Nodate",
        ]

    def test_types_use_the_literal_value_and_the_long_type_stays_separate(self):
        long_type = "Independent Research \u2014 began as a capstone"
        projects = [
            _dated("A", "2025-01", type="Independent"),
            _dated("B", "2025-01", type="Academic"),
            _dated("C", "2025-01", type=long_type),
            _dated("D", "2025-01", type="Independent"),
        ]
        by_type = self._section(projects).split("By type")[1].split("Featured")[0]
        assert _index_lines(by_type) == [
            "- Independent (2): A; D",
            "- Academic (1): B",
            f"- {long_type} (1): C",
        ]

    def test_featured_line_lists_only_featured_projects_with_a_count(self):
        projects = [
            _dated("A", "2025-01", featured=True),
            _dated("B", "2025-01", featured=False),
            _dated("C", "2025-01"),
            _dated("D", "2025-01", featured=True),
        ]
        section = self._section(projects)
        assert "Featured (2): A; D" in section

    def test_featured_line_says_none_when_nothing_is_featured(self):
        assert "Featured (0): none" in self._section([_dated("A", "2025-01")])

    def test_most_common_status_is_summarised_without_titles(self):
        projects = [_dated(f"P{i}", "2025-01", status="Complete") for i in range(5)] + [
            _dated("Live", "2025-01", status="Active"),
            _dated("WIP", "2025-01", status="In Progress"),
        ]
        by_status = self._section(projects).split("By status")[1]
        assert _index_lines(by_status) == [
            "- Active (1): Live",
            "- In Progress (1): WIP",
            "- Complete (5): all other projects",
        ]
        assert "P0" not in by_status

    def test_status_tie_is_broken_by_first_appearance(self):
        projects = [
            _dated("A", "2025-01", status="Active"),
            _dated("B", "2025-01", status="Complete"),
        ]
        by_status = self._section(projects).split("By status")[1]
        assert _index_lines(by_status) == [
            "- Complete (1): B",
            "- Active (1): all other projects",
        ]

    def test_projects_without_a_status_get_their_own_line(self):
        projects = [
            _dated("A", "2025-01", status="Complete"),
            _dated("B", "2025-01", status="Complete"),
            _dated("C", "2025-01"),
        ]
        by_status = self._section(projects).split("By status")[1]
        assert _index_lines(by_status) == [
            "- No status (1): C",
            "- Complete (2): all other projects",
        ]

    def test_empty_project_list_still_renders_the_heading(self):
        section = self._section([])
        assert section.startswith("## Project Index\n")
        assert _index_lines(section) == []

    def test_project_with_no_fields_does_not_raise(self):
        section = self._section([{"title": "Bare"}])
        assert "- No date (1): Bare" in section


class TestProjectIndexInPrompt:
    def test_section_follows_the_technology_index_and_precedes_testimonials(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        positions = [
            prompt.index("## Technology Index"),
            prompt.index("## Project Index"),
            prompt.index("## Testimonials from Colleagues"),
        ]
        assert positions == sorted(positions)
        assert prompt.count("## Project Index") == 1

    def test_each_project_renders_its_status_after_its_type(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert "   Type: Academic\n   Status: Complete\n   Summary:" in prompt

    def test_real_index_matches_the_data(self):
        from lambda_function import build_project_index, load_knowledge_base
        projects = load_knowledge_base()["projects"]
        section = build_project_index(projects)
        assert "- Feb 2025 (6):" in section
        assert "- 2025 (14):" in section
        assert "Featured (4):" in section
        assert "- Complete (20): all other projects" in section
        academic = [ln for ln in section.splitlines() if ln.startswith("- Academic (")]
        assert len(academic) == 1 and academic[0].startswith("- Academic (3):")
        long_type = [p["type"] for p in projects if p["type"].startswith("Independent Research")]
        assert f"- {long_type[0]} (1): " in section
        assert not any(ln.startswith("- Independent (10)") for ln in section.splitlines())


SEABORN_PROJECTS = ["Electricity Consumption Analysis", "Wine Quality Analysis"]


class TestSeabornIndexed:
    def test_seaborn_lists_exactly_the_projects_that_name_it(self):
        assert _real_index()["Seaborn"] == SEABORN_PROJECTS

    @pytest.mark.parametrize(
        ("tool", "count"),
        [
            ("NumPy", 4), ("Prefect", 1), ("Jupyter Notebook", 3), ("GitHub Pages", 1),
            ("Google Analytics API", 1), ("Oura API", 1), ("mypy", 1), ("pre-commit", 1),
            ("axe-core", 1), ("jsdom", 1), ("EditorConfig", 1), ("dplyr", 3), ("tidyr", 2),
            ("readr", 3), ("stringr", 1), ("httr", 1), ("jsonlite", 1), ("gganimate", 1),
            ("gridExtra", 1), ("geosphere", 1), ("usmap", 1), ("sf", 1), ("DT", 1), ("TSP", 1),
        ],
    )
    def test_other_extra_tools_list_the_projects_that_name_them(self, tool, count):
        assert len(_real_index()[tool]) == count

    def test_generic_words_are_not_indexed_as_tools(self):
        index = _real_index()
        assert "cluster" not in index and "scales" not in index


class TestInstructionCoversProjectIndex:
    def test_sentence_routes_date_type_featured_and_status_questions_to_the_index(self):
        from lambda_function import build_system_prompt
        prompt = build_system_prompt()
        assert (
            "- When asked which or how many projects use a tool or language, or have a "
            "given date, type, featured flag or status, answer from the Technology Index "
            "above or the Project Index above: name exactly the projects listed there, "
            "no more and no fewer. If the tool is not in the index, include only projects "
            "whose Technologies line names it explicitly."
        ) in prompt


# --- Structured chat logging ---

ANSWER_TEXT = "SECRET-ANSWER-TEXT about Charles"
EARLIER_TURN = "EARLIER-USER-TURN-MARKER"
FINAL_QUESTION = "Which projects use dbt? \u00e9\u00e8"
PLANTED_IP = "203.0.113.77"
PLANTED_HEADER = "PLANTED-HEADER-VALUE"
FAKE_API_KEY = "sk-ant-FAKE-KEY-123"


class FakeUsage:
    def __init__(self, **fields) -> None:
        for name, value in fields.items():
            setattr(self, name, value)


class RecordingClient:
    """Returns a configurable response and records create() kwargs."""

    def __init__(self, response) -> None:
        self.messages = self
        self.response = response
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def _full_response(stop_reason: str | None = "end_turn", text: str = ANSWER_TEXT):
    return FakeResponse(
        [FakeTextBlock(text)],
        model="claude-fake-model",
        stop_reason=stop_reason,
        usage=FakeUsage(
            input_tokens=11,
            output_tokens=22,
            cache_read_input_tokens=33,
            cache_creation_input_tokens=44,
        ),
    )


def _post_event(body) -> dict:
    return {
        "requestContext": {
            "http": {"method": "POST", "sourceIp": PLANTED_IP},
        },
        "headers": {"x-planted": PLANTED_HEADER, "x-api-key": FAKE_API_KEY},
        "body": body if isinstance(body, str) or body is None else json.dumps(body),
    }


class FakeContext:
    aws_request_id = "req-123"


def _run(client, body, caplog, context=None, event=None):
    from lambda_function import ChatAgent, handler_with_agent

    agent = ChatAgent(client=client, system_prompt="sys", model="claude-fake-model")
    caplog.set_level(logging.INFO)
    result = handler_with_agent(
        event if event is not None else _post_event(body),
        context if context is not None else FakeContext(),
        agent,
    )
    return result


def _chat_records(caplog) -> list[dict]:
    records = []
    for rec in caplog.records:
        message = rec.getMessage()
        if message.startswith("{") and '"chat_request"' in message:
            records.append(json.loads(message))
    return records


def _only_record(caplog) -> dict:
    records = _chat_records(caplog)
    assert len(records) == 1
    return records[0]


class TestChatAgentRespond:
    def _request(self):
        from lambda_function import ChatRequest
        return ChatRequest([{"role": "user", "content": "hi"}])

    def test_respond_fills_reply_from_response_and_usage(self):
        from lambda_function import ChatAgent, ChatReply
        agent = ChatAgent(client=RecordingClient(_full_response("max_tokens")),
                          system_prompt="sys")
        reply = agent.respond(self._request())
        assert reply == ChatReply(
            text=ANSWER_TEXT,
            model="claude-fake-model",
            stop_reason="max_tokens",
            input_tokens=11,
            output_tokens=22,
            cache_read_input_tokens=33,
            cache_creation_input_tokens=44,
        )

    def test_respond_sends_system_prompt_as_cached_block_list(self):
        from lambda_function import ChatAgent
        client = RecordingClient(_full_response())
        ChatAgent(client=client, system_prompt="SYS TEXT").respond(self._request())
        (call,) = client.calls
        assert call["system"] == [
            {"type": "text", "text": "SYS TEXT", "cache_control": {"type": "ephemeral"}}
        ]

    def test_respond_cache_control_uses_default_five_minute_ttl(self):
        from lambda_function import ChatAgent
        client = RecordingClient(_full_response())
        ChatAgent(client=client, system_prompt="s").respond(self._request())
        assert "ttl" not in client.calls[0]["system"][0]["cache_control"]

    def test_respond_without_caching_sends_plain_string(self):
        from lambda_function import ChatAgent
        client = RecordingClient(_full_response())
        agent = ChatAgent(client=client, system_prompt="SYS TEXT", cache_system_prompt=False)
        agent.respond(self._request())
        assert client.calls[0]["system"] == "SYS TEXT"

    @pytest.mark.parametrize("cache_system_prompt", [True, False])
    def test_respond_other_call_arguments_unchanged(self, cache_system_prompt):
        from lambda_function import ChatAgent
        client = RecordingClient(_full_response())
        agent = ChatAgent(client=client, system_prompt="s", model="m-x", max_tokens=77,
                          cache_system_prompt=cache_system_prompt)
        agent.respond(self._request())
        call = client.calls[0]
        assert set(call) == {"model", "max_tokens", "system", "messages"}
        assert call["model"] == "m-x"
        assert call["max_tokens"] == 77
        assert call["messages"] == [{"role": "user", "content": "hi"}]

    def test_default_agent_caches_the_system_prompt(self, monkeypatch):
        import lambda_function
        client = RecordingClient(_full_response())
        monkeypatch.setattr(lambda_function.anthropic, "Anthropic", lambda: client)
        monkeypatch.setattr(lambda_function, "build_system_prompt", lambda: "KB PROMPT")
        monkeypatch.setenv("CHAT_LENGTH_CAP_ENABLED", "0")  # these fakes only model create()
        lambda_function.create_default_agent().respond(self._request())
        assert client.calls[0]["system"][0]["cache_control"] == {"type": "ephemeral"}

    def test_chat_reply_is_frozen(self):
        import dataclasses
        from lambda_function import ChatAgent
        agent = ChatAgent(client=RecordingClient(_full_response()), system_prompt="s")
        reply = agent.respond(self._request())
        with pytest.raises(dataclasses.FrozenInstanceError):
            reply.text = "x"

    def test_missing_usage_and_stop_reason_default(self):
        from lambda_function import ChatAgent
        agent = ChatAgent(client=FakeClient(["hello"]), system_prompt="s")
        reply = agent.respond(self._request())
        assert reply.stop_reason is None
        assert (reply.input_tokens, reply.output_tokens) == (0, 0)
        assert (reply.cache_read_input_tokens, reply.cache_creation_input_tokens) == (0, 0)

    def test_none_usage_fields_count_as_zero(self):
        from lambda_function import ChatAgent
        response = FakeResponse(
            [FakeTextBlock("hi")],
            usage=FakeUsage(input_tokens=5, output_tokens=None,
                            cache_read_input_tokens=None),
        )
        agent = ChatAgent(client=RecordingClient(response), system_prompt="s")
        reply = agent.respond(self._request())
        assert reply.input_tokens == 5
        assert reply.output_tokens == 0
        assert reply.cache_read_input_tokens == 0
        assert reply.cache_creation_input_tokens == 0

    def test_respond_passes_same_arguments_to_client(self):
        from lambda_function import ChatAgent
        client = RecordingClient(_full_response())
        agent = ChatAgent(client=client, system_prompt="sys prompt",
                          model="m-1", max_tokens=77)
        request = self._request()
        agent.respond(request)
        assert client.calls == [{
            "model": "m-1",
            "max_tokens": 77,
            "system": [{"type": "text", "text": "sys prompt",
                        "cache_control": {"type": "ephemeral"}}],
            "messages": request.messages,
        }]

    def test_reply_still_returns_str(self):
        from lambda_function import ChatAgent
        agent = ChatAgent(client=RecordingClient(_full_response()), system_prompt="s")
        result = agent.reply(self._request())
        assert isinstance(result, str)
        assert result == ANSWER_TEXT

    def test_respond_raises_same_errors(self):
        from lambda_function import ApiError, ChatAgent, EmptyResponseError
        with pytest.raises(EmptyResponseError):
            ChatAgent(client=FakeEmptyClient(), system_prompt="s").respond(self._request())
        with pytest.raises(ApiError):
            ChatAgent(client=FakeErrorClient(), system_prompt="s").respond(self._request())


class TestChatLogSuccess:
    def test_cache_usage_from_response_reaches_log_line_with_caching_on(self, caplog):
        response = _full_response()
        response.usage = FakeUsage(
            input_tokens=5, output_tokens=6,
            cache_read_input_tokens=18600, cache_creation_input_tokens=123,
        )
        client = RecordingClient(response)
        _run(client, {"message": FINAL_QUESTION}, caplog)
        assert isinstance(client.calls[0]["system"], list)
        record = _only_record(caplog)
        assert record["cache_read_input_tokens"] == 18600
        assert record["cache_creation_input_tokens"] == 123

    def test_success_record_has_every_field(self, caplog):
        _run(RecordingClient(_full_response()), {"message": FINAL_QUESTION}, caplog)
        record = _only_record(caplog)
        assert record["event"] == "chat_request"
        assert record["status"] == 200
        assert record["outcome"] == "ok"
        assert isinstance(record["latency_ms"], int) and record["latency_ms"] >= 0
        assert record["request_id"] == "req-123"
        assert record["message_count"] == 1
        assert record["question"] == FINAL_QUESTION
        assert record["question_chars"] == len(FINAL_QUESTION)
        assert record["model"] == "claude-fake-model"
        assert record["stop_reason"] == "end_turn"
        assert record["truncated"] is False
        assert record["input_tokens"] == 11
        assert record["output_tokens"] == 22
        assert record["cache_read_input_tokens"] == 33
        assert record["cache_creation_input_tokens"] == 44
        assert record["answer_chars"] == len(ANSWER_TEXT)
        assert "error_type" not in record

    def test_example_line_is_printed(self, caplog, capsys):
        _run(RecordingClient(_full_response()), {"message": "hello"}, caplog)
        line = [r.getMessage() for r in caplog.records if '"chat_request"' in r.getMessage()][0]
        print("EXAMPLE:", line)
        assert "\n" not in line

    def test_missing_usage_logs_zeros(self, caplog):
        _run(FakeClient(["hi"]), {"message": "q"}, caplog)
        record = _only_record(caplog)
        assert record["input_tokens"] == 0
        assert record["output_tokens"] == 0
        assert record["cache_read_input_tokens"] == 0
        assert record["cache_creation_input_tokens"] == 0
        assert record["stop_reason"] is None
        assert record["truncated"] is False

    def test_truncated_true_for_max_tokens(self, caplog):
        _run(RecordingClient(_full_response("max_tokens")), {"message": "q"}, caplog)
        record = _only_record(caplog)
        assert record["truncated"] is True
        assert record["stop_reason"] == "max_tokens"

    def test_request_id_none_without_context_attribute(self, caplog):
        _run(RecordingClient(_full_response()), {"message": "q"}, caplog, context=object())
        assert _only_record(caplog)["request_id"] is None

    def test_question_is_last_user_message_only_and_counts_sent_messages(self, caplog):
        body = {"messages": [
            {"role": "user", "content": EARLIER_TURN},
            {"role": "assistant", "content": "prior assistant reply"},
            {"role": "user", "content": FINAL_QUESTION},
        ]}
        _run(RecordingClient(_full_response()), body, caplog)
        record = _only_record(caplog)
        assert record["question"] == FINAL_QUESTION
        assert record["message_count"] == 3

    def test_message_count_is_after_truncation(self, caplog):
        messages = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"}
            for i in range(14)
        ] + [{"role": "user", "content": "last"}]
        _run(RecordingClient(_full_response()), {"messages": messages}, caplog)
        # 10 kept would start with an assistant turn, which is dropped -> 9.
        assert _only_record(caplog)["message_count"] == 9

    def test_question_capped_at_1000_chars(self):
        from lambda_function import ChatReply, build_chat_log, ChatRequest
        long_text = "x" * 1500
        record = build_chat_log(
            status=200, outcome="ok", latency_ms=1, request_id=None,
            request=ChatRequest([{"role": "user", "content": long_text}]),
            reply=ChatReply("a", "m", None, 0, 0, 0, 0),
        )
        assert len(record["question"]) == 1000
        assert record["question_chars"] == 1500

    def test_non_ascii_preserved_readably(self, caplog):
        _run(RecordingClient(_full_response()), {"message": FINAL_QUESTION}, caplog)
        message = [r.getMessage() for r in caplog.records if '"chat_request"' in r.getMessage()][0]
        assert "\\u00e9" not in message
        assert "\u00e9\u00e8" in message  # the literal characters

    def test_one_line_per_post(self, caplog):
        _run(RecordingClient(_full_response()), {"message": "q"}, caplog)
        assert len(_chat_records(caplog)) == 1


class TestChatLogFailures:
    def test_request_error(self, caplog):
        result = _run(RecordingClient(_full_response()), None, caplog)
        record = _only_record(caplog)
        assert result["statusCode"] == 400
        assert record["status"] == 400
        assert record["outcome"] == "request_error"
        assert record["error_type"] == "RequestError"
        assert record["error"] == "Request body is empty"
        assert "question" not in record
        assert "message_count" not in record
        assert "model" not in record

    def test_request_error_does_not_log_body_content(self, caplog):
        _run(RecordingClient(_full_response()), "NOT-JSON-BODY-MARKER{", caplog)
        assert "NOT-JSON-BODY-MARKER" not in caplog.text

    def test_empty_response(self, caplog):
        result = _run(FakeEmptyClient(), {"message": "hello"}, caplog)
        record = _only_record(caplog)
        assert result["statusCode"] == 502
        assert (record["status"], record["outcome"]) == (502, "empty_response")
        assert record["error_type"] == "EmptyResponseError"
        assert record["question"] == "hello"
        assert record["message_count"] == 1
        assert "input_tokens" not in record

    def test_api_error(self, caplog):
        result = _run(FakeErrorClient(), {"message": "hello"}, caplog)
        record = _only_record(caplog)
        assert result["statusCode"] == 502
        assert (record["status"], record["outcome"]) == (502, "api_error")
        assert record["error_type"] == "ApiError"

    def test_internal_error(self, caplog):
        class Broken:
            def __init__(self):
                self.messages = self
            def create(self, **kwargs):
                raise RuntimeError("boom")

        result = _run(Broken(), {"message": "hello"}, caplog)
        record = _only_record(caplog)
        assert result["statusCode"] == 500
        assert (record["status"], record["outcome"]) == (500, "internal_error")
        assert record["error_type"] == "RuntimeError"
        assert "error" not in record

    def test_failures_keep_error_logging(self, caplog):
        _run(FakeErrorClient(), {"message": "hello"}, caplog)
        assert any(r.levelno == logging.ERROR and "AI service error" in r.getMessage()
                   for r in caplog.records)
        caplog.clear()
        _run(FakeEmptyClient(), {"message": "hello"}, caplog)
        assert any(r.levelno == logging.ERROR and "Empty response" in r.getMessage()
                   for r in caplog.records)


class TestChatLogMethods:
    @pytest.mark.parametrize("method", ["OPTIONS", "GET", "PUT"])
    def test_non_post_emits_no_chat_line(self, caplog, method):
        event = {"requestContext": {"http": {"method": method}}}
        _run(RecordingClient(_full_response()), None, caplog, event=event)
        assert _chat_records(caplog) == []
        assert "chat_request" not in caplog.text


class TestChatLogPrivacy:
    def _log_text(self, caplog) -> str:
        return "\n".join(r.getMessage() for r in caplog.records)

    def _run_with_secrets(self, caplog):
        body = {"messages": [
            {"role": "user", "content": EARLIER_TURN},
            {"role": "assistant", "content": "prior"},
            {"role": "user", "content": FINAL_QUESTION},
        ]}
        _run(RecordingClient(_full_response()), body, caplog)

    def test_answer_text_never_logged(self, caplog):
        self._run_with_secrets(caplog)
        assert ANSWER_TEXT not in self._log_text(caplog)
        assert "SECRET-ANSWER-TEXT" not in caplog.text

    def test_earlier_turns_never_logged(self, caplog):
        self._run_with_secrets(caplog)
        assert EARLIER_TURN not in caplog.text
        assert "prior" not in self._log_text(caplog)

    def test_ip_headers_and_event_never_logged(self, caplog):
        self._run_with_secrets(caplog)
        assert PLANTED_IP not in caplog.text
        assert PLANTED_HEADER not in caplog.text
        assert "sourceIp" not in caplog.text
        assert "x-planted" not in caplog.text

    def test_api_key_never_logged(self, caplog):
        self._run_with_secrets(caplog)
        assert FAKE_API_KEY not in caplog.text

    def test_privacy_holds_on_failure_paths(self, caplog):
        _run(FakeErrorClient(), {"message": "hello"}, caplog)
        assert PLANTED_IP not in caplog.text
        assert PLANTED_HEADER not in caplog.text
        assert FAKE_API_KEY not in caplog.text


class TestChatLogResilience:
    def test_build_failure_does_not_change_response(self, caplog, monkeypatch):
        import lambda_function

        baseline = _run(RecordingClient(_full_response()), {"message": "q"}, caplog)

        def explode(**kwargs):
            raise ValueError("log builder broke")

        monkeypatch.setattr(lambda_function, "build_chat_log", explode)
        caplog.clear()
        result = _run(RecordingClient(_full_response()), {"message": "q"}, caplog)
        assert result == baseline
        assert any(r.getMessage() == "chat log failed" and r.levelno == logging.ERROR
                   for r in caplog.records)
        assert _chat_records(caplog) == []

    def test_build_failure_on_error_path_keeps_error_response(self, caplog, monkeypatch):
        import lambda_function

        def explode(**kwargs):
            raise ValueError("log builder broke")

        monkeypatch.setattr(lambda_function, "build_chat_log", explode)
        result = _run(FakeErrorClient(), {"message": "q"}, caplog)
        assert result["statusCode"] == 502
        assert json.loads(result["body"]) == {"error": "AI service error"}


# --- Hardening: input validation ---------------------------------------------


def _alternating(count: int, *, ends_with_user: bool = True) -> list[dict]:
    """``count`` alternating messages; the last is a user message by default."""
    roles = ["user", "assistant"]
    start = 0 if (count % 2 == 1) == ends_with_user else 1
    return [
        {"role": roles[(start + i) % 2], "content": f"msg {i}"} for i in range(count)
    ]


def _from_messages(messages):
    from lambda_function import ChatRequest

    return ChatRequest.from_body(json.dumps({"messages": messages}))


def _assert_rejected(body, leak: str | None = None) -> str:
    from lambda_function import ChatRequest, RequestError

    with pytest.raises(RequestError) as excinfo:
        ChatRequest.from_body(body)
    message = str(excinfo.value)
    if leak is not None:
        assert leak not in message
    return message


class TestChatRequestValidation:
    def test_body_must_be_a_string(self):
        _assert_rejected(b'{"message": "hi"}')

    def test_json_list_body_rejected(self):
        _assert_rejected(json.dumps([{"role": "user", "content": "hi"}]))

    def test_json_number_body_rejected(self):
        _assert_rejected("42")

    def test_json_null_body_rejected(self):
        _assert_rejected("null")

    def test_oversized_body_rejected_by_encoded_length(self):
        from lambda_function import MAX_BODY_BYTES

        # 2-byte characters: character count is under the cap, byte count over.
        body = "\u00e9" * (MAX_BODY_BYTES // 2 + 1)
        assert len(body) <= MAX_BODY_BYTES < len(body.encode("utf-8"))
        assert "too large" in _assert_rejected(body)

    def test_body_at_cap_is_not_size_rejected(self):
        from lambda_function import MAX_BODY_BYTES

        body = "x" * MAX_BODY_BYTES
        assert "too large" not in _assert_rejected(body)

    def test_oversized_body_rejected_before_parsing(self):
        from lambda_function import MAX_BODY_BYTES

        # Invalid JSON: if parsing ran first the error would be the JSON one.
        size_error = _assert_rejected("{" * (MAX_BODY_BYTES + 1))
        json_error = _assert_rejected("{")
        assert size_error != json_error

    def test_oversized_body_never_reaches_json_loads(self, monkeypatch):
        import lambda_function
        from lambda_function import MAX_BODY_BYTES

        def boom(*args, **kwargs):
            raise AssertionError("json.loads must not run")

        monkeypatch.setattr(lambda_function.json, "loads", boom)
        _assert_rejected("x" * (MAX_BODY_BYTES + 1))

    @pytest.mark.parametrize(
        "entry",
        [
            "just a string",
            None,
            42,
            ["role", "user"],
            {"role": "user"},
            {"content": "hi"},
            {"role": "system", "content": "hi"},
            {"role": ["user"], "content": "hi"},
            {"role": "user", "content": 5},
            {"role": "user", "content": ["hi"]},
            {"role": "user", "content": None},
            {"role": "user", "content": ""},
            {"role": "assistant", "content": "   "},
        ],
    )
    def test_any_malformed_entry_rejected(self, entry):
        for position in (0, 1):
            messages = [
                {"role": "user", "content": "a"},
                {"role": "assistant", "content": "b"},
                {"role": "user", "content": "c"},
            ]
            messages.insert(position, entry)
            _assert_rejected(json.dumps({"messages": messages}))

    def test_malformed_entry_rejected_even_when_truncated_away(self):
        messages = _alternating(13)
        messages[0] = {"role": "user", "content": 5}
        _assert_rejected(json.dumps({"messages": messages}))

    def test_messages_must_be_a_list(self):
        _assert_rejected(json.dumps({"messages": "hello"}))
        _assert_rejected(json.dumps({"messages": {"role": "user", "content": "x"}}))

    def test_error_does_not_echo_user_input(self):
        secret = "ZZ-SECRET-INPUT-ZZ"
        _assert_rejected(
            json.dumps({"messages": [{"role": secret, "content": secret}]}), secret
        )
        _assert_rejected(json.dumps({"messages": [secret]}), secret)
        _assert_rejected(json.dumps({"message": secret * 200}), secret)
        _assert_rejected(secret, secret)

    def test_oversized_earlier_user_message_rejected(self):
        messages = _alternating(3)
        messages[0]["content"] = "x" * 1001
        _assert_rejected(json.dumps({"messages": messages}))

    def test_user_message_at_cap_accepted(self):
        messages = _alternating(3)
        messages[0]["content"] = "x" * 1000
        assert len(_from_messages(messages).messages) == 3

    def test_oversized_last_user_message_rejected(self):
        messages = _alternating(3)
        messages[-1]["content"] = "x" * 1001
        _assert_rejected(json.dumps({"messages": messages}))

    def test_oversized_assistant_message_rejected(self):
        from lambda_function import MAX_ASSISTANT_MESSAGE_LENGTH

        messages = _alternating(3)
        messages[1]["content"] = "x" * (MAX_ASSISTANT_MESSAGE_LENGTH + 1)
        _assert_rejected(json.dumps({"messages": messages}))

    def test_assistant_message_between_user_cap_and_assistant_cap_accepted(self):
        from lambda_function import MAX_ASSISTANT_MESSAGE_LENGTH

        assert MAX_ASSISTANT_MESSAGE_LENGTH == 8_000
        messages = _alternating(3)
        messages[1]["content"] = "x" * MAX_ASSISTANT_MESSAGE_LENGTH
        assert len(_from_messages(messages).messages) == 3

    def test_oversized_message_rejected_even_when_truncated_away(self):
        messages = _alternating(13)
        messages[0]["content"] = "x" * 1001
        _assert_rejected(json.dumps({"messages": messages}))

    def test_last_message_must_be_user(self):
        _assert_rejected(json.dumps({"messages": _alternating(4, ends_with_user=False)}))

    @pytest.mark.parametrize("value", [42, None, ["hi"], {"a": 1}, True])
    def test_non_string_message_rejected(self, value):
        _assert_rejected(json.dumps({"message": value}))

    def test_single_message_empty_after_strip_rejected(self):
        _assert_rejected(json.dumps({"message": "   "}))

    def test_single_message_is_stripped(self):
        from lambda_function import ChatRequest

        req = ChatRequest.from_body(json.dumps({"message": "  hi  "}))
        assert req.messages == [{"role": "user", "content": "hi"}]

    def test_max_history_constant(self):
        from lambda_function import MAX_HISTORY_MESSAGES

        assert MAX_HISTORY_MESSAGES == 10

    def test_eleven_alternating_messages_drop_leading_assistant(self):
        # 11 messages u a u ... u; the last 10 start with an assistant -> dropped.
        req = _from_messages(_alternating(11))
        assert len(req.messages) == 9
        assert req.messages[0]["role"] == "user"
        assert req.messages[-1]["content"] == "msg 10"

    def test_thirteen_alternating_messages_drop_leading_assistant(self):
        req = _from_messages(_alternating(13))
        assert len(req.messages) == 9
        assert req.messages[0] == {"role": "user", "content": "msg 4"}

    def test_ten_kept_messages_starting_with_user_are_all_kept(self):
        extra = {"role": "user", "content": "extra"}
        messages = [extra, extra, *_alternating(9)]  # 11 entries
        kept = _from_messages(messages).messages
        assert kept[0]["role"] == "user"
        assert len(kept) == 10

    def test_truncation_keeps_messages_unchanged_when_short(self):
        messages = _alternating(3)
        assert _from_messages(messages).messages == messages


class TestHandlerMalformedInputIs400:
    @pytest.mark.parametrize(
        "body",
        [
            json.dumps({"messages": ["not a dict", {"role": "user", "content": "x"}]}),
            json.dumps({"messages": [{"role": "user", "content": 5}]}),
            json.dumps([1, 2, 3]),
            json.dumps({"message": 12345}),
            None,
        ],
    )
    def test_returns_400_with_error_body(self, caplog, body):
        client = RecordingClient(_full_response())
        result = _run(client, body, caplog)
        assert result["statusCode"] == 400
        payload = json.loads(result["body"])
        assert list(payload) == ["error"]
        assert isinstance(payload["error"], str)
        assert client.calls == []


class TestGoldenCasesStillAccepted:
    def test_every_golden_case_passes_from_body(self):
        import yaml

        from lambda_function import ChatRequest

        golden = Path(__file__).resolve().parents[2] / "evals" / "golden.yaml"
        cases = yaml.safe_load(golden.read_text(encoding="utf-8"))
        assert len(cases) > 0
        for case in cases:
            body = json.dumps({"messages": case["messages"]})
            try:
                request = ChatRequest.from_body(body)
            except Exception as exc:  # pragma: no cover - failure path
                pytest.fail(f"{case['id']} rejected: {type(exc).__name__}")
            assert request.messages[0]["role"] == "user"
            assert request.messages[-1]["content"] == case["messages"][-1]["content"]


# --- Hardening: rate limiting ------------------------------------------------


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _limiter(clock, **overrides):
    from lambda_function import RateLimiter

    settings = {
        "per_client_limit": 3,
        "global_limit": 100,
        "window_seconds": 60,
        "clock": clock,
    }
    settings.update(overrides)
    return RateLimiter(**settings)


class TestRateLimitConstants:
    def test_module_constants(self):
        from lambda_function import (
            RATE_LIMIT_GLOBAL,
            RATE_LIMIT_PER_CLIENT,
            RATE_LIMIT_WINDOW_SECONDS,
        )

        assert RATE_LIMIT_PER_CLIENT == 30
        assert RATE_LIMIT_GLOBAL == 120
        assert RATE_LIMIT_WINDOW_SECONDS == 3600


class TestRateLimiter:
    def test_allows_up_to_limit_then_denies_with_client_scope(self):
        clock = FakeClock()
        limiter = _limiter(clock)
        for _ in range(3):
            decision = limiter.check("a")
            assert decision.allowed is True
            assert decision.scope is None
        denied = limiter.check("a")
        assert denied.allowed is False
        assert denied.scope == "client"

    def test_decision_is_frozen(self):
        import dataclasses

        decision = _limiter(FakeClock()).check("a")
        with pytest.raises(dataclasses.FrozenInstanceError):
            decision.allowed = False

    def test_retry_after_counts_to_oldest_expiry(self):
        clock = FakeClock()
        limiter = _limiter(clock)
        limiter.check("a")  # t=1000, expires 1060
        clock.advance(10)
        limiter.check("a")
        limiter.check("a")
        clock.advance(5)  # t=1015
        denied = limiter.check("a")
        assert denied.retry_after_seconds == 45

    def test_retry_after_rounds_up_and_is_at_least_one(self):
        clock = FakeClock()
        limiter = _limiter(clock)
        for _ in range(3):
            limiter.check("a")
        clock.advance(59.2)
        assert limiter.check("a").retry_after_seconds == 1
        clock.advance(0.5)  # 59.7 elapsed, 0.3 left
        assert limiter.check("a").retry_after_seconds == 1
        clock = FakeClock()
        limiter = _limiter(clock)
        for _ in range(3):
            limiter.check("a")
        clock.advance(0.5)  # 59.5 left -> ceil 60
        assert limiter.check("a").retry_after_seconds == 60

    def test_window_slides(self):
        clock = FakeClock()
        limiter = _limiter(clock)
        limiter.check("a")  # t=0
        clock.advance(30)
        limiter.check("a")
        limiter.check("a")
        assert limiter.check("a").allowed is False
        clock.advance(30)  # first request expires exactly now
        assert limiter.check("a").allowed is True
        assert limiter.check("a").allowed is False  # the two at t=30 still count

    def test_clients_are_isolated(self):
        limiter = _limiter(FakeClock())
        for _ in range(3):
            limiter.check("a")
        assert limiter.check("a").allowed is False
        assert limiter.check("b").allowed is True

    def test_global_limit_applies_across_clients(self):
        limiter = _limiter(FakeClock(), per_client_limit=10, global_limit=4)
        for client in ("a", "b", "c", "d"):
            assert limiter.check(client).allowed is True
        denied = limiter.check("e")
        assert denied.allowed is False
        assert denied.scope == "global"

    def test_global_retry_after_uses_oldest_global_request(self):
        clock = FakeClock()
        limiter = _limiter(clock, per_client_limit=10, global_limit=2)
        limiter.check("a")
        clock.advance(20)
        limiter.check("b")
        clock.advance(10)
        assert limiter.check("c").retry_after_seconds == 30

    def test_denied_call_records_nothing(self):
        clock = FakeClock()
        limiter = _limiter(clock, per_client_limit=1, global_limit=2)
        limiter.check("a")
        for _ in range(5):
            assert limiter.check("a").scope == "client"
        # Had denied calls been recorded against the global window, it would be full.
        assert limiter.check("b").allowed is True
        # And had they extended a's window, a would not be free at t+60.
        clock.advance(60)
        assert limiter.check("a").allowed is True

    def test_client_denial_does_not_consume_global_budget(self):
        limiter = _limiter(FakeClock(), per_client_limit=1, global_limit=2)
        limiter.check("a")
        limiter.check("a")  # denied
        assert limiter.check("b").allowed is True

    def test_expired_timestamps_are_pruned(self):
        clock = FakeClock()
        limiter = _limiter(clock)
        limiter.check("a")
        limiter.check("b")
        clock.advance(61)
        limiter.check("c")
        assert limiter.tracked_clients == 1

    def test_evicts_clients_with_oldest_last_request(self):
        clock = FakeClock()
        limiter = _limiter(clock, window_seconds=10_000, max_tracked_clients=3)
        for client in ("a", "b", "c"):
            limiter.check(client)
            clock.advance(1)
        limiter.check("a")  # a is now most recent; b is the oldest
        clock.advance(1)
        limiter.check("d")  # 4 clients -> evict b
        assert limiter.tracked_clients == 3
        # b was evicted, so it starts fresh; a, c, d keep their counts.
        for _ in range(2):
            assert limiter.check("b").allowed is True  # b fresh (evicts c next)
        # a has 2 recorded requests and is still tracked with them.
        assert limiter.check("a").allowed is True
        assert limiter.check("a").allowed is False

    def test_eviction_bounds_memory(self):
        clock = FakeClock()
        limiter = _limiter(clock, window_seconds=10_000, max_tracked_clients=5)
        for index in range(50):
            limiter.check(f"client-{index}")
            clock.advance(1)
        assert limiter.tracked_clients == 5

    def test_evicted_client_requests_still_count_globally(self):
        clock = FakeClock()
        limiter = _limiter(
            clock,
            per_client_limit=10,
            global_limit=3,
            window_seconds=10_000,
            max_tracked_clients=1,
        )
        for client in ("a", "b", "c"):
            limiter.check(client)
            clock.advance(1)
        assert limiter.check("d").scope == "global"

    def test_docstring_documents_per_container_state(self):
        from lambda_function import RateLimiter

        doc = RateLimiter.__doc__ or ""
        assert "cold start" in doc
        assert "concurren" in doc


class TestBuildResponseHeaders:
    def test_extra_headers_are_added(self):
        from lambda_function import build_response

        resp = build_response(429, {"error": "x"}, headers={"Retry-After": "7"})
        assert resp["headers"]["Retry-After"] == "7"
        assert resp["headers"]["Content-Type"] == "application/json"

    def test_default_headers_unchanged(self):
        from lambda_function import build_response

        assert build_response(200, {})["headers"] == {
            "Content-Type": "application/json"
        }


def _limited_run(body, caplog, limiter, client=None, event=None, context=None):
    from lambda_function import ChatAgent, handler_with_agent

    client = client or RecordingClient(_full_response())
    agent = ChatAgent(client=client, system_prompt="sys", model="claude-fake-model")
    caplog.set_level(logging.INFO)
    return handler_with_agent(
        event if event is not None else _post_event(body),
        context if context is not None else FakeContext(),
        agent,
        limiter,
    )


class TestHandlerRateLimiting:
    def test_denied_returns_429_with_retry_after_and_skips_model(self, caplog):
        clock = FakeClock()
        limiter = _limiter(clock, per_client_limit=1)
        client = RecordingClient(_full_response())
        assert _limited_run({"message": "q"}, caplog, limiter, client)["statusCode"] == 200
        clock.advance(5)
        result = _limited_run({"message": "q"}, caplog, limiter, client)
        assert result["statusCode"] == 429
        assert json.loads(result["body"]) == {
            "error": "Too many requests. Please try again later."
        }
        assert result["headers"]["Retry-After"] == "55"
        assert len(client.calls) == 1

    def test_no_limiter_means_no_limiting(self, caplog):
        for _ in range(5):
            assert _limited_run({"message": "q"}, caplog, None)["statusCode"] == 200

    def test_limiter_keyed_by_source_ip(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=1)
        first = _post_event({"message": "q"})
        second = _post_event({"message": "q"})
        second["requestContext"]["http"]["sourceIp"] = "198.51.100.9"
        assert _limited_run(None, caplog, limiter, event=first)["statusCode"] == 200
        assert _limited_run(None, caplog, limiter, event=second)["statusCode"] == 200
        assert _limited_run(None, caplog, limiter, event=first)["statusCode"] == 429

    def test_missing_source_ip_shares_the_unknown_bucket(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=1)
        event = _post_event({"message": "q"})
        del event["requestContext"]["http"]["sourceIp"]
        no_request_context = {"body": json.dumps({"message": "q"})}
        no_request_context["requestContext"] = {"http": {"method": "POST"}}
        assert _limited_run(None, caplog, limiter, event=event)["statusCode"] == 200
        assert (
            _limited_run(None, caplog, limiter, event=no_request_context)["statusCode"]
            == 429
        )

    def test_limit_checked_before_body_is_parsed(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=1)
        assert _limited_run({"message": "q"}, caplog, limiter)["statusCode"] == 200
        result = _limited_run("not json at all", caplog, limiter)
        assert result["statusCode"] == 429

    def test_bad_requests_count_against_the_limit(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=1)
        assert _limited_run("not json", caplog, limiter)["statusCode"] == 400
        assert _limited_run({"message": "q"}, caplog, limiter)["statusCode"] == 429

    @pytest.mark.parametrize("method", ["OPTIONS", "GET", "PUT"])
    def test_non_post_not_counted_or_limited(self, caplog, method):
        limiter = _limiter(FakeClock(), per_client_limit=1)
        event = {
            "requestContext": {"http": {"method": method, "sourceIp": PLANTED_IP}}
        }
        for _ in range(4):
            result = _limited_run(None, caplog, limiter, event=event)
            assert result["statusCode"] != 429
        # The single allowed POST is still available.
        assert _limited_run({"message": "q"}, caplog, limiter)["statusCode"] == 200

    def test_module_handler_uses_a_module_level_limiter(self, monkeypatch, caplog):
        import lambda_function

        monkeypatch.setattr(lambda_function, "_default_limiter", None)
        monkeypatch.setattr(
            lambda_function, "_default_agent", lambda_function.ChatAgent(
                client=RecordingClient(_full_response()), system_prompt="sys"
            ),
        )
        event = _post_event({"message": "q"})
        lambda_function.handler(event, FakeContext())
        first = lambda_function._default_limiter
        assert isinstance(first, lambda_function.RateLimiter)
        lambda_function.handler(event, FakeContext())
        assert lambda_function._default_limiter is first


class TestRateLimitedLog:
    def _denied_record(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=1)
        _limited_run({"message": "SECRET-QUESTION-TEXT"}, caplog, limiter)
        caplog.clear()
        _limited_run({"message": "SECRET-QUESTION-TEXT"}, caplog, limiter)
        return _only_record(caplog)

    def test_record_fields(self, caplog):
        record = self._denied_record(caplog)
        assert record["event"] == "chat_request"
        assert record["status"] == 429
        assert record["outcome"] == "rate_limited"
        assert record["rate_limit_scope"] == "client"
        assert record["request_id"] == "req-123"
        assert isinstance(record["latency_ms"], int)

    def test_global_scope_logged(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=5, global_limit=1)
        _limited_run({"message": "q"}, caplog, limiter)
        caplog.clear()
        event = _post_event({"message": "q"})
        event["requestContext"]["http"]["sourceIp"] = "198.51.100.9"
        _limited_run(None, caplog, limiter, event=event)
        assert _only_record(caplog)["rate_limit_scope"] == "global"

    def test_record_has_no_question_or_ip(self, caplog):
        record = self._denied_record(caplog)
        for key in ("question", "question_chars", "message_count", "error"):
            assert key not in record
        text = json.dumps(record)
        assert "SECRET-QUESTION-TEXT" not in text
        assert PLANTED_IP not in text

    def test_ip_never_in_logs_for_allowed_denied_and_error(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=2)
        _limited_run({"message": "ok"}, caplog, limiter)  # allowed
        _limited_run("not json", caplog, limiter)  # error (400)
        _limited_run({"message": "ok"}, caplog, limiter)  # denied
        _limited_run(
            {"message": "boom"}, caplog, _limiter(FakeClock()), FakeErrorClient()
        )  # upstream error
        assert caplog.records
        assert PLANTED_IP not in caplog.text
        assert "sourceIp" not in caplog.text

    def test_non_rate_limited_record_has_no_scope_key(self, caplog):
        _limited_run({"message": "q"}, caplog, _limiter(FakeClock()))
        assert "rate_limit_scope" not in _only_record(caplog)


# --- Hardening: security-review findings --------------------------------------


class TestRateLimiterStaleStamps:
    def test_mid_order_client_with_expired_stamps_is_not_denied(self):
        clock = FakeClock(0.0)
        limiter = _limiter(
            clock, per_client_limit=30, global_limit=1000, window_seconds=3600
        )
        for _ in range(29):
            assert limiter.check("X").allowed
        clock.now = 100.0
        assert limiter.check("A").allowed
        clock.now = 3000.0
        assert limiter.check("B").allowed
        clock.now = 3500.0
        assert limiter.check("X").allowed
        clock.now = 3601.0
        assert limiter.check("X").allowed

    def test_retry_after_uses_live_stamps_only(self):
        clock = FakeClock(0.0)
        limiter = _limiter(
            clock, per_client_limit=2, global_limit=1000, window_seconds=100
        )
        limiter.check("X")
        clock.now = 10.0
        limiter.check("A")
        clock.now = 60.0
        limiter.check("X")
        clock.now = 70.0
        limiter.check("B")
        clock.now = 105.0
        assert limiter.check("X").allowed  # live stamps: 60, 105 -> full
        clock.now = 106.0
        decision = limiter.check("X")
        assert decision.scope == "client"
        assert decision.retry_after_seconds == 54  # 60 + 100 - 106

    def test_global_window_trims_expired_stamps(self):
        clock = FakeClock(0.0)
        limiter = _limiter(
            clock, per_client_limit=100, global_limit=2, window_seconds=100
        )
        assert limiter.check("a").allowed
        clock.now = 50.0
        assert limiter.check("b").allowed
        clock.now = 101.0
        assert limiter.check("c").allowed
        clock.now = 102.0
        decision = limiter.check("d")
        assert decision.scope == "global"
        assert decision.retry_after_seconds == 48  # 50 + 100 - 102

    def test_denied_client_with_only_expired_stamps_leaves_no_empty_entry(self):
        clock = FakeClock(0.0)
        limiter = _limiter(
            clock, per_client_limit=5, global_limit=1, window_seconds=100
        )
        assert limiter.check("A").allowed
        clock.now = 50.0
        assert limiter.check("B").allowed is False  # global full, B untracked
        clock.now = 120.0
        assert limiter.check("C").allowed  # A expired
        clock.now = 130.0
        assert limiter.check("B").scope == "global"
        assert limiter.tracked_clients == 1


class TestClientKey:
    def test_ipv4_unchanged(self):
        from lambda_function import client_key

        assert client_key("198.51.100.9") == "198.51.100.9"

    def test_ipv6_addresses_in_one_slash_64_share_a_key(self):
        from lambda_function import client_key

        assert client_key("2001:db8:1:2::1") == client_key("2001:db8:1:2:ffff::9")

    def test_ipv6_addresses_in_different_slash_64s_differ(self):
        from lambda_function import client_key

        assert client_key("2001:db8:1:2::1") != client_key("2001:db8:1:3::1")

    def test_ipv4_mapped_ipv6_maps_to_the_ipv4_address(self):
        from lambda_function import client_key

        assert client_key("::ffff:203.0.113.7") == "203.0.113.7"

    @pytest.mark.parametrize(
        "value", [None, ["1.2.3.4"], {"ip": "1.2.3.4"}, 5, "", "not-an-ip", "1.2.3"]
    )
    def test_missing_or_unparseable_maps_to_unknown(self, value):
        from lambda_function import client_key

        assert client_key(value) == "unknown"

    def test_handler_shares_bucket_across_a_slash_64(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=1)
        first = _post_event({"message": "q"})
        second = _post_event({"message": "q"})
        first["requestContext"]["http"]["sourceIp"] = "2001:db8:1:2::1"
        second["requestContext"]["http"]["sourceIp"] = "2001:db8:1:2::2"
        assert _limited_run(None, caplog, limiter, event=first)["statusCode"] == 200
        assert _limited_run(None, caplog, limiter, event=second)["statusCode"] == 429
        assert "2001:db8" not in caplog.text

    def test_handler_non_string_source_ip_does_not_raise(self, caplog):
        limiter = _limiter(FakeClock(), per_client_limit=5)
        event = _post_event({"message": "q"})
        event["requestContext"]["http"]["sourceIp"] = ["1.2.3.4"]
        assert _limited_run(None, caplog, limiter, event=event)["statusCode"] == 200


class TestUnparseableBodiesAre400:
    def test_huge_integer_is_a_request_error(self):
        body = '{"messages":[{"role":"user","content":"hi"}],"x":' + "9" * 5000 + "}"
        assert _assert_rejected(body) == "Invalid JSON in request body"

    def test_huge_integer_through_handler_is_400(self, caplog):
        body = '{"messages":[{"role":"user","content":"hi"}],"x":' + "9" * 5000 + "}"
        result = _run(RecordingClient(_full_response()), body, caplog)
        assert result["statusCode"] == 400

    def test_deep_nesting_never_escapes_as_an_uncaught_exception(self):
        from lambda_function import ChatRequest, RequestError

        body = "[" * 30_000 + "]" * 30_000
        try:
            ChatRequest.from_body(body)
        except RequestError:
            pass

    def test_deep_nesting_in_object_value_is_a_request_error(self):
        depth = 30_000
        body = '{"message":' + "[" * depth + "]" * depth + "}"
        _assert_rejected(body)


class TestLoneSurrogatesRejected:
    def test_single_message_field(self):
        message = _assert_rejected('{"message":"\\ud800"}')
        assert "ud800" not in message and "\ud800" not in message

    def test_message_with_surrogate_among_text(self):
        _assert_rejected('{"message":"hello \\udfff world"}')

    def test_history_entry(self):
        body = json.dumps(
            {
                "messages": [
                    {"role": "user", "content": "hi"},
                    {"role": "assistant", "content": "bad \ud800"},
                    {"role": "user", "content": "again"},
                ]
            }
        )
        message = _assert_rejected(body)
        assert "\ud800" not in message

    def test_valid_astral_pair_is_still_accepted(self):
        from lambda_function import ChatRequest

        request = ChatRequest.from_body('{"message":"hi \\ud83d\\ude00"}')
        assert request.messages[0]["content"] == "hi \U0001f600"


# --- query_projects tool ------------------------------------------------------


def _qp(title, date_sort=None, *, type="Independent", status="Complete",
        featured=False, technologies=(), date=None, url=None):
    project = {"title": title, "type": type, "status": status, "featured": featured,
               "technologies": list(technologies), "url": url or f"https://x.test/{title}"}
    if date_sort is not None:
        project["date_sort"] = date_sort
    if date is not None:
        project["date"] = date
    return project


QP_TOOLS = ["Pandas", "Polars", "R"]
QP_PROJECTS = [
    _qp("Alpha", "2025-02", date="Feb 2025", featured=True,
        technologies=["**Data:** Python, Pandas"]),
    _qp("Bravo", "2025-02", date="Feb 2025", type="Guided Coursework",
        technologies=["pandas, Polars"]),
    _qp("Charlie", "2024-11", date="Nov 2024", status="In Progress", featured=True,
        technologies=["Polars"]),
    _qp("Delta", "2025-12", date="Dec 2025", technologies=["Rust"]),
    _qp("Echo", None, date="March 2023", type="Academic", technologies=["R"]),
    _qp("Foxtrot", None, type="Academic"),
    _qp("Golf", "2025-02", date="Feb 2025"),
]


def _titles(result):
    return [p["title"] for p in result["projects"]]


def _query(**kwargs):
    from lambda_function import query_projects
    kwargs.setdefault("tool_names", QP_TOOLS)
    return query_projects(QP_PROJECTS, **kwargs)


class TestQueryProjects:
    def test_no_filters_returns_every_project_newest_first_undated_last(self):
        result = _query()
        assert _titles(result) == [
            "Delta", "Alpha", "Bravo", "Golf", "Charlie", "Echo", "Foxtrot"]
        assert (result["count"], result["returned"]) == (7, 7)

    def test_each_project_carries_exactly_the_documented_fields(self):
        result = _query(tool="Polars", limit=1)
        assert result["projects"][0] == {
            "title": "Bravo", "date": "Feb 2025", "type": "Guided Coursework",
            "status": "Complete", "featured": False, "url": "https://x.test/Bravo"}

    def test_tool_matches_like_the_technology_index_case_insensitively(self):
        assert _titles(_query(tool="Pandas", sort="title")) == ["Alpha", "Bravo"]
        assert _titles(_query(tool="pANDAS", sort="title")) == ["Alpha", "Bravo"]

    def test_short_tool_names_match_whole_tokens_only(self):
        assert _titles(_query(tool="R")) == ["Echo"]

    def test_unknown_tool_is_marked_rather_than_looking_like_no_projects(self):
        result = _query(tool="NotARealTool")
        assert result["unknown_tool"] == "NotARealTool"
        assert (result["count"], result["projects"]) == (0, [])

    def test_known_tool_with_no_match_is_not_marked_unknown(self):
        result = _query(tool="Polars", project_type="Academic")
        assert result["count"] == 0 and "unknown_tool" not in result

    def test_tool_filter_works_without_a_vocabulary(self):
        from lambda_function import query_projects
        result = query_projects(QP_PROJECTS, tool="Polars")
        assert sorted(_titles(result)) == ["Bravo", "Charlie"]

    def test_type_is_an_exact_case_insensitive_match(self):
        assert _titles(_query(project_type="independent", sort="title")) == [
            "Alpha", "Charlie", "Delta", "Golf"]
        assert _query(project_type="Indep")["count"] == 0

    def test_unknown_type_lists_the_valid_values(self):
        result = _query(project_type="Hobby")
        assert result["count"] == 0
        assert result["valid_types"] == ["Independent", "Guided Coursework", "Academic"]

    def test_known_type_with_no_match_does_not_list_valid_values(self):
        result = _query(project_type="Academic", featured=True)
        assert result["count"] == 0 and "valid_types" not in result

    def test_status_is_an_exact_case_insensitive_match(self):
        assert _titles(_query(status="in progress")) == ["Charlie"]

    def test_unknown_status_lists_the_valid_values(self):
        result = _query(status="Paused")
        assert result["count"] == 0
        assert result["valid_statuses"] == ["Complete", "In Progress"]

    def test_featured_true_false_and_none_are_three_different_filters(self):
        assert _titles(_query(featured=True, sort="title")) == ["Alpha", "Charlie"]
        assert _titles(_query(featured=False, sort="title")) == [
            "Bravo", "Delta", "Echo", "Foxtrot", "Golf"]
        assert _query(featured=None)["count"] == 7

    def test_year_filters_and_excludes_undated_projects(self):
        assert _titles(_query(year=2025)) == ["Delta", "Alpha", "Bravo", "Golf"]

    def test_year_falls_back_to_the_date_text_like_the_project_index(self):
        assert _titles(_query(year=2023)) == ["Echo"]

    def test_month_alone_matches_that_month_in_any_year(self):
        assert _titles(_query(month=11)) == ["Charlie"]
        assert _titles(_query(month=2, sort="title")) == ["Alpha", "Bravo", "Golf"]

    def test_year_and_month_combine(self):
        assert _titles(_query(year=2025, month=12)) == ["Delta"]
        assert _query(year=2024, month=12)["count"] == 0

    def test_filters_combine_with_and(self):
        assert _titles(_query(project_type="Independent", year=2025, featured=True)) == ["Alpha"]
        assert _titles(_query(project_type="Guided Coursework", tool="Pandas")) == ["Bravo"]

    def test_date_asc_puts_oldest_first_and_undated_last(self):
        assert _titles(_query(sort="date_asc")) == [
            "Echo", "Charlie", "Alpha", "Bravo", "Golf", "Delta", "Foxtrot"]

    def test_ties_on_date_are_ordered_by_title_in_both_directions(self):
        assert _titles(_query(year=2025, month=2, sort="date_asc")) == ["Alpha", "Bravo", "Golf"]
        assert _titles(_query(year=2025, month=2, sort="date_desc")) == ["Alpha", "Bravo", "Golf"]

    def test_title_sort_is_case_insensitive_alphabetical(self):
        from lambda_function import query_projects
        projects = [_qp("beta", "2025-01"), _qp("Alpha", "2024-01"), _qp("Charlie", "2023-01")]
        assert _titles(query_projects(projects, sort="title")) == ["Alpha", "beta", "Charlie"]

    def test_oldest_featured_project(self):
        assert _titles(_query(featured=True, sort="date_asc", limit=1)) == ["Charlie"]

    def test_count_is_before_the_limit_and_returned_is_after(self):
        result = _query(limit=2)
        assert (result["count"], result["returned"]) == (7, 2)
        assert len(result["projects"]) == 2

    def test_limit_larger_than_the_matches_returns_them_all(self):
        result = _query(featured=True, limit=50)
        assert (result["count"], result["returned"]) == (2, 2)

    def test_unknown_sort_is_rejected(self):
        with pytest.raises(ValueError):
            _query(sort="newest")

    def test_results_are_json_serialisable(self):
        json.dumps(_query())

    def test_does_not_mutate_its_input(self):
        import copy
        before = copy.deepcopy(QP_PROJECTS)
        _query(sort="title", limit=1)
        assert QP_PROJECTS == before


class TestQueryProjectsOnTheRealKnowledgeBase:
    def test_tool_filter_agrees_with_the_technology_index_for_every_tool(self):
        from lambda_function import (build_technology_index, build_tool_vocabulary,
                                     load_knowledge_base, query_projects)
        kb = load_knowledge_base()
        names = build_tool_vocabulary(kb)
        index = build_technology_index(kb["projects"], names)
        for name in names:
            result = query_projects(kb["projects"], tool=name, tool_names=names)
            assert "unknown_tool" not in result
            assert sorted(_titles(result)) == sorted(index.get(name, [])), name

    def test_every_project_is_returned_with_no_filters(self):
        from lambda_function import load_knowledge_base, query_projects
        kb = load_knowledge_base()
        assert query_projects(kb["projects"])["count"] == len(kb["projects"])


class TestQueryToolDefinition:
    def _tool(self):
        from lambda_function import build_query_projects_tool
        return build_query_projects_tool(QP_PROJECTS)

    def test_name_and_strict_object_schema(self):
        tool = self._tool()
        assert tool["name"] == "query_projects"
        schema = tool["input_schema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert set(schema["properties"]) == {
            "tool", "project_type", "status", "featured", "year", "month", "sort", "limit",
            "titles"}

    def test_sort_enum_and_data_derived_type_and_status_enums(self):
        props = self._tool()["input_schema"]["properties"]
        assert props["sort"]["enum"] == ["date_desc", "date_asc", "title"]
        assert props["project_type"]["enum"] == ["Independent", "Guided Coursework", "Academic"]
        assert props["status"]["enum"] == ["Complete", "In Progress"]

    def test_numeric_bounds(self):
        props = self._tool()["input_schema"]["properties"]
        assert (props["month"]["minimum"], props["month"]["maximum"]) == (1, 12)
        assert props["limit"]["minimum"] == 1
        assert props["year"]["type"] == "integer" and props["featured"]["type"] == "boolean"

    def test_description_says_when_to_use_it_and_when_not_to(self):
        text = self._tool()["description"]
        for needle in ("two or more", "oldest", "count", "single lookup"):
            assert needle in text

    def test_definition_is_json_serialisable_and_deterministic(self):
        from lambda_function import build_query_projects_tool
        assert json.dumps(self._tool()) == json.dumps(build_query_projects_tool(QP_PROJECTS))


class TestExecuteQueryProjects:
    def _run(self, raw):
        from lambda_function import execute_query_projects
        return execute_query_projects(QP_PROJECTS, QP_TOOLS, raw)

    def test_valid_input_returns_json_content_and_the_validated_input(self):
        outcome = self._run({"featured": True, "sort": "date_asc", "limit": 1})
        assert outcome.is_error is False
        assert json.loads(outcome.content)["projects"][0]["title"] == "Charlie"
        assert outcome.validated == {"featured": True, "sort": "date_asc", "limit": 1}

    def test_empty_input_is_valid_and_lists_everything(self):
        outcome = self._run({})
        assert outcome.is_error is False and json.loads(outcome.content)["count"] == 7

    @pytest.mark.parametrize("raw", [
        None, "text", ["a"], 5,
        {"nope": 1},
        {"tool": 5}, {"tool": None}, {"tool": ""}, {"tool": "x" * 500},
        {"project_type": 1}, {"status": ["a"]},
        {"featured": "yes"}, {"featured": 1}, {"featured": None},
        {"year": "2025"}, {"year": 2025.0}, {"year": True}, {"year": 99999}, {"year": -1},
        {"month": 0}, {"month": 13}, {"month": "3"}, {"month": False},
        {"limit": 0}, {"limit": -3}, {"limit": 1.5}, {"limit": "2"}, {"limit": True},
        {"sort": "newest"}, {"sort": 3}, {"sort": None},
    ])
    def test_invalid_input_is_a_short_error_not_an_exception(self, raw):
        outcome = self._run(raw)
        assert outcome.is_error is True
        assert outcome.validated is None
        assert isinstance(outcome.content, str) and 0 < len(outcome.content) <= 120

    def test_errors_name_the_offending_key_but_never_echo_values(self):
        outcome = self._run({"tool": 12345678, "limit": "SECRET-VALUE"})
        assert "SECRET-VALUE" not in outcome.content and "12345678" not in outcome.content
        assert "limit" in outcome.content or "tool" in outcome.content

    def test_unknown_key_is_named_and_truncated(self):
        outcome = self._run({"k" * 300: "SECRET-VALUE"})
        assert "SECRET-VALUE" not in outcome.content
        assert len(outcome.content) <= 120

    def test_an_unknown_tool_value_is_a_result_not_an_error(self):
        outcome = self._run({"tool": "NotARealTool"})
        assert outcome.is_error is False
        assert json.loads(outcome.content)["unknown_tool"] == "NotARealTool"


class TestQueryProjectsByTitle:
    def test_matches_case_insensitively_and_trimmed(self):
        result = _query(titles=["  alpha ", "BRAVO"])
        assert sorted(_titles(result)) == ["Alpha", "Bravo"]
        assert result["count"] == 2

    def test_combines_with_other_filters_by_and(self):
        result = _query(titles=["Alpha", "Bravo", "Charlie"], featured=True)
        assert sorted(_titles(result)) == ["Alpha", "Charlie"]

    def test_projects_carry_technologies_only_when_titles_given(self):
        with_titles = _query(titles=["Alpha"])
        assert with_titles["projects"][0]["technologies"] == ["**Data:** Python, Pandas"]
        assert all("technologies" not in p for p in _query()["projects"])

    def test_unmatched_titles_are_listed_not_raised(self):
        result = _query(titles=["Alpha", "Nope"])
        assert _titles(result) == ["Alpha"]
        assert result["unknown_titles"] == ["Nope"]

    def test_no_unknown_titles_key_when_all_match(self):
        assert "unknown_titles" not in _query(titles=["Alpha"])
        assert "unknown_titles" not in _query()


class TestQueryToolTitlesArgument:
    def _tool(self):
        from lambda_function import build_query_projects_tool
        return build_query_projects_tool(QP_PROJECTS)

    def test_schema_has_title_enum_in_first_appearance_order_and_max_items(self):
        titles = self._tool()["input_schema"]["properties"]["titles"]
        assert titles["type"] == "array"
        assert titles["maxItems"] == 5
        assert titles["items"]["enum"] == [p["title"] for p in QP_PROJECTS]

    def test_description_tells_the_model_to_use_titles_for_comparisons(self):
        text = self._tool()["description"]
        assert "titles" in text and "technologies" in text

    @pytest.mark.parametrize("raw", [
        {"titles": "Alpha"}, {"titles": None}, {"titles": {}}, {"titles": []},
        {"titles": ["a"] * 6}, {"titles": [1]}, {"titles": [None]}, {"titles": [""]},
        {"titles": ["x" * 500]}, {"titles": ["Alpha", 2]},
    ])
    def test_invalid_titles_are_an_error_not_an_exception(self, raw):
        from lambda_function import execute_query_projects
        outcome = execute_query_projects(QP_PROJECTS, QP_TOOLS, raw)
        assert outcome.is_error is True and outcome.validated is None
        assert 0 < len(outcome.content) <= 120

    def test_valid_titles_run_and_report_unknown_ones(self):
        from lambda_function import execute_query_projects
        outcome = execute_query_projects(QP_PROJECTS, QP_TOOLS, {"titles": ["alpha", "Zulu"]})
        data = json.loads(outcome.content)
        assert outcome.is_error is False
        assert data["projects"][0]["technologies"] == ["**Data:** Python, Pandas"]
        assert data["unknown_titles"] == ["Zulu"]


# --- ChatAgent tool-use loop --------------------------------------------------


class FakeToolUseBlock:
    def __init__(self, id, name, input) -> None:
        self.type, self.id, self.name, self.input = "tool_use", id, name, input


def _resp(*blocks, stop_reason="end_turn", **usage):
    fields = dict(input_tokens=1, output_tokens=1, cache_read_input_tokens=0,
                  cache_creation_input_tokens=0)
    fields.update(usage)
    return FakeResponse(list(blocks), model="m-final", stop_reason=stop_reason,
                        usage=FakeUsage(**fields))


def _use(*calls, text=None, **usage):
    blocks = [FakeTextBlock(text)] if text else []
    blocks += [FakeToolUseBlock(i, n, inp) for i, n, inp in calls]
    return _resp(*blocks, stop_reason="tool_use", **usage)


def _say(text="final answer", **usage):
    return _resp(FakeTextBlock(text), **usage)


class ScriptedClient:
    """Returns the scripted responses in order; records a deep copy of each call."""

    def __init__(self, *responses, repeat_last=False) -> None:
        self.messages = self
        self._responses = list(responses)
        self._repeat_last = repeat_last
        self.calls: list[dict] = []

    def create(self, **kwargs):
        import copy
        self.calls.append(copy.deepcopy(kwargs))
        if len(self._responses) > 1 or not self._repeat_last:
            return self._responses.pop(0)
        return self._responses[0]


TOOL_KB = {
    "skills": [{"category": "Data", "tools": ["Pandas", "Polars"]}],
    "projects": QP_PROJECTS,
}


def _tool_agent(client, **kwargs):
    from lambda_function import ChatAgent
    return ChatAgent(client=client, system_prompt="SYS", tools_enabled=True,
                     knowledge_base=TOOL_KB, **kwargs)


def _req():
    from lambda_function import ChatRequest
    return ChatRequest([{"role": "user", "content": "oldest featured?"}])


class TestChatAgentToolsDisabled:
    def test_default_request_has_no_tool_arguments_and_matches_explicit_false(self):
        from lambda_function import ChatAgent
        first, second = RecordingClient(_full_response()), RecordingClient(_full_response())
        ChatAgent(client=first, system_prompt="s").respond(_req())
        ChatAgent(client=second, system_prompt="s", tools_enabled=False).respond(_req())
        assert first.calls == second.calls
        assert set(first.calls[0]) == {"model", "max_tokens", "system", "messages"}

    def test_a_tool_use_response_is_not_followed_when_disabled(self):
        from lambda_function import ChatAgent, EmptyResponseError
        client = ScriptedClient(_use(("t1", "query_projects", {})))
        with pytest.raises(EmptyResponseError):
            ChatAgent(client=client, system_prompt="s").respond(_req())
        assert len(client.calls) == 1

    def test_reply_defaults_describe_a_single_call(self):
        from lambda_function import ChatAgent
        reply = ChatAgent(client=RecordingClient(_full_response()), system_prompt="s").respond(_req())
        assert (reply.model_calls, reply.tool_calls, reply.tools_enabled) == (1, (), False)


class TestChatAgentToolLoop:
    def test_first_request_offers_the_tool_and_keeps_the_cached_system_block(self):
        from lambda_function import QUERY_PROJECTS_TOOL_NAME
        client = ScriptedClient(_say())
        _tool_agent(client).respond(_req())
        (call,) = client.calls
        assert [t["name"] for t in call["tools"]] == [QUERY_PROJECTS_TOOL_NAME]
        assert call["system"] == [
            {"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}]
        assert "tool_choice" not in call
        assert call["messages"] == [{"role": "user", "content": "oldest featured?"}]

    def test_no_tool_use_means_one_call_and_no_tool_calls(self):
        reply = _tool_agent(ScriptedClient(_say("hi"))).respond(_req())
        assert (reply.text, reply.model_calls, reply.tool_calls, reply.tools_enabled) == (
            "hi", 1, (), True)

    def test_tool_use_is_executed_and_answered_in_a_second_call(self):
        client = ScriptedClient(
            _use(("tu_1", "query_projects", {"featured": True, "sort": "date_asc", "limit": 1}),
                 text="Checking."),
            _say("The oldest one is first."))  # names no project, so no link is repaired in
        reply = _tool_agent(client).respond(_req())
        assert reply.text == "The oldest one is first."
        first, second = client.calls
        assert second["messages"][:1] == first["messages"]
        assistant, results = second["messages"][1], second["messages"][2]
        assert assistant == {"role": "assistant", "content": [
            {"type": "text", "text": "Checking."},
            {"type": "tool_use", "id": "tu_1", "name": "query_projects",
             "input": {"featured": True, "sort": "date_asc", "limit": 1}}]}
        assert results["role"] == "user"
        (block,) = results["content"]
        assert block["type"] == "tool_result" and block["tool_use_id"] == "tu_1"
        assert not block.get("is_error")
        assert json.loads(block["content"])["projects"][0]["title"] == "Charlie"

    def test_every_tool_use_block_is_answered_in_order_in_one_user_message(self):
        client = ScriptedClient(
            _use(("a", "query_projects", {"year": 2025}), ("b", "query_projects", {"month": 11})),
            _say())
        reply = _tool_agent(client).respond(_req())
        content = client.calls[1]["messages"][2]["content"]
        assert [b["tool_use_id"] for b in content] == ["a", "b"]
        assert len(reply.tool_calls) == 2

    def test_reply_lists_tool_calls_with_validated_input_and_no_results(self):
        client = ScriptedClient(_use(("a", "query_projects", {"year": 2025})), _say())
        reply = _tool_agent(client).respond(_req())
        assert reply.tool_calls == (
            {"name": "query_projects", "input": {"year": 2025}, "is_error": False},)

    def test_invalid_input_becomes_an_error_tool_result_not_an_exception(self):
        client = ScriptedClient(
            _use(("a", "query_projects", {"month": 99, "evil": "SECRET-VALUE"})), _say("ok"))
        reply = _tool_agent(client).respond(_req())
        (block,) = client.calls[1]["messages"][2]["content"]
        assert block["is_error"] is True and block["tool_use_id"] == "a"
        assert "SECRET-VALUE" not in json.dumps(block)
        assert reply.text == "ok"
        assert reply.tool_calls == ({"name": "query_projects", "input": None, "is_error": True},)

    def test_unknown_tool_name_becomes_an_error_tool_result(self):
        client = ScriptedClient(_use(("a", "delete_everything", {"x": 1})), _say())
        reply = _tool_agent(client).respond(_req())
        (block,) = client.calls[1]["messages"][2]["content"]
        assert block["is_error"] is True and "delete_everything" not in block["content"]
        assert reply.tool_calls[0]["is_error"] is True

    def test_loop_stops_at_the_cap_and_the_final_call_offers_no_tools(self):
        from lambda_function import MAX_TOOL_ROUNDS
        client = ScriptedClient(_use(("a", "query_projects", {})), repeat_last=True)
        from lambda_function import EmptyResponseError
        with pytest.raises(EmptyResponseError):
            _tool_agent(client).respond(_req())
        assert len(client.calls) == MAX_TOOL_ROUNDS + 1 == 3
        for call in client.calls[:-1]:
            assert "tool_choice" not in call
        assert client.calls[-1]["tool_choice"] == {"type": "none"}

    def test_the_final_call_keeps_the_tool_definitions_so_the_request_stays_valid(self):
        from lambda_function import EmptyResponseError
        client = ScriptedClient(_use(("a", "query_projects", {})), repeat_last=True)
        with pytest.raises(EmptyResponseError):
            _tool_agent(client).respond(_req())
        assert client.calls[-1]["tools"] == client.calls[0]["tools"]

    def test_text_on_the_final_capped_call_is_returned(self):
        client = ScriptedClient(
            _use(("a", "query_projects", {})), _use(("b", "query_projects", {})),
            _say("done"))
        reply = _tool_agent(client).respond(_req())
        assert (reply.text, reply.model_calls) == ("done", 3)

    def test_system_block_is_identical_and_first_on_every_call(self):
        client = ScriptedClient(
            _use(("a", "query_projects", {})), _use(("b", "query_projects", {})), _say())
        _tool_agent(client).respond(_req())
        assert len({json.dumps(c["system"], sort_keys=True) for c in client.calls}) == 1
        assert client.calls[0]["system"][0]["cache_control"] == {"type": "ephemeral"}

    def test_usage_is_summed_across_calls_and_stop_reason_is_the_last(self):
        client = ScriptedClient(
            _use(("a", "query_projects", {}), input_tokens=10, output_tokens=2,
                 cache_read_input_tokens=100, cache_creation_input_tokens=1000),
            _resp(FakeTextBlock("x"), stop_reason="max_tokens", input_tokens=20,
                  output_tokens=3, cache_read_input_tokens=200, cache_creation_input_tokens=0))
        reply = _tool_agent(client).respond(_req())
        assert (reply.input_tokens, reply.output_tokens) == (30, 5)
        assert (reply.cache_read_input_tokens, reply.cache_creation_input_tokens) == (300, 1000)
        assert reply.stop_reason == "max_tokens" and reply.model == "m-final"
        assert reply.model_calls == 2

    def test_the_callers_message_list_is_not_mutated(self):
        request = _req()
        before = json.dumps(request.messages)
        _tool_agent(ScriptedClient(_use(("a", "query_projects", {})), _say())).respond(request)
        assert json.dumps(request.messages) == before

    def test_api_error_mid_loop_is_an_api_error(self):
        import anthropic
        from lambda_function import ApiError

        class Failing(ScriptedClient):
            def create(self, **kwargs):
                if self.calls:
                    raise anthropic.APIError(message="down", request=None, body=None)
                return super().create(**kwargs)

        with pytest.raises(ApiError):
            _tool_agent(Failing(_use(("a", "query_projects", {})), _say())).respond(_req())

    def test_tools_enabled_loads_the_bundled_knowledge_base_by_default(self):
        from lambda_function import ChatAgent
        client = ScriptedClient(_say())
        ChatAgent(client=client, system_prompt="s", tools_enabled=True).respond(_req())
        enum = client.calls[0]["tools"][0]["input_schema"]["properties"]["project_type"]["enum"]
        assert "Guided Coursework" in enum

    def test_tools_are_not_sent_when_a_disabled_agent_is_given_a_knowledge_base(self):
        from lambda_function import ChatAgent
        client = ScriptedClient(_say())
        ChatAgent(client=client, system_prompt="s", knowledge_base=TOOL_KB).respond(_req())
        assert "tools" not in client.calls[0]


class TestToolsEnabledFromEnv:
    @pytest.mark.parametrize("value", ["0", "false", "FALSE", " False ", "off", "no"])
    def test_disabling_values(self, value):
        from lambda_function import tools_enabled_from_env
        assert tools_enabled_from_env({"CHAT_TOOLS_ENABLED": value}) is False

    @pytest.mark.parametrize("value", ["", "1", "true", "yes", "on", "2"])
    def test_everything_else_is_on(self, value):
        from lambda_function import tools_enabled_from_env
        assert tools_enabled_from_env({"CHAT_TOOLS_ENABLED": value}) is True

    def test_unset_is_on(self):
        from lambda_function import tools_enabled_from_env
        assert tools_enabled_from_env({}) is True

    def _default_call(self, monkeypatch, env_value):
        import lambda_function
        client = RecordingClient(_full_response())
        monkeypatch.setattr(lambda_function.anthropic, "Anthropic", lambda: client)
        monkeypatch.setattr(lambda_function, "build_system_prompt", lambda: "KB PROMPT")
        monkeypatch.setenv("CHAT_LENGTH_CAP_ENABLED", "0")  # these fakes only model create()
        if env_value is None:
            monkeypatch.delenv("CHAT_TOOLS_ENABLED", raising=False)
        else:
            monkeypatch.setenv("CHAT_TOOLS_ENABLED", env_value)
        lambda_function.create_default_agent().respond(_req())
        return client.calls[0]

    def test_production_default_agent_has_tools_on(self, monkeypatch):
        assert "tools" in self._default_call(monkeypatch, None)

    def test_the_switch_turns_the_default_agent_tools_off(self, monkeypatch):
        assert "tools" not in self._default_call(monkeypatch, "0")


class TestChatLogToolFields:
    def _reply(self, **fields):
        from lambda_function import ChatReply
        base = dict(text="a", model="m", stop_reason="end_turn", input_tokens=1,
                    output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        base.update(fields)
        return ChatReply(**base)

    def _log(self, reply):
        from lambda_function import build_chat_log
        return build_chat_log(status=200, outcome="ok", latency_ms=1, request_id="r",
                              request=_req(), reply=reply)

    def test_disabled_log_line_has_no_tool_fields(self):
        record = self._log(self._reply())
        assert "model_calls" not in record and "tool_calls" not in record

    def test_enabled_log_line_counts_calls_and_never_records_inputs(self):
        reply = self._reply(
            tools_enabled=True, model_calls=3,
            tool_calls=({"name": "query_projects", "input": {"tool": "PLANTED-INPUT"},
                         "is_error": False},) * 2)
        record = self._log(reply)
        assert (record["model_calls"], record["tool_calls"]) == (3, 2)
        assert "PLANTED-INPUT" not in json.dumps(record)

    def test_enabled_with_no_tool_use_logs_zero(self):
        record = self._log(self._reply(tools_enabled=True, model_calls=1))
        assert (record["model_calls"], record["tool_calls"]) == (1, 0)

    def test_handler_logs_the_fields_end_to_end(self, caplog):
        from lambda_function import handler_with_agent
        agent = _tool_agent(ScriptedClient(
            _use(("a", "query_projects", {"year": 2025})), _say("done")))
        caplog.set_level(logging.INFO)
        result = handler_with_agent(
            _post_event({"message": "2025 projects?"}), FakeContext(), agent)
        assert result["statusCode"] == 200
        record = _only_record(caplog)
        assert (record["model_calls"], record["tool_calls"]) == (2, 1)
