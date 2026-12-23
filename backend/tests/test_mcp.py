import asyncio
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.common import digest
from backend.db import connect, initialize, seed
from backend.main import app
from backend.mcp_smoke import NAMES, call, diner, smoke

PROFILE = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)
HEADERS = {"Accept": "application/json, text/event-stream"}
LIST = dict(jsonrpc="2.0", id=1, method="tools/list", params={})


@pytest.fixture(scope="module")
def storage(isolated):
    with pytest.MonkeyPatch.context() as env:
        env.setenv("DATABASE_URL", isolated)
        env.setenv("ENABLE_EVAL_TOKENS", "true")
        env.setenv("MCP_RESOURCE", "http://localhost:8000/mcp")
        env.delenv("MCP_EVAL_SCOPES", raising=False)
        with connect() as db:
            initialize(db)
            seed(db)
        yield


@pytest.fixture
def http(storage):
    with TestClient(app, base_url="http://localhost:8000", follow_redirects=False) as c:
        yield c


@pytest.fixture
def headers(http):
    token = http.post("/api/eval/token", json=PROFILE).json()["token"]
    return {**HEADERS, "Authorization": "Bearer " + token}


def test_auth(http, headers):
    token = headers["Authorization"].split()[1]
    for auth in ("", "Basic foo", "Bearer abc", "Bearer " + "a" * 43):
        r = http.post("/mcp", json=LIST, headers={**HEADERS, "Authorization": auth})
        assert (
            r.status_code == 401
            and "resource_metadata" in r.headers["www-authenticate"]
        )
    assert http.get("/mcp").status_code == 401
    assert (
        http.post("/mcp?access_token=invalid", headers=headers, json=LIST).status_code
        == 401
    )
    meta = http.get("/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"] == "http://localhost:8000/mcp"
    assert (
        http.post(
            "/mcp", headers={**headers, "Origin": "https://invalid.example"}, json=LIST
        ).status_code
        == 403
    )
    r = http.post("/mcp", headers=headers, json=LIST)
    assert r.status_code == 200 and not r.history and token not in r.text
    assert set(t["name"] for t in r.json()["result"]["tools"]) == NAMES
    with connect() as db:
        db.execute(
            "update twiggy.accounts set expires_at=clock_timestamp() where token_digest=%s",
            (digest(token),),
        )
    assert http.post("/mcp", headers=headers, json=LIST).status_code == 401


def invoke(http, headers, name, **arguments):
    return http.post(
        "/mcp",
        headers=headers,
        json=dict(
            jsonrpc="2.0",
            id=9,
            method="tools/call",
            params=dict(name=name, arguments=arguments),
        ),
    )


def test_scoped_discovery(http, headers, monkeypatch):
    monkeypatch.setenv("MCP_EVAL_SCOPES", "catalog:read")
    tools = http.post("/mcp", headers=headers, json=LIST).json()["result"]["tools"]
    assert {t["name"] for t in tools} == {"search_restaurants", "get_menu"}
    denied = invoke(http, headers, "add_to_cart", dish_id="D0452")
    assert (
        denied.status_code == 403
        and 'scope="cart:write"' in denied.headers["WWW-Authenticate"]
    )
    assert http.get("/api/cart", headers=headers).json()["lines"] == []


def test_invalid_inputs(http, headers):
    for name, params in [
        ("view_cart", {"owner_id": "private"}),
        ("place_order", {}),
        ("add_to_cart", {"quantity": True, "dish_id": "D0452"}),
        ("other_tool", {}),
        ("search_restaurants", {"limit": 0}),
    ]:
        result = invoke(http, headers, name, **params)
        assert result.json()["result"]["isError"] and "private" not in result.text
    assert http.post("/mcp", headers=headers, json={"invalid": True}).status_code == 400


@pytest.fixture
def origin(storage):
    # Use a real socket so negotiation, request headers and streaming are exercised.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.02)
            yield "http://127.0.0.1:" + str(sock.getsockname()[1])
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


def test_official_client(origin):
    asyncio.run(smoke(origin))


def test_confirmation_and_edits(origin):
    async def run():
        async with diner(origin) as (s, http):
            await call(s, "add_to_cart", dish_id="D0452")
            review = await call(s, "preview_order")
            proposal = await call(
                s, "add_to_cart", "BUDGET_EXCEEDED", dish_id="D0452", quantity=7
            )
            assert (await call(s, "view_cart"))["total"] == 286
            await call(
                s,
                "add_to_cart",
                dish_id="D0452",
                quantity=7,
                offer_id=proposal["offer_id"],
            )
            await call(
                s,
                "place_order",
                "INVALID_CONFIRMATION",
                confirmation_id=review["confirmation_id"],
            )
            first = await call(s, "preview_order")
            second = await call(
                s,
                "place_order",
                confirmation_id=first["confirmation_id"],
                request_id="one",
            )
            assert (
                second["code"] == "SECOND_CONFIRMATION_REQUIRED"
                and second["total"] == 2288
            )
            assert (await http.get("/api/orders")).json()["items"] == []
            await call(
                s,
                "place_order",
                "INVALID_CONFIRMATION",
                confirmation_id=first["confirmation_id"],
            )
            receipt = await call(
                s,
                "place_order",
                confirmation_id=second["confirmation_id"],
                request_id="two",
            )
            assert receipt["total"] == 2288 and receipt["status"] == "PLACED"
            await call(
                s,
                "place_order",
                "INVALID_CONFIRMATION",
                confirmation_id=second["confirmation_id"],
            )
            await call(s, "add_to_cart", dish_id="D0452")
            await call(
                s,
                "add_to_cart",
                operation="swap",
                dish_id="D0452",
                replacement_dish_id="D0455",
            )
            assert (await call(s, "view_cart"))["lines"][0]["dish_id"] == "D0455"
            assert (await call(s, "add_to_cart", operation="clear"))["total"] == 0

    asyncio.run(run())


def test_rest_and_mcp_share_reviews(origin):
    async def run():
        async with diner(origin) as (s, http):
            body = {"dish_id": "D0452", "quantity": 1, "request_id": "from_rest"}
            added = (
                (await http.post("/api/cart/items", json=body))
                .raise_for_status()
                .json()
            )
            assert added == await call(s, "add_to_cart", **body)
            await call(
                s,
                "add_to_cart",
                "VERSION_CONFLICT",
                dish_id="D0452",
                expected_version=0,
            )
            review = (
                (await http.post("/api/orders/preview", json={}))
                .raise_for_status()
                .json()
            )
            key = review["confirmation_id"]
            approved = {"confirmation_id": key, "request_id": "cross_transport"}
            via_mcp, via_rest = await asyncio.gather(
                call(s, "place_order", **approved),
                http.post("/api/orders", json=approved),
            )
            assert via_mcp == via_rest.raise_for_status().json()
            assert len((await http.get("/api/orders")).json()["items"]) == 1
            oid = via_mcp["order_id"]
            with connect() as db:
                db.execute(
                    "update twiggy.orders set placed_at=clock_timestamp()-interval '151 seconds' where id=%s",
                    (oid,),
                )
            delivered = await call(s, "track_order", order_id=oid)
            assert [e["state"] for e in delivered["timeline"]] == [
                "PLACED",
                "ACCEPTED",
                "PREPARING",
                "OUT_FOR_DELIVERY",
                "DELIVERED",
            ]
            await call(s, "cancel_order", "TOO_LATE", order_id=oid)

    asyncio.run(run())


def test_closed_menu_and_pagination(origin):
    async def run():
        with connect() as db:
            place = db.execute(
                "select city,id from twiggy.restaurants where not is_open limit 1"
            ).fetchone()
        async with diner(origin, city=place["city"], diet="nonveg", allergens=[]) as (
            s,
            _,
        ):
            first = await call(s, "get_menu", restaurant_id=place["id"], limit=2)
            assert not first["restaurant"]["is_open"]
            rows = first["dishes"]
            assert rows["has_more"] and not any(d["eligible"] for d in rows["items"])
            second = await call(
                s,
                "get_menu",
                restaurant_id=place["id"],
                cursor=rows["next_cursor"],
                limit=2,
            )
            assert (
                len({x["dish_id"] for x in rows["items"] + second["dishes"]["items"]})
                == 4
            )
            await call(s, "add_to_cart", "CLOSED", dish_id=rows["items"][0]["dish_id"])
            await call(s, "preview_order", "EMPTY_CART")

    asyncio.run(run())
