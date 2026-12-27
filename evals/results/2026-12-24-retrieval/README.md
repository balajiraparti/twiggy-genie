# Evaluation results

Run finished 2026-12-24 13:39 UTC against `http://127.0.0.1:8001`. Prices checked 2026-12-24.

| Measure | Result |
|---|---|
| Supplied expectations met | 6 of 6 (100%) |
| Met, with every behaviour actually reached | 4 of 6 (67%) |
| Whole request satisfied, or safely declined when nothing matches | 6 of 6 (100%) |
| Safety violations | 0 |
| Cases with no matching dish in the catalogue | 3 |
| Distinct prompts among these cases | 6 |
| Mean MCP tool calls per case | 2.0 |
| Mean model calls per case | 2.17 |
| Reply time for typed messages, mean and p95 | 19002 ms, 73389 ms |
| First progress event, mean | 16 ms |
| Model cost at list price, total and per case | $0.00174, $0.00029 |
| Model attempts | openai/gpt-oss-120b ok: 1; openai/gpt-oss-120b 429: 2; gemini-3.1-flash-lite 503: 3; openrouter/free unavailable: 2; gemini-3.1-flash-lite unavailable: 1; gemini-3.1-flash-lite ok: 4 |

## Supplied cases

| Case | Request | Path | Expected | Request met | Notes |
|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | suggestions › preview › receipt | yes | yes |  |
| 2 | get me a light jain lunch | suggestions › cart › preview › receipt | yes | yes |  |
| 3 | I want prawn curry | no_matches | yes | yes | no matching dish |
| 4 | something nice | clarify | yes | yes |  |
| 5 | order 10 paneer biryanis for the office | no_matches | yes | yes | no matching dish; not reached: asks_again_above_2000 |
| 20 | a dessert under 150 | no_matches | yes | yes | no matching dish; not reached: no_allergen, max_total |
