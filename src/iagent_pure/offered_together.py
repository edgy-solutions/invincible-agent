"""Which actions are offered together, and which phrasings two of them both claim.

THE RULE (the architect, 2026-12-16): "Shared claimed phrasing between co-offered actions becomes a
hard static CI rule." Two actions are CO-OFFERED when some question can be asked in a domain about a
subject class for which narrowing puts both in the same choice set. If both claim one phrasing, the
choice step gets two actions that say they own the same words, and the action qualifier's stage 1
measured that this is the best single signal of a confusion. A phrasing is the normalised text of a
`verb_synonyms` entry (lower case, whitespace collapsed); `explain` and `describeAsset` both
claiming "what is" is the canonical case.

THE CHOICE SET IS DERIVED, NEVER LISTED. It follows `/find_compatible_verbs`'s three legs
(`agent_fleet/ontology_service/main.py`, `_FIND_COMPAT_VERBS_CYPHER`), then its domain filter:

- coverage: the declared `input_uri` is the subject class or one of its ancestors (`subClassOf*0..5`);
- parameterised: a REQUIRED slot's `referent` is the subject class or one of its ancestors;
- universal: a REQUIRED slot's `referent` is a class marked `mesh:universalReferent true`;
- domain: the declaration's `domains` contains the question's domain, OR is empty (agnostic).

A declaration with `offered=False` is never offered, so it is co-offered with nothing.

Pairs are a seal over PAIRS (docs/principles/an-invariant-between-declarations-needs-a-seal-over-
pairs.md): both sides come from the declaration table, never from a list of phrases. This module is
pure and stdlib-only; reading the declarations and the ontology is `scripts/offered_palette.py`'s job.
"""
from __future__ import annotations

import itertools
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

#: The ancestor walk's depth: `subClassOf*0..5` in the compatibility query.
MAX_HOPS = 5


def normalise(phrase: str) -> str:
    """A phrasing as the rule compares it: lower case, whitespace collapsed."""
    return " ".join(str(phrase).lower().split())


@dataclass(frozen=True)
class Declaration:
    """One registration, reduced to what decides where it is offered and what it claims."""

    verb: str
    input_uri: str
    domains: "tuple[str, ...]" = ()
    #: referents of the REQUIRED slots
    referents: "tuple[str, ...]" = ()
    phrasings: "frozenset[str]" = frozenset()
    offered: bool = True
    source: str = ""


def ancestors(cls: str, parents: "Mapping[str, Iterable[str]]", hops: int = MAX_HOPS) -> "set[str]":
    """`cls` and every class reachable by at most `hops` subClassOf steps."""
    seen, frontier = {cls}, {cls}
    for _ in range(hops):
        frontier = {p for c in frontier for p in parents.get(c, ())} - seen
        seen |= frontier
    return seen


def compatible(d: Declaration, chain: "set[str]", universal: "set[str]") -> bool:
    """`/find_compatible_verbs`'s three legs, for a subject whose ancestor chain is `chain`."""
    return d.input_uri in chain or any(r in universal or r in chain for r in d.referents)


@dataclass
class Palette:
    """The co-offer map and the phrasings two co-offered actions both claim."""

    #: (verb_a, verb_b), a < b  ->  the (domain, class) cells offering both
    co_offered: "dict[tuple[str, str], set[tuple[str, str]]]" = field(default_factory=dict)
    #: (verb_a, verb_b), a < b  ->  the normalised phrasings both claim (co-offered pairs only)
    shared: "dict[tuple[str, str], frozenset[str]]" = field(default_factory=dict)


def palette(decls: "Iterable[Declaration]", parents: "Mapping[str, Iterable[str]]",
            universal: "Iterable[str]", classes: "Iterable[str]" = ()) -> Palette:
    """Every co-offered pair over every declared domain and every class (the ontology's classes plus
    each declaration's own input), and the phrasings each such pair shares.

    A pair is co-offered in a cell when both verbs have a compatible, domain-admitted, offered
    declaration there. A verb's phrasings are the union over its declarations: the choice step
    sees the verb, not the row."""
    decls = [d for d in decls if d.offered]
    universal = set(universal)
    cells_classes = set(classes) | set(parents) | {p for ps in parents.values() for p in ps}
    cells_classes |= {d.input_uri for d in decls}
    domains = sorted({x for d in decls for x in d.domains})
    words: "dict[str, set[str]]" = {}
    for d in decls:
        words.setdefault(d.verb, set()).update(normalise(p) for p in d.phrasings)
    chains = {c: ancestors(c, parents) for c in cells_classes}
    out = Palette()
    for cls, chain in chains.items():
        fits = [d for d in decls if compatible(d, chain, universal)]
        for dom in domains:
            verbs = sorted({d.verb for d in fits if not d.domains or dom in d.domains})
            for a, b in itertools.combinations(verbs, 2):
                out.co_offered.setdefault((a, b), set()).add((dom, cls))
    for pair in out.co_offered:
        both = words.get(pair[0], set()) & words.get(pair[1], set())
        if both:
            out.shared[pair] = frozenset(both)
    return out
