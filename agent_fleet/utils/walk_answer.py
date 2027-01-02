"""The answer to a fixed walk, written from its rows by code. No model writes, orders or shortens it.

`written(result, entries, notes)` gives `summary` (Markdown) and `sources`, the two keys the
presentation engine already renders without a model, and `notice`, which is for the reader only.

FOUR RULES
  * The words are the document's. A piece's text is put in whole, with its Markdown signs escaped, so
    `5 * 3 * 2` stays a product, and nothing in a document becomes an image or a link that hides
    where it goes.
  * A section's text keeps its lines, its indents and its code blocks, because a command or a list
    that lost them would say something else.
  * Every piece carries its citation, `[n]`, and `[n]` is the n-th of `sources`. Both come from the
    piece's own `source`, never from its text.
  * Every warning the walk served is in the answer, whatever was asked, and comes before the step it
    governs. One that governs every step is said once, before the first.

WHAT IT SAYS WHEN THERE IS NOTHING is the same sentence whether nothing is stored or something was
withheld.

CONTENTS LONGER THAN THE LIMIT ARE CUT (architect, 2027-01-01), and the answer says so before anything
else. `left_out` names the sections whose text goes. The section that was asked for keeps its own text
whole, however long it is, so no section is ever cut inside and each can be read by asking for it. Every
heading stays. Nothing else is ever cut: a step, a warning or a definition left out could not be asked for.

`notice` IS NOT IN `summary`, because a summary can reach a model's input and the notice must not
(page B §4). WHOEVER SHOWS `summary` SHOWS `notice` BESIDE IT.

A step is called by its own title where it has one (`step 1.2`), so a step that is missing leaves a
gap in the numbers. Where it has none it gets no number: one counted here would be wrong after a
step that is missing.

THE OTHER THREE OUTCOMES of a manual question are written here too, in the same three keys: the choice
to make (`choice_written`), the passages a search found (`passages_written`), and nothing found
(`nothing_written`).

Pure: no I/O, no model, no store.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from .fixed_walks import Piece, StepView, WalkResult

_MARKDOWN = re.compile(r"([\\`*_{}\[\]<>#|~&$!])")
_LINE_SIGN = re.compile(r"^([-+=]|\d+(?=[.)]))(.?)")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})([^`]*)$")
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
#: What each aspect answers, in the words a person is shown.
ASKS = {
    "meaning": "what a term means",
    "difference": "how two documents define a term",
    "steps": "the steps of a procedure",
    "tools": "the tools a procedure needs",
    "warnings": "the warnings on a procedure or a section",
    "contents": "what a section or a data module contains",
}
_KINDS = {"term_mention": "term", "chunk": "passage"}
_PASSAGES = "No fixed answer fits this question. A search found these passages, shown as they are written."
_PASSAGES_NOTES = (
    "They are parts of a document, not a whole procedure. A step or a safety warning may be outside them.",
    "Nothing here has been summarised.",
)
_NOTHING_FOUND = "Nothing was found for this question. It can be asked again as one of these, about something by name:"
_WARNING_NAMES = {"caution": "Caution", "note": "Note", "proposed": "Proposed warning"}
_NOT_REVIEWED = "(not reviewed) "
_NO_TEXT = "(This step has no text in the source.)"
_ABOUT = "**About this answer**"
_EVERY_STEP = "Before you start, for every step:"
_CUT = "**This answer was cut,** because all of its text together is too long to show at once."
_CUT_LEFT = ("The text of the other sections is left out, and it may hold a warning. "
             "To read one of them, ask for the contents of that section.")


def plain(text: str) -> str:
    """The text on one line, shown by a Markdown renderer as it is written."""
    escaped = _MARKDOWN.sub(r"\\\1", " ".join(text.split()))
    return _LINE_SIGN.sub(lambda m: f"\\{m[0]}" if m[1] in "-+=" else f"{m[1]}\\{m[2]}", escaped)


def whole(text: str) -> str:
    """The text line for line, as it is written. What it fences as code is code here too, and no more."""
    parts: list[str] = []
    lines: list[str] = []
    fence = ""

    def end(code: bool) -> None:
        if lines and code:
            longest = max((len(run) for run in re.findall("`+", "\n".join(lines))), default=0)
            ticks = "`" * max(3, longest + 1)  # longer than any inside it, so nothing inside ends it
            parts.append("\n".join([ticks, *lines, ticks]))
        elif lines:
            parts.append("\n".join(lines))
        lines.clear()

    for line in text.splitlines():
        mark = _FENCE.match(line)
        if fence and mark and mark[1].startswith(fence) and not mark[2].strip():
            end(code=True)
            fence = ""
        elif fence:
            lines.append(line)
        elif mark:
            end(code=False)
            fence = mark[1]
        elif line.strip():
            indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
            lines.append("\u00a0" * indent + plain(line) + "  ")
        else:
            end(code=False)
    end(code=bool(fence))
    return "\n\n".join(parts)


class _Writer:
    def __init__(self, result: WalkResult, entries: Sequence[Piece], cut: Sequence[Piece] = ()) -> None:
        self.result = result
        self.cut = {p.id for p in cut}
        self.headings = headings(result) if cut else {}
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
        return (_NOT_REVIEWED if marks else "") + self.cite(piece)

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
        lines = [f"- {'' if p.whole_document else p.kind.capitalize() + ': '}"
                 f"{plain(self.headings.get(p.id) or p.title or p.text)} {self.marked(p)}"
                 for p in self.result.pieces if p.kind in ("section", "procedure")]
        return [*self.cut_said(), "\n".join(lines)] if lines else []

    def cut_said(self) -> list[str]:
        if not self.cut:
            return []
        shown = [self.headings[p.id] for p in self._kind("section") if p.id not in self.cut and says(p)]
        what = f", with the text of {' and '.join(f'“{plain(n)}”' for n in shown)} only" if shown else ""
        return [f"{_CUT} The section headings are listed here{what}. {_CUT_LEFT}"]

    def texts(self) -> list[str]:
        """What each section says, under its own title, in the walk's order."""
        out = []
        for p in self._kind("section"):
            text = whole(says(p))
            if text and p.id not in self.cut:
                out += [f"#### {plain(p.title)} {self.marked(p)}" if p.title else self.marked(p), text]
        return out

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
        return (self.sections() + self.texts() + (steps or warnings)
                + (["**Tools**", *tools] if tools else []))

    def sources(self) -> list[dict[str, Any]]:
        return [
            {"type": "document", "label": self.titles.get(uri) or _tail(uri), "uri": uri,
             "snippet": _snippet(piece.text), "relevance": None, "open_url": None}
            for uri, piece in self.cited.items()
        ]


def says(section: Piece) -> str:
    """A section's text without its heading, or nothing where it has only that."""
    first, _, rest = section.text.partition("\n")
    text = rest if section.title and first.strip("# \t") == section.title.strip() else section.text
    return text if text.strip() else ""


def headings(result: WalkResult) -> dict[str, str]:
    """Each section's heading by the section's id, with the id after it where another has the same one."""
    names = {p.id: " ".join((p.title or p.text[:80]).split()) for p in result.pieces if p.kind == "section"}
    return {i: n if n and list(names.values()).count(n) == 1 else f"{n} ({_tail(i)})".strip() for i, n in names.items()}


def left_out(result: WalkResult, answer: dict[str, Any], limit: int) -> list[Piece]:
    """The sections whose text this answer must leave out to keep to `limit`, in characters."""
    if result.aspect != "contents" or len(answer["summary"]) <= limit:
        return []
    return [p for p in [p for p in result.pieces if p.kind == "section"][1:] if says(p)]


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


def written(result: WalkResult, entries: Sequence[Piece] = (), notes: Sequence[str] = (),
            cut: Sequence[Piece] = ()) -> dict[str, Any]:
    """The answer to one walk. `entries` are the pieces it started from, which the gate admitted, and
    `cut` the sections whose text it leaves out."""
    w = _Writer(result, entries, cut)
    named = [plain(e.title) for e in entries if e.title]
    heading = _HEADINGS[result.aspect]
    parts = [f"### {heading}: {' / '.join(dict.fromkeys(named))}" if named else f"### {heading}"]
    parts += w.body() or [_NOTHING[result.aspect]]
    if notes:
        parts += [_ABOUT, "\n".join(f"- {plain(n)}" for n in notes)]
    sources = w.sources()
    if sources:
        parts += _listed(sources, lambda s: "" if _tail(s["uri"]).endswith(s["label"]) else _tail(s["uri"]))
    return {"summary": "\n\n".join(parts), "sources": sources, "notice": _notice(result)}


def _listed(sources: Sequence[dict[str, Any]], more) -> list[str]:
    return ["**Sources**", "\n".join(
        f"- [{i}] {plain(s['label'])}" + (f" ({plain(more(s))})" if more(s) else "")
        for i, s in enumerate(sources, start=1))]


def called(pieces: Sequence[Piece]) -> list[str]:
    """What each piece is called in a list to choose from. No two are called the same."""
    names = []
    for p in pieces:
        name = " ".join((p.title or p.text[:80]).split()) or _tail(p.id)
        names.append(name if p.whole_document else
                     f"{name} ({_KINDS.get(p.kind, p.kind)}, {_tail(p.source or '')})")
    return [n if names.count(n) == 1 else f"{n} {_tail(p.id)}" for n, p in zip(names, pieces)]


def choice_written(message: str, labels: Sequence[str]) -> dict[str, Any]:
    return {"summary": "\n\n".join([message, "\n".join(f"- {plain(x)}" for x in labels)]),
            "sources": [], "notice": []}


def passages_written(passages: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """`passages` are `{text, label, uri, relevance, open_url, unreviewed}`. Each is put in whole, line for line."""
    sources: list[dict[str, Any]] = []
    parts = [_PASSAGES]
    for p in passages:
        at = next((i for i, s in enumerate(sources) if (s["uri"], s["label"]) == (p["uri"], p["label"])), None)
        if at is None:
            at = len(sources)
            sources.append({"type": "document", "label": p["label"], "uri": p["uri"],
                            "snippet": _snippet(p["text"]), "relevance": p["relevance"],
                            "open_url": p["open_url"]})
        lines = [plain(line) for line in p["text"].splitlines() if line.strip()]
        parts.append("\n".join(f"> {line}  " for line in lines)
                     + f"\n>\n> {_NOT_REVIEWED if p['unreviewed'] else ''}[{at + 1}]")
    parts += [_ABOUT, "\n".join(f"- {n}" for n in _PASSAGES_NOTES), *_listed(sources, lambda s: "")]
    return {"summary": "\n\n".join(parts), "sources": sources, "notice": []}


def nothing_written() -> dict[str, Any]:
    return choice_written(_NOTHING_FOUND, [f"{a[:1].upper()}{a[1:]}" for a in ASKS.values()])
