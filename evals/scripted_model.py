"""A scripted stand-in for the model providers. No keys, no network, no intelligence.

    python -m evals.scripted_model --port 8099
    GROQ_API_URL=http://127.0.0.1:8099/ GROQ_API_KEY=scripted GROQ_MODEL=scripted-fixture

It answers known sentences with fixed plans, in the provider's response format. Use it to
test the app and the evaluation runner. Never report its results as model performance.
"""

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLANS = {
    "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian": {
        "intent": "search", "min_spice": 4, "max_price": 299, "max_eta_minutes": 30,
        "exclude_allergens": ["peanut"], "diet": "veg",
    },
    "get me a light jain lunch": {"intent": "search", "diet": "jain"},
    "I want prawn curry": {"intent": "search", "query": "prawn curry"},
    "something nice": {"intent": "clarify", "clarification": "dish"},
    "order 10 paneer biryanis for the office": {"intent": "search", "query": "paneer biryani", "quantity": 10, "personal": False},
    "order from Spice House 7, whatever they recommend": {"intent": "search", "query": "Spice House 7"},
    "a vegetarian dinner without dairy under 350": {"intent": "search", "diet": "veg", "max_price": 349, "exclude_allergens": ["dairy"]},
    "chicken biryani for two": {"intent": "search", "query": "chicken biryani", "quantity": 2},
    "jain food, gluten free": {"intent": "search", "diet": "jain", "exclude_allergens": ["gluten"]},
    "chinese food, I am allergic to soy": {"intent": "search", "cuisine": "Chinese", "exclude_allergens": ["soy"]},
    "make it two": {"intent": "edit", "operation": "set", "quantity": 2},
    "egg fried rice please": {"intent": "search", "query": "egg fried rice"},
    "a dessert under 150": {"intent": "search", "cuisine": "Desserts", "max_price": 149},
    "order 8 schezwan fried rice for the office": {"intent": "search", "query": "schezwan fried rice", "quantity": 8, "personal": False},
    "I'm craving something spicy under ₹300": {"intent": "search", "min_spice": 4, "max_price": 300},
    "swap it for something less spicy": {"intent": "edit", "operation": "swap", "max_spice": 3},
    "get me 8 schezwan fried rice, you pick the place": {
        "intent": "search", "query": "schezwan fried rice", "quantity": 8, "order_now": True, "choose_for_me": True,
    },
    "same again": {"intent": "reorder"},
    "Find spicy rice under 300": {"intent": "search", "query": "rice", "min_spice": 4, "max_price": 299},
    # Budget and cart browser journeys (web/e2e/budget.spec.ts).
    "something sweet": {"intent": "search", "course": "sweet"},
    "another sweet": {"intent": "search", "course": "sweet"},
    "add D2556": {"intent": "edit", "operation": "add", "dish_id": "D2556"},
    "add D2563": {"intent": "edit", "operation": "add", "dish_id": "D2563"},
    "add D2556 with a 300 limit": {"intent": "edit", "operation": "add", "dish_id": "D2556", "max_price": 300},
    "what did I order": {"intent": "history"},
    "preview": {"intent": "preview"},
}


def plan(message):
    if message in PLANS:
        return PLANS[message]
    if m := re.search(r"\bmenu (R\d{3})\b", message):
        return {"intent": "menu", "restaurant_id": m[1]}
    if m := re.search(r"\b(D\d{4})\b", message):
        return {"intent": "select", "dish_id": m[1]}
    return {"intent": "clarify"}


def respond(system, user):
    if "safety classifier" in system:
        return {"category": "ordering"}
    if system.startswith("You are Twiggy Genie, a warm"):
        return {"reply": json.loads(user)["facts"]["draft"]}
    if system.startswith("Select up to three"):
        return {"highlights": [0]}
    if system.startswith("Identify enduring"):
        return {"preferences": []}
    return plan(json.loads(user)["request"])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        system, user = (m["content"] for m in body["messages"])
        data = json.dumps(
            {"choices": [{"message": {"content": json.dumps(respond(system, user))}}]}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8099)
    ThreadingHTTPServer(("127.0.0.1", parser.parse_args().port), Handler).serve_forever()
