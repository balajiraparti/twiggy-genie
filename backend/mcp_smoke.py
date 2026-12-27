"""Exercise the running API through the official client. Creates a simulated order."""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

NAMES = {
    "get_profile",
    "save_profile",
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
    "get_order_history",
}


@asynccontextmanager
async def diner(origin, **overrides):
    profile = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)
    profile.update(overrides)
    async with httpx.AsyncClient(base_url=origin, timeout=30, trust_env=False) as http:
        token = (
            (await http.post("/api/eval/token", json=profile))
            .raise_for_status()
            .json()["token"]
        )
        http.headers["Authorization"] = "Bearer " + token
        async with streamable_http_client(origin + "/mcp", http_client=http) as (
            read,
            write,
            _,
        ):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                assert {t.name for t in tools} == NAMES and len(tools) == 11
                assert all(
                    t.inputSchema["type"] == "object" and t.outputSchema for t in tools
                )
                yield session, http


async def call(session, name, expected=None, **args):
    result = await session.call_tool(name, arguments=args)
    payload = result.structuredContent
    assert isinstance(payload, dict), f"{name}: missing object result"
    assert json.loads(result.content[0].text) == payload
    if expected:
        assert result.isError and payload["code"] == expected, name
    else:
        assert not result.isError, f"{name}: {payload.get('code')}"
    return payload


async def smoke(origin):
    async with (
        diner(origin) as (alice, http),
        diner(origin, allergens=["soy"]) as (bob, _),
    ):
        criteria = dict(
            cuisine="Chinese",
            max_price=300,
            min_rating=4,
            veg_only=True,
            max_eta_minutes=60,
        )
        results, blocked = await asyncio.gather(
            call(alice, "search_restaurants", **criteria),
            call(bob, "search_restaurants", **criteria),
        )
        assert (
            "R019" in [r["restaurant_id"] for r in results["items"]]
            and not blocked["items"]
        )
        menu = await call(alice, "get_menu", restaurant_id="R019")
        assert any(d["dish_id"] == "D0452" for d in menu["dishes"]["items"])
        assert not (await call(bob, "get_menu", restaurant_id="R019"))["dishes"][
            "items"
        ]
        await call(bob, "add_to_cart", "ALLERGEN_CONFLICT", dish_id="D0452")
        edit = dict(dish_id="D0452", quantity=1, request_id="first", expected_version=0)
        added = await call(alice, "add_to_cart", **edit)
        assert added == await call(alice, "add_to_cart", **edit)
        rest = (await http.get("/api/cart")).raise_for_status().json()
        assert rest == await call(alice, "view_cart") and rest["total"] == 286
        assert (await call(bob, "view_cart"))["total"] == 0
        print(
            "Two users, menus, allergen block and shared REST cart verified"
        )
        preview = await call(
            alice,
            "preview_order",
            expected_version=rest["version"],
            request_id="review",
        )
        assert preview["total"] == 286 and preview["stage"] == "FIRST"
        approved = dict(
            confirmation_id=preview["confirmation_id"], request_id="purchase"
        )
        await call(bob, "place_order", "INVALID_CONFIRMATION", **approved)
        receipt = await call(alice, "place_order", **approved)
        assert receipt["simulated"] and receipt["status"] == "PLACED"
        assert (await call(alice, "place_order", **approved))["order_id"] == receipt[
            "order_id"
        ]
        oid = receipt["order_id"]
        assert (await call(alice, "track_order", order_id=oid))["can_cancel"]
        await call(bob, "cancel_order", "NOT_FOUND", order_id=oid)
        assert (await call(alice, "cancel_order", order_id=oid, request_id="cancel"))[
            "status"
        ] == "CANCELLED"
        assert (await http.get("/api/orders/" + oid)).raise_for_status().json()[
            "status"
        ] == "CANCELLED"
        assert len((await http.get("/api/orders")).json()["items"]) == 1
        print(
            "Preview, single simulated receipt, tracking, ownership and cancellation verified"
        )


if __name__ == "__main__":
    asyncio.run(smoke("http://127.0.0.1:8000"))
