import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import deque
from contextlib import contextmanager
from threading import Lock
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg.types.json import Jsonb


def failure(status, code, **extra):
    raise HTTPException(status, {"code": code, **extra})


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def pool(req):
    if not req.app.state.pool:
        failure(503, "DATABASE_UNAVAILABLE")
    return req.app.state.pool


class Account:
    def __init__(self, db, row):
        self.db = db
        self.row = row
        self.id = row["id"]
        self.profile = row["profile"]
        self.key = row["signing_key"].bytes

    def sign(self, text):
        return hmac.new(self.key, text.encode(), "sha256").hexdigest()

    def now(self):
        return self.db.execute("select clock_timestamp() t").fetchone()["t"]

    def command(self, body, action, run):
        """The owner lock serializes the check, effect and operation insert."""
        rid = body.request_id or secrets.token_urlsafe(20)
        fp = digest(canonical([action, body.model_dump()]))
        prior = self.db.execute(
            "select * from twiggy.operations where owner_id=%s and request_id=%s",
            (self.id, rid),
        ).fetchone()
        if prior:
            if prior["fingerprint"] != fp:
                failure(409, "IDEMPOTENCY_CONFLICT")
            result = prior["result"]
        else:
            result = run()
            if not isinstance(result, dict):
                return result
            result = jsonable_encoder({**result, "request_id": rid})
            self.db.execute(
                "insert into twiggy.operations(owner_id,request_id,fingerprint,action,result) values(%s,%s,%s,%s,%s)",
                (self.id, rid, fp, action, Jsonb(result)),
            )
        # A replay reconstructs the same secret from a private key and random nonce.
        if "_nonce" in result:
            result["confirmation_id"] = self.sign("review:" + result.pop("_nonce"))
        return result


async def resolve_http_owner(
    req: Request,
    cred: HTTPAuthorizationCredentials | None,
) -> tuple[str, str | None, bool]:
    """Return (owner_id, bearer_token_or_none, via_cookie) without leaving DB locks open."""
    from . import oauth

    storage = pool(req)
    if cred:
        raw = cred.credentials
        if raw.count(".") == 2:
            cfg = oauth.auth0_config()
            if not cfg:
                failure(401, "UNAUTHORIZED")
            try:
                verified = await oauth.verify_jwt_token(
                    raw,
                    expected_issuer=cfg["issuer"],
                    expected_audience=oauth.mcp_resource(),
                    require_access_token=True,
                )
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(401, {"code": "UNAUTHORIZED"}) from exc
            with storage.connection() as db:
                uid, _ = oauth.ensure_oauth_account(
                    db, cfg["issuer"], verified.subject, verified.email
                )
            return uid, raw, False

        tok_dig = digest(raw)
        with storage.connection() as db:
            row = db.execute(
                "select id from twiggy.accounts where token_digest=%s and expires_at>clock_timestamp()",
                (tok_dig,),
            ).fetchone()
            if not row:
                failure(401, "UNAUTHORIZED")
            return str(row["id"]), raw, False

    raw_sid = req.cookies.get(oauth.SESSION_COOKIE)
    if not raw_sid:
        failure(401, "UNAUTHORIZED")
    if req.method not in ("GET", "HEAD", "OPTIONS"):
        oauth.check_browser_origin(req)
    with storage.connection() as db:
        row = oauth.get_session_record(db, raw_sid)
        if not row:
            failure(401, "UNAUTHORIZED")
        if req.method not in ("GET", "HEAD", "OPTIONS"):
            csrf = req.headers.get("x-csrf-token", "")
            if not hmac.compare_digest(csrf, row["csrf_token"]):
                failure(403, "CSRF_REQUIRED")
        return str(row["owner_id"]), None, True


def session(
    req: Request,
    cred: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
):
    from anyio import from_thread

    from . import oauth

    if cred:
        raw = cred.credentials
        if raw.count(".") == 2:
            cfg = oauth.auth0_config()
            if not cfg:
                failure(401, "UNAUTHORIZED")

            async def _check():
                return await oauth.verify_jwt_token(
                    raw,
                    expected_issuer=cfg["issuer"],
                    expected_audience=oauth.mcp_resource(),
                    require_access_token=True,
                )

            try:
                verified = from_thread.run(_check)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(401, {"code": "UNAUTHORIZED"}) from exc
            with pool(req).connection() as db:
                uid, _ = oauth.ensure_oauth_account(
                    db, cfg["issuer"], verified.subject, verified.email
                )
            with account_transaction_by_id(pool(req), uid) as user:
                yield user
            return
        with account_transaction(pool(req), digest(raw)) as user:
            yield user
        return

    raw_sid = req.cookies.get(oauth.SESSION_COOKIE)
    if not raw_sid:
        failure(401, "UNAUTHORIZED")
    if req.method not in ("GET", "HEAD", "OPTIONS"):
        oauth.check_browser_origin(req)
    with pool(req).connection() as db:
        row = oauth.get_session_record(db, raw_sid)
        if not row:
            failure(401, "UNAUTHORIZED")
        if req.method not in ("GET", "HEAD", "OPTIONS"):
            csrf = req.headers.get("x-csrf-token", "")
            if not hmac.compare_digest(csrf, row["csrf_token"]):
                failure(403, "CSRF_REQUIRED")
        uid = str(row["owner_id"])
    with account_transaction_by_id(pool(req), uid) as user:
        yield user


@contextmanager
def account_transaction_by_id(storage, owner_id):
    with storage.connection() as db:
        db.execute("set local lock_timeout='4s'")
        row = db.execute(
            "select * from twiggy.accounts where id=%s and expires_at>clock_timestamp() for update",
            (owner_id,),
        ).fetchone()
        if not row:
            failure(401, "UNAUTHORIZED")
        db.execute("select set_config('twiggy.owner_id',%s,true)", (str(row["id"]),))
        yield Account(db, row)


@contextmanager
def account_transaction(storage, token_digest):
    """REST and MCP share the owner lock and commit boundary."""
    with storage.connection() as db:
        db.execute("set local lock_timeout='4s'")
        row = db.execute(
            "select * from twiggy.accounts where token_digest=%s and expires_at>clock_timestamp() for update",
            (token_digest,),
        ).fetchone()
        if not row:
            failure(401, "UNAUTHORIZED")
        db.execute("select set_config('twiggy.owner_id',%s,true)", (str(row["id"]),))
        yield Account(db, row)

User = Annotated[Account, Depends(session, scope="function")]


def page(user, params, scope, rows, key):
    context = digest(canonical([scope, params.model_dump(exclude={"cursor", "limit"})]))
    if params.cursor is not None:
        try:
            payload, mac = params.cursor.split(".")
            if not hmac.compare_digest(user.sign("page:" + payload), mac):
                raise ValueError()
            ctx, revision, expiry, last = json.loads(base64.urlsafe_b64decode(payload))
            if context != ctx:
                raise ValueError()
        except (ValueError, TypeError, UnicodeError):
            failure(400, "INVALID_CURSOR")
        if revision != user.row["revision"] or expiry < time.time():
            failure(409, "CURSOR_STALE")
        rows = rows(last) if callable(rows) else [x for x in rows if key(x) > last]
    elif callable(rows):
        rows = rows(None)
    items = rows[: params.limit]
    cursor = None
    if len(rows) > params.limit:
        data = [context, user.row["revision"], int(time.time()) + 900, key(items[-1])]
        payload = base64.urlsafe_b64encode(canonical(data).encode()).decode()
        cursor = payload + "." + user.sign("page:" + payload)
    return {"items": items, "has_more": bool(cursor), "next_cursor": cursor}


issued = deque()
lock = Lock()


def allow_token():
    if os.getenv("ENABLE_EVAL_TOKENS", "false").lower() != "true":
        failure(403, "EVAL_DISABLED")
    with lock:
        now = time.monotonic()
        while issued and issued[0] < now - 60:
            issued.popleft()
        if len(issued) >= 120:
            failure(429, "RATE_LIMITED")
        issued.append(now)
