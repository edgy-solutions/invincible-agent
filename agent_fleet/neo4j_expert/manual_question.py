"""One question about a manual, answered in the ruled order. Behind MANUAL_WALKS_ENABLED, like the walks.

THE ORDER (architect, 2026-12-28). The first that applies is the reply, named in `outcome`:
  1. `answered`  one aspect and one subject fit: the fixed walk's answer.
  2. `choose`    more than one subject, or more than one aspect, fits: the person is asked which.
  3. `passages`  nothing fits, and a search of the manual text finds something she may read: the
                 passages, whole and with their sources. Nobody summarises them.
  4. `nothing`   nothing was found: it says so, and which kinds of question can be answered.

THE AGENT LOOP IS NEVER REACHED FROM HERE, whatever happens: `query_graph` is not imported and not
called. No outcome is worded by a model. The search may ask the embedding model for the question's
vector, as the engine's search does today.

THE CALLER BRINGS THE CANDIDATES: the aspects that are plausible and the ids the subject resolved to.
This route picks none itself. It drops what does not fit, by the walk's own rules: an id that is not
there, that she may not read, or that the aspect does not take. So a candidate she may not read is
never an option, and the reply does not say there was one.

ONE CHOICE AT A TIME, the subject first, because the aspects left to choose from depend on it. The
answer goes back in as the only `subjects`, `others` or `aspects`.

A SEARCH'S HITS ARE GATED AS THE PERSON, each on its own document, before anything is written, and this
does not follow ENABLE_AGENTIC_AUTH. Withheld hits are counted in the log only: a search takes any words
she likes, so a count in the reply would tell her what a document she may not read is about.

A store, an authorizer or a search that did not answer is a 503. It is never "nothing was found".
"""
from __future__ import annotations

import os
from itertools import product
from typing import Annotated, Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

try:
    import manual_search
    import manual_walks as walks
    from utils.failure_text import failure
    from utils.fixed_walks import ASPECTS, Piece
    from utils.walk_answer import ASKS, called, choice_written, nothing_written, passages_written
    from utils.weaviate_utils import get_weaviate_client
except ImportError:
    from agent_fleet.neo4j_expert import manual_search
    from agent_fleet.neo4j_expert import manual_walks as walks
    from agent_fleet.utils.failure_text import failure
    from agent_fleet.utils.fixed_walks import ASPECTS, Piece
    from agent_fleet.utils.walk_answer import ASKS, called, choice_written, nothing_written, passages_written
    from agent_fleet.utils.weaviate_utils import get_weaviate_client

SEARCH_OUT = "The search of the manual text did not answer."
#: Each candidate costs a read and a question to the authorizer.
_Ids = Annotated[list[str], Field(max_length=10)]
_WHICH = {
    "subject": "More than one thing fits. Which one do you mean?",
    "other": "More than one thing fits to compare it with. Which one do you mean?",
    "aspect": "What do you want to know about it?",
}


class ManualQuestionRequest(BaseModel):
    question: Annotated[str, Field(min_length=1, max_length=2000)]
    domain: str
    aspects: _Ids = []
    subjects: _Ids = []
    others: _Ids = []  # the second subject, for "difference"
    user_email: str = ""


def manual_question(request: ManualQuestionRequest) -> dict:
    """The first outcome that applies. Blocking: the route runs it on a thread."""
    if not walks.MANUAL_WALKS_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    caller = request.user_email.strip()
    if not caller:
        raise HTTPException(status_code=400, detail=walks.CALLER_REQUIRED)

    times, outcome, aspect, shown = walks._Times(), "failed", "", 0
    try:
        with walks.Reading(caller, times) as reading:
            fits, pieces = _fitting(request, reading)
            if len(fits) == 1:
                aspect, ids = fits[0]
                result, entries = walks.walked(reading, aspect, list(ids))
                reply = {"outcome": "answered", "walk": walks._reply(result, entries)}
                reply["answer"] = reply["walk"].pop("answer")
                shown = len(result.pieces)
            elif fits:
                reply = _choice(fits, pieces)
                shown = len(reply["ask"]["options"])
            else:
                passages = _passages(request, reading)
                shown = len(passages)
                reply = ({"outcome": "passages", "answer": passages_written(passages)} if passages
                         else {"outcome": "nothing", "answer": nothing_written()})
        outcome = reply["outcome"]
        return reply
    except HTTPException as exc:
        outcome = {walks.REFUSED: "refused", walks.AUTHORIZER_OUT: "authorizer_out", walks.STORE_OUT: "store_out",
                   SEARCH_OUT: "search_out"}.get(exc.detail, "failed")
        raise
    finally:
        times.say(aspect, outcome, shown, what="QUESTION")


def _fitting(request: ManualQuestionRequest, reading) -> tuple[list[tuple[str, tuple[str, ...]]], dict[str, Piece]]:
    """Every aspect with every subject it can be walked from, in the caller's order."""
    aspects = [a for a in dict.fromkeys(request.aspects) if a in ASPECTS]
    subjects, others = ([i for i in dict.fromkeys(ids) if walks.askable([i])]
                        for ids in (request.subjects, request.others if "difference" in aspects else []))
    ids = list(dict.fromkeys([*subjects, *others]))
    if not aspects or not subjects:
        return [], {}
    with walks.outages(reading):
        graph = reading.entries(ids)  # never opened: it shows the entries and nothing around them
        fits = [(a, pair) for a in aspects
                for pair in (product(subjects, others) if a == "difference" else product(subjects))
                if len(set(pair)) == len(pair) and reading.fits(a, list(pair), graph)]
        pieces = {i: graph.get(i) for _a, pair in fits for i in pair}
    return fits, pieces


def _choice(fits: list[tuple[str, tuple[str, ...]]], pieces: dict[str, Piece]) -> dict[str, Any]:
    subjects = list(dict.fromkeys(pair[0] for _a, pair in fits))
    aspects = list(dict.fromkeys(a for a, _pair in fits))
    if len(subjects) > 1:
        slot, values, labels = "subject", subjects, called([pieces[i] for i in subjects])
    elif len(aspects) > 1:
        slot, values, labels = "aspect", aspects, [f"{ASKS[a][:1].upper()}{ASKS[a][1:]}" for a in aspects]
    else:
        values = [pair[1] for _a, pair in fits]
        slot, labels = "other", called([pieces[i] for i in values])
    return {
        "outcome": "choose",
        "ask": {"slot": slot, "message": _WHICH[slot],
                "options": [{"value": v, "label": n} for v, n in zip(values, labels)]},
        "answer": choice_written(_WHICH[slot], labels),
    }


def _passages(request: ManualQuestionRequest, reading) -> list[dict[str, Any]]:
    """What the engine's own search finds and she may read, in the search's order."""
    if not request.question.strip():
        return []
    collection = os.getenv("WEAVIATE_DOC_COLLECTION", "DocumentChunks")
    try:
        with reading.times.on("search"):
            hits = manual_search.search(
                get_weaviate_client(), collection_name=collection,
                domain_label=request.domain.upper().replace(" ", "_").replace("-", "_"),
                query=request.question, metadata_filters=None, caller_email=reading.caller)
    except Exception as exc:  # noqa: BLE001 - whatever it was, it is not "nothing was found"
        print(f"[Engine E] a manual question's search failed: {failure(exc, 'WEAVIATE_HTTP_HOST', 'LLM_BASE_URL')}")
        raise HTTPException(status_code=503, detail=SEARCH_OUT) from None
    kept, withheld = [], 0
    with walks.outages(reading):
        for hit in hits:
            source = _source(hit)
            if source is None or not reading.answered(source):
                withheld += 1
            elif (hit.properties.get("text") or "").strip():
                kept.append(_passage(hit, collection))
    if withheld:
        print(f"[Engine E] a manual question's search withheld {withheld} passage(s)")
    return kept


def _source(hit) -> str | None:
    """The document a hit is gated on: the same one, in the same order, as `search_manual_text` asks about."""
    p = hit.properties
    source = p.get("source_url") or p.get("uri") or p.get("doc_id")
    return source if isinstance(source, str) and source != "Unknown Document" and walks.askable([source]) else None


def _passage(hit, collection: str) -> dict[str, Any]:
    p, md = hit.properties, getattr(hit, "metadata", None)
    uri = str(p.get("source_url") or p.get("uri") or f"weaviate://{collection}/{hit.uuid}")
    score = next((s for s in (getattr(md, "score", None), getattr(md, "certainty", None)) if s is not None), None)
    return {
        "text": p["text"],
        "label": (p.get("doc_id") or "Unknown Document") + (f" · p.{p['page_number']}" if p.get("page_number") else ""),
        "uri": uri,
        "relevance": None if score is None else float(score),
        "open_url": uri if uri.startswith(("http://", "https://", "s3://")) else None,
    }
