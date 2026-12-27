"""Food concept embeddings, SQL preference store, polarity scoring, and safety checks."""

import math
import re
import string

from psycopg import Error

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


def recall(db, owner, text):
    """Scope and time first. Use exact SQL cosine in Supabase, equivalent local arithmetic without the extension."""
    topic = embed(text)
    slot = next((s for i, s in enumerate(SLOTS) if topic[19 + i]), "any")
    args = (owner, slot, MODEL)
    base = """ from twiggy.preference_facts where owner_id=%s and scope in ('any',%s)
            and model=%s and expires_at>clock_timestamp() order by (scope='any'),confirmed_at desc"""
    cols = "select scope,attribute,value,polarity,statement,features"
    text_low = (text or "").lower()
    text_tokens = {w.strip(string.punctuation) for w in text_low.split() if len(w.strip(string.punctuation)) >= 3}
    try:
        if (
            any(topic)
            and db.execute(
                "select 1 from pg_attribute where attrelid='twiggy.preference_facts'::regclass and attname='embedding' and not attisdropped"
            ).fetchone()
        ):
            with db.transaction():
                rows = db.execute(
                    cols
                    + ",1-(embedding operator(extensions.<=>) %s::real[]::extensions.vector) score"
                    + base,
                    (topic, *args),
                ).fetchall()
        else:
            rows = db.execute(cols + base, args).fetchall()
            for row in rows:
                feats = row.get("features")
                cos = cosine(topic, feats) if feats else 0.0
                val_low = row["value"].lower()
                lex = 1.0 if val_low in text_low else (
                    0.5 if any(tok in val_low for tok in text_tokens) else 0.0
                )
                row["score"] = max(cos, lex)
    except Error:
        rows = db.execute(cols + base, args).fetchall()
        for row in rows:
            val_low = row["value"].lower()
            row["score"] = float(
                val_low in text_low or any(tok in val_low for tok in text_tokens)
            )
    slot_generic = slot != "any" and any(
        w in text_low for w in ("usual", "favorite", "favourite", "preferred", "something for")
    )
    unique = {}
    for row in rows:
        if row["score"] >= 0.4 or (slot_generic and row["scope"] == slot):
            unique.setdefault(row["attribute"], row)
    return sorted(unique.values(), key=lambda x: -x["score"])[:3]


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
