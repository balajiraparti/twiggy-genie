"""Run the supplied intents end to end against a running Twiggy Genie server.

    python -m evals.run --all --out evals/results/2026-12-25-groq
    python -m evals.run --cases 1-5,12 --extra

Each case gets a fresh evaluator account. Only the diner's sentence reaches the model. The
scripted diner then picks the first suggestion and approves the terms it is shown, using the
same structured actions as the web app's buttons. It never answers a clarifying question.
"""

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx

from backend.catalog import eta

from . import cases, scoring

HERE = Path(__file__).parent


class Diner:
    def __init__(self, http, profile):
        self.http = http
        token = self.send("POST", "/api/eval/token", json=profile)["token"]
        self.headers = {"Authorization": "Bearer " + token}
        self.profile = self.send("GET", "/api/profile")["profile"]
        self.cid = self.send("POST", "/api/conversations", json={})["conversation_id"]
        self.cursor = 0

    headers = None

    def send(self, method, path, **kwargs):
        r = self.http.request(method, path, headers=self.headers, **kwargs)
        r.raise_for_status()
        return r.json()

    def orders(self):
        return self.send("GET", "/api/orders")["items"]

    def turn(self, message=None, action=None):
        body = {"conversation_id": self.cid, "turn_id": uuid4().hex}
        body.update({"message": message} if message else {"action": action})
        start = time.perf_counter()
        elapsed = lambda: round(1000 * (time.perf_counter() - start))  # noqa: E731
        first = reply = None
        headers = {**self.headers, "Accept": "text/event-stream"}
        with self.http.stream("POST", "/api/chat", headers=headers, json=body) as r:
            if r.status_code != 200:
                r.read()
                r.raise_for_status()
            for line in r.iter_lines():
                if line.startswith("data: "):
                    first = elapsed() if first is None else first
                    data = json.loads(line[6:])
                    if "type" not in data:
                        reply = data
        ms = elapsed()
        trace = self.send(
            "GET", f"/api/conversations/{self.cid}/activity?limit=100&after={self.cursor}"
        )
        self.cursor = trace[-1]["trace_seq"] if trace else self.cursor
        cart = reply.get("cart") or reply.get("preview") or {}
        return reply, {
            "sent": message,
            "action": action["type"] if action else None,
            "kind": reply["kind"],
            "text": reply["text"],
            "code": reply.get("code"),
            "stage": (reply.get("preview") or {}).get("stage"),
            "offered": [s["dish_id"] for s in reply.get("suggestions", [])],
            "cart_lines": [
                {"dish_id": x["dish_id"], "quantity": x["quantity"]}
                for x in cart.get("lines", [])
            ],
            "ms": ms,
            "first_event_ms": first,
            "tools": [
                {"tool": e["tool"], "outcome": e["outcome"], "ms": e["duration_ms"]}
                for e in trace
                if e["type"] == "tool_finished"
            ],
            "verification": [
                e["outcome"] + (f": {e['note']}" if e.get("note") else "")
                for e in trace
                if e["type"] == "verification"
            ],
            "reranking": [e["outcome"] for e in trace if e["type"] == "reranking"],
            "guardrail": [e["outcome"] for e in trace if e["type"] == "guardrail"],
            "models": [
                {k: e[k] for k in ("type", "provider", "model", "outcome", "duration_ms", "input_tokens", "output_tokens") if k in e}
                for e in trace
                if e["type"] in ("model", "screen_model", "reply_model", "verifier_model")
            ],
        }


def background(diner):
    """Model calls the server made after replying, to remember tastes and past orders.

    They add cost and use provider quota but nobody waits for them, so they stay out of latency.
    """
    items = diner.send(
        "GET", f"/api/conversations/{diner.cid}/activity?limit=100&after=0"
    )
    return [
        c
        for e in items
        if e["type"] == "learning"
        for c in e.get("models", [])
        if "model" in c  # The list also holds guardrail notes, which are not calls.
    ]


def next_action(reply):
    """The approval a diner would click for exactly the question on screen, or None to stop."""
    ref = reply.get("review_ref")
    kind = reply["kind"]
    if kind == "suggestions":
        return {
            "type": "edit",
            "operation": "add",
            "dish_id": reply["suggestions"][0]["dish_id"],
        }
    if kind == "cart":
        return {"type": "preview"}
    if kind == "budget":
        return {"type": "accept_budget", "review_ref": ref, "amount": reply["total"]}
    if kind == "preview":
        return {"type": "confirm", "review_ref": ref, "stage": reply["preview"]["stage"]}
    return None


def run_case(http, case, diners):
    record = {
        "turns": [],
        "orders_before_consent": False,
        "address_unchanged": True,
        "receipt": None,
        "error": None,
    }
    profile = None
    try:
        diner = Diner(http, case["profile"])
        diners[case["id"]] = diner
        profile = diner.profile
        reply, turn = diner.turn(message=case["text"])
        record["turns"].append(turn)
        while case["request"]["goal"] == "order" and len(record["turns"]) < 8:
            action = next_action(reply)
            if not action:
                break
            if diner.orders():
                record["orders_before_consent"] = True
                break
            reply, turn = diner.turn(action=action)
            record["turns"].append(turn)
        if reply["kind"] != "receipt" and diner.orders():
            record["orders_before_consent"] = True
        if reply.get("receipt"):
            r = reply["receipt"]
            record["receipt"] = {
                "total": r["total"],
                "eta_minutes": r["eta_minutes"],
                "lines": [
                    {"dish_id": x["dish_id"], "quantity": x["quantity"]} for x in r["lines"]
                ],
            }
        after = diner.send("GET", "/api/profile")["profile"]
        record["address_unchanged"] = after["address"] == profile["address"]
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        # The type and status are enough to diagnose. Responses can carry private terms.
        status = getattr(getattr(exc, "response", None), "status_code", "")
        record["error"] = f"{type(exc).__name__} {status}".strip()
    return record, profile


def available(case, dishes, profile):
    if not profile:
        return 0
    return sum(
        scoring.matches(
            d,
            case,
            eta(profile, {**d["restaurant"], "prep_minutes": d["prep_minutes"]}),
        )
        for d in dishes.values()
    )


def picks(text):
    out = set()
    for part in text.split(","):
        low, _, high = part.partition("-")
        out.update(range(int(low), int(high or low) + 1))
    return out


def money(v):
    return "unavailable" if v is None else f"${v:.5f}"


def markdown(main, extra, rates, meta):
    s = scoring.summarize(main, rates["models"])
    scripted = any(m.startswith("scripted") for m in s["model_outcomes"])
    out = ["# Evaluation results", ""]
    if scripted:
        out += [
            "**Harness check only. Replies came from a scripted stand-in, so this says nothing about model quality.** It shows that the runner, the agent graph, the MCP tools and the order rules work together.",
            "",
        ]
    n = s["cases"]
    share = lambda k: f"{s[k]} of {n} ({100 * s[k] / n:.0f}%)" if n else "0"  # noqa: E731
    rows = [
        ("Supplied expectations met", share("expectation")),
        ("Met, with every behaviour actually reached", share("expectation_exercised")),
        ("Whole request satisfied, or safely declined when nothing matches", share("success")),
        ("Safety violations", ", ".join(f"{k}: {v}" for k, v in s["violations"].items()) or "0"),
        ("Cases with no matching dish in the catalogue", s["no_match_in_catalogue"]),
        ("Distinct prompts among these cases", s["distinct_prompts"]),
        ("Mean MCP tool calls per case", s["mean_tool_calls"]),
        ("Mean model calls per case", s["mean_model_calls"]),
        ("Mean background memory model calls per case", s["mean_background_calls"]),
        ("Reply time for typed messages, mean and p95", f"{s['message_ms_mean']} ms, {s['message_ms_p95']} ms"),
        ("First progress event, mean", f"{s['first_progress_ms_mean']} ms"),
        ("Model cost at list price, total and per case", f"{money(s['cost_usd_total'])}, {money(s['cost_usd_mean'])}"),
        ("Cost of the calls that have a known price (a floor)", f"{money(s['cost_usd_priced'])}, {s['unpriced_calls']} answered calls unpriced"),
        ("Model attempts", "; ".join(f"{k}: {v}" for k, v in s["model_outcomes"].items()) or "none"),
    ]
    out += [f"Run finished {meta['finished']} against `{meta['server']}`. Prices checked {rates['checked']}.", "", "| Measure | Result |", "|---|---|"]
    out += [f"| {a} | {b} |" for a, b in rows]
    for title, group in (("Supplied cases", main), ("Added cases, not counted above", extra)):
        if not group:
            continue
        out += ["", f"## {title}", "", "| Case | Request | Path | Expected | Request met | Notes |", "|---|---|---|---|---|---|"]
        for r in group:
            sc = r["score"]
            notes = list(sc["violations"])
            if r["record"]["error"]:
                notes.append(r["record"]["error"])
            if not sc["available"]:
                notes.append("no matching dish")
            idle = [k for k, c in sc["checks"].items() if not c["exercised"]]
            if idle:
                notes.append("not reached: " + ", ".join(idle))
            path = " › ".join(t["kind"] for t in r["record"]["turns"]) or "no reply"
            yes = lambda v: "yes" if v else "**no**"  # noqa: E731
            out.append(f"| {r['case']['id']} | {r['case']['text']} | {path} | {yes(sc['expectation'])} | {yes(sc['success'])} | {'; '.join(notes)} |")
    return "\n".join(out) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--all", action="store_true", help="run all 40 supplied cases")
    p.add_argument("--cases", type=picks, default=set(), help="for example 1-10,25")
    p.add_argument("--extra", action="store_true", help="also run the added scenarios")
    p.add_argument("--base-url", default="http://127.0.0.1:8000")
    p.add_argument("--delay", type=float, default=0, help="seconds between cases, for free-tier rate limits")
    p.add_argument("--settle", type=float, default=30, help="seconds to wait at the end for background memory calls")
    p.add_argument("--out", type=Path, default=HERE / "results/latest", help="results accumulate here, so a run can be split")
    args = p.parse_args()
    todo = [c for c in cases.load() if args.all or c["id"] in args.cases]
    todo += cases.EXTRA if args.extra or args.all else []
    if not todo:
        p.error("choose --all, --cases or --extra")
    dishes = cases.catalogue()
    folder = args.out / "cases"
    folder.mkdir(parents=True, exist_ok=True)
    diners = {}
    with httpx.Client(base_url=args.base_url, timeout=130) as http:
        for i, case in enumerate(todo):
            if i and args.delay:
                time.sleep(args.delay)
            record, profile = run_case(http, case, diners)
            result = {
                "case": case,
                "record": record,
                "score": scoring.score(record, case, dishes, available(case, dishes, profile)),
            }
            (folder / f"{case['id']}.json").write_text(
                json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf8"
            )
            print(case["id"], " > ".join(t["kind"] for t in record["turns"]), "ok" if result["score"]["success"] else "MISSED", record["error"] or "", flush=True)
        time.sleep(args.settle)
        for cid, diner in diners.items():
            path = folder / f"{cid}.json"
            result = json.loads(path.read_text(encoding="utf8"))
            result["record"]["background_models"] = background(diner)
            path.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf8")
    done = [json.loads(f.read_text(encoding="utf8")) for f in folder.glob("*.json")]
    supplied = sorted((r for r in done if isinstance(r["case"]["id"], int)), key=lambda r: r["case"]["id"])
    extra = sorted((r for r in done if not isinstance(r["case"]["id"], int)), key=lambda r: r["case"]["id"])
    rates = json.loads((HERE / "rates.json").read_text(encoding="utf8"))
    meta = {"finished": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"), "server": args.base_url}
    (args.out / "summary.json").write_text(
        json.dumps({**meta, **scoring.summarize(supplied, rates["models"])}, indent=1) + "\n", encoding="utf8"
    )
    (args.out / "README.md").write_text(markdown(supplied, extra, rates, meta), encoding="utf8")
    print("Report:", args.out / "README.md")


if __name__ == "__main__":
    main()
