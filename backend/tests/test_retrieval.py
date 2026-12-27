"""Food facts, keyword search, the three-try search and rules for when no model answers."""
# ruff: noqa: F811

import pytest

from backend import food
from backend.genie import providers, rules
from backend.tests.test_genie import say, start
from backend.tests.test_natural import genie  # noqa: F401, F811


def diner(c, city, diet="veg", allergens=(), budget=None):
    body = {"city": city, "diet": diet, "allergens": list(allergens)}
    if budget:
        body["budget"] = budget
    token = c.post("/api/eval/token", json=body).json()["token"]
    h = {"Authorization": "Bearer " + token}
    cid = start(c, h)
    return h, cid, lambda m: say(c, h, cid, m)


def steps(c, h, cid):
    trace = c.get(f"/api/conversations/{cid}/activity?limit=100", headers=h).json()
    return [(e["attempt"], e["outcome"]) for e in trace if e["type"] == "search_step"]


def row(name, restaurant="Green House 1", cuisine="North Indian"):
    return {"id": name, "name": name, "restaurant_name": restaurant, "cuisine": cuisine}


def test_keyword_search_forgives_spelling_and_keeps_to_the_dish():
    rows = [row(n) for n in food.COURSES] + [row("Idli Sambar", "Sweet Corner 9")]
    names = lambda q: {food.base(i) for i in food.search(rows, q)}  # noqa: E731
    assert names("gulab jamoon") == {"Gulab Jamun"}
    assert names("panner biriyani") == {"Paneer Biryani"}
    assert names("butter chicken masala") >= {"Butter Chicken"}
    assert names("sweet") == names("desserts") == {"Chocolate Brownie", "Fruit Custard", "Gulab Jamun", "Peanut Chikki", "Rasmalai"}
    assert names("sweet corner") == {"Idli Sambar"}
    assert names("momos") == set()


def test_a_restaurant_name_does_not_stand_in_for_the_dish():
    rows = [row("Chicken Kathi Roll", "Biryani Express 93", "Street Food"), row("Idli Sambar", "Sweet Corner 9")]
    assert food.search(rows, "chicken biryani") == {}
    assert food.search(rows, "biryani") == {}
    assert set(food.search(rows, "biryani express")) == {"Chicken Kathi Roll"}
    assert set(food.search(rows, "biryani express chicken")) == {"Chicken Kathi Roll"}


@pytest.mark.parametrize(
    "text, intent",
    [
        ("show me menu R058", "menu"),
        ("R058 menu please", "menu"),
        ("not menu R058, something else", "search"),
        ("compare menu R058 and menu R041", "search"),
        ("something spicy", "search"),
    ],
)
def test_a_menu_asked_for_by_id_is_opened(text, intent):
    plan = providers.named_menu(text, providers.Plan(intent="search"))
    assert plan.intent == intent
    assert plan.restaurant_id == ("R058" if intent == "menu" else None)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("order 10 paneer biryanis for the office", {"query": "Paneer Biryani", "quantity": 10, "order_now": True}),
        ("a dessert under 150", {"course": "sweet", "max_price": 150}),
        ("I want prawn curry", {"query": "Prawn Curry", "order_now": False}),
        ("something spicy under 300 in 30 minutes, no peanuts, vegetarian", {"min_spice": 4, "max_price": 300, "max_eta_minutes": 30, "exclude_allergens": ["peanut"], "diet": "veg"}),
    ],
)
def test_rules_read_a_clear_request(text, expected):
    plan = rules.read(text)
    assert plan.intent == "search"
    assert {k: getattr(plan, k) for k in expected} == expected


@pytest.mark.parametrize("text", ["make it two", "cancel my order", "remove the biryani", "hello"])
def test_rules_never_guess(text):
    assert rules.read(text) is None


def test_rules_ask_about_a_vague_craving():
    assert rules.read("something nice").intent == "clarify"


def test_food_the_city_does_not_sell_is_said_plainly(genie):
    genie.plans["a dessert under 150"] = {"intent": "search", "cuisine": "Desserts", "max_price": 149}
    h, cid, ask = diner(genie, "Mumbai", allergens=["tree_nut"])
    out = ask("a dessert under 150")
    assert out["kind"] == "no_matches" and not out.get("suggestions")
    assert "No open restaurant in Mumbai serves desserts" in out["text"] and "tree" not in out["text"]
    assert steps(genie, h, cid) == [(1, "not_sold")]


def test_an_allergy_is_named_and_a_near_safe_dish_offered(genie):
    genie.plans["I want prawn curry"] = {"intent": "search", "query": "Prawn Curry"}
    h, cid, ask = diner(genie, "Chennai", "nonveg", ["shellfish"])
    out = ask("I want prawn curry")
    assert out["text"].startswith("Prawn Curry lists shellfish, which you asked me to avoid.")
    assert out["suggestions"][0]["name"].startswith("Fish Fry")


def test_a_contradiction_is_questioned(genie):
    genie.plans["spicy dessert"] = {"intent": "search", "course": "sweet", "min_spice": 4}
    _, _, ask = diner(genie, "Bengaluru")
    out = ask("spicy dessert")
    assert out["kind"] == "clarify" and "Nothing spicy" in out["text"]


def test_adding_a_dish_that_cannot_be_had_gives_the_real_reason(genie):
    """A model may read "order ten" as a cart edit. The answer must match a search."""
    add = {"intent": "edit", "operation": "add", "order_now": True}
    genie.plans["order 10 paneer biryanis"] = {**add, "query": "Paneer Biryani", "quantity": 10}
    h, cid, ask = diner(genie, "Pune")
    out = ask("order 10 paneer biryanis")
    assert out["kind"] == "no_matches" and not out.get("suggestions")
    assert "No open restaurant in Pune serves Paneer Biryani" in out["text"]
    assert steps(genie, h, cid) == [(1, "not_sold")]

    genie.plans["add prawn curry"] = {**add, "query": "Prawn Curry"}
    _, _, ask = diner(genie, "Chennai", "nonveg", ["shellfish"])
    out = ask("add prawn curry")
    assert out["text"].startswith("Prawn Curry lists shellfish")
    assert all(d["name"].startswith("Fish Fry") for d in out["suggestions"])

    genie.plans["biryani and dosa"] = {**add, "query": "Paneer Biryani", "also": [{"query": "Dosa"}]}
    _, _, ask = diner(genie, "Pune")
    out = ask("biryani and dosa")
    assert "couldn't find Paneer Biryani" in out["text"] and "in Pune" in out["text"]
    assert "allergen" not in out["text"]


def test_at_most_three_searches(genie):
    genie.plans["cheap and fast"] = {"intent": "search", "query": "Rice", "max_price": 1, "max_eta_minutes": 1, "min_spice": 5}
    h, cid, ask = diner(genie, "Bengaluru")
    out = ask("cheap and fast")
    seen = steps(genie, h, cid)
    assert [n for n, _ in seen] == [1, 2, 3] and seen[-1][1] == "found"
    assert out["kind"] == "no_matches" and "goes past that" in out["text"]


def test_searching_works_with_every_model_off(genie, monkeypatch):
    monkeypatch.setenv("GENIE_PROVIDERS", "")
    _, _, ask = diner(genie, "Pune", budget=400)
    out = ask("order 10 paneer biryanis for the office")
    assert out["kind"] == "no_matches" and "serves Paneer Biryani" in out["text"]
    _, _, ask = diner(genie, "Bengaluru", allergens=["peanut"])
    out = ask("order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian")
    assert out["kind"] == "suggestions"
    assert all(d["price"] <= 299 and d["eta_minutes"] <= 30 and d["spice_level"] >= 4 for d in out["suggestions"])
    # A change to the cart still needs a model or a button.
    assert ask("make it two")["kind"] == "unavailable"


def test_an_unscreened_model_plan_cannot_change_anything(genie, monkeypatch):
    async def down(*args):
        return None

    monkeypatch.setattr(providers, "judge", down)
    genie.plans["get rid of everything"] = {"intent": "edit", "operation": "clear"}
    _, _, ask = diner(genie, "Bengaluru")
    assert ask("get rid of everything")["kind"] == "unavailable"
