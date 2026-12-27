import os

import pytest
from fastapi.testclient import TestClient

from backend.db import local_defaults
from backend.main import app

FLAGS = ("ENABLE_GENIE", "ENABLE_EVAL_TOKENS")


@pytest.mark.parametrize(
    "origin, expected",
    [
        (None, "true"),
        ("http://localhost:8000", "true"),
        ("https://genie.example.com", None),
    ],
)
def test_flags_default_on_only_locally(monkeypatch, origin, expected):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    monkeypatch.delenv("APP_ORIGIN", raising=False)
    for flag in FLAGS:
        # Set first, so monkeypatch also restores what local_defaults adds.
        monkeypatch.setenv(flag, "x")
        monkeypatch.delenv(flag)
    if origin:
        monkeypatch.setenv("APP_ORIGIN", origin)
    local_defaults()
    assert [os.getenv(flag) for flag in FLAGS] == [expected] * 2


def test_flags_can_be_switched_off(monkeypatch):
    monkeypatch.delenv("APP_ORIGIN", raising=False)
    for flag in FLAGS:
        monkeypatch.setenv(flag, "false")
    local_defaults()
    assert [os.getenv(flag) for flag in FLAGS] == ["false"] * 2


def test_no_storage(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_CONNECTION_URI", raising=False)
    with TestClient(app) as c:
        assert c.get("/healthz").json() == {"status": "ok"}
        assert c.get("/readyz").status_code == 503
        # While the safety check loads, the server isn't ready, so no first message waits for it.
        c.app.state.warming = True
        assert c.get("/readyz").json() == {"status": "starting"}
        c.app.state.warming = False
        err = c.get("/does-not-exist")
        assert (
            err.status_code == 404
            and err.json()["request_id"] == err.headers["X-Request-ID"]
        )
        assert c.post("/api/eval/token", content="a" * 65537).status_code == 413
