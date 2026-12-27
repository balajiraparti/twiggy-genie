"""A local stand-in for Supabase Auth's two password routes. Confirmation emails are off unless asked."""

from __future__ import annotations

import argparse
import json
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

KEY = "sb_publishable_local"


class MockSupabase:
    def __init__(self, port: int = 0):
        self.users: dict[str, dict] = {}
        self.confirm_email = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, data):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if self.headers.get("apikey") != KEY:
                    return self.reply(401, {"error_code": "bad_key"})
                email = body["email"].lower()
                user = outer.users.get(email)
                if self.path == "/auth/v1/signup":
                    if user:
                        return self.reply(422, {"error_code": "user_already_exists"})
                    user = outer.users[email] = {
                        "id": str(uuid.uuid4()),
                        "email": email,
                        "password": body["password"],
                        "confirmed": not outer.confirm_email,
                    }
                    public = {"id": user["id"], "email": email}
                    if outer.confirm_email:
                        return self.reply(200, public)
                    return self.reply(200, {"access_token": "unused", "user": public})
                if self.path == "/auth/v1/token?grant_type=password":
                    if not user or user["password"] != body["password"]:
                        return self.reply(400, {"error_code": "invalid_credentials"})
                    if not user["confirmed"]:
                        return self.reply(400, {"error_code": "email_not_confirmed"})
                    return self.reply(
                        200, {"access_token": "unused", "user": {"id": user["id"], "email": email}}
                    )
                return self.reply(404, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8097)
    mock = MockSupabase(parser.parse_args().port)
    try:
        import time

        while True:
            time.sleep(3600)
    finally:
        mock.close()
