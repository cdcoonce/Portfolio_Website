# Server-side length cap (2026-12-07)

The prompt change in `chat-answer-length.md` cut long answers by about a third but left
about a quarter of detail requests over the limit (175 to 450 words, up to 10 seconds).
This change enforces the limit in code for answers that are not lists.

## How it works

- With the cap on, each model call is made as a stream inside the Lambda. The visitor
  still receives one buffered JSON response.
- When an answer that is not list-shaped passes 150 words, the stream is closed, which
  stops generation and bounds the wait.
- The text is trimmed back to the last complete sentence within 150 words, without
  cutting inside a link, bold text or code.
- The model writes the project link last, so a stopped answer has lost it. The code
  appends the link of the project the answer is about: an exact title match first, then
  distinctive title words in the answer and the visitor's question, and only when one
  project clearly wins.
- A list line, a table row, or a link followed by further lines marks the answer as a
  list, and the cap leaves it alone. `MAX_TOKENS` still bounds those.
- `CHAT_LENGTH_CAP_ENABLED` (default on) turns it off. The log line gains `length_capped`.

## Results

Agent `claude-haiku-4-5-20251001`, project-query tool on, three trials per case.

|                               | Cap off     | Cap on (two runs)           |
| ----------------------------- | ----------- | --------------------------- |
| heldout4, of 108              | 80          | 102 and 99                  |
| Answers over 170 words        | 24          | 0 and 0                     |
| Answers stopped by the cap    | n/a         | 34 and 37                   |
| Latency p90 / max             | 6.2 / 9.5 s | 4.8 / 6.1 s and 5.1 / 5.9 s |
| Golden, of 198                | 195         | 197 (6 capped)              |
| heldout3 (combined questions) | n/a         | 102 of 120, none capped     |

## Limits

- The first live run exposed two design defects (lost links on more than half of capped
  answers; unbulleted lists cut mid-item). Both were fixed before the numbers above, and
  the link matcher's word list was tuned on those same stored answers: 33 right, 18 no
  pick, 0 wrong of 51, in-sample.
- A capped answer can be 150 words plus the appended link.
- `output_tokens` on a capped turn is the placeholder from the start of the stream, so
  logged and eval output-token totals undercount on capped turns.
- A prose preamble over 150 words before a tool call would be returned as the answer.
- A network failure in the middle of a stream is tested with a fake only.
- heldout4 has now been used to tune both the prompt and the cap.
