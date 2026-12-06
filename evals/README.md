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
```

Flags: `--only <category>`, `--case <id>`, `--trials N`, `--judge-model <id>`
(default `claude-sonnet-5-5`), `--no-judge`, `--dry-run`, `--min-pass <fraction>`.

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
judge sees the conversation, the answer and the rubric (not the knowledge base)
and replies with structured JSON; a malformed reply is an `error`, never a pass.
An API error on one case is an `error` and the run continues.

With `--no-judge`, rubrics are ignored and rubric-only cases are `skipped`
(excluded from the pass rate).

## Reading results

Each run writes `evals/results/<UTC timestamp>.json` (gitignored): run metadata
(timestamp, git SHA, agent and judge model, SHA-256 of `lambda/knowledge_base.json`),
`totals_by_category`, `token_totals` (tokens only, no cost), and per-trial `results`
with status (`pass` | `fail` | `error` | `skipped`), answer, failures, judge
verdict and reason, tokens, `stop_reason` and latency. Compare runs by
`git_sha` and `knowledge_base_sha256`.

## Adding cases

Edit `evals/golden.yaml` using the schema in the spec. `fact` and `multi_turn`
cases need a `source` file (relative to the repo root) and an `evidence` quote
that appears verbatim in it. Run `uv run pytest tests/test_evals_golden.py`.
