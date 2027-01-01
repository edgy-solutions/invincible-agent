"""The reader behind `fixed_walks.PieceGraph` for S1000D data modules, as the graph stores them today.

`piece_graph.py` reads `Piece` nodes, which no store holds yet. An S1000D module is already stored:
doc-tools reads its XML with a fixed parser (`parsers/s1000d_rdf.py`) and imports the triples, so a
node is keyed on `uri` and its edges carry the parser's own names. This maps them onto the walks:

    the module         a procedure, and the document itself (`whole_document`)
    hasProcedureSteps  its steps, in the order of the stored list
    hasWarningNode     its warnings, which govern every step
    requiresTool       its tools, for the whole procedure and never for one step

Like `piece_graph.py` it reads UNGATED pieces, and engine E's `manual_walks.py` is the one module
that builds it.

THE MODULE'S ID IS CARRIED, NEVER WORKED OUT. No step, warning or tool stores the document it came
from. Each gets the id of the module the walk started from as its `source`, which is what the gate
asks about. There is no way to start from one of them.

WHETHER A PIECE NEEDS A REVIEW comes from `markup_sources.py`, and a sign stored on the piece wins.

WHAT THE STORE CANNOT SAY, so the answer has to (`manual_walks.py` adds the sentences):
  * a warning written inside a step has no node. It is in that step's text;
  * a sub-step has none either. It is in its step's text;
  * no edge ties a tool to a step, and a tool with no part number is not stored;
  * fault-isolation steps hang on another edge, which no ruling covers. They are not read.

A READ THAT CANNOT BE TRUSTED RAISES, for `piece_graph.py`'s reason: a step list with a gap or a
missing warning reads exactly like a shorter procedure or a safe one. So a list must run unbroken to
its end marker, a module that has warning text must have the warning, and a piece that hangs on two
modules belongs to neither. The errors name no id and no text.

`hasWarningCount` ON THE MODULE is the number of warnings its parser wrote. Where it is stored, the
warnings found must be that many. Where it is not, they are served, the module is not in `counted`, and
the answer says that it could not be checked.

THE LIST'S CELLS ARE NOT PIECES. They hold no text and belong to the module, so following them in
one statement passes nothing the gate should have been asked about.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .fixed_walks import ATTACHES_TO, CONTAINS_STEP, RELATIONS, REQUIRES_TOOL, Piece
from .markup_sources import MarkupSource, markup_source
from .piece_graph import _STATUSES, NOT_REQUIRED, PieceReadFailed, PieceShapeError, Read

LIST_END = "http://www.w3.org/1999/02/22-rdf-syntax-ns#nil"

#: Signs another writer may have left on a node. This parser writes none of them.
_SIGNS = ("found_by", "review_required", "review_status")
_LAST_NUMBER = re.compile(r"-(\d+)$")
_LIST_NUMBER = re.compile(r"-(\d+)-\d+$")

_ROOT = "MATCH (a:Resource:DataModule)"


def _returning(node: str, *fields: str) -> str:
    named = [f"{node}.{f} AS {f}" for f in ("uri", "label", *fields, *_SIGNS)]
    return f"labels({node}) AS labels, {', '.join(named)}"


def _one_edge(edge: str, *fields: str) -> str:
    return (
        f"{_ROOT}-[:{edge}]->(b) WHERE a.uri = $id "
        f"RETURN {_returning('b', *fields)}, size([(o)-[:{edge}]->(b) | 1]) AS owners"
    )


MODULE = f"{_ROOT} WHERE a.uri = $id RETURN {_returning('a', 'hasWarning', 'hasWarningCount')}"
STEPS = (
    f"{_ROOT}-[:hasProcedureSteps]->(head) WHERE a.uri = $id "
    "MATCH way = (head)-[:rest*0..]->(cell) OPTIONAL MATCH (cell)-[:first]->(b) "
    "RETURN head.uri AS head, length(way) AS depth, cell.uri AS cell, "
    "size([(o)-[:hasProcedureSteps]->(head) | 1]) AS lists, "
    f"{_returning('b', 'hasStepText')}, size([(c)-[:first]->(b) | 1]) AS owners"
)
WARNINGS = _one_edge("hasWarningNode", "hasWarningText")
TOOLS = _one_edge("requiresTool", "hasName", "hasPartNumber")


class DataModuleGraph:
    """`fixed_walks.PieceGraph` over one person's request. Reads each part of a module at most once."""

    def __init__(self, *, read: Read, initiator: Any) -> None:
        initiator.require_person("data module graph")  # the SDK's allowlist, as in piece_graph
        self._read = read
        self._modules: dict[str, Piece] = {}
        self._has_warning_text: dict[str, bool] = {}
        self._warning_count: dict[str, Any] = {}
        #: The modules whose warnings were read and are as many as the store says there are.
        self.counted: set[str] = set()
        self._parts: dict[tuple[str, str], list[Piece]] = {}
        self._module_of: dict[str, str] = {}

    def get(self, piece_id: str) -> Piece | None:
        """The module, or None. Nothing but a declared source's root is an entry."""
        source = markup_source(piece_id)
        if source is None:
            return None
        rows = self._rows(MODULE, piece_id)
        if not rows:
            return None
        if len(rows) > 1:
            raise PieceShapeError("one id names more than one data module")
        row = rows[0]
        module = Piece(
            id=_uri(row, source.root_label),
            kind="procedure",
            source=piece_id,
            title=_text(row, "label"),
            review_status=_status(row, declared=True),
            whole_document=True,
        )
        self._modules[piece_id] = module
        self._has_warning_text[piece_id] = row.get("hasWarning") is not None
        self._warning_count[piece_id] = row.get("hasWarningCount")
        return module

    def out(self, piece_id: str, relation: str) -> list[Piece]:
        self._known(relation)
        module = self._modules.get(piece_id)
        if module is None or relation not in (CONTAINS_STEP, REQUIRES_TOOL):
            return []
        return self._part(module, relation)

    def into(self, piece_id: str, relation: str) -> list[Piece]:
        self._known(relation)
        module = self._modules.get(piece_id)
        if module is not None:
            return self._part(module, relation) if relation == ATTACHES_TO else []
        if relation == CONTAINS_STEP and piece_id in self._module_of:
            return [self._modules[self._module_of[piece_id]]]
        return []

    @staticmethod
    def _known(relation: str) -> None:
        if relation not in RELATIONS:
            raise ValueError("unknown relation")

    def _part(self, module: Piece, relation: str) -> list[Piece]:
        key = (module.id, relation)
        if key not in self._parts:
            source = markup_source(module.id)
            assert source is not None  # `get` made it
            read = {CONTAINS_STEP: self._steps, REQUIRES_TOOL: self._tools,
                    ATTACHES_TO: self._warnings}[relation]
            pieces = read(module, source)
            if len({p.id for p in pieces}) != len(pieces):
                raise PieceShapeError("one id names more than one piece")
            self._parts[key] = pieces
        return self._parts[key]

    def _steps(self, module: Piece, source: MarkupSource) -> list[Piece]:
        lists: dict[str, list[Mapping[str, Any]]] = {}
        for row in self._rows(STEPS, module.id):
            lists.setdefault(row.get("head") or "", []).append(row)
        steps: list[Piece] = []
        for head in sorted(lists, key=lambda h: _number(_LIST_NUMBER, h)):
            cells = sorted(lists[head], key=lambda r: r["depth"])
            if [r["depth"] for r in cells] != list(range(len(cells))):
                raise PieceShapeError("a step list branches or has a gap")
            *held, end = cells
            if end.get("cell") != LIST_END or not held:
                raise PieceShapeError("a step list does not reach its end")
            for row in held:
                if row.get("lists") != 1:
                    raise PieceShapeError("a step list hangs on more than one data module")
                step = self._piece(row, module, source, "step", "ProceduralStep",
                                   "hasProcedureSteps", len(steps) + 1,
                                   title=_text(row, "label"), text=_text(row, "hasStepText"))
                self._module_of[step.id] = module.id
                steps.append(step)
        return steps

    def _warnings(self, module: Piece, source: MarkupSource) -> list[Piece]:
        warnings = []
        for row in self._rows(WARNINGS, module.id):
            text = _text(row, "hasWarningText")
            if not text:
                raise PieceShapeError("a warning has no text")
            warnings.append(self._piece(
                row, module, source, "warning", "Warning", "hasWarningNode",
                _number(_LAST_NUMBER, row.get("uri")),
                title=_text(row, "label"), text=text, warning_type="warning"))
        if self._has_warning_text[module.id] and not warnings:
            raise PieceShapeError("a data module has warning text and no warning")
        count = self._warning_count[module.id]
        if count is not None:
            if type(count) is not int or count != len(warnings):
                raise PieceShapeError("a data module's warnings are not as many as it says")
            self.counted.add(module.id)
        return warnings

    def _tools(self, module: Piece, source: MarkupSource) -> list[Piece]:
        rows = sorted(self._rows(TOOLS, module.id), key=lambda r: r.get("uri") or "")
        return [
            self._piece(row, module, source, "tool_mention", "Tool", "requiresTool", at,
                        title=_text(row, "hasName") or _text(row, "label"),
                        text=_text(row, "hasPartNumber"))
            for at, row in enumerate(rows, start=1)
        ]

    @staticmethod
    def _piece(row: Mapping[str, Any], module: Piece, source: MarkupSource, kind: str, label: str,
               edge: str, position: int, **shown: Any) -> Piece:
        if row.get("owners") != 1:
            raise PieceShapeError(f"a {kind} hangs on more than one place")
        return Piece(id=_uri(row, label), kind=kind, source=module.id, position=position,
                     review_status=_status(row, declared=edge in source.edges), **shown)

    def _rows(self, cypher: str, module_id: str) -> list[Mapping[str, Any]]:
        try:
            return list(self._read(cypher, {"id": module_id}))
        except Exception as exc:  # noqa: BLE001 — the store's failure, whatever shape it takes
            # `from None`: a driver's message can carry the statement's parameters.
            raise PieceReadFailed(f"the module store was not read: {type(exc).__name__}") from None


def _uri(row: Mapping[str, Any], label: str) -> str:
    uri = row.get("uri")
    if not isinstance(uri, str) or not uri:
        raise PieceShapeError("a piece has no id")
    if label not in (row.get("labels") or ()):
        raise PieceShapeError("an edge leads to a node of another kind")
    return uri


def _text(row: Mapping[str, Any], name: str) -> str:
    value = row.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise PieceShapeError("a piece's text is not one text")
    return value


def _number(pattern: re.Pattern[str], uri: Any) -> int:
    """The place the parser wrote into the id. The store keeps the order nowhere else."""
    found = pattern.search(uri) if isinstance(uri, str) else None
    if found is None:
        raise PieceShapeError("a piece has no position")
    return int(found[1])


def _status(row: Mapping[str, Any], *, declared: bool) -> str | None:
    """`not_required` for a declared source's piece, unless a sign stored on it says otherwise.

    Any stored status is a sign, `approved` too: only the ledger can say whether it still stands.
    """
    status = row.get("review_status")
    if status is not None:
        if status not in _STATUSES:
            raise PieceShapeError("a piece has an unknown review status")
        return status
    if row.get("found_by") not in (None, "structure") or row.get("review_required") not in (None, False):
        return None
    return NOT_REQUIRED if declared else None
