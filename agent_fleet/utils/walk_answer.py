"""The answer to a fixed walk, written from its rows by code. No model writes, orders or shortens it.

`written(result, entries, notes)` gives `summary` (Markdown) and `sources`, the two keys the
presentation engine already renders without a model, and `notice`, which is for the reader only.

THREE RULES
  * The words are the document's. A piece's text is put in whole, with its Markdown signs escaped, so
    `5 * 3 * 2` stays a product, and nothing in a document becomes an image or a link that hides
    where it goes.
  * Every piece carries its citation, `[n]`, and `[n]` is the n-th of `sources`. Both come from the
    piece's own `source`, never from its text.
  * Every warning the walk served is in the answer, whatever was asked, and comes before the step it
    governs. One that governs every step is said once, before the first.

WHAT IT SAYS WHEN THERE IS NOTHING is the same sentence whether nothing is stored or something was
withheld. `notice` tells the two apart, for the reader.

`notice` IS NOT IN `summary`, because a summary can reach a model's input and the notice must not
(page B §4). SO A CALLER THAT SHOWS `summary` SHOWS `notice` BESIDE IT: without it an answer with a
withheld warning reads as a complete one.

A step is called by its own title where it has one (`step 1.2`), so a step that is missing leaves a
gap in the numbers. Where it has none it gets no number: one counted here would be wrong after a
step that is missing.

Pure: no I/O, no model, no store.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from .fixed_walks import Piece, StepView, WalkResult

_MARKDOWN = re.compile(r"([\\`*_{}\[\]<>#|~&$!])")
_LIST_SIGN = re.compile(r"^([-+]|\d+(?=[.)]))(.?)")
_SNIPPET = 240  # as engine W's and engine E's sources

_HEADINGS = {
    "meaning": "Meaning",
    "difference": "The definitions, side by side",
    "steps": "Steps",
    "tools": "Tools",
    "warnings": "Warnings",
    "contents": "Contents",
}
_NOTHING = {
    "meaning": "There is no definition to show.",
    "difference": "There is no definition to show.",
    "steps": "There are no steps to show.",
    "tools": "There are no tools to show.",
    "warnings": "There are no warnings to show.",
    "contents": "There are no contents to show.",
}
_WARNING_NAMES = {"caution": "Caution", "note": "Note", "proposed": "Proposed warning"}
_NO_TEXT = "(This step has no text in the source.)"
_ABOUT = "**About this answer**"
_EVERY_STEP = "Before you start, for every step:"


def plain(text: str) -> str:
    """The text on one line, shown by a Markdown renderer as it is written."""
    escaped = _MARKDOWN.sub(r"\\\1", " ".join(text.split()))
    return _LIST_SIGN.sub(lambda m: f"\\{m[0]}" if m[1] in "-+" else f"{m[1]}\\{m[2]}", escaped)


class _Writer:
    def __init__(self, result: WalkResult, entries: Sequence[Piece]) -> None:
        self.result = result
        self.titles = {p.id: p.title for p in (*result.pieces, *entries) if p.whole_document and p.title}
        self.cited: dict[str, Piece] = {}  # document -> the first piece cited from it

    def cite(self, piece: Piece) -> str:
        if not piece.source:  # the gate admits no such piece
            raise ValueError("a piece with no document cannot be cited")
        self.cited.setdefault(piece.source, piece)
        return f"[{list(self.cited).index(piece.source) + 1}]"

    def marked(self, piece: Piece) -> str:
        """The piece's marks, then its citation."""
        marks = [m for m in self.result.marks.get(piece.id, ()) if m == "unreviewed"]
        return ("(not reviewed) " if marks else "") + self.cite(piece)

    def warning(self, w: Piece) -> str:
        proposed = "proposed" in self.result.marks.get(w.id, ())
        name = _WARNING_NAMES["proposed"] if proposed else _WARNING_NAMES.get(w.warning_type or "", "Warning")
        return f"**{name}:** {plain(w.text or w.title)} {self.marked(w)}"

    def steps(self, views: Sequence[StepView]) -> list[str]:
        if not views:
            return []
        everywhere = [w for w in views[0].warnings if all(w in v.warnings for v in views)]
        said = {w.id for w in everywhere}
        out = [_EVERY_STEP, *map(self.warning, everywhere)] if everywhere else []
        for view in views:
            out += [self.warning(w) for w in view.warnings if w.id not in said]
            step = view.step
            name = plain(step.title) or ("sub-step" if getattr(view, "parent", None) else "step")
            text = plain(step.text) if step.text.strip() else _NO_TEXT
            out.append(f"**{name[:1].upper()}{name[1:]}:** {text} {self.marked(step)}")
        return out

    def tools(self) -> list[str]:
        on = {t.id: v.step for v in self.result.steps for t in v.tools}
        lines = []
        for t in self._kind("tool_mention"):
            name, more = t.title or t.text, t.text if t.title and t.text != t.title else ""
            line = f"- {plain(name)}" + (f" ({plain(more)})" if more else "")
            if t.id in on and on[t.id].title:
                line += f", for {plain(on[t.id].title)}"
            lines.append(f"{line} {self.marked(t)}")
        return ["\n".join(lines)] if lines else []

    def terms(self) -> list[str]:
        out = []
        for t in self._kind("term_mention"):
            first, _, rest = t.text.partition("\n")
            text = rest if t.title and first.strip() == t.title.strip() and rest.strip() else t.text
            out.append((f"**{plain(t.title)}:** " if t.title else "") + f"{plain(text)} {self.marked(t)}")
        by = {p.id: p for p in self.result.pieces}
        for a, b in self.result.conflicts:
            both = sorted({self.cite(by[a]), self.cite(by[b])}, key=lambda c: int(c[1:-1]))
            who = " and ".join(both) if len(both) == 2 else f"Two definitions in {both[0]}"
            out.append(f"{who} are marked as disagreeing. Neither has been chosen.")
        return out

    def sections(self) -> list[str]:
        lines = [f"- {'' if p.whole_document else p.kind.capitalize() + ': '}{plain(p.title or p.text)} {self.marked(p)}"
                 for p in self.result.pieces if p.kind in ("section", "procedure")]
        return ["\n".join(lines)] if lines else []

    def _kind(self, kind: str) -> list[Piece]:
        return [p for p in self.result.pieces if p.kind == kind]

    def body(self) -> list[str]:
        aspect, views = self.result.aspect, self.result.steps
        if aspect in ("meaning", "difference"):
            return self.terms()
        if aspect == "steps":
            return self.steps(views)
        warnings = [self.warning(w) for w in self._kind("warning")]
        if aspect == "warnings":
            return warnings
        if aspect == "tools":
            tools = self.tools()
            return (tools or [_NOTHING["tools"]]) + warnings
        steps = self.steps(views)
        tools = self.tools()
        return (self.sections() + (steps or warnings)
                + (["**Tools**", *tools] if tools else []))

    def sources(self) -> list[dict[str, Any]]:
        return [
            {"type": "document", "label": self.titles.get(uri) or _tail(uri), "uri": uri,
             "snippet": _snippet(piece.text), "relevance": None, "open_url": None}
            for uri, piece in self.cited.items()
        ]


def _tail(uri: str) -> str:
    return re.split(r"[#/]", uri)[-1] or uri


def _snippet(text: str) -> str | None:
    return (text[:_SNIPPET].strip() + ("…" if len(text) > _SNIPPET else "")) or None


def _notice(result: WalkResult) -> list[str]:
    n, said = result.notice, []
    if n.warning_withheld:
        said.append("At least one safety warning exists that you may not see. Ask for access before you act.")
    if n.withheld_sources:
        documents = "1 document" if n.withheld_sources == 1 else f"{n.withheld_sources} documents"
        said.append(f"This answer is partial. Something from {documents} was withheld.")
    if n.value_contested:
        said.append("A source that was withheld speaks to this, so what is shown may be contested.")
    return said


def written(result: WalkResult, entries: Sequence[Piece] = (), notes: Sequence[str] = ()) -> dict[str, Any]:
    """The answer to one walk. `entries` are the pieces it started from, which the gate admitted."""
    w = _Writer(result, entries)
    named = [plain(e.title) for e in entries if e.title]
    heading = _HEADINGS[result.aspect]
    parts = [f"### {heading}: {' / '.join(dict.fromkeys(named))}" if named else f"### {heading}"]
    parts += w.body() or [_NOTHING[result.aspect]]
    if notes:
        parts += [_ABOUT, "\n".join(f"- {plain(n)}" for n in notes)]
    sources = w.sources()
    if sources:
        parts.append("**Sources**")
        parts.append("\n".join(
            f"- [{i}] {plain(s['label'])}"
            + ("" if _tail(s["uri"]).endswith(s["label"]) else f" ({plain(_tail(s['uri']))})")
            for i, s in enumerate(sources, start=1)))
    return {"summary": "\n\n".join(parts), "sources": sources, "notice": _notice(result)}
