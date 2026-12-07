# Chat agent: project-query tool (2026-12-06)

Step 6 of the chat practice roadmap, first half. After the Project Index, the remaining aggregate failures were questions that combine two lookups or need an ordering ("oldest featured project"). An index line answers one lookup; it does not make the model join two.

## Change

- `query_projects`: filters projects by tool, type, status, featured, year and month, then sorts and counts in code. Tool matching reuses the Technology Index matcher.
- `ChatAgent(tools_enabled=True)` offers it and loops for at most three model calls per turn; the last call may not call tools. Model-supplied input is validated, and errors go back to the model as tool results, never as exceptions.
- On by default in production after this measurement; `CHAT_TOOLS_ENABLED=0` turns it off. `ChatAgent` itself defaults to off, and with it off the outgoing request is pinned byte-identical to before.
- Evals: `--arm tools`, with model calls, tool calls and whole-turn latency recorded per case.

## Measurement

Scored on `evals/heldout3.yaml`: 40 new cases, 12 needing two or more conditions or an ordering, written without access to past results. A second reader confirmed all 18 aggregate answer sets three ways and found 15 brittle checks, which were fixed before scoring. 3 trials, 120 case-trials per run.

| Run        | Overall | Combined (36) | Single lookup (18) | Fact (30) | Multi-turn (24) |
| ---------- | ------- | ------------- | ------------------ | --------- | --------------- |
| stuffing 1 | 91      | 22            | 18                 | 24        | 15              |
| stuffing 2 | 86      | 19            | 18                 | 22        | 15              |
| tools 1    | 108     | 31            | 18                 | 26        | 21              |
| tools 2    | 104     | 31            | 18                 | 25        | 18              |

- Bar set before the runs: beat stuffing by more than the stuffing-to-stuffing gap (5), with no regression on golden. Tools clear it: the worst tools run is 13 above the best stuffing run.
- Golden with tools: 187 of 198 (stuffing: 188 to 190), inside the noise floor.
- The model called the tool on 30 of 36 combined case-trials, on 10 or 11 of 18 single lookups, on 3 of 24 multi-turn, and never on fact, unanswerable or off-topic cases. On golden it was used on 17 of 198 case-trials, all but two on aggregate questions.

## Overhead

| Mix                | Model calls per turn | Turn latency median / p90 | Approx. warm cost |
| ------------------ | -------------------- | ------------------------- | ----------------- |
| heldout3, stuffing | 1.00                 | 1.5 s / 2.0 to 2.1 s      | $0.0025           |
| heldout3, tools    | 1.36                 | 1.7 to 1.8 s / 2.7 s      | $0.0039           |
| golden, tools      | 1.09                 | 1.5 s / 2.6 s             | $0.0033           |

Costs use measured tokens at assumed Haiku 4.5 prices ($1 and $5 per million, cache reads at 0.1x). The tool definition adds about 680 tokens to the cached prefix. heldout3 is deliberately heavy on combined questions, so the golden mix is closer to real traffic.

## Still failing with the tool

- `agg-ho3-combo-earliest-guided`, 0 of 3 in both runs: six projects tie for earliest. The answers name too few of them. `limit` is the likely cause, since it cuts a tie without saying so; not confirmed from the transcripts.
- `agg-ho3-combo-independent-2025-pytest`, 2 of 3: one answer adds a project that does not use pytest.
- Multi-turn follow-ups that need a combination: the tool was used on only 3 of 24.
- Single-fact answers that omit the link, as before.

Fixing these would spend heldout3 as a scoring set.
