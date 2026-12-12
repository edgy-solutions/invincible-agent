"""OUTPUT ROWS: what each output class declares about itself, one file per class.

A row is `policy/outputs/<class local name>.yaml`. It says what one record of the output is (its
grain), which dimensions identify a record, whether it is dated (its period), and which numeric
fields are measures, with their unit and the dimensions a measure may be summed over. The terms
are the dataset contract's new form (`dataset_contracts.py`): a `label` and a `refers_to`.

    output: "http://invincible-agent/fin#BurnRateSeries"   # absolute http(s) URI
    grain: [period]                                          # names, or the string `dataset`
    dimensions: {}                                           # {name: {label, refers_to}}
    period: {label: "Period", refers_to: {class: "..."}, calendar: dataset}   # or `none`
    measures:                                                # {key: {label, unit?, additive_over?, rolls_up?}}, or `per_row`
      burn: {label: "Burn", unit: contract, additive_over: [period]}
      bcwp: {label: "Earned value", unit: contract, additive_over: [period]}
      acwp: {label: "Actual cost", unit: contract, additive_over: [period]}
      cpi: {label: "CPI", rolls_up: {components: {bcwp: bcwp, acwp: acwp}, formula: "bcwp / acwp",
                                     undefined_when: "acwp == 0"}}

`unit: contract` is a money measure in the dataset's currency, which the dataset's contract declares.
It is refused on the row of a verb that answers in no money, and the seed's own grid
(`FundingStatusGrid`) states the literal `"USD"`. Engine-fin's boot check (`output_rows_check`) holds
its rows to this.

A ratio does not sum: `rolls_up` says how a SET's figure comes from its additive components (see
`rollup.py`), and is declared INSTEAD of `additive_over`. Its components are sibling measures of this
row, each itself additive over some dimensions; `rollup_dimensions` gives the dimensions the ratio may
be rolled up over (the intersection of the components').

`subject` is a reserved name (the architect's ruling of 2026-12-08, on flag 1 of the reducer test
list). A measure's `additive_over` may list it, meaning "summable across the subjects the answer was
asked about": when a for-each stacks one answer per subject, and no grain dimension of the row
refers to the set's class, the member dimension is `subject`, matched by class like any other entry.
It is never in the grain, and no dimension may be named `subject`. A dataset grain still takes no
`additive_over` at all.

`max_n` (optional; the same ruling's order) is the largest N that `top_n` may show from this row. A
row that does not declare it gets no `top_n`. It is a positive integer, on a row that has measures.

`empty_when` (optional; the architect's ruling of 2026-12-09, option B) lists the refusal reasons of
this row's verb that mean "this member has no rows": a reduction over follow-on results counts such
a member as contributing zero and states it, instead of refusing the whole set. Any other refusal
still refuses the reduction. A reason that disguises withholding (one answer for "unknown" and
"hidden") must never be listed here: it would count a hidden member as zero.

`empty_text`, `not_found_when` and `not_found_text` (optional; the architect's ruling of 2026-12-10)
let the row declare the wording, so the generic reduction never names an engine reason code.
`empty_text` (only with `empty_when`) is the sentence that states a zero member; `not_found_when`
lists the refusal reasons that mean "not found among the parts you can read" (the same word-list rules
as `empty_when`, no overlap with it), and `not_found_text` (required with it, allowed only then) is
the one sentence that refuses the count for all of them. Each text holds `{part}` exactly once and no
other brace; `{part}` is the member's identifier.

Every lane's rows go through this one loader. A row that breaks a rule raises ValueError naming the
file, the key and the entry; nothing is repaired or defaulted silently. Whether a registered verb
HAS a row is not decided here: rows land lane by lane, and each lane asserts its own verbs.

`refers_to` is parsed by `dataset_contracts.parse_refers_to` (`{class: <URI>}` or `attribute`).
This loader adds the word `value`, which an output row may use and a contract dimension may not.

Imports as `utils.output_rows` at `/app/utils/` in the flattened image and as
`agent_fleet.utils.output_rows` in the repo, so the sibling import is relative.
"""
from __future__ import annotations

import dataclasses
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Union

import yaml

from . import dataset_contracts as _contracts
from . import rollup as _rollup

_DIR_ENV = "OUTPUT_ROWS_DIR"
_URI = re.compile(r"https?://\S+")
_CALENDAR_ID = re.compile(r"[a-z][a-z0-9_]*")
_TOP_KEYS = frozenset({"output", "grain", "dimensions", "period", "measures"})
_OPTIONAL_TOP_KEYS = frozenset({"max_n", "empty_when", "empty_text", "not_found_when", "not_found_text"})
DATASET = "dataset"
SUBJECT = "subject"
NONE = "none"
PER_ROW = "per_row"
PERIOD = "period"


@dataclass(frozen=True)
class Dimension:
    label: str
    refers_to: tuple[str, str]          # ("class", URI), ("attribute", ""), or ("value", "")


@dataclass(frozen=True)
class Period:
    label: str
    refers_to: tuple[str, str]
    calendar: str                       # `dataset`, or a literal calendar id compared exactly


@dataclass(frozen=True)
class Measure:
    label: str
    unit: Union[str, None] = None       # absent = dimensionless
    additive_over: tuple[str, ...] = ()
    rolls_up: Union[_rollup.RollUp, None] = None


@dataclass(frozen=True)
class OutputRow:
    output: str
    grain: Union[str, tuple[str, ...]]  # the string `dataset`, or dimension names and `period`
    dimensions: dict[str, Dimension] = field(default_factory=dict)
    period: Union[Period, None] = None  # None = the output is not dated
    measures: Union[str, dict[str, Measure]] = field(default_factory=dict)  # `per_row`, or a mapping
    source: str = ""                    # the file name, for messages
    max_n: Union[int, None] = None      # None = not declared, so no `top_n`
    empty_when: tuple[str, ...] = ()    # refusal reasons of this row's verb that mean "no rows"
    empty_text: Union[str, None] = None  # the sentence that states a zero member; has {part}
    not_found_when: tuple[str, ...] = ()  # refusal reasons that mean "not found among those you can read"
    not_found_text: Union[str, None] = None  # the one refusal sentence for them; has {part}


def _default_dir() -> Path:
    """`<repo>/policy/outputs`, found by walking up rather than counting levels: in the flattened
    image this file is `/app/utils/output_rows.py`, whose parents are `/app/utils`, `/app`, `/`."""
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / "policy" / "outputs"
        if candidate.is_dir():
            return candidate
    return Path("/app/policy/outputs")


def output_rows_dir() -> Path:
    """`OUTPUT_ROWS_DIR` read at CALL time; unset is the image's rows. Set and naming a missing
    directory raises ValueError: a deployment that declared its rows is never served the seed's."""
    raw = os.getenv(_DIR_ENV)
    if not raw:
        return _default_dir()
    delivered = Path(raw)
    if not delivered.is_dir():
        raise ValueError(f"{_DIR_ENV}={delivered} is not a directory")
    return delivered


def _bad(source: str, key: str, entry: Any, why: str) -> ValueError:
    return ValueError(f"{source}: {key} {entry!r}: {why}")


def _refers_to(value: Any, source: str, key: str, entry: Any) -> tuple[str, str]:
    if value == "value":
        return ("value", "")
    return _contracts.parse_refers_to(value, f"{source}: {key} {entry!r}")


def _label(value: Any, source: str, key: str, entry: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _bad(source, key, entry, f"label {value!r} is not a non-empty string")
    return value.strip()


def _only(block: Any, allowed: set[str], required: set[str], source: str, key: str, entry: Any) -> None:
    if not isinstance(block, dict):
        raise _bad(source, key, entry, "is not a mapping")
    extra = sorted(str(k) for k in set(block) - allowed)
    if extra:
        raise _bad(source, key, entry, f"carries {extra}; it holds {sorted(allowed)} only")
    missing = sorted(required - set(block))
    if missing:
        raise _bad(source, key, entry, f"declares no {missing}")


def _parse_period(raw: Any, source: str) -> Union[Period, None]:
    if raw == NONE:
        return None
    _only(raw, {"label", "refers_to", "calendar"}, {"label", "refers_to", "calendar"}, source, "period", "period")
    calendar = raw["calendar"]
    if not isinstance(calendar, str) or not calendar:
        raise _bad(source, "period", "calendar", f"{calendar!r} is not a non-empty string")
    if calendar != DATASET and _CALENDAR_ID.fullmatch(calendar) is None:
        raise _bad(source, "period", "calendar",
                   f"{calendar!r} is neither `dataset` nor a calendar id matching ^[a-z][a-z0-9_]*$")
    return Period(_label(raw["label"], source, "period", "period"),
                  _refers_to(raw["refers_to"], source, "period", "period"), calendar)


def _parse_dimensions(raw: Any, source: str) -> dict[str, Dimension]:
    if not isinstance(raw, dict):
        raise _bad(source, "dimensions", "dimensions", "is not a mapping")
    out: dict[str, Dimension] = {}
    for name, entry in raw.items():
        if not isinstance(name, str) or not name:
            raise _bad(source, "dimensions", name, "the name is not a non-empty string")
        if name == SUBJECT:
            raise _bad(source, "dimensions", name, "`subject` is reserved for the subjects of a for-each; "
                                                   "name the dimension for what it is")
        _only(entry, {"label", "refers_to"}, {"label", "refers_to"}, source, "dimensions", name)
        out[name] = Dimension(_label(entry["label"], source, "dimensions", name),
                              _refers_to(entry["refers_to"], source, "dimensions", name))
    return out


def _parse_grain(raw: Any, dimensions: dict[str, Dimension], period: Union[Period, None],
                 source: str) -> Union[str, tuple[str, ...]]:
    if raw == DATASET:
        if dimensions:
            raise _bad(source, "grain", DATASET, f"a dataset grain declares no dimensions; it declares "
                                                 f"{sorted(dimensions)}")
        return DATASET
    if not isinstance(raw, list):
        raise _bad(source, "grain", raw, "is neither `dataset` nor a list of names")
    seen: list[str] = []
    for name in raw:
        if name == PERIOD:
            if period is None:
                raise _bad(source, "grain", name, "names `period`, and the row declares `period: none`")
        elif name not in dimensions:
            raise _bad(source, "grain", name, f"is not a declared dimension; declared {sorted(dimensions)}")
        seen.append(name)
    return tuple(seen)


def _parse_measures(raw: Any, grain: Union[str, tuple[str, ...]], source: str) -> Union[str, dict[str, Measure]]:
    if raw == PER_ROW:
        if grain == ():
            raise _bad(source, "measures", PER_ROW, "a one-record output (`grain: []`) has no rows to hold per-row measures")
        return PER_ROW
    if not isinstance(raw, dict):
        raise _bad(source, "measures", raw, "is neither `per_row` nor a mapping")
    first: dict[str, Measure] = {}
    for key, entry in raw.items():
        if not isinstance(key, str) or not key:
            raise _bad(source, "measures", key, "the key is not a non-empty string")
        _only(entry, {"label", "unit", "additive_over", "rolls_up"}, {"label"}, source, "measures", key)
        unit = entry.get("unit")
        if "unit" in entry and (not isinstance(unit, str) or not unit.strip()):
            raise _bad(source, "measures", key, f"unit {unit!r} is not a non-empty string; absent means dimensionless")
        over = entry.get("additive_over", [])
        if not isinstance(over, list) or not all(isinstance(o, str) for o in over):
            raise _bad(source, "measures", key, f"additive_over {over!r} is not a list of names")
        if over and grain == DATASET:
            raise _bad(source, "measures", key, "additive_over is not empty and the grain is `dataset`")
        for name in over:
            if name not in grain and name != SUBJECT:
                raise _bad(source, "measures", key, f"additive_over {name!r} is not in the grain {list(grain)}")
        if over and "rolls_up" in entry:
            raise _bad(source, "measures", key, "declares both additive_over and rolls_up; it is one or the other")
        label = _label(entry["label"], source, "measures", key)
        for earlier, seen in first.items():
            if seen.label == label:
                raise _bad(source, "measures", key,
                           f"label {label!r} is also the label of measure {earlier!r}; a label picks out one measure")
        first[key] = Measure(label, unit, tuple(over))
    out: dict[str, Measure] = {}
    for key, entry in raw.items():          # second pass: every measure is known, so a component can be resolved
        if "rolls_up" not in entry:
            out[key] = first[key]
            continue
        declared = entry["rolls_up"]
        comps = declared.get("components") if isinstance(declared, dict) else None
        units: dict[str, Union[str, None]] = {}
        for local, target in (comps.items() if isinstance(comps, dict) else ()):
            if not isinstance(target, str):
                continue                    # the roll-up parser names a component that is not a measure key
            if target == key:
                raise _bad(source, "measures", key, f"component {local!r} names the measure itself")
            if target not in first:
                raise _bad(source, "measures", key,
                           f"component {local!r} names {target!r}, which is not a measure of this row {sorted(first)}")
            if "rolls_up" in raw[target]:
                raise _bad(source, "measures", key,
                           f"component {local!r} names {target!r}, which itself declares rolls_up; a component is additive")
            if not first[target].additive_over:
                raise _bad(source, "measures", key,
                           f"component {local!r} names {target!r}, which is not additive: every component is "
                           f"itself declared additive_over some dimension")
            units[local] = first[target].unit
        try:
            parsed = _rollup.parse_rollup(declared, components_units=units, declared_unit=first[key].unit)
        except ValueError as exc:
            raise _bad(source, "measures", key, str(exc)) from None
        out[key] = dataclasses.replace(first[key], rolls_up=parsed)
    return out


def rollup_dimensions(row: OutputRow, key: str) -> tuple[str, ...]:
    """The grain names over which measure `key` may be rolled up: the intersection of its components'
    `additive_over`, in grain order. `()` for a measure with no `rolls_up`."""
    if not isinstance(row.measures, dict) or key not in row.measures:
        return ()
    spec = row.measures[key].rolls_up
    if spec is None or not isinstance(row.grain, tuple):
        return ()
    overs = [set(row.measures[target].additive_over) for _, target in spec.components]
    names = list(row.grain) + [SUBJECT]  # `subject` is never in the grain; it comes last
    return tuple(name for name in names if all(name in over for over in overs))


def _parse(raw: Any, source: str) -> OutputRow:
    if not isinstance(raw, dict):
        raise _bad(source, "row", "row", "is not a mapping")
    unknown = sorted(str(k) for k in set(raw) - _TOP_KEYS - _OPTIONAL_TOP_KEYS)
    if unknown:
        raise _bad(source, "row", unknown, f"unknown top-level key; a row holds {sorted(_TOP_KEYS)} "
                                           f"and optionally {sorted(_OPTIONAL_TOP_KEYS)} only")
    missing = sorted(_TOP_KEYS - set(raw))
    if missing:
        raise _bad(source, "row", missing, "missing top-level key")
    output = raw["output"]
    if not isinstance(output, str) or _URI.fullmatch(output) is None:
        raise _bad(source, "output", output, "is not an absolute http:// or https:// URI with no whitespace")
    period = _parse_period(raw["period"], source)
    dimensions = _parse_dimensions(raw["dimensions"], source)
    grain = _parse_grain(raw["grain"], dimensions, period, source)
    if grain == () and period is not None:
        raise _bad(source, "period", "period", "a one-record output (`grain: []`) is not dated; declare `period: none`")
    measures = _parse_measures(raw["measures"], grain, source)
    max_n = raw.get("max_n")
    if "max_n" in raw:
        if isinstance(max_n, bool) or not isinstance(max_n, int) or max_n < 1:
            raise _bad(source, "max_n", max_n, "is not a positive integer")
        if not measures:
            raise _bad(source, "max_n", max_n, "the row declares no measures, so there is nothing to rank")
    classes = [n for n in (grain if isinstance(grain, tuple) else ())
               if n != PERIOD and n in dimensions and dimensions[n].refers_to[0] == "class"]

    def _words(key: str) -> tuple[str, ...]:
        listed = raw[key]
        if not isinstance(listed, list) or not listed:
            raise _bad(source, key, listed, "is not a non-empty list of refusal reasons")
        for entry in listed:
            if not isinstance(entry, str) or not entry or any(c.isspace() for c in entry):
                raise _bad(source, key, entry, "is not a refusal reason (a non-empty word)")
        for entry in listed:
            if listed.count(entry) > 1:
                raise _bad(source, key, entry, "is listed twice")
        if len(classes) != 1:
            raise _bad(source, key, listed, "the row does not have exactly one class-valued "
                                            "grain dimension, so it has no members to be empty of")
        return tuple(listed)

    def _text(key: str) -> str:
        text = raw[key]
        if not isinstance(text, str) or text.count("{part}") != 1 \
                or "{" in text.replace("{part}", "") or "}" in text.replace("{part}", ""):
            raise _bad(source, key, text, "is not a sentence holding {part} exactly once and no other brace")
        return text

    empty_when: tuple[str, ...] = _words("empty_when") if "empty_when" in raw else ()
    empty_text = _text("empty_text") if "empty_text" in raw else None
    if empty_text is not None and not empty_when:
        raise _bad(source, "empty_text", empty_text, "the row declares no empty_when")
    not_found_when: tuple[str, ...] = _words("not_found_when") if "not_found_when" in raw else ()
    not_found_text = _text("not_found_text") if "not_found_text" in raw else None
    if not_found_when and not_found_text is None:
        raise _bad(source, "not_found_when", list(not_found_when), "the row declares no not_found_text")
    if not_found_text is not None and not not_found_when:
        raise _bad(source, "not_found_text", not_found_text, "the row declares no not_found_when")
    if set(not_found_when) & set(empty_when):
        raise _bad(source, "not_found_when", list(not_found_when), "overlaps empty_when")
    return OutputRow(output, grain, dimensions, period, measures, source, max_n, empty_when,
                     empty_text, not_found_when, not_found_text)


def load_output_rows(directory: Union[Path, str, None] = None) -> dict[str, OutputRow]:
    """Every `*.yaml` in `directory` (default: `output_rows_dir()`), keyed by output URI.
    ValueError names the file, the key and the entry; two files for one output are refused."""
    root = Path(directory) if directory is not None else output_rows_dir()
    if not root.is_dir():
        raise ValueError(f"{root} is not a directory")
    rows: dict[str, OutputRow] = {}
    for path in sorted(root.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ValueError(f"{path.name}: not readable YAML: {exc}") from None
        row = _parse(raw, path.name)
        if row.output in rows:
            raise _bad(path.name, "output", row.output, f"already declared by {rows[row.output].source}")
        rows[row.output] = row
    for row in rows.values():  # after every duplicate is seen: two files for one output cannot both be named for it
        local = row.output.split("#", 1)[1] if "#" in row.output else ""
        if row.source != f"{local}.yaml":
            raise _bad(row.source, "output", row.output, f"the file must be named `<local name after #>.yaml`, "
                                                         f"here `{local}.yaml`")
    return rows
