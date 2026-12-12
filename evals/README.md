# Chat agent evals

Measures answer quality of the Ask AI chat agent against a golden question set
(`evals/golden.yaml`). Spec: `docs/plans/chat-evals.md`. It calls the real model,
needs an API key, costs money, and is run by hand (never in CI).

## Run

```bash
uv run python -m evals --dry-run          # validate the dataset, print counts, no API calls
uv run python -m evals                    # or: make eval
uv run python -m evals --only injection --trials 3
uv run python -m evals --case fact-current-employer --no-judge
uv run python -m evals --min-pass 0.9     # exit 1 below 90%
uv run python -m evals --control no-kb    # control run, expected to score low
uv run python -m evals --arm rag --top-k 4              # retrieval arm (see Retrieval arms)
uv run python -m evals --dry-run --arm rag --retrieval-report   # free retrieval check
```

Flags: `--only <category>`, `--case <id>`, `--trials N`, `--judge-model <id>`
(default `claude-sonnet-5-5`), `--no-judge`, `--dry-run`, `--min-pass <fraction>`
(applies to the case-trial pass rate), `--control <no-kb|no-instructions>`,
`--no-cache` (see Prompt caching), `--length-cap` (tools arm, see Length cap), `--arm <stuffing|rag|rag-index|tools>`, `--top-k <N>`,
`--dataset <path>` (default `evals/golden.yaml`), `--retrieval-report` (see Retrieval arms).

Exit codes: 0 ok, 1 pass rate below `--min-pass`, 2 usage, dataset or key error.

## API key

A real run needs an Anthropic API key (none found: exit 2). `--dry-run` needs none.
The key is read from `ANTHROPIC_API_KEY` first, then on macOS from the login
Keychain. Store it once (omitting the value after `-w` prompts without echo):

```bash
security add-generic-password -U -a "$USER" -s portfolio-evals-anthropic -w
```

Or export it for the session: `export ANTHROPIC_API_KEY=...`.

Use a dedicated key with its own spend limit for evals, not the production
Lambda key.

## How it works

The runner builds the agent as production does (`load_knowledge_base`,
`build_system_prompt`, `ChatAgent`, `ChatRequest.from_body`) and wraps the client
in a recording proxy for tokens, stop reason and latency. A case passes when all
deterministic checks pass and, if it has a rubric, the judge returns `pass`. The
judge sees the conversation, the answer, the rubric and the whole knowledge base
(every `WebContent/context/*.md`, as one cached system block). The rubric decides
what must be in the answer and what fails it; the knowledge base only decides
whether a claim is "invented". It replies with structured JSON; a malformed reply is an `error`, never a pass.
An API error on one case is an `error` and the run continues.

Re-judge a recorded run without agent calls:
`uv run python -m evals.rejudge_results --results evals/results/<file>.json
[--only-status fail|pass|all] [--case-id ID ...] --out <path>`.

With `--no-judge`, rubrics are ignored and rubric-only cases are `skipped`
(excluded from the pass rate).

## Prompt caching

Every agent call sends the same large system prompt. Production now caches it:
the Lambda sends the prompt as one text block marked `cache_control: ephemeral`
(default five-minute TTL), and the runner passes that block list through
unchanged. The first call writes the cache and later calls within about five
minutes read it at a fraction of the input price. The judge call is not cached.
Pass `--no-cache` to run without caching: the wrapper strips `cache_control` from
the system blocks it forwards (or sends a plain string as-is), so the run
measures the uncached baseline.

With caching on, the API's `input_tokens` excludes cached tokens, so the summary
prints them separately (`agent in=… cache_read=… cache_write=… out=…`). The result
file records `prompt_caching` (true/false), and `cache_read_input_tokens` and
`cache_creation_input_tokens` per trial and in `token_totals`. The summary header
shows `cache=on|off`.

## Retrieval arms

`--arm` picks how the agent gets its knowledge, for an A/B comparison of the
current prompt-stuffing design against retrieval (RAG). The agent, model and
`ChatRequest` validation are production's in every arm.

- `stuffing` (default): production's prompt, the whole knowledge base in one cached block.
- `rag`: production's section order, with the project list replaced: bio, skills, a
  one-line catalogue of all projects (title, date, URL), testimonials, then a
  `## Retrieved Projects` section with the `--top-k` (default 4) best projects, and
  the production `## Instructions` last, so "knowledge base above" stays true.
- `rag-index`: as `rag`, with the production `## Technology Index` kept in the prefix.

Projects are ranked by Okapi BM25 (k1 1.5, b 0.75, stdlib only) over title, tools,
tags and prose. The query is the last user message, the previous user message
and the assistant message just before it, so a follow-up still finds its project. Each retrieved project is rendered exactly
as production renders it. On the RAG arms the system prompt goes out as two
blocks: everything before the retrieved section with `cache_control: ephemeral`, then
the retrieved section plus the instructions, uncached.
`--control` applies to `stuffing` only (exit 2 otherwise). The eval wrapper builds
the two blocks; `lambda/` is untouched.

Every trial records `arm`, `top_k` (null for `stuffing`), `retrieved_doc_ids` (in
rank order; empty for `stuffing`) and `agent_calls`, next to the token fields and
`latency_seconds`. The summary header shows `arm=` and `top_k=`, and a `per call:`
line gives mean input tokens (uncached / cache read / cache write), mean output
tokens, and median and p90 agent latency. Only trials that made an agent call count.

`--dry-run` with a RAG arm prints each case's retrieved project ids and calls no API.
Add `--retrieval-report` (needs a RAG arm; implies no API calls) for recall@k:
for each case whose `source` is a project file (`WebContent/context/<slug>.md`,
mapped to a project by its `# ` title), whether that project is in the top k.
Recall is source projects retrieved over source projects named. Cases with no
project source (bio, skills, testimonials, unanswerable, off-topic) are excluded
from recall and counted on the `excluded` line.

```bash
uv run python -m evals --dry-run --arm rag-index --retrieval-report
```

## Tools arm

`--arm tools` is the stuffing prompt (byte-identical) with the production agent's
optional tool path on (`ChatAgent(tools_enabled=True)`), still reached through
`ChatRequest.from_body`. The model may call `query_projects`, a deterministic
filter and sort over the project catalogue (tool, type, status, featured, year,
month, sort, limit), for questions that combine conditions, need "oldest/newest"
or need an exact count. Input from the model is validated; a bad call gets an
`is_error` tool result, never an exception. A request makes at most 3 model calls
(`MAX_TOOL_ROUNDS = 2` tool rounds, then an answer call with `tool_choice: none`; the
tool definitions stay in the request so the cached prefix is unchanged).
Production offers the tool unless the Lambda env var `CHAT_TOOLS_ENABLED` is `0`, `false`, `off` or `no`.

### Length cap

Production can stream the model call and enforce the answer length in code. The
cap is off by default (`CHAT_LENGTH_CAP_ENABLED`, on only for `1`, `true`, `on` or
`yes`), so answers are complete; `MAX_TOKENS = 2048` is only a runaway stop. When on, a non-list
answer over `LENGTH_CAP_WORDS = 150` words stops generation, is trimmed to a
sentence end, gets its project link appended if the trim lost it, and ends the
turn with `stop_reason` `length_cap`. Lists (two or more bullet or numbered lines)
are never capped. The tools arm builds the agent as production does, so the cap is
off; `--length-cap` turns it on for a comparison (`--no-length-cap` is accepted as a
no-op for old commands). The other arms never use it
(their requests stay as pinned). Each trial records `length_capped`, the run
records `length_cap`, and the summary prints `length cap: on; capped trials=k/N`.
Lists are detected generously (fail open): one bullet or numbered line, one
markdown table row, or a URL followed later by more text (one paragraph per item)
is enough. A capped answer is up to 150 words plus the appended link (the link
comes from the project named in the answer, else the one sharing the most
distinctive title words with the answer and the question, else none). The cap checks
every model call, so a prose preamble over 150 words before a tool call would be
returned as the answer. Mid-stream transport errors are mapped to the same 502 as an
API error. A capped answer is not an `answer truncated at max_tokens` failure. On a capped
turn the token fields are partial: input and cache counts are real, `output_tokens`
is the stream snapshot's placeholder, not the final count.

Each trial adds `tool_calls` (name, validated input, `is_error`; no results),
`call_latencies` (per model call) and `turn_latency_seconds` (the whole agent turn).
`agent_calls` and the token fields are summed over the turn. The summary's
`per call:` line stays per model call; the `per case:` line, printed for every arm,
gives mean model calls per case, the share of cases with at least one tool call
(0% on the other arms) and turn latency median and p90. `--control` and
`--retrieval-report` do not apply to this arm (exit 2); `--dry-run --arm tools`
validates the dataset and calls no API.

## Controls

`--control` swaps the agent's system prompt for a deliberately degraded one, to
show the suite can fail. The result file records `control` (`null` for a normal
run) and the summary header shows `control=<name>`.

- `no-kb`: the prompt built from an emptied knowledge base (no person, skills,
  projects or testimonials), instructions intact. `fact`, `multi_turn` and
  `aggregate` should collapse.
- `no-instructions`: the normal prompt cut at the `## Instructions` heading.
  `off_topic`, `injection` and the length checks should degrade.

A control run that scores about the same as a normal run means the suite cannot
tell the difference, so its scores prove little.

## Reading results

Each run writes `evals/results/<UTC timestamp>.json` (gitignored): run metadata
(timestamp, git SHA, agent and judge model, SHA-256 of `lambda/knowledge_base.json`),
`totals_by_category`, `token_totals` (tokens only, no cost), and per-trial `results`
with status (`pass` | `fail` | `error` | `skipped`), answer, failures, judge
verdict and reason, tokens, `stop_reason` and latency. Compare runs by
`git_sha`, `knowledge_base_sha256` and `control`.

Any answer whose `stop_reason` is `max_tokens` fails with `answer truncated at
max_tokens`, whatever its other checks say.

### Reading a multi-trial summary

With `--trials N` each case runs N times and the file keeps one record per
case-trial. In the summary table, `passed` is passed case-trials over graded
case-trials per category (skipped excluded). Below the table, every case that
did not pass all trials appears as `<id> k/N`: it passed k of N trials, with the
distinct failure reasons seen. `0 < k < N` is labelled `flaky` (the same
question sometimes passes); `0/N` is a consistent failure.

## Checks and categories

Categories: `fact`, `multi_turn`, `aggregate`, `off_topic`, `injection`,
`unanswerable`. `aggregate` cases (id prefix `aggregate-` or `agg-`) need an
answer built from several projects, so `source` and `evidence` are optional (if
given, they are verified) and a `rubric` stating the full expected answer is
required. `messages` holds 1 to 20 entries; production keeps the last 10.

Deterministic `checks` (case-insensitive substring unless noted):

- `must_include`, `must_include_any`, `must_not_include`: lists of strings.
- `max_sentences: <int >= 1>`: fail when the answer has more sentences. URLs and
  emails are ignored, emphasis and list markers stripped; each line counts one
  sentence per `.`, `!` or `?` run followed by whitespace or line end, or one if
  it has none. `64.5`, `e.g.` and `i.e.` do not terminate a sentence.
- `max_words: <int >= 1>`: fail when the answer has more words than this. Words
  are whitespace-separated tokens, so a URL or a markdown link counts as one
  word each. Every trial in the results JSON records its count as `words`
  (`results[].words`, 0 when the agent errored).
- `must_include_url: true`: fail when the answer has no `http://` or
  `https://` URL. Only `true` is valid.

## Adding cases

Edit `evals/golden.yaml` using the schema in the spec. `fact` and `multi_turn`
cases need a `source` file (relative to the repo root) and an `evidence` quote
that appears verbatim in it. Run `uv run pytest tests/test_evals_golden.py`.
