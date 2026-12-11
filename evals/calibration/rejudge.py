"""Re-judge the calibration sample with the current judge and the current rubrics.

For every item in ``sample_key.json`` this rebuilds what the judge is given in a
normal run (the case's conversation, the stored answer, and the rubric as it is
now in the dataset YAML), calls the harness's own ``judge_answer`` once, and
writes ``{item id: {"verdict", "reasoning"}}``. Score the result with
``score.py --judge-verdicts``.

Usage: ``uv run python -m evals.calibration.rejudge --out <path.json>``.
Costs one model call per item. Exit code 2 means no API key was found.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

from evals.calibration.sample import RESULTS_DIR, load_datasets
from evals.credentials import KEYCHAIN_SERVICE, resolve_api_key
from evals.dataset import REPO_ROOT, DatasetError, load_judge_knowledge_base
from evals.graders import DEFAULT_JUDGE_MODEL, judge_answer

DEFAULT_KEY = Path(__file__).resolve().parent / "sample_key.json"

_NO_KEY_MESSAGE = f"""error: no Anthropic API key found.
Set ANTHROPIC_API_KEY, or store one in the macOS Keychain once:
  security add-generic-password -U -a "$USER" -s {KEYCHAIN_SERVICE} -w"""


class RejudgeError(Exception):
    """An item's case, source file, or answer could not be reconstructed."""


def _answer(item_id: str, meta: dict[str, Any], results_dir: Path) -> str:
    path = results_dir / meta["source_file"]
    try:
        run = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RejudgeError(f"{item_id}: cannot read {path}: {exc}") from exc
    for trial in run.get("results", []):
        if trial.get("id") == meta["case_id"] and trial.get("trial", 1) == meta["trial"]:
            answer = trial.get("answer")
            if answer:
                return answer
    raise RejudgeError(
        f"{item_id}: no answer for {meta['case_id']} trial {meta['trial']} in {meta['source_file']}"
    )


def rejudge(
    key: dict[str, dict[str, Any]],
    datasets: Mapping[str, list[Any]],
    results_dir: Path,
    judge: Callable[..., Any],
    repo_root: Path = REPO_ROOT,
) -> dict[str, dict[str, str]]:
    """Judge every keyed item once.

    ``judge(messages=, answer=, rubric=, knowledge_base=)`` returns a verdict;
    ``knowledge_base`` is the whole knowledge base text.
    """
    cases = {c.id: c for cs in datasets.values() for c in cs}
    knowledge_base = load_judge_knowledge_base(repo_root)
    out: dict[str, dict[str, str]] = {}
    for item_id, meta in sorted(key.items(), key=lambda kv: kv[1].get("number", 0)):
        case = cases.get(meta["case_id"])
        if case is None or not case.rubric:
            raise RejudgeError(f"{item_id}: case {meta['case_id']} has no rubric in the datasets")
        verdict = judge(
            messages=case.messages,
            answer=_answer(item_id, meta, results_dir),
            rubric=case.rubric,
            knowledge_base=knowledge_base,
        )
        out[item_id] = {"verdict": verdict.verdict, "reasoning": verdict.reason}
    return out


def _default_client_factory(api_key: str) -> Any:
    import anthropic

    return anthropic.Anthropic(api_key=api_key)


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    run_command: Callable[..., Any] | None = None,
    platform: str = sys.platform,
    client_factory: Callable[[str], Any] = _default_client_factory,
    datasets: Mapping[str, list[Any]] | None = None,
    judge_fn: Callable[..., Any] = judge_answer,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY)
    parser.add_argument("--results-dir", type=Path, default=RESULTS_DIR)
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL)
    args = parser.parse_args(argv)

    env = os.environ if env is None else env
    api_key = resolve_api_key(env, run_command=run_command, platform=platform)
    if api_key is None:
        print(_NO_KEY_MESSAGE, file=sys.stderr)
        return 2
    client = client_factory(api_key)
    key = json.loads(args.key.read_text(encoding="utf-8"))

    def judge(**kwargs: Any) -> Any:
        return judge_fn(client, model=args.judge_model, **kwargs)

    try:
        result = rejudge(
            key, load_datasets() if datasets is None else datasets, args.results_dir, judge
        )
    except (RejudgeError, DatasetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(result)} verdicts to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
