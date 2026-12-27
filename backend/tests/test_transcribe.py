"""The voice recording route, with sign-in and the speech model stood in for."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import transcribe
from backend.main import app

WEBM = {"Content-Type": "audio/webm;codecs=opus"}


@pytest.fixture
def client(monkeypatch):
    async def signed_in(req, cred):
        return "owner", "token", False

    monkeypatch.setattr(transcribe, "resolve_http_owner", signed_in)
    return TestClient(app)


def model(monkeypatch, seconds=3, words=(), error=None):
    class Fake:
        def transcribe(self, audio, **options):
            if error:
                raise error
            assert options["language"] == "en" and options["vad_filter"]
            return [SimpleNamespace(text=w) for w in words], SimpleNamespace(
                duration=seconds
            )

    monkeypatch.setattr(transcribe, "model", Fake)


def post(client, audio=b"sound", headers=WEBM):
    return client.post("/api/transcribe", content=audio, headers=headers)


def test_returns_the_words_and_allows_a_recording_over_the_json_limit(
    client, monkeypatch
):
    model(monkeypatch, words=[" Two masala", " dosas "])
    r = post(client, b"a" * 200_000)
    assert r.status_code == 200
    assert r.json() == {"text": "Two masala dosas"}


def test_silence_gives_no_words(client, monkeypatch):
    model(monkeypatch)
    assert post(client).json() == {"text": ""}


@pytest.mark.parametrize(
    "audio,headers,status",
    [
        (b"a" * (transcribe.MAX_BYTES + 1), WEBM, 413),
        (b"hello", {"Content-Type": "text/plain"}, 415),
        (b"", WEBM, 422),
    ],
)
def test_bad_recordings_are_refused(client, audio, headers, status):
    assert post(client, audio, headers).status_code == status


def test_long_and_unreadable_recordings_are_reported(client, monkeypatch):
    model(monkeypatch, seconds=300)
    assert post(client).status_code == 413
    model(monkeypatch, error=ValueError("not audio"))
    assert post(client).json()["code"] == "TRANSCRIPTION_UNAVAILABLE"


def test_other_routes_still_take_only_small_json(client):
    r = client.post("/api/cart/items", content=b"a" * 70_000, headers=WEBM)
    assert r.status_code == 413
    r = client.post("/api/cart/items", content=b"a", headers=WEBM)
    assert r.status_code == 415


def test_sign_in_is_required(monkeypatch):
    monkeypatch.setattr(app.state, "pool", object(), raising=False)
    assert post(TestClient(app)).status_code == 401
