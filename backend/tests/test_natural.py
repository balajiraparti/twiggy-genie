"""Free-form ordering through the real graph, MCP tools and SQL. Only the model is scripted."""

import asyncio
import json

import pytest

from backend.check_dataset import DEFAULT
from backend.genie import providers, voice
from backend.genie.discovery import filters
from backend.tests.test_genie import lines, say, start

PLANS = {
    "kuch spicy chahiye under 300": {"intent": "search", "min_spice": 4, "max_price": 299},
    "swap it for something less spicy": {"intent": "edit", "operation": "swap", "max_spice": 3},
    "make it two": {"intent": "edit", "operation": "set", "quantity": 2},
    "something nice": {"intent": "clarify", "clarification": "dish"},
    "rice in five minutes": {"intent": "search", "query": "Rice", "max_eta_minutes": 5},
    "get me momos": {"intent": "search", "query": "momos", "order_now": True},
    "surprise me and order it": {"intent": "search", "choose_for_me": True, "order_now": True},
    "which rice dishes do you have": {"intent": "search", "query": "Rice"},
}


@pytest.fixture
def genie(client, monkeypatch):
    """`genie.wording` is what the scripted model says. None means that it is unavailable."""
    monkeypatch.setenv("ENABLE_GENIE", "true")
    monkeypatch.setenv("GENIE_PROVIDERS", "groq")

    async def allowed(*args):
        return providers.safety.Verdict(category="ordering")

    async def model(client_arg, name, prompt, system=None, schema=providers.Plan):
        data = json.loads(prompt)
        if schema is voice.Spoken:
            client.heard.append(data)
            if client.wording is None:
                raise TimeoutError
            text = client.wording
            return voice.Spoken(reply=text(data) if callable(text) else text)
        if schema is not providers.Plan:
            return schema()
        client.asked.append(data["food_context"])
        return providers.Plan(**{**PLANS, **client.plans}.get(data["request"], {"intent": "clarify"}))

    monkeypatch.setattr(providers, "judge", allowed)
    monkeypatch.setattr(providers, "ask", model)
    monkeypatch.setattr(providers, "_COOLDOWN", {})
    client.wording, client.heard, client.plans, client.asked = None, [], {}, []
    return client


def diner(c, budget=3000, **profile):
    body = {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": budget}
    token = c.post("/api/eval/token", json={**body, **profile}).json()["token"]
    h = {"Authorization": "Bearer " + token}
    cid = start(c, h)
    return h, lambda m: say(c, h, cid, m)


def orders(c, h):
    return c.get("/api/orders", headers=h).json()["items"]


def wording(c, h):
    cid = c.get("/api/conversations", headers=h).json()[0]["conversation_id"]
    trace = c.get(f"/api/conversations/{cid}/activity?limit=100", headers=h).json()
    return [(e["outcome"], e["reason"]) for e in trace if e["type"] == "wording"]


def test_menu_words_match_the_catalogue():
    rows = json.loads((DEFAULT / "dishes.json").read_text(encoding="utf-8-sig"))
    sizes = (" (Combo)", " (Large)", " (Regular)", " (Special)")
    names = {r["name"] for r in rows}
    assert {n for n in names if not n.endswith(sizes)} == set(providers.DISHES)


def test_a_whole_order_in_plain_words(genie):
    h, ask = diner(genie)
    found = ask("kuch spicy chahiye under 300")
    top = found["suggestions"][0]
    assert found["kind"] == "suggestions" and f"Shall I add the {top['name']}" in found["text"]
    assert f"₹{top['price']}" in found["text"] and top["restaurant_name"] in found["text"]

    # A casual yes settles the small question, and the cart is described in words.
    added = ask("sure")
    assert added["kind"] == "cart" and lines(genie, h) == {top["dish_id"]: 1}
    assert f"1 × {top['name']}" in added["text"]

    # The earlier "spicy" must not block a milder swap at the same restaurant.
    offer = ask("swap it for something less spicy")
    if offer["kind"] == "suggestions":
        assert {d["restaurant_name"] for d in offer["suggestions"]} == {top["restaurant_name"]}
        assert all(d["spice_level"] < top["spice_level"] for d in offer["suggestions"])
        offer = ask("yes")
    milder = offer["cart"]["lines"]
    assert len(milder) == 1 and milder[0]["spice_level"] < top["spice_level"]

    # Yes opens the review. Only a clear yes to the review places the order.
    review = ask("yes")
    assert review["kind"] == "preview" and not orders(genie, h)
    assert ask("sure")["kind"] == "clarify" and not orders(genie, h)
    receipt = ask("yes")
    assert receipt["kind"] == "receipt" and len(orders(genie, h)) == 1


def test_make_it_two(genie):
    h, ask = diner(genie)
    assert ask("make it two")["kind"] == "clarify"
    top = ask("which rice dishes do you have")["suggestions"][0]
    # Before the dish is in the cart this changes the offer, not the cart.
    assert ask("make it two")["kind"] == "details" and lines(genie, h) == {}
    assert ask("yes")["cart"]["lines"][0]["quantity"] == 2
    assert lines(genie, h) == {top["dish_id"]: 2}


def test_one_clear_match_goes_to_the_review(genie):
    h, ask = diner(genie)
    names = {}
    for place in genie.get("/api/restaurants?limit=100", headers=h).json()["items"]:
        for d in place["matching_dishes"]:
            if d["eligible"]:
                names.setdefault(d["name"], []).append(d["dish_id"])
    single = next(n for n, ids in names.items() if len(ids) == 1 and not any(n in o for o in names if o != n))
    genie.plans["order it"] = {"intent": "search", "query": single, "order_now": True, "quantity": 2}
    review = ask("order it")
    assert review["kind"] == "preview" and not orders(genie, h)
    assert [(x["name"], x["quantity"]) for x in review["preview"]["lines"]] == [(single, 2)]
    assert ask("no")["kind"] == "declined" and lines(genie, h) == {names[single][0]: 2}

    _, ask = diner(genie)
    assert ask("surprise me and order it")["kind"] == "preview"


def test_several_dishes_in_one_message(genie):
    h, ask = diner(genie, 5000)
    place = genie.get("/api/restaurants?limit=100", headers=h).json()["items"][0]
    a, b = (d for d in place["matching_dishes"][:2])
    genie.plans["both please"] = {
        "intent": "edit", "operation": "add", "query": a["name"], "quantity": 1,
        "also": [{"query": b["name"], "quantity": 3}], "order_now": True,
    }
    review = ask("both please")
    assert review["kind"] == "preview"
    assert sorted(x["quantity"] for x in review["preview"]["lines"]) == [1, 3]
    genie.plans["and a unicorn"] = {
        "intent": "edit", "operation": "add", "query": a["name"], "also": [{"query": "unicorn"}],
    }
    before = lines(genie, h)
    assert "unicorn" in ask("and a unicorn")["text"] and lines(genie, h) == before


def test_no_match_names_the_limit_and_keeps_safety(genie):
    h, ask = diner(genie, allergens=["peanut", "soy"])
    late = ask("rice in five minutes")
    assert late["kind"] == "no_matches" and "within 5 minutes" in late["text"]
    assert all(d["eta_minutes"] > 5 for d in late["suggestions"])
    # An unknown dish is never replaced silently, even in an order.
    momos = ask("get me momos")
    assert momos["kind"] == "no_matches" and "serves momos" in momos["text"]
    assert not momos.get("suggestions") and lines(genie, h) == {}
    ids = {d["dish_id"] for d in late["suggestions"]}
    rows = json.loads((DEFAULT / "dishes.json").read_text(encoding="utf-8-sig"))
    assert not any({"soy", "peanut"} & set(r["allergens"]) for r in rows if r["id"] in ids)


def test_model_wording_is_used_only_when_grounded(genie):
    h, ask = diner(genie)
    genie.wording = lambda d: "Great pick for today: {name} for ₹{price}.".format(**d["facts"]["dishes"][0])
    out = ask("which rice dishes do you have")
    assert out["text"].startswith("Great pick for today: ") and out["text"].endswith("?")
    for bad, why in [
        ("Try it for just ₹1.", "number"),
        ("The Butter Chicken is lovely.", "dish"),
        ("I've added it to your cart.", "claim"),
        ("It is safe for your allergy.", "claim"),
        ("Do you want it? Or not?", "question"),
        ("Open D0452 now.", "format"),
    ]:
        genie.wording = bad
        assert bad not in ask("which rice dishes do you have")["text"]
        assert wording(genie, h)[-1] == ("draft", why)
    genie.wording = "Are you in the mood for something light, or a proper filling meal?"
    assert ask("something nice")["text"] == genie.wording
    # Reviews and approvals keep fixed wording.
    ask({"type": "edit", "operation": "add", "dish_id": "D0452"})
    asked = len(genie.heard)
    assert ask({"type": "preview"})["text"].startswith("Here's your order")
    assert len(genie.heard) == asked


def test_the_model_sees_the_cart_after_a_review(genie):
    h, ask = diner(genie, 5000)
    review = ask("surprise me and order it")
    line = review["preview"]["lines"][0]
    again = ask("make it two")
    seen = genie.asked[-1]["cart_items"]
    assert [(x["dish_id"], x["quantity"]) for x in seen] == [(line["dish_id"], 1)]
    assert lines(genie, h) == {line["dish_id"]: 2} and again["kind"] == "cart"


def test_make_it_two_over_the_limit_says_what_it_would_cost(genie):
    h, ask = diner(genie)
    genie.plans["spicy under 300"] = {"intent": "search", "min_spice": 4, "max_price": 299}
    genie.plans["the priciest"] = {"intent": "edit", "operation": "add", "position": 1}
    # Find an offer that costs more than half the limit, so two portions exceed it.
    top = ask("spicy under 300")["suggestions"][0]
    count = 299 // top["price"] + 1
    assert ask("the priciest")["kind"] == "cart"
    genie.plans["more of it"] = {"intent": "edit", "operation": "set", "quantity": count}
    out = ask("more of it")
    assert out["kind"] == "clarify" and f"₹{count * top['price']}" in out["text"] and "₹299" in out["text"]
    assert lines(genie, h) == {top["dish_id"]: 1}


def test_something_cheaper_searches_again_without_limiting_the_cart(genie):
    h, ask = diner(genie)
    genie.plans["something cheaper"] = {"intent": "search", "cheaper": True}
    first = ask("which rice dishes do you have")["suggestions"]
    floor = min(d["price"] for d in first)
    out = ask("something cheaper")
    while out["kind"] == "suggestions":
        assert all(d["price"] < floor for d in out["suggestions"])
        floor, last = min(d["price"] for d in out["suggestions"]), out["suggestions"]
        out = ask("something cheaper")
    # At the bottom the last options stay on screen, and no price limit reached the cart.
    assert out["kind"] == "clarify" and "lowest prices" in out["text"]
    genie.plans["first"] = {"intent": "edit", "operation": "add", "position": 1}
    cart = ask("first")["cart"]
    assert cart["lines"][0]["dish_id"] == last[0]["dish_id"] and "max_total" not in cart["constraints"]


def test_a_stuck_provider_gives_way_to_the_next(monkeypatch):
    async def ask(client, name, prompt, *args):
        if name == "groq":
            await asyncio.sleep(5)
        return providers.Plan(intent="search")

    monkeypatch.setattr(providers, "ask", ask)
    monkeypatch.setattr(providers, "PATIENCE", 0.05)
    monkeypatch.setattr(providers, "_COOLDOWN", {})
    events = []
    plan = asyncio.run(
        providers.request_model("{}", events, ["groq", "gemini"], providers.SYSTEM, providers.Plan)
    )
    assert plan.intent == "search"
    assert [(e["provider"], e["outcome"]) for e in events] == [("groq", "unavailable"), ("gemini", "ok")]


def test_prices_cannot_be_mixed_up():
    facts = {"draft": "Lemon Rice (₹180, mild, about 32 min).", "dishes": [{"price": 180, "eta_minutes": 32}], "closing_question": "Shall I add it?"}
    assert voice.problem("Lemon Rice is ₹180 and takes about 32 minutes.", facts) is None
    assert voice.problem("Lemon Rice is ₹32.", facts) == "price"
    assert voice.problem("Lemon Rice is ₹1,800.", facts) == "number"


def test_new_requests_replace_old_limits():
    old = {"query": "Noodles", "cuisine": "Chinese", "min_spice": 4, "max_price": 200, "diet": "jain", "exclude_allergens": ["soy"]}
    plan = lambda **k: providers.Plan(intent="search", **k)  # noqa: E731
    assert filters(old, plan(max_price=400))["max_price"] == 400
    assert filters(old, plan(max_spice=2)).keys() & {"min_spice", "max_spice"} == {"max_spice"}
    fresh = filters(old, plan(query="Biryani", fresh=True, diet="veg", exclude_allergens=["egg"]))
    assert fresh == {"query": "Biryani", "max_price": 200, "diet": "jain", "exclude_allergens": ["egg", "soy"]}
