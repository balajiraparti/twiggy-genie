"""Address lookup without touching the network: `search` is replaced."""

import pytest

from backend import geocode

KATRAJ = {"lat": "18.4537", "lon": "73.8563", "addresstype": "suburb"}


@pytest.fixture
def asked(monkeypatch):
    monkeypatch.setenv("GEOCODE_ADDRESSES", "true")
    calls = []

    def answer(rows):
        monkeypatch.setattr(geocode, "search", lambda p: calls.append(p) or rows(p))
        return calls

    return answer


def test_only_the_pin_or_area_is_sent(asked):
    calls = asked(lambda p: [KATRAJ] if "q" in p else [])
    point = geocode.find("Flat 302, Sai Residency, Lane 4, Katraj, Pune 411046", "Pune")
    assert point == {"lat": 18.4537, "lng": 73.8563}
    assert [p.get("postalcode") or p["q"] for p in calls] == ["411046", "katraj, Pune"]


def test_areas_skip_private_and_city_wide_parts():
    assert geocode.areas("12 Test Street, Near Metro Station, Pune, India") == []
    assert geocode.areas("B-4, HSR Layout Sector 2, Bangalore") == ["hsr layout"]
    assert geocode.areas("Koramangala 5th Block, Bengaluru") == ["koramangala"]
    assert geocode.areas("Bibwewadi, Katraj Pune") == ["katraj", "bibwewadi"]


@pytest.mark.parametrize(
    "row",
    [
        {**KATRAJ, "addresstype": "shop"},
        {**KATRAJ, "lat": "19.0590", "lon": "72.8782"},  # Mumbai
    ],
)
def test_shops_and_places_outside_the_city_are_refused(asked, row):
    asked(lambda p: [row])
    assert geocode.find("Katraj", "Pune") is None


def test_an_unchanged_address_is_not_looked_up_again(asked):
    calls = asked(lambda p: [KATRAJ])
    old = dict(city="Pune", address="Katraj", location_source="address", lat=1.0, lng=2.0)
    assert geocode.locate_address(old, {"city": "Pune", "address": "Katraj"}) == {"lat": 1.0, "lng": 2.0}
    assert not calls


def test_saving_a_profile_stores_the_area(client, asked):
    calls = asked(lambda p: [KATRAJ])
    token = client.post(
        "/api/eval/token", json={"city": "Pune", "diet": "veg", "allergens": []}
    ).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    body = dict(
        city="Pune", diet="veg", allergens=[], allergens_acknowledged=True,
        address="Flat 3, Katraj", expected_revision=1,
    )  # fmt: skip
    saved = client.put("/api/profile", json=body, headers=headers).json()["profile"]
    assert (saved["location_source"], saved["lat"]) == ("address", 18.4537)
    again = client.put("/api/profile", json={**body, "expected_revision": 2}, headers=headers)
    assert again.json()["profile"]["location_source"] == "address" and len(calls) == 1
    shared = dict(body, expected_revision=3, location_source="manual", lat=18.5, lng=73.9)
    saved = client.put("/api/profile", json=shared, headers=headers).json()["profile"]
    assert (saved["location_source"], saved["lat"]) == ("manual", 18.5) and len(calls) == 1
