"""What the catalogue's dishes are, and how typed words find them.

The dataset has dish names but no food type, so the 46 names are classified here by hand.
"""

import math
import re
from difflib import get_close_matches

from .hours import live

# sweet: dessert. snack: a bite or street food. meal: fills you up. light: easy on the stomach.
COURSES = {
    "Aloo Paratha": ("meal",), "Bhel Puri": ("snack", "light"), "Butter Chicken": ("meal",),
    "Chettinad Chicken": ("meal",), "Chicken Kathi Roll": ("snack", "meal"),
    "Chilli Paneer": ("snack", "meal"), "Chocolate Brownie": ("sweet",), "Chole Bhature": ("meal",),
    "Crab Masala": ("meal",), "Dabeli": ("snack",), "Dal Makhani": ("meal",),
    "Egg Biryani": ("meal",), "Egg Fried Rice": ("meal",), "Fish Fry": ("meal", "snack"),
    "Fruit Custard": ("sweet",), "Grilled Chicken Bowl": ("meal", "light"), "Gulab Jamun": ("sweet",),
    "Hyderabadi Chicken Biryani": ("meal",), "Idli Sambar": ("meal", "light"),
    "Jeera Rice": ("meal",), "Kadai Paneer": ("meal",), "Kung Pao Chicken": ("meal",),
    "Lemon Rice": ("meal", "light"), "Masala Dosa": ("meal",), "Medu Vada": ("snack",),
    "Millet Khichdi": ("meal", "light"), "Mutton Biryani": ("meal",), "Mysore Masala Dosa": ("meal",),
    "Paneer Biryani": ("meal",), "Paneer Butter Masala": ("meal",),
    "Paneer Tikka Salad": ("meal", "light"), "Pani Puri": ("snack",), "Pav Bhaji": ("snack", "meal"),
    "Peanut Chikki": ("sweet",), "Prawn Curry": ("meal",), "Quinoa Salad": ("meal", "light"),
    "Rasmalai": ("sweet",), "Rava Upma": ("meal", "light"), "Rogan Josh": ("meal",),
    "Schezwan Fried Rice": ("meal",), "Sprouts Chaat": ("snack", "light"), "Vada Pav": ("snack",),
    "Veg Dum Biryani": ("meal",), "Veg Hakka Noodles": ("meal",), "Veg Manchurian": ("snack", "meal"),
    "Veg Thali (Coastal)": ("meal",),
}
# How each dish usually tastes. General kitchen knowledge, not a claim about one restaurant's
# recipe, so it only helps to rank and judge. It is never shown and never used for safety.
TASTES = {
    "Aloo Paratha": "savoury, buttery, soft spiced potato filling",
    "Bhel Puri": "tangy, crunchy, sweet and sour, fresh",
    "Butter Chicken": "creamy, rich, mildly sweet tomato gravy",
    "Chettinad Chicken": "fiery, peppery, aromatic roasted masala gravy",
    "Chicken Kathi Roll": "smoky, juicy, masala wrap",
    "Chilli Paneer": "hot, garlicky, sticky sauce",
    "Chocolate Brownie": "sweet, rich, chocolatey, fudgy",
    "Chole Bhature": "tangy, hearty masala chickpeas with fluffy fried bread",
    "Crab Masala": "rich, spiced coastal masala gravy",
    "Dabeli": "sweet, tangy, crunchy, spiced potato bun",
    "Dal Makhani": "creamy, smoky, slow cooked, comforting",
    "Egg Biryani": "aromatic, masala rice",
    "Egg Fried Rice": "savoury, smoky, light seasoning",
    "Fish Fry": "crisp, spiced, coastal masala crust",
    "Fruit Custard": "sweet, cool, creamy, fruity",
    "Grilled Chicken Bowl": "smoky, lean, fresh, simple seasoning",
    "Gulab Jamun": "very sweet, soft, syrupy",
    "Hyderabadi Chicken Biryani": "aromatic, bold masala, layered rice",
    "Idli Sambar": "soft, steamed, gentle, tangy lentil stew",
    "Jeera Rice": "plain, fragrant cumin rice, gentle",
    "Kadai Paneer": "robust, peppery masala gravy",
    "Kung Pao Chicken": "hot, sweet and sour, nutty sauce",
    "Lemon Rice": "tangy, citrus, light, gentle",
    "Masala Dosa": "crisp, savoury, spiced potato filling",
    "Medu Vada": "crisp outside, soft inside, savoury",
    "Millet Khichdi": "soft, plain, gentle, comforting, wholesome",
    "Mutton Biryani": "aromatic, rich, bold masala, layered rice",
    "Mysore Masala Dosa": "crisp, fiery red chutney, spiced potato filling",
    "Paneer Biryani": "aromatic, masala, layered rice",
    "Paneer Butter Masala": "creamy, rich, mildly sweet tomato gravy",
    "Paneer Tikka Salad": "smoky, fresh, crunchy",
    "Pani Puri": "tangy, crunchy, spicy mint water",
    "Pav Bhaji": "buttery, tangy, spiced vegetable mash",
    "Peanut Chikki": "sweet, crunchy, nutty, jaggery",
    "Prawn Curry": "coastal, tangy, coconut style masala gravy",
    "Quinoa Salad": "fresh, light, lemony, plain",
    "Rasmalai": "sweet, soft, milky, cool",
    "Rava Upma": "soft, plain, savoury, gentle",
    "Rogan Josh": "rich, warm, aromatic masala gravy",
    "Schezwan Fried Rice": "hot, garlicky, saucy",
    "Sprouts Chaat": "tangy, fresh, crunchy, light",
    "Vada Pav": "garlicky, spiced potato fritter bun",
    "Veg Dum Biryani": "aromatic, masala, layered rice",
    "Veg Hakka Noodles": "savoury, smoky, light seasoning",
    "Veg Manchurian": "savoury, garlicky, sticky sauce",
    "Veg Thali (Coastal)": "varied, homely, mild coastal curries",
}
COURSE_WORDS = {
    "dessert": "sweet", "sweet": "sweet", "mithai": "sweet", "snack": "snack",
    "meal": "meal", "lunch": "meal", "dinner": "meal", "light": "light",
}
# How people spell it, and how the menu does.
SPELLINGS = {
    "biriyani": "biryani", "briyani": "biryani", "biriani": "biryani", "panner": "paneer",
    "panir": "paneer", "jamoon": "jamun", "dosai": "dosa", "dhosa": "dosa", "vadapav": "vada pav",
    "panipuri": "pani puri", "golgappa": "pani puri", "pavbhaji": "pav bhaji", "idly": "idli",
    "chowmein": "noodles", "rasagulla": "rasmalai", "ras malai": "rasmalai", "chiken": "chicken",
}
# Words that describe a request and need not appear in a dish name.
OPTIONAL = {"veg", "vegetarian", "food", "dish", "item", "some", "a", "the", "please", "plate", "of"}
SIZE = re.compile(r" \((?:Combo|Large|Regular|Special)\)$")


def base(name):
    return SIZE.sub("", name)


def courses(name):
    return COURSES.get(base(name), ("meal",))


def tastes(name):
    return TASTES.get(base(name), "")


def heat(level):
    return "hot" if level >= 4 else "mild" if level <= 2 else "medium"


def _singular(word):
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def words(text):
    return [_singular(w) for w in re.findall(r"[a-z0-9]+", text.casefold())]


VOCABULARY = sorted(
    {w for name in COURSES for w in words(name)}
    | set(COURSE_WORDS)
    | {w for w in words("Chinese Street Food North South Indian Biryani Desserts Healthy Seafood")}
)


def corrected(text):
    """The words of a request in menu spelling. Unknown words are kept as typed."""
    out = []
    for word in re.findall(r"[a-z0-9]+", text.casefold()):
        if word in SPELLINGS:
            out += words(SPELLINGS[word])
            continue
        word = _singular(word)
        # Short words are too easy to "correct" into something else.
        if word not in VOCABULARY and len(word) > 3:
            word = next(iter(get_close_matches(word, VOCABULARY, 1, 0.8)), word)
        out.append(word)
    return out


def read_query(query):
    """Split typed words into a food type and the words that must match."""
    terms = corrected(query)
    course = next((COURSE_WORDS[t] for t in terms if t in COURSE_WORDS), "")
    return course, [t for t in terms if t not in COURSE_WORDS and t not in OPTIONAL]


NEGATIVE = {"no", "not", "without", "except", "but", "instead", "dont", "don", "avoid", "than"}


def fuller(query, text):
    """The dish as the diner said it, when a plan kept only part of it.

    "Biryani" becomes "chicken biryani" if that is what they typed, but only for words that
    belong together in a dish on the menu.
    """
    terms, said = corrected(query), corrected(text)
    if not terms or NEGATIVE & set(said):
        return query
    for start in range(len(said) - len(terms) + 1):
        if said[start : start + len(terms)] != terms:
            continue
        for left in range(max(0, start - 3), start + 1):
            for right in range(min(len(said), start + len(terms) + 3), start + len(terms) - 1, -1):
                run = said[left:right]
                if len(run) > len(terms) and any(set(run) <= set(words(n)) for n in COURSES):
                    return " ".join(run)
    return query


def bm25(terms, docs, k1=1.5, b=0.75):
    """Okapi BM25 of each document (a list of words) for the query terms."""
    if not docs:
        return []
    mean = sum(map(len, docs)) / len(docs) or 1
    found = {t: sum(t in d for d in docs) for t in set(terms)}
    idf = {t: math.log(1 + (len(docs) - n + 0.5) / (n + 0.5)) for t, n in found.items()}
    return [
        sum(
            idf[t] * d.count(t) * (k1 + 1) / (d.count(t) + k1 * (1 - b + b * len(d) / mean))
            for t in terms
        )
        for d in docs
    ]


def search(rows, query):
    """{dish id: relevance} for rows matching what was typed.

    A row has id, name, restaurant_name and cuisine. Every word that matters must be found, so
    a paneer salad is never offered as a paneer biryani.
    """
    typed = " ".join(query.casefold().split())
    if not typed:
        return {r["id"]: 0.0 for r in rows}
    course, terms = read_query(query)
    # "Biryani" is a food, not a call for every dish at "Biryani Express".
    food_only = set(words(typed)) <= set(VOCABULARY)
    named = [] if food_only else [r for r in rows if typed in r["restaurant_name"].casefold()]
    if named and not (course and not terms):
        return {r["id"]: 1.0 for r in named}
    if course:
        rows = [r for r in rows if course in courses(r["name"])]
    if not terms:
        if course:
            return {r["id"]: 0.0 for r in rows}
        terms = corrected(query)
    docs = [words(f"{r['name']} {r['cuisine']}") for r in rows]

    def of_place(name):
        """Typed words naming the restaurant. One alone does not: "chicken biryani" is not
        a chicken roll from "Biryani Express"."""
        shared = set(terms) & set(words(name))
        return shared if len(shared) > 1 else set()

    covered = [
        sum(t in d or t in of_place(r["restaurant_name"]) for t in terms)
        for r, d in zip(rows, docs)
    ]
    # A long request may carry one word too many, such as "butter chicken masala".
    need = len(terms) if max(covered, default=0) == len(terms) or len(terms) < 3 else len(terms) - 1
    scores = bm25(terms, docs)
    # "Spice House 7" is not "Spice House 64".
    numbers = {t for t in terms if t.isdigit()}
    # When some names hold the words side by side, those are the dishes meant.
    phrase = f" {' '.join(terms)} "
    together = [phrase in f" {' '.join(d)} " for d in docs]
    result = {
        r["id"]: round(s, 4)
        for r, s, n, t in zip(rows, scores, covered, together)
        if (t if any(together) else n >= need)
        and numbers <= {*words(r["restaurant_name"]), *words(r["name"])}
    }
    if not result:
        # Half-typed words, as in a search box.
        result = {
            r["id"]: 0.0
            for r in rows
            if typed
            in f"{'' if food_only else r['restaurant_name']} {r['name']} {r['cuisine']}".casefold()
        }
    return result


STOCK = """select d.id, d.name, d.veg_type, d.jain_friendly, d.allergens, d.spice_level, d.price,
r.name as restaurant_name, r.cuisine, r.is_open, r.open_hours
from twiggy.dishes d join twiggy.restaurants r on r.id=d.restaurant_id
where r.city=%s and r.is_open"""


def stock(db, city):
    """Everything open in a city, before any diet or allergy filter."""
    return [r for r in live(db.execute(STOCK, (city,)).fetchall()) if r["is_open"]]


def places(db):
    return live(db.execute("select name, city, is_open, open_hours from twiggy.restaurants").fetchall())


def place(rows, query):
    """(is the text a restaurant's name, the restaurants it names) judged by the known names."""
    asked = words(query)
    named = [r for r in rows if set(asked) <= set(words(r["name"]))]
    dishes = set(VOCABULARY)
    if asked and named and not set(asked) <= dishes:
        return True, named
    # Restaurants are called "Dosa House 41". A known ending marks a name nobody has.
    endings = {words(r["name"])[-2] for r in rows if len(r["name"].split()) > 1} - dishes
    return len(asked) > 1 and bool(endings & set(asked)), []


def serving(rows, query="", course="", cuisine=""):
    """The rows that are the kind of food asked for."""
    if cuisine:
        rows = [r for r in rows if r["cuisine"].casefold() == cuisine.casefold()]
    if course:
        rows = [r for r in rows if course in courses(r["name"])]
    if query:
        found = search(rows, query)
        rows = [r for r in rows if r["id"] in found]
    return rows
