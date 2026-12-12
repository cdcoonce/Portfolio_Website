"""The recorded-run re-judge tool: judge-only, skips deterministic failures, reports flips."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals import rejudge_results as rr
from evals.graders import JudgeVerdict


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


MESSAGES = ({"role": "user", "content": "q"},)


def case(case_id, source=None):
    return SimpleNamespace(id=case_id, messages=MESSAGES, rubric=f"RUBRIC {case_id}", source=source)


def trial(case_id, n, verdict, *, det=(), answer="ans", status=None):
    return {
        "id": case_id,
        "trial": n,
        "answer": answer,
        "status": status or ("pass" if verdict == "pass" else "fail"),
        "deterministic_failures": list(det),
        "judge_verdict": verdict,
        "judge_reason": "old reason",
    }


RUN = {
    "results": [
        trial("a", 1, "fail"),
        trial("a", 2, "pass"),
        trial("b", 1, "fail", det=["missing required text: 'x'"]),
        trial("c", 1, None, answer="", status="skipped"),
        trial("d", 1, "pass", status="error"),
    ]
}


def fake_judge(verdicts):
    calls = []

    def judge(*, messages, answer, rubric, knowledge_base=None):
        calls.append({"rubric": rubric, "answer": answer, "knowledge_base": knowledge_base})
        return JudgeVerdict(verdicts.get(rubric, "pass"), f"new for {rubric}", 1, 1)

    judge.calls = calls
    return judge


CASES = {c.id: c for c in (case("a"), case("b"), case("c"), case("d"))}


class TestSelect:
    def test_skips_deterministic_failures_and_unjudged_trials(self):
        picked = rr.select_trials(RUN, "all", ())
        assert [(t["id"], t["trial"]) for t in picked] == [("a", 1), ("a", 2), ("d", 1)]

    def test_only_status_filters_on_the_old_judge_verdict(self):
        assert [t["trial"] for t in rr.select_trials(RUN, "fail", ())] == [1]
        assert [t["trial"] for t in rr.select_trials(RUN, "pass", ("a",))] == [2]

    def test_case_id_filter(self):
        assert {t["id"] for t in rr.select_trials(RUN, "all", ("d",))} == {"d"}


class TestRejudgeRun:
    def test_records_old_new_and_flips_in_both_directions(self):
        judge = fake_judge({"RUBRIC a": "pass"})
        out = rr.rejudge_run(RUN, CASES, judge, only_status="all", case_ids=())
        rows = {(r["case_id"], r["trial"]): r for r in out["trials"]}
        assert rows[("a", 1)]["old_verdict"] == "fail" and rows[("a", 1)]["new_verdict"] == "pass"
        assert rows[("a", 1)]["new_reason"] == "new for RUBRIC a"
        assert [(f["case_id"], f["trial"], f["direction"]) for f in out["flips"]] == [
            ("a", 1, "fail->pass")
        ]
        assert out["summary"] == {
            "judged": 3,
            "flips": 1,
            "fail_to_pass": 1,
            "pass_to_fail": 0,
            "skipped_deterministic": 1,
            "uncached_input_tokens": 3,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        }

    def test_pass_to_fail_is_counted(self):
        judge = fake_judge({"RUBRIC a": "fail"})
        out = rr.rejudge_run(RUN, CASES, judge, only_status="pass", case_ids=())
        assert out["summary"]["pass_to_fail"] == 1

    def test_judge_gets_the_stored_answer_and_the_whole_knowledge_base(self, tmp_path):
        (tmp_path / "WebContent" / "context").mkdir(parents=True)
        (tmp_path / "WebContent" / "context" / "kb.md").write_text("KB", encoding="utf-8")
        cases = {"a": case("a", "kb.md")}
        judge = fake_judge({})
        run = {"results": [trial("a", 1, "fail", answer="STORED")]}
        rr.rejudge_run(run, cases, judge, only_status="all", case_ids=(), repo_root=tmp_path)
        assert judge.calls == [{"rubric": "RUBRIC a", "answer": "STORED", "knowledge_base": "=== WebContent/context/kb.md ===\nKB"}]

    def test_unknown_case_is_an_error(self):
        with pytest.raises(rr.RejudgeResultsError, match="zzz"):
            rr.rejudge_run(
                {"results": [trial("zzz", 1, "fail")]}, CASES, fake_judge({}),
                only_status="all", case_ids=(),
            )


def test_main_writes_the_report_without_calling_agents(tmp_path):
    results = tmp_path / "run.json"
    results.write_text(json.dumps(RUN), encoding="utf-8")
    out = tmp_path / "out.json"
    judge = fake_judge({"RUBRIC a": "pass"})
    code = rr.main(
        ["--results", str(results), "--only-status", "fail", "--out", str(out)],
        env={"ANTHROPIC_API_KEY": "k"},
        client_factory=lambda key: "client",
        cases=CASES,
        judge_fn=lambda client, **kw: judge(**{k: v for k, v in kw.items() if k != "model"}),
    )
    assert code == 0
    report = json.loads(out.read_text())
    assert report["summary"]["judged"] == 1 and report["summary"]["fail_to_pass"] == 1


def test_main_exits_2_without_a_key(tmp_path):
    results = tmp_path / "run.json"
    results.write_text(json.dumps(RUN), encoding="utf-8")
    code = rr.main(
        ["--results", str(results), "--out", str(tmp_path / "o.json")],
        env={},
        run_command=lambda cmd: SimpleNamespace(returncode=1, stdout="", stderr=""),
        platform="darwin",
        client_factory=lambda k: None,
        cases=CASES,
    )
    assert code == 2
