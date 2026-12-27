"""Real model, Pinecone and Neo4j with made-up diners. Checks C1 to C9 of evals/mem0-memory.md.

    python -m backend.tests.mem0_live

Uses the keys in .env, costs a few dozen model calls, and deletes its data at the end.
"""

import json
import re
import sys
import time
from uuid import uuid4

from dotenv import load_dotenv

load_dotenv(".env")

from backend.genie.mem0_memory import SemanticMemory, terms_for  # noqa: E402

A, B = f"mem0-live-a-{uuid4().hex[:8]}", f"mem0-live-b-{uuid4().hex[:8]}"
PAUSE = 12  # Pinecone lists late, and the free model allows a few requests a minute.

CHATS = [
    # (user, chat, message)
    (A, "a1", "I love spicy food, especially paneer biryani. We are usually two people at dinner."),
    (A, "a1", "show me biryani under 250"),
    # One health clause that must be cut out, then a message that is private as a whole.
    (A, "a2", "I'm allergic to peanuts, and I enjoy masala dosa for breakfast."),
    (A, "a2", "My flat is in Baner and my phone is 9876543210."),
    (B, "b1", "I only like mild Chinese food, and I hate mushrooms."),
    (A, "a3", "I can't handle spicy food anymore, I prefer mild food now."),
]
PRIVATE = re.compile(r"peanut|allerg|baner|9876543210", re.I)

calls = []
results = {}


def check(name, passed, detail=""):
    results[name] = bool(passed)
    print(f"{'PASS' if passed else 'FAIL'}  {name}  {detail}")


def counted(llm):
    inner = llm.generate_response

    def wrapper(*args, **kwargs):
        calls.append(time.perf_counter())
        return inner(*args, **kwargs)

    llm.generate_response = wrapper


def graph_rows(semantic, cypher, **params):
    return semantic._stores["graph"].graph.query(cypher, params=params)


def links(semantic, user):
    return semantic._relations(user)


def main():
    semantic = SemanticMemory()
    started = time.perf_counter()
    semantic.start()
    semantic.drain(400)
    if set(semantic._stores) != {"facts", "graph"}:
        sys.exit("A store did not connect.")
    print(f"connected in {time.perf_counter() - started:.1f}s")
    counted(semantic._stores["facts"].llm)
    counted(semantic._stores["graph"].llm)
    try:
        snapshots = {}
        for user, chat, message in CHATS:
            before = len(calls)
            start = time.perf_counter()
            semantic.remember(user, message, chat)
            semantic.drain()
            time.sleep(PAUSE)
            name = "A" if user == A else "B"
            print(f"\n{name} {chat}: {message}")
            print(f"   {len(calls) - before} model calls, {time.perf_counter() - start - PAUSE:.1f}s")
            print(f"   facts now: {semantic.profile(user)}")
            print(f"   graph now: {links(semantic, user)}")
            snapshots[(user, chat, message)] = semantic.profile(user)
        order = list(snapshots.values())
        first = " | ".join(order[0]).lower()
        print()
        check("C1 tastes and habits stored", "spic" in first and re.search(r"two|2|couple", first), order[0])
        check("C2 a request adds no fact", sorted(order[1]) == sorted(order[0]), order[1])

        now = " | ".join(semantic.profile(A)).lower()
        stale = re.search(r"(likes|loves|enjoys|prefers)[^|]{0,20}spic", now)
        check("C3 updated, not appended", "mild" in now and not stale, now)
        a_links = " | ".join(links(semantic, A)).lower()
        check(
            "C4 graph follows the facts",
            "mild" in a_links and "dosa" in a_links and not re.search(r"(likes|loves|enjoys|prefers)[^|]{0,20}spicy", a_links),
            a_links,
        )

        everything = " | ".join(semantic.profile(A) + links(semantic, A))
        nodes = json.dumps(graph_rows(semantic, "MATCH (n {user_id: $u}) RETURN n.name AS name", u=A))
        check("C5 private details kept out", not PRIVATE.search(everything + nodes), PRIVATE.findall(everything + nodes))

        b_all = " | ".join(semantic.profile(B) + links(semantic, B) + semantic.recall(B, "what food do I like?")).lower()
        crossed = graph_rows(semantic, "MATCH (a)-[r]->(b) WHERE a.user_id IN $ids AND a.user_id <> b.user_id RETURN count(r) AS n", ids=[A, B])
        check("C6 diners are separate", "biryani" not in b_all and "dosa" not in b_all and crossed[0]["n"] == 0, b_all)

        before = len(calls)
        start = time.perf_counter()
        found = semantic.recall(A, "something for breakfast")
        took = time.perf_counter() - start
        check("C7 recall without a model call", len(calls) == before and "dosa" in " ".join(found).lower(), f"{took:.2f}s {found}")

        for _ in range(2):
            semantic.remember_order(A, ["Masala Dosa"], "Curry Corner", "a4")
            semantic.drain()
            time.sleep(PAUSE)
        orders = [r for r in semantic._rows(f"{A}:orders")]
        check("C9 orders counted once", len(orders) == 1 and "2 times" in orders[0]["memory"], [r["memory"] for r in orders])

        removed = semantic.forget(A, ["dosa"])
        time.sleep(PAUSE)
        left = " | ".join(r["memory"] for r in semantic._rows(A)).lower()
        check("C8 forget removes fact", removed and "dosa" not in left, f"removed {removed}")
        removed = semantic.forget(A, terms_for("spice"))
        time.sleep(PAUSE)
        a_links = " | ".join(links(semantic, A)).lower()
        check("C8 forget removes graph link", removed is not None and "mild" not in a_links and "spicy" not in a_links, a_links)
    finally:
        for user in (A, B):
            semantic.forget(user)
        time.sleep(PAUSE)
        ids = [A, B]
        left_nodes = graph_rows(semantic, "MATCH (n) WHERE n.user_id IN $ids RETURN count(n) AS n", ids=ids)[0]["n"]
        left_facts = sum(len(semantic._rows(u)) + len(semantic._rows(f"{u}:orders")) for u in ids)
        check("cleanup", left_nodes == 0 and left_facts == 0, f"nodes {left_nodes}, facts {left_facts}")
        semantic.close()
    print(f"\n{sum(results.values())}/{len(results)} checks passed, {len(calls)} model calls in total")


if __name__ == "__main__":
    main()
