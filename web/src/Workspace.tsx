import { useEffect, useState, useRef } from "react";
import {
  ArrowUp,
  ShoppingBag,
  X,
  Soup,
  Search,
  CheckCircle,
  Store,
  TriangleAlert,
} from "lucide-react";
import {
  menu,
  total,
  tags,
  eligible,
  search,
  type Dish,
  type Line,
} from "./catalog";
import { go, type Profile } from "./main";
import type { ApiSession } from "./api";
import { LiveWorkspace } from "./LiveWorkspace";
import { Review, Orders, type Order } from "./Orders";

type EventRow = { kind: string; title: string; detail: string };
type Turn = { text: string; events: EventRow[] };
export function Workspace(props: {
  profile: Profile;
  page: string;
  prompt: string;
  consume: () => void;
  session?: ApiSession | null;
  onSelectConversation?: (cid: string) => void;
}) {
  if (props.session?.live && props.onSelectConversation) {
    return (
      <LiveWorkspace
        profile={props.profile}
        page={props.page}
        prompt={props.prompt}
        consume={props.consume}
        session={props.session}
        onSelectConversation={props.onSelectConversation}
      />
    );
  }
  return <DemoWorkspace {...props} />;
}

function DemoWorkspace({
  profile,
  page,
  prompt,
  consume,
}: {
  profile: Profile;
  page: string;
  prompt: string;
  consume: () => void;
}) {
  const [draft, edit] = useState("");
  const [turns, history] = useState<Turn[]>([]);
  const [current, select] = useState(-1);
  const [filter, choose] = useState("All");
  const [restaurant, view] = useState("");
  const [term, find] = useState("");
  const [limit, more] = useState(4);
  const [cart, commit] = useState<Line[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [pending, propose] = useState<Line[] | null>(null);
  const [drawer, show] = useState(false);
  const [notice, notify] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const items = menu.filter((d) => eligible(d, profile));
  const turn = turns[current];
  const query = turn?.text || "";
  const results = search(items, query);
  const discover = /restaurant|nearby|other cuisines/i.test(query);
  const soy =
    /chinese/i.test(query) &&
    (/soy/i.test(query) || profile.avoid.includes("soy")) &&
    !results.length;
  const sum = total(cart);
  const count = cart.reduce((s, l) => s + l.qty, 0);
  function reset() {
    choose("All");
    view("");
    find("");
    more(4);
    notify("");
    show(false);
  }
  function record(event: EventRow) {
    history((old) =>
      old.map((t, i) =>
        i === current ? { ...t, events: [...t.events, event] } : t,
      ),
    );
  }
  function submit(text: string) {
    if (!text.trim()) return;
    reset();
    edit("");
    go("chat");
    if (/make it two/i.test(text)) {
      if (cart.length === 1) change(cart[0].dish, 2);
      else notify("Which dish should I make two?");
      return;
    }
    const matches = search(items, text);
    const events = [
      {
        kind: "Tools",
        title: "search_restaurants",
        detail: matches.length + " matching listings in " + profile.city,
      },
      {
        kind: "Decisions",
        title: "Checked menu constraints",
        detail: "Applied your diet and recorded allergen exclusions.",
      },
      {
        kind: matches.length ? "Decisions" : "Errors",
        title: matches.length ? "Suggested dishes" : "No matching listings",
        detail: matches.length
          ? [...new Set(matches.map((d) => d.name))].slice(0, 4).join(", ")
          : "Try a different dish or cuisine.",
      },
    ];
    history([...turns, { text, events }]);
    select(turns.length);
  }
  useEffect(() => {
    if (prompt) {
      submit(prompt);
      consume();
    }
  }, [prompt]);
  useEffect(() => {
    show(page === "edit");
    choose("All");
    if (page === "new") {
      reset();
      select(-1);
      edit("");
      go("chat");
    }
  }, [page]);
  useEffect(() => {
    propose(null);
    commit((old) => old.filter((l) => eligible(l.dish, profile)));
    reset();
  }, [profile]);
  function apply(lines: Line[]) {
    commit(lines);
    propose(null);
    notify(lines.length ? "Cart updated · ₹" + total(lines) : "Cart cleared");
    record({
      kind: "Tools",
      title: "add_to_cart",
      detail:
        lines.map((l) => l.qty + " × " + l.dish.name).join(", ") ||
        "Cart cleared",
    });
  }
  function change(dish: Dish, qty: number) {
    if (cart.some((l) => l.dish.restaurant_id !== dish.restaurant_id)) {
      notify("Clear your cart before switching restaurants.");
      show(true);
      return;
    }
    const next = cart.filter((l) => l.dish.id !== dish.id);
    if (qty > 0) next.push({ dish, qty });
    if (total(next) > profile.budget && total(next) > sum) {
      propose(next);
      show(false);
      return;
    }
    apply(next);
  }
  function add(d: Dish) {
    change(d, (cart.find((l) => l.dish.id === d.id)?.qty || 0) + 1);
  }
  const places = [
    ...new Map(results.map((d) => [d.place, d.place])).keys(),
  ].map((n) => results.find((d) => d.place === n)!);
  const displayed = (
    restaurant
      ? results.filter(
          (d) =>
            d.place === restaurant &&
            d.name.toLowerCase().includes(term.toLowerCase()),
        )
      : discover
        ? places
        : results
  ).filter(
    (d) =>
      filter === "All" ||
      (filter === "Under ₹300" && d.price < 300) ||
      (filter === "4.3+ ★" && d.stars >= 4.3) ||
      (filter === "Spicy" && d.spice_level >= 4) ||
      (filter === "Vegetarian" && d.veg_type === "veg") ||
      (filter === "Prep <20 min" && d.prep_minutes < 20),
  );
  const tabs = (labels: string[]) => (
    <div className="wrap filters">
      {labels.map((f) => (
        <button
          key={f}
          aria-pressed={filter === f}
          onClick={() => {
            choose(f);
            more(4);
          }}
        >
          {f}
        </button>
      ))}
    </div>
  );
  const info = (d: Dish) => (
    <>
      <small>
        {d.veg_type} · Spice {d.spice_level}/5 · {d.prep_minutes} min prep
        <br />
        {tags(d)}
      </small>
      <div className="wrap">
        <b>₹{d.price}</b>
        <button onClick={() => add(d)}>Add</button>
      </div>
    </>
  );
  if (
    ["profile", "apps", "consent", "home", "logout", "onboard"].includes(page)
  )
    return null;
  if (page === "recent")
    return (
      <main className="page">
        <h1>Recent chats</h1>
        {turns.length === 0 && <a href="#new">Start your first chat</a>}
        {turns.map((t, i) => (
          <p key={i}>
            <button
              onClick={() => {
                reset();
                select(i);
                go("chat");
              }}
            >
              {t.text}
            </button>
          </p>
        ))}
      </main>
    );
  if (page === "orders" || page.startsWith("TG-"))
    return (
      <Orders
        key={page}
        page={page}
        orders={orders}
        cancel={(id) => {
          const now = Date.now();
          setOrders((old) =>
            old.map((o) =>
              o.id === id && now - o.created < 45000
                ? { ...o, cancelled: true }
                : o,
            ),
          );
        }}
      />
    );
  if (page === "review" && !pending)
    return (
      <Review
        lines={cart}
        address={profile.address}
        place={() => {
          const id = "TG-" + (2041 + orders.length);
          setOrders([
            { id, created: Date.now(), lines: cart, address: profile.address },
            ...orders,
          ]);
          record({
            kind: "Tools",
            title: "place_order",
            detail: id + " · ₹" + sum + " · Simulated",
          });
          commit([]);
          reset();
          go(id);
        }}
      />
    );
  return (
    <div className="workspace">
      <main className="conversation">
        <div className="tabs wrap">
          <a href="#chat" aria-current={page !== "activity"}>
            Chat
          </a>
          <a href="#activity" aria-current={page === "activity"}>
            Activity
          </a>
          <span className="spacer" />
          <small>Demo · {profile.city}</small>
        </div>
        <section
          className={"feed " + (!turn && page !== "activity" ? "empty" : "")}
        >
          {page === "activity" ? (
            <>
              <small>Read-only · Simulated events</small>
              <h2>{query || "No activity yet"}</h2>
              {tabs(["All", "Decisions", "Tools", "Errors"])}
              {turn?.events
                .filter((e) => filter === "All" || filter === e.kind)
                .map((e, i) => (
                  <details key={i} open className="row">
                    <summary>
                      {e.kind === "Tools" ? (
                        <Search />
                      ) : e.kind === "Errors" ? (
                        <TriangleAlert />
                      ) : (
                        <CheckCircle />
                      )}{" "}
                      {e.title}
                    </summary>
                    <p>{e.detail}</p>
                  </details>
                ))}
              {turn &&
                !turn.events.some(
                  (e) => filter === "All" || filter === e.kind,
                ) && <p>No events in this filter.</p>}
            </>
          ) : !turn ? (
            <>
              <h1>What sounds good?</h1>
              <p>
                {profile.diet} · ₹{profile.budget} budget
              </p>
            </>
          ) : (
            <>
              <p className="bubble">{query}</p>
              {soy ? (
                <>
                  <h2>All the Chinese dishes here list soy.</h2>
                  <p>Would you like to try another cuisine?</p>
                  <div className="wrap">
                    <button
                      className="primary"
                      onClick={() => submit("Show me other cuisines, no soy")}
                    >
                      View other cuisines
                    </button>
                    <button
                      onClick={() => {
                        edit(query);
                        field.current?.focus();
                      }}
                    >
                      Edit request
                    </button>
                  </div>
                </>
              ) : restaurant ? (
                <>
                  <button onClick={reset}>← Restaurants</button>
                  <h1>{restaurant}</h1>
                  <p>
                    {displayed[0]?.cuisine} · Open in {profile.city}
                  </p>
                  <input
                    aria-label="Search menu"
                    placeholder="Search menu"
                    value={term}
                    onChange={(e) => find(e.target.value)}
                  />
                  {tabs(["All", "Vegetarian", "Spicy", "Under ₹300"])}
                </>
              ) : discover ? (
                tabs([
                  "All",
                  "Vegetarian",
                  "Prep <20 min",
                  "4.3+ ★",
                  "Under ₹300",
                ])
              ) : (
                <p>
                  {results.length
                    ? "Select a dish to see its details."
                    : "No matching dishes. Try another request."}
                </p>
              )}
              {!soy &&
                displayed.slice(0, limit).map((d) =>
                  restaurant ? (
                    <div key={d.id} className="row wrap">
                      <b>{d.name}</b>
                      {info(d)}
                    </div>
                  ) : discover ? (
                    <div key={d.id} className="row wrap">
                      <Store />
                      <div className="spacer">
                        <b>{d.place}</b>
                        <br />
                        <small>
                          {d.cuisine} · {d.stars} ★ · {d.prep_minutes} min prep
                          <br />₹{d.price} · {d.name}
                        </small>
                      </div>
                      <button
                        className="primary"
                        onClick={() => {
                          reset();
                          view(d.place);
                          record({
                            kind: "Tools",
                            title: "get_menu",
                            detail: d.place,
                          });
                        }}
                      >
                        View menu
                      </button>
                    </div>
                  ) : (
                    <details key={d.id} className="pick">
                      <summary>{d.name}</summary>
                      <div className="wrap">
                        <b>{d.place}</b>
                        {info(d)}
                      </div>
                    </details>
                  ),
                )}
              {!soy && !displayed.length && (restaurant || discover) && (
                <p>No matches for these filters.</p>
              )}
              {!soy && displayed.length > limit && (
                <button onClick={() => more(limit + 5)}>Show more</button>
              )}
            </>
          )}
        </section>
        {pending && (
          <div role="alert" className="notice">
            <b>Allow ₹{total(pending)} for this cart?</b>
            <p>
              That’s ₹{total(pending) - profile.budget} over your saved ₹
              {profile.budget} budget. Your cart hasn’t changed.
            </p>
            <div className="wrap">
              <button className="primary" onClick={() => apply(pending)}>
                Allow ₹{total(pending)}
              </button>
              <button onClick={() => propose(null)}>Keep current cart</button>
            </div>
          </div>
        )}
        {page !== "activity" && (
          <div className="composer">
            {notice && <small role="status">{notice}</small>}
            <form
              className="request"
              onSubmit={(e) => {
                e.preventDefault();
                submit(draft);
              }}
            >
              <input
                ref={field}
                value={draft}
                onChange={(e) => edit(e.target.value)}
                aria-label="Ask Genie"
                placeholder="Ask Genie about your next meal…"
              />
              <button aria-label="Send" className="primary">
                <ArrowUp />
              </button>
            </form>
            {!turn && (
              <div className="wrap filters">
                {[
                  "Crisp masala dosa",
                  "Nearby restaurants",
                  "Chinese food, allergic to soy",
                ].map((t) => (
                  <button key={t} onClick={() => submit(t)}>
                    {t}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        <button className="drawerButton primary" onClick={() => show(true)}>
          <ShoppingBag />
          View cart · {count} · ₹{sum}
        </button>
      </main>
      {drawer && (
        <button
          className="shade"
          aria-label="Dismiss"
          onClick={() => show(false)}
        />
      )}
      <aside className={drawer ? "cart shown" : "cart"}>
        <div className="wrap">
          <h2>Your order</h2>
          <span className="spacer" />
          <button
            className="mobile"
            aria-label="Close cart"
            onClick={() => show(false)}
          >
            <X />
          </button>
        </div>
        {!count ? (
          <div className="empty">
            <Soup />
            <h3>Your tiffin is empty</h3>
            <p>Tell Genie what you’re craving to start an order.</p>
          </div>
        ) : (
          <>
            <h3>{cart[0].dish.place}</h3>
            {cart.map(({ dish: d, qty }) => (
              <div className="row" key={d.id}>
                <b>{d.name}</b>
                <p>
                  <small>{tags(d)}</small>
                </p>
                <div className="wrap">
                  <button
                    aria-label="Decrease quantity"
                    onClick={() => change(d, qty - 1)}
                  >
                    −
                  </button>
                  {qty}
                  <button
                    aria-label="Increase quantity"
                    onClick={() => change(d, qty + 1)}
                  >
                    +
                  </button>
                  <span className="spacer" />₹{qty * d.price}
                </div>
              </div>
            ))}
            <button onClick={() => apply([])}>Clear cart</button>
            <div className="spacer" />
            <h2>Total · ₹{sum}</h2>
            <button
              className="primary"
              disabled={!!pending}
              onClick={() => {
                record({
                  kind: "Tools",
                  title: "preview_order",
                  detail: "Review · ₹" + sum,
                });
                go("review");
              }}
            >
              Review order
            </button>
          </>
        )}
        {notice && <small>{notice}</small>}
      </aside>
    </div>
  );
}
