from fastapi.testclient import TestClient

from backend.common import digest
from backend.db import connect
from backend.main import app

PROFILE = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=5000)


def rows(token):
    with connect() as db:
        return db.execute(
            """select h.operation, h.dish_id, h.quantity_before b, h.quantity_after a
            from twiggy.cart_history h join twiggy.accounts x on x.id=h.owner_id
            where x.token_digest=%s order by h.id""",
            (digest(token),),
        ).fetchall()


def test_history_keeps_removed_items_and_survives_restart(client):
    token = client.post("/api/eval/token", json=PROFILE).json()["token"]
    other = client.post("/api/eval/token", json=PROFILE).json()["token"]
    auth = {"Authorization": "Bearer " + token}

    def edit(**body):
        r = client.post("/api/cart/items", headers=auth, json=body)
        assert r.status_code == 200, r.text
        return r.json()

    first = edit(dish_id="D0452", quantity=2, request_id="history-add")
    # A replayed request must not be recorded twice.
    edit(dish_id="D0452", quantity=2, request_id="history-add")
    edit(operation="set", dish_id="D0452", quantity=3)
    edit(operation="remove", dish_id="D0452")
    edit(dish_id="D0452")
    edit(operation="clear")
    edit(dish_id="D0452")
    rejected = client.post(
        "/api/cart/items",
        headers=auth,
        json=dict(operation="remove", dish_id="D0001"),
    )
    assert rejected.status_code == 404

    expected = [
        ("add", 0, 2),
        ("set", 2, 3),
        ("remove", 3, 0),
        ("add", 0, 1),
        ("clear", 1, 0),
        ("add", 0, 1),
    ]
    assert [(r["operation"], r["b"], r["a"]) for r in rows(token)] == expected
    assert rows(other) == []
    with TestClient(app) as restarted:
        cart = restarted.get("/api/cart", headers=auth).json()
    assert cart["cart_id"] == first["cart_id"]
    assert [(x["dish_id"], x["quantity"]) for x in cart["lines"]] == [("D0452", 1)]
    assert len(rows(token)) == len(expected)
