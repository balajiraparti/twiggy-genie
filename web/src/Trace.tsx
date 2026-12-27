import type { TraceEventApi } from "./api";

// Tool name: what it is doing now, and what it did. Raw events stay in the Activity tab.
const TOOLS: Record<string, [string, string]> = {
  search_restaurants: ["Searching open restaurants", "Searched open restaurants"],
  get_menu: ["Reading the menu", "Read the menu"],
  view_cart: ["Checking your cart", "Checked your cart"],
  add_to_cart: ["Updating your cart", "Updated your cart"],
  preview_order: ["Preparing your order review", "Prepared your order review"],
  place_order: ["Placing your order", "Placed your order"],
  get_order_history: ["Looking up past orders", "Looked up past orders"],
  track_order: ["Checking your order", "Checked your order"],
  cancel_order: ["Cancelling your order", "Cancelled your order"],
  get_profile: ["Reading your profile", "Read your profile"],
  save_profile: ["Saving your profile", "Saved your profile"],
};

const seconds = (ms: number) =>
  ms < 100 ? "under 0.1 s" : `${(ms / 1000).toFixed(1)} s`;

function join(...parts: Array<string | false | undefined>) {
  return parts.filter(Boolean).join(" · ");
}

function describe(ev: TraceEventApi): string | null {
  if (ev.type === "tool_started" || ev.type === "tool_finished") {
    const [doing, did] = TOOLS[ev.tool || ""] || ["Working", "Finished a step"];
    if (ev.type === "tool_started") return `${doing}…`;
    const time = ev.duration_ms !== undefined && seconds(ev.duration_ms);
    return ev.outcome && ev.outcome !== "ok"
      ? join(`${doing} did not work`, ev.outcome.toLowerCase().replace(/_/g, " "), time)
      : join(did, typeof ev.summary === "string" && ev.summary, time);
  }
  if (ev.type === "retrieval")
    return join(
      "Checked what I know about you",
      `${ev.facts ?? 0} saved tastes`,
      `${ev.episodes ?? 0} past meals`,
    );
  if (ev.type === "search_step")
    return join("Matched dishes to your request", String(ev.note || ""));
  if (ev.type === "reranking") return "Ranked the best matches first";
  if (ev.type === "verification")
    return ev.outcome === "retry"
      ? "Results were not good enough, so I searched again"
      : "Checked the results against your request";
  return null;
}

/** One plain line per step. A finished tool call replaces its "running" line. */
function steps(events: TraceEventApi[]) {
  const out: Array<{ tool?: string; text: string }> = [];
  for (const ev of events) {
    const text = describe(ev);
    if (!text) continue;
    const running =
      ev.type === "tool_finished"
        ? out.findIndex((s) => s.tool === ev.tool)
        : -1;
    const step = {
      tool: ev.type === "tool_started" ? ev.tool : undefined,
      text,
    };
    if (running >= 0) out[running] = step;
    else out.push(step);
  }
  return out;
}

export function Trace({
  events,
  live,
}: {
  events: TraceEventApi[];
  live?: boolean;
}) {
  const list = steps(events);
  if (!list.length) return null;
  return (
    // Open while the turn runs, then folded away but still there to read.
    <details key={live ? "live" : "done"} className="trace" open={live}>
      <summary>
        {live ? "Working on it" : `What I did · ${list.length} step${list.length > 1 ? "s" : ""}`}
      </summary>
      <ol>
        {list.map((s, i) => (
          <li key={i}>{s.text}</li>
        ))}
      </ol>
    </details>
  );
}
