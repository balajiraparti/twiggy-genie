"""LangGraph BaseStore, Checkpointer, and local CPU SentenceTransformer embeddings."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from threading import Event, Lock, Thread
from typing import Any

import httpx
from langchain_core.embeddings import Embeddings
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.base import (
    BaseStore,
    IndexConfig,
    Item,
    Op,
    Result,
    SearchItem,
    TTLConfig,
)
from langgraph.store.memory import InMemoryStore
from langgraph.store.postgres.aio import AsyncPostgresStore
from langgraph.store.postgres.base import PostgresIndexConfig
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from . import memory

log = logging.getLogger(__name__)

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DIMS = 384
SCORE_MIN = 0.35
INDEX_FIELDS = ["statement", "subject", "value", "summary", "lesson", "situation", "cuisine"]
PREF_TTL_MINUTES = 180 * 24 * 60.0
EPISODE_TTL_MINUTES = 30 * 24 * 60.0

TTL_CONFIG: TTLConfig = {
    "default_ttl": PREF_TTL_MINUTES,
    "refresh_on_read": False,
    "omit_expired": True,
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def cosine(a: list[float], b: list[float]) -> float:
    denom = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    if denom <= 0.0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / denom


def _signed_bucket(feature: str, buckets: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    raw = int.from_bytes(digest, "little")
    idx = raw % buckets
    sign = 1.0 if ((raw >> 63) & 1) == 0 else -1.0
    return idx, sign


def offline_vector(text: str) -> list[float]:
    """Deterministic 384-d unit vector using food concepts + hashed subwords (no network)."""
    vec = [0.0] * DIMS
    concepts = memory.embed(text)
    for i, val in enumerate(concepts):
        vec[i] = val * 2.0
    tokens = _TOKEN_RE.findall((text or "").lower())
    sub_dims = DIMS - len(concepts)
    for tok in tokens:
        idx, sign = _signed_bucket(f"w:{tok}", sub_dims)
        vec[len(concepts) + idx] += sign * 1.5
        padded = f"<{tok}>"
        for n in range(max(0, len(padded) - 2)):
            tri = padded[n : n + 3]
            c_idx, c_sign = _signed_bucket(f"c:{tri}", sub_dims)
            vec[len(concepts) + c_idx] += c_sign * 0.5
    norm = math.sqrt(sum(x * x for x in vec))
    if norm <= 0.0:
        return vec
    return [x / norm for x in vec]


def _item_text(value: dict[str, Any]) -> str:
    parts = [str(value[f]).strip() for f in INDEX_FIELDS if value.get(f)]
    return " ".join(parts)


_MODEL_CACHE: dict[str, Any] = {}
_MODEL_LOCK = Lock()


class FoodEmbeddings(Embeddings):
    """Small CPU SentenceTransformer wrapper with offline fallback."""

    def __init__(self, model_name: str | None = None):
        self.model_name = model_name or os.getenv("GENIE_EMBED_MODEL") or DEFAULT_MODEL
        self._failed = False
        self.fallback = False

    def _get_model(self):
        if os.getenv("GENIE_OFFLINE_EMBEDDINGS") == "true":
            self.fallback = True
            return None
        if self._failed:
            return None
        with _MODEL_LOCK:
            cached = _MODEL_CACHE.get(self.model_name)
            if cached is not None:
                return cached
            try:
                from sentence_transformers import SentenceTransformer

                try:
                    model = SentenceTransformer(
                        self.model_name, device="cpu", local_files_only=True
                    )
                except (OSError, ValueError):
                    model = SentenceTransformer(self.model_name, device="cpu")
                _MODEL_CACHE[self.model_name] = model
                return model
            except Exception as exc:  # noqa: BLE001 - degrade safely when model files cannot load.
                log.warning("SentenceTransformer unavailable (%s); using offline vectors", type(exc).__name__)
                self._failed = True
                self.fallback = True
                return None

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        cleaned = [t if (t and t.strip()) else " " for t in texts]
        model = self._get_model()
        if model is None:
            return [offline_vector(t) for t in cleaned]
        try:
            vectors = model.encode(
                cleaned,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
            return [row.tolist() for row in vectors]
        except Exception as exc:  # noqa: BLE001 - never fail requests on encoder error.
            log.warning("SentenceTransformer encode failed (%s); falling back", type(exc).__name__)
            self.fallback = True
            return [offline_vector(t) for t in cleaned]

    def embed_query(self, text: str) -> list[float]:
        # While the model is still loading, answer now with word matching instead of waiting.
        if self.model_name not in _MODEL_CACHE and _MODEL_LOCK.locked():
            return offline_vector(text or " ")
        return self.embed_documents([text])[0]

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.embed_documents, texts)

    async def aembed_query(self, text: str) -> list[float]:
        return (await self.aembed_documents([text]))[0]


def pref_namespace(owner_id: Any, scope: str | None = None) -> tuple[str, ...]:
    base = ("users", str(owner_id), "preferences")
    return (*base, scope) if scope else base


def episode_namespace(owner_id: Any) -> tuple[str, ...]:
    return ("users", str(owner_id), "episodes")


def thread_id_for(owner_id: Any, conversation_id: Any) -> str:
    return f"{owner_id}:{conversation_id}"



class _SelectorBridge:
    """Dedicated SelectorEventLoop daemon thread for psycopg async I/O when caller uses Windows ProactorEventLoop."""

    def __init__(self):
        self._loop = asyncio.SelectorEventLoop()
        ready = Event()

        def _run():
            asyncio.set_event_loop(self._loop)
            ready.set()
            self._loop.run_forever()

        self._thread = Thread(target=_run, name="pg-selector-bridge", daemon=True)
        self._thread.start()
        ready.wait(5)

    async def call(self, coro):
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, self._loop))

    def call_sync(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    async def _shutdown_tasks(self):
        current = asyncio.current_task()
        pending = [t for t in asyncio.all_tasks() if t is not current and not t.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def close(self):
        if self._loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self._shutdown_tasks(), self._loop).result(timeout=2)
            except Exception as exc:  # noqa: BLE001 - best-effort task drain on shutdown.
                log.debug("Bridge shutdown drain ignored (%s)", type(exc).__name__)
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=3)
        if not self._loop.is_closed():
            self._loop.close()


class _BridgedStore(BaseStore):
    def __init__(self, inner: BaseStore, bridge: _SelectorBridge):
        self._inner = inner
        self._bridge = bridge

    @property
    def supports_ttl(self) -> bool:
        return self._inner.supports_ttl

    @property
    def ttl_config(self) -> TTLConfig | None:
        return self._inner.ttl_config

    @property
    def index_config(self):
        return getattr(self._inner, "index_config", None)

    def batch(self, ops: Iterable[Op]) -> list[Result]:
        return self._bridge.call_sync(self._inner.abatch(ops))

    async def abatch(self, ops: Iterable[Op]) -> list[Result]:
        return await self._bridge.call(self._inner.abatch(ops))


class _BridgedSaver(BaseCheckpointSaver):
    def __init__(self, inner: BaseCheckpointSaver, bridge: _SelectorBridge):
        super().__init__(serde=inner.serde)
        self._inner = inner
        self._bridge = bridge

    def get_next_version(self, current, channel):
        return self._inner.get_next_version(current, channel)

    async def aget_tuple(self, config):
        return await self._bridge.call(self._inner.aget_tuple(config))

    async def alist(self, config, *, filter=None, before=None, limit=None):
        items = await self._bridge.call(
            self._collect_list(config, filter=filter, before=before, limit=limit)
        )
        for item in items:
            yield item

    async def _collect_list(self, config, *, filter=None, before=None, limit=None):
        return [item async for item in self._inner.alist(config, filter=filter, before=before, limit=limit)]

    async def aput(self, config, checkpoint, metadata, new_versions):
        return await self._bridge.call(self._inner.aput(config, checkpoint, metadata, new_versions))

    async def aput_writes(self, config, writes, task_id, task_path=""):
        return await self._bridge.call(self._inner.aput_writes(config, writes, task_id, task_path))

    async def adelete_thread(self, thread_id: str) -> None:
        return await self._bridge.call(self._inner.adelete_thread(thread_id))


@dataclass
class MemoryRuntime:
    checkpointer: BaseCheckpointSaver
    store: BaseStore
    embeddings: FoodEmbeddings
    vector_indexed: bool
    async_pool: AsyncConnectionPool | None = None
    http_client: httpx.AsyncClient | None = None
    bridge: _SelectorBridge | None = None
    mongo_client: Any | None = None

    async def close(self):
        if self.mongo_client is not None:
            await asyncio.to_thread(self.mongo_client.close)
        if self.http_client is not None:
            await self.http_client.aclose()
        if self.async_pool is not None:
            if self.bridge is not None:
                await self.bridge.call(self.async_pool.close())
            else:
                await self.async_pool.close()
        if self.bridge is not None:
            self.bridge.close()


_DEFAULT_RUNTIME: MemoryRuntime | None = None
_DEFAULT_LOCK = Lock()


def default_runtime() -> MemoryRuntime:
    global _DEFAULT_RUNTIME
    with _DEFAULT_LOCK:
        if _DEFAULT_RUNTIME is None:
            emb = FoodEmbeddings()
            idx: IndexConfig = {"dims": DIMS, "embed": emb, "fields": INDEX_FIELDS}
            _DEFAULT_RUNTIME = MemoryRuntime(
                checkpointer=InMemorySaver(),
                store=InMemoryStore(index=idx),
                embeddings=emb,
                vector_indexed=True,
            )
        return _DEFAULT_RUNTIME


# A chat quiet for this long loses its checkpoints. Its turns stay in Postgres and reseed them.
CHECKPOINT_TTL_SECONDS = 30 * 24 * 3600


def mongo_checkpointer(uri: str):
    """Conversation state in MongoDB, one thread per diner and chat (see thread_id_for)."""
    from langgraph.checkpoint.mongodb import MongoDBSaver
    from pymongo import MongoClient

    client = MongoClient(uri, serverSelectionTimeoutMS=8000, appname="twiggy-genie")
    try:
        client.admin.command("ping")
        saver = MongoDBSaver(
            client,
            db_name=os.getenv("MONGODB_DB") or "twiggy_genie",
            ttl=CHECKPOINT_TTL_SECONDS,
        )
    except Exception:
        client.close()
        raise
    return saver, client


async def create_runtime(database_url: str | None) -> MemoryRuntime:
    emb = FoodEmbeddings()
    client = httpx.AsyncClient(timeout=25, trust_env=False)
    if not database_url:
        idx: IndexConfig = {"dims": DIMS, "embed": emb, "fields": INDEX_FIELDS}
        return MemoryRuntime(
            checkpointer=InMemorySaver(),
            store=InMemoryStore(index=idx),
            embeddings=emb,
            vector_indexed=True,
            http_client=client,
        )
    proactor_cls = getattr(asyncio, "ProactorEventLoop", None)
    bridge = (
        _SelectorBridge()
        if sys.platform == "win32" and proactor_cls is not None and isinstance(asyncio.get_running_loop(), proactor_cls)
        else None
    )

    async def _run(coro):
        return await bridge.call(coro) if bridge is not None else await coro

    async def _init_on_loop():
        pool = AsyncConnectionPool(
            database_url,
            min_size=1,
            max_size=6,
            kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
            open=False,
        )
        await pool.open()
        try:
            async with pool.connection() as conn:
                has_vec = bool(
                    await (
                        await conn.execute(
                            "select 1 from pg_available_extensions where name='vector' and to_regtype('vector') is not null"
                        )
                    ).fetchone()
                )
            saver = AsyncPostgresSaver(pool)
            await saver.setup()
            if has_vec:
                pg_idx: PostgresIndexConfig = {
                    "dims": DIMS,
                    "embed": emb,
                    "fields": INDEX_FIELDS,
                    "distance_type": "cosine",
                }
                st = AsyncPostgresStore(pool, index=pg_idx, ttl=TTL_CONFIG)
                try:
                    await st.setup()
                except Exception as exc:  # noqa: BLE001 - fall back to index-less Postgres store if extension setup blocked.
                    log.warning("pgvector store setup unavailable (%s); using Python vector scoring", type(exc).__name__)
                    has_vec = False
                    st = AsyncPostgresStore(pool, ttl=TTL_CONFIG)
                    await st.setup()
            else:
                st = AsyncPostgresStore(pool, ttl=TTL_CONFIG)
                await st.setup()
            return pool, saver, st, has_vec
        except Exception:
            await pool.close()
            raise

    try:
        async_pool, raw_saver, raw_store, has_vector = await _run(_init_on_loop())
        checkpointer = _BridgedSaver(raw_saver, bridge) if bridge is not None else raw_saver
        mongo_client = None
        if uri := (os.getenv("MONGODB_URI") or "").strip():
            try:
                checkpointer, mongo_client = await asyncio.to_thread(mongo_checkpointer, uri)
                log.info("Conversation checkpoints are kept in MongoDB")
            except Exception as exc:  # noqa: BLE001 - the URI holds a password, so log the type only.
                log.warning(
                    "MongoDB checkpointer unavailable (%s); using Postgres", type(exc).__name__
                )
        store = _BridgedStore(raw_store, bridge) if bridge is not None else raw_store
        return MemoryRuntime(
            checkpointer=checkpointer,
            store=store,
            embeddings=emb,
            vector_indexed=has_vector,
            async_pool=async_pool,
            http_client=client,
            bridge=bridge,
            mongo_client=mongo_client,
        )
    except Exception:
        if bridge is not None:
            bridge.close()
        await client.aclose()
        raise


async def search_items(
    store: BaseStore,
    namespace_prefix: tuple[str, ...],
    query: str | None,
    embeddings: FoodEmbeddings,
    *,
    filter: dict[str, Any] | None = None,
    limit: int = 10,
    min_score: float = SCORE_MIN,
) -> list[tuple[SearchItem, float]]:
    if not (query and query.strip()):
        items = await store.asearch(namespace_prefix, filter=filter, limit=limit)
        return [(item, 1.0) for item in items]

    has_index = bool(getattr(store, "index_config", None))
    if has_index:
        try:
            items = await store.asearch(
                namespace_prefix,
                query=query,
                filter=filter,
                limit=max(limit * 3, 15),
            )
            scored = [
                (item, float(item.score))
                for item in items
                if item.score is not None and float(item.score) >= min_score
            ]
            scored.sort(key=lambda pair: -pair[1])
            return scored[:limit]
        except Exception as exc:  # noqa: BLE001 - fall back to Python scoring on vector query errors.
            log.warning("Store vector search failed (%s); falling back", type(exc).__name__)

    items = await store.asearch(namespace_prefix, filter=filter, limit=100)
    if not items:
        return []
    texts = [_item_text(item.value) for item in items]
    vectors = await embeddings.aembed_documents([query, *texts])
    q_vec = vectors[0]
    scored = []
    for item, d_vec in zip(items, vectors[1:]):
        sc = cosine(q_vec, d_vec)
        if sc >= min_score:
            scored.append((item, sc))
    scored.sort(key=lambda pair: -pair[1])
    return scored[:limit]


async def list_items(
    store: BaseStore,
    namespace_prefix: tuple[str, ...],
    *,
    filter: dict[str, Any] | None = None,
    limit: int = 100,
) -> list[Item]:
    items = await store.asearch(namespace_prefix, filter=filter, limit=limit)
    items.sort(key=lambda item: item.updated_at, reverse=True)
    return list(items)


async def erase_preferences(
    store: BaseStore,
    owner_id: Any,
    *,
    scope: str | None = None,
    attribute: str | None = None,
) -> int:
    ns = pref_namespace(owner_id, scope)
    items = await store.asearch(ns, limit=200)
    deleted = 0
    for item in items:
        if attribute:
            attr = str(item.value.get("attribute", ""))
            if attr != attribute and not attr.startswith(attribute + ":"):
                continue
        await store.adelete(item.namespace, item.key)
        deleted += 1
    return deleted


async def erase_episodes(
    store: BaseStore,
    owner_id: Any,
    *,
    conversation_id: Any | None = None,
) -> int:
    ns = episode_namespace(owner_id)
    filt = {"conversation_id": str(conversation_id)} if conversation_id else None
    items = await store.asearch(ns, filter=filt, limit=200)
    deleted = 0
    for item in items:
        await store.adelete(item.namespace, item.key)
        deleted += 1
    return deleted


async def erase_conversation(
    store: BaseStore,
    checkpointer: BaseCheckpointSaver | None,
    owner_id: Any,
    conversation_id: Any,
) -> None:
    if checkpointer is not None and hasattr(checkpointer, "adelete_thread"):
        try:
            await checkpointer.adelete_thread(thread_id_for(owner_id, conversation_id))
        except Exception as exc:  # noqa: BLE001 - thread may have zero checkpoints.
            log.debug("Thread delete ignored (%s)", type(exc).__name__)
    await erase_episodes(store, owner_id, conversation_id=conversation_id)
    await store.adelete(("users", str(owner_id), "threads"), str(conversation_id))
    items = await store.asearch(
        pref_namespace(owner_id),
        filter={"conversation_id": str(conversation_id)},
        limit=200,
    )
    for item in items:
        await store.adelete(item.namespace, item.key)
