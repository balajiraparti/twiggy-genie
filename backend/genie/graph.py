"""State graph with LangGraph Checkpointer, BaseStore semantic/episodic recall, and commerce safety."""

import asyncio
import re
from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, RemoveMessage
from langchain_core.messages.utils import count_tokens_approximately, trim_messages
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import REMOVE_ALL_MESSAGES, add_messages
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from starlette.concurrency import run_in_threadpool

from .. import food
from . import episodic, mem0_memory, memory, memstore, providers, safety, threads, verification, voice
from .discovery import constraints, discover, filters, options, reply, suits
from .providers import CommandAction
from .tools import ToolFailure

YES = {"yes", "confirm", "yes please", "yes, confirm", "confirm order"}
NO = {"no", "decline", "no thanks", "no, thanks", "don't confirm"}
# Casual replies settle a small question, such as adding the dish just offered. They never
# approve a review, a budget, a replaced cart or a cancellation.
SOFT_YES = {
    "yeah", "yep", "yup", "ya", "haan", "ha", "ok", "okay", "sure", "go ahead", "do it",
    "add it", "yes add it", "yes, add it", "sounds good", "perfect", "great", "please do",
}
SOFT_NO = {"nope", "nah", "nahi", "not now", "no thank you", "not really"}
SMALL = ("selection", "checkout")
READ_ONLY_INTENTS = frozenset(
    {"cart", "preferences", "episodes", "history", "track", "cart_history", "guidance"}
)
_FORGET_PREFIX_RE = re.compile(
    r"^(?:please\s+)?(?:forget|remove|delete|drop|clear)\s+(?:that\s+i\s+(?:like|prefer|dislike)\s+|my\s+|the\s+)?",
    re.IGNORECASE,
)


class Run:
    def __init__(self, turn, tools):
        self.turn = turn
        self.tools = tools
        self.work = turn.state
        raw = (turn.body.message or "").strip().lower()
        self.text = raw.rstrip(".! ")
        self.draft = None
        self.prior_dishes = list(self.work.get('remaining', [])) + list(self.work.get('candidates', []))
        self.plan = None
        self.facts = []
        self.episodes = []
        self.chats = []
        self.about = []  # What Mem0 knows that bears on this message.
        self.cart_now = None
        self.pending = self.work.get("pending")
        self.action = turn.body.action
        self.store: BaseStore | None = None
        self.embeddings: memstore.FoodEmbeddings | None = None
        self.drop_turn_message = False
        # The search loop: what is being searched, which round this is, and what to try next.
        self.search: verification.Search | None = None
        self.round = 1
        self.offline = False  # No model could read this message, so none is asked to judge it.
        self.feedback: verification.Feedback | None = None
        self.unsure = False  # A taste was asked for and nothing confirms it.
        self.commit = None  # A dish to add once the verifier has accepted it.

    @property
    def verdict(self):
        """yes, no, unsure (a casual yes to a serious question) or None for ordinary text."""
        if self.text in YES:
            return "yes"
        if self.text in NO:
            return "no"
        if self.pending and self.text in SOFT_NO:
            return "no"
        if self.pending and self.text in SOFT_YES:
            return "yes" if self.pending["kind"] in SMALL else "unsure"
        return None

    def clear_pending_if_mutating(self, route_name: str):
        small = (self.work.get("pending") or {}).get("kind") in SMALL
        if small or route_name not in READ_ONLY_INTENTS and route_name != "decide":
            self.work.pop("pending", None)

    def cart_reply(self, lead, cart):
        """Describe the cart and offer the next step. "Yes" only opens the review."""
        if not cart["lines"]:
            return reply(lead + " What would you like to eat?", "cart", cart=cart)
        waiting = self.work.get("pending")
        if waiting and waiting["kind"] not in SMALL:
            # Looking at the cart leaves an open question open, so say what "yes" still means.
            ask = (
                f"Your order is still waiting for you. Shall I place it for ₹{cart['total']}? Say yes to confirm."
                if waiting["kind"] == "review"
                else "I still need a yes or no on my last question."
            )
        else:
            self.turn.wait("checkout")
            ask = "Would you like to review and order, or add something else?"
        when = f", arriving in about {cart['eta_minutes']} minutes" if cart["eta_minutes"] else ""
        cap = cart.get("effective_cap")
        left = f" That leaves ₹{max(cap - cart['total'], 0)} of your ₹{cap} limit." if cap else ""
        return reply(
            f"{lead} You have {voice.lines(cart['lines'])} from {cart['restaurant_name']}. "
            f"Your cart now totals ₹{cart['total']}{when}.{left}",
            "cart",
            cart=cart,
            ask=ask,
        )

    async def cart(self):
        cart = await self.tools.call("view_cart")
        return self.cart_reply(
            "Here is your cart." if cart["lines"] else "Your cart is empty.", cart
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
                "You don't have an active order right now. You can ask about your last order or tell me what you'd like to eat."
                if track or cancel
                else "You haven’t placed an order yet. What would you like to eat?",
                "history",
            )
        elif (track or cancel) and len(rows) > 1:
            names = [
                f"{voice.lines(x['receipt']['lines'])} from {x['receipt']['restaurant_name']}"
                for x in rows
            ]
            return reply(
                f"You have {len(rows)} active orders: {'; '.join(names)}. Which one do you mean?",
                orders=[x["id"] for x in rows],
            )
        else:
            oid = rows[0]["id"]
        receipt = await self.tools.call("track_order", order_id=oid)
        if cancel and receipt["can_cancel"]:
            ref = self.turn.wait("cancel", order_id=oid)
            return reply(
                f"That is {voice.lines(receipt['lines'])} from {receipt['restaurant_name']}, ₹{receipt['total']}. "
                "Shall I cancel it? Say yes to cancel or no to keep it.",
                "confirm_cancel",
                review_ref=ref,
                receipt=receipt,
            )
        status = receipt["status"].lower().replace("_", " ")
        late = "It can no longer be cancelled. " if cancel else ""
        return reply(
            f"{late}Your order of {voice.lines(receipt['lines'])} from {receipt['restaurant_name']} is {status}.",
            "history",
            receipt=receipt,
        )

    async def memory(self):
        if self.plan.intent == "learn":
            if not self.turn.settings["enabled"]:
                return reply(
                    "Your saved memory is switched off, so I'll use that in this conversation only.",
                    "memory",
                )
            return reply(
                "Thanks for telling me. I'll take that into account when I suggest dishes.",
                "memory",
            )
        if self.plan.intent == "forget":
            scope = None
            for slot in memory.SLOTS:
                if slot in self.text:
                    scope = slot
                    break
            target = (self.plan.query or self.plan.cuisine or "").strip()
            if not target:
                cleaned = _FORGET_PREFIX_RE.sub("", self.text)
                for slot in memory.SLOTS:
                    cleaned = re.sub(rf"\bfor\s+{slot}\b", "", cleaned).strip()
                cleaned = re.sub(r"\bpreferences?\b", "", cleaned).strip()
                target = cleaned
            removed = await run_in_threadpool(self.turn.forget_facts, target, scope)
            extra, stuck = [], False
            if semantic := mem0_memory.get():
                # A taste forgotten here must not live on in Mem0, under either wording.
                words = [w for r in removed for w in mem0_memory.terms_for(r["attribute"])]
                words += [target] if target else []
                extra = await run_in_threadpool(semantic.forget, self.turn.owner, words)
                stuck, extra = extra is None, extra or []
            if removed:
                # Summaries of earlier chats could still mention the forgotten taste.
                await run_in_threadpool(self.turn.forget_history)
                if self.store is not None:
                    await threads.erase(self.store, self.turn.owner)
            if removed and self.store is not None:
                for item in removed:
                    await self.store.adelete(
                        memstore.pref_namespace(self.turn.owner, item["scope"]),
                        f"{item['scope']}:{item['attribute']}",
                    )
            rows, pending = await run_in_threadpool(self.turn.preferences)
            msg = (
                f"Done, I've forgotten that you mentioned {voice.join(r['value'] for r in removed)}."
                if removed
                else "Done, I've forgotten that."
                if extra
                else "I don't have a saved taste like that, so there was nothing to forget."
            )
            if stuck:
                msg += " I couldn't reach my extended memory just now, so please ask me again later."
            return reply(
                msg,
                "memory",
                pending=pending,
                preferences=saved_tastes(rows),
            )
        if self.plan.intent == "preferences":
            rows, pending = await run_in_threadpool(self.turn.preferences)
            noted = []
            if (semantic := mem0_memory.get()) and self.turn.settings["enabled"]:
                noted = await semantic.read(semantic.profile, self.turn.owner)
            # With Mem0 on, it is the main account of the diner. Older saved tastes
            # it does not mention still follow, and are all there is when it is down.
            said = " ".join(noted).casefold()
            tastes = voice.join(
                ("you're not keen on " if r["polarity"] == "dislike" else "you like ")
                + r["value"]
                + (f" for {r['scope']}" if r["scope"] != "any" else "")
                for r in rows
                if r["value"].casefold() not in said
            )
            if noted:
                lead = "Here's what I remember: " + "; ".join(noted[:8]) + "."
                if tastes:
                    lead += f" Saved earlier: {tastes}."
            elif rows:
                lead = f"Here's what I remember: {tastes}."
            else:
                lead = "I haven't saved any of your tastes yet."
            if pending:
                lead += " I'm still working through something you told me recently."
            return reply(
                lead, "memory", pending=pending, preferences=saved_tastes(rows)
            )
        told = [
            *(["Here are your most recent meal decisions: " + " ".join(e["summary"] for e in self.episodes)] if self.episodes else []),
            *(["From earlier chats: " + " ".join(self.chats)] if self.chats else []),
        ]
        return reply(
            " ".join(told) or "I don't have any earlier meal decisions saved.",
            "history",
            episodes=self.episodes,
        )

    async def reorder(self):
        ep = None
        if self.turn.settings["enabled"] and self.store is not None and self.embeddings is not None:
            matches = await episodic.recall_episodes(
                self.store,
                self.embeddings,
                self.turn.owner,
                self.plan.query or self.text,
                limit=3,
                reorder_only=True,
            )
            for m in matches:
                if m.get("restaurant_id") and m.get("dishes"):
                    ep = m
                    break
        if ep is None and self.turn.settings["enabled"]:
            orders = await run_in_threadpool(self.turn.orders, False)
            for ord_row in orders:
                rec = ord_row.get("receipt") or {}
                if rec.get("status") != "CANCELLED" and rec.get("lines") and rec.get("restaurant_id"):
                    ep = {
                        "restaurant_id": rec["restaurant_id"],
                        "restaurant_name": rec.get("restaurant_name"),
                        "dishes": rec["lines"],
                    }
                    break
        if ep is None:
            msg = (
                "Personalization is off, so saved meal episodes aren't available. Try 'last order' or share a dish ID."
                if not self.turn.settings["enabled"]
                else "I couldn’t find a previous completed order to repeat. What would you like to eat?"
            )
            return reply(msg, "history")

        rid = str(ep["restaurant_id"])
        wanted = ep["dishes"]
        f = filters(self.work.get("filters", {}), self.plan)
        c = constraints(f)
        menu_args = {
            k: v
            for k, v in f.items()
            if k in ("max_price", "max_eta_minutes", "min_spice", "max_spice", "exclude_allergens")
        }
        if f.get("diet") in ("veg", "jain"):
            menu_args["veg_only"] = True
        menu = await self.tools.call("get_menu", restaurant_id=rid, **menu_args)
        rest = menu["restaurant"]
        if not rest.get("is_open"):
            self.turn.mismatch = {
                "actions_taken": ["RESTAURANT_CLOSED"],
                "restaurant_id": rid,
                "restaurant_name": rest.get("name"),
                "situation": f"Reorder from {rest.get('name', rid)}",
                "lesson": f"{rest.get('name', rid)} was closed during reorder check",
                "summary": f"{rest.get('name', rid)} is closed right now.",
            }
            return reply(
                f"{rest.get('name', 'That restaurant')} is currently closed. Would you like to search similar dishes elsewhere?",
                "no_matches",
            )
        live = {d["dish_id"]: d for d in menu["dishes"]["items"]}
        diet = f.get("diet")
        for w in wanted:
            d = live.get(w["dish_id"])
            ok = (
                d is not None
                and d.get("eligible")
                and (diet != "jain" or d.get("jain_friendly"))
                and (diet != "eggetarian" or d.get("veg_type") != "nonveg")
            )
            if not ok:
                self.turn.mismatch = {
                    "actions_taken": ["ALLERGEN_CONFLICT"],
                    "restaurant_id": rid,
                    "restaurant_name": rest.get("name"),
                    "cuisine": rest.get("cuisine"),
                    "situation": f"Reorder {w.get('name', w['dish_id'])} from {rest.get('name', rid)}",
                    "lesson": f"Previous dish {w.get('name', w['dish_id'])} ({w['dish_id']}) conflicted with current diet or allergen rules",
                    "summary": f"Blocked reorder of {w.get('name', w['dish_id'])} under current safety constraints.",
                }
                return reply(
                    f"{w.get('name', w['dish_id'])} from your previous order is not eligible under your current preferences or allergen rules.",
                    "error",
                    code="ALLERGEN_CONFLICT",
                )

        cart = await self.tools.call("view_cart")
        # One call keeps the repeat atomic: a budget or replacement approval covers every
        # dish, and a blocked dish leaves the cart unchanged.
        first, *rest_of_meal = (
            {"dish_id": w["dish_id"], "quantity": int(w.get("quantity") or 1)}
            for w in wanted
        )
        args = {
            "expected_version": cart["version"],
            "operation": "add",
            **first,
            "constraints": c,
        }
        if rest_of_meal:
            args["additional_items"] = rest_of_meal
        res = await self.change(args)
        if res["kind"] != "cart":
            return res
        cart = res["cart"]
        self.work["restaurant"] = rid
        self.work["selected"] = wanted[-1]["dish_id"]
        return self.cart_reply("I added your previous order again.", cart)

    async def add_choice(self):
        """Add the dish Genie chose, now that the verifier has accepted it."""
        choice, self.commit = self.commit, None
        for key in ("pending", "remaining"):
            self.work.pop(key, None)
        self.work["candidates"] = []
        cart = await self.tools.call("view_cart")
        return await self.change({"expected_version": cart["version"], **choice})

    async def past_carts(self):
        carts = await run_in_threadpool(self.turn.past_carts)
        return reply(
            "Here are your recent carts." if carts else "You don't have any earlier carts.",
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
            q_cf = p.query.casefold()
            exact = [i["dish_id"] for i in items if q_cf == i["name"].casefold()]
            if len(exact) == 1:
                return exact[0]
            words = q_cf.split()
            partial = [
                i["dish_id"] for i in items if all(w in i["name"].casefold() for w in words)
            ]
            if len(partial) == 1:
                return partial[0]
            if p.operation == "swap" and len(items) == 1:
                return items[0]["dish_id"]
            return None
        if p.operation in ("set", "remove", "swap"):
            return items[0]["dish_id"] if len(items) == 1 else None
        return self.work.get("selected")

    async def find(self, query, plan):
        """Eligible listings of a named dish. Only safety limits carry over from the last search."""
        f = {
            k: v
            for k, v in self.work.get("filters", {}).items()
            if k in ("diet", "exclude_allergens")
        }
        f = filters(f, plan) | {"query": query}
        diet = f.pop("diet", None)
        if diet in ("veg", "jain"):
            f["veg_only"] = True
        page = await self.tools.call("search_restaurants", **f)
        return [
            dict(d, restaurant_name=place["name"], cuisine=place["cuisine"])
            for place in page["items"]
            for d in place["matching_dishes"]
            if d["eligible"]
            and query.casefold() in d["name"].casefold()
            and (diet != "jain" or d["jain_friendly"])
            and (diet != "eggetarian" or d["veg_type"] != "nonveg")
        ]

    async def meal(self, cart):
        """Add several named dishes as one change. They must share a restaurant."""
        p = self.plan
        items = [(p.query, p.quantity or 1), *((x.query, x.quantity) for x in p.also)]
        found = [await self.find(q, p) for q, _ in items]
        missing = [q for (q, _), ds in zip(items, found) if not ds]
        if missing:
            return reply(
                f"I couldn't find {voice.join(missing, 'or')}{suits(self, filters({}, p))} at an open restaurant in {self.turn.profile['city']} right now. "
                "Would you like the rest without it, or something else instead?",
                "no_matches",
            )
        shared = set.intersection(*({d["restaurant_id"] for d in ds} for ds in found))
        if not shared:
            return reply(
                f"No single restaurant nearby has {voice.join(q for q, _ in items)}, and an order can only come from one. "
                "Which of them matters most to you?"
            )
        home = cart.get("restaurant_id")
        rid = (
            home
            if home in shared
            else next(d["restaurant_id"] for d in found[0] if d["restaurant_id"] in shared)
        )
        picks = [next(d for d in ds if d["restaurant_id"] == rid) for ds in found]
        first, *rest = (
            {"dish_id": d["dish_id"], "quantity": n} for d, (_, n) in zip(picks, items)
        )
        return await self.change(
            {
                "expected_version": cart["version"],
                "operation": "add",
                **first,
                "additional_items": rest,
                "constraints": constraints(filters({}, p)),
            }
        )

    def which_line(self, items, op):
        verb = {"set": "change", "remove": "remove", "swap": "swap"}[op]
        return reply(
            f"Which one should I {verb}: {voice.join((i['name'] for i in items), 'or')}?"
        )

    async def edit(self):
        p = self.plan
        op = p.operation
        if not op:
            return reply("What would you like me to change in your cart?")
        if op == "set" and p.quantity is None:
            return reply("How many would you like?")
        cart = await self.tools.call("view_cart")
        args = {"expected_version": cart["version"], "operation": op}
        if p.order_now:
            self.work["checkout"] = True
        if op == "clear":
            if not cart["lines"]:
                return self.cart_reply("Your cart is already empty.", cart)
            return await self.change(args)
        shown = self.work.get("candidates", [])
        items = cart["lines"] if op != "add" else shown
        if op != "add" and not items:
            if op == "set" and self.pending and self.pending["kind"] == "selection":
                # "Make it two" about the dish just offered, before it is in the cart.
                offered = [d for d in shown if d["dish_id"] == self.pending["dish_id"]]
                if offered:
                    self.work["quantity"] = p.quantity
                    return self.details(offered[0])
            return reply(
                "Your cart is empty, so I'm not sure which dish you mean. What would you like to order?"
            )
        dish = self.resolve(items)
        if op == "add" and p.also and p.query and not self.action:
            return await self.meal(cart)
        if op == "add" and not dish and p.query and not self.action:
            found = await self.find(p.query, p)
            home = [d for d in found if d["restaurant_id"] == cart.get("restaurant_id")]
            found = home or found
            if not found:
                # The search gives the real reason: not sold here, an allergy, or a limit.
                return await discover(self)
            if len(found) > 1 and not p.choose_for_me:
                if p.quantity:
                    self.work["quantity"] = p.quantity
                place = f" at {home[0]['restaurant_name']}" if home else ""
                return options(
                    self, found, f"I found {len(found)} listings for {p.query}{place}."
                )
            dish = found[0]["dish_id"]
        swap_from = self.work.pop("swap_from", None) if op == "add" else None
        if (
            swap_from
            and dish in {d["dish_id"] for d in shown}
            and any(line["dish_id"] == swap_from for line in cart["lines"])
        ):
            return await self.change(
                {
                    "expected_version": cart["version"],
                    "operation": "swap",
                    "dish_id": swap_from,
                    "replacement_dish_id": dish,
                    "constraints": constraints(filters(self.work.get("filters", {}), p)),
                }
            )
        if not dish and op == "add":
            return reply("Which dish would you like me to add?")
        if op != "add" and dish not in {i["dish_id"] for i in items}:
            return self.which_line(items, op)
        args["dish_id"] = dish
        if op == "swap":
            rep = p.replacement_dish_id
            if rep and (self.action or rep.lower() in self.text):
                args["replacement_dish_id"] = rep.upper()
            elif self.action:
                return reply("Which dish should replace it?")
            else:
                return await self.offer_swap(
                    next(i for i in items if i["dish_id"] == dish), cart
                )
        if op in ("add", "set"):
            wanted = self.work.get("quantity") if op == "add" else None
            args["quantity"] = p.quantity or wanted or 1
        if op != "remove":
            args["constraints"] = constraints(filters(self.work.get("filters", {}), p))
        return await self.change(args)

    async def too_dear(self, args, cart_is_new=False):
        """Show the sum behind a refused change: what it would cost, the limit and what is left."""
        now = await run_in_threadpool(self.turn.cart_now)
        op = args["operation"]
        items = [(args["dish_id"], args.get("quantity") or 1)]
        items += [(x["dish_id"], x["quantity"]) for x in args.get("additional_items", [])]
        held = {x["dish_id"]: x["quantity"] for x in now["lines"]}
        swapped = [args["replacement_dish_id"]] if op == "swap" else []
        known = await run_in_threadpool(
            self.turn.prices, [*held, *swapped, *(key for key, _ in items)]
        )
        new_cart = cart_is_new or (
            op in ("add", "replace_restaurant")
            and known[items[0][0]]["restaurant_id"] != now["restaurant_id"]
        )
        after = {} if new_cart else dict(held)
        if op == "set":
            after[args["dish_id"]] = args["quantity"]
        elif op == "swap":
            moved = after.pop(args["dish_id"])
            after[swapped[0]] = after.get(swapped[0], 0) + moved
        else:
            for key, n in items:
                after[key] = after.get(key, 0) + n
        total = sum(known[key]["price"] * n for key, n in after.items())
        asked = (args.get("constraints") or {}).get("max_total")
        chat_limits = [x for x in (asked, None if new_cart else now["limit"]) if x is not None]
        cap = min(x for x in (now["budget"], *chat_limits) if x is not None)
        limit = f"the ₹{cap} limit you gave me" if cap in chat_limits else f"your ₹{cap} budget"
        if op == "set":
            what = f"{args['quantity']} × {known[args['dish_id']]['name']}"
            kept = f"so I kept it at {held[args['dish_id']]}"
        else:
            wanted = [(swapped[0], 1)] if op == "swap" else items
            what = "Adding " + voice.join(
                f"{n} × {known[key]['name']} (₹{known[key]['price']})" for key, n in wanted
            )
            kept = f"so I left your cart at ₹{now['total']}"
        left = "" if new_cart or not now["total"] else f" You have ₹{max(cap - now['total'], 0)} left."
        more = (
            "clear the cart and tell me a higher limit"
            if cap in chat_limits
            else "raise your budget in Preferences"
        )
        return reply(
            f"{what} would bring your cart to ₹{total}, above {limit}, {kept}.{left} "
            f"Shall I find something that fits, or would you rather {more}?"
        )

    async def offer_swap(self, line, cart):
        """Find replacements at the same restaurant. A single match is swapped at once."""
        p = self.plan
        f = filters(self.work.get("filters", {}), p)
        args = {k: v for k, v in f.items() if k in ("max_price", "max_eta_minutes", "exclude_allergens")}
        diet = f.get("diet")
        if diet in ("veg", "jain"):
            args["veg_only"] = True
        menu = await self.tools.call(
            "get_menu", restaurant_id=cart["restaurant_id"], limit=100, **args
        )
        milder = p.max_spice is not None or any(
            w in self.text for w in ("less spicy", "milder", "mild", "not spicy", "gentler")
        )
        cap = 5 if p.max_spice is None else p.max_spice
        if milder:
            cap = min(cap, max(0, line["spice_level"] - 1))
        want = p.replacement.casefold()
        if not want and p.query and p.query.casefold() not in line["name"].casefold():
            want = p.query.casefold()
        in_cart = {x["dish_id"] for x in cart["lines"]}
        place = menu["restaurant"]
        now = self.cart_now
        room = None if now["cap"] is None else now["cap"] - now["total"] + line["quantity"] * line["unit_price"]
        found = [
            dict(d, restaurant_name=place["name"], cuisine=place["cuisine"])
            for d in menu["dishes"]["items"]
            if d["eligible"]
            and d["dish_id"] not in in_cart
            and (room is None or d["price"] * line["quantity"] <= room)
            and d["spice_level"] <= cap
            and d["spice_level"] >= (p.min_spice or 0)
            and want in d["name"].casefold()
            and (diet != "jain" or d["jain_friendly"])
            and (diet != "eggetarian" or d["veg_type"] != "nonveg")
        ]
        kind = ("a milder " if milder else "a suitable ") + (p.replacement or "dish")
        if not found:
            return reply(
                f"I couldn't find {kind} at {place['name']} to replace the {line['name']}, so I kept it in your cart. "
                "Would you like to look at another restaurant?",
                "no_matches",
            )
        if self.facts:
            found.sort(key=lambda d: -memory.score(d, self.facts))
        if len(found) == 1:
            return await self.change(
                {
                    "expected_version": cart["version"],
                    "operation": "swap",
                    "dish_id": line["dish_id"],
                    "replacement_dish_id": found[0]["dish_id"],
                    "constraints": constraints(f),
                }
            )
        self.work["swap_from"] = line["dish_id"]
        was = f" (it is {voice.SPICE[line['spice_level']]})" if milder else ""
        return options(
            self,
            found,
            f"To replace the {line['name']}{was}, I found {kind} at {place['name']}.",
            swapping=True,
        )

    async def clarify(self):
        return reply(safety.QUESTIONS[self.plan.clarification])

    async def guidance(self):
        if self.notice.kind == "refused":
            self.drop_turn_message = True
        return reply(self.notice.text, self.notice.kind)

    async def unavailable(self):
        return reply(
            "I'm having trouble reading messages at the moment. Please try again in a minute. Your cart and order buttons still work.",
            "unavailable",
        )

    async def change(self, args):
        try:
            cart = await self.tools.call("add_to_cart", **args)
        except ToolFailure as exc:
            reason = exc.data["code"]
            # The budget is firm: Genie never offers to go past it.
            if reason in ("TOTAL_EXCEEDED", "BUDGET_EXCEEDED"):
                return await self.too_dear(args)
            if reason != "REPLACE_REQUIRED" or "offer_id" not in exc.data:
                raise
            amount = exc.data["proposed_total"]
            budget = self.turn.profile["budget"]
            if budget and amount > budget:
                return await self.too_dear(args, cart_is_new=True)
            next_args = dict(args, offer_id=exc.data["offer_id"], operation="replace_restaurant")
            ref = self.turn.wait("replacement", args=next_args, amount=amount)
            return reply(
                f"Your cart already has dishes from another restaurant, and an order can only come from one. "
                f"Shall I replace it with this, for ₹{amount}? Your cart is unchanged until you say yes.",
                "replacement",
                review_ref=ref,
                total=amount,
            )
        remember_chosen(self.work, cart["lines"])
        self.work.pop("quantity", None)
        self.work["selected"] = args.get("replacement_dish_id") or args.get("dish_id")
        if not cart["lines"]:
            self.work.pop("selected", None)
        if self.work.pop("checkout", None) and cart["lines"]:
            # They asked to order, so go straight to the review. Placing still needs a yes.
            return self.review(
                await self.tools.call("preview_order", expected_version=cart["version"])
            )
        lead = {
            "add": "Done, I added that.",
            "replace_restaurant": "Done, I replaced your cart.",
            "set": "Done, I changed the quantity.",
            "remove": "Done, I removed that.",
            "swap": "Done, I swapped that.",
            "clear": "Done, I cleared your cart.",
        }[args["operation"]]
        return self.cart_reply(lead, cart)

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
        text = (
            f"This exceeds ₹2,000, so I need one more check. Shall I place this simulated order for ₹{result['total']}? Say yes to confirm."
            if result["stage"] == "SECOND"
            else f"Here's your order: {voice.lines(result['lines'])} from {result['restaurant_name']}. "
            f"The total is ₹{result['total']}, arriving in about {result['eta_minutes']} minutes at {result['destination_summary']}. "
            "Shall I place it? Say yes to confirm, or tell me what to change."
        )
        return reply(text, "preview", review_ref=ref, preview=public)

    async def preview(self):
        cart = await self.tools.call("view_cart")
        return self.review(
            await self.tools.call("preview_order", expected_version=cart["version"])
        )

    async def decide(self):
        p = self.pending
        a = self.action
        if self.verdict == "unsure" and not a:
            what = {
                "review": "place this order",
                "budget": "go above your budget",
                "replacement": "replace your cart",
                "cancel": "cancel this order",
            }[p["kind"]]
            return reply(f"Just to be sure, please reply “yes” to {what}, or “no” to leave it.")
        self.work.pop("pending", None)
        if not p:
            return reply(
                "I don't have anything waiting for a yes or no. Tell me what you'd like to eat, or say “preview” to review your cart."
            )
        kind = p["kind"]
        if not a and self.text == "confirm order" and kind not in ("review", "checkout"):
            return reply("Let's review the order first. Say “preview” when you're ready.")
        if a:
            allowed = {
                "review": ("confirm", "decline"),
                "budget": ("accept_budget", "decline_offer"),
                "replacement": ("accept_replacement", "decline_offer"),
                "cancel": ("confirm_cancel", "decline_cancel"),
            }
            if (
                kind in SMALL
                or a.review_ref != p["ref"]
                or a.type not in allowed[kind]
                or (kind == "review" and a.stage != p["stage"])
                or (kind == "cancel" and a.order_id != p["order_id"])
                or (kind == "budget" and a.amount != p["amount"])
            ):
                return reply("That question is out of date. Say “preview” to see the latest order.")
            declined = a.type.startswith("decline")
        else:
            declined = self.verdict == "no"
        if declined and kind in SMALL:
            self.work.pop("checkout", None)
            return reply(
                "No problem, I haven't added it. What would you like instead?"
                if kind == "selection"
                else "No problem, your cart stays as it is. What else would you like?",
                "declined",
            )
        if declined:
            self.turn.episode = ("Declined the " + kind + " request.", None)
            self.turn.episode_meta = {
                "situation": f"Declined {kind} proposal",
                "actions_taken": [kind, "decline"],
                "lesson": f"User declined {kind} request",
            }
            what = {
                "review": "I haven't placed the order, and your cart is still here",
                "budget": "your cart is unchanged",
                "replacement": "I kept your current cart",
                "cancel": "I kept your order",
            }[kind]
            return reply(f"No problem, {what}.", "declined")
        if kind == "checkout":
            return await self.preview()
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
            self.turn.episode_meta = {
                "restaurant_id": outcome.get("restaurant_id"),
                "restaurant_name": outcome.get("restaurant_name"),
                "total": outcome.get("total"),
                "dishes": outcome.get("lines") or [],
                "actions_taken": ["cancel_order"],
                "lesson": f"Cancelled order from {outcome.get('restaurant_name', 'restaurant')}",
            }
            return reply("Your order is cancelled.", "cancelled", receipt=outcome)
        if datetime.fromisoformat(p["expires_at"]) <= datetime.now(UTC):
            return reply("That review has expired. Say “preview” and I'll show you the latest one.")
        secret = await run_in_threadpool(self.turn.confirmation, p["request_id"])
        if not secret:
            return reply("Let's review the order again. Say “preview” when you're ready.")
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
        self.turn.episode_meta = {
            "restaurant_id": outcome.get("restaurant_id"),
            "restaurant_name": outcome.get("restaurant_name"),
            "total": outcome.get("total"),
            "dishes": outcome.get("lines") or [],
            "situation": f"Order at {outcome.get('restaurant_name')}",
            "actions_taken": ["preview_order", "place_order"],
            "lesson": f"Ordered {items} from {outcome['restaurant_name']}",
        }
        start = self.work.get("episode_start", self.turn.started)
        since = self.work.get("since")
        rev = self.work.get("revision")
        self.turn.shared = self.work.get("shared", False)
        chosen = self.work.get("chosen", [])
        self.work.clear()
        self.work["chosen"] = chosen
        self.work["episode_start"] = start
        if since is not None:
            self.work["since"] = since
        if rev is not None:
            self.work["revision"] = rev
        return reply(
            f"Order placed for ₹{outcome['total']}: {items} from {outcome['restaurant_name']}. "
            f"It should arrive in about {outcome['eta_minutes']} minutes. This is a simulated order, so nothing is charged.",
            "receipt",
            receipt=outcome,
        )

    async def info(self):
        if self.plan.intent == "reset":
            for key in ("filters", "candidates", "remaining", "cursor", "selected", "restaurant", "swap_from", "quantity", "checkout"):
                self.work.pop(key, None)
            if (self.work.get("pending") or {}).get("kind") == "selection":
                self.work.pop("pending", None)
            return reply("Fresh start. What would you like to eat?")
        items = self.work.get("candidates", [])
        key = self.resolve(items)
        hit = [d for d in items if d["dish_id"] == key]
        if not hit:
            return reply(
                "I'm not sure which dish you mean. Which one is it: "
                + voice.join((d["name"] for d in items[:3]), "or")
                + "?"
                if items
                else "I haven't shown you any dishes yet. What would you like to eat?"
            )
        swap_from = self.work.pop("swap_from", None)
        if swap_from:
            cart = await self.tools.call("view_cart")
            if any(line["dish_id"] == swap_from for line in cart["lines"]):
                return await self.change({
                    "expected_version": cart["version"],
                    "operation": "swap",
                    "dish_id": swap_from,
                    "replacement_dish_id": hit[0]["dish_id"],
                    "constraints": constraints(filters(self.work.get("filters", {}), self.plan)),
                })
        self.work["selected"] = hit[0]["dish_id"]
        return self.details(hit[0])

    def details(self, d):
        self.turn.wait("selection", dish_id=d["dish_id"])
        portions = self.work.get("quantity") or 1
        listed = f"It lists {voice.join(a.replace('_', ' ') for a in d['allergens'])}." if d["allergens"] else "It lists no allergens."
        return reply(
            f"{voice.dish(d)} is a {voice.DIETS[d['veg_type']]} dish rated {d['rating']}. {listed}",
            "details",
            dish=d,
            ask=f"Would you like to add {portions} portions?" if portions > 1 else "Would you like to add it?",
        )


def remember_chosen(work, lines):
    """Dishes picked in this chat. Recommendations move on to other ones."""
    names = {food.base(x["name"]) for x in lines}
    work["chosen"] = sorted(names | set(work.get("chosen", [])))


class State(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    route: str
    answer: dict


def _resolve_embeddings(runtime: Runtime[Run]) -> memstore.FoodEmbeddings:
    store = runtime.store
    idx = getattr(store, "index_config", None) if store is not None else None
    emb = idx.get("embed") if isinstance(idx, dict) else None
    if isinstance(emb, memstore.FoodEmbeddings):
        return emb
    if runtime.context.tools is not None:
        app_emb = getattr(runtime.context.tools.app.state, "embeddings", None)
        if isinstance(app_emb, memstore.FoodEmbeddings):
            return app_emb
    return memstore.default_runtime().embeddings


def saved_tastes(rows) -> list[str]:
    """The "Saved tastes" line under a reply; a dislike must not read as a like."""
    return [("no " if r["polarity"] == "dislike" else "") + r["value"] for r in rows]


async def _sync_store_if_empty(store: BaseStore, t) -> None:
    """Backfill SQL-seeded facts/episodes into BaseStore when BaseStore is empty for this owner."""
    existing_prefs = await store.asearch(memstore.pref_namespace(t.owner), limit=1)
    if not existing_prefs:
        sql_facts = await run_in_threadpool(t.active_facts_sync)
        for row in sql_facts:
            norm = memory.normalize_preference(
                row["scope"],
                row["value"],
                polarity=row.get("polarity", "like"),
                statement=row.get("statement"),
            )
            doc = {
                **norm,
                "conversation_id": row["conversation_id"],
                "turn_id": row["turn_id"],
                "revision": row["revision"],
                "confirmed_at": row["confirmed_at"],
                "expires_at": row["expires_at"],
            }
            await store.aput(
                memstore.pref_namespace(t.owner, doc["scope"]),
                f"{doc['scope']}:{doc['attribute']}",
                doc,
                ttl=memstore.PREF_TTL_MINUTES,
            )
    existing_eps = await store.asearch(memstore.episode_namespace(t.owner), limit=1)
    if not existing_eps:
        sql_eps = await run_in_threadpool(t.active_episodes_sync)
        for ep in sql_eps:
            await episodic.save_episode(store, t.owner, ep)


RECALLED_TASTES = 6


async def _recall_preferences_from_store(
    store: BaseStore,
    embeddings: memstore.FoodEmbeddings,
    owner_id,
    query: str,
) -> list[dict]:
    topic = memory.embed(query)
    slot = next((s for i, s in enumerate(memory.SLOTS) if topic[19 + i]), "any")
    ns = memstore.pref_namespace(owner_id)
    hits = await memstore.search_items(
        store,
        ns,
        query,
        embeddings,
        limit=10,
        min_score=memstore.SCORE_MIN,
    )
    filtered = [
        (item, score)
        for item, score in hits
        if item.value.get("scope") in ("any", slot)
    ]
    # "Suggest something" is not close in meaning to any one taste, yet every taste applies to it.
    # Saved tastes are few, so the closest come first and the newest fill the remaining places.
    seen_keys = {(it.namespace, it.key) for it, _ in filtered}
    for it in await memstore.list_items(store, ns, limit=50):
        if it.value.get("scope", "any") in ("any", slot) and (it.namespace, it.key) not in seen_keys:
            filtered.append((it, 0.0))

    filtered.sort(key=lambda pair: (pair[0].value.get("scope", "any") == "any", -pair[1]))
    results = []
    seen = set()
    for item, score in filtered:
        attr = item.value.get("attribute") or item.key
        if attr in seen:
            continue
        seen.add(attr)
        val = item.value
        results.append(
            {
                "scope": val.get("scope", "any"),
                "attribute": attr,
                "value": val["value"],
                "polarity": val.get("polarity", "like"),
                "statement": val.get("statement", val["value"]),
                "score": round(score, 4),
                "features": memory.embed(val["value"] + " " + val.get("scope", "any")),
            }
        )
        if len(results) >= RECALLED_TASTES:
            break
    return results


async def hydrate(state: State, runtime: Runtime[Run]):
    r = runtime.context
    t = r.turn
    r.store = runtime.store
    r.embeddings = _resolve_embeddings(runtime)
    current = HumanMessage(
        content=providers.safe_message(t.body.message)
        if t.body.message
        else r.action.type,
        id=f"user-{t.seq}",
    )
    prefix = [RemoveMessage(id=REMOVE_ALL_MESSAGES)] if t.reset_thread else []
    # The order panel can change the cart between messages, so read it again.
    now = r.cart_now = await run_in_threadpool(t.cart_now)
    remember_chosen(r.work, now["lines"])
    if r.action or r.verdict:
        return {"messages": [*prefix, current]}

    start = perf_counter()
    timings = {}
    ckpt_msgs = [] if t.reset_thread else list(state.get("messages") or [])
    removals = list(prefix)

    while ckpt_msgs and isinstance(ckpt_msgs[-1], HumanMessage):
        dangling = ckpt_msgs.pop()
        if dangling.id:
            removals.append(RemoveMessage(id=dangling.id))

    async def load_history():
        before = perf_counter()
        if ckpt_msgs:
            trimmed = trim_messages(
                ckpt_msgs,
                strategy="last",
                token_counter=count_tokens_approximately,
                max_tokens=2000,
                start_on="human",
                end_on=("human", "ai"),
                include_system=True,
            )
            kept_ids = {m.id for m in trimmed}
            for m in ckpt_msgs:
                if m.id and m.id not in kept_ids:
                    removals.append(RemoveMessage(id=m.id))
            timings["history"] = round(1000 * (perf_counter() - before))
            return trimmed, []
        sql_rows = await run_in_threadpool(t.history)
        seeded = []
        for row in reversed(sql_rows):
            seeded.extend(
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
        trimmed = trim_messages(
            seeded,
            strategy="last",
            token_counter=count_tokens_approximately,
            max_tokens=2000,
            start_on="human",
            end_on=("human", "ai"),
            include_system=True,
        )
        timings["history"] = round(1000 * (perf_counter() - before))
        return trimmed, trimmed

    enabled_now = t.settings["enabled"] and await run_in_threadpool(t.still_enabled)
    if enabled_now and r.store is not None:
        await _sync_store_if_empty(r.store, t)

    async def load_recall():
        before = perf_counter()
        if not enabled_now:
            timings["recall"] = round(1000 * (perf_counter() - before))
            return []
        res = await _recall_preferences_from_store(r.store, r.embeddings, t.owner, r.text)
        timings["recall"] = round(1000 * (perf_counter() - before))
        return res

    async def load_episodes():
        before = perf_counter()
        if not enabled_now:
            timings["episodes"] = round(1000 * (perf_counter() - before))
            return []
        sql_ep = await run_in_threadpool(t.episodes)
        if r.store is not None:
            res = await episodic.recall_episodes(
                r.store,
                r.embeddings,
                t.owner,
                r.text,
                sql_recent=sql_ep,
                limit=2,
            )
        else:
            res = sql_ep[:2]
        timings["episodes"] = round(1000 * (perf_counter() - before))
        return res

    async def load_about():
        semantic = mem0_memory.get()
        if not enabled_now or not semantic:
            return []
        return await semantic.read(semantic.recall, t.owner, safety.normalize(t.body.message or ""))

    async def load_chats():
        if not enabled_now or r.store is None:
            return []
        return await threads.recall(
            r.store, r.embeddings, t.owner, r.text, current=t.body.conversation_id
        )

    r.work["cart"] = [(x["dish_id"], x["quantity"]) for x in now["lines"]]
    r.work["cart_items"] = [
        {k: x[k] for k in ("dish_id", "name", "quantity", "spice_level")} for x in now["lines"]
    ]

    (_, backfilled), r.facts, r.episodes, r.chats, r.about = await asyncio.gather(
        load_history(), load_recall(), load_episodes(), load_chats(), load_about()
    )
    if t.settings["enabled"] and not await run_in_threadpool(t.still_enabled):
        r.facts, r.episodes, r.chats, r.about = [], [], [], []

    t.event(
        "retrieval",
        stages_ms=timings,
        duration_ms=round(1000 * (perf_counter() - start)),
        turns=len(ckpt_msgs) // 2 if ckpt_msgs else len(backfilled) // 2,
        facts=len(r.facts),
        episodes=len(r.episodes),
        chats=len(r.chats),
        **({"about": len(r.about)} if r.about else {}),
    )
    return {"messages": [*removals, *backfilled, current]}


async def orchestrate(state: State, runtime: Runtime[Run]):
    """Decide the next step: plan the message, act on the verifier's feedback, or answer."""
    r = runtime.context
    t = r.turn
    if r.feedback:
        feedback, r.feedback = r.feedback, None
        r.round += 1
        r.search.trying = dict(feedback.trying)
        r.search.skip = set(feedback.skip) or r.search.skip
        r.draft = r.commit = None
        t.event("decision", outcome="search_again", note=feedback.reason, round=r.round)
        return {"route": "search"}
    if r.commit:
        t.event("decision", outcome="add_choice")
        return {"route": "add_choice"}
    if r.draft is not None:
        return {"route": "respond"}
    prompt_text = ""
    if isinstance(r.action, CommandAction):
        r.plan = providers.Plan(
            intent=r.action.type,
            **r.action.model_dump(exclude={"type"}, exclude_none=True),
        )
        r.clear_pending_if_mutating(r.plan.intent)
    elif r.action or r.verdict:
        if not r.action:
            t.stored_input = r.text
        t.event("decision", outcome="decide")
        return {"route": "decide"}
    else:
        prior_msgs = [m for m in state["messages"][:-1] if m.type in ("human", "ai")]
        context = {
            "history": [[m.type, m.content[:300]] for m in prior_msgs],
            "filters": r.work.get("filters", {}),
            "options": [
                {
                    "position": i,
                    **{
                        k: d[k]
                        for k in ("dish_id", "name", "restaurant_name", "price", "spice_level", "eta_minutes")
                        if k in d
                    },
                }
                for i, d in enumerate(r.work.get("candidates", []), 1)
            ],
            "cart_items": r.work.get("cart_items", []),
            "selection": r.work.get("selected"),
            "preferences": [
                [
                    f["scope"],
                    f"dislike: {f['value']}" if f.get("polarity") == "dislike" else f["value"],
                ]
                for f in r.facts
            ],
            # Only what helps read the message. Orders and receipts stay with the tools.
            "episodes": [
                {k: e[k] for k in ("summary", "cuisine", "restaurant_name") if e.get(k)}
                for e in r.episodes
            ],
            **({"past_chats": r.chats} if r.chats else {}),
            **({"about_diner": r.about} if r.about else {}),
        }
        events = []
        prompt_text = safety.normalize(t.body.message or "")
        outcome = await providers.interpret(prompt_text, context, events)
        for e in events:
            r.offline = r.offline or e.get("outcome") == "rules"
            t.event(e.pop("type"), **e)
        if isinstance(outcome, providers.Boundary):
            r.notice = outcome
            if outcome.kind == "help":
                t.stored_input = state["messages"][-1].content
            r.clear_pending_if_mutating("guidance")
            return {"route": "guidance"}
        r.plan = outcome
        if r.plan and (r.plan.intent == "search" or r.plan.operation == "add"):
            # A model may shorten "chicken biryani" to "Biryani", which would offer mutton.
            seed = r.plan.query or ("Biryani" if r.plan.cuisine == "Biryani" else "")
            whole = food.fuller(seed, prompt_text)
            if whole != seed:
                r.plan = r.plan.model_copy(update={"query": whole.title(), "cuisine": ""})
        if r.plan:
            t.stored_input = state["messages"][-1].content
    node = r.plan.intent if r.plan else "unavailable"
    if r.plan:
        r.clear_pending_if_mutating(node)
        if not r.plan.personal:
            r.work["shared"] = True
        # The memory model, not the planner, decides whether this message holds a taste.
        t.extract = (
            bool(prompt_text)
            and node not in ("preferences", "episodes", "history", "cart_history", "forget")
            and r.plan.personal
        )
    elif prompt_text and not await run_in_threadpool(providers.local_input, prompt_text, None):
        # No planner could read it, but the memory model may manage later.
        t.stored_input = state["messages"][-1].content
        t.extract = True
    t.event("decision", outcome=node)
    return {"route": node}


def handler(fn):
    async def invoke(state: State, runtime: Runtime[Run]):
        try:
            r = runtime.context
            r.draft = await fn(r)
            return {}
        finally:
            await runtime.context.tools.close()

    return invoke


async def verify(state: State, runtime: Runtime[Run]):
    """Check the draft against the tool results. A search that falls short goes back once more."""
    r = runtime.context
    t = r.turn
    searched = r.search is not None and bool({"suggestions", "no_matches"} & {r.draft["kind"]})
    if searched and r.round < verification.ROUNDS:
        r.feedback = await verification.assess(r, r.draft)
        if r.feedback:
            if r.feedback.usable:
                verification.keep(r)
            t.event("verification", outcome="retry", note=r.feedback.reason, round=r.round)
            return {}
    elif searched:
        r.unsure = bool(r.plan.taste)
    reason = verification.issue(r, r.draft)
    if searched and r.search.best and (reason or not r.draft.get("suggestions")):
        # Narrowing further found nothing better, so the earlier checked answer stands.
        verification.restore(r)
        r.unsure = bool(r.plan.taste)
        t.event("verification", outcome="accepted", note="earlier_result", round=r.round)
        reason = None
    else:
        t.event("verification", outcome=reason or "accepted", round=r.round)
    if reason:
        r.commit = None
        for key in ("pending", "selected", "remaining", "candidates", "cursor"):
            r.work.pop(key, None)
        r.draft = reply("I couldn't verify those details. Please check your cart or order history before continuing.")
    elif searched and r.unsure and r.draft.get("suggestions"):
        r.draft["plain"] = True
        r.draft["text"] += " The menu doesn't confirm the exact seasoning or taste."
    return {}


async def respond(state: State, runtime: Runtime[Run]):
    r = runtime.context
    answer = r.draft
    answer = await voice.speak(
        r, answer, [m.content for m in state["messages"][:-1] if m.type in ("human", "ai")]
    )
    # A review shows the cart too. Without it the model takes "make it two" as "add two".
    if seen := answer.get("cart") or answer.get("preview"):
        r.work["cart"] = [(d["dish_id"], d["quantity"]) for d in seen["lines"]]
        r.work["cart_items"] = [
            {k: d.get(k) for k in ("dish_id", "name", "quantity", "spice_level")}
            for d in seen["lines"]
        ]
    if r.drop_turn_message:
        return {
            "answer": answer,
            "messages": [RemoveMessage(id=f"user-{r.turn.seq}")],
        }
    return {
        "answer": answer,
        "messages": [
            AIMessage(content=answer["text"], id=f"assistant-{r.turn.seq}")
        ],
    }


def build(
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
):
    rt = memstore.default_runtime()
    builder = StateGraph(State, context_schema=Run)
    builder.add_node("orchestrator", orchestrate)
    builder.add_node("hydrate", hydrate)
    builder.add_edge(START, "hydrate")
    builder.add_edge("hydrate", "orchestrator")
    actions = {
        "guidance": Run.guidance,
        "search": discover,
        "menu": discover,
        "more": discover,
        "reorder": Run.reorder,
        "clarify": Run.clarify,
        "unavailable": Run.unavailable,
        "cart_history": Run.past_carts,
        "decide": Run.decide,
        "preview": Run.preview,
        "edit": Run.edit,
        "add_choice": Run.add_choice,
        "preferences": Run.memory,
        "learn": Run.memory,
        "forget": Run.memory,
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
        builder.add_edge(key, "verify")
    builder.add_node("verify", verify)
    builder.add_edge("verify", "orchestrator")
    builder.add_node("respond", respond)
    builder.add_edge("respond", END)
    builder.add_conditional_edges("orchestrator", lambda s: s["route"], [*actions, "respond"])
    return builder.compile(
        checkpointer=checkpointer or rt.checkpointer,
        store=store or rt.store,
    )


GRAPH = build()
