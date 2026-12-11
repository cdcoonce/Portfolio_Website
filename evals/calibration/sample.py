"""Draw a blinded, seeded sample of judged chat-eval answers for human labeling.

The judge has never been compared with a human. This script builds the sample:
a blind labeling sheet (no verdicts, reasoning or strata) and a key that holds
everything needed to score the human labels later, including each item's
inclusion probability so agreement rates can be reweighted to the population.

Population: tools-arm trials in ``evals/results/`` where the judge issued a
verdict, deduped on (case id, answer). Trials from the newest judged run of each
dataset are "latest"; every other tools-arm run is "older-prompt" and
contributes judge FAILs only (to find enough FAILs to label).

Usage: ``uv run python -m evals.calibration.sample [--seed N]``.
"""

import argparse
import hashlib
import json
import random
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.dataset import REPO_ROOT, Case, load_dataset

DATASET_FILES = ("golden", "heldout", "heldout2", "heldout3", "heldout4")
DEFAULT_SEED = 20261208
DEFAULT_TOTAL = 40
DEFAULT_FAIL_CAP = 20
TOOLS_ARM = "tools"
OUT_DIR = Path(__file__).resolve().parent
RESULTS_DIR = REPO_ROOT / "evals" / "results"

HEADER = """\
# Answer labeling sheet

1. Grade each answer only against its rubric, not against your own taste.
2. Fill in the human_verdict line with PASS or FAIL.
3. A note is optional, but wanted on every FAIL and every close call.
"""


@dataclass
class Item:
    """One judged trial in the population."""

    dataset: str
    case_id: str
    category: str
    source_file: str
    trial: int
    run_timestamp: str
    git_sha: str | None
    answer: str
    verdict: str
    reason: str
    deterministic_failures: list[str]
    deterministic_checks: list[str]
    messages: tuple[dict[str, str], ...]
    rubric: str
    evidence: str | None
    older_prompt: bool = False
    length_capped: bool = False


@dataclass
class Selected:
    """A sampled item with its stratum and inclusion probability."""

    item: Item
    stratum: str
    probability: float
    stratum_size: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


def _configured_checks(case: Case) -> list[str]:
    names = {
        "must_include": bool(case.must_include),
        "must_include_any": bool(case.must_include_any),
        "must_not_include": bool(case.must_not_include),
        "max_sentences": case.max_sentences is not None,
        "max_words": case.max_words is not None,
        "must_include_url": case.must_include_url,
        "link_every_named_project": case.link_every_named_project,
    }
    return [name for name, on in names.items() if on]


def load_datasets(repo_root: Path = REPO_ROOT) -> dict[str, list[Case]]:
    """Load the judged datasets by name."""
    return {
        name: load_dataset(repo_root / "evals" / f"{name}.yaml", repo_root=repo_root)
        for name in DATASET_FILES
    }


def build_population(
    results_dir: Path, datasets: dict[str, list[Case]], *, source_root: Path | None = None
) -> list[Item]:
    """Collect the distinct judged tools-arm trials, flagging older-prompt ones."""
    case_index: dict[str, tuple[str, Case]] = {}
    for name, cases in datasets.items():
        for case in cases:
            if case.id in case_index:
                raise ValueError(f"case id {case.id!r} appears in two datasets")
            case_index[case.id] = (name, case)

    runs: list[tuple[str, str, dict[str, Any]]] = []
    for path in sorted(results_dir.glob("*.json")):
        run = json.loads(path.read_text(encoding="utf-8"))
        if run.get("arm") != TOOLS_ARM:
            continue
        runs.append((run.get("timestamp") or path.stem, path.name, run))
    runs.sort(key=lambda r: (r[0], r[1]), reverse=True)  # newest first

    def judged(run: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            t
            for t in run["results"]
            if t.get("judge_verdict") in ("pass", "fail") and t["id"] in case_index
        ]

    latest_run: dict[str, str] = {}  # dataset -> file name of its newest judged run
    for _, file_name, run in runs:
        for trial in judged(run):
            latest_run.setdefault(case_index[trial["id"]][0], file_name)

    population: list[Item] = []
    seen: set[tuple[str, str]] = set()
    for timestamp, file_name, run in runs:  # newest first, so latest copies win
        for trial in judged(run):
            dataset, case = case_index[trial["id"]]
            older = latest_run[dataset] != file_name
            if older and trial["judge_verdict"] != "fail":
                continue
            answer = trial.get("answer") or ""
            key = (case.id, answer)
            if not answer or key in seen:
                continue
            seen.add(key)
            population.append(
                Item(
                    dataset=dataset,
                    case_id=case.id,
                    category=case.category,
                    source_file=file_name,
                    trial=trial.get("trial", 1),
                    run_timestamp=timestamp,
                    git_sha=run.get("git_sha"),
                    answer=answer,
                    verdict=trial["judge_verdict"],
                    reason=trial.get("judge_reason") or "",
                    deterministic_failures=list(trial.get("deterministic_failures") or []),
                    deterministic_checks=_configured_checks(case),
                    messages=case.messages,
                    rubric=case.rubric or "",
                    evidence=case.evidence,
                    older_prompt=older,
                    length_capped=bool(trial.get("length_capped")),
                )
            )
    return population


def _stratified_pick(
    pool: list[Item], k: int, cell_of: Any, rng: random.Random
) -> list[tuple[Item, str, int, int]]:
    """Pick ``k`` items round-robin across cells; returns (item, cell, n_cell, N_cell)."""
    cells: dict[str, list[Item]] = defaultdict(list)
    for item in sorted(pool, key=lambda i: (i.case_id, i.answer)):
        cells[cell_of(item)].append(item)
    order = sorted(cells)
    rng.shuffle(order)
    k = min(k, len(pool))
    take = {cell: 0 for cell in order}
    while k > 0:
        progressed = False
        for cell in order:
            if k > 0 and take[cell] < len(cells[cell]):
                take[cell] += 1
                k -= 1
                progressed = True
        if not progressed:
            break
    picked = []
    for cell in sorted(order):
        for item in rng.sample(cells[cell], take[cell]):
            picked.append((item, cell, take[cell], len(cells[cell])))
    return picked


def select_sample(
    population: list[Item],
    *,
    seed: int,
    total: int = DEFAULT_TOTAL,
    fail_cap: int = DEFAULT_FAIL_CAP,
) -> list[Selected]:
    """Select judge FAILs (up to ``fail_cap``) then judge PASSes to ``total``."""
    rng = random.Random(seed)
    latest_fail = [i for i in population if i.verdict == "fail" and not i.older_prompt]
    older_fail = [i for i in population if i.verdict == "fail" and i.older_prompt]
    passes = [i for i in population if i.verdict == "pass"]

    chosen: list[Selected] = []

    def add(picks: list[tuple[Item, str, int, int]], prefix: str) -> None:
        for item, cell, n, size in picks:
            chosen.append(Selected(item, f"{prefix}:{cell}", n / size, size))

    add(_stratified_pick(latest_fail, fail_cap, lambda i: f"{i.dataset}/{i.category}", rng),
        "fail-latest")
    room = fail_cap - len(chosen)
    if room > 0:
        add(_stratified_pick(older_fail, room, lambda i: i.category, rng), "fail-older")
    add(
        _stratified_pick(passes, total - len(chosen), lambda i: f"{i.dataset}/{i.category}", rng),
        "pass-latest",
    )
    return chosen


def _opaque_id(seed: int, item: Item) -> str:
    digest = hashlib.sha256(f"{seed}|{item.case_id}|{item.answer}".encode()).hexdigest()
    return f"item-{digest[:8]}"


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _quote(text: str) -> str:
    fence = _fence(text)
    return f"{fence}text\n{text}\n{fence}"


def render_outputs(chosen: list[Selected], *, seed: int) -> tuple[str, dict[str, dict[str, Any]]]:
    """Render the blind sheet and the key; item order is a seeded shuffle."""
    ordered = sorted(chosen, key=lambda s: (s.item.case_id, s.item.answer))
    random.Random(f"{seed}-order").shuffle(ordered)
    parts = [HEADER]
    key: dict[str, dict[str, Any]] = {}
    for number, sel in enumerate(ordered, start=1):
        item = sel.item
        item_id = _opaque_id(seed, item)
        if item_id in key:
            raise ValueError(f"opaque id collision: {item_id}")
        key[item_id] = {
            "number": number,
            "dataset": item.dataset,
            "case_id": item.case_id,
            "category": item.category,
            "source_file": item.source_file,
            "trial": item.trial,
            "git_sha": item.git_sha,
            "judge_verdict": item.verdict,
            "judge_reasoning": item.reason,
            "deterministic_checks_configured": item.deterministic_checks,
            "deterministic_failures": item.deterministic_failures,
            "stratum": sel.stratum,
            "stratum_size": sel.stratum_size,
            "inclusion_probability": sel.probability,
            "older_prompt": item.older_prompt,
            "length_capped": item.length_capped,
        }
        history = item.messages[:-1]
        lines = ["\n---\n", f"## {number}. {item_id}\n"]
        if history:
            lines.append("**Conversation so far**\n")
            for message in history:
                lines.append(f"- {message['role']}: {message['content']}")
            lines.append("")
        lines.append("**User question**\n")
        lines.append(item.messages[-1]["content"] + "\n")
        lines.append("**Agent answer**\n")
        lines.append(_quote(item.answer) + "\n")
        lines.append("**Rubric**\n")
        lines.append(item.rubric + "\n")
        if item.evidence:
            lines.append("**Evidence**\n")
            lines.append(item.evidence.strip() + "\n")
        lines.append("human_verdict:")
        lines.append("note:")
        parts.append("\n".join(lines))
    return "\n".join(parts) + "\n", key


def population_counts(population: list[Item]) -> dict[str, dict[str, int]]:
    """Counts by verdict/origin, dataset and category."""
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for i in population:
        origin = "older" if i.older_prompt else "latest"
        counts[f"{i.verdict}-{origin}"][f"{i.dataset}/{i.category}"] += 1
    return {k: dict(sorted(v.items())) for k, v in sorted(counts.items())}


def write_outputs(chosen: list[Selected], seed: int, out_dir: Path) -> tuple[Path, Path]:
    """Write ``labels_todo.md`` and ``sample_key.json`` under ``out_dir``."""
    sheet, key = render_outputs(chosen, seed=seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    sheet_path, key_path = out_dir / "labels_todo.md", out_dir / "sample_key.json"
    sheet_path.write_text(sheet, encoding="utf-8")
    key_path.write_text(json.dumps(key, indent=2) + "\n", encoding="utf-8")
    return sheet_path, key_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--total", type=int, default=DEFAULT_TOTAL)
    parser.add_argument("--fail-cap", type=int, default=DEFAULT_FAIL_CAP)
    parser.add_argument("--results-dir", type=Path, default=RESULTS_DIR)
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args(argv)
    population = build_population(args.results_dir, load_datasets())
    chosen = select_sample(population, seed=args.seed, total=args.total, fail_cap=args.fail_cap)
    write_outputs(chosen, args.seed, args.out_dir)
    print("population:", json.dumps(population_counts(population), indent=1))
    strata: dict[str, int] = defaultdict(int)
    for s in chosen:
        strata[s.stratum] += 1
    print(f"selected {len(chosen)}:", json.dumps(dict(sorted(strata.items())), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
