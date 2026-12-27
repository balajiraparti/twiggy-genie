"""M1: Supabase sign-up and login, the profile, and one owner for every cart and order."""

import pytest
from fastapi.testclient import TestClient

from backend.db import connect, initialize, seed
from backend.genie import providers
from backend.main import app
from backend.tests.mock_supabase import KEY, MockSupabase

ORIGIN = "http://localhost:8000"


@pytest.fixture
def supabase(isolated, monkeypatch):
    server = MockSupabase()
    for name, value in {
        "DATABASE_URL": isolated,
        "SUPABASE_URL": server.url,
        "SUPABASE_PUBLISHABLE_KEY": KEY,
        "APP_ORIGIN": ORIGIN,
        "MCP_RESOURCE": ORIGIN + "/mcp",
        "SESSION_SECRET": "test-session-secret-0123456789abcdef",
        "ENABLE_GENIE": "true",
        "GENIE_PROVIDERS": "groq",
        "ENABLE_EVAL_TOKENS": "true",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AUTH0_ISSUER", raising=False)
    with connect() as db:
        initialize(db)
        seed(db)

    async def allow(*args):
        return providers.safety.Verdict(category="ordering")

    async def plan(client, name, prompt, *args):
        return None if args else providers.Plan(intent="search", query="dosa")

    monkeypatch.setattr(providers, "judge", allow)
    monkeypatch.setattr(providers, "ask", plan)
    try:
        yield server
    finally:
        server.close()


def csrf(client):
    return {"x-csrf-token": client.get("/api/auth/session").json()["csrf_token"]}


def test_sign_up_log_in_profile_and_ownership(supabase):
    with TestClient(app, base_url=ORIGIN) as a, TestClient(app, base_url=ORIGIN) as b:
        assert a.get("/api/auth/session").json()["password_enabled"] is True
        alice = {"email": "alice@example.com", "password": "correct horse 1"}
        made = a.post("/api/auth/signup", json=alice)
        assert made.json() == {"signed_in": True, "onboarding_complete": False}
        cookie = made.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie
        session = a.get("/api/auth/session").json()
        assert session["auth_mode"] == "account" and session["user"]["email"] == alice["email"]
        assert session["mcp_grant"]["connected"] is True

        # The profile holds address, diet, allergens and a default budget.
        profile = {
            "city": "Mumbai",
            "address": "12 Carter Road, Bandra",
            "diet": "jain",
            "allergens": ["dairy"],
            "budget": 2000,
            "expected_revision": session["user"]["revision"],
        }
        assert a.put("/api/profile", json=profile).status_code == 403  # no CSRF token
        saved = a.put("/api/profile", json=profile, headers=csrf(a)).json()["profile"]
        assert (saved["diet"], saved["address"], saved["budget"]) == ("jain", profile["address"], 2000)

        found = a.get("/api/restaurants", params={"query": ""}).json()["items"]
        dish = found[0]["matching_dishes"][0]["dish_id"]
        cart = a.post("/api/cart/items", json={"dish_id": dish}, headers=csrf(a))
        assert cart.status_code == 200, cart.text
        review = a.post("/api/orders/preview", json={}, headers=csrf(a))
        assert review.status_code == 200, review.text
        order = a.post(
            "/api/orders",
            json={"confirmation_id": review.json()["confirmation_id"], "request_id": "alice-1"},
            headers=csrf(a),
        )
        assert order.status_code == 200, order.text
        oid = order.json()["order_id"]

        # Another account sees none of it.
        bob = {"email": "bob@example.com", "password": "another secret 2"}
        assert b.post("/api/auth/signup", json=bob).json()["signed_in"] is True
        assert b.get("/api/orders").json()["items"] == []
        assert b.get(f"/api/orders/{oid}").status_code == 404
        assert b.get("/api/cart").json()["lines"] == []

        # The built-in chat works through MCP without a second consent step.
        cid = a.post("/api/conversations", json={}, headers=csrf(a)).json()["conversation_id"]
        reply = a.post(
            "/api/chat",
            json={"conversation_id": cid, "turn_id": "t1", "message": "find dosa"},
            headers=csrf(a),
        )
        assert reply.status_code == 200, reply.text
        assert b.get(f"/api/conversations/{cid}").status_code == 404

        # Disconnect, then allow access again.
        assert a.post("/api/auth/disconnect", headers=csrf(a)).json() == {"connected": False}
        back = a.get("/api/auth/login/mcp?next=chat", follow_redirects=False)
        assert back.status_code == 302 and back.headers["location"] == ORIGIN + "/#chat"
        assert a.get("/api/auth/grants").json()["connected"] is True

        # Log out, then log in again to the same account.
        assert a.post("/api/auth/logout", json={}, headers=csrf(a)).json() == {"logged_out": True}
        assert a.get("/api/orders").status_code == 401
        wrong = a.post("/api/auth/password", json={**alice, "password": "not it at all"})
        assert (wrong.status_code, wrong.json()["code"]) == (401, "INVALID_CREDENTIALS")
        assert a.post("/api/auth/password", json=alice).json() == {
            "signed_in": True,
            "onboarding_complete": True,
        }
        assert [o["order_id"] for o in a.get("/api/orders").json()["items"]] == [oid]
        assert a.get("/api/profile").json()["profile"]["diet"] == "jain"


def test_errors_confirmation_and_assessor_paths(supabase):
    with TestClient(app, base_url=ORIGIN) as c:
        carol = {"email": "carol@example.com", "password": "correct horse 3"}
        foreign = c.post("/api/auth/signup", json=carol, headers={"origin": "https://evil.example"})
        assert foreign.status_code == 403 and foreign.json()["code"] == "INVALID_ORIGIN"
        assert c.post("/api/auth/signup", json={**carol, "password": "123"}).status_code == 422

        supabase.confirm_email = True
        assert c.post("/api/auth/signup", json=carol).json() == {
            "signed_in": False,
            "confirmation_required": True,
        }
        early = c.post("/api/auth/password", json=carol)
        assert (early.status_code, early.json()["code"]) == (403, "EMAIL_NOT_CONFIRMED")
        assert c.get("/api/auth/session").json()["authenticated"] is False
        assert c.post("/api/auth/signup", json=carol).json()["code"] == "EMAIL_TAKEN"

        # Evaluator tokens still work without any sign-in.
        token = c.post(
            "/api/eval/token", json={"city": "Pune", "diet": "veg", "allergens": []}
        ).json()["token"]
        bearer = {"Authorization": f"Bearer {token}"}
        assert c.get("/api/profile", headers=bearer).status_code == 200
        listed = c.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={**bearer, "Accept": "application/json, text/event-stream"},
        )
        assert listed.status_code == 200 and "tools" in listed.json()["result"]


def test_without_supabase_settings_sign_in_is_off(supabase, monkeypatch):
    monkeypatch.delenv("SUPABASE_URL")
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.get("/api/auth/session").json()["password_enabled"] is False
        reply = c.post("/api/auth/password", json={"email": "a@b.co", "password": "secret12"})
        assert (reply.status_code, reply.json()["code"]) == (503, "AUTH_NOT_CONFIGURED")
