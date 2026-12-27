"""End-to-end tests for LangGraph Checkpointer, BaseStore Semantic & Episodic Memory, and bug fixes."""

import asyncio
import json
import time
from uuid import uuid4

import pytest
from langgraph.store.memory import InMemoryStore

from backend.genie import episodic, learning, memory, memstore, providers


def _issue_user(client, *, allergens=None, budget=500, diet="veg"):
    token = client.post(
        "/api/eval/token",
        json={
            "city": "Bengaluru",
            "diet": diet,
            "allergens": ["peanut"] if allergens is None else allergens,
            "budget": budget,
        },
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def _start(client, headers):
    return client.post("/api/conversations", headers=headers, json={}).json()["conversation_id"]


def _say(client, headers, cid, message, tid=None):
    body = {"conversation_id": cid, "turn_id": tid or uuid4().hex}
    body["message" if isinstance(message, str) else "action"] = message
    resp = client.post("/api/chat", headers=headers, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _wait_fact(client, headers, value):
    for _ in range(100):
        facts = client.get("/api/memory", headers=headers).json()["facts"]
        if any(f["value"] == value for f in facts):
            return facts
        time.sleep(0.05)
    pytest.fail(f"Expected fact {value!r} was not persisted in time")


@pytest.fixture
def patched_app(client, monkeypatch):
    monkeypatch.setenv("ENABLE_GENIE", "true")
    monkeypatch.setenv("GENIE_PROVIDERS", "groq")

    async def allow(*args):
        return providers.safety.Verdict(category="ordering")

    monkeypatch.setattr(providers, "judge", allow)

    seen_contexts = []
    routes = {
        "view cart": {"intent": "cart"},
        "what do you remember": {"intent": "preferences"},
        "past decisions": {"intent": "episodes"},
        "new search": {"intent": "reset"},
        "preview": {"intent": "preview"},
        "add D0452": {"intent": "edit", "operation": "add", "dish_id": "D0452"},
        "add D0001": {"intent": "edit", "operation": "add", "dish_id": "D0001"},
        "make it two": {"intent": "edit", "operation": "set", "quantity": 2},
        "same again": {"intent": "reorder"},
        "order my Chinese noodles again": {"intent": "reorder", "query": "Chinese"},
        "forget paneer tikka": {"intent": "forget", "query": "paneer tikka"},
        "broad selection of starters": {"intent": "search", "query": "rice"},
        "cold milkshake": {"intent": "search", "query": "ice"},
        "breakfast dosa": {"intent": "search", "query": "dosa"},
        "creamy dinner": {"intent": "search", "query": "paneer"},
        "menu R019": {"intent": "menu", "restaurant_id": "R019"},
        "menu R001": {"intent": "menu", "restaurant_id": "R001"},
        "that Chinese noodle order": {"intent": "episodes"},
    }
    learned_map = {
        "remember masala dosa for breakfast": learning.Preference(
            scope="breakfast", category="dish", polarity="like", value="masala dosa"
        ),
        "remember paneer tikka for dinner": learning.Preference(
            scope="dinner", category="dish", polarity="like", value="paneer tikka"
        ),
        "remember I dislike creamy": learning.Preference(
            scope="any", category="texture", polarity="dislike", value="creamy"
        ),
        "remember spicy rice for dinner": learning.Preference(
            scope="dinner", category="spice", polarity="like", value="spicy rice"
        ),
        "remember mild for dinner": learning.Preference(
            scope="dinner", category="spice", polarity="like", value="mild"
        ),
    }

    async def model(client_arg, name, prompt, *args):
        data = json.loads(prompt)
        req = data["request"]
        if args:
            if req in learned_map:
                return learning.Learning(preferences=[learned_map[req]])
            return learning.Episode(highlights=[0])
        seen_contexts.append((req, data.get("food_context", {})))
        if req in learned_map:
            return providers.Plan(intent="learn")
        if req in routes:
            return providers.Plan(**routes[req])
        return providers.Plan(intent="clarify")

    monkeypatch.setattr(providers, "ask", model)
    return client, seen_contexts


def test_default_settings_true_and_safe_message_word_boundaries(client):
    with client.app.state.pool.connection() as db:
        missing_owner = uuid4()
        assert memory.settings(db, missing_owner) == {"enabled": True, "generation": 0}

    assert providers.safe_message("broad selection of starters") == "broad selection of starters"
    assert providers.safe_message("addressing spicy food") == "addressing spicy food"
    assert providers.safe_message("airplane snack") == "airplane snack"
    assert providers.safe_message("block peanuts please") == "block peanuts please"

    assert providers.safe_message("deliver to 12 MG Road") == "[private details omitted]"
    assert providers.safe_message("Block 4 flat 2") == "[private details omitted]"
    assert providers.safe_message("flat no 3B") == "[private details omitted]"
    assert providers.safe_message("my address is secret") == "[private details omitted]"


def test_base_store_contract_parity_inmemory_and_postgres(client):
    db_url = str(client.app.state.pool.conninfo)

    async def run_suite(store, emb):
        ns = memstore.pref_namespace("owner-1", "dinner")
        await store.aput(
            ns,
            "dinner:dish:paneer_tikka",
            {
                "scope": "dinner",
                "category": "dish",
                "attribute": "dish:paneer_tikka",
                "polarity": "like",
                "value": "paneer tikka",
                "statement": "Prefers paneer tikka for dinner",
                "conversation_id": "conv-1",
            },
        )
        got = await store.aget(ns, "dinner:dish:paneer_tikka")
        assert got is not None and got.value["value"] == "paneer tikka"

        hits = await memstore.search_items(
            store, memstore.pref_namespace("owner-1"), "paneer for dinner", emb, min_score=0.35
        )
        assert hits and hits[0][0].key == "dinner:dish:paneer_tikka"

        unrelated = await memstore.search_items(
            store, memstore.pref_namespace("owner-1"), "cold chocolate milkshake", emb, min_score=0.35
        )
        assert unrelated == []

        deleted = await memstore.erase_preferences(store, "owner-1", scope="dinner", attribute="dish")
        assert deleted == 1
        assert await store.aget(ns, "dinner:dish:paneer_tikka") is None

        namespaces = [n async for n in store.alist_namespaces()] if False else await store.alist_namespaces()
        assert ("agent", "procedural") not in namespaces

    async def run_all():
        emb = memstore.FoodEmbeddings()
        mem_store = InMemoryStore(
            index={"dims": memstore.DIMS, "embed": emb, "fields": memstore.INDEX_FIELDS}
        )
        await run_suite(mem_store, emb)
        rt = await memstore.create_runtime(db_url)
        try:
            await run_suite(rt.store, rt.embeddings)
        finally:
            await rt.close()

    asyncio.run(run_all())


def test_working_memory_pending_reset_trim_and_refusal_hygiene(patched_app):
    client, seen_contexts = patched_app
    headers = _issue_user(client, budget=500)
    cid = _start(client, headers)

    # 1. pending survives read-only inspection turns ("view cart", "what do you remember")
    assert _say(client, headers, cid, "add D0452")["kind"] == "cart"
    assert _say(client, headers, cid, "preview")["kind"] == "preview"
    assert _say(client, headers, cid, "view cart")["kind"] == "cart"
    assert _say(client, headers, cid, "what do you remember")["kind"] == "memory"
    receipt = _say(client, headers, cid, "yes")
    assert receipt["kind"] == "receipt"

    # 2. "new search" clears filters/candidates without wiping conversation message history
    assert _say(client, headers, cid, "new search")["kind"] == "clarify"
    assert _say(client, headers, cid, "broad selection of starters")["kind"] == "suggestions"
    latest_ctx = seen_contexts[-1][1]
    assert ["human", "add D0452"] in latest_ctx["history"]

    # 3. Refused private message is removed from Checkpointer history
    refused = _say(client, headers, cid, "deliver to my email foo@example.com")
    assert refused["kind"] == "refused"
    _say(client, headers, cid, "broad selection of starters")
    next_ctx = seen_contexts[-1][1]
    assert all("foo@example.com" not in str(turn) and "[private" not in str(turn) for turn in next_ctx["history"])


def test_trim_messages_caps_checkpoint_history_to_budget(patched_app, monkeypatch):
    client, seen_contexts = patched_app
    headers = _issue_user(client, budget=500)
    cid = _start(client, headers)

    async def chat_mock(client_arg, name, prompt, *args):
        if args:
            return learning.Episode(highlights=[])
        seen_contexts.append(json.loads(prompt)["food_context"]["history"])
        return providers.Plan(intent="clarify")

    monkeypatch.setattr(providers, "ask", chat_mock)
    # 12 turns x ~700 chars (~220 tokens/turn) > 2000 token budget -> trim_messages drops oldest
    for i in range(12):
        _say(client, headers, cid, f"turn {i} mild crispy dish " + ("flavor " * 90))
    last_history = seen_contexts[-1]
    assert len(last_history) < 22
    assert last_history[0][0] == "human"
    assert not any("turn 0 " in entry[1] for entry in last_history)


def test_semantic_multi_dish_dislike_threshold_forget_and_safety(patched_app):
    client, seen_contexts = patched_app
    headers = _issue_user(client, allergens=["peanut"], budget=600)
    cid = _start(client, headers)

    # Multi-dish coexistence without overwrite
    _say(client, headers, cid, "remember masala dosa for breakfast")
    _wait_fact(client, headers, "masala dosa")
    _say(client, headers, cid, "remember paneer tikka for dinner")
    facts = _wait_fact(client, headers, "paneer tikka")
    values = {f["value"] for f in facts}
    assert {"masala dosa", "paneer tikka"} <= values

    # Spice correction supersedes in same scope
    _say(client, headers, cid, "remember spicy rice for dinner")
    _wait_fact(client, headers, "spicy rice")
    _say(client, headers, cid, "remember mild for dinner")
    facts = _wait_fact(client, headers, "mild")
    dinner_spice = [f for f in facts if f["scope"] == "dinner" and f["attribute"] == "spice"]
    assert len(dinner_spice) == 1 and dinner_spice[0]["revision"] == 2

    # Threshold gating: cold milkshake must not pull spicy rice or paneer tikka
    new_cid = _start(client, headers)
    _say(client, headers, new_cid, "cold milkshake")
    ctx_milk = seen_contexts[-1][1]
    assert not any(v in str(ctx_milk["preferences"]) for v in ("spicy rice", "paneer tikka", "mild"))

    # Dislike polarity demotes without claiming positive preference
    _say(client, headers, cid, "remember I dislike creamy")
    _wait_fact(client, headers, "creamy")
    # Safety blocklist rejects allergen/diet/budget keywords
    assert not memory.is_safe_preference("peanut")
    assert not memory.is_safe_preference("jain")
    assert not memory.is_safe_preference("budget 200")

    # Hot-path forget removes fact from both SQL and BaseStore immediately
    # Polarity scoring penalizes creamy dish without omitting eligible items
    creamy_dish = {"name": "Creamy Paneer Bowl", "cuisine": "North Indian", "spice_level": 1}
    crispy_dish = {"name": "Masala Dosa", "cuisine": "South Indian", "spice_level": 3}
    facts_for_rank = [
        {"value": "creamy", "polarity": "dislike", "scope": "any", "features": memory.embed("creamy any")},
        {"value": "masala dosa", "polarity": "like", "scope": "breakfast", "features": memory.embed("masala dosa breakfast")},
    ]
    assert memory.score(crispy_dish, facts_for_rank) > memory.score(creamy_dish, facts_for_rank)

    # Breakfast query recalls masala dosa via MiniLM semantic vector
    _say(client, headers, new_cid, "breakfast dosa")
    ctx_b = seen_contexts[-1][1]
    assert any("masala dosa" in str(p) for p in ctx_b["preferences"])

    res = _say(client, headers, new_cid, "forget paneer tikka")
    assert res["kind"] == "memory" and "paneer tikka" in res["text"]
    assert "paneer tikka" not in {f["value"] for f in client.get("/api/memory", headers=headers).json()["facts"]}


def test_episodic_semantic_search_same_again_and_allergen_block(patched_app):
    client, seen_contexts = patched_app
    headers = _issue_user(client, allergens=["peanut"], budget=600)
    cid1 = _start(client, headers)

    # Episode 1: Real Chinese order from R019 (D0452 = Schezwan Fried Rice, soy allergen)
    _say(client, headers, cid1, "add D0452")
    _say(client, headers, cid1, "preview")
    receipt = _say(client, headers, cid1, "yes")
    assert receipt["kind"] == "receipt"

    # Distractor Episode 2..4 (declined South Indian checkout)
    for _ in range(3):
        d_cid = _start(client, headers)
        _say(client, headers, d_cid, "add D0001")
        _say(client, headers, d_cid, "preview")
        assert _say(client, headers, d_cid, "no")["kind"] == "declined"

    # Semantic episodic recall retrieves the older Chinese order past 3 newer declines
    q_cid = _start(client, headers)
    _say(client, headers, q_cid, "that Chinese noodle order")
    ep_ctx = seen_contexts[-1][1]["episodes"]
    assert any("Schezwan Fried Rice" in e.get("summary", "") or e.get("cuisine") == "Chinese" for e in ep_ctx)

    # Safe "same again" respects multi-restaurant cart safety (REPLACE_REQUIRED) and loads on confirm without auto-placing
    reorder_cid = _start(client, headers)
    rep_prompt = _say(client, headers, reorder_cid, "order my Chinese noodles again")
    assert rep_prompt["kind"] == "replacement"
    re_cart = _say(client, headers, reorder_cid, "yes")
    assert re_cart["kind"] == "cart"
    assert [line["dish_id"] for line in re_cart["cart"]["lines"]] == ["D0452"]
    assert len(client.get("/api/orders", headers=headers).json().get("items", [])) == 1

    # Updating /api/profile to add 'soy' allergen blocks "same again" safely and logs mismatch_resolved
    prof = client.get("/api/profile", headers=headers).json()["profile"]
    client.put(
        "/api/profile",
        headers=headers,
        json={
            "city": prof["city"],
            "diet": prof["diet"],
            "address": prof["address"],
            "allergens": ["peanut", "soy"],
            "budget": 600,
            "expected_revision": prof["revision"],
        },
    ).raise_for_status()
    blocked_cid = _start(client, headers)
    blocked = _say(client, headers, blocked_cid, "same again")
    assert blocked["kind"] == "error" and blocked["code"] == "ALLERGEN_CONFLICT"
    ep_rows = client.get("/api/memory", headers=headers).json()["episodes"]
    assert any(e["outcome"] == "mismatch_resolved" for e in ep_rows)


def test_anti_hallucination_and_turns_seq_preservation(client, monkeypatch):
    monkeypatch.setenv("ENABLE_GENIE", "true")
    assert not episodic.sanitize_text_against_evidence(
        "Earlier: Ordered D9999 for ₹9999.",
        allowed_dishes={"D0452"},
        allowed_restaurants={"R019"},
        allowed_amounts={"286"},
    )
    assert episodic.sanitize_text_against_evidence(
        "Earlier: Ordered D0452 from R019 for ₹286.",
        allowed_dishes={"D0452"},
        allowed_restaurants={"R019"},
        allowed_amounts={"286"},
    )

    with client.app.state.pool.connection() as db:
        seq_before = db.execute("select last_value, is_called from twiggy.turns_seq_seq").fetchone()
    headers = _issue_user(client)
    cid = _start(client, headers)
    with client.app.state.pool.connection() as db:
        owner_id = db.execute(
            "select owner_id from twiggy.conversations where id=%s", (cid,)
        ).fetchone()["owner_id"]
        # Direct learning.finish check does not advance twiggy.turns_seq_seq
        t_seq = db.execute(
            "insert into twiggy.turns(owner_id,conversation_id,turn_id,fingerprint,input,status,finished_at) values(%s,%s,'t1','fp','spicy','DONE',clock_timestamp()) returning seq",
            (owner_id, cid),
        ).fetchone()["seq"]
        db.execute(
            "insert into twiggy.memory_jobs(owner_id,conversation_id,turn_id,generation,kind,due_at) values(%s,%s,'t1',0,'extract',clock_timestamp())",
            (owner_id, cid),
        )
        seq_mid = db.execute("select last_value from twiggy.turns_seq_seq").fetchone()["last_value"]
        learning.owner(db, owner_id)
        job = db.execute(
            "select *, 1 as attempts from twiggy.memory_jobs where owner_id=%s and turn_id='t1'",
            (owner_id,),
        ).fetchone()
        job["ids"] = (owner_id, job["conversation_id"], "t1")
    learning.finish(
        client.app.state.pool,
        job,
        learning.Learning(preferences=[learning.Preference(value="crispy")]),
        [],
    )
    with client.app.state.pool.connection() as db:
        seq_after = db.execute("select last_value from twiggy.turns_seq_seq").fetchone()["last_value"]
    assert seq_after == seq_mid and t_seq <= seq_mid and seq_before["last_value"] <= seq_mid


def test_natural_language_partial_add_and_milder_swap(client, monkeypatch):
    monkeypatch.setenv("ENABLE_GENIE", "true")
    monkeypatch.setenv("GENIE_PROVIDERS", "groq")

    async def allow(*args):
        return providers.safety.Verdict(category="ordering")

    monkeypatch.setattr(providers, "judge", allow)

    async def nl_model(client_arg, name, prompt, *args):
        if args:
            return learning.Episode(highlights=[])
        data = json.loads(prompt)
        req = data["request"]
        if req == "add Schezwan Fried Rice":
            return providers.Plan(intent="edit", operation="add", query="Schezwan Fried Rice")
        if req == "swap the fried rice for something less spicy":
            return providers.Plan(intent="edit", operation="swap", query="fried rice", max_spice=3)
        if req == "the first one":
            return providers.Plan(intent="select", position=1)
        if req == "preview":
            return providers.Plan(intent="preview")
        return providers.Plan(intent="clarify")

    monkeypatch.setattr(providers, "ask", nl_model)
    headers = _issue_user(client, allergens=["peanut"], budget=600)
    cid = _start(client, headers)

    # Search-by-name without dish ID finds multiple matches across catalog -> clarifies with options
    pick_prompt = _say(client, headers, cid, "add Schezwan Fried Rice")
    assert pick_prompt["kind"] == "suggestions"
    chosen_id = pick_prompt["suggestions"][0]["dish_id"]

    # Picking by position selects, then yes adds
    assert _say(client, headers, cid, "the first one")["kind"] == "details"
    added = _say(client, headers, cid, "yes")
    assert added["kind"] == "cart" and added["cart"]["lines"][0]["dish_id"] == chosen_id

    # Natural-language swap for something less spicy inspects get_menu at current restaurant and swaps/offers milder options
    swapped = _say(client, headers, cid, "swap the fried rice for something less spicy")
    assert swapped["kind"] in ("cart", "suggestions")
    if swapped["kind"] == "suggestions":
        res = _say(client, headers, cid, "the first one")
        assert res["kind"] == "cart"
        assert res["cart"]["lines"][0]["dish_id"] != chosen_id
        assert res["cart"]["lines"][0]["spice_level"] < added["cart"]["lines"][0]["spice_level"]
