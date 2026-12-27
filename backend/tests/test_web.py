"""The built app is served from the API's origin without hiding any API route."""

import importlib

from fastapi.testclient import TestClient

from backend import main


def test_serves_built_app(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>Twiggy Genie</title>")
    (tmp_path / "assets/app-abc123.js").write_text("1")
    monkeypatch.setenv("WEB_DIST", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("SUPABASE_CONNECTION_URI", "")
    try:
        with TestClient(importlib.reload(main).app) as c:
            page = c.get("/")
            assert "Twiggy Genie" in page.text
            assert page.headers["cache-control"] == "no-store"
            assert page.headers["x-frame-options"] == "DENY"
            assert "immutable" in c.get("/assets/app-abc123.js").headers["cache-control"]
            assert c.get("/healthz").json() == {"status": "ok"}
            assert c.get("/api/missing").json()["code"] == "NOT_FOUND"
            assert c.get("/readyz").status_code == 503
            assert c.post("/mcp").status_code == 401
    finally:
        monkeypatch.undo()
        importlib.reload(main)
