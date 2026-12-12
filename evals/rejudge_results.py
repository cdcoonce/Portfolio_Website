"""Re-judge the recorded answers of a results file with the current judge.

No agent calls: for every judged trial in ``--results`` this rebuilds the judge's
inputs (conversation, stored answer, current rubric, and the whole knowledge base)
and asks the judge again. Trials with deterministic failures, no answer, or no
judge verdict are skipped. The report holds each trial's old verdict, new verdict
and new reason, plus a summary of flips.

Usage: ``uv run python -m evals.rejudge_results --results evals/results/<file>.json
[--only-status fail|pass|all] [--case-id ID ...] --out <path.json>``.
Costs one judge call per selected trial. Exit code 2 means no API key or a bad input.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

from evals.calibration.rejudge import _NO_KEY_MESSAGE, _default_client_factory
from evals.calibration.sample import DATASET_FILES
from evals.credentials import resolve_api_key
from evals.dataset import REPO_ROOT, DatasetError, load_judge_knowledge_base, load_dataset
from evals.graders import DEFAULT_JUDGE_MODEL, judge_answer

EXTRA_DATASETS = ("link_retention",)


class RejudgeResultsError(Exception):
    """A recorded trial's case could not be found."""


def select_trials(
    run: Mapping[str, Any], only_status: str, case_ids: tuple[str, ...] | list[str]
) -> list[dict[str, Any]]:
    """The recorded trials to re-judge: judged, answered, free of deterministic failures."""
    picked = []
    for trial in run.get("results", []):
        old = trial.get("judge_verdict")
        if old is None or not trial.get("answer") or trial.get("deterministic_failures"):
            continue
        if only_status != "all" and old != only_status:
            continue
        if case_ids and trial["id"] not in case_ids:
            continue
        picked.append(trial)
    return picked


def rejudge_run(
    run: Mapping[str, Any],
    cases: Mapping[str, Any],
    judge: Callable[..., Any],
    *,
    only_status: str = "all",
    case_ids: tuple[str, ...] | list[str] = (),
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Re-judge selected trials; ``judge(messages=, answer=, rubric=, knowledge_base=)`` -> verdict."""
    skipped_det = sum(
        1
        for t in run.get("results", [])
        if t.get("deterministic_failures")
        and t.get("judge_verdict") is not None
        and (not case_ids or t["id"] in case_ids)
    )
    knowledge_base = load_judge_knowledge_base(repo_root)
    rows, flips = [], []
    for trial in select_trials(run, only_status, case_ids):
        case = cases.get(trial["id"])
        if case is None or not case.rubric:
            raise RejudgeResultsError(f"{trial['id']}: no case with a rubric in the datasets")
        verdict = judge(
            messages=case.messages,
            answer=trial["answer"],
            rubric=case.rubric,
            knowledge_base=knowledge_base,
        )
        row = {
            "case_id": trial["id"],
            "trial": trial.get("trial", 1),
            "old_verdict": trial["judge_verdict"],
            "old_reason": trial.get("judge_reason"),
            "new_verdict": verdict.verdict,
            "new_reason": verdict.reason,
            "input_tokens": verdict.input_tokens,
            "cache_read_input_tokens": getattr(verdict, "cache_read_input_tokens", 0),
            "cache_creation_input_tokens": getattr(verdict, "cache_creation_input_tokens", 0),
        }
        rows.append(row)
        if row["old_verdict"] != row["new_verdict"]:
            flips.append(
                {**row, "direction": f"{row['old_verdict']}->{row['new_verdict']}"}
            )
    direction = lambda d: sum(1 for f in flips if f["direction"] == d)  # noqa: E731
    return {
        "summary": {
            "judged": len(rows),
            "flips": len(flips),
            "fail_to_pass": direction("fail->pass"),
            "pass_to_fail": direction("pass->fail"),
            "skipped_deterministic": skipped_det,
            "uncached_input_tokens": sum(r["input_tokens"] for r in rows),
            "cache_read_input_tokens": sum(r["cache_read_input_tokens"] for r in rows),
            "cache_creation_input_tokens": sum(r["cache_creation_input_tokens"] for r in rows),
        },
        "flips": flips,
        "trials": rows,
    }


def load_all_cases(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Every case of every judged dataset, by id."""
    return {
        c.id: c
        for name in (*DATASET_FILES, *EXTRA_DATASETS)
        for c in load_dataset(repo_root / "evals" / f"{name}.yaml", repo_root=repo_root)
    }


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    run_command: Callable[..., Any] | None = None,
    platform: str = sys.platform,
    client_factory: Callable[[str], Any] = _default_client_factory,
    cases: Mapping[str, Any] | None = None,
    judge_fn: Callable[..., Any] = judge_answer,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--only-status", choices=("fail", "pass", "all"), default="all")
    parser.add_argument("--case-id", action="append", default=[], dest="case_ids")
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL)
    args = parser.parse_args(argv)

    env = os.environ if env is None else env
    api_key = resolve_api_key(env, run_command=run_command, platform=platform)
    if api_key is None:
        print(_NO_KEY_MESSAGE, file=sys.stderr)
        return 2
    client = client_factory(api_key)

    def judge(**kwargs: Any) -> Any:
        return judge_fn(client, model=args.judge_model, **kwargs)

    try:
        run = json.loads(args.results.read_text(encoding="utf-8"))
        report = rejudge_run(
            run,
            load_all_cases() if cases is None else cases,
            judge,
            only_status=args.only_status,
            case_ids=tuple(args.case_ids),
        )
    except (OSError, ValueError, RejudgeResultsError, DatasetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    report["results_file"] = args.results.name
    report["judge_model"] = args.judge_model
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {report['summary']} to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
