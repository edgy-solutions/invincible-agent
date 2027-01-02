"""Which descriptions claim how a question is worded, and which wordings two claimants both claim.

REPORT ONLY (the architect, via Chris, 2027-01-02): "The declaration check as a report-only test:
it lists descriptions that claim question phrasings and phrases claimed twice, and fails nothing."
Nothing here decides a route or reds a build. `tests/routing/test_declared_phrasings_are_reported.py`
prints the report and checks only that the reader works.

WHAT IS READ. Every registered verb's evaluated `description`, and every `rdfs:comment` and
`skos:definition` on an `owl:Class`. It reads the evaluated text, not the source. The finance and
graph rows come from policy YAML, where "OWNS the phrasings" wraps across lines, so a grep of the
source undercounts them. Reading is `scripts/declared_phrasings.py`'s job. This module is pure and
stdlib-only.

A SENTENCE CLAIMS QUESTION WORDINGS in one of four forms:

- V1, a verb: ``OWNS the phrasings: <list>``;
- V2, a verb: a quoted question after ``Use this for`` or ``questions of the form``, or directly
  after ``Answers``;
- V3, a verb: ``Answers (ONLY) a question / questions …: <list>``;
- C1, a class: ``Questions|Queries (asking|about|naming|that) … target(s) this class/shape``, and
  the follow-on ``They target it …``.

THE THREE CHOICES (Lane 74's recommended option on each of its 2027-01-01 questions, taken on the
architect's order):

1. **Every claim is listed, not only a new one.** Nothing fails, so there is no baseline for a claim
   to be new against.
2. **Containment is listed on its own, and is not counted as "claimed twice".** It covers a
   claimant's whole phrase of two or more words that sits inside another claimant's phrase.
3. **A sentence that sends a question to a different verb is not a claim.** Examples are
   "NOT a new question about cost - that is finVarianceAnalysis" and "a question about money versus
   target is planCostCurve". The four forms above do not match it. A sentence saying what a verb
   answers ("Answers how fast money is going out") is content, not a wording, and is not a claim
   either.

A phrase is compared case-folded, with whitespace collapsed and edge punctuation stripped. The
claimant is the verb or the class, not the registration: one verb registered three times claims its
phrases once.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

#: A quoted wording: 'single' (an apostrophe inside a word does not end it), "double", or curly.
_QUOTED = (r"(?:'((?:[^']|'(?=[a-z]))+?)'(?![a-z])"
           r"|[\"“]([^\"”]{3,80})[\"”]"
           r"|‘([^’]{3,80})’)")
_V1 = re.compile(r"OWNS the phrasings:\s*(.+)")
_V2 = (re.compile(r"\b(?:Use this for|questions of the form)\b.*?" + _QUOTED),
       re.compile(r"\b[Aa]nswers\s+" + _QUOTED))
_V3 = re.compile(r"\bAnswers (?:ONLY )?(?:a question|questions)\b[^:]{0,80}:\s*(.+)")
_C1 = (re.compile(r"^(?:Questions|Queries)\b.*\btargets? this (?:class|shape)\b"),
       re.compile(r"^They target it\b"))
_C1_BODY = re.compile(
    r"^(?:Questions|Queries)\s+(?:asking|about|naming|that)?\s*"
    r"|\s*,?\s*targets? this (?:class|shape).*$")

V1, V2, V3, C1 = ("V1 OWNS the phrasings", "V2 quoted question", "V3 listed questions",
                  "C1 questions target this class")


def phrase(text: str) -> str:
    """A wording as the report compares it: case-folded, whitespace collapsed, edges stripped."""
    return " ".join(str(text).strip(" .,:;").casefold().split())


def sentences(text: str) -> "list[str]":
    """The sentences of one description. A sentence ends at `.` or `;` before a capital or quote."""
    return [s for s in re.split(r"(?<=[.;])\s+(?=[A-Z'\"(])", str(text or "").replace("\n", " "))
            if s.strip()]


def _items(listed: str) -> "list[str]":
    parts = re.split(r",\s*(?:or\s+|and\s+)?|\s+or\s+", listed)
    return [p for p in (phrase(x) for x in parts) if p]


def _quoted(sentence: str) -> "list[str]":
    return [p for p in (phrase("".join(m)) for m in re.findall(_QUOTED, sentence)) if p]


def verb_claim(sentence: str) -> "tuple[str, list[str]] | None":
    """(form, phrases) when this sentence of a verb's description claims wordings, else None."""
    m = _V1.search(sentence)
    if m:
        return V1, _items(m.group(1))
    if any(rx.search(sentence) for rx in _V2):
        return V2, _quoted(sentence)
    m = _V3.search(sentence)
    if m:
        return V3, _items(m.group(1))
    return None


def class_claim(sentence: str) -> "tuple[str, list[str]] | None":
    """(form, phrases) when this sentence of a class's text claims wordings, else None."""
    if any(rx.search(sentence) for rx in _C1):
        return C1, _items(_C1_BODY.sub("", sentence))
    return None


@dataclass(frozen=True)
class Claim:
    """One sentence of one claimant that claims wordings."""

    side: str          # "verb" or "class"
    claimant: str      # the verb's or the class's IRI
    where: str         # the registration site, or the ontology file
    form: str
    sentence: str
    phrases: "tuple[str, ...]"
    registrations: int = 1


def claims(verbs: "Iterable[Mapping]", classes: "Iterable[Mapping]") -> "list[Claim]":
    """Every claiming sentence, once per (claimant, sentence).

    `verbs` rows carry `verb`, `site` and `description`. `classes` rows carry `class`, `file` and
    `text`. A sentence repeated by several registrations of one verb is one claim, and
    `registrations` counts them.
    """
    found: "dict[tuple[str, str], Claim]" = {}
    counts: "dict[tuple[str, str], int]" = defaultdict(int)

    def add(side, who, where, sentence, hit):
        key = (who, sentence)
        counts[key] += 1
        if key not in found:
            found[key] = Claim(side, who, where, hit[0], sentence, tuple(hit[1]))

    for r in verbs:
        for s in sentences(r.get("description") or ""):
            hit = verb_claim(s)
            if hit:
                add("verb", str(r.get("verb") or ""), str(r.get("site") or ""), s, hit)
    for c in classes:
        for s in sentences(c.get("text") or ""):
            hit = class_claim(s)
            if hit:
                add("class", str(c.get("class") or ""), str(c.get("file") or ""), s, hit)
    return [Claim(c.side, c.claimant, c.where, c.form, c.sentence, c.phrases, counts[k])
            for k, c in found.items()]


def claimed_twice(found: "Iterable[Claim]") -> "dict[str, list[str]]":
    """phrase -> the claimants, when more than one distinct claimant claims it exactly."""
    by_phrase: "dict[str, set[str]]" = defaultdict(set)
    for c in found:
        for p in c.phrases:
            by_phrase[p].add(c.claimant)
    return {p: sorted(w) for p, w in sorted(by_phrase.items()) if len(w) > 1}


def contained(found: "Iterable[Claim]") -> "list[tuple[str, str, str, str]]":
    """(inner, its claimant, outer, its claimant): one claimant's phrase of two or more words inside
    a different claimant's phrase, on whole words. Listed apart from `claimed_twice` (choice 2)."""
    pairs = sorted({(p, c.claimant) for c in found for p in c.phrases})
    out = []
    for a, wa in pairs:
        if len(a.split()) < 2:
            continue
        rx = re.compile(r"\b" + re.escape(a) + r"\b")
        out.extend((a, wa, b, wb) for b, wb in pairs if wb != wa and b != a and rx.search(b))
    return out


def _short(iri: str) -> str:
    return re.split(r"[#/]", str(iri).rstrip("/#"))[-1]


def markdown(found: "list[Claim]", unread: "Iterable" = ()) -> str:
    """The report as a page: the claims by side, then exact repeats, then containment."""
    found = sorted(found, key=lambda c: (c.side != "verb", c.where, _short(c.claimant), c.sentence))
    twice, inside = claimed_twice(found), contained(found)
    verbs = {c.claimant for c in found if c.side == "verb"}
    classes = {c.claimant for c in found if c.side == "class"}
    lines = [
        "# Descriptions that claim question wordings (report only; fails nothing)",
        "",
        f"- {len(found)} sentences from {len(verbs) + len(classes)} claimants: "
        f"{len(verbs)} verbs and {len(classes)} classes.",
        f"- {len(twice)} phrases claimed by more than one claimant; {len(inside)} containments.",
    ]
    unread = list(unread)
    if unread:
        lines.append(f"- {len(unread)} registrations could not be read, so they are not in this report.")
    for side in ("verb", "class"):
        lines += ["", f"## {side.capitalize()} claims", "", "| claimant | where | form | phrases |",
                  "| --- | --- | --- | --- |"]
        lines += [f"| {_short(c.claimant)} | {c.where} | {c.form.split()[0]}"
                  f"{f' (x{c.registrations})' if c.registrations > 1 else ''} | "
                  f"{'; '.join(c.phrases)} |" for c in found if c.side == side]
    lines += ["", "## Claimed by more than one claimant", ""]
    lines += [f"- \"{p}\": {', '.join(_short(w) for w in ws)}" for p, ws in twice.items()] or ["- none"]
    lines += ["", "## Contained in another claimant's phrase (listed, not counted as twice)", ""]
    lines += [f"- \"{a}\" ({_short(wa)}) inside \"{b}\" ({_short(wb)})"
              for a, wa, b, wb in inside] or ["- none"]
    return "\n".join(lines) + "\n"
