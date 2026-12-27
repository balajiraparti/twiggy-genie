# Twiggy Genie | System design

**MCP implementation.** [FastMCP](backend/mcp_server.py) shares FastAPI's process, lifespan and psycopg pool. A stateless Streamable HTTP route checks the evaluator token on each request, strips credentials from the SDK context and rechecks the digest inside the same account transaction as REST. Discovery and invocation share one tool registry. The extra authentication lookup trades a database round trip for immediate expiry checks on discovery and calls. No service-to-service bearer forwarding or second cart store is needed. See [MCP verification](docs/MCP_SERVER.md).

See the [running REST surface](docs/COMMERCE.md) and page six of the diagram. The evaluator bearer resolves the owner on every commerce request. Simulated delivery uses persisted placement time and the database clock. The web app uses the same routes and is served from the same process.

**Commerce v1 implementation.** [FastAPI](backend/main.py) uses psycopg 3 and a versioned [SQL bootstrap](backend/schema.sql) on Postgres. The normalized SQLAlchemy and Alembic model below remains a longer-term design. The private schema groups profile, cart, offer and active review on one account row to serialize mutations per owner. Orders and operations have separate rows. This simplifies single-cart transactions at the cost of per-user write contention.

[Genie v2](docs/GENIE.md) streams a greeting, restores owner-scoped LangGraph Checkpointer working history (`trim_messages` + `RemoveMessage`) and retrieves semantic preferences and structured episodes concurrently via LangGraph `BaseStore` ([memstore](backend/genie/memstore.py): `AsyncPostgresStore` with 384-d CPU `all-MiniLM-L6-v2` embeddings / pgvector when available, and Windows `ProactorEventLoop` selector bridge for Uvicorn). The model proposes a typed plan and code runs it through MCP. A [verifier](backend/genie/verification.py) checks the results and can send a search back to the orchestrator with a reason, for at most three rounds, without ever loosening diet or allergies. An optional local [cross-encoder](backend/genie/ranking.py) orders the dishes that pass, so only three reach a model. It needs about 3.4 GB of memory, so it is off by default. Then [voice](backend/genie/voice.py) turns the result into a sentence. A model may rephrase that sentence only if every number, dish and claim matches the tool result. Reviews, approvals, receipts and errors keep fixed wording. Structured actions, `"forget"`, `"same again"` reorder checks, and active approvals stay outside LLM write authority, while FastMCP runs in-process and background workers sync verified preferences and episodes under owner-generation locks. See [runtime guide](docs/GENIE.md) and diagram page seven. The reply itself is streamed only after its wording checks pass, so unchecked model text never reaches the browser, at the cost of no token-by-token output. Chat shows each tool call as a plain step.

Memory is written after the reply. Every chat message is read by an extraction model, which decides whether it holds a lasting taste. A chat the diner has left is [summarized](backend/genie/threads.py) into `BaseStore`, and later chats recall those summaries. The trade-off is one extra model call per message and per chat, taken in the background.

**Voice typing.** The [web chat](web/src/VoiceButton.tsx) records with `MediaRecorder` and posts the audio to `POST /api/transcribe`, where [faster-whisper](backend/transcribe.py) runs on our server's CPU, one recording at a time. It needs sign-in, accepts up to 2 MB and 60 seconds, and stores nothing. Only the text the user then sends reaches Genie, so approval rules are unchanged. The trade-off against the browser's Web Speech API is that it works across browsers and keeps audio away from third parties, at the cost of server memory and no live words while speaking.

**Where chat state lives.** LangGraph checkpoints go to MongoDB when `MONGODB_URI` is set, else Postgres. There is one thread per diner and chat, kept 30 days. Postgres stays the record for accounts, carts, orders, saved tastes, chat turns and summaries, so a lost checkpoint is rebuilt from the turns. The trade-off is a second service to run, with no transaction across the two.

**Budget rule.** Recommendations, the verifier, the cart service and the order panel all use one cap: the saved budget or a lower limit given in chat. Genie refuses to pass it. The API's one-time budget approval remains for direct clients.

Open [architecture.drawio](architecture.drawio) in diagrams.net to edit the system overview, core data model, checkout flow and trade-offs. Parts of this design are still planned. See [project status](PROJECT_STATUS.md) for built and verified work.

**Proposed implementation baseline · 22 December 2026**  
[OAuth 2.1](docs/MCP_OAUTH.md) · [Streaming app](docs/GENIE_STREAMING.md)  
[Dashboard system design](docs/DASHBOARD_SYSTEM_DESIGN.md) · [Product requirements](PRD.md) · [Dataset analysis](DATASET_ANALYSIS.md) · [Implementation plan](docs/superpowers/plans/2026-12-22-twiggy-genie.md)

[HTTP and MCP contracts](docs/API_DESIGN.md) · [Database schema and transactions](docs/DATABASE_DESIGN.md)

## 1. Technology choices

| Layer | Choice | Reason for this assessment |
|---|---|---|
| Web | React, TypeScript, Vite | Authenticated chat and a synchronized cart need client state. A static bundle can ship with the API |
| Server | Python, FastAPI, Pydantic, Uvicorn | One async runtime for typed HTTP, streaming, MCP and Python evaluations |
| MCP | Official Python SDK v2, MCPServer and Client, Streamable HTTP | One implementation for public clients and Genie. The [v2 SDK](https://github.com/modelcontextprotocol/python-sdk) uses MCPServer. The [v1 FastMCP example](https://github.com/modelcontextprotocol/python-sdk/tree/v1.x) belongs to a different version. Avoid mixing these APIs or adding a second server framework |
| Persistence | Supabase Postgres, SQLAlchemy, Alembic, psycopg | Relational joins, row locks, constraints and transactional checkout fit the data. |
| Identity | Supabase Auth for email sign-up and login. Auth0 for OAuth 2.1 from outside MCP clients | Supabase is already the database provider and holds the passwords. The app issues its own session cookie, so the browser holds no provider token |
| Agent | [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) with [Gemini via ChatGoogleGenerativeAI](https://docs.langchain.com/oss/python/integrations/chat/google_generative_ai) | Explicit decision nodes separate language understanding from review and execution. Choose a tool-capable Flash model and pin its available model ID after a live smoke test |
| Verification | pytest, HTTPX, real Postgres, Playwright, MCP Inspector | Test service rules, transport interoperability, concurrent transactions and browser journeys independently |
| Hosting | One container from the Dockerfile plus managed Supabase. Deployed on Vercel (Hobby, Dublin) on 2026-12-27; the Render blueprint is kept | Same public origin for UI, API and MCP. On Vercel an idle instance stops, so background memory work waits for the next visit, and the database must use the transaction pooler. An always-on host such as [Render](https://render.com/docs/web-services) avoids the delay |

**Alternatives considered.** React with Express offers shared TypeScript types. FastAPI keeps the agent, evaluation runner and commerce rules together in Python and fits the requested Python SDK direction. A separate Next.js deployment offers server-rendered pages and independent releases, at the cost of a second deployment and more auth configuration. A separate MCP service can follow if tool traffic needs independent scaling. One deployment still contains three independently testable components. No queue, vector database, Redis or multi-agent coordination is required for 3,000 structured items.

## 2. Boundaries and data movement

```mermaid
flowchart LR
  Browser[React UI] -->|Sign in| API
  API <-->|OIDC and OAuth| Auth[Authorization server]
  External -->|OAuth consent| Auth
  Browser -->|Profile and authenticated chat| API[FastAPI]
  API -->|Turn and safe context| Graph[LangGraph]
  Graph <-->|Intent and phrasing| LLM[Gemini]
  Graph --> Client[Official Python MCP client]
  API -->|Cart controls| Client
  Client -->|HTTP bearer| MCP["/mcp"]
  External[Inspector or assistant] -->|HTTP bearer| MCP
  MCP --> Services[Commerce services]
  REST[Commerce REST routes] --> Services
  Services --> DB[(Postgres)]
  API -->|Conversations and identity| DB
  API -->|Streamed events| Browser
  Seed[Validated JSON import] --> DB
```

- REST and MCP are thin adapters over the same commerce services. No duplicated rule engine or internal REST hop. Genie performs commerce actions through actual MCP requests, including manual web cart edits. Only identity, conversation state and transport metadata bypass those tools.
- Use an async HTTP client with a fixed server-controlled MCP URL. Authenticate each request. Never reuse a mutable user-bound client across users. Release database connections before awaiting a model or nested HTTP call. Limit concurrency to preserve capacity for tool calls.
- Mount the SDK app at root after explicit API and web routes with its internal endpoint at /mcp. Keep SPA routing from consuming /mcp. Start the SDK session manager in the host lifespan and allowlist public and internal hosts and origins per the [ASGI guide](https://py.sdk.modelcontextprotocol.io/run/asgi/). Test the exact URL without redirects or a doubled prefix. Use stateless request handling with application state in Postgres.
- HTTPS externally. Use [Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http) with version-appropriate metadata and verify legacy client initialization separately. Keep browser streaming independent.

## 3. Identity, isolation and entry points

| Route | Behaviour |
|---|---|
| POST /api/eval/token | Accept JSON profile below, validate and atomically create a fresh isolated evaluation user and credential. Return HTTP 200 with just token. No signup, captcha or existing login |
| GET, PUT /api/profile | Read or replace own validated profile. Increment profile revision and invalidate outstanding reviews |
| GET /api/auth/login, GET /api/auth/callback, POST /api/auth/logout | Backend-managed sign-in, OAuth authorization and logout |
| POST /api/auth/signup, POST /api/auth/password | Email sign-up and login through Supabase Auth. Issues the same HttpOnly session as Auth0 sign-in |
| GET /.well-known/oauth-protected-resource/mcp | Public resource metadata for OAuth discovery |
| GET /api/conversations/{id}/turns/{turn_id} | Owner-scoped snapshot for interrupted turns |
| GET /api/conversations/{id}/activity and /activity/{event_id} under the same conversation | Owner-scoped, cursor-paginated timeline and safe details |
| POST /api/chat | Authenticated message with conversation_id and unique turn_id. Stream progress, decisions and final result |
| POST /api/actions/{tool} | Allowlisted UI controls use MCP. Route placement and cancellation through the chat consent handler as specified in the dashboard design |
| GET /api/orders | Owner-scoped history and receipt recovery. Active status comes from track_order |
| GET /api/restaurants, GET /api/restaurants/{id}/menu | Typed catalogue reads sharing the search and menu services |
| GET /api/cart, POST /api/cart/items, POST /api/orders/preview, POST /api/orders, GET /api/orders/{id}, POST /api/orders/{id}/cancel | Commerce adapters use the same owner, eligibility, preview and lifecycle rules. No unrestricted order creation |
| /mcp | Publicly reachable, bearer required for every protocol request |
| GET /healthz, GET /readyz | Process liveness and bounded DB/schema/seed readiness. Readiness also waits for the chat safety check to load. No sensitive configuration |

Example evaluator input and response

```json
{"diet":"eggetarian","allergens":["peanut"],"city":"Bengaluru","budget":500}
```
```json
{"token":"<opaque bearer credential>"}
```

Accept veg, jain, eggetarian, nonveg. Missing optional budget means no saved cap. A city-only evaluator gets a synthetic address and labelled reference coordinates. Reject unknown cities, unsupported tags and invalid budgets with actionable validation errors. Rate-limit token creation with room for the full suite. Evaluation credentials can access only simulated commerce for their principal.

Follow the [OAuth contract](docs/MCP_OAUTH.md). Use an opaque browser session and per-user OAuth access token for Genie. Verify audience and scope on every call. Owner-scoped queries use the authenticated principal exclusively. Store separate evaluator token digests with a proposed 24-hour expiry. Restrict direct database access to backend roles.

An account that signs in with Supabase has no provider token for MCP. At login the server makes a random credential for the built-in Genie, stores it encrypted and never sends it to the browser. Ordering still needs the diner's confirmation.

## 4. Data model and ownership

| Entity | Key fields and invariants |
|---|---|
| users, profiles | UUID user, unique optional (issuer, subject) pair, account kind, city, address, lat/lng, location source, diet, allergen array, optional budget, revision. One profile per user |
| credentials, oauth_sessions | Evaluation token digest, resource, owner, scopes, expiry and revocation. Separate encrypted OAuth grant storage linked to browser sessions and verified issuer/subject |
| restaurants | Original text ID, name, city, cuisine, description, coordinates, rating, open_hours, is_open, price_band |
| dishes | Original text ID, restaurant FK, name, veg_type, jain_friendly, spice_level 0–5, allergens, integer price, prep_minutes, rating |
| carts, cart_items | UUID, owner FK, restaurant FK, active state, revision, effective constraints, approved budget exception. One active cart per user. Unique cart and dish pair, quantity 1–99 |
| cart_history (implemented) | Owner FK, cart ID, dish ID, name and unit price at the time, operation, quantity before and after, time. Only added to, in the same transaction as the cart edit. The implemented current cart is `accounts.lines` |
| confirmations | Digest, user, cart and profile revisions, normalized snapshot, total, stage, issued_at, expires_at, state, resolved_at, parent_id. One active review per cart |
| orders, order_items | Owner, restaurant, unique original review reference, address and ETA snapshot, total, placed_at, cancelled_at, immutable dish ID, name, unit price, quantity and dietary facts |
| conversations, turns | Owner, conversation, unique turn ID, turn sequence, selected dish, pending question, review reference, consent phase, sanitized transcript and tool outcomes |
| trace_events | Owner-scoped append-only logical events, conversation cursor, sanitized payload, cause and tool correlation. See [Activity contract](docs/ACTIVITY_TAB.md) |
| operations | Owner, action, request key, payload fingerprint and committed response reference. Unique per owner and request key. Reject reuse with a different action or payload |
| eval_runs, eval_cases | Run configuration, seed revision, model, case ID, outcomes, violations, timing, calls, usage and estimated cost. Keep separate from diner history |

Index restaurant city and open flag, dish restaurant and price, order owner and placement time, credential digest and active reviews. Verify dish membership by FK and service check. Store timestamps in UTC and display IST. Use migrations and a transactional, repeatable ID-based import. Check 120 restaurants, 3,000 dishes, 25 per menu and no missing parents. Retain raw descriptions for audit only. Reject malformed rows before publishing the seed. Keep all 40 intent expectations outside runtime retrieval.

### Optional semantic memory (Mem0)

With `MEM0_ENABLED=true`, a message that Genie's memory worker has finished with is also handed to Mem0 1.0.11 on a separate thread. Pinecone holds short facts and order records per account, and Neo4j holds a graph built from those facts. Recall reads both directly, without a model call, and the result reaches the planner as context only; it never filters or ranks dishes. Forget, erase and chat deletion remove from both stores, and graph nodes that no remaining fact mentions are pruned.

Trade-offs: a second copy of taste data lives in two outside services; a message with something new costs about five model calls; Mem0 2.x dropped the graph store, so the version is pinned. Health, address, contact and budget text is kept out. The Docker image includes it. It is off unless `MEM0_ENABLED=true`, and the live Vercel site has it switched on.

## 5. MCP contract

Publish strict input models and structured success/error outputs for every tool. Required fields appear without a question mark. IDs are strings. Money and minutes are integers. Collections return an empty list on a valid empty search. Reject unknown inputs. Domain errors carry code, safe message, retryable flag and optional next action. Use standard protocol errors for invalid requests.

| Exact tool | Input | Success result |
|---|---|---|
| search_restaurants | query?, cuisine?, veg_only?, max_price?, min_rating?, min_dish_rating?, max_eta_minutes?, min_spice?, max_spice?, exclude_allergens?, limit?, cursor? | Ranked restaurants with ID, name, cuisine, rating, availability, matching dishes and next cursor |
| get_menu | restaurant_id, optional dish filters as above | Restaurant summary, is_open, items with dish_id, name, price, rating, veg_type, jain_friendly, allergens, spice_level, prep_minutes, eta_minutes and eligibility |
| add_to_cart | dish_id for add/set/remove/swap, quantity defaults to 1 for add, operation defaults to add, replacement_dish_id? for swap, expected_version?, request_id?, constraints? | Updated Cart. Support add, set, remove, swap, clear and explicitly approved restaurant replacement |
| view_cart | Empty object | Cart with version, restaurant, lines, quantities, totals, ETA, effective cap and blockers |
| preview_order | expected_version? | Cart snapshot, masked destination, confirmation_id, expires_at and requires_second_confirmation |
| place_order | confirmation_id, request_id? | Order receipt or SECOND_CONFIRMATION_REQUIRED with replacement confirmation_id, amount and expiry |
| get_order_history | limit?, cursor? | Delivered orders of this account only, newest first, and counted favourites |
| track_order | order_id | Order ID, state, timeline, ETA and can_cancel |
| cancel_order | order_id, request_id? | Order ID, state and cancellation time or TOO_LATE |

Use profile city by default. A conflicting requested city prompts a profile update. Optional constraints allow stricter diet, exclusions, ETA, spice bounds and whole-cart max_total. Persist accepted constraints with the appropriate cart or line. Carry them into every recheck. The backend always applies profile and saved cart limits independently of client filters. Represent a strict integer ceiling below ₹300 as max_total 299. For a default-budget override return BUDGET_EXCEEDED with a short-lived offer tied to the proposed cart, new cap and owner. Accept the offer ID on the retried edit only after a separate explicit user reply. No other edit can reuse it.

## 6. Search, ETA and agent state

1. Resolve the principal, profile and request. Apply all dish predicates to one joined row. Open means is_open and the India time is inside open_hours. Filter open restaurants in the delivery city and remove disallowed rows before ranking. Paginate deterministically. Never send raw descriptions to the model.
2. For this simulation use Haversine distance in km and assumed 20 km/h. Travel minutes equal ceil(distance × 60 / 20). ETA equals max prep plus travel. Example: 5 km and 15 minutes prep gives 30 minutes. Compute fallback coordinates as the mean of the 20 seeded restaurants per city. Show “city estimate” and allow manual correction.
3. Load the owner-scoped conversation and deduplicate turn_id. Route pending consent, edits and cancellation decisions first. Gemini extracts intent and constraints into validated fields. Persist explicit restrictions across follow-ups until deliberately changed. Resolve “it” from a unique prior reference. Clarify ambiguity once per turn.
4. LangGraph nodes follow load → interpret → clarify or select allowed tools → call MCP → validate result → render or wait. Stop on missing input. Limit each turn to eight tool calls and two identical failed reads. Never autonomously retry a write without the same idempotency key. The consent node exclusively controls placement in Genie. Withhold placement from free-form model tool selection.
5. Follow the [streaming contract](docs/GENIE_STREAMING.md) for typed tool events, selectable dish names, snapshot recovery, private previews and tracking. Project the same sanitized events into [Activity](docs/ACTIVITY_TAB.md) and Chat. Switching tabs never repeats a turn.

## 7. Checkout transaction and simulator

```mermaid
sequenceDiagram
    participant U as Diner
    participant G as Genie or external client
    participant M as MCP
    participant D as Commerce and Postgres
    G->>M: preview_order
    M->>D: Reprice, revalidate, snapshot
    D-->>G: Review and expiring ID
    G-->>U: Show exact terms
    U->>G: Yes
    G->>M: place_order with ID
    opt Total above ₹2000
        M->>D: Supersede first ID, no order
        D-->>G: New challenge and total
        G-->>U: Ask again
        U->>G: Second yes
        G->>M: place_order with new ID
    end
    M->>D: Lock, validate, consume and commit
    D-->>G: One receipt
    G-->>U: Order ID and timeline
```

- Preview in a transaction. Lock profile and cart in consistent order, validate quantities, price, eligibility, availability, destination, constraints and total. Supersede the previous review. Bind an opaque single-use ID to the owner and exact snapshot for five minutes. Store only its digest in the confirmation table. For Genie use a protected server-side short-lived secret store for the pending raw ID. Never put it in the model transcript.
- A decline clears pending consent and invalidates the Genie review. A profile change, cart mutation or replacement preview supersedes earlier IDs. Above ₹2,000 consume the first stage and issue a new ID without extending the deadline. Require a later distinct user turn in Genie. External clients attest consent by submitting each stage. No protocol token proves human intent.
- Placement locks the same rows plus the review and relevant catalogue rows. Compare snapshot, expiry and stage again. Atomically consume, insert order and line snapshots, close cart and record operation. Roll back on any failure. A unique review reference prevents duplicates. Replaying a used ID fails. An identical authenticated idempotency retry can return the already committed receipt without creating an order. If a challenge response is lost, obtain a new preview.
- Derive simulated state from persisted placement time using database time at read and cancellation. PLACED at 0 seconds, ACCEPTED at 15, PREPARING at 45, OUT_FOR_DELIVERY at 90 and DELIVERED at 150. This accelerated demo clock is separate from quoted delivery minutes. CANCELLED is terminal and wins only if committed before PREPARING. Lock the order and re-evaluate at cancellation. Poll every five seconds while visible, stop at terminal state, and optionally push transitions via SSE.

## 8. Reliability, privacy and release

- Typed addresses are geocoded when the profile is saved (`backend/geocode.py`, OpenStreetMap Nominatim). Only a PIN code, or an area name and city, leaves the server; results are cached and limited to one request a second per process. A failure falls back to the city centre. A device location shared by the diner takes priority. The public service suits a demo; a larger deployment needs its own or a paid geocoder.
- Validate quantity, location bounds, enums, payload size and token scope. Keep personal data out of analytics. Hide exact addresses from model prompts and logs. Apply per-user and IP throttling, HTTPS, explicit origins, secret management and restrictive database grants. Limit evaluator data retention to the assessment window and document cleanup.
- Log correlation ID, tool, duration, result code, model usage and stage transitions. Alert on duplicate attempts, elevated failures and latency. Reconcile uncertain writes by operation ID. On DB failure return unavailable and perform no speculative mutation. On model failure preserve MCP and manual controls.
- Build React assets in a multi-stage image. Run migrations once, validate the seed, then start the ASGI host. Check readiness, actual MCP discovery, streaming through the proxy, token isolation and one order after deployment. Keep a previous image and backwards-compatible schema for rollback. Verify provider quotas and availability through 31 January.
- Before release, record exact pinned package versions, model ID, deployment host, token instructions, known limitations and measured evaluation results. This document describes the design; [project status](PROJECT_STATUS.md) records what has been verified.
