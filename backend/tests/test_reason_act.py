"""The search loop: the verifier sends a poor result back, at most twice, and never loosens safety."""
# ruff: noqa: F811

import asyncio
from types import SimpleNamespace

import pytest
from langchain_classic.retrievers.document_compressors.base import (
    BaseDocumentCompressor,
)

from backend import food
from backend.genie import providers, ranking, rules, verification, voice
from backend.genie.verification import Fit
from backend.tests.test_natural import genie  # noqa: F401
from backend.tests.test_retrieval import diner, steps


def activity(c, h, cid, kind):
    trace = c.get(f"/api/conversations/{cid}/activity?limit=100", headers=h).json()
    return [e for e in trace if e["type"] == kind]


def checks(c, h, cid):
    return [(e["round"], e["outcome"], e.get("note")) for e in activity(c, h, cid, "verification")]


@pytest.fixture
def verdicts(monkeypatch):
    """Scripted opinions, one per round. An exhausted list means that no model answers."""
    script = SimpleNamespace(left=[], seen=[])

    async def judge(run, answer):
        script.seen.append([d["name"] for d in answer["suggestions"]])
        return script.left.pop(0) if script.left else None

    monkeypatch.setattr(verification, "judge", judge)
    return script


def test_only_sweets_are_sent_back_for_a_meal_without_a_model(genie, verdicts):
    """Nobody asked for sweets, so the code rule alone asks for a meal instead."""
    genie.plans["what's good and mild"] = {"intent": "search", "max_spice": 1}
    h, cid, ask = diner(genie, "Delhi", "jain")
    out = ask("what's good and mild")
    assert checks(genie, h, cid) == [(1, "retry", "only_sweets"), (2, "accepted", None)]
    assert all("meal" in food.courses(d["name"]) for d in out["suggestions"])


def test_food_means_a_meal_unless_sweets_are_asked_for(genie):
    genie.plans["jain food please"] = {"intent": "search", "diet": "jain"}
    _, _, ask = diner(genie, "Delhi", "jain")
    out = ask("jain food please")
    assert out["kind"] == "suggestions"
    assert all("meal" in food.courses(d["name"]) for d in out["suggestions"])
    genie.plans["jain sweet food"] = {"intent": "search", "diet": "jain", "fresh": True}
    out = ask("jain sweet food")
    assert all("sweet" in food.courses(d["name"]) for d in out["suggestions"])


def test_the_judge_narrows_the_search_and_the_trace_says_why(genie, verdicts):
    verdicts.left[:] = [Fit(fit="poor", problem="too_spicy"), Fit(fit="good")]
    genie.plans["dinner for my toddler"] = {"intent": "search", "course": "meal"}
    h, cid, ask = diner(genie, "Bengaluru", "veg", ["peanut"])
    out = ask("dinner for my toddler")
    assert all(d["spice_level"] <= 2 for d in out["suggestions"])
    assert checks(genie, h, cid) == [(1, "retry", "too_spicy"), (2, "accepted", None)]
    assert [n for n, _ in steps(genie, h, cid)] == [1, 2]
    again = [e for e in activity(genie, h, cid, "decision") if e["outcome"] == "search_again"]
    assert [e["note"] for e in again] == ["too_spicy"]


def test_never_more_than_three_rounds(genie, verdicts):
    verdicts.left[:] = [Fit(fit="poor", problem="taste")] * 9
    genie.plans["something tangy"] = {"intent": "search", "taste": "tangy"}
    h, cid, ask = diner(genie, "Bengaluru")
    out = ask("something tangy")
    assert [n for n, _ in steps(genie, h, cid)] == [1, 2, 3]
    assert len(verdicts.seen) == 2, "the last round is not judged again"
    first, second = ({food.base(n) for n in names} for names in verdicts.seen)
    assert not first & second
    assert out["kind"] == "suggestions" and "doesn't confirm the exact seasoning" in out["text"]


def test_the_judge_cannot_change_what_the_diner_asked_for(genie, verdicts):
    verdicts.left[:] = [Fit(fit="poor", problem="too_spicy")]
    genie.plans["spicy lunch"] = {"intent": "search", "course": "meal", "min_spice": 4}
    h, cid, ask = diner(genie, "Bengaluru")
    out = ask("spicy lunch")
    assert all(d["spice_level"] >= 4 for d in out["suggestions"])
    assert checks(genie, h, cid) == [(1, "accepted", None)]


def test_an_empty_narrower_search_returns_the_earlier_answer(genie, verdicts, monkeypatch):
    verdicts.left[:] = [Fit(fit="poor", problem="too_mild")]
    genie.plans["dessert"] = {"intent": "search", "course": "sweet"}
    h, cid, ask = diner(genie, "Bengaluru")
    out = ask("dessert")
    assert out["kind"] == "suggestions" and len(out["suggestions"]) == 3
    assert checks(genie, h, cid) == [(1, "retry", "too_mild"), (2, "accepted", "earlier_result")]
    # The earlier offer is live again, so a yes adds the dish on screen.
    added = ask("yes")
    assert added["cart"]["lines"][0]["dish_id"] == out["suggestions"][0]["dish_id"]


def test_lifting_limits_never_touches_diet_or_allergies(genie):
    genie.plans["cheap jain rice now"] = {
        "intent": "search", "query": "Rice", "diet": "jain", "max_price": 1, "max_eta_minutes": 1,
    }
    sent = []
    from backend.genie.tools import Commerce

    call = Commerce.call

    async def spy(self, name, **args):
        if name == "search_restaurants":
            sent.append(args)
        return await call(self, name, **args)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(Commerce, "call", spy)
        genie.plans["cheap jain rice now"]["exclude_allergens"] = ["soy"]
        _, _, ask = diner(genie, "Bengaluru", "veg", ["peanut"])
        ask("cheap jain rice now")
    assert 1 < len(sent) <= 3
    assert all(a["veg_only"] and a["exclude_allergens"] == ["soy"] and a["query"] == "Rice" for a in sent)
    assert "max_eta_minutes" not in sent[1] and "max_price" not in sent[-1]


def test_genies_own_choice_is_added_only_after_the_check(genie, verdicts):
    verdicts.left[:] = [Fit(fit="poor", problem="too_spicy"), Fit(fit="good")]
    genie.plans["surprise me and order it"] = {
        "intent": "search", "course": "meal", "choose_for_me": True, "order_now": True,
    }
    h, cid, ask = diner(genie, "Bengaluru")
    out = ask("surprise me and order it")
    assert out["kind"] == "preview", "the order itself still needs a yes"
    tools = [e["tool"] for e in activity(genie, h, cid, "tool_finished")]
    assert tools == ["search_restaurants"] * 2 + ["view_cart", "add_to_cart", "preview_order"]
    chosen = [d for d in out["preview"]["lines"]]
    assert len(chosen) == 1 and food.base(chosen[0]["name"]) in {food.base(n) for n in verdicts.seen[1]}


def test_a_restaurant_that_cannot_be_ordered_from_is_named(genie):
    for text, query in (("order from Curry Corner 777", "Curry Corner 777"), ("order from Zed", "Zed")):
        genie.plans[text] = {"intent": "search", "query": query, "restaurant_named": True, "order_now": True}
        h, cid, ask = diner(genie, "Hyderabad")
        out = ask(text)
        assert out["text"].startswith(f"I can't find a restaurant called {query} in Hyderabad.")
        assert not out.get("suggestions") and steps(genie, h, cid) == [(1, "unknown_restaurant")]


def test_rules_read_a_restaurant_name():
    plan = rules.read("order from curry corner 12")
    assert (plan.query, plan.restaurant_named) == ("curry corner 12", True)
    assert rules.read("order a masala dosa from curry corner 12").query == "Masala Dosa"


def test_a_shortened_dish_name_is_completed_from_the_message(genie):
    assert food.fuller("Biryani", "chicken biryani for two") == "chicken biryani"
    assert food.fuller("Dosa", "get me two mysore masala dosas please") == "mysore masala dosa"
    for text in ("biryani for two", "chicken and biryani", "biryani but no chicken biryani", "chicken pizza biryani"):
        assert food.fuller("Biryani", text) == "Biryani"
    for plan in ({"query": "Biryani"}, {"cuisine": "Biryani"}):
        genie.plans["chicken biryani for two"] = {"intent": "search", **plan, "quantity": 2}
        _, _, ask = diner(genie, "Mumbai", "nonveg")
        out = ask("chicken biryani for two")
        assert out["suggestions"] and all("Chicken Biryani" in d["name"] for d in out["suggestions"])


def test_a_food_request_screened_as_help_still_reaches_the_planner(genie, monkeypatch):
    async def helpful(*args):
        return providers.safety.Verdict(category="help")

    monkeypatch.setattr(providers, "judge", helpful)
    genie.plans["chinese food, I am allergic to soy"] = {"intent": "search", "cuisine": "Chinese", "exclude_allergens": ["soy"]}
    _, _, ask = diner(genie, "Hyderabad", "veg", ["soy"])
    assert "No open restaurant in Hyderabad serves Chinese food" in ask("chinese food, I am allergic to soy")["text"]
    assert ask("what can you do?")["kind"] == "help"


def test_restaurant_names_need_their_number():
    rows = [
        {"name": "Spice House 64", "city": "Hyderabad", "is_open": True},
        {"name": "Spice House 94", "city": "Hyderabad", "is_open": True},
    ]
    assert food.place(rows, "Spice House 7") == (True, [])
    assert [r["name"] for r in food.place(rows, "spice house 64")[1]] == ["Spice House 64"]
    assert food.place(rows, "Paneer Biryani")[0] is False


def test_a_suggestion_without_its_price_is_not_sent():
    facts = {
        "draft": "My pick is Lemon Rice (₹180). There's also Dosa for ₹90.",
        "dishes": [{"name": "Lemon Rice", "price": 180}, {"name": "Dosa", "price": 90}],
        "closing_question": "Shall I add it?",
    }
    assert voice.problem("Lemon Rice is a lovely light pick.", facts) == "no_price"
    assert voice.problem("There's Dosa for ₹90.", facts) == "no_price"
    assert voice.problem("Lemon Rice at ₹180 is a lovely light pick.", facts) is None


def test_every_dish_has_taste_notes():
    assert set(food.TASTES) == set(providers.DISHES)


class Backwards(BaseDocumentCompressor):
    """A stand-in for the cross-encoder that prefers whatever came last."""

    def compress_documents(self, documents, query, callbacks=None):
        assert len({d.page_content.split(":")[0] for d in documents}) == len(documents)
        return list(reversed(documents))[: ranking.TOP]


def dishes():
    names = ("Pani Puri", "Pani Puri (Large)", "Butter Chicken", "Dal Makhani", "Fruit Custard")
    return [{"dish_id": n, "name": n, "cuisine": "Any", "spice_level": 2} for n in names]


def test_the_reranker_picks_three_different_dishes_and_keeps_the_rest(monkeypatch):
    monkeypatch.setenv("GENIE_RERANKER", "true")
    monkeypatch.setattr(ranking, "load", lambda: None)
    monkeypatch.setattr(ranking, "compressor", Backwards)
    monkeypatch.setitem(ranking._state, "ready", True)
    out, how = asyncio.run(ranking.order("dinner", "", dishes()))
    assert how == "cross_encoder"
    assert [d["name"] for d in out[:3]] == ["Fruit Custard", "Dal Makhani", "Butter Chicken"]
    assert sorted(d["name"] for d in out) == sorted(d["name"] for d in dishes())


def test_without_the_reranker_the_order_stands_or_follows_taste_words(monkeypatch):
    monkeypatch.setenv("GENIE_RERANKER", "false")
    assert asyncio.run(ranking.order("dinner", "", dishes())) == (dishes(), "unchanged")
    out, how = asyncio.run(ranking.order("something tangy", "tangy", dishes()))
    assert how == "taste_words" and out[0]["name"] == "Pani Puri"

    def broken():
        raise OSError("no weights")

    monkeypatch.setenv("GENIE_RERANKER", "true")
    monkeypatch.setattr(ranking, "load", lambda: None)
    monkeypatch.setattr(ranking, "compressor", broken)
    monkeypatch.setitem(ranking._state, "ready", True)
    assert asyncio.run(ranking.order("dinner", "", dishes())) == (dishes(), "unavailable")
