import { useState, useEffect, useRef, type ReactNode } from "react";
import { Check, Clock, MapPin, Store, ReceiptText } from "lucide-react";
import { tags, total, type Line } from "./catalog";
import { go } from "./main";
import "./orders.css";

export type Order = {
  id: string;
  lines: Line[];
  address: string;
  created: number;
  cancelled?: boolean;
};
const steps = [
  "Placed",
  "Accepted",
  "Preparing",
  "Out for delivery",
  "Delivered",
];
function phase(order: Order, now: number) {
  const age = (now - order.created) / 1000;
  return order.cancelled
    ? -1
    : age >= 120
      ? 4
      : age >= 90
        ? 3
        : age >= 45
          ? 2
          : age >= 10
            ? 1
            : 0;
}
function useClock() {
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    const t = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  return now;
}
function Modal({
  children,
  close,
}: {
  children: ReactNode;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog aria-labelledby="question" ref={ref} onCancel={close}>
      {children}
    </dialog>
  );
}
function Receipt({ lines }: { lines: Line[] }) {
  return (
    <>
      {lines.map(({ dish, qty }) => (
        <div key={dish.id} className="bill">
          <div>
            {dish.name} × {qty}
            <br />
            <small>{tags(dish)}</small>
          </div>
          <strong>₹{dish.price * qty}</strong>
        </div>
      ))}
      <div className="bill">
        Fees<span>₹0</span>
      </div>
      <h2 className="bill">
        Total <span>₹{total(lines)}</span>
      </h2>
    </>
  );
}
export function Review({
  lines,
  address,
  place,
}: {
  lines: Line[];
  address: string;
  place: () => void;
}) {
  const [again, confirm] = useState(false);
  const [until] = useState(() => Date.now() + 300000);
  const now = useClock();
  const placed = useRef(false);
  const sum = total(lines);
  function finish() {
    if (Date.now() >= until || placed.current || !lines.length) return;
    placed.current = true;
    place();
  }
  if (!lines.length || now >= until)
    return (
      <main className="page">
        <h1>{lines.length ? "Review expired" : "No items to review"}</h1>
        <a href="#chat">Return to cart</a>
      </main>
    );
  return (
    <main className="page checkout">
      <div className="wrap">
        <small>Simulated delivery · Demo only</small>
        <span className="spacer" />
        <small>Review expires in {Math.ceil((until - now) / 1000)}s</small>
      </div>
      <h1>Review your order</h1>
      <div className="bill">
        <span>
          <Store /> Restaurant
        </span>
        <b>{lines[0].dish.place}</b>
      </div>
      <div className="bill">
        <span>
          <MapPin /> Delivery address
        </span>
        <b>{address}</b>
      </div>
      <div className="bill">
        <span>
          <Clock /> Estimated delivery
        </span>
        <b>
          {Math.max(...lines.map((l) => l.dish.prep_minutes)) + 12} min · demo
          estimate
        </b>
      </div>
      <Receipt lines={lines} />
      <div className="wrap">
        <button
          className="primary"
          onClick={() => (sum > 2000 ? confirm(true) : finish())}
        >
          Confirm order
        </button>
        <button onClick={() => go("edit")}>Edit cart</button>
        <a href="#chat">Decline</a>
      </div>
      {again && (
        <Modal close={() => confirm(false)}>
          <h2 id="question">Confirm ₹{sum.toLocaleString("en-IN")}?</h2>
          <p>This order is over ₹2,000. Please confirm the total again.</p>
          <b>{lines[0].dish.place}</b>
          <p>{address}</p>
          <Receipt lines={lines} />
          <div className="wrap">
            <button onClick={() => confirm(false)}>Go back</button>
            <button className="primary" onClick={finish}>
              Place order · ₹{sum}
            </button>
          </div>
        </Modal>
      )}
    </main>
  );
}
export function Orders({
  page,
  orders,
  cancel,
}: {
  page: string;
  orders: Order[];
  cancel: (id: string) => void;
}) {
  const now = useClock();
  const [asking, ask] = useState(false);
  const order = orders.find((o) => o.id === page);
  const list = (active: boolean) => {
    const rows = orders.filter((o) => {
      const n = phase(o, now);
      return active === (n >= 0 && n < 4);
    });
    return rows.length ? (
      <section>
        <h2>{active ? "Active orders" : "Past orders"}</h2>
        {rows.map((o) => (
          <div className="row wrap" key={o.id}>
            <ReceiptText />
            <div className="spacer">
              <b>
                {o.lines[0].dish.place} · {o.id}
              </b>
              <br />
              {o.lines.map((l) => l.dish.name + " × " + l.qty).join(", ")}
              <br />
              <small>
                {steps[phase(o, now)] || "Cancelled"} · ₹{total(o.lines)}
              </small>
            </div>
            <a className="button" href={"#" + o.id}>
              {active ? "Track order" : "View receipt"}
            </a>
          </div>
        ))}
      </section>
    ) : null;
  };
  if (page === "orders")
    return (
      <main className="page checkout">
        <h1>Your orders</h1>
        <small>Demo orders in this session</small>
        {list(true)}
        {list(false)}
        {!orders.length && <p>No orders yet.</p>}
        <p>
          <a href="#chat">Back to chat</a>
        </p>
      </main>
    );
  if (!order)
    return (
      <main className="page">
        <h1>Order unavailable</h1>
        <a href="#orders">Your orders</a>
      </main>
    );
  const stage = phase(order, now);
  const canCancel = stage === 0 || stage === 1;
  return (
    <main className="page checkout">
      <a href="#orders">← Your orders</a>
      <h1>Order {order.id}</h1>
      <p>
        {order.lines[0].dish.place} ·{" "}
        <b aria-live="polite">{steps[stage] || "Cancelled"}</b>
      </p>
      {stage >= 0 && (
        <>
          <h2>Order progress</h2>
          <ol className="progress">
            {steps.map((s, i) => (
              <li key={s} className={i <= stage ? "reached" : ""}>
                <span>{i <= stage && <Check />}</span>
                {s}
              </li>
            ))}
          </ol>
        </>
      )}
      <h2>Receipt</h2>
      <Receipt lines={order.lines} />
      <h2>Delivery details</h2>
      <p>{order.address}</p>
      <p>
        <small>
          Simulated order · {new Date(order.created).toLocaleTimeString()} ·{" "}
          {canCancel
            ? "Cancellation available for " +
              Math.ceil((order.created + 45000 - now) / 1000) +
              "s"
            : stage === 4
              ? "Delivered"
              : stage === -1
                ? "Cancelled"
                : "Preparation has started"}
        </small>
      </p>
      <div className="wrap">
        {canCancel && <button onClick={() => ask(true)}>Cancel order</button>}
        <a className="button primary" href="#new">
          New chat
        </a>
      </div>
      {asking && canCancel && (
        <Modal close={() => ask(false)}>
          <h2 id="question">Cancel order {order.id}?</h2>
          <p>{order.lines[0].dish.place}</p>
          <Receipt lines={order.lines} />
          <p>This cannot be undone.</p>
          <div className="wrap">
            <button onClick={() => ask(false)}>Keep order</button>
            <button
              className="danger"
              onClick={() => {
                cancel(order.id);
                ask(false);
              }}
            >
              Confirm cancellation
            </button>
          </div>
        </Modal>
      )}
    </main>
  );
}
