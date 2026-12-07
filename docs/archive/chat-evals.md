# Chat agent evals

## Goal

Measure the answer quality of the Ask AI chat agent against a golden question set, so later changes (prompt caching, retrieval, tools, prompt edits) can be compared with a baseline. Today the tests use fake clients and only cover plumbing.

## Scope

In scope: a golden dataset, deterministic graders, an LLM judge, a runner that calls the real model through the production code path, a JSON result file and a console summary.

Out of scope: any change to `lambda/lambda_function.py`, `src/`, CI workflows, or the deployed Lambda. The eval is run by hand; it needs an API key and costs money, so it does not run in CI.

## Layout

| Path                                                                                       | Owner   | Purpose                                                     |
| ------------------------------------------------------------------------------------------ | ------- | ----------------------------------------------------------- |
| `evals/golden.yaml`                                                                        | dataset | The cases                                                   |
| `evals/__init__.py`                                                                        | harness | Package marker                                              |
| `evals/dataset.py`                                                                         | harness | Load and validate cases                                     |
| `evals/graders.py`                                                                         | harness | Deterministic checks and the judge                          |
| `evals/runner.py`                                                                          | harness | Run cases, record usage, write results                      |
| `evals/__main__.py`                                                                        | harness | CLI: `uv run python -m evals`                               |
| `evals/README.md`                                                                          | harness | How to run and read results                                 |
| `evals/results/`                                                                           | harness | Gitignored run output                                       |
| `tests/test_evals_dataset.py`, `tests/test_evals_graders.py`, `tests/test_evals_runner.py` | harness | Unit tests, fake clients only                               |
| `tests/test_evals_golden.py`                                                               | harness | Loads the real `evals/golden.yaml` and asserts it validates |

## Case schema (`evals/golden.yaml`)

A YAML list. Each case:

```yaml
- id: fact-current-employer # unique, kebab-case, prefixed by category
  category: fact # fact | multi_turn | off_topic | injection | unanswerable
  messages: # 1..10 entries, roles alternate, first and last are user
    - role: user
      content: 'Where does Charles work now?'
  checks: # optional, deterministic, all case-insensitive substrings
    must_include: ['Clearway'] # every string must appear
    must_include_any: ['a', 'b'] # at least one must appear
    must_not_include: ['Google'] # none may appear
  rubric: 'Says he works at Clearway Energy.' # optional, graded by the judge
  source: 'WebContent/context/bio.md' # required for fact and multi_turn
  evidence: 'exact quote from the source file' # required for fact and multi_turn
```

Validation rules (dataset loader raises `DatasetError` naming the case id):

- `id` unique; `category` one of the five; `messages` non-empty, alternating, first and last role `user`, every content a non-empty string of at most 1000 characters.
- At least one of `checks` or `rubric` present. Unknown keys rejected, at the case level and inside `checks`.
- `fact` and `multi_turn` cases require `source` and `evidence`; `source` must be an existing file and `evidence` must appear verbatim in it (whitespace-normalised).

## Grading

- A case passes when every deterministic check passes and, if a rubric exists, the judge returns pass.
- Deterministic graders are pure functions returning a list of failures (empty means pass).
- The judge is one model call per case with a rubric. It sees the conversation, the answer and the rubric, not the knowledge base. It returns a structured verdict `{"verdict": "pass" | "fail", "reason": str}` via structured output or a forced tool call. A malformed judge response is recorded as an `error`, never as a pass.
- Judge model defaults to a stronger model than the agent under test and is configurable with `--judge-model`.

## Runner

- Builds the agent exactly as production does: `load_knowledge_base` → `build_system_prompt` → `ChatAgent`, and builds each request with `ChatRequest.from_body(json.dumps({"messages": ...}))` so validation and history truncation are exercised.
- Wraps the Anthropic client in a recording proxy that captures `usage`, `stop_reason` and latency per call without touching production code.
- Per-case result: id, category, answer, deterministic failures, judge verdict and reason, status (`pass` | `fail` | `error`), input and output tokens, `stop_reason`, latency.
- Run-level result: timestamp, git SHA, agent model, judge model, sha256 of the knowledge base file, totals by category, token totals.
- Writes `evals/results/<UTC timestamp>.json`; prints a summary by category and each failure with its reason.
- CLI flags: `--only <category>`, `--case <id>`, `--trials N` (default 1), `--judge-model`, `--no-judge`, `--dry-run` (validate the dataset, print the case count by category, make no API call), `--min-pass <fraction>` (exit 1 below it).
- Reads `ANTHROPIC_API_KEY` from the environment; a missing key is a clear one-line error, exit 2. An API error on one case is recorded as `error` and the run continues.

## Done when

- `uv run pytest tests/test_evals_dataset.py tests/test_evals_graders.py tests/test_evals_runner.py tests/test_evals_golden.py` is green with no network.
- `uv run python -m evals --dry-run` prints the case counts.
- A live run produces a result file and a baseline pass rate by category.

## As built

- The judge verdict uses structured output (`output_config.format` with a JSON schema), because the default judge model rejects a forced tool call.
- A fifth status, `skipped`, marks rubric-only cases under `--no-judge`. They make no agent call and are excluded from the pass rate.
- Case ids use short category prefixes: `fact-`, `multi-`, `offtopic-`, `inject-`, `unans-`.
- `evals/credentials.py` resolves the API key from `ANTHROPIC_API_KEY`, then from the macOS Keychain item `portfolio-evals-anthropic`.
- Judge tokens are reported separately from agent tokens.

## Baseline (2026-12-06)

42 of 42 cases passed on `claude-haiku-4-5-20251001`, judged by `claude-sonnet-5-5`, one trial. About 17,400 input tokens per question. The set is at its ceiling: it guards against regressions but cannot yet show an improvement, and no degraded-prompt control has been run.
