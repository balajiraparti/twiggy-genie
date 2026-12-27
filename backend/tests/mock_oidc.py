"""A local OpenID provider for tests. It signs real RS256 tokens and enforces PKCE.

    python -m backend.tests.mock_oidc --port 8098

Run it to exercise browser sign-in without an Auth0 tenant. It accepts anyone, so never
expose it or point a deployed service at it.
"""

import argparse
import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa


def _b64u(n: int) -> str:
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


class MockOIDC:
    def __init__(self, port=0):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub = self.key.public_key().public_numbers()
        self.kid = "test-kid-1"
        self.jwk = {
            "kty": "RSA",
            "kid": self.kid,
            "use": "sig",
            "alg": "RS256",
            "n": _b64u(pub.n),
            "e": _b64u(pub.e),
        }
        self.codes: dict[str, dict] = {}
        self.next_sub = "auth0|user-1"
        self.next_email = "diner1@example.com"
        self.next_scopes = "catalog:read cart:read cart:write orders:preview orders:place orders:read orders:cancel"
        self.issuer = ""

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                if self.path == "/.well-known/openid-configuration":
                    body = json.dumps(
                        {
                            "issuer": outer.issuer,
                            "authorization_endpoint": outer.issuer + "/authorize",
                            "token_endpoint": outer.issuer + "/oauth/token",
                            "jwks_uri": outer.issuer + "/.well-known/jwks.json",
                            "code_challenge_methods_supported": ["S256"],
                        }
                    ).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/.well-known/jwks.json":
                    body = json.dumps({"keys": [outer.jwk]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.startswith("/authorize?"):
                    self._authorize(parse_qs(urlsplit(self.path).query))
                    return
                self.send_response(404)
                self.end_headers()

            def _authorize(self, q):
                """One link per outcome, in place of a hosted login page."""
                back, state = q["redirect_uri"][0], q["state"][0]
                links = {"Decline": {"error": "access_denied", "state": state}}
                for name in ("diner-a", "diner-b"):
                    code = outer.issue_code(q, sub=f"auth0|{name}", email=f"{name}@example.com")
                    links[f"Continue as {name}"] = {"code": code, "state": state}
                body = "<h1>Test sign-in</h1>" + "".join(
                    f'<p><a href="{escape(back)}?{escape(urlencode(v))}">{k}</a></p>'
                    for k, v in links.items()
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(body.encode())

            def do_POST(self):
                if self.path != "/oauth/token":
                    self.send_response(404)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                form = parse_qs(self.rfile.read(length).decode())
                code = (form.get("code") or [""])[0]
                verifier = (form.get("code_verifier") or [""])[0]
                entry = outer.codes.pop(code, None)
                if not entry:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b'{"error":"invalid_grant"}')
                    return
                expected_challenge = (
                    base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                    .decode("ascii")
                    .rstrip("=")
                )
                if expected_challenge != entry["challenge"]:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b'{"error":"invalid_verifier"}')
                    return
                now = datetime.now(UTC)
                id_tok = jwt.encode(
                    {
                        "iss": outer.issuer,
                        "sub": entry["sub"],
                        "aud": entry["client_id"],
                        "nonce": entry["nonce"],
                        "email": entry["email"],
                        "iat": int(now.timestamp()),
                        "exp": int((now + timedelta(minutes=10)).timestamp()),
                    },
                    outer.key,
                    algorithm="RS256",
                    headers={"kid": outer.kid},
                )
                resp = {"token_type": "Bearer", "id_token": id_tok}
                if entry.get("resource"):
                    resp["access_token"] = outer.sign_access_token(
                        sub=entry["sub"],
                        aud=entry["resource"],
                        scopes=entry["scopes"],
                    )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(resp).encode())

        self.server = HTTPServer(("127.0.0.1", port), Handler)
        self.issuer = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def sign_access_token(
        self,
        *,
        sub: str = "auth0|user-1",
        aud: str = "http://localhost:8000/mcp",
        iss: str | None = None,
        scopes: str = "catalog:read",
        exp_delta: timedelta = timedelta(minutes=10),
        extra_claims: dict | None = None,
    ) -> str:
        now = datetime.now(UTC)
        claims = {
            "iss": iss or self.issuer,
            "sub": sub,
            "aud": aud,
            "scope": scopes,
            "iat": int(now.timestamp()),
            "exp": int((now + exp_delta).timestamp()),
            **(extra_claims or {}),
        }
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": self.kid})

    def issue_code(self, q, *, sub, email):
        code = "code-" + uuid4().hex
        self.codes[code] = {
            "challenge": q["code_challenge"][0],
            "nonce": q["nonce"][0],
            "client_id": q["client_id"][0],
            "resource": q.get("resource", [None])[0],
            "sub": sub,
            "email": email,
            "scopes": self.next_scopes,
        }
        return code

    def authorize_url(self, location: str) -> str:
        q = parse_qs(urlsplit(location).query)
        code = self.issue_code(q, sub=self.next_sub, email=self.next_email)
        return f"/api/auth/callback?code={code}&state={q['state'][0]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8098)
    MockOIDC(parser.parse_args().port).thread.join()
