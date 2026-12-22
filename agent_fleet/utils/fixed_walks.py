"""The six fixed walks of the explain-and-graph action: a pure module.

Architect ruling M5 (2026-12-22): fixed walks replace model-written graph queries. Each of the six
aspects in ``ASPECTS`` is one FIXED walk over the pieces of
``docs/architecture/manuals-and-playbooks-read-side.md`` ("page B"): what a read returns (§1), the
gate on each piece (§2), and the partial notice (§4).

What is NOT here: the store adapter, the edge names in the store, the ledger lookup, and precedence
(page B §3). Page B §5 step 3 (engine E) supplies the reader behind ``PieceGraph`` and the ``Gate``
callables, and calls ``walk``; step 4 (precedence) runs on the result. This module invents no store
edge name: it speaks only the contract's relations, listed once in ``RELATIONS``.

No I/O, no network, no model, no store client.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

KINDS = (
    "section",
    "procedure",
    "step",
    "warning",
    "tool_mention",
    "term_mention",
    "chunk",
    "canonical_tool",
    "canonical_term",
)
_CANONICAL = frozenset({"canonical_tool", "canonical_term"})

# The contract's relations. The store's edge names are step 3's to map; nothing here names one.
HAS_PROCEDURE = "has_procedure"  # section -> procedure
CONTAINS_STEP = "contains_step"  # procedure -> step
REQUIRES_TOOL = "requires_tool"  # step -> tool_mention
ATTACHES_TO = "attaches_to"  # warning -> step | procedure | section
ALIGNS_TO = "aligns_to"  # mention -> canonical
CONFLICTS_WITH = "conflicts_with"  # mention <-> mention, symmetric
CHUNK_OF = "chunk_of"  # chunk -> section
RELATIONS = (
    HAS_PROCEDURE,
    CONTAINS_STEP,
    REQUIRES_TOOL,
    ATTACHES_TO,
    ALIGNS_TO,
    CONFLICTS_WITH,
    CHUNK_OF,
)

ASPECTS = ("meaning", "difference", "steps", "tools", "warnings", "contents")

_ENTRY_KINDS = {
    "meaning": ("term_mention",),
    "difference": ("term_mention",),
    "steps": ("procedure",),
    "tools": ("procedure",),
    "warnings": ("procedure", "section"),
    "contents": ("chunk", "section"),
}


@dataclass(frozen=True)
class Piece:
    id: str
    kind: str
    source: str | None
    text: str = ""
    title: str = ""
    position: int = 0
    review_status: str | None = None
    warning_type: str | None = None


class PieceGraph(Protocol):
    def out(self, piece_id: str, relation: str) -> list[Piece]: ...

    def into(self, piece_id: str, relation: str) -> list[Piece]: ...

    def get(self, piece_id: str) -> Piece | None: ...


@dataclass
class Gate:
    can_read: Callable[[str], bool]
    ledger_status: Callable[[Piece], str | None] | None = None
    notice_class: Callable[[str], str] = lambda s: "count"


@dataclass(frozen=True)
class PartialNotice:
    """The partial notice. It carries NO ids, titles or text.

    It goes to the reader, never into the model's input (page B §4).
    """

    withheld_sources: int = 0
    warning_withheld: bool = False
    value_contested: bool = False


@dataclass(frozen=True)
class StepView:
    step: Piece
    warnings: tuple[Piece, ...]
    tools: tuple[Piece, ...] = ()


@dataclass(frozen=True)
class WalkResult:
    aspect: str
    entries: tuple[str, ...]
    pieces: tuple[Piece, ...]
    steps: tuple[StepView, ...]
    conflicts: tuple[tuple[str, str], ...]
    marks: dict[str, tuple[str, ...]] = field(default_factory=dict)
    notice: PartialNotice = field(default_factory=PartialNotice)


@dataclass(frozen=True)
class _Decision:
    admitted: bool
    status: str | None = None
    quiet: bool = False  # withheld under a "nothing" notice class


def _by_position(pieces: Sequence[Piece]) -> list[Piece]:
    return sorted(pieces, key=lambda p: (p.position, p.id))


class _Walker:
    def __init__(self, graph: PieceGraph, gate: Gate) -> None:
        self.graph = graph
        self.gate = gate
        self._read: dict[str, bool] = {}
        self._decided: dict[str, _Decision] = {}
        self._sources: set[str] = set()
        self._warning_withheld = False
        self.served: dict[str, Piece] = {}

    def _can_read(self, source: str) -> bool:
        if source not in self._read:
            self._read[source] = bool(self.gate.can_read(source))
        return self._read[source]

    def _withhold(self, piece: Piece) -> _Decision:
        quiet = False
        if piece.source is not None:
            quiet = self.gate.notice_class(piece.source) == "nothing"
            if not quiet:
                self._sources.add(piece.source)
        if not quiet and piece.kind == "warning":
            self._warning_withheld = True
        return _Decision(False, quiet=quiet)

    def admit(self, piece: Piece) -> bool:
        return self._decide(piece).admitted

    def _decide(self, piece: Piece) -> _Decision:
        if piece.id in self._decided:
            return self._decided[piece.id]
        self._decided[piece.id] = d = self._decide_once(piece)
        return d

    def _decide_once(self, piece: Piece) -> _Decision:
        if piece.kind in _CANONICAL:
            return _Decision(False, quiet=True)
        if piece.source is None:
            return self._withhold(piece)
        if not self._can_read(piece.source):
            return self._withhold(piece)
        status = piece.review_status
        if self.gate.ledger_status is not None:
            try:
                got = self.gate.ledger_status(piece)
            except Exception:
                return self._withhold(piece)
            status = got if got is not None else status
        if status == "rejected":
            return _Decision(False, quiet=True)
        return _Decision(True, status=status)

    def admitted(self, pieces: Sequence[Piece]) -> list[Piece]:
        return [p for p in pieces if self.admit(p)]

    def serve(self, piece: Piece) -> None:
        self.served.setdefault(piece.id, piece)

    def out(self, piece: Piece, relation: str) -> list[Piece]:
        """Admitted neighbours out of an admitted piece (a withheld one is never traversed)."""
        if not self.admit(piece):
            return []
        return self.admitted(self.graph.out(piece.id, relation))

    def into(self, piece: Piece, relation: str) -> list[Piece]:
        if not self.admit(piece):
            return []
        return self.admitted(self.graph.into(piece.id, relation))

    # -- helpers -----------------------------------------------------------------------------

    def warnings_for_step(self, step: Piece) -> list[Piece]:
        groups: list[list[Piece]] = [self.into(step, ATTACHES_TO)]
        for proc in self.into(step, CONTAINS_STEP):
            groups.append(self.into(proc, ATTACHES_TO))
            for section in self.into(proc, HAS_PROCEDURE):
                groups.append(self.into(section, ATTACHES_TO))
        out: list[Piece] = []
        seen: set[str] = set()
        for group in groups:
            for w in _by_position([x for x in group if x.kind == "warning"]):
                if w.id not in seen:
                    seen.add(w.id)
                    out.append(w)
        return out

    def _step_views(self, proc: Piece, with_tools: bool) -> list[StepView]:
        views = []
        for step in _by_position(
            [s for s in self.out(proc, CONTAINS_STEP) if s.kind == "step"]
        ):
            self.serve(step)
            warnings = self.warnings_for_step(step)
            for w in warnings:
                self.serve(w)
            tools: list[Piece] = []
            if with_tools:
                tools = _by_position(
                    [t for t in self.out(step, REQUIRES_TOOL) if t.kind == "tool_mention"]
                )
                for t in tools:
                    self.serve(t)
            views.append(StepView(step, tuple(warnings), tuple(tools)))
        return views

    def _warnings_on(self, piece: Piece) -> None:
        for w in _by_position([x for x in self.into(piece, ATTACHES_TO) if x.kind == "warning"]):
            self.serve(w)

    def _procedure_warnings(self, proc: Piece) -> None:
        self._warnings_on(proc)
        for step in _by_position([s for s in self.out(proc, CONTAINS_STEP) if s.kind == "step"]):
            self._warnings_on(step)

    def warnings(self, entry: Piece) -> None:
        if entry.kind == "procedure":
            self._procedure_warnings(entry)
            for section in self.into(entry, HAS_PROCEDURE):
                self._warnings_on(section)
        else:
            self._warnings_on(entry)
            for proc in _by_position(
                [p for p in self.out(entry, HAS_PROCEDURE) if p.kind == "procedure"]
            ):
                self._procedure_warnings(proc)

    def contents(self, entry: Piece) -> None:
        if entry.kind == "chunk":
            sections = [s for s in self.out(entry, CHUNK_OF) if s.kind == "section"]
        else:
            sections = [entry] if self.admit(entry) else []
        for section in sections:
            self.serve(section)
            for proc in _by_position(
                [p for p in self.out(section, HAS_PROCEDURE) if p.kind == "procedure"]
            ):
                self.serve(proc)

    def meaning(self, entry: Piece) -> None:
        if not self.admit(entry):
            return
        found: dict[str, Piece] = {}
        for canon in self.graph.out(entry.id, ALIGNS_TO):
            if canon.kind not in _CANONICAL:
                continue
            for m in self.admitted(self.graph.into(canon.id, ALIGNS_TO)):
                if m.kind == "term_mention":
                    found.setdefault(m.id, m)
        self.serve(entry)
        for m in sorted(found.values(), key=lambda p: (p.source or "", p.id)):
            self.serve(m)

    def conflicts(self) -> tuple[list[tuple[str, str]], bool]:
        pairs: set[tuple[str, str]] = set()
        contested = False
        for m in list(self.served.values()):
            if m.kind != "term_mention":
                continue
            # The relation is symmetric, but a store may keep each edge one way only: read both.
            both = self.graph.out(m.id, CONFLICTS_WITH) + self.graph.into(m.id, CONFLICTS_WITH)
            for other in both:
                if other.kind != "term_mention" or other.id == m.id:
                    continue
                d = self._decide(other)
                if d.admitted:
                    if other.id in self.served:
                        pairs.add(tuple(sorted((m.id, other.id))))  # type: ignore[arg-type]
                elif not d.quiet:
                    contested = True
        return sorted(pairs), contested

    def notice(self, contested: bool) -> PartialNotice:
        return PartialNotice(len(self._sources), self._warning_withheld, contested)

    def marks(self) -> dict[str, tuple[str, ...]]:
        out: dict[str, tuple[str, ...]] = {}
        for p in self.served.values():
            status = self._decided[p.id].status
            marks = []
            if status is None or status == "unreviewed":
                marks.append("unreviewed")
            if p.kind == "warning" and (p.warning_type == "proposed" or status == "proposed"):
                marks.append("proposed")
            if marks:
                out[p.id] = tuple(marks)
        return out


def walk(aspect: str, entry_ids: Sequence[str], graph: PieceGraph, gate: Gate) -> WalkResult:
    if aspect not in ASPECTS:
        raise ValueError(f"unknown aspect {aspect!r}; the aspects are {ASPECTS}")
    want = 2 if aspect == "difference" else 1
    if len(entry_ids) != want:
        raise ValueError(f"aspect {aspect!r} takes exactly {want} entry id(s), got {len(entry_ids)}")
    entries = []
    for eid in entry_ids:
        piece = graph.get(eid)
        if piece is None:
            raise ValueError(f"unknown entry {eid!r}")
        if piece.kind not in _ENTRY_KINDS[aspect]:
            raise ValueError(
                f"aspect {aspect!r} takes an entry of kind {_ENTRY_KINDS[aspect]}, got {piece.kind!r}"
            )
        entries.append(piece)

    w = _Walker(graph, gate)
    views: list[StepView] = []
    if aspect in ("steps", "tools"):
        entry = entries[0]
        if w.admit(entry):
            views = w._step_views(entry, with_tools=aspect == "tools")
    elif aspect == "warnings":
        w.warnings(entries[0])
    elif aspect == "contents":
        w.contents(entries[0])
    else:
        for entry in entries:
            w.meaning(entry)

    pairs: list[tuple[str, str]] = []
    contested = False
    if aspect in ("meaning", "difference"):
        pairs, contested = w.conflicts()
    return WalkResult(
        aspect=aspect,
        entries=tuple(e.id for e in entries if w.admit(e)),  # a withheld entry id is not echoed
        pieces=tuple(w.served.values()),
        steps=tuple(views),
        conflicts=tuple(pairs),
        marks=w.marks(),
        notice=w.notice(contested),
    )
