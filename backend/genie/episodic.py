"""Structured episodic memory, anti-hallucination verification, and semantic recall."""

from __future__ import annotations

import re
from typing import Any, Literal

from langgraph.store.base import BaseStore
from pydantic import BaseModel, Field

from . import memstore

_DISH_ID_RE = re.compile(r"\bD[0-9]{4}\b")
_REST_ID_RE = re.compile(r"\bR[0-9]{3}\b")
_MONEY_RE = re.compile(r"₹\s*[0-9][0-9,]*")


class EpisodeDish(BaseModel, extra="forbid", strict=True):
    dish_id: str
    name: str
    quantity: int = Field(ge=1)
    unit_price: int | None = None


class EpisodeMemory(BaseModel, extra="forbid", strict=True):
    conversation_id: str
    turn_id: str
    started_at: str
    ended_at: str
    outcome: Literal["receipt", "declined", "cancelled", "no_matches", "mismatch_resolved"]
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    cuisine: str | None = None
    dishes: list[EpisodeDish] = []
    total: int | None = None
    order_id: str | None = None
    situation: str = ""
    actions_taken: list[str] = []
    lesson: str = ""
    summary: str


def episode_key(conversation_id: Any, turn_id: Any) -> str:
    return f"{conversation_id}:{turn_id}"


def public_episode(doc: dict[str, Any]) -> dict[str, Any]:
    """Strip UUIDs, order IDs, and redundant timestamps before exposing in prompt food_context."""
    allowed = (
        "ended_at",
        "outcome",
        "restaurant_id",
        "restaurant_name",
        "cuisine",
        "dishes",
        "total",
        "situation",
        "actions_taken",
        "lesson",
        "summary",
    )
    return {k: doc[k] for k in allowed if k in doc and doc[k] not in (None, [], "")}


def sanitize_text_against_evidence(
    candidate: str,
    *,
    allowed_dishes: set[str],
    allowed_restaurants: set[str],
    allowed_amounts: set[str],
) -> bool:
    """Reject LLM text that cites dish IDs, restaurant IDs, or amounts absent from committed evidence."""
    for did in _DISH_ID_RE.findall(candidate or ""):
        if did not in allowed_dishes:
            return False
    for rid in _REST_ID_RE.findall(candidate or ""):
        if rid not in allowed_restaurants:
            return False
    for amt in _MONEY_RE.findall(candidate or ""):
        digits = amt.replace("₹", "").replace(",", "").strip()
        if digits not in allowed_amounts:
            return False
    return True


def build_episode_doc(
    *,
    conversation_id: Any,
    turn_id: Any,
    started_at: str,
    ended_at: str,
    outcome: str,
    summary: str,
    order_id: Any | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = meta or {}
    dishes = []
    for line in meta.get("dishes") or []:
        if line.get("dish_id") and line.get("name"):
            dishes.append(
                EpisodeDish(
                    dish_id=str(line["dish_id"]),
                    name=str(line["name"]),
                    quantity=int(line.get("quantity") or 1),
                    unit_price=int(line["unit_price"]) if line.get("unit_price") is not None else None,
                )
            )
    doc = EpisodeMemory(
        conversation_id=str(conversation_id),
        turn_id=str(turn_id),
        started_at=str(started_at),
        ended_at=str(ended_at),
        outcome=outcome,  # type: ignore[arg-type]
        restaurant_id=meta.get("restaurant_id"),
        restaurant_name=meta.get("restaurant_name"),
        cuisine=meta.get("cuisine"),
        dishes=dishes,
        total=int(meta["total"]) if meta.get("total") is not None else None,
        order_id=str(order_id) if order_id else None,
        situation=str(meta.get("situation") or "")[:240],
        actions_taken=[str(a)[:60] for a in (meta.get("actions_taken") or [])[:8]],
        lesson=str(meta.get("lesson") or "")[:240],
        summary=str(summary)[:500],
    )
    return doc.model_dump(mode="json")


async def save_episode(
    store: BaseStore,
    owner_id: Any,
    doc: dict[str, Any],
) -> None:
    ns = memstore.episode_namespace(owner_id)
    key = episode_key(doc["conversation_id"], doc["turn_id"])
    await store.aput(ns, key, doc, ttl=memstore.EPISODE_TTL_MINUTES)


async def recall_episodes(
    store: BaseStore,
    embeddings: memstore.FoodEmbeddings,
    owner_id: Any,
    query: str,
    *,
    sql_recent: list[dict[str, Any]] | None = None,
    limit: int = 2,
    reorder_only: bool = False,
) -> list[dict[str, Any]]:
    """Retrieve semantic hits for topical/reorder queries, or chronological recent episodes."""
    ns = memstore.episode_namespace(owner_id)
    q = (query or "").strip()
    low = q.lower()
    chronological_ask = not reorder_only and (
        not q
        or any(phrase in low for phrase in ("past decision", "recent decision", "episode", "last decision"))
    )
    filt = {"outcome": "receipt"} if reorder_only else None
    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    if not chronological_ask and q:
        hits = await memstore.search_items(
            store,
            ns,
            q,
            embeddings,
            filter=filt,
            limit=max(limit, 3),
            min_score=memstore.SCORE_MIN,
        )
        for item, sc in hits:
            ep = public_episode(dict(item.value))
            ep["score"] = round(sc, 4)
            results.append(ep)
            seen.add(episode_key(item.value.get("conversation_id"), item.value.get("turn_id")))

    if len(results) < limit or chronological_ask:
        items = await memstore.list_items(store, ns, filter=filt, limit=25)
        items.sort(key=lambda it: str(it.value.get("ended_at", "")), reverse=True)
        for item in items:
            k = episode_key(item.value.get("conversation_id"), item.value.get("turn_id"))
            if k in seen:
                continue
            results.append(public_episode(dict(item.value)))
            seen.add(k)
            if len(results) >= limit:
                break

    if not results and sql_recent:
        for row in sql_recent:
            if reorder_only and row.get("outcome") != "receipt":
                continue
            results.append(dict(row))
            if len(results) >= limit:
                break

    return results[:limit]
