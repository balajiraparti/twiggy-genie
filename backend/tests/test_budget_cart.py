"""Budget arithmetic, cart quantity edits and no repeat recommendations.

Prices come from the catalogue: at R103, Rasmalai (Large) D2556 is ₹148 and
Gulab Jamun (Combo) D2563 is ₹223. Together they are ₹371.
"""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend import food
from backend.genie import learning, providers, verification

RASMALAI, JAMUN = "D2556", "D2563"

ANSWERS = {
    "add D2556 with a 300 limit": {
        "intent": "edit",
        "operation": "add",
        "dish_id": RASMALAI,
        "max_price": 300,
    },
    "add D2556": {"intent": "edit", "operation": "add", "dish_id": RASMALAI},
    "add D2563": {"intent": "edit", "operation": "add", "dish_id": JAMUN},
    "another sweet": {"intent": "search", "course": "sweet"},
    "show me rasmalai": {"intent": "search", "query": "Rasmalai"},
    "make it two": {"intent": "edit", "operation": "set", "quantity": 2},
    "preview": "preview",
    "something spicy": {"intent": "search", "min_spice": 4},
    "paneer under 500": {"intent": "search", "query": "Paneer", "max_price": 500},
}
CONTEXTS = []


@pytest.fixture
def app(client, monkeypatch):
    monkeypatch.setenv("ENABLE_GENIE", "true")
    monkeypatch.setenv("GENIE_PROVIDERS", "groq")

    async def allowed(*args):
        return providers.safety.Verdict(category="ordering")

    async def model(client, name, prompt, *args):
        if args:
            return learning.Learning(preferences=[])
        data = json.loads(prompt)
        CONTEXTS.append((data["request"], data["food_context"]))
        answer = ANSWERS.get(data["request"], "clarify")
        return (
            providers.Plan(intent=answer)
            if isinstance(answer, str)
            else providers.Plan(**answer)
        )

    monkeypatch.setattr(providers, "judge", allowed)
    monkeypatch.setattr(providers, "ask", model)
    CONTEXTS.clear()
    return client


def diner(c, budget=300):
    token = c.post(
        "/api/eval/token",
        json={
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
            "budget": budget,
        },
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def cart(c, h):
    return c.get("/api/cart", headers=h).json()


def edit(c, h, operation, dish_id=None, expected=200, **extra):
    body = dict(
        operation=operation,
        request_id=uuid4().hex,
        expected_version=cart(c, h)["version"],
        **extra,
    )
    if dish_id:
        body["dish_id"] = dish_id
    r = c.post("/api/cart/items", headers=h, json=body)
    assert r.status_code == expected, r.text
    return r.json()


def chat(c, h):
    cid = c.post("/api/conversations", headers=h, json={}).json()["conversation_id"]

    def ask(message):
        r = c.post(
            "/api/chat",
            headers=h,
            json={"conversation_id": cid, "turn_id": uuid4().hex, "message": message},
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "DONE", r.json()
        return r.json()

    return ask


def names(answer):
    return [food.base(d["name"]) for d in answer["suggestions"]]


def test_plus_button_stops_exactly_at_the_budget(app):
    h = diner(app)
    assert edit(app, h, "add", RASMALAI, quantity=1)["total"] == 148
    two = edit(app, h, "set", RASMALAI, quantity=2)
    assert (two["total"], two["effective_cap"], two["blockers"]) == (296, 300, [])
    over = edit(app, h, "set", RASMALAI, quantity=3, expected=422)
    assert (over["code"], over["proposed_total"]) == ("BUDGET_EXCEEDED", 444)
    assert cart(app, h)["total"] == 296


def test_two_sweets_over_budget_are_offered_not_added(app):
    h = diner(app)
    edit(app, h, "add", RASMALAI)
    over = edit(app, h, "add", JAMUN, expected=422)
    assert (over["code"], over["proposed_total"]) == ("BUDGET_EXCEEDED", 371)
    assert cart(app, h)["total"] == 148


def test_minus_keeps_working_after_an_approved_overspend(app):
    h = diner(app)
    edit(app, h, "add", RASMALAI, quantity=2)
    over = edit(app, h, "set", RASMALAI, quantity=4, expected=422)
    four = edit(app, h, "set", RASMALAI, quantity=4, offer_id=over["offer_id"])
    assert (four["total"], four["blockers"]) == (592, [])
    three = edit(app, h, "set", RASMALAI, quantity=3)
    assert (three["total"], three["blockers"]) == (444, [])
    assert edit(app, h, "set", RASMALAI, quantity=2)["total"] == 296


def test_minus_keeps_working_after_the_budget_is_lowered(app):
    h = diner(app, budget=1000)
    edit(app, h, "add", RASMALAI, quantity=4)
    profile = app.get("/api/profile", headers=h).json()["profile"]
    profile.pop("lat", None), profile.pop("lng", None)
    r = app.put(
        "/api/profile",
        headers=h,
        json=dict(
            city="Bengaluru",
            address=profile["address"],
            diet="veg",
            allergens=["peanut"],
            budget=300,
            expected_revision=profile["revision"],
        ),
    )
    assert r.status_code == 200, r.text
    down = edit(app, h, "set", RASMALAI, quantity=3)
    assert (down["total"], down["blockers"]) == (444, ["BUDGET_EXCEEDED"])
    assert edit(app, h, "set", RASMALAI, quantity=2)["blockers"] == []


def test_chat_limit_reply_shows_the_arithmetic(app):
    h = diner(app, budget=1000)
    ask = chat(app, h)
    first = ask("add D2556 with a 300 limit")
    assert first.get("cart", {}).get("total") == 148, first
    over = ask("add D2563")
    for part in ("₹223", "₹371", "₹300", "₹152"):
        assert part in over["text"], over["text"]
    assert cart(app, h)["total"] == 148


def test_a_chosen_dish_is_not_recommended_again(app):
    h = diner(app, budget=1000)
    ask = chat(app, h)
    ask("add D2556")
    again = ask("another sweet")
    assert again["suggestions"] and "Rasmalai" not in names(again), again["text"]
    # Removing it from the cart does not make it new again in this chat.
    edit(app, h, "clear")
    assert "Rasmalai" not in names(ask("another sweet"))
    # Asking for it by name still works.
    assert "Rasmalai" in names(ask("show me rasmalai"))


def test_suggestions_that_fit_the_money_left_come_first(app):
    h = diner(app)
    ask = chat(app, h)
    ask("add D2556")
    found = ask("another sweet")
    prices = [d["price"] for d in found["suggestions"]]
    assert prices[0] <= 300, prices


def test_chat_sees_quantities_changed_in_the_order_panel(app):
    h = diner(app, budget=1000)
    ask = chat(app, h)
    ask("add D2556")
    edit(app, h, "set", RASMALAI, quantity=3)
    ask("make it two")
    assert [x["quantity"] for x in CONTEXTS[-1][1]["cart_items"]] == [3]
    assert cart(app, h)["total"] == 296


def test_the_verifier_rejects_a_dish_over_the_money_left():
    """The reported case: a ₹409 dish must not pass for a diner with a ₹300 budget."""
    row = dict(
        dish_id="D1", name="Chilli Paneer", price=409, eligible=True, allergens=[],
        veg_type="veg", jain_friendly=False, spice_level=4, eta_minutes=30,
    )

    def run(cap, total=0, quantity=None, **profile):
        return SimpleNamespace(
            tools=SimpleNamespace(evidence={}),
            prior_dishes=[dict(row, restaurant_name="Coastal Corner 75")],
            work={"quantity": quantity} if quantity else {},
            turn=SimpleNamespace(
                profile={"diet": "veg", "allergens": [], "city": "Bengaluru"} | profile
            ),
            search=None,
            cart_now={"cap": cap, "total": total, "restaurant_name": "Coastal Corner 75"},
        )

    shown = {"suggestions": [{"dish_id": "D1", "price": 409}]}
    assert verification.faults(run(300), shown) == {"D1": "over_budget"}
    assert verification.faults(run(500), shown) == {}
    assert verification.faults(run(500, total=100), shown) == {"D1": "over_budget"}
    assert verification.faults(run(500, quantity=2), shown) == {"D1": "over_budget"}
    assert verification.faults(run(None), shown) == {}
    assert verification.faults(run(500, diet="jain"), shown) == {"D1": "diet_conflict"}
    row["city"] = "Mumbai"
    assert verification.faults(run(500, city="Bengaluru"), shown) == {"D1": "wrong_place"}
    row.update(city="Bengaluru", is_open=False)
    assert verification.faults(run(500, city="Bengaluru"), shown) == {"D1": "wrong_place"}
    row.update(is_open=True, allergens=["soy"])
    assert verification.faults(run(500, allergens=["soy"]), shown) == {"D1": "diet_conflict"}


def test_no_search_goes_past_the_saved_budget(app):
    h = diner(app)
    ask = chat(app, h)
    found = ask("something spicy")
    assert found["suggestions"], found["text"]
    assert all(d["price"] <= 300 for d in found["suggestions"]), found["text"]
    # Asking for more than the budget does not raise it.
    again = ask("paneer under 500")
    assert all(d["price"] <= 300 for d in again.get("suggestions", [])), again["text"]

