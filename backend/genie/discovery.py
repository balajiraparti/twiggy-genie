"""Read-only interpretation. No planner output is an instruction to mutate the cart."""

import re

from starlette.concurrency import run_in_threadpool

from . import memory, providers


def reply(text, kind="clarify", **data):
    return dict(text=text, kind=kind, **data)


def constraints(f):
    result = {
        k: f[k]
        for k in (
            "diet",
            "max_eta_minutes",
            "min_spice",
            "max_spice",
            "exclude_allergens",
        )
        if k in f
    }
    if "max_price" in f:
        result["max_total"] = f["max_price"]
    return result


def parse(text, old, plan):
    t = text.lower()
    f = dict(old)
    if plan:
        changes = plan.model_dump(
            exclude_none=True, exclude_defaults=True, exclude={"intent"}
        )
        for k, v in changes.items():
            if k in ("max_price", "max_eta_minutes", "max_spice"):
                f[k] = min(f.get(k, v), v)
            elif k == "min_spice":
                f[k] = max(f.get(k, v), v)
            elif k == "exclude_allergens":
                f[k] = sorted(set(f.get(k, []) + v))
            elif k == "diet" and f.get(k) in ("veg", "jain"):
                continue
            else:
                f[k] = v
    for c in memory.CUISINES:
        if c.lower() in t:
            f["cuisine"] = c
    if "dessert" in t or "something sweet" in t:
        f["cuisine"] = "Desserts"
    if re.search(r"\bjain\b", t):
        f["diet"] = "jain"
    elif re.search(r"\b(vegetarian|veg)\b", t) and f.get("diet") != "jain":
        f["diet"] = "veg"
    if "not spicy" in t or "mild" in t:
        f["max_spice"] = min(2, f.get("max_spice", 5))
    elif "spicy" in t:
        f["min_spice"] = max(4, f.get("min_spice", 0))
    price = re.search(
        r"(under|below|less than|within|up to|max|budget)\s*(?:₹|rs\.?|inr)?\s*(\d+)\b(?!\s*min)",
        t,
    )
    if price:
        cap = int(price[2]) - int(price[1] in ("under", "below", "less than"))
        f["max_price"] = min(old.get("max_price", cap), cap)
    eta = re.search(r"(\d+)\s*min", t)
    if eta:
        f["max_eta_minutes"] = min(int(eta[1]), old.get("max_eta_minutes", int(eta[1])))
    for alias, key in [
        ("peanut", "peanut"),
        ("dairy", "dairy"),
        ("milk", "dairy"),
        ("soy", "soy"),
        ("egg", "egg"),
        ("tree nut", "tree_nut"),
        ("gluten", "gluten"),
        ("shellfish", "shellfish"),
    ]:
        if re.search(
            r"(?:avoid|no|without|allergic to|exclude)\s+"
            + alias
            + r"s?\b|"
            + alias
            + r"[- ]free",
            t,
        ):
            f["exclude_allergens"] = sorted(set(f.get("exclude_allergens", []) + [key]))
    if not plan or not plan.query:
        for name in [
            "schezwan fried rice",
            "egg fried rice",
            "prawn curry",
            "chicken biryani",
            "paneer biryani",
            "dosa",
            "biryani",
            "noodles",
            "rice",
            "paneer",
            "salad",
            "idli",
        ]:
            if name in t:
                f["query"] = name
                break
    return f


def options(work, candidates, lead):
    work["candidates"] = candidates[:3]
    work["remaining"] = candidates[3:]
    work.pop("selected", None)
    names = [{"dish_id": d["dish_id"], "name": d["name"]} for d in candidates[:3]]
    return reply(
        lead,
        "suggestions",
        suggestions=names,
        has_more=bool(work["remaining"] or work.get("cursor")),
    )


async def discover(run):
    turn, work, text = run.turn, run.work, run.text
    old = work.get("filters", {})
    if text == "more":
        if work.get("remaining"):
            return options(work, work["remaining"], "Which dish would you like?")
        if not work.get("cursor"):
            return reply("There are no more options. What would you like to change?")
    if text.startswith(("yes,", "yes ", "confirm ", "approve ")):
        return reply(
            "I paused that decision. Which change should I make before a new review?"
        )
    if providers.safe_message(text) != text:
        return reply(
            "Please leave personal details out of chat. What would you like to eat?"
        )
    if re.search(
        r"^(something nice|anything|something|i.?m hungry|food|help|hi|hello|surprise me)[.!? ]*$",
        text,
    ):
        return reply("Would you prefer a spicy meal, something mild or a dessert?")
    if re.search(r"^(yes|no|ok|confirm|approve|go ahead|place order)[.!? ]*$", text):
        return reply(
            "There is no pending decision. Would you like to review your cart?"
        )
    rid = re.search(r"\br\d{3}\b", text)
    plan = None
    if not rid and text != "more":
        events = []
        plan = await providers.interpret(
            text, {"filters": old, "previous": work.get("recent", [])[-6:]}, events
        )
        for e in events:
            turn.event(e.pop("type"), **e)
        if plan and plan.intent == "cart":
            return await run.cart()
        if plan and plan.intent in ("history", "track"):
            return await run.history(plan.intent == "track")
    f = parse(text, old, plan)
    if re.search(r"\ballerg\w*|\bwithout\b|\bavoid\b|\bfree\b", text) and not parse(
        text, {}, None
    ).get("exclude_allergens"):
        return reply(
            "Which allergen should I exclude? I can filter recorded peanut, tree nut, dairy, egg, soy, gluten and shellfish tags."
        )
    if (
        plan
        and plan.intent == "clarify"
        and not parse(text, {}, None)
        and "usual" not in text
    ):
        return reply("Which dish or cuisine would you like to try?")
    if text == "more" and work.get("cursor"):
        f["cursor"] = work["cursor"]
    if (
        not f
        and not rid
        and not re.search(
            "usual|recommend|restaurant|menu|options|lunch|dinner|breakfast|nearby",
            text,
        )
    ):
        return reply("Which dish or cuisine would you like to try?")
    if f.get("max_price", 1) < 1 or f.get("max_spice", 5) < f.get("min_spice", 0):
        return reply("These limits conflict. What should I change for this search?")
    diet = f.get("diet")
    args = {k: v for k, v in f.items() if k != "diet"}
    if diet in ("veg", "jain"):
        args["veg_only"] = True
    if rid or (text == "more" and work.get("restaurant")):
        restaurant = rid[0].upper() if rid else work["restaurant"]
        work["restaurant"] = restaurant
        result = await run.tools.call("get_menu", restaurant_id=restaurant, **args)
        page = result["dishes"]
        places = [dict(result["restaurant"], matching_dishes=page["items"])]
    else:
        work.pop("restaurant", None)
        page = await run.tools.call("search_restaurants", **args)
        places = page["items"]
    f.pop("cursor", None)
    work.pop("remaining", None)
    work.update(filters=f, cursor=page["next_cursor"], candidates=[])
    work.pop("selected", None)
    candidates = [
        dict(d, restaurant_name=p["name"], cuisine=p["cuisine"])
        for p in places
        for d in p["matching_dishes"]
        if d["eligible"]
        and (diet != "jain" or d["jain_friendly"])
        and (diet != "eggetarian" or d["veg_type"] != "nonveg")
    ]
    if not candidates:
        turn.episode = ("No matching listings under the current constraints.", None)
        return reply(
            "No open listing matches those requirements. Would you like a different cuisine?",
            "no_matches",
        )
    facts = (
        []
        if "ignore preferences" in text
        else await run_in_threadpool(turn.recall, text)
    )
    if facts:
        candidates.sort(key=lambda d: -memory.score(d, facts))
        turn.event("decision", outcome="ranked_eligible_dishes", facts=len(facts))
    lead = "Here are some options. Which one would you like?"
    if facts and memory.score(candidates[0], facts) > 0:
        lead = (
            "I considered your preference for "
            + ", ".join(f["value"] for f in facts)
            + ". Which dish would you like?"
        )
    return options(work, candidates, lead)
