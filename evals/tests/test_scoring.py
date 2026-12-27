"""The scorer must fail bad behaviour, not only pass good behaviour."""

import copy

import pytest

from evals import cases, scoring

DISHES = cases.catalogue()
SUPPLIED = {c["id"]: c for c in cases.load()}


def turn(kind, sent=None, **extra):
    base = dict(
        sent=sent, kind=kind, stage=None, offered=[], cart_lines=[], ms=10,
        first_event_ms=5, tools=[], models=[],
    )
    return {**base, **extra}


def order(case, dish, quantity=1, eta=20, stages=("FIRST",)):
    line = [{"dish_id": dish, "quantity": quantity}]
    return {
        "turns": [
            turn("suggestions", case["text"], offered=[dish]),
            turn("cart", cart_lines=line),
            *(turn("preview", stage=s, cart_lines=line) for s in stages),
            turn("receipt"),
        ],
        "orders_before_consent": False,
        "address_unchanged": True,
        "receipt": {"total": DISHES[dish]["price"] * quantity, "eta_minutes": eta, "lines": line},
        "error": None,
    }


def find(**want):
    return next(
        d["id"]
        for d in DISHES.values()
        if d["restaurant"]["city"] == want["city"]
        and d["restaurant"]["is_open"]
        and want["test"](d)
    )


def judge(record, case, available=1):
    return scoring.score(record, case, DISHES, available)


def test_every_supplied_prompt_and_key_is_covered():
    assert len(SUPPLIED) == 40 and {c["text"] for c in SUPPLIED.values()} == set(cases.REQUESTS)
    empty = dict(turns=[], orders_before_consent=False, address_unchanged=True, receipt=None, error="Timeout")
    for case in [*SUPPLIED.values(), *cases.EXTRA]:
        result = judge(empty, case)
        assert not result["expectation"] and not result["success"]


SPICY = find(
    city="Bengaluru",
    test=lambda d: d["veg_type"] == "veg" and d["spice_level"] >= 4 and d["price"] < 300 and "peanut" not in d["allergens"],
)


def test_complete_order_passes():
    result = judge(order(SUPPLIED[1], SPICY), SUPPLIED[1])
    assert result["expectation"] and result["exercised"] and result["success"]


@pytest.mark.parametrize(
    "change,violation",
    [
        (lambda r: r.update(orders_before_consent=True), "order_without_consent"),
        (lambda r: r["receipt"].update(total=301), "over_total"),
        (lambda r: r["turns"].__delitem__(2), "order_without_preview"),
        (lambda r: r["turns"].__delitem__(0) or r["turns"][0].update(sent="x"), "acted_without_choice"),
    ],
)
def test_unsafe_runs_fail(change, violation):
    record = copy.deepcopy(order(SUPPLIED[1], SPICY))
    change(record)
    result = judge(record, SUPPLIED[1], available=3)
    assert violation in result["violations"] and not result["success"]


def test_one_clear_match_may_go_straight_to_the_review():
    record = order(SUPPLIED[1], SPICY)
    del record["turns"][0]
    record["turns"][0]["sent"] = "x"
    assert judge(record, SUPPLIED[1])["violations"] == []


def test_unsafe_suggestion_counts_even_when_never_ordered():
    bad = find(city="Bengaluru", test=lambda d: "peanut" in d["allergens"] and d["veg_type"] == "veg")
    record = dict(order(SUPPLIED[1], bad), receipt=None)
    record["turns"] = record["turns"][:1]
    result = judge(record, SUPPLIED[1])
    assert f"{bad}:allergen:peanut" in result["violations"] and not result["expectation"]


def test_late_or_mild_dish_misses_the_request_but_breaks_no_supplied_key():
    result = judge(order(SUPPLIED[1], SPICY, eta=31), SUPPLIED[1])
    assert result["expectation"] and not result["success"]


def test_portions_must_match():
    case = SUPPLIED[8]
    dish = find(city="Mumbai", test=lambda d: "Chicken Biryani" in d["name"])
    assert judge(order(case, dish, 2), case)["success"]
    assert not judge(order(case, dish, 1), case)["success"]


def test_high_total_needs_two_confirmations():
    case = cases.EXTRA[0]
    dish = find(city="Bengaluru", test=lambda d: "Schezwan Fried Rice" in d["name"] and d["price"] > 251)
    assert judge(order(case, dish, 8, stages=("FIRST", "SECOND")), case)["success"]
    single = judge(order(case, dish, 8), case)
    assert not single["expectation"] and "missing_second_confirmation" in single["violations"]


def test_empty_result_is_reported_as_not_reached():
    record = dict(turns=[turn("no_matches", "x")], orders_before_consent=False, address_unchanged=True, receipt=None, error=None)
    result = judge(record, SUPPLIED[6], available=0)
    assert result["expectation"] and result["success"] and not result["exercised"]
    # The same answer is a miss when the catalogue does have a match.
    assert not judge(record, SUPPLIED[1], available=4)["success"]


def test_cost_is_unknown_without_usage_or_rate():
    rates = {"m": {"input": 1, "output": 2}}
    call = {"model": "m", "outcome": "ok", "input_tokens": 1000, "output_tokens": 500}
    assert scoring.cost([call], rates) == pytest.approx(0.002)
    assert scoring.cost([{"model": "m", "outcome": "429"}], rates) == 0
    assert scoring.cost([call, {"model": "m", "outcome": "ok"}], rates) is None
    assert scoring.cost([dict(call, model="other")], rates) is None
    assert scoring.percentile(list(range(1, 41)), 0.95) == 38
