"""Taste capture from any message, and summaries of chats the diner has left. Models are scripted."""

import asyncio
import json
import time
from uuid import uuid4

from backend.genie import learning, providers, threads

from test_genie import app, user  # noqa: F401 - shared fixture


def script(monkeypatch, *, summary="The diner asked for spicy food."):
    seen = {"tasks": [], "past_chats": [], "about_diner": [], "preferences": []}

    async def model(client, name, prompt, *args):
        data = json.loads(prompt)
        if args:
            task = data["food_context"]["task"]
            seen["tasks"].append((task, data["request"]))
            if task == "summary":
                return threads.ThreadSummary(summary=summary)
            if task == "extract":
                found = "spicy" in data["request"]
                return learning.Learning(
                    preferences=[learning.Preference(value="spicy")] if found else []
                )
            return learning.Episode(highlights=[])
        seen["past_chats"].append(data["food_context"].get("past_chats"))
        seen["about_diner"].append(data["food_context"].get("about_diner"))
        seen["preferences"].append(data["food_context"].get("preferences"))
        # The planner sees a search and raises no preference signal.
        return providers.Plan(intent="search", query="rice")

    monkeypatch.setattr(providers, "ask", model)
    return seen


def chat(c, headers, message):
    cid = c.post("/api/conversations", headers=headers, json={"request_id": uuid4().hex}).json()[
        "conversation_id"
    ]
    body = {"conversation_id": cid, "turn_id": uuid4().hex, "message": message}
    assert c.post("/api/chat", headers=headers, json=body).status_code == 200
    return cid


def wait_for(read):
    for _ in range(100):
        value = read()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError("background memory work did not finish")


def test_every_message_is_read_and_left_chats_are_summarized(app, monkeypatch):  # noqa: F811
    seen = script(monkeypatch)
    h = user(app)
    memory = lambda: app.get("/api/memory", headers=h).json()  # noqa: E731
    chats = lambda: app.get("/api/memory/chats", headers=h).json()  # noqa: E731

    first = chat(app, h, "rice please, I love spicy things")
    wait_for(lambda: memory()["facts"])
    assert ("extract", "rice please, I love spicy things") in seen["tasks"]

    chat(app, h, "rice again")  # leaving the first chat
    saved = wait_for(chats)
    assert saved[-1]["conversation_id"] == first
    assert saved[-1]["summary"] == "The diner asked for spicy food."

    chat(app, h, "rice once more")
    assert seen["past_chats"][-1] == ["The diner asked for spicy food."]

    assert app.delete("/api/memory?confirmed=true", headers=h).status_code == 200
    time.sleep(6)  # one worker cycle
    assert chats() == []


def test_a_summary_with_contact_details_or_new_prices_is_not_kept():
    lines = [["diner", "rice"], ["assistant", "Lemon Rice is ₹180."]]
    assert threads.acceptable("The diner looked at Lemon Rice for ₹180.", lines)
    assert not threads.acceptable("The diner paid ₹999.", lines)
    assert not threads.acceptable("Write to someone@example.com.", lines)


def test_a_bare_list_from_the_model_is_read():
    assert len(learning.Learning.model_validate({"preferences": [{"value": "a"}] * 4}).preferences) == 3


def test_gemini_list_answers_are_wrapped(monkeypatch):
    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            text = json.dumps([{"value": "spicy", "category": "spice"}])
            return {"candidates": [{"content": {"parts": [{"text": text}]}}]}

    class Client:
        async def post(self, *args, **kwargs):
            return Reply()

    monkeypatch.setenv("GOOGLE_API_KEY", "test")
    out = asyncio.run(
        providers.ask(Client(), "gemini", "{}", learning.INSTRUCTIONS, learning.Learning)
    )
    assert [p.value for p in out.preferences] == ["spicy"]


def test_a_general_correction_replaces_the_same_taste_kept_for_one_meal(app, monkeypatch):  # noqa: F811
    seen = script(monkeypatch)
    scripted = providers.ask
    heard = {
        "spicy at dinner please": [learning.Preference(scope="dinner", value="spicy"),
                                   learning.Preference(scope="dinner", value="paneer")],
        "no more spicy food for me": [learning.Preference(value="spicy", polarity="dislike")],
        "mild for breakfast": [learning.Preference(scope="breakfast", value="mild")],
    }

    async def model(client, name, prompt, *args):
        data = json.loads(prompt)
        if args and data["food_context"]["task"] == "extract":
            return learning.Learning(preferences=heard.get(data["request"], []))
        return await scripted(client, name, prompt, *args)

    monkeypatch.setattr(providers, "ask", model)
    h = user(app)
    tastes = lambda: {  # noqa: E731
        (f["scope"], f["value"], f["polarity"])
        for f in app.get("/api/memory", headers=h).json()["facts"]
    }

    chat(app, h, "mild for breakfast")
    wait_for(lambda: ("breakfast", "mild", "like") in tastes())
    chat(app, h, "spicy at dinner please")
    wait_for(lambda: ("dinner", "spicy", "like") in tastes())
    chat(app, h, "no more spicy food for me")
    wait_for(lambda: ("any", "spicy", "dislike") in tastes())
    # The dinner spice note contradicts it. Paneer is another taste, and mild breakfasts agree.
    assert tastes() == {
        ("any", "spicy", "dislike"),
        ("dinner", "paneer", "like"),
        ("breakfast", "mild", "like"),
    }
    # The planner reads the store copy, so it must be gone from there too.
    chat(app, h, "rice for dinner")
    assert seen["preferences"][-1] is not None
    assert ["dinner", "spicy"] not in seen["preferences"][-1]


def test_a_saved_dislike_does_not_read_as_a_like():
    from backend.genie.graph import saved_tastes

    rows = [{"value": "spicy", "polarity": "dislike"}, {"value": "idli", "polarity": "like"}]
    assert saved_tastes(rows) == ["no spicy", "idli"]
