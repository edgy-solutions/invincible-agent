"""Engine E's fixed walks over the pieces of a manual or playbook, behind MANUAL_WALKS_ENABLED.

Page B (`docs/architecture/manuals-and-playbooks-read-side.md` §5, step 3). `utils/fixed_walks.py`
walks, `utils/piece_graph.py` reads, and this module supplies the person, the gate and the answer.
OFF (the default): the route answers 404 and asks neither the store nor the authorizer. No model
writes, picks or reads anything here, and nothing about the route is registered or offered.

THE GATE IS ALWAYS ON. `can_read` is asked about each piece's document as the caller, whatever
ENABLE_AGENTIC_AUTH says (page B, U4). An authorizer outage is a 503, never a shorter answer.

ONE REFUSAL. An entry that is not there, is withheld, or is of the wrong kind gets the same 404, as
does an unknown aspect: two different answers would tell a caller which ids exist (saf, on #925).
Asking about a missing entry costs an authorizer question too, or an outage would tell them apart.
So "difference" with one withheld entry is refused whole, and not shown in part. How LONG each
refusal takes is not made equal.

THE NOTICE IS FOR THE READER and never goes into a model's input (page B §4). It is its own key.

BEFORE THE SWITCH GOES ON:
  1. `walk` reaches sub-steps. Until it does, the switch stays off whatever it is set to: a procedure
     served without its sub-steps reads exactly like one that has none.
  2. The writer's names are ruled and checked against `piece_graph.EDGES`. No store holds a piece yet.
  3. The review ledger is read here. Until then a piece that needs review is withheld (see
     `_ledger_status`).
  4. `user_email` is bound to the verified caller. It is taken from the body, as engine E's other
     reads take it, so the gate is only as good as whoever is allowed to call this service.
Pieces come in file order. Precedence between documents is page B's step 4 and is not applied.
"""
from __future__ import annotations

import os

import httpx
from fastapi import HTTPException
from iagent_mesh.interfaces import Initiator
from pydantic import BaseModel

try:
    from service import _can_read_document
    from tools import get_neo4j_driver, read_rows
    from utils.failure_text import failure
    from utils.fixed_walks import Gate, Piece, StepView, WalkResult, walk
    from utils.piece_graph import NOT_REQUIRED, Neo4jPieceGraph, PieceReadFailed, PieceShapeError
except ImportError:
    from agent_fleet.neo4j_expert.service import _can_read_document
    from agent_fleet.neo4j_expert.tools import get_neo4j_driver, read_rows
    from agent_fleet.utils.failure_text import failure
    from agent_fleet.utils.fixed_walks import Gate, Piece, StepView, WalkResult, walk
    from agent_fleet.utils.piece_graph import (
        NOT_REQUIRED, Neo4jPieceGraph, PieceReadFailed, PieceShapeError)


def _switched_on(asked: str | None, sub_steps: bool) -> bool:
    return sub_steps and (asked or "").strip().lower() in ("true", "1", "yes")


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

#: How long the database may spend on one read. Every read is one hop from one id.
_READ_S = 5.0

CALLER_REQUIRED = "A manual walk reads on a person's behalf, and this request names no caller (user_email)."
REFUSED = "There is no such walk, or nothing in it that you may read."
AUTHORIZER_OUT = "The authorizer did not answer, so nothing was read on your behalf."
STORE_OUT = "The manual store did not answer with something that can be shown."


class ManualWalkRequest(BaseModel):
    aspect: str
    entry_ids: list[str]
    user_email: str = ""


class _AskingGraph(Neo4jPieceGraph):
    """The reader, except that an entry with no document to ask about costs a question all the same.

    A broken entry is a missing one: its shape is not the caller's to learn before the gate answers.
    """

    def __init__(self, *, may_read, **reader) -> None:
        super().__init__(**reader)
        self._may_read = may_read

    def get(self, piece_id: str) -> Piece | None:
        try:
            piece = super().get(piece_id)
        except PieceShapeError as exc:
            print(f"[Engine E] a manual walk's entry is not a piece: {failure(exc)}")
            piece = None
        if piece is None or piece.source is None:
            self._may_read(piece_id)  # for the outage only: what it answers is not used
        return piece


def _ledger_status(piece: Piece) -> None:
    """None ("keep the stamp") for a piece no review can change; a raise, so withheld, for the rest.

    A verdict counts at read time (page B, R1), and engine E has no ledger reader yet. So even a piece
    stamped `approved` is withheld, because the ledger may have rejected it since.
    """
    if piece.review_status not in (NOT_REQUIRED, "rejected"):
        raise LookupError("no review ledger is read here yet")


def _reply(result: WalkResult) -> dict:
    return {
        "aspect": result.aspect,
        "entries": list(result.entries),
        "pieces": [
            {"id": p.id, "kind": p.kind, "source": p.source, "title": p.title, "text": p.text,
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
    }


def manual_walk(request: ManualWalkRequest) -> dict:
    """One fixed walk as the person the request names. Blocking: the route runs it on a thread."""
    if not MANUAL_WALKS_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    caller = request.user_email.strip()
    if not caller:
        raise HTTPException(status_code=400, detail=CALLER_REQUIRED)

    # `walk` reads a raise from the gate as a no. So the outage is latched here and answered below.
    pdp_unavailable: list = []

    def _may_read(source: str) -> bool:
        if pdp_unavailable:
            return False
        try:
            return _can_read_document(caller, source)
        except httpx.HTTPError as e:
            pdp_unavailable.append(type(e).__name__)
            return False

    driver = None

    def _read(cypher: str, params: dict) -> list:
        nonlocal driver
        driver = driver or get_neo4j_driver()
        return read_rows(driver, cypher, params, _READ_S)

    result = None
    try:
        graph = _AskingGraph(
            may_read=_may_read, read=_read, initiator=Initiator(subject=caller, kind="person"))
        result = walk(request.aspect, request.entry_ids, graph,
                      Gate(can_read=_may_read, ledger_status=_ledger_status))
    except ValueError:
        pass  # an aspect or an entry `walk` does not take: refused below, in the one form
    except (PieceReadFailed, PieceShapeError) as exc:
        print(f"[Engine E] a manual walk was not read: {failure(exc, 'NEO4J_URI')}")
        raise HTTPException(status_code=503, detail=STORE_OUT) from None
    finally:
        if driver is not None:
            driver.close()
    if pdp_unavailable:
        raise HTTPException(status_code=503, detail=AUTHORIZER_OUT)
    if result is None or len(result.entries) != len(request.entry_ids):
        raise HTTPException(status_code=404, detail=REFUSED)
    return _reply(result)
