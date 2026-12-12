"""THE SHARED DATASET-CONTRACT READER (ADR-0066, provisional; ruled 2026-11-11). A dataset CONTRACT
is data: what an asset must carry for a governed read to accept it. A dataset measure row names its
contract (`inputs.dataset.contract`), the loader joins the two at load, and the engine enforces the
contract on every read of the row's asset. Engine-fin reads this module, and the next engine will
too. No engine keeps a copy: `tests/test_one_dataset_contract_reader.py` seals that.

THE CONTRACT DECLARES, THE READER ENFORCES. Which columns are required, each column's type, each
column's nullability (`nullable: false`), the key (`grain`) and the dependencies (`dependencies`:
each value of `by` carries one value of each `determines` column) are the contract's; the reader
holds the generic rules that enforce them and names no column of any contract. Ruled 2026-11-10;
nullability 2026-11-16.

ONE FILE PER CONTRACT SET, READ BY NAME. A contract `<set>` lives in `<set>.yaml` as its only
document. A contract `<set>.<table>` lives in `<set>.yaml` among the set's documents, the
multi-document form dag-tools' template is written in. `<contract dir>/<set>.yaml` is read when a
row names a contract of the set, and no other file is: a contract another engine reads in another
shape is never parsed here. `load_contracts` is THE parser, the template check's and the engine's.

SCOPE. The scope is the column a read filters to one value of, and which values a caller may read
is the deployment's mapping, a row, never this module's. Every contract declares its scope column,
or `scope: none`, which declares there is none. Under `scope: none` no value filter applies, and
the read is decided on the asset grant alone. An engine whose reads need a scope refuses such a
contract at its join, as engine-fin does.

FORMS (proposal section 18.3; the architect's ruling of 2026-12-05). A contract states what each of
its dimensions refers to in ONE form, the new one: `scope: {column, refers_to}` (or `scope: none`),
`dimensions: {<column>: {label, refers_to[, label_column]}}`, `period: {column, label, refers_to
[, calendar]}` and `version_dimension: {column, label, refers_to, values}`. `refers_to` is
`{class: <absolute http(s) URI>}` or the word `attribute`; a CURIE, any other word and an absent
`refers_to` are refused (it never defaults to `attribute`). Every hierarchy level and every extra
grain key (a grain column that is not the scope, the period or the version) has a `dimensions`
entry. A contract is new when any of those pieces is written in the new form, and then every piece
is: one in the old form is refused as a mix of the two. The OLD form (a column-name scope, a CURIE or
`{class, label_column}` dimension, a period or version block with no label or `refers_to`) is accepted
for ONE release and parses exactly as it did: `form` is `"old"`, and `load_contracts` and
`load_contract` log one warning per old-form contract, naming it and citing proposal section 18.3.
A contract with `scope: none` and no dimensions, period or version_dimension is the same in both
forms and reads as new.

PERIOD CALENDAR. `period.calendar` (optional) names the declared period calendar the dataset's
period values are drawn from. The reader resolves it, not this module. In the new form `period` also
carries its `label` and `refers_to` (`period_label`, `period_refers_to`).

CURRENCY. `currency` (optional, top level) names the currency the dataset's amounts are in: a string
of exactly three capital ASCII letters (an ISO 4217 code, e.g. `EUR`). The built-ins label their
amounts with it. Scaled units (`kUSD`), lowercase, words (`hours`), numbers, `null` and `""` are
refused; absence is how a contract declares none. This module holds the shape only: what an engine
does without one is the engine's.

STATUS PERIOD. `status_period` (optional, top level) names the column that carries the period the
scope's data is reported through. It must be a declared string column, `nullable: false`, and
declared determined by the scope (a dependency on the scope determines it), so a scope's rows
carry one value of it; `scope: none` refuses it. The reader holds the shape only: what the value
marks is the engine's.

HIERARCHY. `hierarchy` (optional, top level) names the breakdown's level columns, top first, below
the scope: a list of at least two distinct string columns, each `nullable: false`, none the scope or
personal data, and the LAST declared to determine every other. Nothing more is enforced: a middle
level's name may repeat under different parents (a work package still has one path). The reader
holds the shape only. What each level IS (the roles) is the engine's.

DIMENSIONS. `dimensions` (optional) maps a declared column to what its values refer to, in declared
order. New form: `{label, refers_to}` and optionally `label_column`, the column whose value is the
label of the dimension's value, which must be declared, not personal, and determined by the
dimension column in `dependencies`, or two rows could give one value two labels. `dimension_decls`
holds `(column, label, refers_to)` for every entry, and `dimensions` the CLASS entries only as
`(column, URI)`: an `attribute` is not a class member. The reader holds the shape only: a column must
be declared and never personal, and which classes exist is the reading engine's. Old form: a CURIE
string such as `fin:OBSElement` (a non-empty string), or `{class, label_column}`; `dimensions` holds
the CURIE strings and `dimension_decls` stays `()`.
NOTHING READS `dimension_labels` YET. The reader that does takes a value's label from the same
authorised read as the value: a value with no row in this person's read has a null label, never
one taken from a row outside their scope. That reader's PR carries the test and its control.

ROLES. `roles` (optional) maps a role word to the declared column that plays it, in declared order:
a non-empty mapping of non-empty strings, each value a declared column, never personal data, and no
column named by two roles. The reader holds the shape only: which role words exist, which are
required, and what each column must be are the reading engine's.

VERSION DIMENSION. `version_dimension` (optional) declares `{column, values}` (new form: also `label`
and `refers_to`, `version_label` and `version_refers_to`): the versions
(baselines, estimates) the dataset's rows carry in `column`, in declared order; the column must be in grain. It is NOT the
top-level `version`, which is the contract's own revision and is not read here. The values are
strings, ever: an identifier of this kind is never read as a number. A reader refuses a row whose
version is not in the list (`version_outside_list`), and a row compares or filters on versions
only as this list names them. A value may be a string (its own label) or `{value, label}`; a label
is text to show and is never matched, so two values may share one.

PERSONAL DATA. A column marked `personal_data: true` records a FACT about the column; the
classification level and who may see it are the deployment's, applied through its dimensions
(gov's rail), never written in a contract. This reader holds the fact: a personal column is
withheld from every read unless the reading engine releases it (`released`), so by default
nothing personal is read. Because the broker may project it away for a caller not entitled to
it, nothing every read needs may be one: a personal column is never required, in the grain, the
scope, or a dependency.

RULES. Refusal rules live here, once (`RULES`), and apply to every contract. A contract's `rules`
block carries messages for them (and for an engine's own rules); leaving a rule out of it disables
nothing. Naming a rule nobody raises is refused at the engine's join (`unknown_rules`), because a
rule that nothing raises would read as enforced. The one exception is `PRODUCER_CHECKED`: rules the
producer checks before it publishes. A block may name them, and no reader raises them.

WHAT LIVES HERE: loading and validating a contract; the read-time checks (`missing_column`,
`wrong_type`, `null_value`, `non_finite`, `personal_data`, `duplicate_key`, `not_determined_by`),
which raise `ContractViolation`; and the generic load-time hold of a row's named columns (declared,
of a type in the role's set, declared `nullable: false`: `undeclared`, `not_of`, `nullable`).

WHAT DOES NOT LIVE HERE: a row's ROLES (level, scope, period, status; "a series row's status is
determined by the scope"). They are each engine's, e.g. `finance_agent/measure_verbs._join_contract`.

In the image this file is `/app/utils/dataset_contracts.py` (`COPY agent_fleet/utils/ /app/utils/`),
and `_default_dir`'s walk-up reaches `/app/contracts`.
"""
from __future__ import annotations

import datetime
import logging
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

#: The column types a contract may declare, as the reader checks them on a polars dtype.
#: `array<string>` is ONE token: there is no general `array<T>`.
TYPES = frozenset({"string", "numeric", "integer", "float", "boolean", "timestamp", "date",
                   "array<string>"})
_DIR_ENV = "DATASET_CONTRACT_DIR"
_ID = re.compile(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)?")

#: The refusal rules the shared reader raises, each id -> what it refuses on. They apply to every
#: contract, named in its `rules` block or not (ruled 2026-11-14).
RULES = {
    "missing_column": "a required column, or a column the reading row names, is absent",
    "wrong_type": "a column is not of the type the contract declares",
    "personal_data": "a reading row names a personal_data column the reading engine did not release",
    "duplicate_key": "more than one row for one grain tuple",
    "not_determined_by": "one value of a dependency's `by` column carries two values of a column "
                         "it determines (within one version, when the contract declares versions)",
    "null_value": "a column the contract declares nullable: false carries a null",
    "non_finite": "a column the contract declares numeric or float carries a NaN or an infinity",
}
#: Rules the PRODUCER checks before it publishes (ruled 2026-11-14). A contract's block may name
#: them, and carry their messages; no reader raises them, and a seal holds that it never does.
PRODUCER_CHECKED = frozenset({"interval_overlap", "orphan_reference"})


def _default_dir() -> Path:
    """`<repo>/contracts`, found by walking up (the image puts this file at `/app/utils/`)."""
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / "contracts"
        if candidate.is_dir():
            return candidate
    return Path("/app/contracts")


def contract_dir() -> Path:
    """Read from the environment at CALL time, as `measure_verbs` reads its directories.

    A delivered directory REPLACES the image's; it does not sit beside it (Lane 1's answer of
    2026-12-02: replace, no fallback). The ONLY fallback to the image's contracts is
    `DATASET_CONTRACT_DIR` unset. Set and naming a missing directory, or one holding no `*.yaml`,
    raises: a deployment that declared its contracts must never be served the sample's, unseen.
    ValueError is what `load_contract` raises, and what its callers turn into a boot refusal (engine-fin's
    row load, `asset_inputs` readiness) or into "unreadable" (the asset read)."""
    raw = os.getenv(_DIR_ENV)
    if not raw:
        return _default_dir()
    delivered = Path(raw)
    if not delivered.is_dir() or not any(delivered.glob("*.yaml")):
        why = "is not a directory" if not delivered.is_dir() else "holds no *.yaml"
        raise ValueError(
            f"{_DIR_ENV}={delivered} {why}: a delivered contracts directory replaces the image's; "
            f"there is no fallback")
    return delivered


@dataclass(frozen=True)
class DatasetContract:
    contract_id: str
    types: dict[str, str]                                    # column -> one of TYPES
    required: tuple[str, ...]
    key: tuple[str, ...]                                     # `grain`: one row per tuple
    scope: str | None                                        # a read filters on it; None: `scope: none`
    dependencies: tuple[tuple[str, tuple[str, ...]], ...]    # (by, the columns it determines)
    rules: dict[str, str] = field(default_factory=dict)      # rule id -> the contract's message for it
    non_nullable: tuple[str, ...] = ()                       # the columns declared nullable: false
    personal: frozenset[str] = frozenset()                   # the columns marked personal_data
    calendar: str | None = None                              # `period.calendar`, else None
    version_column: str | None = None                        # `version_dimension.column`, else None
    versions: tuple[str, ...] = ()                           # `version_dimension.values`, in order
    version_labels: tuple[str, ...] = ()                     # parallel to `versions`: each value's label
    period_column: str | None = None                         # `period.column`, else None
    additive_over: dict[str, tuple[str, ...]] = field(default_factory=dict)  # column -> its `additive_over`
    status_column: str | None = None                         # top-level `status_period`, else None
    currency: str | None = None                              # top-level `currency` (ISO 4217), else None
    hierarchy: tuple[str, ...] = ()                          # top-level `hierarchy`, top first, else ()
    dimensions: tuple[tuple[str, str], ...] = ()             # top-level `dimensions`: (column, class), declared order
    roles: tuple[tuple[str, str], ...] | None = None         # top-level `roles`: (role word, column), declared order; None: absent
    dimension_labels: tuple[tuple[str, str], ...] = ()       # (dimension column, label_column), declared order
    form: str = "new"                                        # "new" (proposal 18.3) or "old" (accepted for one release)
    scope_refers_to: tuple[str, str] | None = None           # ("class", URI) or ("attribute", ""); new form only
    period_label: str | None = None                          # `period.label`; new form only
    period_refers_to: tuple[str, str] | None = None          # `period.refers_to`; new form only
    version_label: str | None = None                         # `version_dimension.label`; new form only
    version_refers_to: tuple[str, str] | None = None         # `version_dimension.refers_to`; new form only
    dimension_decls: tuple[tuple[str, str, tuple[str, str]], ...] = ()  # (column, label, refers_to) per `dimensions` entry; new form only

    @property
    def scoped(self) -> bool:
        return self.scope is not None

    def determined_by(self, column: str) -> frozenset[str]:
        """The columns `column` is declared determined by."""
        return frozenset(by for by, cols in self.dependencies if column in cols)


def unknown_rules(contract: DatasetContract, also=()) -> list[str]:
    """The rule ids the contract's `rules` block names that neither this reader nor `also` (the
    ids the reading engine raises itself) raises, and the producer does not check
    (`PRODUCER_CHECKED`), sorted. A contract carries messages for rules; it cannot add one, so an
    engine refuses a contract this is not empty for at its join."""
    return sorted(set(contract.rules) - set(RULES) - PRODUCER_CHECKED - set(also))


def withheld(contract: DatasetContract, released=frozenset()) -> list[str]:
    """The personal_data columns a read withholds: every one the reading engine did not release, sorted."""
    return sorted(contract.personal - set(released))


def _warn_old_form(contract: DatasetContract) -> None:
    """ONE warning for a contract in the old form: it is accepted for one release (proposal section 18.3)."""
    if contract.form == "old":
        log.warning("contract %r is in the old form, which is accepted for one release; move it to the "
                    "new form (proposal section 18.3): scope, dimensions, period and version_dimension "
                    "each declare a label and what they refer to", contract.contract_id)


def load_contracts(path: Path) -> dict[str, DatasetContract]:
    """Every contract in the file `path`, in document order, each validated. THE parser: a file is
    one set, so one bad document refuses the whole file. ValueError names what is wrong, and the file.
    Logs one warning per contract in the old form."""
    out = _load_file(path)
    for contract in out.values():
        _warn_old_form(contract)
    return out


def _load_file(path: Path) -> dict[str, DatasetContract]:
    stem = path.stem
    docs = [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d is not None]
    if not docs:
        raise ValueError(f"{path.name} holds no contract")
    multi = len(docs) > 1
    out: dict[str, DatasetContract] = {}
    for raw in docs:
        cid = raw.get("contract_id") if isinstance(raw, dict) else None
        label = f"{cid}: " if multi and isinstance(cid, str) else ""
        try:
            belongs = cid == stem or (isinstance(cid, str) and cid.startswith(f"{stem}.")
                                      and _ID.fullmatch(cid) is not None)
            if not belongs:
                raise ValueError(f"declares contract_id {cid!r}, which is not {stem!r} or {stem!r}.<name>")
            if cid in out:
                raise ValueError(f"declares contract_id {cid!r} twice")
            if multi and cid == stem:
                raise ValueError(f"declares the bare contract_id {cid!r} in a file of several contracts")
            out[cid] = _parse(raw)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(
                f"{path.name} is not a dataset contract: {label}{type(exc).__name__} {exc}") from None
        except ValueError as exc:
            raise ValueError(f"{path.name}: {label}{exc}") from None
    return out


def load_contract(contract_id: str, directory: Path | None = None) -> DatasetContract:
    """The contract `contract_id`, validated. ValueError names what is wrong, and the file."""
    if not isinstance(contract_id, str) or not _ID.fullmatch(contract_id):
        raise ValueError(f"contract {contract_id!r} must be a contract id, not a path")
    path = (directory or contract_dir()) / f"{contract_id.split('.')[0]}.yaml"
    if not path.is_file():
        raise ValueError(f"contract {contract_id!r} has no file {path.name} in {path.parent}")
    contracts = _load_file(path)
    if contract_id not in contracts:
        if len(contracts) == 1:
            (only,) = contracts
            raise ValueError(f"{path.name}: declares contract_id {only!r}, not {contract_id!r}")
        raise ValueError(f"{path.name} holds no contract {contract_id!r}; it holds {sorted(contracts)}")
    _warn_old_form(contracts[contract_id])
    return contracts[contract_id]


_URI = re.compile(r"https?://\S+")


def _form_of(raw: dict) -> str:
    """`"new"` or `"old"`: which form the contract's declarations of what its dimensions refer to
    are written in. New when ANY of: `scope` is a mapping; a `dimensions` value is a mapping with
    `refers_to` or `label`; `period` or `version_dimension` has `label` or `refers_to`. Everything
    else is old, `scope: none` with none of those included: under `scope: none` every grain key is an
    extra grain key, and the new form declares each in `dimensions`, so a contract that declares none
    is in the old form and is accepted, with its warning, for one release."""
    scope, dims = raw.get("scope"), raw.get("dimensions")
    if isinstance(scope, dict):
        return "new"
    if isinstance(dims, dict) and any(isinstance(v, dict) and {"refers_to", "label"} & set(v)
                                      for v in dims.values()):
        return "new"
    for block in (raw.get("period"), raw.get("version_dimension")):
        if isinstance(block, dict) and {"label", "refers_to"} & set(block):
            return "new"
    return "old"


def _is_strict_new(raw: dict) -> bool:
    """The new form, with every rule of it applied. No contract is exempt: one that reads as new is held
    to all of it."""
    return _form_of(raw) == "new"


def _refuse_mixed(raw: dict) -> None:
    """A contract in the new form carries no piece in the old form: ValueError names the piece."""
    def mixed(piece: str, why: str) -> ValueError:
        return ValueError(f"the contract mixes the old and the new form: {piece} {why}; a contract is in one "
                          f"form, so write it in the new form (proposal section 18.3)")
    scope = raw.get("scope")
    if scope is not None and scope != "none" and not isinstance(scope, dict):
        raise mixed(f"scope {scope!r}", "is a column name; the new form writes {column, refers_to}")
    dims = raw.get("dimensions")
    if isinstance(dims, dict):
        for col, entry in dims.items():
            if not isinstance(entry, dict) or not {"label", "refers_to"} & set(entry):
                raise mixed(f"dimensions column {col!r}", "is the old form (a class, or {class, label_column}); "
                            "the new form writes {label, refers_to}")
    for key in ("period", "version_dimension"):
        block = raw.get(key)
        if isinstance(block, dict) and not {"label", "refers_to"} & set(block):
            raise mixed(f"{key} column {block.get('column')!r}", "carries no label and no refers_to")


def parse_refers_to(value: Any, where: str) -> tuple[str, str]:
    """`("class", URI)` or `("attribute", "")`. `refers_to` is `{class: <absolute http(s) URI>}` or the
    word `attribute`; anything else is refused, a CURIE included. ValueError names `where`."""
    if value == "attribute":
        return ("attribute", "")
    if isinstance(value, dict):
        if set(value) != {"class"}:
            raise ValueError(f"{where} refers_to is a mapping that holds exactly `class`; it carries "
                             f"{sorted(str(k) for k in value)}")
        uri = value["class"]
        if not isinstance(uri, str) or _URI.fullmatch(uri) is None:
            raise ValueError(f"{where} refers_to class {uri!r} is not an absolute http:// or https:// URI "
                             f"with no whitespace; a CURIE is not accepted in the new form")
        return ("class", uri)
    raise ValueError(f"{where} refers_to {value!r} is neither `{{class: <URI>}}` nor `attribute`")


def _label(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where} label {value!r} is not a non-empty string")
    return value.strip()


def _labelled(block: dict, key: str, column: Any) -> tuple[str, tuple[str, str]]:
    """`(label, refers_to)` of a new-form `period` or `version_dimension` block. ValueError names the key and column."""
    where = f"{key} column {column!r}"
    if "refers_to" not in block:
        raise ValueError(f"{where} declares no refers_to; the new form declares what it refers to, "
                         f"never by default")
    if "label" not in block:
        raise ValueError(f"{where} declares no label")
    return _label(block["label"], where), parse_refers_to(block["refers_to"], where)


def _parse_scope(scope: dict) -> tuple[Any, tuple[str, str]]:
    """The new form's `scope` mapping: exactly `column` and `refers_to`. `(column, refers_to)`."""
    if set(scope) != {"column", "refers_to"}:
        raise ValueError(f"scope column {scope.get('column')!r}: scope is a mapping that holds exactly `column` "
                         f"and `refers_to`; it carries {sorted(str(k) for k in scope)}")
    column = scope["column"]
    if not isinstance(column, str) or not column.strip():
        raise ValueError(f"scope column {column!r} is not a non-empty string")
    return column, parse_refers_to(scope["refers_to"], f"scope column {column!r}")


def _parse(raw: dict) -> DatasetContract:
    strict = _is_strict_new(raw)
    if strict:
        _refuse_mixed(raw)
    contract = _parse_fields(raw, strict)
    return replace(contract, form=_form_of(raw))


def _parse_fields(raw: dict, strict: bool) -> DatasetContract:
    contract_id = raw["contract_id"]
    types: dict[str, str] = {}
    required = []
    non_nullable = []
    personal = []
    additive: dict[str, tuple[str, ...]] = {}
    for col in raw["columns"]:
        name, kind = col["name"], col["type"]
        if kind not in TYPES:
            raise ValueError(f"column {name!r} has type {kind!r}; a contract declares one of {sorted(TYPES)}")
        if name in types:
            raise ValueError(f"column {name!r} is declared twice")
        types[name] = kind
        req = col.get("required", False)
        if not isinstance(req, bool):
            raise ValueError(f"column {name!r} has required {req!r}; it is true or false")
        if req:
            required.append(name)
        nullable = col.get("nullable", True)
        if not isinstance(nullable, bool):
            raise ValueError(f"column {name!r} has nullable {nullable!r}; it is true or false")
        if nullable is False:
            non_nullable.append(name)
        pd = col.get("personal_data", False)
        if not isinstance(pd, bool):
            raise ValueError(f"column {name!r} has personal_data {pd!r}; it is true or false")
        if pd:
            personal.append(name)
        over = col.get("additive_over")
        if over is not None:
            if not isinstance(over, list) or not all(isinstance(a, str) for a in over):
                raise ValueError(f"column {name!r} has additive_over {over!r}; it is a list of column names")
            additive[name] = tuple(over)
    for name, over in additive.items():
        undeclared_axes = sorted(a for a in over if a not in types)
        if undeclared_axes:
            raise ValueError(f"column {name!r} is additive over {undeclared_axes}, which no column declares")
    key, scope = tuple(raw["grain"]), raw.get("scope")
    scope_refers_to = None
    if strict and isinstance(scope, dict):
        scope, scope_refers_to = _parse_scope(scope)
    if scope is None:
        raise ValueError("declares no scope: a contract names its scope column, "
                         "or `none` when it has none")
    if scope == "none":
        if "none" in types:
            raise ValueError("declares `scope: none` and a column named `none`: "
                             "which is meant is ambiguous")
        scope = None
    scoped = () if scope is None else (scope,)
    dependencies = tuple((d["by"], tuple(d["determines"])) for d in raw.get("dependencies") or ())
    named = {*key, *scoped, *(c for by, cols in dependencies for c in (by, *cols))}
    undeclared = sorted(named - set(types))
    if undeclared:
        raise ValueError(f"grain, scope or dependencies name {undeclared}, which no column declares")
    for by, cols in dependencies:
        if not cols or by in cols:
            raise ValueError(f"the dependency on {by!r} must determine at least one column other than itself")
    # A personal column may be projected away for a caller not entitled to it, so nothing every
    # read needs may be one. Checked first: the remedy is to unmark it, never to make it required.
    bad = sorted(set(personal) & {*required, *named})
    if bad:
        raise ValueError(f"personal_data column(s) {bad} are required, or a grain, scope or dependency "
                         f"column; a personal column is read only by a caller entitled to it, so nothing "
                         f"every read needs may be one")
    # A check over a column the asset may lack would pass by skipping, so what the checks key on is required.
    optional = sorted({*key, *scoped, *(by for by, _ in dependencies)} - set(required))
    if optional:
        raise ValueError(f"grain, scope and every dependency's `by` must be required columns; {optional} are not")
    rules = raw.get("rules")
    if rules is None:
        rules = {}
    if not isinstance(rules, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v for k, v in rules.items()):
        raise ValueError(f"rules maps a rule id to its message; {rules!r} is not")
    period = raw.get("period")
    calendar = None
    period_column = None
    period_label = period_refers_to = None
    if period is not None:
        if not isinstance(period, dict):
            raise ValueError(f"period is a mapping; {period!r} is not")
        if "calendar" in period:
            calendar = period["calendar"]
            if not isinstance(calendar, str) or not calendar.strip():
                raise ValueError(f"period.calendar is a non-empty string; {calendar!r} is not")
        if "column" in period:
            period_column = period["column"]
            if not isinstance(period_column, str) or period_column not in types:
                raise ValueError(f"period.column {period_column!r} is not a declared column")
            if types[period_column] != "string":
                raise ValueError(f"period.column {period_column!r} is declared {types[period_column]!r}; "
                                 f"a period column is a string")
            if period_column not in non_nullable:
                raise ValueError(f"period.column {period_column!r} is nullable; a period column is declared "
                                 f"nullable: false")
        if strict:
            period_label, period_refers_to = _labelled(period, "period", period_column)
    version_column, versions, version_labels = _parse_version(raw.get("version_dimension"), types, key, strict)
    version_label = version_refers_to = None
    if strict and version_column is not None:
        version_label, version_refers_to = _labelled(raw["version_dimension"], "version_dimension", version_column)
    status_column = _parse_status_period(raw.get("status_period"), types, non_nullable, scope, dependencies)
    currency = _parse_currency(raw["currency"]) if "currency" in raw else None
    hierarchy = _parse_hierarchy(raw.get("hierarchy"), types, non_nullable, scope, set(personal), dependencies)
    decls: tuple[tuple[str, str, tuple[str, str]], ...] = ()
    if strict:
        dimensions, dimension_labels, decls = _parse_dimensions_new(
            raw.get("dimensions"), types, set(personal), dependencies)
        declared = {c for c, _, _ in decls}
        missing = [c for c in dict.fromkeys([*hierarchy, *(k for k in key if k not in (scope, period_column, version_column))])
                   if c not in declared]
        if missing:
            raise ValueError(f"dimensions has no entry for column(s) {missing}; every hierarchy level and every "
                             f"extra grain key (a grain column that is not the scope, the period or the version) "
                             f"declares a label and what it refers to")
    else:
        dimensions, dimension_labels = _parse_dimensions(raw.get("dimensions"), types, set(personal), dependencies)
    roles = _parse_roles(raw.get("roles"), types, set(personal))
    return DatasetContract(contract_id=contract_id, types=types, required=tuple(required),
                           key=key, scope=scope, dependencies=dependencies, rules=dict(rules),
                           non_nullable=tuple(non_nullable), personal=frozenset(personal),
                           calendar=calendar, version_column=version_column, versions=versions,
                           period_column=period_column, additive_over=additive,
                           status_column=status_column, currency=currency, hierarchy=hierarchy, dimensions=dimensions,
                           roles=roles, version_labels=version_labels,
                           dimension_labels=dimension_labels, scope_refers_to=scope_refers_to,
                           period_label=period_label, period_refers_to=period_refers_to,
                           version_label=version_label, version_refers_to=version_refers_to,
                           dimension_decls=decls)


def _determined_by(dependencies: tuple[tuple[str, tuple[str, ...]], ...], column: str) -> frozenset[str]:
    return frozenset(by for by, cols in dependencies if column in cols)


def _parse_currency(value: Any) -> str:
    """The optional top-level `currency`: three capital ASCII letters, else ValueError."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z]{3}", value):
        raise ValueError(f"currency {value!r} is not a three-letter currency code (ISO 4217), e.g. EUR; "
                         f"a scaled unit such as kUSD and a word such as hours are not currencies, "
                         f"and a contract that declares none leaves `currency` out")
    return value


def _parse_status_period(value: Any, types: dict[str, str], non_nullable: list[str], scope: str | None,
                         dependencies: tuple[tuple[str, tuple[str, ...]], ...]) -> str | None:
    """The optional top-level `status_period`: the column naming the period the scope's data is
    reported through, else None. ValueError names the key and the column."""
    if value is None:
        return None
    if not isinstance(value, str) or value not in types:
        raise ValueError(f"status_period {value!r} is not a declared column")
    if types[value] != "string":
        raise ValueError(f"status_period {value!r} is declared {types[value]!r}; a status period column is a string")
    if value not in non_nullable:
        raise ValueError(f"status_period {value!r} is nullable; a status period column is declared nullable: false")
    if scope is None:
        raise ValueError(f"status_period {value!r} is declared under `scope: none`; a status period is "
                         f"one value of a scope, so the contract names its scope")
    if scope not in _determined_by(dependencies, value):
        raise ValueError(f"status_period {value!r} is not declared determined by the scope {scope!r}; "
                         f"a dependency on the scope must determine it")
    return value


def _parse_dimensions(value: Any, types: dict[str, str], personal: set[str],
                      dependencies: tuple[tuple[str, tuple[str, ...]], ...] = ()
                      ) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    """The optional top-level `dimensions`: a mapping of a declared column to the class its values
    are members of, in declared order; else `()`. The class is a string here (this reader knows no
    engine's classes), or `{class, label_column}`. A personal column is refused: its values would
    become the labels every viewer of a program is offered. Returns `((column, class), ...)` and
    `((column, label_column), ...)`. ValueError names the key and the column."""
    if value is None:
        return (), ()
    if not isinstance(value, dict) or not value:
        raise ValueError(f"dimensions is a mapping of column to class; {value!r} is not")
    classes: list[tuple[str, str]] = []
    labels: list[tuple[str, str]] = []
    for col, cls in value.items():
        if not isinstance(col, str) or col not in types:
            raise ValueError(f"dimensions column {col!r} is not a declared column")
        if col in personal:
            raise ValueError(f"dimensions column {col!r} is personal data; a dimension's values are "
                             "offered as members, so a dimension column is never personal")
        label_col = None
        if isinstance(cls, dict):
            unknown = sorted(str(k) for k in set(cls) - {"class", "label_column"})
            if unknown or set(cls) != {"class", "label_column"}:
                raise ValueError(f"dimensions column {col!r} is a mapping that holds exactly `class` and "
                                 f"`label_column`; it carries {sorted(str(k) for k in cls)}")
            label_col, cls = cls["label_column"], cls["class"]
            if not isinstance(label_col, str) or label_col not in types:
                raise ValueError(f"dimensions column {col!r} names label_column {label_col!r}, which is not "
                                 f"a declared column")
            if label_col in personal:
                raise ValueError(f"dimensions column {col!r} names label_column {label_col!r}, which is "
                                 "personal data; a label is shown to everyone who sees the value")
            if col not in _determined_by(dependencies, label_col):
                raise ValueError(f"dimensions column {col} names label_column {label_col}, which no dependency "
                                 f"says {col} determines; two rows could give one value two labels")
        if not isinstance(cls, str) or not cls.strip():
            raise ValueError(f"dimensions column {col!r} names a class that is not a non-empty string")
        classes.append((col, cls))
        if label_col is not None:
            labels.append((col, label_col))
    return tuple(classes), tuple(labels)


def _parse_dimensions_new(value: Any, types: dict[str, str], personal: set[str],
                          dependencies: tuple[tuple[str, tuple[str, ...]], ...] = ()
                          ) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...],
                                     tuple[tuple[str, str, tuple[str, str]], ...]]:
    """The new form's top-level `dimensions`: a mapping of a declared column to `{label, refers_to}`
    and optionally `label_column`, in declared order. Returns `((column, class URI), ...)` of the
    CLASS entries only (an `attribute` is not a class member), `((column, label_column), ...)` and
    `((column, label, refers_to), ...)` of every entry. ValueError names the key and the column."""
    if value is None:
        return (), (), ()
    if not isinstance(value, dict) or not value:
        raise ValueError(f"dimensions is a mapping of column to {{label, refers_to}}; {value!r} is not")
    classes: list[tuple[str, str]] = []
    labels: list[tuple[str, str]] = []
    decls: list[tuple[str, str, tuple[str, str]]] = []
    for col, entry in value.items():
        if not isinstance(col, str) or col not in types:
            raise ValueError(f"dimensions column {col!r} is not a declared column")
        if col in personal:
            raise ValueError(f"dimensions column {col!r} is personal data; a dimension's values are "
                             "offered as members, so a dimension column is never personal")
        where = f"dimensions column {col!r}"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} is a mapping of label, refers_to and optionally label_column; {entry!r} is not")
        unknown = sorted(str(k) for k in set(entry) - {"label", "refers_to", "label_column"})
        if unknown:
            raise ValueError(f"{where} carries {unknown}; it holds label, refers_to and optionally label_column only")
        if "refers_to" not in entry:
            raise ValueError(f"{where} declares no refers_to; it never defaults to `attribute`")
        if "label" not in entry:
            raise ValueError(f"{where} declares no label")
        label = _label(entry["label"], where)
        refers_to = parse_refers_to(entry["refers_to"], where)
        if "label_column" in entry:
            label_col = entry["label_column"]
            if not isinstance(label_col, str) or label_col not in types:
                raise ValueError(f"{where} names label_column {label_col!r}, which is not a declared column")
            if label_col in personal:
                raise ValueError(f"{where} names label_column {label_col!r}, which is personal data; "
                                 "a label is shown to everyone who sees the value")
            if col not in _determined_by(dependencies, label_col):
                raise ValueError(f"{where} names label_column {label_col}, which no dependency "
                                 f"says {col} determines; two rows could give one value two labels")
            labels.append((col, label_col))
        if refers_to[0] == "class":
            classes.append((col, refers_to[1]))
        decls.append((col, label, refers_to))
    return tuple(classes), tuple(labels), tuple(decls)


def _parse_roles(value: Any, types: dict[str, str], personal: set[str]) -> tuple[tuple[str, str], ...] | None:
    """The optional top-level `roles`: a mapping of a role word to the declared column that plays it,
    in declared order; else `None`. The shape only: which words exist is the reading engine's.
    ValueError names the key and the word or column."""
    if value is None:
        return None
    if not isinstance(value, dict) or not value:
        raise ValueError(f"roles is a non-empty mapping of role word to column; {value!r} is not")
    seen: dict[str, str] = {}
    for word, col in value.items():
        if not isinstance(word, str) or not word.strip():
            raise ValueError(f"roles key {word!r} is not a non-empty string")
        if not isinstance(col, str) or not col.strip():
            raise ValueError(f"roles {word!r} names a column that is not a non-empty string")
        if col not in types:
            raise ValueError(f"roles {word!r} names column {col!r}, which is not a declared column")
        if col in personal:
            raise ValueError(f"roles {word!r} names column {col!r}, which is personal data; "
                             "a role column is never personal")
        if col in seen:
            raise ValueError(f"roles {seen[col]!r} and {word!r} both name column {col!r}; "
                             "one column plays one role")
        seen[col] = word
    return tuple((w, c) for w, c in value.items())


def _parse_hierarchy(value: Any, types: dict[str, str], non_nullable: list[str], scope: str | None,
                     personal: set[str],
                     dependencies: tuple[tuple[str, tuple[str, ...]], ...]) -> tuple[str, ...]:
    """The optional top-level `hierarchy`: the breakdown's level columns, top first, below the
    scope; else `()`. ValueError names the key and the column."""
    if value is None:
        return ()
    if (not isinstance(value, list) or len(value) < 2 or not all(isinstance(c, str) for c in value)
            or len(set(value)) != len(value)):
        raise ValueError(f"hierarchy is a list of at least 2 distinct column names; {value!r} is not")
    for col in value:
        if col not in types:
            raise ValueError(f"hierarchy column {col!r} is not a declared column")
        if types[col] != "string":
            raise ValueError(f"hierarchy column {col!r} is declared {types[col]!r}; a level column is a string")
        if col not in non_nullable:
            raise ValueError(f"hierarchy column {col!r} is nullable; a level column is declared nullable: false")
        if col == scope:
            raise ValueError(f"hierarchy column {col!r} is the scope; the levels are below the scope")
        if col in personal:  # cannot fire today: the reader refuses a personal column in a dependency first
            # (test_a_nullable_or_personal_hierarchy_column_is_refused); kept as defence.
            raise ValueError(f"hierarchy column {col!r} is personal data; a level column is never personal")
    last = value[-1]
    undetermined = [c for c in value[:-1] if last not in _determined_by(dependencies, c)]
    if undetermined:
        raise ValueError(f"hierarchy column {last!r} (the last) is not declared to determine {undetermined}; "
                         f"the last level determines every other; a middle level's name may repeat under different parents")
    return tuple(value)


def _parse_version(version: Any, types: dict[str, str], key: Any, strict: bool = False
                   ) -> tuple[str | None, tuple[str, ...], tuple[str, ...]]:
    """`(column, values, labels)` of the optional `version_dimension` block, else `(None, (), ())`.
    An item of `values` is a string (its own label) or `{value, label}`. ValueError."""
    if version is None:
        return None, (), ()
    if not isinstance(version, dict):
        raise ValueError(f"version_dimension is a mapping of column and values; {version!r} is not")
    known = {"column", "values", "label", "refers_to"} if strict else {"column", "values"}
    unknown = sorted(str(k) for k in set(version) - known)
    if unknown:
        raise ValueError(f"version_dimension carries {unknown}; it holds "
                         + ("column, label, refers_to and values only" if strict else "column and values only"))
    column, values = version.get("column"), version.get("values")
    if not isinstance(column, str) or column not in types:
        raise ValueError(f"version_dimension.column {column!r} is not a declared column")
    if types[column] != "string":
        raise ValueError(f"version_dimension.column {column!r} is declared {types[column]!r}; a version column is a string")
    if column not in key:
        raise ValueError(f"version_dimension.column {column!r} is not in grain; each version's rows are one grain "
                         f"apart, so the key holds the version column")
    if not isinstance(values, list) or not values:
        raise ValueError("version_dimension.values is a non-empty list of strings")
    labels: list[str] = []
    values_out: list[str] = []
    for item in values:
        v = item
        if isinstance(item, dict):
            if set(item) != {"value", "label"}:
                raise ValueError(f"version_dimension.values holds the mapping {item!r}; a mapping carries "
                                 f"exactly `value` and `label`")
            v, label = item["value"], item["label"]
            if not isinstance(label, str) or not label.strip():
                raise ValueError(f"version_dimension.values label for {v!r} is not a non-empty string")
        else:
            label = None
        if isinstance(v, bool):
            raise ValueError(f"version_dimension.values holds the boolean {v!r}; a version is a string, so quote it")
        if isinstance(v, int):
            raise ValueError(f"version_dimension.values holds the number {v!r}; a version is a string, so quote it")
        if isinstance(v, float):
            raise ValueError(f"version_dimension.values holds the float {v!r}; a version is a string, so quote it")
        if isinstance(v, datetime.date):
            raise ValueError(f"version_dimension.values holds the date {v.isoformat()}; a version is a string, so quote it")
        if not isinstance(v, str) or not v.strip():
            raise ValueError("version_dimension.values holds only non-empty strings")
        labels.append(v if label is None else label)
        values_out.append(v)
    if len(set(values_out)) != len(values_out):
        raise ValueError("version_dimension.values repeats a value")
    return column, tuple(values_out), tuple(labels)


class ContractViolation(Exception):
    """The asset's rows break the column contract. Carries the rule, never a row's value."""

    def __init__(self, rule: str, message: str):
        super().__init__(message)
        self.rule = rule
        self.message = message


def _type_checks():
    import polars as pl

    return {
        "string": lambda d: d == pl.String,
        "numeric": lambda d: d.is_numeric(),
        "integer": lambda d: d.is_integer(),
        "float": lambda d: d.is_float(),
        "boolean": lambda d: d == pl.Boolean,
        "date": lambda d: d == pl.Date,
        # an instant, always UTC: a naive datetime is the wrong type, never assumed to be UTC
        "timestamp": lambda d: isinstance(d, pl.Datetime) and d.time_zone in ("UTC", "Etc/UTC"),
        "array<string>": lambda d: isinstance(d, (pl.List, pl.Array)) and d.inner == pl.String,
    }


def _is_type(dtype: Any, kind: str) -> bool:
    return _type_checks()[kind](dtype)


def check_contract_schema(schema: Any, contract: Any, named: tuple[str, ...],
                          released=frozenset()) -> list[str]:
    """The columns a read selects: every column the contract declares that the asset carries, less
    the personal_data columns withheld (every one the reading engine did not name in `released`).

    Every required column, and every column the row `named`, must be present (`missing_column`),
    and every declared column the asset carries must be of its declared type (`wrong_type`), whether
    or not the row reads it: the key and the dependencies are checked over columns the row may never
    name. The type check still covers a withheld column (a dtype is schema metadata, not a value). A
    row naming a withheld personal column is refused `personal_data`; a release names only personal
    columns (ValueError), and nothing in this module releases one (ruled 2026-11-14)."""
    released = frozenset(released)
    if released - contract.personal:
        raise ValueError(f"released {sorted(released - contract.personal)} are not personal_data columns "
                         f"of {contract.contract_id!r}")
    hidden = set(withheld(contract, released))
    personal = [c for c in dict.fromkeys(named) if c in hidden]
    if personal:
        raise ContractViolation("personal_data", "the row names personal_data column(s) not released: "
                                + ", ".join(personal))
    missing = [c for c in dict.fromkeys((*contract.required, *named)) if c not in schema]
    if missing:
        raise ContractViolation("missing_column", "missing column(s): " + ", ".join(missing))
    present = [c for c in contract.types if c in schema]
    bad = [c for c in present if not _is_type(schema[c], contract.types[c])]
    if bad:
        raise ContractViolation("wrong_type", "column(s) of the wrong type: " + ", ".join(bad))
    return [c for c in present if c not in hidden]


def check_contract_values(df: Any, contract: Any) -> None:
    """The values of one read's rows: a null in a column declared `nullable: false` is `null_value`;
    a NaN or infinity in a column declared `numeric` or `float` is `non_finite`. Checked over every
    such column the frame carries, whether or not the reading row names it (ruled 2026-11-10 and
    2026-11-16). A message names the column, never a value."""
    for c in contract.non_nullable:
        if c in df.columns and df[c].null_count():
            raise ContractViolation("null_value", f"null value(s) in column {c}")
    for c, kind in contract.types.items():
        if kind in ("numeric", "float") and c in df.columns:
            # a numeric column may arrive as an integer or decimal dtype, which holds no NaN
            if df[c].dtype.is_float() and not df[c].is_finite().all():
                raise ContractViolation("non_finite", f"non-finite number(s) in column {c}")


def check_contract_rows(df: Any, contract: Any, *, projected: bool = False) -> None:
    """The values (`check_contract_values`) first, then the key and the dependencies, over the rows
    of one read: one scope value's rows, or the whole asset under `scope: none`. A message names the
    columns, never a value.

    A dependency is held WITHIN EACH VERSION when the contract declares versions and the frame carries the
    version column (ruled 2026-12-03): a re-baselined budget, or a work package moved to another account in
    a later version, is not a broken row. The version column is in the key, so every whole-row read carries
    it. A dependency that determines the version column itself is held over the whole frame, because within
    one version it could never fail. A projected frame without the version column is held over the whole
    frame too: it cannot tell two versions apart, so it refuses.

    `projected=True` is for a read that selected only the columns it names (engine-fin's lookups).
    Such a frame may lack the whole key, or a dependency's `by`; those checks then hold over the
    columns it carries. The default is the whole-row read: a missing key column is an error there,
    never a skipped check."""
    import polars as pl

    check_contract_values(df, contract)
    whole_key = not projected or all(k in df.columns for k in contract.key)
    if whole_key and df.select(list(contract.key)).is_duplicated().any():
        raise ContractViolation("duplicate_key", f"more than one row for one ({', '.join(contract.key)})")
    for by, determined in contract.dependencies:
        present = [c for c in determined if c in df.columns]
        if not present or (projected and by not in df.columns):
            continue
        version = contract.version_column
        for c in present:
            within = [by, version] if version in df.columns and version not in (by, c) else [by]
            if (df.group_by(within).agg(pl.col(c).n_unique())[c] > 1).any():
                raise ContractViolation("not_determined_by",
                                        f"{c} is not determined by {by}: one {by} carries more than one {c}")


#: The declared types a value (numeric) role accepts. A string role accepts "string" only.
NUMBER_TYPES = frozenset({"numeric", "integer", "float"})


def undeclared(contract: DatasetContract, columns) -> list[str]:
    """The columns of `columns` the contract does not declare, sorted."""
    return sorted(c for c in columns if c not in contract.types)


def not_of(contract: DatasetContract, columns, kinds) -> list[str]:
    """The declared columns of `columns` whose declared type is not one of `kinds`, sorted."""
    return sorted(c for c in columns if c in contract.types and contract.types[c] not in kinds)


def nullable(contract: DatasetContract, columns) -> list[str]:
    """The declared columns of `columns` the contract does not declare `nullable: false`, sorted."""
    return sorted(c for c in columns if c in contract.types and c not in contract.non_nullable)
