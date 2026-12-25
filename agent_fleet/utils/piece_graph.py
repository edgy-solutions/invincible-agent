"""The Neo4j reader behind `fixed_walks.PieceGraph`: pieces and their edges, read and not judged.

Page B (`docs/architecture/manuals-and-playbooks-read-side.md` §5, step 3). Engine E's
`manual_walks.py` is the one module that builds it, behind a switch that is off. It reads UNGATED
pieces, so its only caller is `fixed_walks.walk`, which asks the gate about every piece before
anything leaves.

THE STORE HOLDS NO PIECE TODAY. doc-tools extracts them and writes none
(`doc-tools/docs/contracts/playbook-structure.md` §12). So the names below come from two places:

* property names are the row names of doc-tools' `md_structure.stamp`, except the id. The row calls
  it `piece_id`; this reads `id`, as on the nodes its plugins write. The writer has not chosen;
* edge names are the ones doc-tools' plugins write, where one exists. `PROPOSED` lists the names it
  has never written, and `CONTAINS_STEP` from a step to its sub-step is a proposal too. They are
  ruled with the writer's contract change, and THIS IS CHECKED AGAINST THAT BEFORE IT IS SWITCHED ON.

A READ THAT CANNOT BE TRUSTED RAISES. A failed read, or a neighbour whose kind cannot be told, is
never an empty list: a step served without its warning reads exactly like a step that has none. The
errors name no id, no title and no store text, because the piece may be one the reader may not see.

EVERY EDGE IS ONE HOP. The walk never goes on from a piece the gate withheld. A chain followed inside
one statement would pass through such a piece unasked, and serve a sub-step without the withheld step
it belongs to or that step's warning. So a sub-step is reached by asking its own step. Until
`fixed_walks` does that, no sub-step is shown, and `manual_walks.py` stays off whatever it is set to.

`source` ON A `Piece` IS THE ROW'S `doc_id`, NOT ITS `source`. The gate asks `can_read` about the
document's asset (page B §2); the row's `source` is the repository it came from.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .fixed_walks import (
    ALIGNS_TO,
    ATTACHES_TO,
    CHUNK_OF,
    CONFLICTS_WITH,
    CONTAINS_STEP,
    HAS_PROCEDURE,
    REQUIRES_TOOL,
    Piece,
)

#: One read: the statement and its parameters in, plain rows out. The caller's own store client,
#: as `graph_schema` takes it in engine E, so this module opens no session.
Read = Callable[[str, dict], Sequence[Mapping[str, Any]]]


@dataclass(frozen=True)
class Edge:
    type: str
    forward: bool = True  # False: the store keeps it the other way round


EDGES: dict[str, Edge] = {
    HAS_PROCEDURE: Edge("REQUIRES_PROCEDURE"),
    CONTAINS_STEP: Edge("CONTAINS_STEP"),  # to a direct child: a step, or a step's sub-step
    REQUIRES_TOOL: Edge("REQUIRES_TOOL"),
    ALIGNS_TO: Edge("ALIGNS_TO"),
    CHUNK_OF: Edge("HAS_CHUNK", forward=False),  # (section)-[:HAS_CHUNK]->(chunk)
    ATTACHES_TO: Edge("ATTACHES_TO"),
    CONFLICTS_WITH: Edge("CONFLICTS_WITH"),
}

PIECE_LABEL = "Piece"
CANONICAL_LABELS = {"CanonicalConcept": "canonical_term", "CanonicalTool": "canonical_tool"}

#: Names in this module that doc-tools has never written.
PROPOSED = frozenset({"ATTACHES_TO", "CONFLICTS_WITH", PIECE_LABEL, "CanonicalTool"})

#: The row's `kind` to `Piece.kind`. The two mentions are stored as mentions of a tool and a term.
_KINDS = {
    "section": "section",
    "procedure": "procedure",
    "step": "step",
    "warning": "warning",
    "term": "term_mention",
    "tool_mention": "tool_mention",
    "chunk": "chunk",
}
_STATUSES = frozenset({"unreviewed", "approved", "rejected", "proposed"})
_WARNING_TYPES = frozenset({"warning", "caution", "note", "untyped", "proposed"})
#: The kinds a reader meets as a sequence, where a missing position would misorder them silently.
_ORDERED = frozenset({"step", "warning"})

NOT_REQUIRED = "not_required"

_IS_OURS = " OR ".join(f"{{n}}:{label}" for label in (PIECE_LABEL, *CANONICAL_LABELS))
_FIELDS = (
    "id", "kind", "doc_id", "text", "heading_path", "first_line", "found_by", "review_required",
    "review_status", "attr_term", "attr_type", "name",
)


def _returning(node: str) -> str:
    fields = ", ".join(f"{node}.{f} AS {f}" for f in _FIELDS)
    return f"RETURN DISTINCT labels({node}) AS labels, {fields}"


def get_cypher() -> str:
    return f"MATCH (a) WHERE a.id = $id AND ({_IS_OURS.format(n='a')}) {_returning('a')}"


def neighbours_cypher(relation: str, *, into: bool) -> str:
    """The statement for one relation. Only names from `EDGES` are written into it."""
    edge = EDGES[relation]
    rel = f"[:{edge.type}]"
    arrow = f"-{rel}->" if edge.forward != into else f"<-{rel}-"
    return (
        f"MATCH (a){arrow}(b) WHERE a.id = $id AND ({_IS_OURS.format(n='a')}) {_returning('b')}"
    )


class PieceReadFailed(RuntimeError):
    """The store could not be read. Not the same as "there is nothing there"."""


class PieceShapeError(RuntimeError):
    """The store answered with something that is not a piece of the contract."""


class Neo4jPieceGraph:
    """`fixed_walks.PieceGraph` over an injected read. One instance per person's request."""

    def __init__(self, *, read: Read, initiator: Any) -> None:
        initiator.require_person("piece graph")  # the SDK's allowlist: a service or delegate raises
        self._read = read

    def get(self, piece_id: str) -> Piece | None:
        """The piece, or None. A canonical node is None too: it is no document's, and no entry."""
        if not piece_id:
            return None
        pieces = [p for p in self._pieces(get_cypher(), piece_id) if p is not None]
        if len(pieces) > 1:
            raise PieceShapeError("one id names more than one piece")
        if not pieces or pieces[0].kind in CANONICAL_LABELS.values():
            return None
        return pieces[0]

    def out(self, piece_id: str, relation: str) -> list[Piece]:
        return self._neighbours(piece_id, relation, into=False)

    def into(self, piece_id: str, relation: str) -> list[Piece]:
        return self._neighbours(piece_id, relation, into=True)

    def _neighbours(self, piece_id: str, relation: str, *, into: bool) -> list[Piece]:
        if relation not in EDGES:
            raise ValueError("unknown relation")
        found = self._pieces(neighbours_cypher(relation, into=into), piece_id)
        # A canonical node is shared with other kinds of document: a training course's concept
        # aligns to it too, and is not a piece. Everywhere else, a mention's own `aligns_to`
        # included, a stranger means a broken graph.
        if not (into and relation == ALIGNS_TO) and None in found:
            raise PieceShapeError(f"a {relation} edge leads to something that is not a piece")
        pieces = [p for p in found if p is not None]
        # The walk decides once per id, so a second piece under the same id would ride on the
        # first one's decision.
        if len({p.id for p in pieces}) != len(pieces):
            raise PieceShapeError("one id names more than one piece")
        return pieces

    def _pieces(self, cypher: str, piece_id: str) -> list[Piece | None]:
        try:
            rows = list(self._read(cypher, {"id": piece_id}))
        except Exception as exc:  # noqa: BLE001 — the store's failure, whatever shape it takes
            # `from None`: a driver's message can carry the statement's parameters.
            raise PieceReadFailed(f"the piece store was not read: {type(exc).__name__}") from None
        return [_piece(row) for row in rows]


def _piece(row: Mapping[str, Any]) -> Piece | None:
    """One row as a `Piece`; None when it is a node of some other kind of document."""
    labels = set(row.get("labels") or ())
    canonical = [kind for label, kind in CANONICAL_LABELS.items() if label in labels]
    if PIECE_LABEL not in labels and not canonical:
        return None
    pid = row.get("id")
    if not isinstance(pid, str) or not pid:
        raise PieceShapeError("a piece has no id")
    if canonical:
        if PIECE_LABEL in labels or len(canonical) > 1:
            raise PieceShapeError("a node is two kinds at once")
        return Piece(id=pid, kind=canonical[0], source=None, title=row.get("name") or "")

    kind = _KINDS.get(row.get("kind") or "")
    if kind is None:
        raise PieceShapeError("a piece has no known kind")
    doc_id = row.get("doc_id") or None  # none: the walk withholds it ("no source, no read")
    # With the separator, or a piece of `manual-2` passes as `manual`'s. It is one underscore:
    # doc-tools writes a section's id as `<doc_id>_<slug>`.
    if doc_id is not None and not pid.startswith(f"{doc_id}_"):
        raise PieceShapeError("a piece's id does not start with its document's id")
    line = row.get("first_line")
    if not isinstance(line, int) or isinstance(line, bool):
        if kind in _ORDERED:
            raise PieceShapeError(f"a {kind} has no position")
        line = 0
    return Piece(
        id=pid,
        kind=kind,
        source=doc_id,
        text=row.get("text") or "",
        title=_title(kind, row),
        position=line,  # file order, which puts a sub-step after its parent
        review_status=_status(row),
        warning_type=_warning_type(row) if kind == "warning" else None,
    )


def _title(kind: str, row: Mapping[str, Any]) -> str:
    if kind == "term_mention":
        return row.get("attr_term") or ""
    if kind in ("section", "procedure"):
        path = row.get("heading_path") or ()
        return path[-1] if path else ""
    return ""


def _status(row: Mapping[str, Any]) -> str | None:
    """The stamped status. With none: `not_required` for a piece a rule found, else None.

    A piece found by structure needs no review (contract §3), and marking each of them "unreviewed"
    would bury the ones a model found. It takes both fields to say so; anything less stays None,
    which the walk marks "unreviewed".
    """
    status = row.get("review_status")
    if status:
        if status not in _STATUSES:
            raise PieceShapeError("a piece has an unknown review status")
        return status
    if row.get("review_required") is False and row.get("found_by") == "structure":
        return NOT_REQUIRED
    return None


def _warning_type(row: Mapping[str, Any]) -> str:
    """An unknown type is shown as `untyped`, never guessed and never hidden (contract §5)."""
    kind = row.get("attr_type")
    return kind if kind in _WARNING_TYPES else "untyped"
