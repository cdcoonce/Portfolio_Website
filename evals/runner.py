"""Run golden cases through the production chat agent and grade the answers."""

import hashlib
import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals.dataset import CATEGORIES, REPO_ROOT, Case
from evals.graders import grade_deterministic, judge_answer

KNOWLEDGE_BASE_PATH = REPO_ROOT / "lambda" / "knowledge_base.json"
STATUSES = ("pass", "fail", "error", "skipped")


def load_lambda_function() -> Any:
    """Import the production module without modifying it."""
    lambda_dir = str(REPO_ROOT / "lambda")
    if lambda_dir not in sys.path:
        sys.path.insert(0, lambda_dir)
    import lambda_function

    return lambda_function


@dataclass(frozen=True)
class CallRecord:
    """Usage and timing of one model call."""

    input_tokens: int
    output_tokens: int
    stop_reason: str | None
    latency_seconds: float


class _RecordingMessages:
    def __init__(self, inner: Any, calls: list[CallRecord]) -> None:
        self._inner = inner
        self._calls = calls

    def create(self, **kwargs: Any) -> Any:
        started = time.perf_counter()
        response = self._inner.create(**kwargs)
        latency = time.perf_counter() - started
        usage = getattr(response, "usage", None)
        self._calls.append(
            CallRecord(
                input_tokens=getattr(usage, "input_tokens", 0),
                output_tokens=getattr(usage, "output_tokens", 0),
                stop_reason=getattr(response, "stop_reason", None),
                latency_seconds=latency,
            )
        )
        return response


class RecordingClient:
    """Proxy that records usage, stop reason and latency of each successful call.

    Parameters
    ----------
    client : anthropic.Anthropic
        The client to wrap; only ``messages.create`` is proxied.
    """

    def __init__(self, client: Any) -> None:
        self.calls: list[CallRecord] = []
        self.messages = _RecordingMessages(client.messages, self.calls)


@dataclass
class CaseResult:
    """Outcome of one trial of one case."""

    id: str
    category: str
    trial: int
    status: str
    answer: str | None = None
    deterministic_failures: list[str] = field(default_factory=list)
    judge_verdict: str | None = None
    judge_reason: str | None = None
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    judge_input_tokens: int = 0
    judge_output_tokens: int = 0
    stop_reason: str | None = None
    latency_seconds: float = 0.0


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def run_case(
    case: Case,
    *,
    agent: Any,
    recorder: RecordingClient,
    lambda_module: Any,
    judge_client: Any,
    judge_model: str,
    use_judge: bool,
    trial: int = 1,
) -> CaseResult:
    """Run one trial of a case and grade it.

    Any exception from the agent or the judge is recorded as status ``error``
    so one bad case never stops a run.
    """
    result = CaseResult(id=case.id, category=case.category, trial=trial, status="error")
    judged = use_judge and case.rubric is not None
    if not case.has_deterministic_checks and not judged:
        result.status = "skipped"
        return result

    calls_before = len(recorder.calls)
    try:
        body = json.dumps({"messages": list(case.messages)})
        result.answer = agent.reply(lambda_module.ChatRequest.from_body(body))
    except Exception as exc:  # noqa: BLE001 - recorded, run continues
        result.error = _describe(exc)
        return result
    finally:
        for record in recorder.calls[calls_before:]:
            result.input_tokens += record.input_tokens
            result.output_tokens += record.output_tokens
            result.stop_reason = record.stop_reason
            result.latency_seconds += record.latency_seconds

    result.deterministic_failures = grade_deterministic(
        result.answer,
        must_include=case.must_include,
        must_include_any=case.must_include_any,
        must_not_include=case.must_not_include,
    )
    if result.deterministic_failures:
        result.status = "fail"
        return result
    if not judged:
        result.status = "pass"
        return result

    try:
        verdict = judge_answer(
            judge_client,
            model=judge_model,
            messages=case.messages,
            answer=result.answer,
            rubric=case.rubric,
        )
    except Exception as exc:  # noqa: BLE001 - malformed or failed judge is an error
        result.error = _describe(exc)
        return result
    result.judge_verdict = verdict.verdict
    result.judge_reason = verdict.reason
    result.judge_input_tokens = verdict.input_tokens
    result.judge_output_tokens = verdict.output_tokens
    result.status = "pass" if verdict.verdict == "pass" else "fail"
    return result


def _git_sha() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return completed.stdout.strip() or None


def _summarise(results: list[CaseResult]) -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    by_category = {c: {s: 0 for s in STATUSES} for c in CATEGORIES}
    tokens = {
        "input_tokens": 0,
        "output_tokens": 0,
        "judge_input_tokens": 0,
        "judge_output_tokens": 0,
    }
    for result in results:
        by_category[result.category][result.status] += 1
        for key in tokens:
            tokens[key] += getattr(result, key)
    return by_category, tokens


def run_evaluation(
    cases: list[Case],
    *,
    agent_client: Any,
    judge_client: Any,
    judge_model: str,
    use_judge: bool = True,
    trials: int = 1,
) -> dict[str, Any]:
    """Run cases sequentially through the production agent and grade them.

    Parameters
    ----------
    cases : list[Case]
        Validated cases to run.
    agent_client, judge_client : anthropic.Anthropic
        Clients for the agent under test and for the judge.
    judge_model : str
        Judge model id.
    use_judge : bool
        When False, rubrics are ignored and rubric-only cases are skipped.
    trials : int
        Times each case is run.

    Returns
    -------
    dict
        JSON-serialisable run record: metadata, per-case results, totals by
        category and token totals.
    """
    lambda_module = load_lambda_function()
    knowledge_base = lambda_module.load_knowledge_base()
    recorder = RecordingClient(agent_client)
    agent = lambda_module.ChatAgent(
        client=recorder,
        system_prompt=lambda_module.build_system_prompt(knowledge_base),
    )
    results = [
        run_case(
            case,
            agent=agent,
            recorder=recorder,
            lambda_module=lambda_module,
            judge_client=judge_client,
            judge_model=judge_model,
            use_judge=use_judge,
            trial=trial,
        )
        for case in cases
        for trial in range(1, trials + 1)
    ]
    by_category, tokens = _summarise(results)
    return {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(),
        "agent_model": lambda_module.MODEL_ID,
        "judge_model": judge_model if use_judge else None,
        "knowledge_base_sha256": hashlib.sha256(KNOWLEDGE_BASE_PATH.read_bytes()).hexdigest(),
        "trials": trials,
        "totals_by_category": by_category,
        "token_totals": tokens,
        "results": [asdict(r) for r in results],
    }


def overall_pass_rate(run: dict[str, Any]) -> float:
    """Passed fraction of graded trials; skipped trials are excluded."""
    graded = [r for r in run["results"] if r["status"] != "skipped"]
    if not graded:
        return 0.0
    return sum(r["status"] == "pass" for r in graded) / len(graded)


def write_results(run: dict[str, Any], results_dir: Path) -> Path:
    """Write the run record to ``<results_dir>/<UTC timestamp>.json``."""
    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = run["timestamp"].replace(":", "")
    path = results_dir / f"{stamp}.json"
    path.write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    return path


def format_summary(run: dict[str, Any]) -> str:
    """Render a console summary by category, followed by each non-pass."""
    lines = [
        f"agent={run['agent_model']} judge={run['judge_model']} "
        f"git={run['git_sha']} trials={run['trials']}",
        f"{'category':<14}{'pass':>6}{'fail':>6}{'error':>7}{'skipped':>9}",
    ]
    for category, counts in run["totals_by_category"].items():
        if sum(counts.values()):
            lines.append(
                f"{category:<14}{counts['pass']:>6}{counts['fail']:>6}"
                f"{counts['error']:>7}{counts['skipped']:>9}"
            )
    lines.append(f"overall pass rate: {overall_pass_rate(run):.1%}")
    tokens = run["token_totals"]
    lines.append(
        f"tokens: agent in={tokens['input_tokens']} out={tokens['output_tokens']}; "
        f"judge in={tokens['judge_input_tokens']} out={tokens['judge_output_tokens']}"
    )
    for result in run["results"]:
        if result["status"] in {"fail", "error"}:
            reasons = result["deterministic_failures"] + [
                r for r in (result["judge_reason"], result["error"]) if r
            ]
            lines.append(
                f"{result['status'].upper()} {result['id']} (trial {result['trial']}): "
                + "; ".join(reasons)
            )
    return "\n".join(lines)
