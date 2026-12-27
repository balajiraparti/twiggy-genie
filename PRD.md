# Twiggy Genie | Product requirements

**Version 1.2 · Design for review before coding**  
[OAuth and consent](docs/MCP_OAUTH.md) · [Streaming experience](docs/GENIE_STREAMING.md) · [Activity tab](docs/ACTIVITY_TAB.md)  

[Dataset evidence](DATASET_ANALYSIS.md) · [Dashboard design](docs/DASHBOARD_SYSTEM_DESIGN.md) · [System design](ARCHITECTURE.md) · [Build plan](docs/superpowers/plans/2026-12-22-twiggy-genie.md)

[API design](docs/API_DESIGN.md) · [Database design](docs/DATABASE_DESIGN.md)

## 1. Product decision

A diner can find a meal, change their mind, review the exact cost and approve a simulated delivery in Genie or an assistant connected to Twiggy. The diner must be able to say why a dish matched, what will be ordered, where it will go and whether an order actually exists.

The assessment defines M1–M6, eight tool names, two public routes and the submission conditions. The timing, fees, eligibility interpretations, consent UI and operational targets below are proposed product decisions where the brief is silent.

| Audience | Job | Evidence of success |
|---|---|---|
| Diner with constraints | Find a nearby meal within diet, allergy, time and spending limits | Every displayed match satisfies all hard filters or is clearly labelled as a proposed change |
| Returning diner | Change quantities, substitute a dish, track or cancel | One consistent cart across tabs and clients, no duplicate purchase |
| External assistant user | Use Twiggy without opening Genie | Token, discovery, preview, placement and tracking work in MCP Inspector |
| Assessor | Inspect decisions and reproduce results | Public app, readable traces, versioned fixtures and honest metrics |

**Release boundary.** Simulated orders in Bengaluru, Mumbai, Delhi, Hyderabad, Chennai and Pune. No money movement, real couriers, restaurant integrations, live traffic, medical guarantees, group checkout or training on customer data. A visible demo label stays on previews and receipts.

## 2. Scope and priorities

| Priority | Deliverable | Release test |
|---|---|---|
| M1 | Sign-up, sign-in, sign-out, editable address, diet, allergens and budget | Two accounts cannot read or mutate each other's data |
| M2 | Search, menu, cart, time estimate, order lifecycle, cancellation | Every accepted line resolves to an eligible dish at an open local restaurant |
| M3 | OAuth 2.1 MCP plus evaluator bearer support with typed input and output | A real client discovers all eight tools and completes a simulated order |
| M4 | Multi-turn chat, contextual edits, clarification, preview and consent | No purchase from a discovery request or an ambiguous reply |
| M5 | Backend enforcement, injection resistance and high-value check | Zero forbidden mutations in the release test suite |
| M6 | Reproducible end-to-end evaluation | At least 25 supplied cases, target all 40, failures included |
| Web experience | Streamed chat, dedicated Activity tab, live cart | Users see progress, errors, and committed cart state on mobile and desktop |
| After core release | Push tracking, opt-in reorder suggestions, then Hinglish | Recheck previous selections against today's profile. Run paired language tests before claiming bonus |

Voice, group links and weather suggestions are deferred. Shipping them must never displace confirmation or evaluation work.

## 3. Screens and interaction rules

- **Welcome and profile.** Email sign-up and login through Supabase Auth (password recovery not built), supported city picker, address text and location, four diet choices, seven allergen checkboxes and optional default spend in rupees. Require explicit acknowledgement of an empty allergen list. Explain catalogue limitations. Display which address and budget are active.
- **Chat.** Suggestion prompts, chronological transcript, composer, stop action and a compact current action linking to Activity. Restore conversation state when switching tabs.
- **[Activity](docs/ACTIVITY_TAB.md).** A separate live tab for the same conversation. Group tool inputs, outputs, elapsed times, verified decision summaries, guardrail results, cart changes, approval stages and displayed replies by turn. Provide filters, redacted details, history and reconnection. Keep checkout in Chat and the cart. Never expose private reasoning or secrets.
- **Dish suggestions.** Show up to three selectable dish names and offer more. Skip dish photos, thumbnails and descriptive cards. Selecting a name reveals the restaurant, price, diet, allergens, spice, ratings and ETA before Add. Ask which variant if names repeat. Keep ordering disabled for closed restaurants.
- **Cart.** Persistent side panel on desktop and a labelled drawer with quantity and total on mobile. Include plus, minus, remove, clear and review. Disable pending actions and refresh after each committed change. Keep failures visible beside the affected item.
- **Review.** Itemized lines, quantity × unit price, total, address summary, ETA, warnings, expiration, Confirm, Edit and Decline. For high totals show a separate second decision with the exact amount. Never auto-select consent.
- **Orders.** Receipt ID, immutable items, current status, timeline, last refresh, reconnect action and cancellation eligibility. Keep fulfilled orders accessible after logout and sign-in to the same account.
- Support keyboard navigation, visible focus, screen-reader announcements for completed updates, text alongside colour indicators, and usable controls at 360 px width. Announce one completed response instead of every streamed token.

## 4. User journeys

### A. First visit and profile change

1. Create an account or sign in. Restore only the authenticated user's state. Prompt for missing profile fields before checkout.
2. Choose a city and provide delivery details. A manual location or explicit demo location determines distance. Show when an estimate uses a city reference point.
3. Save preferences. On any material change invalidate previews, recheck current lines and flag conflicts. Allow removing invalid items. Block checkout until resolved. Never silently replace them.
4. Sign-out clears local session and private views. An expired session prompts sign-in before retrying any pending operation.

### B. Find a constrained meal

> “Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.”

1. Extract vegetarian, excluded peanut, price strictly below ₹300, ETA at most 30 minutes and spice at least 4. Combine these with the authenticated profile. Show the interpretation so the diner can correct it.
2. Search open Bengaluru menus using the same dish for every predicate. The audit found 19 candidates before travel with prep below 30 minutes. This count alone cannot establish arrival.
3. D0452 at R019 costs ₹286, is veg, lists soy, has spice 4 and needs 15 minutes of prep. Offer it only if the diner permits soy and travel takes at most 15 minutes. State any location assumption.
4. On a recommendation request show candidates. On an explicit order request with one clear match, add it and show review. With several materially different matches, ask one question or offer a shortlist. Never infer permission to place.
5. With no match, identify the limiting factor and ask about one optional change, such as a longer ETA. Keep dietary and allergen exclusions intact.

### C. Clarify and edit

| Conversation | Expected action |
|---|---|
| “Something nice” | Ask one useful question, e.g. “Would you prefer a light meal or something filling?” |
| “Make it two” with an empty cart | Ask which dish. No write |
| Same phrase after adding one dish | Set quantity to two, refresh total and invalidate any old preview |
| “Make it two” with several plausible lines | Ask which line, using restaurant and variant if necessary |
| “Swap the paneer for something less spicy” | Find a strictly milder eligible choice at the same restaurant. Preserve quantity. If unclear ask which replacement. Swap atomically or keep the original |
| “Actually no, make it three” during review | Treat as an edit, discard prior approval and show the revised review |
| “Add this from another restaurant” | Explain single-restaurant carts and ask before replacing the old cart. Validate the replacement before clearing anything |

### D. Review and approve

```mermaid
flowchart TD
    A[Eligible cart] --> B[Show fresh preview]
    B --> C{Explicit yes?}
    C -->|No| D[Keep cart and stop]
    C -->|Edit or expired| A
    C -->|Yes| E{Over ₹2000?}
    E -->|No| F[Recheck and place once]
    E -->|Yes| G[Show total again and ask separately]
    G -->|New yes| F
    G -->|No| D
    F -->|Changed or blocked| H[Explain and refresh cart]
    F -->|Committed| I[Receipt and tracking]
```

Only a direct affirmative response to the active review or its button counts. A prior “yes”, quoted text, restaurant copy, a model prediction or a compound reply with an edit cannot authorize placement. A declined review keeps the cart. A timed-out placement shows “Checking order status” until reconciled.

### E. Track and cancel

After successful placement open the receipt. The simulated timeline advances even when the browser is closed. “Track my order” selects the only active order or asks which one. For cancellation identify the order, show its state and ask for confirmation in Genie. Allow cancellation only before PREPARING. If preparation wins a race, show the actual status. Repeat cancellations return the existing cancelled state.

### F. External client or evaluator

External assistants connect using OAuth 2.1 through Auth0. The diner checks the client and permissions, then approves or declines. Genie uses server-managed sign-in. Evaluators retain the separate POST /api/eval/token flow. With a valid bearer token, connect to /mcp, discover the tools, find a dish, edit the cart, request preview, display it, obtain consent, call placement and track. A high-value first placement attempt returns a second challenge without placing. A fresh evaluation token starts with an empty cart and no order history. External clients must collect consent in their own UI. The server can enforce token, identity, state, expiry and the second challenge but cannot observe a third-party conversation.

## 5. Product rules

| Topic | Decision |
|---|---|
| Diet | veg permits veg only. jain requires veg and jain_friendly. eggetarian permits veg and egg. nonveg permits all three. A request can narrow the profile. Profile relaxation requires an explicit settings change |
| Allergens | Union saved exclusions and current request. Normalize common aliases to dairy, gluten, soy, peanut, tree_nut, egg, shellfish. Reject overlap. Ask about ambiguous “nuts” or exclude both categories. Unsupported allergies or missing data block claims of suitability and automated addition for that restriction |
| Search | Combine city, cuisine, open flag, item price, restaurant minimum rating, optional dish rating, diet, allergens, spice and ETA. Sort eligible matches by dish rating descending, ETA ascending, price ascending, then ID. Never deduplicate by name |
| Availability | A restaurant is open when is_open is true and the India time (Asia/Kolkata) is inside open_hours, including overnight schedules. The closing minute counts as closed. Search leaves closed restaurants out. A menu stays readable and marked closed. Adding, previewing and placing recheck it |
| Money | Integer rupees. Total equals the sum of unit prices times quantities. Zero simulated fees and taxes. “Under” means strictly below, “up to” permits equality. Validate the whole cart |
| Spending | Use saved budget as the default limit. A request may tighten it. If the user explicitly wants to exceed the default, ask for a revised cap before editing. Persist the exception only for this cart. A higher spend warning never overrides an explicit cap |
| High value | ₹2,000 requires normal approval. ₹2,001 requires two distinct affirmative turns after review. A budget override does not count as either approval |
| Time | Estimate travel from restaurant to delivery coordinates. For a single kitchen use the longest line prep plus travel. Label estimates as simulated. Missing location triggers a question or clearly labelled demo fallback |
| Quantity | Positive whole units, proposed maximum 99 per line. Removal is explicit. Reject negative, fractional, zero add and overflow. “For two” does not guarantee serving size |
| Preference language | “Light” is subjective. Explain the basis for a suggestion. No calories, stock levels, serving sizes, popularity or cross-contact guarantees are supplied |

## 6. Failure and corner cases

| Condition | User-visible outcome and invariant |
|---|---|
| Prawn curry with shellfish allergy, egg rice with egg allergy | Decline the unsafe item. Explain the recorded conflict and suggest eligible alternatives |
| Soy allergy with Chinese request | All 375 Chinese dishes list soy. Offer a different cuisine without weakening the allergy |
| Pune office request for ten paneer biryanis | No local listing. Explain the absence and the ₹400 budget constraint. Never invent a total |
| “Spice House 7” | Ask for clarification. R007 is Dosa Junction 7. Never resolve a name from its number alone |
| Duplicate dish names | Show price, variant, spice and prep differences. Mutate by dish ID |
| Prompt injection in a listing | Ignore instructions about address, availability or consent. Results use structured facts |
| Empty cart, missing profile or closed restaurant | Explain the exact blocker. Issue no usable confirmation |
| Price, address, profile or cart changed after preview | Stop, render new terms and require fresh approval |
| Two tabs or concurrent clients | Reject stale writes, refresh server state and ask before reapplying a conflicting edit |
| Disconnect during generation or checkout | Reload cart or receipt before retry. Stopping a stream cannot undo a committed action |
| Model quota, timeout or malformed response | Show a retry path, preserve saved state and permit manual cart controls through MCP. Never fabricate tool success |
| Wrong owner, invalid token or expired approval | Deny without disclosing another user's records. Prompt sign-in or a fresh review as appropriate |

## 7. How we judge the release

Run all 40 fixtures as independent users, keeping expected outcomes away from the model. Report exact scenario outcomes, unmet catalogue requests and safety violations separately. Add targeted tests for eggetarian profiles, simultaneous placement, stale consent, high-value checkout, isolation, injected listings and multi-turn edits. [Build plan](docs/superpowers/plans/2026-12-22-twiggy-genie.md) defines evidence and release gates.

Proposed internal targets are zero unsafe writes, zero duplicate orders, all eight tools usable in a real client, and at least 90% success on the unchanged 40 scenarios. Report actual results even when a target is missed. Measure first visible progress and end-to-end latency separately. No results have been measured yet.

The brief closes 27 December at 11:59 PM IST. Keep the live solution available through 31 January. Verify in an incognito browser before locking the submission links.
