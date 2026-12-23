# Genie Activity | Live decision and tool trace

[PRD](../PRD.md) · [Streaming contract](GENIE_STREAMING.md) · [OAuth](MCP_OAUTH.md) · [Build plan](superpowers/plans/2026-12-22-twiggy-genie.md)

## 1. Purpose and placement

A diner can answer “Why did Genie choose this dish?”, “What changed in my cart?” and “Did it actually place the order?” An assessor can inspect the same evidence without opening developer tools. **Chat** and **Activity** are peer tabs within one conversation. The cart stays visible beside either tab on desktop. The two views share a single running turn and one event subscription. Switching tabs never starts a fresh agent run.

Keep a compact current action in Chat with a “View activity” link. Show an unread count of completed steps on Activity while Chat is selected. If approval becomes necessary while viewing Activity, show “Review needed · Return to chat”. The log is read-only. It cannot approve, repeat or cancel a transaction.

## 2. Desktop layout

Illustrative data for a Bengaluru vegetarian diner avoiding peanut. The example assumes a 12-minute simulated trip. Timings are examples, not benchmark results.

```text
Twiggy Genie     Bengaluru · Demo address                 Profile
[ Chat ] [ Activity • Live ]                             Cart (1)
──────────────────────────────────────────────────────────────────────
This conversation  ▾   Latest turn ▾    Search events    Royal Co 19
All  Decisions  Tools  Outputs  Errors    Follow live ✓   D0452 × 1
                                                         ₹286
Turn 04   “Add the first one”   2 calls · 1.4 s          ETA 27 min
  0.00   Request       Selected the first result
  0.04   Decision      Matched D0452 from the last list
  0.08   Tool       ✓  add_to_cart                 320 ms
  0.40   Cart          0 → 1 item · ₹0 → ₹286
  0.48   Tool       ✓  preview_order               210 ms
  0.69   Guardrail     Review required · ₹286
  1.40   Output        “Added Schezwan Fried Rice …”
           Waiting for your approval  [Return to chat]
──────────────────────────────────────────────────────────────────────
Selected event   add_to_cart                  Success · 320 ms
Input            dish_id D0452 · quantity 1
Result           Cart version 3 · ₹286 · 1 item
Effect           One item added · No order placed
[Summary] [Redacted JSON]                   [Copy safe details]
```

On mobile, show a single timeline column, horizontal filter chips, a sticky cart summary and a full-height detail sheet. Closing the sheet restores focus to the selected event. Support keyboard tab navigation, visible focus, status text and icons, local timestamps with IST offset, relative durations, reduced motion and a polite live region for completed steps. Preserve each tab's scroll position.

## 3. What gets recorded

| Event | Visible information | Source of truth |
|---|---|---|
| Request | Redacted user message, turn number and time | Accepted user turn |
| Interpretation | City, diet, exclusions, spend, spice, ETA and quantity with profile or message source | Validated structured intent |
| Decision | Selected action, short explanation, candidate references and applicable rule | Graph transition plus validated fields |
| Tool | Name, start, elapsed time, safe input, safe output, status, attempt and error code | Actual MCP client invocation and response |
| Guardrail | Passed or blocked rule, affected item, corrective action | Commerce validation result |
| Cart | Before and after quantities, price, total and revision | Committed server response |
| Consent | Review shown, declined, stale, expired, first approval or second approval required | Server consent state machine |
| Output | Final displayed response and linked dish names, or interrupted partial answer labelled incomplete | Rendered user-visible message |
| Order | Receipt reference and verified status changes | Committed receipt or track_order response |
| Error | Failed phase, safe reason, retry status and recovery outcome | Typed exception mapping |

Generate explanations from reason codes and verified facts. Example: “Excluded D0452 because its declared allergens include soy.” Show this only for a user avoiding soy and a recorded exclusion. “Clarified quantity because two items were selected” requires an actual ambiguity signal. If a tool returns only the final matches, display only that count. Never invent rejected candidates, chain-of-thought, hidden prompts, confidence scores or intermediate model text. Do not expose raw internal reasoning. Distinguish model suggestions, backend checks and committed facts.

For a model-generated reply, assemble streamed deltas into one output event. Display “Generating reply” while incomplete. Preserve what was shown, subject to redaction. Record model identifier and token usage only when supplied. Do not estimate missing counts or charge a user-facing cost from unverified pricing.

## 4. Inspecting a run

- Default to the latest turn with newest activity at the bottom. Expand prior turns on demand. A turn groups its entry summary, outcome, number of actual MCP calls and wall-clock duration. Retries count as calls. Avoid summing overlapping durations.
- Filter by turn, event type, tool name and outcome. Search only sanitized summaries and visible output text. A failed search offers Clear filters. A blocked action is distinct from a technical failure.
- Pair start and finish by call_id, even when results arrive out of order. Expand a tool to compare planned arguments with approved, dispatched arguments when both exist. Display units, result preview, item count and a bounded redacted JSON view. Paginate long results. Do not replay tool calls from this view.
- Follow live until the user scrolls away. Show “3 new events” and a jump action while paused. Pausing scroll leaves the stream active. An unread badge counts completed logical rows, never tokens or heartbeat frames.
- Link from a chat response to its turn and from an Activity output back to its message. Use opaque references and enforce conversation ownership on every read. If a message has been deleted, show “Message unavailable”.
- Empty state explains what will appear after the first request. Reconnecting shows the last confirmed event time. An unfinished tool has status “Outcome unknown” until reconciled. Display “No order placed” only when verified. A disconnected trace cannot imply a failed payment or order.

## 5. Data flow and persistence

```mermaid
flowchart LR
  A[Accepted turn] --> B[Graph and MCP client]
  B --> C[Typed event mapper]
  C --> D[Allowlist and redact]
  D --> E[(Postgres trace events)]
  E --> F[Authenticated chat stream]
  E --> G[Owner-scoped history]
  F --> H[Shared React store]
  G --> H
  H --> I[Chat]
  H --> J[Activity]
  H --> K[Committed cart view]
```

Use the existing /api/chat SSE connection. Add interpretation, decision, guardrail, consent and order_status to the streaming contract. The Activity timeline consumes those plus progress, tool_started, tool_finished, results, cart_updated, preview, receipt, error and done. The backend emits a durable output record at the end of display streaming. No separate model call generates logs.

**Storage.** Add trace_events with owner_id, conversation_id, turn_id, trace_seq, event_id, event_type, occurred_at, optional call_id, parent_event_id, source, outcome, reason_code, duration_ms, schema_version and sanitized payload. Enforce unique event_id and unique (conversation_id, trace_seq). Allocate the cursor under a short conversation lock. Index owner, conversation and cursor. Transport seq orders frames within a turn. trace_seq orders durable events across turns. Heartbeats and individual text deltas have no trace cursor.

**Read API.** GET /api/conversations/{id}/activity?after=cursor&limit=50 returns ascending safe events, next_cursor and has_more. For older pages use before instead of after. With neither cursor return the newest page in chronological order. Reject conflicting cursors and cap pages at 100. GET /api/conversations/{id}/activity/{event_id} returns safe details. Require the authenticated owner on both routes. Return 404 for foreign conversations and events. No browser access to evaluation runs or other users' traces.

**Durability.** Persist sanitized logical events before publishing them. Use the operation reference to reconcile committed writes if the graph crashes before emitting tool_finished. The commerce transaction owns the order outcome. Trace failures must never retry the purchase. If history cannot be written, show “Activity temporarily incomplete”, preserve the receipt, and reconcile missing events from verified operation records. On reconnect request after the last contiguous cursor, merge by event_id and hydrate missing turn state. Background order polling emits one event per status change. Scope this timeline to Genie activity. External assistants' private decisions are unavailable.

## 6. Privacy and verification

Allowlist safe fields server-side before storage, SSE, search, copying and history. Never record bearer or refresh tokens, OAuth codes, cookies, authorization headers, confirmation IDs, verifier values, raw addresses, contact data, raw prompts, private reasoning, untrusted descriptions or stack traces. Redact free text before persistence. If uncertain, omit the field and render a redaction label. Render all data as escaped text. Keep sensitive preferences limited to the signed-in owner's relevant turn. Proposed retention is seven days with earlier deletion on conversation removal. Keep order records independent of trace retention. Clear cached traces on logout or user switch.

| Acceptance test | Pass condition |
|---|---|
| Switch tabs mid-stream | One model run and one tool execution. Cart and output stay synchronized |
| Ambiguous “make it two” | One clarification decision, no add or placement |
| Soy allergy, Chinese request | Trace explains the recorded incompatibility and shows no unsafe add |
| Decline or double-click high-value review | Distinct stages, no accidental placement or leaked confirmation ID |
| Tool timeout after commit | Unknown state followed by reconciled outcome and exactly one receipt |
| Reconnect, duplicate and out-of-order frames | No duplicate rows or missing completed events after backfill |
| Injected listing and secrets in a fixture | No sensitive or executable content in UI, history response or copied JSON |
| Two authenticated users | No foreign trace access through list, detail, cursor or cache |
| Mobile and keyboard use | Filters, details, return-to-chat and pending approval remain reachable |
