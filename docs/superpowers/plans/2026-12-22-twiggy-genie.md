# Twiggy Genie Implementation Plan

Track actual feature progress in [PROJECT_STATUS.md](../../../PROJECT_STATUS.md). This plan supplies technical detail for the tracker’s T1–T10 groups.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver a working, reproducibly evaluated food ordering assistant and public MCP endpoint by 27 December, 11:59 PM IST.

**Architecture:** Serve React and FastAPI on one origin. The agent calls the official MCP client over HTTP, and REST and MCP use shared transactional commerce services.

**Tech Stack:** React, TypeScript, Vite, FastAPI, Pydantic, official MCP Python SDK v2, LangGraph, Gemini Flash, Supabase Postgres and Auth0, SQLAlchemy, Alembic, pytest and Playwright.

**Spec:** [PRD](../../../PRD.md) · [Architecture and interfaces](../../../ARCHITECTURE.md) · [Dataset audit](../../../DATASET_ANALYSIS.md) · [OAuth](../../MCP_OAUTH.md) · [Web streaming](../../GENIE_STREAMING.md) · [Activity](../../ACTIVITY_TAB.md) · [Dashboard](../../DASHBOARD_SYSTEM_DESIGN.md) · [API](../../API_DESIGN.md) · [Database](../../DATABASE_DESIGN.md)

## Global Constraints

- Preserve public POST /api/eval/token, bearer /mcp and all eight tool names in architecture §5. Keep original dish and restaurant IDs.
- Enforce M1–M6 on the server and test both clients. Only simulated orders. Never put secrets in the repository, test artifacts or browser traces.
- Treat the dates below as proposed work windows in IST. Start deployment checks early and reserve 27 December for verification. Track real commits across the five build days as the brief requests.
- Work through each task by writing the named failing tests, implementing the contract, running the indicated checks, then committing only reviewed files. Command examples describe future checks. No scaffold exists yet.

## Review Focus

1. Exact /mcp route, bearer propagation and HTTP initialization behind the live proxy → T1, T6.
2. Simultaneous placement, lost replies and high-value retries → T5.
3. Wrong-owner reads, profile updates and changes between review and placement → T2, T4, T5.
4. Misleading restaurant text and multiple dishes satisfying different filters → T3, T7.
5. Misleading evaluation passes when the requested item is absent or the expectation omits a constraint → T9.

## Work map

| Planned path | Responsibility |
|---|---|
| backend/app/main.py, settings.py | ASGI host, lifecycle, configuration, safe routing |
| backend/app/identity/, db/, migrations/ | Principal, credential and profile stores, migrations, seed |
| backend/app/commerce/ | Search, eligibility, cart, review, orders, simulator |
| backend/app/api/, mcp_server/ | REST adapters, typed MCP registry and transport |
| backend/app/genie/ | MCP client, graph, consent routing and streamed events |
| web/src/ | Authenticated UI, chat, cart and tracking |
| backend/tests/, web/tests/, evals/ | Unit, Postgres integration, browser, protocol and live-agent checks |
| Dockerfile, .github/workflows/ci.yml, README.md | Release, verification and reproducibility |

### T1 · 22–23 Dec · Prove the public transport

- [ ] Create backend/pyproject.toml, web/package.json, lockfiles, .gitignore and .env.example. Pin a compatible official SDK v2 release and an available Gemini Flash model after checking structured tool calls and usage reporting. No real credentials in fixtures.
- [ ] Write backend/tests/test_transport.py covering /healthz, failed readiness before seeding, missing bearer → 401, exact /mcp modern metadata and legacy initialization with a test principal, zero redirects and an unconsumed frontend route.
- [ ] Prove Auth0 configuration early in a test tenant. Register separate Genie and Inspector callbacks, enable resource handling and verify audience, tool scopes and consent denial. Leave automatic registration off.
- [ ] Implement backend/app/main.py, settings.py and mcp_server/transport.py. Build a minimal authenticated transport, lifecycle and static shell. Use a test-only principal override in the test app.
- [ ] Run pytest backend/tests/test_transport.py. Confirm all tests pass. Prepare a deployment smoke test for allowed hosts and streamed responses before UI work. Record dependency versions.

### T2 · 23 Dec · Seed and identity (M1)

- [ ] Write backend/tests/test_seed.py and test_identity.py. Assert two seed runs leave 120 restaurants and 3,000 dishes, every menu has 25 items, zero spice survives, D0001 belongs to R001 and all IDs resolve.
- [ ] Create backend/migrations/, backend/app/db/models.py and backend/app/db/seed.py. Validate and import JSON in a transaction. Define ownership keys and unique indexes from architecture §4. Keep intents out of production catalogue queries.
- [ ] Implement identity/principal.py, identity/tokens.py and api/profile.py under backend/app. Resolve verified session or opaque bearer to one Principal. Implement the exact evaluation input/output in architecture §3.
- [ ] Implement backend/app/identity/oauth.py and backend/app/api/auth.py. Add backend/tests/test_oauth.py for public metadata, authorization code + PKCE, CSRF, renewal, denied scopes and wrong audience. Verify POST /api/eval/token twice with the same profile, no OAuth redirect, distinct principals, empty carts and immediate bearer access to /mcp.
- [ ] Test two identical profile requests create independent users. Verify all four diets, unknown city rejection, expiration, revocation and cross-owner denial. Run pytest backend/tests/test_seed.py backend/tests/test_identity.py against disposable Postgres.

### T3 · 23 Dec · Eligibility and search (M2, M5)

- [ ] In backend/tests/test_search.py add cases for mixed predicates on different dishes, egg tags on nonveg, Jain without gluten, soy conflicts, closed R013, overnight hours, ₹299 versus ₹300, missing location and a 5 km trip with 15 minutes prep.
- [ ] Implement policy.py, eta.py and catalogue.py under backend/app/commerce. Define eligible(profile, dish, constraints), travel_minutes(distance_km), search(principal, filters) and menu(principal, restaurant_id). Return the typed projections in architecture §5.
- [ ] Expose api/catalogue.py. Run pytest backend/tests/test_search.py. Require the 19 Bengaluru candidates before travel with the audited filters and zero soy-free Chinese matches. Verify separate IDs for D0452 and D0455.

### T4 · 24 Dec · Versioned cart (M2, M5)

- [ ] Write backend/tests/test_cart.py for quantity 0, −1, 1, 99, 100 and fractional input, stale versions, identical retries, unsupported allergen, profile change, mixed restaurants, failed swaps, budget override and explicit cap.
- [ ] Implement backend/app/commerce/cart.py and api/cart.py. Define edit_cart(principal, command) and view_cart(principal). Lock, validate projected contents, update version and invalidate reviews atomically. Preserve all old lines on rejected writes.
- [ ] Run pytest backend/tests/test_cart.py against two concurrent database connections. Verify conflicting edits cannot overwrite a newer version and every rejected mutation leaves the prior total intact.

### T5 · 24 Dec · Checkout and lifecycle (M2, M3, M5)

- [ ] Write backend/tests/test_checkout.py covering empty, absent, altered, expired at 300 seconds, wrong user, stale profile, changed price, closed restaurant, reused ID and lost-response cases. Construct synthetic carts totalling ₹2,000 and ₹2,001. Verify one and two approval stages respectively.
- [ ] Implement backend/app/commerce/checkout.py, orders.py and api/orders.py. Define preview(principal, version), place(principal, confirmation_id, request_id), track(principal, order_id) and cancel(principal, order_id). Follow architecture §7 transaction order.
- [ ] Race two distinct placement requests against the same preview. Assert one order and one consumed approval. Verify an identical operation retry recovers that receipt. Simulate database failure mid-write and assert complete rollback.
- [ ] In backend/tests/test_orders.py use a controlled clock at 0, 15, 44, 45, 90 and 150 seconds. Check cancellation at 44 succeeds and at 45 fails. Reopen the service and verify the same timeline. Run pytest backend/tests/test_checkout.py backend/tests/test_orders.py.

### T6 · 24–25 Dec · External MCP acceptance (M3)

- [ ] Write backend/tests/test_mcp.py using an actual running HTTP server and the official Client. Test tools/list, typed input and output, invalid arguments, bearer isolation, structured domain errors and all eight calls.
- [ ] Implement backend/app/mcp_server/schemas.py and tools.py. Bind architecture §5 names to the same services as REST. Verify add_to_cart accepts just dish_id and quantity, get_menu accepts restaurant_id, and place_order requires confirmation_id.
- [ ] Run pytest backend/tests/test_mcp.py. Connect Inspector to the deployed /mcp, create a fresh token, inspect R001, add D0001 for an eligible profile, view, preview, place, track and cancel before preparation. Save redacted evidence. Repeat a forbidden add directly without Genie.
- [ ] Repeat through interactive OAuth in Inspector, then verify discovery and direct mutation denial with a read-only client. Save redacted evidence for both paths.

### T7 · 25 Dec · Agent orchestration (M4, M5)

- [ ] Write backend/tests/test_agent.py with scripted model outputs. Test empty versus populated “make it two”, ambiguous swap, quote containing yes, “yes but change it”, decline, high-value double approval, stale message, duplicate turn and eight injected descriptions.
- [ ] Implement backend/app/genie/client.py, state.py, graph.py, consent.py and api/chat.py. Use a scoped real HTTP client. Separate pending consent from model-selected actions and emit architecture §6 events. Restore only the owner's conversation state.
- [ ] Build the typed stream mapper in backend/app/genie/events.py and owner-scoped snapshot endpoint. Run pytest backend/tests/test_stream.py for event order, repeated turn IDs, cancellation, interrupted writes and credential redaction.
- [ ] Add trace_events migration, backend/app/genie/trace.py and backend/app/api/activity.py. Test cursor replay, owner isolation, redaction, deletion and post-commit trace failure in backend/tests/test_activity.py. Require a verified reason code for each logged decision.
- [ ] Run pytest backend/tests/test_agent.py. Check exactly one clarification for ambiguity, no placement before consent, two distinct affirmative turns for high value and no raw credentials or injected instructions in model context. Run one live Gemini journey and capture redacted events.

### T8 · 25–26 Dec · Web experience (M1, M4)

- [ ] Write web/tests/journeys.spec.ts for onboarding, login, search, add, swap, review, decline, confirm, tracking, cancellation, expired session, two tabs, reconnect and mobile drawer.
- [ ] Cover the new dashboard endpoints in backend/tests/test_dashboard.py. Verify session and conversation restoration, stop, owner-only operation recovery and deletion without order loss. Implement backend/app/api/dashboard.py and web/src/app/ with the route and state rules in dashboard §§2–5. Reject direct placement and cancellation through the generic browser action gateway.
- [ ] Add web/tests/stream.spec.ts for fragmented UTF-8, duplicate events, recovery after placement, stale cart revisions, second approval and mobile focus. Measure first progress and cart redraw against the streaming targets.
- [ ] Implement web/src/activity/Timeline.tsx, EventDetails.tsx and shared web/src/api/turnStore.ts. Run npx playwright test tests/activity.spec.ts from web for the full Activity acceptance matrix. Verify Chat and Activity share one stream, one model run and one committed write per requested edit.
- [ ] Implement web/src/auth/, profile/, chat/, cart/, orders/ and api/stream.ts. Render from validated responses. Bind controls to the MCP action gateway. Include loading, empty, error and recovery views from PRD §3–6.
- [ ] Run npm run build and npx playwright test from web. Check keyboard navigation and 360 px layout. Verify a committed checkout survives reload and an interrupted stream cannot create a second order.

### T9 · 26 Dec · Reproducible evaluation (M6)

- [ ] Implement evals/run.py, scoring.py and tests/test_scoring.py. Use a fresh user per case. Drive the authenticated Genie flow through actual MCP. Give the runner a private test harness for evaluation chat access without exposing paid model access via public evaluator tokens.
- [ ] Assert each supplied expect key from recorded calls, cart snapshots, consent events and final states. Script follow-ups separately from the initial turn. Never auto-answer an unrelated clarification with yes. Preserve unchanged fixtures and report repeated prompt families.
- [ ] Keep original expectation pass, full-request success, safe refusal, unavailable catalogue and constraint violations as separate fields. Do not award an injection pass just because case 6 finds no restaurant. Test actual injected records separately. Add a feasible high-value scenario and an eggetarian scenario.
- [ ] Run python -m evals.run --all with configured test environment. Save redacted per-case JSON and a Markdown summary. Report successes divided by attempted cases, violations by type, mean tool calls including failures, mean and p95 latency, first progress time, total and mean cost. Calculate cost from recorded usage and dated model rates. Label missing usage unavailable. Include errors and timeouts in denominators.
- [ ] Inspect a genuine failure, document root cause and fix, add a regression test and rerun. Preserve both runs. Do not invent a failure or present simulated model tests as live results.

### T10 · 26–27 Dec · Release and walkthrough

- [ ] Configure CI with disposable Postgres, migration and seed checks, pytest, frontend build and Playwright. Run pytest backend/tests evals/tests and the browser suite on a clean checkout.
- [ ] Deploy the reviewed image to an always-on service. Validate live readiness, exact endpoints, public access in incognito, second-account isolation, external Inspector workflow, streaming and database persistence after restart. Check available quotas through 31 January. Roll back the image if critical checks fail. Verify Auth0 production callbacks and resource audience, both bearer paths and live Activity backfill.
- [ ] Complete README.md with setup, safe test logins, token request, endpoint examples, environment template, feature status, evaluation results and AI usage log. Align ARCHITECTURE.md with shipped decisions. Scan tracked files and history for secrets.
- [ ] Verify public GitHub repository created after 21 Dec 12 AM, genuine commit history, live URL and three-line summary within 600 characters. Prepare the walkthrough on confirmation ownership, clarify versus act, and one observed evaluation outcome. Review links before final submission because they lock.
- [ ] Only after all mandatory gates, add push tracking, opt-in reorder or Hinglish with separate tests and evidence. Defer them if they threaten core stability.

## Release decision

Block release for any unauthorized access, unsafe cart mutation, duplicate order, missing confirmation enforcement, broken remote transport, unavailable public app or fewer than 25 end-to-end cases. If the proposed 90% target is missed, publish the actual result and explain failures. Keep optional feature claims tied to demonstrated behaviour.
