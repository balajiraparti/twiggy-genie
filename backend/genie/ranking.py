"""Put the most fitting dishes first. Only the top three reach the wording and judging models.

Every dish given to this module has already passed the diet, allergy, city and price checks, so
an ordering mistake can never make an unsafe dish appear.

With GENIE_RERANKER=true a local cross-encoder reads the request beside each dish. It takes
about a minute and 3.4 GB of memory to load, so it loads in the background and a search never
waits for that. Until it is ready, or without it, taste words are matched with BM25.
"""

import asyncio
import os
from functools import lru_cache
from threading import Lock, Thread

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

from .. import food

MODEL = "BAAI/bge-reranker-v2-m3"
TOP = 3
# Seconds a diner may wait for the cross-encoder before the usual order is kept.
PATIENCE = 6
_busy = Lock()
_start = Lock()
_state = {"loader": None, "failed": False, "ready": False}


class Candidates(BaseRetriever):
    """The dishes that search already found, as documents for LangChain."""

    documents: list[Document]

    def _get_relevant_documents(self, query, *, run_manager):
        return self.documents


@lru_cache(maxsize=1)
def compressor():
    from langchain_classic.retrievers.document_compressors import CrossEncoderReranker
    from langchain_community.cross_encoders import HuggingFaceCrossEncoder

    # Downloading 2.3 GB must be a deliberate step, never a side effect of a chat message.
    model = HuggingFaceCrossEncoder(
        model_name=MODEL, model_kwargs={"local_files_only": True, "device": "cpu"}
    )
    return CrossEncoderReranker(model=model, top_n=TOP)


def enabled():
    return os.getenv("GENIE_RERANKER", "false").casefold() == "true"


def load():
    """Start loading once, in the background."""

    def work():
        try:
            # The first reading is the slowest, so make it here and not for a diner.
            sample = [{"name": n, "cuisine": "Any", "spice_level": 2} for n in food.COURSES]
            compressor()
            rank("dinner", sample[:12])
            _state["ready"] = True
        except Exception:  # noqa: BLE001 - missing weights or memory leave the usual order.
            _state["failed"] = True

    with _start:
        if _state["loader"] is None:
            _state["loader"] = Thread(target=work, daemon=True, name="reranker")
            _state["loader"].start()


def distinct(dishes):
    """The first listing of each dish. The input is ranked, so that is the best one."""
    seen = {}
    for index, dish in enumerate(dishes):
        seen.setdefault(food.base(dish["name"]), index)
    return list(seen.values())


def describe(dish):
    return (
        f"{food.base(dish['name'])}: {dish['cuisine']} {' or '.join(food.courses(dish['name']))}. "
        f"Taste: {food.tastes(dish['name'])}. "
        f"Heat: {food.heat(dish['spice_level'])}, {dish['spice_level']} of 5."
    )


def rank(query, dishes):
    """Indexes of the three best dishes, by the cross-encoder."""
    from langchain_classic.retrievers.contextual_compression import (
        ContextualCompressionRetriever,
    )

    docs = [
        Document(page_content=describe(dishes[i]), metadata={"index": i}) for i in distinct(dishes)
    ]
    retriever = ContextualCompressionRetriever(
        base_retriever=Candidates(documents=docs), base_compressor=compressor()
    )
    return [d.metadata["index"] for d in retriever.invoke(query)]


def lexical(taste, dishes):
    """Indexes of dishes whose usual taste shares words with the request."""
    kept = distinct(dishes)
    scores = food.bm25(
        food.words(taste), [food.words(food.tastes(dishes[i]["name"])) for i in kept]
    )
    order = sorted(zip(scores, kept), key=lambda x: (-x[0], x[1]))
    return [i for score, i in order if score > 0][:TOP]


async def order(query, taste, dishes):
    """(dishes with the best fitting first, how that was decided)."""
    picks, how = [], "unchanged"
    if enabled() and len(distinct(dishes)) > 1:
        load()
        if not _state["ready"]:
            how = "unavailable" if _state["failed"] else "loading"
        elif not _busy.acquire(blocking=False):
            how = "busy"
        else:

            def work():
                try:
                    return rank(query, dishes)
                finally:
                    _busy.release()

            try:
                picks = await asyncio.wait_for(
                    asyncio.shield(asyncio.get_running_loop().run_in_executor(None, work)), PATIENCE
                )
                how = "cross_encoder"
            except TimeoutError:
                how = "too_slow"
            except Exception:  # noqa: BLE001 - ordering is optional, the search result stands.
                how = "unavailable"
    if not picks and taste and (picks := lexical(taste, dishes)):
        how = f"{how}, taste_words" if how != "unchanged" else "taste_words"
    chosen = set(picks)
    return [dishes[i] for i in picks] + [d for i, d in enumerate(dishes) if i not in chosen], how
