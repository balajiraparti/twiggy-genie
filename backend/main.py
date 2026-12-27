import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import Error as DatabaseError
from psycopg_pool import ConnectionPool, PoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteError
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

from .cart import router as cart
from . import transcribe
from .catalog import router as catalogue
from .db import database_url, dict_row
from .genie import graph as genie_graph
from .genie import mem0_memory, memstore, providers, ranking, safety
from .genie.api import router as genie
from .genie.learning import worker
from .mcp_server import Transport, create_server, metadata
from .oauth import router as auth_router
from .orders import router as orders
from .supabase_auth import router as password_router


async def warm(app, embeddings):
    """Load what a first message needs. /readyz waits for this, so that no diner has to."""
    try:
        await asyncio.gather(
            run_in_threadpool(safety.local, "rice"),
            # The first start may download the memory model, which outlasts a chat request.
            embeddings.aembed_documents(["rice"]),
        )
    finally:
        app.state.warming = False
    if ranking.enabled():
        ranking.load()  # In the background. Searches keep their usual order until it is ready.


@asynccontextmanager
async def lifespan(app):
    url = database_url()
    pool = None
    if url:
        pool = ConnectionPool(
            url,
            min_size=0,
            max_size=8,
            timeout=6,
            open=False,
            kwargs={
                "row_factory": dict_row,
                "prepare_threshold": None,
                "connect_timeout": 5,
            },
        )
        pool.open()
    app.state.pool = pool
    app.state.memory_wake = asyncio.Event()
    memory_runtime = await memstore.create_runtime(url)
    app.state.memory_runtime = memory_runtime
    app.state.memory_store = memory_runtime.store
    app.state.checkpointer = memory_runtime.checkpointer
    app.state.embeddings = memory_runtime.embeddings
    app.state.graph = genie_graph.build(
        checkpointer=memory_runtime.checkpointer,
        store=memory_runtime.store,
    )
    providers.set_shared_client(memory_runtime.http_client)
    workers = (
        [
            asyncio.create_task(
                worker(pool, app.state.memory_wake, extract, runtime=memory_runtime)
            )
            for extract in (True, False)
        ]
        if pool
        else []
    )
    if os.getenv("ENABLE_GENIE") == "true":
        app.state.warming = True
        workers.append(asyncio.create_task(warm(app, memory_runtime.embeddings)))
    if semantic := mem0_memory.get():
        semantic.start()  # Connects on its own thread, so startup does not wait.
    try:
        server = create_server()
        app.state.mcp_server = server
        app.state.mcp_http = server.streamable_http_app()
        async with server.session_manager.run():
            yield
    finally:
        providers.set_shared_client(None)
        for task in workers:
            task.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        await memory_runtime.close()
        if semantic:
            semantic.close()
        if pool:
            pool.close()


app = FastAPI(title="Twiggy Commerce", version="1.0", lifespan=lifespan)


app.include_router(catalogue)
app.include_router(cart)
app.include_router(orders)
app.include_router(auth_router)
app.include_router(password_router)
app.include_router(genie)
app.include_router(transcribe.router)
app.router.routes.append(Route("/mcp", Transport()))
app.get("/.well-known/oauth-protected-resource/mcp")(metadata)


def error(req, status, code, **details):
    return JSONResponse(
        {
            "code": code,
            "message": code.replace("_", " ").capitalize(),
            "request_id": req.state.trace,
            "retryable": status in (429, 503),
            **details,
        },
        status_code=status,
        headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
    )


@app.middleware("http")
async def guard(req: Request, call_next):
    req.state.trace = str(uuid4())
    # A voice recording is the one body that is larger than JSON needs and not JSON.
    voice = req.url.path == transcribe.PATH
    limit = transcribe.MAX_BYTES if voice else 65536
    try:
        if (
            req.method in ("PUT", "POST")
            and int(req.headers.get("content-length", "0")) > limit
        ):
            response = error(req, 413, "BODY_TOO_LARGE")
        elif (
            req.method in ("PUT", "POST")
            and (body := await req.body())
            and len(body) > limit
        ):
            response = error(req, 413, "BODY_TOO_LARGE")
        elif (
            req.method in ("PUT", "POST")
            and body
            and not voice
            and req.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            response = error(req, 415, "JSON_REQUIRED")
        else:
            response = await call_next(req)
    except (DatabaseError, PoolTimeout):
        response = (
            JSONResponse({"status": "unavailable"}, 503)
            if req.url.path == "/readyz"
            else error(req, 503, "DATABASE_UNAVAILABLE")
        )
    except Exception:
        response = error(req, 500, "INTERNAL_ERROR")
    response.headers["X-Request-ID"] = req.state.trace
    # Vite names these files by content hash, so they never change.
    response.headers["Cache-Control"] = (
        "public, max-age=31536000, immutable"
        if req.url.path.startswith("/assets/") and response.status_code == 200
        else "no-store"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.exception_handler(StarletteError)
async def handle(req, exc):
    return (
        error(req, exc.status_code, **exc.detail)
        if isinstance(exc.detail, dict)
        else error(
            req,
            exc.status_code,
            "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR",
        )
    )


@app.exception_handler(RequestValidationError)
async def invalid(req, exc):
    return error(
        req,
        422,
        "VALIDATION_ERROR",
        field_errors=[
            {"field": ".".join(map(str, e["loc"][:2])), "reason": e["type"]}
            for e in exc.errors()[:10]
        ],
    )


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/readyz")
def ready(req: Request):
    if getattr(req.app.state, "warming", False):
        return JSONResponse({"status": "starting"}, 503)
    if req.app.state.pool:
        with req.app.state.pool.connection() as db:
            if db.execute(
                "select 1 from twiggy.schema_version where version=1 and (select count(*) from twiggy.dishes)=3000 and (select count(*) from twiggy.restaurants)=120"
            ).fetchone():
                return health()
    return JSONResponse({"status": "unavailable"}, 503)


# Serve the built web app from the API's origin, so sign-in cookies work without CORS.
# Mounted last: every API, MCP and docs route above wins.
WEB = Path(os.getenv("WEB_DIST") or Path(__file__).parent.parent / "web/dist")
if (WEB / "index.html").is_file():
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
