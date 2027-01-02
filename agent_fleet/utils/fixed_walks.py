"""The six fixed walks of the explain-and-graph action: a pure module.

Architect ruling M5 (2026-12-22): fixed walks replace model-written graph queries. Each of the six
aspects in ``ASPECTS`` is one FIXED walk over the pieces of
``docs/architecture/manuals-and-playbooks-read-side.md`` ("page B"): what a read returns (§1), the
gate on each piece (§2), and the partial notice (§4).

What is NOT here: the store adapter, the edge names in the store, the ledger lookup, and precedence
(page B §3). Page B §5 step 3 (engine E) supplies the reader behind ``PieceGraph`` and the ``Gate``
callables, and calls ``walk``; step 4 (precedence) runs on the result. This module invents no store
edge name: it speaks only the contract's relations, listed once in ``RELATIONS``.

Entry ids are step 3's to supply, and only from gated resolution. ``walk`` raises ``ValueError``
for an unknown aspect, a wrong entry count, an unknown entry id, or a READABLE entry of the wrong
kind. Step 3's route answers every one of them with the same refusal, which names no kind and no
id. A withheld entry raises nothing; it walks to nothing and is counted in the notice.

A sub-step is a step whose parent is a step (doc-tools' playbook structure contract). The walk
reaches it one hop at a time, through its admitted parent, so nothing under a withheld step is
reached; the reader behind ``PieceGraph`` must answer one hop, never a chain (saf, #925).

A raise from ``can_read`` or from the ledger lookup withholds the piece and counts its source
(fail closed). A raise from ``notice_class`` counts the source: "nothing" must be declared.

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
CONTAINS_STEP = "contains_step"  # procedure -> step, step -> sub-step; one hop each
REQUIRES_TOOL = "requires_tool"  # step -> tool_mention
ATTACHES_TO = "attaches_to"  # warning -> step | procedure | section
ALIGNS_TO = "aligns_to"  # mention -> canonical
CONFLICTS_WITH = "conflicts_with"  # mention <-> mention, symmetric
CHUNK_OF = "chunk_of"  # chunk -> section
HAS_SECTION = "has_section"  # section -> the sections right under it; one hop
RELATIONS = (
    HAS_PROCEDURE,
    CONTAINS_STEP,
    REQUIRES_TOOL,
    ATTACHES_TO,
    ALIGNS_TO,
    CONFLICTS_WITH,
    CHUNK_OF,
    HAS_SECTION,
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
    whole_document: bool = False  # a procedure that is its own document (a data module)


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
    """One step, in file order: a sub-step comes right after its parent and names it.

    ``warnings`` are every warning that governs the step: its own first, then its parent
    step's (and so on up), then its procedure's, then its section's.
    """

    step: Piece
    warnings: tuple[Piece, ...]
    tools: tuple[Piece, ...] = ()
    parent: str | None = None  # the parent step's id for a sub-step; None for a step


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
            try:
                self._read[source] = bool(self.gate.can_read(source))
            except Exception:  # fail closed, as a ledger failure does: withheld, and counted
                self._read[source] = False
        return self._read[source]

    def _withhold(self, piece: Piece) -> _Decision:
        quiet = False
        if piece.source is not None:
            try:
                quiet = self.gate.notice_class(piece.source) == "nothing"
            except Exception:  # an unknown class is counted: "nothing" must be said, not assumed
                quiet = False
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

    # Neighbours are filtered to the kind the walk serves BEFORE the gate, so the notice never
    # counts a withheld piece that this aspect would not have shown (gov's read of #888).

    def out(self, piece: Piece, relation: str, kind: str) -> list[Piece]:
        """Admitted neighbours of one kind out of an admitted piece (a withheld one is never traversed)."""
        if not self.admit(piece):
            return []
        return self.admitted([p for p in self.graph.out(piece.id, relation) if p.kind == kind])

    def into(self, piece: Piece, relation: str, kind: str) -> list[Piece]:
        if not self.admit(piece):
            return []
        return self.admitted([p for p in self.graph.into(piece.id, relation) if p.kind == kind])

    # -- helpers -----------------------------------------------------------------------------

    def warnings_for_step(self, step: Piece, ancestors: Sequence[Piece] = ()) -> list[Piece]:
        """``ancestors``: a sub-step's parent step first, then that step's parent, and so on."""
        groups: list[list[Piece]] = [self.into(step, ATTACHES_TO, "warning")]
        for above in ancestors:
            groups.append(self.into(above, ATTACHES_TO, "warning"))
        top = ancestors[-1] if ancestors else step
        for proc in self.into(top, CONTAINS_STEP, "procedure"):
            groups.append(self.into(proc, ATTACHES_TO, "warning"))
            for section in self.into(proc, HAS_PROCEDURE, "section"):
                groups.append(self.into(section, ATTACHES_TO, "warning"))
        out: list[Piece] = []
        seen: set[str] = set()
        for group in groups:
            for w in _by_position(group):
                if w.id not in seen:
                    seen.add(w.id)
                    out.append(w)
        return out

    # Sub-steps are reached one hop at a time, each through ``out``, so a withheld step is never
    # traversed and nothing under it is reached (saf's ruling on #925). ``seen`` walks a cycle once.

    def _step_views(self, proc: Piece, with_tools: bool) -> list[StepView]:
        views: list[StepView] = []
        self._add_steps(proc, (), with_tools, views, set())
        return views

    def _add_steps(
        self,
        parent: Piece,
        ancestors: tuple[Piece, ...],
        with_tools: bool,
        views: list[StepView],
        seen: set[str],
    ) -> None:
        for step in _by_position(self.out(parent, CONTAINS_STEP, "step")):
            if step.id in seen:
                continue
            seen.add(step.id)
            self.serve(step)
            warnings = self.warnings_for_step(step, ancestors)
            for w in warnings:
                self.serve(w)
            tools: list[Piece] = []
            if with_tools:
                tools = _by_position(self.out(step, REQUIRES_TOOL, "tool_mention"))
                for t in tools:
                    self.serve(t)
            parent_id = ancestors[0].id if ancestors else None
            views.append(StepView(step, tuple(warnings), tuple(tools), parent_id))
            self._add_steps(step, (step, *ancestors), with_tools, views, seen)

    def _warnings_on(self, piece: Piece) -> None:
        for w in _by_position(self.into(piece, ATTACHES_TO, "warning")):
            self.serve(w)

    def _procedure_warnings(self, proc: Piece) -> None:
        self._warnings_on(proc)
        self._step_warnings(proc, set())

    def _step_warnings(self, parent: Piece, seen: set[str]) -> None:
        for step in _by_position(self.out(parent, CONTAINS_STEP, "step")):
            if step.id in seen:
                continue
            seen.add(step.id)
            self._warnings_on(step)
            self._step_warnings(step, seen)

    def warnings(self, entry: Piece) -> None:
        if entry.kind == "procedure":
            self._procedure_warnings(entry)
            for section in self.into(entry, HAS_PROCEDURE, "section"):
                self._warnings_on(section)
        else:
            self._warnings_on(entry)
            for proc in _by_position(self.out(entry, HAS_PROCEDURE, "procedure")):
                self._procedure_warnings(proc)

    def tools_of_whole(self, entry: Piece) -> None:
        """The tools a whole document asks for: its REQUIRES_TOOL edges start at the procedure itself.

        They are served, and never put on one of its steps.
        """
        if entry.whole_document:
            for t in _by_position(self.out(entry, REQUIRES_TOOL, "tool_mention")):
                self.serve(t)

    def contents_of_whole(self, entry: Piece) -> list[StepView]:
        """No section holds it, so its contents are its own: its warnings, its steps and its tools."""
        if not self.admit(entry):
            return []
        self.serve(entry)
        self._warnings_on(entry)
        views = self._step_views(entry, with_tools=False)
        self.tools_of_whole(entry)
        return views

    def contents(self, entry: Piece) -> None:
        if entry.kind == "chunk":
            sections = self.out(entry, CHUNK_OF, "section")
        else:
            sections = [entry] if self.admit(entry) else []
        for section in sections:
            self._section(section)

    def _section(self, section: Piece) -> None:
        """A section, its procedures, then the sections under it, in the document's order.

        One hop at a time, so nothing under a withheld section is reached. A cycle is walked once.
        """
        if section.id in self.served:
            return
        self.serve(section)
        for proc in _by_position(self.out(section, HAS_PROCEDURE, "procedure")):
            self.serve(proc)
        for under in _by_position(self.out(section, HAS_SECTION, "section")):
            self._section(under)

    def meaning(self, entry: Piece) -> None:
        if not self.admit(entry):
            return
        found: dict[str, Piece] = {}
        for canon in self.graph.out(entry.id, ALIGNS_TO):
            if canon.kind not in _CANONICAL:
                continue
            aligned = [m for m in self.graph.into(canon.id, ALIGNS_TO) if m.kind == "term_mention"]
            for m in self.admitted(aligned):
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
    w = _Walker(graph, gate)
    entries = []
    for eid in entry_ids:
        piece = graph.get(eid)
        if piece is None:
            raise ValueError(f"unknown entry {eid!r}")
        # The gate first: a withheld entry is never kind-checked, so no error names its kind.
        # It walks to nothing and counts in the notice, as page B's "difference" asks.
        whole = aspect == "contents" and piece.whole_document
        if w.admit(piece) and not whole and piece.kind not in _ENTRY_KINDS[aspect]:
            raise ValueError(
                f"aspect {aspect!r} takes an entry of kind {_ENTRY_KINDS[aspect]}, got {piece.kind!r}"
            )
        entries.append(piece)

    views: list[StepView] = []
    if aspect in ("steps", "tools"):
        entry = entries[0]
        if w.admit(entry):
            views = w._step_views(entry, with_tools=aspect == "tools")
            if aspect == "tools":
                w.tools_of_whole(entry)
    elif aspect == "warnings":
        w.warnings(entries[0])
    elif aspect == "contents":
        if entries[0].whole_document:
            views = w.contents_of_whole(entries[0])
        else:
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
