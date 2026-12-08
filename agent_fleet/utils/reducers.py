"""REDUCERS: the declared reducers that fold a set of members' figures into one (aggregation page, section 2).

A reducer is one function in code (`FUNCTIONS`) and one declaration row, `policy/reducers/<name>.yaml`.
The loader refuses a row that names no function, and refuses a function that has no row. Only `average`
is built so far; the other five reducers extend the vocabularies below when they land.

Pure: no network call, no model call, no engine import. Imports as `utils.reducers` at `/app/utils/` in
the flattened image and as `agent_fleet.utils.reducers` in the repo, so the sibling imports are relative.
"""
from __future__ import annotations

import decimal
import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, Union

import yaml

from . import rollup as _rollup
from .output_rows import SUBJECT, OutputRow

_DIR_ENV = "REDUCERS_DIR"
_PRECISION = 34  # the same precision as `rollup._CTX`

_KEYS = frozenset({"name", "function", "operands", "applies_when", "result_unit", "result_additive_over"})
# Closed vocabularies. The other five reducers extend each of these when they land.
_OPERANDS = frozenset({"one_measure_over_a_set"})
_APPLIES_WHEN = frozenset({"sum_applies"})
_RESULT_UNIT = frozenset({"measure"})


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
        if not isinstance(raw["result_additive_over"], list):
            raise _refuse(src, "result_additive_over is not a list")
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
        parts = " / ".join(target for _, target in measure.rolls_up.components)
        return NotOffered(f"{key} rolls up from its components ({parts}); it is never averaged")
    dim = sum_applies(row, key, set_class)
    if isinstance(dim, NotOffered):
        return dim
    return Offer("average", dim, f"Average {measure.label} per member of the set")  # type: ignore[union-attr]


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


def average(members: Sequence[Member], *, measure: Any, ancestors: Union[Mapping[str, frozenset[str]], None] = None,
            class_has_hierarchy: bool = False) -> Union[Averaged, Refused]:
    """Mean of one measure over a set of members, sum / count. The rules run in the order written."""
    # 1. dedupe by iri, keep the first
    seen: dict[str, Member] = {}
    for m in members:
        first = seen.get(m.iri)
        if first is None:
            seen[m.iri] = m
        elif (first.value, first.unit, first.failure) != (m.value, m.unit, m.failure):
            return Refused("dedupe", f"{m.iri} appears twice with different figures, units or failures")
    count_before, uniq = len(members), list(seen.values())
    count_after = len(uniq)
    # 2. empty
    if not uniq:
        return Refused("empty", "no members to average")
    # 3. a failed member refuses the set; every one is named
    bad = [m for m in uniq if m.failure or m.value is None]
    if bad:
        return Refused("member_failed", "; ".join(f"{m.iri}: {m.failure or 'has no figure'}" for m in bad))
    # 4. units: one literal, exactly; "contract" is not a literal (flag 3)
    if any(m.unit == "contract" for m in uniq):
        return Refused("unit", "a member's unit is the unresolved word 'contract', not a literal")
    units = {m.unit for m in uniq}
    if len(units) > 1:
        return Refused("unit", f"members carry different units {sorted(map(repr, units))}")
    unit = uniq[0].unit
    # 5. the declared unit
    declared = measure.unit
    if declared == "contract":  # a money measure: the members must carry its currency, some one literal
        if unit is None:
            return Refused("unit_declared", "the measure answers in the contract's currency and the members "
                                            "carry no unit")
    elif unit != declared:  # a literal, or None (dimensionless): the members match it exactly
        return Refused("unit_declared", f"members carry {unit!r}; the measure declares {declared!r}")
    # 6. the hierarchy
    if class_has_hierarchy and ancestors is None:
        return Refused("hierarchy", "the hierarchy could not be read; not assumed disjoint")
    # 7. overlap
    if ancestors is not None:
        for m in uniq:
            above = ancestors.get(m.iri, frozenset())
            for other in uniq:
                if other.iri != m.iri and other.iri in above:
                    return Refused("overlap", f"{m.iri} is a descendant of {other.iri}; its figure would be counted twice")
    # 8. compute: the one conversion, then sum / count
    pairs: list[tuple[str, Decimal]] = []
    for m in uniq:
        try:
            pairs.append((m.iri, _rollup.to_decimal(m.value)))
        except ValueError as exc:
            return Refused("member_failed", f"{m.iri}: {exc}")
    with decimal.localcontext() as ctx:
        ctx.prec = _PRECISION
        total = sum((v for _, v in pairs), Decimal(0))
        value = total / Decimal(count_after)
    return Averaged(value, unit, count_before, count_after, tuple(pairs),
                    f"Average {measure.label} over {count_after} members")


FUNCTIONS: dict[str, Callable] = {"average": average}
