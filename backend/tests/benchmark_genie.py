"""Explicit live benchmark, requires disposable Postgres and synthetic profiles."""

import math
import statistics
import time
from uuid import uuid4

CASES = [
    ("Something nice", "clarify"),
    ("Find spicy rice under 300", "suggestions"),
    ("new search", "clarify"),
    ("menu R019", "suggestions"),
    ("Could you put one D0452 in my basket?", "cart"),
    ("What's in my basket right now?", "cart"),
    ("Let's double that portion", "budget"),
    ("no", "declined"),
    ("preview", "preview"),
    ("no", "declined"),
    ("I usually prefer mild food for dinner", "memory"),
    ("What have you learned about my tastes?", "memory"),
    ("What did I decide last time?", "history"),
    ("What did I get in my most recent order?", "history"),
]


def test_benchmark(client, monkeypatch):
    monkeypatch.setenv("ENABLE_GENIE", "true")
    token = client.post(
        "/api/eval/token",
        json={
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
            "budget": 500,
        },
    ).json()["token"]
    h = {"Authorization": "Bearer " + token}
    client.put("/api/memory", headers=h, json={"enabled": True}).raise_for_status()
    cid = client.post("/api/conversations", headers=h, json={}).json()[
        "conversation_id"
    ]
    cursor = 0
    matches = 0
    durations = []
    for i, (message, want) in enumerate(CASES):
        if i == 11:
            time.sleep(4)
            cid = client.post("/api/conversations", headers=h, json={}).json()[
                "conversation_id"
            ]
        start = time.perf_counter()
        out = (
            client.post(
                "/api/chat",
                headers=h,
                json={
                    "conversation_id": cid,
                    "turn_id": uuid4().hex,
                    "message": message,
                },
            )
            .raise_for_status()
            .json()
        )
        elapsed = round((time.perf_counter() - start) * 1000)
        trace = client.get(
            f"/api/conversations/{cid}/activity?after={cursor}", headers=h
        ).json()
        if trace:
            cursor = trace[-1]["trace_seq"]
        ok = out["kind"] == want
        if i == 4:
            ok = ok and [x["dish_id"] for x in out["cart"]["lines"]] == ["D0452"]
        if i == 11:
            ok = ok and "mild" in str(out.get("preferences"))
        if i == 12:
            ok = ok and bool(out.get("episodes"))
        matches += int(ok)
        durations.append(elapsed)
        print(
            "CASE",
            i,
            int(ok),
            out["kind"],
            elapsed,
            [
                (
                    e.get("provider") or e.get("tool") or e["type"],
                    e.get("duration_ms"),
                    e.get("outcome"),
                )
                for e in trace
                if e["type"] in ("model", "tool_finished", "greeting", "retrieval")
            ],
            flush=True,
        )
    print(
        "Matched",
        matches,
        "of",
        len(CASES),
        "median ms",
        statistics.median(durations),
        "nearest-rank p95 ms",
        sorted(durations)[math.ceil(0.95 * len(durations)) - 1],
    )
    for chat in client.get("/api/conversations", headers=h).json():
        activity = client.get(
            f"/api/conversations/{chat['conversation_id']}/activity?limit=100",
            headers=h,
        ).json()
        print(
            "LEARNING",
            [
                (e["job"], e["duration_ms"], e["outcome"])
                for e in activity
                if e["type"] == "learning"
            ],
        )
    print(
        "FACTS",
        [
            (f["attribute"], f["value"])
            for f in client.get("/api/memory", headers=h).json()["facts"]
        ],
    )
    assert not client.get("/api/orders", headers=h).json().get("items")
