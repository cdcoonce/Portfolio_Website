"""Command line entry point: ``uv run python -m evals``."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from evals.credentials import KEYCHAIN_SERVICE, resolve_api_key
from evals.dataset import (
    CATEGORIES,
    DEFAULT_DATASET_PATH,
    DatasetError,
    count_by_category,
    load_dataset,
)
from evals.graders import DEFAULT_JUDGE_MODEL
from evals.runner import CONTROLS, format_summary, overall_pass_rate, run_evaluation, write_results

DEFAULT_RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m evals", description="Evaluate the portfolio chat agent."
    )
    parser.add_argument("--only", choices=CATEGORIES, help="run one category")
    parser.add_argument("--case", help="run one case by id")
    parser.add_argument("--trials", type=int, default=1, help="runs per case (default 1)")
    parser.add_argument(
        "--control",
        choices=CONTROLS,
        help="run against a deliberately degraded system prompt (expected to score low)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="disable prompt caching of the agent's system prompt (default: on)",
    )
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL)
    parser.add_argument("--no-judge", action="store_true", help="deterministic checks only")
    parser.add_argument(
        "--dry-run", action="store_true", help="validate the dataset; no API calls"
    )
    parser.add_argument(
        "--min-pass", type=float, help="exit 1 if the pass rate is below this fraction"
    )
    return parser


_NO_KEY_MESSAGE = f"""error: no Anthropic API key found.
Set ANTHROPIC_API_KEY, or store one in the macOS Keychain once:
  security add-generic-password -U -a "$USER" -s {KEYCHAIN_SERVICE} -w"""


def _default_client_factory(api_key: str) -> Any:
    import anthropic

    return anthropic.Anthropic(api_key=api_key)


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    client_factory: Callable[[str], Any] = _default_client_factory,
    dataset_path: Path = DEFAULT_DATASET_PATH,
    results_dir: Path = DEFAULT_RESULTS_DIR,
    run_command: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
    platform: str = sys.platform,
) -> int:
    """Run the eval CLI.

    Returns
    -------
    int
        0 on success, 1 when the pass rate is below ``--min-pass``, 2 for a
        usage, dataset or configuration error.
    """
    args = _build_parser().parse_args(argv)
    env = os.environ if env is None else env

    try:
        cases = load_dataset(dataset_path)
    except DatasetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.case is not None:
        cases = [c for c in cases if c.id == args.case]
        if not cases:
            print(f"error: no case with id {args.case!r}", file=sys.stderr)
            return 2
    if args.only is not None:
        cases = [c for c in cases if c.category == args.only]

    if args.dry_run:
        print(f"{len(cases)} cases")
        for category, count in count_by_category(cases).items():
            print(f"  {category}: {count}")
        return 0

    api_key = resolve_api_key(env, run_command=run_command, platform=platform)
    if api_key is None:
        print(_NO_KEY_MESSAGE, file=sys.stderr)
        return 2

    client = client_factory(api_key)
    run = run_evaluation(
        cases,
        agent_client=client,
        judge_client=client,
        judge_model=args.judge_model,
        use_judge=not args.no_judge,
        trials=args.trials,
        control=args.control,
        prompt_caching=not args.no_cache,
    )
    path = write_results(run, results_dir)
    print(format_summary(run))
    print(f"results: {path}")
    if args.min_pass is not None and overall_pass_rate(run) < args.min_pass:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
