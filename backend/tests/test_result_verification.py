"""Focused evidence checks independent of network and provider availability."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from backend.genie import providers, verification


def test_verifier_rejects_wrong_price_and_an_allergen():
    dish = dict(dish_id="D0001", eligible=True, allergens=[], veg_type="veg", price=210)
    place = dict(name="Test kitchen", matching_dishes=[dish])
    run = SimpleNamespace(tools=SimpleNamespace(evidence={"search_restaurants": {"items": [place]}}),
                          prior_dishes=[], work={}, turn=SimpleNamespace(profile={"diet": "veg", "allergens": ["soy"]}))
    answer = {"kind": "suggestions", "suggestions": [{"dish_id": "D0001", "price": 200}]}
    assert verification.issue(run, answer) == "unverified_dish"
    answer["suggestions"][0]["price"] = 210
    assert verification.issue(run, answer) is None
    dish["allergens"] = ["soy"]
    assert verification.issue(run, answer) == "diet_conflict"


def test_verifier_requires_matching_placement_evidence():
    run = SimpleNamespace(tools=SimpleNamespace(evidence={"view_cart": {"total": 200}}))
    claim = {"kind": "receipt", "receipt": {"order_id": "1", "total": 200}}
    assert verification.issue(run, claim) == "unverified_receipt"
    run.tools.evidence["place_order"] = claim["receipt"].copy()
    assert verification.issue(run, claim) is None


def test_four_provider_fallback(monkeypatch):
    calls = []
    def respond(request):
        calls.append(request.url.host)
        if request.url.host != "integrate.api.nvidia.com":
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"message": {
            "content": '{"intent":"search","max_spice":2}', "reasoning_content": "private"
        }}]})
    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(providers, "_SHARED_CLIENT", client)
            monkeypatch.setattr(providers, "_COOLDOWN", {})
            names = ["groq", "gemini", "openrouter", "nvidia"]
            for name in names:
                monkeypatch.setenv(providers.DEFAULTS[name][0], "synthetic")
                monkeypatch.delenv(name.upper() + "_API_URL", raising=False)
            events = []
            plan = await providers.request_model("mild food", events, names, providers.SYSTEM, providers.Plan)
            assert plan.max_spice == 2
            assert [e["provider"] for e in events] == names
            assert "private" not in str(events)
    asyncio.run(check())
    assert len(calls) == 4


@pytest.mark.parametrize("name", ["groq", "openrouter"])
@pytest.mark.parametrize("main,status,used", [
    ("main", 200, ["main"]),
    ("main", 429, ["main", "spare"]),
    ("main", 401, ["main", "spare"]),
    ("main", 503, ["main"]),
    ("", 200, ["spare"]),
])
def test_backup_key(monkeypatch, name, main, status, used):
    env = providers.DEFAULTS[name][0]
    assert not env.endswith("_BACKUP")
    monkeypatch.setenv(env, main)
    monkeypatch.setenv(env + "_BACKUP", "spare")
    monkeypatch.delenv(name.upper() + "_API_URL", raising=False)
    monkeypatch.delenv(name.upper() + "_MODEL", raising=False)
    calls = []

    def respond(request):
        calls.append(request.headers["Authorization"].removeprefix("Bearer "))
        if calls[-1] == "main" and status != 200:
            return httpx.Response(status)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"intent":"search"}'}}]})

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            if status == 503:
                with pytest.raises(httpx.HTTPStatusError):
                    await providers.ask(client, name, "mild food")
            else:
                assert (await providers.ask(client, name, "mild food")).intent == "search"

    asyncio.run(check())
    assert calls == used
