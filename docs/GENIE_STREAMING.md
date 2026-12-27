# Genie web app | Streaming experience and delivery contract

[Product requirements](../PRD.md) · [System design](../ARCHITECTURE.md) · [Implementation plan](superpowers/plans/2026-12-22-twiggy-genie.md)

## Built so far

`POST /api/chat` with `Accept: text/event-stream` sends tool, model and decision events as they happen. When the turn ends it sends the reply as `text_delta` events, then `done` with the full reply. Wording is streamed only after the checks in [voice.py](../backend/genie/voice.py), so the model's own tokens are never forwarded. `tool_finished` carries a short `summary` of counts, totals or order status. Chat shows these as [plain steps](../web/src/Trace.tsx), and Activity keeps the raw events. The sections below are the original design and go further than this.

## What the diner sees

A message appears immediately. A short activity row shows the work actually in progress. Suggestions arrive with price, dietary facts and estimated time. A committed change updates the cart while the assistant is still composing the reply. Review and purchase remain separate actions. The [Activity tab](ACTIVITY_TAB.md) owns detailed logs. Both tabs share the stream and the live cart.

**Illustrative desktop view** · The times below assume a simulated 12-minute trip.

```text
Twiggy Genie      Bengaluru · Demo address       Veg · Avoid peanut
─────────────────────────────────────────────────────────────────────
Chat | Activity                            Cart · 1 item
You   Something spicy under ₹300           Royal Co 19
      within 30 minutes
                                           Schezwan Fried Rice × 1
 ✓ Checked nearby menus                    −   1   +         ₹286
 ✓ Checked allergens and travel time       Remove
 ▸ View Activity
                                           Estimated 27 min
Genie Schezwan Fried Rice · ₹286           Total             ₹286
      Spice 4/5 · Veg · Contains soy
      Estimated arrival in 27 min          [Review order]
      Added one after your selection.
─────────────────────────────────────────────────────────────────────
[ Ask Genie or change your order …                    ] [ Send ]
```

On mobile, keep a sticky cart summary above the composer. Open an accessible drawer for edits and a full-height review sheet with the total and destination visible before approval. Restore focus on close. Keep the conversation scroll position if the user reads earlier messages. Offer a jump to latest action. Do not animate every token for reduced-motion users.

## User flows and states

| State | Visible UI | Allowed transitions |
|---|---|---|
| Ready | Greeting, profile chips, example requests, current cart | Send a message, edit profile or cart |
| Running | Acknowledge the message, show active tool and elapsed time | Stop generation or wait. Serialize conflicting edits per cart |
| Clarification | One specific question and selectable replies | Answer in text or choose a chip. No automatic cart write |
| Results | Up to three dish names, with no thumbnails | Select a name to inspect price, allergens and details before adding. Show more or refine |
| Cart changed | Server quantities, recalculated total and blockers | Edit, clear, review. Old confirmation controls disappear |
| Awaiting approval | Itemized order, destination summary, ETA, expiry, Confirm / Edit / Decline | Direct affirmative or button for this review only |
| Second approval | “Your total is ₹2,286. Confirm this amount?” | A distinct affirmative turn or decline. A double click cannot satisfy both stages |
| Placing | Disable checkout and show pending receipt | Reconcile after timeout. No speculative success |
| Tracking | Receipt ID, simulated timeline, time last checked, cancel eligibility | Cancel with confirmation, reconnect, or close view |
| Blocked or interrupted | Plain-language reason, retained cart, retry when safe | Restore current state before accepting another approval |

## Two transports with separate jobs

The browser sends an authenticated POST /api/chat with conversation_id, turn_id and message or a typed UI action. The server streams an HTTP response in [SSE format](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events) over fetch. Use UTF-8 text/event-stream, no caching or transformation, no proxy buffering, blank-line event delimiters and a comment heartbeat every 15 seconds while idle. Never place credentials in URLs. Use an incremental decoder for split UTF-8 and partial frames. Native EventSource is unnecessary for this POST.

Genie calls /mcp through the official Python client over [MCP Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http). The web stream contains only application events. Never relay raw protocol frames, model scratch work, access tokens, confirmation secrets or untrusted descriptions.

```mermaid
sequenceDiagram
    participant U as React
    participant A as FastAPI
    participant G as LangGraph
    participant M as MCP commerce
    U->>A: POST /api/chat with turn ID
    A-->>U: progress
    A->>G: Load owner state and interpret
    G-->>A: Tool selected
    A-->>U: tool_started
    G->>M: Scoped request
    M-->>G: Validated tool result
    G-->>A: Safe facts and committed revision
    A-->>U: tool_finished and cart_updated if changed
    A-->>U: results or preview when applicable
    A-->>U: text_delta events
    A-->>U: done
    U->>A: Separate approval turn if requested
```

## Event contract

Every data frame has schema_version, conversation_id, turn_id, monotonically increasing seq, emitted_at and payload. The SSE id is turn_id plus seq. Consumers deduplicate by that pair. Each tool attempt has a distinct call_id. Map [LangGraph updates, custom events and messages](https://docs.langchain.com/oss/python/langgraph/streaming) through a typed allowlist. Only the final response node can emit text. Render monetary totals, dietary labels, statuses and approval controls directly from validated structured events.

| Event | Payload | Client behaviour |
|---|---|---|
| progress | phase, label | Acknowledge accepted turn before model work |
| interpretation, decision, guardrail, consent | Safe facts, source, reason code and outcome | Append to Activity without exposing hidden reasoning |
| output, order_status | Redacted final answer or verified state change | Reconcile the timeline without duplicating Chat text |
| tool_started | call_id, tool, safe summary | Open running activity row |
| tool_finished | call_id, outcome, duration_ms, safe result summary | Complete the matching row, including errors |
| results | eligible dishes, next cursor | Render only dish names initially. Keep stable dish IDs for selection and details |
| clarification | question, optional choices | Finish this turn awaiting input |
| cart_updated | server cart and version | Apply only a newer committed revision for the active cart |
| preview | public review reference, stage, expiry, total, lines, destination summary | Render trusted controls. Resolve private confirmation ID on server |
| text_delta | display text | Append in sequence. Keep prior validated suggestions visible |
| receipt | order_id, status, cart reference | Replace approval controls and refresh active cart |
| error | safe code, message, recovery action | Retain prior committed state |
| done | outcome, latest revision, next expected action | End busy state exactly once on a healthy connection |

## Reconnect, concurrency and tracking

- Persist turn acceptance, safe final message, tool summaries and committed references. Use a unique owner, conversation and turn key. A repeated POST with the same body returns the recorded state. A different body under the same key is a conflict. Never repeat a write to reconstruct missing text.
- On a gap, disconnect or page reload, fetch GET /api/conversations/{id}/turns/{turn_id} for owner-scoped status and the last saved snapshot. Refresh view_cart and any pending receipt via MCP. Poll the snapshot briefly while processing continues. If interrupted, label partial text and offer a fresh turn. This version recovers state without replaying every token.
- Stop aborts the browser stream and requests cancellation of pending generation. Check for committed effects before showing the result. A stopped reply does not cancel an order. Enforce an explicit cancellation action.
- Refresh the cart on focus and after tool writes. When a second client changes it, disable stale previews on refresh and reject stale approval server-side even before refresh. Never announce a successful change from model text alone.
- While a receipt is visible, poll track_order via MCP every five seconds until terminal. For push tracking add GET /api/orders/{id}/events with owner checks, an initial snapshot and only changed states. Use one tracking method at a time, falling back to polling on stream failure. Stop on logout, terminal status or expired access.

## Acceptance checks

Proposed targets for a warm deployment are first visible progress within one second at p95 and a cart redraw within 250 ms of receiving cart_updated. Measure server latency independently. Verify genuine incremental rendering on the deployed proxy, split rupee symbols and Unicode, multi-frame chunks, delayed model output, failed tool calls, duplicate events, reconnect after commit, expired sessions, double clicks, isolated tabs, late cart revisions and narrow-screen keyboard navigation. Test with a screen reader announcing completed updates only. Report measured results separately from these goals.
