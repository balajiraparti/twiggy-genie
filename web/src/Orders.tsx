import { useState, useEffect, useRef, type ReactNode } from "react";
import { Check, ReceiptText } from "lucide-react";
import {
  getOrderApi,
  listOrdersApi,
  type ApiSession,
  type OrderReceiptApi,
} from "./api";
import "./orders.css";

const steps = [
  "Placed",
  "Accepted",
  "Preparing",
  "Out for delivery",
  "Delivered",
];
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
export function Orders({
  page,
  session,
  onCancelLive,
}: {
  page: string;
  session: ApiSession;
  onCancelLive: (id: string) => Promise<void>;
}) {
  const [liveOrders, setLiveOrders] = useState<OrderReceiptApi[] | null>(null);
  const [liveDetail, setLiveDetail] = useState<OrderReceiptApi | null>(null);
  const [cancelling, setCancelling] = useState(false);

  useEffect(() => {
    let active = true;
    const load = () => {
      if (page === "orders") {
        listOrdersApi(session.token)
          .then((r) => active && setLiveOrders(r.items))
          .catch(() => active && setLiveOrders([]));
      } else if (page.startsWith("order-")) {
        const oid = page.slice(6);
        getOrderApi(session.token, oid)
          .then((r) => active && setLiveDetail(r))
          .catch(() => active && setLiveDetail(null));
      }
    };
    load();
    const timer = setInterval(load, 4000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [session.token, page]);
  const [asking, ask] = useState(false);
  if (page === "orders") {
    const items = liveOrders || [];
    return (
      <main className="page checkout">
        <h1>Your orders</h1>
        <small>Simulated orders. Nothing is charged or delivered.</small>
        {items.map((o) => (
          <div className="orderCard wrap" key={o.order_id}>
            <ReceiptText />
            <div className="spacer">
              <b>
                {o.restaurant_name} · {o.order_id.slice(0, 8)}
              </b>
              <br />
              {o.lines.map((l) => `${l.name} × ${l.quantity}`).join(", ")}
              <br />
              <small>
                {o.status.replace(/_/g, " ")} · ₹{o.total}
              </small>
            </div>
            <a className="button" href={`#order-${o.order_id}`}>
              Track / view
            </a>
          </div>
        ))}
        {!liveOrders && <p role="status">Loading your orders…</p>}
        {liveOrders && !items.length && (
          <p>No orders yet. Tell Genie what you would like to eat.</p>
        )}
        <p>
          <a href="#chat">Back to chat</a>
        </p>
      </main>
    );
  }
  if (!liveDetail) {
    return (
      <main className="page">
        <h1>Loading order…</h1>
        <a href="#orders">Your orders</a>
      </main>
    );
  }
  const statusMap: Record<string, number> = {
    PLACED: 0,
    ACCEPTED: 1,
    PREPARING: 2,
    OUT_FOR_DELIVERY: 3,
    DELIVERED: 4,
    CANCELLED: -1,
  };
  const st = statusMap[liveDetail.status] ?? 0;
  return (
    <main className="page checkout">
      <a href="#orders">← Your orders</a>
      <h1>Order {liveDetail.order_id.slice(0, 8)}</h1>
      <p>
        {liveDetail.restaurant_name} ·{" "}
        <b aria-live="polite">{liveDetail.status.replace(/_/g, " ")}</b>
      </p>
      {st >= 0 && (
        <ol className="progress">
          {steps.map((s, i) => (
            <li key={s} className={i <= st ? "reached" : ""}>
              <span>{i <= st && <Check />}</span>
              {s}
            </li>
          ))}
        </ol>
      )}
      <h2>Receipt</h2>
      {liveDetail.lines.map((l) => (
        <div key={l.dish_id} className="bill">
          <div>
            {l.name} × {l.quantity}
          </div>
          <strong>₹{l.line_total}</strong>
        </div>
      ))}
      <div className="bill">
        Fees<span>₹{liveDetail.fees ?? 0}</span>
      </div>
      <h2 className="bill">
        Total <span>₹{liveDetail.total}</span>
      </h2>
      <div className="wrap">
        {liveDetail.can_cancel && (
          <button type="button" onClick={() => ask(true)}>
            Cancel order
          </button>
        )}
        <a className="button primary" href="#new">
          New chat
        </a>
      </div>
      {asking && liveDetail.can_cancel && (
        <Modal close={() => ask(false)}>
          <h2 id="question">Cancel order {liveDetail.order_id.slice(0, 8)}?</h2>
          <p>{liveDetail.restaurant_name} · ₹{liveDetail.total}</p>
          <p>This cannot be undone.</p>
          <div className="wrap">
            <button type="button" onClick={() => ask(false)}>
              Keep order
            </button>
            <button
              type="button"
              className="danger"
              disabled={cancelling}
              onClick={async () => {
                setCancelling(true);
                try {
                  await onCancelLive(liveDetail.order_id);
                  setLiveDetail(
                    await getOrderApi(session.token, liveDetail.order_id),
                  );
                  ask(false);
                } catch {
                  // Preparation may have started while the dialog was open.
                  setLiveDetail(
                    await getOrderApi(session.token, liveDetail.order_id),
                  );
                  ask(false);
                } finally {
                  setCancelling(false);
                }
              }}
            >
              {cancelling ? "Cancelling…" : "Confirm cancellation"}
            </button>
          </div>
        </Modal>
      )}
    </main>
  );
}
