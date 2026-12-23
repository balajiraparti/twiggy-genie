from fastapi.testclient import TestClient

from backend.main import app


def test_no_storage(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_CONNECTION_URI", raising=False)
    with TestClient(app) as c:
        assert c.get("/healthz").json() == {"status": "ok"}
        assert c.get("/readyz").status_code == 503
        err = c.get("/does-not-exist")
        assert (
            err.status_code == 404
            and err.json()["request_id"] == err.headers["X-Request-ID"]
        )
        assert c.post("/api/eval/token", content="a" * 65537).status_code == 413
