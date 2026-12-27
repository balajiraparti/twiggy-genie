"""Stateless Streamable HTTP adapter for the Twiggy commerce and profile operations."""

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool

from . import cart, catalog, geocode, mcp_guide, models, oauth, orders
from . import responses as out
from .common import account_transaction, account_transaction_by_id, digest


class MenuInput(models.MenuFilters):
    restaurant_id: str = Field(pattern=r"^R[0-9]{3}$")


class OrderInput(models.Body):
    order_id: models.ID


class CancelInput(OrderInput):
    request_id: models.ID | None = None


class ProfileView(BaseModel):
    """What a client may read back. The address and coordinates stay on the server."""

    city: models.City
    diet: models.Diet
    allergens: list[str]
    budget: int | None
    revision: int
    onboarding_complete: bool
    address_saved: bool
    eta_from: Literal["city centre", "typed address", "saved location"]
    map_data: str | None


class SavedProfileView(ProfileView):
    cart_blockers: list[str]


class SaveProfileInput(models.Body):
    city: models.City
    diet: models.Diet
    allergens: models.Tags
    budget: models.Positive | None
    address: str | None = Field(None, min_length=1, max_length=500)
    expected_revision: int = Field(ge=1)


def profile_view(user):
    saved = catalog.profile(user)
    p = saved["profile"]
    return dict(
        {k: p[k] for k in ("city", "diet", "allergens", "budget", "revision")},
        onboarding_complete=saved["onboarding_complete"],
        address_saved=p["address"] != p["city"] + " demo address",
        eta_from={"manual": "saved location", "address": "typed address"}.get(
            p["location_source"], "city centre"
        ),
        map_data=geocode.ATTRIBUTION if p["location_source"] == "address" else None,
    )


def save_profile(user, params):
    old = user.profile
    # Saved coordinates belong to the old place once the city or address changes.
    moved = params.city != old["city"] or params.address not in (None, old["address"])
    keep = not moved and old.get("location_source") == "manual"
    address = params.address or (
        params.city + " demo address" if moved else old["address"]
    )
    changed = cart.update(
        models.Profile(
            **params.model_dump(exclude={"address"}),
            address=address,
            location_source="manual" if keep else "demo",
            lat=old["lat"] if keep else None,
            lng=old["lng"] if keep else None,
            allergens_acknowledged=True,
        ),
        user,
    )
    user.row["revision"] += 1
    return dict(profile_view(user), cart_blockers=changed["cart_blockers"])


@dataclass(frozen=True)
class Binding:
    scope: str
    params: type[BaseModel]
    output: TypeAdapter
    invoke: Callable

    def schema(self, name):
        read = self.scope.endswith(":read")
        return Tool(
            name=name,
            description=mcp_guide.TOOL_DESCRIPTIONS[name],
            inputSchema=self.params.model_json_schema(),
            outputSchema={
                **self.output.json_schema(mode="serialization"),
                "type": "object",
            },
            annotations=ToolAnnotations(
                readOnlyHint=read,
                destructiveHint=not read,
                idempotentHint=read or name == "cancel_order",
                openWorldHint=False,
            ),
        )


# The same input models, response projections and transaction handlers as REST.
TOOLS = {
    "get_profile": Binding(
        "profile:read",
        models.Body,
        TypeAdapter(ProfileView),
        lambda u, p, r: profile_view(u),
    ),
    "save_profile": Binding(
        "profile:write",
        SaveProfileInput,
        TypeAdapter(SavedProfileView),
        lambda u, p, r: save_profile(u, p),
    ),
    "search_restaurants": Binding(
        "catalog:read",
        models.Filters,
        TypeAdapter(out.Page[out.Match]),
        lambda u, p, r: catalog.search(u, p),
    ),
    "get_menu": Binding(
        "catalog:read",
        MenuInput,
        TypeAdapter(out.Menu),
        lambda u, p, r: catalog.menu(
            p.restaurant_id,
            u,
            models.MenuFilters(**p.model_dump(exclude={"restaurant_id"})),
        ),
    ),
    "add_to_cart": Binding(
        "cart:write",
        models.Edit,
        TypeAdapter(out.Edited),
        lambda u, p, r: cart.change(p, u, r),
    ),
    "view_cart": Binding(
        "cart:read",
        models.Body,
        TypeAdapter(out.Cart),
        lambda u, p, r: cart.view(u),
    ),
    "preview_order": Binding(
        "orders:preview",
        models.Versioned,
        TypeAdapter(out.Review),
        lambda u, p, r: orders.preview(u, p),
    ),
    "place_order": Binding(
        "orders:place",
        models.Confirm,
        TypeAdapter(out.Committed | out.Challenge),
        lambda u, p, r: orders.place(p, u),
    ),
    "get_order_history": Binding(
        "orders:read",
        models.Page,
        TypeAdapter(out.OrderHistory),
        lambda u, p, r: orders.delivered_history(u, p),
    ),
    "track_order": Binding(
        "orders:read",
        OrderInput,
        TypeAdapter(out.Receipt),
        lambda u, p, r: orders.track(p.order_id, u),
    ),
    "cancel_order": Binding(
        "orders:cancel",
        CancelInput,
        TypeAdapter(out.Committed),
        lambda u, p, r: orders.cancel(
            p.order_id, u, models.Command(request_id=p.request_id)
        ),
    ),
}
SCOPES = frozenset(t.scope for t in TOOLS.values())
DEFINITIONS = {name: t.schema(name) for name, t in TOOLS.items()}


def problem(code, trace, **details):
    data = {
        "code": code,
        "message": code.replace("_", " ").capitalize(),
        "retryable": code == "DATABASE_UNAVAILABLE",
        "request_id": trace,
        **details,
    }
    return CallToolResult(
        isError=True,
        structuredContent=data,
        content=[TextContent(type="text", text=json.dumps(data))],
    )


def execute(tool, params, request):
    state = request.state
    ctx = (
        account_transaction_by_id(state.storage, state.owner_id)
        if getattr(state, "owner_id", None)
        else account_transaction(state.storage, state.token_digest)
    )
    with ctx as user:
        result = tool.invoke(user, params, request)
        if isinstance(result, JSONResponse):
            # A budget or replacement proposal commits even though the cart edit did not.
            offer = json.loads(result.body)
            return problem(
                offer["code"],
                state.trace,
                offer_id=offer["offer_id"],
                proposed_total=offer["proposed_total"],
            )
        validated = tool.output.validate_python(result)
        return tool.output.dump_python(validated, mode="json")


class CommerceMCP(FastMCP):
    """Use FastMCP's discovery and dispatch hooks with flat Commerce schemas."""

    async def list_tools(self):
        scopes = self.get_context().request_context.request.state.scopes
        return [DEFINITIONS[name] for name, t in TOOLS.items() if t.scope in scopes]

    async def call_tool(self, name, arguments):
        request = self.get_context().request_context.request
        trace = request.state.trace
        tool = TOOLS.get(name)
        if not tool:
            return problem("UNKNOWN_TOOL", trace)
        if tool.scope not in request.state.scopes:
            request.state.missing_scope = tool.scope
            return problem("INSUFFICIENT_SCOPE", trace)
        try:
            params = tool.params.model_validate(arguments, strict=True)
        except ValidationError as exc:
            return problem(
                "VALIDATION_ERROR",
                trace,
                fields=[
                    str(e["loc"][0])
                    for e in exc.errors()
                    if e["loc"] and e["loc"][0] in tool.params.model_fields
                ][:10],
            )
        try:
            return await run_in_threadpool(execute, tool, params, request)
        except HTTPException as exc:
            return problem(
                exc.detail["code"],
                trace,
                **{k: v for k, v in exc.detail.items() if k in ("current_version", "current_revision")},
            )
        except (DatabaseError, PoolTimeout):
            return problem("DATABASE_UNAVAILABLE", trace)
        except Exception:
            # Never let the SDK return a database or validation exception as tool text.
            return problem("INTERNAL_ERROR", trace)


def resource():
    return oauth.mcp_resource()


def metadata():
    doc = {
        "resource": resource(),
        "scopes_supported": sorted(granted()),
        "bearer_methods_supported": ["header"],
    }
    cfg = oauth.auth0_config()
    if cfg:
        doc["authorization_servers"] = [cfg["issuer"]]
    return doc


def granted():
    configured = os.getenv("MCP_EVAL_SCOPES")
    return SCOPES if configured is None else SCOPES.intersection(configured.split())


def create_server():
    url = urlsplit(resource())
    if (
        url.path != "/mcp"
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or (
            url.scheme != "https"
            and not (
                url.scheme == "http"
                and url.hostname in ("localhost", "127.0.0.1", "::1")
            )
        )
    ):
        raise ValueError(
            "Configure an HTTPS MCP_RESOURCE ending in /mcp or use local HTTP"
        )
    hosts = [url.netloc]
    origins = [f"{url.scheme}://{url.netloc}"]
    if url.hostname in ("localhost", "127.0.0.1", "::1"):
        hosts.extend(["localhost:*", "127.0.0.1:*", "[::1]:*"])
        origins.extend(["http://localhost:*", "http://127.0.0.1:*", "http://[::1]:*"])
    return CommerceMCP(
        "Twiggy Genie",
        instructions=mcp_guide.instructions(),
        stateless_http=True,
        streamable_http_path="/mcp",
        json_response=True,
        max_request_body_size=65536,
        log_level="WARNING",
        transport_security=TransportSecuritySettings(
            allowed_hosts=hosts, allowed_origins=origins
        ),
    )


def describe(server, storage):
    """Add catalogue facts to the instructions, once. A failed read is retried next time."""
    if server.instructions != mcp_guide.RULES:
        return
    try:
        with storage.connection() as db:
            summary = mcp_guide.catalogue(db)
    except (DatabaseError, PoolTimeout):
        return
    # FastMCP exposes instructions read-only. The low-level server reads them per session.
    server._mcp_server.instructions = mcp_guide.instructions(summary)


def active(storage, key):
    with storage.connection() as db:
        return bool(
            db.execute(
                "select 1 from twiggy.accounts where token_digest=%s and expires_at>clock_timestamp()",
                (key,),
            ).fetchone()
        )


class Transport:
    """Authenticate every HTTP request, including initialization and discovery."""

    async def __call__(self, scope, receive, send):
        req = Request(scope, receive)
        state = req.state
        auth = req.headers.getlist("authorization")
        storage = req.app.state.pool
        metadata_url = (
            resource().removesuffix("/mcp")
            + "/.well-known/oauth-protected-resource/mcp"
        )
        def _unauth():
            return JSONResponse(
                {"code": "UNAUTHORIZED"},
                401,
                headers={
                    "WWW-Authenticate": f'Bearer resource_metadata="{metadata_url}"'
                },
            )(scope, receive, send)

        if len(auth) != 1 or req.query_params:
            return await _unauth()

        eval_match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", auth[0], re.IGNORECASE)
        jwt_match = re.fullmatch(
            r"Bearer ([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)", auth[0], re.IGNORECASE
        )
        if not eval_match and not jwt_match:
            return await _unauth()
        if not storage:
            return await JSONResponse({"code": "DATABASE_UNAVAILABLE"}, 503)(
                scope, receive, send
            )

        state.storage = storage
        if jwt_match:
            cfg = oauth.auth0_config()
            if not cfg:
                return await _unauth()
            try:
                verified = await oauth.verify_jwt_token(
                    jwt_match[1],
                    expected_issuer=cfg["issuer"],
                    expected_audience=resource(),
                    require_access_token=True,
                )
            except Exception:  # noqa: BLE001 - reject invalid JWTs without falling back to eval tokens.
                return await _unauth()

            def _resolve_oauth():
                with storage.connection() as db:
                    uid, _ = oauth.ensure_oauth_account(
                        db, cfg["issuer"], verified.subject, verified.email
                    )
                    return uid

            state.owner_id = await run_in_threadpool(_resolve_oauth)
            state.token_digest = None
            state.scopes = SCOPES.intersection(verified.scopes)
        else:
            key = digest(eval_match[1])
            if not await run_in_threadpool(active, storage, key):
                return await _unauth()
            state.owner_id = None
            state.token_digest = key
            state.scopes = granted()
        await run_in_threadpool(describe, req.app.state.mcp_server, storage)
        endpoint = req.app.state.mcp_http
        # Pass request-local state through the SDK, never the original credential.
        clean = {
            **scope,
            "headers": [
                (k, v)
                for k, v in scope["headers"]
                if k.lower() not in (b"authorization", b"cookie")
            ],
        }

        async def send_scoped(message):
            if message["type"] == "http.response.start" and hasattr(
                state, "missing_scope"
            ):
                message["status"] = 403
                challenge = f'Bearer error="insufficient_scope", scope="{state.missing_scope}", resource_metadata="{metadata_url}"'
                message["headers"] = [
                    *message["headers"],
                    (b"www-authenticate", challenge.encode("ascii")),
                ]
            await send(message)

        await endpoint(clean, receive, send_scoped)
