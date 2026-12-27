# Using Genie locally

Run [scripts/start.ps1](../README.md#start-the-app) for the web app, or use the [terminal](../README.md#try-genie-in-a-terminal). Anyone who can issue a test token can consume configured model quota. Per-user spending limits remain release work.

## Follow a request through the graph

1. FastAPI verifies the evaluator, conversation and turn ID. It replays completed turns before starting new work. A fresh text request emits a short greeting on the event stream. JSON clients receive a single final result.
2. The [hydrate node](../backend/genie/graph.py) restores conversation messages from the LangGraph Checkpointer (`MongoDBSaver` when `MONGODB_URI` is set, else `AsyncPostgresSaver`; `InMemorySaver` without a database) trimmed with `trim_messages` (`max_tokens=2000`, `count_tokens_approximately`) and strips aborted/refused messages via `RemoveMessage`. Concurrently, it searches owner-scoped semantic preferences and episodic memories in the LangGraph `BaseStore` ([memstore](../backend/genie/memstore.py): `AsyncPostgresStore` / `InMemoryStore`) using 384-d `sentence-transformers/all-MiniLM-L6-v2` embeddings on CPU. Starting a new chat, changing profile revision or reaching 30 minutes idle resets the checkpoint thread via `RemoveMessage(id=REMOVE_ALL_MESSAGES)`. Starting a new search clears only search/selection keys without erasing history or active `pending` read-only review state.
3. The [planner](../backend/genie/providers.py) proposes a typed intent and arguments. For “Could you put one D0452 in my basket?” the expected proposal is `{"intent":"edit","operation":"add","dish_id":"D0452","quantity":1}`. The graph checks references and reads the current cart. The MCP service enforces version, eligibility and budget. For ambiguous input the planner asks for one clarification. It knows the catalogue's dish names, so "something cheesy" or a typo still reaches the right search. `order_now` marks an explicit order: one clear match goes to the cart and straight to the review. `also` adds several dishes from one restaurant as a single change. `fresh` starts a different search and keeps diet, allergens, price and time. A previous cart request returns up to five recorded cart snapshots across the diner's chats. These snapshots can include the same cart at different times.
4. Structured actions and exact decision replies skip the planner. A natural-language request for review uses the model to recognize intent. Actual preview, confirmation, placement and cancellation always run in application code. A model cannot return a placement or approval intent. Keep checkout terms and signals of success tied to commerce responses.
5. [Voice](../backend/genie/voice.py) writes every reply as a full sentence from the tool result, then may ask a model to phrase it naturally in the diner's language. `problem` rejects wording with a number, price, dish or claim that the result does not contain, and the original sentence is sent instead. This takes at most 8 seconds. The closing question always comes from code, because it decides what "yes" means. Reviews, receipts, approvals, errors and refusals are never rephrased. Set `GENIE_NATURAL_REPLIES=false` to save the extra model call. Activity shows `wording` as natural or draft, with the reason.
6. The [turn store](../backend/genie/store.py) commits output, activity, state and any background jobs together. Learning may still be running when another message arrives. A saved-preferences response can include `pending: true`.

## Search, check and retry

The model turns a message into typed filters. Code does the rest, in [discovery.py](../backend/genie/discovery.py):

1. Check that the city sells this kind of food at all. If not, say so and ask what else. No substitute is shown.
2. If every such dish breaks the diet or an allergy, say which, and offer the nearest safe dish from the same cuisine.
3. Question a contradiction such as "spicy dessert".
4. If a restaurant is named that doesn't exist, is closed (switched off or outside its hours) or is in another city, say that.
5. Search through MCP and check each result again. Each search is a `search_step` event in Activity.

### Reason and act

The [graph](../backend/genie/graph.py) runs `orchestrator → action → verify → orchestrator`, with at most three searches per message:

- The orchestrator plans the message, or acts on the verifier's reason and searches again.
- The [verifier](../backend/genie/verification.py) checks every dish, cart, review and receipt against this turn's tool results. For a search it also checks diet, allergies, city, open restaurant, price, time, spice and food type in code.
- An empty search is sent back without the time limit, then without the remaining spice and price limits. Only sweets, when nobody asked for sweets, is sent back for a meal.
- One model call per round may judge whether the dishes suit the request, for example too spicy for a child. It answers from fixed choices, and code fills in only what the diner left open. The last round is not judged. If no model answers, the code checks stand alone.
- Diet and allergies are never loosened, and the verifier cannot change a cart or order. When Genie picks the dish itself, it is added only after the check. If a narrower search finds nothing, the earlier checked answer is given.

Activity shows each check as `verification`, with the round and the reason.

### Ranking

[ranking.py](../backend/genie/ranking.py) puts the three best-fitting dishes first. It sees only dishes that already passed every hard rule, one listing per dish, described by name, cuisine, type, usual taste and heat. Only those three reach the wording and judging models. The taste notes in `food.py` are general knowledge about each dish, not the kitchen's recipe, and are never used for safety.

`GENIE_RERANKER=true` turns on the local cross-encoder `BAAI/bge-reranker-v2-m3`. Download it beforehand (2.3 GB). It loads in the background after start. Measured on an i5-1135G7 with 7.8 GB of memory: 22 to 63 seconds to load, about 3.4 GB of memory, and 1 to 5 seconds per search. If it is off, still loading, slower than 6 seconds or broken, the usual order stands and taste words are matched by keyword. Keep it off on small hosts.

Food types (sweet, snack, meal, light) are classified by hand for the 46 dish names in [food.py](../backend/food.py), which also holds the BM25 keyword search and spelling corrections.

## Providers and outages

Screening has 9 seconds and planning 15 across all providers. A provider that times out or errors is rested for 30 seconds. When no model answers, [rules.py](../backend/genie/rules.py) reads clear search requests (dish, price, time, diet, allergens, spice) and vague cravings. It never changes a cart or order. If only the safety model is down, the local checks still apply and only searching and viewing are allowed.

Groq openai/gpt-oss-120b, Google gemini-3.1-flash-lite, OpenRouter openrouter/free, then NVIDIA nvidia/nemotron-3.5-super-vl-120b-a12b handle planning and learning. NVIDIA uses the same HTTP client as the others, so timeouts, fallback and output checks are shared. Configure GENIE_PROVIDERS in order. Each attempt has a 15-second deadline. Missing keys, timeouts, invalid plans and HTTP errors advance to the next provider. An empty list disables calls. If every provider fails, Genie returns kind `unavailable` for ordinary text and never queues a commerce action.

Send an action instead of a message to bypass models, for example `{"type":"edit","operation":"add","dish_id":"D0452","quantity":1}`. Other types include cart, cart_history, preview, history, track and cancel. Track and cancel accept an optional order_id. Cancellation still requires a fresh confirmation. The terminal supports /cart, /preview, /track, /cancel and /history-orders. Use the API for structured edits.

**Use synthetic data only.** Configured providers may receive up to 800 characters of current input, bounded message history, food filters and names, cart quantities, preferences, and dated summaries including restaurant names and totals. Heuristic redaction can miss personal details. Credentials and private approval IDs stay outside prompts. For a specific order ID use a structured action since privacy filtering can suppress long identifiers. Provider calls, including background work, may consume quota.

## HTTP walkthrough

Use the same evaluator bearer on all routes. Start with POST /api/conversations and JSON {}. An optional request_id makes creation repeatable. Substitute the returned UUID for conversation_id in POST /api/chat.

```json
{"conversation_id":"00000000-0000-0000-0000-000000000001","turn_id":"turn-1","message":"Find spicy rice under 300"}
```

Send a new turn_id per message. Reuse the same ID and body after a lost response. Different content under that ID returns 409. One turn runs per owner across chats. A response contains kind, text, conversation_id, turn_id and status. Look for suggestions, dish, cart, preview or receipt according to kind. Handle FAILED, STOPPED and UNKNOWN explicitly even on HTTP 200.

"Yes" answers only the question on screen. After an offer it adds the dish. After a cart change it opens the review. After a review it places the order. Casual replies such as "sure" settle the first two, but a review, a budget exception, a replaced cart or a cancellation needs a plain yes.

1. Browse with “menu R019”, “more” or “new search”. Select “first” for details. When nothing matches, Genie lifts one limit at a time in the order time, price, spice, dish, says which one it was and offers the closest dish. It never lifts diet or allergens. “Add D0452”, “make it two”, “swap D0452 for D0451” and “remove D0451” use the live cart version. Budget exceptions and restaurant changes require separate decisions. A hard search cap can still block a change.
2. Send “preview”. Show every line, fees, total, destination summary, ETA and expiry. Wait for a fresh yes or no. A button can send the following action in place of message, using the current public review_ref and stage.

```json
{"conversation_id":"00000000-0000-0000-0000-000000000001","turn_id":"turn-4","action":{"type":"confirm","review_ref":"replace_with_current_reference","stage":"FIRST"}}
```

3. Above INR 2,000 a new SECOND preview needs another affirmative turn. A decline or intervening change ends the decision. Treat only a committed receipt as success. “Track order” and “cancel order” check the current status. Cancellation has its own prompt and expires 45 seconds after placement.
4. Other actions include decline with stage, accept_budget with amount, accept_replacement, decline_offer, confirm_cancel and decline_cancel with order_id. Each needs the current reference. Budget declines also carry amount. The private confirmation stays inside the server.

The [MCP adapter](../backend/genie/tools.py) discovers the authenticated tools through the official SDK and in-process Streamable HTTP. Search and menu supply current listings. Cart reads precede edits and preview. Only the consent handler places or cancels. Each turn may make one change. A review may follow a cart change in the same turn, because it changes nothing. Use GET /api/operations/{operation_ref} and current cart or orders to investigate an uncertain result before another action. A missing operation alone cannot establish failure.

## Streaming and recovery

Request text/event-stream in Accept for greeting, retrieval, decision, model, tool_started, tool_finished, timing and final done frames. Activity also records learning results. Use the last trace_seq to poll for updates after done. Activity records observable outcomes and durations. The final text arrives with done. Disconnecting does not cancel the task. GET /api/conversations/{cid}/turns/{tid} restores status and output. POST the same URL with /stop appended to request a stop before the next tool dispatch. Already dispatched operations can finish. After a crash a new turn can expire a five-minute running claim.

GET /api/conversations accepts offset and limit. GET /api/conversations/{cid} accepts after using the last seq. Append /activity and use the last trace_seq to page through completed activity. Page sizes range from 1 to 100. DELETE /api/conversations/{cid}?confirmed=true removes linked history, facts and episodes. Running or unresolved operations can block deletion. Cart and receipts survive.

## Memory controls

- Working state persists in Postgres across requests via both `twiggy.conversations.state` and LangGraph checkpoints keyed server-side by `owner_id:conversation_id`, so each chat is its own thread. Pending checkout/budget/cancel prompts survive read-only turns (`cart`, `preferences`, `episodes`, `history`, `track`, `cart_history`).
- **Checkpoints in MongoDB.** With `MONGODB_URI` set, checkpoints go to database `MONGODB_DB` (default `twiggy_genie`), one write per turn, and expire after 30 quiet days. The chat's turns stay in Postgres and reseed an expired or new thread. Accounts, carts, orders, saved tastes and chat summaries stay in Postgres. If MongoDB can't be reached at startup, the service logs a warning and uses Postgres.
- **Budget.** The saved budget, or a lower limit given in chat, caps every recommendation, less what the cart already holds at that restaurant. A search never lifts it, and the verifier rejects any dish above it. Genie refuses a cart change that would pass it and shows the sum. It does not offer a one-time exception in chat.
- GET /api/memory shows settings, facts (including `polarity` and `statement`) and up to 50 recent episodes. New accounts and missing-row fallbacks default to `enabled: true`. PUT /api/memory with `{"enabled":false}` pauses personalization and `true` resumes it.
- [Semantic recall](../backend/genie/memstore.py) uses LangGraph `BaseStore` (`("users", owner_id, "preferences", scope)`) with 384-d CPU `sentence-transformers/all-MiniLM-L6-v2` embeddings (pgvector cosine when `vector` is installed, Python cosine over Postgres `store` rows or offline deterministic fallback otherwise), gated by cosine threshold `>= 0.35`. Distinct dishes/cuisines coexist without collision (`dish:masala_dosa`, `dish:paneer_tikka`), spice levels supersede within scope (`spice`), negative `dislike` polarity demotes matching dishes during ranking without excluding eligible items, and allergen/diet/budget terms are rejected from taste memory. Say `forget <item>` for hot-path deletion or `same again` for live MCP-checked reorder.
- [Episodic memory](../backend/genie/episodic.py) stores structured verified `EpisodeMemory` records (`("users", owner_id, "episodes")`, 30-day TTL) for orders, declines, cancellations, no-matches and `mismatch_resolved` safety/budget checks, indexed semantically alongside chronological recent outcomes. Anti-hallucination evidence validation rejects fabricated dish IDs, restaurant IDs or rupee amounts. Preferences expire after 180 days and activity traces after 7 days; no runtime procedural memory (`("agent", "procedural")`) is created.
- DELETE /api/memory?confirmed=true clears saved facts and episodes across SQL and `BaseStore` while bumping `generation`. DELETE /api/conversations/{cid}?confirmed=true deletes SQL history/episodes, `BaseStore` entries for that chat, and Checkpointer thread state.

## How automatic learning works

The [queue migration](../backend/genie/jobs.sql) stores turn references, generation, due time and attempts. The [workers](../backend/genie/learning.py) use separate lanes for taste extraction and episode or order work. Each takes a short lease. Work can resume after a restart. No database connection stays open during an LLM call.

- Every personal chat message is queued for the extraction model after the reply, and the model alone decides whether it holds a lasting taste. Commands about saved memory or history are skipped. The model can resolve references to the preceding dish. It returns up to three allowed food concepts. A newer correction wins for the same meal and attribute. Failed calls are retried after 5 seconds, 1, 5 and 30 minutes. Because each message costs one more model call, free daily quotas run out sooner.
- The episode model selects up to three indexes from a list of actual actions. The worker appends only the corresponding labels in time order. Unknown labels and invented amounts cannot enter the summary. The original dated outcome remains available if enrichment fails.
- After simulated delivery, a job checks for repeated dishes or cuisines across at least two distinct personal, fulfilled Genie orders within 30 days. Cancelled orders and orders marked shared are excluded. The model can add an evidenced preference without overwriting an existing one. Direct API purchases outside chat do not supply this evidence.
- Before publishing, workers recheck the lease, source, owner and settings generation under lock. Deleting a chat cascades to its jobs. Disabling or erasing memory invalidates pending work. Clearing saved preferences leaves the original conversation intact.
- [Chat summaries](../backend/genie/threads.py): a chat is summarized once the diner moves to another one, or after `GENIE_SUMMARY_IDLE_SECONDS` (600) of quiet. The summary is free model text of up to 500 characters. It is dropped if it fails the privacy and injection checks or cites a dish ID or price the chat did not contain. Summaries live in `BaseStore` (`("users", owner_id, "threads")`, 30 days), up to three are given to the planner as `past_chats`, and `GET /api/memory/chats` lists them. Erasing memory, forgetting a taste or deleting a chat removes them, and earlier messages are not summarized again.
- For trade-offs and reproduction steps see [the benchmark](GENIE_BENCHMARK.md).

## Verification

Run these from the repository root with the backend environment active.

- `python -m pytest backend/tests/test_dataset.py backend/tests/test_storage.py backend/tests/test_commerce.py backend/tests/test_mcp.py backend/tests/test_genie.py backend/tests/test_memory_architecture.py -v` uses `TEST_DATABASE_URL` on a disposable Postgres server and covers the 50 deterministic regression checks across dataset, commerce, MCP and LangGraph Checkpointer/`BaseStore` memory.
- `python -m backend.genie.providers` sends a synthetic request to each configured provider. A successful response only establishes availability at that moment.
- `python -m backend.genie.smoke` targets local port 8000. It creates a synthetic diner, checks cross-chat ranking and all eight tools, places and cancels a simulated order, then deletes both chats. The evaluator account and cancelled receipt remain. Check the printed provider outcomes separately since the local parser can also complete the journey.
