from backend.catalog import eta, travel
from backend.db import connect


def token(c, **kwargs):
    data = dict(city="Bengaluru", allergens=["peanuts"], diet="veg", budget=500)
    data.update(kwargs)
    r = c.post("/api/eval/token", json=data)
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_access(client):
    assert client.get("/api/profile").status_code == 401
    assert client.post("/api/eval/token", json={"city": "Mars"}).status_code == 422
    a, b = token(client), token(client)
    assert a != b
    assert client.get("/api/profile", headers=a).json()["profile"]["allergens"] == [
        "peanut"
    ]


def test_search(client):
    a = token(client)
    f = dict(
        min_rating=4,
        min_dish_rating=4,
        cuisine="Chinese",
        min_spice=4,
        max_price=300,
        max_eta_minutes=60,
        veg_only="true",
        limit=1,
    )
    res = client.get("/api/restaurants", headers=a, params=f)
    assert res.status_code == 200, res.text
    assert res.json()["items"]
    for r in res.json()["items"]:
        assert (
            r["is_open"]
            and r["cuisine"] == "Chinese"
            and r["rating"] >= 4
            and "description" not in r
        )
        for d in r["matching_dishes"]:
            assert (
                d["rating"] >= 4
                and d["spice_level"] >= 4
                and d["eta_minutes"] <= 60
                and d["price"] <= 300
                and d["veg_type"] == "veg"
            )
    path = "/api/restaurants"
    first = client.get(path, headers=a, params={"limit": 1}).json()
    second = client.get(
        path, headers=a, params={"cursor": first["next_cursor"], "limit": 1}
    ).json()
    assert first["items"][0]["restaurant_id"] != second["items"][0]["restaurant_id"]
    assert (
        client.get(
            path, headers=token(client), params={"cursor": first["next_cursor"]}
        ).status_code
        == 400
    )
    assert (
        client.get(
            path, headers=a, params={"cuisine": "Chinese", "exclude_allergens": "soy"}
        ).json()["items"]
        == []
    )
    assert (
        client.get(path, headers=a, params={"min_spice": 4, "max_spice": 1}).status_code
        == 422
    )
    with connect() as db:
        r = db.execute(
            "select * from twiggy.restaurants where not is_open limit 1"
        ).fetchone()
    b = token(client, city=r["city"], allergens=[], diet="nonveg")
    closed = client.get(path + "/" + r["id"] + "/menu", headers=b).json()
    assert len(closed["dishes"]["items"]) == 25 and not any(
        d["eligible"] for d in closed["dishes"]["items"]
    )


def test_eta():
    assert travel(5) == 15
    assert eta({"lat": 0, "lng": 0}, {"lat": 0, "lng": 0, "prep_minutes": 30}) == 30
    assert (
        eta({"lat": 0, "lng": 0}, {"lat": 0.0449, "lng": 0, "prep_minutes": 15}) == 30
    )


def test_diets(client):
    for diet in ["veg", "jain", "eggetarian", "nonveg"]:
        a = token(client, diet=diet, allergens=["egg"])
        result = client.get("/api/restaurants", headers=a).json()
        assert result["items"]
        for r in result["items"]:
            for d in r["matching_dishes"]:
                assert "egg" not in d["allergens"]
                if diet == "jain":
                    assert d["jain_friendly"]
                if diet != "nonveg":
                    assert d["veg_type"] == "veg"


CART = "/api/cart/items"
PRE = "/api/orders/preview"
ORD = "/api/orders"


def send(c, a, path, expected=200, **body):
    r = c.post(path, headers=a, json=body)
    assert r.status_code == expected, (path, r.status_code, r.json().get("code"))
    return r.json()


def add(c, a, **kw):
    return send(c, a, CART, dish_id="D0452", **kw)


def order(c, a):
    add(c, a)
    return send(c, a, ORD, confirmation_id=send(c, a, PRE)["confirmation_id"])


def test_profile_cart(client):
    c = client
    a, b = token(c), token(c)
    for u in [a, b]:
        assert not c.get("/api/cart", headers=u).json()["lines"]
    v = add(c, a, request_id="once", expected_version=0)
    assert v["total"] == 286
    assert add(c, a, request_id="once", expected_version=0) == v
    add(c, a, request_id="once", quantity=2, expected=409)
    add(c, a, expected_version=0, expected=409)
    assert c.get("/api/cart", headers=b).json()["total"] == 0
    send(c, a, CART, operation="swap", dish_id="D0452", replacement_dish_id="D0455")
    send(c, a, CART, operation="remove", dish_id="D0455")
    add(c, a)
    key = send(c, a, PRE)["confirmation_id"]
    p = c.get("/api/profile", headers=a).json()["profile"]
    p["expected_revision"] = p.pop("revision")
    p["allergens"] = ["soy"]
    updated = c.put("/api/profile", headers=a, json=p)
    assert updated.json()["cart_blockers"] == ["ALLERGEN_CONFLICT"]
    assert c.put("/api/profile", headers=a, json=p).status_code == 409
    send(c, a, ORD, confirmation_id=key, expected=409)
    assert send(c, a, PRE, expected=422)["code"] == "ALLERGEN_CONFLICT"
    send(c, a, CART, operation="clear")
    add(c, a, expected=422)
    send(c, a, PRE, expected=422)


def test_offers(client):
    c = client
    a = token(c)
    add(c, a)
    blocked = add(c, a, operation="set", quantity=2, expected=422)
    assert blocked["code"] == "BUDGET_EXCEEDED"
    assert c.get("/api/cart", headers=a).json()["total"] == 286
    assert (
        add(c, a, operation="set", quantity=2, offer_id=blocked["offer_id"])["total"]
        == 572
    )
    replace = send(c, a, CART, dish_id="D0001", expected=409)
    assert replace["code"] == "REPLACE_REQUIRED"
    assert (
        send(
            c,
            a,
            CART,
            operation="replace_restaurant",
            dish_id="D0001",
            quantity=1,
            offer_id=replace["offer_id"],
        )["total"]
        == 343
    )
    send(c, a, CART, operation="clear")
    add(c, a, constraints={"max_total": 300})
    assert add(c, a, expected=422)["code"] == "TOTAL_EXCEEDED"
    # Price limits belong to the cart they were given for. Allergens carry over.
    add(c, a, operation="set", quantity=1, constraints={"exclude_allergens": ["dairy"]})
    replace = send(c, a, CART, dish_id="D0001", expected=409)
    fresh = dict(operation="replace_restaurant", dish_id="D0001", quantity=1, offer_id=replace["offer_id"])
    rules = send(c, a, CART, **fresh)["constraints"]
    assert "max_total" not in rules and rules["exclude_allergens"] == ["dairy"]


def test_review_race(client):
    from concurrent.futures import ThreadPoolExecutor

    c = client
    a = token(c, budget=3000)
    add(c, a)
    old = send(c, a, PRE)["confirmation_id"]
    add(c, a)
    send(c, a, ORD, confirmation_id=old, expected=409)
    review = send(c, a, PRE, request_id="preview")
    assert send(c, a, PRE, request_id="preview") == review
    secret = review["confirmation_id"]
    send(c, token(c), ORD, confirmation_id=secret, expected=409)

    def race(key):
        return c.post(ORD, headers=a, json=dict(confirmation_id=secret, request_id=key))

    with ThreadPoolExecutor(2) as executor:
        replies = list(executor.map(race, ["one", "two"]))
    assert sorted(r.status_code for r in replies) == [200, 409]
    success = next(r.json() for r in replies if r.status_code == 200)
    assert race(success["request_id"]).json() == success
    assert (
        c.get("/api/operations/" + success["request_id"], headers=a).json()["order_id"]
        == success["order_id"]
    )
    assert len(c.get(ORD, headers=a).json()["items"]) == 1


def test_boundaries(client):
    c = client
    a = token(c, budget=5000)
    for amount in (2000, 2001):
        with connect() as db:
            db.execute("update twiggy.dishes set price=%s where id='D0452'", (amount,))
        try:
            add(c, a)
            v = send(c, a, PRE)
            r = send(c, a, ORD, confirmation_id=v["confirmation_id"])
            if amount == 2001:
                assert (
                    r["code"] == "SECOND_CONFIRMATION_REQUIRED"
                    and r["expires_at"] == v["expires_at"]
                )
                send(c, a, ORD, confirmation_id=v["confirmation_id"], expected=409)
                r = send(c, a, ORD, confirmation_id=r["confirmation_id"])
            assert r["status"] == "PLACED"
        finally:
            with connect() as db:
                db.execute("update twiggy.dishes set price=286 where id='D0452'")


def test_revalidate(client):
    a = token(client)
    add(client, a)
    review = send(client, a, PRE)
    with connect() as db:
        db.execute("update twiggy.restaurants set is_open=false where id='R019'")
    try:
        assert (
            send(
                client, a, ORD, confirmation_id=review["confirmation_id"], expected=422
            )["code"]
            == "CLOSED"
        )
        assert send(client, a, PRE, expected=422)["code"] == "CLOSED"
        assert add(client, a, expected=422)["code"] == "CLOSED"
    finally:
        with connect() as db:
            db.execute("update twiggy.restaurants set is_open=true where id='R019'")
    with connect() as db:
        db.execute(
            """update twiggy.accounts set review=jsonb_set(review,'{expires_at}',to_jsonb(clock_timestamp()-interval '1 minute')) where review is not null"""
        )
    assert (
        send(client, a, ORD, confirmation_id=review["confirmation_id"], expected=409)[
            "code"
        ]
        == "CONFIRMATION_EXPIRED"
    )


def test_lifecycle(client):
    c = client
    a, b = token(c), token(c)
    receipt = order(c, a)
    path = ORD + "/" + receipt["order_id"]
    assert c.get(path, headers=b).status_code == 404
    send(c, b, path + "/cancel", expected=404)
    for seconds, state in [
        (0, "PLACED"),
        (15, "ACCEPTED"),
        (45, "PREPARING"),
        (90, "OUT_FOR_DELIVERY"),
        (150, "DELIVERED"),
    ]:
        with connect() as db:
            db.execute(
                "update twiggy.orders set placed_at=clock_timestamp()-%s*interval '1 second' where id=%s",
                (seconds, receipt["order_id"]),
            )
        t = c.get(path, headers=a).json()
        assert t["status"] == state and t["timeline"][-1]["state"] == state
        if seconds >= 45:
            send(c, a, path + "/cancel", expected=409)
    new = order(c, a)
    path = ORD + "/" + new["order_id"]
    with connect() as db:
        db.execute(
            "update twiggy.orders set placed_at=clock_timestamp()-interval '44 seconds' where id=%s",
            (new["order_id"],),
        )
    cancelled = send(c, a, path + "/cancel")
    assert (
        cancelled["status"] == "CANCELLED"
        and send(c, a, path + "/cancel")["cancelled_at"] == cancelled["cancelled_at"]
    )
    first = c.get(ORD, headers=a, params={"limit": 1}).json()
    second = c.get(ORD, headers=a, params={"cursor": first["next_cursor"]}).json()
    assert second["items"][0]["order_id"] == receipt["order_id"]


def test_manual_location_and_inclusive_eta(client):
    c = client
    a = token(c)
    p = c.get("/api/profile", headers=a).json()["profile"]
    p["expected_revision"] = p.pop("revision")
    with connect() as db:
        point = db.execute(
            "select lat,lng from twiggy.restaurants where id='R019'"
        ).fetchone()
    p.update(
        location_source="manual",
        address="Test",
        lat=point["lat"] + 0.0449,
        lng=point["lng"],
    )
    assert c.put("/api/profile", headers=a, json=p).status_code == 200
    path = "/api/restaurants/R019/menu"

    def ids(limit):
        return [
            d["dish_id"]
            for d in c.get(path, headers=a, params={"max_eta_minutes": limit}).json()[
                "dishes"
            ]["items"]
        ]

    assert "D0452" in ids(30) and "D0452" not in ids(29)
    add(c, a, constraints={"max_eta_minutes": 29}, expected=422)


def test_price_drift(client):
    a = token(client)
    add(client, a)
    review = send(client, a, PRE)
    with connect() as db:
        db.execute("update twiggy.dishes set price=287 where id='D0452'")
    try:
        assert (
            send(
                client, a, ORD, confirmation_id=review["confirmation_id"], expected=409
            )["code"]
            == "STALE_CONFIRMATION"
        )
    finally:
        with connect() as db:
            db.execute("update twiggy.dishes set price=286 where id='D0452'")


def test_discovery_and_validation(client):
    schema = client.get("/openapi.json").json()
    assert "/mcp" not in schema["paths"] and "/api/orders" in schema["paths"]
    a = token(client)
    for data in [
        dict(quantity=True),
        dict(quantity=0),
        dict(quantity=100),
        dict(owner_id="someone"),
    ]:
        add(client, a, expected=422, **data)
    for d in [
        dict(limit=0),
        dict(max_price=-1),
        dict(min_rating=6),
        dict(exclude_allergens="unsupported"),
    ]:
        assert client.get("/api/restaurants", headers=a, params=d).status_code == 422
    assert (
        client.get("/api/restaurants", headers=a, params={"cursor": "bad"}).status_code
        == 400
    )


def test_reconnect(client, isolated):
    a = token(client)
    receipt = order(client, a)
    # Open another pool to the same database, as after a service restart.
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    with ConnectionPool(isolated, kwargs={"row_factory": dict_row}) as db:
        with db.connection() as conn:
            row = conn.execute(
                "select * from twiggy.orders where id=%s", (receipt["order_id"],)
            ).fetchone()
            assert row["receipt"]["total"] == 286
    assert (
        client.get(ORD + "/" + receipt["order_id"], headers=a).json()["status"]
        == "PLACED"
    )


def test_additional_items_are_all_or_nothing(client):
    h = token(client, budget=5000)

    def add(extra, **kwargs):
        body = {"operation": "add", "dish_id": "D0452", "additional_items": extra}
        return client.post("/api/cart/items", headers=h, json={**body, **kwargs})

    # Another restaurant, an unknown dish and an unsafe dish each leave the cart empty.
    assert add([{"dish_id": "D0001"}]).json()["code"] == "MIXED_RESTAURANTS"
    assert add([{"dish_id": "D9999"}]).status_code == 404
    menu = client.get("/api/restaurants/R019/menu", headers=h).json()["dishes"]["items"]
    allowed = {d["dish_id"] for d in menu}
    with connect() as db:
        blocked = db.execute(
            "select id from twiggy.dishes where restaurant_id='R019' and not id=any(%s) limit 1",
            (sorted(allowed),),
        ).fetchone()["id"]
    assert add([{"dish_id": blocked}]).status_code == 422
    assert client.get("/api/cart", headers=h).json()["lines"] == []

    cart = add([{"dish_id": "D0455", "quantity": 2}]).json()
    assert {x["dish_id"]: x["quantity"] for x in cart["lines"]} == {"D0452": 1, "D0455": 2}
    assert add([{"dish_id": "D0455"}], operation="set", quantity=1).status_code == 422
