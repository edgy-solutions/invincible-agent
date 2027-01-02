"""Engine E's fixed walks over the pieces of a manual or playbook, behind MANUAL_WALKS_ENABLED.

Page B (`docs/architecture/manuals-and-playbooks-read-side.md` §5, step 3). `utils/fixed_walks.py`
walks, `utils/piece_graph.py` reads, and this module supplies the person, the gate and the answer.
An entry that is an S1000D data module is read by `utils/module_graph.py`, as the graph stores it today.
OFF (the default): the route answers 404 and asks neither the store nor the authorizer. No model
writes, picks or reads anything here, and nothing about the route is registered or offered.

THE GATE IS ALWAYS ON. `can_read` is asked about each piece's document as the caller, whatever
ENABLE_AGENTIC_AUTH says (page B, U4). An authorizer outage is a 503, never a shorter answer.

ONE REFUSAL. An entry that is not there, is withheld, or is of the wrong kind gets the same 404, as
does an unknown aspect (saf, on #925). An id the authorizer does not take gets it before any read.
So every entry is settled before anything around one is read: each costs one read and one authorizer
question, there or not, and nothing is walked unless all of them may be shown. "difference" with one
withheld entry is refused whole, and not shown in part.

PIECES THE PIECE WRITER STORED ARE READ BEHIND A SECOND SWITCH, PIECE_STORE_WALKS_ENABLED, off by default
and nothing without the first. On, steps, warnings, contents and meaning are walked from a piece. Tools
and difference get the one refusal, before any read: nothing stored answers them, and "none" would be
false. Contents are a section and every section under it, in their own words. Meaning is the definition
in the term's own document, and `notes` says that no other was looked at. Data modules are read the same
either way.

EACH WALK SAYS HOW LONG IT TOOK, in one `[Engine E WALK]` log line: the whole of it, the store's part
and the authorizer's part. It names no person, piece or document, and a refusal does not say why.

A DATA MODULE'S ANSWER SAYS WHAT IT CANNOT SHOW, in `notes`: fixed sentences, the same for every module.
None of them may call a piece reviewed or approved (saf, 2026-12-28). It came from the markup, no more.

THE ANSWER IS WRITTEN BY CODE from the rows the walk served, in `answer` (`utils/walk_answer.py`): the
text, its citations and the notice in words. No model formats it.

A LONG CONTENTS ANSWER IS CUT to MANUAL_CONTENTS_LIMIT_CHARS, and says so (architect, 2027-01-01). Every
heading stays, with the text of the section that was asked for. `cut` names the sections whose text is
left out, as options to ask for next, and their text is in no other part of the reply.

THE NOTICE IS FOR THE READER and never goes into a model's input (page B §4). It is its own key.

BEFORE THE SWITCH GOES ON:
  1. `walk` reaches sub-steps. MET by #938: `StepView` names a sub-step's parent, and `_SUB_STEPS`
     below reads that field. On a walk without it the switch would stay off whatever it is set to,
     because a procedure served without its sub-steps reads exactly like one that has none.
  2. For pieces, PIECE_STORE_WALKS_ENABLED: the store holds some, and `piece_id` has an index, because
     every read starts from one. `doc_id` and `parent_id` have one each too: 10 reads by both. So has
     `page_iri`, which a question about a documentation page is read by. Data modules do not wait for this.
  3. The review ledger is read here. Until then a piece that needs review is withheld (see
     `_ledger_status`).
  4. The person the walk reads for is the verified caller.
  5. Every warning a module has is present: the reader checks it against the number the module holds,
     and refuses the module whole if they differ. With no number the answer says it was not checked.
  6. Whoever shows `summary` shows `notice` beside it, with a test that fails if it does not.
  7. Passages are searched within what the person may read, measured on a real store by both
     searches, by vector and by words, against the 12-29 bar (no withheld passage; the same top
     passage at limit 1; drift no more than the control pair's) before the switch.
  8. A stored review mark wins on a passage, as it does on a piece.
  9. Steps and warnings over documentation pages stay off until the 22 caution lines are settled (saf,
     01-01, point 5). HELD HERE, by `HELD_ON_PAGES`, whatever the switches say: a page's own grant opens
     its pieces, so nothing else keeps them off. Contents show those lines where the page has them, as
     text, and call none of them a warning.
  10. A stored piece that lost its edge to its parent is noticed from the parent too, by the parent it
     names and whatever document it says it is of. HELD in `StoredPieceGraph`: the document is asked for
     one before its first walk, and the walk stops, with `LINK_LOST`.
  11. A question about the steps or the warnings of a documentation page gets the one refusal while they
     are held off (9), chosen from the question alone and before any read, and no list of other ways to ask
     offers them for a page (saf, 2027-01-02).
Pieces come in file order. Precedence between documents is page B's step 4 and is not applied.
"""
from __future__ import annotations

import json
import os
import re
import time
from contextlib import contextmanager

import httpx
from fastapi import HTTPException
from iagent_mesh.interfaces import Initiator
from pydantic import BaseModel

try:
    from service import _can_read_document
    from tools import get_neo4j_driver, read_rows
    from utils.failure_text import failure
    from utils.fixed_walks import ASPECTS, ATTACHES_TO, Gate, Piece, StepView, WalkResult, walk
    from utils.markup_sources import markup_source
    from utils.module_graph import DataModuleGraph
    from utils.piece_graph import (
        DOCUMENT_NAME, NO_PAGE, NOT_REQUIRED, STORED_ASPECTS, Neo4jPieceGraph, PieceLinkLost, PieceReadFailed,
        PieceShapeError, StoredPieceGraph)
    from utils.walk_answer import headings, left_out, written
except ImportError:
    from agent_fleet.neo4j_expert.service import _can_read_document
    from agent_fleet.neo4j_expert.tools import get_neo4j_driver, read_rows
    from agent_fleet.utils.failure_text import failure
    from agent_fleet.utils.fixed_walks import ASPECTS, ATTACHES_TO, Gate, Piece, StepView, WalkResult, walk
    from agent_fleet.utils.markup_sources import markup_source
    from agent_fleet.utils.module_graph import DataModuleGraph
    from agent_fleet.utils.piece_graph import (
        DOCUMENT_NAME, NO_PAGE, NOT_REQUIRED, STORED_ASPECTS, Neo4jPieceGraph, PieceLinkLost, PieceReadFailed,
        PieceShapeError, StoredPieceGraph)
    from agent_fleet.utils.walk_answer import headings, left_out, written


def _switched_on(asked: str | None, also: bool) -> bool:
    return also and (asked or "").strip().lower() in ("true", "1", "yes")


#: A view of a sub-step names its parent, so a walk that has the field is one that reaches them.
_SUB_STEPS = "parent" in StepView.__dataclass_fields__
_ASKED = os.getenv("MANUAL_WALKS_ENABLED")
MANUAL_WALKS_ENABLED = _switched_on(_ASKED, _SUB_STEPS)
print(
    f"manual walks: {'ON' if MANUAL_WALKS_ENABLED else 'OFF'} "
    f"({'explicit config' if _ASKED is not None else 'DEFAULT (off)'}"
    f"{'' if _SUB_STEPS else '; held off, the walk does not reach sub-steps'}) "
    f"[neo4j_expert: MANUAL_WALKS_ENABLED]",
    flush=True,
)

_PIECES_ASKED = os.getenv("PIECE_STORE_WALKS_ENABLED")
PIECE_STORE_WALKS_ENABLED = _switched_on(_PIECES_ASKED, MANUAL_WALKS_ENABLED)
print(
    f"walks over stored pieces: {'ON' if PIECE_STORE_WALKS_ENABLED else 'OFF'} "
    f"({'explicit config' if _PIECES_ASKED is not None else 'DEFAULT (off)'}"
    f"{'' if MANUAL_WALKS_ENABLED else '; manual walks are off'}) "
    f"[neo4j_expert: PIECE_STORE_WALKS_ENABLED]",
    flush=True,
)
#: What is not walked over a documentation page, and is refused like what is not there. It is not a
#: setting: it is lifted here, once the caution lines are settled (saf, 2027-01-01).
HELD_ON_PAGES = frozenset({"steps", "warnings"})

_CONTENTS_LIMIT = 20_000


def _limit(asked: str | None) -> tuple[int, str]:
    """How many characters a contents answer may have, and where that came from."""
    if asked is None or not asked.strip():
        return _CONTENTS_LIMIT, "DEFAULT"
    if re.fullmatch(r"0*[1-9][0-9]{0,8}", asked.strip()):
        return int(asked), "explicit config"
    return _CONTENTS_LIMIT, "DEFAULT, because what is set is not a whole number above 0"


CONTENTS_LIMIT, _LIMIT_FROM = _limit(os.getenv("MANUAL_CONTENTS_LIMIT_CHARS"))
if PIECE_STORE_WALKS_ENABLED:
    print(f"over documentation pages, held off: {', '.join(sorted(HELD_ON_PAGES))} [neo4j_expert]", flush=True)
    print(f"contents answers are cut over {CONTENTS_LIMIT} characters ({_LIMIT_FROM}) "
          f"[neo4j_expert: MANUAL_CONTENTS_LIMIT_CHARS]", flush=True)

#: How long the database may spend on one read. Every read starts from one id.
_READ_S = 5.0

CALLER_REQUIRED = "A manual walk reads on a person's behalf, and this request names no caller (user_email)."
REFUSED = "There is no such walk, or nothing in it that you may read."
AUTHORIZER_OUT = "The authorizer did not answer, so nothing was read on your behalf."
STORE_OUT = "The manual store did not answer with something that can be shown."
#: Said only of a document the person may read: the walk asks for it after every entry is admitted.
LINK_LOST = ("The stored copy of this document is damaged: a part of it has lost its link to the part above it. "
             "Nothing is shown, because the answer could leave that part out.")
#: A failure's outcome in the log.
OUTCOMES = {REFUSED: "refused", AUTHORIZER_OUT: "authorizer_out", STORE_OUT: "store_out", LINK_LOST: "link_lost"}
#: An entry's id. It may be longer than a document's name may be: a deep heading path makes it so.
_ASKABLE = re.compile(r"\S{1,512}")

_FROM_MARKUP = "This is the data module's own text, read from its markup."
_INSIDE_STEPS = "Sub-steps, and warnings written inside a step, are in that step's text and are not listed separately."
_NO_ISOLATION = "Fault-isolation steps are not listed."
_WHOLE_PROCEDURE = ("The tools are for the whole procedure, not for a single step. "
                    "One the module names without a part number is not listed.")
MODULE_NOTES = {
    "steps": [_FROM_MARKUP, _INSIDE_STEPS, _NO_ISOLATION],
    "tools": [_FROM_MARKUP, _WHOLE_PROCEDURE, _INSIDE_STEPS],
    "warnings": [_FROM_MARKUP, "A warning written inside a step is not listed separately. It is in that step's text."],
    "contents": [_FROM_MARKUP, _INSIDE_STEPS, _WHOLE_PROCEDURE, _NO_ISOLATION,
                 "Figures, parts and the other modules it refers to are not listed."],
}
#: The same for a stored piece. Neither says that there is nothing more.
PIECE_NOTES = {
    "meaning": ["This is the definition in one document. "
                "It was not checked whether another document defines the term differently."],
    "contents": ["This is the document's own text, in its own order. "
                 "A warning that applies to it may be in another part of the document."],
}
#: Said of a walk that read warnings where nothing stored says how many there are, found any or not.
WARNINGS_UNCHECKED = "It could not be confirmed that every warning is shown here."


class ManualWalkRequest(BaseModel):
    aspect: str
    entry_ids: list[str]
    user_email: str = ""


class _EntriesFirst:
    """The readers, which read and ask about EVERY entry before one is answered for.

    An entry's id says which store shape it is in, and either costs one read. Until `opened` it shows nothing around an entry, so a walk over it settles the entries by the
    walk's own rules (there, readable, reviewed, of the right kind) and reads no further.
    """

    def __init__(self, *, entry_ids: list[str], ask, **reader) -> None:
        pieces = StoredPieceGraph if PIECE_STORE_WALKS_ENABLED else Neo4jPieceGraph
        self._pieces, self._modules = pieces(**reader), DataModuleGraph(**reader)
        self._entry_ids, self._ask = entry_ids, ask
        self._entries: dict[str, Piece | None] = {}
        self.opened = self._read_warnings = False

    @property
    def warnings_unchecked(self) -> bool:
        """Were warnings read, with no stored number to hold them to? None is read for a `Piece`."""
        return self._read_warnings and self._entry_ids[0] not in self._modules.counted

    def get(self, piece_id: str) -> Piece | None:
        if not self._entries:
            self._entries = {i: self._entry(i) for i in self._entry_ids}
        return self._entries[piece_id]

    def _entry(self, piece_id: str) -> Piece | None:
        """A broken entry is a missing one: its shape is not the caller's to learn."""
        try:
            piece = self._reader(piece_id).get(piece_id)
        except PieceShapeError as exc:
            print(f"[Engine E] a manual walk's entry is not a piece: {failure(exc)}")
            piece = None
        if piece is not None and piece.source and not DOCUMENT_NAME.fullmatch(piece.source):
            print("[Engine E] a manual walk's entry is not a piece: its document cannot be asked about")
            piece = None
        # With no document to ask about, the id is asked about, cut to what the authorizer takes: for the
        # outage only, and the answer is not used.
        self._ask(piece_id[:256] if piece is None or piece.source is None else piece.source)
        return piece

    def on_a_page(self, piece_id: str) -> bool:
        """Is this entry, which is there, a stored piece of a documentation page?"""
        return markup_source(piece_id) is None and self._pieces.on_a_page(piece_id)

    def _reader(self, entry_id: str) -> Neo4jPieceGraph | DataModuleGraph:
        return self._pieces if markup_source(entry_id) is None else self._modules

    def out(self, piece_id: str, relation: str) -> list[Piece]:
        return self._reader(self._entry_ids[0]).out(piece_id, relation) if self.opened else []

    def into(self, piece_id: str, relation: str) -> list[Piece]:
        self._read_warnings |= self.opened and relation == ATTACHES_TO
        return self._reader(self._entry_ids[0]).into(piece_id, relation) if self.opened else []


class _Times:
    """Where one walk's time went. Counts and milliseconds only."""

    def __init__(self) -> None:
        self._began = time.perf_counter()
        self._spent = {"store": 0.0, "authorizer": 0.0, "search": 0.0}
        self._calls = {"store": 0, "authorizer": 0, "search": 0}

    @contextmanager
    def on(self, part: str):
        began = time.perf_counter()
        try:
            yield
        finally:
            self._spent[part] += time.perf_counter() - began
            self._calls[part] += 1

    def say(self, aspect: str, outcome: str, pieces: int, what: str = "WALK") -> None:
        print(f"[Engine E {what}] " + json.dumps({
            "aspect": aspect if aspect in ASPECTS else "unknown",
            "outcome": outcome,
            "elapsed_ms": round((time.perf_counter() - self._began) * 1000),
            "store_ms": round(self._spent["store"] * 1000),
            "store_reads": self._calls["store"],
            "authorizer_ms": round(self._spent["authorizer"] * 1000),
            "authorizer_questions": self._calls["authorizer"],
            "pieces": pieces,
            **({"search_ms": round(self._spent["search"] * 1000)} if self._calls["search"] else {}),
        }), flush=True)


def _ledger_status(piece: Piece) -> None:
    """None ("keep the stamp") for a piece no review can change; a raise, so withheld, for the rest.

    A verdict counts at read time (page B, R1), and engine E has no ledger reader yet. So even a piece
    stamped `approved` is withheld, because the ledger may have rejected it since.
    """
    if piece.review_status not in (NOT_REQUIRED, "rejected"):
        raise LookupError("no review ledger is read here yet")


def _reply(result: WalkResult, entries: list[Piece], warnings_unchecked: bool) -> dict:
    stored = PIECE_NOTES if PIECE_STORE_WALKS_ENABLED else {}
    notes = list((MODULE_NOTES if any(map(markup_source, result.entries)) else stored).get(result.aspect, ()))
    if warnings_unchecked:
        notes.append(WARNINGS_UNCHECKED)
    answer = written(result, entries, notes)
    cut = left_out(result, answer, CONTENTS_LIMIT)
    if cut:
        answer = written(result, entries, notes, cut)
    # A procedure's words are its section's too, so they go with it.
    textless = {p.id for p in cut} | {p.id for p in result.pieces if cut and p.kind == "procedure"}
    names = headings(result) if cut else {}
    return {
        "aspect": result.aspect,
        "entries": list(result.entries),
        "pieces": [
            {"id": p.id, "kind": p.kind, "source": p.source, "title": p.title,
             "text": None if p.id in textless else p.text,
             "position": p.position, "warning_type": p.warning_type,
             "marks": list(result.marks.get(p.id, ()))}
            for p in result.pieces
        ],
        "steps": [
            {"id": v.step.id, "parent": getattr(v, "parent", None),
             "warnings": [w.id for w in v.warnings], "tools": [t.id for t in v.tools]}
            for v in result.steps
        ],
        "conflicts": [list(pair) for pair in result.conflicts],
        "notice": {
            "withheld_sources": result.notice.withheld_sources,
            "warning_withheld": result.notice.warning_withheld,
            "value_contested": result.notice.value_contested,
        },
        "notes": notes,
        "cut": {"limit": CONTENTS_LIMIT,
                "sections": [{"value": p.id, "label": names[p.id]} for p in cut]} if cut else None,
        "answer": answer,
    }


def manual_walk(request: ManualWalkRequest) -> dict:
    """One fixed walk as the person the request names. Blocking: the route runs it on a thread."""
    if not MANUAL_WALKS_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    caller = request.user_email.strip()
    if not caller:
        raise HTTPException(status_code=400, detail=CALLER_REQUIRED)

    times, outcome, pieces = _Times(), "failed", 0
    try:
        result, entries, unchecked = _walked(request, caller, times)
        reply = _reply(result, entries, unchecked)
        outcome, pieces = "served", len(result.pieces)
        return reply
    except HTTPException as exc:
        outcome = OUTCOMES[exc.detail]
        raise
    finally:
        times.say(request.aspect, outcome, pieces)


class Reading:
    """What one request reads, as one person. A document's answer is kept, and so is an outage."""

    def __init__(self, caller: str, times: _Times) -> None:
        self.caller, self.times, self._driver = caller, times, None
        self._answers: dict[str, bool] = {}
        # `walk` reads a raise from the gate as a no. So the outage is latched here and answered by `outages`.
        pdp_unavailable: list[str] = []

        def _may_read(source: str) -> bool:
            if pdp_unavailable:
                return False
            try:
                with times.on("authorizer"):
                    self._answers[source] = _can_read_document(caller, source)
                return self._answers[source]
            except httpx.HTTPError as e:
                pdp_unavailable.append(type(e).__name__)
                return False

        def _fail_if_lost() -> None:
            if pdp_unavailable:
                raise HTTPException(status_code=503, detail=AUTHORIZER_OUT)

        self.may_read, self.fail_if_lost = _may_read, _fail_if_lost
        self.gate = Gate(can_read=self.answered, ledger_status=_ledger_status)

    def __enter__(self) -> Reading:
        return self

    def __exit__(self, *_exc) -> None:
        if self._driver is not None:
            self._driver.close()

    def answered(self, source: str) -> bool:
        """What the entries' questions brought back is not asked again."""
        return self._answers[source] if source in self._answers else self.may_read(source)

    def _read(self, cypher: str, params: dict) -> list:
        with self.times.on("store"):
            self._driver = self._driver or get_neo4j_driver()
            return read_rows(self._driver, cypher, params, _READ_S)

    def entries(self, ids: list[str]) -> _EntriesFirst:
        return _EntriesFirst(entry_ids=ids, ask=self.may_read, read=self._read,
                             initiator=Initiator(subject=self.caller, kind="person"))

    def page(self, page_iri: str, question: str) -> list[Piece]:
        """What a question about this documentation page may start from, if she may read the page.

        One read and one authorizer question, whether the page is there or not. A page whose pieces cannot
        be relied on is a missing one, as a broken entry is. The name asked about is the one the pieces
        carry. With none found it is `NO_PAGE`, never the request's: asked for the outage only, and the
        answer is not used (saf, 2027-01-02).
        """
        if not PIECE_STORE_WALKS_ENABLED or not DOCUMENT_NAME.fullmatch(page_iri):
            return []
        graph = StoredPieceGraph(read=self._read, initiator=Initiator(subject=self.caller, kind="person"))
        try:
            found = graph.page(page_iri, question)
        except PieceShapeError as exc:
            print(f"[Engine E] a documentation page's pieces cannot be relied on: {failure(exc)}")
            found = []
        readable = self.may_read(found[0].source if found else NO_PAGE)
        return found if readable else []

    def fits(self, aspect: str, ids: list[str], graph: _EntriesFirst) -> bool:
        """Is every entry there, hers to read, and of a kind this aspect takes? `graph` is unopened."""
        if PIECE_STORE_WALKS_ENABLED and aspect not in STORED_ASPECTS and not all(map(markup_source, ids)):
            return False  # said of the id's form alone, so it does not tell whether there is such a piece
        try:
            if len(walk(aspect, ids, graph, self.gate).entries) != len(ids):
                return False
        except ValueError:
            return False
        return not (PIECE_STORE_WALKS_ENABLED and aspect in HELD_ON_PAGES and any(map(graph.on_a_page, ids)))


@contextmanager
def outages(reading: Reading):
    """A store or an authorizer that did not answer is a 503, before anything else is said."""
    try:
        yield
    except (PieceReadFailed, PieceShapeError) as exc:
        print(f"[Engine E] a manual walk was not read: {failure(exc, 'NEO4J_URI')}")
        detail = LINK_LOST if isinstance(exc, PieceLinkLost) else STORE_OUT
        raise HTTPException(status_code=503, detail=detail) from None
    reading.fail_if_lost()


def askable(ids: list[str]) -> bool:
    return all(_ASKABLE.fullmatch(i) for i in ids)


def _walked(request: ManualWalkRequest, caller: str, times: _Times) -> tuple[WalkResult, list[Piece], bool]:
    with Reading(caller, times) as reading:
        return walked(reading, request.aspect, request.entry_ids)


def walked(reading: Reading, aspect: str, ids: list[str]) -> tuple[WalkResult, list[Piece], bool]:
    """The walk, the entries it started from, and whether its warnings could not be checked."""
    result, entries, unchecked = None, [], False
    with outages(reading):
        # an id, an aspect or an entry that is not taken is refused below, in the one form
        if askable(ids):
            graph = reading.entries(ids)
            if reading.fits(aspect, ids, graph):
                graph.opened = True
                result = walk(aspect, ids, graph, reading.gate)
                entries = [graph.get(i) for i in ids]  # read already, and admitted
                unchecked = graph.warnings_unchecked
    if result is None:
        raise HTTPException(status_code=404, detail=REFUSED)
    return result, entries, unchecked
