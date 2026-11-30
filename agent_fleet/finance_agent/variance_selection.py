"""The variance selection a program DECLARES for engine-fin.

The engine ranks variance candidates and never chooses. Which candidates a program reviews is the
program's own declaration, one file per program, and `FIN_VARIANCE_SELECTION_OVERLAY_DIRS` points at
the directory (os.pathsep-separated). With nothing declared no program has a selection and a read
that needs one refuses `selection_not_declared`: there is no local default.

File shape (`*.yaml`, any number per directory): one row, one program.

    program_id: <string>
    form: standard | count | named | threshold
    level: <contract column>      # optional; not allowed with `standard`
    count: <int >= 1>             # `count` only, required there; a bool is not an int
    elements: [[<name>, ...]]     # `named` only, required, non-empty: each path from the first
                                  # hierarchy column down to the level, no duplicates
    thresholds:                   # `threshold` only, required, non-empty
      <category>: {amount: "50000", percent: "10", rule: both | either}

`standard` carries no other key: it is the standard's own selection, `STANDARD_COUNT` candidates in
total at the control account, and the number and the level are the standard's, held here once.
A threshold holds `amount`, `percent` or both: each a decimal STRING (a YAML number is refused,
never a float), finite, above zero and within `MAX_DIGITS` places either side of the point; `rule`
is required when both are given and refused when one is.
A key the form does not allow is refused naming the key and the form, and a key given twice is
refused (YAML itself keeps the last one, silently).

COMPOSITION, as the fiscal calendar's: a row for a program in a later directory replaces the
earlier one WHOLE; one `program_id` twice in ONE directory is refused naming both files; every
failure raises `VarianceSelectionError` naming the file, so the engine does not boot half a
declaration. A directory that does not exist is an empty one (the overlay is optional) and is logged.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Optional

import yaml

log = logging.getLogger("engine_fin.variance_selection")

_ENV = "FIN_VARIANCE_SELECTION_OVERLAY_DIRS"
KIND = "fin_variance_selection"

#: The standard's selection: this many candidates in total, at the control account. The ONE place
#: the number and the level word are written; every answer reads them from here.
STANDARD_COUNT = 15
STANDARD_LEVEL_WORDS = "the control account"

#: A bound's digits either side of the point. A longer one is a slip, and would be served in full.
MAX_DIGITS = 30

FORMS = ("standard", "count", "named", "threshold")
RULES = ("both", "either")
_FORM_KEYS = {
    "standard": frozenset({"program_id", "form"}),
    "count": frozenset({"program_id", "form", "level", "count"}),
    "named": frozenset({"program_id", "form", "level", "elements"}),
    "threshold": frozenset({"program_id", "form", "level", "thresholds"}),
}
_ALL_KEYS = frozenset().union(*_FORM_KEYS.values())
_BOUND_KEYS = frozenset({"amount", "percent", "rule"})


class VarianceSelectionError(ValueError):
    """A declared variance selection is invalid. Always names the file."""


@dataclass(frozen=True)
class Category:
    """One kind of variance a candidate is ranked in. `measure` and `range` tell the pure module
    how to compute it (cv: earned less actual; sv: earned less planned; vac: budget less estimate)."""
    id: str
    label: str
    measure: str
    range: str


#: The standard's categories, in their display order. The ONE place their ids are written.
CATEGORIES: tuple[Category, ...] = (
    Category("cv_current", "CV, current period", "cv", "current"),
    Category("cv_cumulative", "CV, cumulative", "cv", "cumulative"),
    Category("sv_current", "SV, current period", "sv", "current"),
    Category("sv_cumulative", "SV, cumulative", "sv", "cumulative"),
    Category("vac", "VAC", "vac", "completion"),
)
CATEGORY_IDS = tuple(c.id for c in CATEGORIES)


@dataclass(frozen=True)
class Bound:
    amount: Optional[Decimal]
    percent: Optional[Decimal]
    rule: Optional[str]


@dataclass(frozen=True)
class VarianceSelection:
    program_id: str
    form: str
    level: Optional[str]
    count: Optional[int]
    elements: tuple[tuple[str, ...], ...]
    thresholds: tuple[tuple[str, Bound], ...]
    source: str

    @property
    def categories(self) -> tuple[Category, ...]:
        """The categories the selection ranks, in the standard's order: all five, or for a
        threshold the declared keys."""
        if self.form != "threshold":
            return CATEGORIES
        declared = {k for k, _ in self.thresholds}
        return tuple(c for c in CATEGORIES if c.id in declared)

    @property
    def standard_count(self) -> Optional[int]:
        """The count the declaration states: the standard's for `standard`, the row's for `count`."""
        return STANDARD_COUNT if self.form == "standard" else self.count


def _decimal(f: Path, where: str, v: Any) -> Decimal:
    if not isinstance(v, str) or v != v.strip() or "_" in v:
        raise VarianceSelectionError(
            f"{f.name}: {where} must be a decimal STRING (a YAML number is refused), got {type(v).__name__}")
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise VarianceSelectionError(f"{f.name}: {where} is not a decimal string") from None
    if not d.is_finite() or d <= 0:
        raise VarianceSelectionError(f"{f.name}: {where} must be finite and above zero")
    if d.adjusted() >= MAX_DIGITS or d.as_tuple().exponent < -MAX_DIGITS:
        raise VarianceSelectionError(f"{f.name}: {where} holds more than {MAX_DIGITS} digits on one side of the point")
    return d


class _OnceLoader(yaml.SafeLoader):
    """`SafeLoader` that refuses a key given twice in one mapping."""

    def construct_mapping(self, node, deep=False):
        keys = [(k.tag, k.value) for k, _ in node.value if isinstance(k, yaml.ScalarNode)]
        for k in keys:
            if keys.count(k) > 1:
                raise yaml.constructor.ConstructorError(None, None, f"the key {k[1]!r} is given twice", node.start_mark)
        return super().construct_mapping(node, deep)


def _parse(f: Path) -> VarianceSelection:
    try:
        raw = yaml.load(f.read_text(encoding="utf-8"), Loader=_OnceLoader)  # a SafeLoader
    except UnicodeDecodeError as e:
        raise VarianceSelectionError(f"{f.name}: not UTF-8 text") from e
    except yaml.constructor.ConstructorError as e:
        raise VarianceSelectionError(f"{f.name}: not valid YAML ({e.problem})") from e
    except yaml.YAMLError as e:
        raise VarianceSelectionError(f"{f.name}: not valid YAML ({type(e).__name__})") from e
    if not isinstance(raw, dict):
        raise VarianceSelectionError(f"{f.name}: the file must be a mapping (one row, one program)")
    unknown = sorted(set(raw) - _ALL_KEYS, key=str)
    if unknown:
        raise VarianceSelectionError(f"{f.name}: unknown key(s) {unknown}; the keys are {sorted(_ALL_KEYS)}")
    for key in ("program_id", "form"):
        if key not in raw:
            raise VarianceSelectionError(f"{f.name}: missing required key `{key}`")
    pid, form = raw["program_id"], raw["form"]
    if not isinstance(pid, str) or not pid.strip():
        raise VarianceSelectionError(f"{f.name}: `program_id` must be a non-empty string")
    if not isinstance(form, str) or form not in FORMS:
        raise VarianceSelectionError(f"{f.name}: `form` must be one of {list(FORMS)}, got {form!r}")
    stray = sorted(set(raw) - _FORM_KEYS[form], key=str)
    if stray:
        raise VarianceSelectionError(
            f"{f.name}: `{stray[0]}` is not allowed with form {form!r}; that form takes "
            f"{sorted(_FORM_KEYS[form] - {'program_id', 'form'})}")
    level = raw.get("level")
    if "level" in raw and (not isinstance(level, str) or not level.strip()):
        raise VarianceSelectionError(f"{f.name}: `level` must be a non-empty column name")
    count: Optional[int] = None
    elements: tuple[tuple[str, ...], ...] = ()
    thresholds: tuple[tuple[str, Bound], ...] = ()
    if form == "count":
        if "count" not in raw:
            raise VarianceSelectionError(f"{f.name}: form 'count' requires `count`")
        count = raw["count"]
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise VarianceSelectionError(f"{f.name}: `count` must be an integer of at least 1")
    elif form == "named":
        rows = raw.get("elements")
        if not isinstance(rows, list) or not rows:
            raise VarianceSelectionError(f"{f.name}: form 'named' requires `elements`, a non-empty list of paths")
        paths: list[tuple[str, ...]] = []
        for n, p in enumerate(rows):
            if (not isinstance(p, list) or not p
                    or not all(isinstance(x, str) and x.strip() for x in p)):
                raise VarianceSelectionError(
                    f"{f.name}: element {n} must be a non-empty list of non-empty names (a path)")
            if tuple(p) in paths:
                raise VarianceSelectionError(f"{f.name}: element {n} duplicates an earlier element {list(p)}")
            paths.append(tuple(p))
        elements = tuple(paths)
    elif form == "threshold":
        raw_t = raw.get("thresholds")
        if not isinstance(raw_t, dict) or not raw_t:
            raise VarianceSelectionError(
                f"{f.name}: form 'threshold' requires `thresholds`, a non-empty mapping of category to bound")
        out: list[tuple[str, Bound]] = []
        for cat, spec in raw_t.items():
            if cat not in CATEGORY_IDS:
                raise VarianceSelectionError(
                    f"{f.name}: unknown category {cat!r}; the categories are {list(CATEGORY_IDS)}")
            where = f"threshold {cat}"
            if not isinstance(spec, dict):
                raise VarianceSelectionError(f"{f.name}: {where} must be a mapping")
            extra = sorted(set(spec) - _BOUND_KEYS, key=str)
            if extra:
                raise VarianceSelectionError(
                    f"{f.name}: {where}: unknown key(s) {extra}; the keys are {sorted(_BOUND_KEYS)}")
            if "amount" not in spec and "percent" not in spec:
                raise VarianceSelectionError(f"{f.name}: {where} holds neither `amount` nor `percent`")
            amount = _decimal(f, f"{where}.amount", spec["amount"]) if "amount" in spec else None
            percent = _decimal(f, f"{where}.percent", spec["percent"]) if "percent" in spec else None
            both = amount is not None and percent is not None
            rule = spec.get("rule")
            if both and "rule" not in spec:
                raise VarianceSelectionError(f"{f.name}: {where} holds both bounds and needs `rule` ({list(RULES)})")
            if not both and "rule" in spec:
                raise VarianceSelectionError(f"{f.name}: {where} holds one bound, and `rule` combines two")
            if both and rule not in RULES:
                raise VarianceSelectionError(f"{f.name}: {where}: `rule` must be one of {list(RULES)}")
            out.append((cat, Bound(amount, percent, rule)))
        thresholds = tuple(out)
    return VarianceSelection(program_id=pid, form=form, level=level, count=count, elements=elements,
                             thresholds=thresholds, source=f.name)


def _overlay_dirs() -> list[Path]:
    return [Path(p) for p in os.getenv(_ENV, "").split(os.pathsep) if p]


def load_selections(overlay_dirs: Optional[list[Path]] = None) -> dict[str, VarianceSelection]:
    """Every declared selection, keyed by `program_id`. Unset, or no files, is `{}`."""
    dirs = overlay_dirs if overlay_dirs is not None else _overlay_dirs()
    out: dict[str, VarianceSelection] = {}
    for d in dirs:
        if not Path(d).is_dir():
            log.warning("%s names a directory that does not exist: %s", _ENV, d)
        here: dict[str, VarianceSelection] = {}
        for f in sorted(Path(d).glob("*.yaml")):
            sel = _parse(f)
            if sel.program_id in here:
                raise VarianceSelectionError(
                    f"{here[sel.program_id].source} and {f.name} declare the same program_id "
                    f"{sel.program_id!r} in one directory; a program's selection is declared once per directory")
            here[sel.program_id] = sel
        out.update(here)
    return out


_cache: dict[str, dict[str, VarianceSelection]] = {}


def declared_selections() -> dict[str, VarianceSelection]:
    """The selections the environment declares, cached by the env var's current value."""
    key = os.getenv(_ENV, "")
    if key not in _cache:
        _cache[key] = load_selections()
    return _cache[key]


def selection_for(program_id: Any) -> Optional[VarianceSelection]:
    """The program's declared selection, or None. There is no default."""
    return declared_selections().get(program_id) if isinstance(program_id, str) else None


def not_declared_message(program_id: str) -> str:
    return (f"no {KIND} row is declared for program {program_id!r}; a program declares which variance "
            f"candidates it reviews in a `{KIND}` overlay row ({_ENV}), and the engine holds no default")


def title(sel: VarianceSelection, period: str, level_column: str, at_control_account: bool, listed: int) -> str:
    """The answer's heading: how many candidates are listed (all of them), then the declaration AS a
    declaration. The rows are never the declaration's own: every form lists every candidate."""
    at = STANDARD_LEVEL_WORDS if at_control_account else level_column
    if sel.form == "standard":
        declared = f"the standard's {STANDARD_COUNT} in total, at {STANDARD_LEVEL_WORDS}"
    elif sel.form == "count":
        declared = f"{sel.count} in total, at {at}"
    elif sel.form == "named":
        declared = f"{len(sel.elements)} named element(s), at {at}"
    else:
        declared = f"at or above the program's thresholds, at {at}"
    return f"Variance candidates, {period}: {f'all {listed}, ranked' if listed else 'none'}; declared: {declared}"
