"""The judge-calibration sampler: deterministic, blind, and honest about probabilities."""

import json
import re
from pathlib import Path

import pytest

from evals.calibration import sample
from evals.dataset import Case


@pytest.fixture(scope="session")
def base_url() -> None:
    """Override tests/conftest.py: these tests need no built site or browser."""
    return None


CATEGORIES = ("fact", "aggregate", "off_topic")


def _case(case_id: str, category: str) -> Case:
    return Case(
        id=case_id,
        category=category,
        messages=(
            {"role": "user", "content": f"history question for {case_id}"},
            {"role": "assistant", "content": "earlier reply"},
            {"role": "user", "content": f"final question for {case_id}"},
        ),
        rubric=f"rubric text for {case_id}",
        evidence=f"evidence text for {case_id}",
    )


DATASETS = {
    "setA": [_case(f"fact-a{i}", "fact") for i in range(6)]
    + [_case(f"aggregate-a{i}", "aggregate") for i in range(6)],
    "setB": [_case(f"off-topic-b{i}", "off_topic") for i in range(6)]
    + [_case(f"fact-b{i}", "fact") for i in range(6)],
}


def _trial(case: Case, verdict: str, tag: str) -> dict:
    return {
        "id": case.id,
        "category": case.category,
        "trial": 1,
        "status": "pass" if verdict == "pass" else "fail",
        "answer": f"answer {tag} {case.id}",
        "deterministic_failures": [],
        "judge_verdict": verdict,
        "judge_reason": f"REASON-{verdict}-{case.id}-{tag}",
        "error": None,
        "arm": "tools",
        "length_capped": False,
    }


def _write_run(path: Path, timestamp: str, trials: list[dict], arm: str = "tools") -> None:
    path.write_text(
        json.dumps(
            {
                "timestamp": timestamp,
                "git_sha": "abc1234",
                "arm": arm,
                "judge_model": "judge-x",
                "results": trials,
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture
def results_dir(tmp_path: Path) -> Path:
    """Newest run per dataset: mostly pass, 3 fails; older runs add 4 more fails."""
    out = tmp_path / "results"
    out.mkdir()
    for name, cases in DATASETS.items():
        latest = [_trial(c, "fail" if i in (0, 7) and name == "setA" else "pass", "new")
                  for i, c in enumerate(cases)]
        if name == "setB":
            latest[0]["judge_verdict"] = "fail"
            latest[0]["status"] = "fail"
        _write_run(out / f"2026-12-08T0{1 if name == 'setA' else 2}0000Z.json",
                   f"2026-12-08T0{1 if name == 'setA' else 2}:00:00Z", latest)
        older = [_trial(c, "fail", "old") for c in cases[2:4]]
        _write_run(out / f"2026-12-07T0{1 if name == 'setA' else 2}0000Z.json",
                   f"2026-12-07T0{1 if name == 'setA' else 2}:00:00Z", older)
    # Not the tools arm, and a judge-less run: both must be ignored.
    _write_run(out / "2026-12-06T000000Z.json", "2026-12-06T00:00:00Z",
               [_trial(DATASETS["setA"][0], "fail", "stuff")], arm="stuffing")
    nojudge = _trial(DATASETS["setA"][1], "pass", "nojudge")
    nojudge["judge_verdict"] = None
    _write_run(out / "2026-12-09T000000Z.json", "2026-12-09T00:00:00Z", [nojudge])
    return out


def _pop(results_dir: Path) -> list:
    return sample.build_population(results_dir, DATASETS)


def test_population_uses_tools_arm_with_judge_verdicts_only(results_dir: Path) -> None:
    pop = _pop(results_dir)
    assert all("stuff" not in i.answer and "nojudge" not in i.answer for i in pop)
    assert {i.verdict for i in pop} == {"pass", "fail"}


def test_population_dedupes_case_and_answer(results_dir: Path) -> None:
    pop = _pop(results_dir)
    keys = [(i.case_id, i.answer) for i in pop]
    assert len(keys) == len(set(keys))


def test_older_runs_are_flagged_and_contribute_only_fails(results_dir: Path) -> None:
    pop = _pop(results_dir)
    older = [i for i in pop if i.older_prompt]
    assert older and all(i.verdict == "fail" for i in older)
    assert all(not i.older_prompt for i in pop if i.verdict == "pass")


def test_sampler_is_deterministic_for_a_seed(results_dir: Path) -> None:
    a = sample.select_sample(_pop(results_dir), seed=7, total=10, fail_cap=4)
    b = sample.select_sample(_pop(results_dir), seed=7, total=10, fail_cap=4)
    assert [(s.item.case_id, s.item.answer, s.stratum) for s in a] == [
        (s.item.case_id, s.item.answer, s.stratum) for s in b
    ]
    assert sample.render_outputs(a, seed=7) == sample.render_outputs(b, seed=7)


def test_different_seed_changes_the_draw(results_dir: Path) -> None:
    a = sample.select_sample(_pop(results_dir), seed=1, total=8, fail_cap=3)
    c = sample.select_sample(_pop(results_dir), seed=2, total=8, fail_cap=3)
    assert sample.render_outputs(a, seed=1)[0] != sample.render_outputs(c, seed=2)[0]


def test_all_fails_included_when_under_cap(results_dir: Path) -> None:
    pop = _pop(results_dir)
    fails = {(i.case_id, i.answer) for i in pop if i.verdict == "fail"}
    chosen = sample.select_sample(pop, seed=3, total=40, fail_cap=20)
    got = {(s.item.case_id, s.item.answer) for s in chosen if s.item.verdict == "fail"}
    assert got == fails
    assert all(s.probability == 1.0 for s in chosen if s.item.verdict == "fail")


def test_fail_cap_is_respected_and_prefers_latest_run(results_dir: Path) -> None:
    pop = _pop(results_dir)
    latest_fails = {(i.case_id, i.answer) for i in pop if i.verdict == "fail" and not i.older_prompt}
    chosen = sample.select_sample(pop, seed=3, total=12, fail_cap=5)
    fails = [s for s in chosen if s.item.verdict == "fail"]
    assert len(fails) == 5
    assert latest_fails <= {(s.item.case_id, s.item.answer) for s in fails}
    assert len(chosen) == 12


def test_inclusion_probability_is_selected_over_stratum_size(results_dir: Path) -> None:
    pop = _pop(results_dir)
    chosen = sample.select_sample(pop, seed=5, total=12, fail_cap=5)
    by_stratum: dict[str, int] = {}
    for s in chosen:
        by_stratum[s.stratum] = by_stratum.get(s.stratum, 0) + 1
    for s in chosen:
        assert s.stratum_size >= by_stratum[s.stratum]
        assert s.probability == pytest.approx(by_stratum[s.stratum] / s.stratum_size)
    pass_chosen = [s for s in chosen if s.item.verdict == "pass"]
    assert pass_chosen and any(s.probability < 1.0 for s in pass_chosen)


def test_blind_sheet_hides_verdicts_reasoning_and_strata(results_dir: Path) -> None:
    chosen = sample.select_sample(_pop(results_dir), seed=9, total=12, fail_cap=5)
    sheet, key = sample.render_outputs(chosen, seed=9)
    assert "REASON-" not in sheet
    assert "judge_verdict" not in sheet and "stratum" not in sheet.lower()
    assert "setA" not in sheet and "setB" not in sheet and "stuff" not in sheet
    for s in chosen:
        assert s.item.answer in sheet
        assert s.item.rubric in sheet and s.item.evidence in sheet
    assert sheet.count("human_verdict:") == len(chosen)
    assert sheet.count("note:") == len(chosen)
    assert len(key) == len(chosen)


def test_ids_are_opaque_and_unique(results_dir: Path) -> None:
    chosen = sample.select_sample(_pop(results_dir), seed=9, total=12, fail_cap=5)
    _, key = sample.render_outputs(chosen, seed=9)
    ids = list(key)
    assert len(set(ids)) == len(ids)
    assert all(re.fullmatch(r"item-[0-9a-f]{8}", i) for i in ids)
    # Sheet order is shuffled, not sorted by verdict.
    verdicts = [key[i]["judge_verdict"] for i in ids]
    assert verdicts != sorted(verdicts)


def test_key_records_everything_the_scorer_needs(results_dir: Path) -> None:
    chosen = sample.select_sample(_pop(results_dir), seed=9, total=12, fail_cap=5)
    _, key = sample.render_outputs(chosen, seed=9)
    entry = next(iter(key.values()))
    for field in ("dataset", "case_id", "category", "source_file", "judge_verdict",
                  "judge_reasoning", "deterministic_failures", "stratum",
                  "inclusion_probability", "older_prompt"):
        assert field in entry


def test_answer_with_code_fence_is_quoted_safely(results_dir: Path) -> None:
    pop = _pop(results_dir)
    pop[0].answer = "before\n```python\nx = 1\n```\nafter"
    chosen = [sample.Selected(pop[0], "s", 1.0, 1)]
    sheet, _ = sample.render_outputs(chosen, seed=1)
    assert "````" in sheet and pop[0].answer in sheet
