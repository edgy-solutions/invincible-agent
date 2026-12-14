"""When the slot-filling model call can add nothing to what the subject step already found.

Pure: no I/O, no model, no settings. `/fill_slots` would ask this BEFORE its model call, behind an
off setting, once the architect has ruled on the rule (order of 2026-12-13, item 6). Nothing calls
it yet.

THE RULE. The call is skipped only when every word of the question is accounted for without the
model, so there is no phrase left that the model could place in a slot or that the answer's
account could report as a condition not applied:

  * a word is accounted for when it is a filler word, a word of the verb's own name (never a word
    with a digit), or a word of the ONE thing the subject step settled;
  * a word is NEVER accounted for when it is one of a spoken slot's declared values or their
    labels, a period word, or a negation: those are exactly the words a slot exists to take;
  * every name the intent and subject steps heard must be that one settled thing (its id or its
    label). A second name, or a name heard but not settled, goes to the model: which slot a name
    takes is the model's to say;
  * a settled thing is placed only when exactly ONE spoken slot takes a thing of its class (the
    class itself, or a class it descends from), and that slot has no declared values, nothing
    narrowing it and no list type.

The reply on a skip is what the model would have given: the settled thing's name in its one slot,
or nothing at all. Acceptance, resolution and the account run on it unchanged.

WHY SO NARROW. The model's reply is also the account's source: a phrase it extracts and the
resolver then refuses is reported to the person as a condition not applied ("a stated condition
is never silently dropped"). A skip that guessed "nothing to add" for a question with a leftover
word would drop that line. The replay over the recorded runs (tests/routing/
test_the_slots_call_is_skipped_only_when_nothing_is_left.py) is the measure: no skipped call there
returned anything the skip did not.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional, Sequence

#: Kinds the dispatcher supplies; the person never says them. Same set as `/fill_slots` hides.
ROUTE_SUPPLIED_KINDS = frozenset({"handle", "ceremony"})

#: Words that carry no condition in any verb. Deliberately short: a word missing here only costs
#: a model call, a word wrongly here could cost a condition.
FILLER = frozenset("""
a an the of on for in at to by with from and or is are was were be what which who how show me
give list tell get find display see view i we you my our please can could would do does did it
its this that these those about into as
""".split())

#: Words a period slot takes. Never accounted for, even when the verb's own name contains one.
PERIOD = frozenset("""
day days week weeks month months monthly quarter quarters quarterly year years yearly annual
fy ytd date since before after until last next previous prior current today yesterday recent
latest past jan feb mar apr may jun jul aug sep sept oct nov dec january february march april
june july august september october november december q1 q2 q3 q4 h1 h2
""".split())

#: Words that turn a condition around. Never accounted for.
NEGATION = frozenset("not no without except excluding exclude only but never none".split())

_WORD = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_LIST_TYPE = ("list[", "set[", "tuple[")


def words(text: object) -> list[str]:
    return _WORD.findall(str(text or "").lower())


def _stem(w: str) -> str:
    return re.sub(r"(ies|es|s)$", "", w) if len(w) > 4 else w


def verb_words(verb_iri: str) -> frozenset[str]:
    """The words of the verb's own name: `mesh:costLotBreakdown` -> cost, lot, breakdown."""
    local = re.split(r"[#/:]", verb_iri or "")[-1]
    spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", local)
    return frozenset(_stem(w) for w in words(spaced) if not re.search(r"\d", w))


@dataclass(frozen=True)
class Settled:
    """The one thing the subject step settled for this question."""
    id: str
    label: str
    class_uri: str
    #: The classes it descends from, most specific first, as `/resolve` reads them.
    class_chain: tuple[str, ...] = ()


@dataclass(frozen=True)
class Verdict:
    skip: bool
    why: str
    #: What the model would have replied, when `skip`; empty otherwise.
    slots: Mapping[str, str] = field(default_factory=dict)
    #: The words that sent it to the model, when that was the reason.
    left: tuple[str, ...] = ()


def _spoken(declarations: Iterable[Mapping]) -> list[Mapping]:
    return [d for d in declarations or () if d.get("kind") not in ROUTE_SUPPLIED_KINDS]


def _value_words(spoken: Sequence[Mapping]) -> set[str]:
    out: set[str] = set()
    for d in spoken:
        for v in d.get("values") or ():
            out |= set(words(v))
        labels = d.get("value_labels")
        if isinstance(labels, Mapping):
            for v in labels.values():
                out |= set(words(v))
    return out


def nothing_left(question: str, verb_iri: str, declarations: Iterable[Mapping],
                 heard: Iterable[str], settled: Optional[Settled]) -> Verdict:
    """Skip the slots model call, or not. See the module docstring for the rule."""
    spoken = _spoken(declarations)
    if not spoken:
        # `/fill_slots` already returns without a model call here; this rule is not needed.
        return Verdict(False, "no spoken slot")

    same = {s.casefold() for s in ((settled.id, settled.label) if settled else ()) if s}
    heard = [str(n) for n in heard]
    names = {n.strip().casefold() for n in heard if n.strip()}
    others = names - same
    if others:
        return Verdict(False, "a second name was heard" if settled is not None
                       else "a name was heard and not settled")

    never = _value_words(spoken) | PERIOD | NEGATION
    named = set(words(settled.id)) | set(words(settled.label)) if settled else set()
    own = verb_words(verb_iri)
    left = []
    for w in words(question):
        if w in never:
            left.append(w)
        elif w in FILLER or w in named:
            continue
        elif _stem(w) in own:  # `verb_words` never holds a word with a digit
            continue
        else:
            left.append(w)
    if left:
        return Verdict(False, "words are left", left=tuple(left))

    if settled is None:
        return Verdict(True, "nothing is named and no word is left")

    chain = {settled.class_uri, *settled.class_chain} - {""}
    takers = [d for d in spoken if d.get("referent")]
    if len(takers) != 1:
        return Verdict(False, "the settled thing has no one slot")
    (decl,) = takers
    if (decl.get("values") or decl.get("narrowed_by")
            or str(decl.get("type") or "").startswith(_LIST_TYPE)
            or decl["referent"] not in chain):
        return Verdict(False, "the settled thing has no one slot")
    # The NAME as it was heard, as the model gives it: resolution below puts it in the slot's
    # own form. Nothing heard (the subject step read an id) gives the id.
    said = [n.strip() for n in heard if str(n).strip().casefold() in same]
    name = sorted(said)[0] if said else settled.id
    return Verdict(True, "the settled thing fills the verb's one slot for it",
                   slots={decl["name"]: name})
