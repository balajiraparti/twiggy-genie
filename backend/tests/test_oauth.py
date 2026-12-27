"""End-to-end tests for F07 (Auth0/OIDC + PKCE + CSRF sessions), F08 (MCP OAuth JWT), and F26 (delegated Genie grant)."""

from datetime import timedelta

from fastapi.testclient import TestClient
import pytest

from backend import oauth
from backend.db import connect, initialize, seed
from backend.genie import providers
from backend.main import app
from backend.tests.mock_oidc import MockOIDC


@pytest.fixture(scope="module")
def idp():
    server = MockOIDC()
    try:
        yield server
    finally:
        server.close()


def test_unconfigured_auth_returns_disabled(isolated, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", isolated)
    monkeypatch.delenv("AUTH0_ISSUER", raising=False)
    monkeypatch.delenv("AUTH0_CLIENT_ID", raising=False)
    with connect() as db:
        initialize(db)
        seed(db)
    with TestClient(app, base_url="http://localhost:8000") as c:
        sess = c.get("/api/auth/session").json()
        assert sess["authenticated"] is False and sess["auth0_enabled"] is False
        assert c.get("/api/auth/login").status_code == 503


def test_f07_f08_f26_oauth_pkce_jwt_grants_csrf_and_isolation(isolated, idp, monkeypatch):
    oauth._OIDC_CACHE.clear()
    oauth._JWKS_CACHE.clear()
    monkeypatch.setenv("DATABASE_URL", isolated)
    monkeypatch.setenv("ALLOW_HTTP_OIDC", "true")
    monkeypatch.setenv("ENABLE_EVAL_TOKENS", "false")
    monkeypatch.setenv("ENABLE_GENIE", "true")
    monkeypatch.setenv("GENIE_PROVIDERS", "groq")
    monkeypatch.setenv("APP_ORIGIN", "http://localhost:8000")
    monkeypatch.setenv("MCP_RESOURCE", "http://localhost:8000/mcp")
    monkeypatch.setenv("AUTH0_ISSUER", idp.issuer)
    monkeypatch.setenv("AUTH0_CLIENT_ID", "twiggy-client-id")
    monkeypatch.setenv("AUTH0_CLIENT_SECRET", "twiggy-client-secret")
    monkeypatch.setenv("AUTH0_CALLBACK_URL", "http://localhost:8000/api/auth/callback")
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-0123456789abcdef")

    with connect() as db:
        initialize(db)
        seed(db)

    async def allow(*args):
        return providers.safety.Verdict(category="ordering")

    async def mock_plan(client_arg, name, prompt, *args):
        if args:
            return None
        return providers.Plan(intent="search", query="dosa")

    monkeypatch.setattr(providers, "judge", allow)
    monkeypatch.setattr(providers, "ask", mock_plan)

    with TestClient(app, base_url="http://localhost:8000", follow_redirects=False) as c1:
        # 1. Resource metadata advertises trusted authorization server
        meta = c1.get("/.well-known/oauth-protected-resource/mcp").json()
        assert meta["resource"] == "http://localhost:8000/mcp"
        assert meta["authorization_servers"] == [idp.issuer]

        # 2. Access denied returns cleanly without creating session
        r_login = c1.get("/api/auth/login")
        assert r_login.status_code == 302
        denied_cb = c1.get("/api/auth/callback?error=access_denied")
        assert denied_cb.status_code == 302 and "auth_error=access_denied" in denied_cb.headers["location"]
        assert c1.get("/api/auth/session").json()["authenticated"] is False

        # 3. Invalid/tampered state rejected
        c1.get("/api/auth/login")
        bad_cb = c1.get("/api/auth/callback?code=abc&state=tampered")
        assert bad_cb.status_code == 302 and "auth_error=invalid_state" in bad_cb.headers["location"]

        # 4. Complete real PKCE S256 login flow -> lands on #onboard with HttpOnly cookie
        idp.next_sub = "auth0|user-a"
        idp.next_email = "a@example.com"
        r_login3 = c1.get("/api/auth/login")
        cb_url = idp.authorize_url(r_login3.headers["location"])
        cb_resp = c1.get(cb_url)
        assert cb_resp.status_code == 302 and cb_resp.headers["location"].endswith("/#onboard")

        sess = c1.get("/api/auth/session").json()
        assert sess["authenticated"] is True
        assert sess["onboarding_complete"] is False
        csrf = sess["csrf_token"]

        # 5. CSRF + Origin enforced on unsafe browser mutations
        prof = c1.get("/api/profile").json()
        assert prof["onboarding_complete"] is False
        bad_put = c1.put(
            "/api/profile",
            json={
                "city": "Bengaluru",
                "diet": "veg",
                "allergens": ["peanut"],
                "budget": 500,
                "address": "100 Indiranagar",
                "expected_revision": prof["profile"]["revision"],
            },
        )
        assert bad_put.status_code == 403
        ok_put = c1.put(
            "/api/profile",
            headers={"X-CSRF-Token": csrf, "Origin": "http://localhost:8000"},
            json={
                "city": "Bengaluru",
                "diet": "veg",
                "allergens": ["peanut"],
                "budget": 500,
                "address": "100 Indiranagar",
                "expected_revision": prof["profile"]["revision"],
            },
        )
        assert ok_put.status_code == 200
        assert c1.get("/api/auth/session").json()["onboarding_complete"] is True

        # 6. Cookie-authenticated chat without MCP grant fails cleanly (403 MCP_GRANT_REQUIRED)
        conv_id = c1.post(
            "/api/conversations", headers={"X-CSRF-Token": csrf}, json={}
        ).json()["conversation_id"]
        no_grant = c1.post(
            "/api/chat",
            headers={"X-CSRF-Token": csrf},
            json={"conversation_id": conv_id, "turn_id": "t-nogrant", "message": "find dosa"},
        )
        assert no_grant.status_code == 403 and no_grant.json()["code"] == "MCP_GRANT_REQUIRED"

        # 7. Authorize MCP grant (F26) -> encrypted grant saved, Genie invokes MCP tools via delegated JWT
        idp.next_scopes = "catalog:read cart:read cart:write orders:preview orders:place orders:read orders:cancel"
        grant_login = c1.get("/api/auth/login/mcp")
        grant_cb = c1.get(idp.authorize_url(grant_login.headers["location"]))
        assert grant_cb.status_code == 302 and grant_cb.headers["location"].endswith("/#apps")
        grants = c1.get("/api/auth/grants").json()
        assert grants["connected"] is True and "catalog:read" in grants["scopes"]

        chat_ok = c1.post(
            "/api/chat",
            headers={"X-CSRF-Token": c1.get("/api/auth/session").json()["csrf_token"]},
            json={"conversation_id": conv_id, "turn_id": "t-delegated", "message": "find dosa"},
        )
        assert chat_ok.status_code == 200
        assert chat_ok.json()["kind"] == "suggestions"

        # Disconnect clears grant
        csrf2 = c1.get("/api/auth/session").json()["csrf_token"]
        assert c1.post("/api/auth/disconnect", headers={"X-CSRF-Token": csrf2}).json() == {"connected": False}

    # 8. Direct MCP JWT validation tests (F08): valid, wrong aud, wrong iss, expired, ID token rejected, read-only scope
    mcp_headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="http://localhost:8000", follow_redirects=False) as mcp_client:
        read_tok = idp.sign_access_token(sub="auth0|user-a", scopes="catalog:read")
        list_req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        listed = mcp_client.post(
            "/mcp",
            headers={**mcp_headers, "Authorization": f"Bearer {read_tok}"},
            json=list_req,
        )
        assert listed.status_code == 200
        assert {t["name"] for t in listed.json()["result"]["tools"]} == {"search_restaurants", "get_menu"}

        # Missing scope returns 403 insufficient_scope
        denied = mcp_client.post(
            "/mcp",
            headers={**mcp_headers, "Authorization": f"Bearer {read_tok}"},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "add_to_cart", "arguments": {"dish_id": "D0001"}},
            },
        )
        assert denied.status_code == 403 and 'scope="cart:write"' in denied.headers["WWW-Authenticate"]

        # Reject wrong audience, wrong issuer, expired token, ID token (with nonce), and malformed bearer
        bad_tokens = [
            idp.sign_access_token(aud="https://wrong-audience.example/mcp"),
            idp.sign_access_token(iss="https://evil-issuer.example"),
            idp.sign_access_token(exp_delta=timedelta(minutes=-5)),
            idp.sign_access_token(extra_claims={"nonce": "id-tok-nonce"}),
            "not.a.validjwt",
        ]
        for bad in bad_tokens:
            r = mcp_client.post(
                "/mcp",
                headers={**mcp_headers, "Authorization": f"Bearer {bad}"},
                json=list_req,
            )
            assert r.status_code == 401

        # Second OAuth user gets isolated empty cart
        tok_b = idp.sign_access_token(sub="auth0|user-b", scopes="catalog:read cart:read")
        cart_b = mcp_client.post(
            "/mcp",
            headers={**mcp_headers, "Authorization": f"Bearer {tok_b}"},
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "view_cart", "arguments": {}}},
        )
        assert cart_b.status_code == 200
        assert cart_b.json()["result"]["structuredContent"]["lines"] == []
