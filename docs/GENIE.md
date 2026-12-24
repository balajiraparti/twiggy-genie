# Using Genie locally

Use the [setup guide](../README.md#try-genie-in-a-terminal) and a synthetic evaluator account. Leave both feature switches off on public hosts. Anyone who can issue a test token can consume configured model quota. Auth0, per-user spending limits and live dashboard integration remain release work.

## Follow a request through the graph

1. FastAPI verifies the evaluator, conversation and turn ID. It replays completed turns before starting new work. A fresh text request emits a short greeting on the event stream. JSON clients receive a single final result.
2. The [hydrate node](../backend/genie/graph.py) loads up to six prior user and assistant pairs, matching food preferences and the two latest episodes in parallel. The prompt waits for these reads. LangGraph combines human and assistant messages through `messages: Annotated[list[AnyMessage], add_messages]`. Stable role and turn IDs deduplicate messages. Postgres remains the durable transcript. Starting a new chat, changing profile revision or reaching 30 minutes idle resets the working context. Starting a new search resets the selections and filters.
3. The [planner](../backend/genie/providers.py) proposes a typed intent and arguments. For “Could you put one D0452 in my basket?” the expected proposal is `{"intent":"edit","operation":"add","dish_id":"D0452","quantity":1}`. The graph checks references and reads the current cart. The MCP service enforces version, eligibility and budget. For ambiguous input the planner can return a short clarification question. A previous cart request returns up to five recorded cart snapshots across the diner's chats. These snapshots can include the same cart at different times.
4. Structured actions and exact decision replies skip the planner. A natural-language request for review uses the model to recognize intent. Actual preview, confirmation, placement and cancellation always run in application code. A model cannot return a placement or approval intent. Keep checkout terms and signals of success tied to commerce responses.
5. The [turn store](../backend/genie/store.py) commits output, activity, state and any background jobs together. Learning may still be running when another message arrives. A saved-preferences response can include `pending: true`.

## Providers and outages

Groq openai/gpt-oss-120b, Google gemini-3.1-flash-lite with medium thinking, then OpenRouter openrouter/free handle planning and learning. Configure GENIE_PROVIDERS in order. Each attempt has a 15-second deadline. Missing keys, timeouts, invalid plans and HTTP errors advance to the next provider. An empty list disables calls. If every provider fails, Genie returns kind `unavailable` for ordinary text and never queues a commerce action.

Send an action instead of a message to bypass models, for example `{"type":"edit","operation":"add","dish_id":"D0452","quantity":1}`. Other types include cart, cart_history, preview, history, track and cancel. Track and cancel accept an optional order_id. Cancellation still requires a fresh confirmation. The terminal supports /cart, /preview, /track, /cancel and /history-orders. Use the API for structured edits.

**Use synthetic data only.** Configured providers may receive up to 800 characters of current input, bounded message history, food filters and names, cart quantities, preferences, and dated summaries including restaurant names and totals. Heuristic redaction can miss personal details. Credentials and private approval IDs stay outside prompts. For a specific order ID use a structured action since privacy filtering can suppress long identifiers. Provider calls, including background work, may consume quota.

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

Request text/event-stream in Accept for greeting, retrieval, decision, model, tool_started, tool_finished, timing and final done frames. Activity also records learning results. Use the last trace_seq to poll for updates after done. Activity records observable outcomes and durations. The final text arrives with done. Disconnecting does not cancel the task. GET /api/conversations/{cid}/turns/{tid} restores status and output. POST the same URL with /stop appended to request a stop before the next tool dispatch. Already dispatched operations can finish. After a crash a new turn can expire a five-minute running claim.

GET /api/conversations accepts offset and limit. GET /api/conversations/{cid} accepts after using the last seq. Append /activity and use the last trace_seq to page through completed activity. Page sizes range from 1 to 100. DELETE /api/conversations/{cid}?confirmed=true removes linked history, facts and episodes. Running or unresolved operations can block deletion. Cart and receipts survive.

## Memory controls

- Working state persists in Postgres across requests. A new conversation resets references. After 30 minutes idle or a profile revision change the next turn resets the working context. A fresh evaluator token creates a different diner.
- GET /api/memory shows settings, facts and up to 50 recent episodes. New accounts start enabled. Existing settings stay as they were. PUT /api/memory with {"enabled":false} pauses personalization and true resumes it. Disabling stops personalization and retains existing records for inspection. Say “remember I like mild food for dinner” to save or correct a preference. Use “ignore preferences” during discovery to skip ranking.
- [Semantic recall](../backend/genie/memory.py) uses 24 hand-defined food concepts and synonyms. Equivalent expressions outside that vocabulary may be missed. Supabase uses exact pgvector cosine distance. Plain Postgres uses Python cosine. A failed vector query falls back to lexical matches. At most three scoped facts rank already eligible listings. Saved likes cannot authorize purchases or override restrictions.
- “Past decisions” reads two recent dated summaries. The transaction records declines, empty results, placements and cancellations. A background LLM selects verified events to add to the timeline. The commerce ledger remains authoritative. Preferences expire after 180 days, episodes after 30 days and activity after seven days. Cleanup runs on subsequent turns or memory reads. Chat history persists until deletion.
- DELETE /api/memory?confirmed=true clears saved facts and episodes. Add &attribute=spice&scope=dinner to remove just one fact. Deleting memory leaves original messages in history. Delete the originating chat separately to remove those messages.

## How automatic learning works

The [queue migration](../backend/genie/jobs.sql) stores turn references, generation, due time and attempts. The [workers](../backend/genie/learning.py) use separate lanes for taste extraction and episode or order work. Each takes a short lease. Work can resume after a restart. No database connection stays open during an LLM call.

- A personal preference statement or a planner signal in a mixed request triggers a separate extraction call. The model can resolve references to the preceding dish. It returns up to three allowed food concepts. A newer correction wins for the same meal and attribute. One-off requests, guests, negation and sensitive details should produce no preference. This classification can make mistakes. The current vocabulary covers positive tastes. Use deletion for a former preference.
- The episode model selects up to three indexes from a list of actual actions. The worker appends only the corresponding labels in time order. Unknown labels and invented amounts cannot enter the summary. The original dated outcome remains available if enrichment fails.
- After simulated delivery, a job checks for repeated dishes or cuisines across at least two distinct personal, fulfilled Genie orders within 30 days. Cancelled orders and orders marked shared are excluded. The model can add an evidenced preference without overwriting an existing one. Direct API purchases outside chat do not supply this evidence.
- Before publishing, workers recheck the lease, source, owner and settings generation under lock. Deleting a chat cascades to its jobs. Disabling or erasing memory invalidates pending work. Clearing saved preferences leaves the original conversation intact.
- For trade-offs and reproduction steps see [the benchmark](GENIE_BENCHMARK.md).

## Verification

Run these from the repository root with the backend environment active.

- `python -m pytest backend/tests -q` uses TEST_DATABASE_URL on a disposable local Postgres server. The [agent tests](../backend/tests/test_genie.py) simulate model failures while exercising the real graph, MCP and database.
- `python -m backend.genie.providers` sends a synthetic request to each configured provider. A successful response only establishes availability at that moment.
- `python -m backend.genie.smoke` targets local port 8000. It creates a synthetic diner, checks cross-chat ranking and all eight tools, places and cancels a simulated order, then deletes both chats. The evaluator account and cancelled receipt remain. Check the printed provider outcomes separately since the local parser can also complete the journey.
