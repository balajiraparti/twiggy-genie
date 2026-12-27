# Twiggy Genie dashboard | System design

**Design v1 · Based on PRD 1.2 · Proposed for implementation**

[Product requirements](../PRD.md) · [System architecture](../ARCHITECTURE.md) · [OAuth](MCP_OAUTH.md) · [Streaming](GENIE_STREAMING.md) · [Activity](ACTIVITY_TAB.md) · [Build plan](superpowers/plans/2026-12-22-twiggy-genie.md)

## 1. Scope and decisions

The dashboard is the diner's signed-in ordering workspace. A diner can compare recommendations, see why an item was chosen, change a cart, approve exact terms and verify delivery status. An assessor can follow the same transaction in Activity. This release excludes administrator analytics, real payments and access to other users' runs.

The PRD governs product behaviour. The architecture defines the eight MCP tools and commerce transactions. This document defines how the browser, FastAPI and those services work together. Routes marked **new**, layout breakpoints, refresh intervals beyond the existing tracking policy and capacity figures are design proposals. No deployed behaviour or measurements are claimed.

| Decision | Consequence |
|---|---|
| One React workspace per signed-in session | Chat and Activity share an execution. Navigation changes the view without repeating a prompt |
| One active cart per account | Conversations keep separate transcripts but can affect the same cart. Show the current restaurant and quantity everywhere |
| FastAPI mediates all dashboard requests | OAuth grants and raw confirmation IDs remain server-side. Both manual controls and Genie use the same MCP tools |
| Commit before displaying success | Pending controls may show a spinner. Only a validated result changes the committed total, receipt or order status |
| Stream chat over fetch and use bounded polling for recovery | One ordinary web service suffices initially. Durable snapshots recover lost replies without replaying purchases |

## 2. Navigation and screen composition

### Visual direction

The first Stitch study uses Curry Leaf & Mango. The homepage leads with an editable meal request, a single Ask Genie action and a close photograph of masala dosa. On mobile the prompt comes before the photograph.

| Role | Design target |
|---|---|
| Page and panels | Porcelain #FAFBF5 and white |
| Headings, focus and primary controls | Curry Leaf #095743 with white button text |
| Reading text | Forest Ink #152C25 |
| Selection and accents | Pistachio #E1F3E6 for selections and Mango #FFB53D for small accents with dark text |
| Type | Bricolage Grotesque for headings and DM Sans for reading, prices and controls |

The private Stitch canvas contains design studies. Use the API and PRD for live data and decisions. Example photos, prices and delivery times in the mockups are illustrative. Keep allergen labels visible and distinguish a cart edit, budget change, order review and final approval.

| Browser route | Purpose | Initial data and recovery |
|---|---|---|
| / | Welcome or resume | Resolve session, then onboarding or latest accessible conversation |
| /profile | Account, location and constraints | Load current profile and revision. Preserve the return route through editing |
| /c/{conversation_id}/chat | Search, dialogue, review | Load recent messages, pending turn, public review state and active cart |
| /c/{conversation_id}/activity | Same conversation's trace | Load latest safe events. Optional event reference selects a row. Never rerun the turn |
| /orders | History | Owner-scoped receipts, newest first, paginated |
| /orders/{order_id} | Receipt, tracking and cancellation | Restore immutable receipt and fetch current state. Stop polling terminal orders |

Use opaque route identifiers. Unknown and foreign resources show the same unavailable screen. Support browser back, forward and reload. Keep draft text, scroll anchors and selected filters in memory per conversation. Leave no private history visible on logout. Store no addresses or prompts in URLs.

### Desktop layout

```text
┌────────────────────────────────────────────────────────────────────┐
│ Twiggy Genie    Bengaluru · Demo location   Veg · No peanut   Profile│
├─────────────┬─────────────────────────────────┬────────────────────┤
│ New chat    │ Chat    Activity ● 3            │ Cart · 1           │
│ Recent      │                                 │ Royal Co 19        │
│  Lunch      │ You   Something spicy under ₹300│ Schezwan Fried Rice│
│  Dinner     │                                 │ −  1  +      ₹286  │
│             │ Genie Schezwan Fried Rice       │ Remove             │
│ Orders      │ ₹286 · Veg · 4/5 · Contains soy │                    │
│             │ Estimated 27 min · Demo location│ Total         ₹286 │
│             │ Added one · View activity       │ [Review order]     │
│             ├─────────────────────────────────┤                    │
│             │ Ask Genie…                Send  │ Simulated delivery │
└─────────────┴─────────────────────────────────┴────────────────────┘
```

Example after a selection, assuming 12 minutes of simulated travel. No order exists yet.

- **At 1200 px and above** use a 216 px navigation rail, fluid centre and 340 px cart. Each panel scrolls independently. The composer stays at the bottom of Chat.
- **At 768–1199 px** collapse navigation to a menu. Keep the cart visible when the conversation has at least 440 px available. Otherwise use the drawer.
- **Below 768 px** show one pane, a sticky cart summary and a bottom composer clear of the keyboard. Open a full-height review sheet. Activity details replace the timeline until closed. Verify 360 px width, long dish names, text zoom and landscape orientation.
- Use real links for routes, accessible names for quantity actions, keyboard-operable tabs, focus restoration after dialogs, Escape to dismiss without consent, and status icons with labels. Announce one completed message or cart change. Respect reduced motion and avoid pulling a reader away from earlier messages.

### Surface behaviour

**Profile.** Supabase Auth supplies email sign-up and login; password recovery has no screen yet. Require a supported city, delivery address and manual coordinates or explicit demo location, diet and a confirmed allergen selection, including an explicit “none”. Show the saved budget and this cart's cap separately. Reject unsupported restrictions with a clear explanation. Saving a material change invalidates review and marks incompatible lines for removal.

**Chat.** Show example prompts on an empty transcript. Display the interpreted constraints and up to three selectable dish names. Selecting a name reveals details including allergens, price and the Add action. Use no per-dish images in chat, menus, discovery, cart or history. Keep the homepage photograph as a single brand image. “Show more” uses the previous search cursor and filter fingerprint. Changed filters invalidate that cursor. A closed restaurant's menu remains inspectable with ordering disabled. Resolve selection by dish ID even when two names and prices match.

**Activity.** Group safe events by turn. Show actual tool calls, rule outcomes, redacted arguments, results, elapsed time and final output. Filters and copy actions operate on sanitized fields. Count completed unread rows rather than tokens. Link back to the relevant message. A pending approval links to review. The timeline has no mutation controls. See [Activity event and privacy specification](ACTIVITY_TAB.md).

**Cart and orders.** Show quantity controls, Remove, Clear, per-line errors, availability, effective cap, ETA and whole-cart total. The review repeats exact terms and masks the destination appropriately. Show a demo label on review and receipt. Persist receipts independently of chat history. Cancellation is a separate explicit decision.

## 3. Runtime boundaries

```mermaid
flowchart TB
  subgraph Browser
    Views[Chat, Activity, Cart, Orders, Profile] <--> Store[Session store and event reducer]
    Store <--> IO[HTTP client and SSE decoder]
  end
  subgraph FastAPI
    IO <-->|Session cookie and CSRF protection| Web[Dashboard routes]
    Web --> Graph[LangGraph turn controller]
    Graph <-->|Validated fields and reply| Model[Gemini]
    Graph --> Client[User-scoped MCP client]
    Web -->|Manual controls| Client
    Client -->|OAuth bearer over HTTP| MCP[Public /mcp]
    MCP --> Domain[Commerce services]
    Web --> History[Conversation and activity reads]
  end
  Web <-->|Login and grants| Auth[Auth0]
  External[Authorized external client] --> MCP
  Domain --> DB[(Supabase Postgres)]
  History --> DB
  Graph --> History
```

The browser talks to its own origin. FastAPI resolves ownership, handles the Auth0 callback and invokes MCP with a scoped grant. The browser never accesses Postgres. Session bootstrap, profile, conversations, trace history and receipt history are owner-scoped application reads. Search, menu, cart operations, placement, tracking and cancellation use the MCP client. No checkout shortcut is available from React.

### Proposed module ownership

| Planned location | Responsibility |
|---|---|
| web/src/app/ | Authenticated shell, routing, boundaries, responsive layout and focus |
| web/src/api/ | Typed request adapter, incremental UTF-8 decoder, frame validation, turn store and recovery |
| web/src/chat/ and activity/ | Transcript, dish names and details, composer, paired tool rows, filters and safe details |
| web/src/cart/ and orders/ | Cart edits, review stages, reconciliation, receipt, timeline and cancellation |
| web/src/auth/ and profile/ | Session restoration, sign-in, scope requests, profile revision and sign-out |
| backend/app/api/ | Browser endpoints, authorization, schema validation, request IDs and error mapping |
| backend/app/genie/ | Turn coordination, tool permissions, consent handling, projections and trace redaction |
| backend/app/commerce/ | Eligibility, pricing, locks, revisions, approvals, idempotency and simulator |

Generate browser request types from the FastAPI OpenAPI document. Export the streaming event union separately from Pydantic schemas. Check contract changes in CI. Validate received events at runtime and recover from unknown critical versions by loading a fresh snapshot.

## 4. State model and storage

| State | Authority and identity | Update rule |
|---|---|---|
| Session and profile | Auth0 session mapped to local owner, profile revision | Reset all private caches on owner change. Reject a stale profile save |
| Transcript | Conversation and unique turn ID | Merge by message ID. Replace provisional output with the final message once |
| Active generation | Owner, conversation, turn and frame seq | One accepted generation per conversation. A second distinct submission gets TURN_BUSY |
| Activity | Conversation, trace_seq and event_id | Merge durable events by ID. Pair tool attempts by call_id. Retain seven days as proposed |
| Cart | Account, cart_id and version | Newer versions apply within the same cart. A different cart ID requires a fresh active-cart read |
| Review | Server record bound to owner, conversation, cart and profile revisions, public review_ref and stage | Render only the matching unexpired stage. Recheck server-side on every action |
| Receipt | Order ID and immutable snapshot | Restore from order history even after chat deletion |
| Local UI | Session, route, drafts, scroll positions and open drawers | Memory only. Clear on logout. Never infer consent from local state |

**Read model.** Use the existing tables in [architecture §4](../ARCHITECTURE.md). Add a unique owner/conversation/turn key, an index on owner and last conversation update, ordered message sequence and owner-scoped operation lookup. A turn snapshot stores status, safe output, committed references, pending action and last update. A server-only mapping resolves review_ref to the protected confirmation material. Destroy that mapping on consumption, decline or expiry. Keep raw secrets out of transcript records.

**Conflict handling.** Require expected_version on dashboard edits even where the public tool supports older clients. Use profile revision preconditions on saves. Invalidate other browser tabs using a same-origin notification containing only a change signal. Re-read on focus, reconnect and before review. While a review is visible, refresh the cart every 15 seconds to detect external edits. Final server validation remains mandatory. Discard late responses from earlier session or cart generations.

## 5. Dashboard API

[Detailed API and validation contracts](API_DESIGN.md) · [Database consistency and recovery](DATABASE_DESIGN.md)

All paths below are application routes. The public MCP endpoint and POST /api/eval/token retain their original contracts. An evaluation token creates no browser session. New routes are proposed additions to the dashboard backend.

| Method and path | Request and response |
|---|---|
| GET /api/session **new** | User display summary, onboarding state, granted capabilities, CSRF token and server time. Return 401 when signed out |
| GET /api/auth/login and /api/auth/callback, POST /api/auth/logout | Hosted login, validated callback and session teardown |
| GET or PUT /api/profile | Current preferences and revision. PUT includes expected revision. Return affected cart blockers |
| GET or POST /api/conversations **new** | Fetch recent summaries with cursor or create an empty conversation using request_id |
| GET /api/conversations/{id} **new** | Latest messages, older-page cursor, active turn, safe pending review and trace cursor. Use before for older messages |
| DELETE /api/conversations/{id} **new** | Remove transcript and traces after confirmation. Reconcile active writes first. Preserve orders and account cart |
| POST /api/chat | conversation_id, turn_id and either message or typed action. Returns text/event-stream |
| GET /api/conversations/{id}/turns/{turn_id} | Current processing state, safe reply and committed references |
| POST /api/conversations/{id}/turns/{turn_id}/stop **new** | Idempotent request to stop further generation. Return current status |
| GET /api/conversations/{id}/activity and nested /{event_id} | Latest 50 or cursor page, maximum 100. Detail lookup validates event and conversation owner |
| POST /api/actions/{tool} | Allowlisted UI command, conversation_id, request_id, validated arguments and applicable cart version. Return authoritative result or blocker |
| GET /api/operations/{request_id} **new** | Owner-scoped pending, committed, rejected or unknown operation with safe receipt reference when known |
| GET /api/orders | Owner history with cursor. Support exact order_id lookup for a receipt deep link |

**Approval routing.** Submit Confirm, Decline and second confirmation as typed chat actions with a new turn_id, review_ref and expected stage. Typed “yes” follows the same server state machine. Block browser attempts to invoke place_order directly through the generic action route. Only the consent handler resolves the secret and invokes placement. For cancellation require a matching pending order decision. The named MCP tools remain available to authorized external clients.

**Example manual quantity edit** · POST /api/actions/add_to_cart

```json
{
  "conversation_id": "c_84",
  "request_id": "op_62",
  "expected_version": 3,
  "arguments": {"operation": "set", "dish_id": "D0452", "quantity": 2}
}
```

With an existing cap of ₹299 the projected total is ₹572. Reject the write, keep version 3 and show the current ₹286 cart. If the cap was explicit, ask whether the diner wants to revise that constraint. A saved-budget exception applies only to the proposed edit and requires its own approval.

```json
{
  "code": "BUDGET_EXCEEDED",
  "message": "Two portions cost ₹572. Your current limit is ₹299.",
  "retryable": false,
  "request_id": "op_62",
  "cart_version": 3,
  "next_action": "review_budget"
}
```

For dashboard HTTP calls use 401 for unauthenticated, 403 for insufficient permission, 404 for unavailable records, 409 for stale or conflicting state, 422 for invalid or disallowed edits, 429 for throttling and 503 for unavailable dependencies. After stream headers have been sent, emit a typed error and end the turn when possible. Never expose raw provider errors.

## 6. Message, tool and stream lifecycle

```mermaid
sequenceDiagram
    participant U as Diner
    participant R as React store
    participant G as Genie backend
    participant M as MCP
    U->>R: Find a spicy veg meal under ₹300
    R->>G: POST chat with unique turn
    G-->>R: progress and interpretation
    G->>M: search_restaurants with constraints
    M-->>G: Eligible matches
    G-->>R: Tool outcome, dish names, text and done
    U->>R: Add D0452
    R->>G: Versioned action and request ID
    G->>M: add_to_cart
    M-->>G: Committed cart
    G-->>R: Updated cart and safe event references
    R-->>U: ₹286 and Review order
```

1. On a warm start, resolve the session before rendering private data. Load profile, recent conversations and view_cart concurrently as grants permit. A failed Activity read must not hide a committed cart.
2. Deduplicate accepted turns. Gemini produces validated intent fields. LangGraph checks missing information, exclusions and context before selecting a permitted tool. Limit to eight tool calls per turn. Ask one clarification when a line or preference is ambiguous.
3. For the Bengaluru example use max_total 299, veg, no peanut, spice at least 4 and ETA at most 30. D0452 lists soy and needs 15 minutes prep. Exclude it for a soy allergy or travel above 15 minutes. Compute travel and availability in commerce. The expanded detail displays the returned estimate and its location basis.
4. Decode POST response frames incrementally using the [stream contract](GENIE_STREAMING.md). Apply transport frames by turn_id and seq. Use trace_seq only for durable events. Keep text deltas ephemeral. Batch visible text updates per animation frame. Ignore duplicate frames and reconcile gaps before presenting definitive outcomes.
5. Direct controls use the same trace mapper. A manual edit gets a synthetic interaction ID and safe trace records without a Gemini call. The response carries the latest trace cursor. Fetch missing rows after the last locally contiguous cursor. Maintain a single stream owner above the two tabs.
6. On Stop, signal cancellation and close the local stream. On unexpected disconnect fetch the turn snapshot, trace delta, current cart and unresolved operations. Back off at 1, 2, 4 and 8 seconds, then offer manual refresh. Never resubmit a purchase to repair a transcript.

## 7. Checkout and order consistency

```mermaid
stateDiagram-v2
    [*] --> Editing
    Editing --> Review: Fresh eligible preview
    Review --> Editing: Decline, expire or change
    Review --> Submitting: Explicit first approval
    Submitting --> SecondReview: Server requires second approval
    SecondReview --> Editing: Decline, expire or change
    SecondReview --> Submitting: Distinct second approval
    Submitting --> Reconcile: Response lost
    Submitting --> Receipt: Committed
    Submitting --> Editing: Rejected or stale
    Reconcile --> Receipt: Order found
    Reconcile --> Editing: Verified no commit and review invalidated
    Receipt --> Tracking
    Tracking --> Cancelled: Cancelled before preparation
    Tracking --> Delivered: Simulation completed
```

- Review includes all quantities, unit prices, zero simulated fees, total, destination summary, ETA, expiration and blockers. Server time anchors a five-minute countdown. Expiration disables controls even if the clock was suspended.
- At ₹2,000 accept a single explicit approval. Above it the server consumes the first stage and returns a new challenge without extending expiry. Bind the second UI action to a fresh stage and distinct turn. No double click, prior “yes”, injected text or budget override can advance both stages.
- Store the request key before dispatch. Lock and validate the snapshot in the [checkout transaction](../ARCHITECTURE.md). Repeated identical keys return a recorded outcome. Reject changed payloads under the same key. When the result is unknown, disable further placement, show “Checking order status”, and query by operation reference. Absence of a response is never proof of failure.
- If an order exists, show its receipt immediately and refresh the account cart. If a late event refers to the old cart, discard it. A renewed session can read the owner's receipt but cannot authorize a pending action automatically.
- Track the visible order through track_order every five seconds. Server elapsed time drives PLACED at 0 s, ACCEPTED at 15 s, PREPARING at 45 s, OUT_FOR_DELIVERY at 90 s and DELIVERED at 150 s. Label the accelerated clock separately from estimated food arrival. Stop on terminal state, hidden page or logout. Refresh on return. Optional push replaces polling when enabled.
- Only the server determines can_cancel. Ask which order when several are active. Recheck under lock at confirmation. Cancellation at 44 seconds can succeed and at 45 seconds must fail. A cancelled order remains terminal.

## 8. Security, privacy and degraded operation

Apply the [OAuth design](MCP_OAUTH.md) to every entry point. Use the backend session cookie, origin and CSRF checks for mutations, exact callback routing and per-user resource grants. Serve private responses with no-store caching. Do not grant the browser direct database roles, raw OAuth credentials or private confirmation material. Render untrusted names as text. Keep injected descriptions out of prompts, trace details and clipboard exports. On logout invalidate session state, abort streams, clear timers and ignore late responses.

| Failure | Behaviour |
|---|---|
| Model unavailable or malformed output | Show retry, preserve cart and allow already permitted manual MCP controls. No inferred action |
| Permission denied or expired | Explain the missing permission, request access and restore state. Require fresh intent for any write |
| Closed restaurant, diet conflict or unsupported allergy | Explain the blocker, retain removable lines, never auto-substitute |
| Cart changed elsewhere | Invalidate displayed terms, fetch the new cart and request a new decision |
| Trace storage unavailable | Mark Activity incomplete. Recover from committed operation records. Never repeat a transaction |
| Database or MCP unreachable | Disable writes and label last-known data stale. Keep a recovery action |
| Proxy buffers the stream | Detect missing intermediate events in deployment checks. Fetch final snapshot if interrupted |
| Browser offline | Retain visible state with an offline banner. Do not queue purchases or approvals for later |

## 9. Capacity, telemetry and deployment

Initial topology is one container serving Vite assets and FastAPI with managed Postgres. Keep the ASGI worker asynchronous, release DB connections before waiting on Gemini or MCP, bound the connection pool and reserve capacity for internal tool calls. Never keep a database transaction open for the lifetime of a stream. Serve SPA fallbacks only for browser routes, after API, OAuth discovery and MCP routes.

**Sizing exercise.** For 50 simultaneously visible receipts at five-second polling, expect about 10 tracking requests per second. Twenty concurrent conversations completing one turn per 20 seconds with three tool calls each add roughly three MCP requests per second on average. These are test assumptions. Measure bursts separately, including slow model responses. Protect capacity with per-owner limits, bounded read retries and jittered polling. Add worker replicas only after testing shared session, operation and turn recovery across workers.

| Signal | Proposed acceptance or response |
|---|---|
| Submit to first visible progress | Warm p95 at most 1 second. Measure separately from model first text |
| Committed event to visible cart | p95 at most 250 ms in a foreground tab |
| Duplicate order, wrong-owner disclosure or forbidden write | Zero tolerated. Stop release and investigate any occurrence |
| Unknown checkout outcome, frame gaps, incomplete traces | Count by release and outcome. Investigate unresolved operations before enabling further writes |
| Agent quality | Track task success, violations, calls, latency and measured cost across the original 40 intents. Keep operational metrics separate from Activity |

Correlate turn, request, tool and operation IDs in restricted logs. Exclude free text, addresses, tokens and dietary details from aggregate telemetry. Store timestamps in UTC and display IST. Deploy additive migrations before the UI, verify readiness and stream delivery through the real proxy, and retain the previous image. Roll back on broken session isolation, authorization, stream decoding or checkout. Preserve committed orders and use compatible schema changes during rollback.

## 10. Verification and delivery order

| PRD coverage | Verification | Required evidence |
|---|---|---|
| M1 and journey A | Two users, denied scopes, logout, account switch, incompatible profile change | No stale private view, no cross-owner read, old review rejected |
| M2 and journeys B–C | Combined dish predicates, duplicate names, zero spice, closed R013, quantities and failed swaps | One committed cart, correct ETA and totals, rejected writes preserve prior state |
| M3 and journey F | Auth0 Inspector connection plus two fresh evaluator profiles | Eight discoverable tools with proper grants, no evaluator redirect |
| M4 and web | Ambiguity, mid-stream tab change, fragmented Unicode, delayed events, Stop, reload and reconnect | One logical turn, accurate trace, no duplicate tool write |
| M5 and journey D | All eight injected listings, allergy conflicts, ₹2,000 and ₹2,001, expiry, stale address, simultaneous placement and response loss | Correct approval stages, zero unsafe writes, at most one receipt |
| Journey E | Two active orders, cancel at 44/45 seconds, reload after delivery | Correct selection, terminal state and accessible history |
| Activity and accessibility | Cursor gaps, sanitized copy, foreign event lookup, mobile drawer, keyboard and screen reader | No private leakage, all actions reachable at 360 px |
| M6 and release | Run all 40 supplied intents when possible, minimum 25. Test in incognito against production | Publish actual metrics, failures, live client evidence and known limits |

Build in dependency order. First implement session restoration and typed snapshots. Next connect Chat and Activity to one reducer. Then add manual controls, server-backed review and receipt reconciliation. Finish with tracking, accessibility, load checks and deployment verification. Follow the [implementation plan](superpowers/plans/2026-12-22-twiggy-genie.md) for the full project schedule.
