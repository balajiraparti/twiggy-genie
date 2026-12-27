import { useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Brain,
  CheckCircle,
  MessageSquare,
  Search,
  ShoppingBag,
  Square,
  Trash2,
  TriangleAlert,
  X,
} from "lucide-react";
import {
  cancelOrderApi,
  createConversationApi,
  editCartApi,
  eraseMemoryApi,
  getActivityApi,
  getCartApi,
  getConversationTurnsApi,
  getMemoryApi,
  getOperationApi,
  getTurnStatusApi,
  listConversationsApi,
  setMemoryApi,
  stopTurnApi,
  streamChatApi,
  type ApiSession,
  type CartSnapshotApi,
  type ChatResponseApi,
  type MemorySnapshotApi,
  type TraceEventApi,
  type UiProfile,
} from "./api";
import { Orders } from "./Orders";
import { VoiceButton } from "./VoiceButton";
import { go } from "./main";

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  response?: ChatResponseApi;
  trace?: TraceEventApi[];
  streaming?: boolean;
  needsGrant?: boolean;
  retry?: () => void;
};

function traceBadge(ev: TraceEventApi): string | null {
  if (ev.type === "greeting") return ev.text || "Thinking…";
  if (["screen_model", "model", "verifier_model", "reply_model"].includes(ev.type))
    return `${ev.provider || "model"} (${ev.outcome || ""})`;
  if (ev.type === "tool_started") return `Running ${ev.tool || "tool"}…`;
  if (ev.type === "tool_finished")
    return `${ev.tool || "tool"}: ${ev.outcome || "ok"}`;
  if (ev.type === "search_step")
    return `Search try ${ev.attempt}: ${ev.note || ev.outcome}`;
  if (ev.type === "verification")
    return `Check ${ev.round ?? 1}: ${ev.outcome === "retry" ? "search again" : ev.outcome}${ev.note ? ` (${String(ev.note).replace(/_/g, " ")})` : ""}`;
  if (ev.type === "reranking") return `Ranking: ${ev.outcome}`;
  if (ev.type === "retrieval" && ev.stages_ms)
    return `Memory recall (${ev.facts ?? 0} tastes, ${ev.episodes ?? 0} episodes)`;
  return null;
}

function decisionActionFor(
  resp: ChatResponseApi,
  accept: boolean,
): Record<string, unknown> | null {
  const ref = resp.review_ref;
  if (!ref) return null;
  if (resp.kind === "preview") {
    return {
      type: accept ? "confirm" : "decline",
      review_ref: ref,
      stage: resp.preview?.stage || "FIRST",
    };
  }
  if (resp.kind === "budget") {
    return {
      type: accept ? "accept_budget" : "decline_offer",
      review_ref: ref,
      amount: resp.total ?? resp.preview?.total,
    };
  }
  if (resp.kind === "replacement") {
    return {
      type: accept ? "accept_replacement" : "decline_offer",
      review_ref: ref,
    };
  }
  if (resp.kind === "confirm_cancel") {
    return {
      type: accept ? "confirm_cancel" : "decline_cancel",
      review_ref: ref,
      order_id: resp.receipt?.order_id,
    };
  }
  return null;
}

function classifyEvent(ev: TraceEventApi): string {
  if (ev.outcome && !["ok", "allowed", "done", "natural", "draft"].includes(ev.outcome) && ev.type !== "decision") {
    if (
      ev.type === "guardrail" &&
      ["refused", "unavailable", "unusual", "unrelated", "private", "injection"].includes(
        ev.outcome,
      )
    )
      return "Errors";
    if (ev.type === "failure" || ev.code) return "Errors";
    if (["model", "screen_model", "reply_model", "tool_finished"].includes(ev.type) && ev.outcome !== "ok")
      return "Errors";
  }
  if (ev.type === "tool_started" || ev.type === "tool_finished") return "Tools";
  if (["model", "screen_model", "reply_model", "wording", "guardrail"].includes(ev.type))
    return "Models";
  if (ev.type === "retrieval" || ev.type === "learning") return "Memory";
  return "Decisions";
}

export function LiveWorkspace({
  profile,
  page,
  prompt,
  consume,
  session,
  onSelectConversation,
}: {
  profile: UiProfile;
  page: string;
  prompt: string;
  consume: () => void;
  session: ApiSession;
  onSelectConversation: (cid: string) => void;
}) {
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [cart, setCart] = useState<CartSnapshotApi | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [busyTurnId, setBusyTurnId] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [overLimit, setOverLimit] = useState("");
  const [voiceNotice, setVoiceNotice] = useState("");
  const [activity, setActivity] = useState<TraceEventApi[]>([]);
  const [actFilter, setActFilter] = useState("All");
  const [conversations, setConversations] = useState<
    Array<{ conversation_id: string; created_at: string; updated_at: string }>
  >([]);
  const [memSnap, setMemSnap] = useState<MemorySnapshotApi | null>(null);
  const [showMem, setShowMem] = useState(false);
  const [recoveredOps, setRecoveredOps] = useState<Record<string, { status: string; order_id?: string | null }>>({});
  const feedEndRef = useRef<HTMLDivElement>(null);

  async function refreshCart() {
    try {
      setCart(await getCartApi(session.token));
    } catch {
      /* ignore transient */
    }
  }

  async function refreshMemory() {
    try {
      setMemSnap(await getMemoryApi(session.token));
    } catch {
      /* ignore transient */
    }
  }

  async function refreshActivity(cid = session.conversationId) {
    try {
      setActivity(await getActivityApi(session.token, cid));
    } catch {
      /* ignore transient */
    }
  }

  useEffect(() => {
    refreshCart();
    refreshMemory();
    const onFocus = () => refreshCart();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [session.token]);

  useEffect(() => {
    setOverLimit("");
    refreshCart();
  }, [profile.budget]);

  useEffect(() => {
    setMessages([]);
    setNotice("");
    let cancelled = false;
    let pollTimer: number | undefined;
    const loadTurns = () => {
      getConversationTurnsApi(session.token, session.conversationId)
        .then((rows) => {
          if (cancelled) return;
          const restored: ChatMessage[] = [];
          let stillRunning = false;
          for (const r of rows) {
            restored.push({
              id: `u-${r.turn_id}`,
              role: "user",
              text: r.input === "[message withheld]" ? "(structured action)" : r.input,
            });
            if (r.output) {
              restored.push({
                id: `a-${r.turn_id}`,
                role: "assistant",
                text: r.output.text,
                response: r.output,
              });
            } else if (r.status === "RUNNING") {
              stillRunning = true;
              restored.push({
                id: `a-${r.turn_id}`,
                role: "assistant",
                text: "Still finishing this request…",
                streaming: true,
              });
              getTurnStatusApi(session.token, session.conversationId, r.turn_id)
                .then((snap) => {
                  if (!cancelled && snap.output) loadTurns();
                })
                .catch(() => {});
            }
          }
          setMessages((prev) => {
            // A message sent while this loaded, such as the one typed on the home page, stays.
            const mine = prev.filter((m) => m.role === "user" || m.trace);
            const live = new Map(mine.map((m) => [m.id, m]));
            const known = new Set(restored.map((m) => m.id));
            return [
              ...restored.map((m) => live.get(m.id) || m),
              ...mine.filter((m) => !known.has(m.id)),
            ];
          });
          if (stillRunning && !cancelled) {
            pollTimer = window.setTimeout(loadTurns, 1200);
          }
        })
        .catch(() => {});
    };
    loadTurns();
    refreshActivity(session.conversationId);
    return () => { cancelled = true; if (pollTimer) clearTimeout(pollTimer); };
  }, [session.conversationId, session.token]);

  useEffect(() => {
    if (page === "activity") refreshActivity();
    if (page === "recent") {
      listConversationsApi(session.token)
        .then(setConversations)
        .catch(() => setConversations([]));
    }
    if (page === "edit") setDrawer(true);
    if (page === "new") {
      createConversationApi(session.token).then((c) => {
        onSelectConversation(c.conversation_id);
        go("chat");
      });
    }
  }, [page]);

  useEffect(() => {
    if (prompt && !busyTurnId) {
      sendMessage(prompt);
      consume();
    }
  }, [prompt]);

  useEffect(() => {
    feedEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, busyTurnId]);

  async function sendTurn(
    label: string,
    payload: { message?: string; action?: Record<string, unknown> },
    // Repeating a turn with its own ID returns the stored answer and never acts twice.
    tid = crypto.randomUUID().replace(/-/g, "").slice(0, 16),
  ) {
    if (busyTurnId) return;
    const userMsgId = `u-${tid}`;
    const botMsgId = `a-${tid}`;
    setBusyTurnId(tid);
    setNotice("");
    setMessages((prev) => [
      ...prev.filter((m) => m.id !== userMsgId && m.id !== botMsgId),
      { id: userMsgId, role: "user", text: label },
      { id: botMsgId, role: "assistant", text: "Thinking…", trace: [], streaming: true },
    ]);
    try {
      const result = await streamChatApi(
        session.token,
        {
          conversation_id: session.conversationId,
          turn_id: tid,
          ...payload,
        },
        (ev) => {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === botMsgId
                ? { ...m, trace: [...(m.trace || []), ev] }
                : m,
            ),
          );
        },
      );
      setMessages((prev) =>
        prev.map((m) =>
          m.id === botMsgId
            ? {
                ...m,
                text: result.text,
                response: result,
                streaming: false,
                retry:
                  result.kind === "unavailable"
                    ? () => sendTurn(label, payload)
                    : undefined,
              }
            : m,
        ),
      );
      if (result.cart) setCart(result.cart);
      else refreshCart();
      refreshActivity();
      refreshMemory();
    } catch (err) {
      const { code, status } = err as { code?: string; status?: number };
      const needsGrant = code === "MCP_GRANT_REQUIRED";
      const text = needsGrant
        ? "I need your permission to search menus, edit your cart and manage simulated orders."
        : status === 401
          ? "Your session has ended. Please sign in again to carry on."
          : code === "GENIE_DISABLED"
            ? "I'm switched off on this server. Set ENABLE_GENIE=true and restart it."
            : code === "TURN_BUSY"
              ? "I'm still working on your last message. Give me a moment."
              : status === 429
                ? "That's a lot of messages at once. Please wait a minute and try again."
                : "I can't reach the kitchen right now, so I haven't done anything with that message.";
      setMessages((prev) =>
        prev.map((m) =>
          m.id === botMsgId
            ? {
                ...m,
                text,
                needsGrant,
                retry:
                  needsGrant || status === 401
                    ? undefined
                    : () => sendTurn(label, payload, tid),
                streaming: false,
              }
            : m,
        ),
      );
    } finally {
      setBusyTurnId(null);
    }
  }

  function sendMessage(text: string) {
    const clean = text.trim();
    if (!clean || busyTurnId) return;
    setDraft("");
    go("chat");
    sendTurn(clean, { message: clean });
  }

  function sendAction(label: string, action: Record<string, unknown>) {
    if (busyTurnId) return;
    go("chat");
    sendTurn(label, { action });
  }

  // A limit given in chat is lifted by clearing the cart. The saved budget is in Preferences.
  function howToRaise(from: CartSnapshotApi) {
    return from.constraints?.max_total === from.effective_cap
      ? "To add more, clear the cart and tell Genie your new limit."
      : "To add more, change your budget in Preferences.";
  }

  async function mutateCart(payload: Record<string, unknown>) {
    setOverLimit("");
    try {
      const next = await editCartApi(session.token, payload);
      setCart(next);
      setNotice(next.lines.length ? `Cart updated · ₹${next.total}` : "Cart cleared");
    } catch (err: unknown) {
      const e = err as { code?: string; message?: string };
      if (e.code === "VERSION_CONFLICT") {
        setNotice("Cart changed externally — refreshed latest cart.");
      } else if (e.code === "BUDGET_EXCEEDED" || e.code === "TOTAL_EXCEEDED") {
        const line = cart?.lines.find((l) => l.dish_id === payload.dish_id);
        if (cart && line) {
          setNotice("");
          setOverLimit(
            `One more ${line.name} would make ₹${cart.total + line.unit_price}, ` +
              `above your ₹${cart.effective_cap} limit. ${howToRaise(cart)}`,
          );
        }
      } else {
        setNotice(e.message || "Could not update cart");
      }
      refreshCart();
    }
  }

  if (
    ["profile", "apps", "consent", "home", "logout", "onboard"].includes(page)
  )
    return null;

  if (page === "recent") {
    return (
      <main className="page">
        <h1>Recent chats</h1>
        <p>
          <a href="#new">+ Start a new conversation</a> (your cart and saved tastes persist across chats).
        </p>
        <ul className="chatList">
        {conversations.map((c) => (
          <li key={c.conversation_id}>
            <button
              onClick={() => {
                onSelectConversation(c.conversation_id);
                go("chat");
              }}
            >
              <MessageSquare />
              Chat ·{" "}
              {new Date(c.updated_at).toLocaleString(undefined, {
                day: "numeric",
                month: "short",
                hour: "numeric",
                minute: "2-digit",
              })}
              {c.conversation_id === session.conversationId && (
                <span className="tag">Current</span>
              )}
            </button>
          </li>
        ))}
        </ul>
      </main>
    );
  }

  if (page === "orders" || page.startsWith("order-") || page.startsWith("TG-")) {
    return (
      <Orders
        key={page}
        page={page}
        session={session}
        onCancelLive={async (orderId) => {
          await cancelOrderApi(session.token, orderId);
        }}
      />
    );
  }

  const cartLines = cart?.lines || [];
  const cartCount = cartLines.reduce((s, l) => s + l.quantity, 0);
  const cartSum = cart?.total || 0;
  const cap = cart?.effective_cap ?? null;
  const limitBlockers = ["BUDGET_EXCEEDED", "TOTAL_EXCEEDED"];
  const otherBlockers = (cart?.blockers || []).filter((b) => !limitBlockers.includes(b));

  return (
    <div className="workspace">
      <main className="conversation">
        <div className="tabs wrap">
          <a href="#chat" aria-current={page !== "activity"}>
            Chat
          </a>
          <a href="#activity" aria-current={page === "activity"}>
            Activity ({activity.length})
          </a>
          <button
            type="button"
            className="tabBtn"
            onClick={() => {
              refreshMemory();
              setShowMem(!showMem);
            }}
          >
            <Brain size={16} /> Memory:{" "}
            {memSnap?.enabled === false ? "Off" : "On"} (
            {memSnap?.facts.length ?? 0})
          </button>
          <span className="spacer" />
          <small>Genie · {profile.city}</small>
        </div>

        {showMem && (
          <div className="notice memoryPanel">
            <div className="wrap">
              <b>What Genie remembers{memSnap?.enabled ? "" : " (paused)"}</b>
              <span className="spacer" />
              <button
                type="button"
                onClick={async () => {
                  await setMemoryApi(session.token, !(memSnap?.enabled ?? true));
                  refreshMemory();
                }}
              >
                {memSnap?.enabled ? "Pause memory" : "Enable memory"}
              </button>
              <button
                type="button"
                onClick={async () => {
                  await eraseMemoryApi(session.token);
                  refreshMemory();
                }}
              >
                <Trash2 size={15} /> Clear saved memory
              </button>
              <button type="button" onClick={() => setShowMem(false)}>
                Close
              </button>
            </div>
            {memSnap?.facts.length ? (
              <p>
                <b>Preferences:</b>{" "}
                {memSnap.facts
                  .map(
                    (f) =>
                      `${f.polarity === "dislike" ? "dislikes " : ""}${f.value} (${f.scope})`,
                  )
                  .join(" · ")}
              </p>
            ) : (
              <p>
                <small>
                  No saved tastes yet. Tell Genie things like “remember I like
                  crispy dosa for breakfast”.
                </small>
              </p>
            )}
            {memSnap?.episodes.length ? (
              <p>
                <b>Recent episodes:</b>{" "}
                {memSnap.episodes
                  .slice(0, 3)
                  .map((e) => e.summary)
                  .join(" | ")}
              </p>
            ) : null}
          </div>
        )}

        <section
          className={
            "feed " + (!messages.length && page !== "activity" ? "empty" : "")
          }
        >
          {page === "activity" ? (
            <>
              <div className="wrap">
                <small>What Genie did for each message</small>
                <span className="spacer" />
                <button type="button" onClick={() => refreshActivity()}>
                  Refresh
                </button>
              </div>
              <div className="wrap filters">
                {["All", "Models", "Tools", "Memory", "Decisions", "Errors"].map(
                  (tab) => (
                    <button
                      key={tab}
                      aria-pressed={actFilter === tab}
                      onClick={() => setActFilter(tab)}
                    >
                      {tab}
                    </button>
                  ),
                )}
              </div>
              {activity
                .filter((ev) => actFilter === "All" || classifyEvent(ev) === actFilter)
                .map((ev, idx) => {
                  const cat = classifyEvent(ev);
                  const title =
                    ev.provider
                      ? `${ev.type}: ${ev.provider} (${ev.model}) -> ${ev.outcome}`
                      : ev.tool
                        ? `${ev.type}: ${ev.tool} -> ${ev.outcome || "running"}`
                        : ev.job
                          ? `learning (${ev.job}) -> ${ev.outcome}`
                          : `${ev.type}${ev.outcome ? `: ${ev.outcome}` : ""}`;
                  return (
                    <details key={idx} open={idx >= activity.length - 8} className="row">
                      <summary>
                        {cat === "Tools" ? (
                          <Search size={16} />
                        ) : cat === "Errors" ? (
                          <TriangleAlert size={16} />
                        ) : (
                          <CheckCircle size={16} />
                        )}{" "}
                        {title}
                        {ev.duration_ms !== undefined ? ` (${ev.duration_ms} ms)` : ""}
                      </summary>
                      <pre className="traceJson">{JSON.stringify(ev, null, 2)}</pre>
                    </details>
                  );
                })}
              {!activity.length && <p>No activity recorded yet in this conversation.</p>}
            </>
          ) : !messages.length ? (
            <>
              <h1>What are you in the mood for?</h1>
              <p>
                {profile.diet} · ₹{profile.budget} budget · Avoids{" "}
                {profile.avoid.length ? profile.avoid.join(", ") : "none"}
              </p>
              <p>
                <small>
                  Just tell me in your own words. You can change your mind as we
                  go, and I always show you the order before placing it.
                </small>
              </p>
            </>
          ) : (
            <div className="chatThread">
              {messages.map((m, mIdx) => {
                const isLatestBot = mIdx === messages.length - 1;
                return m.role === "user" ? (
                  <div key={m.id} className="bubble">
                    {m.text}
                  </div>
                ) : (
                  <div key={m.id} className="botTurn">
                    <p className="botText">
                      {m.text}
                      {m.streaming && (
                        <span className="typing" aria-hidden="true">
                          <i />
                          <i />
                          <i />
                        </span>
                      )}
                    </p>
                    {m.needsGrant && (
                      <a
                        className="button primary"
                        href="/api/auth/login/mcp?next=chat"
                      >
                        Allow access
                      </a>
                    )}
                    {m.retry && isLatestBot && (
                      <button type="button" onClick={m.retry}>
                        Try again
                      </button>
                    )}
                    {m.streaming && m.trace && m.trace.length > 0 && (
                      <div className="traceChips">
                        {m.trace
                          .map(traceBadge)
                          .filter(Boolean)
                          .map((lbl, i) => (
                            <small key={i} className="chip">
                              {lbl}
                            </small>
                          ))}
                      </div>
                    )}
                    {m.response?.suggestions && isLatestBot && (
                      <ul className="choices">
                        {m.response.suggestions.map((s) => (
                          <li key={s.dish_id}>
                            <button
                              type="button"
                              className="choice"
                              title="Tell me more"
                              onClick={() =>
                                sendAction(`Tell me about ${s.name}`, {
                                  type: "select",
                                  dish_id: s.dish_id,
                                })
                              }
                            >
                              <b>{s.name}</b>
                              <small>
                                ₹{s.price} · {s.restaurant_name}
                              </small>
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                sendAction(
                                  `${m.response!.swapping ? "Swap to" : "Add"} ${s.name}`,
                                  { type: "edit", operation: "add", dish_id: s.dish_id },
                                )
                              }
                            >
                              {m.response!.swapping ? "Swap" : "Add"}
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                    {m.response?.dish && (
                      <div className="notice">
                        <b>{String(m.response.dish.name || "")}</b>{" "}
                        <small>
                          ·{" "}
                          {String(m.response.dish.restaurant_name || "")}
                        </small>
                        <p>
                          <small>
                            {String(m.response.dish.veg_type || "")} · Spice{" "}
                            {String(m.response.dish.spice_level ?? "")}/5 ·{" "}
                            {String(m.response.dish.prep_minutes ?? "")} min · ₹
                            {String(m.response.dish.price ?? "")}
                          </small>
                        </p>
                        <div className="wrap">
                          {isLatestBot && (
                            <>
                              <button
                                className="primary"
                                onClick={() => sendMessage("yes")}
                              >
                                Yes, add to cart
                              </button>
                              <button onClick={() => sendMessage("no")}>No</button>
                            </>
                          )}
                        </div>
                      </div>
                    )}
                    {m.response?.preview && (
                      <div className="notice">
                        <b>
                          Order Preview · {m.response.preview.restaurant_name}
                          {m.response.preview.stage === "SECOND" &&
                            " · second confirmation"}
                        </b>
                        {m.response.preview.lines.map((l) => (
                          <div key={l.dish_id} className="bill">
                            <span>
                              {l.name} × {l.quantity}
                            </span>
                            <b>₹{l.line_total}</b>
                          </div>
                        ))}
                        <div className="bill">
                          <span>Fees</span>
                          <span>₹{m.response.preview.fees}</span>
                        </div>
                        <div className="bill">
                          <b>Total</b>
                          <b>₹{m.response.preview.total}</b>
                        </div>
                        <p>
                          <small>
                            ETA ~{m.response.preview.eta_minutes} min ·{" "}
                            {m.response.preview.destination_summary}
                          </small>
                        </p>
                        {m.response.review_ref && isLatestBot && (
                          <div className="wrap">
                            <button
                              className="primary"
                              onClick={() => {
                                const act = decisionActionFor(m.response!, true);
                                if (act) sendAction("Confirm order", act);
                              }}
                            >
                              {m.response.preview.stage === "SECOND"
                                ? "Confirm final total"
                                : "Confirm order"}
                            </button>
                            <button
                              onClick={() => {
                                const act = decisionActionFor(m.response!, false);
                                if (act) sendAction("Decline", act);
                              }}
                            >
                              Decline
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                    {!m.response?.preview &&
                      m.response?.review_ref &&
                      isLatestBot &&
                      ["budget", "replacement", "confirm_cancel"].includes(
                        m.response.kind,
                      ) && (
                        <div className="notice wrap">
                          <button
                            className="primary"
                            onClick={() => {
                              const act = decisionActionFor(m.response!, true);
                              if (act) sendAction("Yes, confirm", act);
                            }}
                          >
                            Yes, confirm
                          </button>
                          <button
                            onClick={() => {
                              const act = decisionActionFor(m.response!, false);
                              if (act) sendAction("No, decline", act);
                            }}
                          >
                            No, decline
                          </button>
                        </div>
                      )}
                    {m.response?.status === "UNKNOWN" && m.response?.operation_ref && (
                      <div className="notice">
                        <b>Order status uncertain</b>
                        <p>
                          <small>
                            Checking operation{" "}
                            {m.response.operation_ref.slice(0, 12)}…
                          </small>
                        </p>
                        {recoveredOps[m.response.operation_ref]?.order_id ? (
                          <a
                            className="button primary"
                            href={`#order-${recoveredOps[m.response.operation_ref].order_id}`}
                          >
                            View recovered receipt →
                          </a>
                        ) : (
                          <button
                            type="button"
                            onClick={async () => {
                              const ref = m.response!.operation_ref!;
                              try {
                                const op = await getOperationApi(session.token, ref);
                                setRecoveredOps((prev) => ({ ...prev, [ref]: op }));
                              } catch {
                                setNotice("Operation did not commit; safe to review and retry.");
                              }
                            }}
                          >
                            Check order status
                          </button>
                        )}
                      </div>
                    )}
                    {m.response?.receipt && (
                      <div className="notice">
                        <b>
                          Order {m.response.receipt.status.replace(/_/g, " ").toLowerCase()} ·{" "}
                          {m.response.receipt.restaurant_name} (₹
                          {m.response.receipt.total})
                        </b>
                        <p>
                          <a href={`#order-${m.response.receipt.order_id}`}>
                            View &amp; track order →
                          </a>
                        </p>
                      </div>
                    )}
                    {m.response?.preferences && m.response.preferences.length > 0 && (
                      <p>
                        <small>
                          Saved tastes: {m.response.preferences.join(", ")}
                        </small>
                      </p>
                    )}
                    {m.response?.episodes && m.response.episodes.length > 0 && (
                      <div className="cardList">
                        {m.response.episodes.map((ep, idx) => (
                          <div key={idx} className="row">
                            <small>
                              [{String(ep.outcome || "episode")}]{" "}
                              {String(ep.summary || "")}
                            </small>
                          </div>
                        ))}
                      </div>
                    )}
                    {m.response?.carts && m.response.carts.length > 0 && (
                      <div className="cardList">
                        {m.response.carts.map((c, idx) => (
                          <div key={idx} className="row">
                            <small>
                              Snapshot ₹{String(c.total || 0)} ·{" "}
                              {Array.isArray(c.lines)
                                ? c.lines
                                    .map(
                                      (l: Record<string, unknown>) =>
                                        `${l.quantity}× ${l.name}`,
                                    )
                                    .join(", ")
                                : ""}
                            </small>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
              <div ref={feedEndRef} />
            </div>
          )}
        </section>

        {page !== "activity" && (
          <div className="composer">
            {notice && <small role="status">{notice}</small>}
            {voiceNotice && <small role="status">{voiceNotice}</small>}
            <form
              className="request"
              onSubmit={(e) => {
                e.preventDefault();
                sendMessage(draft);
              }}
            >
              <input
                value={draft}
                disabled={!!busyTurnId}
                onChange={(e) => setDraft(e.target.value)}
                aria-label="Ask Genie"
                placeholder="Tell Genie what you'd like"
              />
              <VoiceButton
                token={session.token}
                text={draft}
                onText={setDraft}
                onNotice={setVoiceNotice}
                disabled={!!busyTurnId}
              />
              {busyTurnId ? (
                <button
                  type="button"
                  aria-label="Stop"
                  className="danger"
                  onClick={() =>
                    stopTurnApi(session.token, session.conversationId, busyTurnId)
                  }
                >
                  <Square size={16} />
                </button>
              ) : (
                <button aria-label="Send" className="primary">
                  <ArrowUp />
                </button>
              )}
            </form>
            {!messages.length && (
              <div className="wrap filters">
                {[
                  "I'm craving something spicy under ₹300",
                  "Order two masala dosas",
                  "Something light for lunch",
                  "Kuch meetha chahiye",
                ].map((t) => (
                  <button key={t} onClick={() => sendMessage(t)}>
                    {t}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        <button
          className={cartCount ? "drawerButton primary" : "drawerButton"}
          onClick={() => setDrawer(true)}
        >
          <ShoppingBag />
          View cart · {cartCount} · ₹{cartSum}
        </button>
      </main>

      {drawer && (
        <button
          className="shade"
          aria-label="Dismiss"
          onClick={() => setDrawer(false)}
        />
      )}

      <aside className={drawer ? "cart shown" : "cart"}>
        <div className="wrap">
          <h2>Your order</h2>
          <span className="spacer" />
          <button
            className="mobile"
            aria-label="Close cart"
            onClick={() => setDrawer(false)}
          >
            <X />
          </button>
        </div>
        {!cartCount ? (
          <div className="empty">
            <ShoppingBag />
            <h3>Your tiffin is empty</h3>
            <p>Ask Genie in chat to find a dish or repeat a past order.</p>
          </div>
        ) : (
          <>
            <h3>{cart?.restaurant_name || "Current restaurant"}</h3>
            {otherBlockers.length > 0 && (
              <div role="alert" className="notice">
                <b>Cart blocker: {otherBlockers.join(", ")}</b>
              </div>
            )}
            {cartLines.map((line) => (
              <div className="row" key={line.dish_id}>
                <b>{line.name}</b>
                <p>
                  <small>
                    {line.veg_type} · Spice {line.spice_level}/5
                  </small>
                </p>
                <div className="wrap">
                  <button
                    aria-label="Decrease quantity"
                    onClick={() =>
                      mutateCart({
                        expected_version: cart!.version,
                        operation: line.quantity <= 1 ? "remove" : "set",
                        dish_id: line.dish_id,
                        quantity: line.quantity <= 1 ? undefined : line.quantity - 1,
                        request_id: crypto.randomUUID(),
                      })
                    }
                  >
                    −
                  </button>
                  {line.quantity}
                  <button
                    aria-label="Increase quantity"
                    onClick={() =>
                      mutateCart({
                        expected_version: cart!.version,
                        operation: "set",
                        dish_id: line.dish_id,
                        quantity: line.quantity + 1,
                        request_id: crypto.randomUUID(),
                      })
                    }
                  >
                    +
                  </button>
                  <span className="spacer" />₹{line.line_total}
                </div>
              </div>
            ))}
            <button
              onClick={() =>
                mutateCart({
                  expected_version: cart!.version,
                  operation: "clear",
                  request_id: crypto.randomUUID(),
                })
              }
            >
              Clear cart
            </button>
            <div className="spacer" />
            <h2>Total · ₹{cartSum}</h2>
            {cap !== null && cartSum <= cap && (
              <small>
                Limit ₹{cap} · ₹{cap - cartSum} left
              </small>
            )}
            {cart && cap !== null && cartSum > cap && (
              <div role="alert" className="notice">
                Your total is ₹{cartSum - cap} above your ₹{cap} limit. {howToRaise(cart)}
              </div>
            )}
            {overLimit && (
              <div role="alert" className="notice">
                {overLimit}
              </div>
            )}
            <button
              className="primary"
              disabled={!!busyTurnId}
              onClick={() => {
                setDrawer(false);
                sendAction("Show me the order", { type: "preview" });
              }}
            >
              Review order in chat
            </button>
          </>
        )}
        {notice && <small>{notice}</small>}
      </aside>
    </div>
  );
}
