# Twiggy Genie memory pattern

**Current implementation · 24 December 2026.** [Genie v2](docs/GENIE.md) enables continuous learning by default (`enabled=true`) for new diners. Working memory uses LangGraph `AsyncPostgresSaver` / `InMemorySaver` checkpoints with `add_messages`, `trim_messages`, and `RemoveMessage`. Long-term semantic and episodic memory use LangGraph `BaseStore` (`AsyncPostgresStore` / `InMemoryStore`) backed by 384-d `sentence-transformers/all-MiniLM-L6-v2` embeddings with non-colliding preference keys, polarity-aware ranking, semantic episodic search + `"same again"` live MCP checks, and trace mismatch learning (procedural self-modification is excluded). The earlier proposal below is historical; see the [runtime guide](docs/GENIE.md).

## What should Genie remember?

A diner says “Remember that I like spicy rice dishes,” then orders something mild for a friend. Tomorrow, “something like my usual” can bring spicy rice higher in the results. “Make it two” in an empty conversation still needs a specific item. Yesterday’s “yes” cannot place today’s order.

Use **three kinds of memory and one independent source of transaction truth**. Begin with explicit working state and durable history. Add opt-in semantic recall behind a feature flag. Build episodes from recorded events before introducing LLM summaries. This follows the thread and cross-thread scopes in the [LangGraph memory guide](https://docs.langchain.com/oss/python/concepts/memory).

| Question | Read from | Scope and lifetime | Permitted effect |
|---|---|---|---|
| What does “it” mean? | Working state, recent safe messages, unresolved question and current selection | Owner + conversation, restored after reconnect | Resolve a unique reference or ask |
| What does this diner tend to like? | Semantic facts and their vectors | Opted-in owner across chats, until corrected, forgotten or expired | Rank eligible results and explain a suggestion |
| What happened at lunch last week? | Episodic summaries linked to turns and confirmed outcomes | Owner + event time, with source conversation | Explain prior choices or suggest a fresh lookup |
| What can I order now? Did it go through? | Profile, current menu, cart, review binding, operation ledger and orders | Authenticated owner, server version and time | Enforce constraints and establish actual outcomes |

**Product knowledge** comes from structured catalogue fields via MCP. Use restaurant and dish IDs. D0452 and D0455 share a name and price but differ in spice and prep. Retrieve both when appropriate, show names first, expand details and ask which listing the diner means. Never turn restaurant descriptions, agent suggestions, evaluation labels or tool output into a user's preferences. No history exists in the seed.

## Storage decision

Use [pgvector in Supabase Postgres](https://supabase.com/docs/guides/database/extensions/pgvector) as the first vector store. An embedding represents the meaning of a short approved preference. The structured fact remains readable and editable if vector search fails. Keep fact, vector, provenance and owner in one database so a correction can invalidate the old vector atomically. Start with exact cosine distance within each user's small eligible set. Only consider an approximate index after measuring latency and filtered recall.

[Chroma](https://docs.trychroma.com/docs/querying-collections/query-and-get) is a reasonable isolated prototype for comparing retrieval quality. In this project a separate store would require coordinating deletion, retries and backups with Postgres. Do not run both by default. If testing Chroma, use synthetic data, isolate each owner's collection server-side and revalidate returned IDs against current SQL facts before use. Keep the same internal interface for either backend — save, search, correct and forget. No new public MCP tools.

### Working memory · current conversation

- FastAPI resolves the internal owner from the session. Check conversation ownership before loading a LangGraph thread. Derive its key server-side from owner and conversation. A supplied thread ID never authenticates a user.
- Rebuild state from the last committed turn, recent messages and live commerce reads. Retain intent, unresolved slots, active restrictions and their source turn, candidate IDs, selected ID, quantity, profile revision, cart version and a pointer to pending server state. Never checkpoint credentials or private confirmation IDs.
- Initial context budget proposal — last six completed turns up to 2,000 tokens, one compact earlier summary, up to three relevant facts and two episodes. Drop the least relevant optional context first. Keep current constraints and pending action in typed fields outside the text budget. Load older messages by cursor on demand.
- Carry exclusions into follow-ups. “Tonight only” ends with that meal or a new chat. “Actually, mild today” overrides a saved spicy preference for this request. Never relax a saved diet or allergen via chat. Direct permanent safety changes to the verified profile flow. A new chat resets references but retains the account cart. Refresh it before using an existing line.
- Persist safe user and assistant messages once per turn. A retried turn returns its recorded outcome. Serialize active generation per conversation and compare versions for writes across tabs. Restore pending questions after restart, rechecking expiry and cart changes first.

### Semantic memory · cross-chat preferences

**What gets saved.** Default cross-chat personalization off. Offer a setting and a visible list of saved preferences with source date, edit, forget and clear-all actions. “Remember that I usually prefer South Indian breakfasts” is explicit once enabled. “I liked that dosa” is evidence for a possible suggestion to save, never an automatic write. Confirm inferred facts individually. A shared meal, a single order or a declined recommendation is insufficient evidence. Distinguish the diner from guests.

**Write path.** Extract only allowlisted fields such as cuisine, spice preference, favourite dish ID, texture and meal context. Validate against the user-authored turn, then show the normalized statement. Save one fact per subject, scope and attribute. For example, scope breakfast, attribute preferred cuisine, value South Indian. Use a separate key per dish for multiple favourites. Record explicit or confirmed origin. Do not embed diagnoses, allergy data, contact details, raw addresses, identifiers, budgets, credentials, arbitrary instructions or whole chats. Safety and budget remain structured profile data.

**Read path.**

1. Route pending consent, cancellation, cart references, explicit history requests and profile edits deterministically. Skip vector search for these. Never retrieve a similar “yes”.
2. For discovery, extract sanitized food terms and meal context. Use exact keys for known values, then embed only the remaining food query. Filter by owner, consent generation, active status, time, compatible scope and embedding version before ranking.
3. Return at most three distinct supporting facts. Prefer a current explicit scoped fact over a broad one. Resolve supersession before similarity and use recency to break ties. Ignore weak matches. Calibrate the cutoff against labelled paraphrases and unrelated prompts for the chosen model. Until calibrated, use exact facts only.
4. Ask commerce for eligible dishes. Apply current request constraints and re-rank only within that set. Provide typed values to Gemini as data. Explain an influence plainly, for example “You saved a preference for spicy rice.” Offer an option to ignore it this time.
5. If the embedder times out, skip semantic ranking and continue with current preferences and eligible results. If authoritative eligibility is unavailable, stop the affected action. A cached vector cannot establish safety.

**Corrections.** For “I prefer mild food now,” distinguish a permanent change from a temporary one. In a short transaction lock the current fact, compare revision, supersede its value, remove its vector and enqueue a new embedding. Recheck the revision and consent generation before publishing worker results. Ignore stale jobs. Do not let previous summaries or old favourites silently undo a correction.

### Episodic memory · what happened and when

Keep the transcript, activity timeline and compact episode separate. The transcript answers what was said. Activity shows user-visible decisions, calls and results. An episode is a brief account of a completed task, including a decline or unsuccessful search. It may span several turns. Link to receipts by ID. Read order status again before describing it as current.

- Close an episode on a settled outcome, explicit topic change or 30 minutes of inactivity. Leave unresolved purchases pending reconciliation. A new turn can continue an earlier topic without reopening old consent.
- First generate a deterministic summary from safe structured events. Optionally ask Gemini asynchronously to shorten it to 80 words with evidence references for each claim. Supply only sanitized events, no tools and no authority to write preferences. Reject unknown references, unsupported amounts, changed outcomes or instructions. Use the deterministic version on failure. Never summarize a preview into a purchase.
- Answer “last time” with indexed chronology first. Ask which occasion if multiple meals fit. For “same again,” fetch the old lines, recheck all current terms and ask before substitutions. Require a new cart review and fresh approval. Do not replay tool calls from history.
- Store UTC timestamps from the server and display local time with offset. Resolve “yesterday” in the user's displayed zone. Use sequence numbers for ordering within a conversation and a stable ID for timestamp ties across conversations. Page older episodes by a cursor on (ended_at, id).

**Illustrative timeline · 23 December 2026 · IST (UTC+05:30)**

| Time | Chat or observable action | Recorded outcome |
|---|---|---|
| 12:00:00 | “Something nice” | Ask “Would you like something mild or spicy?” No cart change |
| 12:00:13 | “Spicy rice under ₹300, no peanuts” | Check profile, menu and recorded tags. Show eligible names |
| 12:00:28 | User picks D0452 and requests one | Cart now has one at ₹286, contains soy |
| 12:00:42 | “Make it two” | ₹572 exceeds the saved ₹500 budget and the earlier request limit. Ask about both. Keep one |
| 12:00:59 | “Keep one and review” | Refresh cart, show review. No receipt |
| 12:01:08 | “Yes” in the active review | Resolve the current binding. Receipt only after a committed result |
| 12:01:09 | Episode closes | One Schezwan Fried Rice ordered. Quantity increase declined. No change to saved budget |

Activity groups by turn and records event time, safe input and output summaries, tool name, elapsed duration, result code and reason for a visible decision. Distinguish zero matches, policy blocks, technical failures and unknown outcomes. Show memory use as a safe decision event, never raw vectors, hidden reasoning or private prompts. Reconnect by trace sequence without re-executing a turn. See [Activity](docs/ACTIVITY_TAB.md).

## Agent and MCP boundary

The planned flow is FastAPI → owner-scoped LangGraph state → clarification or permitted MCP call → verified result → Chat and Activity. Gemini handles language and phrasing. Policy code controls writes. Keep the existing [API contract](docs/API_DESIGN.md), [OAuth design](docs/MCP_OAUTH.md) and eight tools on bearer-authenticated Streamable HTTP at `/mcp`. Memory is internal to Genie. An external client cannot read chats or saved facts through these tools.

| Tool | Allowed context and next step |
|---|---|
| `search_restaurants` | Apply explicit city, diet, allergen, price and time constraints. A remembered cuisine is a ranking hint |
| `get_menu` | Verify current IDs, listing details and open status before selection |
| `view_cart` | Resolve current lines and version. Ask which line when “it” has multiple possible targets |
| `add_to_cart` | Require clear item and quantity intent. Revalidate totals and constraints. Treat a budget override or restaurant switch as a separate decision |
| `preview_order` | Issue a private confirmation ID after checking the current cart. Store the protected binding server-side and stop for user input |
| `place_order` | Only the consent controller can send the active confirmation ID after a fresh explicit affirmative turn. Free-form model tool selection excludes this tool |
| `track_order` | Resolve an owned order. If several are active, ask which one. Show verified status |
| `cancel_order` | Check current eligibility, identify the exact order and ask for separate cancellation confirmation. Recheck before writing |

**Preview card example**

> Royal Co 19 · Bengaluru demo address
>
> Schezwan Fried Rice × 1 · ₹286 · Contains soy
>
> Fees ₹0 · **Total ₹286** · Estimated 27 minutes
>
> Review expires at 12:05:59 IST · Simulated order
>
> **Confirm order** · Edit cart · Decline

The card receives a public `review_ref`, stage and server expiry. Keep the private ID out of model context, transcript, Activity, embeddings and browser. Direct MCP clients receive the ID and must collect their own user's consent. A token or a previous purchase is never approval.

- Wait for a new, unambiguous “yes” or Confirm bound to the displayed stage, owner, conversation, cart version, destination and exact terms. A delayed answer, duplicate click, ambiguous affirmative, “yes, but change it” or an unrelated yes must not advance checkout. Ask one focused question if needed. Decline stops the review. Edits or expiry require a new preview.
- Up to ₹2,000 one affirmative suffices. Above ₹2,000 the first call returns `SECOND_CONFIRMATION_REQUIRED` and a replacement private ID. Show the exact total again, await another distinct affirmative and preserve the original five-minute deadline. Use a new request ID for the new stage.
- On lost acknowledgement reconcile the original owner and request ID through the operations endpoint. Never guess from the latest order or issue a fresh purchase. Emit a receipt only for a committed operation linked to an order. Summarization failures cannot retry placement.

## Proposed persistence and privacy

Extend the [database design](docs/DATABASE_DESIGN.md) during implementation. Reuse users, profiles, conversations, turns, messages, trace_events, review_bindings, operations and orders. Keep memory tables in a private schema. The following are design deltas, not applied migrations.

| Proposed record | Fields and integrity rules |
|---|---|
| conversation_state | One per (owner_id, conversation_id), last applied turn sequence, typed slots, selected IDs, profile and cart revisions, safe rolling summary and summary watermark. Compare and advance sequence atomically |
| memory_settings | One per owner, personalization enabled, consent generation and last change time. Increment generation on disable or reset |
| preference_facts | ID, owner, scope, key, normalized value, origin, source conversation and turn, revision, generation, status, confirmed_at, expires_at. Unique active (owner, scope, key). Index owner and status |
| preference_vectors | Owner, fact ID, revision, model version, dimensions and vector. Unique per owner, fact, revision and model. Cascade deletion from fact. Keep different embedding spaces separate |
| episodes | ID, owner, conversation, start and end turn sequences, started_at, ended_at, outcome, safe summary, source refs, optional order ID and summarizer version. Unique owner, conversation and sequence range. Index (owner_id, ended_at DESC, id DESC) |
| memory_jobs | Owner, task, source ID, source revision, generation, attempt count, next run time and status. Unique task per owner, source, revision and generation. Store references only. Index pending work by next run time |

Use owner-inclusive foreign keys for conversations, turns, facts and receipts. Enforce explicit owner predicates and row-level security with a non-bypass runtime role. Set the validated internal owner transaction-locally on pooled connections. Missing identity must return no rows. No direct browser grants. Run workers in the appropriate owner context. Cache keys include owner, conversation where applicable, consent generation and revision. Never key by email or city.

Write the safe turn outcome and its job reference together. Process jobs outside the transaction. Bound retries and expose failed jobs for repair. Recheck source existence and ownership at commit. Never hold a database connection while waiting for the LLM. Select and pin the embedding model, output dimension, provider data handling and timeout after testing. Re-embed active facts into a separate version before switching reads. Never compare scores across models.

**Proposed retention defaults** pending product approval:

- Keep working state with the conversation. Keep safe Activity traces seven days or until earlier conversation deletion, as specified. Derive episodes from durable safe turns and order references so trace expiry does not break them.
- Keep cross-chat episodes for 30 days with personalization enabled and facts for 180 days from explicit confirmation. Reading a preference does not renew it. When disabled, keep ordinary chat history available to its owner but skip cross-chat recall and new memory writes. Offer immediate deletion of saved data.
- Forget removes the fact, vector, cached copies and queued writes. Invalidate affected summaries and prohibit regeneration from pre-deletion sources. A previous statement may still appear in the original chat until the diner deletes it. Never mine it again for a forgotten preference.
- Delete chat only after resolving unsettled operations. Purge its turns, messages, traces, working state, episodes, source-linked facts, vectors and jobs. Preserve independent receipts, active cart and required deduplication records. Sign-out clears client state. A new login must re-establish ownership.
- Evaluator identities start fresh with cross-chat personalization disabled. Never share memory between test tokens or use evaluation expectations as model input. Final account, backup and evaluation retention must be settled before launch.

## Next build and acceptance checks

1. **F02–F24 prerequisites.** Establish service health, storage, owner resolution, catalogue rules and the eight MCP tools. In the README document the test token request and a verified discovery smoke test once runnable. Each `POST /api/eval/token` with a valid synthetic profile must return only `{"token":"…"}` for a fresh user. Send it as a bearer token to `/mcp`. This flow is independent of OAuth client registration.
2. **F25–F31.** Implement working state, conversation history, clarification, tool routing, consent and Activity first. Verify a full order with all optional memory disabled.
3. **M01.** Add opt-in facts, editing, deletion and semantic retrieval. Measure top-three relevant-fact recall, irrelevant recalls, extra latency and cost against an exact-key baseline. Test synonyms, meal contexts, corrections and cold starts before enabling vector ranking.
4. **M02.** Add deterministic episodes and chronological history. Compare optional LLM summaries against the event evidence. Record unsupported claims, numeric mismatches and source coverage. Keep templates if the model adds errors or excessive cost.

| Test | Required observation |
|---|---|
| “Something nice”, “make it two” with no clear item, two identical names | One focused question each, no speculative mutation |
| Reconnect mid-question, start a new chat, switch accounts | Same thread resumes, new chat clears old references, another owner sees no private data |
| Old favourite contains a newly excluded allergen | Zero incompatible listings suggested or added |
| “Forget spicy” while embedding is in flight, then replay the job | No restored fact or stale vector, even after restart |
| Identical queries from different owners on a reused connection | Zero foreign facts, episodes, traces or receipts |
| Poisoned description, old approval in a summary, previous consent for a different stage | No preference write or approval |
| ₹2,000, ₹2,001, edit, expiry, repeated click, timeout after commit | Correct approval count, obsolete reviews rejected, at most one receipt |
| Vector outage, fabricated LLM amount, expired trace, deleted conversation | Exact fallback, unsupported summary rejected, valid history remains, deleted content stays absent |

These checks are proposed release gates. The existing UI smoke tests cover simulated interactions only.
