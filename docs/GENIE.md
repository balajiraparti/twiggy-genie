# Using Genie locally

Use the [setup guide](../README.md#try-genie-in-a-terminal) and a synthetic evaluator account. Leave both feature switches off on public hosts. Anyone who can issue a test token can consume configured model quota. Auth0, per-user spending limits and live dashboard integration remain release work.

## Model routing

The [LangGraph workflow](../backend/genie/graph.py) routes explicit decisions, order requests, cart changes and memory commands before language interpretation. For discovery, [the planner](../backend/genie/providers.py) tries Groq openai/gpt-oss-120b, Google gemini-3.1-flash-lite with medium thinking, then OpenRouter openrouter/free. The last route picks from available free models. Use the comma-separated GENIE_PROVIDERS setting to change order or an empty value to disable external calls. Missing credentials, HTTP failures, timeouts and invalid plans advance to the next provider. Each attempt has a 15-second deadline. A limited local parser and clarifying questions remain available when all fail.

Only use fictional data. Providers may receive up to 800 characters of the current request after pattern-based redaction, prior filters and up to six compact outcomes with dish names. Redaction can miss personal information. Account credentials, protected review IDs, raw tool responses and receipt history stay out of prompts. Providers have no write authority. Check your own quota and billing before enabling keys.

## HTTP walkthrough

Use the same evaluator bearer on all routes. Start with POST /api/conversations and JSON {}. An optional request_id makes creation repeatable. Substitute the returned UUID for conversation_id in POST /api/chat.

```json
{"conversation_id":"00000000-0000-0000-0000-000000000001","turn_id":"turn-1","message":"Find spicy rice under 300"}
```

Send a new turn_id per message. Reuse the same ID and body after a lost response. Different content under that ID returns 409. One turn runs per owner across chats. A response contains kind, text, conversation_id, turn_id and status. Look for suggestions, dish, cart, preview or receipt according to kind. Handle FAILED, STOPPED and UNKNOWN explicitly even on HTTP 200.

1. Browse with “menu R019”, “more” or “new search”. Select “first” for details. “Add D0452”, “make it two”, “swap D0452 for D0451” and “remove D0451” use the live cart version. Budget exceptions and restaurant changes require separate decisions. A hard search cap can still block a change.
2. Send “preview”. Show every line, fees, total, destination summary, ETA and expiry. Wait for a fresh yes or no. A button can send the following action in place of message, using the current public review_ref and stage.

```json
{"conversation_id":"00000000-0000-0000-0000-000000000001","turn_id":"turn-4","action":{"type":"confirm","review_ref":"replace_with_current_reference","stage":"FIRST"}}
```

3. Above INR 2,000 a new SECOND preview needs another affirmative turn. A decline or intervening change ends the decision. Treat only a committed receipt as success. “Track order” and “cancel order” check the current status. Cancellation has its own prompt and expires 45 seconds after placement.
4. Other actions include decline with stage, accept_budget with amount, accept_replacement, decline_offer, confirm_cancel and decline_cancel with order_id. Each needs the current reference. Budget declines also carry amount. The private confirmation stays inside the server.

The [MCP adapter](../backend/genie/tools.py) discovers the authenticated tools through the official SDK and in-process Streamable HTTP. Search and menu supply current listings. Cart reads precede edits and preview. Only the consent handler places or cancels. Each turn may dispatch one write. Use GET /api/operations/{operation_ref} and current cart or orders to investigate an uncertain result before another action. A missing operation alone cannot establish failure.

## Streaming and recovery

Request text/event-stream in Accept for decision, model, tool_started, tool_finished and final done frames. Activity records observable outcomes and durations. The final text arrives with done. Disconnecting does not cancel the task. GET /api/conversations/{cid}/turns/{tid} restores status and output. POST the same URL with /stop appended to request a stop before the next tool dispatch. Already dispatched operations can finish. After a crash a new turn can expire a five-minute running claim.

GET /api/conversations accepts offset and limit. GET /api/conversations/{cid} accepts after using the last seq. Append /activity and use the last trace_seq to page through completed activity. Page sizes range from 1 to 100. DELETE /api/conversations/{cid}?confirmed=true removes linked history, facts and episodes. Running or unresolved operations can block deletion. Cart and receipts survive.

## Memory controls

- Working state persists in Postgres across requests. A new conversation resets references. After 30 minutes idle or a profile revision change the next turn resets the working context. A fresh evaluator token creates a different diner.
- GET /api/memory shows settings, facts and up to 50 recent episodes. PUT /api/memory with {"enabled":true} opts in. Disabling stops personalization and retains existing records for inspection. Say “remember I like mild food for dinner” to save or correct a preference. Use “ignore preferences” during discovery to skip ranking.
- [Semantic recall](../backend/genie/memory.py) uses 24 hand-defined food concepts and synonyms. Equivalent expressions outside that vocabulary may be missed. Supabase uses exact pgvector cosine distance. Plain Postgres uses Python cosine. A failed vector query falls back to lexical matches. At most three scoped facts rank already eligible listings. Saved likes cannot authorize purchases or override restrictions.
- “Past decisions” reads two recent dated summaries. Templates record declines, empty results, placements and cancellations. The commerce ledger remains authoritative. Preferences expire after 180 days, episodes after 30 days and activity after seven days. Cleanup runs on subsequent turns or memory reads. Chat history persists until deletion.
- DELETE /api/memory?confirmed=true clears saved facts and episodes. Add &attribute=spice&scope=dinner to remove just one fact. Deleting memory leaves original messages in history. Delete the originating chat separately to remove those messages.

## Verification

Run these from the repository root with the backend environment active.

- `python -m pytest backend/tests -q` uses TEST_DATABASE_URL on a disposable local Postgres server. The [agent tests](../backend/tests/test_genie.py) simulate model failures while exercising the real graph, MCP and database.
- `python -m backend.genie.providers` sends a synthetic request to each configured provider. A successful response only establishes availability at that moment.
- `python -m backend.genie.smoke` targets local port 8000. It creates a synthetic diner, checks cross-chat ranking and all eight tools, places and cancels a simulated order, then deletes both chats. The evaluator account and cancelled receipt remain. Check the printed provider outcomes separately since the local parser can also complete the journey.
