"""Read-only interpretation. No planner output is an instruction to mutate the cart."""

from collections import Counter
from time import perf_counter

from starlette.concurrency import run_in_threadpool

from .. import food
from . import memory, ranking, verification, voice


def reply(text, kind="clarify", **data):
    return dict(text=text, kind=kind, **data)


def constraints(f):
    """Limits the cart must keep. Spice is a taste, so it narrows a search but never a cart."""
    result = {
        k: f[k] for k in ("diet", "max_eta_minutes", "exclude_allergens") if k in f
    }
    if "max_price" in f:
        result["max_total"] = f["max_price"]
    return result


def filters(old, plan):
    """Merge a new request into the current search. Diet and allergens only ever tighten."""
    f = dict(old)
    if plan.fresh:
        for key in ("query", "cuisine", "course", "min_spice", "max_spice"):
            f.pop(key, None)
    # A newly named dish replaces the old kind of food, and the other way round.
    if plan.query:
        f.pop("course", None)
        f.pop("cuisine", None)
    elif plan.course or plan.cuisine:
        f.pop("query", None)
    for key in ("query", "cuisine", "course", "max_price", "max_eta_minutes", "min_spice", "max_spice"):
        val = getattr(plan, key)
        if val is not None and val != "":
            f[key] = val
    # A new "mild" replaces an earlier "spicy", and the other way round.
    if f.get("max_spice", 5) < f.get("min_spice", 0):
        if plan.min_spice is None:
            f.pop("min_spice")
        elif plan.max_spice is None:
            f.pop("max_spice")
    if plan.exclude_allergens:
        f["exclude_allergens"] = sorted(
            set(plan.exclude_allergens + f.get("exclude_allergens", []))
        )
    strict = {"jain": 3, "veg": 2, "eggetarian": 1, "nonveg": 0}
    if plan.diet and strict[plan.diet] >= strict.get(f.get("diet"), -1):
        f["diet"] = plan.diet
    # "Dessert" is a kind of food, however the planner filed it.
    if f.get("cuisine") == "Desserts":
        f.pop("cuisine")
        f["course"] = "sweet"
    if f.get("query"):
        course, terms = food.read_query(f["query"])
        if course and not terms:
            f.pop("query")
            f["course"] = course
    return f


def varied(candidates):
    """Keep the ranking, but lead with three different dishes or, for one dish, restaurants."""
    first = [candidates[0]]
    for key in (lambda d: food.base(d["name"]), lambda d: d["restaurant_name"]):
        for d in candidates:
            if len(first) < 3 and key(d) not in {key(x) for x in first}:
                first.append(d)
    ids = {d["dish_id"] for d in first}
    return first + [d for d in candidates if d["dish_id"] not in ids]


def named(run, dish_name):
    """The diner said this dish's name in the message being answered."""
    return any(word in run.text for word in food.words(food.base(dish_name)))


def offerable(run, dishes):
    """Only dishes the money left can pay for, and none already in the cart unless named."""
    portions = run.work.get("quantity") or 1
    held = {food.base(x["name"]) for x in run.cart_now["lines"]}
    out = []
    for d in dishes:
        left = verification.money_left(run.cart_now, d)
        if left is not None and d["price"] * portions > left:
            continue
        if food.base(d["name"]) in held and not named(run, d["name"]):
            continue
        out.append(d)
    return out


def within_budget(run, args):
    """The saved budget limits every search. Unlike a stated price, no round may lift it."""
    cap = run.cart_now["cap"]
    if cap is None:
        return args
    most = max(1, cap // (run.work.get("quantity") or 1))
    return {**args, "max_price": min(args.get("max_price") or most, most)}


def budget_words(run):
    now = run.cart_now
    if now["cap"] is None:
        return ""
    portions = run.work.get("quantity") or 1
    if portions > 1:
        spent = f", with ₹{now['total']} already in your cart" if now["total"] else ""
        return f" {portions} portions have to fit your ₹{now['cap']} budget{spent}."
    if now["total"]:
        return f" You have ₹{max(now['cap'] - now['total'], 0)} left of your ₹{now['cap']} budget."
    return f" I only looked at dishes within your ₹{now['cap']} budget."


def unpicked(run, candidates):
    """Move on from dishes picked earlier in this chat, unless nothing else is left."""
    chosen = {n for n in run.work.get("chosen", []) if not named(run, n)}
    return [d for d in candidates if food.base(d["name"]) not in chosen] or candidates


def options(run, candidates, lead, kind="suggestions", *, ranked=False, **data):
    """Recommend the first dish and mention two more. "Yes" means the recommended one."""
    work = run.work
    if not data.get("swapping"):
        candidates = unpicked(run, candidates)
    candidates = candidates if ranked else varied(candidates)
    home = run.cart_now["restaurant_name"]
    if home and not data.get("swapping"):
        # The cart's own restaurant leads, since its dishes can be added without replacing it.
        candidates = sorted(candidates, key=lambda d: d["restaurant_name"] != home)
    shown, top = candidates[:3], candidates[0]
    work["candidates"] = shown
    work["remaining"] = candidates[3:]
    work.pop("selected", None)
    run.turn.wait("selection", dish_id=top["dish_id"])
    same = top["restaurant_name"] in lead
    place = {} if same else {"restaurant_name": top["restaurant_name"]}
    text = f"{lead} My pick is {voice.dish({**top, 'restaurant_name': None, **place})}."
    others = [
        f"{d['name']}{'' if same else ' from ' + d['restaurant_name']} for ₹{d['price']}"
        for d in shown[1:]
    ]
    if others:
        text += f" There's also {voice.join(others)}."
    portions = work.get("quantity") or 1
    item = f"{portions} × {top['name']}" if portions > 1 else f"the {top['name']}"
    # Part of the closing question, so rewording a reply can never drop the warning.
    replaces = home and top["restaurant_name"] != home
    warning = "It's from another restaurant, so it would replace your cart. " if replaces else ""
    return reply(
        text,
        kind,
        ask=f"Shall I swap it for {item}?"
        if data.get("swapping")
        else f"{warning}Shall I add {item}{', or would you prefer another one' if others else ''}?",
        suggestions=[
            {k: d[k] for k in SHOWN if k in d} for d in shown
        ],
        has_more=bool(work["remaining"] or work.get("cursor")),
        **data,
    )


SHOWN = (
    "dish_id", "name", "restaurant_name", "price", "spice_level", "eta_minutes", "rating",
    "veg_type",
)


def breaks(dish, f):
    """The stated limits this dish goes past, in words."""
    out = []
    if "max_eta_minutes" in f and dish["eta_minutes"] > f["max_eta_minutes"]:
        out.append(f"within {f['max_eta_minutes']} minutes")
    if not f.get("min_spice", 0) <= dish["spice_level"] <= f.get("max_spice", 5):
        out.append("at that spice level")
    if "max_price" in f and dish["price"] > f["max_price"]:
        out.append(f"for ₹{f['max_price']} or less")
    return out


def fits(dish, f, avoid):
    """Check a result again here, so nothing unsafe or off-request reaches the diner."""
    return (
        not avoid & set(dish.get("allergens", []))
        and (f.get("diet") not in ("veg", "jain") or dish["veg_type"] == "veg")
        and (not f.get("course") or f["course"] in food.courses(dish["name"]))
        and not breaks(dish, f)
    )


def eligible(page, diet):
    return [
        dict(d, restaurant_name=place["name"], cuisine=place["cuisine"])
        for place in page
        for d in place["matching_dishes"]
        if d["eligible"]
        and (diet != "jain" or d["jain_friendly"])
        and (diet != "eggetarian" or d["veg_type"] != "nonveg")
    ]


def arguments(f):
    args = {k: v for k, v in f.items() if k != "diet"}
    if f.get("diet") in ("veg", "jain"):
        args["veg_only"] = True
    return args


def diet_of(run, f):
    return f.get("diet") or run.turn.profile["diet"]


def avoided(run, f):
    return {*run.turn.profile["allergens"], *f.get("exclude_allergens", [])}


def suits(run, f):
    """Words for the diet and allergies every result must respect."""
    diet, avoid = diet_of(run, f), sorted(avoided(run, f))
    words = f" that is {voice.DIETS[diet]}" if diet != "nonveg" else ""
    if avoid:
        words += f" with no {voice.tags(avoid)} listed"
    return words


def forget_food(work, f):
    """Keep the limits for the next request, but not the food that can't be had."""
    work.update(
        filters={k: v for k, v in f.items() if k not in ("query", "cuisine", "course")},
        cursor=None,
        candidates=[],
    )
    for key in ("selected", "remaining", "restaurant"):
        work.pop(key, None)


async def check_place(run, f):
    """If a restaurant was named, say so when it can't be ordered from. None goes on to search."""
    name, city = f.get("query"), run.turn.profile["city"]
    if not name:
        return None

    def read():
        with run.turn.connection() as db:
            return food.places(db)

    is_place, known = food.place(await run_in_threadpool(read), name)
    if not is_place and not run.plan.restaurant_named:
        return None
    here = [r for r in known if r["city"] == city]
    if any(r["is_open"] for r in here):
        return None
    if here:
        outcome, why = "closed", f"{here[0]['name']} is closed right now."
    elif known:
        outcome, why = "other_city", f"{known[0]['name']} is in {known[0]['city']}, so it can't deliver to you in {city}."
    else:
        outcome, why = "unknown_restaurant", f"I can't find a restaurant called {name} in {city}."
    run.turn.event("search_step", attempt=1, outcome=outcome, note=why)
    forget_food(run.work, f)
    return reply(
        f"{why} I haven't picked anything else for you. What would you like to eat instead?",
        "no_matches",
        plain=True,
    )


def food_type(text):
    """The kind of food in plain words when the plan left it out. "Jain food" means a meal."""
    said = food.words(text)
    course = next((food.COURSE_WORDS[w] for w in said if w in food.COURSE_WORDS), "")
    return course or ("meal" if {"food", "khana"} & set(said) else "")


async def check_facts(run, f):
    """Before searching, ask whether this food can be had here at all.

    Returns a reply that says why not, or None to go on and search.
    """
    if not any(f.get(k) for k in ("query", "cuisine", "course")):
        return None

    def read():
        with run.turn.connection() as db:
            return food.stock(db, run.turn.profile["city"])

    rows = await run_in_threadpool(read)
    city = run.turn.profile["city"]
    terms = {k: f.get(k, "") for k in ("query", "cuisine", "course")}
    sold = food.serving(rows, **terms)
    what = voice.kind(f)
    if not sold:
        run.turn.event("search_step", attempt=1, outcome="not_sold", note=f"no {what} in {city}")
        forget_food(run.work, f)
        return reply(
            f"No open restaurant in {city} serves {what} right now, so I haven't picked anything else for you. What would you like instead?",
            "no_matches",
            plain=True,
        )
    avoid, diet = avoided(run, f), diet_of(run, f)

    def allowed(r):
        return (
            not avoid & set(r["allergens"])
            and (diet not in ("veg", "jain") or r["veg_type"] == "veg")
            and (diet != "jain" or r["jain_friendly"])
            and (diet != "eggetarian" or r["veg_type"] != "nonveg")
        )

    safe = [r for r in sold if allowed(r)]
    if not safe:
        return await instead(run, f, rows, sold, allowed)
    hottest, mildest = max(r["spice_level"] for r in safe), min(r["spice_level"] for r in safe)
    clash = (
        "spicy" if hottest < f.get("min_spice", 0) else "mild" if mildest > f.get("max_spice", 5) else None
    )
    # "Spicy dessert" contradicts itself. A level that merely narrows the menu is left to search.
    if clash and (hottest <= 1 or mildest >= 3):
        run.turn.event("search_step", attempt=1, outcome="contradiction", note=f"{what} is never {clash}")
        run.work.update(
            filters={k: v for k, v in f.items() if k not in ("min_spice", "max_spice")},
            candidates=[],
        )
        return reply(
            f"Nothing {clash} is on offer among {what} in {city}. Would you like {what} as they come, or something {clash} instead?",
            plain=True,
        )
    return None


async def instead(run, f, rows, sold, allowed):
    """The food exists but breaks the diet or an allergy. Say so, and offer a near safe dish."""
    city, what = run.turn.profile["city"], voice.kind(f)
    avoid = avoided(run, f)
    listed = sorted(a for a in avoid if all(a in r["allergens"] for r in sold))
    why = (
        f"{what} lists {voice.tags(listed)}, which you asked me to avoid"
        if listed
        else f"I can't find {what} in {city}{suits(run, f)}"
    )
    why = why[0].upper() + why[1:] + "."
    run.turn.event("search_step", attempt=1, outcome="unsafe", note=why)
    cuisine = Counter(r["cuisine"] for r in sold).most_common(1)[0][0]
    kinds = {r["veg_type"] for r in sold}
    near = [r for r in rows if r["cuisine"] == cuisine and allowed(r)]
    near = [r for r in near if r["veg_type"] in kinds] or near
    forget_food(run.work, f)
    if near:
        limits = {k: v for k, v in f.items() if k not in ("query", "cuisine", "course")}
        page = await run.tools.call(
            "search_restaurants", cuisine=cuisine, **within_budget(run, arguments(limits))
        )
        ids = {r["id"] for r in near}
        found = offerable(run, [d for d in eligible(page["items"], f.get("diet")) if d["dish_id"] in ids])
        if found:
            run.turn.event("search_step", attempt=2, outcome="found", note=f"safe {cuisine} dishes")
            run.work.update(filters=limits)
            return options(
                run, found, f"{why} The closest safe choice I have is from the {cuisine} menus.",
                kind="no_matches", plain=True,
            )
    return reply(f"{why} What would you like instead?", "no_matches", plain=True)


async def look(run):
    """One search through the MCP tool, checked again here. The verifier decides on another."""
    search = run.search
    page = await run.tools.call(
        "search_restaurants", **within_budget(run, arguments(search.trying))
    )
    avoid = avoided(run, search.asked)
    found = [
        d
        for d in eligible(page["items"], search.asked.get("diet"))
        if fits(d, search.trying, avoid)
        and not search.skip & {d["dish_id"], food.base(d["name"])}
    ]
    found = offerable(run, found)
    out = verification.lifted(search)
    run.turn.event(
        "search_step",
        attempt=run.round,
        outcome="found" if found else "empty",
        note=f"{len(found)} dishes" + (f", without {', '.join(sorted(out))}" if out else ""),
    )
    return found, page["next_cursor"]


async def nothing_found(run, f):
    """Say plainly that nothing fits, without switching to other food."""
    run.turn.episode = ("No matching listings under the current constraints.", None)
    return reply(
        f"I couldn't find {voice.wanted(f)}{suits(run, f)}{' that fits your budget' if run.cart_now['cap'] else ''} at an open restaurant in {run.turn.profile['city']} right now.{budget_words(run)} Would you like to try a different dish or cuisine?",
        "no_matches",
        plain=True,
    )


def closest(run, found, cursor):
    """Offer what was found by lifting a limit, and name the limits it goes past."""
    f, used = run.search.asked, run.search.trying
    for key, field in (("max_price", "price"), ("max_eta_minutes", "eta_minutes")):
        if key in f and key not in used:
            found.sort(key=lambda d: d[field])
    past = breaks(found[0], f)
    run.turn.episode = ("No matching listings under the current constraints.", None)
    run.work.update(filters=used, cursor=cursor)
    lead = (
        f"I couldn't find {voice.wanted(f)}{suits(run, f)} {' and '.join(past)} in {run.turn.profile['city']} right now. The closest I have goes past that."
    )
    return options(run, found, lead, kind="no_matches")


async def discover(run):
    turn, work, p = run.turn, run.work, run.plan
    more = p.intent == "more"
    if p.quantity:
        # "Biryani for two" states portions before a dish exists. Keep them for the add.
        work["quantity"] = p.quantity
    elif p.fresh:
        work.pop("quantity", None)
    if more:
        if rest := offerable(run, work.get("remaining", [])):
            return options(run, rest, "Here are a few more.")
        if not work.get("cursor"):
            return reply("That's everything that fits. What would you like to change?")
    else:
        work.pop("swap_from", None)
        work["checkout"] = p.order_now
    rid = p.restaurant_id if p.intent == "menu" else None
    if p.intent == "menu" and (not rid or rid.lower() not in run.text):
        return reply("Which restaurant would you like to open?")
    f = run.search.asked if run.search else filters(work.get("filters", {}), p)
    if rid:
        f.pop("query", None)
        f.pop("course", None)
    if f.get("max_price", 1) < 1 or f.get("max_spice", 5) < f.get("min_spice", 0):
        return reply("Those limits rule each other out. Which one should I change?")
    diet = f.get("diet")
    args = arguments(f)
    shown = work.get("candidates")
    cheaper = bool(p.cheaper and shown)
    if cheaper:
        # Only this search is narrowed. The diner gave no limit that the cart should keep.
        args["max_price"] = max(1, min(d["price"] for d in shown) - 1)
    plain_search = not (more or cheaper or rid or work.get("restaurant") and p.intent == "menu")
    if more:
        args["cursor"] = work["cursor"]
    if plain_search:
        work.pop("restaurant", None)
        if not run.search:
            if not any(f.get(k) for k in verification.KIND) and (course := food_type(run.text)):
                f["course"] = course
            if blocked := await check_place(run, f) or await check_facts(run, f):
                return blocked
            run.search = verification.Search(asked=f, trying=dict(f))
        candidates, cursor = await look(run)
        f = {**f, **run.search.trying}
        work.pop("remaining", None)
        work.update(filters=f, cursor=cursor, candidates=[])
        work.pop("selected", None)
        if not candidates:
            return await nothing_found(run, run.search.asked)
        if verification.lifted(run.search):
            return closest(run, candidates, cursor)
    else:
        args = within_budget(run, args)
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
        candidates = offerable(run, eligible(places, diet))
        if cheaper and not candidates:
            return reply("Those are already the lowest prices that fit. What else would you like to change?")
        work.pop("remaining", None)
        # The next page of a cheaper search would need its price limit, so don't keep the cursor.
        work.update(filters=f, cursor=None if cheaper else page["next_cursor"], candidates=[])
        work.pop("selected", None)
        if not candidates:
            if rid:
                turn.episode = ("No matching listings under the current constraints.", None)
                name = places[0]["name"]
                return reply(
                    f"{name} is closed right now. Would you like something similar from an open restaurant?"
                    if not places[0]["is_open"]
                    else f"Nothing at {name} fits those limits.{budget_words(run)} Would you like to look at another restaurant?",
                    "no_matches",
                )
            return await nothing_found(run, f)
    facts = [] if p.ignore_preferences else run.facts
    scores: dict[str, float] = {}
    if facts:
        need_neural = any(
            not any(memory.embed(f.get("value", "")))
            for f in facts
        )
        neural_bonus: dict[str, float] = {}
        if need_neural and getattr(run, "embeddings", None) is not None and candidates:
            fact_texts = [f.get("statement") or f["value"] for f in facts]
            dish_texts = [
                f"{d['name']} {d['cuisine']} {'spicy' if d['spice_level'] >= 4 else 'mild' if d['spice_level'] <= 2 else ''}"
                for d in candidates
            ]
            vecs = await run.embeddings.aembed_documents([*fact_texts, *dish_texts])
            f_vecs, d_vecs = vecs[: len(fact_texts)], vecs[len(fact_texts) :]
            for d, dv in zip(candidates, d_vecs):
                bonus = 0.0
                for fact, fv in zip(facts, f_vecs):
                    sim = sum(x * y for x, y in zip(fv, dv))
                    if sim >= 0.30:
                        weight = -1.0 if fact.get("polarity") == "dislike" else 1.0
                        bonus += weight * sim
                neural_bonus[d["dish_id"]] = bonus
        for d in candidates:
            scores[d["dish_id"]] = memory.score(d, facts) + neural_bonus.get(d["dish_id"], 0.0)
        candidates.sort(key=lambda d: -scores.get(d["dish_id"], 0.0))
        turn.event("decision", outcome="ranked_eligible_dishes", facts=len(facts))
    ranked = False
    liked = any(v > 0 for v in scores.values())
    # A named dish or a remembered taste already settles the order.
    if len(candidates) > 1 and (p.taste or not f.get("query") and not rid and not more and not liked):
        started = perf_counter()
        candidates, how = await ranking.order(p.taste or run.text, p.taste, candidates)
        if how != "unchanged":
            ranked = "cross_encoder" in how or "taste_words" in how
            turn.event("reranking", outcome=how, duration_ms=round((perf_counter() - started) * 1000))
    if p.order_now and (len(candidates) == 1 or p.choose_for_me):
        # Genie may choose, but only after the verifier has accepted the choice. The review and
        # its yes still follow.
        run.commit = {
            "operation": "add",
            "dish_id": unpicked(run, candidates)[0]["dish_id"],
            "quantity": work.get("quantity") or 1,
            "constraints": constraints(f),
        }
    rules = voice.limits(f)
    if cheaper:
        lead = f"These cost less than the ₹{args['max_price'] + 1} dish."
    elif rid:
        lead = f"Here's what stands out at {places[0]['name']}."
    elif f.get("query") or f.get("cuisine") or f.get("course"):
        lead = f"I looked for {voice.wanted(f)}" + (f" ({', '.join(rules)})." if rules else ".")
    elif rules:
        lead = f"I looked for something {', '.join(rules)}."
    else:
        lead = f"Here are some of the best-rated dishes open in {turn.profile['city']}."
    positive = [x for x in facts if x.get("polarity", "like") != "dislike"]
    if positive and (
        memory.score(candidates[0], positive) > 0
        or scores.get(candidates[0]["dish_id"], 0.0) > 0.30
    ):
        lead += f" I kept in mind that you like {voice.join(x['value'] for x in positive)}."
    return options(run, candidates, lead, ranked=ranked)
