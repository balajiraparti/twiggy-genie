"""Small, interpretable food embedding. Only explicit, allowlisted preferences persist."""

import math
import re

from psycopg import Error

from .providers import safe_message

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


def embed(text):
    words = set(re.findall(r"[a-z-]+", text.lower()))
    for phrase in ("south indian", "north indian", "street food"):
        if phrase in text.lower():
            words.add(phrase.replace(" ", "-"))
    return [float(bool(words.intersection(g.split()))) for g in GROUPS]


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) / max(
        1, math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    )


def preference(text):
    t = safe_message(text).lower()
    if re.search(
        r"\b(friend|guest|not|never|allerg\w*|avoid|today|tonight|without|don't|no|forget)\b",
        t,
    ):
        return None
    slot = next((s for s in SLOTS if s in t), "any")
    for c in CUISINES:
        if c.lower() in t:
            return (slot, "cuisine", c)
    for v in (
        "spicy",
        "mild",
        "crispy",
        "creamy",
        "tangy",
        "rice",
        "dosa",
        "noodles",
        "paneer",
        "chicken",
        "salad",
    ):
        if re.search(r"\b" + v + r"\b", t):
            val = v + " rice" if v in ("spicy", "mild") and "rice" in t else v
            return (
                slot,
                "spice"
                if v in ("spicy", "mild")
                else "texture"
                if v in ("crispy", "creamy", "tangy")
                else "food",
                val,
            )


def settings(db, owner, lock=False):
    return db.execute(
        "select enabled,generation from twiggy.memory_settings where owner_id=%s"
        + (" for update" if lock else ""),
        (owner,),
    ).fetchone() or {"enabled": False, "generation": 0}


def recall(db, owner, text):
    """Scope and time first. Use exact SQL cosine in Supabase, equivalent local arithmetic without the extension."""
    topic = embed(text)
    slot = next((s for i, s in enumerate(SLOTS) if topic[19 + i]), "any")
    args = (owner, slot, MODEL)
    base = """ from twiggy.preference_facts where owner_id=%s and scope in ('any',%s)
            and model=%s and expires_at>clock_timestamp() order by (scope='any'),confirmed_at desc"""
    cols = "select scope,attribute,value,features"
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
                row["score"] = cosine(topic, row["features"])
    except Error:
        rows = db.execute(cols + base, args).fetchall()
        for row in rows:
            row["score"] = float(row["value"].lower() in text.lower())
    unique = {}
    for row in rows:
        if not any(topic) or row["score"] >= 0.4 or row["scope"] == slot != "any":
            unique.setdefault(row["attribute"], row)
    return sorted(unique.values(), key=lambda x: -x["score"])[:3]


def save(db, ids, fact):
    scope, key, value = fact
    db.execute(
        """insert into twiggy.preference_facts(owner_id,conversation_id,turn_id,scope,attribute,value,features,model,expires_at)
        values(%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+interval '180 days')
        on conflict(owner_id,scope,attribute) do update set value=excluded.value,features=excluded.features,
        conversation_id=excluded.conversation_id,turn_id=excluded.turn_id,confirmed_at=excluded.confirmed_at,
        expires_at=excluded.expires_at,model=excluded.model,revision=twiggy.preference_facts.revision+1""",
        (*ids, scope, key, value, embed(value + " " + scope), MODEL),
    )


def score(item, facts):
    v = embed(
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
    return sum(cosine(v, f["features"]) for f in facts)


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
