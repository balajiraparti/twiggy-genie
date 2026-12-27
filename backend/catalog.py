import math
import secrets
from typing import Annotated

from fastapi import APIRouter, Query, Request
from psycopg.types.json import Jsonb

from . import food, hours
from . import responses as out
from .common import User, allow_token, digest, failure, page, pool
from .models import Filters, MenuFilters, Signup

router = APIRouter()


def locate(db, p):
    if p.get("location_source", "demo") == "demo":
        point = db.execute(
            "select avg(lat) lat,avg(lng) lng from twiggy.restaurants where city=%s",
            (p["city"],),
        ).fetchone()
        if point["lat"] is None:
            failure(503, "CATALOGUE_UNAVAILABLE")
        p.update(point, location_source="demo")
    return p


@router.post("/api/eval/token", response_model=out.Token)
def issue(body: Signup, request: Request):
    allow_token()
    token = secrets.token_urlsafe(32)
    with pool(request).connection() as db:
        profile = locate(
            db,
            dict(
                body.model_dump(),
                address=body.city + " demo address",
                allergens_acknowledged=True,
            ),
        )
        user = db.execute(
            "insert into twiggy.accounts(token_digest,expires_at,profile) values(%s,clock_timestamp()+interval '24 hours',%s) returning id",
            (digest(token), Jsonb(profile)),
        ).fetchone()
        db.execute("select set_config('twiggy.owner_id',%s,true)", (str(user["id"]),))
        db.execute(
            "insert into twiggy.memory_settings(owner_id,enabled) values(%s,true)",
            (user["id"],),
        )
    return {"token": token}


@router.get("/api/profile", response_model=out.ProfileResult)
def profile(user: User):
    oauth_row = user.db.execute(
        "select onboarding_complete from twiggy.oauth_users where account_id=%s",
        (user.id,),
    ).fetchone()
    return {
        "profile": dict(user.profile, revision=user.row["revision"]),
        "onboarding_complete": bool(oauth_row["onboarding_complete"]) if oauth_row else True,
    }


def vegetarian(d, diet):
    return {
        "veg": d["veg_type"] == "veg",
        "jain": d["jain_friendly"] and d["veg_type"] == "veg",
        "eggetarian": d["veg_type"] != "nonveg",
        "nonveg": True,
    }[diet]


def travel(km):
    return math.ceil(km * 3)


def eta(p, d):
    lat, other = map(math.radians, (p["lat"], d["lat"]))
    a = (
        math.sin((lat - other) / 2) ** 2
        + math.cos(lat)
        * math.cos(other)
        * math.sin(math.radians(p["lng"] - d["lng"]) / 2) ** 2
    )
    return d["prep_minutes"] + travel(12742 * math.asin(min(1, math.sqrt(a))))


def conflicts(p, d):
    out = []
    if not d["is_open"]:
        out.append("CLOSED")
    if p["city"] != d["city"]:
        out.append("OUTSIDE_CITY")
    if not vegetarian(d, p["diet"]):
        out.append("DIET_CONFLICT")
    if set(p["allergens"]).intersection(d["allergens"]):
        out.append("ALLERGEN_CONFLICT")
    return out


JOIN = """select d.*, r.city,r.name as restaurant_name,r.cuisine,r.is_open,r.open_hours,r.lat,r.lng,r.rating as restaurant_rating
from twiggy.dishes d join twiggy.restaurants r on r.id=d.restaurant_id """


def ranked(user, f, rid=None):
    condition = "r.id=%s" if rid else "r.city=%s and r.is_open"
    rows = user.db.execute(
        JOIN + "where " + condition, (rid or user.profile["city"],)
    ).fetchall()
    if rid and (not rows or rows[0]["city"] != user.profile["city"]):
        failure(404, "NOT_FOUND")
    # A menu stays readable after hours, marked closed. Search leaves closed restaurants out.
    rows = hours.live(rows)
    if not rid:
        rows = [d for d in rows if d["is_open"]]
    result = []
    for d in rows:
        minutes = eta(user.profile, d)
        if (
            set(conflicts(user.profile, d)) - {"CLOSED"}
            or f.course
            and f.course not in food.courses(d["name"])
            or f.cuisine
            and f.cuisine.casefold() != d["cuisine"].casefold()
            or f.veg_only
            and d["veg_type"] != "veg"
            or d["restaurant_rating"] < f.min_rating
            or d["rating"] < f.min_dish_rating
            or not f.min_spice <= d["spice_level"] <= f.max_spice
            or f.max_price
            and d["price"] > f.max_price
            or f.max_eta_minutes
            and minutes > f.max_eta_minutes
            or set(f.exclude_allergens).intersection(d["allergens"])
        ):
            continue
        item = {
            k: d[k]
            for k in (
                "name",
                "veg_type",
                "spice_level",
                "jain_friendly",
                "prep_minutes",
                "price",
                "rating",
                "allergens",
                "restaurant_id",
            )
        }
        result.append(
            dict(item, dish_id=d["id"], eta_minutes=minutes, eligible=d["is_open"])
        )
    found = food.search(rows, f.query)
    relevance = lambda d: found[d["dish_id"]]  # noqa: E731
    result = [d for d in result if d["dish_id"] in found]
    return rows, sorted(result, key=lambda d: [-relevance(d), *rank(d)]), found


def rank(d):
    return [-d["rating"], d["eta_minutes"], d["price"], d["dish_id"]]


def summary(d):
    return dict(
        restaurant_id=d["restaurant_id"],
        name=d["restaurant_name"],
        city=d["city"],
        cuisine=d["cuisine"],
        rating=d["restaurant_rating"],
        is_open=d["is_open"],
    )


@router.get("/api/restaurants", response_model=out.Page[out.Match])
def search(user: User, f: Annotated[Filters, Query()]):
    rows, dishes, found = ranked(user, f)
    places = {r["restaurant_id"]: dict(summary(r), matching_dishes=[]) for r in rows}
    ordered = {}
    for d in dishes:
        key = d["restaurant_id"]
        ordered.setdefault(key, places[key])["matching_dishes"].append(d)
    return page(
        user,
        f,
        "search",
        list(ordered.values()),
        lambda x: [-found[x["matching_dishes"][0]["dish_id"]], *rank(x["matching_dishes"][0])],
    )


@router.get("/api/restaurants/{restaurant_id}/menu", response_model=out.Menu)
def menu(restaurant_id: str, user: User, f: Annotated[MenuFilters, Query()]):
    rows, dishes, found = ranked(user, f, restaurant_id)
    return {
        "restaurant": summary(rows[0]),
        "dishes": page(
            user, f, "menu:" + restaurant_id, dishes, lambda d: [-found[d["dish_id"]], *rank(d)]
        ),
    }
