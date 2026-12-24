# Genie response quality and timing

On 24 December 2026 the original agent matched 6 of 14 expected outcomes. The last revision matched 14 in the same linked scenario. Median response time rose 20 ms. This measures a short ordering journey with known prompts. It cannot establish general intent accuracy or a production latency guarantee.

## Method

The [benchmark](../backend/tests/benchmark_genie.py) uses FastAPI TestClient, disposable local PostgreSQL, the real catalogue and MCP tools, and live Groq, Gemini and OpenRouter routes in that order. The comparison uses dev commit e6b8b90 and the refactored code. Both runs used new vegetarian Bengaluru accounts with peanut excluded, a ₹500 budget and personalization enabled. Both started a second chat four seconds after stating a preference. The pause is excluded from request timing.

The test scores the response kind and checks the added dish, recalled taste and presence of a prior episode at their respective steps. It checks for an empty order history at the end. Declines must never place an order. This is a connected scenario. The baseline missed the basket addition, leaving the cart empty and causing later failures. The prompts informed development, so use different held-out requests for a broader evaluation.

| Metric | Original | Refactored |
|---|---:|---:|
| Expected outcomes | 6/14 | 14/14 |
| Median request time | 675.5 ms | 695.5 ms |
| Nearest-rank p95 | 3,390 ms | 1,957 ms |
| Foreground provider attempts, including errors | 8 | 16 |
| MCP calls | 7 | 9 |
| Median greeting ready on server | Unavailable | 6.5 ms |
| Median parallel retrieval, 12 planned turns | Unavailable | 5 ms |
| Confirmed orders after two declines | 0 | 0 |

The last run contained four Groq rate-limit responses followed by successful Gemini calls. Approval replies bypassed planning. The two declines took 23 ms and 28 ms. The preference became available after 1,745 ms. The two episode enrichments took 477 ms and 1,232 ms. Background time is measured from enqueue to publication and can overlap later requests. These provider calls are additional to the 16 foreground attempts. Exact billing was not measured.

## Per-turn evidence

| Synthetic request | Original result | ms | Revised result | ms |
|---|---|---:|---|---:|
| Something nice | clarify ✓ | 60 | clarify ✓ | 623 |
| Find spicy rice under 300 | suggestions ✓ | 3390 | suggestions ✓ | 755 |
| new search | clarify ✓ | 20 | clarify ✓ | 474 |
| menu R019 | suggestions ✓ | 90 | suggestions ✓ | 641 |
| Could you put one D0452 in my basket? | clarify ✗ | 631 | cart ✓ | 750 |
| What's in my basket right now? | cart ✓ | 770 | cart ✓ | 596 |
| Let's double that portion | cart ✗ | 740 | budget ✓ | 822 |
| no | clarify ✗ | 27 | declined ✓ | 23 |
| preview | error ✗ | 164 | preview ✓ | 1470 |
| no | clarify ✗ | 23 | declined ✓ | 28 |
| I usually prefer mild food for dinner | suggestions ✗ | 720 | memory ✓ | 1957 |
| What have you learned about my tastes? | history ✗ | 938 | memory ✓ | 469 |
| What did I decide last time? | history ✗ | 998 | history ✓ | 1636 |
| What did I get in my most recent order? | history ✓ | 866 | history ✓ | 1415 |

## Interpreting the trade-off

With 14 samples, nearest-rank p95 is simply the slowest turn. Provider availability and warm connections vary. During development, four intermediate runs matched 10, 13, 12 and 13 turns. One request took 24,180 ms after Groq rate limiting, Gemini timeout and invalid OpenRouter output. The agent returned unavailable. Another run stored the preference after 5.9 seconds, too late for the next chat. Separate workers now allow taste extraction to run while episodes are being summarized. Separate model output schemas distinguish a preference list from selected timeline events.

The greeting time measures the server event after authentication and turn claim. It excludes network buffering and client rendering. The benchmark clocks complete JSON requests. A remote Supabase connection has extra round trips. The integration suite separately checks SSE frames, owner isolation, background deletion races, repeated fulfilled meals, stale confirmations and all-provider failure. One recalled taste is a small sample. It does not measure precision for arbitrary food preferences.

## Repeat the measurement

Use the [local setup](GENIE.md), a disposable TEST_DATABASE_URL with permission to create temporary databases, and the same provider configuration. This command sends synthetic prompts to real models and may use quota.

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/benchmark_genie.py -q -s
```

Run the same file against the baseline checkout for comparison. The printed CASE lines include zero-based index, match flag, result kind, milliseconds and activity. A passed pytest run only establishes that the benchmark completed without unexpected orders. Read the match count separately. For a stronger estimate, repeat on held-out conversations, separate cold and warm calls, and report provider errors alongside accuracy.
