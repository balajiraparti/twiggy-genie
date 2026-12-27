"""Authenticated agent, conversation snapshots and private memory controls."""

import asyncio
import json
import os
import re
from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StrictBool, model_validator
from starlette.concurrency import run_in_threadpool

from .. import oauth
from ..common import User, failure, pool, resolve_http_owner
from ..models import ID, Command
from . import episodic, mem0_memory, memory, memstore, threads, voice
from .graph import GRAPH, Run
from .providers import CommandAction
from .store import Turn, owned
from .tools import Commerce, ToolFailure


def enabled():
    if os.getenv("ENABLE_GENIE") != "true":
        failure(503, "GENIE_DISABLED")


router = APIRouter(prefix="/api", dependencies=[Depends(enabled)])
Limit = Annotated[int, Query(ge=1, le=100)]


class Action(BaseModel, extra="forbid"):
    type: Literal[
        "confirm",
        "decline",
        "accept_budget",
        "accept_replacement",
        "decline_offer",
        "confirm_cancel",
        "decline_cancel",
    ]
    review_ref: ID
    stage: str | None = None
    order_id: str | None = None
    amount: int | None = None


class Chat(BaseModel, extra="forbid", str_strip_whitespace=True):
    conversation_id: UUID
    turn_id: ID
    message: str | None = Field(None, min_length=1, max_length=4000)
    action: Action | CommandAction | None = None

    @model_validator(mode="after")
    def check(self):
        if bool(self.message) == bool(self.action):
            raise ValueError("Provide a message or an action")
        return self


@router.post("/conversations")
def create(user: User, body: Command):
    return user.db.execute(
        """insert into twiggy.conversations(owner_id,request_id) values(%s,%s)
      on conflict(owner_id,request_id) do update set request_id=excluded.request_id returning id as conversation_id,created_at""",
        (user.id, body.request_id or uuid4().hex),
    ).fetchone()


@router.get("/conversations")
def conversations(user: User, limit: Limit = 25, offset: int = Query(0, ge=0)):
    return user.db.execute(
        "select id as conversation_id,created_at,updated_at from twiggy.conversations where owner_id=%s order by updated_at desc,id desc limit %s offset %s",
        (user.id, limit, offset),
    ).fetchall()


@router.get("/conversations/{cid}")
def history(user: User, cid: UUID, after: int = 0, limit: Limit = 50):
    owned(user.db, user.id, cid)
    return user.db.execute(
        """select seq,turn_id,input,output,status,started_at,finished_at,operation_id as operation_ref
      from twiggy.turns where owner_id=%s and conversation_id=%s and seq>%s order by seq limit %s""",
        (user.id, cid, after, limit),
    ).fetchall()


@router.get("/conversations/{cid}/activity")
def activity(user: User, cid: UUID, after: int = 0, limit: Limit = 50):
    owned(user.db, user.id, cid)
    return [
        r["item"]
        for r in user.db.execute(
            """select item from twiggy.turns t cross join lateral jsonb_array_elements(events) item
      where owner_id=%s and conversation_id=%s and (item->>'trace_seq')::bigint>%s and finished_at>clock_timestamp()-interval '7 days'
      order by (item->>'trace_seq')::bigint limit %s""",
            (user.id, cid, after, limit),
        )
    ]


@router.get("/conversations/{cid}/turns/{tid}")
def snapshot(user: User, cid: UUID, tid: ID):
    row = user.db.execute(
        "select status,output,operation_id as operation_ref from twiggy.turns where owner_id=%s and conversation_id=%s and turn_id=%s",
        (user.id, cid, tid),
    ).fetchone()
    if not row:
        failure(404, "NOT_FOUND")
    return row


@router.post("/conversations/{cid}/turns/{tid}/stop")
def stop(user: User, cid: UUID, tid: ID):
    row = user.db.execute(
        """update twiggy.turns set stop_requested=true where owner_id=%s and conversation_id=%s and turn_id=%s and status='RUNNING' returning operation_id""",
        (user.id, cid, tid),
    ).fetchone()
    if not row:
        failure(409, "NO_ACTIVE_TURN")
    return {"stop_requested": True, "operation_ref": row["operation_id"]}


def _delete_conversation_sql(user: User, cid: UUID) -> None:
    owned(user.db, user.id, cid, True)
    if user.db.execute(
        """select 1 from twiggy.turns t where owner_id=%s and conversation_id=%s
        and (status='RUNNING' or (status='UNKNOWN' and not exists (
          select 1 from twiggy.operations o where o.owner_id=t.owner_id and o.request_id=t.operation_id)))""",
        (user.id, cid),
    ).fetchone():
        failure(409, "CHECK_STATUS")
    user.db.execute(
        "delete from twiggy.conversations where owner_id=%s and id=%s", (user.id, cid)
    )


@router.delete("/conversations/{cid}")
async def delete(request: Request, user: User, cid: UUID, confirmed: bool = False):
    if not confirmed:
        failure(409, "CONFIRM_DELETE")
    await run_in_threadpool(_delete_conversation_sql, user, cid)
    store = getattr(request.app.state, "memory_store", None) or memstore.default_runtime().store
    checkpointer = getattr(request.app.state, "checkpointer", None) or memstore.default_runtime().checkpointer
    await memstore.erase_conversation(store, checkpointer, user.id, cid)
    if semantic := mem0_memory.get():
        # The chat is already gone, so a Mem0 outage is only logged, not reported as a failure.
        await run_in_threadpool(semantic.forget, user.id, conversation_id=cid)
    return {"deleted": True}


class Settings(BaseModel, extra="forbid"):
    enabled: StrictBool


@router.get("/memory")
def read_memory(user: User):
    """Saved tastes and meal decisions. Chat summaries are at /memory/chats."""
    memory.expire(user.db, user.id)
    return {
        "enabled": memory.settings(user.db, user.id)["enabled"],
        "facts": user.db.execute(
            "select scope,attribute,value,polarity,statement,revision,confirmed_at,expires_at,conversation_id,turn_id from twiggy.preference_facts where owner_id=%s order by confirmed_at desc",
            (user.id,),
        ).fetchall(),
        "episodes": user.db.execute(
            "select started_at,ended_at,summary,outcome,order_id,conversation_id,turn_id from twiggy.episodes where owner_id=%s order by ended_at desc limit 50",
            (user.id,),
        ).fetchall(),
    }


@router.get("/memory/chats")
async def read_chats(request: Request, user: User):
    store = getattr(request.app.state, "memory_store", None) or memstore.default_runtime().store
    items = await memstore.list_items(store, threads.namespace(user.id), limit=50)
    return [item.value for item in items]


@router.put("/memory")
def settings(user: User, body: Settings):
    # Chats held while memory was off stay out of it.
    if body.enabled:
        threads.forget_history(user.db, user.id)
    return user.db.execute(
        """insert into twiggy.memory_settings(owner_id,enabled,generation) values(%s,%s,1)
      on conflict(owner_id) do update set enabled=excluded.enabled,generation=memory_settings.generation+1 returning enabled""",
        (user.id, body.enabled),
    ).fetchone()


@router.delete("/memory")
async def erase(
    request: Request,
    user: User,
    attribute: str | None = Query(None, min_length=1, max_length=80),
    scope: ID = "any",
    confirmed: bool = False,
):
    if not confirmed:
        failure(409, "CONFIRM_DELETE")
    def _erase_sql():
        user.db.execute(
            """insert into twiggy.memory_settings(owner_id,enabled,generation) values(%s,true,1)
            on conflict(owner_id) do update set generation=memory_settings.generation+1""",
            (user.id,),
        )
        threads.forget_history(user.db, user.id)
        if attribute:
            user.db.execute(
                "delete from twiggy.preference_facts where owner_id=%s and scope=%s and (attribute=%s or attribute like %s)",
                (user.id, scope, attribute, attribute + ":%"),
            )
        else:
            user.db.execute(
                "delete from twiggy.preference_facts where owner_id=%s", (user.id,)
            )
            user.db.execute("delete from twiggy.episodes where owner_id=%s", (user.id,))

    await run_in_threadpool(_erase_sql)
    store = getattr(request.app.state, "memory_store", None) or memstore.default_runtime().store
    if attribute:
        await memstore.erase_preferences(store, user.id, scope=scope, attribute=attribute)
    else:
        await memstore.erase_preferences(store, user.id)
        await memstore.erase_episodes(store, user.id)
    await threads.erase(store, user.id)
    if semantic := mem0_memory.get():
        words = mem0_memory.terms_for(attribute) if attribute else None
        if await run_in_threadpool(semantic.forget, user.id, words) is None:
            # Everything else is erased; asking again is safe and finishes the job.
            failure(503, "MEMORY_PARTLY_ERASED")
    return {"deleted": True}


async def execute(run):
    turn = run.turn
    status = "DONE"
    graph = getattr(run.tools.app.state, "graph", None) or GRAPH
    config = {
        "configurable": {
            "thread_id": memstore.thread_id_for(turn.owner, turn.body.conversation_id)
        }
    }
    try:
        async with asyncio.timeout(100):
            # One checkpoint per turn keeps round trips to a remote database low.
            reply = (
                await graph.ainvoke({}, config=config, context=run, durability="exit")
            )["answer"]
    except ToolFailure as exc:
        code = exc.data["code"]
        if code in ("ALLERGEN_CONFLICT", "BUDGET_EXCEEDED", "REPLACE_REQUIRED", "RESTAURANT_CLOSED", "DISH_UNAVAILABLE"):
            turn.mismatch = {
                "actions_taken": [code],
                "situation": str(turn.stored_input)[:160],
                "lesson": f"Blocked action due to {code.lower().replace('_', ' ')}",
                "summary": f"Adjusted selection after {code.lower().replace('_', ' ')} check.",
            }
        reply = {
            "text": voice.failure(code),
            "kind": "error",
            "code": code,
        }
        status = "FAILED"
    except InterruptedError:
        status = "STOPPED"
        reply = {"kind": "stopped", "text": "Okay, I stopped there."}
    except Exception as exc:  # noqa: BLE001 - record uncertain writes even on SDK failures.
        turn.event("failure", error=type(exc).__name__)
        status = "UNKNOWN" if turn.operation else "FAILED"
        reply = {
            "kind": "error",
            "text": "I lost the connection part way through. Please check your cart and orders before trying again."
            if turn.operation
            else "Sorry, I couldn't finish that. Please try again.",
        }
    output = await run_in_threadpool(turn.finish, reply, status)
    if turn.committed_episode:
        store = run.store or getattr(run.tools.app.state, "memory_store", None)
        if store is not None and await run_in_threadpool(turn.still_enabled):
            await episodic.save_episode(store, turn.owner, turn.committed_episode)
    if turn.queued:
        run.tools.app.state.memory_wake.set()
    return output


tasks = set()


def pieces(text):
    """A reply cut into runs of two words. Joined, they give the text back unchanged."""
    words = re.findall(r"\S+\s*|\s+", text)
    return ["".join(words[i : i + 2]) for i in range(0, len(words), 2)]


@router.post("/chat")
async def chat(
    request: Request,
    body: Chat,
    cred: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
):
    owner_id, bearer_token, via_cookie = await resolve_http_owner(request, cred)
    mcp_token = bearer_token
    if via_cookie:
        def _load_delegated():
            with pool(request).connection() as db:
                grant = oauth.get_mcp_grant(db, owner_id)
                return oauth.decrypt_token(grant["encrypted_token"]) if grant else None

        mcp_token = await run_in_threadpool(_load_delegated)
        if not mcp_token:
            failure(403, "MCP_GRANT_REQUIRED")
    turn = Turn(pool(request), bearer_token, body, owner_id=owner_id)
    old = await run_in_threadpool(turn.claim)
    if not old:
        if body.message:
            turn.event(
                "greeting",
                text="Happy to help! Let me check that for you.",
                duration_ms=round(1000 * (perf_counter() - turn.clock)),
            )
        task = asyncio.create_task(
            execute(Run(turn, Commerce(request.app, mcp_token, turn)))
        )
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    if "text/event-stream" not in request.headers.get("accept", ""):
        return old or await asyncio.shield(task)

    async def stream():
        index = 0
        if not old:
            while True:
                while index < len(turn.events):
                    event = turn.events[index]
                    yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                    index += 1
                if task.done():
                    break
                await asyncio.wait([task], timeout=0.1)
        reply = old or task.result()
        if not old:
            # Only finished wording is streamed: every check in voice.py has already run.
            for piece in pieces(reply["text"]):
                delta = {"type": "text_delta", "turn_id": body.turn_id, "text": piece}
                yield f"event: text_delta\ndata: {json.dumps(delta)}\n\n"
        yield f"event: done\ndata: {json.dumps(reply)}\n\n"

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )
