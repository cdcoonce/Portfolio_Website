"""Tests for the server-side length cap: the pure guard and the streaming agent."""

import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evals.fakes import (  # noqa: E402
    StreamingFakeClient,
    chunked,
    text_response,
    tool_use_response,
)


def words(n: int, word: str = "alpha") -> str:
    return " ".join([word] * n)


def prose(n: int) -> str:
    """n words in sentences of ten words, ending with a period."""
    sentences = []
    for i in range(n // 10):
        sentences.append(" ".join(["Word"] + [f"w{i}x{j}" for j in range(8)] + ["end."]))
    return " ".join(sentences)


PROJECTS = [
    {"title": "Oura Ring Health Data Pipeline", "url": "https://github.com/cdcoonce/Oura-Pipeline"},
    {"title": "Ring", "url": "https://example.com/ring"},
    {"title": "Portfolio Website", "url": "https://charleslikesdata.com"},
]


class TestIsListShaped:
    @pytest.mark.parametrize(
        "text",
        [
            "- one\n- two",
            "* one\n* two",
            "\u2022 one\n\u2022 two",
            "1. one\n2. two",
            "1) one\n2) two",
            "Intro:\n  - one\n  - two\nend",
            "+ one\n+ two",
            "\u2013 one\n\u2013 two",
        ],
    )
    def test_two_item_lines_are_a_list(self, text):
        from lambda_function import is_list_shaped
        assert is_list_shaped(text) is True

    @pytest.mark.parametrize(
        "text",
        ["- only one bullet\nthen prose", "Intro\n1. first item", "+ one", "\u2013 one"],
    )
    def test_a_single_item_line_is_enough(self, text):
        from lambda_function import is_list_shaped
        assert is_list_shaped(text) is True

    def test_a_markdown_table_row_is_a_list(self):
        from lambda_function import is_list_shaped
        assert is_list_shaped("Name | Year\n| A | 2020 |\nprose") is True

    def test_item_per_paragraph_with_urls_is_a_list(self):
        from lambda_function import is_list_shaped
        text = "Alpha does things. https://a.example/x\n\nBeta does others. https://b.example/y"
        assert is_list_shaped(text) is True

    def test_one_url_line_followed_by_prose_is_not_a_list(self):
        from lambda_function import is_list_shaped
        assert is_list_shaped("Read it here https://a.example/x\nMore prose after.") is False

    def test_two_url_lines_then_more_text_is_a_list(self):
        from lambda_function import is_list_shaped
        text = "A https://a.example/x\nB https://b.example/y\nclosing words"
        assert is_list_shaped(text) is True

    def test_a_url_in_the_last_line_only_is_not_a_list(self):
        from lambda_function import is_list_shaped
        assert is_list_shaped("Prose here.\nMore prose https://a.example/x") is False

    @pytest.mark.parametrize(
        "text",
        [
            "He works well - really well - on pipelines.",
            "Plain prose.\nSecond line of prose.",
            "**Bold** start\n**Bold** again",
            "1.5 million rows\n2.5 million rows",
            "Para one.\n\nPara two without any link.",
        ],
    )
    def test_prose_is_not_a_list(self, text):
        from lambda_function import is_list_shaped
        assert is_list_shaped(text) is False

    def test_unbulleted_url_paragraph_list_is_not_cut(self):
        from lambda_function import should_stop
        text = "\n\n".join(f"Project {i} " + words(40) + f" https://x.example/{i}" for i in range(6))
        assert len(text.split()) > 150 and should_stop(text) is False


class TestShouldStop:
    def test_cap_constant(self):
        from lambda_function import LENGTH_CAP_WORDS
        assert LENGTH_CAP_WORDS == 150

    def test_150_words_is_fine_151_stops(self):
        from lambda_function import should_stop
        assert should_stop(words(150)) is False
        assert should_stop(words(151)) is True

    def test_a_long_list_never_stops(self):
        from lambda_function import should_stop
        text = "\n".join(f"- item {i} " + words(10) for i in range(30))
        assert should_stop(text) is False


class TestSingleLinkProseIsCapped:
    def test_prose_with_one_link_line_is_capped(self):
        from lambda_function import should_stop, trim_to_cap
        text = prose(20) + " https://a.example/x\n" + prose(350)
        assert should_stop(text) is True
        assert len(trim_to_cap(text).split()) <= 150

    def test_two_url_line_list_over_the_cap_is_untouched(self):
        from lambda_function import should_stop
        text = "\n\n".join(f"Project {i} " + words(40) + f" https://x.example/{i}" for i in range(2))
        text += "\n\n" + words(150)
        assert len(text.split()) > 150 and should_stop(text) is False

    def test_streaming_prefixes_of_a_link_per_line_list_never_stop(self):
        from lambda_function import should_stop
        full = "\n\n".join(f"Project {i} " + words(30) + f" https://x.example/{i}" for i in range(8))
        for n in range(1, len(full) + 1):
            assert should_stop(full[:n]) is False, n

    def test_streaming_prefixes_of_prose_with_one_link_stop_past_the_cap(self):
        from lambda_function import should_stop
        full = prose(20) + " https://a.example/x\n" + prose(300)
        stops = [n for n in range(1, len(full) + 1) if should_stop(full[:n])]
        assert stops and len(full[: stops[0]].split()) == 151


class TestTrimToCap:
    def test_short_text_is_unchanged_apart_from_trailing_whitespace(self):
        from lambda_function import trim_to_cap
        assert trim_to_cap("Hello there.  \n") == "Hello there."

    def test_ends_on_the_last_sentence_end_inside_the_span(self):
        from lambda_function import trim_to_cap
        out = trim_to_cap(prose(300))
        assert out.endswith("end.")
        assert len(out.split()) <= 150
        assert len(out.split()) >= 140

    def test_whitespace_inside_is_preserved(self):
        from lambda_function import trim_to_cap
        text = "First one.\n\nSecond one. " + prose(300)
        assert trim_to_cap(text).startswith("First one.\n\nSecond one. ")

    @pytest.mark.parametrize(
        "bit",
        [
            "The score was 36.5 overall",
            "across U.S. metros today",
            "across U.S. Metros today",
            "better than vs. kNN here",
            "better than vs. KNN here",
            "see https://example.com/a.b/c today",
        ],
    )
    def test_never_cuts_inside_a_decimal_abbreviation_or_url(self, bit):
        from lambda_function import trim_to_cap
        # The tricky bit sits in the second half with no real sentence end after
        # it; the only sentence end is early, so the cut falls back to the
        # ellipsis and must keep the whole bit.
        text = "Intro sentence ends here. " + words(60) + " " + bit + " " + words(100)
        out = trim_to_cap(text)
        assert out.endswith("…")
        assert bit in out

    @pytest.mark.parametrize("bit", ["U.S. Metros", "vs. KNN"])
    def test_abbreviation_before_a_capital_is_not_a_sentence_end(self, bit):
        from lambda_function import trim_to_cap
        text = words(100) + " " + bit + " " + words(100)
        out = trim_to_cap(text)
        assert out.endswith("…") and bit in out

    def test_does_not_cut_at_a_decimal_period(self):
        from lambda_function import trim_to_cap
        text = words(70) + " It scored 36.5 which is high " + prose(300)
        out = trim_to_cap(text)
        assert not out.endswith("36.")
        assert out.endswith("end.")

    def test_ellipsis_fallback_when_no_sentence_end_in_second_half(self):
        from lambda_function import trim_to_cap
        text = "Short start. " + words(300)
        out = trim_to_cap(text)
        assert out.endswith("…")
        assert len(out.split()) == 150

    def test_ellipsis_is_not_glued_to_a_url(self):
        from lambda_function import trim_to_cap
        text = words(149) + " https://example.com/x " + words(100)
        out = trim_to_cap(text)
        assert "https://example.com/x…" not in out
        assert out.endswith("…")

    def test_sentence_end_with_closing_quote(self):
        from lambda_function import trim_to_cap
        text = words(40) + ' He said "stop." ' + "Then more words " + prose(300)
        assert trim_to_cap(prose(300)).endswith("end.")
        assert trim_to_cap(text) != ""

    def test_result_never_exceeds_the_cap(self):
        from lambda_function import trim_to_cap
        for n in (151, 200, 400):
            assert len(trim_to_cap(words(n)).split()) <= 150
            assert len(trim_to_cap(prose(n - n % 10)).split()) <= 150


class TestTrimRules:
    def test_a_sentence_end_in_the_first_half_is_not_used(self):
        from lambda_function import trim_to_cap
        text = "Early sentence. " + words(300, "Alpha")
        out = trim_to_cap(text)
        assert out.endswith("…") and not out.endswith("sentence.")

    def test_a_capital_letter_must_follow_a_sentence_end(self):
        from lambda_function import trim_to_cap
        text = words(100) + " Done. then lowercase " + words(100)
        out = trim_to_cap(text)
        assert out.endswith("…") and "Done. then" in out

    @pytest.mark.parametrize("closer", ['"', ")", "]", "\u201d", "\u2019", "**", "*", "_", "`"])
    def test_closers_after_the_period_stay_with_the_sentence(self, closer):
        from lambda_function import trim_to_cap
        opener = closer if closer in ("**", "`") else ""
        text = words(100) + " " + opener + "the end." + closer + " Next sentence " + words(100)
        out = trim_to_cap(text)
        assert out.endswith("the end." + closer)

    def test_does_not_end_inside_an_unclosed_link(self):
        from lambda_function import trim_to_cap
        text = prose(100) + " See [My Project (" + words(2) + " " + prose(300)
        out = trim_to_cap(text)
        assert "[My" not in out and out.endswith("See…")

    def test_does_not_end_inside_a_link_target(self):
        from lambda_function import trim_to_cap
        text = prose(90) + " See [My Project](https://example.com/very/long " + prose(300)
        out = trim_to_cap(text)
        assert "[My" not in out and out.endswith("See…")

    def test_a_complete_link_is_kept(self):
        from lambda_function import trim_to_cap
        text = prose(90) + " See [My Project](https://example.com/p) now. Next " + words(300)
        assert "[My Project](https://example.com/p)" in trim_to_cap(text)

    def test_does_not_end_inside_unclosed_bold(self):
        from lambda_function import trim_to_cap
        text = prose(100) + " Then **bold start " + prose(300)
        out = trim_to_cap(text)
        assert "**" not in out and out.endswith("Then…")

    def test_does_not_end_inside_an_unclosed_backtick(self):
        from lambda_function import trim_to_cap
        text = prose(100) + " Then `code start " + prose(300)
        out = trim_to_cap(text)
        assert "`" not in out and out.endswith("Then…")

    def test_backing_off_applies_the_ellipsis_rule(self):
        from lambda_function import trim_to_cap
        text = words(100) + " **bold " + words(300)
        out = trim_to_cap(text)
        assert "**" not in out and out.endswith("…")


class TestSentenceEndBeforeMarkdownOrQuote:
    def test_bold_label_case_ends_on_a_sentence_not_an_ellipsis(self):
        from lambda_function import trim_to_cap
        text = (
            "**Storage:** " + prose(100) + " Solar, wind and analytics). **At Clearway** "
            + " ".join(["more"] * 200)
        )
        out = trim_to_cap(text)
        assert not out.endswith("\u2026")
        assert out.endswith("analytics).")
        assert out.count("**") % 2 == 0

    @pytest.mark.parametrize("opener", ["**", "_", "`", '"', "\u201c", "\u2018", "'", "(", "["])
    def test_each_opener_after_a_sentence_end(self, opener):
        from lambda_function import trim_to_cap
        text = words(100) + " done. " + opener + "Then " + words(120)
        out = trim_to_cap(text)
        assert out.endswith("done.") and "\u2026" not in out

    def test_a_sentence_end_at_35_percent_is_kept_without_ellipsis(self):
        from lambda_function import trim_to_cap
        text = words(52) + " Finished here. " + words(300, "Beta")
        out = trim_to_cap(text)
        assert out.endswith("Finished here.") and "\u2026" not in out

    def test_a_sentence_end_at_20_percent_falls_back_to_ellipsis(self):
        from lambda_function import trim_to_cap
        text = words(28) + " Finished here. " + words(300, "Beta")
        out = trim_to_cap(text)
        assert out.endswith("\u2026") and "Finished here." in out

    @pytest.mark.parametrize("opener", ["**", "_", "(", '"'])
    def test_abbreviation_before_an_opener_is_not_a_sentence_end(self, opener):
        from lambda_function import trim_to_cap
        text = words(100) + " better than vs. " + opener + "Then" + (opener if opener in ("**", "_") else "") + " " + words(100)
        out = trim_to_cap(text)
        assert out.endswith("\u2026") and "vs." in out

    def test_cut_never_lands_between_an_opener_and_its_text(self):
        from lambda_function import trim_to_cap
        text = words(100) + " done. **" + words(120)
        out = trim_to_cap(text)
        assert out.count("**") % 2 == 0 and not out.endswith("**")


class TestAppendMissingLink:
    def test_appended_when_missing_and_a_title_is_present(self):
        from lambda_function import append_missing_link
        out = append_missing_link("The Portfolio Website runs on Astro.", PROJECTS)
        assert out == "The Portfolio Website runs on Astro. https://charleslikesdata.com"

    def test_title_match_is_case_insensitive(self):
        from lambda_function import append_missing_link
        assert append_missing_link("see portfolio website now", PROJECTS).endswith(
            " https://charleslikesdata.com")

    def test_ampersand_matches_and(self):
        from lambda_function import append_missing_link
        projects = [{"title": "Sleep Deprivation & Cognitive Performance Analysis",
                     "url": "https://x.example/sleep"}]
        out = append_missing_link("Sleep Deprivation and Cognitive Performance Analysis shows it.",
                                  projects)
        assert out.endswith(" https://x.example/sleep")
        out = append_missing_link("Sleep deprivation  &  cognitive performance, analysis", projects)
        assert out.endswith(" https://x.example/sleep")

    def test_ampersand_in_a_title_is_decided_by_the_exact_rule(self):
        from lambda_function import append_missing_link
        projects = [{"title": "Alpha Cognitive Study", "url": "https://x.example/a"},
                    {"title": "Sleep & Cognitive Work", "url": "https://x.example/b"}]
        out = append_missing_link("Sleep and Cognitive Work, then Alpha Cognitive Study.", projects)
        assert out.endswith(" https://x.example/b")

    def test_not_appended_when_a_url_exists(self):
        from lambda_function import append_missing_link
        text = "Portfolio Website is at http://elsewhere.dev ok"
        assert append_missing_link(text, PROJECTS) == text

    def test_earliest_title_wins(self):
        from lambda_function import append_missing_link
        out = append_missing_link("Portfolio Website then the Oura Ring Health Data Pipeline.", PROJECTS)
        assert out.endswith(" https://charleslikesdata.com")

    def test_longest_title_wins_an_overlap(self):
        from lambda_function import append_missing_link
        out = append_missing_link("The Oura Ring Health Data Pipeline is great.", PROJECTS)
        assert out.endswith(" https://github.com/cdcoonce/Oura-Pipeline")

    def test_longest_title_wins_at_the_same_position_whatever_the_order(self):
        from lambda_function import append_missing_link
        for projects in (PROJECTS, list(reversed(PROJECTS))):
            out = append_missing_link("Oura Ring Health Data Pipeline", projects)
            assert out.endswith("Oura-Pipeline")

    def test_longest_title_wins_a_tie_on_position(self):
        from lambda_function import append_missing_link
        projects = [{"title": "Oura", "url": "https://x.example/short"},
                    {"title": "Oura Ring Health", "url": "https://x.example/long"}]
        for order in (projects, projects[::-1]):
            assert append_missing_link("Oura Ring Health stuff.", order).endswith("/long")

    def test_unchanged_when_nothing_matches(self):
        from lambda_function import append_missing_link
        assert append_missing_link("Nothing relevant here.", PROJECTS) == "Nothing relevant here."

    def test_whole_words_only(self):
        from lambda_function import append_missing_link
        projects = [{"title": "Report", "url": "https://x.example/r"}]
        assert append_missing_link("A reportage piece.", projects) == "A reportage piece."
        assert append_missing_link("The report is out.", projects).endswith("https://x.example/r")

    @pytest.mark.parametrize("url", [None, "", "   ", "ftp://x.example", "/relative", "javascript:1"])
    def test_projects_without_an_http_url_are_skipped(self, url):
        from lambda_function import append_missing_link
        projects = [{"title": "Portfolio Website", "url": url}]
        assert append_missing_link("The Portfolio Website.", projects) == "The Portfolio Website."
        assert append_missing_link("The Portfolio Website.", projects + [{"title": "x"}]) == (
            "The Portfolio Website.")

    def test_a_skipped_project_does_not_block_a_valid_one(self):
        from lambda_function import append_missing_link
        projects = [{"title": "Portfolio Website Long Title", "url": None},
                    {"title": "Portfolio Website", "url": "https://ok.example"}]
        assert append_missing_link("The Portfolio Website long title.", projects).endswith(
            "https://ok.example")


TOKEN_PROJECTS = [
    {"title": "Ames Housing Price Prediction", "url": "https://github.com/x/Ames"},
    {"title": "Spaceship Titanic Classification", "url": "https://github.com/x/Titanic"},
    {"title": "Wine Quality Analysis", "url": "https://github.com/x/Wine"},
    {"title": "NYC Collision Analysis", "url": "https://github.com/x/NYC"},
]


class TestAppendMissingLinkTokenOverlap:
    def test_a_distinctive_word_from_the_answer_picks_the_project(self):
        from lambda_function import append_missing_link
        out = append_missing_link("Charles compared three regression models on Ames lots.",
                                  TOKEN_PROJECTS)
        assert out.endswith(" https://github.com/x/Ames")

    def test_the_user_message_counts_too(self):
        from lambda_function import append_missing_link
        out = append_missing_link("He compared three models in depth.", TOKEN_PROJECTS,
                                  "Tell me about the spaceship titanic work")
        assert out.endswith(" https://github.com/x/Titanic")

    def test_a_tie_appends_nothing(self):
        from lambda_function import append_missing_link
        text = "Both the wine and the collision work were studied."
        assert append_missing_link(text, TOKEN_PROJECTS) == text

    def test_higher_count_beats_the_runner_up(self):
        from lambda_function import append_missing_link
        out = append_missing_link("Spaceship rides, plus wine and the titanic tale.", TOKEN_PROJECTS)
        assert out.endswith("/Titanic")

    def test_generic_words_do_not_count(self):
        from lambda_function import append_missing_link
        text = "A data analysis project with a pipeline and a dashboard using models."
        assert append_missing_link(text, TOKEN_PROJECTS) == text

    def test_a_stopword_alone_never_picks_a_project(self):
        from lambda_function import append_missing_link
        projects = [{"title": "Wine Quality Analysis", "url": "https://x.example/w"},
                    {"title": "Baby Names Trends", "url": "https://x.example/b"}]
        text = "A careful analysis of the whole thing."
        assert append_missing_link(text, projects) == text

    @pytest.mark.parametrize("word", ["trade", "google"])
    def test_words_that_turn_up_in_non_project_answers_do_not_count(self, word):
        from lambda_function import append_missing_link
        projects = [{"title": "Housing Commute Trade Off", "url": "https://x.example/h"},
                    {"title": "Google Analytics Archive", "url": "https://x.example/g"}]
        text = f"His {word} experience is broad."
        assert append_missing_link(text, projects) == text

    def test_short_tokens_do_not_count(self):
        from lambda_function import append_missing_link
        text = "NYC is big."
        assert append_missing_link(text, TOKEN_PROJECTS) == text

    def test_tokens_match_whole_words_only(self):
        from lambda_function import append_missing_link
        text = "Winery tours and collisionless physics."
        assert append_missing_link(text, TOKEN_PROJECTS) == text

    def test_a_url_in_the_text_blocks_it(self):
        from lambda_function import append_missing_link
        text = "Ames https://elsewhere.example"
        assert append_missing_link(text, TOKEN_PROJECTS) == text

    def test_exact_title_beats_token_overlap(self):
        from lambda_function import append_missing_link
        out = append_missing_link("Wine Quality Analysis, and Ames, Ames housing.", TOKEN_PROJECTS)
        assert out.endswith("/Wine")

    def test_tokens_from_a_project_without_a_url_are_ignored(self):
        from lambda_function import append_missing_link
        projects = [{"title": "Ames Housing Price Prediction", "url": None},
                    {"title": "Wine Quality Analysis", "url": "https://github.com/x/Wine"}]
        text = "Ames and wine."
        assert append_missing_link(text, projects).endswith("/Wine")


# ---------------------------------------------------------------- agent


def _agent(client, **kwargs):
    from lambda_function import ChatAgent
    return ChatAgent(client=client, system_prompt="SYS", length_cap_enabled=True,
                     knowledge_base={"projects": PROJECTS, "skills": []}, **kwargs)


def _req():
    from lambda_function import ChatRequest
    return ChatRequest([{"role": "user", "content": "tell me about the portfolio"}])


LONG_PROSE = "The Portfolio Website is covered here. " + prose(300)


def _long_prose_client():
    return StreamingFakeClient((chunked(LONG_PROSE), text_response(LONG_PROSE, input_tokens=70,
                                cache_read_input_tokens=900, output_tokens=410)))


class TestAgentCapOn:
    def test_long_prose_is_stopped_early_and_trimmed(self):
        client = _long_prose_client()
        reply = _agent(client).respond(_req())
        (manager,) = client.managers
        assert manager.exited and manager.exited_early
        assert manager.stream.consumed < len(chunked(LONG_PROSE))
        body, _, link = reply.text.rpartition(" ")
        assert link == "https://charleslikesdata.com"
        assert len(body.split()) <= 150 and body.endswith("end.")
        assert reply.stop_reason == "length_cap"
        assert reply.length_capped is True
        assert len(client.stream_calls) == 1 and client.create_calls == []

    def test_usage_comes_from_the_snapshot(self):
        from evals.fakes import SNAPSHOT_OUTPUT_TOKENS
        reply = _agent(_long_prose_client()).respond(_req())
        assert (reply.input_tokens, reply.cache_read_input_tokens) == (70, 900)
        assert reply.output_tokens == SNAPSHOT_OUTPUT_TOKENS
        assert reply.model == "claude-fake-model"

    def test_a_long_list_is_not_capped(self):
        text = "\n".join(f"- Project {i} " + words(12) for i in range(25))
        assert len(text.split()) > 300
        client = StreamingFakeClient((chunked(text), text_response(text)))
        reply = _agent(client).respond(_req())
        assert reply.text == text
        assert reply.length_capped is False and reply.stop_reason == "end_turn"
        assert client.managers[0].exited_early is False

    def test_a_short_answer_matches_the_non_streaming_path(self):
        from lambda_function import ChatAgent
        final = text_response("Short answer.", input_tokens=5, output_tokens=7,
                              cache_read_input_tokens=3, cache_creation_input_tokens=2)
        streamed = _agent(StreamingFakeClient((["Short ", "answer."], final))).respond(_req())
        plain_client = StreamingFakeClient((["x"], final))
        plain = ChatAgent(client=plain_client, system_prompt="SYS").respond(_req())
        assert streamed == plain

    def test_the_stream_gets_the_same_kwargs_as_create(self):
        from lambda_function import ChatAgent
        final = text_response("ok.")
        on = StreamingFakeClient((["ok."], final))
        off = StreamingFakeClient((["ok."], final))
        _agent(on).respond(_req())
        ChatAgent(client=off, system_prompt="SYS").respond(_req())
        assert on.stream_calls == off.create_calls

    def test_tool_round_then_long_final_answer_is_capped_on_the_final_round(self):
        from lambda_function import QUERY_PROJECTS_TOOL_NAME
        use = tool_use_response(("t1", QUERY_PROJECTS_TOOL_NAME, {"year": 2025}), input_tokens=40)
        client = StreamingFakeClient(([], use), (chunked(LONG_PROSE), text_response(
            LONG_PROSE, input_tokens=60)))
        reply = _agent(client, tools_enabled=True).respond(_req())
        assert len(client.stream_calls) == 2 and client.create_calls == []
        second = client.stream_calls[1]["messages"]
        assert second[-1]["content"][0]["type"] == "tool_result"
        assert second[-2]["content"][0]["type"] == "tool_use"
        assert reply.length_capped and reply.stop_reason == "length_cap"
        assert reply.model_calls == 2 and len(reply.tool_calls) == 1
        assert reply.input_tokens == 100
        assert client.managers[1].exited_early

    def test_a_tool_round_without_long_text_is_not_capped(self):
        from lambda_function import QUERY_PROJECTS_TOOL_NAME
        use = tool_use_response(("t1", QUERY_PROJECTS_TOOL_NAME, {}))
        client = StreamingFakeClient(([], use), (["Done."], text_response("Done.")))
        reply = _agent(client, tools_enabled=True).respond(_req())
        assert (reply.text, reply.length_capped, reply.model_calls) == ("Done.", False, 2)

    def test_cap_off_uses_create_and_never_streams(self):
        from lambda_function import ChatAgent
        client = StreamingFakeClient((chunked(LONG_PROSE), text_response(LONG_PROSE)))
        reply = ChatAgent(client=client, system_prompt="SYS").respond(_req())
        assert client.stream_calls == [] and len(client.create_calls) == 1
        assert reply.length_capped is False
        assert reply.text == LONG_PROSE + " https://charleslikesdata.com"  # link repair, not the cap
        explicit = ChatAgent(client=client, system_prompt="SYS", length_cap_enabled=False)
        explicit.respond(_req())
        assert client.stream_calls == []

    def test_api_errors_from_the_stream_become_api_error(self):
        import anthropic
        import httpx
        from lambda_function import ApiError

        class Boom:
            messages = None

            def __init__(self):
                self.messages = self

            def stream(self, **kwargs):
                raise anthropic.APIConnectionError(
                    request=httpx.Request("POST", "https://x.invalid"))

        with pytest.raises(ApiError):
            _agent(Boom()).respond(_req())


class TestAgentLinkUsesTheQuestion:
    def test_the_latest_user_message_reaches_the_matcher(self):
        from lambda_function import ChatAgent, ChatRequest
        kb = {"projects": [{"title": "Spaceship Titanic Classification",
                            "url": "https://github.com/x/Titanic"},
                           {"title": "Wine Quality Analysis", "url": "https://github.com/x/Wine"}],
              "skills": []}
        client = StreamingFakeClient((chunked(prose(300)), text_response(prose(300))))
        agent = ChatAgent(client=client, system_prompt="S", length_cap_enabled=True,
                          knowledge_base=kb)
        request = ChatRequest([{"role": "user", "content": "tell me about titanic"}])
        assert agent.respond(request).text.endswith(" https://github.com/x/Titanic")


class _RaisingStream:
    """Yields one chunk, then raises ``exc`` while the stream is being read."""

    def __init__(self, exc):
        self.messages = self
        self._exc = exc

    def stream(self, **kwargs):
        exc = self._exc

        class Manager:
            def __enter__(self_inner):
                class S:
                    def _gen(self_s):
                        yield "Hello "
                        raise exc

                    @property
                    def text_stream(self_s):
                        return self_s._gen()

                return S()

            def __exit__(self_inner, *a):
                return None

        return Manager()


class TestMidStreamTransportErrors:
    def _error(self):
        import httpx
        return httpx.RemoteProtocolError("peer closed connection")

    def test_agent_maps_it_to_api_error(self):
        from lambda_function import ApiError
        with pytest.raises(ApiError):
            _agent(_RaisingStream(self._error())).respond(_req())

    def test_agent_maps_it_in_the_tool_loop_too(self):
        from lambda_function import ApiError
        with pytest.raises(ApiError):
            _agent(_RaisingStream(self._error()), tools_enabled=True).respond(_req())

    def test_handler_answers_like_an_api_error(self):
        import anthropic
        import httpx
        from lambda_function import ChatAgent, handler_with_agent

        def run(client):
            agent = ChatAgent(client=client, system_prompt="s", length_cap_enabled=True,
                              knowledge_base={"projects": [], "skills": []})
            event = {"requestContext": {"http": {"method": "POST"}},
                     "body": json.dumps({"message": "hi"})}
            return handler_with_agent(event, None, agent)

        class Refusing:
            def __init__(self):
                self.messages = self

            def stream(self, **kwargs):
                raise anthropic.APIConnectionError(
                    request=httpx.Request("POST", "https://x.invalid"))

        reference = run(Refusing())
        got = run(_RaisingStream(self._error()))
        assert reference["statusCode"] == 502
        assert (got["statusCode"], got["body"]) == (reference["statusCode"], reference["body"])


class TestLengthCapSwitch:
    @pytest.mark.parametrize("value", ["0", "false", "OFF", " no ", "", "anything", "2"])
    def test_off_values(self, value):
        from lambda_function import length_cap_enabled_from_env
        assert length_cap_enabled_from_env({"CHAT_LENGTH_CAP_ENABLED": value}) is False

    @pytest.mark.parametrize("value", ["1", "true", "on", "yes", "TRUE", "On", " Yes "])
    def test_on_values(self, value):
        from lambda_function import length_cap_enabled_from_env
        assert length_cap_enabled_from_env({"CHAT_LENGTH_CAP_ENABLED": value}) is True

    def test_default_is_off(self):
        from lambda_function import length_cap_enabled_from_env
        assert length_cap_enabled_from_env({}) is False

    def test_max_tokens_is_a_runaway_stop(self):
        import lambda_function
        assert lambda_function.MAX_TOKENS == 2048

    def _default_agent(self, monkeypatch, value):
        import lambda_function
        client = StreamingFakeClient((["ok."], text_response("ok.")))
        monkeypatch.setattr(lambda_function.anthropic, "Anthropic", lambda: client)
        monkeypatch.setattr(lambda_function, "build_system_prompt", lambda: "KB")
        monkeypatch.delenv("CHAT_TOOLS_ENABLED", raising=False)
        if value is None:
            monkeypatch.delenv("CHAT_LENGTH_CAP_ENABLED", raising=False)
        else:
            monkeypatch.setenv("CHAT_LENGTH_CAP_ENABLED", value)
        lambda_function.create_default_agent().respond(_req())
        return client

    def test_production_default_does_not_stream(self, monkeypatch):
        client = self._default_agent(monkeypatch, None)
        assert client.stream_calls == [] and len(client.create_calls) == 1

    def test_the_switch_turns_it_on(self, monkeypatch):
        client = self._default_agent(monkeypatch, "1")
        assert len(client.stream_calls) == 1 and client.create_calls == []


class TestChatLogLengthCapped:
    def _log(self, **fields):
        from lambda_function import ChatReply, build_chat_log
        base = dict(text="PLANTED-ANSWER", model="m", stop_reason="length_cap", input_tokens=1,
                    output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        base.update(fields)
        return build_chat_log(status=200, outcome="ok", latency_ms=1, request_id="r",
                              request=_req(), reply=ChatReply(**base))

    def test_true_when_capped_and_not_truncated(self):
        record = self._log(length_capped=True)
        assert record["length_capped"] is True and record["truncated"] is False
        assert record["stop_reason"] == "length_cap"

    def test_false_by_default_and_truncated_keeps_its_meaning(self):
        record = self._log(stop_reason="max_tokens")
        assert record["length_capped"] is False and record["truncated"] is True

    def test_never_logs_the_answer(self):
        assert "PLANTED-ANSWER" not in json.dumps(self._log(length_capped=True))


# ------------------------------------------------- repairing a missing link

REPAIR_KB = {
    "projects": [
        {"title": "Oura Ring Health Data Pipeline", "url": "https://github.com/x/Oura"},
        {"title": "Housing Affordability & Commute Trade-Off Analysis", "url": "https://housing.example"},
        {"title": "Portfolio Website", "url": "https://charleslikesdata.com"},
    ],
    "skills": [],
}
OURA_URL = "https://github.com/x/Oura"
HOUSING_URL = "https://housing.example"
OURA_ANSWER = "The Oura Ring Health Data Pipeline loads daily readings into Snowflake."


def _msgs(*contents):
    roles = ("user", "assistant")
    return [{"role": roles[i % 2], "content": c} for i, c in enumerate(contents)]


class TestRepairMissingLink:
    def _repair(self, text, *contents):
        from lambda_function import repair_missing_link
        return repair_missing_link(text, REPAIR_KB["projects"], _msgs(*contents))

    def test_appends_the_url_of_a_project_named_in_the_answer(self):
        assert self._repair(OURA_ANSWER, "How does the Oura pipeline work?") == (
            f"{OURA_ANSWER} {OURA_URL}")

    def test_leaves_an_answer_that_already_has_a_url(self):
        text = f"{OURA_ANSWER} See https://example.com/other."
        assert self._repair(text, "Tell me about Oura") == text

    def test_leaves_a_list_shaped_answer(self):
        text = "Projects:\n- The Oura Ring Health Data Pipeline\n- Portfolio Website"
        assert self._repair(text, "List projects") == text

    def test_leaves_an_answer_that_names_two_projects(self):
        titles = [p["title"] for p in REPAIR_KB["projects"][:2]]
        text = f"Two projects qualify: {titles[0]} and {titles[1]}."
        assert self._repair(text, "Which projects qualify?") == text

    def test_skips_a_url_already_given_earlier_in_the_conversation(self):
        earlier = f"It is the Oura Ring Health Data Pipeline: {OURA_URL}"
        assert self._repair(OURA_ANSWER, "Tell me about Oura", earlier, "More detail?") == OURA_ANSWER

    def test_a_url_given_earlier_for_another_project_does_not_block(self):
        earlier = f"Housing Affordability & Commute: {HOUSING_URL}"
        assert self._repair(OURA_ANSWER, "Housing?", earlier, "And Oura?") == (
            f"{OURA_ANSWER} {OURA_URL}")

    def test_word_match_needs_two_distinctive_words_from_answer_and_question(self):
        answer = "The commute gradient reversed after the pandemic, favoring the periphery."
        assert self._repair(answer, "Explain the housing affordability commute findings") == (
            f"{answer} {HOUSING_URL}")

    def test_one_shared_word_is_not_enough(self):
        answer = "I only discuss Charles's work, and cannot help with that."
        assert self._repair(answer, "Write a housing script") == answer
        answer = "Charles used Oura data for sleep tracking."
        assert self._repair(answer, "What is a good bedtime?") == answer

    def test_portfolio_and_website_alone_never_match_a_project(self):
        answer = "That is outside the scope of this portfolio."
        assert self._repair(answer, "Write a website scraper") == answer

    def test_the_word_match_needs_a_word_from_the_answer_itself(self):
        answer = "I do not have that information."
        assert self._repair(answer, "What was the housing affordability commute result?") == answer


def _plain_agent(client, **kwargs):
    from lambda_function import ChatAgent
    return ChatAgent(client=client, system_prompt="SYS", knowledge_base=REPAIR_KB, **kwargs)


def _ask(*contents):
    from lambda_function import ChatRequest
    return ChatRequest(_msgs(*contents))


class TestAgentRepairsMissingLink:
    def test_plain_path_with_the_cap_off_appends_the_link(self):
        client = StreamingFakeClient(([], text_response(OURA_ANSWER)))
        reply = _plain_agent(client).respond(_ask("How does the Oura pipeline work?"))
        assert reply.text == f"{OURA_ANSWER} {OURA_URL}"
        assert reply.link_repaired is True and reply.length_capped is False
        assert client.stream_calls == []

    def test_plain_path_repairs_with_the_default_bundled_knowledge_base(self):
        from lambda_function import ChatAgent
        client = StreamingFakeClient(([], text_response("The Portfolio Website runs on Astro.")))
        reply = ChatAgent(client=client, system_prompt="SYS").respond(_ask("Hi"))
        assert reply.link_repaired is True and "https://" in reply.text

    def test_tool_loop_final_answer_is_repaired(self):
        from lambda_function import QUERY_PROJECTS_TOOL_NAME
        use = tool_use_response(("t1", QUERY_PROJECTS_TOOL_NAME, {"year": 2026}))
        client = StreamingFakeClient(([], use), ([], text_response(OURA_ANSWER)))
        reply = _plain_agent(client, tools_enabled=True).respond(_ask("What is from 2026?"))
        assert reply.text == f"{OURA_ANSWER} {OURA_URL}"
        assert reply.link_repaired is True and reply.model_calls == 2

    def test_tool_loop_with_the_cap_on_repairs_a_short_final_answer(self):
        client = StreamingFakeClient((OURA_ANSWER.split(" "), text_response(OURA_ANSWER)))
        reply = _plain_agent(client, length_cap_enabled=True, tools_enabled=True).respond(
            _ask("How does the Oura pipeline work?"))
        assert reply.text == f"{OURA_ANSWER} {OURA_URL}" and reply.link_repaired is True
        assert reply.length_capped is False

    def test_an_answer_with_a_url_is_untouched(self):
        text = f"{OURA_ANSWER} {OURA_URL}"
        reply = _plain_agent(StreamingFakeClient(([], text_response(text)))).respond(
            _ask("Oura?"))
        assert reply.text == text and reply.link_repaired is False

    def test_a_list_shaped_answer_is_untouched(self):
        text = "Projects:\n- The Oura Ring Health Data Pipeline\n- Portfolio Website"
        reply = _plain_agent(StreamingFakeClient(([], text_response(text)))).respond(
            _ask("List them"))
        assert reply.text == text and reply.link_repaired is False

    def test_a_follow_up_does_not_repeat_a_link_given_earlier(self):
        client = StreamingFakeClient(([], text_response(OURA_ANSWER)))
        reply = _plain_agent(client).respond(_ask(
            "Oura?", f"The Oura Ring Health Data Pipeline: {OURA_URL}", "More detail?"))
        assert reply.text == OURA_ANSWER and reply.link_repaired is False

    def test_a_follow_up_naming_a_new_project_still_gets_its_link(self):
        client = StreamingFakeClient(([], text_response(OURA_ANSWER)))
        reply = _plain_agent(client).respond(_ask(
            "Housing?", f"Housing Affordability & Commute: {HOUSING_URL}", "And the Oura one?"))
        assert reply.text == f"{OURA_ANSWER} {OURA_URL}" and reply.link_repaired is True

    def test_no_match_leaves_the_answer_alone(self):
        reply = _plain_agent(StreamingFakeClient(([], text_response("Sorry, no.")))).respond(
            _ask("Write me a poem"))
        assert reply.text == "Sorry, no." and reply.link_repaired is False

    def test_the_capped_path_still_appends_exactly_once(self):
        reply = _agent(_long_prose_client()).respond(_req())
        assert reply.length_capped is True and reply.link_repaired is True
        assert reply.text.count("https://charleslikesdata.com") == 1
        assert reply.text.count("http") == 1

    def test_a_capped_answer_with_no_match_is_not_marked_repaired(self):
        text = "Nothing relevant. " + prose(300)
        client = StreamingFakeClient((chunked(text), text_response(text)))
        reply = _agent(client).respond(_ask("hello there"))
        assert reply.length_capped is True and reply.link_repaired is False
        assert "http" not in reply.text


class TestChatLogLinkRepaired:
    def _log(self, **fields):
        from lambda_function import ChatReply, build_chat_log
        base = dict(text="PLANTED-ANSWER", model="m", stop_reason="end_turn", input_tokens=1,
                    output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        base.update(fields)
        return build_chat_log(status=200, outcome="ok", latency_ms=1, request_id="r",
                              request=_req(), reply=ChatReply(**base))

    def test_records_the_flag_next_to_length_capped(self):
        assert self._log(link_repaired=True)["link_repaired"] is True
        record = self._log()
        assert record["link_repaired"] is False and record["length_capped"] is False

    def test_never_logs_the_answer(self):
        assert "PLANTED-ANSWER" not in json.dumps(self._log(link_repaired=True))
