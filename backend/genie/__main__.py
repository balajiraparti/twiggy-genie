"""Interactive local evaluator. Keep the bearer in process memory only."""

import json
from uuid import uuid4

import httpx


def events(lines):
    """Read Genie frames after HTTPX has reassembled fragmented UTF-8 lines."""
    for line in lines:
        if line.startswith("data: "):
            yield json.loads(line[6:])


def main():
    with httpx.Client(
        base_url="http://127.0.0.1:8000/api/", timeout=130, trust_env=False
    ) as http:

        def send(method, path, **kwargs):
            return http.request(method, path, **kwargs).raise_for_status().json()

        profile = {
            "city": "Bengaluru",
            "diet": "veg",
            "budget": 500,
            "allergens": ["peanut"],
        }
        token = send("POST", "eval/token", json=profile)["token"]
        http.headers["Authorization"] = "Bearer " + token
        print(
            "Simulated orders only. Bengaluru, vegetarian, excludes peanuts, INR 500."
        )
        print("Use synthetic requests. /new  /history  /memory  /on  /off  /quit")
        cid = send("POST", "conversations", json={})["conversation_id"]
        while True:
            try:
                text = input("\nYou > ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if text == "/quit":
                return
            if not text:
                continue
            if text == "/new":
                cid = send("POST", "conversations", json={})["conversation_id"]
                print("New conversation. Your cart stays with this diner.")
                continue
            if text in ("/on", "/off"):
                print(send("PUT", "memory", json={"enabled": text == "/on"}))
                continue
            if text in ("/memory", "/history"):
                print(
                    json.dumps(
                        send(
                            "GET",
                            "memory" if text == "/memory" else f"conversations/{cid}",
                        ),
                        indent=2,
                        ensure_ascii=False,
                    )
                )
                continue
            body = {"conversation_id": cid, "turn_id": uuid4().hex}
            if text in ("/cart", "/preview", "/track", "/cancel", "/history-orders"):
                body["action"] = {
                    "type": "history" if text == "/history-orders" else text[1:]
                }
            else:
                body["message"] = text
            with http.stream(
                "POST", "chat", json=body, headers={"Accept": "text/event-stream"}
            ) as response:
                response.raise_for_status()
                for event in events(response.iter_lines()):
                    if "type" in event:
                        if event["type"] == "greeting":
                            print("Genie >", event["text"], flush=True)
                        if event["type"] in ("model", "tool_finished"):
                            print(
                                event.get("provider", event.get("tool")),
                                event["outcome"],
                            )
                        continue
                    print("Genie >", event["text"])
                    for key in (
                        "suggestions",
                        "dish",
                        "cart",
                        "preview",
                        "receipt",
                        "episodes",
                        "carts",
                        "orders",
                        "preferences",
                        "operation_ref",
                    ):
                        if key in event:
                            print(json.dumps(event[key], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
