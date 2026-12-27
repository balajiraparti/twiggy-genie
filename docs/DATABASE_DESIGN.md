# Twiggy Genie | PostgreSQL database design

The [learning migration](../backend/genie/jobs.sql) adds a private work queue keyed by owner, conversation, turn and job type, a due-time index, and an episode generation for personal orders. New account creation enables memory explicitly. Existing accounts retain their settings.

The [Genie migration](../backend/genie/schema.sql) adds owner-scoped conversations, turns, settings, preference facts and episodes. [pgvector](../backend/genie/vector.sql) stores a generated 24-dimensional vector alongside each fact. See [Genie runtime](GENIE.md) for actual retention and deletion rules.

**Implementation note.** The initial [private schema](../backend/schema.sql) uses psycopg and a transactional version check. The normalized tables below describe a target model. In v1, the account row holds the profile, token digest, current cart, constraints, offer and review binding. JSONB stores line quantities by dish ID and immutable receipt snapshots. A per-account row lock serializes commands. The unique order cart ID and the owner/request primary key in operations prevent duplicates. There are no browser grants or direct Data API calls.

The API signs cursors and derives each private confirmation from a per-account key and a random nonce. Only a digest sits in the review. Successful operations retain the nonce to reconstruct a retried response. Treat database access as privileged. Before public rollout separate key management and scope database roles, retention and limits to the deployment.

**Design v1 · Supabase Postgres, SQLAlchemy, Alembic**  
[API contracts](API_DESIGN.md) · [PRD](../PRD.md) · [Architecture](../ARCHITECTURE.md) · [Dashboard](DASHBOARD_SYSTEM_DESIGN.md) · [Dataset audit](../DATASET_ANALYSIS.md)

## 1. Design boundaries

Postgres owns identity mappings, profiles, menus, cart versions, approvals, order history and durable conversation state. Supabase Auth owns diners' passwords (Auth0 is kept for outside MCP clients). No payment, real courier or shared-cart tables are needed. The six dataset files supply catalogue and evaluation fixtures only. This is a design for migrations and integration tests. It makes no changes to a live database.

**Conventions.** Use a private application schema. Unless specified, id is a server-generated UUID primary key, foreign keys use the referenced type, fields are NOT NULL, and timestamps are timestamptz in UTC. A trailing ? means nullable. created_at defaults to database time. Update updated_at on mutable business rows. Use bigint for versions, sequences and whole-rupee totals, integer for unit prices, numeric(2,1) for ratings and numeric(9,6) for coordinates. Use text with named CHECK constraints for bounded vocabularies. Never trust client timestamps for approval or cancellation deadlines.

## 2. Relationships

```mermaid
erDiagram
    USERS ||--o| PROFILES : configures
    USERS ||--o{ OAUTH_SESSIONS : authenticates
    USERS ||--o{ CREDENTIALS : evaluates
    USERS ||--o{ CARTS : owns
    RESTAURANTS ||--o{ DISHES : offers
    RESTAURANTS o|--o{ CARTS : supplies
    CARTS ||--o{ CART_ITEMS : contains
    DISHES ||--o{ CART_ITEMS : identifies
    CARTS ||--o{ EDIT_OFFERS : proposes
    CARTS ||--o{ CONFIRMATIONS : previews
    CONFIRMATIONS ||--o| REVIEW_BINDINGS : protects
    CONFIRMATIONS ||--o| ORDERS : authorizes
    CARTS ||--o| ORDERS : converts
    USERS ||--o{ ORDERS : places
    ORDERS ||--|{ ORDER_ITEMS : snapshots
    USERS ||--o{ OPERATIONS : requests
    USERS ||--o{ CONVERSATIONS : owns
    CONVERSATIONS ||--o{ TURNS : sequences
    TURNS ||--o{ MESSAGES : records
    TURNS ||--o{ TRACE_EVENTS : explains
    EVAL_RUNS ||--o{ EVAL_CASES : measures
```

Each owner-scoped parent referenced by owner plus ID exposes UNIQUE(owner_id,id). Use composite foreign keys on children to prevent attaching another user's cart, conversation, review or order. Carry restaurant_id on cart lines to enforce membership. One user may have many conversations but only one active cart. Historical orders survive deletion of conversations and expiry of sessions.

## 3. Schema catalogue

### 3.1 Identity and catalogue

| Table | Columns beyond conventions | Constraints and lifecycle |
|---|---|---|
| users | kind WEB or EVAL, issuer?, subject?, disabled_at?, created_at | Unique non-null issuer/subject pair. WEB requires both. EVAL requires neither. Never merge by email |
| profiles | owner_id PK → users, city, address, lat, lng, location_source, diet, allergens text[], allergens_acknowledged bool, budget bigint?, revision, updated_at | At most one per user. Absent during onboarding. Revision starts at 1. Empty allergen lists require acknowledgement |
| oauth_sessions | owner_id, session_digest, client_id, encrypted_grant, scopes text[], resource, expires_at, revoked_at?, created_at | Unique digest. WEB only. Keep the session secret and raw tokens out of logs. Purge expired grants |
| oauth_requests | state_digest PK, verifier_ciphertext, nonce_digest, issuer, return_path, expires_at, used_at? | One-use pre-login record. Use an allowlisted local return path. Can exist before a user |
| credentials | owner_id, token_digest, resource, scopes text[], expires_at, revoked_at?, created_at | EVAL only, unique digest, proposed 24-hour lifetime. Check exact resource and current owner status |
| catalogue_releases | revision bigint PK, dataset_version, source_digest, imported_at | Unique source digest for identical imports. Update revision transactionally on material changes |
| restaurants | id text PK, name, city, cuisine, description, lat, lng, rating, open_hours, is_open bool, price_band smallint, revision | ID matches ^R[0-9]{3}$. Price band 1–4. Validate time ranges including overnight. A restaurant is open only when is_open is true and the India time is inside open_hours |
| dishes | id text PK, restaurant_id → restaurants, name, veg_type, jain_friendly bool, spice_level smallint, allergens text[], price integer, prep_minutes integer, rating, revision | ID matches ^D[0-9]{4}$. UNIQUE(restaurant_id,id). No uniqueness on name. Positive price and prep, spice 0–5. Jain implies veg |

**Field domains.** City is one of Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune. Diet is veg, jain, eggetarian or nonveg. Dish veg_type is veg, egg or nonveg. Allergen arrays contain only dairy, gluten, soy, peanut, tree_nut, egg and shellfish. Store sorted distinct tags, reject NULL elements and distinguish missing data from an empty list. Validate membership in SQL and canonical ordering on input. Ratings 0–5, lat −90…90, lng −180…180. location_source is MANUAL or DEMO. Require nonblank name and address, positive budget when present, nonnegative revisions and bounded strings. Check owner kind through a composite key or transaction, never a cross-table CHECK.

### 3.2 Cart, approval and orders

| Table | Columns beyond conventions | Constraints and lifecycle |
|---|---|---|
| carts | owner_id, restaurant_id? → restaurants, state, version, restrictions jsonb, budget_override?, created_at, updated_at | ACTIVE or CONVERTED. Version starts at 0. UNIQUE(id,restaurant_id). One ACTIVE row per owner. Empty cart has null restaurant and no previous budget exception |
| cart_items | cart_id, restaurant_id, dish_id, quantity smallint, line_constraints jsonb, added_at | PK(cart_id,dish_id). FK(cart_id,restaurant_id) → carts(id,restaurant_id). FK(restaurant_id,dish_id) → dishes(restaurant_id,id). Quantity 1–99 |
| edit_offers | owner_id, cart_id, cart_version, profile_revision, kind, proposed_edit jsonb, fingerprint, proposed_cap?, state, expires_at, resolved_at? | BUDGET or REPLACE_RESTAURANT. Bind exact proposed edit and owner. Cannot relax a hard constraint. Single-use |
| confirmations | owner_id, cart_id, cart_version, profile_revision, token_digest, stage, parent_id?, snapshot jsonb, total, state, issued_at, expires_at, resolved_at? | Unique digest. At most one PENDING review per cart. FIRST has no parent. SECOND references a FIRST for same owner/cart, identical terms and deadline. Unique parent_id when present |
| review_bindings | confirmation_id PK → confirmations, owner_id, conversation_id, review_ref, secret_ciphertext, expires_at | Genie only. Unique public reference. No plaintext secret in a turn, trace or operation. Remove on resolution or expiry |
| orders | owner_id, cart_id, restaurant_id, confirmation_id, destination_snapshot jsonb, restaurant_name, total, eta_minutes, placed_at, cancelled_at? | Unique cart_id and unique final confirmation_id. Enforce same owner and restaurant as cart, same cart and owner as confirmation. Total positive. No mutable delivery status column |
| order_items | order_id → orders, line_no integer, dish_id, name, quantity, unit_price, line_total generated, dietary_snapshot jsonb | PK(order_id,line_no), UNIQUE(order_id,dish_id). Copy original ID and facts. Positive unit price, quantity 1–99, line_total = unit_price::bigint × quantity. Immutable |
| operations | owner_id, request_id text, action, payload_fingerprint, status, lease_epoch bigint, lease_until?, result_ref?, order_id?, error_code?, created_at, updated_at | PK(owner_id,request_id). Compare action and normalized payload before replay. Owner-scoped FK to linked order. No private token in result |

**Snapshot contract.** Version each JSON object. Validate object type and required keys at write time. A review contains ordered line IDs, quantities, unit prices, dietary tags, restaurant ID, availability, profile and cart revisions, precise delivery terms, restriction set, ETA, applicable fees and total. Protect sensitive address data. Quote total equals the line sum, with zero fees. Recompute from current records under lock. A changed material fact requires a new review. The second challenge may change only stage, ID and issue time. An order copies accepted terms. Historical receipts never join live menu prices.

**Cross-row rules.** Use deferred constraint triggers or a restricted transactional write function for invariants a row CHECK cannot express. Enforce nonempty orders, exact sum of line totals, matching ownership and restaurant, consumed approval, one conversion per cart and no unapproved second stage. Enforce empty cart ↔ null restaurant at commit, allowing intermediate replacement steps. Forbid updates to order snapshots and order lines. Permit a single cancellation timestamp through the cancellation transaction. Do not cascade catalogue deletion into receipts.

### 3.3 Conversation, trace and evaluation

| Table | Columns beyond conventions | Constraints and lifecycle |
|---|---|---|
| conversations | owner_id, title, next_turn_seq, next_message_seq, next_trace_seq, selected_dish_id?, pending_kind?, pending_ref?, updated_at | Owner-scoped. Pending decisions point to protected server state. No approval by transcript alone |
| turns | owner_id, conversation_id, turn_id text, turn_seq, input_fingerprint, status, interaction_kind, safe_output?, last_seq, started_at, finished_at?, stop_requested_at? | PK(conversation_id,turn_id), unique conversation and turn_seq. At most one active generation per conversation. Manual actions get a correlated interaction |
| turn_operations | owner_id, conversation_id, turn_id, request_id | PK(owner_id,conversation_id,turn_id,request_id). FK to matching turn and owner-scoped operation. One turn may dispatch several writes |
| messages | owner_id, conversation_id, turn_id, message_seq, role, safe_content, created_at | Unique conversation and message_seq. Role USER or ASSISTANT. Final text stored once. Never persist model internals |
| trace_events | event_id UUID PK, owner_id, conversation_id, turn_id, trace_seq, event_type, call_id?, parent_event_id?, source, outcome, reason_code?, duration_ms?, schema_version, safe_payload jsonb, occurred_at | Unique conversation and trace_seq. Composite FK to matching turn. Nonnegative duration. Append sanitized logical events only |
| eval_runs | model, config jsonb, seed_revision, started_at, finished_at?, status | Restricted runner access. Record prompt version, model identifier and pricing basis |
| eval_cases | run_id, case_id, attempt, status, passed?, violations jsonb, tool_count, latency_ms, usage?, cost numeric(14,6)?, safe_evidence jsonb | PK(run_id,case_id,attempt). Counts, duration and known cost nonnegative. Missing cost stays null. No expected answers in runtime context |

For turns expose UNIQUE(owner_id,conversation_id,turn_id) for child foreign keys. Message and trace rows reference the same owner and conversation as their turn. Use restrictive FKs for orders and active operations. Cascade conversation deletion only into dependent messages, trace events, turn links and turns after unresolved writes have been reconciled. Revoke pending Genie review bindings before deletion. Order and operation records remain independent.

## 4. State transitions

All transitions are conditional writes with the expected source state. Terminal transitions are idempotent only where explicitly specified. Time-based validity is checked during each use even if no cleanup job has run.

| Entity | Allowed transitions and guards |
|---|---|
| Onboarding and identity | Missing profile → complete profile on validated save. Enabled user → disabled blocks new activity. OAuth request unused → used or expired. Session and evaluator credential active → revoked or expired. Renewal creates fresh authority |
| Cart | New ACTIVE v0 → ACTIVE v+1 per committed change → CONVERTED on successful placement. Create a new empty ACTIVE cart in the same transaction. Clearing an active cart is an edit |
| Offer | PENDING → ACCEPTED, DECLINED, SUPERSEDED or EXPIRED. Accept only on matching edit, revisions and explicit decision |
| Approval | PENDING FIRST → CONSUMED for total ≤ ₹2,000, or CHALLENGED plus PENDING SECOND for total > ₹2,000. PENDING SECOND → CONSUMED. Either pending stage → DECLINED, SUPERSEDED or EXPIRED. Consumed means a committed order exists |
| Operation | PENDING → COMMITTED or REJECTED. Expired lease → UNKNOWN until reconciled. UNKNOWN → COMMITTED, REJECTED or PENDING only after checking for durable effects and fencing the former writer |
| Conversation decision | NONE → CLARIFY, BUDGET, REPLACE, REVIEW, SECOND_REVIEW or CANCEL. REVIEW may advance to SECOND_REVIEW. Resolution, expiry or context change clears the decision. Scope each decision to its turn and target |
| Turn | ACCEPTED → RUNNING → COMPLETED, FAILED or INTERRUPTED. ACCEPTED or RUNNING → STOP_REQUESTED → STOPPED or COMPLETED if already committed. An unanswered clarification ends the turn with a pending conversation decision |
| Evaluation | Run QUEUED → RUNNING → COMPLETED, FAILED or CANCELLED. Case PENDING → RUNNING → PASSED, FAILED, ERROR or TIMEOUT. A rerun adds an attempt |
| Trace | Append → retention deletion. Display running and finished rows by pairing call_id. No in-place rewrite of evidence |

### Order lifecycle

```mermaid
stateDiagram-v2
    [*] --> PLACED
    PLACED --> ACCEPTED: 15 seconds
    ACCEPTED --> PREPARING: 45 seconds
    PREPARING --> OUT_FOR_DELIVERY: 90 seconds
    OUT_FOR_DELIVERY --> DELIVERED: 150 seconds
    PLACED --> CANCELLED: Confirmed cancellation
    ACCEPTED --> CANCELLED: Before 45 seconds
```

All thresholds are elapsed from placed_at. Derive the latest state at read time with one observation timestamp. If cancelled_at is present return CANCELLED regardless of later time. Enforce placed_at ≤ cancelled_at < placed_at + 45 seconds when set. Evaluate database wall time after acquiring the cancellation lock. A transaction that began at second 44 but acquired its lock at second 45 must fail. No scheduler is required for correct status after a restart.

## 5. Index plan

Primary keys and unique constraints already create indexes. Avoid duplicating those. Proposed additional B-tree indexes unless specified otherwise.

| Table | Index keys or predicate | Query or invariant |
|---|---|---|
| users, credentials, oauth_sessions | Unique (issuer,subject), token_digest and session_digest on respective tables | Identity lookup |
| credentials, oauth_sessions, oauth_requests | expires_at on each and owner_id on sessions and credentials | Expiry and revocation |
| restaurants | (city,cuisine,id) WHERE is_open | Local filter. Measure before adding more at 120 rows |
| dishes | (restaurant_id,price,id) plus existing unique (restaurant_id,id) | Menu price and ID pagination. Existing cart_items PK serves cart reads |
| carts | UNIQUE(owner_id) WHERE state='ACTIVE' | One current cart across tabs |
| confirmations | UNIQUE(cart_id) WHERE state='PENDING', (expires_at) WHERE state='PENDING', unique token_digest and parent_id | Atomic review replacement and expiry |
| review_bindings, edit_offers | Unique review_ref on bindings, (cart_id,cart_version) WHERE state='PENDING' on offers | Resolve safe approval and invalidate offers |
| orders | (owner_id,placed_at DESC,id DESC), unique cart_id and confirmation_id | History keyset and duplicate prevention |
| operations | (status,lease_until) WHERE status IN ('PENDING','UNKNOWN') | Reconciliation scan |
| conversations | (owner_id,updated_at DESC,id DESC) | Recent chats |
| turns | UNIQUE(conversation_id) WHERE interaction_kind='GENERATION' AND status IN ('ACCEPTED','RUNNING','STOP_REQUESTED') | One active turn |
| messages, trace_events | Existing unique (conversation_id,message_seq) and (conversation_id,trace_seq), plus trace_events(occurred_at) | Transcript, reconnect and retention |
| turn_operations | (owner_id,request_id) | Reverse lookup from operation |
| eval_cases | Existing run-first primary key | Metrics by run |

Use a normal expiry column with a stable state predicate. Never depend on current time inside a partial-index predicate. Before issuing a fresh review, mark old pending rows expired or superseded. Evaluate additional text or allergen indexes only after representative query plans show a need. Use EXPLAIN (ANALYZE, BUFFERS) on staging for common pages, tied sort keys and worst-case filters.

## 6. Transaction catalogue

**Default protocol.** Use READ COMMITTED with explicit row locks, uniqueness and version comparisons. For an operation reserve (owner_id,request_id) once with a bounded lease. On conflict compare the action and canonical payload before proceeding. Lock the operation row and verify its current lease before committing effects. Use a dedicated lease_epoch counter as a fencing value, incremented on reassignment. A stale worker cannot finalize an operation. Keep transactions short. Never hold a connection while waiting for Gemini, OAuth, a user, MCP transport or browser streaming.

Use a consistent order when multiple resources are needed: operation → user/profile → cart → restaurants by ID → dishes by ID → offers/approvals → order → conversation → turn. Read initial candidate IDs without locks, then verify them again under lock. Use the user row to serialize first profile or cart creation. A read-only snapshot may use a single query or a short repeatable-read transaction. Retry serialization failures and deadlocks under the same operation ID with bounded backoff. Never blindly retry an uncertain checkout.

| Transaction | Atomic work, checks and outcome |
|---|---|
| T01 Catalogue import | Validate all JSON rows and references in staging, compare CSV, lock import revision, upsert by stable ID, record source digest and publish together. Roll back on failed counts or invalid rows. Never truncate live orders |
| T02 Evaluation provisioning | Insert EVAL user, supplied profile, synthetic location, empty active cart and token digest. Commit before returning the bearer once. A failed transaction exposes no credential |
| T03 Web login and logout | Consume OAuth state once in a short transaction. Exchange code outside the transaction. Upsert unique web identity, session and initial cart atomically. On logout revoke session and clear encrypted grant. Do not delete owner history |
| T04 Profile save | Lock owner, profile and active cart. Match expected revision, validate settings, update revision, invalidate pending offers and reviews, recompute blockers. Leave conflicting lines removable |
| T05 Discovery and tracking reads | Resolve owner and profile. Read joined catalogue and calculate candidate facts from the same rows. For receipts read owner, immutable lines and derived status under one consistent observation |
| T06 Cart mutation | Lock active cart and affected catalogue rows. Compare version, build projected lines, recheck diet, allergies, city, availability, quantity, cap and ETA. Apply all changes, increment version once, invalidate review and record committed result. Failed swap retains original lines |
| T07 Offer | If blocked by a saved budget or restaurant change, persist only a bounded offer and rejection outcome. On separate acceptance with a new key lock and verify the exact proposal, then perform T06 and consume offer together. No consent credit for checkout |
| T08 Preview | Reprice the whole cart, validate eligibility, supersede older pending rows and issue a five-minute FIRST approval with a unique digest and frozen terms. For Genie bind public reference and protected secret. No order yet |
| T09 Decline or edit | Resolve the active owner and stage. Mark approval declined or superseded, remove protected binding and clear matching pending state. Reject any later reuse. An edit and its invalidation commit together |
| T10 High-value first approval | Revalidate pending FIRST and terms. For total > ₹2,000 mark parent CHALLENGED and insert one linked SECOND, using the original expiry. Replace the binding and save challenge outcome. No order or cart conversion |
| T11 Placement | Follow the detailed sequence below. Require FIRST for ≤ ₹2,000 or SECOND for > ₹2,000 |
| T12 Cancellation | Lock owner order. Return existing cancellation on repeat. Evaluate actual time after lock, reject at or after PREPARING. Otherwise set cancelled_at and finalize operation together |
| T13 Conversation and turn | Create or select owner conversation. Deduplicate turn and fingerprint. Allocate sequence, insert accepted turn and user message, set pending reference as appropriate. Release locks before model or tool calls |
| T14 Trace and completion | Allocate trace_seq under conversation lock, insert safe event, commit then publish. At completion store final safe message and terminal outcome once. A broken trace triggers reconciliation and cannot replay commerce |
| T15 Stop, cleanup and deletion | Mark stop_requested conditionally. Preserve committed operations. Reject conversation deletion while unresolved effects exist. Otherwise revoke bindings, clear related traces, messages and turns. Delete expired trace data in bounded batches |
| T16 Recovery | Lock operation, verify lease and inspect committed references. Return saved receipt or blocker, or mark unknown until a safe decision is possible. A missing browser response never means rejection |
| T17 Evaluation | Create run and case attempts separately. Record each measured outcome and usage in its own transaction. Finalize aggregates after all cases reach terminal status |

### T11 placement invariants

1. Require an owner-scoped request key or assign one. A committed identical retry returns the existing receipt. A different request using a consumed token fails.
2. Lock the owner, profile, cart, catalogue facts and approval in order. Verify owner, digest, pending state, correct stage, parent linkage, exact expiry, cart/profile revisions, open restaurant, quantities, dietary checks, delivery terms and recomputed amount.
3. If terms are stale, persist a safe rejection and invalidate that owner's stale approval. A foreign request must never invalidate another owner's approval. No business writes survive an unexpected error.
4. Insert one order and immutable line snapshots. Verify line sum and nonempty receipt. Mark the final approval consumed, erase protected binding, close old cart, create empty active cart, clear related decisions and finalize the operation with order_id. Commit once.
5. Publish the receipt after commit. A crash before commit rolls all these effects back. A crash after commit is recovered by operation lookup. Concurrent placements are serialized by the locked cart and constrained by both unique order keys.

## 7. Access, retention and migration

Use separate migration, runtime and evaluation roles. Keep private tables outside browser-exposed schemas. Restrict runtime writes to approved paths and enforce ownership in every query. Where row-level security is enabled, set a transaction-local owner from the verified principal and test with the actual runtime role. Never rely on a pooled connection retaining a user's identity. Protect grant and address material, store only credential digests, and exclude secrets from backups exported for development.

Expire review bindings promptly, purge expired grants, and retain safe traces for seven days or until earlier conversation removal. Keep orders independent. Retain placement deduplication references for the life of simulated orders. Decide final account and evaluation retention before launch. Do not delete unsettled operations or live assessment accounts during grading.

| Alembic revision group | Change and verification |
|---|---|
| 001 | Identity, domains and catalogue. Validate seed on an empty database |
| 002 | Carts, lines, edit offers, constraints and active-cart uniqueness |
| 003 | Confirmations, orders, snapshots, operation keys and deferred integrity checks |
| 004 | Conversations, turns, messages, trace events, protected bindings and turn-operation links |
| 005 | Evaluation tables, cleanup indexes, least-privilege grants and owner policies |

Apply migrations once before releasing the service. Use additive changes first, backfill in batches, validate constraints, deploy compatible readers and remove old representations in a later release. Test a clean install and upgrade on a disposable Postgres copy. Back up before destructive schema changes. Roll back application images against the compatible schema. Never discard committed receipts to undo an application release.

## 8. Required database tests

- Seed twice. Assert 120 restaurants, 3,000 dishes, 25 per restaurant, no orphans, 430 zero-spice rows and 111 open restaurants. Preserve duplicate dish names and empty allergen arrays.
- Attempt mismatched owner, restaurant, composite FK and invalid enum inserts. Check all fail. Verify price, prep, coordinates, quantity, array, total and timestamp boundaries.
- Race two cart creations, two edits against one version, two previews, two first approvals and two final placements. Require one active cart, one active challenge and at most one receipt.
- Exercise rollback after every placement write and lost response after commit. Retry same and changed payloads under a single key. Test expiry at exactly 300 seconds, price changes, profile changes and revoked access.
- Test 44-second and 45-second cancellation under lock contention. Reload after 150 seconds. Verify immutable line facts after catalogue updates and chat deletion.
- Verify cursor pagination with equal timestamps, late trace delivery, simultaneous turns, retention deletion and login switching under pooled connections. Record actual query plans and failure evidence during implementation.
