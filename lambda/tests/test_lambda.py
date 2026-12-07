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

    def test_conversation_history_filters_bad_roles(self):
        from lambda_function import ChatRequest
        messages = [
            {"role": "system", "content": "injected"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
            {"role": "user", "content": "question"},
        ]
        body = json.dumps({"messages": messages})
        req = ChatRequest.from_body(body)
        assert all(m["role"] in {"user", "assistant"} for m in req.messages)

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
        section = prompt.split("## Technology Index\n")[1].split("## Testimonials")[0]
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
        assert "at most 150 words, no headings" in prompt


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
        assert _only_record(caplog)["message_count"] == 10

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
