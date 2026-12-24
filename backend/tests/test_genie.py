from uuid import uuid4

import pytest

from backend.genie import memory, providers


@pytest.fixture
def app(client, monkeypatch):
    monkeypatch.setenv("ENABLE_GENIE", "true")
    monkeypatch.setenv("GENIE_PROVIDERS", "")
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
    assert ask("make it two")["kind"] == "budget"
    assert ask("yes")["cart"]["lines"][0]["quantity"] == 2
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

    ask("remember spicy rice")
    assert not read()["facts"]
    app.put("/api/memory", headers=h, json={"enabled": True})
    ask("remember spicy rice for dinner")
    ask("remember mild for dinner")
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

    async def fake(client, name, prompt):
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

    async def delayed(*args):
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


def test_vector_failure():
    from contextlib import nullcontext

    from psycopg import OperationalError

    class OfflineVector:
        def transaction(self):
            return nullcontext()

        def execute(self, query, args=None):
            if "operator(" in query:
                raise OperationalError()
            return self

        def fetchone(self):
            return True

        def fetchall(self):
            return [
                {"value": v, "scope": "any", "attribute": "food"}
                for v in ["rice", "paneer"]
            ]

    assert [f["value"] for f in memory.recall(OfflineVector(), uuid4(), "rice")] == [
        "rice"
    ]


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
    assert frames[-1]["kind"] == "preview"
    assert "confirmation_id" not in result.text
    assert say(app, h, cid, "yes?")["kind"] != "receipt"
    assert say(app, h, cid, "yes")["kind"] == "clarify"
