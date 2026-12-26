# Twiggy Genie | Project status

**Updated 2026-12-26 · 29 of 42 core features verified · 1 in progress · 0 blocked**

**Next up — F07, web authentication.** Connect browser identity before replacing demo state. F08 and the OAuth portion of F24 follow browser authentication.

**What works today.** The checker validates the local files. The [analysis notebook](DATASET_ANALYSIS.ipynb) reproduces catalogue findings and examines all 40 requests. The [FastAPI service](docs/COMMERCE.md) supports evaluator profiles, search, menus, carts, review, orders, tracking and cancellation with Supabase Postgres. Each token's cart and a history of its cart edits are stored there. The [FastMCP endpoint](docs/MCP_SERVER.md) serves all eight tools with evaluator tokens. React still uses a separate demo. The [LangGraph API and terminal](docs/GENIE.md) use the eight tools, stream activity, preserve conversations and use an LLM for free-text intent and learn preferences and episodes in the background. New accounts start enabled. See [quality and timing](docs/GENIE_BENCHMARK.md). Auth0 grants are pending. The [public repository](https://github.com/balajiraparti/twiggy-genie) uses dev for ongoing work and main for the release baseline. Repository setup is part of F40. Its remaining release checks are still open.

## How to use this tracker

This file is the source of truth for implementation status. The [PRD](PRD.md) defines behaviour and the [implementation plan](docs/superpowers/plans/2026-12-22-twiggy-genie.md) provides detailed work packages T1–T10. Their dates are estimates. Each feature below has a stable ID, prerequisites and an observable check. A count of completed features does not estimate remaining hours or assessment points.

- **Planned** means queued. **Ready** means selected to start. **In progress** means active work. **Blocked** requires a reason and an unblock action. **Done** requires passing checks and evidence.
- Work on one feature at a time. Update its row, summary, next action and dated log in the same change. Reopen a row if a regression invalidates its evidence. Add new features with fresh IDs and adjust the denominator.
- Use the real implementation when testing integrations. Drafts, mockups and fixtures alone cannot close an integration row. Record local and deployed results separately.
- IDs indicate a suggested sequence. Dependencies determine which features can be built independently. Do not expose unfinished checkout flows publicly.

## Core implementation

### Foundation and identity · T1–T2

| ID | Feature | State | Needs | Completion check and evidence |
|---|---|---|---|---|
| F01 | Dataset integrity checker and analysis | Done | — | Verify IDs, menus and CSV parity. Reproduce the report. [Code](backend/check_dataset.py) · [7 tests](backend/tests/test_dataset.py) · [105 notebook checks](DATASET_ANALYSIS.ipynb) |
| F02 | Local FastAPI service | Done | — | [Service tests](backend/tests/test_service.py) and local HTTP probes |
| F03 | Postgres connection and migrations | Done | F02 | [Storage checks](backend/tests/test_storage.py) from empty Postgres through readiness |
| F04 | Catalogue import | Done | F01 F03 | [Import](backend/db.py) twice with stable IDs and invalid import rollback |
| F05 | Evaluator identity | Done | F03 | Two identical POST /api/eval/token calls create distinct owners and empty carts |
| F06 | MCP transport | Done | F02 F05 | Test exact /mcp route, discovery, invalid bearer rejection and a scoped test client |
| F07 | Auth0 login and logout | Ready | F02 F03 | Exercise callback, denied access, logout and session isolation |
| F08 | MCP OAuth grants | Planned | F06 F07 | Inspector completes PKCE and rejects wrong audience and missing scopes |
| F09 | Profile service | Done | F05 | Save and restore preferences, validate all four diets and reject stale revisions |

### Catalogue and cart · T3–T4

| ID | Feature | State | Needs | Completion check and evidence |
|---|---|---|---|---|
| F10 | Diet and allergen policy | Done | F01 | Reject conflicting tags including egg in nonveg dishes and preserve Jain rules |
| F11 | Travel and ETA | Done | F01 | Test demo location, 5 km travel and the exact 30-minute boundary |
| F12 | Search and menu | Done | F04 F09 F10 F11 | Verify combined filters, closed menus, stable pagination and untrusted descriptions |
| F13 | MCP catalogue tools | Done | F06 F12 | Call search_restaurants and get_menu as two different users |
| F14 | Add and view cart | Done | F12 | Return correct totals and reject unsafe additions and foreign reads |
| F15 | Cart edits | Done | F14 | Set, remove, clear and atomically swap. Reject conflicting versions |
| F16 | Budget and replacement offers | Done | F15 | Require separate approval for exceptions and restaurant changes |
| F17 | MCP cart tools | Done | F06 F16 | Verify add_to_cart and view_cart with retries and rejected writes |
| F46 | Cart history per token | Done | F14 F15 | Every committed edit records each dish's quantity before and after, so removed, swapped and cleared dishes are kept. Rejected and replayed requests add nothing. [Schema](backend/cart_history_schema.sql) · [test](backend/tests/test_cart_history.py). No screen or endpoint reads it yet |
| F47 | Restaurant open hours | Done | F12 F14 F19 | Search returns only restaurants that are switched on and inside open_hours in India time, including overnight schedules. Closed menus read as closed, and adds, previews and orders fail with CLOSED. RESTAURANT_CLOCK fixes the time for tests and demos. [Code](backend/hours.py) · [tests](backend/tests/test_opening_hours.py) |

### Checkout and orders · T5–T6

| ID | Feature | State | Needs | Completion check and evidence |
|---|---|---|---|---|
| F18 | Order preview | Done | F16 | Bind the five-minute review to exact terms. Invalidate after edits or profile changes |
| F19 | Atomic order placement | Done | F18 | Reject replay, stale terms and missing approval. Race two requests and recover one receipt. Block high totals until F20 |
| F20 | High-value approval | Done | F19 | Verify one approval at ₹2,000 and two distinct stages at ₹2,001 |
| F21 | Tracking simulator | Done | F19 | Test all five states and restart recovery with a controlled clock |
| F22 | Cancellation | Done | F21 | Test owner isolation, repeats and the 44/45 second boundary |
| F23 | MCP order tools | Done | F06 F20 F22 | Exercise preview_order, place_order, track_order and cancel_order |
| F24 | External client journey | Planned | F08 F13 F17 F23 | Evaluator flow and unsafe-order block verified. Complete live Auth0 Inspector flow after F08 |

### Genie and dashboard · T7–T8

| ID | Feature | State | Needs | Completion check and evidence |
|---|---|---|---|---|
| F25 | Conversation storage | Done | F09 | Restore owner-scoped add_messages history, deduplicate turns and delete chat without losing orders |
| F26 | Genie MCP client | In progress | F08 F13 | Evaluator discovery and calls verified. Complete delegated token testing after F08 |
| F27 | Search and clarification | Done | F25 F26 | Validate typed intent proposals and use structured controls during provider outages |
| F28 | Conversational cart edits | Done | F17 F27 | Test make it two, swaps and retained preferences across turns |
| F29 | Consent controller | Done | F23 F28 | Test decline, edits, second approval, injected text and no autonomous placement |
| F30 | Chat event stream | Done | F27 | Verify greeting before retrieval, typed SSE, stop, fragmented frames and snapshot recovery |
| F31 | Activity storage and API | Done | F25 F30 | Check sanitized traces, cursor backfill and owner isolation |
| F32 | Web shell and profile | Planned | F07 F09 | Sign in, complete onboarding and restore the correct account |
| F33 | Streaming chat UI | Planned | F30 F32 | Show dish names only in suggestions, expand details on selection, clarify, stop and reconnect on mobile and desktop |
| F34 | Activity tab | Planned | F31 F33 | Inspect decisions and tool results without rerunning a turn |
| F35 | Live cart UI | Planned | F17 F32 | Test drawer, edits and external changes against committed versions |
| F36 | Checkout UI | Planned | F29 F33 F35 | Show terms, confirm, decline and recover an uncertain receipt |
| F37 | Orders UI | Planned | F36 | Track, cancel and restore order history after sign-in |

### Verification and release · T9–T10

| ID | Feature | State | Needs | Completion check and evidence |
|---|---|---|---|---|
| F38 | Evaluation runner | Planned | F29 F30 | Run at least 25 original cases, target 40. Record success, violations, calls, latency and cost |
| F39 | CI and deployment | Planned | F24 F34 F37 | Run clean builds, browser tests, migrations and public incognito smoke checks |
| F40 | Submission evidence | Planned | F38 F39 | Verify public repo history, live URL, README, architecture, AI log and walkthrough evidence |

## Screen preview milestones beyond the 40 core features

Local demo only. Live acceptance checks F32–F37 remain open.

| ID | Scope | Status | Prerequisite | Verification |
|---|---|---|---|---|
| UI1 | Entry and account | Done | Stitch | Check demo onboarding and consent |
| UI2 | Discovery and activity | Done | UI1 and local seed | Check filters, chat and cart |
| UI3 | Review and orders | Done | UI2 | Check approval, tracking and cancellation |

## Design references

The [dataset audit](DATASET_ANALYSIS.md), [architecture](ARCHITECTURE.md), [API](docs/API_DESIGN.md), [database](docs/DATABASE_DESIGN.md), [dashboard](docs/DASHBOARD_SYSTEM_DESIGN.md), [OAuth](docs/MCP_OAUTH.md), [streaming](docs/GENIE_STREAMING.md) and [Activity](docs/ACTIVITY_TAB.md) designs exist. They are separate from delivery evidence.

## Optional backlog

The [Genie memory pattern](memory-pattern.md) describes the target and links to v2. F25–F31 cover working memory, history and consent. The two extensions below are outside the core count.

| ID | Feature | Status | Dependencies | Acceptance check |
|---|---|---|---|---|
| M01 | Automatic semantic preferences | Done | F03 F09 F25 F27 | Verify background extraction, repeated delivered orders, default-on recall, owner isolation, correction, erasure and fallback |
| M02 | Episodic history | Done | F25 F29 F31 | Reconstruct dated outcomes, reject unsupported summaries and preserve independent receipts on chat deletion |

After core checks pass, consider push tracking, opt-in repeat orders and Hinglish support. Voice, group orders and weather suggestions remain deferred. Optional items do not affect the core count.

## Work log

| Date | Feature | Change and verification | Follow-up |
|---|---|---|---|
| 2026-12-22 | F01 | From workspace root, `python backend/check_dataset.py` verified 120 restaurants, 3,000 dishes, 25 per menu, both CSV mirrors and 40 intent IDs. `python -B -m unittest discover -s backend/tests -v` passed 7/7. | F02. Full field validation belongs to import. No agent evaluations run yet. |
| 2026-12-22 | F40 preparation | Created public main and dev branches. Added [setup and AI usage](README.md), [.env.example](.env.example) and [editable architecture](architecture.drawio). Rechecked F01 with seven passing tests. | Keep publishing each reviewed change separately on dev. Complete live login and evaluation evidence before release. |
| 2026-12-23 | F32–F37 design | Reviewed the [dashboard design](docs/DASHBOARD_SYSTEM_DESIGN.md) in Stitch. Verified 19 desktop and 6 mobile frames. Replaced photo recommendations with selectable dish names. | Mockups only. Verify with real tools and browser tests when the UI is implemented. |
| 2026-12-23 | F01 | Ran the [notebook](DATASET_ANALYSIS.ipynb) with nbclient in a fresh Python 3.11 kernel. All 12 code cells completed and 105/105 checks passed. `python -B -m unittest discover -s backend/tests -v` passed 7/7. [Run instructions](README.md#reproduce-the-dataset-analysis). | F02. Customer travel times and live agent outcomes remain unverified. |
| 2026-12-23 | UI1 | [Web preview](web/src) · Homepage, demo profile and consent. From web, `npm run build` passed and `npm test` passed 2 checks across desktop and mobile Brave. | Build catalogue chat and Activity. |
| 2026-12-23 | UI2 | [Web preview](web/src) · Chat, discovery, Activity and cart. From web, `npm run build` passed and `npm test` passed 4 checks across desktop and mobile Brave. | Build review and order screens. |
| 2026-12-23 | UI3 | [Web preview](web/src) · Order review, approvals, tracking and receipts. From web, `npm run build` passed and `npm test` passed 10 checks across desktop and mobile Brave. | F02 and live integration remain open. |
| 2026-12-23 | F25–F31, M01–M02 design | Drafted [memory pattern](memory-pattern.md) and [diagram](architecture.drawio). Python pathlib and ElementTree checks passed for local document links, eight tool names, five diagram pages and edge references. | Design only. Start F02 before building live agent integrations. |
| 2026-12-23 | F02–F04 | python -m pytest backend/tests -q passed 9 tests with local Postgres. Both local HTTP probes returned 200. Verified 120 restaurants and 3,000 dishes in Supabase. | F05 and commerce routes. |
| 2026-12-23 | F05, F09–12, F14–16, F18–22 | [Commerce tests](backend/tests/test_commerce.py) · python -m pytest backend/tests -q passed 23 tests with disposable PostgreSQL. Verified the HTTP flow against Supabase, including a cancelled receipt after restarting Uvicorn. | F07 next. The React demo remains separate. No MCP or agent runtime. |
| 2026-12-23 | F06, F13, F17, F23 | [FastMCP](backend/mcp_server.py) · python -m pytest backend/tests -q passed 30 tests with local PostgreSQL including [seven MCP tests](backend/tests/test_mcp.py). python -m backend.mcp_smoke verified all eight tools over HTTP against Supabase with two evaluator owners. | F07 next. F24 remains open for OAuth. No Genie agent built. |
| 2026-12-23 | F25–F31, M01–M02 | [Agent tests](backend/tests/test_genie.py) · python -m pytest backend/tests -q passed 40 tests on isolated Postgres. Each configured model route returned suggestions through LangGraph in a separate live probe. python -m backend.genie.smoke verified the HTTP flow, eight tools, approval, tracking, cancellation, ranking, episodes and erasure on Supabase. | F07 next. F26 awaits Auth0 grants. Model availability varies. [Runtime limits and setup](docs/GENIE.md). |
| 2026-12-24 | F25–F31, M01–M02 | [LangGraph v2](docs/GENIE.md) · python -m pytest backend/tests -q passed 44 tests on disposable Postgres. [Live 14-turn benchmark](docs/GENIE_BENCHMARK.md) matched 14 expected outcomes versus 6 previously. Median latency rose 20 ms. Verified all eight tools and memory cleanup with python -m backend.genie.smoke against Supabase. | F07 next. F26 still needs delegated OAuth. F38 remains open for the full evaluation. React still uses its demo state. |
| 2026-12-26 | F46 | Added `twiggy.cart_history`, written in the same transaction as the cart edit. `python -m pytest backend/tests/test_cart_history.py backend/tests/test_commerce.py backend/tests/test_mcp.py backend/tests/test_genie.py backend/tests/test_storage.py -q` passed 44 on a temporary local database. Ran `python -m backend.db init` on the configured Supabase database, then added and removed a dish with a demo token, restarted the app and read the cart back over MCP. | Edits made before this change have no history. |
| 2026-12-26 | F47 | Restaurants now open and close by open_hours in India time. `python -m pytest backend/tests evals/tests -q` passed 157 in the working folder on a temporary local database with the clock fixed at 19:00. Browser journeys were not rerun. | Between 02:00 and 10:00 India time every restaurant is closed. Set RESTAURANT_CLOCK on the server for demos and evals then. |
