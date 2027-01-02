"""A person's manual question, sent to `/manual_question` instead of the agent loop. OFF by default.

THE SWITCH. `MANUAL_QUESTIONS_ROUTED` (default off) sends the supervisor's dispatch of the manuals
verb to `manual_question.manual_question`, the route that answers, asks back, shows passages or says
nothing was found. It takes effect only while `MANUAL_WALKS_ENABLED` is on too, because that route
answers 404 otherwise. Off, `/query_graph` forwards to the agent loop exactly as before.

WHAT IS ROUTED. Only a person's question (architect, 2026-12-31): a body that names the verb Engine
E registers, `queryKnowledgeGraph`, in `routed_verb_iri`, AND says `question_source: "person"`. The
supervisor's specialist dispatch of a person's question sets both. A workflow step's dispatch
(`spo_step_executor`) names the verb too but never says it is a person's, so it reaches the agent
loop: no marker is no route. The analyst's discovery tool sets neither.

A QUESTION ABOUT A DOCUMENTATION PAGE is one whose body says the subject was resolved to a page: the class
`mesh:DocPage` and the page's IRI. It is answered from the page's stored pieces, so it is one only while
PIECE_STORE_WALKS_ENABLED is on too. `explain` is routed for such a question and for nothing else. NOTHING
SENDS ENGINE E AN `explain` TODAY: the docs engine registers that verb at its own address, and the one
registration for both engines is a later change.

THE ASPECT, in three legs (architect, 2026-12-28 and 2026-12-31). The leg that decided is logged.
  1. `rule`   the question cues exactly one aspect (`utils/manual_aspects.py`). No model is asked.
  2. `ask`    it cues more than one: all of them go to the route, which asks which (ruled: a question
              that cues two aspects asks which one, until a multi-part answer exists).
  3. `model`  it cues none: the slot filler is asked to fill one slot whose values are the six names.
              A reply that is not one of the six, or no reply, is `ask`: all six go to the route,
              which offers the ones the subject can take.
The model never sees the manual, and its reply only narrows what the route is offered.
Over a documentation page, a question that cues none and is explain-type by the ruled wordings
(`utils/explain_wording.py`) is a fourth leg, `explain`: meaning and contents are offered, and no model is
asked. A question that names a term the page defines then fits both, and the person is asked which.

THE SUBJECT, BY TITLE ONLY (ruled 2026-12-31: doc-tools owes the part-number and fault-code fields).
A data module is a candidate when its whole title is in the question, as whole words. A one-word
title counts only when it is the only title found, and more than `_MOST` titles found is none: the
question is not specific enough to offer them. BOTH RULES AND THE LIMIT COUNT ONLY WHAT SHE MAY READ
(saf, 2026-12-31): the titles are read in pages, whole-word checked, then put to the route's own
per-person check (`manual_walks.Reading`), and only then counted. So a module she may not read
changes neither rule, nor the limit, nor the log; a gate that cannot answer is a 503. The route
checks them again, as it checks any subject it is handed.

WHAT A TITLE IS TODAY. The title read is the node's `label`, the field the walk's reader shows as a
module's title. doc-tools writes a data module's label as its DMC code and stores no title
(techName) at all, so today only a question that types a module's code finds it. When doc-tools
writes the title, TITLES reads it; until then this leg names a subject rarely, and the route asks.

THE SUBJECTS OF A PAGE QUESTION come from that page alone, and no title is read: its sections at the top,
and the terms it defines that the question holds as whole words. `can_read` is asked about the page under
the name its stored pieces carry. A page that is not there, one she may not read and one whose pieces
cannot be relied on give no subjects, at the same cost. More than `_MOST` is none, as with titles.

A store that did not answer is a 503 here too. It is never "nothing was found".
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from datetime import date
from typing import Any

from fastapi import HTTPException

try:
    import manual_question as mq
    import manual_walks as walks
    from tools import get_neo4j_driver, read_rows
    from utils.explain_wording import is_explain_question
    from utils.failure_text import failure
    from utils.fixed_walks import ASPECTS
    from utils.manual_aspects import CUES
    from utils.markup_sources import MARKUP_SOURCES
except ImportError:
    from agent_fleet.neo4j_expert import manual_question as mq
    from agent_fleet.neo4j_expert import manual_walks as walks
    from agent_fleet.neo4j_expert.tools import get_neo4j_driver, read_rows
    from agent_fleet.utils.explain_wording import is_explain_question
    from agent_fleet.utils.failure_text import failure
    from agent_fleet.utils.fixed_walks import ASPECTS
    from agent_fleet.utils.manual_aspects import CUES
    from agent_fleet.utils.markup_sources import MARKUP_SOURCES


def _switched_on(asked: str | None) -> bool:
    """On only when it is asked for. Unset, blank or anything unrecognised is off."""
    return (asked or "").strip().lower() in ("true", "1", "yes")


_ASKED = os.getenv("MANUAL_QUESTIONS_ROUTED")
MANUAL_QUESTIONS_ROUTED = _switched_on(_ASKED)
print(
    f"manual questions routed: {'ON' if MANUAL_QUESTIONS_ROUTED else 'OFF'} "
    f"({'explicit config' if _ASKED is not None else 'DEFAULT (off)'}; "
    f"takes effect only with MANUAL_WALKS_ENABLED) [neo4j_expert: MANUAL_QUESTIONS_ROUTED]",
    flush=True,
)

#: The verb Engine E registers for a procedure question, in the two forms a body may carry it.
ROUTED_VERBS = frozenset({
    "mesh:queryKnowledgeGraph",
    "http://invincible-agent/mesh#queryKnowledgeGraph",
})

#: The verb for "explain this page", in the same two forms. Routed for a question about a page only.
EXPLAIN_VERBS = frozenset({"mesh:explain", "http://invincible-agent/mesh#explain"})
#: The class engine O resolves a page to (`ontology_service/doc_pages.py`).
PAGE_CLASS = "http://invincible-agent/mesh#DocPage"
#: What an explain-type question about a page may be answered by.
EXPLAINED = ("meaning", "contents")

#: The body's own word that it carries a person's question. Only the supervisor's specialist
#: dispatch says it (`dynamic_supervisor.execute_subtask`); a workflow step never does.
QUESTION_SOURCE, PERSON = "question_source", "person"

#: The one slot the model fills, in the form the slot filler takes (`_slot_spec` in engine O).
ASPECT_SLOT = {"name": "aspect", "type": "str", "required": True, "values": list(ASPECTS)}
ASPECT_SPEC = "- aspect (str)  REQUIRED  one of: " + ", ".join(ASPECTS)

#: As many subjects as the route takes in one request.
_MOST = 10
#: Titles read per page. Reading stops once more than `_MOST` readable ones are found.
_PAGE = 50
_READ_S = 5.0
_WORD = re.compile(r"[0-9a-z]+")

#: Every data module whose title is inside the question, a page at a time in a fixed order. Whole
#: words are checked in code, and so is who may read them.
TITLES = (
    "MATCH (a:Resource:DataModule) "
    "WHERE any(p IN $prefixes WHERE a.uri STARTS WITH p) AND a.label IS NOT NULL "
    "AND $question CONTAINS toLower(a.label) "
    "RETURN a.uri AS uri, a.label AS label ORDER BY a.uri SKIP $skip LIMIT $limit"
)

Fill = Callable[[str, str, str, str], Awaitable[Any]]
Read = Callable[[str, dict], Sequence[Any]]
#: The ones of these modules the person may read.
Readable = Callable[[list[str]], Sequence[str]]


def routes(payload: dict) -> bool:
    """Is this body a person's manual question, with both switches on?"""
    verb = payload.get("routed_verb_iri")
    return (MANUAL_QUESTIONS_ROUTED and walks.MANUAL_WALKS_ENABLED
            and (verb in ROUTED_VERBS or (verb in EXPLAIN_VERBS and page_of(payload) is not None))
            and payload.get(QUESTION_SOURCE) == PERSON
            and bool(str(payload.get("user_query") or "").strip()))


def page_of(payload: dict) -> str | None:
    """The documentation page this question is about, while stored pieces are read. Else None."""
    page = payload.get("resolved_instance_id")
    if (walks.PIECE_STORE_WALKS_ENABLED and payload.get("resolved_subject_uri") == PAGE_CLASS
            and isinstance(page, str) and page.strip()):
        return page.strip()
    return None


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _inside(phrase: Sequence[str], words: Sequence[str]) -> bool:
    n = len(phrase)
    return n > 0 and any(list(words[i:i + n]) == list(phrase) for i in range(len(words) - n + 1))


def cued(question: str) -> list[str]:
    """The aspects whose cues the question holds, in the order of ASPECTS. Pure."""
    words = _words(question)
    return [a for a in ASPECTS if any(_inside(_words(c), words) for c in CUES[a])]


def _filled_aspect(reply: Any) -> str | None:
    """The aspect the slot filler named, if it is one of the six. Anything else is none."""
    raw = getattr(reply, "slots_json", None)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    value = raw.get("aspect") if isinstance(raw, dict) else None
    return value if isinstance(value, str) and value in ASPECTS else None


async def _fill(question: str, verb: str, spec: str, today: str) -> Any:
    """The slot filler engine O asks, with the options engine O gives it (IAGENT_ROUTING_EFFORT_SLOTS)."""
    try:
        from llm_utils import routing_call_options
        from service import b
    except ImportError:
        from agent_fleet.llm_utils import routing_call_options
        from agent_fleet.neo4j_expert.service import b
    options = routing_call_options("SLOTS")
    return await b.FillVerbSlots(question=question, verb=verb, slot_spec=spec, today=today,
                                 **({"baml_options": options} if options else {}))


async def aspects_for(question: str, verb: str, fill: Fill | None = None, *,
                      page: bool = False) -> tuple[list[str], str]:
    """The aspects to offer the route, and the leg that chose them: rule, ask, explain (a page only) or model."""
    found = cued(question)
    if len(found) == 1:
        return found, "rule"
    if found:
        return found, "ask"
    if page and is_explain_question(question):
        return list(EXPLAINED), "explain"
    try:
        named = _filled_aspect(await (fill or _fill)(question, verb, ASPECT_SPEC, date.today().isoformat()))
    except Exception as exc:  # noqa: BLE001 - no reply is no aspect, and the person is asked
        print(f"[Engine E] the aspect was not filled: {failure(exc, 'LLM_BASE_URL')}")
        named = None
    return ([named], "model") if named else (list(ASPECTS), "ask")


def _read(cypher: str, params: dict) -> Sequence[Any]:
    return read_rows(get_neo4j_driver(), cypher, params, _READ_S)


def _hers(piece: Any, reading: Any) -> bool:
    """There, with a document to ask about, and hers to read. A piece with no source is withheld."""
    return piece is not None and piece.source is not None and reading.answered(piece.source)


@contextmanager
def _gate(caller: str) -> Iterator[Readable]:
    """The route's own per-person check: the entries' reader and the authorizer, as this person.

    One `Reading` for every page, so a document is asked about once. A store or an authorizer that
    did not answer is a 503 (`walks.outages`), never a module she may not read. No caller reads none.
    """
    if not caller:
        yield lambda _uris: []
        return
    with walks.Reading(caller, walks._Times()) as reading:
        def readable(uris: list[str]) -> list[str]:
            ids = [u for u in uris if walks.askable([u])]
            if not ids:
                return []
            with walks.outages(reading):
                graph = reading.entries(ids)
                return [u for u in ids if _hers(graph.get(u), reading)]
        yield readable


def _page(read: Read | None, question: str, skip: int) -> list[Any]:
    try:
        return list((read or _read)(TITLES, {
            "prefixes": [s.root_prefix for s in MARKUP_SOURCES],
            "question": question.lower(), "skip": skip, "limit": _PAGE}))
    except Exception as exc:  # noqa: BLE001 - the store's failure, whatever its shape
        print(f"[Engine E] a manual question's titles were not read: {failure(exc, 'NEO4J_URI')}")
        raise HTTPException(status_code=503, detail=walks.STORE_OUT) from None


def subjects_by_title(question: str, read: Read | None = None, *, caller: str = "",
                      readable: Readable | None = None) -> list[str]:
    """The data modules the question names by their whole title, among those `caller` may read.

    Each page is whole-word checked, then gated, then counted (saf, 2026-12-31), so both title rules
    and the limit see only readable modules. `readable` stands in for the gate in a unit test.
    """
    words = _words(question)
    found: dict[str, int] = {}
    seen: set[str] = set()
    with (nullcontext(readable) if readable is not None else _gate(caller.strip())) as may:
        skip = 0
        while len(found) <= _MOST:
            rows = _page(read, question, skip)
            titled: dict[str, int] = {}
            unseen = 0
            for row in rows:
                uri, label = row.get("uri"), row.get("label")
                if not isinstance(uri, str) or uri in seen:
                    continue
                seen.add(uri)
                unseen += 1
                if isinstance(label, str) and _inside(_words(label), words):
                    titled[uri] = len(_words(label))
            allowed = set(may(list(titled))) if titled else set()
            found.update((u, n) for u, n in titled.items() if u in allowed)
            # A short page is the last one; a page of nothing unseen is a store that ignored SKIP.
            if len(rows) < _PAGE or not unseen:
                break
            skip += _PAGE
    if len(found) > _MOST:
        return []
    return [u for u, n in found.items() if n > 1 or len(found) == 1]


def subjects_on_page(page: str, question: str, *, caller: str) -> list[str]:
    """Where a question about this page may start: its sections at the top, and the terms it names."""
    if not caller:
        return []
    with walks.Reading(caller, walks._Times()) as reading, walks.outages(reading):
        pieces = reading.page(page, question)
    words = _words(question)
    found = [p.id for p in pieces if p.kind != "term_mention" or _inside(_words(p.title), words)]
    return found if len(found) <= _MOST else []


async def routed(payload: dict, fill: Fill | None = None, read: Read | None = None,
                 readable: Readable | None = None) -> dict:
    """The route's reply to the question in this body, in the shape the supervisor reads."""
    question = str(payload.get("user_query") or "")[:2000]
    verb = str(payload.get("routed_verb_iri") or "")
    caller = str(payload.get("user_email") or "")
    page = page_of(payload)
    aspects, leg = await aspects_for(question, verb, fill, page=page is not None)
    subjects = await asyncio.to_thread(
        lambda: subjects_by_title(question, read, caller=caller, readable=readable) if page is None
        else subjects_on_page(page, question, caller=caller.strip()))
    print(f"[Engine E MANUAL ROUTE] leg={leg} aspects={len(aspects)} subjects={len(subjects)}", flush=True)
    request = mq.ManualQuestionRequest(
        question=question, domain=str(payload.get("domain") or "MAINTENANCE"),
        aspects=aspects, subjects=subjects, user_email=str(payload.get("user_email") or ""))
    reply = await asyncio.to_thread(mq.manual_question, request)
    answer = reply.get("answer") or {}
    return {
        "status": "SUCCESS",
        "summary": answer.get("summary", ""),
        "sources": answer.get("sources") or [],
        # For the reader only, shown beside `summary`, never put into a model's input.
        "notice": answer.get("notice"),
        "manual": {"outcome": reply.get("outcome"), "aspect_leg": leg, "ask": reply.get("ask")},
    }


#: THE ONLY SENTENCES A FAILED MANUAL ROUTE MAY SAY: the walks' own fixed details. A detail that is
#: not one of them is replaced by `FAILED`, so no exception's text can reach the reply, whatever
#: raised it. The Engine E reply seal counts replies built from an exception; this one is built from
#: this list instead, and the arm that plants a detail outside it is what shows that.
SAYABLE = frozenset({walks.CALLER_REQUIRED, *walks.OUTCOMES, mq.SEARCH_OUT, "Not Found"})
FAILED = "The manual route did not answer."


def failed(detail: object) -> dict:
    """The body of a failed route: one of `SAYABLE`, or `FAILED`."""
    return {"status": "FAILED", "summary": detail if detail in SAYABLE else FAILED}


async def answer(payload: dict) -> tuple[int, dict]:
    """`routed`, with a refusal or an outage as its status code and a fixed sentence."""
    try:
        return 200, await routed(payload)
    except HTTPException as exc:
        status, detail = exc.status_code, exc.detail
    return status, failed(detail)
