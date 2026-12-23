"""Stateless Streamable HTTP adapter for the eight Twiggy commerce operations."""

import json
import os
import re
from dataclasses import dataclass
from typing import Callable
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

from . import cart, catalog, models, orders
from . import responses as out
from .common import account_transaction, digest


class MenuInput(models.MenuFilters):
    restaurant_id: str = Field(pattern=r"^R[0-9]{3}$")


class OrderInput(models.Body):
    order_id: models.ID


class CancelInput(OrderInput):
    request_id: models.ID | None = None


@dataclass(frozen=True)
class Binding:
    scope: str
    description: str
    params: type[BaseModel]
    output: TypeAdapter
    invoke: Callable

    def schema(self, name):
        read = self.scope.endswith(":read")
        return Tool(
            name=name,
            description=self.description,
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
    "search_restaurants": Binding(
        "catalog:read",
        "Find open restaurants and matching dishes in the profile city. Prices in INR and ETA in minutes are inclusive. Use the next cursor to page.",
        models.Filters,
        TypeAdapter(out.Page[out.Match]),
        lambda u, p, r: catalog.search(u, p),
    ),
    "get_menu": Binding(
        "catalog:read",
        "Read a restaurant menu by restaurant_id. An eligible=false listing cannot be ordered.",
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
        "Add a dish, set quantity, remove, clear, swap or replace_restaurant. Send expected_version and unique request_id. Only retry with offer_id after the user approves that specific change.",
        models.Edit,
        TypeAdapter(out.Edited),
        lambda u, p, r: cart.change(p, u, r),
    ),
    "view_cart": Binding(
        "cart:read",
        "Read the active cart, current version, total, ETA and blockers.",
        models.Body,
        TypeAdapter(out.Cart),
        lambda u, p, r: cart.view(u),
    ),
    "preview_order": Binding(
        "orders:preview",
        "Review the current cart. Show terms, wait for explicit approval and keep the five-minute confirmation_id private. Replaces previous review.",
        models.Versioned,
        TypeAdapter(out.Review),
        lambda u, p, r: orders.preview(u, p),
    ),
    "place_order": Binding(
        "orders:place",
        "Place a simulated order only after explicit approval of this review. SECOND_CONFIRMATION_REQUIRED means no order yet. Ask again and use the replacement ID with a fresh request_id.",
        models.Confirm,
        TypeAdapter(out.Committed | out.Challenge),
        lambda u, p, r: orders.place(p, u),
    ),
    "track_order": Binding(
        "orders:read",
        "Get the owner's simulated order timeline and cancellation eligibility.",
        OrderInput,
        TypeAdapter(out.Receipt),
        lambda u, p, r: orders.track(p.order_id, u),
    ),
    "cancel_order": Binding(
        "orders:cancel",
        "Cancel the specified simulated order after confirmation, before preparation starts.",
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
    with account_transaction(state.storage, state.token_digest) as user:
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
                **{k: v for k, v in exc.detail.items() if k == "current_version"},
            )
        except (DatabaseError, PoolTimeout):
            return problem("DATABASE_UNAVAILABLE", trace)
        except Exception:
            # Never let the SDK return a database or validation exception as tool text.
            return problem("INTERNAL_ERROR", trace)


def resource():
    return (
        os.getenv("MCP_RESOURCE")
        or (os.getenv("APP_ORIGIN") or "http://localhost:8000").rstrip("/") + "/mcp"
    )


def metadata():
    return {
        "resource": resource(),
        "scopes_supported": sorted(granted()),
        "bearer_methods_supported": ["header"],
    }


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
        "Twiggy Commerce",
        stateless_http=True,
        streamable_http_path="/mcp",
        json_response=True,
        max_request_body_size=65536,
        log_level="WARNING",
        transport_security=TransportSecuritySettings(
            allowed_hosts=hosts, allowed_origins=origins
        ),
    )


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
        match = (
            re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", auth[0], re.I)
            if len(auth) == 1
            else None
        )
        storage = req.app.state.pool
        key = digest(match[1]) if match else None
        metadata_url = (
            resource().removesuffix("/mcp")
            + "/.well-known/oauth-protected-resource/mcp"
        )
        if key and not storage:
            return await JSONResponse({"code": "DATABASE_UNAVAILABLE"}, 503)(
                scope, receive, send
            )
        if (
            not key
            or req.query_params
            or not await run_in_threadpool(active, storage, key)
        ):
            return await JSONResponse(
                {"code": "UNAUTHORIZED"},
                401,
                headers={
                    "WWW-Authenticate": f'Bearer resource_metadata="{metadata_url}"'
                },
            )(scope, receive, send)
        state.storage = storage
        state.token_digest = key
        state.scopes = granted()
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
