import pytest

from backend import hours as opening
from backend.db import connect


@pytest.mark.parametrize(
    "hours,now,expected",
    [
        ("10:00-23:00", "09:59", False),
        ("10:00-23:00", "10:00", True),
        ("10:00-23:00", "22:59", True),
        ("10:00-23:00", "23:00", False),
        ("18:00-02:00", "17:59", False),
        ("18:00-02:00", "18:00", True),
        ("18:00-02:00", "00:00", True),
        ("18:00-02:00", "01:59", True),
        ("18:00-02:00", "02:00", False),
    ],
)
def test_open_hours(monkeypatch, hours, now, expected):
    monkeypatch.setenv("RESTAURANT_CLOCK", now)
    assert opening.open_now({"is_open": True, "open_hours": hours}) is expected
    assert opening.open_now({"is_open": False, "open_hours": hours}) is False


def test_closed_restaurants_leave_search_and_refuse_orders(client, monkeypatch):
    with connect() as db:
        night = db.execute(
            """select r.id, r.city, d.id as dish from twiggy.restaurants r
            join twiggy.dishes d on d.restaurant_id=r.id
            where r.is_open and r.open_hours='18:00-02:00' and d.veg_type='veg'
            order by d.id limit 1"""
        ).fetchone()
    profile = dict(city=night["city"], diet="nonveg", allergens=[], budget=5000)
    token = client.post("/api/eval/token", json=profile).json()["token"]
    auth = {"Authorization": "Bearer " + token}

    def found():
        ids, params = set(), {"limit": 10}
        while True:
            page = client.get("/api/restaurants", headers=auth, params=params).json()
            ids |= {p["restaurant_id"] for p in page["items"]}
            if not page["next_cursor"]:
                return ids
            params["cursor"] = page["next_cursor"]

    def menu():
        return client.get(f"/api/restaurants/{night['id']}/menu", headers=auth).json()

    monkeypatch.setenv("RESTAURANT_CLOCK", "19:00")
    assert night["id"] in found()
    added = client.post("/api/cart/items", headers=auth, json={"dish_id": night["dish"]})
    assert added.status_code == 200, added.text

    monkeypatch.setenv("RESTAURANT_CLOCK", "13:00")
    daytime = found()
    assert daytime and night["id"] not in daytime
    assert menu()["restaurant"]["is_open"] is False
    assert not any(d["eligible"] for d in menu()["dishes"]["items"])
    for path, body in (
        ("/api/cart/items", {"dish_id": night["dish"]}),
        ("/api/orders/preview", {}),
    ):
        refused = client.post(path, headers=auth, json=body)
        assert refused.status_code == 422 and refused.json()["code"] == "CLOSED", refused.text

    monkeypatch.setenv("RESTAURANT_CLOCK", "03:00")
    assert found() == set()
