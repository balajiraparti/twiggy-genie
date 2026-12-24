import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import Error as DatabaseError
from psycopg_pool import ConnectionPool, PoolTimeout
from starlette.exceptions import HTTPException as StarletteError
from starlette.routing import Route

from .cart import router as cart
from .catalog import router as catalogue
from .db import database_url, dict_row
from .genie.api import router as genie
from .genie.learning import worker
from .mcp_server import Transport, create_server, metadata
from .orders import router as orders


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
    workers = (
        [
            asyncio.create_task(worker(pool, app.state.memory_wake, extract))
            for extract in (True, False)
        ]
        if pool
        else []
    )
    try:
        server = create_server()
        app.state.mcp_http = server.streamable_http_app()
        async with server.session_manager.run():
            yield
    finally:
        for task in workers:
            task.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        if pool:
            pool.close()


app = FastAPI(title="Twiggy Commerce", version="1.0", lifespan=lifespan)


app.include_router(catalogue)
app.include_router(cart)
app.include_router(orders)
app.include_router(genie)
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
    try:
        if (
            req.method in ("PUT", "POST")
            and int(req.headers.get("content-length", "0")) > 65536
        ):
            response = error(req, 413, "BODY_TOO_LARGE")
        elif (
            req.method in ("PUT", "POST")
            and (body := await req.body())
            and len(body) > 65536
        ):
            response = error(req, 413, "BODY_TOO_LARGE")
        elif (
            req.method in ("PUT", "POST")
            and body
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
    response.headers["Cache-Control"] = "no-store"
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
    if req.app.state.pool:
        with req.app.state.pool.connection() as db:
            if db.execute(
                "select 1 from twiggy.schema_version where version=1 and (select count(*) from twiggy.dishes)=3000 and (select count(*) from twiggy.restaurants)=120"
            ).fetchone():
                return health()
    return JSONResponse({"status": "unavailable"}, 503)
