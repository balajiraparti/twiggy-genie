"""Read-only interpretation. No planner output is an instruction to mutate the cart."""

from . import memory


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


def filters(old, plan):
    f = dict(old)
    for key in (
        "query",
        "cuisine",
        "max_price",
        "max_eta_minutes",
        "min_spice",
        "max_spice",
        "diet",
        "exclude_allergens",
    ):
        val = getattr(plan, key)
        if val is None or val == "" or val == []:
            continue
        if key.startswith("max_"):
            val = min(val, f.get(key, val))
        elif key == "min_spice":
            val = max(val, f.get(key, val))
        elif key == "exclude_allergens":
            val = sorted(set(val + f.get(key, [])))
        elif (
            key == "diet"
            and f.get(key) == "jain"
            or key == "diet"
            and f.get(key) == "veg"
            and val != "jain"
        ):
            continue
        f[key] = val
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
    turn, work, p = run.turn, run.work, run.plan
    more = p.intent == "more"
    old = work.get("filters", {})
    if more:
        if work.get("remaining"):
            return options(work, work["remaining"], "Which dish would you like?")
        if not work.get("cursor"):
            return reply("There are no more options. What would you like to change?")
    rid = p.restaurant_id if p.intent == "menu" else None
    if p.intent == "menu" and (not rid or rid.lower() not in run.text):
        return reply("Which restaurant ID should I open?")
    f = filters(old, p)
    if more:
        f["cursor"] = work["cursor"]
    if f.get("max_price", 1) < 1 or f.get("max_spice", 5) < f.get("min_spice", 0):
        return reply("These limits conflict. What should I change for this search?")
    diet = f.get("diet")
    args = {k: v for k, v in f.items() if k != "diet"}
    if diet in ("veg", "jain"):
        args["veg_only"] = True
    if rid or (more and work.get("restaurant")):
        restaurant = rid.upper() if rid else work["restaurant"]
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
    facts = [] if p.ignore_preferences else run.facts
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
