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


def session(
    req: Request,
    cred: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
):
    if not cred:
        failure(401, "UNAUTHORIZED")
    with account_transaction(pool(req), digest(cred.credentials)) as user:
        yield user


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
