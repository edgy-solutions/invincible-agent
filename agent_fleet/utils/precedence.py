"""Precedence: page B section 3 and section 5 step 4, as a pure function.

``docs/architecture/manuals-and-playbooks-read-side.md`` ("page B") section 3 says how pieces that
disagree are ordered; section 5 step 4 builds it. READABLE pieces come in: the gate runs before
precedence, so a withheld piece never reaches here and cannot outrank a readable one. Ordered,
marked and disagreeing pieces go out. Warnings are kept: precedence never removes one, and only
review (a rejected model-proposed warning) hides a piece.

Four levels narrow a group in turn: authority, review, specificity, recency. Rank (authority) and
``names_system`` (specificity) are owed by doc-tools. A level whose property is missing on any
candidate decides nothing, and no default is invented for the missing value. Review status applies
only to model-found pieces (structure contract F9): a structural piece is never reviewed, so its
status is ignored and it ranks with an approved piece. See
``doc-tools/docs/contracts/playbook-structure.md`` section 4 and section 9 F7-F10.

In a group of three or more, each conflict is decided as a pair first, and only a piece that won a
pair and lost none can win the group (see ``_decide``). A group with no winner is always reported.
Only the winner's place respects the pairs: the order after the winner sorts by the levels every
member has, so with a third piece unranked it can list a playbook above the manual that beat it.
A cycle has no order that respects every pair; read nothing more into the losers' order.

Engine E (step 3) calls ``order`` on the pieces its walk returned.

No I/O, no network, no model, no store client.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

LEVELS = ("authority", "review", "specificity", "recency")
COMPARED_KINDS = frozenset({"term_mention", "tool_mention", "procedure"})
FOUND_BY = ("structure", "model")
REVIEW_STATUSES = (None, "unreviewed", "approved", "rejected", "proposed")


@dataclass(frozen=True)
class Contender:
    id: str
    kind: str
    source: str
    found_by: str
    aligns_to: str | None = None
    review_status: str | None = None
    rank: int | None = None
    names_system: bool | None = None
    commit_date: str | None = None
    attached_to: str | None = None
    warning_type: str | None = None


@dataclass(frozen=True)
class Group:
    canonical: str
    members: tuple[str, ...]
    order: tuple[str, ...] | None
    winner: str | None
    decided_by: str | None
    disagreeing: tuple[str, ...]
    reported: bool
    unresolved_pairs: tuple[tuple[str, str], ...]
    warnings_with_winner: tuple[str, ...]


@dataclass(frozen=True)
class PrecedenceResult:
    shown: tuple[str, ...]
    hidden: tuple[str, ...]
    groups: tuple[Group, ...]
    marks: dict[str, tuple[str, ...]]


def _timestamp(c: Contender) -> float | None:
    if c.commit_date is None:
        return None
    return datetime.fromisoformat(c.commit_date).timestamp()


def _validate(pieces: Sequence[Contender]) -> None:
    seen: set[str] = set()
    for c in pieces:
        if c.id in seen:
            raise ValueError(f"duplicate id: {c.id!r}")
        seen.add(c.id)
        if c.found_by not in FOUND_BY:
            raise ValueError(f"unknown found_by: {c.found_by!r}")
        if c.review_status not in REVIEW_STATUSES:
            raise ValueError(f"unknown review_status: {c.review_status!r}")
        if c.rank is not None and (
            isinstance(c.rank, bool) or not isinstance(c.rank, int) or c.rank < 1
        ):
            raise ValueError(f"rank must be an int >= 1: {c.rank!r}")
        if c.commit_date is not None:
            try:
                parsed = datetime.fromisoformat(c.commit_date)
            except (TypeError, ValueError):
                raise ValueError(f"unparsable commit_date: {c.commit_date!r}") from None
            if parsed.tzinfo is None:
                raise ValueError(f"commit_date has no timezone: {c.commit_date!r}")


def _review_value(c: Contender) -> int:
    return 0 if c.found_by == "structure" or c.review_status == "approved" else 1


def _narrow(cands: Sequence[Contender]) -> tuple[list[Contender], str | None]:
    """Narrow by the four levels; return survivors and the deciding level (None if >1 left)."""
    cur = list(cands)
    for level in LEVELS:
        if level == "authority":
            if any(c.rank is None for c in cur):
                continue
            best = min(c.rank for c in cur)  # type: ignore[type-var]
            cur = [c for c in cur if c.rank == best]
        elif level == "review":
            best = min(_review_value(c) for c in cur)
            cur = [c for c in cur if _review_value(c) == best]
        elif level == "specificity":
            if any(c.names_system is None for c in cur):
                continue
            if any(c.names_system for c in cur):
                cur = [c for c in cur if c.names_system]
        else:
            if any(c.commit_date is None for c in cur):
                continue
            best = max(_timestamp(c) for c in cur)  # type: ignore[type-var]
            cur = [c for c in cur if _timestamp(c) == best]
        if len(cur) == 1:
            return cur, level
    return cur, None


def _sort_key(members: Sequence[Contender]):
    all_rank = all(c.rank is not None for c in members)
    all_spec = all(c.names_system is not None for c in members)
    all_date = all(c.commit_date is not None for c in members)

    def key(c: Contender):
        return (
            c.rank if all_rank else 0,
            _review_value(c),
            (0 if c.names_system else 1) if all_spec else 0,
            -_timestamp(c) if all_date else 0,  # type: ignore[operator]
            c.id,
        )

    return key


def _decide(
    mc: Sequence[Contender], edges: Sequence[tuple[str, str]]
) -> tuple[str | None, str | None, list[tuple[str, str]]]:
    """Pick a group's winner: (winner, deciding level, unresolved pairs).

    Each conflict is first decided as a pair. A piece that loses a pair to a member it conflicts
    with cannot win the group: a value missing on a third member turns a level off for the whole
    group, and must not undo a pair the level did decide (rev-c on #916). Only a piece that won a
    pair and lost none can win; a piece that only tied has won nothing. Of those pieces:

    - none: no winner;
    - one: it wins, and the deciding level is the latest level among the pairs it won;
    - several: the four levels narrow them, as for a pair.

    A group with no winner is reported (page B section 3.5).
    """
    by_id = {c.id: c for c in mc}
    pairs: list[tuple[str, str]] = []
    losers: set[str] = set()
    won: dict[str, list[str]] = {}
    for a, b in edges:
        survivors, level = _narrow([by_id[a], by_id[b]])
        if level is None:
            pairs.append((a, b))
            continue
        w = survivors[0].id
        losers.add(b if w == a else a)
        won.setdefault(w, []).append(level)
    eligible = [c for c in mc if c.id in won and c.id not in losers]
    if len(eligible) == 1:
        only = eligible[0].id
        return only, max(won[only], key=LEVELS.index), pairs
    if not eligible:
        return None, None, pairs
    survivors, level = _narrow(eligible)
    if level is None:
        return None, None, pairs
    return survivors[0].id, level, pairs


def order(pieces: Sequence[Contender], conflicts: Iterable[tuple[str, str]]) -> PrecedenceResult:
    _validate(pieces)
    hidden = sorted(c.id for c in pieces if c.found_by == "model" and c.review_status == "rejected")
    hidden_set = set(hidden)
    shown_pieces = {c.id: c for c in pieces if c.id not in hidden_set}

    edges: set[tuple[str, str]] = set()
    for a, b in conflicts:
        ca, cb = shown_pieces.get(a), shown_pieces.get(b)
        if ca is None or cb is None or a == b:
            continue
        if ca.kind == "warning" or cb.kind == "warning":
            continue
        if ca.kind not in COMPARED_KINDS or cb.kind not in COMPARED_KINDS:
            continue
        if ca.aligns_to is None or ca.aligns_to != cb.aligns_to:
            continue
        edges.add((a, b) if a < b else (b, a))

    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in edges:
        parent[find(a)] = find(b)
    comps: dict[str, list[str]] = {}
    for x in list(parent):
        comps.setdefault(find(x), []).append(x)

    groups: list[Group] = []
    marks: dict[str, tuple[str, ...]] = {}
    for ids in comps.values():
        members = sorted(ids)
        mc = [shown_pieces[i] for i in members]
        winner, decided_by, pairs = _decide(mc, [e for e in sorted(edges) if e[0] in ids])
        if winner is not None:
            ordered = (winner, *[c.id for c in sorted(mc, key=_sort_key(mc)) if c.id != winner])
            disagreeing = tuple(m for m in members if m != winner)
            mset = set(members) - {winner}
            warns = tuple(
                sorted(
                    c.id
                    for c in shown_pieces.values()
                    if c.kind == "warning" and c.attached_to in mset
                )
            )
        else:
            winner, ordered, warns = None, None, ()
            disagreeing = tuple(members)
        for i in disagreeing:
            marks[i] = ("disagreeing",)
        groups.append(
            Group(
                canonical=mc[0].aligns_to,  # type: ignore[arg-type]
                members=tuple(members),
                order=ordered,
                winner=winner,
                decided_by=decided_by,
                disagreeing=disagreeing,
                reported=winner is None or bool(pairs),
                unresolved_pairs=tuple(pairs),
                warnings_with_winner=warns,
            )
        )
    groups.sort(key=lambda g: (g.canonical, g.members))
    return PrecedenceResult(
        shown=tuple(sorted(shown_pieces)),
        hidden=tuple(hidden),
        groups=tuple(groups),
        marks=marks,
    )
