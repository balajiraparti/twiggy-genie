"""Auth0 / OIDC login, PKCE S256 callback, HttpOnly sessions, and MCP OAuth 2.1 JWT validation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote, urlencode, urlsplit

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from psycopg.types.json import Jsonb
from starlette.concurrency import run_in_threadpool

from .common import canonical, digest, failure, pool

SESSION_COOKIE = "twiggy_session"
TX_COOKIE = "twiggy_oauth_tx"
_EPHEMERAL_SECRET = secrets.token_urlsafe(48)
_OIDC_CACHE: dict[str, tuple[float, dict]] = {}
_JWKS_CACHE: dict[str, tuple[float, dict[str, object]]] = {}

MCP_SCOPES = (
    "profile:read",
    "profile:write",
    "catalog:read",
    "cart:read",
    "cart:write",
    "orders:preview",
    "orders:place",
    "orders:read",
    "orders:cancel",
)


def app_origin() -> str:
    # Render publishes each service's address in RENDER_EXTERNAL_URL.
    return (
        os.getenv("APP_ORIGIN")
        or os.getenv("RENDER_EXTERNAL_URL")
        or "http://localhost:8000"
    ).rstrip("/")


def mcp_resource() -> str:
    return os.getenv("MCP_RESOURCE") or (app_origin() + "/mcp")


def issuer_url() -> str:
    return (os.getenv("AUTH0_ISSUER") or "").strip().rstrip("/")


def auth0_config() -> dict[str, str] | None:
    iss = issuer_url()
    cid = (os.getenv("AUTH0_CLIENT_ID") or "").strip()
    secret = (os.getenv("AUTH0_CLIENT_SECRET") or "").strip()
    cb = (os.getenv("AUTH0_CALLBACK_URL") or "").strip() or (
        app_origin() + "/api/auth/callback"
    )
    if not (iss and cid and secret):
        return None
    if not (
        iss.startswith("https://")
        or (os.getenv("ALLOW_HTTP_OIDC") == "true" and iss.startswith("http://"))
    ):
        return None
    return {
        "issuer": iss,
        "client_id": cid,
        "client_secret": secret,
        "callback_url": cb,
    }


def _session_secret() -> str:
    return (os.getenv("SESSION_SECRET") or "").strip() or _EPHEMERAL_SECRET


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(_session_secret().encode()).digest())
    return Fernet(key)


def encrypt_token(raw: str) -> str:
    return _fernet().encrypt(raw.encode("utf-8")).decode("ascii")


def decrypt_token(token: str) -> str | None:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return None


def _sign_tx(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(canonical(payload).encode()).decode()
    sig = hmac.new(_session_secret().encode(), raw.encode(), "sha256").hexdigest()
    return f"{raw}.{sig}"


def _read_tx(cookie_val: str | None) -> dict | None:
    if not cookie_val or "." not in cookie_val:
        return None
    try:
        raw, sig = cookie_val.split(".", 1)
        expected = hmac.new(_session_secret().encode(), raw.encode(), "sha256").hexdigest()
        if not hmac.compare_digest(expected, sig):
            return None
        data = json.loads(base64.urlsafe_b64decode(raw))
        if int(data.get("exp", 0)) <= int(time.time()):
            return None
        return data
    except (ValueError, TypeError):
        return None


def _pkce_challenge(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )


def _cookie_secure() -> bool:
    return urlsplit(app_origin()).scheme == "https"


def check_browser_origin(req: Request) -> None:
    origin = req.headers.get("origin")
    if not origin:
        return
    allowed = {app_origin()}
    parsed = urlsplit(app_origin())
    if parsed.hostname in ("localhost", "127.0.0.1"):
        for host in ("localhost", "127.0.0.1"):
            allowed.add(f"http://{host}:{parsed.port or 80}")
            allowed.add(f"http://{host}:5173")
            allowed.add(f"http://{host}:5176")
    if origin.rstrip("/") not in allowed:
        failure(403, "INVALID_ORIGIN")


def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10, trust_env=False)


async def discover_oidc(iss: str) -> dict:
    cached = _OIDC_CACHE.get(iss)
    now = time.monotonic()
    if cached and cached[0] > now:
        return cached[1]
    async with _http_client() as client:
        doc = None
        for suffix in ("/.well-known/openid-configuration", "/.well-known/oauth-authorization-server"):
            resp = await client.get(iss + suffix)
            if resp.status_code == 200:
                doc = resp.json()
                break
        if not doc:
            raise ValueError("OIDC discovery unavailable")
    meta_iss = str(doc.get("issuer") or "").rstrip("/")
    if meta_iss != iss:
        raise ValueError("Issuer metadata mismatch")
    methods = doc.get("code_challenge_methods_supported")
    if methods is not None and "S256" not in methods:
        raise ValueError("PKCE S256 required")
    _OIDC_CACHE[iss] = (now + 300, doc)
    return doc


async def _jwks_keys(jwks_uri: str, *, force: bool = False) -> dict[str, object]:
    cached = _JWKS_CACHE.get(jwks_uri)
    now = time.monotonic()
    if not force and cached and cached[0] > now:
        return cached[1]
    async with _http_client() as client:
        resp = await client.get(jwks_uri)
        resp.raise_for_status()
        payload = resp.json()
    keys: dict[str, object] = {}
    for jwk in payload.get("keys") or []:
        kid = jwk.get("kid")
        kty = jwk.get("kty")
        alg_impl = None
        if kty == "RSA":
            alg_impl = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        elif kty == "EC":
            alg_impl = jwt.algorithms.ECAlgorithm.from_jwk(json.dumps(jwk))
        if kid and alg_impl is not None:
            keys[str(kid)] = alg_impl
    _JWKS_CACHE[jwks_uri] = (now + 300, keys)
    return keys


@dataclass(frozen=True)
class VerifiedToken:
    issuer: str
    subject: str
    scopes: frozenset[str]
    expires_at: datetime
    email: str | None = None


async def verify_jwt_token(
    token: str,
    *,
    expected_issuer: str,
    expected_audience: str,
    expected_nonce: str | None = None,
    require_access_token: bool = False,
) -> VerifiedToken:
    meta = await discover_oidc(expected_issuer)
    jwks_uri = meta.get("jwks_uri")
    if not jwks_uri:
        raise ValueError("Missing jwks_uri")
    header = jwt.get_unverified_header(token)
    alg = header.get("alg")
    if alg not in ("RS256", "ES256"):
        raise ValueError("Disallowed JWT alg")
    kid = str(header.get("kid") or "")
    keys = await _jwks_keys(str(jwks_uri))
    key = keys.get(kid)
    if key is None:
        keys = await _jwks_keys(str(jwks_uri), force=True)
        key = keys.get(kid)
    if key is None and len(keys) == 1 and not kid:
        key = next(iter(keys.values()))
    if key is None:
        raise ValueError("Unknown signing key")

    iss_candidates = [expected_issuer, expected_issuer + "/"]
    last_err = None
    claims = None
    for iss_opt in iss_candidates:
        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=["RS256", "ES256"],
                audience=expected_audience,
                issuer=iss_opt,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
            break
        except jwt.InvalidIssuerError as exc:
            last_err = exc
    if claims is None:
        raise last_err or ValueError("Invalid token")

    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise ValueError("Missing sub")
    if expected_nonce is not None and claims.get("nonce") != expected_nonce:
        raise ValueError("Nonce mismatch")
    if require_access_token and "nonce" in claims:
        # Reject OIDC ID tokens presented as MCP access tokens.
        raise ValueError("ID token rejected as access token")

    raw_scopes: set[str] = set()
    if isinstance(claims.get("scope"), str):
        raw_scopes.update(claims["scope"].split())
    if isinstance(claims.get("scp"), list):
        raw_scopes.update(str(s) for s in claims["scp"])
    elif isinstance(claims.get("scp"), str):
        raw_scopes.update(claims["scp"].split())
    if isinstance(claims.get("permissions"), list):
        raw_scopes.update(str(s) for s in claims["permissions"])

    exp = datetime.fromtimestamp(int(claims["exp"]), tz=UTC)
    return VerifiedToken(
        issuer=expected_issuer,
        subject=sub,
        scopes=frozenset(raw_scopes),
        expires_at=exp,
        email=str(claims["email"]) if claims.get("email") else None,
    )


def ensure_oauth_account(db, issuer: str, subject: str, email: str | None = None) -> tuple[str, bool]:
    from .catalog import locate

    existing = db.execute(
        "select account_id, onboarding_complete from twiggy.oauth_users where issuer=%s and subject=%s for update",
        (issuer, subject),
    ).fetchone()
    if existing:
        return str(existing["account_id"]), bool(existing["onboarding_complete"])
    profile = locate(
        db,
        {
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
            "budget": 500,
            "address": "Bengaluru demo address",
            "allergens_acknowledged": True,
        },
    )
    internal_digest = "oauth:" + secrets.token_hex(24)
    acct = db.execute(
        "insert into twiggy.accounts(token_digest,expires_at,profile) values(%s,clock_timestamp()+interval '365 days',%s) returning id",
        (internal_digest, Jsonb(profile)),
    ).fetchone()
    uid = acct["id"]
    db.execute("select set_config('twiggy.owner_id',%s,true)", (str(uid),))
    db.execute(
        "insert into twiggy.oauth_users(issuer,subject,account_id,email,onboarding_complete) values(%s,%s,%s,%s,false)",
        (issuer, subject, uid, email),
    )
    db.execute(
        "insert into twiggy.memory_settings(owner_id,enabled) values(%s,true) on conflict(owner_id) do nothing",
        (uid,),
    )
    return str(uid), False


def get_session_record(db, raw_session_id: str) -> dict | None:
    if not raw_session_id or len(raw_session_id) < 20:
        return None
    id_dig = digest(raw_session_id)
    row = db.execute(
        """select s.owner_id, s.issuer, s.subject, s.csrf_token, s.expires_at,
                  u.email, u.onboarding_complete, a.profile, a.revision
           from twiggy.web_sessions s
           join twiggy.accounts a on a.id = s.owner_id
           left join twiggy.oauth_users u on u.account_id = s.owner_id
           where s.id_digest=%s and s.expires_at>clock_timestamp()""",
        (id_dig,),
    ).fetchone()
    return row


def get_mcp_grant(db, owner_id) -> dict | None:
    db.execute("select set_config('twiggy.owner_id',%s,true)", (str(owner_id),))
    return db.execute(
        "select client_id,resource,scopes,encrypted_token,expires_at from twiggy.mcp_grants where owner_id=%s and expires_at>clock_timestamp()",
        (owner_id,),
    ).fetchone()


router = APIRouter(prefix="/api/auth")


def _password_enabled() -> bool:
    from .supabase_auth import config

    return bool(config())


@router.get("/session")
def session_info(req: Request):
    cfg = auth0_config()
    storage = req.app.state.pool
    raw_sid = req.cookies.get(SESSION_COOKIE)
    if not (raw_sid and storage):
        return {
            "authenticated": False,
            "auth_mode": "none",
            "auth0_enabled": bool(cfg),
            "password_enabled": _password_enabled(),
            "eval_enabled": os.getenv("ENABLE_EVAL_TOKENS", "false").lower() == "true",
            "onboarding_complete": False,
            "mcp_grant": None,
        }

    def _read():
        with storage.connection() as db:
            row = get_session_record(db, raw_sid)
            if not row:
                return None
            grant = get_mcp_grant(db, row["owner_id"])
            return row, grant

    res = _read()
    if not res:
        return {
            "authenticated": False,
            "auth_mode": "none",
            "auth0_enabled": bool(cfg),
            "password_enabled": _password_enabled(),
            "eval_enabled": os.getenv("ENABLE_EVAL_TOKENS", "false").lower() == "true",
            "onboarding_complete": False,
            "mcp_grant": None,
        }
    row, grant = res
    now = datetime.now(UTC)
    return {
        "authenticated": True,
        "auth_mode": "account",
        "auth0_enabled": bool(cfg),
        "password_enabled": _password_enabled(),
        "eval_enabled": os.getenv("ENABLE_EVAL_TOKENS", "false").lower() == "true",
        "onboarding_complete": bool(row["onboarding_complete"]),
        "csrf_token": row["csrf_token"],
        "user": {
            "email": row.get("email"),
            "subject": row["subject"],
            "revision": row["revision"],
            "profile": row["profile"],
        },
        "mcp_grant": (
            {
                "connected": True,
                "scopes": grant["scopes"],
                "resource": grant["resource"],
                "expires_in_seconds": max(
                    0, int((grant["expires_at"] - now).total_seconds())
                ),
            }
            if grant
            else {"connected": False, "scopes": [], "resource": mcp_resource(), "expires_in_seconds": 0}
        ),
    }


async def _start_auth(req: Request, purpose: str, next_hash: str, scopes: str):
    cfg = auth0_config()
    if not cfg:
        failure(503, "AUTH_NOT_CONFIGURED")
    meta = await discover_oidc(cfg["issuer"])
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = _pkce_challenge(verifier)
    tx_payload = {
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "purpose": purpose,
        "next_hash": next_hash.lstrip("#")[:40],
        "exp": int(time.time()) + 600,
    }
    params = {
        "response_type": "code",
        "client_id": cfg["client_id"],
        "redirect_uri": cfg["callback_url"],
        "scope": scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if purpose == "mcp_grant":
        params["resource"] = mcp_resource()
        params["audience"] = mcp_resource()
    auth_url = str(meta["authorization_endpoint"]) + "?" + urlencode(params)
    resp = RedirectResponse(auth_url, status_code=302)
    resp.set_cookie(
        TX_COOKIE,
        _sign_tx(tx_payload),
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(),
        max_age=600,
    )
    return resp


@router.get("/login")
async def login(req: Request, next: str = "chat"):
    return await _start_auth(req, "login", next, "openid profile email")


def _regrant_password_account(req: Request) -> bool:
    from .supabase_auth import config, grant_chat

    cfg, raw_sid, storage = config(), req.cookies.get(SESSION_COOKIE), req.app.state.pool
    if not (cfg and raw_sid and storage):
        return False
    with storage.connection() as db:
        row = get_session_record(db, raw_sid)
        if not row or row["issuer"] != cfg["issuer"]:
            return False
        grant_chat(db, row["owner_id"])
    return True


@router.get("/login/mcp")
async def login_mcp(req: Request, scope: str = " ".join(MCP_SCOPES), next: str = "apps"):
    requested = [s for s in scope.split() if s in MCP_SCOPES] or list(MCP_SCOPES)
    if await run_in_threadpool(_regrant_password_account, req):
        return RedirectResponse(f"{app_origin()}/#{next.lstrip('#')[:40]}", status_code=302)
    return await _start_auth(
        req,
        "mcp_grant",
        next,
        "openid profile email " + " ".join(requested),
    )


@router.get("/callback")
async def callback(
    req: Request,
    response: Response,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    cfg = auth0_config()
    if not cfg:
        failure(503, "AUTH_NOT_CONFIGURED")
    tx = _read_tx(req.cookies.get(TX_COOKIE))
    if error:
        target = f"{app_origin()}/#login?auth_error={quote(error[:40])}"
        if tx and tx.get("purpose") == "mcp_grant":
            target = f"{app_origin()}/#apps?auth_error={quote(error[:40])}"
        resp = RedirectResponse(target, status_code=302)
        resp.delete_cookie(TX_COOKIE)
        return resp

    if not tx or not code or not state or not hmac.compare_digest(tx["state"], state):
        resp = RedirectResponse(f"{app_origin()}/#login?auth_error=invalid_state", status_code=302)
        resp.delete_cookie(TX_COOKIE)
        return resp

    meta = await discover_oidc(cfg["issuer"])
    token_data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": cfg["callback_url"],
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "code_verifier": tx["verifier"],
    }
    if tx.get("purpose") == "mcp_grant":
        token_data["resource"] = mcp_resource()

    async with _http_client() as client:
        tok_resp = await client.post(str(meta["token_endpoint"]), data=token_data)
    if tok_resp.status_code != 200:
        resp = RedirectResponse(f"{app_origin()}/#login?auth_error=token_exchange_failed", status_code=302)
        resp.delete_cookie(TX_COOKIE)
        return resp

    payload = tok_resp.json()
    id_tok = payload.get("id_token")
    if not id_tok:
        failure(401, "INVALID_ID_TOKEN")

    try:
        verified_id = await verify_jwt_token(
            id_tok,
            expected_issuer=cfg["issuer"],
            expected_audience=cfg["client_id"],
            expected_nonce=tx["nonce"],
        )
    except Exception as exc:
        raise HTTPException(401, {"code": "INVALID_ID_TOKEN"}) from exc

    verified_access: VerifiedToken | None = None
    access_tok = payload.get("access_token")
    if isinstance(access_tok, str) and access_tok.count(".") == 2:
        try:
            verified_access = await verify_jwt_token(
                access_tok,
                expected_issuer=cfg["issuer"],
                expected_audience=mcp_resource(),
                require_access_token=True,
            )
            if verified_access.subject != verified_id.subject:
                verified_access = None
        except Exception:  # noqa: BLE001 - access token may not target MCP audience.
            verified_access = None

    raw_session_id = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    old_sid = req.cookies.get(SESSION_COOKIE)

    def _persist_session() -> tuple[str, bool]:
        with pool(req).connection() as db:
            uid, onboarded = ensure_oauth_account(
                db, cfg["issuer"], verified_id.subject, verified_id.email
            )
            db.execute("select set_config('twiggy.owner_id',%s,true)", (uid,))
            if old_sid:
                db.execute("delete from twiggy.web_sessions where id_digest=%s", (digest(old_sid),))
            db.execute(
                """insert into twiggy.web_sessions(id_digest,owner_id,issuer,subject,csrf_token,expires_at)
                   values(%s,%s,%s,%s,%s,clock_timestamp()+interval '12 hours')""",
                (digest(raw_session_id), uid, cfg["issuer"], verified_id.subject, csrf),
            )
            if verified_access and isinstance(access_tok, str):
                granted_scopes = sorted(verified_access.scopes.intersection(MCP_SCOPES))
                db.execute(
                    """insert into twiggy.mcp_grants(owner_id,client_id,resource,scopes,encrypted_token,expires_at)
                       values(%s,%s,%s,%s,%s,%s)
                       on conflict(owner_id) do update set
                         client_id=excluded.client_id,resource=excluded.resource,scopes=excluded.scopes,
                         encrypted_token=excluded.encrypted_token,expires_at=excluded.expires_at,
                         updated_at=clock_timestamp()""",
                    (
                        uid,
                        cfg["client_id"],
                        mcp_resource(),
                        granted_scopes,
                        encrypt_token(access_tok),
                        verified_access.expires_at,
                    ),
                )
            return uid, onboarded

    _, onboarded = await run_in_threadpool(_persist_session)
    dest = tx.get("next_hash") or "chat"
    if not onboarded and tx.get("purpose") == "login":
        dest = "onboard"
    resp = RedirectResponse(f"{app_origin()}/#{dest}", status_code=302)
    resp.delete_cookie(TX_COOKIE)
    resp.set_cookie(
        SESSION_COOKIE,
        raw_session_id,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(),
        max_age=43200,
    )
    return resp


@router.post("/logout")
def logout(req: Request, response: Response):
    check_browser_origin(req)
    raw_sid = req.cookies.get(SESSION_COOKIE)
    storage = req.app.state.pool
    if raw_sid and storage:
        with storage.connection() as db:
            row = get_session_record(db, raw_sid)
            if row:
                csrf = req.headers.get("x-csrf-token", "")
                if not hmac.compare_digest(csrf, row["csrf_token"]):
                    failure(403, "CSRF_REQUIRED")
                db.execute("select set_config('twiggy.owner_id',%s,true)", (str(row["owner_id"]),))
                db.execute("delete from twiggy.web_sessions where owner_id=%s", (row["owner_id"],))
                db.execute("delete from twiggy.mcp_grants where owner_id=%s", (row["owner_id"],))
    response.delete_cookie(SESSION_COOKIE)
    return {"logged_out": True}


@router.get("/grants")
def grants(req: Request):
    raw_sid = req.cookies.get(SESSION_COOKIE)
    storage = req.app.state.pool
    if not (raw_sid and storage):
        failure(401, "UNAUTHORIZED")
    with storage.connection() as db:
        row = get_session_record(db, raw_sid)
        if not row:
            failure(401, "UNAUTHORIZED")
        grant = get_mcp_grant(db, row["owner_id"])
    now = datetime.now(UTC)
    if not grant:
        return {"connected": False, "scopes": [], "resource": mcp_resource(), "expires_in_seconds": 0}
    return {
        "connected": True,
        "scopes": grant["scopes"],
        "resource": grant["resource"],
        "expires_in_seconds": max(0, int((grant["expires_at"] - now).total_seconds())),
    }


@router.post("/disconnect")
def disconnect(req: Request):
    check_browser_origin(req)
    raw_sid = req.cookies.get(SESSION_COOKIE)
    storage = req.app.state.pool
    if not (raw_sid and storage):
        failure(401, "UNAUTHORIZED")
    with storage.connection() as db:
        row = get_session_record(db, raw_sid)
        if not row:
            failure(401, "UNAUTHORIZED")
        csrf = req.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(csrf, row["csrf_token"]):
            failure(403, "CSRF_REQUIRED")
        db.execute("select set_config('twiggy.owner_id',%s,true)", (str(row["owner_id"]),))
        db.execute("delete from twiggy.mcp_grants where owner_id=%s", (row["owner_id"],))
    return {"connected": False}
