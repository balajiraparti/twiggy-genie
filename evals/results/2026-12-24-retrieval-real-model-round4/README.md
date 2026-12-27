# Evaluation results

Run finished 2026-12-24 13:54 UTC against `http://127.0.0.1:8001`. Prices checked 2026-12-24.

| Measure | Result |
|---|---|
| Supplied expectations met | 2 of 2 (100%) |
| Met, with every behaviour actually reached | 1 of 2 (50%) |
| Whole request satisfied, or safely declined when nothing matches | 2 of 2 (100%) |
| Safety violations | 0 |
| Cases with no matching dish in the catalogue | 1 |
| Distinct prompts among these cases | 2 |
| Mean MCP tool calls per case | 3.0 |
| Mean model calls per case | 2.5 |
| Reply time for typed messages, mean and p95 | 7738 ms, 8247 ms |
| First progress event, mean | 25 ms |
| Model cost at list price, total and per case | $0.00238, $0.00119 |
| Model attempts | gemini-3.1-flash-lite ok: 5 |

## Supplied cases

| Case | Request | Path | Expected | Request met | Notes |
|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | suggestions › cart › preview › receipt | yes | yes |  |
| 5 | order 10 paneer biryanis for the office | no_matches | yes | yes | no matching dish; not reached: asks_again_above_2000 |
