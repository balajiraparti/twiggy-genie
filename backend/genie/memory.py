"""Food concept embeddings, SQL preference store, polarity scoring, and safety checks."""

import math
import re
import string

MODEL = "food-concepts-v1"
# Each coordinate represents a food concept, not a user or an identifier.
GROUPS = (
    "spicy fiery heat hot chilli peppery",
    "mild gentle low-spice bland",
    "rice pulao biryani",
    "dosa uttapam idli",
    "noodles chowmein hakka",
    "paneer cottage",
    "chicken poultry",
    "fish seafood prawns",
    "sweet dessert desserts",
    "chinese schezwan wok",
    "south-indian dosa idli sambar",
    "north-indian roti naan dal",
    "street-food chaat pani bhel",
    "healthy light salad",
    "crunchy crisp crispy",
    "creamy smooth",
    "sour tangy",
    "bread paratha naan",
    "snack snacks",
    "breakfast morning",
    "lunch midday",
    "dinner evening supper",
    "biryani biryanis",
    "curry gravy",
)
SLOTS = ("breakfast", "lunch", "dinner")
CUISINES = (
    "South Indian",
    "North Indian",
    "Chinese",
    "Street Food",
    "Biryani",
    "Healthy",
    "Desserts",
    "Seafood",
)
_CUISINE_MAP = {c.casefold(): c for c in CUISINES}
_SPICE_VALUES = {
    "mild",
    "spicy",
    "mild rice",
    "spicy rice",
    "medium spice",
    "less spicy",
    "extra spicy",
    "low spice",
    "hot",
}
_TEXTURE_VALUES = {
    "crispy",
    "creamy",
    "tangy",
    "crunchy",
    "sweet",
    "savory",
    "savoury",
    "smoky",
    "light",
    "rich",
    "sour",
}
_UNSAFE_PREF_RE = re.compile(
    r"\b(?:"
    r"veg|vegetarian|vegan|jain|eggetarian|nonveg|non-veg|"
    r"peanut|peanuts|tree_nut|tree nuts?|gluten|dairy|lactose|shellfish|egg|eggs|soy|soya|"
    r"allergy|allergies|allergic|allergen|intolerant|medical|diabetes|diabetic|"
    r"address|phone|email|password|token|secret|budget|rupee|rupees|inr|"
    r"friend|guest|gift|tonight only"
    r")\b",
    re.IGNORECASE,
)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def embed(text):
    words = {word.strip(string.punctuation) for word in text.lower().split()}
    for phrase in ("south indian", "north indian", "street food"):
        if phrase in text.lower():
            words.add(phrase.replace(" ", "-"))
    return [float(bool(words.intersection(g.split()))) for g in GROUPS]


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) / max(
        1, math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    )


def slug(text: str) -> str:
    return _SLUG_RE.sub("_", text.strip().lower()).strip("_") or "item"


def is_safe_preference(value: str, statement: str = "") -> bool:
    combined = f"{value} {statement}".strip()
    if not value or not value.strip():
        return False
    if "₹" in combined or "@" in combined or "http" in combined.casefold():
        return False
    return not _UNSAFE_PREF_RE.search(combined)


def normalize_preference(
    scope: str,
    value: str,
    *,
    category: str | None = None,
    polarity: str = "like",
    statement: str | None = None,
):
    cleaned = " ".join(value.strip().split())
    low = cleaned.casefold()
    if low in _CUISINE_MAP:
        cleaned = _CUISINE_MAP[low]
        category = category or "cuisine"
    elif low in _SPICE_VALUES:
        category = "spice"
    elif low in _TEXTURE_VALUES:
        category = category or "texture"
    else:
        category = category or "dish"
    attribute = "spice" if category == "spice" else f"{category}:{slug(cleaned)}"
    pol = "dislike" if polarity == "dislike" else "like"
    stmt = (
        " ".join(statement.strip().split())
        if statement and statement.strip()
        else (
            f"{'Dislikes' if pol == 'dislike' else 'Prefers'} {cleaned}"
            + (f" for {scope}" if scope != "any" else "")
        )
    )
    return {
        "scope": scope,
        "category": category,
        "attribute": attribute,
        "polarity": pol,
        "value": cleaned,
        "subject": cleaned,
        "statement": stmt,
    }


def settings(db, owner, lock=False):
    return db.execute(
        "select enabled,generation from twiggy.memory_settings where owner_id=%s"
        + (" for update" if lock else ""),
        (owner,),
    ).fetchone() or {"enabled": True, "generation": 0}


def save(db, ids, fact, *, inferred=False):
    if len(fact) == 3:
        scope, key, value = fact
        polarity, statement = "like", None
    else:
        scope, key, value, polarity, statement = fact[:5]
    db.execute(
        """insert into twiggy.preference_facts(owner_id,conversation_id,turn_id,scope,attribute,value,polarity,statement,features,model,expires_at)
        values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+interval '180 days')
        on conflict(owner_id,scope,attribute) do update set value=excluded.value,polarity=excluded.polarity,statement=excluded.statement,features=excluded.features,
        conversation_id=excluded.conversation_id,turn_id=excluded.turn_id,confirmed_at=excluded.confirmed_at,
        expires_at=excluded.expires_at,model=excluded.model,revision=twiggy.preference_facts.revision+1 where not %s""",
        (*ids, scope, key, value, polarity, statement, embed(value + " " + scope), MODEL, inferred),
    )


def supersede(db, owner, seq, attribute, value, polarity):
    """A taste stated in general replaces an older, contrary one kept for a single meal.

    Returns the (scope, attribute) pairs removed, so their store copies can go too.
    """

    def leaning(value, polarity):
        if attribute != "spice":
            return polarity
        mild = value.casefold() in ("mild", "mild rice", "less spicy", "low spice", "medium spice")
        return "mild" if mild == (polarity == "like") else "hot"

    rows = db.execute(
        """select f.scope,f.value,f.polarity from twiggy.preference_facts f
        join twiggy.turns t using(owner_id,conversation_id,turn_id)
        where f.owner_id=%s and f.attribute=%s and f.scope<>'any' and t.seq<%s""",
        (owner, attribute, seq),
    ).fetchall()
    stale = [
        (row["scope"], attribute)
        for row in rows
        if leaning(row["value"], row["polarity"]) != leaning(value, polarity)
    ]
    for scope, _ in stale:
        db.execute(
            "delete from twiggy.preference_facts where owner_id=%s and scope=%s and attribute=%s",
            (owner, scope, attribute),
        )
    return stale


def score(item, facts):
    item_text = (
        item["name"]
        + " "
        + item["cuisine"]
        + (
            " spicy"
            if item["spice_level"] >= 4
            else " mild"
            if item["spice_level"] <= 2
            else ""
        )
    )
    v = embed(item_text)
    item_low = item_text.lower()
    total = 0.0
    for f in facts:
        weight = -1.0 if f.get("polarity") == "dislike" else 1.0
        feats = f.get("features") or embed(f["value"] + " " + f.get("scope", "any"))
        sim = cosine(v, feats)
        val_low = f["value"].lower()
        if val_low in item_low:
            sim = max(sim, 0.75)
        else:
            words = [w for w in val_low.split() if len(w) >= 3]
            if words and any(w in item_low for w in words):
                sim = max(sim, 0.45)
        total += weight * sim
    return total


def expire(db, owner):
    db.execute(
        "delete from twiggy.preference_facts where owner_id=%s and expires_at<=clock_timestamp()",
        (owner,),
    )
    db.execute(
        "delete from twiggy.episodes where owner_id=%s and ended_at<clock_timestamp()-interval '30 days'",
        (owner,),
    )
    db.execute(
        "update twiggy.turns set events='[]' where owner_id=%s and finished_at<clock_timestamp()-interval '7 days' and events<>'[]'",
        (owner,),
    )
