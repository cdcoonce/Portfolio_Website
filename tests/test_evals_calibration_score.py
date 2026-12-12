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


# --- adjudication and re-judged verdicts -------------------------------------

# Raw disagreements in KEY/LABELS: b (judge fail, reviewer pass), e (judge pass, reviewer fail).
ADJ = {
    "rulings": [
        {
            "item_id": "item-0000000b",
            "case": "setA/case-b",
            "final_verdict": "pass",
            "cause": "rubric_defect",
            "reason": "rubric asks for more than the question",
            "adjudicated_by": "owner",
            "date": "2026-12-08",
        },
        {
            "item_id": "item-0000000e",
            "case": "setA/case-e",
            "final_verdict": "fail",
            "cause": "judge_right_not",
            "reason": "reviewer right",
            "adjudicated_by": "owner",
            "date": "2026-12-08",
        },
    ]
}


def test_final_verdicts_override_reviewer_where_ruled():
    # b ruled pass (reviewer already pass); e ruled fail (reviewer already fail): table unchanged here.
    r = score.score(_sheet(), KEY, adjudication=ADJ)
    assert r["final"]["table"] == {"pass": {"pass": 2, "fail": 1}, "fail": {"pass": 1, "fail": 2}}


def test_ruling_changes_final_verdict_and_agreement_counts():
    adj = {"rulings": [dict(ADJ["rulings"][1], final_verdict="pass", cause="judge_error")]}
    r = score.score(_sheet(), KEY, adjudication=adj)
    # e: judge pass, reviewer FAIL overridden to PASS -> judge now agrees.
    assert r["final"]["agreement_judge_pass"] == {"k": 3, "n": 3}
    assert r["final"]["agreement_judge_fail"] == {"k": 2, "n": 3}
    assert r["final"]["table"]["pass"] == {"pass": 3, "fail": 0}


def test_disagreements_counted_by_cause():
    r = score.score(_sheet(), KEY, adjudication=ADJ)
    assert r["final"]["disagreements_by_cause"] == {"rubric_defect": 1, "judge_right_not": 1}


def test_unruled_disagreement_is_counted_unadjudicated():
    adj = {"rulings": [ADJ["rulings"][0]]}
    r = score.score(_sheet(), KEY, adjudication=adj)
    assert r["final"]["disagreements_by_cause"] == {"rubric_defect": 1, "unadjudicated": 1}


def test_no_final_block_without_adjudication():
    assert "final" not in score.score(_sheet(), KEY)


def test_judge_verdicts_replace_the_keys_verdicts():
    verdicts = {
        i: {"verdict": "pass" if i.endswith(("a", "b", "c")) else "fail", "reasoning": f"new {i[-1]}"}
        for i in KEY
    }
    r = score.score(_sheet(), KEY, judge_verdicts=verdicts)
    by_id = {d["id"]: d for d in r["disagreements"]}
    # a,b,c now judge PASS (reviewer FAIL, pass, FAIL); d,e,f now judge FAIL (reviewer PASS, FAIL, PASS)
    assert set(by_id) == {"item-0000000a", "item-0000000c", "item-0000000d", "item-0000000f"}
    assert by_id["item-0000000a"]["judge_reasoning"] == "new a"


def test_missing_judge_verdict_is_an_error():
    verdicts = {i: {"verdict": "pass", "reasoning": ""} for i in KEY if not i.endswith("f")}
    with pytest.raises(score.LabelError) as err:
        score.score(_sheet(), KEY, judge_verdicts=verdicts)
    assert err.value.problems["no judge verdict"] == ["item-0000000f"]


def test_cli_prints_final_counts_and_causes(tmp_path, capsys):
    labels, key = _write(tmp_path, _sheet())
    adj = tmp_path / "adj.json"
    adj.write_text(json.dumps(ADJ), encoding="utf-8")
    verdicts = tmp_path / "v.json"
    verdicts.write_text(
        json.dumps({i: {"verdict": m["judge_verdict"], "reasoning": "r"} for i, m in KEY.items()}),
        encoding="utf-8",
    )
    code = score.main(
        ["--labels", str(labels), "--key", str(key), "--adjudication", str(adj), "--judge-verdicts", str(verdicts)]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "Against final verdicts" in out
    assert "judge FAIL agrees with final: 2 of 3" in out
    assert "judge PASS agrees with final: 2 of 3" in out
    assert "rubric_defect: 1" in out


def test_committed_adjudication_matches_the_committed_key():
    here = Path(score.__file__).resolve().parent
    adj = json.loads((here / "adjudication.json").read_text(encoding="utf-8"))
    key = json.loads((here / "sample_key.json").read_text(encoding="utf-8"))
    assert len(adj["rulings"]) == 7
    for ruling in adj["rulings"]:
        meta = key[ruling["item_id"]]
        assert ruling["case"] == f"{meta['dataset']}/{meta['case_id']}"
        assert ruling["cause"] in {"judge_error", "rubric_defect", "judge_right"}
        assert ruling["final_verdict"] in {"pass", "fail"}
        assert ruling["adjudicated_by"] == "owner"
        assert ruling["date"] in {"2026-12-08", "2026-12-11"}
