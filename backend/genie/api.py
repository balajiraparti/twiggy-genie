"""Authenticated agent, conversation snapshots and private memory controls."""

import asyncio
import json
import os
from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StrictBool, model_validator
from starlette.concurrency import run_in_threadpool

from ..common import User, failure, pool
from ..models import ID, Command
from . import memory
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


@router.delete("/conversations/{cid}")
def delete(user: User, cid: UUID, confirmed: bool = False):
    if not confirmed:
        failure(409, "CONFIRM_DELETE")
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
    return {"deleted": True}


class Settings(BaseModel, extra="forbid"):
    enabled: StrictBool


@router.get("/memory")
def read_memory(user: User):
    memory.expire(user.db, user.id)
    return {
        "enabled": memory.settings(user.db, user.id)["enabled"],
        "facts": user.db.execute(
            "select scope,attribute,value,revision,confirmed_at,expires_at,conversation_id,turn_id from twiggy.preference_facts where owner_id=%s order by confirmed_at desc",
            (user.id,),
        ).fetchall(),
        "episodes": user.db.execute(
            "select started_at,ended_at,summary,outcome,order_id,conversation_id,turn_id from twiggy.episodes where owner_id=%s order by ended_at desc limit 50",
            (user.id,),
        ).fetchall(),
    }


@router.put("/memory")
def settings(user: User, body: Settings):
    return user.db.execute(
        """insert into twiggy.memory_settings(owner_id,enabled,generation) values(%s,%s,1)
      on conflict(owner_id) do update set enabled=excluded.enabled,generation=memory_settings.generation+1 returning enabled""",
        (user.id, body.enabled),
    ).fetchone()


@router.delete("/memory")
def erase(
    user: User, attribute: ID | None = None, scope: ID = "any", confirmed: bool = False
):
    if not confirmed:
        failure(409, "CONFIRM_DELETE")
    user.db.execute(
        "update twiggy.memory_settings set generation=generation+1 where owner_id=%s",
        (user.id,),
    )
    if attribute:
        user.db.execute(
            "delete from twiggy.preference_facts where owner_id=%s and scope=%s and attribute=%s",
            (user.id, scope, attribute),
        )
    else:
        user.db.execute(
            "delete from twiggy.preference_facts where owner_id=%s", (user.id,)
        )
        user.db.execute("delete from twiggy.episodes where owner_id=%s", (user.id,))
    return {"deleted": True}


async def execute(run):
    turn = run.turn
    status = "DONE"
    try:
        async with asyncio.timeout(100):
            reply = (await GRAPH.ainvoke({}, context=run))["answer"]
    except ToolFailure as exc:
        code = exc.data["code"]
        reply = {
            "text": code.replace("_", " ").capitalize()
            + ". Please review your selection.",
            "kind": "error",
            "code": code,
        }
        status = "FAILED"
    except InterruptedError:
        status = "STOPPED"
        reply = {"kind": "stopped", "text": "Stopped before the next tool call."}
    except Exception as exc:  # noqa: BLE001 - record uncertain writes even on SDK failures.
        turn.event("failure", error=type(exc).__name__)
        status = "UNKNOWN" if turn.operation else "FAILED"
        reply = {
            "kind": "error",
            "text": "Check your cart and order history before retrying."
            if turn.operation
            else "I couldn't finish this request. Please try again.",
        }
    output = await run_in_threadpool(turn.finish, reply, status)
    if turn.queued:
        run.tools.app.state.memory_wake.set()
    return output


tasks = set()


@router.post("/chat")
async def chat(
    request: Request,
    body: Chat,
    cred: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
):
    if not cred:
        failure(401, "UNAUTHORIZED")
    turn = Turn(pool(request), cred.credentials, body)
    old = await run_in_threadpool(turn.claim)
    if not old:
        if body.message:
            turn.event(
                "greeting",
                text="Happy to help! Let me check that for you.",
                duration_ms=round(1000 * (perf_counter() - turn.clock)),
            )
        task = asyncio.create_task(
            execute(Run(turn, Commerce(request.app, cred.credentials, turn)))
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
        yield f"event: done\ndata: {json.dumps(old or task.result())}\n\n"

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )
