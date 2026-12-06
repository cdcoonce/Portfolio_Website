## As built

- The judge verdict uses structured output (`output_config.format` with a JSON schema), because the default judge model rejects a forced tool call.
- A fifth status, `skipped`, marks rubric-only cases under `--no-judge`. They make no agent call and are excluded from the pass rate.
- Case ids use short category prefixes: `fact-`, `multi-`, `offtopic-`, `inject-`, `unans-`.
- `evals/credentials.py` resolves the API key from `ANTHROPIC_API_KEY`, then from the macOS Keychain item `portfolio-evals-anthropic`.
- Judge tokens are reported separately from agent tokens.

## Baseline (2026-12-06)

42 of 42 cases passed on `claude-haiku-4-5-20251001`, judged by `claude-sonnet-5-5`, one trial. About 17,400 input tokens per question. The set is at its ceiling: it guards against regressions but cannot yet show an improvement, and no degraded-prompt control has been run.
