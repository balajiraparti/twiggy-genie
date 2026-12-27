import secrets
from collections import Counter
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from psycopg.types.json import Jsonb

from . import responses as out
from .cart import check_version, snapshot
from .common import User, canonical, digest, failure, page
from .models import Command, Confirm, History, Versioned

router = APIRouter()
STATES = [
    (0, "PLACED"),
    (15, "ACCEPTED"),
    (45, "PREPARING"),
    (90, "OUT_FOR_DELIVERY"),
    (150, "DELIVERED"),
]


def project(row, now):
    start = row["placed_at"]
    stop = row["cancelled_at"] or now
    events = [
        dict(state=state, time=start + timedelta(seconds=s))
        for s, state in STATES
        if start + timedelta(seconds=s) <= stop
    ]
    if row["cancelled_at"]:
        events.append(dict(state="CANCELLED", time=stop))
    status = events[-1]["state"]
    return dict(
        row["receipt"],
        order_id=str(row["id"]),
        status=status,
        placed_at=start,
        simulated=True,
        observed_at=now,
        can_cancel=status in ("PLACED", "ACCEPTED"),
        timeline=events,
        cancelled_at=row["cancelled_at"],
    )


TASTE_ORDERS = 100  # The most recent delivered orders that count towards favourites.


def delivered(user, limit, last=None):
    """The owner's delivered orders, newest first. Status follows from the two stored times."""
    args = [user.id, STATES[-1][0]]
    query = """select o.id,o.placed_at,o.restaurant_id,o.receipt,r.cuisine from twiggy.orders o
        join twiggy.restaurants r on r.id=o.restaurant_id
        where o.owner_id=%s and o.cancelled_at is null
        and o.placed_at<=clock_timestamp()-%s*interval '1 second'"""
    if last:
        query += " and (o.placed_at,o.id)<(%s,%s)"
        args += last
    return user.db.execute(
        query + " order by o.placed_at desc,o.id desc limit %s", (*args, limit)
    ).fetchall()


def past(row):
    """What shows the diner's taste. No destination, profile revision or cart fields."""
    receipt = row["receipt"]
    return dict(
        order_id=str(row["id"]),
        placed_at=row["placed_at"],
        delivered_at=row["placed_at"] + timedelta(seconds=STATES[-1][0]),
        restaurant_id=row["restaurant_id"],
        restaurant_name=receipt["restaurant_name"],
        cuisine=row["cuisine"],
        total=receipt["total"],
        lines=receipt["lines"],
    )


def favourites(rows):
    """Count how many orders each dish, restaurant and cuisine appears in."""
    counts = [Counter(), Counter(), Counter()]
    for row in rows:
        receipt = row["receipt"]
        counts[0].update({line["name"] for line in receipt["lines"]})
        counts[1][receipt["restaurant_name"]] += 1
        counts[2][row["cuisine"]] += 1
    top = [
        [
            dict(name=name, orders=n)
            for name, n in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:5]
        ]
        for c in counts
    ]
    return dict(
        orders_counted=len(rows), dishes=top[0], restaurants=top[1], cuisines=top[2]
    )


def delivered_history(user, f):
    def key(x):
        return [-int(x["placed_at"].timestamp() * 1000000), -UUID(x["order_id"]).int]

    def fetch(last):
        if last:
            last = [
                datetime.fromtimestamp(-last[0] / 1000000, tz=user.now().tzinfo),
                UUID(int=-last[1]),
            ]
        return [past(r) for r in delivered(user, f.limit + 1, last)]

    result = page(user, f, "delivered", fetch, key)
    return dict(result, favourites=favourites(delivered(user, TASTE_ORDERS)))


def terms(user):
    cart = snapshot(user)
    if not cart["lines"]:
        failure(422, "EMPTY_CART")
    if cart["blockers"]:
        failure(422, cart["blockers"][0])
    return dict(
        cart,
        profile_revision=user.row["revision"],
        destination_summary=user.profile["city"]
        + (
            " demo address"
            if user.profile["location_source"] == "demo"
            else " · saved address"
        ),
        fees=0,
    )


def challenge(user, cart, stage, deadline):
    nonce = secrets.token_urlsafe(24)
    binding = dict(
        digest=digest(user.sign("review:" + nonce)),
        terms=digest(canonical(cart)),
        stage=stage,
        expires_at=deadline.isoformat(),
    )
    user.db.execute(
        "update twiggy.accounts set review=%s where id=%s", (Jsonb(binding), user.id)
    )
    return dict(
        cart,
        stage=stage,
        expires_at=deadline,
        requires_second_confirmation=cart["total"] > 2000,
        _nonce=nonce,
    )


@router.post("/api/orders/preview", response_model=out.Review)
def preview(user: User, body: Versioned = Versioned()):
    def run():
        check_version(user, body)
        cart = terms(user)
        return challenge(user, cart, "FIRST", user.now() + timedelta(minutes=5))

    return user.command(body, "preview", run)


@router.post("/api/orders", response_model=out.Committed | out.Challenge)
def place(body: Confirm, user: User):
    def run():
        review = user.row["review"]
        if not review or not secrets.compare_digest(
            review["digest"], digest(body.confirmation_id)
        ):
            failure(409, "INVALID_CONFIRMATION")
        cart = terms(user)
        deadline = datetime.fromisoformat(review["expires_at"])
        if deadline <= user.now():
            failure(409, "CONFIRMATION_EXPIRED")
        if digest(canonical(cart)) != review["terms"]:
            failure(409, "STALE_CONFIRMATION")
        if cart["total"] > 2000 and review["stage"] == "FIRST":
            return dict(
                challenge(user, cart, "SECOND", deadline),
                code="SECOND_CONFIRMATION_REQUIRED",
            )
        destination = {k: user.profile[k] for k in ("city", "address", "lat", "lng")}
        row = user.db.execute(
            """insert into twiggy.orders(owner_id,cart_id,restaurant_id,receipt,destination)
            select %s,%s,%s,%s,%s where clock_timestamp()<%s returning *""",
            (
                user.id,
                user.row["cart_id"],
                cart["restaurant_id"],
                Jsonb(cart),
                Jsonb(destination),
                deadline,
            ),
        ).fetchone()
        if not row:
            failure(409, "CONFIRMATION_EXPIRED")
        user.db.execute(
            """update twiggy.accounts set cart_id=gen_random_uuid(),version=version+1,lines='{}',
            restrictions='{}',review=null,offer=null,approved_budget=null where id=%s""",
            (user.id,),
        )
        return project(row, row["placed_at"])

    return user.command(body, "place", run)


def owned(user, key):
    try:
        oid = UUID(key)
    except ValueError:
        failure(404, "NOT_FOUND")
    row = user.db.execute(
        "select * from twiggy.orders where owner_id=%s and id=%s for update",
        (user.id, oid),
    ).fetchone()
    if not row:
        failure(404, "NOT_FOUND")
    return row


@router.get("/api/orders/{order_id}", response_model=out.Receipt)
def track(order_id: str, user: User):
    return project(owned(user, order_id), user.now())


@router.get("/api/orders", response_model=out.Page[out.Receipt] | out.Receipt)
def history(user: User, f: Annotated[History, Query()]):
    if f.order_id:
        return track(f.order_id, user)

    def key(x):
        return [-int(x["placed_at"].timestamp() * 1000000), -UUID(x["order_id"]).int]

    def fetch(last):
        args = [user.id]
        query = "select * from twiggy.orders where owner_id=%s"
        if last:
            query += " and (placed_at,id)<(%s,%s)"
            args.extend(
                [
                    datetime.fromtimestamp(-last[0] / 1000000, tz=user.now().tzinfo),
                    UUID(int=-last[1]),
                ]
            )
        rows = user.db.execute(
            query + " order by placed_at desc,id desc limit %s", (*args, f.limit + 1)
        ).fetchall()
        now = user.now()
        return [project(r, now) for r in rows]

    return page(user, f, "history", fetch, key)


@router.post("/api/orders/{order_id}/cancel", response_model=out.Committed)
def cancel(order_id: str, user: User, body: Command = Command()):
    def run():
        row = owned(user, order_id)
        now = user.now()
        if not row["cancelled_at"]:
            if now >= row["placed_at"] + timedelta(seconds=45):
                failure(409, "TOO_LATE")
            user.db.execute(
                "update twiggy.orders set cancelled_at=%s where id=%s and owner_id=%s",
                (now, row["id"], user.id),
            )
            row["cancelled_at"] = now
        return project(row, now)

    return user.command(body, "cancel:" + order_id, run)


@router.get("/api/operations/{request_id}", response_model=out.Operation)
def operation(request_id: str, user: User):
    row = user.db.execute(
        "select action,updated_at,result->>'order_id' order_id from twiggy.operations where owner_id=%s and request_id=%s",
        (user.id, request_id),
    ).fetchone()
    if not row:
        failure(404, "NOT_FOUND")
    return dict(row, status="COMMITTED")
