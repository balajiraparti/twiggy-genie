"""Short, owner-scoped transactions. No connection remains open while an LLM or MCP runs."""

import secrets
from contextlib import contextmanager
from datetime import UTC, datetime
from time import perf_counter

from psycopg.types.json import Jsonb

from ..common import Account, canonical, digest, failure
from . import memory
from .providers import safe_message


def now():
    return datetime.now(UTC).isoformat()


def owned(db, owner, cid, lock=False):
    row = db.execute(
        "select * from twiggy.conversations where owner_id=%s and id=%s"
        + (" for update" if lock else ""),
        (owner, cid),
    ).fetchone()
    if not row:
        failure(404, "NOT_FOUND")
    return row


def account(db, key, lock=False):
    row = db.execute(
        "select * from twiggy.accounts where token_digest=%s and expires_at>clock_timestamp()"
        + (" for update" if lock else ""),
        (key,),
    ).fetchone()
    if not row:
        failure(401, "UNAUTHORIZED")
    return row


class Turn:
    def __init__(self, storage, token, body):
        self.storage = storage
        self.key = digest(token)
        self.body = body
        self.events = []
        self.operation = None
        self.clock = perf_counter()
        self.queued = False
        self.extract = False
        self.shared = False
        self.episode = None
        self.started = now()

    @contextmanager
    def connection(self):
        with self.storage.connection() as db:
            db.execute(
                "select set_config('twiggy.owner_id',%s,true)", (str(self.owner),)
            )
            yield db

    def claim(self):
        body = self.body
        with self.storage.connection() as db:
            user = account(db, self.key, True)
            self.owner = user["id"]
            db.execute(
                "select set_config('twiggy.owner_id',%s,true)", (str(self.owner),)
            )
            self.ids = (self.owner, body.conversation_id, body.turn_id)
            self.profile = {
                k: user["profile"][k] for k in ("diet", "allergens", "budget", "city")
            }
            chat = owned(db, *self.ids[:2], True)
            self.state = chat["state"]
            fp = digest(canonical(body.model_dump(mode="json")))
            # Abandon a crashed reader, never autonomously resubmit an uncertain purchase.
            db.execute(
                """update twiggy.turns set status=case when operation_id is null then 'FAILED' else 'UNKNOWN' end,
              finished_at=clock_timestamp() where owner_id=%s and status='RUNNING' and started_at<clock_timestamp()-interval '5 minutes'""",
                (self.owner,),
            )
            old = db.execute(
                "select * from twiggy.turns where owner_id=%s and conversation_id=%s and turn_id=%s",
                self.ids,
            ).fetchone()
            if old:
                if old["fingerprint"] != fp:
                    failure(409, "TURN_CONFLICT")
                if old["output"]:
                    return old["output"]
                failure(
                    409, "TURN_BUSY" if old["status"] == "RUNNING" else "CHECK_STATUS"
                )
            if db.execute(
                "select 1 from twiggy.turns where owner_id=%s and status='RUNNING'",
                (self.owner,),
            ).fetchone():
                failure(409, "TURN_BUSY")
            self.settings = memory.settings(db, self.owner)
            memory.expire(db, self.owner)
            if self.state.get("revision") != user["revision"]:
                self.state = {"revision": user["revision"]}
            if (datetime.now(UTC) - chat["updated_at"]).total_seconds() >= 1800:
                self.state = {"revision": user["revision"]}
            self.state.setdefault("episode_start", self.started)
            self.seq = db.execute(
                """insert into twiggy.turns(owner_id,conversation_id,turn_id,fingerprint,input)
              values(%s,%s,%s,%s,%s) returning seq""",
                (
                    *self.ids,
                    fp,
                    safe_message(body.message) if body.message else body.action.type,
                ),
            ).fetchone()["seq"]

    def event(self, kind, **data):
        item = dict(
            type=kind,
            turn_id=self.body.turn_id,
            occurred_at=now(),
            trace_seq=self.seq * 100 + len(self.events),
            **data,
        )
        self.events.append(item)
        return item

    def before_tool(self, operation=None):
        with self.connection() as db:
            row = db.execute(
                """update twiggy.turns set operation_id=coalesce(%s,operation_id)
              where owner_id=%s and conversation_id=%s and turn_id=%s and status='RUNNING'
              returning stop_requested""",
                (operation, *self.ids),
            ).fetchone()
            if not row or row["stop_requested"]:
                raise InterruptedError
            if operation:
                self.operation = operation

    def still_enabled(self):
        with self.connection() as db:
            return (
                self.settings["enabled"]
                and memory.settings(db, self.owner) == self.settings
            )

    def history(self):
        if "since" not in self.state:
            return []
        with self.connection() as db:
            return db.execute(
                """select seq,input,output->>'text' as answer from twiggy.turns
               where owner_id=%s and conversation_id=%s and seq>=%s and status='DONE'
               order by seq desc limit 6""",
                (*self.ids[:2], self.state["since"]),
            ).fetchall()

    def past_carts(self):
        with self.connection() as db:
            return db.execute(
                """select finished_at::text as at,output->'cart'->'lines' as lines,output->'cart'->'total' as total
                from twiggy.turns where owner_id=%s and status='DONE' and output ? 'cart' order by seq desc limit 5""",
                (self.owner,),
            ).fetchall()

    def preferences(self):
        with self.connection() as db:
            if (
                not self.settings["enabled"]
                or memory.settings(db, self.owner) != self.settings
            ):
                return [], False
            pending = bool(
                db.execute(
                    "select 1 from twiggy.memory_jobs where owner_id=%s and generation=%s and kind='extract'",
                    (self.owner, self.settings["generation"]),
                ).fetchone()
            )
            return db.execute(
                "select value from twiggy.preference_facts where owner_id=%s and expires_at>clock_timestamp() order by confirmed_at desc",
                (self.owner,),
            ).fetchall(), pending

    def recall(self, text):
        if not self.settings["enabled"]:
            return []
        with self.connection() as db:
            if memory.settings(db, self.owner) != self.settings:
                return []
            return memory.recall(db, self.owner, text)

    def confirmation(self, request_id):
        with self.storage.connection() as db:
            user = account(db, self.key)
            op = db.execute(
                "select result->>'_nonce' nonce from twiggy.operations where owner_id=%s and request_id=%s",
                (self.owner, request_id),
            ).fetchone()
            if not op or not op["nonce"]:
                return None
            return Account(db, user).sign("review:" + op["nonce"])

    def orders(self, active=False):
        with self.storage.connection() as db:
            cond = (
                " and cancelled_at is null and placed_at>clock_timestamp()-interval '150 seconds'"
                if active
                else ""
            )
            return db.execute(
                "select id::text,receipt,placed_at from twiggy.orders where owner_id=%s"
                + cond
                + " order by placed_at desc,id desc limit 5",
                (self.owner,),
            ).fetchall()

    def episodes(self):
        with self.connection() as db:
            if (
                not self.settings["enabled"]
                or memory.settings(db, self.owner) != self.settings
            ):
                return []
            return db.execute(
                "select summary,ended_at::text from twiggy.episodes where owner_id=%s and ended_at>clock_timestamp()-interval '30 days' order by ended_at desc,turn_id desc limit 2",
                (self.owner,),
            ).fetchall()

    def finish(self, reply, status="DONE"):
        with self.connection() as db:
            db.execute(
                "select id from twiggy.accounts where id=%s for update", (self.owner,)
            )
            same = (
                self.settings["enabled"]
                and memory.settings(db, self.owner, True) == self.settings
            )
            jobs = []
            if same and status == "DONE" and self.extract:
                jobs.append("extract")
            if self.episode and same:
                summary, order = self.episode
                jobs.append("episode")
                personal = reply["kind"] == "receipt" and not self.shared
                if personal:
                    jobs.append("order")
                db.execute(
                    """insert into twiggy.episodes(owner_id,conversation_id,turn_id,started_at,summary,outcome,order_id,personal_order_generation)
                 values (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        *self.ids,
                        self.state.get("episode_start", self.started),
                        summary,
                        reply["kind"],
                        order,
                        self.settings["generation"] if personal else None,
                    ),
                )
            if self.episode:
                self.state.pop("episode_start", None)
            self.event("decision", outcome=reply["kind"])
            self.state.pop("recent", None)
            self.state.setdefault("since", self.seq)
            self.event(
                "timing",
                duration_ms=round(1000 * (perf_counter() - self.clock)),
                jobs=jobs,
            )
            output = dict(
                reply,
                turn_id=self.body.turn_id,
                conversation_id=str(self.body.conversation_id),
                status=status,
            )
            if self.operation:
                output["operation_ref"] = self.operation
            updated = db.execute(
                """update twiggy.turns set output=%s,events=%s,finished_at=clock_timestamp(),status=%s
                where owner_id=%s and conversation_id=%s and turn_id=%s and status='RUNNING'""",
                (Jsonb(output), Jsonb(self.events), status, *self.ids),
            )
            for kind in jobs:
                db.execute(
                    """insert into twiggy.memory_jobs(owner_id,conversation_id,turn_id,generation,kind,due_at)
                 values (%s,%s,%s,%s,%s,clock_timestamp()+%s*interval '1 second')""",
                    (
                        *self.ids,
                        self.settings["generation"],
                        kind,
                        151 if kind == "order" else 0,
                    ),
                )
                self.queued = True
            if not updated.rowcount:
                failure(409, "TURN_CONFLICT")
            db.execute(
                "update twiggy.conversations set state=%s,updated_at=clock_timestamp() where owner_id=%s and id=%s",
                (Jsonb(self.state), *self.ids[:2]),
            )
            return output

    def wait(self, kind, **params):
        self.state["pending"] = dict(kind=kind, ref=secrets.token_urlsafe(18), **params)
        return self.state["pending"]["ref"]
