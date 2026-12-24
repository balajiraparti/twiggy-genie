"""State graph with a deterministic, separate authority for each commerce mutation."""

import re
from datetime import UTC, datetime
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from starlette.concurrency import run_in_threadpool

from . import memory
from .discovery import constraints, discover, reply
from .tools import ToolFailure

YES = {"yes", "confirm", "yes please", "yes, confirm", "confirm order"}
NO = {"no", "decline", "no thanks", "no, thanks", "don't confirm"}
NUM = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}


class Run:
    def __init__(self, turn, tools):
        self.turn = turn
        self.tools = tools
        self.work = turn.state
        raw = (turn.body.message or "").strip().lower()
        self.text = raw.rstrip(".! ")
        if self.text not in YES | NO and not self.text.rstrip("? ") in YES | NO:
            self.text = re.sub(
                r"^(?:(?:can|could|would) you |i(?:'d like| want) to )?(?:please )?(?=add |remove |swap |make it |preview|review|check ?out|cancel|track|show |place )",
                "",
                self.text.rstrip("? "),
            )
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
        explicit = re.search(r"\b[0-9a-f]{8}-[0-9a-f-]{27}\b", self.text)
        if explicit:
            oid = explicit[0]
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
        text = self.text
        if re.match(r"^(please )?remember\b", text):
            if not self.turn.settings["enabled"]:
                return reply(
                    "Please turn on personalization in memory settings first.", "memory"
                )
            fact = memory.preference(text)
            if not fact:
                return reply(
                    "Which cuisine, spice level or favourite food should I save? Use your profile for allergies."
                )
            self.turn.fact = fact
            return reply(
                f"Saved your {fact[1]} preference for {fact[0]} meals: {fact[2]}.",
                "memory",
            )
        if "remember" in text:
            rows = await run_in_threadpool(self.turn.recall, "")
            return reply(
                "Your saved preferences are listed here."
                if rows
                else "No saved preferences are available.",
                "memory",
                preferences=[r["value"] for r in rows],
            )
        episodes = await run_in_threadpool(self.turn.episodes)
        return reply(
            "Here are your most recent meal decisions."
            if episodes
            else "No saved episodes are available.",
            "history",
            episodes=episodes,
        )

    async def edit(self):
        text = self.text
        if re.search(
            r"\b(no|not|don't|never|maybe|instead of|without|unless|if|except|or|and|under|below|within|avoid|allergic|but|ignore|then)\b|₹",
            text,
        ):
            return reply("Please specify one cart change. I haven't changed the cart.")
        cart = await self.tools.call("view_cart")
        lines = cart["lines"]
        ids = [s.upper() for s in re.findall(r"\bd\d{4}\b", text)]
        candidates = self.work.get("candidates", [])
        matches = [d["dish_id"] for d in candidates if d["name"].lower() in text]
        index = next(
            (
                i
                for i, s in enumerate(("first", "second", "third"))
                if re.search(r"\b" + s + r"\b", text)
            ),
            None,
        )
        if index is not None:
            if ids or index >= len(candidates):
                return reply("Which single dish ID did you mean?")
            ids = [candidates[index]["dish_id"]]
        qty = re.search(
            r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b", text
        )
        amount = (int(qty[0]) if qty[0].isdigit() else NUM[qty[0]]) if qty else 1
        if not 1 <= amount <= 99 or re.search(r"[-.]\d|\d+\.\d", text):
            return reply("How many whole portions, from 1 to 99?")
        args = {"expected_version": cart["version"]}
        if text in ("clear cart", "clear my cart", "empty my cart"):
            args["operation"] = "clear"
        elif text.startswith(("swap", "replace")):
            if len(ids) != 2:
                return reply("Which two dish IDs should I swap?")
            args.update(operation="swap", dish_id=ids[0], replacement_dish_id=ids[1])
        else:
            removing = text.startswith(("remove", "delete"))
            setting = text.startswith(("make it", "set ", "change quantity"))
            if setting and not qty:
                return reply("How many portions would you like?")
            if setting or removing:
                if not ids:
                    ids = [l["dish_id"] for l in lines if l["name"].lower() in text]
                if (
                    not ids
                    and len(lines) == 1
                    and (setting or text in ("remove", "remove it", "remove that"))
                ):
                    ids = [lines[0]["dish_id"]]
            elif not ids:
                ids = matches
                if (
                    not ids
                    and re.fullmatch(r"add (it|that|one|one portion|this)", text)
                    and self.work.get("selected")
                ):
                    ids = [self.work["selected"]]
            if len(ids) != 1:
                return reply(
                    "Which single dish do you mean? Choose a listing or give its dish ID."
                )
            args.update(
                operation="remove" if removing else "set" if setting else "add",
                dish_id=ids[0],
            )
            if not removing:
                args["quantity"] = amount
        if args["operation"] not in ("remove", "clear"):
            args["constraints"] = constraints(self.work.get("filters", {}))
        return await self.change(args)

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
            self.text = "add " + p["dish_id"].lower()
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
        self.work.clear()
        self.work["episode_start"] = start
        return reply(
            f"Order placed for ₹{outcome['total']}.", "receipt", receipt=outcome
        )

    async def info(self):
        if self.text == "new search":
            self.work.clear()
            return reply("What would you like to eat?")
        hit = [
            d
            for d in self.work.get("candidates", [])
            if d["dish_id"].lower() == self.text
        ]
        if not hit:
            return reply("Please select a dish ID from the current options.")
        self.work["selected"] = hit[0]["dish_id"]
        self.turn.wait("selection", dish_id=hit[0]["dish_id"])
        return reply("Would you like to add it?", "details", dish=hit[0])


class State(TypedDict, total=False):
    route: str
    answer: dict


def route(state: State, runtime: Runtime[Run]):
    r = runtime.context
    t = r.text
    if r.action or t in YES | NO:
        node = "decide"
    elif t == "new search" or re.fullmatch(r"d\d{4}", t):
        node = "info"
    elif t in (
        "first",
        "second",
        "third",
        "the first one",
        "the second one",
        "the third one",
    ):
        index = ["first", "second", "third"].index(
            t.replace("the ", "").replace(" one", "")
        )
        candidates = r.work.get("candidates", [])
        if index < len(candidates):
            r.text = candidates[index]["dish_id"].lower()
        node = "info"
    elif "remember" in t or "episodes" in t or "past decisions" in t:
        node = "memory"
    elif re.fullmatch(
        r"(review|preview|check out|checkout|place)( my| the)?( cart| order)?", t
    ):
        node = "preview"
    elif re.fullmatch(r"(cancel|cancel my|cancel the)( order)?( [0-9a-f-]{36})?", t):
        node = "cancel"
    elif t.startswith("track") or "order status" in t:
        node = "track"
    elif "last order" in t or "order history" in t or "order last time" in t:
        node = "history"
    elif re.match(
        r"^(add|remove|delete|clear|empty|swap|replace|set|make it|change quantity)\b",
        t,
    ):
        node = "edit"
    elif "cart" in t:
        node = "cart"
    else:
        node = "discover"
    r.turn.event("decision", outcome=node)
    return {"route": node}


def handler(fn):
    async def invoke(state: State, runtime: Runtime[Run]):
        try:
            return {"answer": await fn(runtime.context)}
        finally:
            await runtime.context.tools.stack.aclose()

    return invoke


def build():
    builder = StateGraph(State, context_schema=Run)
    builder.add_node("classify", route)
    builder.add_edge(START, "classify")
    actions = {
        "discover": discover,
        "decide": Run.decide,
        "preview": Run.preview,
        "edit": Run.edit,
        "memory": Run.memory,
        "info": Run.info,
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
