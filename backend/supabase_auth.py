"""Email and password sign-up and login through Supabase Auth.

Supabase owns the password. This server calls it, then issues the same HttpOnly session
cookie that Auth0 sign-in uses, so carts and orders stay tied to one account.
The browser never receives a Supabase key or token.
"""

from __future__ import annotations

import os
import secrets
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Request, Response
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from . import oauth
from .common import digest, failure, pool
from .models import Body

router = APIRouter(prefix="/api/auth")


class Credentials(Body):
    model_config = {**Body.model_config, "str_strip_whitespace": False}

    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    password: str = Field(min_length=6, max_length=72)


def config() -> dict[str, str] | None:
    url = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.getenv("SUPABASE_PUBLISHABLE_KEY") or "").strip()
    parsed = urlsplit(url)
    local = parsed.hostname in ("localhost", "127.0.0.1")
    if not (url and key and (parsed.scheme == "https" or local)):
        return None
    return {"url": url, "key": key, "issuer": url + "/auth/v1"}


# Supabase's error codes, as the few outcomes a diner can act on.
_ERRORS = {
    "invalid_credentials": (401, "INVALID_CREDENTIALS"),
    "email_not_confirmed": (403, "EMAIL_NOT_CONFIRMED"),
    "user_already_exists": (409, "EMAIL_TAKEN"),
    "email_exists": (409, "EMAIL_TAKEN"),
    "weak_password": (422, "WEAK_PASSWORD"),
    "email_address_invalid": (422, "EMAIL_REJECTED"),
    "email_address_not_authorized": (422, "EMAIL_REJECTED"),
    "signup_disabled": (403, "SIGNUP_DISABLED"),
    "over_email_send_rate_limit": (429, "RATE_LIMITED"),
    "over_request_rate_limit": (429, "RATE_LIMITED"),
}


async def _ask(cfg: dict, path: str, body: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            reply = await client.post(
                cfg["issuer"] + path, json=body, headers={"apikey": cfg["key"]}
            )
        data = reply.json()
    except (httpx.HTTPError, ValueError):
        failure(503, "AUTH_UNAVAILABLE")
    if reply.status_code >= 400:
        code = str(data.get("error_code") or data.get("error") or "")
        failure(*_ERRORS.get(code, (503, "AUTH_UNAVAILABLE")))
    return data


def grant_chat(db, owner_id: str) -> None:
    """Let the built-in Genie act for this account through the same MCP tools as any client.

    The credential is made here, stored encrypted and never sent to the browser.
    """
    db.execute("select set_config('twiggy.owner_id',%s,true)", (str(owner_id),))
    grant = db.execute(
        "select encrypted_token from twiggy.mcp_grants where owner_id=%s for update",
        (owner_id,),
    ).fetchone()
    # Reuse a readable one, so signing in on a second device does not cut off the first.
    token = grant and oauth.decrypt_token(grant["encrypted_token"])
    if not token or token.count(".") == 2:
        token = secrets.token_urlsafe(32)
    db.execute(
        "update twiggy.accounts set token_digest=%s, expires_at=clock_timestamp()+interval '365 days' where id=%s",
        (digest(token), owner_id),
    )
    db.execute(
        """insert into twiggy.mcp_grants(owner_id,client_id,resource,scopes,encrypted_token,expires_at)
           values(%s,'twiggy-genie',%s,%s,%s,clock_timestamp()+interval '12 hours')
           on conflict(owner_id) do update set
             client_id=excluded.client_id,resource=excluded.resource,scopes=excluded.scopes,
             encrypted_token=excluded.encrypted_token,expires_at=excluded.expires_at,
             updated_at=clock_timestamp()""",
        (owner_id, oauth.mcp_resource(), list(oauth.MCP_SCOPES), oauth.encrypt_token(token)),
    )


async def _sign_in(req: Request, response: Response, cfg: dict, user: dict) -> dict:
    subject, email = str(user["id"]), user.get("email")
    raw_session_id = secrets.token_urlsafe(32)
    old_sid = req.cookies.get(oauth.SESSION_COOKIE)

    def _persist() -> bool:
        with pool(req).connection() as db:
            uid, onboarded = oauth.ensure_oauth_account(db, cfg["issuer"], subject, email)
            if old_sid:
                db.execute(
                    "delete from twiggy.web_sessions where id_digest=%s", (digest(old_sid),)
                )
            grant_chat(db, uid)
            db.execute(
                """insert into twiggy.web_sessions(id_digest,owner_id,issuer,subject,csrf_token,expires_at)
                   values(%s,%s,%s,%s,%s,clock_timestamp()+interval '12 hours')""",
                (digest(raw_session_id), uid, cfg["issuer"], subject, secrets.token_urlsafe(24)),
            )
            return onboarded

    onboarded = await run_in_threadpool(_persist)
    response.set_cookie(
        oauth.SESSION_COOKIE,
        raw_session_id,
        httponly=True,
        samesite="lax",
        secure=oauth._cookie_secure(),
        max_age=43200,
    )
    return {"signed_in": True, "onboarding_complete": onboarded}


def _ready(req: Request) -> dict:
    cfg = config()
    if not cfg:
        failure(503, "AUTH_NOT_CONFIGURED")
    oauth.check_browser_origin(req)
    pool(req)
    return cfg


@router.post("/signup")
async def signup(body: Credentials, req: Request, response: Response):
    cfg = _ready(req)
    data = await _ask(cfg, "/signup", body.model_dump())
    # With email confirmation on, Supabase returns no session until the link is opened.
    if not data.get("access_token"):
        return {"signed_in": False, "confirmation_required": True}
    return await _sign_in(req, response, cfg, data["user"])


@router.post("/password")
async def password_login(body: Credentials, req: Request, response: Response):
    cfg = _ready(req)
    data = await _ask(cfg, "/token?grant_type=password", body.model_dump())
    return await _sign_in(req, response, cfg, data["user"])
