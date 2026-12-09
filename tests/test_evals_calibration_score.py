"""The judge-calibration scorer: counts, per-side agreement, weighting, refusals."""

import json
from pathlib import Path

import pytest

from evals.calibration import score


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


def _meta(number, verdict, prob, older=False, capped=False, case="c"):
    return {
        "number": number,
        "dataset": "setA",
        "case_id": f"case-{case}",
        "category": "fact",
        "judge_verdict": verdict,
        "judge_reasoning": f"reasoning {case}",
        "stratum": "x",
        "inclusion_probability": prob,
        "older_prompt": older,
        "length_capped": capped,
    }


KEY = {
    "item-0000000a": _meta(1, "fail", 0.5, case="a"),
    "item-0000000b": _meta(2, "fail", 0.5, case="b", capped=True),
    "item-0000000c": _meta(3, "fail", 1.0, older=True, case="c"),
    "item-0000000d": _meta(4, "pass", 0.25, case="d"),
    "item-0000000e": _meta(5, "pass", 0.25, case="e"),
    "item-0000000f": _meta(6, "pass", 0.25, case="f"),
}

LABELS = {
    "a": ("FAIL", "bad", None),
    "b": ("pass", "fine actually", "rubric is vague"),
    "c": ("Fail", "bad", "none"),
    "d": ("PASS", "ok", "none"),
    "e": ("FAIL", "wrong fact", None),
    "f": ("PASS", "ok", "borderline length"),
}


def _sheet(labels=LABELS, header="# Labels by Claude reviewer"):
    parts = [header, "\nintro text\n"]
    for n, (k, (verdict, note, concern)) in enumerate(labels.items(), start=1):
        parts.append(f"\n---\n\n## {n}. item-0000000{k}\n\n**Agent answer**\n\n```text\nhuman_verdict: PASS\n```\n")
        parts.append(f"human_verdict: {verdict}\nnote: {note}")
        if concern is not None:
            parts.append(f"concern: {concern}")
    return "\n".join(parts) + "\n"


def test_two_by_two_counts():
    r = score.score(_sheet(), KEY)
    assert r["table"] == {"pass": {"pass": 2, "fail": 1}, "fail": {"pass": 1, "fail": 2}}


def test_per_side_agreement_and_prompt_split():
    r = score.score(_sheet(), KEY)
    assert r["agreement_judge_fail"] == {"k": 2, "n": 3}
    assert r["agreement_judge_fail_latest"] == {"k": 1, "n": 2}
    assert r["agreement_judge_fail_older"] == {"k": 1, "n": 1}
    assert r["agreement_judge_pass"] == {"k": 2, "n": 3}


def test_wilson_known_case():
    lo, hi = score.wilson(5, 10)
    assert lo == pytest.approx(0.2366, abs=1e-3)
    assert hi == pytest.approx(0.7634, abs=1e-3)
    assert score.wilson(0, 0) == (0.0, 1.0)


def test_weighted_estimate_hand_computed():
    # latest items a,b,d,e,f weights 2,2,4,4,4 (total 16); agreeing a,d,f = 2+4+4 = 10
    r = score.score(_sheet(), KEY)
    assert r["weighted_agreement_latest"]["estimate"] == pytest.approx(10 / 16)
    assert r["weighted_agreement_latest"]["n_items"] == 5
    assert r["n_older_excluded"] == 1


def test_disagreements_carry_full_detail():
    r = score.score(_sheet(), KEY)
    by_id = {d["id"]: d for d in r["disagreements"]}
    assert set(by_id) == {"item-0000000b", "item-0000000e"}
    b = by_id["item-0000000b"]
    assert (b["judge"], b["reviewer"]) == ("fail", "pass")
    assert b["judge_reasoning"] == "reasoning b"
    assert b["note"] == "fine actually"
    assert b["concern"] == "rubric is vague"
    assert b["length_capped"] is True and b["older_prompt"] is False
    assert (b["dataset"], b["case_id"], b["category"]) == ("setA", "case-b", "fact")
    assert [a["id"] for a in r["agreements_with_concern"]] == ["item-0000000f"]


def test_answer_text_lookalike_does_not_leak_into_verdict():
    labels = dict(LABELS)
    labels["a"] = ("FAIL", "bad", None)
    assert score.score(_sheet(labels), KEY)["table"]["fail"]["fail"] == 2


@pytest.mark.parametrize(
    "mutate,expected",
    [
        (lambda s: s.replace("human_verdict: PASS\nnote: ok\nconcern: none", "human_verdict:\nnote: ok\nconcern: none", 1), "unlabeled"),
        (lambda s: s.replace("human_verdict: FAIL\nnote: wrong fact", "human_verdict: MAYBE\nnote: wrong fact"), "invalid verdict"),
        (lambda s: s + "\n## 9. item-deadbeef\n\nhuman_verdict: PASS\nnote:\n", "not in key"),
        (lambda s: s + "\n## 8. item-0000000a\n\nhuman_verdict: PASS\nnote:\n", "duplicated"),
    ],
)
def test_bad_sheets_raise_with_ids(mutate, expected):
    with pytest.raises(score.LabelError) as err:
        score.score(mutate(_sheet()), KEY)
    assert expected in err.value.problems


def test_missing_item_is_unlabeled():
    labels = {k: v for k, v in LABELS.items() if k != "f"}
    with pytest.raises(score.LabelError) as err:
        score.score(_sheet(labels), KEY)
    assert err.value.problems["unlabeled"] == ["item-0000000f"]


def _write(tmp_path: Path, sheet: str) -> tuple[Path, Path]:
    labels, key = tmp_path / "labels.md", tmp_path / "key.json"
    labels.write_text(sheet, encoding="utf-8")
    key.write_text(json.dumps(KEY), encoding="utf-8")
    return labels, key


def test_cli_exit_2_lists_ids(tmp_path, capsys):
    labels, key = _write(tmp_path, _sheet({k: v for k, v in LABELS.items() if k != "f"}))
    assert score.main(["--labels", str(labels), "--key", str(key)]) == 2
    assert "item-0000000f" in capsys.readouterr().err


def test_cli_report_and_json(tmp_path, capsys):
    labels, key = _write(tmp_path, _sheet())
    out_json = tmp_path / "out.json"
    code = score.main(["--labels", str(labels), "--key", str(key), "--json", str(out_json)])
    out = capsys.readouterr().out
    assert code == 0
    assert "Labels: # Labels by Claude reviewer" in out
    assert "2 of 3" in out and "Wilson 95%" in out and "small n" in out
    assert "NOISY" in out and "rests on 5 items" in out
    assert "older-prompt items are excluded" in out
    assert "item-0000000b" in out and "rubric is vague" in out
    assert json.loads(out_json.read_text())["n_items"] == 6
