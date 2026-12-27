"""Short, owner-scoped transactions. No connection remains open while an LLM or MCP runs."""

import secrets
from contextlib import contextmanager
from datetime import UTC, datetime
from time import perf_counter

from psycopg.types.json import Jsonb

from ..common import Account, canonical, digest, failure
from . import episodic, memory, threads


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


def account(db, key, lock=False, *, owner_id=None):
    where = "id=%s" if owner_id else "token_digest=%s"
    arg = owner_id if owner_id else key
    row = db.execute(
        f"select * from twiggy.accounts where {where} and expires_at>clock_timestamp()"
        + (" for update" if lock else ""),
        (arg,),
    ).fetchone()
    if not row:
        failure(401, "UNAUTHORIZED")
    return row


class Turn:
    def __init__(self, storage, token, body, *, owner_id=None):
        self.storage = storage
        self.key = digest(token) if token else None
        self.owner_hint = owner_id
        self.body = body
        self.stored_input = "[message withheld]" if body.message else body.action.type
        self.events = []
        self.operation = None
        self.clock = perf_counter()
        self.queued = False
        self.extract = False
        self.shared = False
        self.episode = None
        self.episode_meta = None
        self.committed_episode = None
        self.mismatch = None
        self.reset_thread = False
        self.started = now()

    @contextmanager
    def connection(self):
        with self.storage.connection() as db:
            db.execute(
                "select set_config('twiggy.owner_id',%s,true)", (str(self.owner),)
            )
            yield db

    def cart_now(self):
        """The cart as saved, including changes made in the order panel."""
        with self.connection() as db:
            row = db.execute(
                "select lines,restrictions,approved_budget,profile from twiggy.accounts where id=%s",
                (self.owner,),
            ).fetchone()
            dishes = db.execute(
                """select d.id,d.name,d.restaurant_id,r.name restaurant_name,d.price,d.spice_level
                from twiggy.dishes d join twiggy.restaurants r on r.id=d.restaurant_id
                where d.id=any(%s::text[])""",
                (sorted(row["lines"]),),
            ).fetchall()
        lines = [
            dict(
                dish_id=d["id"],
                name=d["name"],
                quantity=row["lines"][d["id"]],
                price=d["price"],
                spice_level=d["spice_level"],
            )
            for d in sorted(dishes, key=lambda d: d["id"])
        ]
        budget = row["approved_budget"] or row["profile"]["budget"]
        limit = row["restrictions"].get("max_total")
        return dict(
            lines=lines,
            restaurant_id=dishes[0]["restaurant_id"] if dishes else None,
            restaurant_name=dishes[0]["restaurant_name"] if dishes else None,
            total=sum(x["quantity"] * x["price"] for x in lines),
            limit=limit,
            budget=budget,
            cap=min((c for c in (budget, limit) if c is not None), default=None),
        )

    def prices(self, ids):
        with self.connection() as db:
            rows = db.execute(
                "select id,name,restaurant_id,price from twiggy.dishes where id=any(%s::text[])",
                (list(ids),),
            ).fetchall()
        return {d["id"]: d for d in rows}

    def claim(self):
        body = self.body
        with self.storage.connection() as db:
            user = account(db, self.key, True, owner_id=self.owner_hint)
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
            kept = {k: self.state[k] for k in threads.KEPT_STATE if k in self.state}
            if self.state.get("revision") != user["revision"]:
                self.state = {"revision": user["revision"]}
                self.reset_thread = True
            if (datetime.now(UTC) - chat["updated_at"]).total_seconds() >= 1800:
                self.state = {"revision": user["revision"]}
                self.reset_thread = True
            self.state.update(kept)
            self.state.setdefault("episode_start", self.started)
            self.seq = db.execute(
                """insert into twiggy.turns(owner_id,conversation_id,turn_id,fingerprint,input)
              values(%s,%s,%s,%s,%s) returning seq""",
                (
                    *self.ids,
                    fp,
                    self.stored_input,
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
               where owner_id=%s and conversation_id=%s and seq>=%s and status='DONE' and input<>'[message withheld]'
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
                "select scope,attribute,value,polarity,statement from twiggy.preference_facts where owner_id=%s and expires_at>clock_timestamp() order by confirmed_at desc",
                (self.owner,),
            ).fetchall(), pending

    def forget_history(self):
        with self.connection() as db:
            threads.forget_history(db, self.owner)
        self.state.update(summarized_seq=self.seq, erased_seq=self.seq)

    def recall(self, text):
        if not self.settings["enabled"]:
            return []
        with self.connection() as db:
            if memory.settings(db, self.owner) != self.settings:
                return []
            return memory.recall(db, self.owner, text)

    def confirmation(self, request_id):
        with self.storage.connection() as db:
            user = account(db, self.key, owner_id=self.owner_hint)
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

    def forget_facts(self, target: str, scope: str | None = None):
        t = (target or "").strip().lower()
        with self.connection() as db:
            db.execute("select id from twiggy.accounts where id=%s for update", (self.owner,))
            rows = db.execute(
                "select scope,attribute,value from twiggy.preference_facts where owner_id=%s"
                + (" and scope=%s" if scope else ""),
                (self.owner, scope) if scope else (self.owner,),
            ).fetchall()
            matched = []
            for r in rows:
                val = r["value"].lower()
                if not t or t in val or val in t or t == r["attribute"].lower():
                    matched.append(r)
            if not matched:
                return []
            db.execute(
                """insert into twiggy.memory_settings(owner_id,enabled,generation) values(%s,true,1)
                on conflict(owner_id) do update set generation=memory_settings.generation+1""",
                (self.owner,),
            )
            for r in matched:
                db.execute(
                    "delete from twiggy.preference_facts where owner_id=%s and scope=%s and attribute=%s",
                    (self.owner, r["scope"], r["attribute"]),
                )
            self.settings = memory.settings(db, self.owner)
            return matched

    def active_facts_sync(self):
        with self.connection() as db:
            return db.execute(
                """select scope,attribute,value,polarity,coalesce(statement,value) as statement,
                          conversation_id::text,turn_id,revision,confirmed_at::text,expires_at::text
                   from twiggy.preference_facts where owner_id=%s and expires_at>clock_timestamp()""",
                (self.owner,),
            ).fetchall()

    def active_episodes_sync(self):
        with self.connection() as db:
            rows = db.execute(
                """select e.conversation_id::text,e.turn_id,e.started_at::text,e.ended_at::text,
                          e.summary,e.outcome,e.order_id::text,
                          o.restaurant_id,o.receipt,r.name as restaurant_name,r.cuisine
                   from twiggy.episodes e
                   left join twiggy.orders o on o.owner_id=e.owner_id and o.id=e.order_id
                   left join twiggy.restaurants r on r.id=o.restaurant_id
                   where e.owner_id=%s and e.ended_at>clock_timestamp()-interval '30 days'
                   order by e.ended_at desc limit 50""",
                (self.owner,),
            ).fetchall()
            out = []
            for r in rows:
                receipt = r.get("receipt") or {}
                meta = {}
                if r.get("restaurant_id"):
                    meta["restaurant_id"] = r["restaurant_id"]
                    meta["restaurant_name"] = r.get("restaurant_name")
                    meta["cuisine"] = r.get("cuisine")
                    meta["total"] = receipt.get("total")
                    meta["dishes"] = [
                        {
                            "dish_id": str(line.get("dish_id") or ""),
                            "name": str(line.get("name") or ""),
                            "quantity": int(line.get("quantity") or 1),
                            "unit_price": line.get("unit_price"),
                        }
                        for line in (receipt.get("lines") or [])
                        if line.get("dish_id")
                    ]
                out.append(
                    episodic.build_episode_doc(
                        conversation_id=r["conversation_id"],
                        turn_id=r["turn_id"],
                        started_at=r["started_at"],
                        ended_at=r["ended_at"],
                        outcome=r["outcome"],
                        summary=r["summary"],
                        order_id=r.get("order_id"),
                        meta=meta,
                    )
                )
            return out

    def episodes(self):
        with self.connection() as db:
            if (
                not self.settings["enabled"]
                or memory.settings(db, self.owner) != self.settings
            ):
                return []
            return db.execute(
                "select ended_at::text,summary,outcome from twiggy.episodes where owner_id=%s and ended_at>clock_timestamp()-interval '30 days' order by ended_at desc,turn_id desc limit 10",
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
            ep_payload = self.episode
            ep_meta = dict(self.episode_meta or {})
            ep_outcome = reply["kind"]
            enqueue_ep = True
            if not ep_payload and self.mismatch and same:
                ep_payload = (self.mismatch["summary"], None)
                ep_meta = dict(self.mismatch)
                ep_outcome = "mismatch_resolved"
                enqueue_ep = False
            if ep_payload and same:
                summary, order = ep_payload
                if enqueue_ep and status == "DONE":
                    jobs.append("episode")
                personal = ep_outcome == "receipt" and not self.shared
                if personal:
                    jobs.append("order")
                started_at = self.state.get("episode_start", self.started)
                inserted_ep = db.execute(
                    """insert into twiggy.episodes(owner_id,conversation_id,turn_id,started_at,summary,outcome,order_id,personal_order_generation)
                 values (%s,%s,%s,%s,%s,%s,%s,%s) returning started_at::text,ended_at::text""",
                    (
                        *self.ids,
                        started_at,
                        summary,
                        ep_outcome,
                        order,
                        self.settings["generation"] if personal else None,
                    ),
                ).fetchone()
                self.committed_episode = episodic.build_episode_doc(
                    conversation_id=self.body.conversation_id,
                    turn_id=self.body.turn_id,
                    started_at=inserted_ep["started_at"],
                    ended_at=inserted_ep["ended_at"],
                    outcome=ep_outcome,
                    summary=summary,
                    order_id=order,
                    meta=ep_meta,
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
                """update twiggy.turns set input=%s,output=%s,events=%s,finished_at=clock_timestamp(),status=%s
                where owner_id=%s and conversation_id=%s and turn_id=%s and status='RUNNING'""",
                (
                    self.stored_input,
                    Jsonb(output),
                    Jsonb(self.events),
                    status,
                    *self.ids,
                ),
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
