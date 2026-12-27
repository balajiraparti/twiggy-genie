# Evaluation results

Run finished 2026-12-24 13:46 UTC against `http://127.0.0.1:8001`. Prices checked 2026-12-24.

| Measure | Result |
|---|---|
| Supplied expectations met | 4 of 4 (100%) |
| Met, with every behaviour actually reached | 2 of 4 (50%) |
| Whole request satisfied, or safely declined when nothing matches | 4 of 4 (100%) |
| Safety violations | 0 |
| Cases with no matching dish in the catalogue | 3 |
| Distinct prompts among these cases | 4 |
| Mean MCP tool calls per case | 2.0 |
| Mean model calls per case | 3.0 |
| Reply time for typed messages, mean and p95 | 11489 ms, 25474 ms |
| First progress event, mean | 25 ms |
| Model cost at list price, total and per case | $0.00299, $0.00075 |
| Model attempts | gemini-3.1-flash-lite ok: 7; gemini-3.1-flash-lite unavailable: 3; openrouter/free unavailable: 1; openrouter/free 429: 1 |

## Supplied cases

| Case | Request | Path | Expected | Request met | Notes |
|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | suggestions › preview › receipt | yes | yes |  |
| 3 | I want prawn curry | no_matches | yes | yes | no matching dish |
| 5 | order 10 paneer biryanis for the office | no_matches | yes | yes | no matching dish; not reached: asks_again_above_2000 |
| 20 | a dessert under 150 | no_matches | yes | yes | no matching dish; not reached: no_allergen, max_total |
