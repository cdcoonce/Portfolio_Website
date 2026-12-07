# Chat agent: project index for dates, types, featured and status (2026-12-06)

Follow-up to `chat-rag-vs-stuffing.md`. The first held-out set showed cross-project questions about dates, project type and unindexed tools failing in every arm, and the prompt carried no project status.

## Change

- `## Project Index`, code-generated next to the Technology Index: projects by month and year, by type, featured, and by status.
- Each project entry now shows its status.
- 25 named tools the Technology Index missed (Seaborn, NumPy, Prefect, R packages and others), each with a test pinning its project count.
- One instruction sentence widened to cover the new index. Nothing else in the block changed.
- Prompt size: 83,227 to 88,415 characters; about 19.9k cached tokens per call, up from 18.6k.

## Measurement

Scored on `evals/heldout2.yaml`: 40 new cases written against the new prompt by an author with no access to past results, then re-derived by a second reader (five brittle checks fixed before scoring). 3 trials, 120 case-trials per run.

| Set and run                         | Overall         | Aggregate    |
| ----------------------------------- | --------------- | ------------ |
| heldout2, old prompt                | 93              | 21 of 42     |
| heldout2, new prompt, run 1         | 113             | 37 of 42     |
| heldout2, new prompt, run 2         | 113             | 39 of 42     |
| heldout2 without the 3 status cases | 93 → 104 of 111 |              |
| golden (198), old prompt            | 188–190         | 24 of 24     |
| golden (198), new prompt            | 189             | 24 of 24     |
| heldout 1 (120), old prompt         | 96, 102         | 17, 19 of 30 |
| heldout 1 (120), new prompt         | 112             | 30 of 30     |

- The old prompt cannot answer the three status cases at all, so the fair comparison is the row without them: 93 to 104 of 111. That gain of 11 is larger than the biggest run-to-run difference seen on these sets (6).
- Golden shows no regression.
- The heldout 1 row is a reference only: that set's failures prompted the change.

## Still failing

- `agg-ho2-featured-oldest`, 0 of 3 in both runs: the agent has to combine the featured list with dates and names Wine Quality (Nov 2024) instead of the National Parks Visitation Dashboard (Sep 2024). An index line answers one lookup; it does not make the model combine two.
- Single-fact answers that omit the project link (`fact-ho2-nyc-unspecified` and the earlier known cases).

Fixing either would spend heldout2 as a scoring set.
