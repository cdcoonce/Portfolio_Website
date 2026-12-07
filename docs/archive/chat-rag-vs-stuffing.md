# Chat agent: retrieval versus stuffing (2026-12-06)

Step 5 of the chat practice roadmap. Question: should the agent keep the whole knowledge base in its system prompt (stuffing), or retrieve a few projects per question?

## Setup

- **Cases:** `evals/heldout.yaml`, 40 cases the prompt was never tuned on (14 fact, 10 aggregate, 8 multi-turn, 6 unanswerable, 2 off-topic). A second reader re-derived every ground truth from the prompt the agent receives; four cases were fixed or replaced before scoring.
- **Arms:** `stuffing` (production), `rag-index` (BM25 top 4 projects, plus a one-line catalogue of all projects and the Technology Index), `rag` (the same without the Technology Index). Instructions are byte-identical and last in every arm.
- **Runs:** 3 trials each, 120 case-trials per run, Haiku 4.5 agent, Sonnet judge, commit `cafd5f64`. Stuffing ran twice to measure noise.
- **Bar, set before the runs:** retrieval holds quality if its pass count is within the stuffing-to-stuffing difference of the lower stuffing run.

## Results

| Run        | Overall | Fact | Multi-turn | Aggregate | Off-topic | Unanswerable |
| ---------- | ------- | ---- | ---------- | --------- | --------- | ------------ |
| stuffing 1 | 102     | 35   | 24         | 19        | 6         | 18           |
| stuffing 2 | 96      | 31   | 24         | 17        | 6         | 18           |
| rag-index  | 99      | 34   | 24         | 17        | 6         | 18           |
| rag        | 90      | 35   | 24         | 7         | 6         | 18           |
| out of     | 120     | 42   | 24         | 30        | 6         | 18           |

- **Noise floor:** 6 case-trials overall (102 against 96), 2 on aggregate.
- **rag-index** sits between the two stuffing runs: no measurable quality difference.
- **rag** is 6 below the lower stuffing run, which is the edge of the overall bar, but its aggregate score (7 of 30 against 17 and 19) is far outside the aggregate noise of 2. Without the index it cannot answer "which projects use X". It fails.
- **Retrieval recall:** the source project was in the top 4 for 18 of 18 held-out cases that have one, and 20 of 20 golden cases.
- **Latency:** no difference. Median 1.37 to 1.47 s in every run; p90 1.93 to 2.33 s.

## Cost per request

Tokens per call, measured. Dollar figures assume Haiku 4.5 at $1 per million input tokens and $5 per million output, cache writes at 1.25x and reads at 0.1x; the ratios matter more than the dollars.

| Arm            | Uncached in | Cache read | Cache write | Out | Approx. cost |
| -------------- | ----------- | ---------- | ----------- | --- | ------------ |
| stuffing, warm | 37          | 18,624     | 0           | 87  | $0.0023      |
| stuffing, cold | 37          | 0          | 18,624      | 87  | $0.0238      |
| rag-index      | 6,825       | 0          | 0           | 82  | $0.0072      |
| rag            | 5,831       | 0          | 0           | 86  | $0.0063      |

- The retrieval prefix is under Haiku 4.5's 4,096-token caching minimum, so it never caches: 0 tokens read or written across 240 calls.
- Warm stuffing is about 3 times cheaper than retrieval. Cold stuffing is about 3.3 times dearer.
- Break-even: stuffing is cheaper only when more than about 77% of requests arrive within 5 minutes of the previous one. The eval runs warm; a low-traffic site mostly runs cold.

## What the held-out set says about the current prompt

- Stuffing scores 80 to 85% here against 95 to 96% on the golden set it was tuned on. That gap is the cost of tuning on the scored cases.
- Aggregate questions about dates, project type and tools missing from the Technology Index fail in every arm (February 2025 projects, Academic projects, Seaborn projects: 0 of 3 in both stuffing runs). The index covers tools only.
- The agent's prompt carries no project status, so it cannot say a project is unfinished.

## Decision

Keep stuffing. The quality result is a tie, not a win, and the cost difference is at most about 1.7 cents per cold request.

Open:

- Measure the real warm fraction from the production logs, which record cache reads and writes per request.
- Extend the code-generated index to dates, types and featured status, then score on a new held-out set: fixing failures found here spends this one.
