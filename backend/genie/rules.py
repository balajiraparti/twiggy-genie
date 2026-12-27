"""A plain reading of a food request, used when no model can answer.

It only ever produces a search or a question. Changes to a cart or order are never guessed.
"""

import re

from .. import food
from .providers import DISHES, Plan

# Anything about an existing cart or order, or a dish that is not wanted, needs real understanding.
ABOUT_ORDERS = re.compile(
    r"\b(cancel|track|remove|delete|swap|replace|change|clear|status|last|previous|again|history"
    r"|remember|forget|instead|don'?t|do not|not)\b"
)
NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
COUNT = r"(\d{1,2}|" + "|".join(NUMBERS) + r")"
ALLERGENS = {
    "peanut": "peanut", "tree nut": "tree_nut", "gluten": "gluten", "dairy": "dairy",
    "milk": "dairy", "shellfish": "shellfish", "egg": "egg", "soy": "soy", "soya": "soy",
}
VAGUE = re.compile(r"\bsomething (nice|good|tasty|yummy|to eat)\b|\bi'?m hungry\b|\bi am hungry\b")
CUISINES = ("Chinese", "Street Food", "North Indian", "South Indian", "Healthy", "Seafood")


def read(text):
    """A search plan, or None when the request is not clearly a search for food."""
    raw = " ".join(text.casefold().split())
    if ABOUT_ORDERS.search(raw.replace("not spicy", "mild")):
        return None
    plan = {}
    price = re.search(r"(under|below|less than|within|upto|up to|max)\s*(?:₹|rs\.?\s*|inr\s*)?(\d{2,5})(?!\s*min)", raw)
    if price:
        plan["max_price"] = int(price[2])
    eta = re.search(r"(\d{1,3})\s*(?:min|mins|minutes)\b", raw)
    if eta:
        plan["max_eta_minutes"] = int(eta[1])
    if re.search(r"\b(non ?-?veg(etarian)?)\b", raw):
        plan["diet"] = "nonveg"
    elif "jain" in raw:
        plan["diet"] = "jain"
    elif re.search(r"\b(veg|vegetarian)\b", raw):
        plan["diet"] = "veg"
    avoid, rest = set(), raw
    for word, tag in ALLERGENS.items():
        item = rf"{word}s?"
        phrase = rf"\b(no|without|allergic to)\s+{item}\b|\b{item}[ -]free\b|\b{item} allergy\b"
        rest, found = re.subn(phrase, " ", rest)
        if found:
            avoid.add(tag)
    # An allergen being avoided must not be read as the dish wanted ("no peanuts").
    low = " ".join(food.corrected(rest))
    if avoid:
        plan["exclude_allergens"] = sorted(avoid)
    if re.search(r"\b(mild|not spicy)\b", raw):
        plan["max_spice"] = 2
    elif "spicy" in raw:
        plan["min_spice"] = 4

    # The longest dish name wins, so "mysore masala dosa" is not read as "dosa".
    named = [d for d in DISHES if f" {' '.join(food.words(d))} " in f" {low} "]
    # "Order from Curry Corner 12" names a restaurant. The search says if it doesn't exist.
    place = re.search(r"\bfrom (?:the )?((?:[a-z']+ ){1,3}\d{1,3})\b(?!\s*(?:min|rupees|rs\b))", raw)
    if named:
        plan["query"] = max(named, key=len)
    elif place:
        plan.update(query=place[1], restaurant_named=True)
    else:
        single = {w for d in DISHES for w in food.words(d)} - {"veg", "chicken", "masala", "rice"}
        hits = [w for w in low.split() if w in single | {"rice", "chicken"}]
        if hits:
            plan["query"] = " ".join(dict.fromkeys(hits))
    if "query" not in plan:
        course = next((food.COURSE_WORDS[w] for w in low.split() if w in food.COURSE_WORDS), "")
        if not course and re.search(r"\bfood\b", raw):
            course = "meal"
        cuisine = next((c for c in CUISINES if c.casefold() in raw), "")
        if cuisine:
            plan["cuisine"] = cuisine
        elif course:
            plan["course"] = course
    asked = re.search(r"\b(order|get|buy|send|want|have|add|show|find|suggest|need|craving|something)\b", raw)
    if not ({"query", "cuisine", "course", "min_spice", "max_price"} & set(plan)):
        # A vague craving gets the same question the model would ask.
        return Plan(intent="clarify", clarification="dish") if VAGUE.search(raw) else None
    if not asked and "query" not in plan and "course" not in plan and "cuisine" not in plan:
        return None
    count = re.search(rf"\bfor {COUNT}\b", raw) or (
        "query" in plan and re.search(rf"\b{COUNT}\b(?!\s*(?:min|rupees|rs\b))", raw.split(" for ₹")[0])
    )
    if count:
        value = NUMBERS.get(count[1]) or int(count[1])
        if value >= 1:
            plan["quantity"] = value
    plan["order_now"] = bool(re.search(r"\b(order|buy|send)\b", raw))
    return Plan(intent="search", **plan)
