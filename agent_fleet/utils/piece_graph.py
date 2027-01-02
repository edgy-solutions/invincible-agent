"""The Neo4j reader behind `fixed_walks.PieceGraph`: pieces and their edges, read and not judged.

Page B (`docs/architecture/manuals-and-playbooks-read-side.md` §5, step 3). Engine E's
`manual_walks.py` is the one module that builds it, behind a switch that is off. It reads UNGATED
pieces, so its only caller is `fixed_walks.walk`, which asks the gate about every piece before
anything leaves.

TWO READERS, FOR TWO SHAPES. `StoredPieceGraph` reads what doc-tools' piece writer stores
(`doc-tools/docs/contracts/playbook-structure.md` §14, `doc_tools/utils/piece_writer.py`): steps,
warnings, contents, and a term's own definition, and nothing else, because nothing else is stored.
`Neo4jPieceGraph` reads the shape proposed before there was a writer. It is kept for tools and
difference, whose names are not ruled, and no store holds it. Its names come from two places:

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
it belongs to or that step's warning. So a sub-step is reached by asking its own step, which is what
`fixed_walks` does (#938): one hop at a time, through an admitted parent only.

`source` ON A `Piece` IS THE ROW'S `doc_id`, NOT ITS `source`. The gate asks `can_read` about the
document's asset (page B §2); the row's `source` is the repository it came from. A stored piece of a
documentation page names that page in `page_iri`, which is the name its readers were granted, so there
`source` is the `page_iri`. It comes from the stored piece and never from a request: a request may name a
page to look for (`StoredPieceGraph.page`), and what is asked about is the name on the pieces found, or
`NO_PAGE` when there are none.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .fixed_walks import (
    ALIGNS_TO,
    ATTACHES_TO,
    CHUNK_OF,
    CONFLICTS_WITH,
    CONTAINS_STEP,
    HAS_PROCEDURE,
    HAS_SECTION,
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
    HAS_SECTION: Edge("HAS_SUBSECTION"),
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


class PieceLinkLost(PieceShapeError):
    """A document is stored with a part that nothing leads to."""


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
        return [self._as_piece(row) for row in self._asked(cypher, piece_id)]

    def _asked(self, cypher: str, key: str, **more: str) -> list[Mapping[str, Any]]:
        try:
            return list(self._read(cypher, {"id": key, **more}))
        except Exception as exc:  # noqa: BLE001 — the store's failure, whatever shape it takes
            # `from None`: a driver's message can carry the statement's parameters.
            raise PieceReadFailed(f"the piece store was not read: {type(exc).__name__}") from None

    def _as_piece(self, row: Mapping[str, Any]) -> Piece | None:
        return _piece(row)


#: The one edge the piece writer stores. It runs from a piece to the piece it is part of.
PART_OF = "PART_OF"
#: The aspects that can be walked from what it stores. It stores no tool a step names, and "none" would
#: be a false answer. Nor does it store what joins one document's term to another's. So there is no
#: "difference", and "meaning" is the entry's own definition: WHOEVER SHOWS IT SAYS THAT NO OTHER
#: DOCUMENT WAS LOOKED AT (`manual_walks.PIECE_NOTES`).
STORED_ASPECTS = frozenset({"steps", "warnings", "contents", "meaning"})
#: What a term would be joined by. Asked of a term, nothing; asked of anything else, a failure.
_BETWEEN_TERMS = frozenset({ALIGNS_TO, CONFLICTS_WITH})


@dataclass(frozen=True)
class _Parts:
    """A relation of the walks, as a kind of parent and a kind of part."""

    parents: frozenset[str]
    parts: frozenset[str]
    from_parent: bool  # the relation runs from the parent to its part, or the other way


_PARTS: dict[str, _Parts] = {
    HAS_PROCEDURE: _Parts(frozenset({"section"}), frozenset({"procedure"}), True),
    HAS_SECTION: _Parts(frozenset({"section"}), frozenset({"section"}), True),
    CONTAINS_STEP: _Parts(frozenset({"procedure", "step"}), frozenset({"step"}), True),
    ATTACHES_TO: _Parts(frozenset({"step", "procedure", "section"}), frozenset({"warning"}), False),
}
#: What every piece of one document has in common. The writer refuses a document without them.
_ALWAYS = ("doc_id", "revision", "access_scope")
#: `page_iri` is on every piece of a documentation page and on no piece of anything else.
_SHARED = (*_ALWAYS, "page_iri")
#: What the authorizer takes as a document's name. It answers any other with an error, not with a no.
DOCUMENT_NAME = re.compile(r"\S{1,256}")
#: What the authorizer is asked about when a page's question found no piece. It is no page's name: a stored
#: piece that claims it cannot be relied on.
NO_PAGE = "no-page-was-found"
_STORED_FIELDS = (
    "piece_id", "parent_id", "kind", *_SHARED, "text", "text_sha256", "heading_path", "first_line",
    "found_by", "review_required", "review_status", "attr_term", "attr_type",
)
_STORED_STATUSES = frozenset({"unreviewed", "approved", "rejected"})


def _stored_returning(node: str) -> str:
    fields = ", ".join(f"{node}.{f} AS {f}" for f in _STORED_FIELDS)
    return f"RETURN DISTINCT labels({node}) AS labels, {fields}"


STORED_GET = f"MATCH (a:{PIECE_LABEL}) WHERE a.piece_id = $id {_stored_returning('a')}"
STORED_PARTS = f"MATCH (a:{PIECE_LABEL})<-[:{PART_OF}]-(b) WHERE a.piece_id = $id {_stored_returning('b')}"
STORED_PARENT = f"MATCH (a:{PIECE_LABEL})-[:{PART_OF}]->(b) WHERE a.piece_id = $id {_stored_returning('b')}"
#: Is a part of this document lost? One is, if a piece of the document has no edge to the parent it names, or
#: that parent is another document's. Only a section at the top has no edge to have. And one is, if a piece
#: names a parent in this document and is not itself this document's: looked for by `parent_id`, because its
#: own `doc_id` is the thing that is wrong (saf, 2027-01-01). `coalesce`: a comparison with nothing is
#: neither true nor false, and would pass over it.
STORED_LOST = (
    f"MATCH (a:{PIECE_LABEL}) WHERE a.doc_id = $id "
    "AND NOT (coalesce(a.kind, '') = 'section' AND coalesce(a.parent_id, '') = a.doc_id) "
    f"AND NOT EXISTS {{ MATCH (a)-[:{PART_OF}]->(b:{PIECE_LABEL}) "
    "WHERE b.piece_id = a.parent_id AND b.doc_id = $id } "
    "RETURN true AS lost LIMIT 1 "
    f"UNION MATCH (b:{PIECE_LABEL}) WHERE b.doc_id = $id "
    f"MATCH (a:{PIECE_LABEL}) WHERE a.parent_id = b.piece_id AND coalesce(a.doc_id, '') <> $id "
    "RETURN true AS lost LIMIT 1")

#: What a question about one documentation page may start from: its sections at the top, and the terms it
#: defines that the question holds as text. Whole words are checked in code. It is found by the page's name
#: as the pieces carry it, so `page_iri` needs an index.
STORED_PAGE = (
    f"MATCH (a:{PIECE_LABEL}) WHERE a.page_iri = $id AND ((a.kind = 'section' AND a.parent_id = a.doc_id) "
    "OR (a.kind = 'term' AND a.attr_term IS NOT NULL AND $question CONTAINS toLower(a.attr_term))) "
    f"{_stored_returning('a')}")


class StoredPieceGraph(Neo4jPieceGraph):
    """`fixed_walks.PieceGraph` over what the piece writer stores. One instance per person's request.

    The kinds at the two ends of a `PART_OF` edge say which relation it is. Everything around a piece is
    read once, whatever its kind, and sorted here: so a part whose kind cannot be told stops the walk,
    and is not left out of it. What was read is kept for the request.

    A document is written in one transaction, so its pieces share a revision and an access scope. Two
    that do not were read on either side of a new ingest, and a position in one is not that position in
    the other. `access_scope` is checked and never decides: `can_read` on the document does (page B, U1).

    A PART THAT LOST ITS EDGE IS LOOKED FOR FIRST (saf, 2027-01-01). Seen from its parent it is not there,
    and the answer would leave it out and read as whole. So before anything around a piece is read, the
    document is asked once whether every piece still has its edge, and the walk stops if one does not. So
    does a piece that names a parent here and carries another document's `doc_id`, or none.
    """

    def __init__(self, *, read: Read, initiator: Any) -> None:
        super().__init__(read=read, initiator=initiator)
        self._rows: dict[str, Mapping[str, Any]] = {}
        self._held: dict[str, Piece] = {}
        self._around: dict[tuple[str, str], list[Piece]] = {}
        self._linked: set[str] = set()  # the documents with no lost part

    def on_a_page(self, piece_id: str) -> bool:
        """Is this piece, which was read, one of a documentation page?"""
        return self._rows[piece_id].get("page_iri") is not None

    def get(self, piece_id: str) -> Piece | None:
        if not piece_id:
            return None
        found = self._pieces(STORED_GET, piece_id)
        if len(found) > 1:
            raise PieceShapeError("one id names more than one piece")
        return found[0] if found else None

    def page(self, page_iri: str, question: str) -> list[Piece]:
        """What `STORED_PAGE` finds, in file order: all of one document and one ingest, or a failure."""
        found = [self._as_piece(row) for row in
                 self._asked(STORED_PAGE, page_iri, question=question.lower())]
        if len({p.id for p in found}) != len(found):
            raise PieceShapeError("one id names more than one piece")
        if any(self._rows[p.id]["page_iri"] != page_iri for p in found):
            raise PieceShapeError("a piece is not of the page it was found by")
        if len({tuple(self._rows[p.id][f] for f in _SHARED) for p in found}) > 1:
            raise PieceShapeError("one page is two documents, or two ingests of one")
        return sorted(found, key=lambda p: p.position)

    def _neighbours(self, piece_id: str, relation: str, *, into: bool) -> list[Piece]:
        if relation not in EDGES:
            raise ValueError("unknown relation")
        if relation not in _PARTS and relation not in _BETWEEN_TERMS:
            raise PieceReadFailed(f"the piece store holds nothing that says {relation}")
        if piece_id not in self._rows and self.get(piece_id) is None:
            return []
        kind = _KINDS[self._rows[piece_id]["kind"]]
        if relation in _BETWEEN_TERMS:
            if kind != "term_mention":
                raise PieceReadFailed(f"the piece store holds nothing that says {relation}")
            return []
        parts = _PARTS[relation]
        if parts.from_parent is not into:
            return [p for p in self._parts_of(piece_id) if p.kind in parts.parts] if kind in parts.parents else []
        if kind not in parts.parts:
            return []
        parent = self._parent_of(piece_id)
        if any(p.kind not in parts.parents for p in parent):
            raise PieceShapeError(f"a {kind} is part of something it cannot be part of")
        return parent

    def _parts_of(self, piece_id: str) -> list[Piece]:
        pieces = self._read_around(STORED_PARTS, piece_id)
        if any(self._rows[p.id]["parent_id"] != piece_id for p in pieces):
            raise PieceShapeError("a piece names another parent than its edge does")
        path = self._path(piece_id)
        if any(p.kind == "section" and self._path(p.id)[:-1] != path for p in pieces):
            raise PieceShapeError("a section's headings are not those of the section it is under")
        for p in pieces:  # the edge was just read from its other end
            self._around.setdefault((STORED_PARENT, p.id), [self._held[piece_id]])
        return pieces

    def _parent_of(self, piece_id: str) -> list[Piece]:
        """The one parent. A piece without the edge it names would lose its parent's warnings silently."""
        pieces, row = self._read_around(STORED_PARENT, piece_id), self._rows[piece_id]
        if not pieces and row["kind"] == "section" and row["parent_id"] == row["doc_id"]:
            return []  # a section at the top: the writer gives it no edge
        if [p.id for p in pieces] != [row["parent_id"]]:
            raise PieceShapeError("a piece's parent is not the one it names")
        return pieces

    def _path(self, piece_id: str) -> list[str]:
        return list(self._rows[piece_id].get("heading_path") or ())

    def _read_around(self, cypher: str, piece_id: str) -> list[Piece]:
        if (cypher, piece_id) not in self._around:
            self._all_linked(self._rows[piece_id]["doc_id"])
            pieces = self._pieces(cypher, piece_id)
            if len({p.id for p in pieces}) != len(pieces):
                raise PieceShapeError("one id names more than one piece")
            here = self._rows[piece_id]
            if any(self._rows[p.id][f] != here[f] for p in pieces for f in _SHARED):
                raise PieceShapeError("two pieces of one document are not from one ingest")
            self._around[cypher, piece_id] = pieces
        return self._around[cypher, piece_id]

    def _all_linked(self, doc_id: str) -> None:
        if doc_id not in self._linked:
            if self._asked(STORED_LOST, doc_id):
                raise PieceLinkLost("a piece is not linked, in one document, to the parent it names")
            self._linked.add(doc_id)

    def _as_piece(self, row: Mapping[str, Any]) -> Piece:
        piece = _piece({**row, "id": row.get("piece_id")}, status=_stored_status)
        if piece is None or piece.kind in CANONICAL_LABELS.values():
            raise PieceShapeError(f"a {PART_OF} edge leads to something that is not a piece")
        if any(not isinstance(row.get(f), str) or not row[f].strip() for f in ("parent_id", *_ALWAYS)):
            raise PieceShapeError("a piece lacks its parent, its document, its revision or its access scope")
        if hashlib.sha256(piece.text.encode("utf-8")).hexdigest() != row.get("text_sha256"):
            raise PieceShapeError("a piece's text is not the text that was ingested")
        page = row.get("page_iri")
        if page is not None:
            if not isinstance(page, str) or not DOCUMENT_NAME.fullmatch(page) or page == NO_PAGE:
                raise PieceShapeError("a piece's page is not a name that can be asked about")
            piece = replace(piece, source=page)
        # Read again, as a neighbour, it is the same row, or the document changed in between.
        if dict(self._rows.setdefault(piece.id, row)) != dict(row):
            raise PieceShapeError("one id names more than one piece")
        self._held[piece.id] = piece
        return piece


def _stored_status(row: Mapping[str, Any]) -> str | None:
    """The status the writer stamped on every piece. None, so unreviewed, where it cannot be relied on.

    `not_required` is believed only of a piece a fixed rule found and nobody asked to review.
    """
    status = row.get("review_status")
    if status == NOT_REQUIRED:
        return status if row.get("review_required") is False and row.get("found_by") == "structure" else None
    if status is not None and status not in _STORED_STATUSES:
        raise PieceShapeError("a piece has an unknown review status")
    return status


def _piece(row: Mapping[str, Any], status: Callable[[Mapping[str, Any]], str | None] | None = None) -> Piece | None:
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
        review_status=(status or _status)(row),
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
