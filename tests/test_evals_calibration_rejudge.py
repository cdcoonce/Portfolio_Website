"""The re-judge instrument: rebuilds the judge's inputs and records fresh verdicts."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals.calibration import rejudge
from evals.graders import JudgeVerdict


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


MESSAGES = ({"role": "user", "content": "Where is it hosted?"},)


def _case(case_id="c1", rubric="CURRENT RUBRIC"):
    return SimpleNamespace(id=case_id, messages=MESSAGES, rubric=rubric)


def _write_results(results_dir: Path, name="run1.json"):
    results_dir.mkdir(exist_ok=True)
    run = {
        "results": [
            {"id": "c1", "trial": 1, "answer": "WRONG TRIAL"},
            {"id": "c1", "trial": 2, "answer": "THE ANSWER"},
        ]
    }
    (results_dir / name).write_text(json.dumps(run), encoding="utf-8")


KEY = {"item-aaaaaaaa": {"dataset": "setA", "case_id": "c1", "source_file": "run1.json", "trial": 2}}


def test_judge_receives_conversation_answer_and_current_rubric(tmp_path):
    _write_results(tmp_path)
    seen = []

    def fake_judge(*, messages, answer, rubric, knowledge_base=None):
        seen.append((messages, answer, rubric))
        return JudgeVerdict(verdict="pass", reason="because", input_tokens=1, output_tokens=1)

    out = rejudge.rejudge(KEY, {"setA": [_case()]}, tmp_path, fake_judge)
    assert seen == [(MESSAGES, "THE ANSWER", "CURRENT RUBRIC")]
    assert out == {"item-aaaaaaaa": {"verdict": "pass", "reasoning": "because"}}


def test_missing_trial_is_an_error(tmp_path):
    _write_results(tmp_path)
    key = {"item-aaaaaaaa": dict(KEY["item-aaaaaaaa"], trial=9)}
    with pytest.raises(rejudge.RejudgeError, match="item-aaaaaaaa"):
        rejudge.rejudge(key, {"setA": [_case()]}, tmp_path, lambda **_: None)


def test_unknown_case_is_an_error(tmp_path):
    _write_results(tmp_path)
    with pytest.raises(rejudge.RejudgeError, match="c1"):
        rejudge.rejudge(KEY, {"setA": [_case("other")]}, tmp_path, lambda **_: None)


def test_main_writes_json_with_a_fake_client(tmp_path):
    _write_results(tmp_path)
    key_path = tmp_path / "key.json"
    key_path.write_text(json.dumps(KEY), encoding="utf-8")
    out_path = tmp_path / "out.json"
    calls = []

    def fake_judge_answer(client, **kwargs):
        calls.append((client, kwargs))
        return JudgeVerdict(verdict="fail", reason="nope", input_tokens=1, output_tokens=1)

    code = rejudge.main(
        ["--out", str(out_path), "--key", str(key_path), "--results-dir", str(tmp_path)],
        env={"ANTHROPIC_API_KEY": "test-key"},
        client_factory=lambda api_key: f"client:{api_key}",
        datasets={"setA": [_case()]},
        judge_fn=fake_judge_answer,
    )
    assert code == 0
    assert json.loads(out_path.read_text()) == {
        "item-aaaaaaaa": {"verdict": "fail", "reasoning": "nope"}
    }
    assert calls[0][0] == "client:test-key"
    assert calls[0][1]["rubric"] == "CURRENT RUBRIC"


def test_main_exits_2_without_a_key(tmp_path, capsys):
    key_path = tmp_path / "key.json"
    key_path.write_text(json.dumps(KEY), encoding="utf-8")
    code = rejudge.main(
        ["--out", str(tmp_path / "o.json"), "--key", str(key_path)],
        env={},
        run_command=lambda cmd: SimpleNamespace(returncode=1, stdout="", stderr=""),
        platform="darwin",
        client_factory=lambda k: None,
        datasets={},
        judge_fn=lambda *a, **k: None,
    )
    assert code == 2
    assert "no Anthropic API key" in capsys.readouterr().err


def test_judge_receives_the_whole_knowledge_base(tmp_path):
    _write_results(tmp_path)
    (tmp_path / "WebContent" / "context").mkdir(parents=True)
    (tmp_path / "WebContent" / "context" / "kb.md").write_text("KB TEXT", encoding="utf-8")
    seen = []

    def fake_judge(*, messages, answer, rubric, knowledge_base=None):
        seen.append(knowledge_base)
        return JudgeVerdict(verdict="pass", reason="r", input_tokens=1, output_tokens=1)

    rejudge.rejudge(KEY, {"setA": [_case()]}, tmp_path, fake_judge, repo_root=tmp_path)
    assert seen == ["=== WebContent/context/kb.md ===\nKB TEXT"]
