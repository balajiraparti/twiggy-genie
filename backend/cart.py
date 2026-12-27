import secrets

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb

from . import geocode, hours
from . import responses as out
from .catalog import JOIN, conflicts, eta, locate, vegetarian
from .common import User, canonical, digest, failure
from .models import Edit, Profile

router = APIRouter()


def check_version(user, body):
    if (
        body.expected_version is not None
        and body.expected_version != user.row["version"]
    ):
        failure(409, "VERSION_CONFLICT", current_version=user.row["version"])


def tighten(old, new):
    rules = dict(old)
    if not new:
        return rules
    for field in ("max_total", "max_eta_minutes", "max_spice"):
        val = getattr(new, field)
        if val is not None:
            rules[field] = min(rules.get(field, val), val)
    rules["min_spice"] = max(old.get("min_spice", 0), new.min_spice)
    rules["exclude_allergens"] = sorted(
        set(old.get("exclude_allergens", []) + new.exclude_allergens)
    )
    if new.diet:
        rules["diets"] = sorted(set(old.get("diets", []) + [new.diet]))
    return rules


def dishes(user, ids):
    data = user.db.execute(
        JOIN + "where d.id=any(%s::text[]) order by d.id for share of d,r",
        (sorted(ids),),
    ).fetchall()
    if len(data) != len(ids):
        failure(404, "NOT_FOUND")
    return {d["id"]: d for d in hours.live(data)}


def snapshot(user):
    row = user.row
    restrictions = row["restrictions"]
    lines = []
    total = 0
    duration = 0
    blockers = []
    restaurant = None
    name = None
    for key, d in dishes(user, row["lines"]).items():
        if restaurant and d["restaurant_id"] != restaurant:
            failure(409, "REPLACE_REQUIRED")
        restaurant = d["restaurant_id"]
        name = d["restaurant_name"]
        qty = row["lines"][key]
        if not 1 <= qty <= 99:
            failure(422, "INVALID_QUANTITY")
        issues = conflicts(user.profile, d)
        if any(not vegetarian(d, diet) for diet in restrictions.get("diets", [])):
            issues.append("DIET_CONFLICT")
        if set(d["allergens"]).intersection(restrictions.get("exclude_allergens", [])):
            issues.append("ALLERGEN_CONFLICT")
        if (
            not restrictions.get("min_spice", 0)
            <= d["spice_level"]
            <= restrictions.get("max_spice", 5)
        ):
            issues.append("SPICE_CONFLICT")
        total += qty * d["price"]
        duration = max(duration, eta(user.profile, d))
        blockers.extend(issues)
        lines.append(
            dict(
                dish_id=key,
                name=d["name"],
                quantity=qty,
                unit_price=d["price"],
                line_total=qty * d["price"],
                allergens=d["allergens"],
                veg_type=d["veg_type"],
                spice_level=d["spice_level"],
                blockers=sorted(set(issues)),
            )
        )
    if duration > restrictions.get("max_eta_minutes", duration):
        blockers.append("ETA_EXCEEDED")
    hard = restrictions.get("max_total")
    if hard is not None and total > hard:
        blockers.append("TOTAL_EXCEEDED")
    budget = row["approved_budget"] or user.profile["budget"]
    if budget and total > budget:
        blockers.append("BUDGET_EXCEEDED")
    return dict(
        cart_id=str(row["cart_id"]),
        version=row["version"],
        restaurant_id=restaurant,
        restaurant_name=name,
        lines=lines,
        total=total,
        eta_minutes=duration or None,
        effective_cap=min([v for v in (budget, hard) if v is not None], default=None),
        blockers=list(dict.fromkeys(blockers)),
        constraints=restrictions,
    )


@router.get("/api/cart", response_model=out.Cart)
def view(user: User):
    return snapshot(user)


@router.put("/api/profile", response_model=out.ChangedProfile)
def update(body: Profile, user: User):
    if user.row["revision"] != body.expected_revision:
        failure(409, "STALE_REVISION", current_revision=user.row["revision"])
    profile = body.model_dump(exclude={"expected_revision"})
    # A location shared from the device ("manual") is never replaced by the typed address.
    if profile["location_source"] == "demo":
        point = geocode.locate_address(user.profile, profile)
        if point:
            profile.update(point, location_source="address")
    user.profile = locate(user.db, profile)
    user.db.execute(
        "update twiggy.accounts set profile=%s, revision=revision+1,version=version+1,review=null,offer=null,approved_budget=null where id=%s",
        (Jsonb(user.profile), user.id),
    )
    user.db.execute(
        "update twiggy.oauth_users set onboarding_complete=true where account_id=%s",
        (user.id,),
    )
    user.row["approved_budget"] = None
    return {
        "profile": dict(user.profile, revision=user.row["revision"] + 1),
        "cart_blockers": snapshot(user)["blockers"],
        "review_invalidated": bool(user.row["review"]),
    }


def offer(user, request, kind, fingerprint, amount, replace):
    data = dict(
        offer_id=secrets.token_urlsafe(24),
        fingerprint=fingerprint,
        amount=amount,
        kind=kind,
        replace=replace,
        expires=user.now().timestamp() + 300,
    )
    user.db.execute(
        "update twiggy.accounts set offer=%s where id=%s", (Jsonb(data), user.id)
    )
    return JSONResponse(
        dict(
            code=kind,
            message="Confirm the proposed change separately",
            request_id=request.state.trace,
            retryable=False,
            offer_id=data["offer_id"],
            proposed_total=amount,
        ),
        status_code=409 if kind == "REPLACE_REQUIRED" else 422,
    )


def edit(user, body, request):
    check_version(user, body)
    row = user.row
    before = row["lines"]
    lines = dict(before)
    op = body.operation
    key = body.dish_id
    replace = False
    if op in ("remove", "swap", "set") and key not in lines:
        failure(404, "NOT_FOUND")
    if op == "clear":
        lines.clear()
    elif op == "remove":
        lines.pop(key)
    elif op == "swap":
        target = body.replacement_dish_id
        if target == key:
            failure(422, "INVALID_SWAP")
        pair = dishes(user, {key, target})
        if pair[key]["restaurant_id"] != pair[target]["restaurant_id"]:
            failure(409, "REPLACE_REQUIRED")
        qty = lines.pop(key)
        lines[target] = lines.get(target, 0) + qty
    elif op == "set":
        lines[key] = body.quantity
    else:
        extras = body.additional_items
        options = dishes(user, set(lines) | {key} | {x.dish_id for x in extras})
        if any(
            options[x.dish_id]["restaurant_id"] != options[key]["restaurant_id"]
            for x in extras
        ):
            failure(422, "MIXED_RESTAURANTS")
        replace = bool(
            lines
            and options[next(iter(lines))]["restaurant_id"]
            != options[key]["restaurant_id"]
        )
        if replace:
            lines = {}
        lines[key] = lines.get(key, 0) + (body.quantity or 1)
        for x in extras:
            lines[x.dish_id] = lines.get(x.dish_id, 0) + x.quantity
    row["lines"] = lines
    rules = row["restrictions"] if lines else {}
    if replace:
        # A replaced cart is a new one. Its predecessor's price and time limits go with it.
        rules = {k: v for k, v in rules.items() if k in ("diets", "exclude_allergens")}
    row["restrictions"] = tighten(rules, body.constraints) if lines else {}
    row["version"] += 1
    # Taking food out never needs permission, and an overspend already approved still covers less.
    fewer = op in ("remove", "clear") or (op == "set" and body.quantity <= before[key])
    if not (fewer and lines):
        row["approved_budget"] = None
    cart = snapshot(user)
    amount = cart["total"]
    fp = digest(canonical([cart, user.row["revision"]]))
    prior = row["offer"]
    if body.offer_id:
        if (
            not prior
            or prior["offer_id"] != body.offer_id
            or prior["fingerprint"] != fp
            or prior["expires"] <= user.now().timestamp()
        ):
            failure(409, "STALE_OFFER")
        if prior["replace"] != (op == "replace_restaurant"):
            failure(409, "INVALID_OFFER")
    if not fewer:
        for block in cart["blockers"]:
            if block != "BUDGET_EXCEEDED":
                failure(422, block)
        if replace and op != "replace_restaurant":
            return offer(user, request, "REPLACE_REQUIRED", fp, amount, True)
        if "BUDGET_EXCEEDED" in cart["blockers"]:
            if not body.offer_id or prior["kind"] != "BUDGET_EXCEEDED":
                return offer(user, request, "BUDGET_EXCEEDED", fp, amount, replace)
            row["approved_budget"] = amount
            cart = snapshot(user)
    user.db.execute(
        """update twiggy.accounts set lines=%s,restrictions=%s,approved_budget=%s,
        version=version+1, review=null,offer=null where id=%s""",
        (Jsonb(lines), Jsonb(row["restrictions"]), row["approved_budget"], user.id),
    )
    record(user, op, before, lines)
    return cart


def record(user, operation, before, after):
    """Keep what each token's cart held, including dishes that later left it."""
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key, 0), after.get(key, 0)
        if old != new:
            user.db.execute(
                """insert into twiggy.cart_history(owner_id,cart_id,dish_id,dish_name,unit_price,
                operation,quantity_before,quantity_after)
                select %s,%s,id,name,price,%s,%s,%s from twiggy.dishes where id=%s""",
                (user.id, user.row["cart_id"], operation, old, new, key),
            )


@router.post("/api/cart/items", response_model=out.Edited)
def change(body: Edit, user: User, request: Request):
    return user.command(body, "cart", lambda: edit(user, body, request))
