"""REDUCERS: the declared reducers that fold a set of members' figures into one (aggregation page, section 2).

A reducer is one function in code (`FUNCTIONS`) and one declaration row, `policy/reducers/<name>.yaml`.
The loader refuses a row that names no function, and refuses a function that has no row. `sum`,
`average`, `count`, `rank` and `top_n` are built; `difference` is left, and extends the vocabularies below
when it lands.

Pure: no network call, no model call, no engine import. Imports as `utils.reducers` at `/app/utils/` in
the flattened image and as `agent_fleet.utils.reducers` in the repo, so the sibling imports are relative.

Roll-up (`roll_up_offer`, `roll_up_set`) is not a seventh declared reducer: the aggregation page closes the
list at six, and a roll-up is declared on the measure itself (`rolls_up`), so it has no `policy/reducers`
row and no `FUNCTIONS` entry.
"""
from __future__ import annotations

import decimal
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, Union

import yaml

from . import rollup as _rollup
from .output_rows import SUBJECT, OutputRow, rollup_dimensions

_DIR_ENV = "REDUCERS_DIR"
_PRECISION = 34  # the same precision as `rollup._CTX`

_KEYS = frozenset({"name", "function", "operands", "applies_when", "result_unit", "result_additive_over"})
# Closed vocabularies. `difference` extends each of these when it lands.
_OPERANDS = frozenset({"one_measure_over_a_set", "members_of_a_set", "one_figure_per_member"})
_APPLIES_WHEN = frozenset({"sum_applies", "always", "measure_declared", "max_n_declared"})
_RESULT_UNIT = frozenset({"measure", "count", "none"})
# `result_additive_over` is a list, or this one word: the measure's own list minus the member dimension.
_ADDITIVE_WORD = "measure_minus_dimension"


# ---- the declaration rows -------------------------------------------------------------------------

@dataclass(frozen=True)
class ReducerRow:
    name: str
    function: str
    operands: str
    applies_when: str
    result_unit: str
    result_additive_over: list
    source: str = ""


def _default_dir() -> Path:
    """`<repo>/policy/reducers`, found by walking up rather than counting levels (a short `parents` in the image)."""
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / "policy" / "reducers"
        if candidate.is_dir():
            return candidate
    return Path("/app/policy/reducers")


def reducers_dir() -> Path:
    """`REDUCERS_DIR` read at CALL time; unset is the image's rows. Set and naming a missing directory raises."""
    raw = os.getenv(_DIR_ENV)
    if not raw:
        return _default_dir()
    delivered = Path(raw)
    if not delivered.is_dir():
        raise ValueError(f"{_DIR_ENV}={delivered} is not a directory")
    return delivered


def _refuse(source: str, why: str) -> ValueError:
    return ValueError(f"{source}: {why}")


def load_reducers(directory: Union[Path, str, None] = None) -> dict[str, ReducerRow]:
    """Every `*.yaml` in `directory` (default `reducers_dir()`), keyed by name. ValueError names the file and why."""
    root = Path(directory) if directory is not None else reducers_dir()
    if not root.is_dir():
        raise ValueError(f"{root} is not a directory")
    rows: dict[str, ReducerRow] = {}
    for path in sorted(root.glob("*.yaml")):
        src = path.name
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise _refuse(src, f"not readable YAML: {exc}") from None
        if not isinstance(raw, dict):
            raise _refuse(src, "is not a mapping")
        unknown = sorted(str(k) for k in set(raw) - _KEYS)
        if unknown:
            raise _refuse(src, f"unknown key {unknown}; a reducer row holds {sorted(_KEYS)} only")
        missing = sorted(_KEYS - set(raw))
        if missing:
            raise _refuse(src, f"missing key {missing}")
        if raw["name"] != path.stem:
            raise _refuse(src, f"name {raw['name']!r} is not the file stem {path.stem!r}")
        if raw["function"] not in FUNCTIONS:
            raise _refuse(src, f"function {raw['function']!r} names no function in code {sorted(FUNCTIONS)}")
        for key, allowed in (("operands", _OPERANDS), ("applies_when", _APPLIES_WHEN), ("result_unit", _RESULT_UNIT)):
            if raw[key] not in allowed:
                raise _refuse(src, f"{key} {raw[key]!r} is outside the closed vocabulary {sorted(allowed)}")
        if not (isinstance(raw["result_additive_over"], list) or raw["result_additive_over"] == _ADDITIVE_WORD):
            raise _refuse(src, f"result_additive_over is not a list or the word {_ADDITIVE_WORD!r}")
        rows[raw["name"]] = ReducerRow(raw["name"], raw["function"], raw["operands"], raw["applies_when"],
                                       raw["result_unit"], raw["result_additive_over"], src)
    for name in sorted(set(FUNCTIONS) - set(rows)):
        raise _refuse(str(root), f"function {name!r} has no row")
    return rows


# ---- offer time -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class NotOffered:
    reason: str


@dataclass(frozen=True)
class Offer:
    reducer: str
    dimension: str
    text: str


def member_dimension(row: OutputRow, set_class: str) -> Union[str, NotOffered]:
    """The one grain name of `row` that refers to class `set_class`, matched by class only, never by column
    name; when none does, the reserved `subject` (flag 1). An `attribute` or `value` refers_to never
    matches (flag 2), so such a row's members are the `subject`."""
    who = row.output
    if row.grain == "dataset" or not isinstance(row.grain, tuple):
        return NotOffered(f"{who} is a dataset-grain row; it has no member dimension")
    if row.measures == "per_row" or not isinstance(row.measures, dict):
        return NotOffered(f"{who} declares its measures per row; there is no measure to reduce")
    hits: list[str] = []
    for name in row.grain:
        spec = row.period if name == "period" else row.dimensions.get(name)
        if spec is not None and spec.refers_to == ("class", set_class):
            hits.append(name)
    if len(hits) == 1:
        return hits[0]
    if not hits:
        # Flag 1, ruled 2026-12-08: the subjects the answer was asked about are the reserved `subject`,
        # which a measure names in `additive_over` to be summable across them.
        return SUBJECT
    return NotOffered(f"more than one grain dimension of {who} refers to {set_class}: {', '.join(hits)}")


def sum_applies(row: OutputRow, key: str, set_class: str) -> Union[str, NotOffered]:
    """D, the dimension the set ranges over, when `sum` applies to measure `key` of `row` over `set_class`."""
    dim = member_dimension(row, set_class)
    if isinstance(dim, NotOffered):
        return dim
    measure = row.measures.get(key)  # type: ignore[union-attr]  # a dict, member_dimension checked
    if measure is None:
        return NotOffered(f"{row.output} declares no measure {key!r}")
    if measure.rolls_up is not None:
        return NotOffered(f"{key} rolls up from its components; it is not summed")
    if dim not in measure.additive_over:
        return NotOffered(f"{key} is not additive over {dim} (additive over {list(measure.additive_over)})")
    return dim


def average_offer(row: OutputRow, key: str, set_class: str) -> Union[Offer, NotOffered]:
    """`average` is offered exactly where `sum_applies`; never for a measure with `rolls_up` (A2)."""
    measures = row.measures if isinstance(row.measures, dict) else {}
    measure = measures.get(key)
    if measure is not None and measure.rolls_up is not None:
        spec = measure.rolls_up
        # The declared formula where there is one; an engine formula has none to quote, so its components
        # are named and not joined by an operator (a clamped difference is not a quotient).
        parts = spec.formula if spec.formula is not None else \
            "the engine's formula over " + ", ".join(target for _, target in spec.components)
        return NotOffered(f"{key} rolls up from its components ({parts}); it is never averaged")
    dim = sum_applies(row, key, set_class)
    if isinstance(dim, NotOffered):
        return dim
    return Offer("average", dim, f"Average {measure.label} per member of the set")  # type: ignore[union-attr]


def sum_offer(row: OutputRow, key: str, set_class: str) -> Union[Offer, NotOffered]:
    """`sum` is offered exactly where `sum_applies`."""
    dim = sum_applies(row, key, set_class)
    if isinstance(dim, NotOffered):
        return dim
    return Offer("sum", dim, f"Total {row.measures[key].label} over the set")  # type: ignore[index,union-attr]


def rank_offer(row: OutputRow, key: str) -> Union[Offer, NotOffered]:
    """`rank` is offered for every measure a row declares, whatever the measure's additivity."""
    if row.measures == "per_row" or not isinstance(row.measures, dict):
        return NotOffered(f"{row.output} declares its measures per row; there is no measure to rank")
    if not row.measures:
        return NotOffered(f"{row.output} declares no measures; there is nothing to rank")
    measure = row.measures.get(key)
    if measure is None:
        return NotOffered(f"{row.output} declares no measure {key!r}")
    return Offer("rank", "", f"Rank by {measure.label}")


def top_n_offer(row: OutputRow, key: str) -> Union[Offer, NotOffered]:
    """`top_n` is offered where `rank` is, on a row that declares `max_n` (R-136)."""
    ranked = rank_offer(row, key)
    if isinstance(ranked, NotOffered):
        return ranked
    if row.max_n is None:
        return NotOffered("the row declares no max_n")
    label = row.measures[key].label  # type: ignore[index,union-attr]
    return Offer("top_n", "", f"Top members by {label}, up to {row.max_n}")


def count_offer(row: OutputRow, member: str = SUBJECT) -> Union[Offer, NotOffered]:
    """`count` is offered for every row, measures or none (C1). It counts the distinct members named by
    `member`: a dimension of `row`, whose label it uses, or the reserved `subject`. It dedupes by IRI,
    so a dimension that refers to an attribute or a value, which has no IRI, is not counted over."""
    if member == SUBJECT:
        return Offer("count", member, "Count of distinct members")
    spec = row.dimensions.get(member)
    if spec is None:
        return NotOffered(f"{member!r} is not a dimension of the row")
    if spec.refers_to[0] != "class":
        return NotOffered(f"{member!r} refers to {spec.refers_to[0]}, which has no IRI; a count dedupes by IRI")
    return Offer("count", member, f"Count of distinct {spec.label}")


# ---- run time -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Member:
    iri: str
    value: Any
    unit: Union[str, None] = None
    failure: Union[str, None] = None    # the member's own refusal or failure text, or `undefined: <reason>`


@dataclass(frozen=True)
class Refused:
    rule: str
    detail: str


@dataclass(frozen=True)
class Averaged:
    value: Decimal
    unit: Union[str, None]
    count_before: int
    count_after: int
    members: tuple[tuple[str, Decimal], ...]
    label: str
    additive_over: tuple[str, ...] = ()   # A3: an average is not itself additive over anything


def _disjointness(iris: Sequence[str], ancestors: Union[Mapping[str, frozenset[str]], None],
                  class_has_hierarchy: bool) -> Union[Refused, None]:
    """The hierarchy and overlap rules, shared by `average` and `roll_up_set`: a set whose members nest
    would count a descendant's figure twice."""
    if class_has_hierarchy and ancestors is None:
        return Refused("hierarchy", "the hierarchy could not be read; not assumed disjoint")
    if ancestors is not None:
        for iri in iris:
            above = ancestors.get(iri, frozenset())
            for other in iris:
                if other != iri and other in above:
                    return Refused("overlap", f"{iri} is a descendant of {other}; its figure would be counted twice")
    return None


NO_MEMBER_IDENTITY = "no_member_identity"


def _nameless(members: Sequence[Member]) -> Union[Refused, None]:
    """A row with no member identity is not a member (a remainder or summary row): refused, never dropped."""
    nameless = [n for n, m in enumerate(members) if not m.iri]
    if nameless:
        return Refused(NO_MEMBER_IDENTITY, "; ".join(f"row {n} has no member IRI (a remainder or summary row)"
                                                     for n in nameless))
    return None


def _deduped(members: Sequence[Member]) -> Union[Refused, list[Member]]:
    """The members once each by iri, the first kept; the same iri with another figure, unit or failure refuses."""
    seen: dict[str, Member] = {}
    for m in members:
        first = seen.get(m.iri)
        if first is None:
            seen[m.iri] = m
        elif (first.value, first.unit, first.failure) != (m.value, m.unit, m.failure):
            return Refused("dedupe", f"{m.iri} appears twice with different figures, units or failures")
    return list(seen.values())


def _one_unit(uniq: Sequence[Member], measure: Any) -> Union[Refused, str, None]:
    """The one literal unit of `uniq` (not empty), checked against the measure's declared unit."""
    # one literal, exactly; "contract" is not a literal (flag 3)
    if any(m.unit == "contract" for m in uniq):
        return Refused("unit", "a member's unit is the unresolved word 'contract', not a literal")
    units = {m.unit for m in uniq}
    if len(units) > 1:
        return Refused("unit", f"members carry different units {sorted(map(repr, units))}")
    unit = uniq[0].unit
    declared = measure.unit
    if declared == "contract":  # a money measure: the members must carry its currency, some one literal
        if unit is None:
            return Refused("unit_declared", "the measure answers in the contract's currency and the members "
                                            "carry no unit")
    elif unit != declared:  # a literal, or None (dimensionless): the members match it exactly
        return Refused("unit_declared", f"members carry {unit!r}; the measure declares {declared!r}")
    return unit


def _prepared(members: Sequence[Member], measure: Any, ancestors: Union[Mapping[str, frozenset[str]], None],
              class_has_hierarchy: bool, verb: str
              ) -> Union[Refused, tuple[Union[str, None], int, int, list[tuple[str, Decimal]]]]:
    """The checks `sum_members` and `average` share, in the order written: no identity, dedupe, empty, a failed
    member, units, the declared unit, the hierarchy, overlap, then the one conversion to Decimal. Returns the
    unit, the counts before and after dedupe, and the (iri, Decimal) pairs."""
    nameless = _nameless(members)
    if nameless is not None:
        return nameless
    uniq = _deduped(members)
    if isinstance(uniq, Refused):
        return uniq
    count_before, count_after = len(members), len(uniq)
    if not uniq:
        return Refused("empty", f"no members to {verb}")
    bad = [m for m in uniq if m.failure or m.value is None]
    if bad:
        return Refused("member_failed", "; ".join(f"{m.iri}: {m.failure or 'has no figure'}" for m in bad))
    unit = _one_unit(uniq, measure)
    if isinstance(unit, Refused):
        return unit
    disjoint = _disjointness([m.iri for m in uniq], ancestors, class_has_hierarchy)
    if disjoint is not None:
        return disjoint
    pairs: list[tuple[str, Decimal]] = []
    for m in uniq:
        try:
            pairs.append((m.iri, _rollup.to_decimal(m.value)))
        except ValueError as exc:
            return Refused("member_failed", f"{m.iri}: {exc}")
    return unit, count_before, count_after, pairs


def average(members: Sequence[Member], *, measure: Any, ancestors: Union[Mapping[str, frozenset[str]], None] = None,
            class_has_hierarchy: bool = False) -> Union[Averaged, Refused]:
    """Mean of one measure over a set of members, sum / count. The shared checks run first (`_prepared`)."""
    got = _prepared(members, measure, ancestors, class_has_hierarchy, "average")
    if isinstance(got, Refused):
        return got
    unit, count_before, count_after, pairs = got
    with decimal.localcontext() as ctx:
        ctx.prec = _PRECISION
        total = sum((v for _, v in pairs), Decimal(0))
        value = total / Decimal(count_after)
    return Averaged(value, unit, count_before, count_after, tuple(pairs),
                    f"Average {measure.label} over {count_after} members")


@dataclass(frozen=True)
class Summed:
    value: Decimal
    unit: Union[str, None]
    count_before: int
    count_after: int
    members: tuple[tuple[str, Decimal], ...]
    label: str
    additive_over: tuple[str, ...] = ()   # the measure's own list minus the dimension summed over


def sum_members(members: Sequence[Member], *, measure: Any, dimension: str,
                ancestors: Union[Mapping[str, frozenset[str]], None] = None,
                class_has_hierarchy: bool = False) -> Union[Summed, Refused]:
    """Total of one measure over a set of members. The shared checks run first (`_prepared`); a member with
    no figure refuses the set, it is never a zero. The total stays additive over the measure's other names."""
    got = _prepared(members, measure, ancestors, class_has_hierarchy, "sum")
    if isinstance(got, Refused):
        return got
    unit, count_before, count_after, pairs = got
    with decimal.localcontext() as ctx:
        ctx.prec = _PRECISION
        total = sum((v for _, v in pairs), Decimal(0))
    return Summed(total, unit, count_before, count_after, tuple(pairs),
                  f"Total {measure.label} over {count_after} members",
                  tuple(name for name in measure.additive_over if name != dimension))


# ---- rank and top_n -------------------------------------------------------------------------------

DIRECTIONS = ("ascending", "descending")


@dataclass(frozen=True)
class RankEntry:
    position: int       # shared on a tie: 1, 1, 3
    iri: str
    value: Decimal
    unit: Union[str, None]


@dataclass(frozen=True)
class Ranked:
    """An ordering of members by one measure. It has no unit and no total: a ranking adds no figure."""
    direction: str
    entries: tuple[RankEntry, ...]
    without_figure: tuple[tuple[str, str], ...]   # (identity, reason): listed apart, never 0, never dropped
    count_before: int
    count_after: int
    label: str


@dataclass(frozen=True)
class TopN:
    direction: str
    n: int
    entries: tuple[RankEntry, ...]
    ranked: int                                   # how many members had a figure
    count_after: int
    without_figure: tuple[tuple[str, str], ...]
    tied_beyond: int                              # members not shown with the value of the last one shown
    label: str


_UNDEFINED = "undefined:"


def _direction_refusal(direction: Any) -> Union[Refused, None]:
    """There is no default direction, and "worst" or "best" is not one (R-144)."""
    if direction is None or direction == "":
        return Refused("no_direction", f"a direction is required, one of {list(DIRECTIONS)}; there is no default")
    if direction not in DIRECTIONS:
        return Refused("bad_direction", f"direction {direction!r} is not one of {list(DIRECTIONS)}")
    return None


def _no_figure_text(k: int, count_after: int) -> str:
    return f"{k} of {count_after} {'has' if k == 1 else 'have'} no figure and {'is' if k == 1 else 'are'} not ranked"


def rank(members: Sequence[Member], *, measure: Any, direction: Any) -> Union[Ranked, Refused]:
    """The members ordered by one measure. The rules run in the order written; a member with no figure is
    listed apart and is never a zero."""
    refusal = _direction_refusal(direction)
    if refusal is not None:
        return refusal
    if not members:
        return Refused("empty", "no members to rank")
    nameless = _nameless(members)
    if nameless is not None:
        return nameless
    uniq = _deduped(members)
    if isinstance(uniq, Refused):
        return uniq
    # a failure that is not `undefined:` refuses the set; every one is named
    bad = [m for m in uniq if m.failure and not m.failure.startswith(_UNDEFINED)]
    if bad:
        return Refused("member_failed", "; ".join(f"{m.iri}: {m.failure}" for m in bad))
    figured = [m for m in uniq if m.value is not None and not m.failure]
    unit: Union[str, None] = None
    if figured:
        got = _one_unit(figured, measure)
        if isinstance(got, Refused):
            return got
        unit = got
    pairs: list[tuple[str, Decimal]] = []
    for m in figured:
        try:
            pairs.append((m.iri, _rollup.to_decimal(m.value)))
        except ValueError as exc:
            return Refused("member_failed", f"{m.iri}: {exc}")
    without = tuple(sorted(
        (m.iri, m.failure[len(_UNDEFINED):].strip() if m.failure else "has no figure")
        for m in uniq if m.value is None or m.failure))
    if not pairs:
        return Refused("no_figures", "no member has a figure: "
                                     + "; ".join(f"{iri}: {why}" for iri, why in without))
    descending = direction == "descending"
    pairs.sort(key=lambda p: (-p[1], p[0]) if descending else (p[1], p[0]))
    entries: list[RankEntry] = []
    for i, (iri, value) in enumerate(pairs):
        place = entries[-1].position if entries and entries[-1].value == value else i + 1
        entries.append(RankEntry(place, iri, value, unit))
    label = f"{measure.label}, {'highest' if descending else 'lowest'} first"
    if without:
        label += f"; {_no_figure_text(len(without), len(uniq))}"
    return Ranked(direction, tuple(entries), without, len(members), len(uniq), label)


def top_n(members: Sequence[Member], *, measure: Any, direction: Any, n: Any, max_n: Any) -> Union[TopN, Refused]:
    """The first `n` of `rank`, `n` up to the row's `max_n` (R-136, R-144, R-145). Never cut down to `max_n`,
    never an "all others" row."""
    refusal = _direction_refusal(direction)
    if refusal is not None:
        return refusal
    if max_n is None:
        return Refused("no_max_n", "the row declares no max_n, so top_n is not offered")
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        return Refused("bad_n", f"N must be a positive integer, got {n!r}")
    if n > max_n:
        return Refused("over_max_n", f"N is {n}, above the row's max_n of {max_n}")
    ranked = rank(members, measure=measure, direction=direction)
    if isinstance(ranked, Refused):
        return ranked
    shown = ranked.entries[:n]
    rest = ranked.entries[n:]
    tied = sum(1 for e in rest if e.value == shown[-1].value)
    label = f"{len(shown)} of {ranked.count_after} by {measure.label}, " \
            f"{'highest' if direction == 'descending' else 'lowest'} first"
    if tied:
        label += f"; {tied} not shown {'has' if tied == 1 else 'have'} the same value as the last"
    if ranked.without_figure:
        label += f"; {_no_figure_text(len(ranked.without_figure), ranked.count_after)}"
    return TopN(direction, n, shown, len(ranked.entries), ranked.count_after, ranked.without_figure, tied, label)


@dataclass(frozen=True)
class Counted:
    value: int
    unit: str
    count_before: int
    count_after: int
    members: tuple[str, ...]
    label: str
    additive_over: tuple[str, ...] = ()   # C3: a count is not itself additive over anything
    zero_members: tuple[str, ...] = ()    # follow-on members that contributed zero, stated


def count(members: Sequence[Member], *, label: str = "members") -> Union[Counted, Refused]:
    """The number of distinct members, by IRI (C1). The counts before and after deduplication are both
    stated (C2); the unit is `count` and the result is additive over nothing (C3). A member's figure is
    not read. The rules run in the order written."""
    # 1. dedupe by iri, keep the first; a count has no figure to disagree on
    seen: dict[str, Member] = {}
    for m in members:
        seen.setdefault(m.iri, m)
    count_before, uniq = len(members), list(seen.values())
    count_after = len(uniq)
    # 2. empty
    if not uniq:
        return Refused("empty", "no members to count")
    # 3. a failed member refuses the set; every one is named. A count over part of the set is never given.
    bad = [m for m in members if m.failure]
    if bad:
        return Refused("member_failed", "; ".join(f"{m.iri or '(no iri)'}: {m.failure}" for m in bad))
    # 4. a row with no member IRI is not a member (a remainder or summary row): refused, never dropped.
    #    `no_member_identity` is the name top_n uses for the same refusal (the max_n proposal, rule 2).
    nameless = [n for n, m in enumerate(members) if not m.iri]
    if nameless:
        return Refused(NO_MEMBER_IDENTITY, "; ".join(f"row {n} has no member IRI (a remainder or summary row)"
                                                     for n in nameless))
    removed = count_before - count_after
    stated = (f"{count_after} distinct {label} ({count_before} before {removed} duplicate"
              f"{'' if removed == 1 else 's'} removed)" if removed else f"{count_after} distinct {label}")
    return Counted(count_after, "count", count_before, count_after, tuple(m.iri for m in uniq), stated)


# ---- roll-up: offer time -----------------------------------------------------------------------------

def _roll_up_text(label: str) -> str:
    return f"{label} of the set, recomputed from its summed components"


def roll_up_offer(row: OutputRow, key: str, set_class: str) -> Union[Offer, NotOffered]:
    """`roll_up` is offered for a measure that declares `rolls_up`, over the dimension D of `set_class`,
    when every component is additive over D. It is never offered for a measure without `rolls_up`."""
    dim = member_dimension(row, set_class)
    if isinstance(dim, NotOffered):
        return dim
    measure = row.measures.get(key)  # type: ignore[union-attr]  # a dict, member_dimension checked
    if measure is None:
        return NotOffered(f"{row.output} declares no measure {key!r}")
    if measure.rolls_up is None:
        return NotOffered(f"{key} declares no rolls_up; it is summed or averaged, not rolled up")
    if dim not in rollup_dimensions(row, key):
        stuck = [target for _, target in measure.rolls_up.components
                 if dim not in row.measures[target].additive_over]  # type: ignore[index]
        return NotOffered(f"{key} cannot be rolled up over {dim}: its components {stuck} are not additive over {dim}")
    return Offer("roll_up", dim, _roll_up_text(measure.label))


# ---- roll-up: run time --------------------------------------------------------------------------------

@dataclass(frozen=True)
class EngineFormula:
    """A measure's own formula as an engine registers it (`ROLL_UP_FORMULAS`): plain data, so the engine
    imports nothing from here. `components` are the local names in the order `fn` takes them."""
    output: str
    key: str
    components: tuple[str, ...]
    fn: Callable
    text: str

    @staticmethod
    def from_plain(t: Sequence[Any]) -> "EngineFormula":
        output, key, components, fn, text = t
        return EngineFormula(output, key, tuple(components), fn, text)


def _engine_value(ef: EngineFormula, sums: Mapping[str, Decimal]) -> Decimal:
    return _rollup.to_decimal(ef.fn(*(sums[name] for name in ef.components)))


def _engine_working(ef: EngineFormula, sums: Mapping[str, Decimal], value: Decimal) -> str:
    def shown(m: "re.Match[str]") -> str:
        name = m.group(0)
        if name not in sums:
            return name
        d = format(sums[name], "f")
        return f"({d})" if d.startswith("-") else d
    return f"{ef.text} = {re.sub(r'[a-z][a-z0-9_]*', shown, ef.text)} = {format(value, 'f')}"


@dataclass(frozen=True)
class RollMember:
    iri: str
    rows: tuple[Mapping[str, Any], ...]
    units: Mapping[str, Union[str, None]]     # per component MEASURE key: the unit the member's figures carry
    failure: Union[str, None] = None


@dataclass(frozen=True)
class RolledUp:
    value: Union[Decimal, _rollup.Undefined]
    unit: Union[str, None]
    totals: tuple[tuple[str, Decimal], ...]
    members: tuple[tuple[str, Union[Decimal, _rollup.Undefined]], ...]
    working: str
    label: str
    count: int
    additive_over: tuple[str, ...] = ()   # a rolled-up figure is not itself additive over anything


def roll_up_set(members: Sequence[RollMember], *, measure: Any,
                ancestors: Union[Mapping[str, frozenset[str]], None] = None,
                class_has_hierarchy: bool = False,
                component_units: Union[Mapping[str, Union[str, None]], None] = None,
                engine_formula: Union[EngineFormula, None] = None,
                output: Union[str, None] = None, key: Union[str, None] = None) -> Union[RolledUp, Refused]:
    """The figure of a set: the measure's formula over the SUMS of its components across every member's rows.
    Each member's own figure is the same formula over that member's rows. The rules run in the order written.
    `component_units` (component measure key -> declared unit) is optional: given, each component is checked
    against its declaration as `average` checks a measure; absent, the members' units must still agree.
    A measure that declares `engine_formula` needs the engine's registered formula, and `output` and `key`
    (the row and the measure it is declared on, which the Measure itself does not carry) to match it against:
    the sums are taken first, then that function is applied, so a clamp is never a sum of per-member clamps."""
    spec = measure.rolls_up
    if spec.engine:
        names = tuple(local for local, _ in spec.components)
        if engine_formula is None:
            raise ValueError(f"{output} {key!r} declares engine_formula and no engine formula was passed")
        if (engine_formula.output, engine_formula.key, engine_formula.components) != (output, key, names):
            raise ValueError(f"engine formula for {engine_formula.output} {engine_formula.key!r} "
                             f"{list(engine_formula.components)} does not match the declared row {output} {key!r} "
                             f"{list(names)}")
    elif engine_formula is not None:
        raise ValueError(f"{measure.label!r} declares a formula, not engine_formula; an engine formula "
                         f"was passed and would be ignored")
    # a. empty
    if not members:
        return Refused("empty", "no members to roll up")
    # a'. a member listed twice would have its rows counted twice
    names = [m.iri for m in members]
    for iri in dict.fromkeys(names):
        if names.count(iri) > 1:
            return Refused("dedupe", f"{iri} appears more than once; its rows would be counted twice")
    # b. a failed member refuses the set; every one is named
    bad = [m for m in members if m.failure]
    if bad:
        return Refused("member_failed", "; ".join(f"{m.iri}: {m.failure}" for m in bad))
    # c. overlap and disjointness: exactly average's rule
    disjoint = _disjointness(names, ancestors, class_has_hierarchy)
    if disjoint is not None:
        return disjoint
    # d. a member with no rows, or a component missing or None: not a zero
    for m in members:
        if not m.rows:
            return Refused("component_missing", f"{m.iri} has no rows")
        for local, key in spec.components:
            for i, row in enumerate(m.rows):
                if key not in row or row[key] is None:
                    return Refused("component_missing", f"{m.iri}: row {i} has no value for component {local!r} "
                                                        f"(measure {key!r}); a missing component is not a zero")
    # e. units, per component
    literal: dict[str, Union[str, None]] = {}
    for local, key in spec.components:
        seen = [m.units.get(key) for m in members]
        if any(u == "contract" for u in seen):
            return Refused("unit", f"a member's unit for {key} is the unresolved word 'contract', not a literal")
        distinct = set(seen)
        if len(distinct) > 1:
            return Refused("unit", f"members carry different units for {key} {sorted(map(repr, distinct))}")
        unit = seen[0]
        if component_units is not None and key in component_units:
            declared_component = component_units[key]
            if declared_component == "contract":
                if unit is None:
                    return Refused("unit_declared", f"{key} answers in the contract's currency and the members "
                                                    f"carry no unit")
            elif unit != declared_component:
                return Refused("unit_declared", f"members carry {unit!r} for {key}; it declares {declared_component!r}")
        literal[local] = unit
    declared = measure.unit
    if spec.engine:
        # No grammar to compute a unit from. Every registered engine formula is a clamped difference, so
        # its components carry one literal unit and the figure is in it; a literal declared unit must be
        # that unit, and `contract` resolves to it. A formula of another shape changes this rule.
        lits = set(literal.values())
        if len(lits) != 1 or None in lits:
            return Refused("unit_declared", f"an engine formula's components carry one literal unit; they carry "
                                            f"{sorted(map(repr, lits))}")
        unit_out = next(iter(lits))
        if declared != "contract" and unit_out != declared:
            return Refused("unit_declared", f"the components carry {unit_out!r}; the measure declares {declared!r}")
    else:
        try:
            computed = _rollup.result_unit(spec, literal)
        except ValueError as exc:
            return Refused("unit_declared", str(exc))
    if spec.engine:
        pass                                  # unit_out is set above
    elif declared == "contract":
        if len(computed) != 1 or next(iter(computed.values())) != 1:
            return Refused("unit_declared", f"the measure answers in the contract's currency; its formula "
                                            f"computes {_rollup._fmt(computed)}")
        unit_out: Union[str, None] = next(iter(computed))
    elif computed != _rollup._unit_of(declared):
        return Refused("unit_declared", f"the formula computes {_rollup._fmt(computed)}; the measure declares {declared!r}")
    else:
        unit_out = declared
    # f. compute
    try:
        all_rows = [row for m in members for row in m.rows]
        sums = _rollup.component_sums(spec, all_rows)
        if spec.engine:
            value = _engine_value(engine_formula, sums)
            figures = tuple((m.iri, _engine_value(engine_formula, _rollup.component_sums(spec, m.rows)))
                            for m in members)
        else:
            value = _rollup.evaluate(spec, sums)
            figures = tuple((m.iri, _rollup.roll_up(spec, m.rows)) for m in members)
    except ValueError as exc:
        return Refused("component_missing", str(exc))
    totals = tuple((local, sums[local]) for local, _ in spec.components)
    text = _engine_working(engine_formula, sums, value) if spec.engine else _rollup.working(spec, sums, value)
    return RolledUp(value, unit_out, totals, figures, text,
                    _roll_up_text(measure.label), len(members))


FUNCTIONS: dict[str, Callable] = {"sum": sum_members, "average": average, "count": count, "rank": rank,
                                  "top_n": top_n}
