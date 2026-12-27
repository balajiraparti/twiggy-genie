# Twiggy Genie | API design

**Implementation note.** The [commerce REST guide](COMMERCE.md), generated FastAPI /openapi.json, [Genie API](GENIE.md) and [FastMCP guide](MCP_SERVER.md) document the running subset. All three use evaluator bearer credentials. Cookie sessions, interactive OAuth and dashboard integration below are still proposals.

**Genie v2 update.** The running [chat contract](GENIE.md) accepts typed controls even when all providers are down. Activity adds greeting, parallel retrieval timing and background learning events. New evaluator profiles enable automatic personalization.

**Contract v1 · Design for implementation**  
[PRD](../PRD.md) · [Dashboard](DASHBOARD_SYSTEM_DESIGN.md) · [Database and transactions](DATABASE_DESIGN.md) · [OAuth](MCP_OAUTH.md) · [Streaming](GENIE_STREAMING.md) · [Activity](ACTIVITY_TAB.md)

## 1. Boundaries and conventions

The assessment fixes POST /api/eval/token, the authenticated /mcp endpoint and eight tool names. The remaining shapes are proposed implementation contracts. Keep the public paths unversioned for the assessment. Publish generated OpenAPI for HTTP routes and inputSchema/outputSchema for tools from shared Pydantic models during implementation. Version streaming payloads separately. Breaking changes require a compatibility period.

| Caller | Entry point | Identity and capabilities |
|---|---|---|
| React dashboard | Same-origin /api routes | Server session, CSRF token on writes, server-held OAuth grant for MCP |
| Genie orchestration | /mcp over Streamable HTTP | User-bound OAuth grant. Same tools as external assistants |
| Pre-registered assistant or Inspector | /mcp | Auth0 access token issued for the canonical MCP resource |
| Assessment client | POST /api/eval/token then /mcp | Fresh synthetic owner. No browser login, OAuth redirect or paid chat access |
| Operations | GET /healthz, GET /readyz | Minimal public status without infrastructure or secret details |

**Notation.** A trailing ? marks optional input. Other fields are required unless a variant says otherwise. IDs are opaque strings to clients. Server record IDs are UUIDs except original R001–R120 and D0001–D3000 keys. Client request_id and turn_id are 1–128 URL-safe characters, unique per logical command. UTC timestamps use RFC 3339. Dates display in IST. Money is integer INR, duration fields state minutes or milliseconds. Return JSON objects in UTF-8, except redirects, empty responses, SSE and MCP protocol frames. No universal success wrapper.

**Request pipeline.** Set a correlation ID. Enforce HTTPS, allowed origin, route-specific authentication, CSRF on session mutations, body size and content type. Parse strict fields, reject unknown keys and user_id overrides, then authorize the object and action. Normalize aliases before matching. Check idempotency, revision and domain rules under the database locks in the [transaction catalogue](DATABASE_DESIGN.md). A successful write is returned only after commit. Proposed web limits are 64 KiB per JSON body, 4,000 characters per chat message, 120 per search, 500 per address. Apply separate SDK transport limits to MCP.

**Response pipeline.** Validate the selected success or error variant, including required fields, ownership, enum values, totals, pagination and safe projections. Return X-Request-ID on application responses and Cache-Control: no-store on private data. Never serialize ORM rows directly. If response validation fails after a commit, record the operation reference, return a safe failure and reconcile before retry. Never report rollback without evidence.

## 2. Authentication and session endpoints

| Method and path | Request and checks | Success | Failure |
|---|---|---|---|
| POST /api/auth/signup and /api/auth/password | JSON email and password. A browser Origin must be the app's own | 200 with signed_in and onboarding_complete, plus the session cookie. Sign-up answers confirmation_required if Supabase still confirms email | 401 INVALID_CREDENTIALS, 403 EMAIL_NOT_CONFIRMED, 409 EMAIL_TAKEN, 422 invalid input or weak password, 429, 503 |
| GET /api/auth/login | return_to? must be a local allowlisted route. Create one-use state, nonce and PKCE S256 verifier | 302 to Auth0 hosted sign-in, registration or recovery | 400 invalid destination |
| GET /api/auth/callback | state plus code or provider error. Check stored transaction, issuer, nonce, callback, resource and verifier | Exchange server-side, resolve (issuer, subject), rotate Secure HttpOnly SameSite=Lax cookie, 303 to saved page | 400 invalid or replayed state, 403 declined grant, 503 provider failure. No order retry |
| GET /api/session | Session cookie | 200 display_name, onboarding_complete, capabilities[], csrf_token, server_time | 401 signed out |
| POST /api/auth/logout | Session and X-CSRF-Token | 204 revoke local session, clear cookie, discard delegated grants. Repeat clears cookie | 403 CSRF failure |
| GET /.well-known/oauth-protected-resource/mcp | Public discovery | 200 resource, authorization_servers[], scopes_supported[], bearer_methods_supported | 503 invalid deployment configuration |
| POST /api/eval/token | Public assessment profile below | 200 exactly one token field | 422 invalid profile, 429 limited, 503 unavailable |
| GET /healthz, GET /readyz | Public, no input | 200 {"status":"ok"} when live or ready respectively | 503 {"status":"unavailable"} if readiness checks fail |

Use [Auth0 discovery and the MCP OAuth contract](MCP_OAUTH.md) for hosted authorization, token exchange, refresh and issuer keys. Use resource equal to the exact public HTTPS /mcp URL on authorization and token exchange. Validate trusted signature, issuer, intended audience, subject, expiry and scopes. Do not accept an ID token or a browser cookie on /mcp. Reauthorization never counts as purchase consent. Missing or invalid MCP credentials return HTTP 401 with a Bearer WWW-Authenticate challenge and absolute resource_metadata URL. Insufficient scope returns 403 with insufficient_scope, required scope and metadata URL.

### Assessment example

POST /api/eval/token with Content-Type application/json

```json
{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}
```

HTTP 200

```json
{"token":"<opaque-test-bearer>"}
```

Send Authorization: Bearer <opaque-test-bearer> on each /mcp request. Every successful POST creates a distinct principal, profile, empty cart and expiring credential in one transaction. Two identical bodies must produce different credentials and no shared history. Do not apply mutation deduplication here. Omitted budget means no default cap. City-only input uses an explicit demo location. Restrict this endpoint to assessment deployments and rate-limit it without blocking a complete 40-case run.

## 3. Shared resource shapes and validation

| Shape | Fields and invariants |
|---|---|
| Profile | city, diet, allergens[], budget?, address, lat, lng, location_source, allergens_acknowledged, revision. New web user may have profile=null until first save. Evaluator supplies city, diet, allergens and optional budget only |
| Restaurant | restaurant_id, name, city, cuisine, rating, is_open, open_hours, price_band. Exclude raw description from assistant and trace results |
| Dish | dish_id, restaurant_id, name, price, veg_type, jain_friendly, spice_level, allergens[], prep_minutes, rating, eta_minutes, eligible, blockers[]. Distinguish restaurant rating from dish rating |
| Line | dish_id, name, quantity, unit_price, line_total, blockers[]. Quantity 1–99 and line_total = quantity × unit_price |
| Cart | cart_id, version, restaurant_id nullable, lines[], total, eta_minutes nullable, effective_cap nullable, blockers[]. Empty cart has zero total, no restaurant or ETA |
| Review | Cart snapshot, destination_summary, expires_at, stage FIRST or SECOND, requires_second_confirmation. MCP returns confirmation_id. Browser gets only review_ref |
| Receipt | order_id, restaurant_id, immutable lines, total, placed_at, destination_summary, eta_minutes, status, can_cancel, simulated=true |
| Tracking | order_id, status, timeline[] of state and time, eta_minutes, can_cancel, observed_at. No future states presented as completed |
| Page | items[], next_cursor nullable, has_more. Empty success is an empty array, null cursor and false |

**Profile checks.** Cities are Bengaluru, Mumbai, Delhi, Hyderabad, Chennai and Pune. Diet is veg, jain, eggetarian or nonveg. Normalize and deduplicate dairy, gluten, soy, peanut, tree_nut, egg and shellfish. Unknown tags fail explicitly. An empty list on web requires acknowledgement. Budget is a positive integer or absent. Coordinates must be finite and in geographic bounds. Demo coordinates are computed by the server. Never change the saved diet, allergies or address from a tool argument.

**Search filters.** Optional query, cuisine, veg_only, max_price, min_rating, min_dish_rating, min_spice, max_spice, max_eta_minutes, exclude_allergens[], limit, cursor. Use inclusive integer bounds, ratings 0–5, spice 0–5 with min ≤ max. Reject nonpositive ETA or price. The query “under ₹300” maps to 299. Filters must hold on the same eligible dish in the profile city. Match only open restaurants in search. A closed menu remains readable with disabled ordering. Rank by dish rating descending, ETA ascending, price ascending and dish ID ascending. Rank each restaurant using its first eligible dish. Apply cart-level limits again on edits.

### Pagination

Use opaque cursor pagination. Default search and lists to 20, menu to 25, activity and transcript to 50. Accept 1–100 and reject invalid limits. The UI displays at most three dish names at once. A search page of restaurants is distinct from a group of suggestions.

| Collection | Stable order and cursor contents |
|---|---|
| Restaurant results | Best eligible dish sort tuple, then restaurant_id. Include search fingerprint, profile and catalogue revisions |
| Menu | dish_id ascending within restaurant and filters |
| Conversations | updated_at descending, conversation_id descending. Refresh top page after activity changes ordering |
| Messages | message_seq ascending. Request before for older pages |
| Activity | trace_seq ascending. No cursor returns newest page in chronological order. before for older or after for backfill, never both |
| Orders | placed_at descending, order_id descending. Exact order_id lookup excludes pagination |

Bind cursors to owner, endpoint, direction, filters and last sort key. Use server-authenticated opaque cursors with no exposed sensitive values. Fetch limit + 1, emit at most limit, derive next_cursor from the last returned boundary in the requested direction. Use the earliest returned sequence for backward pages. Clients deduplicate by resource ID. Reject malformed or mismatched cursors with 400 INVALID_CURSOR. For expired or stale ranking inputs return 409 CURSOR_STALE and restart page one. No unbounded collection reads.

## 4. Dashboard HTTP endpoints

All routes below require a web session. Unless noted, success is 200. Mutations require X-CSRF-Token. New conversations use request_id, chat uses turn_id, manual actions use request_id. Profile saves use expected_revision. Object lookup always includes owner.

| Method and path | Request | Success response | Key checks |
|---|---|---|---|
| GET /api/profile | None | profile or null, onboarding_complete | Only current account |
| PUT /api/profile | Full editable Profile plus expected_revision, zero for first save | profile, cart_blockers[], review_invalidated | 409 stale revision. Recheck cart and invalidate old terms on material change |
| GET /api/conversations | limit?, cursor? | Page of conversation_id, title, updated_at | Sanitized titles |
| POST /api/conversations | request_id | 201 conversation_id, created_at | No cart reset |
| GET /api/conversations/{id} | before?, limit? | messages Page, active_turn nullable, pending_review nullable, trace_cursor | Old history never restores an expired approval |
| DELETE /api/conversations/{id} | confirmed=true | 204 | 409 unresolved operation. Delete messages and traces, preserve orders and active cart |
| POST /api/chat | Chat command below | SSE stream | 409 TURN_BUSY or key conflict. Reject missing or multiple command variants |
| GET /api/conversations/{id}/turns/{turn_id} | None | status, safe_output, last_seq, operation_refs[], next_action | Validate turn belongs to conversation |
| POST /api/conversations/{id}/turns/{turn_id}/stop | Empty object | 202 stop_requested or 200 existing terminal outcome | Repeat safe. Does not cancel committed orders |
| GET /api/conversations/{id}/activity | before? or after?, limit?, event_type?, tool?, outcome?, query? | Page of trace summaries and trace_seq | Search sanitized payloads only |
| GET /api/conversations/{id}/activity/{event_id} | None | event_id, turn_id, source, safe_payload, outcome, occurred_at, duration_ms? | Foreign or removed events return 404 |
| POST /api/actions/{tool} | conversation_id, request_id, arguments, expected_version? | result, trace_cursor, request_id | Only search_restaurants, get_menu, view_cart, add_to_cart, preview_order and track_order. Require version on edits and preview |
| GET /api/operations/{request_id} | None | status, action, updated_at, order_id? or safe error | Never recover by guessing the latest order. 404 alone cannot prove rollback |
| GET /api/orders | cursor?, limit? or order_id | Page of Receipt or one Receipt for exact lookup | Current status via track_order |

**Chat union.** Submit exactly one of message or action. An action has type confirm, decline, confirm_cancel, decline_cancel accept_budget, accept_replacement or decline_offer. Confirm and decline bind review_ref and stage. Cancellation binds order_id and a pending decision reference. Replacement acceptance and offer decline bind the current offer reference. A budget acceptance binds an offer reference and proposed amount. No arbitrary client-supplied tool execution. A text response follows the same pending-action checks. The server retains the original confirmation secret.

```json
{"conversation_id":"1138b840-7a73-45e1-98cd-08180b5d9419","turn_id":"turn_41","message":"Make it two"}
```

Illustrative first frame of a 200 text/event-stream response

```text
id: turn_41:1
event: progress
data: {"schema_version":1,"conversation_id":"1138b840-7a73-45e1-98cd-08180b5d9419","turn_id":"turn_41","seq":1,"emitted_at":"2026-12-22T14:00:00Z","payload":{"phase":"accepted","label":"Checking your cart"}}

```

Apply the [full event contract](GENIE_STREAMING.md). Distinguish per-turn frame seq from durable conversation trace_seq. On a stream gap fetch the turn, activity after the last durable cursor, cart and outstanding operation. A healthy stream ends with one done. After headers, emit error then done when possible. Repeat of the same turn returns its stored state without regenerating it.

## 5. Commerce adapters and MCP tools

REST adapters below are internal, authenticated service interfaces. Require a trusted service identity and a verified delegated principal with the corresponding permission. Do not expose these as alternative browser checkout routes. MCP and REST invoke the same domain functions. The table specifies shared arguments and output schemas. REST reads accept query parameters and path IDs. Writes accept JSON. MCP calls put fields in arguments. Path IDs and tool fields must agree if both appear.

| MCP name and scope | REST mapping | Arguments | Result and domain checks |
|---|---|---|---|
| search_restaurants · catalog:read | GET /api/restaurants | Search filters | Page of restaurants with matching_dishes[]. No match is success |
| get_menu · catalog:read | GET /api/restaurants/{id}/menu | restaurant_id, optional filters | restaurant and dishes Page. Unknown restaurant → NOT_FOUND |
| view_cart · cart:read | GET /api/cart | {} | Cart with refreshed blockers |
| add_to_cart · cart:write | POST /api/cart/items | operation?, dish_id?, quantity?, replacement_dish_id?, expected_version?, request_id?, constraints?, offer_id? | Cart. Recheck profile, allergens, availability, restaurant, whole total and ETA |
| preview_order · orders:preview | POST /api/orders/preview | expected_version?, request_id? | Review with five-minute validity. Empty or blocked cart cannot issue a valid ID |
| place_order · orders:place | POST /api/orders | confirmation_id, request_id? | Receipt or SECOND_CONFIRMATION_REQUIRED challenge. Reject missing, stale, foreign, expired or consumed ID |
| get_order_history · orders:read | MCP only | limit?, cursor? | Owner's delivered orders and favourites. Read only |
| track_order · orders:read | GET /api/orders/{id} | order_id | Tracking. Owner only |
| cancel_order · orders:cancel | POST /api/orders/{id}/cancel | order_id, request_id? | order_id, status CANCELLED, cancelled_at. Repeat returns same cancellation. TOO_LATE at PREPARING or later |

**Edit variants.** Default add requires dish_id and defaults quantity to 1. Set requires dish_id and absolute quantity. Remove requires dish_id. Clear takes no line fields. Swap requires source dish_id and replacement_dish_id, preserving quantity. replace_restaurant requires dish_id, quantity and an offer_id bound to the proposed replacement and current version. Without an offer, return REPLACE_REQUIRED and a short-lived offer reference. Validate replacements before removing anything. Permit remove or clear to resolve invalid lines. Optional constraints tighten diet, exclusions, max_total, ETA and spice. Explicit restrictions cannot be silently relaxed. BUDGET_EXCEEDED may include a separate owner-bound offer to change a saved default, never to bypass a hard cap.

**MCP wire behaviour.** Use the official SDK for protocol negotiation, discovery, JSON-RPC IDs and tool result encoding. Publish only granted tools and check authorization at invocation. Support application/json and text/event-stream negotiation. Invalid protocol requests use standard JSON-RPC errors. Domain failures use a typed tool error with isError=true and safe content. Return successful structuredContent matching the declared output plus compatible text. A high-value challenge is an expected result variant, never a receipt.

Illustrative tools/call parameters after transport negotiation

```json
{"name":"add_to_cart","arguments":{"dish_id":"D0452","quantity":1,"expected_version":0,"request_id":"edit_01"}}
```

Illustrative structuredContent for a matching Bengaluru profile and a simulated 12-minute trip

```json
{
  "cart_id":"62b5f4fa-36fd-407d-b498-0356bc60cd54",
  "version":1,"restaurant_id":"R019",
  "lines":[{"dish_id":"D0452","name":"Schezwan Fried Rice","quantity":1,"unit_price":286,"line_total":286,"blockers":[]}],
  "total":286,"eta_minutes":27,"effective_cap":500,"blockers":[]
}
```

Example of the first placement result above ₹2,000 for a different eligible cart

```json
{"code":"SECOND_CONFIRMATION_REQUIRED","stage":"SECOND","total":2286,"confirmation_id":"<new-private-id>","expires_at":"2026-12-22T14:05:00Z"}
```

Replace the private ID with a public review_ref before any browser projection. No order exists at this stage. A distinct affirmative turn is necessary. The original deadline stands. External assistants must show terms and collect consent themselves.

### Review and receipt examples

Example fields returned to Chat after preview of the ₹286 cart. The lines and full cart are included in the actual review. The reference can only select a server-side binding for this owner.

```json
{"review_ref":"rv_81","stage":"FIRST","total":286,"destination_summary":"Bengaluru · Demo location","expires_at":"2026-12-22T14:05:00Z","requires_second_confirmation":false}
```

POST /api/chat after the diner presses Confirm

```json
{"conversation_id":"1138b840-7a73-45e1-98cd-08180b5d9419","turn_id":"turn_42","action":{"type":"confirm","review_ref":"rv_81","stage":"FIRST"}}
```

Receipt payload after a successful placement, also available from the owner’s order history

```json
{
  "order_id":"eb145d31-9dcd-45dd-b3e0-d4a7935c33f4","restaurant_id":"R019",
  "lines":[{"dish_id":"D0452","name":"Schezwan Fried Rice","quantity":1,"unit_price":286,"line_total":286,"blockers":[]}],
  "total":286,"placed_at":"2026-12-22T14:01:00Z","destination_summary":"Bengaluru · Demo location",
  "eta_minutes":27,"status":"PLACED","can_cancel":true,"simulated":true
}
```

For SECOND_CONFIRMATION_REQUIRED, return to review with a new public reference and stage SECOND. Never emit receipt until committed. Use a distinct request_id for each mutation within a turn and include those IDs in its operation_refs. For read-only status recovery, GET /api/operations/{request_id} returns PENDING, UNKNOWN, COMMITTED or REJECTED. Only COMMITTED with an order reference is evidence of placement.

## 6. Failures, concurrency and verification

Example REST failure, HTTP 409

```json
{"code":"CART_CHANGED","message":"Your cart changed. Review the updated items.","retryable":false,"request_id":"edit_02","cart_version":4,"next_action":"refresh_cart"}
```

Required error fields are code, message, retryable and request_id. Optional fields include field_errors[] with field and reason, next_action, current revision and a safe offer reference. Keep secrets, SQL details and raw provider output out of errors.

| Status | Examples | Client response |
|---|---|---|
| 400 / 413 / 415 | Malformed JSON, invalid cursor, oversized body, wrong media type | Correct the request |
| 401 / 403 | Signed out, invalid bearer, missing scope, rejected CSRF | Authenticate or request permission. Never continue a purchase automatically |
| 404 / 405 | Missing or foreign object, unsupported method | Return to list or correct method |
| 409 | TURN_BUSY, CART_CHANGED, PROFILE_CHANGED, KEY_REUSED, REVIEW_STALE, TOO_LATE | Refresh authoritative state. Require a new decision for changed terms |
| 422 | DIET_CONFLICT, ALLERGEN_CONFLICT, CLOSED, EMPTY_CART, BUDGET_EXCEEDED, invalid quantity | Explain field or blocker. No partial edit |
| 429 | Throttled token, chat or tool request | Honor Retry-After. Limit separately by IP and principal |
| 500 / 502 / 503 / 504 | Internal failure, invalid upstream output, dependency unavailable, timeout | Bounded retry for reads. Reconcile mutations before retry |

Idempotency uses a unique owner and request_id, with action and canonical payload fingerprint checked on replay. A committed identical retry returns the existing safe outcome. A different body under the same key returns 409. A pending key returns processing status. Secret-bearing results are never replayed from logs. If a challenge is lost, request a new review. The server assigns request IDs when omitted by external tools. Clients must retain their own key for reliable retry of additive changes.

**Contract tests before UI integration**

1. Validate sample requests and both success and failure variants against exported schemas. Reject missing required keys, unexpected fields, wrong types, negative counts and non-finite locations.
2. Verify a fresh evaluator bearer and interactive OAuth independently. Test all scopes, direct calls, stale sessions, owner isolation and no secrets in browser traces.
3. Traverse all result pages with tied ratings, filter changes and empty results. Backfill Activity after reconnect without duplicate rows.
4. Exercise all eight tools and every edit variant. Check ₹299/₹300 strict bounds, ₹2,000/₹2,001 consent, simultaneous checkout, timeouts after commit and cancellation at the cutoff.
5. Test fragmented SSE, repeated turn IDs, malformed provider responses, interrupted Activity and immutable order history. Verify zero writes on rejected commands and exactly one receipt after duplicate delivery.
