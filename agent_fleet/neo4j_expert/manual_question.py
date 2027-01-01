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
does not follow ENABLE_AGENTIC_AUTH. A stored mark is kept to: `rejected`, or found by anything but a
fixed parser, is not shown, and `unreviewed` is shown as "(not reviewed)".

THE STORE LEAVES OUT WHAT IS NOT SHOWN. The search is asked again with those passages named, until the
ones it brings back may all be shown. The log counts them.

A store, an authorizer or a search that did not answer is a 503. It is never "nothing was found".
"""
from __future__ import annotations

import os
from contextlib import contextmanager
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
#: How many passages one look for what to leave out may rank, and how many looks one question may cost.
CEILING = 1000
ROUNDS = 5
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
                result, entries, unchecked = walks.walked(reading, aspect, list(ids))
                reply = {"outcome": "answered", "walk": walks._reply(result, entries, unchecked)}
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


@contextmanager
def _searching(reading):
    try:
        with reading.times.on("search"):
            yield
    except Exception as exc:  # noqa: BLE001 - whatever it was, it is not "nothing was found"
        print(f"[Engine E] a manual question's search failed: {failure(exc, 'WEAVIATE_HTTP_HOST', 'LLM_BASE_URL')}")
        raise HTTPException(status_code=503, detail=SEARCH_OUT) from None


def _passages(request: ManualQuestionRequest, reading) -> list[dict[str, Any]]:
    """The nearest passages she may be shown, in the search's order."""
    if not request.question.strip():
        return []
    collection = os.getenv("WEAVIATE_DOC_COLLECTION", "DocumentChunks")
    with _searching(reading):
        rank = manual_search.ranking(
            get_weaviate_client(), collection_name=collection,
            domain_label=request.domain.upper().replace(" ", "_").replace("-", "_"), query=request.question)
    withheld: set[str] = set()
    without: dict[str, None] = {}  # what the next search leaves out, in the order it was met

    def left_out(hit) -> bool:
        if not _servable(hit, reading):
            withheld.add(str(hit.uuid))
        elif str(hit.properties.get("text") or "").strip():
            return False
        without[str(hit.uuid)] = None
        return True

    def ranked(limit: int) -> list:
        with _searching(reading):
            return rank(limit, list(without))

    hits = ranked(manual_search.LIMIT)
    for _ in range(ROUNDS):
        # a list, not a generator: every hit is judged, so every one left out is named to the next search
        if not [h for h in hits if left_out(h)]:
            break
        kept = 0
        for hit in ranked(CEILING):
            kept += not left_out(hit)
            if kept == manual_search.LIMIT:
                break
        hits = ranked(manual_search.LIMIT)
    else:
        shown = [h for h in hits if not left_out(h)]
        if len(shown) < len(hits):
            print(f"[Engine E] WARNING: a manual question's search still met passages to leave out after {ROUNDS} rounds")
        hits = shown
    if withheld:
        print(f"[Engine E] a manual question's search withheld {len(withheld)} passage(s)")
    return [_passage(h, collection) for h in hits]


def _servable(hit, reading) -> bool:
    """May she read its document, and does no mark stored on it forbid it? An outage is a 503 here."""
    p, source = hit.properties, _source(hit)
    # A fixed parser found it, or nothing says who did. A verdict other than these two is the ledger's to
    # confirm, and none is read here, so `approved` is not shown either (`manual_walks._ledger_status`).
    if p.get("found_by") not in (None, "", "structure") or p.get("review_status") not in (
            None, "", walks.NOT_REQUIRED, "unreviewed"):
        return False
    readable = source is not None and reading.answered(source)
    reading.fail_if_lost()
    return readable


def _source(hit) -> str | None:
    """The document a hit is gated on: the same one, in the same order, as `search_manual_text` asks about."""
    p = hit.properties
    source = p.get("source_url") or p.get("uri") or p.get("doc_id")
    return source if isinstance(source, str) and source != "Unknown Document" and walks.DOCUMENT_NAME.fullmatch(source) else None


def _passage(hit, collection: str) -> dict[str, Any]:
    p = hit.properties
    uri = str(p.get("source_url") or p.get("uri") or f"weaviate://{collection}/{hit.uuid}")
    # The similarity, or None. `score` is 0.0 on every hit of a vector search.
    similarity = getattr(getattr(hit, "metadata", None), "certainty", None)
    return {
        # str: a store may hold a document's number, or a page of digits, as a number
        "text": str(p["text"]),
        "label": str(p.get("doc_id") or "Unknown Document") + (f" · p.{p['page_number']}" if p.get("page_number") else ""),
        "uri": uri,
        "unreviewed": p.get("review_status") == "unreviewed" or p.get("review_required") not in (None, False),
        "relevance": None if similarity is None else float(similarity),
        "open_url": uri if uri.startswith(("http://", "https://", "s3://")) else None,
    }
