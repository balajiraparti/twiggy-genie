"""State graph with a deterministic, separate authority for each commerce mutation."""

import asyncio
from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.runtime import Runtime
from starlette.concurrency import run_in_threadpool

from . import providers
from .discovery import constraints, discover, filters, reply
from .providers import CommandAction
from .tools import ToolFailure

YES = {"yes", "confirm", "yes please", "yes, confirm", "confirm order"}
NO = {"no", "decline", "no thanks", "no, thanks", "don't confirm"}


class Run:
    def __init__(self, turn, tools):
        self.turn = turn
        self.tools = tools
        self.work = turn.state
        raw = (turn.body.message or "").strip().lower()
        self.text = raw.rstrip(".! ")
        self.plan = None
        self.facts = []
        self.episodes = []
        self.pending = self.work.pop("pending", None)
        self.action = turn.body.action

    async def cart(self):
        cart = await self.tools.call("view_cart")
        return reply(
            "Your cart is empty."
            if not cart["lines"]
            else f"Your cart totals ₹{cart['total']}.",
            "cart",
            cart=cart,
        )

    async def history(self, track=False, cancel=False):
        rows = await run_in_threadpool(self.turn.orders, track or cancel)
        explicit = self.plan.order_id
        if explicit:
            if not self.action and explicit.lower() not in self.text:
                return reply("Which order ID should I use?")
            oid = explicit
        elif not rows:
            return reply(
                "I couldn't find an active order."
                if track or cancel
                else "There are no previous orders here.",
                "history",
            )
        elif (track or cancel) and len(rows) > 1:
            return reply("Which order do you mean?", orders=[x["id"] for x in rows])
        else:
            oid = rows[0]["id"]
        receipt = await self.tools.call("track_order", order_id=oid)
        if cancel and receipt["can_cancel"]:
            ref = self.turn.wait("cancel", order_id=oid)
            return reply(
                "Cancel this order? Please confirm or decline.",
                "confirm_cancel",
                review_ref=ref,
                receipt=receipt,
            )
        return reply(
            f"Your order from {receipt['restaurant_name']} is {receipt['status'].lower().replace('_', ' ')}.",
            "history",
            receipt=receipt,
        )

    async def memory(self):
        if self.plan.intent == "learn":
            if not self.turn.settings["enabled"]:
                return reply(
                    "Personalization is off. I can use this in this conversation.",
                    "memory",
                )
            return reply(
                "Thanks for sharing. I'll check your preferences in the background.",
                "memory",
            )
        if self.plan.intent == "preferences":
            rows, pending = await run_in_threadpool(self.turn.preferences)
            lead = (
                "A preference update is still in progress."
                if pending
                else "Here are your saved preferences."
                if rows
                else "No saved preferences are available."
            )
            return reply(
                lead, "memory", pending=pending, preferences=[r["value"] for r in rows]
            )
        return reply(
            "Here are your most recent meal decisions."
            if self.episodes
            else "No saved episodes are available.",
            "history",
            episodes=self.episodes,
        )

    async def past_carts(self):
        carts = await run_in_threadpool(self.turn.past_carts)
        return reply(
            "Here are your recent cart snapshots."
            if carts
            else "There are no previous carts here.",
            "history",
            carts=carts,
        )

    def resolve(self, items):
        p = self.plan
        if p.position:
            options = self.work.get("candidates", [])
            if p.position > len(options):
                return None
            return options[p.position - 1]["dish_id"]
        if p.dish_id:
            if (
                self.action
                or p.dish_id.lower() in self.text
                or (
                    p.operation in ("set", "remove")
                    and len(items) == 1
                    and items[0]["dish_id"] == p.dish_id.upper()
                )
            ):
                return p.dish_id.upper()
            return None
        if p.query:
            matches = [
                i["dish_id"]
                for i in items
                if p.query.casefold() == i["name"].casefold()
            ]
            if len(matches) == 1:
                return matches[0]
            return None
        if p.operation in ("set", "remove"):
            return items[0]["dish_id"] if len(items) == 1 else None
        return self.work.get("selected")

    async def edit(self):
        p = self.plan
        op = p.operation
        if not op or (op == "set" and p.quantity is None):
            return reply("What single change would you like to make?")
        cart = await self.tools.call("view_cart")
        args = {"expected_version": cart["version"], "operation": op}
        if op != "clear":
            items = cart["lines"] if op != "add" else self.work.get("candidates", [])
            dish = self.resolve(items)
            if not dish or (op != "add" and dish not in {i["dish_id"] for i in items}):
                return reply("Which single dish do you mean? Please give its dish ID.")
            args["dish_id"] = dish
            if op == "swap":
                if not p.replacement_dish_id or (
                    not self.action and p.replacement_dish_id.lower() not in self.text
                ):
                    return reply("Which dish ID should replace it?")
                args["replacement_dish_id"] = p.replacement_dish_id.upper()
            if op in ("add", "set"):
                args["quantity"] = p.quantity or 1
            if op != "remove":
                args["constraints"] = constraints(
                    filters(self.work.get("filters", {}), p)
                )
        return await self.change(args)

    async def clarify(self):
        return reply(self.plan.question or "Which dish or change did you have in mind?")

    async def unavailable(self):
        return reply(
            "I can't interpret messages right now. You can still use cart and order controls.",
            "unavailable",
        )

    async def change(self, args):
        try:
            cart = await self.tools.call("add_to_cart", **args)
        except ToolFailure as exc:
            reason = exc.data["code"]
            if (
                reason not in ("REPLACE_REQUIRED", "BUDGET_EXCEEDED")
                or "offer_id" not in exc.data
            ):
                raise
            next_args = dict(args, offer_id=exc.data["offer_id"])
            if reason == "REPLACE_REQUIRED":
                next_args["operation"] = "replace_restaurant"
            kind = "budget" if reason == "BUDGET_EXCEEDED" else "replacement"
            amount = exc.data["proposed_total"]
            ref = self.turn.wait(kind, args=next_args, amount=amount)
            question = (
                "Allow this amount above your saved budget"
                if kind == "budget"
                else "Replace your current restaurant and cart"
            )
            return reply(
                f"{question} for ₹{amount}? Your cart is unchanged.",
                kind,
                review_ref=ref,
                total=amount,
            )
        self.work["selected"] = args.get("replacement_dish_id") or args.get("dish_id")
        if not cart["lines"]:
            self.work.pop("selected", None)
        return reply(f"Your cart now totals ₹{cart['total']}.", "cart", cart=cart)

    def review(self, result):
        # The order service owns the private nonce. The chat stores only a reference.
        ref = self.turn.wait(
            "review",
            stage=result["stage"],
            request_id=result["request_id"],
            expires_at=result["expires_at"],
        )
        public = {
            k: result[k]
            for k in (
                "lines",
                "fees",
                "total",
                "eta_minutes",
                "destination_summary",
                "restaurant_name",
                "stage",
                "expires_at",
                "version",
            )
        }
        lead = (
            "This exceeds ₹2,000. Confirm again"
            if result["stage"] == "SECOND"
            else "Review these terms. Confirm"
        )
        return reply(
            f"{lead} ₹{result['total']}?", "preview", review_ref=ref, preview=public
        )

    async def preview(self):
        cart = await self.tools.call("view_cart")
        return self.review(
            await self.tools.call("preview_order", expected_version=cart["version"])
        )

    async def decide(self):
        p = self.pending
        a = self.action
        if not p:
            return reply("There is no current decision. Please request a new review.")
        kind = p["kind"]
        if not a and self.text == "confirm order" and kind != "review":
            return reply("Please review the order first.")
        if a:
            allowed = {
                "review": ("confirm", "decline"),
                "budget": ("accept_budget", "decline_offer"),
                "replacement": ("accept_replacement", "decline_offer"),
                "cancel": ("confirm_cancel", "decline_cancel"),
            }
            if (
                kind == "selection"
                or a.review_ref != p["ref"]
                or a.type not in allowed[kind]
                or (kind == "review" and a.stage != p["stage"])
                or (kind == "cancel" and a.order_id != p["order_id"])
                or (kind == "budget" and a.amount != p["amount"])
            ):
                return reply("That decision is no longer current. Please review again.")
            declined = a.type.startswith("decline")
        else:
            declined = self.text in NO
        if declined:
            self.turn.episode = ("Declined the " + kind + " request.", None)
            return reply("Declined. No action was taken.", "declined")
        if kind == "selection":
            self.plan = providers.Plan(
                intent="edit", operation="add", dish_id=p["dish_id"]
            )
            self.text = p["dish_id"].lower()
            return await self.edit()
        if kind in ("replacement", "budget"):
            return await self.change(p["args"])
        if kind == "cancel":
            outcome = await self.tools.call("cancel_order", order_id=p["order_id"])
            self.turn.episode = ("Cancelled the simulated order.", p["order_id"])
            return reply("Order cancelled.", "cancelled", receipt=outcome)
        if datetime.fromisoformat(p["expires_at"]) <= datetime.now(UTC):
            return reply("The review expired. Please request another preview.")
        secret = await run_in_threadpool(self.turn.confirmation, p["request_id"])
        if not secret:
            return reply("Please review the order again.")
        outcome = await self.tools.call("place_order", confirmation_id=secret)
        if outcome.get("code") == "SECOND_CONFIRMATION_REQUIRED":
            return self.review(outcome)
        items = ", ".join(
            f"{line['quantity']} × {line['name']}" for line in outcome["lines"]
        )
        self.turn.episode = (
            f"Ordered {items} from {outcome['restaurant_name']} for ₹{outcome['total']}.",
            outcome["order_id"],
        )
        start = self.work["episode_start"]
        self.turn.shared = self.work.get("shared", False)
        self.work.clear()
        self.work["episode_start"] = start
        return reply(
            f"Order placed for ₹{outcome['total']}.", "receipt", receipt=outcome
        )

    async def info(self):
        if self.plan.intent == "reset":
            self.work.clear()
            return reply("What would you like to eat?")
        items = self.work.get("candidates", [])
        key = self.resolve(items)
        hit = [d for d in items if d["dish_id"] == key]
        if not hit:
            return reply("Please select a dish ID from the current options.")
        self.work["selected"] = hit[0]["dish_id"]
        self.turn.wait("selection", dish_id=hit[0]["dish_id"])
        return reply("Would you like to add it?", "details", dish=hit[0])


class State(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    route: str
    answer: dict


async def hydrate(state: State, runtime: Runtime[Run]):
    r = runtime.context
    t = r.turn
    current = HumanMessage(
        content=providers.safe_message(t.body.message)
        if t.body.message
        else r.action.type,
        id=f"user-{t.seq}",
    )
    if r.action or r.text in YES | NO:
        return {"messages": [current]}
    start = perf_counter()
    timings = {}

    async def measure(fn, *args):
        before = perf_counter()
        result = await run_in_threadpool(fn, *args)
        timings[fn.__name__] = round(1000 * (perf_counter() - before))
        return result

    history, r.facts, r.episodes = await asyncio.gather(
        measure(t.history), measure(t.recall, r.text), measure(t.episodes)
    )
    if t.settings["enabled"] and not await run_in_threadpool(t.still_enabled):
        r.facts, r.episodes = [], []
    messages = []
    for row in reversed(history):
        messages.extend(
            [
                HumanMessage(
                    content=providers.safe_message(row["input"])[:400],
                    id=f"user-{row['seq']}",
                ),
                AIMessage(
                    content=providers.safe_message(row["answer"])[:300],
                    id=f"assistant-{row['seq']}",
                ),
            ]
        )
    t.event(
        "retrieval",
        stages_ms=timings,
        duration_ms=round(1000 * (perf_counter() - start)),
        turns=len(history),
        facts=len(r.facts),
        episodes=len(r.episodes),
    )
    return {"messages": [*messages, current]}


async def route(state: State, runtime: Runtime[Run]):
    r = runtime.context
    t = r.turn
    if isinstance(r.action, CommandAction):
        r.plan = providers.Plan(
            intent=r.action.type,
            **r.action.model_dump(exclude={"type"}, exclude_none=True),
        )
    elif r.action or r.text in YES | NO:
        t.event("decision", outcome="decide")
        return {"route": "decide"}
    else:
        prompt = state["messages"][-1].content
        if prompt == "[private details omitted]" or len(prompt) > 800:
            r.plan = providers.Plan(
                intent="clarify",
                question="Please send a short food request without private details.",
            )
        else:
            context = {
                "history": [[m.type, m.content] for m in state["messages"][:-1]],
                "filters": r.work.get("filters", {}),
                "options": [
                    (d["dish_id"], d["name"]) for d in r.work.get("candidates", [])
                ],
                "cart": r.work.get("cart", []),
                "selection": r.work.get("selected"),
                "preferences": [[f["scope"], f["value"]] for f in r.facts],
                "episodes": r.episodes,
            }
            events = []
            r.plan = await providers.interpret(prompt, context, events)
            for e in events:
                t.event(e.pop("type"), **e)
    node = r.plan.intent if r.plan else "unavailable"
    if r.plan:
        if not r.plan.personal:
            r.work["shared"] = True
        t.extract = (
            node not in ("preferences", "episodes", "history", "cart_history")
            and (node == "learn" or r.plan.preference_signal)
            and r.plan.personal
        )
    t.event("decision", outcome=node)
    return {"route": node}


def handler(fn):
    async def invoke(state: State, runtime: Runtime[Run]):
        try:
            r = runtime.context
            answer = await fn(r)
            if "cart" in answer:
                r.work["cart"] = [
                    (d["dish_id"], d["quantity"]) for d in answer["cart"]["lines"]
                ]
            return {
                "answer": answer,
                "messages": [
                    AIMessage(content=answer["text"], id=f"assistant-{r.turn.seq}")
                ],
            }
        finally:
            await runtime.context.tools.stack.aclose()

    return invoke


def build():
    builder = StateGraph(State, context_schema=Run)
    builder.add_node("classify", route)
    builder.add_node("hydrate", hydrate)
    builder.add_edge(START, "hydrate")
    builder.add_edge("hydrate", "classify")
    actions = {
        "search": discover,
        "menu": discover,
        "more": discover,
        "clarify": Run.clarify,
        "unavailable": Run.unavailable,
        "cart_history": Run.past_carts,
        "decide": Run.decide,
        "preview": Run.preview,
        "edit": Run.edit,
        "preferences": Run.memory,
        "learn": Run.memory,
        "episodes": Run.memory,
        "select": Run.info,
        "reset": Run.info,
        "cart": Run.cart,
        "history": Run.history,
        "track": lambda r: r.history(True),
        "cancel": lambda r: r.history(cancel=True),
    }
    for key, fn in actions.items():
        builder.add_node(key, handler(fn))
        builder.add_edge(key, END)
    builder.add_conditional_edges("classify", lambda s: s["route"], list(actions))
    return builder.compile()


GRAPH = build()
