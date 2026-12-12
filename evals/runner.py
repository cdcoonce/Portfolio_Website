"""Run golden cases through the production chat agent and grade the answers."""

import hashlib
import json
import math
import statistics
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from evals.dataset import CATEGORIES, REPO_ROOT, Case, load_judge_knowledge_base
from evals.graders import count_words, grade_deterministic, judge_answer
from evals.retrieval import SYSTEM_SPLIT_SENTINEL, ProjectIndex, build_rag_prompt

KNOWLEDGE_BASE_PATH = REPO_ROOT / "lambda" / "knowledge_base.json"
STATUSES = ("pass", "fail", "error", "skipped")
CONTROLS: tuple[str, ...] = ("no-kb", "no-instructions")
ARMS: tuple[str, ...] = ("stuffing", "rag", "rag-index", "tools")
RAG_ARMS: tuple[str, ...] = ("rag", "rag-index")
DEFAULT_ARM = "stuffing"
TOOLS_ARM = "tools"
DEFAULT_TOP_K = 4
TRUNCATED_FAILURE = "answer truncated at max_tokens"
_INSTRUCTIONS_HEADING = "## Instructions"
# The smallest knowledge base ``build_system_prompt`` accepts: person needs
# name, title and bio; every other section is read with ``.get`` or iterated.
_EMPTY_KNOWLEDGE_BASE: dict[str, Any] = {
    "person": {"name": "", "title": "", "bio": ""},
    "skills": [],
    "projects": [],
    "testimonials": [],
}


def load_lambda_function() -> Any:
    """Import the production module without modifying it."""
    lambda_dir = str(REPO_ROOT / "lambda")
    if lambda_dir not in sys.path:
        sys.path.insert(0, lambda_dir)
    import lambda_function

    return lambda_function


def build_agent_prompt(lambda_module: Any, control: str | None = None) -> str:
    """Build the agent's system prompt, optionally degraded for a control run.

    Parameters
    ----------
    lambda_module : module
        The production ``lambda_function`` module.
    control : str | None
        ``None`` for the production prompt; ``"no-kb"`` builds it from an
        emptied knowledge base (instructions intact); ``"no-instructions"``
        removes everything from the ``## Instructions`` heading onward.

    Returns
    -------
    str
        The system prompt.

    Raises
    ------
    ValueError
        If ``control`` is not one of :data:`CONTROLS`.
    """
    if control is not None and control not in CONTROLS:
        raise ValueError(f"unknown control {control!r}; expected one of {list(CONTROLS)}")
    if control == "no-kb":
        return lambda_module.build_system_prompt(_EMPTY_KNOWLEDGE_BASE)
    prompt = lambda_module.build_system_prompt(lambda_module.load_knowledge_base())
    if control == "no-instructions":
        return prompt[: prompt.index(_INSTRUCTIONS_HEADING)].rstrip() + "\n"
    return prompt


@dataclass(frozen=True)
class CallRecord:
    """Usage and timing of one model call."""

    input_tokens: int
    output_tokens: int
    stop_reason: str | None
    latency_seconds: float
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


def _split_candidate(system: Any) -> str | None:
    """The text of a plain-string or single-block ``system``, else None."""
    if isinstance(system, str):
        return system
    if isinstance(system, list) and len(system) == 1 and isinstance(system[0], dict):
        text = system[0].get("text")
        return text if isinstance(text, str) else None
    return None


class _RecordingMessages:
    def __init__(self, inner: Any, calls: list[CallRecord], cache_system_prompt: bool) -> None:
        self._inner = inner
        self._calls = calls
        self._cache_system_prompt = cache_system_prompt

    def _prepare(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        """Apply the eval-only system rewrites (RAG split, caching on or off)."""
        system = kwargs.get("system")
        split_text = _split_candidate(system)
        if split_text is not None and SYSTEM_SPLIT_SENTINEL in split_text:
            prefix, _, suffix = split_text.partition(SYSTEM_SPLIT_SENTINEL)
            first: dict[str, Any] = {"type": "text", "text": prefix}
            if self._cache_system_prompt:
                first["cache_control"] = {"type": "ephemeral"}
            kwargs["system"] = [first, {"type": "text", "text": suffix}]
        elif self._cache_system_prompt and isinstance(system, str):
            kwargs["system"] = [
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ]
        elif not self._cache_system_prompt and isinstance(system, list):
            kwargs["system"] = [
                {key: value for key, value in block.items() if key != "cache_control"}
                if isinstance(block, dict)
                else block
                for block in system
            ]
        return kwargs

    def _record(self, response: Any, started: float) -> None:
        latency = time.perf_counter() - started
        usage = getattr(response, "usage", None)
        self._calls.append(
            CallRecord(
                input_tokens=getattr(usage, "input_tokens", 0),
                output_tokens=getattr(usage, "output_tokens", 0),
                stop_reason=getattr(response, "stop_reason", None),
                latency_seconds=latency,
                cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", None) or 0,
                cache_creation_input_tokens=(
                    getattr(usage, "cache_creation_input_tokens", None) or 0
                ),
            )
        )

    def create(self, **kwargs: Any) -> Any:
        kwargs = self._prepare(kwargs)
        started = time.perf_counter()
        response = self._inner.create(**kwargs)
        self._record(response, started)
        return response

    def stream(self, **kwargs: Any) -> "_RecordingStream":
        """Proxy ``messages.stream``; the call is recorded when the context exits."""
        return _RecordingStream(self, self._inner.stream(**self._prepare(kwargs)))


class _RecordingStream:
    """Context manager that records one streamed call, however it ends.

    Usage comes from ``current_message_snapshot`` on exit: after a full read it
    is the final message; after an early exit it is the partial snapshot, whose
    input and cache counts are real and whose ``output_tokens`` is not final.
    A stream that fails before producing a snapshot records nothing, like a
    failed ``create``.
    """

    def __init__(self, owner: _RecordingMessages, manager: Any) -> None:
        self._owner = owner
        self._manager = manager
        self._stream: Any = None
        self._started = 0.0

    def __enter__(self) -> Any:
        self._started = time.perf_counter()
        self._stream = self._manager.__enter__()
        return self._stream

    def __exit__(self, *exc_info: Any) -> Any:
        try:
            if exc_info[0] is None and self._stream is not None:
                self._owner._record(self._stream.current_message_snapshot, self._started)
        finally:
            suppress = self._manager.__exit__(*exc_info)
        return suppress


class RecordingClient:
    """Proxy that records usage, stop reason and latency of each successful call.

    Parameters
    ----------
    client : anthropic.Anthropic
        The client to wrap; only ``messages.create`` is proxied.
    cache_system_prompt : bool
        When True (default), a plain-string ``system`` argument is sent as one
        text block marked ``cache_control: ephemeral`` so Anthropic prompt
        caching applies; a list of blocks (what production sends) is passed
        through as is. A system text containing ``SYSTEM_SPLIT_SENTINEL`` (the
        RAG arms: stable prefix, sentinel, retrieved suffix) is sent as two
        text blocks, ``cache_control`` on the first only (none when caching is off). When False, a string is passed through and
        ``cache_control`` is stripped from the blocks of a list (copies; the
        caller's objects are not mutated), so the run uses no caching.
    """

    def __init__(self, client: Any, *, cache_system_prompt: bool = True) -> None:
        self.calls: list[CallRecord] = []
        self.messages = _RecordingMessages(client.messages, self.calls, cache_system_prompt)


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
    # Whitespace-separated words in the answer (0 when there is none).
    words: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    judge_input_tokens: int = 0
    judge_output_tokens: int = 0
    stop_reason: str | None = None
    latency_seconds: float = 0.0
    arm: str = DEFAULT_ARM
    top_k: int | None = None
    retrieved_doc_ids: list[str] = field(default_factory=list)
    agent_calls: int = 0
    # Per model call, in order; ``latency_seconds`` is their sum.
    call_latencies: list[float] = field(default_factory=list)
    # Wall clock of the whole agent turn (every model call plus tool runs).
    turn_latency_seconds: float = 0.0
    # Tool calls the model made: {"name", "input", "is_error"}; no results.
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    # True when the server-side length cap stopped and trimmed the answer.
    length_capped: bool = False
    # True when the server appended a project link the model left out.
    link_repaired: bool = False


@dataclass(frozen=True)
class RagSetup:
    """Everything ``run_case`` needs to run a case on a retrieval arm.

    Parameters
    ----------
    arm : str
        ``"rag"`` or ``"rag-index"``.
    top_k : int
        Projects retrieved per question.
    index : ProjectIndex
        BM25 index over the knowledge base's projects.
    knowledge_base : dict
        The knowledge base the prompts are built from.
    make_agent : Callable[[str], Any]
        Builds the production ``ChatAgent`` for one system string.
    """

    arm: str
    top_k: int
    index: ProjectIndex
    knowledge_base: dict
    make_agent: Callable[[str], Any]

    @property
    def include_index(self) -> bool:
        """Whether the stable prefix keeps the Technology Index."""
        return self.arm == "rag-index"


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def _project_links(lambda_module: Any) -> dict[str, str]:
    """Project title to URL from the production knowledge base."""
    return {
        str(p["title"]): str(p["url"]).strip()
        for p in lambda_module.load_knowledge_base()["projects"]
        if p.get("title") and str(p.get("url") or "").strip()
    }


def run_case(
    case: Case,
    *,
    agent: Any = None,
    rag: RagSetup | None = None,
    recorder: RecordingClient,
    lambda_module: Any,
    judge_client: Any,
    judge_model: str,
    use_judge: bool,
    trial: int = 1,
    arm: str = DEFAULT_ARM,
    repo_root: Path = REPO_ROOT,
) -> CaseResult:
    """Run one trial of a case and grade it.

    Any exception from the agent or the judge is recorded as status ``error``
    so one bad case never stops a run. With ``rag`` set, the system prompt is
    built per case from the retrieved projects and ``agent`` is ignored; the
    request still goes through ``ChatRequest.from_body``. On the tools arm the
    agent's ``respond`` is used so the tool calls made are recorded.
    """
    result = CaseResult(
        id=case.id,
        category=case.category,
        trial=trial,
        status="error",
        arm=rag.arm if rag else arm,
        top_k=rag.top_k if rag else None,
    )
    judged = use_judge and case.rubric is not None
    if not case.has_deterministic_checks and not judged:
        result.status = "skipped"
        return result

    calls_before = len(recorder.calls)
    started = time.perf_counter()
    reply = None
    try:
        body = json.dumps({"messages": list(case.messages)})
        request = lambda_module.ChatRequest.from_body(body)
        case_agent = agent
        if rag is not None:
            result.retrieved_doc_ids = rag.index.top_ids(request.messages, rag.top_k)
            prefix, suffix = build_rag_prompt(
                lambda_module,
                rag.knowledge_base,
                request.messages,
                top_k=rag.top_k,
                include_index=rag.include_index,
                index=rag.index,
            )
            case_agent = rag.make_agent(prefix + SYSTEM_SPLIT_SENTINEL + suffix)
        if result.arm == TOOLS_ARM:
            reply = case_agent.respond(request)
            result.answer = reply.text
            result.tool_calls = [dict(call) for call in reply.tool_calls]
        else:
            result.answer = case_agent.reply(request)
    except Exception as exc:  # noqa: BLE001 - recorded, run continues
        result.error = _describe(exc)
        return result
    finally:
        result.turn_latency_seconds = time.perf_counter() - started
        for record in recorder.calls[calls_before:]:
            result.agent_calls += 1
            result.call_latencies.append(record.latency_seconds)
            result.input_tokens += record.input_tokens
            result.output_tokens += record.output_tokens
            result.cache_read_input_tokens += record.cache_read_input_tokens
            result.cache_creation_input_tokens += record.cache_creation_input_tokens
            result.stop_reason = record.stop_reason
            result.latency_seconds += record.latency_seconds
        if reply is not None and getattr(reply, "length_capped", False):
            # The recorder saw the partial stream; the agent knows it capped it.
            result.length_capped = True
            result.stop_reason = reply.stop_reason
        if reply is not None and getattr(reply, "link_repaired", False):
            result.link_repaired = True

    result.words = count_words(result.answer)
    result.deterministic_failures = grade_deterministic(
        result.answer,
        must_include=case.must_include,
        must_include_any=case.must_include_any,
        must_not_include=case.must_not_include,
        max_sentences=case.max_sentences,
        max_words=case.max_words,
        must_include_url=case.must_include_url,
        link_every_named_project=case.link_every_named_project,
        project_links=_project_links(lambda_module) if case.link_every_named_project else None,
        history=" ".join(m["content"] for m in case.messages[:-1]),
    )
    if result.stop_reason == "max_tokens":
        result.deterministic_failures.append(TRUNCATED_FAILURE)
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
            knowledge_base=load_judge_knowledge_base(repo_root),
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
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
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
    control: str | None = None,
    prompt_caching: bool = True,
    arm: str = DEFAULT_ARM,
    top_k: int = DEFAULT_TOP_K,
    length_cap: bool = False,
    repo_root: Path = REPO_ROOT,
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
    control : str | None
        ``None`` for a normal run, or one of :data:`CONTROLS` to swap in a
        degraded system prompt (see :func:`build_agent_prompt`).
    prompt_caching : bool
        Cache the agent's system prompt (eval-only; see :class:`RecordingClient`).
        The judge call is never cached.
    arm : str
        ``"stuffing"`` (default: production's whole-knowledge-base prompt),
        ``"rag"`` (stable prefix plus the ``top_k`` retrieved projects) or
        ``"rag-index"`` (as ``rag`` with the Technology Index kept in the prefix).
        Both RAG arms send two system blocks, the prefix cached and the
        retrieved projects not (see :func:`evals.retrieval.build_rag_prompt`).
        ``"tools"`` is the stuffing prompt with the ``query_projects`` tool
        enabled on the production agent.
    top_k : int
        Projects retrieved per question on the RAG arms (at least 1).
    length_cap : bool
        Tools arm only (default False, as in production, where the cap is off): the agent streams and
        stops non-list answers over the word cap. Other arms never use it, so
        their requests stay as pinned.

    Returns
    -------
    dict
        JSON-serialisable run record: metadata, per-case results, totals by
        category and token totals.
    """
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}; expected one of {list(ARMS)}")
    if arm != DEFAULT_ARM and control is not None:
        raise ValueError(f"control {control!r} applies to the stuffing arm only, not {arm!r}")
    if arm in RAG_ARMS and top_k < 1:
        raise ValueError(f"top_k must be at least 1, got {top_k}")
    lambda_module = load_lambda_function()
    recorder = RecordingClient(agent_client, cache_system_prompt=prompt_caching)
    agent: Any = None
    rag: RagSetup | None = None
    if arm == DEFAULT_ARM:
        agent = lambda_module.ChatAgent(
            client=recorder,
            system_prompt=build_agent_prompt(lambda_module, control),
        )
    elif arm == TOOLS_ARM:
        agent = lambda_module.ChatAgent(
            client=recorder,
            system_prompt=build_agent_prompt(lambda_module),
            tools_enabled=True,
            length_cap_enabled=length_cap,
        )
    else:
        knowledge_base = lambda_module.load_knowledge_base()
        rag = RagSetup(
            arm=arm,
            top_k=top_k,
            index=ProjectIndex.from_knowledge_base(lambda_module, knowledge_base),
            knowledge_base=knowledge_base,
            make_agent=lambda system: lambda_module.ChatAgent(
                client=recorder, system_prompt=system
            ),
        )
    results = [
        run_case(
            case,
            agent=agent,
            rag=rag,
            recorder=recorder,
            lambda_module=lambda_module,
            judge_client=judge_client,
            judge_model=judge_model,
            use_judge=use_judge,
            trial=trial,
            arm=arm,
            repo_root=repo_root,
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
        "control": control,
        "arm": arm,
        "top_k": top_k if arm in RAG_ARMS else None,
        "length_cap": length_cap if arm == TOOLS_ARM else False,
        "prompt_caching": prompt_caching,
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


def _case_outcomes(run: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    outcomes: dict[str, list[dict[str, Any]]] = {}
    for result in run["results"]:
        if result["status"] != "skipped":
            outcomes.setdefault(result["id"], []).append(result)
    return outcomes


def _reasons(result: dict[str, Any]) -> list[str]:
    return result["deterministic_failures"] + [
        r for r in (result["judge_reason"], result["error"]) if r
    ]


def _called(run: dict[str, Any]) -> list[dict[str, Any]]:
    """Trials that made at least one agent call."""
    return [
        r for r in run["results"] if r.get("agent_calls", 0 if r["status"] == "skipped" else 1)
    ]


def _call_latencies_ms(result: dict[str, Any]) -> list[float]:
    """Each model call's latency in ms; a single-call turn is its own latency."""
    per_call = result.get("call_latencies") or []
    if result.get("agent_calls", 1) > 1 and per_call:
        return [seconds * 1000 for seconds in per_call]
    return [result["latency_seconds"] * 1000]


def _percentiles(values: list[float]) -> tuple[float, float]:
    ordered = sorted(values)
    return statistics.median(ordered), ordered[math.ceil(0.9 * len(ordered)) - 1]


def _per_case_line(run: dict[str, Any]) -> str:
    """Mean model calls per case, share of cases with a tool call, and the
    median and p90 latency of the whole agent turn, over trials that made a call."""
    called = _called(run)
    if not called:
        return "per case: n/a (no agent calls)"
    mean_calls = sum(r.get("agent_calls", 1) for r in called) / len(called)
    with_tools = sum(bool(r.get("tool_calls")) for r in called) / len(called)
    line = (
        f"per case: model calls={mean_calls:.2f} tool-call cases={with_tools:.1%} "
        f"(n={len(called)})"
    )
    turns = [r["turn_latency_seconds"] * 1000 for r in called if r.get("turn_latency_seconds")]
    if turns:
        median, p90 = _percentiles(turns)
        line += f"; turn latency median={median:.0f}ms p90={p90:.0f}ms"
    return line


def _per_call_line(run: dict[str, Any]) -> str:
    """Mean tokens per agent call (uncached / cache read / cache write / output)
    and median and p90 latency of one call, over trials that made an agent call."""
    called = _called(run)
    calls = sum(r.get("agent_calls", 1) for r in called)
    if not calls:
        return "per call: n/a (no agent calls)"

    def mean(key: str) -> float:
        return sum(r.get(key, 0) for r in called) / calls

    median, p90 = _percentiles([ms for r in called for ms in _call_latencies_ms(r)])
    return (
        f"per call: in uncached={mean('input_tokens'):.1f} "
        f"cache_read={mean('cache_read_input_tokens'):.1f} "
        f"cache_write={mean('cache_creation_input_tokens'):.1f} "
        f"out={mean('output_tokens'):.1f}; "
        f"latency median={median:.0f}ms p90={p90:.0f}ms (n={calls})"
    )


def format_summary(run: dict[str, Any]) -> str:
    """Render a console summary by category, then each case that did not pass.

    Per category the ``passed`` column is passed case-trials over graded
    case-trials (skipped excluded). Each case that did not pass every trial is
    listed as ``<id> k/N`` (``k`` trials passed of ``N`` run), labelled
    ``flaky`` when ``0 < k < N``, with the distinct failure reasons seen.
    """
    lines = [
        f"agent={run['agent_model']} judge={run['judge_model']} "
        f"git={run['git_sha']} trials={run['trials']} "
        f"control={run.get('control') or 'none'} "
        f"arm={run.get('arm', DEFAULT_ARM)} top_k={run.get('top_k') or 'n/a'} "
        f"cache={'on' if run.get('prompt_caching', True) else 'off'}",
        f"{'category':<14}{'passed':>9}{'pass':>6}{'fail':>6}{'error':>7}{'skipped':>9}",
    ]
    for category, counts in run["totals_by_category"].items():
        if sum(counts.values()):
            graded = counts["pass"] + counts["fail"] + counts["error"]
            passed = f"{counts['pass']}/{graded}"
            lines.append(
                f"{category:<14}{passed:>9}{counts['pass']:>6}"
                f"{counts['fail']:>6}{counts['error']:>7}{counts['skipped']:>9}"
            )
    lines.append(f"overall pass rate: {overall_pass_rate(run):.1%}")
    tokens = run["token_totals"]
    lines.append(
        f"tokens: agent in={tokens['input_tokens']} "
        f"cache_read={tokens.get('cache_read_input_tokens', 0)} "
        f"cache_write={tokens.get('cache_creation_input_tokens', 0)} "
        f"out={tokens['output_tokens']}; "
        f"judge in={tokens['judge_input_tokens']} out={tokens['judge_output_tokens']}"
    )
    lines.append(_per_call_line(run))
    lines.append(_per_case_line(run))
    if run.get("length_cap"):
        capped = sum(bool(r.get("length_capped")) for r in run["results"])
        lines.append(f"length cap: on; capped trials={capped}/{len(run['results'])}")
    repaired = sum(bool(r.get("link_repaired")) for r in run["results"])
    if repaired:
        lines.append(f"link repaired: trials={repaired}/{len(run['results'])}")
    for case_id, trials in _case_outcomes(run).items():
        passed = sum(t["status"] == "pass" for t in trials)
        if passed == len(trials):
            continue
        label = " flaky" if passed else ""
        reasons = list(dict.fromkeys(r for t in trials if t["status"] != "pass" for r in _reasons(t)))
        lines.append(f"{case_id} {passed}/{run['trials']}{label}: " + "; ".join(reasons))
    return "\n".join(lines)
