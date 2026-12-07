# Chat answer length (2026-12-07)

The Ask AI prompt already limited detailed answers to 150 words. The model ignored it:
on requests such as "in detail" or "deep dive", answers ran to several hundred words with
bold section titles, and one golden case hit the 1,024-token cap.

## Instrument

- `max_words` deterministic check and a per-answer `words` field in the eval results.
- `evals/heldout4.yaml`: 36 cases (14 project detail requests, 6 background detail
  requests, 6 "tell me more" follow-ups, 5 short lists, 5 short-answer controls). A second
  reader verified every case against the prompt the bot receives and fixed three defects
  before scoring. After the first baseline, the "must contain a link" check was dropped
  from the five project follow-ups, because the link is already in the earlier turn.

## Change

The length rule moved out of the middle of a long bullet into a closing `LENGTH LIMITS`
block: one paragraph of at most five sentences, about 100 and never more than 120 words;
one line per list item; no headings or bold; and the project link is never what gets cut.

A first version without the link rule made the model drop project links to save space
(golden fell to 180 of 198).

## Results

Agent `claude-haiku-4-5-20251001`, project-query tool on, three trials per case.

|                                     | Before      | After (two runs) |
| ----------------------------------- | ----------- | ---------------- |
| heldout4, of 108                    | 45          | 71 and 81        |
| Median words on long requests       | 221         | 142 and 143      |
| Long requests over 170 words, of 93 | 57          | 28 and 24        |
| Long requests over 250 words        | 29          | 4 and 7          |
| Long-request latency, median / p90  | 5.6 / 9.4 s | about 4 / 6 s    |
| Golden, of 198                      | 187         | 195              |

## Limits

- heldout4 was tuned on (two prompt versions), so its score is optimistic, and its
  run-to-run noise is about 10 cases. The golden result is the regression check.
- The prompt alone leaves about a quarter of long requests over 170 words, mostly at
  175 to 250.
- No server-side cap was added: a lower token limit would cut off long project lists.
- The judge token cap was raised from 512 to 1,024 after the judge truncated on up to
  seven cases per run. The runs above predate that change.
