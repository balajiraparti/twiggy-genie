"""Exercise the local HTTP service with a fresh synthetic diner and simulated order."""

import time
from uuid import uuid4

import httpx


def smoke():
    with httpx.Client(
        base_url="http://127.0.0.1:8000/api/", timeout=130, trust_env=False
    ) as http:

        def send(method, path, **kwargs):
            return http.request(method, path, **kwargs).raise_for_status().json()

        profile = {
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
            "budget": 500,
        }
        token = send("POST", "eval/token", json=profile)["token"]
        http.headers["Authorization"] = "Bearer " + token
        assert send("GET", "memory")["enabled"]
        first = send("POST", "conversations", json={})["conversation_id"]

        def ask(message, expected):
            body = {"conversation_id": cid, "turn_id": uuid4().hex}
            body["action" if isinstance(message, dict) else "message"] = message
            result = send("POST", "chat", json=body)
            print(expected, result["kind"], result.get("code", ""), flush=True)
            assert result["kind"] == expected and result["status"] == "DONE"
            return result

        cid = first
        try:
            ask("remember I like spicy rice for dinner", "memory")
            for _ in range(30):
                if send("GET", "memory")["facts"]:
                    break
                time.sleep(0.5)
            else:
                raise AssertionError("Preference extraction was not visible")
            cid = send("POST", "conversations", json={})["conversation_id"]
            ask("find spicy rice for dinner under 300", "suggestions")
            ask("new search", "clarify")
            ask("menu R019", "suggestions")
            ask("add D0452", "cart")
            ask({"type": "preview"}, "preview")
            receipt = ask("yes", "receipt")["receipt"]
            assert (
                ask({"type": "track"}, "history")["receipt"]["order_id"]
                == receipt["order_id"]
            )
            ask({"type": "cancel"}, "confirm_cancel")
            ask("yes", "cancelled")
            events = send("GET", f"conversations/{cid}/activity?limit=100")
            print(
                [(e["provider"], e["outcome"]) for e in events if e["type"] == "model"]
            )
            assert any(e.get("outcome") == "ranked_eligible_dishes" for e in events)
            assert len({e["tool"] for e in events if "tool" in e}) == 8
            assert len(send("GET", "memory")["episodes"]) == 2
        finally:
            for chat in {cid, first}:
                send("DELETE", f"conversations/{chat}?confirmed=true")
        cleaned = send("GET", "memory")
        assert not cleaned["episodes"] and not cleaned["facts"]
        print("All eight tools, cross-chat ranking, episodes and deletion passed.")


if __name__ == "__main__":
    smoke()
