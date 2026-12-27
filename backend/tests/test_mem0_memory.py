"""Mem0 semantic memory with the stores and the models faked. tests/mem0_live.py uses the real ones."""

import asyncio
import itertools
import time

import pytest

from backend.genie import mem0_memory, providers
from backend.genie.mem0_memory import SemanticMemory, clean_message, safe_fact, terms_for

from test_chat_memory import chat, script, wait_for
from test_genie import app, user  # noqa: F401 - shared fixture


class FakeFacts:
    """Stands in for mem0.Memory. `replies` scripts what Mem0's own model decides per message."""

    def __init__(self):
        self.rows = {}  # id -> (bucket, row)
        self.replies = []
        self.messages = []
        self._ids = itertools.count(1)

    def add(self, text, user_id, metadata=None, infer=True):
        if infer:
            self.messages.append(text)
            events = self.replies.pop(0) if self.replies else []
        else:
            events = [("ADD", text)]
        out = []
        for event, value in events:
            if event == "DELETE":
                key = self.find(user_id, value)
                self.rows.pop(key)
            elif event == "UPDATE":
                old, value = value
                key = self.find(user_id, old)
                self.rows[key] = (user_id, {"id": key, "memory": value, "metadata": metadata})
            else:
                key = str(next(self._ids))
                self.rows[key] = (user_id, {"id": key, "memory": value, "metadata": metadata})
            out.append({"id": key, "memory": value, "event": event})
        return {"results": out}

    def find(self, bucket, text):
        return next(k for k, (b, row) in self.rows.items() if b == bucket and row["memory"] == text)

    def get_all(self, user_id, limit=100):
        return {"results": [row for b, row in self.rows.values() if b == user_id][:limit]}

    def search(self, query, user_id, limit=5):
        return {"results": self.get_all(user_id)["results"][:limit]}

    def delete(self, key):
        self.rows.pop(key, None)

    def texts(self, bucket):
        return [row["memory"] for row in self.get_all(str(bucket))["results"]]


class FakeGraph:
    def __init__(self):
        self.added = []  # (user, text)
        self.pruned = []  # (user, texts the graph may keep)
        self.cleared = []
        self.links = {}
        self.graph = self

    def add(self, text, filters):
        self.added.append((filters["user_id"], text))

    def get_all(self, filters, limit=100):
        return self.links.get(filters["user_id"], [])

    def query(self, cypher, params):
        self.pruned.append((params["user"], params["texts"]))

    def delete_all(self, filters):
        self.cleared.append(filters["user_id"])


@pytest.fixture
def stores(monkeypatch):
    monkeypatch.setenv("NEO4J_URI", "neo4j+s://fake")
    facts, graph = FakeFacts(), FakeGraph()
    semantic = SemanticMemory(lambda: facts, lambda: graph)
    semantic.start()
    semantic.drain()
    yield semantic, facts, graph
    semantic.close()


def learn(semantic, facts, owner, message, *events, chat_id="c1", **kwargs):
    facts.replies.append(list(events))
    semantic.remember(owner, message, chat_id, **kwargs)
    semantic.drain()


def test_switch_is_off_by_default(monkeypatch):
    monkeypatch.delenv("MEM0_ENABLED", raising=False)
    assert mem0_memory.get() is None


def test_health_and_private_text_never_reach_mem0():
    assert clean_message("I'm allergic to peanuts and I love spicy food") == "I love spicy food"
    assert clean_message("I have diabetes. I like dosa") == "I like dosa"
    assert clean_message("my address is flat no. 4, Baner road") == ""
    assert clean_message("call me on 9876543210") == ""
    assert clean_message("I usually order dinner for two") == "I usually order dinner for two"


@pytest.mark.parametrize(
    "fact",
    ["Is allergic to peanuts", "Lives in Baner", "Has a budget of 300 rupees", "Is vegetarian", "Email is a@b.com"],
)
def test_unsafe_facts_are_refused(fact):
    assert not safe_fact(fact)


def test_an_unsafe_fact_the_model_returns_is_deleted_and_kept_out_of_the_graph(stores):
    semantic, facts, graph = stores
    learn(semantic, facts, "a", "I like dosa", ("ADD", "Likes dosa"), ("ADD", "Lives in Baner"))
    assert facts.texts("a") == ["Likes dosa"]
    assert graph.added == [("a", "About me: Likes dosa")]


def test_an_update_replaces_the_fact_and_prunes_the_graph(stores):
    semantic, facts, graph = stores
    learn(semantic, facts, "a", "I like spicy food", ("ADD", "Likes spicy food"))
    learn(
        semantic, facts, "a", "I prefer mild food now",
        ("DELETE", "Likes spicy food"), ("ADD", "Prefers mild food"),
    )
    assert facts.texts("a") == ["Prefers mild food"]
    assert graph.pruned[-1] == ("a", ["prefers mild food"])


def test_each_diner_has_a_separate_bucket(stores):
    semantic, facts, graph = stores
    learn(semantic, facts, "a", "I like dosa", ("ADD", "Likes dosa"))
    learn(semantic, facts, "b", "I like noodles", ("ADD", "Likes noodles"))
    graph.links["a"] = [{"source": "a", "relationship": "LIKES", "target": "masala_dosa"}]
    assert semantic.recall("a", "dosa") == ["Likes dosa", "diner likes masala dosa"]
    assert semantic.recall("b", "noodles") == ["Likes noodles"]


@pytest.mark.parametrize("self_node", ["a", "user_id:_a"])
def test_the_diners_own_node_reads_as_the_diner(stores, self_node):
    semantic, _, graph = stores
    graph.links["a"] = [{"source": self_node, "relationship": "likes", "target": "dosa"}]
    assert semantic._relations("a") == ["diner likes dosa"]


def test_repeat_orders_update_one_record(stores):
    semantic, facts, graph = stores
    for _ in range(2):
        semantic.remember_order("a", ["Paneer Biryani"], "Curry Corner", "c1")
        semantic.drain()
    assert facts.texts("a:orders") == ["Ordered Paneer Biryani from Curry Corner (2 times)"]
    assert graph.added == [("a", "About me: ordered Paneer Biryani from Curry Corner")]


def test_forgetting_one_taste_keeps_the_rest_and_the_orders(stores):
    semantic, facts, graph = stores
    learn(semantic, facts, "a", "I like spicy food and dosa", ("ADD", "Likes spicy food"), ("ADD", "Likes dosa"))
    semantic.remember_order("a", ["Spicy Noodles"], "Wok", "c1")
    assert semantic.forget("a", terms_for("spice")) == ["Likes spicy food"]
    assert facts.texts("a") == ["Likes dosa"]
    assert facts.texts("a:orders")
    assert set(graph.pruned[-1][1]) == {"likes dosa", "ordered spicy noodles from wok"}


def test_forgetting_one_chat_and_everything(stores):
    semantic, facts, graph = stores
    learn(semantic, facts, "a", "I like dosa", ("ADD", "Likes dosa"), chat_id="c1")
    learn(semantic, facts, "a", "I like idli", ("ADD", "Likes idli"), chat_id="c2")
    learn(semantic, facts, "b", "I like dosa", ("ADD", "Likes dosa"))
    assert semantic.forget("a", conversation_id="c1") == ["Likes dosa"]
    assert facts.texts("a") == ["Likes idli"]
    assert semantic.forget("a") == []
    assert facts.texts("a") == [] and graph.cleared == ["a"]
    assert facts.texts("b") == ["Likes dosa"]


def test_nothing_is_saved_once_memory_is_erased_or_switched_off(stores):
    semantic, facts, _ = stores
    learn(semantic, facts, "a", "I like dosa", ("ADD", "Likes dosa"), still_current=lambda: False)
    assert facts.messages == [] and facts.texts("a") == []


def test_a_broken_store_stays_quiet(monkeypatch):
    monkeypatch.setenv("NEO4J_URI", "neo4j+s://fake")

    def down():
        raise ConnectionError("paused")

    semantic = SemanticMemory(down, down)
    semantic.start()
    semantic.remember("a", "I like dosa", "c1")
    semantic.remember_order("a", ["Dosa"], "Wok", "c1")
    semantic.drain()
    assert semantic.recall("a", "dosa") == [] and semantic.profile("a") == []
    assert semantic.forget("a") is None
    assert semantic.forget("a", ["dosa"]) is None
    semantic.close()


def test_without_the_graph_facts_still_work_but_erase_reports_it(monkeypatch):
    monkeypatch.setenv("NEO4J_URI", "neo4j+s://fake")
    facts = FakeFacts()

    def down():
        raise ConnectionError("paused")

    semantic = SemanticMemory(lambda: facts, down)
    semantic.start()
    learn(semantic, facts, "a", "I like dosa", ("ADD", "Likes dosa"))
    assert semantic.recall("a", "dosa") == ["Likes dosa"]
    assert semantic.forget("a") is None
    assert facts.texts("a") == []  # The facts are gone even though the graph could not be reached.
    semantic.close()


def test_a_slow_store_does_not_hold_up_a_reply(monkeypatch, stores):
    semantic = stores[0]
    monkeypatch.setattr(mem0_memory, "RECALL_SECONDS", 0.1)
    started = time.perf_counter()
    assert asyncio.run(semantic.read(lambda: time.sleep(1) or ["late"])) == []
    assert time.perf_counter() - started < 0.9


def test_chat_learns_recalls_and_erases(app, monkeypatch, stores):  # noqa: F811
    """The real graph, worker and SQL, with Mem0 switched on over fake stores."""
    semantic, facts, graph = stores
    monkeypatch.setenv("MEM0_ENABLED", "true")
    monkeypatch.setattr(mem0_memory, "_instance", semantic)
    seen = script(monkeypatch)
    scripted = providers.ask

    async def asks_memory(client, name, prompt, *args):
        if not args and "what do you remember" in prompt:
            return providers.Plan(intent="preferences")
        return await scripted(client, name, prompt, *args)

    monkeypatch.setattr(providers, "ask", asks_memory)
    h = user(app)

    facts.replies.append([("ADD", "Usually orders dinner for two")])
    chat(app, h, "rice please, we are usually two at dinner")
    wait_for(lambda: facts.rows)
    assert facts.messages == ["rice please, we are usually two at dinner"]
    semantic.drain()

    chat(app, h, "rice again")
    assert seen["about_diner"][-1] == ["Usually orders dinner for two"]

    reply = app.post("/api/chat", headers=h, json=body(app, h, "what do you remember about me?")).text
    assert "Usually orders dinner for two" in reply

    assert app.delete("/api/memory?confirmed=true", headers=h).status_code == 200
    assert not facts.rows and graph.cleared


def test_chat_sends_nothing_when_the_diner_switched_memory_off(app, monkeypatch, stores):  # noqa: F811
    semantic, facts, _ = stores
    monkeypatch.setenv("MEM0_ENABLED", "true")
    monkeypatch.setattr(mem0_memory, "_instance", semantic)
    seen = script(monkeypatch)
    h = user(app)
    assert app.put("/api/memory", headers=h, json={"enabled": False}).status_code == 200
    chat(app, h, "rice please, we are usually two at dinner")
    time.sleep(6)  # one worker cycle
    semantic.drain()
    assert "rice please, we are usually two at dinner" not in facts.messages
    assert seen["about_diner"][-1] is None


def body(c, headers, message):
    from uuid import uuid4

    cid = c.post("/api/conversations", headers=headers, json={"request_id": uuid4().hex}).json()[
        "conversation_id"
    ]
    return {"conversation_id": cid, "turn_id": uuid4().hex, "message": message}


def test_model_calls_have_a_time_limit_and_are_retried(monkeypatch):
    pytest.importorskip("google.genai")
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-real-key")
    monkeypatch.delenv("GOOGLE_API_KEY_BACKUP", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY_BACKUP", raising=False)
    store = mem0_memory._bounded(type("Store", (), {"llm": type("LLM", (), {})()})())
    options = store.llm.client._api_client._http_options
    assert options.timeout == mem0_memory.MODEL_TIMEOUT_MS
    assert options.retry_options.attempts == mem0_memory.MODEL_ATTEMPTS


def test_the_backup_key_takes_over_only_when_the_main_key_is_refused(monkeypatch):
    genai = pytest.importorskip("google.genai")
    errors = pytest.importorskip("google.genai.errors")
    monkeypatch.setenv("GOOGLE_API_KEY", "main")
    monkeypatch.delenv("GOOGLE_API_KEY_BACKUP", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY_BACKUP", "spare")
    used, refusal = [], [429]

    class Client:
        def __init__(self, api_key, http_options):
            self.key, self.models = api_key, self

        def generate_content(self, **request):
            used.append(self.key)
            if self.key == "main":
                raise errors.APIError(refusal[0], {})
            return "answer"

    monkeypatch.setattr(genai, "Client", Client)
    store = mem0_memory._bounded(type("Store", (), {"llm": type("LLM", (), {})()})())
    assert store.llm.client.models.generate_content(model="m") == "answer"
    assert used == ["main", "spare"]
    refusal[0] = 500
    with pytest.raises(errors.APIError):
        store.llm.client.models.generate_content(model="m")
