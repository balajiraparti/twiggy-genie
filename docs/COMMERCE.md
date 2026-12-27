## Commerce API v1

Run the [setup and HTTP example](../README.md#fastapi-commerce-service). Open /docs for REST parameter types and success responses. The [FastMCP endpoint](MCP_SERVER.md) uses the same commerce handlers and user tokens. All paths below start with /api. Except for evaluator issuance, pass a 24-hour test bearer on every request. Use fictional details. This is an assessment service with simulated orders and no payments.

| Method and path | Contract |
|---|---|
| POST /eval/token | Enable explicitly. Send city, diet, allergens and optional integer budget in INR. Returns a token for a fresh owner. Local process limit of 120 issuances per minute |
| GET /profile | Read profile including revision and location |
| PUT /profile | Send full editable profile, replacing revision with expected_revision. Use location_source demo for a city estimate or manual with lat, lng and address. Acknowledge empty exclusions with allergens_acknowledged. Saves invalidate reviews, offers and budget exceptions. Inspect cart_blockers. The web profile sends manual coordinates after the diner allows the browser to share their location (needs HTTPS or localhost). Send them on every later save, or an estimate replaces them. With location_source demo, the PIN code or area of a typed address is looked up on OpenStreetMap and saved as location_source address; only that and the city leave the server. Data © OpenStreetMap contributors |
| GET /restaurants | Eligible open restaurants in profile city with matching_dishes |
| GET /restaurants/{restaurant_id}/menu | Restaurant summary and paged dishes. A restaurant that is closed (is_open false, or outside open_hours in India time) is left out of search. In the profile city its menu stays readable with eligible=false, and adds, previews and orders fail with CLOSED. Other cities and unknown IDs return 404 |
| GET /cart | Refresh totals, version, constraints and blockers without changing the cart |
| POST /cart/items | Edit the active cart or accept an offer as described below |
| POST /orders/preview | Use expected_version from the cart. Returns terms and a five-minute confirmation_id. Each fresh review replaces the previous one |
| POST /orders | Send confirmation_id only after explicit approval. Returns receipt or SECOND_CONFIRMATION_REQUIRED. No order exists until a receipt contains order_id |
| GET /orders | Newest first. Pass order_id for one exact lookup |
| GET /orders/{order_id} | Current receipt, status, observed_at, can_cancel and completed timeline entries |
| POST /orders/{order_id}/cancel | Cancel before preparation. Repeating after cancellation returns the same cancellation timestamp |
| GET /operations/{request_id} | Successful command lookup for the current owner. Only a place result with order_id proves placement |

### Search and menu

Use query for literal case-insensitive text in restaurant, dish or cuisine. Combine cuisine, veg_only, min_rating (restaurant), min_dish_rating, max_price, min_spice, max_spice, max_eta_minutes and repeated exclude_allergens parameters. Every condition must hold for the same listing. Limits are inclusive. Use 299 for “under ₹300”. Search never returns free-text restaurant descriptions. Results use the best matching dish ordered by higher rating, shorter ETA, lower price and stable ID. The server evaluates up to 500 seeded city listings in memory.

The saved diet always applies. Jain requires vegetarian and Jain-friendly. Eggetarian allows vegetarian and egg listings. Nonveg permits all types. Any overlapping allergen excludes the item. No recorded tags cannot guarantee absence of cross-contact.

Use limit from 1 to 100 and pass next_cursor back as cursor with the same filters. Cursors expire in 15 minutes and depend on the owner's profile revision. Restart after a stale cursor or catalogue change. Default page sizes are 20 for restaurants and orders and 25 for menus.

ETA is maximum preparation time plus rounded-up Haversine travel minutes at 20 km/h. The demo coordinate is the mean of the city's restaurant coordinates. The Bengaluru sample D0452 returned 41 minutes during verification. The standalone React example adds a fixed 12 minutes and can differ.

### Cart and checkout

Send JSON and include expected_version for edits. The version advances after each committed edit, profile change or placement. Operations are add (default quantity 1), set (absolute quantity), remove, clear, swap (replacement_dish_id keeps the quantity within the same restaurant), and replace_restaurant. Each line allows 1–99 portions. Use a dish_id except for clear. Example edits follow.

```json
{"operation":"set","dish_id":"D0452","quantity":2,"expected_version":1,"request_id":"set2"}
```

```json
{"operation":"add","dish_id":"D0452","constraints":{"max_total":300,"max_eta_minutes":45,"exclude_allergens":["peanut"],"min_spice":4}}
```

Constraints can also specify diet and max_spice. They tighten across edits and reset on empty cart or placement. An explicit cap applies to the entire cart. Remove or clear can resolve blockers. A rejected edit leaves lines intact. Every committed edit is also recorded in `twiggy.cart_history`, so dishes that later leave the cart stay in the database. No endpoint reads it yet.

- For REPLACE_REQUIRED, display the proposed change. After approval submit replace_restaurant with the proposed dish_id, quantity, offer_id and a new request_id. A cross-restaurant swap must start with add instead.
- For BUDGET_EXCEEDED, display the amount. The Genie chat and web panel refuse such a change; the API route below remains for direct clients. Only after separate approval repeat the proposed edit with offer_id and a fresh request_id. This covers the specific cart and leaves the saved budget unchanged. Changing restaurants and exceeding budget requires both steps. Offers expire after five minutes.
- Present the preview's itemized terms, total, masked destination, ETA and expiry. On decline discard the ID. On change request a new preview. The first approval above ₹2,000 yields a new ID with the same expiry. Obtain another explicit approval before using it. Clients must collect consent. Possession of the ID alone cannot establish human intent.
- Store a unique request_id per cart, preview, placement stage or cancellation command before sending. Retry the same payload with the same key after a lost response. A successful replay returns the recorded result, which can be historical. Use a fresh read for current status. A 404 on operation lookup does not establish rollback. Offers and failed requests are not committed operation records.

The database clock determines PLACED at 0 seconds, ACCEPTED at 15, PREPARING at 45, OUT_FOR_DELIVERY at 90 and DELIVERED at 150. No background worker is required. Cancellation is terminal before 45 seconds. Later attempts return 409 TOO_LATE. The simulated clock is independent of quoted delivery minutes.

### Failures and boundaries

Errors include code, message, retryable and request_id. The X-Request-ID header correlates HTTP attempts. Handle 401 invalid bearer, 404 missing or foreign resource, 409 version or confirmation conflicts, 422 invalid fields or blocked items, 429 rate limiting and 503 storage failures. Keep tokens, private confirmation IDs and full addresses out of logs. The demo does not implement Auth0, browser sessions, interactive OAuth grants, public deployment protections or automatic test-account cleanup.
