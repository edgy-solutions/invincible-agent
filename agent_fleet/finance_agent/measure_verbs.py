"""A finance MEASURE as an overlay row. Proposal `docs/proposals/a-measure-is-an-overlay-row-and-a-cdrl-is-an-export-profile.md`, Part 1.

The platform's seven finance verbs are code (`VERBS` in `main.py`). A deployment that wants an
eighth declares it as a ROW under `policy/overlays/<name>/measure_verbs/`, composed by the SDK's
`compose_rows` (ADR-0036: an overlay row replaces a seed row whole, `deleted: true` tombstones one).
The row joins four parts: INPUTS (named from a CLOSED vocabulary of engine quantities), COMPUTATION
(a pure, versioned module, ADR-0053 section 3), OUTPUTS (a PERIOD_SERIES, one unit) and POLICY.

── WHAT A ROW MAY NOT SAY, AND WHERE IT IS REFUSED ──────────────────────────────────────────
Every refusal is at LOAD, names the FILE, and stops the engine booting: a row set that loaded
half would be a verb that exists for some deployments and not others, with no symptom.

* a formula, expression or query (`inputs` carries `params` and `state` only);
* a top-level key the engine does not read (`_TOP_KEYS`): a `formula` written there would be
  ignored, and its author would believe it took effect;
* a quantity outside `STATE_VOCABULARY` (extending it is a code change, reviewed as one);
* a built-in's `measure_id` or verb name, EXCEPT in a source-only row (below);
* a module that does I/O: its source is parsed and every import must be in `PURE_IMPORTS`;
* a module whose `VERSION` is not the row's, or whose keyword-only parameters are not exactly the
  row's `inputs.state` keys (a function wired to a quantity the row does not name is a figure
  computed from something nobody declared);
* any `policy.visibility` key. A row cannot loosen program visibility: the route runs the program
  check (`_require_visible`) BEFORE the executor, for every declared verb, and nothing in a row
  reaches it.

── WHERE A MEASURE READS UNDER THE FLAG: `source` ──────────────────────────────────────────
Ruled 2026-11-09: the source is declared per row, not per flag. With `FIN_DATASET_URN` set a
measure computes over the asset (`source: asset`, the default when a row says nothing); a row
declaring `source: seed` keeps answering from the notional seed, and must say why (`reason`) and
who ratified that (`ratified_by`). A row naming a BUILT-IN may exist only to say this: its keys are
exactly `_SOURCE_KEYS`, it loads as a `SourceRow`, and anything else on it is refused. A
dataset-kind row reads its own asset and carries no `source`. The seed layer ships
`fin_funding_status: seed` (the contract carries no funding lines yet); an overlay row of the same
id replaces it whole, so a deployment whose asset gains them re-sources it with one row.

── A DATASET ROW'S VALUE, AND ITS VERSION ──────────────────────────────────────────────────
A flow row's `value` is a column, `{minus: [a, b]}` (first less second, per row), or
`{compare: {column: <amount>, by: <version column>}}`: the amount summed per path in each of two
versions, the paths joined on the full path, and the second version subtracted from the first (a
path in one version only counts as zero in the other). A contract that declares a
`version_dimension` block (column and values) makes the version a declared dimension: the row
lists `version` (a column or minus row, which reads one version) or `version_a` and `version_b`
(a compare row) in
`inputs.params`, the person chooses them as slots, and a value outside the declared list is refused.
A version-free value over a versioned contract is refused at load (its read would sum every version
together), and a series row over one waits for a later step. A variance-candidates row reads ONE
version too: over a versioned contract it lists `version` (spoken, required) or declares
`default_version` (optional), or it is refused at load; `version_a`/`version_b` are a comparison's.

── THE CUMULATIVE BASIS ─────────────────────────────────────────────────────────────────────
`cumulative.*` means what the built-in `cum_*` columns mean: summed from the PROGRAM'S FIRST PERIOD,
whatever window was asked (the window says which periods are SHOWN), skipping a period with nothing
reported (`index_series.build` accumulates over the periods it is handed and skips `(0, 0, 0)`).
Measured, not assumed; the seal compares the two.

── THE MODULE PATH, AND THE FLAT IMAGE ──────────────────────────────────────────────────────
The engine image flattens `agent_fleet/finance_agent/` to `/app`, so `agent_fleet.finance_agent.
measure_modules.tcpi` does not exist there and `measure_modules.tcpi` does (the same duality
`measures.py` handles with a try/except around its imports). A row written in the packaged form is
resolved in the flat form when the packaged one is absent -- `_resolve_module`. A row can only name
one spelling; this is what lets the same row load in the repo and in the image.
"""
from __future__ import annotations

import ast
import copy
import datetime
import hashlib
import importlib
import importlib.util
import inspect
import logging
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any, Iterable, Optional

import yaml

from iagent_mesh import MeasureSeries, MeasureSeriesReference
from iagent_mesh.declarations import DeclarationError, compose_rows, read_rows

try:  # flat in the image (/app), packaged in the repo -- see `measures.py`
    import measures as _measures
    from entities import periods_in, periods_through
except ImportError:
    from agent_fleet.finance_agent import measures as _measures
    from agent_fleet.finance_agent.entities import periods_in, periods_through
try:  # the shared contract reader: /app/utils in the image, agent_fleet/utils in the repo
    from utils import dataset_contracts as _contracts
except ImportError:
    from agent_fleet.utils import dataset_contracts as _contracts
try:  # the declared fiscal calendars, with the same two-way import
    import fiscal_calendar as _fiscal_calendar
except ImportError:
    from agent_fleet.finance_agent import fiscal_calendar as _fiscal_calendar
try:  # engine-fin's own rule ids, with the same two-way import
    import asset_inputs as _asset_inputs
    from asset_inputs import (EVIDENCE_THROUGH, EVIDENCE_WORDS, RULES as _FIN_RULES,
                              period_phrase as _period_phrase, hierarchy_levels as _hierarchy_levels,
                              extra_keys as _extra_keys,
                              ROLE_CONTROL_ACCOUNT as _ROLE_CA, ROLE_WORK_PACKAGE as _ROLE_WP)
except ImportError:
    from agent_fleet.finance_agent import asset_inputs as _asset_inputs
    from agent_fleet.finance_agent.asset_inputs import (
        EVIDENCE_THROUGH, EVIDENCE_WORDS, RULES as _FIN_RULES, period_phrase as _period_phrase,
        hierarchy_levels as _hierarchy_levels, extra_keys as _extra_keys,
        ROLE_CONTROL_ACCOUNT as _ROLE_CA, ROLE_WORK_PACKAGE as _ROLE_WP)

_log = logging.getLogger(__name__)


def _default_seed_dir() -> Path:
    """`<repo>/policy/measure_verbs`, found by walking up rather than counting levels: in the
    flattened image this file is `/app/<module>.py`, whose `parents` are `('/app', '/')`, so a
    fixed `parents[2]` raises IndexError at import."""
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / "policy" / "measure_verbs"
        if candidate.is_dir():
            return candidate
    return Path("/app/policy/measure_verbs")


MEASURE_VERB_POLICY_DIR_DEFAULT = _default_seed_dir()
_SEED_ENV = "MEASURE_VERB_POLICY_DIR"
_OVERLAY_ENV = "MEASURE_VERB_OVERLAY_DIRS"


def MEASURE_VERB_POLICY_DIR() -> Path:  # noqa: N802 -- named like the constants it parallels
    """The seed directory. Read from the environment at CALL time, so a test (or a deployment
    that moves it) does not depend on import order."""
    return Path(os.getenv(_SEED_ENV) or str(MEASURE_VERB_POLICY_DIR_DEFAULT))


def MEASURE_VERB_OVERLAY_DIRS() -> list[Path]:  # noqa: N802
    return [Path(p) for p in os.getenv(_OVERLAY_ENV, "").split(os.pathsep) if p]


#: The engine quantities a row may name. CLOSED: a name outside it is a refusal.
STATE_VOCABULARY = frozenset({
    "program.bac",
    "period.bcws", "period.bcwp", "period.acwp",
    "cumulative.bcws", "cumulative.bcwp", "cumulative.acwp",
})

#: What a measure module may import. Source is parsed with `ast`; anything else is I/O or a
#: dependency on the engine it is meant to be liftable out of.
PURE_IMPORTS = frozenset({"decimal", "typing", "__future__", "math", "fractions"})

_STATUSES = frozenset({"sample", "proposed", "ratified"})
# A state row may also list `version`: over a dataset that declares versions it is then required (the
# ONE version the answer reads); it takes no `default_version` (a declared row's version is spoken).
# `default_version` is a VARIANCE-CANDIDATES row's alone (`_build`, `_check_variances`): that row may also
# declare the version it reads when none is spoken; every other declared row keeps the rule above.
_PARAMS = frozenset({"program_id", "window", "version"})
_ID_RE = re.compile(r"^fin_[a-z0-9_]+$")
#: The capability this engine serves, and the default for an overlay measure (ruled 2026-12-07:
#: finance's overlay measures take program-finance from the engine by default; a deployment's own
#: measure may declare a different one under `policy.capability`, none shipped does).
ENGINE_CAPABILITY = "program-finance"

# Every top-level key `_build` reads, and so every key a row may carry. `deleted` is not here: a
# tombstone never reaches `_build` (`compose_rows` pops it), and `deleted: false` is not a key an
# author writes. Docs: `docs/contracts/finance-overlays.md` section 2; the seal compares the two.
_TOP_KEYS = frozenset({
    "measure_id", "verb", "figures", "aspect", "name", "description", "synonyms", "anti_synonyms",
    "inputs", "computation", "outputs", "render", "policy", "menu",
    "source", "reason", "ratified_by", "example_ask", "group_label", "default_version",
    "offered",
})
#: `source` values. Under `FIN_DATASET_URN`, `asset` is the default and `seed` the declared exception.
SOURCE_ASSET, SOURCE_SEED = "asset", "seed"
_SOURCES = frozenset({SOURCE_ASSET, SOURCE_SEED})
#: Every key a row naming a BUILT-IN may carry: it says where the built-in reads, and nothing else.
_SOURCE_KEYS = frozenset({"measure_id", "source", "reason", "ratified_by"})
#: A built-in's row may also list it (`name` and `description`, together): the askable list.
_BUILTIN_ROW_KEYS = _SOURCE_KEYS | {"name", "description", "example_ask", "group_label",
                                  "explanations", "default_version", "inputs", "unit"}
#: The built-ins whose row may opt in to `group_by` / `filter` (design note section 3.2): each reads
#: one Decimal per keyword from a state, so a grouping runs the same function once per group.
GROUPABLE_BUILTINS = frozenset({"fin_performance_indices"})
#: Optional listing fields, on a declared row and on a built-in's listing row: a non-empty string.
_LISTING_KEYS = ("example_ask", "group_label")
#: The render shapes this engine's runner fills: one declared series per period. A MECHANISM list,
#: not a vocabulary: the archetype vocabulary is `capability_admission.KNOWN_ARCHETYPES`, which the
#: flattened image cannot import, so a test ties this set to it (this set must be a subset).
COMPUTED_SHAPES = frozenset({"MULTI_SERIES", "FLOW_DECOMPOSITION", "WATERFALL", "INSTANCES_BY_PROPERTY"})
#: The two kinds of row, told apart by `inputs.dataset`, and the shapes each kind draws as. A
#: dataset row's shape selects its `inputs.dataset` form: levels and a value for a flow
#: (`_check_dataset`), a period column and named columns for a series (`_check_dataset_series`).
KIND_STATE, KIND_DATASET = "state", "dataset"
_SHAPES_OF_KIND = {KIND_STATE: frozenset({"MULTI_SERIES"}),
                   KIND_DATASET: frozenset({"FLOW_DECOMPOSITION", "MULTI_SERIES", "WATERFALL", "INSTANCES_BY_PROPERTY"})}
#: The fields the engine itself writes on a served series row, by kind. A series key is a field of the same
#: row, so a key with one of these names would overwrite it or be overwritten; `_check_series` refuses it.
_SERIES_ROW_FIELDS = {KIND_STATE: frozenset({"period", "scope_label", "inputs", "undefined"}),
                      KIND_DATASET: frozenset({"period", "inputs", "evidence"})}
_EXACT_SUFFIX = "_exact"                # `measures._emit_money` writes `<key>_exact` beside each series key
# `window` is refused: a read is the whole program, or (a flow row listing `period` and `basis`) one period of it.
_DATASET_PARAMS = frozenset({"program_id", "version", "version_a", "version_b", "period", "basis"})
_VERSION_PARAMS = ("version", "version_a", "version_b")
_PERIOD_PARAMS = ("period", "basis")      # a flow row lists both or neither
_URN_PREFIX = "urn:li:dataset:"               # `asset_inputs.URN_PREFIX`; the flat image cannot import it
_DATASET_FN_KEYWORDS = frozenset({"root", "paths", "other_threshold"})
_SERIES_FN_KEYWORDS = frozenset({"periods"})  # a dataset row drawn as MULTI_SERIES
_VARIANCE_FN_KEYWORDS = frozenset({"elements", "selection"})   # a dataset row drawn as INSTANCES_BY_PROPERTY
_VARIANCE_PARAMS = frozenset({"program_id", "period"})         # exactly these two, both required
_KEYWORD_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
#: Old layout key -> the key that replaced it. Refused, never silently accepted.
_MOVED_OUTPUT_KEYS = {
    "archetype": "render.shape", "series": "render.series", "reference": "render.target",
}
#: The ONE output class every declared measure registers as (the ruling of 2026-11-02). A row
#: names no class: the measure is told apart by its id on the wire (`measure`, `method.measure_id`),
#: so a deployment adds a measure and no ontology.
DECLARED_OUTPUT_CLASS = "DeclaredMeasureSeries"
#: THE COMPARE ACTION (step 5a): one registration for the declared rows that serve a `(figures,
#: aspect)` cell. Held here, not in the engine, because the gateway's menu and askable list read the
#: rows through this module and must serve the action by the verb the engine registers.
COMPARE_FN = "fin_compare"
COMPARE_VERB = "mesh:finCompare"
COMPARE_NAME = "Compare figures"
COMPARE_DESCRIPTION = (
    "Compares a program's figures (to date, at completion, between versions, across EAC methods), "
    "broken down by aspect (where, who, why, a bridge, over time, or all).")
COMPARE_SYNONYMS = ("compare", "compare figures")


def served_verb(row: "MeasureVerbRow") -> str:
    """The verb a declared row is served under: its own, or -- a cell -- the compare action's."""
    return COMPARE_VERB if row.is_cell else "mesh:" + row.verb
#: The keys of the optional `menu:` block: where the row's card sits on the menu (the ruling of
#: 2026-11-07: "the measure's overlay row declares its menu placement, the BFF serves it, cortex
#: reads it"). The BFF serves this field set and no other. `subject` and `archetype` restate what
#: the row already implies, so each is checked against it rather than trusted.
_MENU_KEYS = frozenset({"subject", "archetype", "persona_fit", "domain_fit"})
_PACKAGED = "agent_fleet.finance_agent."


def archetype_class(shape: str) -> str:
    """The mesh class a render shape draws as: `FLOW_DECOMPOSITION` -> `mesh:FlowDecomposition`."""
    return "mesh:" + "".join(w.capitalize() for w in shape.split("_"))


def _menu(raw: Any, shape: str, cells: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("menu must be a mapping")
    if set(raw) != _MENU_KEYS:
        raise ValueError(f"menu carries {sorted(raw)}; it holds exactly {sorted(_MENU_KEYS)}")
    subject = "fin:" + DECLARED_OUTPUT_CLASS
    if raw["subject"] != subject:
        raise ValueError(
            f"menu.subject {raw['subject']!r} is not {subject!r}, the class every declared "
            f"measure registers as; the menu places what the row produces")
    if raw["archetype"] != archetype_class(shape):
        raise ValueError(
            f"menu.archetype {raw['archetype']!r} is not {archetype_class(shape)!r}, the class "
            f"of render.shape {shape!r}; the menu places the card the row draws")
    fit = {}
    for key in ("persona_fit", "domain_fit"):
        vals = raw[key]
        if not (isinstance(vals, list) and vals and all(isinstance(v, str) and v for v in vals)):
            raise ValueError(f"menu.{key} must be a non-empty list of names")
        fit[key] = list(vals)
    outside = sorted(set(fit["domain_fit"]) - set(cells))
    if outside:
        raise ValueError(
            f"menu.domain_fit names {outside}, outside policy.cells {list(cells)}; a caller in "
            f"that domain is refused the measure, so the menu would rank a card it cannot open")
    return {"subject": subject, "archetype": raw["archetype"], **fit}


class MeasureVerbError(DeclarationError):
    """A measure-verb row is invalid. Names the FILE."""


@dataclass(frozen=True)
class SourceRow:
    """A row naming a BUILT-IN measure, saying only where it reads under `FIN_DATASET_URN`."""
    measure_id: str
    source: str
    source_reason: str = ""
    ratified_by: str = ""
    name: str = ""  # a row with no name is source-only and is not listed
    description: str = ""
    example_ask: str = ""
    group_label: str = ""
    #: `(id, template)` restatements of the built-in's own ranking, in declared order (Q6). Checked at load.
    explanations: tuple[tuple[str, str], ...] = ()
    #: The version a built-in reads when the caller names none, over a deployment dataset that declares
    #: versions. "" = undeclared: then the version must be spoken.
    default_version: str = ""
    #: As on `MeasureVerbRow`: `group_by_max` is 0 when the row declares no `group_by`; `filterable` is
    #: True when it declares `filter`. Only a groupable built-in's row may (`GROUPABLE_BUILTINS`).
    group_by_max: int = 0
    filterable: bool = False
    #: The unit the verb's answer is in, declared by the row: the seed's literal code on a `source: seed`
    #: row, `contract` on a `source: asset` row (the dataset contract's currency). "" = the verb answers no
    #: unit (a ratio, a lookup).
    unit: str = ""

    @property
    def controls(self) -> tuple[str, ...]:
        """The control params this row declares, in the order `group_by`, `filter`."""
        return (*(("group_by",) if self.group_by_max else ()), *(("filter",) if self.filterable else ()))


@dataclass(frozen=True)
class MeasureVerbRow:
    measure_id: str
    verb: str
    name: str
    description: str
    synonyms: tuple[str, ...]
    anti_synonyms: tuple[str, ...]
    params: tuple[str, ...]
    state: dict[str, str]           # function keyword -> vocabulary name
    module: str                     # as written in the row
    resolved_module: str            # as importable HERE
    function: str
    version: str
    authority: str
    clause: str
    citation: str
    transcription: str
    render: Any                     # a deep copy of the row's render block
    archetype: str                  # render.shape
    series: tuple[dict[str, Any], ...]      # render.series
    reference: Optional[dict[str, Any]]     # render.target
    undefined: Optional[dict[str, Any]]
    status: str
    cells: tuple[str, ...]
    granted_by: str
    reason: str
    module_sha256: str
    # The dataset kind (`inputs.dataset`); a state row carries the defaults.
    kind: str = KIND_STATE
    dataset_urn: str = ""
    banner: str = ""
    levels: tuple[str, ...] = ()
    value_columns: tuple[str, ...] = ()   # one column, or the two of a `minus`
    value_op: str = "column"              # "column" (the one column), "minus" (first less second) or "compare"
    per_path: str = "sum"                 # "sum" (rows add) or "once" (a path's amount counted once)
    depth: Optional[int] = None           # a flow drawn to its first k levels below the root; None: full depth
    other_threshold: Optional[Decimal] = None
    variances: dict[str, str] = field(default_factory=dict)   # a variance-candidates row: role -> column
    # A dataset row drawn as MULTI_SERIES (`_check_dataset_series`); every other row the defaults.
    scope_column: str = ""
    control_account_column: str = ""      # a variance-candidates row: the contract's control-account level
    work_package_column: str = ""         # a variance-candidates row: the contract's work-package level
    period_column: str = ""
    status_column: str = ""               # "" = the row marks no status period
    per_period: dict[str, str] = field(default_factory=dict)    # keyword -> column, summed per period
    per_program: dict[str, str] = field(default_factory=dict)   # keyword -> column, one value per program
    contract: Any = None                  # a dataset row's `dataset_contracts.DatasetContract`
    calendar_id: str = ""                 # a dataset row's resolved calendar; "" for a non-dataset row
    menu: Optional[dict[str, Any]] = None     # the `menu:` block, checked; None when undeclared
    # Where a state row reads under `FIN_DATASET_URN`; `source_reason`/`ratified_by` only for seed.
    source: str = SOURCE_ASSET
    source_reason: str = ""
    ratified_by: str = ""
    compare_by: str = ""                  # a compare row's version column; "" for every other row
    example_ask: str = ""     # optional: a question that routes to this measure; "" = undeclared
    group_label: str = ""     # optional: the heading the measure is grouped under; "" = undeclared
    # The params whose declaration in `inputs.params` says `required: true`. `params` keeps only
    # the names; what the row SAYS about each is here, so no engine decides it by a name.
    required_params: tuple[str, ...] = ()
    #: `(param, label)` for each param whose declaration says `label`: the words a person sees for it.
    param_labels: tuple[tuple[str, str], ...] = ()
    #: A variance-candidates row's declared version: what it reads when none is spoken, over a contract
    #: that declares versions. "" = undeclared (the version is then spoken). No other declared row has one.
    default_version: str = ""
    #: A dataset series row's opt-in to `group_by` / `filter` on declared dimensions (`grouping.py`):
    #: `group_by_max` is 0 when it declares no `group_by`; `filterable` is True when it declares `filter`.
    #: Neither is in `params`: a row that declares neither is exactly what it was.
    group_by_max: int = 0
    filterable: bool = False
    #: The capability this measure registers under (`policy.capability`): the engine's own,
    #: `ENGINE_CAPABILITY`, when the row declares none. `capability_reason` is only for "none".
    capability: str = ENGINE_CAPABILITY
    capability_reason: Optional[str] = None
    #: False leaves the action out of the model's list; it stays registered, callable and authorized.
    offered: bool = True
    #: A CELL row (step 5a) serves one `(figures, aspect)` of the compare action and has `verb == ""`:
    #: it registers nothing of its own. Both "" for a verb row.
    figures: str = ""
    aspect: str = ""

    @property
    def is_cell(self) -> bool:
        return bool(self.figures)

    @property
    def controls(self) -> tuple[str, ...]:
        """The request params this row accepts beyond `params`: `group_by` and/or `filter`."""
        return (*(("group_by",) if self.group_by_max else ()), *(("filter",) if self.filterable else ()))

    @property
    def series_key(self) -> str:
        return self.series[0]["key"]

    def resolve(self):
        """The function this row names, read from the start table. NEVER imports: after start no
        module is imported that was not imported at start (proposal #666, 8.4)."""
        return getattr(self._loaded_module(), self.function)

    def module_attr(self, name: str) -> Any:
        """An attribute of this row's module (`OTHER_LABEL`), read from the start table."""
        return getattr(self._loaded_module(), name)

    def _loaded_module(self) -> ModuleType:
        try:
            return _LOADED[self.resolved_module]
        except KeyError:
            raise ModuleNotLoaded(
                f"module {self.resolved_module!r} was not loaded at start") from None


class ModuleNotLoaded(LookupError):
    """A row's module is not in the start table (`_LOADED`): it was not loaded by `_build`."""


#: resolved module name -> the module `_build` imported for a row. The ONLY place a row's code is
#: looked up after start: `resolve()` and `module_attr()` read it and never import.
_LOADED: dict[str, ModuleType] = {}


def _resolve_module(name: str) -> str:
    """The importable spelling of `name`: itself, else the flat-image spelling."""
    try:
        if importlib.util.find_spec(name) is not None:
            return name
    except ModuleNotFoundError:
        pass
    if name.startswith(_PACKAGED):
        flat = name[len(_PACKAGED):]
        try:
            if importlib.util.find_spec(flat) is not None:
                return flat
        except ModuleNotFoundError:
            pass
    raise ValueError(f"cannot find module {name!r}")


def _impure_imports(source: str) -> list[str]:
    bad: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if a.name.split(".")[0] not in PURE_IMPORTS]
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in PURE_IMPORTS:
                bad.append("." * node.level + (node.module or ""))
    return sorted(set(bad))


def _need(raw: dict, path: str) -> Any:
    cur: Any = raw
    for part in path.split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
        if cur is None:
            raise ValueError(f"missing required key {path!r}")
    return cur


def _names(builtins: tuple[Iterable[str], Iterable[str]]) -> tuple[frozenset, frozenset]:
    return frozenset(builtins[0]), frozenset(builtins[1])


def _check_dataset(inputs: dict) -> dict:
    """The validated `inputs.dataset` / `inputs.other_threshold` of a dataset row. ValueError."""
    ds = inputs["dataset"]
    if not isinstance(ds, dict):
        raise ValueError("inputs.dataset must be a mapping")
    unknown = sorted(set(ds) - {"urn", "banner", "contract", "levels", "value", "per_path", "depth"})
    if unknown:
        raise ValueError(f"inputs.dataset carries {unknown}; it holds urn, banner, contract, levels, value, per_path and depth only")
    urn, banner = _check_urn_banner(ds)
    levels = ds.get("levels")
    if (not isinstance(levels, list) or len(levels) < 2
            or not all(isinstance(c, str) and c.strip() for c in levels)
            or len(set(levels)) != len(levels)):
        raise ValueError("inputs.dataset.levels must be a list of at least two distinct, non-empty column names")
    value = ds.get("value")
    compare_by = ""
    if isinstance(value, str) and value.strip():
        op, columns = "column", (value,)
    elif isinstance(value, dict) and set(value) == {"compare"}:
        spec = value["compare"]
        if (not isinstance(spec, dict) or set(spec) != {"column", "by"}
                or not all(isinstance(spec[k], str) and spec[k].strip() for k in spec)
                or spec["column"] == spec["by"]):
            raise ValueError(
                "inputs.dataset.value.compare must be exactly {column: <amount column>, "
                "by: <version column>} with two distinct column names")
        if spec["by"] in levels:
            raise ValueError(f"inputs.dataset.value.compare.by {spec['by']!r} is also one of the levels")
        op, columns, compare_by = "compare", (spec["column"],), spec["by"]
    elif isinstance(value, dict):
        pair = value.get("minus")
        if (set(value) != {"minus"} or not isinstance(pair, list) or len(pair) != 2
                or not all(isinstance(c, str) and c.strip() for c in pair) or pair[0] == pair[1]):
            raise ValueError(
                "inputs.dataset.value must be a column name, exactly {minus: [a, b]} with two "
                "distinct column names, or exactly {compare: {column: <amount>, by: <version column>}}")
        op, columns = "minus", tuple(pair)
    else:
        raise ValueError(
            "inputs.dataset.value must be a column name, exactly {minus: [a, b]}, or exactly "
            "{compare: {column: <amount>, by: <version column>}}")
    for c in columns:
        if c in levels:
            raise ValueError(f"inputs.dataset.value column {c!r} is also one of the levels")
    per_path = ds.get("per_path", "sum")
    if per_path not in ("sum", "once"):
        raise ValueError("inputs.dataset.per_path must be 'sum' or 'once'")
    depth = ds.get("depth")
    if depth is not None and op == "compare":
        raise ValueError("inputs.dataset.depth is refused on a compare row: its only-in-A and only-in-B "
                         "counts are taken over the full paths, so a table cut to a depth would disagree "
                         "with its own verdict")
    if depth is not None and (not isinstance(depth, int) or isinstance(depth, bool)
                              or not 1 <= depth <= len(levels) - 1):
        raise ValueError(f"inputs.dataset.depth must be an integer from 1 to {len(levels) - 1} "
                         f"(the levels below the root); got {depth!r}")
    raw_t = inputs.get("other_threshold")
    if raw_t is None:
        raise ValueError("missing required key 'inputs.other_threshold'")
    try:
        threshold = Decimal(raw_t) if isinstance(raw_t, str) else None
        if threshold is None or not (0 <= threshold < 1):
            raise ArithmeticError
    except ArithmeticError:  # InvalidOperation is one
        raise ValueError(
            f"inputs.other_threshold {raw_t!r} must be a Decimal string with 0 <= t < 1") from None
    return {"urn": urn, "banner": banner, "contract": ds["contract"], "levels": tuple(levels),
            "value_columns": columns, "value_op": op, "per_path": per_path, "other_threshold": threshold,
            "compare_by": compare_by, "depth": depth}


def _source(raw: dict) -> tuple[str, str, str]:
    """`(source, reason, ratified_by)` of a row; `seed` must say why and who ratified it."""
    source = raw.get("source", SOURCE_ASSET)
    if source not in _SOURCES:
        raise ValueError(f"source {source!r} is not one of {sorted(_SOURCES)}")
    if source == SOURCE_SEED:
        for key in ("reason", "ratified_by"):
            if not isinstance(raw.get(key), str) or not raw[key].strip():
                raise ValueError(f"source: seed needs `{key}`: a row that keeps a measure on the "
                                 f"notional seed under the flag says why and who ratified that")
        return source, raw["reason"].strip(), raw["ratified_by"].strip()
    stray = sorted(k for k in ("reason", "ratified_by") if k in raw)
    if stray:
        raise ValueError(f"row carries {stray} with source {source!r}; they say why a measure "
                         f"reads the seed, and only a `source: seed` row does")
    return source, "", ""


def _unit(raw: dict, source: str) -> str:
    """A built-in's `unit`, "" when the row declares none. A `source: seed` row says exactly the seed's
    currency (its figures are in dollars); a `source: asset` row says exactly `contract` (the currency is the
    one its dataset contract declares, never written in a row)."""
    if "unit" not in raw:
        return ""
    unit, mid = raw["unit"], raw["measure_id"]
    if not isinstance(unit, str):
        raise ValueError(f"measure_id {mid!r}: `unit` must be a string, not {unit!r}")
    allowed = _measures.SEED_CURRENCY if source == SOURCE_SEED else _measures.CONTRACT
    if unit != allowed:
        why = ("the seed's figures are in dollars" if source == SOURCE_SEED else
               "the currency is the one its dataset contract declares, never written in a row")
        raise ValueError(f"measure_id {mid!r} (source: {source}): `unit` is {unit!r}; a `source: {source}` "
                         f"row says exactly {allowed!r}: {why}")
    return unit


def _default_version(raw: dict) -> str:
    """A built-in's `default_version`: the version it reads when none is spoken, a non-empty string
    (stripped). Refused on a `source: seed` row, which reads the seed, and the seed has no versions."""
    value = raw["default_version"]
    for kind, test in (("boolean", lambda v: isinstance(v, bool)), ("number", lambda v: isinstance(v, (int, float))),
                       ("date", lambda v: isinstance(v, datetime.date))):
        if test(value):
            shown = value.isoformat() if kind == "date" else repr(value)
            raise ValueError(f"default_version holds the {kind} {shown}; a version is a string, so quote it")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("default_version must be a non-empty string")
    if raw.get("source", SOURCE_ASSET) == SOURCE_SEED:
        raise ValueError("default_version is declared on a `source: seed` row; that built-in reads the seed, "
                         "which has no versions")
    return value.strip()


def _check_urn_banner(ds: dict) -> tuple[str, str]:
    urn = ds.get("urn")
    if not isinstance(urn, str) or not urn.startswith(_URN_PREFIX) or len(urn) == len(_URN_PREFIX):
        raise ValueError(f"inputs.dataset.urn must be a '{_URN_PREFIX}...' URN")
    banner = ds.get("banner")
    if not isinstance(banner, str) or not banner.strip():
        raise ValueError(
            "inputs.dataset.banner is required: it is what stops a synthetic asset reading as real")
    contract = ds.get("contract")
    if not isinstance(contract, str) or not contract.strip():
        raise ValueError(
            "inputs.dataset.contract is required: it names the dataset contract the asset is read "
            "under (contracts/<id>.yaml), which declares its columns, types, key and dependencies")
    return urn, banner.strip()


_VARIANCE_ROLES = ("planned", "earned", "actual", "budget", "estimate")


def _check_variances_form(inputs: dict) -> dict:
    """The validated `inputs.dataset` of a variance-candidates row (`value: {variances: {...}}`). ValueError.

    The row names the columns the candidates are computed from: planned, earned and actual, and
    budget and estimate together (a row without the pair cannot carry the completion variance).
    A flow's `other_threshold`, `depth`, `per_path`, `minus` and `compare` collapse or compare a
    table; a candidate list does neither, so each is refused here."""
    ds = inputs["dataset"]
    if not isinstance(ds, dict):
        raise ValueError("inputs.dataset must be a mapping")
    unknown = sorted(set(ds) - {"urn", "banner", "contract", "levels", "value"})
    if unknown:
        raise ValueError(f"inputs.dataset carries {unknown}; a variance-candidates row holds urn, banner, "
                         f"contract, levels and value only (no per_path or depth)")
    urn, banner = _check_urn_banner(ds)
    levels = ds.get("levels")
    if (not isinstance(levels, list) or len(levels) < 2
            or not all(isinstance(c, str) and c.strip() for c in levels)
            or len(set(levels)) != len(levels)):
        raise ValueError("inputs.dataset.levels must be a list of at least two distinct, non-empty column names")
    value = ds.get("value")
    if not isinstance(value, dict) or set(value) != {"variances"} or not isinstance(value["variances"], dict):
        raise ValueError("inputs.dataset.value of a variance-candidates row must be exactly "
                         "{variances: {planned, earned, actual, [budget, estimate]}}")
    v = value["variances"]
    if (not {"planned", "earned", "actual"} <= set(v) or not set(v) <= set(_VARIANCE_ROLES)
            or ("budget" in v) != ("estimate" in v)):
        raise ValueError("inputs.dataset.value.variances must name planned, earned and actual, and budget and "
                         "estimate together or neither; it has " + str(sorted(map(str, v))))
    cols = [v[k] for k in _VARIANCE_ROLES if k in v]
    if not all(isinstance(c, str) and c.strip() for c in cols) or len(set(cols)) != len(cols):
        raise ValueError("inputs.dataset.value.variances columns must be distinct, non-empty column names")
    for c in cols:
        if c in levels:
            raise ValueError(f"inputs.dataset.value.variances column {c!r} is also one of the levels")
    return {"urn": urn, "banner": banner, "contract": ds["contract"], "levels": tuple(levels),
            "value_columns": tuple(cols), "value_op": "variances",
            "variances": {k: v[k] for k in _VARIANCE_ROLES if k in v}}


def _check_variances(ds: dict, params: tuple[str, ...] = (), default_version: str = "",
                     required_params: tuple[str, ...] = ()) -> None:
    """A variance-candidates row held to its contract, after the join. ValueError.

    The row reads ONE version. Over a contract that declares versions it names which: it lists `version`
    (spoken, required) or declares `default_version` (optional, defaulted), as a built-in does. One that
    declares the default AND `version: {required: true}` says both, so it is refused. A
    comparison of versions is not this row's job (`version_a`/`version_b` are refused)."""
    contract = ds["contract"]
    cid = contract.contract_id
    column = contract.version_column
    if column or contract.versions:
        if "version" not in params and not default_version:
            raise ValueError(f"contract {cid!r} declares a version ({column!r}, versions {list(contract.versions)}); "
                             f"a variance-candidates row reads one version, so it must say which: list `version` in "
                             f"inputs.params (the version is then spoken and required), or declare `default_version` "
                             f"(one of {list(contract.versions)}; the version is then optional and defaulted)")
        if default_version and "version" in required_params:
            raise ValueError("inputs.params declares `version: {required: true}` and the row declares "
                             f"`default_version: {default_version}`; a required version is spoken and a defaulted "
                             "one is optional, so remove one: the default, or `required: true`")
        _version_column_not_nullable(contract)
    elif "version" in params or default_version:
        raise ValueError(f"inputs.params lists `version` or the row declares `default_version`; contract {cid!r} "
                         f"declares no version")
    period = contract.period_column
    if not period:
        raise ValueError(f"contract {cid!r} declares no period column (`period.column`); the candidates are "
                         f"cut by period")
    levels = _hierarchy_levels(contract)
    if not levels:
        raise ValueError(f"contract {cid!r} declares no hierarchy; the candidates are ranked at a level of it")
    wp = next(c for c, r in levels if r == _ROLE_WP)
    ca = next((c for c, r in levels if r == _ROLE_CA), None)
    if ca is None:
        raise ValueError(f"contract {cid!r}'s hierarchy holds no control account level (its second-last column)")
    # the version column may sit in the grain: each version's rows are one grain apart and the read keeps one.
    # So may a roles contract's extra keys: the read sums planned, earned and actual over them (held below)
    extras = _extra_keys(contract)
    if set(contract.key) - ({column} if column else set()) - set(extras) != {wp, period}:
        raise ValueError(f"contract {cid!r} declares grain {list(contract.key)}; a variance-candidates read "
                         f"needs one row per work package ({wp!r}) and period ({period!r}) of its one version, and "
                         f"per extra key when the contract declares `roles`, no more")
    want = [contract.scope, *contract.hierarchy]
    given = list(ds["levels"])
    if given != want[:len(given)]:
        raise ValueError(f"inputs.dataset.levels {given} are not the scope then the hierarchy columns in "
                         f"the contract's order, consecutive from the first: {want}")
    if ca not in given:
        raise ValueError(f"inputs.dataset.levels {given} stop above the control account {ca!r}; they reach "
                         f"it at least")
    v = ds["variances"]
    flows = [v[k] for k in ("planned", "earned", "actual")]
    stocks = [v[k] for k in ("budget", "estimate") if k in v]
    short = sorted(c for c in flows if not {wp, period} <= set(contract.additive_over.get(c, ())))
    if short:
        raise ValueError(f"{short} are summed over periods and work packages; contract {cid!r} does not "
                         f"declare them additive over {wp!r} and {period!r}")
    for key in extras:
        short = sorted(c for c in flows if key not in contract.additive_over.get(c, ()))
        if short:
            raise ValueError(f"{short} are summed over the extra key {key!r}; contract {cid!r} does not declare "
                             f"them additive over it")
    if extras and stocks:
        # the completion figure takes each work package's LATEST rows; with an extra key that is several rows,
        # and a budget is one value per package: summed, it would count once per row
        raise ValueError(f"inputs.dataset.value.variances names budget and estimate, and contract {cid!r} declares "
                         f"the extra key(s) {list(extras)}; a variance-candidates row does not read a budget and an "
                         f"estimate over an extra key, so name planned, earned and actual only")
    short = sorted(c for c in stocks if wp not in contract.additive_over.get(c, ()))
    if short:
        raise ValueError(f"{short} are summed over work packages; contract {cid!r} does not declare them "
                         f"additive over {wp!r}")
    ds["work_package_column"], ds["control_account_column"], ds["period_column"] = wp, ca, period


_CONTROL_PARAMS = ("group_by", "filter")


def _seed_controls_refusal(mid: str) -> str:
    """The one refusal of a `source: seed` row that opts in: the seed has no dimensions."""
    return f"row {mid!r}: group_by/filter on a source: seed row; the seed has no dimensions"


def _builtin_controls(mid: str, raw: dict) -> tuple[int, bool]:
    """`(group_by max, filterable)` of a built-in's `inputs`: a mapping with the one key `params`, whose keys are
    only the control params, checked as a declared row's are. Only `GROUPABLE_BUILTINS`, and never over the seed."""
    if mid not in GROUPABLE_BUILTINS:
        raise ValueError(f"measure_id {mid!r}: group_by/filter on a built-in: only {sorted(GROUPABLE_BUILTINS)}")
    if raw["source"] == SOURCE_SEED:
        raise ValueError(_seed_controls_refusal(mid))
    inputs = raw["inputs"]
    if not isinstance(inputs, dict) or set(inputs) != {"params"} or not isinstance(inputs["params"], dict):
        raise ValueError(f"row {mid!r}: inputs on a built-in is {{params: {{group_by, filter}}}} and nothing else; "
                         f"it carries {sorted(inputs) if isinstance(inputs, dict) else inputs!r}")
    other = sorted(set(inputs["params"]) - set(_CONTROL_PARAMS))
    if other:
        raise ValueError(f"row {mid!r}: inputs.params carries {other}; a built-in's row declares only "
                         f"{list(_CONTROL_PARAMS)}")
    return _check_controls(mid, inputs["params"], False, True)


def _check_controls(mid: str, params: dict, series_dataset: bool,
                    state_row: bool = False) -> tuple[int, bool]:
    """`(group_by max, filterable)` of a row's `inputs.params`: `group_by: {dimensions: declared,
    max: 1..3}` and `filter: {dimensions: declared}`, each optional and never `required`. Only a
    dataset row drawn as MULTI_SERIES, or a state row, may declare either, in this slice. ValueError names the row
    and the key."""
    present = [k for k in _CONTROL_PARAMS if k in params]
    if not present:
        return 0, False
    if not (series_dataset or state_row):
        raise ValueError(f"row {mid!r}: group_by/filter: only a dataset series row or a state row")
    group_by_max, filterable = 0, False
    for key in present:
        decl = params[key]
        allowed = {"dimensions", "max"} if key == "group_by" else {"dimensions"}
        if not isinstance(decl, dict) or set(decl) - allowed or "dimensions" not in decl:
            raise ValueError(f"row {mid!r}: inputs.params.{key} is {decl!r}; it is "
                             f"{{dimensions: declared{', max: 1..3' if key == 'group_by' else ''}}} and nothing else")
        if decl["dimensions"] != "declared":
            raise ValueError(f"row {mid!r}: inputs.params.{key}.dimensions is {decl['dimensions']!r}; "
                             f"it is the string `declared`")
        if key == "filter":
            filterable = True
            continue
        mx = decl.get("max")
        if isinstance(mx, bool) or not isinstance(mx, int) or not 1 <= mx <= 3:
            raise ValueError(f"row {mid!r}: inputs.params.group_by.max is {mx!r}; it is an integer from 1 to 3")
        group_by_max = mx
    return group_by_max, filterable


def _check_dataset_series(inputs: dict) -> dict:
    """The validated `inputs.dataset` of a dataset row drawn as MULTI_SERIES. ValueError.

    `scope` is the column a read filters on (the program), `period` the x axis, and `status`
    (optional) the column naming the period the program is reported through, served as data and
    never a constant in the row. `per_period` maps a function keyword to a column summed over the
    scope's rows at one period; `per_program` maps a keyword to a column holding one value across
    the scope's rows. Those two reductions are the reader's only arithmetic: a running sum is the
    module's, so `cumulative: true` on a series states what the module served.
    """
    ds = inputs["dataset"]
    if not isinstance(ds, dict):
        raise ValueError("inputs.dataset must be a mapping")
    unknown = sorted(set(ds) - {"urn", "banner", "contract", "scope", "period", "status",
                                "per_period", "per_program"})
    if unknown:
        raise ValueError(
            f"inputs.dataset carries {unknown}; a series row's dataset holds urn, banner, contract, "
            f"scope, period, status, per_period and per_program only")
    urn, banner = _check_urn_banner(ds)
    roles: dict[str, str] = {}
    for key in ("scope", "period", "status"):
        if key == "status" and key not in ds:
            continue
        column = ds.get(key)
        if not isinstance(column, str) or not column.strip():
            raise ValueError(f"inputs.dataset.{key} must be a column name")
        roles[key] = column
    maps: dict[str, dict[str, str]] = {}
    for key in ("per_period", "per_program"):
        m = ds.get(key, {} if key == "per_program" else None)
        if not isinstance(m, dict) or (key == "per_period" and not m):
            raise ValueError(
                f"inputs.dataset.{key} must be a mapping of function keyword to column"
                + (", with at least one entry" if key == "per_period" else ""))
        for kw, column in m.items():
            if not isinstance(kw, str) or not _KEYWORD_RE.match(kw) or kw == "period":
                raise ValueError(
                    f"inputs.dataset.{key} keyword {kw!r} must be a lower-case identifier other "
                    f"than 'period', which the function is given beside it")
            if not isinstance(column, str) or not column.strip():
                raise ValueError(f"inputs.dataset.{key}.{kw} must be a column name")
        maps[key] = dict(m)
    both = sorted(set(maps["per_period"]) & set(maps["per_program"]))
    if both:
        raise ValueError(f"keyword(s) {both} are in both per_period and per_program; the function takes each once")
    named = [*roles.values(), *maps["per_period"].values(), *maps["per_program"].values()]
    twice = sorted({c for c in named if named.count(c) > 1})
    if twice:
        raise ValueError(f"column(s) {twice} are named twice; a column is read in one role")
    return {"urn": urn, "banner": banner, "contract": ds["contract"], "scope_column": roles["scope"],
            "period_column": roles["period"], "status_column": roles.get("status", ""),
            "per_period": maps["per_period"], "per_program": maps["per_program"]}


def _join_contract(ds: dict, series_kind: bool) -> Any:
    """The contract a dataset row names, loaded, with the row's columns held to it. ValueError.

    Every column the row reads is a contract column declared `nullable: false` (the engine computes
    on each one): a level, scope, period or status column a string one, a value column a numeric one. The column a read filters on is the contract's scope,
    and a series row's `per_program` and `status` columns are declared determined by it, so the
    read's dependency check is what leaves each one value across the program's rows.

    Holding the named columns to the contract is the shared reader's (`undeclared`, `not_of`); the
    roles are engine-fin's.

    The contract's calendar (`period.calendar`, else the one declared) is resolved here, for EVERY
    dataset row, flow rows that read no period included, and stored in `ds["calendar_id"]`. A dataset
    with no calendar declared is refused at load (the ruling: not ready, not a refusal per answer)."""
    contract = _contracts.load_contract(ds["contract"])
    cid = contract.contract_id
    try:
        ds["calendar_id"] = _fiscal_calendar.calendar_for(contract.calendar).calendar_id
    except _fiscal_calendar.FiscalCalendarError as e:
        raise ValueError(f"contract {cid!r}: {e}") from e
    if not contract.scoped:
        raise ValueError(f"contract {cid!r} declares scope: none; a fin dataset row filters each read to one "
                         f"program, so it reads only a scoped contract")
    unknown = _contracts.unknown_rules(contract, _FIN_RULES)
    if unknown:
        raise ValueError(f"contract {cid!r} names rules {unknown} that no reader raises; a contract carries "
                         f"messages for rules, it cannot add one")
    if series_kind:
        once = [*ds["per_program"].values(), *([ds["status_column"]] if ds["status_column"] else [])]
        scope = ds["scope_column"]
        strings = [scope, ds["period_column"], *([ds["status_column"]] if ds["status_column"] else [])]
        numbers = [*ds["per_period"].values(), *ds["per_program"].values()]
    else:
        once, scope = [], ds["levels"][0]
        strings, numbers = list(ds["levels"]), list(ds["value_columns"])
        if ds.get("variances"):
            # the candidates are cut by period and summed over work packages: both read as strings too
            wp = [c for c, r in _hierarchy_levels(contract) if r == _ROLE_WP]
            strings += [c for c in (contract.period_column, *wp) if c and c not in strings]
    undeclared = _contracts.undeclared(contract, (*strings, *numbers))
    if undeclared:
        raise ValueError(f"inputs.dataset names {undeclared}, which contract {cid!r} does not declare")
    personal = sorted(set((*strings, *numbers)) & contract.personal)
    if personal:
        raise ValueError(f"inputs.dataset names personal_data column(s) {personal} of contract {cid!r}; "
                         f"engine-fin releases no personal data")
    nullable = _contracts.nullable(contract, (*strings, *numbers))
    if nullable:
        raise ValueError(f"inputs.dataset reads {nullable}, which contract {cid!r} does not declare "
                         f"nullable: false: a null in a column a row reads is refused only when the contract "
                         f"declares it non-nullable")
    wrong = sorted({*_contracts.not_of(contract, strings, {"string"}),
                    *_contracts.not_of(contract, numbers, _contracts.NUMBER_TYPES)})
    if wrong:
        raise ValueError(f"inputs.dataset reads {wrong} in a role contract {cid!r} types otherwise: a "
                         f"level, scope, period or status column is a string, a value column a number")
    if scope != contract.scope:
        raise ValueError(f"the row filters on {scope!r}; contract {cid!r} scopes a read by {contract.scope!r}")
    loose = sorted(c for c in once if scope not in contract.determined_by(c))
    if loose:
        raise ValueError(f"inputs.dataset reads {loose} once per {scope}; contract {cid!r} declares no "
                         f"dependency of them on {scope!r}, so nothing holds them to one value")
    return contract


def _version_column_not_nullable(contract) -> None:
    """The version column is held as the row's own columns are (`_join_contract`): a null version would
    pass `version_outside_list` (`is_in` skips nulls) and fall out of the version filter unseen. ValueError."""
    column = contract.version_column
    if column and _contracts.nullable(contract, (column,)):
        raise ValueError(f"contract {contract.contract_id!r} declares its version column {column!r} without nullable: false; "
                         f"every row over it reads that column, so a null in it must be refused")


def _check_versions(ds: dict, params: tuple[str, ...], series_kind: bool) -> None:
    """The row's version params held to what its contract declares, after the join. ValueError.

    A contract that declares a version makes it a dimension every read of it must name: a value
    that is not a comparison lists `version`, a comparison lists `version_a` and `version_b`, and a
    value that listed neither would sum every version together, a silent wrong answer."""
    contract = ds["contract"]
    cid, column = contract.contract_id, contract.version_column
    if column and not series_kind:
        _version_column_not_nullable(contract)  # every row over a versioned contract reads its version column
    listed = [p for p in _VERSION_PARAMS if p in params]
    if series_kind:
        if column:
            raise ValueError(f"contract {cid!r} declares a version ({column!r}); a series by version is "
                             f"a later step, so a MULTI_SERIES dataset row cannot read it")
    elif ds["value_op"] == "compare":
        if column is None:
            raise ValueError(f"inputs.dataset.value is a comparison; contract {cid!r} declares no version")
        if ds["compare_by"] != column:
            raise ValueError(f"inputs.dataset.value.compare.by is {ds['compare_by']!r}; contract {cid!r} "
                             f"declares its version column as {column!r}")
        if "version" in listed or not {"version_a", "version_b"} <= set(listed):
            raise ValueError("a comparison row lists version_a and version_b in inputs.params, and not version")
        return
    elif column and "version" not in listed:
        raise ValueError(f"contract {cid!r} declares a version ({column!r}); a row that is not a comparison "
                         f"lists `version` in inputs.params, or its read would sum every version together")
    elif column and listed != ["version"]:
        raise ValueError("a row that is not a comparison lists `version` only; version_a and version_b are a comparison's")
    if listed and not column:
        raise ValueError(f"inputs.params lists {listed}; contract {cid!r} declares no version")


def _check_period(ds: dict, params: tuple[str, ...]) -> None:
    """A flow row's `period` and `basis` params held to what its contract declares. ValueError.

    Both or neither: a period with no basis would not say whether it is the one period or the
    program through it, and a basis with no period has nothing to read through. The contract must
    name its period column. Under `per_path: sum` a cumulative read adds a column across periods,
    so every value column must be declared additive over the period column; `per_path: once` takes
    a path's amount once and is exempt."""
    listed = [p for p in _PERIOD_PARAMS if p in params]
    if not listed:
        return
    contract = ds["contract"]
    cid, column = contract.contract_id, contract.period_column
    if len(listed) != len(_PERIOD_PARAMS):
        raise ValueError(f"inputs.params lists {listed}; a flow row lists `period` and `basis` together, "
                         f"or neither")
    if not column:
        raise ValueError(f"inputs.params lists `period` and `basis`; contract {cid!r} declares no period "
                         f"column (`period.column`), so a read has no column to cut by")
    if ds["per_path"] == "sum":
        short = sorted(c for c in ds["value_columns"] if column not in contract.additive_over.get(c, ()))
        if short:
            raise ValueError(f"inputs.params lists `period` and `basis`, and a cumulative read would sum "
                             f"{short}, which contract {cid!r} does not declare additive over its periods "
                             f"({column!r} is not in their `additive_over`)")


def _check_evidence(raw: Any, *, refused_on: str = "") -> None:
    """The `evidence` a series of `render.series` may declare: the rows its points were computed
    from, which only the declaration can name (`asset_inputs.EVIDENCE_WORDS`). `refused_on` names
    the row that cannot carry one (a state row, a flow row); "" is a dataset series row. A running
    series says `through` and no other does: a `through` figure is a sum that grows with the
    period, and a `period` or `program` one is not. ValueError."""
    if not isinstance(raw, list):
        return
    for s in raw:
        if not isinstance(s, dict) or "evidence" not in s:
            continue
        key, word = s.get("key"), s["evidence"]
        if refused_on:
            raise ValueError(f"render.series {key!r} declares evidence; only a dataset series row's points "
                             f"open to rows, and this is {refused_on}")
        if not isinstance(word, str) or word not in EVIDENCE_WORDS:
            raise ValueError(f"render.series {key!r} evidence {word!r} is not one of {list(EVIDENCE_WORDS)}")
        running = s.get("cumulative") is True
        if word == EVIDENCE_THROUGH and not running:
            raise ValueError(f"render.series {key!r} evidence is 'through', which a running series only has; "
                             f"declare cumulative: true")
        if word != EVIDENCE_THROUGH and running:
            raise ValueError(f"render.series {key!r} is cumulative: true, so its evidence is 'through', "
                             f"not {word!r}")


def _check_additive_over(raw: Any, mid: str) -> None:
    """The `additive_over` a series of `render.series` may declare: the dimensions of the output's grain
    its amounts may be summed over. A measure row's grain is `[period]`, so `period` is the only entry.
    A running total is a stock and a series with no unit is a ratio; neither sums over periods.
    Absent means `[]`. ValueError names the row and the series."""
    if not isinstance(raw, list):
        return
    for s in raw:
        if not isinstance(s, dict) or "additive_over" not in s:
            continue
        key, over = s.get("key"), s["additive_over"]
        where = f"measure {mid!r} render.series {key!r} additive_over"
        if not isinstance(over, list) or any(e != "period" for e in over):
            raise ValueError(f"{where} {over!r} is not a list of `period` only; a measure row's grain is [period]")
        if over and s.get("cumulative") is True:
            raise ValueError(f"{where} is {over!r} on a cumulative series; a running total is a stock "
                             f"and does not sum over periods")
        if over and not s.get("unit"):
            raise ValueError(f"{where} is {over!r} on a series with no unit; a ratio does not sum over periods")


def _check_series(rnd: dict, *, single: bool, mid: str = "") -> tuple[tuple[dict[str, Any], ...], Optional[dict[str, Any]]]:
    """`render.series` and `render.target` of a MULTI_SERIES row, validated on the SDK's shared
    models (Fork A1, ruled 2026-11-05): each series a `MeasureSeries`, the target a
    `MeasureSeriesReference`. Served as written; the models only refuse. ValueError.

    `single` is a state row: its function returns one value per period, so it declares one series,
    and its reference is a constant (a reference series would be the series itself).

    A key the engine writes on a served row itself (`_SERIES_ROW_FIELDS`, or another series'
    `<key>_exact`) is refused: one field cannot hold both.

    A series' `evidence` is the engine's own key, not the SDK model's (which forbids extras): it is
    held by `_check_evidence`, and the model is given the series without it. A series' `additive_over`
    is the engine's own key too: held by `_check_additive_over` and kept on the parsed series."""
    raw = rnd["series"]
    if not isinstance(raw, list) or not raw:
        raise ValueError("render.series must be a non-empty list")
    _check_evidence(raw, refused_on="a state row" if single else "")
    _check_additive_over(raw, mid)
    try:
        for s in raw:
            MeasureSeries.model_validate({k: v for k, v in s.items() if k not in ("evidence", "additive_over")}
                                         if isinstance(s, dict) else s)
    except ValueError as exc:  # pydantic's ValidationError is one
        raise ValueError(f"render.series is not the SDK's MeasureSeries shape: {exc}") from None
    series = tuple(dict(s) for s in raw)
    if len({s.get("unit") for s in series}) > 1:
        raise ValueError(
            "render.series mixes units; series on one card share a unit, and an index beside "
            "an amount is two charts drawn as one")
    if single and len(series) != 1:
        raise ValueError("render.series must hold exactly one series: the function returns one value per period")
    keys = [s["key"] for s in series]
    if len(set(keys)) != len(keys):
        raise ValueError(f"render.series repeats a key: {keys}")
    written = _SERIES_ROW_FIELDS[KIND_STATE if single else KIND_DATASET] | {k + _EXACT_SUFFIX for k in keys}
    taken = [k for k in keys if k in written]
    if taken:
        raise ValueError(f"render.series key {taken[0]!r} is a field the engine writes on every row it serves; "
                         f"give the series another key")
    target = rnd.get("target")
    if not target:
        return series, None
    try:
        ref = MeasureSeriesReference.model_validate(target)
    except ValueError as exc:
        raise ValueError(f"render.target is not the SDK's MeasureSeriesReference shape: {exc}") from None
    if ref.series is not None:
        if single:
            raise ValueError(
                "render.target names a series; a state row draws one series, so its reference is a value")
        if ref.series not in keys:
            raise ValueError(f"render.target.series {ref.series!r} is not a declared series key {keys}")
    return series, dict(target)


def _listing_fields(raw: dict) -> dict[str, str]:
    """`example_ask` and `group_label` as written, stripped; only those present. ValueError."""
    out = {}
    for k in _LISTING_KEYS:
        if k in raw:
            if not isinstance(raw[k], str) or not raw[k].strip():
                raise ValueError(f"`{k}` must be a non-empty string")
            out[k] = raw[k].strip()
    return out


def _explanations(verb: str, raw: Any) -> tuple[tuple[str, str], ...]:
    """A built-in row's `explanations`: `[{id, template}]`, restatements of the verb's own ranking.
    ValueError naming the explanation id (`compose_rows` names the file and the row). A verb with
    no placeholder vocabulary refuses the key, naming the verbs that have one."""
    vocab = _measures.EXPLANATION_VOCABULARY
    if verb not in vocab:
        raise ValueError(f"`explanations` is declared on {verb!r}, which has no placeholder "
                         f"vocabulary; the verbs that have one are {sorted(vocab)}")
    if not isinstance(raw, list) or not raw or not all(
            isinstance(e, dict) and set(e) == {"id", "template"} for e in raw):
        raise ValueError("`explanations` must be a non-empty list of mappings holding exactly "
                         "`id` and `template`")
    out, seen = [], set()
    for e in raw:
        ident = e["id"]
        if not isinstance(ident, str) or not _measures.EXPLANATION_ID_RE.match(ident):
            raise ValueError(f"explanation id {ident!r} must match ^[a-z0-9_]+$")
        if ident in seen:
            raise ValueError(f"explanation id {ident!r} is declared twice")
        seen.add(ident)
        try:
            _measures.check_explanation_template(verb, e["template"])
        except ValueError as exc:
            raise ValueError(f"explanation {ident!r}: {exc}") from None
        out.append((ident, e["template"].strip()))
    return tuple(out)


def _check_walk_labels(wl: Any, kind: str, op: str) -> None:
    """`render.walk_labels`: optional `{start, end}` naming the walk's two ends, on a `minus` row only.
    ValueError (the file is named by `compose_rows`)."""
    if kind != KIND_DATASET or op != "minus":
        why = {"column": "a column row serves no walk",
               "compare": "a compare row's ends are the two versions the caller names, so a fixed label "
                          "would be wrong for any other pair"}.get(op, "only a dataset row serves a walk")
        raise ValueError(f"render.walk_labels is declared on a row whose value is not {{minus: [a, b]}}: {why}")
    if not isinstance(wl, dict):
        raise ValueError("render.walk_labels must be a mapping {start: <label>, end: <label>}")
    if set(wl) != {"start", "end"}:
        raise ValueError(f"render.walk_labels must hold exactly start and end; it has {sorted(map(str, wl))}")
    for k in ("start", "end"):
        if not isinstance(wl[k], str) or not wl[k].strip():
            raise ValueError(f"render.walk_labels.{k} must be a non-empty string")


def _offered(raw: dict) -> bool:
    """`offered`, True when absent. Only a YAML boolean: the string "false" is truthy, and the registration helper's
    own refusal is caught and printed at startup, so a bad value has to stop the load here."""
    value = raw.get("offered", True)
    if not isinstance(value, bool):
        raise ValueError(f"`offered` must be true or false, unquoted; this one is {value!r}")
    return value


#: The compare action's two closed sets, read out of the `Literal`s in `measures` (never re-typed).
FIGURES: tuple[str, ...] = _measures.FIGURES
ASPECTS: tuple[str, ...] = _measures.ASPECTS

#: The one-release map of retired verbs (step 5a): data, so no code names a retired verb.
FOLDS_FILE = "measure_verb_folds.yaml"


def _folds_path() -> Optional[Path]:
    """`<repo>/policy/overlays/measure_verb_folds.yaml`, found by walking up (as `_default_seed_dir`
    does). None when absent: after the release that carried the map it is deleted, and no row folds."""
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / "policy" / "overlays" / FOLDS_FILE
        if candidate.is_file():
            return candidate
    return None


def load_folds(path: Path | str | None = None) -> tuple[Optional[datetime.date], dict[str, tuple[str, str]]]:
    """`(through, {retired verb: (figures, aspect)})`. No file is no folds; a malformed file RAISES
    (the engine must not boot with a map it cannot read)."""
    p = Path(path) if path is not None else _folds_path()
    if p is None or not p.is_file():
        return None, {}
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if (not isinstance(raw, dict) or set(raw) != {"through", "folds"}
            or not isinstance(raw["folds"], dict)):
        raise MeasureVerbError(f"{p.name}: must be a mapping of exactly `through` and `folds`")
    through = raw["through"]
    if isinstance(through, str):
        through = datetime.date.fromisoformat(through)
    if not isinstance(through, datetime.date):
        raise MeasureVerbError(f"{p.name}: `through` must be a date")
    folds: dict[str, tuple[str, str]] = {}
    for verb, cell in raw["folds"].items():
        if (not isinstance(cell, dict) or set(cell) != {"figures", "aspect"}
                or cell["figures"] not in FIGURES or cell["aspect"] not in ASPECTS):
            raise MeasureVerbError(
                f"{p.name}: fold {verb!r} must be `figures` (one of {list(FIGURES)}) and `aspect` "
                f"(one of {list(ASPECTS)})")
        folds[str(verb)] = (cell["figures"], cell["aspect"])
    return through, folds


def _cell(raw: dict, file: str, folds: dict[str, tuple[str, str]]) -> tuple[str, str, str]:
    """`(verb, figures, aspect)` of a declared row: a VERB row (`verb`, no cell), or a CELL row
    (`figures` and `aspect`, no verb). A retired verb loads as the cell the fold map names, with one
    warning. Raises ValueError (the composer names the file)."""
    pair = [k for k in ("figures", "aspect") if k in raw]
    if "verb" in raw and pair:
        raise ValueError(
            f"row carries `verb` and {' and '.join('`'+k+'`' for k in pair)}: a row is either a verb "
            f"or a cell of the compare action (`figures` and `aspect`), never both")
    if len(pair) == 1:
        other = "aspect" if pair[0] == "figures" else "figures"
        raise ValueError(f"row carries `{pair[0]}` without `{other}`: a cell row carries both")
    if pair:
        for k, allowed in (("figures", FIGURES), ("aspect", ASPECTS)):
            if raw[k] not in allowed:
                raise ValueError(f"`{k}` {raw[k]!r} is not one of {list(allowed)}")
        return "", raw["figures"], raw["aspect"]
    verb = _need(raw, "verb")
    if verb in folds:
        figures, aspect = folds[verb]
        _log.warning("measure row %s: `verb: %s` is retired and loads as `figures: %s`, `aspect: %s`; "
                     "replace `verb` with those keys", file or raw.get("measure_id"), verb, figures, aspect)
        return "", figures, aspect
    return verb, "", ""


def _build(raw: dict, builtins: tuple[Iterable[str], Iterable[str]], file: str = "",
           folds: Optional[dict[str, tuple[str, str]]] = None) -> MeasureVerbRow | SourceRow:
    # Raises ValueError: `compose_rows` re-raises it as MeasureVerbError WITH THE FILE NAMED.
    fns, verbs = _names(builtins)
    if raw.get("measure_id") in fns:
        extra = sorted(set(raw) - _BUILTIN_ROW_KEYS)
        if extra:
            raise ValueError(
                f"measure_id {raw['measure_id']!r} is a built-in finance verb; a row naming it may "
                f"carry only {sorted(_BUILTIN_ROW_KEYS)} (where it reads, and how it is listed), "
                f"never {extra}: a row cannot replace code, and its cells and phrasings are the "
                f"engine's own")
        _need(raw, "source")
        listed = [k for k in ("name", "description") if k in raw]
        if listed and len(listed) != 2:
            raise ValueError(f"a built-in's row carries `name` and `description` together or "
                             f"neither; this one has only {listed}")
        for k in listed:
            if not isinstance(raw[k], str) or not raw[k].strip():
                raise ValueError(f"`{k}` must be a non-empty string")
        explanations = _explanations(raw["measure_id"], raw["explanations"]) if "explanations" in raw else ()
        default_version = _default_version(raw) if "default_version" in raw else ""
        extras = _listing_fields(raw)
        if extras and not listed:
            raise ValueError(f"a built-in's row carries {', '.join('`'+k+'`' for k in sorted(extras))} only with `name` and "
                             f"`description`: they describe a listing, and this row lists nothing")
        group_by_max, filterable = _builtin_controls(raw["measure_id"], raw) if "inputs" in raw else (0, False)
        source_fields = _source(raw)
        return SourceRow(raw["measure_id"], *source_fields, unit=_unit(raw, source_fields[0]),
                         name=raw.get("name", "").strip(), description=raw.get("description", "").strip(),
                         explanations=explanations, default_version=default_version,
                         group_by_max=group_by_max, filterable=filterable, **extras)
    moved = sorted(k for k in _MOVED_OUTPUT_KEYS if isinstance(raw.get("outputs"), dict)
                   and k in raw["outputs"])
    if moved:
        raise ValueError("; ".join(
            f"outputs.{k} has moved to {_MOVED_OUTPUT_KEYS[k]}: the row declares how it is drawn "
            f"under a top-level `render:` block (outputs keeps only `undefined`)"
            for k in moved))
    if isinstance(raw.get("outputs"), dict) and "output_uri" in raw["outputs"]:
        raise ValueError(
            f"outputs.output_uri {raw['outputs']['output_uri']!r} is refused: every declared "
            f"measure registers as fin:{DECLARED_OUTPUT_CLASS}, told apart by its measure id, so a "
            f"row names no class and adds no ontology; the row keeps only `outputs.undefined`")
    unknown = sorted(set(raw) - _TOP_KEYS)
    if unknown:
        raise ValueError(
            f"row carries {unknown}, which no part of the engine reads; a measure row cannot "
            f"carry a formula, expression or query -- the computation lives in the named "
            f"module (ADR-0053 section 3)")
    kind = (KIND_DATASET if isinstance(raw.get("inputs"), dict) and "dataset" in raw["inputs"]
            else KIND_STATE)
    for path in ("measure_id", "name", "inputs.params.program_id",
                 "inputs.dataset" if kind == KIND_DATASET else "inputs.state",
                 "computation.module", "computation.function", "computation.version",
                 "computation.derived_from.authority", "computation.derived_from.clause",
                 "computation.derived_from.transcription",
                 "render.shape", *(("render.series",) if kind == KIND_STATE else ()),
                 "policy.status", "policy.cells", "policy.granted_by", "policy.reason"):
        _need(raw, path)
    mid = raw["measure_id"]
    verb, figures, aspect = _cell(raw, file, load_folds()[1] if folds is None else folds)
    if not _ID_RE.match(str(mid)):
        raise ValueError(f"measure_id {mid!r} does not match {_ID_RE.pattern}")
    if verb in verbs:
        raise ValueError(f"verb {verb!r} is a built-in finance verb's name")

    inputs = raw["inputs"]
    series_kind = kind == KIND_DATASET and raw["render"]["shape"] == "MULTI_SERIES"
    variance_kind = kind == KIND_DATASET and raw["render"]["shape"] == "INSTANCES_BY_PROPERTY"
    if kind == KIND_DATASET:
        if "state" in inputs:
            raise ValueError(
                "inputs carries both `dataset` and `state`; a row is one kind or the other: "
                "`state` names engine quantities per period, `dataset` names columns of an asset")
        extra = sorted(set(inputs) - {"params", "dataset",
                                      *(() if series_kind or variance_kind else ("other_threshold",))})
    else:
        extra = sorted(set(inputs) - {"params", "state"})
    if series_kind and "other_threshold" in extra:
        raise ValueError(
            "inputs carries ['other_threshold']; a dataset row drawn as MULTI_SERIES names a period "
            "column and per-period columns, and collapses nothing")
    if variance_kind and "other_threshold" in extra:
        raise ValueError(
            "inputs carries ['other_threshold']; a variance-candidates row ranks every candidate and "
            "collapses nothing")
    if extra:
        raise ValueError(
            f"inputs carries {extra}; a row names quantities from the vocabulary and holds no "
            f"formula, expression or query (ADR-0053 section 3)")
    declared_params = {n: d for n, d in inputs["params"].items() if n not in _CONTROL_PARAMS}
    if (kind == KIND_STATE and raw.get("source", SOURCE_ASSET) == SOURCE_SEED
            and any(k in inputs["params"] for k in _CONTROL_PARAMS)):
        raise ValueError(_seed_controls_refusal(mid))
    group_by_max, filterable = _check_controls(mid, inputs["params"], series_kind, kind == KIND_STATE)
    params = tuple(declared_params)
    allowed_params = _DATASET_PARAMS if kind == KIND_DATASET else _PARAMS
    unknown_params = sorted(set(params) - allowed_params)
    if unknown_params:
        raise ValueError(f"inputs.params names {unknown_params}; this engine fills only {sorted(allowed_params)}"
                         + (" for a dataset row (a read is the whole program)" if kind == KIND_DATASET else ""))
    for n, decl in declared_params.items():
        # A declaration is read for `required` and `label`; anything else would make the param optional
        # without saying so, so the loader refuses it (the file is named by `compose_rows`).
        if not isinstance(decl, dict) or not decl:
            raise ValueError(f"inputs.params.{n} is {decl!r}; a param is declared as a mapping, "
                             f"e.g. `{n}: {{required: true}}`")
        other_keys = sorted(set(decl) - {"required", "label"}, key=str)
        if other_keys:
            raise ValueError(f"inputs.params.{n} declares {other_keys}; a param declares `required` "
                             f"and `label` and nothing else")
        if "label" in decl and (not isinstance(decl["label"], str) or not decl["label"].strip()):
            raise ValueError(f"inputs.params.{n}.label is {decl['label']!r}; it is the words a person "
                             f"sees for the param, a non-empty string")
        if "required" in decl and not isinstance(decl["required"], bool):
            raise ValueError(f"inputs.params.{n}.required is {decl['required']!r}; it is true or "
                             f"false, unquoted")
    required_params = tuple(n for n, decl in declared_params.items() if decl.get("required") is True)
    param_labels = tuple((n, decl["label"].strip()) for n, decl in declared_params.items() if "label" in decl)
    default_version = ""
    if "default_version" in raw:
        if not variance_kind:
            raise ValueError("default_version is declared on a row that is not a variance-candidates row; a "
                             "declared row's version is spoken, and only a variance-candidates row may default it")
        default_version = _default_version(raw)
    if variance_kind:
        if {"version_a", "version_b"} & set(params):
            raise ValueError(f"inputs.params lists {sorted({'version_a', 'version_b'} & set(params))}; a variance-"
                             f"candidates row reads one version, and comparing versions is the job of the compare "
                             f"row (version_a, version_b) and the walk, not of this row")
        if not _VARIANCE_PARAMS <= set(params) or set(params) - _VARIANCE_PARAMS - {"version"}:
            raise ValueError(f"inputs.params lists {sorted(params)}; a variance-candidates row lists "
                             f"exactly {sorted(_VARIANCE_PARAMS)}, and `version` over a versioned contract: no basis (the "
                             f"candidates are one period and the program through it), no window")
    if series_kind and [p for p in _PERIOD_PARAMS if p in params]:
        raise ValueError(f"inputs.params lists {[p for p in _PERIOD_PARAMS if p in params]}; a series row draws "
                         f"every period of the program, so `period` and `basis` are a flow row's only")
    dataset: dict = {}
    if kind == KIND_DATASET:
        dataset = (_check_dataset_series(inputs) if series_kind
                   else _check_variances_form(inputs) if variance_kind else _check_dataset(inputs))
        dataset["contract"] = _join_contract(dataset, series_kind)
        if variance_kind:
            _check_variances(dataset, params, default_version, required_params)
        else:
            _check_versions(dataset, params, series_kind)
        if not series_kind and not variance_kind:
            _check_period(dataset, params)
        state: dict = {}
    else:
        state = dict(inputs["state"])
        bad_state = sorted(f"{k}: {v}" for k, v in state.items() if v not in STATE_VOCABULARY)
        if bad_state:
            raise ValueError(
                f"inputs.state names quantities outside the closed vocabulary: {bad_state}; "
                f"the vocabulary is {sorted(STATE_VOCABULARY)}")

    out, pol, comp = raw.get("outputs") or {}, raw["policy"], raw["computation"]
    if not isinstance(out, dict):
        raise ValueError("outputs must be a mapping")
    rnd = raw["render"]
    if not isinstance(rnd, dict):
        raise ValueError("render must be a mapping")
    if kind == KIND_DATASET and "other_label" in rnd:
        raise ValueError(
            "render.other_label is declared by the row; the engine serves render.other_label from "
            "the module's OTHER_LABEL, so a row does not declare it")
    if "walk_labels" in rnd:
        _check_walk_labels(rnd["walk_labels"], kind, dataset.get("value_op", "column"))
    if rnd["shape"] not in COMPUTED_SHAPES:
        raise ValueError(
            f"render.shape {rnd['shape']!r}; this engine computes only {sorted(COMPUTED_SHAPES)} "
            f"(one declared series per period)")
    if rnd["shape"] not in _SHAPES_OF_KIND[kind]:
        raise ValueError(
            f"render.shape {rnd['shape']!r} does not match a {kind} row, which draws as one of "
            f"{sorted(_SHAPES_OF_KIND[kind])}")
    if rnd["shape"] == "WATERFALL" and dataset.get("value_op", "column") not in ("minus", "compare"):
        raise ValueError(
            f"measure {mid!r} declares render.shape WATERFALL, but a waterfall is drawn between the "
            f"walk's start and end and this row serves no walk; a flow row serves a walk only when "
            f"inputs.dataset.value is {{minus: [a, b]}} or {{compare: {{column, by}}}} (a row taking "
            f"version_a and version_b)")
    if rnd["shape"] == "MULTI_SERIES":
        _need(raw, "render.series")
        series, reference = _check_series(rnd, single=kind == KIND_STATE, mid=mid)
    else:
        _check_evidence(rnd.get("series"), refused_on="a flow row" if kind == KIND_DATASET else "a state row")
        series, reference = (), dict(rnd["target"]) if rnd.get("target") else None
    if pol["status"] not in _STATUSES:
        raise ValueError(f"policy.status {pol['status']!r} is not one of {sorted(_STATUSES)}")
    if "visibility" in pol:
        raise ValueError(
            "policy carries 'visibility'; a row cannot loosen program visibility -- every "
            "finance measure is can_view_program(program_id), deny by default")
    cells = tuple(pol["cells"])
    if not cells:
        raise ValueError("policy.cells is empty")
    capability, capability_reason = _capability(pol)
    menu = _menu(raw["menu"], str(rnd["shape"]), cells) if "menu" in raw else None
    undefined = out.get("undefined")
    if undefined is not None and not (isinstance(undefined, dict) and undefined.get("reason")):
        raise ValueError("outputs.undefined must be a mapping with a 'reason'")

    module = str(comp["module"])
    resolved = _resolve_module(module)
    spec = importlib.util.find_spec(resolved)
    origin = getattr(spec, "origin", None)
    if not origin or not Path(origin).is_file():
        raise ValueError(f"module {module!r} has no source file to check")
    data = Path(origin).read_bytes()
    impure = _impure_imports(data.decode("utf-8"))
    if impure:
        raise ValueError(
            f"module {module!r} imports {impure}; a measure module imports only "
            f"{sorted(PURE_IMPORTS)} (no I/O, ADR-0053 section 3)")
    mod = importlib.import_module(resolved)
    _LOADED[resolved] = mod
    declared = getattr(mod, "VERSION", None)
    if declared is None:
        raise ValueError(f"module {module!r} declares no VERSION, so it has no manifest")
    if str(declared) != str(comp["version"]):
        raise ValueError(
            f"row says version {comp['version']!r}, module {module!r} declares {declared!r}; "
            f"the version travels beside every figure, so the two must agree")
    fn = getattr(mod, comp["function"], None)
    if fn is None:
        raise ValueError(f"module {module!r} has no function {comp['function']!r}")
    sig = inspect.signature(fn)
    kw_only = {n for n, p in sig.parameters.items() if p.kind is inspect.Parameter.KEYWORD_ONLY}
    if series_kind:
        if kw_only != _SERIES_FN_KEYWORDS or len(sig.parameters) != len(kw_only):
            raise ValueError(
                f"{comp['function']} takes keyword-only {sorted(sig.parameters)}; a dataset series "
                f"row's function takes exactly {sorted(_SERIES_FN_KEYWORDS)}")
        # `periods` alone cannot say what the function reads or returns, so the module says it, and
        # both joins are held here, at load, rather than as a KeyError on the first read.
        reads = (getattr(mod, "READS", None) or {}).get(comp["function"])
        returns = (getattr(mod, "SERIES", None) or {}).get(comp["function"])
        if reads is None or returns is None:
            raise ValueError(
                f"module {module!r} must declare READS[{comp['function']!r}] (the keywords it reads "
                f"from a period) and SERIES[{comp['function']!r}] (the series keys it returns)")
        named = set(dataset["per_period"]) | set(dataset["per_program"])
        if set(reads) != named:
            raise ValueError(
                f"{comp['function']} reads {sorted(reads)}; the row's per_period and per_program "
                f"name {sorted(named)}; they must be the same set")
        if set(returns) != {s["key"] for s in series}:
            raise ValueError(
                f"{comp['function']} returns series {sorted(returns)}; render.series declares "
                f"{sorted(s['key'] for s in series)}; they must be the same set")
    elif variance_kind:
        if kw_only != _VARIANCE_FN_KEYWORDS or len(sig.parameters) != len(kw_only):
            raise ValueError(
                f"{comp['function']} takes keyword-only {sorted(sig.parameters)}; a variance-candidates "
                f"row's function takes exactly {sorted(_VARIANCE_FN_KEYWORDS)}")
    elif kind == KIND_DATASET:
        if kw_only != _DATASET_FN_KEYWORDS or len(sig.parameters) != len(kw_only):
            raise ValueError(
                f"{comp['function']} takes keyword-only {sorted(sig.parameters)}; a dataset row's "
                f"function takes exactly {sorted(_DATASET_FN_KEYWORDS)}")
        other = getattr(mod, "OTHER_LABEL", None)
        if not isinstance(other, str) or not other:
            raise ValueError(
                f"module {module!r} must define OTHER_LABEL as a non-empty str: it is the label the "
                f"engine serves as render.other_label for the collapse's sink")
    elif kw_only != set(state) or len(sig.parameters) != len(kw_only):
        raise ValueError(
            f"{comp['function']} takes keyword-only {sorted(sig.parameters)}, the row's "
            f"inputs.state names {sorted(state)}; they must be the same set")

    if kind == KIND_DATASET and "source" in raw:
        raise ValueError("a dataset row reads its own `inputs.dataset.urn` and carries no `source`; "
                         "`source` says where a state row reads under FIN_DATASET_URN")
    source, source_reason, ratified_by = _source(raw)
    derived = comp["derived_from"]
    return MeasureVerbRow(
        measure_id=mid, verb=verb, figures=figures, aspect=aspect, name=str(raw["name"]),
        description=str(raw.get("description") or "").strip(),
        synonyms=tuple(raw.get("synonyms") or ()),
        anti_synonyms=tuple(raw.get("anti_synonyms") or ()),
        # a declared default makes `version` a param the row always has: optional, defaulted
        params=(*params, "version") if default_version and "version" not in params else params,
        state=state, module=module, resolved_module=resolved,
        function=comp["function"], version=str(comp["version"]),
        authority=derived["authority"], clause=derived["clause"],
        citation=derived.get("citation", "unstated"), transcription=derived["transcription"],
        render=copy.deepcopy(rnd), archetype=str(rnd["shape"]),
        series=series,
        reference=reference,
        undefined=dict(undefined) if undefined else None,
        status=pol["status"], cells=cells, granted_by=str(pol["granted_by"]),
        reason=str(pol["reason"]), module_sha256=hashlib.sha256(data).hexdigest(),
        kind=kind, dataset_urn=dataset.get("urn", ""), banner=dataset.get("banner", ""),
        levels=dataset.get("levels", ()), value_columns=dataset.get("value_columns", ()),
        value_op=dataset.get("value_op", "column"), per_path=dataset.get("per_path", "sum"),
        depth=dataset.get("depth"),
        other_threshold=dataset.get("other_threshold"), variances=dataset.get("variances", {}),
        scope_column=dataset.get("scope_column", ""),
        control_account_column=dataset.get("control_account_column", ""),
        work_package_column=dataset.get("work_package_column", ""),
        period_column=dataset.get("period_column") or getattr(dataset.get("contract"), "period_column", None) or "",
        status_column=dataset.get("status_column", ""), per_period=dataset.get("per_period", {}),
        per_program=dataset.get("per_program", {}), contract=dataset.get("contract"),
        calendar_id=dataset.get("calendar_id", ""),
        menu=menu,
        source=source, source_reason=source_reason, ratified_by=ratified_by,
        compare_by=dataset.get("compare_by", ""),
        required_params=required_params,
        param_labels=param_labels,
        default_version=default_version,
        offered=_offered(raw),
        group_by_max=group_by_max, filterable=filterable,
        capability=capability, capability_reason=capability_reason,
        **_listing_fields(raw),
    )


def load_measure_verbs(
    policy_dir: Path | str | None = None,
    overlay_dirs: list[Path] | None = None,
    *,
    builtins: tuple[Iterable[str], Iterable[str]] | None = None,
) -> list[MeasureVerbRow]:
    """Every declared measure verb, composed and validated, sorted by `measure_id`.

    NO ROWS IS A VALID ANSWER, unlike `load_method_rows`: the platform seeds no measure (its one
    seed row is a built-in's `SourceRow`, which `load_measure_sources` returns), and a deployment
    with no overlay declares none. `builtins` is `(fns, local verb names)` of the
    engine's own verbs; the engine passes its own, a caller that does not gets them from
    `main.VERBS`.
    """
    return [r for r in _compose(policy_dir, overlay_dirs, builtins) if isinstance(r, MeasureVerbRow)]


def load_measure_sources(
    policy_dir: Path | str | None = None,
    overlay_dirs: list[Path] | None = None,
    *,
    builtins: tuple[Iterable[str], Iterable[str]] | None = None,
) -> list[SourceRow]:
    """The source-only rows naming built-ins, from the same composition as `load_measure_verbs`."""
    return [r for r in _compose(policy_dir, overlay_dirs, builtins) if isinstance(r, SourceRow)]


def answer_source(row: "SourceRow | MeasureVerbRow | None") -> Optional[str]:
    """What a verb whose row is `row` answers from in this deployment: None when `FIN_DATASET_URN` is
    unset (the seed, and the answer names no source), `SOURCE_SEED` when the row says `source: seed`,
    else `SOURCE_ASSET`. The same rule `main._measure_source` applies; a pure function of the
    deployment's settings and the row, so a process that is not the engine reads the same answer."""
    if _asset_inputs.dataset_urn() is None:
        return None
    if row is not None and row.source == SOURCE_SEED:
        return SOURCE_SEED
    return SOURCE_ASSET


def row_unit(row: "SourceRow | MeasureVerbRow | None") -> str:
    """The unit a verb's row declares: `SourceRow.unit`; "" for no row or a declared (non-built-in) row."""
    return row.unit if isinstance(row, SourceRow) else ""


def unit_of_source(row: "SourceRow | MeasureVerbRow | None", kind: Optional[str]) -> Optional[str]:
    """The unit an answer of the verb whose row is `row`, from a source of `kind`, is in when no row of the
    answer says one. None for a verb whose row declares no unit (a ratio). A literal code is returned as is.
    `contract` over the asset is the dataset contract's currency (`contract_currency`: USD for one release
    when the contract declares none); `contract` over the seed, or no source, is the seed's.

    Raises `asset_inputs.AssetUnavailable` when the named contract cannot be read: never a guess."""
    declared = row_unit(row)
    if not declared:
        return None
    if declared != _measures.CONTRACT:
        return declared
    if kind == SOURCE_ASSET:
        return _asset_inputs.contract_currency(_asset_inputs.dataset_contract())
    return _measures.SEED_CURRENCY


def declared_unit(fn: str, row: "SourceRow | MeasureVerbRow | None") -> Optional[str]:
    """The unit `fn` answers in under this deployment, before any answer: the menu's unit, and the one
    the engine states for an answer with no rows (`main._answer_unit`). `row` is the verb's row from
    `load_measure_sources` (None: no row names it). Raises `asset_inputs.AssetUnavailable` when the
    named contract cannot be read; a caller that lists units shows none and logs why."""
    return unit_of_source(row, answer_source(row))


def _engine_main():
    try:
        from agent_fleet.finance_agent import main as _main
    except ImportError:  # pragma: no cover -- flat image: main always passes its own
        import main as _main
    return _main


def declared_subject() -> str:
    """The subject every declared measure registers on, as the engine registers it. A delegation
    to the engine's own `_declared_input_uri`, never a second copy of that rule."""
    return _engine_main()._declared_input_uri()


def load_askable_builtins(
    policy_dir: Path | str | None = None,
    overlay_dirs: list[Path] | None = None,
    *,
    builtins: tuple[Iterable[str], Iterable[str]] | None = None,
    unreadable: list[str] | None = None,
) -> list[dict[str, Any]]:
    """The built-ins a row lists (a row with a `name`), in the shape of the askable list.

    `phrasings` are the verb's routing synonyms and `cells` the engine's own `DOMAINS`, both read
    from `main`: a built-in is not cell-gated, and a phrasing offered here routes to its own verb.
    A verb whose unit could not be read (contract unavailable) is appended to `unreadable`, if given.
    """
    _main = _engine_main()
    by_fn = {v["fn"]: v for v in _main.VERBS}
    out = []
    for r in load_measure_sources(policy_dir, overlay_dirs, builtins=builtins):
        if not r.name:
            continue
        entry = {"verb": by_fn[r.measure_id]["verb"], "name": r.name, "description": r.description,
                 "phrasings": list(by_fn[r.measure_id]["synonyms"]), "cells": sorted(_main.DOMAINS),
                 # The engine's own registration for this verb. The BFF reads it to dispatch a
                 # pick directly; the served `/askable_measures` entry does not carry it.
                 "subject": by_fn[r.measure_id]["input_uri"]}
        # Optional keys, present only with a value. A built-in declares no shape, so none is served;
        # a unit is the ROW's own (`unit:` says which verbs have one), declared and never inferred.
        # The unit is `declared_unit`'s: one rule for the menu and the engine. A contract that cannot
        # be read leaves the entry with no unit (and a warning); a currency is never guessed.
        try:
            unit = declared_unit(r.measure_id, r)
        except _asset_inputs.AssetUnavailable:
            unit = None
            if unreadable is not None:
                unreadable.append(r.measure_id)
            _log.warning("askable measure %s shows no unit: the dataset contract cannot be read",
                         r.measure_id)
        for k, v in (("example_ask", r.example_ask), ("group_label", r.group_label), ("unit", unit)):
            if v:
                entry[k] = v
        out.append(entry)
    return sorted(out, key=lambda e: e["verb"])


def _compose(policy_dir, overlay_dirs, builtins) -> list[MeasureVerbRow | SourceRow]:
    if builtins is None:
        _main = _engine_main()
        builtins = (_measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in _main.VERBS])
    d = Path(policy_dir) if policy_dir is not None else MEASURE_VERB_POLICY_DIR()
    ov = overlay_dirs if overlay_dirs is not None else MEASURE_VERB_OVERLAY_DIRS()
    files = _files(d, ov)
    folds = load_folds()[1]
    rows = compose_rows(
        d, ov, key_field="measure_id",
        builder=lambda raw: _build(raw, builtins, files.get(raw.get("measure_id"), ""), folds),
        label="measure verb row", error=MeasureVerbError,
    )
    claimed: dict[tuple[str, str], MeasureVerbRow] = {}
    for r in rows:
        if isinstance(r, MeasureVerbRow) and r.is_cell:
            other = claimed.setdefault((r.figures, r.aspect), r)
            if other is not r:
                raise MeasureVerbError(
                    f"{files.get(other.measure_id)} and {files.get(r.measure_id)} both claim the "
                    f"cell figures={r.figures!r}, aspect={r.aspect!r}: one row serves a cell")
    return rows


def _files(d: Path, ov: Iterable[Path]) -> dict[str, str]:
    """`measure_id -> the file that declares it` after composition (an overlay row replaces the seed
    row of its key)."""
    files = {k: f.name for k, (f, _raw) in read_rows(
        d, key_field="measure_id", error=MeasureVerbError).items()}
    for od in ov:
        for k, (f, raw) in read_rows(od, key_field="measure_id", error=MeasureVerbError).items():
            if raw.get("deleted"):
                files.pop(k, None)
            else:
                files[k] = f.name
    return files


def source_files() -> dict[str, str]:
    """`measure_id -> the file that declares it` after the same composition `_compose` makes (an overlay
    row replaces the seed row of its key): what a boot refusal names beside the row."""
    return _files(MEASURE_VERB_POLICY_DIR(), MEASURE_VERB_OVERLAY_DIRS())


# ── THE EXECUTOR ─────────────────────────────────────────────────────────────────────────────

def reads_to_date(row: MeasureVerbRow) -> bool:
    """Whether a declared state row computes from a figure to date (any `cumulative.*` quantity)."""
    return any(str(name).startswith("cumulative.") for name in (getattr(row, "state", None) or {}).values())


def run_declared(state, row: MeasureVerbRow, *, program_id: str, window=None) -> list[dict[str, Any]]:
    """One row per reported period of the window. Pure over `FinanceState`; no I/O. `cumulative.*` counts
    from the program's first period, so the periods before the window are summed and not shown.

    Each vocabulary quantity is computed EXACTLY (Decimal, `_totals_exact`); the module is called
    once per period with the row's `state` mapping; `None` becomes a null value carrying the
    row's `undefined` reason. A period with nothing reported is skipped, as the built-in index
    series skips it: a period of no reports is not a period of zero performance.
    """
    program = _measures._require_program(state, program_id)
    ca_ids = {c.ca_id for c in state.accounts_of(program_id)}
    wp_ids = {w.wp_id for w in state.work_packages if w.ca_id in ca_ids}
    fn = row.resolve()
    key = row.series_key
    cum = [Decimal(0), Decimal(0), Decimal(0)]
    out: list[dict[str, Any]] = []
    shown = set(periods_in(window))
    for period in periods_through(window):
        bcws, bcwp, acwp = _measures._totals_exact(state, wp_ids, [period])
        if (bcws, bcwp, acwp) == (0, 0, 0):
            continue
        cum[0] += bcws
        cum[1] += bcwp
        cum[2] += acwp
        if period not in shown:
            continue
        values = {
            "program.bac": Decimal(str(program.bac)),
            "period.bcws": bcws, "period.bcwp": bcwp, "period.acwp": acwp,
            "cumulative.bcws": cum[0], "cumulative.bcwp": cum[1], "cumulative.acwp": cum[2],
        }
        result = fn(**{kw: values[name] for kw, name in row.state.items()})
        item: dict[str, Any] = {
            "period": period,
            "scope_label": program.name,
            key: result,
            "inputs": {kw: str(values[name]) for kw, name in row.state.items()},
        }
        if result is None:
            if not row.undefined:
                raise ValueError(
                    f"{row.measure_id}: the function returned None for {period} and the row "
                    f"declares no outputs.undefined, so there is no reason to carry")
            item["undefined"] = row.undefined["reason"]
        out.append(item)
    return _measures._emit_money(out, money_fields=(), ratio_fields=(key,))


def declared_verdict(row: MeasureVerbRow, rows: list[dict[str, Any]]) -> Optional[str]:
    """A MECHANICAL restatement of the last period's figure against the row's reference, the same
    kind of line the built-in verbs' VERDICT entries are: it states where the figure stands, never
    whether that is acceptable. ABSENT (None) when there are no rows, as the built-ins are."""
    if not rows:
        return None
    last = rows[-1]
    label = row.series[0].get("label", row.name)
    value = last.get(row.series_key)
    if value is None:
        reason = last.get("undefined") or "undefined"
        return f"{label} undefined at {last['period']}: {reason}"
    if not row.reference:
        return f"{label} {value:.2f} at {last['period']}"
    ref = row.reference["value"]
    side = "above" if value > ref else "below" if value < ref else "at"
    return f"{label} {value:.2f}, {side} {ref} ({row.reference.get('label', 'reference')}) at {last['period']}"


# ── THE DATASET KIND ─────────────────────────────────────────────────────────────────────────

def run_dataset(paths, row: MeasureVerbRow, *, program_id: str) -> list[dict[str, Any]]:
    """The edge table of one program's rows. Pure over `paths`; no I/O.

    `paths` is what `asset_inputs.read_dataset_rows` returns: a list of `(level values below the
    root, Decimal amount)`, the amount already computed from the row's value spec and reduced per
    its `per_path`. The module is called once; each edge's `value` is emitted as `_emit_money`
    emits money (a cent-quantized float beside `value_exact`).
    """
    cut = list(paths) if row.depth is None else [(tuple(p)[:row.depth], a) for p, a in paths]
    edges = row.resolve()(root=program_id, paths=cut, other_threshold=row.other_threshold)
    _measures._emit_money(edges, money_fields=("value",))
    for edge in edges:
        if "members" in edge:
            _measures._emit_money(edge["members"], money_fields=("value",))
    return edges


def dataset_verdict(row: MeasureVerbRow, rows: list[dict[str, Any]], *,
                    compare: Optional[dict[str, Any]] = None,
                    period: Optional[tuple[str, str]] = None) -> Optional[str]:
    """A MECHANICAL restatement of the edge table: the root's net signed value (read off the root
    edge), how many edges below the root, over how many levels, and how many sinks the collapse
    made. It states where the figure stands, never whether that is acceptable. ABSENT (None) when
    there are no edges. A comparison row's `compare` (the envelope's block, counted by the read, never
    recomputed here) adds how many paths only one of the two versions holds. A row that read one
    period, or the program through it, names which (`period` is `(period, basis)`), so the figure is
    never read as the whole program's."""
    if not rows:
        return None
    sign = {"positive": 1, "negative": -1, "zero": 0}
    (root,) = [e for e in rows if e["source"] is None]
    net = Decimal(root["value_exact"]) * sign[root["sign"]]
    below = [e for e in rows if e["source"] is not None]
    zeros = sum(1 for e in below if e["sign"] == "zero")
    sinks = sum(1 for e in below if e.get("node_kind") == "other")
    label = row.render.get("value_label", row.name)
    n = len(row.levels) - 1
    depth_text = f"{n}" if row.depth is None else f"{row.depth} of {n}"
    read = f" ({_period_phrase(*period)})" if period else ""
    text = (f"{label}{read}: net {net:.2f} across {len(below)} edges over {depth_text} levels, "
            f"{sinks} 'All other' sink(s) from the collapse, "
            f"{zeros} edge(s) at zero")
    if compare is not None:
        a, b = compare["version_a"], compare["version_b"]
        text += (f" comparing {a} with {b}: {compare['paths_only_in_a']} path(s) only in {a}, "
                 f"{compare['paths_only_in_b']} only in {b}; "
                 f"{a} less {b} is {compare['difference_exact']}, ")
        pct = compare["difference_percent_of_b"]
        text += (f"{pct} of {b}" if pct is not None
                 else f"its percent of {b} undefined because {b}'s total is zero")
    return text


def run_variances(elements, row: MeasureVerbRow, selection) -> dict[str, Any]:
    """The variance candidates of one program's elements, ranked and none chosen. Pure over
    `elements` (what `asset_inputs.read_variance_rows` returns) and `selection` (a declared
    `variance_selection.VarianceSelection`); no I/O. The module is called once; every figure it
    returns is a Decimal, and the caller emits it."""
    bounds = {cat: {"amount": b.amount, "percent": b.percent, "rule": b.rule}
              for cat, b in selection.thresholds}
    return row.resolve()(
        elements=[dict(e) for e in elements],
        selection={"form": selection.form,
                   "categories": [{"id": c.id, "measure": c.measure, "range": c.range}
                                  for c in selection.categories],
                   "thresholds": bounds, "named": [list(p) for p in selection.elements],
                   "carries_vac": "budget" in row.variances})


def run_dataset_series(read, row: MeasureVerbRow) -> list[dict[str, Any]]:
    """One row per period the asset holds for the program. Pure over `read`; no I/O.

    `read` is what `asset_inputs.read_dataset_series` returns. The module is called once, with
    `periods`: in period order, one mapping per period of `period`, each `per_period` keyword's sum
    and each `per_program` keyword's value. It returns one mapping per period whose keys are
    exactly the declared series keys, each a Decimal; anything else is a defect in the module, a
    RuntimeError and not a refusal of the asset. A series that declares a unit is emitted as money
    (a cent-quantized float beside `<key>_exact`), a dimensionless one as a ratio.
    """
    periods = [{"period": period,
                **{kw: sums[col] for kw, col in row.per_period.items()},
                **{kw: read.constants[col] for kw, col in row.per_program.items()}}
               for period, sums in read.periods]
    out = row.resolve()(periods=[dict(p) for p in periods])
    keys = [s["key"] for s in row.series]
    if not isinstance(out, list) or len(out) != len(periods):
        raise RuntimeError(f"{row.measure_id}: the function did not return one mapping per period")
    rows: list[dict[str, Any]] = []
    for given, item in zip(periods, out):
        if (not isinstance(item, dict) or set(item) != set(keys)
                or not all(isinstance(item[k], Decimal) for k in keys)):
            raise RuntimeError(
                f"{row.measure_id}: the function's result for {given['period']} is not exactly "
                f"the declared series keys {keys}, each a Decimal")
        rows.append({"period": given["period"], **{k: item[k] for k in keys},
                     "inputs": {kw: str(v) for kw, v in given.items() if kw != "period"}})
    return _measures._emit_money(
        rows, money_fields=tuple(s["key"] for s in row.series if s.get("unit")),
        ratio_fields=tuple(s["key"] for s in row.series if not s.get("unit")))


def dataset_series_verdict(row: MeasureVerbRow, rows: list[dict[str, Any]],
                           status: Optional[str]) -> Optional[str]:
    """A MECHANICAL restatement of the last period's figures, each series by its label, and the
    period the asset says the program is reported through. It states where the figures stand,
    never whether that is acceptable. ABSENT (None) when there are no rows."""
    if not rows:
        return None
    last = rows[-1]
    figures = ", ".join(f"{s['label']} {last[s['key']]:.2f}" for s in row.series)
    return f"{figures} at {last['period']}" + (f"; reported through {status}" if status else "")


def _listed_capabilities() -> "set[str]":
    """The ids in `policy/capabilities.yaml`, found by walking up like `_default_seed_dir`.
    A missing file raises: an id cannot be checked against a list that is not there."""
    import yaml

    for ancestor in Path(__file__).resolve().parents:
        f = ancestor / "policy" / "capabilities.yaml"
        if f.is_file():
            doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            return {c["id"] for c in doc.get("capabilities") or []}
    raise ValueError("policy.capability is declared but policy/capabilities.yaml is not found "
                     "beside this engine, so the id cannot be checked against the listed ids")


def _capability(pol: dict) -> "tuple[str, Optional[str]]":
    """`(capability, reason)` of a row's `policy` block: the engine's own when it declares none."""
    if "capability" not in pol:
        if "capability_reason" in pol:
            raise ValueError("policy.capability_reason is only for policy.capability: none")
        return ENGINE_CAPABILITY, None
    cap, reason = pol["capability"], pol.get("capability_reason")
    if not isinstance(cap, str) or not cap.strip():
        raise ValueError("policy.capability must be a non-empty string naming a listed capability id")
    if cap == "none":
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError('policy.capability "none" needs a non-empty policy.capability_reason')
        return cap, reason
    if reason is not None:
        raise ValueError('policy.capability_reason is only for capability "none"')
    listed = _listed_capabilities()
    if cap not in listed:
        raise ValueError(f"policy.capability {cap!r} is not listed in policy/capabilities.yaml "
                         f"({sorted(listed)})")
    return cap, None
