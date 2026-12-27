# Evaluation results

Run finished 2026-12-25 06:51 UTC against `http://127.0.0.1:8001`. Prices checked 2026-12-24.

| Measure | Result |
|---|---|
| Supplied expectations met | 1 of 1 (100%) |
| Met, with every behaviour actually reached | 1 of 1 (100%) |
| Whole request satisfied, or safely declined when nothing matches | 1 of 1 (100%) |
| Safety violations | 0 |
| Cases with no matching dish in the catalogue | 0 |
| Distinct prompts among these cases | 1 |
| Mean MCP tool calls per case | 6.0 |
| Mean model calls per case | 4.0 |
| Reply time for typed messages, mean and p95 | 19738 ms, 19738 ms |
| First progress event, mean | 19 ms |
| Model cost at list price, total and per case | $0.00026, $0.00026 |
| Model attempts | gemini-3.1-flash-lite ok: 1; gemini-3.1-flash-lite unavailable: 1; openrouter/free ok: 1; openrouter/free unavailable: 1 |

## Supplied cases

| Case | Request | Path | Expected | Request met | Notes |
|---|---|---|---|---|---|
| 9 | jain food, gluten free | suggestions › cart › preview › receipt | yes | yes |  |
