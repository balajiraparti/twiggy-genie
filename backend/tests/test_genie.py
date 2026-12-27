import json
import time
from uuid import uuid4

import pytest

from backend.genie import learning, memory, providers


@pytest.fixture
def app(client, monkeypatch):
    monkeypatch.setenv("ENABLE_GENIE", "true")
    monkeypatch.setenv("GENIE_PROVIDERS", "groq")

    async def allowed(*args):
        return providers.safety.Verdict(category="ordering")

    monkeypatch.setattr(providers, "judge", allowed)
    # Script the external model boundary only. The real graph, worker, MCP and SQL run.
    answers = {
        "find spicy rice under 300": {
            "intent": "search",
            "query": "rice",
            "min_spice": 4,
            "max_price": 299,
        },
        "find rice without soy": {
            "intent": "search",
            "query": "rice",
            "exclude_allergens": ["soy"],
        },
        "menu R019": {"intent": "menu", "restaurant_id": "R019"},
        "add D0452": {"intent": "edit", "operation": "add", "dish_id": "D0452"},
        "swap D0452 for D0451": {
            "intent": "edit",
            "operation": "swap",
            "dish_id": "D0452",
            "replacement_dish_id": "D0451",
        },
        "make it two": {"intent": "edit", "operation": "set", "quantity": 2},
        "make it eight": {"intent": "edit", "operation": "set", "quantity": 8},
        "the first one": {"intent": "select", "position": 1},
        "what do you remember": "preferences",
        "past decisions": "episodes",
        "usual dinner": "search",
        "preview": "preview",
        "could you preview my order?": "preview",
        "track order": "track",
        "last order": "history",
        "cancel order": "cancel",
        "view cart": "cart",
        "more": "more",
        "new search": "reset",
        "prior baskets": "cart_history",
        "same again": "reorder",
        "rice for two": {"intent": "search", "query": "schezwan fried rice", "quantity": 2},
    }
    tastes = {
        "remember spicy rice": ("any", "spicy rice"),
        "remember spicy rice for dinner": ("dinner", "spicy rice"),
        "remember mild for dinner": ("dinner", "mild"),
        "remember I like South Indian breakfast": ("breakfast", "South Indian"),
    }

    async def model(client, name, prompt, *args):
        data = json.loads(prompt)
        message = data["request"]
        if args:
            if message in tastes:
                scope, value = tastes[message]
                return learning.Learning(
                    preferences=[learning.Preference(scope=scope, value=value)]
                )
            return learning.Episode(highlights=[0, 99])
        answer = answers.get(message, "learn" if message in tastes else "clarify")
        return (
            providers.Plan(intent=answer)
            if isinstance(answer, str)
            else providers.Plan(**answer)
        )

    monkeypatch.setattr(providers, "ask", model)
    return client


def user(c, budget=500):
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


def start(c, h):
    return c.post("/api/conversations", headers=h, json={}).json()["conversation_id"]


def say(c, h, cid, message, tid=None):
    body = {"conversation_id": cid, "turn_id": tid or uuid4().hex}
    body["message" if isinstance(message, str) else "action"] = message
    r = c.post("/api/chat", headers=h, json=body)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "DONE", (
        data,
        c.get(f"/api/conversations/{cid}/activity", headers=h).json()[-4:],
    )
    return data


def test_purchase(app):
    h = user(app)
    cid = start(app, h)

    def ask(m, tid=None):
        return say(app, h, cid, m, tid)

    assert ask("something nice")["kind"] == "clarify"
    assert ask("find spicy rice under 300")["kind"] == "suggestions"
    ask("new search")
    assert ask("menu R019")["kind"] == "suggestions"
    assert ask("add D0452")["kind"] == "cart"
    # The budget is firm. Past it, Genie shows the sum and changes nothing.
    over = ask("make it two")
    assert over["kind"] == "clarify" and "₹500 budget" in over["text"], over["text"]
    assert ask("yes")["kind"] == "clarify"
    assert ask("preview")["kind"] == "preview"
    assert ask("no")["kind"] == "declined"
    assert ask("yes")["kind"] == "clarify"
    review = ask("preview")
    assert "confirmation_id" not in str(review)
    action = {
        "type": "confirm",
        "review_ref": review["review_ref"],
        "stage": review["preview"]["stage"],
    }
    result = ask(action, "buy")
    assert result["kind"] == "receipt"
    assert ask(action, "buy") == result
    assert ask("track order")["receipt"]["order_id"] == result["receipt"]["order_id"]
    assert ask("cancel order")["kind"] == "confirm_cancel"
    assert ask("yes")["kind"] == "cancelled"
    path = f"/api/conversations/{cid}"
    events = app.get(path + "/activity?limit=100", headers=h).json()
    if len(events) == 100:
        events.extend(
            app.get(
                path + f"/activity?after={events[-1]['trace_seq']}&limit=100", headers=h
            ).json()
        )
    assert len({e["tool"] for e in events if "tool" in e}) == 8
    assert app.delete(path + "?confirmed=true", headers=h).is_success
    assert say(app, h, start(app, h), "last order")["receipt"]["status"] == "CANCELLED"


def test_high_value_and_stale_actions(app):
    h = user(app, 3000)
    cid = start(app, h)

    def ask(m):
        return say(app, h, cid, m)

    assert ask("make it two")["kind"] == "clarify"
    assert ask("add D0452 and D0451")["kind"] == "clarify"
    ask("add D0452")
    ask("swap D0452 for D0451")
    assert ask("make it two")["cart"]["lines"][0]["dish_id"] == "D0451"
    p = ask("preview")
    assert ask("yes, but change it")["kind"] != "receipt"
    assert ask("yes")["kind"] == "clarify"
    ask("make it eight")
    ask("preview")
    assert (
        ask({"type": "confirm", "stage": "FIRST", "review_ref": p["review_ref"]})[
            "kind"
        ]
        == "clarify"
    )
    ask("preview")
    assert ask("yes")["preview"]["stage"] == "SECOND"
    assert ask("yes")["kind"] == "receipt"


def test_private_memory(app):
    h = user(app)
    other = user(app)
    cid = start(app, h)

    def ask(m):
        return say(app, h, cid, m)

    def read():
        return app.get("/api/memory", headers=h).json()

    assert read()["enabled"]
    app.put("/api/memory", headers=h, json={"enabled": False})
    ask("remember spicy rice")
    assert not read()["facts"]
    app.put("/api/memory", headers=h, json={"enabled": True})

    def learned(value):
        for _ in range(80):
            if any(f["value"] == value for f in read()["facts"]):
                return
            time.sleep(0.05)
        pytest.fail("Learning job did not complete")

    ask("remember spicy rice for dinner")
    learned("spicy rice")
    ask("remember mild for dinner")
    learned("mild")
    assert [(f["revision"], f["value"]) for f in read()["facts"]] == [(2, "mild")]
    ask("remember my friend likes spicy food")
    assert read()["facts"][0]["revision"] == 2
    new = start(app, h)
    say(app, h, new, "usual dinner")
    assert (
        "ranked_eligible_dishes"
        in app.get(f"/api/conversations/{new}/activity", headers=h).text
    )
    assert not app.get("/api/memory", headers=other).json()["facts"]
    assert (
        app.get(f"/api/conversations/{cid}/activity", headers=other).status_code == 404
    )
    assert (
        app.post(
            "/api/chat",
            headers=other,
            json={"turn_id": "x", "message": "yes", "conversation_id": cid},
        ).status_code
        == 404
    )
    app.delete("/api/memory?confirmed=true&scope=dinner&attribute=spice", headers=h)
    assert not read()["facts"]
    ask("remember I like South Indian breakfast")
    learned("South Indian")
    ask("add D0452")
    ask("preview")
    ask("no")
    assert read()["episodes"][0]["outcome"] == "declined"
    assert say(app, h, new, "past decisions")["episodes"][0]["summary"].startswith(
        "Declined"
    )
    app.delete(f"/api/conversations/{cid}?confirmed=true", headers=h)
    assert not read()["episodes"] and not read()["facts"]


def test_fallback_and_events(app, monkeypatch):
    h = user(app)
    cid = start(app, h)
    calls = []

    async def fake(client, name, prompt, *args):
        if args:
            return learning.Episode(highlights=[])
        calls.append(name)
        assert h["Authorization"].split()[1] not in prompt
        if name == "groq":
            raise TimeoutError
        if name == "gemini":
            return providers.Plan.model_validate_json('{"intent":"place_order"}')
        return providers.Plan(intent="search", query="rice")

    monkeypatch.setattr(providers, "ask", fake)
    monkeypatch.setenv("GENIE_PROVIDERS", "groq,gemini,openrouter")
    data = {"turn_id": "read", "message": "something savoury", "conversation_id": cid}
    assert app.post("/api/chat", json=data).status_code == 401
    r = app.post("/api/chat", headers={**h, "accept": "text/event-stream"}, json=data)
    assert "event: done" in r.text and "suggestions" in r.text
    assert calls == ["groq", "gemini", "openrouter"]
    path = f"/api/conversations/{cid}"
    assert (
        app.get(path + "/turns/read", headers=h).json()["output"]
        == app.post("/api/chat", headers=h, json=data).json()
    )
    assert len(calls) == 3
    assert (
        app.post("/api/chat", headers=h, json={**data, "message": "yes"}).status_code
        == 409
    )
    trace = app.get(path + "/activity?limit=1", headers=h).json()
    rest = app.get(path + f"/activity?after={trace[0]['trace_seq']}", headers=h).json()
    assert [e["outcome"] for e in rest if e["type"] == "model"] == [
        "unavailable",
        "invalid_output",
        "ok",
    ]
    assert len(app.get(path, headers=h).json()) == 1


def test_concepts():
    for text, match in [
        ("fiery", "spicy"),
        ("morning", "breakfast"),
        ("wok", "Chinese"),
        ("crunchy", "crispy"),
        ("poultry", "chicken"),
    ]:
        assert memory.cosine(memory.embed(text), memory.embed(match)) >= 0.4
        assert memory.cosine(memory.embed(text), memory.embed("creamy paneer")) < 0.4


def test_stop(app, monkeypatch):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor

    started = threading.Event()
    release = threading.Event()

    async def delayed(*args, **kwargs):
        if kwargs:
            return learning.Episode(highlights=[])
        started.set()
        await asyncio.to_thread(release.wait, 5)
        return providers.Plan(intent="search", query="rice")

    monkeypatch.setattr(providers, "interpret", delayed)
    h = user(app)
    cid = start(app, h)
    with ThreadPoolExecutor() as executor:
        result = executor.submit(
            app.post,
            "/api/chat",
            headers=h,
            json={"turn_id": "pending", "conversation_id": cid, "message": "find rice"},
        )
        assert started.wait(4)
        assert (
            app.post(
                "/api/chat",
                headers=h,
                json={"turn_id": "other", "conversation_id": cid, "message": "yes"},
            ).status_code
            == 409
        )
        assert app.post(
            f"/api/conversations/{cid}/turns/pending/stop", headers=h
        ).is_success
        release.set()
        assert result.result().json()["status"] == "STOPPED"
    assert (
        "tool_started"
        not in app.get(f"/api/conversations/{cid}/activity", headers=h).text
    )


def test_constraints_and_memory_switch(app):
    h = user(app)
    cid = start(app, h)

    def ask(m):
        return say(app, h, cid, m)

    app.put("/api/memory", headers=h, json={"enabled": True})
    ask("remember spicy rice")
    ask("find rice without soy")
    r = app.post(
        "/api/chat",
        headers=h,
        json={"turn_id": "unsafe", "conversation_id": cid, "message": "add D0452"},
    )
    assert r.json()["code"] == "ALLERGEN_CONFLICT"
    assert not ask("view cart")["cart"]["lines"]
    assert ask("dosa without mustard")["kind"] == "clarify"
    ask("new search")
    options = ask("menu R019")["suggestions"]
    assert options != ask("more")["suggestions"]
    ask("new search")
    app.put("/api/memory", headers=h, json={"enabled": False})
    assert ask("what do you remember")["preferences"] == []
    app.delete("/api/memory?confirmed=true", headers=h)
    assert not app.get("/api/memory", headers=h).json()["facts"]


def test_lost_response(app, monkeypatch):
    from backend.genie.tools import Commerce

    h = user(app)
    cid = start(app, h)
    say(app, h, cid, "add D0452")
    say(app, h, cid, "preview")
    original = Commerce.call
    writes = []

    async def interrupted(self, name, **params):
        result = await original(self, name, **params)
        if name == "place_order":
            writes.append(name)
            raise TimeoutError
        return result

    monkeypatch.setattr(Commerce, "call", interrupted)
    request = {"turn_id": "yes", "conversation_id": cid, "message": "yes"}
    for _ in range(2):
        out = app.post("/api/chat", headers=h, json=request).json()
        assert out["status"] == "UNKNOWN"
        assert app.get("/api/operations/" + out["operation_ref"], headers=h).json()[
            "order_id"
        ]
    assert writes == ["place_order"]
    assert say(app, h, cid, "yes")["kind"] == "clarify"


def test_fragmented_stream_and_selection(app):
    import httpx

    from backend.genie.__main__ import events

    h = user(app)
    cid = start(app, h)
    items = say(app, h, cid, "menu R019")["suggestions"]
    assert say(app, h, cid, "the first one")["dish"]["dish_id"] == items[0]["dish_id"]
    assert say(app, h, cid, "yes")["cart"]["lines"][0]["dish_id"] == items[0]["dish_id"]
    result = app.post(
        "/api/chat",
        headers={**h, "accept": "text/event-stream"},
        json={
            "conversation_id": cid,
            "turn_id": "review",
            "message": "could you preview my order?",
        },
    )
    fragmented = httpx.Response(200, content=(bytes([n]) for n in result.content))
    frames = list(events(fragmented.iter_lines()))
    assert frames[0]["type"] == "greeting"
    assert frames[1]["type"] == "retrieval"
    assert set(frames[1]["stages_ms"]) == {"history", "recall", "episodes"}
    assert frames[-1]["kind"] == "preview"
    assert "confirmation_id" not in result.text
    assert say(app, h, cid, "yes?")["kind"] != "receipt"
    assert say(app, h, cid, "yes")["kind"] == "clarify"


def test_outage_preserves_controls_and_consent(app, monkeypatch):
    h = user(app)
    cid = start(app, h)
    monkeypatch.setenv("GENIE_PROVIDERS", "")

    def ask(m):
        return say(app, h, cid, m)

    assert ask("add D0452")["kind"] == "unavailable"
    assert ask({"type": "cart"})["cart"]["lines"] == []
    ask({"type": "edit", "operation": "add", "dish_id": "D0452", "quantity": 1})
    p = ask({"type": "preview"})
    receipt = ask({"type": "confirm", "stage": "FIRST", "review_ref": p["review_ref"]})[
        "receipt"
    ]
    assert ask({"type": "track"})["receipt"]["order_id"] == receipt["order_id"]
    ask({"type": "cancel"})
    assert ask("yes")["kind"] == "cancelled"
    assert ask("yes")["kind"] == "clarify"


def test_message_history_and_recall(app, monkeypatch):
    h = user(app)
    cid = start(app, h)
    say(app, h, cid, "add D0452")
    assert say(app, h, cid, "prior baskets")["carts"][0]["total"] == 286
    say(app, h, cid, "preview")
    say(app, h, cid, "no")
    say(app, h, cid, "remember mild for dinner")
    for _ in range(100):
        if app.get("/api/memory", headers=h).json()["facts"]:
            break
        time.sleep(0.04)
    seen = []

    async def capture(client, name, prompt, *args):
        if args:
            return learning.Episode(highlights=[])
        seen.append(json.loads(prompt)["food_context"])
        return providers.Plan(intent="clarify")

    monkeypatch.setattr(providers, "ask", capture)
    say(app, h, cid, "usual dinner")
    say(app, h, start(app, h), "usual dinner")
    other = user(app)
    say(app, other, start(app, other), "usual dinner")
    assert seen[0]["history"][0] == ["human", "add D0452"]
    assert seen[0]["history"][1][0] == "ai"
    assert seen[1]["history"] == []
    assert seen[1]["preferences"] == [["dinner", "mild"]]
    assert seen[1]["episodes"][0]["summary"].startswith("Declined")
    assert not any(seen[2][key] for key in ("preferences", "episodes", "history"))
    assert "review_ref" not in str(seen) and "confirmation_id" not in str(seen)


def test_erasure_while_learning(app, monkeypatch):
    import asyncio
    import threading

    h = user(app)
    cid = start(app, h)
    started = threading.Event()
    release = threading.Event()
    done = threading.Event()
    original = learning.finish

    def finish(*args):
        original(*args)
        if args[1]["kind"] == "extract":
            done.set()

    monkeypatch.setattr(learning, "finish", finish)

    async def delayed(client, name, prompt, *args):
        if not args:
            return providers.Plan(intent="learn")
        if json.loads(prompt)["food_context"]["task"] == "extract":
            started.set()
            await asyncio.to_thread(release.wait, 5)
            return learning.Learning(preferences=[learning.Preference(value="crispy")])
        return learning.Episode(highlights=[])

    monkeypatch.setattr(providers, "ask", delayed)
    say(app, h, cid, "Crispy things are my favourite")
    assert started.wait(3)
    assert app.delete("/api/memory?confirmed=true", headers=h).is_success
    release.set()
    assert done.wait(3)
    assert app.get("/api/memory", headers=h).json()["facts"] == []


def test_order_learning_requires_two_fulfilled_receipts(app, monkeypatch):
    h = user(app)
    cid = start(app, h)
    pool = app.app.state.pool

    def purchase():
        say(app, h, cid, "add D0452")
        say(app, h, cid, "preview")
        return say(app, h, cid, "yes")

    first = purchase()
    second = purchase()
    ids = [first["receipt"]["order_id"], second["receipt"]["order_id"]]
    with pool.connection() as db:
        uid = db.execute(
            "select owner_id from twiggy.conversations where id=%s", (cid,)
        ).fetchone()["owner_id"]
        key = (uid, cid, second["turn_id"])
        assert not learning.repeated(db, key, 0)
        for i, oid in enumerate(ids):
            db.execute(
                "update twiggy.orders set placed_at=clock_timestamp()-interval '160 seconds' where id=%s",
                (oid,),
            )
            assert bool(learning.repeated(db, key, 0)) == bool(i)
        assert "Chinese" in learning.repeated(db, key, 0)
        assert not learning.repeated(db, key, 2)
        db.execute(
            "update twiggy.memory_jobs set due_at=clock_timestamp() where owner_id=%s and kind='order'",
            (uid,),
        )

    async def model(*args):
        if args[-1] is learning.Episode:
            return learning.Episode(highlights=[])
        return learning.Learning(
            preferences=[
                learning.Preference(value="Chinese"),
                learning.Preference(value="Healthy"),
            ]
        )

    monkeypatch.setattr(providers, "ask", model)
    app.portal.call(app.app.state.memory_wake.set)
    for _ in range(100):
        facts = app.get("/api/memory", headers=h).json()["facts"]
        if facts:
            break
        time.sleep(0.04)
    assert [f["value"] for f in facts] == ["Chinese"]


def lines(c, h):
    return {
        x["dish_id"]: x["quantity"]
        for x in c.get("/api/cart", headers=h).json()["lines"]
    }


def test_same_again_repeats_every_dish_as_one_change(app):
    h = user(app, 600)
    cid = start(app, h)
    meal = {"D0452": 1, "D0455": 1}
    for dish in meal:
        say(app, h, cid, {"type": "edit", "operation": "add", "dish_id": dish})
    say(app, h, cid, "preview")
    assert say(app, h, cid, "yes")["kind"] == "receipt"

    assert say(app, h, cid, "same again")["kind"] == "cart"
    assert lines(app, h) == meal

    # A repeat over budget changes nothing and says why.
    refused = say(app, h, cid, "same again")
    assert "budget" in refused["text"] and lines(app, h) == meal


def test_stated_portions_survive_the_choice(app):
    h = user(app, 3000)
    cid = start(app, h)
    found = say(app, h, cid, "rice for two")
    dish = found["suggestions"][0]["dish_id"]
    say(app, h, cid, {"type": "edit", "operation": "add", "dish_id": dish})
    assert lines(app, h) == {dish: 2}
    # Portions belong to that request only.
    say(app, h, cid, {"type": "edit", "operation": "add", "dish_id": dish})
    assert lines(app, h) == {dish: 3}


def test_dish_names_are_not_private_details():
    for text in ("add Vada Pav", "one Bhel Puri please", "order from Sweet Kitchen 36"):
        assert providers.local_input(text, {}) is None
    for text in ("my friend is Priya Sharma", "I am Rahul Verma, get me rice"):
        assert providers.local_input(text, {}) == "private"


def test_provider_token_usage():
    assert providers.token_usage(
        {"usage": {"prompt_tokens": 9, "completion_tokens": 4}}
    ) == {"input_tokens": 9, "output_tokens": 4}
    assert providers.token_usage(
        {"usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3, "thoughtsTokenCount": 2}}
    ) == {"input_tokens": 9, "output_tokens": 5}
    assert providers.token_usage({}) == {}


def test_reply_streams_after_the_check(app):
    from backend.genie.__main__ import events

    h = user(app)
    cid = start(app, h)
    body = {"conversation_id": cid, "turn_id": "stream", "message": "menu R019"}
    sse = {**h, "accept": "text/event-stream"}
    frames = list(events(app.post("/api/chat", headers=sse, json=body).iter_lines()))
    deltas = [f["text"] for f in frames if f.get("type") == "text_delta"]
    assert len(deltas) > 1
    assert "".join(deltas) == frames[-1]["text"]
    # The words come after the last tool step, and are not kept as activity.
    kinds = [f.get("type") for f in frames]
    assert kinds.index("text_delta") > max(i for i, k in enumerate(kinds) if k == "tool_finished")
    done = next(f for f in frames if f.get("type") == "tool_finished")
    assert done["summary"]
    assert "text_delta" not in app.get(f"/api/conversations/{cid}/activity", headers=h).text
    # A plain JSON client, and a repeated turn, get the same reply in one piece.
    assert app.post("/api/chat", headers=h, json=body).json() == frames[-1]
    repeat = list(events(app.post("/api/chat", headers=sse, json=body).iter_lines()))
    assert repeat == [frames[-1]]
