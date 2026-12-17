"""The finance inputs resolver: a declared measure computed over rows read, as the caller, from
ONE catalogued asset. Design: docs/plans/fin-inputs-resolver.md.

Everything here is inert until `FIN_DATASET_URN` is set. Unset, this module imports nothing heavy
(polars and the client are imported inside functions), reads nothing, and `main` answers from
the in-process seed exactly as before.

THE SHAPE. `read_rows` takes the reader (`main`'s ticketed reader), asks it for a LazyFrame,
filters it to the one program (and the window, if one was asked for), selects the fixed columns
and caps the row count, all before a row is collected. `state_from_rows` is PURE over the
collected frame: it enforces the column contract and builds a real `FinanceState`, so
`measure_verbs.run_declared` runs over it unchanged.

NOTHING HERE NAMES A PROGRAM, CUSTOMER OR DOMAIN. The asset is a URN from the environment and
the columns are the contract's fixed names.

NO MESSAGE HERE CARRIES A ROW'S VALUE. A contract violation names the rule and the column, never
the money or the identifier that broke it.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import time
from contextvars import ContextVar
from decimal import Decimal
from typing import Any, Callable, Mapping, NamedTuple, Optional

from fastapi import HTTPException, Request

try:  # flat in the image (/app), packaged in the repo — the same two-way import `main` uses
    from entities import (
        ControlAccount, FinanceState, NotInModel, PeriodFact, Program, WorkPackage,
    )
except ImportError:
    from agent_fleet.finance_agent.entities import (
        ControlAccount, FinanceState, NotInModel, PeriodFact, Program, WorkPackage,
    )

try:  # the built-ins' tables (the undeclared currency), with the same two-way import
    import measures as _measures
except ImportError:
    from agent_fleet.finance_agent import measures as _measures

try:  # the declared fiscal calendars, with the same two-way import
    import fiscal_calendar as _fiscal_calendar
except ImportError:
    from agent_fleet.finance_agent import fiscal_calendar as _fiscal_calendar

try:  # the shared group-by helpers, with the same two-way import
    import grouping as _grouping
except ImportError:
    from agent_fleet.finance_agent import grouping as _grouping

try:  # the shared contract reader: /app/utils in the image, agent_fleet/utils in the repo
    from utils import dataset_contracts as _contracts
    from utils.dataset_contracts import (
        ContractViolation, check_contract_rows, check_contract_schema, check_contract_values,
    )
except ImportError:
    from agent_fleet.utils import dataset_contracts as _contracts
    from agent_fleet.utils.dataset_contracts import (
        ContractViolation, check_contract_rows, check_contract_schema, check_contract_values,
    )

#: engine-fin's own refusals, beyond the shared reader's (`dataset_contracts.RULES`). The key, the
#: dependencies, nulls and non-finite values are the named contract's, refused by the shared
#: reader's ids.
RULES = frozenset({
    "other_program_rows", "period_outside_calendar", "varies_within_path", "version_outside_list",
})
URN_ENV = "FIN_DATASET_URN"
CONTRACT_ENV = "FIN_DATASET_CONTRACT"
BANNER_ENV = "FIN_DATASET_BANNER"
GATEWAY_ENV = "CENTRAL_GATEWAY_URL"
MAX_ROWS_ENV = "FIN_ASSET_MAX_ROWS"
DEFAULT_MAX_ROWS = 100_000
DRILL_MAX_ROWS_ENV = "FIN_DRILL_MAX_ROWS"    # the most rows one drill DOWNLOAD serves (a page has no cap)
DEFAULT_DRILL_MAX_ROWS = 10_000
URN_PREFIX = "urn:li:dataset:"
PERIOD_BASES = ("period", "cumulative")    # a flow row's `basis`: the one period, or the program through it
#: What a series point's figure was computed from, as a row's `render.series[].evidence` declares it
#: (only a declaration can name it): the point's own period's rows, every row of the calendar up to
#: and including it, or all the program's rows in the read.
EVIDENCE_PERIOD, EVIDENCE_THROUGH, EVIDENCE_PROGRAM = "period", "through", "program"
EVIDENCE_WORDS = (EVIDENCE_PERIOD, EVIDENCE_THROUGH, EVIDENCE_PROGRAM)
#: The finance namespace, STATED ONCE: `main.FIN` is this, and a contract's `fin:X` CURIE expands with it.
FIN = "http://invincible-agent/fin#"
FIN_CURIE = "fin:"

#: The classes the engine can resolve (`main._RESOLVABLE`'s keys). Held HERE as well as registered by `main`
#: (which refuses a boot where the two differ), because `main` imports the seed before it builds its map and
#: the seed reads the contract at import: an empty set there would refuse every class a contract names.
#: A contract's `dimensions` class, and its scope, period and version classes, must be one.
_resolvable: frozenset[str] = frozenset(FIN + name for name in (
    "Program", "ControlAccount", "WorkPackage", "WBSElement", "OBSElement", "FundingLine", "Version", "FiscalPeriod"))


def register_resolvable(classes) -> None:
    """Called once by `main`, with the keys of its `_RESOLVABLE` map."""
    global _resolvable
    _resolvable = frozenset(classes)


def expand_class(curie: str) -> str:
    """`fin:X` as the full class URI `_RESOLVABLE` is keyed by; any other string is returned as it
    is, so it names no resolvable class and is refused where it is checked."""
    return FIN + curie[len(FIN_CURIE):] if curie.startswith(FIN_CURIE) else curie

#: engine-fin's ROLES: the columns its `FinanceState` is built from. The contract the deployment
#: names (`FIN_DATASET_CONTRACT`) must declare them (`contract_problems`); they no longer fix what
#: the read selects, which is every column that contract declares and the asset carries.
STRING_COLUMNS: tuple[str, ...] = (
    "program_id", "program_name", "control_account", "work_package", "period",
)
NUMERIC_COLUMNS: tuple[str, ...] = ("program_bac", "bcws", "bcwp", "acwp")
COLUMNS: tuple[str, ...] = STRING_COLUMNS + NUMERIC_COLUMNS
#: The roles the shape of the read rests on: the column a read is scoped by, the pair one row
#: holds, and the columns that must each be determined by one other.
SCOPE_ROLE = "program_id"
GRAIN_ROLES = frozenset({"work_package", "period"})
DETERMINED_ROLES: tuple[tuple[str, str], ...] = (
    ("program_name", "program_id"), ("program_bac", "program_id"), ("control_account", "work_package"),
)

#: The `FinanceState` collections the contract's columns fill. Every other one is `uncarried`, and
#: so is every entity field no column names (account and package BAC, WBS, OBS, technique): those
#: are None, never a placeholder, because the built-ins read this state too (ruled 2026-11-08) and
#: show those fields. `check_consistency` does not run on an asset state.
CARRIED: tuple[str, ...] = ("programs", "control_accounts", "work_packages", "facts")


class AssetState(FinanceState):
    """A `FinanceState` the contract's columns filled. The collections they do not fill are `uncarried`."""
    uncarried = frozenset(f.name for f in dataclasses.fields(FinanceState) if f.name not in CARRIED)
    #: The frame this state's facts came from (after any account narrowing), set by
    #: `state_from_rows`. Not a dataclass field: equality, `uncarried` and `with_uncarried_from`
    #: never see it. The drill counts a ranked row's rows from it, so a count and an amount are
    #: from one read.
    frame = None


def with_uncarried_from(state: AssetState, seed: FinanceState) -> FinanceState:
    """`state`'s carried collections with every `uncarried` one taken from `seed` (one program's
    narrowed seed): the one state a mixed export computes over, where a `source: seed` measure
    (ruled 2026-11-09) reads what the contract does not carry. A plain `FinanceState`, so nothing
    in it is uncarried any more; the carried collections are the asset's, never the seed's."""
    return FinanceState(**{f.name: getattr(seed if f.name in state.uncarried else state, f.name)
                           for f in dataclasses.fields(FinanceState)})

# ── the logger ──────────────────────────────────────────────────────────────────────────
# engine-fin configures no logging, so a bare `logging.getLogger(...).info(...)` is dropped at
# the root's WARNING level. This logger carries its own INFO handler so the timing line prints
# with no root configuration. `propagate` is off so a deployment that DOES configure the root
# does not print every line twice.
log = logging.getLogger("engine_fin.asset_inputs")
if not log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    log.addHandler(_handler)
    log.setLevel(logging.INFO)
    log.propagate = False


# ── outcomes ────────────────────────────────────────────────────────────────────────────

class AssetDenied(Exception):
    """The gate refused this caller the asset."""


class AssetUnavailable(Exception):
    """The read could not be completed: the mesh was unreachable or the scan failed."""


class AssetTooLarge(Exception):
    def __init__(self, max_rows: int):
        super().__init__(f"the asset holds more than {max_rows} rows for this request")
        self.max_rows = max_rows


# ── configuration ───────────────────────────────────────────────────────────────────────

def dataset_urn() -> Optional[str]:
    """The asset to read, or None: unset (or blank) means the seed answers."""
    return (os.environ.get(URN_ENV) or "").strip() or None


def dataset_contract_id() -> Optional[str]:
    """The contract the read is held to, named by the deployment, or None when unset."""
    return (os.environ.get(CONTRACT_ENV) or "").strip() or None


def dataset_banner() -> str:
    return (os.environ.get(BANNER_ENV) or "").strip()


def max_rows() -> int:
    raw = (os.environ.get(MAX_ROWS_ENV) or "").strip()
    return int(raw) if raw else DEFAULT_MAX_ROWS


def drill_max_rows() -> int:
    """The cap on one drill download (`FIN_DRILL_MAX_ROWS`, default 10000). Unset, it is the default
    or, where the read cap is set lower, the read cap: a default must not refuse a deployment that
    only lowered `FIN_ASSET_MAX_ROWS`. It is separate from the read cap because a download cap equal
    to the read cap could never fire: the read refuses first."""
    raw = (os.environ.get(DRILL_MAX_ROWS_ENV) or "").strip()
    return int(raw) if raw else min(DEFAULT_DRILL_MAX_ROWS, max_rows())


#: ADR-0065:133 rules that `data_provenance` carries the dataset URN, an as-of and a ticket id.
#: The broker's ticket carries `ticket_id`, `issued_at` and `as_of` (dag-tools 0.13.0, #31), and
#: `get_dataframe_with_ticket` hands back its receipt beside the frame. `main.mesh_ticketed_read`
#: returns that pair, and every asset answer cites the receipt of the read it computed over. A
#: receipt that names no ticket id (a broker that issues none) still says the ticket is pending
#: rather than inventing one (ruled 2026-11-08), byte for byte this text. The URN stays last: the
#: live leg reads `Source: <urn>` as the suffix.
TICKET_PENDING = "(ticket: pending)"

#: Ruled 2026-11-20 (architect, via Chris): "when an as-of is unavailable, say so; never show a
#: blank or a stale date as current." A receipt without an as-of says this, never nothing, with
#: the broker's reason when the receipt carries one (`as_of_unavailable`: dag-tools' client
#: allowlists it, and the broker sets one of four constant tokens, e.g.
#: `no_reader_for_source_type`). The broker never fills a missing as-of with the issue time, and
#: neither does this clause.
AS_OF_UNAVAILABLE = "as-of unavailable"

#: The broker's `as_of_source` for a version the producer advertised when the broker LOADED, not
#: one read when this ticket was issued: it may be stale, so the clause labels it rather than
#: showing it as current. `read_at_authorize`, and a receipt with no source (a broker before
#: dag-tools 0.13.0 stamped none), cite the as-of bare.
AS_OF_ADVERTISED_AT_LOAD = "advertised_at_load"


def ticket_clause(receipt: Mapping[str, Any]) -> str:
    """The receipt as the provenance clause: its as-of and its ticket id. Nothing is claimed that
    the receipt does not say, and nothing it lacks is left blank: an absent as-of is said to be
    unavailable (with the broker's reason, if given), an as-of advertised at load is labelled so,
    and an absent id is `pending`. A receipt with neither ends in exactly `TICKET_PENDING`."""
    as_of, ticket_id = receipt.get("as_of"), receipt.get("ticket_id")
    ticket = f"ticket: {ticket_id}" if ticket_id else "ticket: pending"
    if not as_of:
        reason = receipt.get("as_of_unavailable")
        said = f"{AS_OF_UNAVAILABLE}: {reason}" if reason else AS_OF_UNAVAILABLE
        return f"({said}) ({ticket})"
    if receipt.get("as_of_source") == AS_OF_ADVERTISED_AT_LOAD:
        return f"(as of {as_of}, advertised at load, not read for this ticket; {ticket})"
    return f"(as of {as_of}, {ticket})"


def provenance(urn: str, receipt: Mapping[str, Any], version: Optional[str] = None) -> str:
    """The `data_provenance` an asset answer carries: the operator's banner, the ticket of the read
    the answer computed over (`receipt`, the client's) and the URN. An answer over a dataset that
    declares versions says which one it read; one that does not is byte-for-byte what it was."""
    said = "" if version is None else f" Read: version {version}."
    return f"{dataset_banner()} {ticket_clause(receipt)} Source: {urn}{said}"


def period_phrase(period: str, basis: str) -> str:
    """How an answer states the periods it read: "period P7 alone", or "period P7, cumulative"."""
    return f"period {period} alone" if basis == "period" else f"period {period}, {basis}"


def dataset_provenance(banner: str, urn: str, receipt: Mapping[str, Any],
                       period: "tuple[str, str] | None" = None, version: Optional[str] = None) -> str:
    """`provenance` for a dataset-kind row, whose banner is the row's own, not the environment's.
    A row that read one period, or the program through it, says so (`period` is `(period, basis)`),
    so a period total is never read as the whole program's. A row that read one version says which, as
    `provenance` does; without one the string is byte-for-byte what it was."""
    read = f" Read: {period_phrase(*period)}." if period else ""
    said = "" if version is None else f" Read: version {version}."
    return f"{banner} {ticket_clause(receipt)}{read} Source: {urn}{said}"


def _load_client() -> tuple[Any, type, type]:
    """THE SEAM: `(CortexDataClient, NotEntitled, MeshUnavailable)`. Tests replace this function;
    nothing replaces a module in `sys.modules`. Imported here and nowhere else, so an unset
    flag imports neither the client nor polars."""
    from dag_tools.cortex_data.client import CortexDataClient
    from dag_tools.cortex_data.identity import MeshUnavailable, NotEntitled
    return CortexDataClient, NotEntitled, MeshUnavailable


def check_config() -> None:
    """Raise at boot when the flag is set and the deployment cannot honour it.

    Unset is the common case and costs nothing. Set, everything the read needs must already be
    true, because the alternative is a first request that fails (or, worse, answers from
    somewhere else) in front of a user."""
    urn = dataset_urn()
    if urn is None:
        return
    problems: list[str] = []
    declared: list[str] = []
    try:
        declared = sorted(_fiscal_calendar.declared_calendars())
    except _fiscal_calendar.FiscalCalendarError as exc:
        problems.append(str(exc))
    else:
        if not declared:
            problems.append(f"no fiscal calendar is declared ({_fiscal_calendar._ENV}); "
                            "the dataset's periods are read in one")
    if not urn.startswith(URN_PREFIX) or len(urn) == len(URN_PREFIX):
        problems.append(f"{URN_ENV} is not a '{URN_PREFIX}...' URN")
    if not dataset_banner():
        problems.append(f"{BANNER_ENV} is required: it is what stops a synthetic asset reading as real")
    if not (os.environ.get(GATEWAY_ENV) or "").strip():
        problems.append(f"{GATEWAY_ENV} is required")
    raw = (os.environ.get(MAX_ROWS_ENV) or "").strip()
    if raw:
        try:
            if int(raw) < 1:
                raise ValueError
        except ValueError:
            problems.append(f"{MAX_ROWS_ENV} must be a positive integer")
    raw = (os.environ.get(DRILL_MAX_ROWS_ENV) or "").strip()
    if raw:
        try:
            if not 1 <= int(raw) <= max_rows():
                raise ValueError
        except ValueError:
            problems.append(f"{DRILL_MAX_ROWS_ENV} must be a positive integer no larger than {MAX_ROWS_ENV}")
    contract_id = dataset_contract_id()
    if contract_id is None:
        problems.append(f"{CONTRACT_ENV} is required: it names the contract the read is held to")
    else:
        try:
            contract = _contracts.load_contract(contract_id)
        except Exception as exc:  # ValueError names it; a malformed file raises YAML, Key or TypeError
            problems.append(f"{CONTRACT_ENV} {contract_id!r} cannot be loaded ({type(exc).__name__}: {exc})")
        else:
            problems.extend(contract_problems(contract))
            if contract.currency is None:
                log.warning("contract %r declares no currency; its amounts are labelled USD for one release; "
                            "declare `currency:` (a three-letter code) in the contract", contract_id)
            if declared:  # none, or a broken file, is already a problem above
                try:
                    _fiscal_calendar.calendar_for(contract.calendar)
                except _fiscal_calendar.FiscalCalendarError as exc:
                    problems.append(f"contract {contract_id!r}: {exc}")
    try:
        _load_client()
    except Exception as exc:  # ImportError, or a transitive import failing
        problems.append(f"the mesh read client cannot be imported ({type(exc).__name__})")
    if problems:
        raise RuntimeError(f"{URN_ENV} is set but the deployment cannot honour it: " + "; ".join(problems))


# ── the caller's bearer ─────────────────────────────────────────────────────────────────

_BEARER: "ContextVar[Optional[str]]" = ContextVar("engine_fin_asset_bearer", default=None)


def current_bearer() -> Optional[str]:
    """The inbound request's bearer token, or None when there is none or no request."""
    return _BEARER.get()


async def capture_bearer(request: Request) -> None:
    """App dependency: publish the request's bearer so a read three frames down can pass it on
    (the SDK's technique for the caller). Set on EVERY request, to None when absent, so a value
    can never outlive the request that carried it. Never logged."""
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    _BEARER.set(token.strip() or None if scheme.lower() == "bearer" else None)


# ── the contract ────────────────────────────────────────────────────────────────────────

def contract_problems(contract: Any) -> list[str]:
    """What keeps `contract` from carrying engine-fin's roles, each a sentence naming it. Empty:
    the contract declares every role column, requires it, declares it `nullable: false`, types it,
    and holds the read's scope, one row per (work_package, period), and the dependencies the state
    is built on. A contract with no `roles` key is held to today's nine names; one with `roles` is
    held to the same kinds of check, read through its own columns (`_role_problems`)."""
    if contract.roles is not None:
        return _role_problems(contract)
    return _legacy_problems(contract)


def _generic_problems(contract: Any) -> list[str]:
    """The checks that do not depend on what the role columns are called: dimensions, their scope and classes."""
    cid = contract.contract_id
    problems: list[str] = []
    # A dimension's members belong to programs, so a dimension with no scope has no program to
    # place them in. Refused here, on its own id, so no contract reaches a read that withholds them all.
    scopeless = [k for k, v in (("dimensions", contract.dimensions or contract.dimension_decls),
                                ("hierarchy", contract.hierarchy),
                                ("version_dimension", contract.version_column)) if v]
    if contract.scope is None and scopeless:
        problems.append(f"dimension_without_scope: contract {cid!r} declares {', '.join(scopeless)} under "
                        "`scope: none`; a dimension's members are a program's, so the contract names its scope")
    try:
        dimension_columns(contract)
    except ValueError as exc:
        problems.append(str(exc))
    for column, cls in contract.dimensions:
        if expand_class(cls) not in _resolvable:
            problems.append(f"contract {cid!r} dimension {column!r} names the class {cls!r}, which "
                            "engine-fin does not resolve")
    for what, column, refers_to in (("scope", contract.scope, contract.scope_refers_to),
                                    ("period", contract.period_column, contract.period_refers_to),
                                    ("version_dimension", contract.version_column, contract.version_refers_to)):
        if refers_to is not None and refers_to[0] == "class" and expand_class(refers_to[1]) not in _resolvable:
            problems.append(f"contract {cid!r} {what} column {column!r} names the class {refers_to[1]!r}, which "
                            "engine-fin does not resolve")
    return problems


def _version_grain(contract: Any) -> set[str]:
    """The version column when the contract declares versions: the one column besides the roles' own
    that its grain may hold. Each version's rows are one grain apart; a built-in reads ONE version."""
    return {contract.version_column} if contract.version_column else set()


def _version_collision(contract: Any, role_columns: set[str]) -> list[str]:
    """The version column is its own dimension: never a column a role is read from."""
    if contract.version_column not in role_columns:
        return []
    return [f"contract {contract.contract_id!r} version column {contract.version_column!r} is also a role's "
            "column (a mapped role, the scope, the period or a hierarchy level); the version column is "
            "its own dimension"]


def _legacy_problems(contract: Any) -> list[str]:
    cid = contract.contract_id
    problems: list[str] = []
    missing = _contracts.undeclared(contract, COLUMNS)
    if missing:
        problems.append(f"contract {cid!r} does not declare column(s): " + ", ".join(missing))
    unrequired = sorted(set(COLUMNS) - set(contract.required))
    if unrequired:
        problems.append(f"contract {cid!r} does not require column(s) the read needs: " + ", ".join(unrequired))
    loose = _contracts.nullable(contract, COLUMNS)
    if loose:
        problems.append(f"contract {cid!r} does not declare column(s) nullable: false, "
                        "which the state is built from: " + ", ".join(loose))
    wrong = _contracts.not_of(contract, STRING_COLUMNS, {"string"})
    if wrong:
        problems.append(f"contract {cid!r} does not type column(s) as string: " + ", ".join(wrong))
    wrong = _contracts.not_of(contract, NUMERIC_COLUMNS, _contracts.NUMBER_TYPES)
    if wrong:
        problems.append(f"contract {cid!r} does not type column(s) as numbers: " + ", ".join(wrong))
    if contract.scope != SCOPE_ROLE:
        problems.append(f"contract {cid!r} is not scoped by {SCOPE_ROLE}, the column the read filters on")
    problems += _generic_problems(contract)
    problems += _version_collision(contract, set(COLUMNS))
    # The legacy fixed-name path declares no extra keys: its grain is one row per (work_package, period)
    # [, version], as before. Extra keys (`extra_keys`) are a roles contract's (`_role_problems`).
    if not contract.key or not set(contract.key) <= GRAIN_ROLES | _version_grain(contract):
        problems.append(f"contract {cid!r} grain is not one row per ({', '.join(sorted(GRAIN_ROLES))})")
    for column, by in DETERMINED_ROLES:
        if by not in contract.determined_by(column):
            problems.append(f"contract {cid!r} does not declare {column} determined by {by}")
    return problems


def dataset_contract() -> Any:
    """The contract the deployment names, loaded and held to engine-fin's roles.

    Boot refuses a contract that is unset, cannot be loaded, or does not carry the roles
    (`check_config`), so a failure here means the deployment changed under a running engine. It is
    `AssetUnavailable` (a 503, no figure computed); the cause goes to the log, never the answer."""
    contract_id = dataset_contract_id()
    try:
        if contract_id is None:
            raise ValueError(f"{CONTRACT_ENV} is not set")
        contract = _contracts.load_contract(contract_id)
        problems = contract_problems(contract)
        if problems:
            raise ValueError("; ".join(problems))
    except Exception as exc:  # ValueError names it; a malformed file raises YAML, Key or TypeError
        log.warning("the contract %s names cannot be read: %s: %s", CONTRACT_ENV, type(exc).__name__, exc)
        raise AssetUnavailable("the named contract cannot be read") from None
    return contract


def dataset_calendar_labels() -> tuple[str, ...]:
    """The period labels, in order, of the calendar the deployment's dataset contract names.

    Empty when no dataset is configured, or its contract or that calendar cannot be read: every
    reader of an empty calendar refuses, and boot has already refused that deployment
    (`check_config`)."""
    if dataset_urn() is None:
        return ()
    try:
        return _fiscal_calendar.calendar_for(dataset_contract().calendar).labels
    except (AssetUnavailable, _fiscal_calendar.FiscalCalendarError):
        return ()


def member_path(value: Any) -> Optional[tuple[str, ...]]:
    """The path a hierarchy member's id spells (`dimension_members` writes it), or None: a bare name
    is not a path, and neither is a JSON array that holds anything but non-empty strings."""
    if not isinstance(value, str) or not value.startswith("["):
        return None
    try:
        parts = json.loads(value)
    except ValueError:
        return None
    if not isinstance(parts, list) or not parts or not all(isinstance(p, str) and p for p in parts):
        return None
    return tuple(parts)


def _rows_under_account(df: Any, contract: Any, path: tuple[str, ...]) -> Any:
    """The rows of the ONE control account at `path`, top hierarchy level down. `NotInModel` when the
    contract's hierarchy puts no control account at that depth, or no row of this read stands there."""
    import polars as pl

    levels = hierarchy_levels(contract)
    roles = [role for _, role in levels]
    depth = roles.index(ROLE_CONTROL_ACCOUNT) + 1 if ROLE_CONTROL_ACCOUNT in roles else 0
    unknown = f"unknown control account {' / '.join(path)!r}"
    if len(path) != depth:
        raise NotInModel(unknown)
    under = df.filter(pl.all_horizontal(
        [pl.col(column).cast(pl.Utf8) == name for (column, _), name in zip(levels, path)]))
    if under.height == 0:
        raise NotInModel(unknown)
    return under


def check_state_rows(df: Any, program_id: str, contract: Any) -> None:
    """The checks a state's rows pass before a state is built from them, on the WHOLE frame:
    the schema, the values, an empty read (`NotInModel`), another program's rows, the key and
    dependencies, and a period outside the calendar. Shared by `state_from_rows` and the drill's
    read of a built-in's rows, so the two cannot disagree on what a sound read is."""
    m = column_map(contract)
    check_contract_schema(df.schema, contract, state_columns(contract))
    # Before other_program_rows, so a null outranks it; check_contract_rows reruns it, a no-op here.
    check_contract_values(df, contract)
    if df.height == 0:
        raise NotInModel(f"the asset holds no rows for program {program_id!r} in this window")
    if (df[m.program] != program_id).any():
        raise ContractViolation("other_program_rows", "rows of another program in the read")
    check_contract_rows(df, contract)
    try:  # the calendar the CONTRACT names, whatever else the deployment declares
        labels = _fiscal_calendar.calendar_for(contract.calendar).labels
    except _fiscal_calendar.FiscalCalendarError:
        labels = ()
    if not df[m.period].is_in(list(labels)).all():
        raise ContractViolation("period_outside_calendar",
                                "a period outside the fiscal calendar")


def window_rows(df: Any, contract: Any, periods: Optional[list[str]]) -> Any:
    """The rows of `df` whose period column is in `periods`; `df` itself when `periods` is None."""
    import polars as pl

    if periods is None:
        return df
    return df.filter(pl.col(column_map(contract).period).is_in(periods))


def sum_over_extra_keys(df: Any, contract: Any) -> Any:
    """`df` with planned, earned and actual summed over the contract's extra keys (`extra_keys`): one
    row per (hierarchy path, period) of the frame, in first-appearance order. THE ONE PLACE a built-in
    sums over a key finer than (work package, period); `state_from_rows` calls it, after the version
    filter and the values check (`check_state_rows`), before any fact is built, so no measure sees the
    finer rows. Nothing else is summed: the budget is determined by the program or the work package
    (`budget_form`; `check_contract_rows` holds that on the values), so it is the same on every row of
    a package and is read from the first. `df` itself with no extra key. Each sum is exact: a float
    column's values are added as decimals (`Decimal(str(x))`) and rounded once, so a split amount sums
    back to the figure it was split from. The drill is NOT this frame: it opens the finer rows."""
    import polars as pl

    extras = extra_keys(contract)
    if not extras:
        return df
    m = column_map(contract)
    group = [c for c, _ in hierarchy_levels(contract)] + [m.period]
    amounts = (m.planned, m.earned, m.actual)
    grouped = df.group_by(group, maintain_order=True).agg(pl.col(c) for c in amounts)
    out = grouped.select(group)
    for c in amounts:
        floating = df.schema[c].is_float()
        sums = []
        for values in grouped[c]:
            total = sum((Decimal(str(v)) if floating else v for v in values), Decimal(0) if floating else 0)
            sums.append(float(total) if floating else total)
        out = out.with_columns(pl.Series(c, sums, dtype=df.schema[c]))
    return out


def state_from_rows(df: Any, program_id: str, contract: Any,
                    account: Optional[tuple[str, ...]] = None,
                    periods: Optional[list[str]] = None,
                    shown: Optional[list[str]] = None) -> FinanceState:
    """A real `FinanceState` from one program's rows. PURE over the frame.

    `account` is a control account's path: the state then holds that account's rows only, under its
    own name (`account[-1]`) and labelled with its path, so two accounts with one name under two
    parents are never one figure. Every check below runs on the WHOLE read first.

    Raises `NotInModel` for an empty frame, `ContractViolation` for any rule broken. The values
    (`check_contract_values`), the key and the dependencies are the `contract`'s, as for a dataset
    row's read.
    `periods` is the window: the facts, accounts and work packages are those of the rows in it. The
    program's budget is read BEFORE the window (after `account` narrowing): the work-package budget
    form sums one value per work package, including a package with nothing in the window.
    `shown` is for a figure to date: `periods` then run from the first, and `shown` are the asked ones.
    A read with no row in them has nothing to show and is refused as an empty window is.
    The frame is expected to hold the asked program ONLY; a row of another program is a
    violation, so a read that forgot its filter fails loudly rather than blending programs."""
    check_state_rows(df, program_id, contract)
    if account is not None:
        df = _rows_under_account(df, contract, account)
    state = _state_of_frame(df, program_id, contract, account, periods, shown)
    if state is None:
        raise NotInModel(f"the asset holds no rows for program {program_id!r} in this window")
    return state


def contract_currency(contract: Any) -> str:
    """The unit the contract's amounts are labelled in: its `currency`, or USD when it declares none
    (for one release; `check_config` warns at boot)."""
    return contract.currency if contract.currency is not None else _measures.UNDECLARED_CURRENCY


def _state_of_frame(df: Any, program_id: str, contract: Any, account: Optional[tuple[str, ...]],
                    periods: Optional[list[str]],
                    shown: Optional[list[str]] = None) -> Optional[FinanceState]:
    """The part of `state_from_rows` after its checks and the account narrowing, over a frame that has
    both: the budget BEFORE the window, then the window, then the facts. None when the window (or
    the periods `shown` of it) leaves no row. Shared with `state_groups`, so a group's state is built exactly as the whole program's is."""
    m = column_map(contract)
    first = df.row(0, named=True)
    if budget_form(contract) == "work_package":
        bac = sum(r[m.budget] for r in df.unique(subset=[m.work_package], keep="first",
                                                 maintain_order=True).iter_rows(named=True))
    else:
        bac = first[m.budget]
    df = window_rows(df, contract, periods)
    if df.height == 0 or window_rows(df, contract, shown).height == 0:
        return None
    state = AssetState()
    state.frame = df
    state.programs.append(Program(program_id=program_id,
                                  name=first[m.program_name] if m.program_name else program_id, bac=bac,
                                  value_unit=contract_currency(contract)))
    accounts: dict[str, str] = {}   # work_package -> control_account, first appearance order
    # `state.frame` is `df`, the rows the amounts came from (a drill opens them); the facts are read from
    # the rows summed over the contract's extra keys, one per (hierarchy path, period).
    for r in sum_over_extra_keys(df, contract).iter_rows(named=True):
        wp, ca = r[m.work_package], r[m.control_account] if account is None else account[-1]
        if wp not in accounts:
            accounts[wp] = ca
        state.facts.append(PeriodFact(wp_id=wp, period=r[m.period],
                                      bcws=r[m.planned], bcwp=r[m.earned], acwp=r[m.actual]))
    seen: set[str] = set()
    for ca in accounts.values():
        if ca not in seen:
            seen.add(ca)
            state.control_accounts.append(ControlAccount(
                ca_id=ca, name=ca if account is None else " / ".join(account),
                program_id=program_id, wbs_id=None, obs_id=None, bac=None))
    for wp, ca in accounts.items():
        state.work_packages.append(WorkPackage(
            wp_id=wp, name=wp, ca_id=ca, bac=None, technique=None))
    return state


def state_in_periods(state: FinanceState, contract: Any, periods: list[str],
                     shown: Optional[list[str]] = None) -> Optional[FinanceState]:
    """`state`, read over every period, as `_state_of_frame` builds it over `periods`: the same budget, and
    the frame, facts, accounts and work packages of the rows in them. None when no row is (of `periods`, or
    of the ones `shown`, as there). For a window known only after the read (a phrase), so a phrase and the
    labels it resolves to are one answer."""
    frame = window_rows(state.frame, contract, periods)
    if frame.height == 0 or window_rows(frame, contract, shown).height == 0:
        return None
    out = AssetState()
    out.frame = frame
    out.programs.extend(state.programs)
    out.facts.extend(f for f in state.facts if f.period in periods)
    packages = {w.wp_id: w for w in state.work_packages}
    out.work_packages.extend(packages[wp] for wp in dict.fromkeys(f.wp_id for f in out.facts))
    accounts = {c.ca_id: c for c in state.control_accounts}
    out.control_accounts.extend(accounts[ca] for ca in dict.fromkeys(w.ca_id for w in out.work_packages))
    return out


def _varies_within_package(df: Any, contract: Any, dimensions: list[str]) -> Optional[str]:
    """The first of `dimensions` that takes more than one value among the rows of some work package."""
    wp = column_map(contract).work_package
    for d in dimensions:
        if df.group_by(wp).agg(_grouping._text(d).n_unique().alias("n"))["n"].max() > 1:
            return d
    return None


def state_groups(df: Any, program_id: str, contract: Any, *, account: Optional[tuple[str, ...]] = None,
                 periods: Optional[list[str]] = None, shown: Optional[list[str]] = None, group_by: list[str], filters: list[dict[str, Any]],
                 reads_budget: Optional[str] = None) -> list[tuple[dict[str, str], FinanceState]]:
    """`[(group, FinanceState)]` of one program's rows, grouped by `group_by` over the rows `filters`
    keep, each state built as `state_from_rows` builds the whole program's. PURE over the frame.

    The checks of `state_from_rows` run on the WHOLE read first; then the filter's values, the
    additivity of planned/earned/actual over what the grouping collapses, and the budget:
    `reads_budget` is the keyword a row binds to `program.bac` (None when it reads none). A program
    budget is one value no group or filter splits (`not_additive`); a work-package budget is summed
    per package, so every named dimension must hold one value within a package, checked BEFORE the
    filter (a package the filter cuts in two would keep its whole budget beside part of its cost).
    `grouping.Refused` for each; `NotInModel` when the filter leaves no rows, or when no group has a
    row in the window, each with its own message. A group with none in the window (of the
    periods `shown`, for a figure to date) is skipped."""
    check_state_rows(df, program_id, contract)
    if account is not None:
        df = _rows_under_account(df, contract, account)
    _grouping.check_values(df, filters)
    named = list(dict.fromkeys([*group_by, *(f["dimension"] for f in filters)]))
    m = column_map(contract)
    if reads_budget is not None and named:
        if budget_form(contract) != "work_package":
            raise _grouping.Refused({"refused": "not_additive", "keyword": reads_budget,
                                     "column": m.budget, "over": named[0]})
        over = _varies_within_package(df, contract, named)
        if over is not None:
            raise _grouping.Refused({"refused": "not_additive", "keyword": reads_budget,
                                     "column": m.budget, "over": over})
    df = _grouping.apply_filter(df, filters)
    if filters and df.height == 0:
        raise NotInModel("the filter leaves no rows of the program")
    # A state read is of ONE version (`read_rows` refuses a versioned read that names none, and selects
    # every declared column, the version's too), so the grouping collapses nothing over it there.
    v = contract.version_column
    held = [v] if v and df.get_column(v).n_unique() <= 1 else []   # a frame of several still counts it
    _grouping.check_additive(contract, [*group_by, *held], contract.period_column,
                             {"planned": m.planned, "earned": m.earned, "actual": m.actual}, contract.scope)
    _grouping.check_cap(_grouping.count_groups(df, group_by))   # before any split
    out = []
    for group, sub in _grouping.groups(df, group_by):
        state = _state_of_frame(sub, program_id, contract, account, periods, shown)
        if state is not None:
            out.append((group, state))
    if not out:
        if filters:
            raise NotInModel(f"the rows the filter keeps hold none for program {program_id!r} in this window")
        raise NotInModel(f"the asset holds no rows for program {program_id!r} in this window")
    return out


# ── a dataset row's contract ────────────────────────────────────────────────────────────
# The contract's checks live in `utils/dataset_contracts.py` and are imported above; this module
# calls them on every dataset-row read.

# ── the read ────────────────────────────────────────────────────────────────────────────

def read_rows(read: Callable[[str], Any], urn: str, program_id: str,
              periods: Optional[list[str]], contract: Any, version: Optional[str] = None,
              named: tuple[str, ...] = ()) -> Any:
    """The program's rows (and the window's, if `periods` is given) as a collected frame.

    `version` is the ONE version a built-in reads, when the contract declares versions: the filter is
    applied to the lazy frame before the select and the row cap, so the cap counts one version's rows.
    A contract that declares versions and a call that names none is a programming error (ValueError):
    the caller resolves the version first (`main._builtin_version`), so no read sums versions.

    `read` is `main`'s ticketed reader: it returns the caller's LazyFrame (keeping the read's
    receipt for the answer's provenance), or raises
    `HTTPException` for an identity it will not read as (passed through untouched). The filter,
    the column select and the row cap are all applied to the lazy frame, so a row of another
    program, or a column the `contract` does not declare, is never collected: the select is every
    contract column the asset carries, as `read_dataset_rows` selects. One timing line per read."""
    import polars as pl
    if contract.version_column and version is None:  # before any read: a read of one version is the caller's to name
        raise ValueError(f"contract {contract.contract_id!r} declares versions; a read names the one it reads")

    t0 = time.perf_counter()
    try:
        lf = read(urn)
    except HTTPException:
        raise
    except Exception as exc:
        _raise_for_read_failure(exc)
    t1 = time.perf_counter()
    try:
        schema = lf.collect_schema()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)  # type only: text may hold a credential
        raise AssetUnavailable("the asset could not be scanned") from None
    # `named`: the dimensions a request groups or filters by; each is required, none outside the contract
    selected = check_contract_schema(schema, contract, tuple(dict.fromkeys((*state_columns(contract), *named))))
    cap = max_rows()
    q = lf.filter(pl.col(contract.scope) == program_id)
    if version is not None:
        # Before the select and the cap, so the cap counts one version's rows and every check after this
        # read (`check_state_rows`, the determinations) runs on that version. A declared dependency is held
        # within each version (`check_contract_rows`). The dataset rows (`read_dataset_rows`, below) hold it
        # in EVERY version before their own filter; a built-in holds it in the version it reads.
        q = q.filter(pl.col(contract.version_column) == version)
    # The work-package budget form needs every work package, including one with nothing in the
    # window: it reads every period and the window is applied after (`window_rows`).
    if periods is not None and budget_form(contract) != "work_package":
        q = q.filter(pl.col(column_map(contract).period).is_in(periods))
    try:
        df = q.select(selected).head(cap + 1).collect()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    t2 = time.perf_counter()
    log.info("asset read ticket_ms=%d scan_ms=%d sql_ms=0 rows=%d bytes=%d urn=%s",
             round((t1 - t0) * 1000), round((t2 - t1) * 1000), df.height, df.estimated_size(), urn)
    if df.height > cap:
        raise AssetTooLarge(cap)
    return df


class MinusRead(NamedTuple):
    """What `read_dataset_rows` returns for a `minus` row: the walk's two ends beside the paths."""
    paths: list[tuple[tuple[str, ...], Decimal]]    # a less b, one per reduced path
    total_a: Decimal                                # the program's sum of column a over those paths
    total_b: Decimal


class CompareRead(NamedTuple):
    """What `read_dataset_rows` returns for a comparison of two versions."""
    paths: list[tuple[tuple[str, ...], Decimal]]    # every path in either version: a less b
    total_a: Decimal                                # the sum over version a's reduced paths
    total_b: Decimal
    only_in_a: int                                  # paths version a holds and version b does not
    only_in_b: int


def read_dataset_rows(read: Callable[[str], Any], urn: str, levels: tuple[str, ...],
                      value_columns: tuple[str, ...], value_op: str, per_path: str,
                      program_id: str, contract: Any, *, version: Optional[str] = None,
                      version_a: Optional[str] = None, version_b: Optional[str] = None,
                      version_column: Optional[str] = None, versions: tuple[str, ...] = (),
                      period: Optional[str] = None, basis: Optional[str] = None,
                      period_column: Optional[str] = None, calendar_labels: tuple[str, ...] = (),
                      ) -> "list[tuple[tuple[str, ...], Any]] | CompareRead | MinusRead":
    """`read_rows` for a dataset-kind row: the rows of ONE program, held to the row's `contract`.

    The schema is checked against the contract before a row is collected (`check_contract_schema`;
    that the row's `levels` are string contract columns and its `value_columns` numeric ones is held
    at load). The filter keeps the rows whose `levels[0]` (the contract's scope) is `program_id`;
    every contract column the asset carries is selected, and the row cap is applied before collect,
    so it counts rows read, before any reduction. Every outcome maps as `read_rows` maps it. An
    empty frame raises `NotInModel`, as `state_from_rows` does for a program the asset does not
    hold. The contract's value rules, key and dependencies are checked over every contract column the
    frame carries (`check_contract_rows`); a message names the rule and the column, never a row's
    value.

    RETURNS the `(path below the root, Decimal amount)` list `run_dataset` takes (a `MinusRead` for
    `value_op == "minus"`, carrying that list and the two column totals). A row's amount is
    `Decimal(str(x))`, or for `value_op == "minus"` `Decimal(str(a)) - Decimal(str(b))`. Under
    `per_path == "once"` the rows are grouped by the full level tuple, every row of a group must
    carry the same amount (else `varies_within_path`, naming the column(s), never a value), and the
    amount is taken once per group; under `"sum"` every row stays.

    VERSIONS (a contract's declared list, `versions`, in `version_column`). The engine refuses a
    version argument itself: one outside the list, or `version_a == version_b`, is `NotInModel`
    before any read, naming the argument and the declared versions. Every row's version is held to
    the list (`null_value`, `version_outside_list`, naming the column, never a value). `version`
    keeps that version's rows and proceeds as above. `version_a`/`version_b` reduce each version's
    rows per `(path, version)` by `per_path`, then return a `CompareRead`: for every path in either
    version, a's amount less b's, a path absent from one version counting as zero there.

    PERIOD AND BASIS (`period_column`, the contract's period column; `calendar_labels`, the row's
    calendar in CALENDAR ORDER). A row that lists them reads one fiscal period, or the program
    through it. The engine refuses an argument itself, before any read: a `period` that is not one
    of `calendar_labels`, or a `basis` other than `period` or `cumulative`, is `NotInModel`, naming
    the argument and never the labels. Every row's period is held to the calendar (`null_value`,
    `period_outside_calendar`, naming the column, never a value). Then, before the version split
    (so both sides of a comparison read the same periods), `basis == "period"` keeps the rows whose
    period is `period`, and `"cumulative"` keeps the rows whose position in the calendar is at or
    before `period`'s. The cut is by position in `calendar_labels`, never by comparing the labels
    as strings: `P10` sorts before `P2`. A cut that leaves no row is `NotInModel`, naming the
    period and the basis.

    THE SELECTION IS `dataset_frame`, THE REDUCTION IS `reduce_dataset_frame`: the drill reads the rows
    an amount was computed from through the same `dataset_frame`, so the two cannot drift."""
    return reduce_dataset_frame(
        dataset_frame(read, urn, levels, value_columns, program_id, contract, version=version,
                      version_a=version_a, version_b=version_b, version_column=version_column,
                      versions=versions, period=period, basis=basis, period_column=period_column,
                      calendar_labels=calendar_labels),
        levels, value_columns, value_op, per_path, program_id, version_a=version_a,
        version_b=version_b, version_column=version_column)


def dataset_frame(read: Callable[[str], Any], urn: str, levels: tuple[str, ...],
                  value_columns: tuple[str, ...], program_id: str, contract: Any, *,
                  version: Optional[str] = None, version_a: Optional[str] = None,
                  version_b: Optional[str] = None, version_column: Optional[str] = None,
                  versions: tuple[str, ...] = (), period: Optional[str] = None,
                  basis: Optional[str] = None, period_column: Optional[str] = None,
                  calendar_labels: tuple[str, ...] = ()) -> Any:
    """The ROWS a dataset-kind row reads, selected: one program's, held to the contract, cut to the
    period and the version(s) the row names, as a collected frame (every contract column the asset
    carries, in contract order). Every argument check, the schema check, the row cap, the value,
    key and dependency checks and every filter are `read_dataset_rows`'s, described there; a
    comparison keeps the rows of its two versions only. The ONE selection: `read_dataset_rows`
    reduces this frame to paths, and the drill pages this frame's rows."""
    import polars as pl

    for name, given in (("version", version), ("version_a", version_a), ("version_b", version_b)):
        if given is not None and given not in versions:
            raise NotInModel(f"{name} is not one of the declared versions {list(versions)}")
    if version_a is not None and version_a == version_b:
        raise NotInModel("version_a and version_b are the same version; a comparison needs two")
    if period is not None or basis is not None:
        if period not in calendar_labels:
            raise NotInModel("period is not a period of the row's calendar")
        if basis not in PERIOD_BASES:
            raise NotInModel(f"basis is not one of {list(PERIOD_BASES)}")
        if not period_column:
            raise NotInModel("the row's contract declares no period column")
    named_version = (version_column,) if version_column else ()
    # Named so a contract whose period column is not `required` still gets the `missing_column` check;
    # `check_contract_schema` already selects every declared column the asset carries.
    named_period = (period_column,) if period is not None else ()

    t0 = time.perf_counter()
    try:
        lf = read(urn)
    except HTTPException:
        raise
    except Exception as exc:
        _raise_for_read_failure(exc)
    t1 = time.perf_counter()
    try:
        schema = lf.collect_schema()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    selected = check_contract_schema(schema, contract, (*levels, *value_columns, *named_version, *named_period))
    cap = max_rows()
    q = lf.filter(pl.col(levels[0]) == program_id)
    try:
        df = q.select(selected).head(cap + 1).collect()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    t2 = time.perf_counter()
    log.info("asset read ticket_ms=%d scan_ms=%d sql_ms=0 rows=%d bytes=%d urn=%s",
             round((t1 - t0) * 1000), round((t2 - t1) * 1000), df.height, df.estimated_size(), urn)
    if df.height > cap:
        raise AssetTooLarge(cap)
    # The contract's value rules first, so a null outranks version_outside_list (a null version would
    # pass `is_in(...).all()`, which skips nulls, and then fall out of the version filter unseen);
    # check_contract_rows reruns them below, a no-op here.
    check_contract_values(df, contract)
    if version_column and not df[version_column].is_in(list(versions)).all():
        raise ContractViolation(
            "version_outside_list",
            f"row(s) carry a version not in the contract's declared list ({version_column})")
    if period is not None and not df[period_column].is_in(list(calendar_labels)).all():
        raise ContractViolation(
            "period_outside_calendar",
            f"row(s) carry a period not in the row's calendar ({period_column})")
    if df.height == 0:
        raise NotInModel(f"the asset holds no rows for program {program_id!r}")
    # The key and the dependencies are checked in EVERY version, before the filter, on purpose: this fails
    # closed, so a broken row in a version nobody asked for still refuses the read. The key holds the
    # version column (contract parse), so two versions never collide on it; a declared dependency is held
    # within each version (ruled 2026-12-03), so two versions may differ.
    check_contract_rows(df, contract)
    if period is not None:
        order = {label: i for i, label in enumerate(calendar_labels)}
        at = order[period]
        position = pl.col(period_column).replace_strict(order, return_dtype=pl.Int64)
        df = df.filter(position == at if basis == "period" else position <= at)
        if df.height == 0:
            raise NotInModel(f"the asset holds no rows for program {program_id!r} "
                             + (f"in period {period}" if basis == "period" else f"through period {period}"))
    if version is not None:
        df = df.filter(pl.col(version_column) == version)
        if df.height == 0:
            raise NotInModel(f"the asset holds no rows for program {program_id!r} in that version")
    if version_a is not None:
        df = df.filter(pl.col(version_column).is_in([version_a, version_b]))
    return df


def reduce_dataset_frame(df: Any, levels: tuple[str, ...], value_columns: tuple[str, ...],
                         value_op: str, per_path: str, program_id: str, *,
                         version_a: Optional[str] = None, version_b: Optional[str] = None,
                         version_column: Optional[str] = None,
                         ) -> "list[tuple[tuple[str, ...], Any]] | CompareRead | MinusRead":
    """`dataset_frame`'s rows as `read_dataset_rows` returns them: one `(path, amount)` per path
    (see there), a `MinusRead` for `minus`, a `CompareRead` for a comparison."""
    named_version = (version_column,) if version_column else ()
    n = len(levels) - 1
    compare = version_a is not None

    def reduced(rows: list[tuple[tuple[str, ...], Any]]) -> list[tuple[tuple[str, ...], Any]]:
        """The rows as one amount per path: summed (every row stays), or under `once` taken once
        (every row of a path carrying the same amount, else `varies_within_path`; for a `minus` row the
        amount is the (a, b) PAIR, so the two totals are unambiguous)."""
        if per_path != "once":
            return rows
        seen: dict[tuple[str, ...], Any] = {}
        for path, amount in rows:
            if seen.setdefault(path, amount) != amount:
                raise ContractViolation(
                    "varies_within_path",
                    ", ".join(value_columns) + " vary within one terminal path")
        return list(seen.items())

    paths: list[tuple[tuple[str, ...], Any]] = []
    by_version: dict[str, list[tuple[tuple[str, ...], Any]]] = {}
    for r in df.select([*levels[1:], *value_columns, *(named_version if compare else ())]).iter_rows():
        amount: Any = Decimal(str(r[n]))
        if value_op == "minus":
            amount = (amount, Decimal(str(r[n + 1])))
        path = tuple(str(v) for v in r[:n])
        if compare:
            by_version.setdefault(r[-1], []).append((path, amount))
        else:
            paths.append((path, amount))
    if not compare:
        rows = reduced(paths)
        if value_op != "minus":
            return rows
        zero = Decimal(0)
        return MinusRead(paths=[(p, ab[0] - ab[1]) for p, ab in rows],
                         total_a=sum((ab[0] for _, ab in rows), zero),
                         total_b=sum((ab[1] for _, ab in rows), zero))
    sides: list[dict[tuple[str, ...], Decimal]] = []
    for v in (version_a, version_b):
        side: dict[tuple[str, ...], Decimal] = {}
        for path, amount in reduced(by_version.get(v, [])):
            side[path] = side.get(path, Decimal(0)) + amount
        sides.append(side)
    a, b = sides
    if not (a or b):
        raise NotInModel(f"the asset holds no rows for program {program_id!r} in either version")
    zero = Decimal(0)
    return CompareRead(
        paths=[(p, a.get(p, zero) - b.get(p, zero)) for p in {**a, **b}],
        total_a=sum(a.values(), zero), total_b=sum(b.values(), zero),
        only_in_a=len(a.keys() - b.keys()), only_in_b=len(b.keys() - a.keys()))


def variance_frame(read: Callable[[str], Any], urn: str, levels: tuple[str, ...], work_package: str,
                   period_column: str, columns: Mapping[str, str], program_id: str, contract: Any, *,
                   period: str, calendar_labels: tuple[str, ...], version: Optional[str] = None) -> Any:
    """The rows of ONE program a variance-candidates answer is computed from: its rows at or before
    `period`, held to the row's `contract` as `read_dataset_rows` holds them (schema, value rules,
    period inside the calendar, key and dependencies). `columns` maps `planned`, `earned`, `actual`
    and optionally `budget` and `estimate` to the contract's columns. `reduce_variance_frame`
    reduces it; the drill pages it, so a candidate's count is read off the frame its amount came from.

    PERIODS are cut by position in `calendar_labels`, never by string order. A `period` that is not
    one of the labels is `NotInModel` before any read, naming it; a program with no row in `period`
    is `NotInModel` as the flow's `basis=period` read is.

    `version` is the ONE version the row reads over a contract that declares versions: the filter runs on
    the contract's `version_column` on the lazy frame, before the select, the row cap and every check and
    sum, so a row of another version reaches neither the candidates nor the drill. A versioned contract
    and no version is a programming error (ValueError): the caller resolves the version first."""
    import polars as pl

    if contract.version_column and version is None:
        raise ValueError(f"contract {contract.contract_id!r} declares versions; a read names the one it reads")
    if period not in calendar_labels:
        raise NotInModel("period is not a period of the row's calendar")
    value_columns = tuple(columns.values())
    t0 = time.perf_counter()
    try:
        lf = read(urn)
    except HTTPException:
        raise
    except Exception as exc:
        _raise_for_read_failure(exc)
    t1 = time.perf_counter()
    try:
        schema = lf.collect_schema()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    named_version = (contract.version_column,) if contract.version_column else ()
    selected = check_contract_schema(schema, contract,
                                     (*levels, work_package, period_column, *value_columns, *named_version))
    cap = max_rows()
    try:
        q = lf.filter(pl.col(levels[0]) == program_id)
        if version is not None:
            q = q.filter(pl.col(contract.version_column) == version)
        df = q.select(selected).head(cap + 1).collect()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    t2 = time.perf_counter()
    log.info("asset read ticket_ms=%d scan_ms=%d sql_ms=0 rows=%d bytes=%d urn=%s",
             round((t1 - t0) * 1000), round((t2 - t1) * 1000), df.height, df.estimated_size(), urn)
    if df.height > cap:
        raise AssetTooLarge(cap)
    check_contract_values(df, contract)
    if not df[period_column].is_in(list(calendar_labels)).all():
        raise ContractViolation(
            "period_outside_calendar",
            f"row(s) carry a period not in the row's calendar ({period_column})")
    if df.height == 0:
        raise NotInModel(f"the asset holds no rows for program {program_id!r}")
    check_contract_rows(df, contract)
    df = df.filter(_position(period_column, calendar_labels) <= calendar_labels.index(period))
    if df.filter(pl.col(period_column) == period).height == 0:
        raise NotInModel(f"the asset holds no rows for program {program_id!r} in period {period}")
    return df


def _position(period_column: str, calendar_labels: tuple[str, ...]) -> Any:
    """A period column as its place in the calendar: labels sort P10 before P2, places do not."""
    import polars as pl
    order = {label: i for i, label in enumerate(calendar_labels)}
    return pl.col(period_column).replace_strict(order, return_dtype=pl.Int64)


#: The ranges a variance category is computed over, as `variance_selection.Category.range` names them.
RANGE_CURRENT, RANGE_CUMULATIVE, RANGE_COMPLETION = "current", "cumulative", "completion"


def variance_range_rows(df: Any, range_: str, *, work_package: str, period_column: str, period: str,
                        calendar_labels: tuple[str, ...]) -> Any:
    """The rows of `df` (a `variance_frame`) an amount of one range is computed from: the period's own
    (`current`), every one of them (`cumulative`), or each work package's latest (`completion`).
    THE one statement of it: the figures, the counts and the drill all take their rows here."""
    import polars as pl
    if range_ == RANGE_CUMULATIVE:
        return df
    if range_ == RANGE_CURRENT:
        return df.filter(pl.col(period_column) == period)
    if range_ == RANGE_COMPLETION:
        # a work package's name is its path: the contract's dependencies, held by the frame, say so
        position = _position(period_column, calendar_labels)
        return df.filter(position == position.max().over(work_package))
    raise ValueError("a variance range is current, cumulative or completion")


def read_variance_rows(read: Callable[[str], Any], urn: str, levels: tuple[str, ...], level: str,
                       work_package: str, period_column: str, columns: Mapping[str, str],
                       program_id: str, contract: Any, *, period: str,
                       calendar_labels: tuple[str, ...],
                       version: Optional[str] = None) -> list[dict[str, Any]]:
    """The variance candidates' inputs: `variance_frame`, reduced by `reduce_variance_frame`."""
    df = variance_frame(read, urn, levels, work_package, period_column, columns, program_id, contract,
                        period=period, calendar_labels=calendar_labels, version=version)
    return reduce_variance_frame(df, levels, level, work_package, period_column, columns,
                                 period=period, calendar_labels=calendar_labels)


def reduce_variance_frame(df: Any, levels: tuple[str, ...], level: str, work_package: str,
                          period_column: str, columns: Mapping[str, str], *, period: str,
                          calendar_labels: tuple[str, ...]) -> list[dict[str, Any]]:
    """`variance_frame`'s rows as one dict per element at `level` (identified by its FULL path below
    the scope). Every sum is Decimal. `current` is the rows whose period is `period`, `cumulative`
    the rows at or before it: an element with no row in `period` still carries its cumulative rows,
    and one with none at or before it is not an element of the read.

    `vac` is the sum over the element's work packages of budget less estimate, each work package
    taken from its LATEST row at or before `period` (a work package with no such row adds
    nothing); None when the row names no budget and estimate."""
    keep = levels[1:levels.index(level) + 1]

    def of(range_: str, keys: tuple[str, ...]) -> Iterable[tuple[tuple[str, ...], dict[str, Decimal]]]:
        rows = variance_range_rows(df, range_, work_package=work_package, period_column=period_column,
                                   period=period, calendar_labels=calendar_labels)
        for r in rows.select([*keep, *(columns[k] for k in keys)]).iter_rows(named=True):
            yield tuple(str(r[c]) for c in keep), {k: Decimal(str(r[columns[k]])) for k in keys}

    zero = Decimal(0)
    flow_keys = ("planned", "earned", "actual")
    elements: dict[tuple[str, ...], dict[str, Any]] = {}
    for path, row in of(RANGE_CUMULATIVE, flow_keys):
        el = elements.setdefault(path, {"path": path,
                                        "current": dict.fromkeys(flow_keys, zero),
                                        "cumulative": dict.fromkeys(flow_keys, zero),
                                        "vac": None})
        for key in flow_keys:
            el["cumulative"][key] += row[key]
    for path, row in of(RANGE_CURRENT, flow_keys):
        for key in flow_keys:
            elements[path]["current"][key] += row[key]
    if "budget" in columns:
        for el in elements.values():
            el["vac"] = {"budget": zero, "estimate": zero}
        for path, row in of(RANGE_COMPLETION, ("budget", "estimate")):
            for key in ("budget", "estimate"):
                elements[path]["vac"][key] += row[key]
    return [elements[path] for path in sorted(elements)]


class SeriesRead(NamedTuple):
    """What `read_dataset_series` returns, and `measure_verbs.run_dataset_series` takes."""
    periods: list[tuple[str, dict[str, Decimal]]]   # in period order: (period, {column: sum})
    constants: dict[str, Decimal]                   # {column: the program's one value}
    status: Optional[str]                           # the status column's one value, or None


def read_dataset_series(read: Callable[[str], Any], urn: str, *, scope: str, period: str,
                        status: str, per_period: tuple[str, ...], per_program: tuple[str, ...],
                        program_id: str, contract: Any,
                        calendar: tuple[str, ...] | None = None) -> SeriesRead:
    """`read_rows` for a dataset row drawn as MULTI_SERIES: `series_frame`, reduced by
    `reduce_series_frame`. The two are split as `dataset_frame` and `reduce_dataset_frame` are: the
    drill pages the frame's rows, and a point's count is read off the frame its figure came from."""
    df = series_frame(read, urn, scope=scope, period=period, status=status, per_period=per_period,
                      per_program=per_program, program_id=program_id, contract=contract,
                      calendar=calendar)
    return reduce_series_frame(df, period=period, status=status, per_period=per_period,
                               per_program=per_program, calendar=calendar)


def series_frame(read: Callable[[str], Any], urn: str, *, scope: str, period: str,
                 status: str, per_period: tuple[str, ...], per_program: tuple[str, ...],
                 program_id: str, contract: Any,
                 calendar: tuple[str, ...] | None = None, named: tuple[str, ...] = ()) -> Any:
    """The ROWS a dataset row drawn as MULTI_SERIES reads: the rows of ONE program of the ROW'S
    columns, selected.

    The schema is checked against the row's `contract` before a row is collected, as
    `read_dataset_rows` checks it. The filter keeps the rows whose `scope` column is `program_id`;
    every contract column the asset carries is selected, and the row cap applies before collect.
    Every outcome maps as `read_rows` maps it, and an empty frame raises `NotInModel`. The
    contract's value rules, key and dependencies are checked over every contract column the frame
    carries (`check_contract_rows`).

    A period, or the status, outside the fiscal calendar is `period_outside_calendar`. A message
    names the rule and the column, never a row's value. The frame is every row of the program,
    collected; `reduce_series_frame` reduces it.

    `calendar` is the labels of the row's declared calendar, in order, looked up by the caller. None
    (the row's calendar is no longer declared) is the empty calendar: every period is outside it."""
    import polars as pl

    t0 = time.perf_counter()
    try:
        lf = read(urn)
    except HTTPException:
        raise
    except Exception as exc:
        _raise_for_read_failure(exc)
    t1 = time.perf_counter()
    try:
        schema = lf.collect_schema()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    text = [scope, period, *((status,) if status else ()), *named]
    numeric = [*per_period, *per_program]
    selected = check_contract_schema(schema, contract, (*text, *numeric))
    cap = max_rows()
    q = lf.filter(pl.col(scope) == program_id)
    try:
        df = q.select(selected).head(cap + 1).collect()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    t2 = time.perf_counter()
    log.info("asset read ticket_ms=%d scan_ms=%d sql_ms=0 rows=%d bytes=%d urn=%s",
             round((t1 - t0) * 1000), round((t2 - t1) * 1000), df.height, df.estimated_size(), urn)
    if df.height > cap:
        raise AssetTooLarge(cap)
    if df.height == 0:
        raise NotInModel(f"the asset holds no rows for program {program_id!r}")
    check_contract_rows(df, contract)
    calendar = list(calendar or ())
    if not df[period].is_in(calendar).all() or (status and df[status][0] not in calendar):
        raise ContractViolation("period_outside_calendar", "a period outside the fiscal calendar")
    return df


def reduce_series_frame(df: Any, *, period: str, status: str, per_period: tuple[str, ...],
                        per_program: tuple[str, ...],
                        calendar: tuple[str, ...] | None = None) -> SeriesRead:
    """`series_frame`'s rows as `read_dataset_series` returns them.

    A `per_period` column is summed over the program's rows at each period (exactly, as Decimal).
    A `per_program` column, and the `status` column when the row names one, is declared determined
    by the scope (held at load), so the dependency check leaves it one value across the program's
    rows."""
    calendar = list(calendar or ())
    sums: dict[str, dict[str, Decimal]] = {}
    for r in df.select([period, *per_period]).iter_rows():
        at = sums.setdefault(r[0], {c: Decimal(0) for c in per_period})
        for c, x in zip(per_period, r[1:]):
            at[c] += Decimal(str(x))
    first = df.row(0, named=True)
    return SeriesRead(
        periods=sorted(sums.items(), key=lambda kv: calendar.index(kv[0])),
        constants={c: Decimal(str(first[c])) for c in per_program},
        status=first[status] if status else None)


#: The roles of a contract's `hierarchy` levels (Q4, ruled 2026-11-25): the last column is the work
#: package and the one above it the control account, both shipped; every column above those is the
#: deployment's declared WBS depth, which may be none.
ROLE_WBS, ROLE_CONTROL_ACCOUNT, ROLE_WORK_PACKAGE, ROLE_SCOPE = (
    "wbs", "control_account", "work_package", "scope")


def hierarchy_levels(contract: Any) -> tuple[tuple[str, str], ...]:
    """`(column, role)` of each level the contract's `hierarchy` declares, top first; empty when it
    declares none. The ONE place the roles are read: the last two columns are the control account
    and the work package, every column above them is a WBS level."""
    columns = tuple(contract.hierarchy)
    if not columns:
        return ()
    roles = [ROLE_WBS] * max(len(columns) - 2, 0) + [ROLE_CONTROL_ACCOUNT, ROLE_WORK_PACKAGE]
    return tuple(zip(columns, roles[-len(columns):]))


# ── the roles a contract maps to its own columns ────────────────────────────────────────────

ROLE_BUDGET, ROLE_PLANNED, ROLE_EARNED, ROLE_ACTUAL, ROLE_PROGRAM_NAME = (
    "budget", "planned", "earned", "actual", "program_name")
MAPPED_ROLES: tuple[str, ...] = (ROLE_BUDGET, ROLE_PLANNED, ROLE_EARNED, ROLE_ACTUAL, ROLE_PROGRAM_NAME)
REQUIRED_MAPPED: tuple[str, ...] = MAPPED_ROLES[:4]
AMOUNT_ROLES: tuple[str, ...] = (ROLE_PLANNED, ROLE_EARNED, ROLE_ACTUAL)
#: A word that names a column, but is declared elsewhere in the contract: the word -> that home.
ROLE_HOMES: Mapping[str, str] = {
    "program": "scope", "program_id": "scope", "scope": "scope", "period": "period.column",
    "control_account": "hierarchy", "work_package": "hierarchy", "wbs": "hierarchy",
}


@dataclasses.dataclass(frozen=True)
class ColumnMap:
    """The dataset column each of the state's roles is read from."""
    program: str
    program_name: Optional[str]
    budget: str
    planned: str
    earned: str
    actual: str
    control_account: str
    work_package: str
    period: str


def column_map(contract: Any) -> ColumnMap:
    """The columns `contract` plays engine-fin's roles with. A contract with no `roles` key reads
    today's nine names, whatever else it declares. Assumes a contract that passed `contract_problems`."""
    if contract.roles is None:
        return ColumnMap(program="program_id", program_name="program_name", budget="program_bac",
                         planned="bcws", earned="bcwp", actual="acwp",
                         control_account="control_account", work_package="work_package", period="period")
    mapped = dict(contract.roles)
    by_role = {role: column for column, role in hierarchy_levels(contract)}
    return ColumnMap(program=contract.scope, program_name=mapped.get(ROLE_PROGRAM_NAME),
                     budget=mapped[ROLE_BUDGET], planned=mapped[ROLE_PLANNED],
                     earned=mapped[ROLE_EARNED], actual=mapped[ROLE_ACTUAL],
                     control_account=by_role[ROLE_CONTROL_ACCOUNT], work_package=by_role[ROLE_WORK_PACKAGE],
                     period=contract.period_column)


def state_columns(contract: Any) -> tuple[str, ...]:
    """The mapped columns, in a fixed order: what a schema check and a projection name. A contract
    with no `roles` key: exactly `COLUMNS`."""
    if contract.roles is None:
        return COLUMNS
    m = column_map(contract)
    names = (m.program, m.program_name, m.control_account, m.work_package, m.period,
             m.budget, m.planned, m.earned, m.actual, *extra_keys(contract))
    return tuple(dict.fromkeys(n for n in names if n is not None))


def extra_keys(contract: Any) -> tuple[str, ...]:
    """The columns of a roles contract's `key` that are not a hierarchy level, the period or the
    version column: the keys finer than (work package, period). A contract may declare them when each
    amount is `additive_over` each; the built-ins sum the amounts over them (`sum_over_extra_keys`).
    A contract with no `roles` key has none: the legacy fixed-name path is unchanged, one row per
    (work_package, period[, version])."""
    if contract.roles is None:
        return ()
    own = {c for c, _ in hierarchy_levels(contract)} | {contract.period_column, contract.version_column}
    return tuple(k for k in contract.key if k not in own)


def budget_form(contract: Any) -> Optional[str]:
    """Where the budget is one value: `program` (once per program) or `work_package` (once per work
    package, summed). A contract with no `roles` key is `program`. None: the budget is determined by
    neither, which `contract_problems` refuses."""
    if contract.roles is None:
        return "program"
    m = column_map(contract)
    held_by = contract.determined_by(m.budget)
    if m.program in held_by:
        return "program"
    if m.work_package in held_by:
        return "work_package"
    return None


def mapping_fingerprint(contract: Any) -> str:
    """First 16 hex of the sha256 of the canonical JSON of the column map: what a drill value says
    the rows were read under, so a value served under another mapping opens as stale."""
    text = json.dumps(dataclasses.asdict(column_map(contract)), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def level_column(contract: Any, level: str) -> str:
    """The column of a built-in's drill level word (a hierarchy role word)."""
    m = column_map(contract)
    try:
        return {ROLE_CONTROL_ACCOUNT: m.control_account, ROLE_WORK_PACKAGE: m.work_package}[level]
    except KeyError:
        raise ValueError(f"{level!r} is not a level a built-in's rows open at") from None


def _role_problems(contract: Any) -> list[str]:
    """`contract_problems` for a contract that declares `roles`."""
    cid = contract.contract_id
    problems: list[str] = []
    named = dict(contract.roles)
    for word in named:
        if word in MAPPED_ROLES:
            continue
        if word in ROLE_HOMES:
            problems.append(f"contract {cid!r} `roles` names {word!r}; its column is declared by "
                            f"`{ROLE_HOMES[word]}`")
        else:
            problems.append(f"contract {cid!r} `roles` names {word!r}, which is not a role; the roles are "
                            + ", ".join(MAPPED_ROLES))
    absent = [r for r in REQUIRED_MAPPED if r not in named]
    if absent:
        problems.append(f"contract {cid!r} `roles` does not name the required role(s): " + ", ".join(absent))
    if contract.scope is None:
        problems.append(f"contract {cid!r} is `scope: none`; a program is the scope, so the contract declares `scope`")
    if contract.period_column is None:
        problems.append(f"contract {cid!r} declares no `period.column`; the period column is declared there")
    if not hierarchy_levels(contract):
        problems.append(f"contract {cid!r} declares no `hierarchy`; the control account and the work "
                        "package are its last two levels")
    if problems:
        return problems + _generic_problems(contract)
    m = column_map(contract)
    cols = state_columns(contract)
    mapped = {"program": m.program, "program_name": m.program_name, "control_account": m.control_account,
              "work_package": m.work_package, "period": m.period, "budget": m.budget,
              "planned": m.planned, "earned": m.earned, "actual": m.actual}
    seen: dict[str, str] = {}
    for role, column in mapped.items():
        if column is None:
            continue
        if column in seen:
            problems.append(f"contract {cid!r} column {column!r} plays two roles, {seen[column]} and {role}")
        seen[column] = role
    problems += _version_collision(contract, {c for c in mapped.values() if c}
                                   | {c for c, _ in hierarchy_levels(contract)})
    missing = _contracts.undeclared(contract, cols)
    if missing:
        problems.append(f"contract {cid!r} does not declare column(s): " + ", ".join(missing))
    unrequired = sorted(set(cols) - set(contract.required))
    if unrequired:
        problems.append(f"contract {cid!r} does not require column(s) the read needs: " + ", ".join(unrequired))
    loose = _contracts.nullable(contract, cols)
    if loose:
        problems.append(f"contract {cid!r} does not declare column(s) nullable: false, "
                        "which the state is built from: " + ", ".join(loose))
    strings = tuple(c for c in (m.program, m.program_name, m.control_account, m.work_package, m.period,
                                *extra_keys(contract)) if c)
    wrong = _contracts.not_of(contract, strings, {"string"})
    if wrong:
        problems.append(f"contract {cid!r} does not type column(s) as string: " + ", ".join(wrong))
    wrong = _contracts.not_of(contract, (m.budget, m.planned, m.earned, m.actual), _contracts.NUMBER_TYPES)
    if wrong:
        problems.append(f"contract {cid!r} does not type column(s) as numbers: " + ", ".join(wrong))
    problems += _generic_problems(contract)
    extras = extra_keys(contract)
    for role in AMOUNT_ROLES:
        column = mapped[role]
        over = set(contract.additive_over.get(column) or ())
        if not {m.work_package, m.period} <= over:
            problems.append(f"contract {cid!r} {role} column {column!r} is not declared `additive_over` "
                            f"{m.work_package!r} and {m.period!r}; a cumulative column would be summed twice")
        for key in extras:  # an amount is summed over an extra key only when it says it may be: never silently
            if key not in over:
                problems.append(f"contract {cid!r} {role} column {column!r} is not declared `additive_over` the "
                                f"extra key {key!r}; the built-ins sum an amount over a key finer than "
                                f"({m.work_package}, {m.period}) only when the contract declares it additive over it")
    for key in extras:
        if key in mapped.values():
            problems.append(f"contract {cid!r} extra key {key!r} is also a role's column ({seen[key]}); an extra "
                            "key is its own column")
    if not contract.key or not {m.work_package, m.period} <= set(contract.key):
        problems.append(f"contract {cid!r} grain is not one row per ({m.work_package}, {m.period}): it does not hold "
                        f"the work package {m.work_package!r} and the period {m.period!r}; a key column that is not a hierarchy level, the period or the "
                        "version is an extra key, which the contract declares required, `nullable: false`, a "
                        "string and `additive_over` on planned, earned and actual")
    if m.program_name is not None and m.program not in contract.determined_by(m.program_name):
        problems.append(f"contract {cid!r} does not declare {m.program_name} determined by {m.program}")
    if m.work_package not in contract.determined_by(m.control_account):
        problems.append(f"contract {cid!r} does not declare {m.control_account} determined by {m.work_package}")
    if budget_form(contract) is None:
        problems.append(f"contract {cid!r} does not declare the budget column {m.budget!r} determined by "
                        f"the scope {m.program!r} or by the work package {m.work_package!r}")
    return problems


#: The class each hierarchy role's members are, shipped standard terms (Q4: the control account and the
#: work package are shipped levels; the WBS depth above them is declared).
_ROLE_CLASS: Mapping[str, str] = {
    ROLE_WBS: "WBSElement", ROLE_CONTROL_ACCOUNT: "ControlAccount", ROLE_WORK_PACKAGE: "WorkPackage",
}


def dimension_columns(contract: Any) -> tuple[tuple[str, str], ...]:
    """`(column, class URI)` of every column whose values are members of a class: the hierarchy's
    columns first (their class from their role, `hierarchy_levels`), then the contract's `dimensions`,
    deduped by column, in order. A column declared twice with two classes is a ValueError."""
    out: dict[str, str] = {}
    for column, role in hierarchy_levels(contract):
        out[column] = FIN + _ROLE_CLASS[role]
    for column, cls in contract.dimensions:
        uri = expand_class(cls)
        if out.setdefault(column, uri) != uri:
            raise ValueError(f"contract {contract.contract_id!r} column {column!r} is declared a member of "
                             f"{out[column]!r} by its hierarchy and of {uri!r} by its dimensions")
    # New form: a level is a member of its role's class, so a level declared `attribute` is refused.
    for column, _label, refers_to in contract.dimension_decls:
        if refers_to[0] == "attribute" and column in {c for c, _ in hierarchy_levels(contract)}:
            raise ValueError(f"contract {contract.contract_id!r} hierarchy level {column!r} is declared "
                             f"`attribute`; a level is a member of its role's class "
                             f"{FIN + _ROLE_CLASS[dict(hierarchy_levels(contract))[column]]!r}")
    return tuple(out.items())


def _read_projection(read: Callable[[str], Any], urn: str, *, program_id: Optional[str], contract: Any,
                     columns: tuple[str, ...], within_version: bool = False) -> Any:
    """The rows of ONE program, of the named `columns` and no others, collected under `max_rows()`.
    With `program_id=None`, the DISTINCT rows of EVERY program, and an empty frame is an answer
    (`read_dimension_rows`).

    `within_version=True`: over a contract that declares versions, the version column is selected as well,
    so a dependency is held within each version, and it is dropped after the check. The cap then counts the
    distinct rows of each version. A lookup that takes ONE value from the program's rows
    (`read_calendar_status`) leaves it False, so a value that differs by version refuses.

    The schema is checked against the contract before a row is collected (`check_contract_schema`),
    the filter keeps the rows whose scope column is `program_id`, the cap applies before collect,
    and the contract's value rules are checked after (`check_contract_rows`). Every outcome maps as
    `read_dataset_series` maps it; an empty frame is `NotInModel`."""
    import polars as pl

    t0 = time.perf_counter()
    try:
        lf = read(urn)
    except HTTPException:
        raise
    except Exception as exc:
        _raise_for_read_failure(exc)
    t1 = time.perf_counter()
    try:
        schema = lf.collect_schema()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    named = list(dict.fromkeys(columns))
    asked = named
    if within_version and contract.version_column and contract.version_column not in named:
        named = [*named, contract.version_column]
    check_contract_schema(schema, contract, tuple(named))
    cap = max_rows()
    try:
        if program_id is None:
            df = lf.select(named).unique().head(cap + 1).collect()
        else:
            df = lf.filter(pl.col(contract.scope) == program_id).select(named).head(cap + 1).collect()
    except Exception as exc:
        log.warning("asset scan failed: %s", type(exc).__name__)
        raise AssetUnavailable("the asset could not be scanned") from None
    t2 = time.perf_counter()
    log.info("asset read ticket_ms=%d scan_ms=%d sql_ms=0 rows=%d bytes=%d urn=%s",
             round((t1 - t0) * 1000), round((t2 - t1) * 1000), df.height, df.estimated_size(), urn)
    if df.height > cap:
        raise AssetTooLarge(cap)
    if df.height == 0 and program_id is not None:
        raise NotInModel(f"the asset holds no rows for program {program_id!r}")
    check_contract_rows(df, contract, projected=True)
    if named == asked:
        return df
    return df.select(asked) if program_id is not None else df.select(asked).unique()


class CalendarRead(NamedTuple):
    """What `read_calendar_status` returns: the declared calendar, and the status period the data
    reports (None when the contract declares no status column)."""
    calendar: Any
    status: Optional[str]
    status_column: Optional[str]


def read_calendar_status(read: Callable[[str], Any], urn: str, *, program_id: str,
                         contract: Any) -> CalendarRead:
    """ONE governed read for the calendar lookup, as the caller: the scope column, and the
    contract's status column when it declares one. The read is made even when it declares none,
    because the caller's access to the program's data is what the answer is gated on. A status
    value outside the declared calendar is `period_outside_calendar`; an undeclared calendar is
    `NotInModel`, naming the declaration. The answer has ONE status and no version, so the version column
    is not read: a status that differs by version is refused, never picked."""
    try:
        calendar = _fiscal_calendar.calendar_for(contract.calendar)
    except _fiscal_calendar.FiscalCalendarError as exc:
        raise NotInModel(str(exc)) from None
    sc = contract.status_column
    df = _read_projection(read, urn, program_id=program_id, contract=contract,
                          columns=(contract.scope, *((sc,) if sc else ())))
    status = df[sc][0] if sc else None
    if status is not None and status not in calendar.labels:
        raise ContractViolation("period_outside_calendar", "a period outside the fiscal calendar")
    return CalendarRead(calendar, status, sc)


def read_hierarchy_rows(read: Callable[[str], Any], urn: str, *, program_id: str,
                        contract: Any) -> tuple[tuple[str, ...], ...]:
    """ONE governed read for the hierarchy lookup, as the caller: the scope column and the
    contract's hierarchy columns, and no other (no amount is selected), but the version column when the
    contract declares versions: the dependencies are held within each version. Returns the distinct
    tuples of the hierarchy columns, top level first, of every version together."""
    df = _read_projection(read, urn, program_id=program_id, contract=contract, within_version=True,
                          columns=(contract.scope, *contract.hierarchy))
    return tuple(df.select(list(contract.hierarchy)).unique().iter_rows())


def read_dimension_rows(read: Callable[[str], Any], urn: str, *, contract: Any) -> Any:
    """ONE governed read for the dimension members, as the caller: the scope column and every
    dimension column (`dimension_columns`), and no other (no amount is selected), but the version column
    when the contract declares versions: it is read for the check and not returned. The DISTINCT rows
    of EVERY program the caller's ticket lets them read (no program filter), capped by `max_rows()`,
    and checked against the contract."""
    return _read_projection(read, urn, program_id=None, contract=contract, within_version=True,
                            columns=(contract.scope, *(c for c, _ in dimension_columns(contract))))


def dimension_members(df: Any, urn: str, contract: Any, as_of: Any, *,
                      versions: tuple[tuple[str, tuple[str, ...]], ...] = ()
                      ) -> dict[str, list[dict[str, Any]]]:
    """The members the declarations and the asset's distinct rows give, by class URI. NO I/O.

    One member per (class, id, program), null and empty values skipped. A DIMENSION COLUMN's
    values come from the rows (`df`, as `read_dimension_rows` returns them). A column that is a
    HIERARCHY level has the node's PATH for its id, `json.dumps([top, ..., this], ensure_ascii=False)`
    of the row's hierarchy values (the identity `lookups.hierarchy_answer` writes, no program in it),
    and the name for its label; a null or empty component at or above the level gives no member. Any
    other column's id and label are its value. A VERSION or a PERIOD
    never does: they are the declared version lists and the declared calendar's labels, one member
    per program present in the scope column, so a caller sees one exactly when they can view at
    least one of the dataset's programs. A version comes from the dataset rows' declared contracts
    (`versions`: (contract_id, labels) pairs), because the deployment contract is one row per
    (work_package, period) and cannot hold a version column. A label two row contracts declare is
    ONE member per program, its provenance naming the first contract in `contract_id` order: an
    order of provenance, not a choice of figures. A value the data carries and no declaration
    lists resolves to nothing."""
    scope = contract.scope
    programs = sorted({p for p in df[scope].to_list() if isinstance(p, str) and p})
    out: dict[str, list[dict[str, Any]]] = {}
    hierarchy = tuple(c for c, _ in hierarchy_levels(contract))
    for column, cls in dimension_columns(contract):
        # A hierarchy level's member is its PATH (`lookups.hierarchy_answer`'s identity): the row's values
        # of the hierarchy columns from the top level down to this one. Any other column's is its value.
        path_columns = list(hierarchy[:hierarchy.index(column) + 1]) if column in hierarchy else [column]
        seen: set[tuple[str, str]] = set()
        for program, *values in df.select([scope, *path_columns]).iter_rows():
            parts = ["" if v is None else str(v) for v in values]
            if not all(parts) or not isinstance(program, str) or not program:
                continue
            ident = json.dumps(parts, ensure_ascii=False) if column in hierarchy else parts[0]
            if (ident, program) in seen:
                continue
            seen.add((ident, program))
            out.setdefault(cls, []).append({
                "instance_id": ident, "label": parts[-1], "class_uri": cls, "program": program,
                "provenance": {"dataset": urn, "column": column, "as_of": as_of}})
    declared: list[tuple[str, tuple[str, ...], dict[str, Any]]] = []
    first: dict[str, str] = {}
    for cid, labels in sorted(versions, key=lambda v: v[0]):
        for label in labels:
            first.setdefault(label, cid)
    for cid in sorted(set(first.values())):
        declared.append((FIN + "Version", tuple(l for l, c in first.items() if c == cid),
                         {"contract": cid, "declaration": "version_dimension"}))
    try:
        calendar = _fiscal_calendar.calendar_for(contract.calendar)
    except _fiscal_calendar.FiscalCalendarError:
        calendar = None
    if calendar is not None and calendar.labels:
        declared.append((FIN + "FiscalPeriod", calendar.labels,
                         {"contract": contract.contract_id, "declaration": "calendar",
                          "calendar_id": calendar.calendar_id}))
    for cls, labels, provenance in declared:
        for program in programs:
            for label in labels:
                out.setdefault(cls, []).append({
                    "instance_id": label, "label": label, "class_uri": cls, "program": program,
                    "provenance": dict(provenance)})
    for members in out.values():
        members.sort(key=lambda m: (m["instance_id"], m["program"]))
    return out


def require_grant(read: Callable[[str], Any], urn: str) -> None:
    """Refuse unless the caller may read `urn`: the ticket `read_rows` takes first (the client's
    `get_dataframe_with_ticket` asks the gateway's `/authorize` before it returns a frame), and
    nothing scanned. `read` is `main`'s ticketed reader; its `HTTPException` passes through
    untouched."""
    try:
        read(urn)
    except HTTPException:
        raise
    except Exception as exc:
        _raise_for_read_failure(exc)


def _raise_for_read_failure(exc: Exception) -> None:
    """Map the client's outcome to ours. Unknown failures are unavailable, logged by TYPE only."""
    _client, not_entitled, mesh_unavailable = _load_client()
    if isinstance(exc, not_entitled):
        raise AssetDenied() from None
    if isinstance(exc, mesh_unavailable):
        log.warning("asset read unavailable: %s", type(exc).__name__)
        raise AssetUnavailable("the mesh could not serve the read") from None
    log.warning("asset read failed: %s", type(exc).__name__)
    raise AssetUnavailable("the read failed") from None
