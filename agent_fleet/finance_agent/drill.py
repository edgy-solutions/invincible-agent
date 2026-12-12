"""The drill: the dataset rows an amount was computed from, opened from the amount.

A flow edge (and a sink member), a ranked built-in row, a walk's two totals, a variance candidate
and a series point (one that declares its `evidence`) each carry `row_count` and, when the read's receipt has an
as-of, an opaque `drill` value. `fin_drill_rows` pages the rows the value names; `POST
/drill_rows/download` serves them as a file. This module is PURE over frames and values: it reads
nothing, and every rule that needs the engine (the caller, the read, the receipt) is `main`'s.

THE VALUE. `"fd1." + base64url(compact JSON, sorted keys, no padding)` of `{as_of, measure,
module_sha256, params, path, members}`. It names NO column, NO URN and NO caller: the engine
rebuilds the predicate from its own declaration of the row (`path[i]` is the value of
`levels[i + 1]`; `levels[0]` is the scope, which `params.program_id` fills), so the value is a
claim about what the engine served, checked on the way back and never trusted. `as_of` is a string
end to end (ruled 2026-11-23/24): it rides inside the value and is compared byte for byte.
`members` is set only on a sink edge: the drill is then the rows under those members, never "the
parent less what is shown". A value is accepted only in the one canonical encoding `encode` writes.

A walk's end on a `minus` row is the root's value: both ends were summed over every row. On a
`compare` row an end was summed over ONE version's rows, and its value adds `walk_end: start|end`
to the edge's params (start is `version_b`, end is `version_a`); the engine rebuilds the version
predicate from its own declaration and the two version params, so the value names no column. A series
point's value has `params = {program_id, period, series, evidence}`: the row declares, per series,
which rows a point was computed from (`period`, `through` or `program`), and the value restates
the word it was served with, so a changed declaration is stale and never a different set of rows. A variance candidate's value
has `params = {program_id, period, category}` and the element as its path; it is held, when it
comes back, to the selection the program declares then.
"""
from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import inspect
import io
import json
import re
import typing
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple, Optional, Sequence

try:  # flat in the image (/app), packaged in the repo
    import asset_inputs as _asset_inputs
    import measures as _measures
except ImportError:
    from agent_fleet.finance_agent import asset_inputs as _asset_inputs
    from agent_fleet.finance_agent import measures as _measures

DRILL_FN = "fin_drill_rows"
DOWNLOAD_ROUTE = "/drill_rows/download"
PREFIX = "fd1."
DRILL_PAGE_MAX = 500
#: The formats the drill declares, served in `downloads` (cortex has no button of its own).
DOWNLOADS = ({"label": "CSV", "format": "csv"},)
FORMATS = frozenset(d["format"] for d in DOWNLOADS)
#: The ends of a walk, as a compare row's drill value names them (`walk_end`).
WALK_ENDS = ("start", "end")
PAGE_PARAMS = ("drill", "offset", "limit")
DOWNLOAD_PARAMS = ("drill", "format")
_KEYS = frozenset({"as_of", "measure", "module_sha256", "params", "path", "members"})
_NONE = "None"          # how a null level value reads in a path (`str(None)`), here and in the read
_FORMULA_LEADERS = ("=", "+", "-", "@", "\t", "\r")
_FILENAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


class DrillInvalid(ValueError):
    """The value is not one this engine served: malformed, or not in the one canonical form."""


def _canonical(doc: dict[str, Any]) -> str:
    raw = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def encode(*, as_of: str, measure: str, module_sha256: str, params: dict[str, str],
           path: Sequence[str], members: Optional[Sequence[Sequence[str]]]) -> str:
    return _canonical({
        "as_of": as_of, "measure": measure, "module_sha256": module_sha256, "params": dict(params),
        "path": list(path), "members": None if members is None else [list(m) for m in members],
    })


def _strings(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def decode(value: Any) -> dict[str, Any]:
    """The value's document, or `DrillInvalid`. Exactly the six keys, each of its type, in the one
    canonical encoding (so a value with whitespace, padding or reordered keys is refused)."""
    try:
        if not isinstance(value, str) or not value.startswith(PREFIX):
            raise DrillInvalid
        body = value[len(PREFIX):]
        doc = json.loads(base64.b64decode(body + "=" * (-len(body) % 4), altchars=b"-_", validate=True))
        if not isinstance(doc, dict) or set(doc) != _KEYS:
            raise DrillInvalid
        params = doc["params"]
        ok = (isinstance(doc["as_of"], str) and doc["as_of"] != ""
              and isinstance(doc["measure"], str) and doc["measure"] != ""
              and isinstance(doc["module_sha256"], str)
              and isinstance(params, dict) and all(isinstance(k, str) and isinstance(v, str)
                                                    for k, v in params.items())
              and isinstance(params.get("program_id"), str) and params["program_id"] != ""
              and _strings(doc["path"])
              and (doc["members"] is None
                   or (isinstance(doc["members"], list) and all(_strings(m) for m in doc["members"]))))
        if not ok or _canonical(doc) != value:
            raise DrillInvalid
        # A lone surrogate is a JSON string but no text: a frame cannot hold one (`UnicodeEncodeError`).
        json.dumps(doc, ensure_ascii=False).encode("utf-8")
    except DrillInvalid:
        raise
    except (ValueError, TypeError, binascii.Error, UnicodeError, RecursionError):
        raise DrillInvalid from None
    return doc


def check_depth(doc: dict[str, Any], levels: Sequence[str]) -> None:
    """`path` and every member are paths below the root: none longer than the levels below it, and a
    member is under `path`. Else `DrillInvalid`."""
    deepest = len(levels) - 1
    members = doc["members"]
    if len(doc["path"]) > deepest or any(len(m) > deepest or m[:len(doc["path"])] != doc["path"]
                                          for m in members or ()):
        raise DrillInvalid


# ── a built-in that opens ───────────────────────────────────────────────────────────────────

class Opens(NamedTuple):
    """How a built-in's ranked rows open to dataset rows: the parameter that names the level, the
    row key that names the entity at it, and the module whose bytes the value pins."""
    level_param: str
    key: str
    module: Any


#: The built-ins whose amounts are computed from the dataset rows whose level column is the row's
#: entity, over the asset. A built-in not here opens nothing.
BUILTIN_OPENS: dict[str, Opens] = {
    "fin_variance_drivers": Opens(level_param="level", key="entity_id",
                                  module=_measures.variance_driver_ranking),
}


def _declared_levels(fn: str) -> tuple[str, ...]:
    """The levels `fn` accepts, read from its signature: the `Literal` of its level parameter."""
    func = getattr(_measures, fn)
    return typing.get_args(typing.get_type_hints(func)[BUILTIN_OPENS[fn].level_param])


#: `{fn: its accepted levels}`; a level is a hierarchy role word, and the contract maps it to its
#: own column (`asset_inputs.level_column`).
BUILTIN_LEVELS: dict[str, tuple[str, ...]] = {fn: _declared_levels(fn) for fn in BUILTIN_OPENS}
#: `{fn: the sha256 of its module's bytes}`, once: the value pins it, and a changed module is stale.
BUILTIN_MODULE_SHA256: dict[str, str] = {
    fn: hashlib.sha256(Path(o.module.__file__).read_bytes()).hexdigest() for fn, o in BUILTIN_OPENS.items()}

for _fn, _levels in BUILTIN_LEVELS.items():
    if not _levels or any(level not in (_asset_inputs.ROLE_CONTROL_ACCOUNT, _asset_inputs.ROLE_WORK_PACKAGE)
                          for level in _levels):
        raise RuntimeError(f"{_fn}: a level that is not a hierarchy role cannot open to its rows")


def builtin_level(fn: str, params: dict[str, Any]) -> str:
    """The level `fn` answers at: the param given, else the signature's own default."""
    name = BUILTIN_OPENS[fn].level_param
    default = inspect.signature(getattr(_measures, fn)).parameters[name].default
    return params.get(name, default)


def window_text(periods: Sequence[str]) -> str:
    """A window as the value carries it: the canonical JSON of its periods, ordered and unique."""
    return json.dumps(list(periods), separators=(",", ":"))


def window_periods(text: Any) -> list[str]:
    """The periods a value's window names, or `DrillInvalid`: a non-empty JSON list of strings
    written exactly as `window_text` writes it."""
    try:
        got = json.loads(text) if isinstance(text, str) else None
    except (ValueError, RecursionError):
        got = None
    if not _strings(got) or not got or window_text(got) != text:
        raise DrillInvalid
    return got


def annotate_builtin(fn: str, rows: list[dict[str, Any]], frame: Any, contract: Any, *, as_of: Optional[str],
                     params: dict[str, Any], window: Optional[Sequence[str]],
                     version: Optional[str] = None) -> None:
    """In place: `row_count` on every ranked row, counted from `frame` (the frame the amounts were
    reduced from) under the row's entity at the answer's level, and a `drill` when `as_of` is a string.
    The value carries `mapping`, the fingerprint of the column map the rows were read under."""
    opens = BUILTIN_OPENS[fn]
    level = builtin_level(fn, params)
    counts = prefix_counts(frame, [_asset_inputs.column_map(contract).program,
                                   _asset_inputs.level_column(contract, level)])
    value_params = {"program_id": params["program_id"], "level": level,
                    "mapping": _asset_inputs.mapping_fingerprint(contract)}
    if window is not None:
        value_params["window"] = window_text(window)
    if version is not None:
        value_params["version"] = version  # a ranked row of one version opens that version's rows
    def one(row: dict[str, Any]) -> tuple[str, ...]:
        path = (str(row[opens.key]),)
        row["row_count"] = counts.get(path, 0)
        if as_of is not None:
            row["drill"] = encode(as_of=as_of, measure=fn, module_sha256=BUILTIN_MODULE_SHA256[fn],
                                  params=value_params, path=path, members=None)
        return path

    for row in rows:
        if row.get("node_kind") != "other":
            one(row)
            continue
        # THE REMAINDER ROW: it has no entity, so it opens the rows under its MEMBERS (the flow
        # sink's form: `path` empty, `members` their one-element paths, in member order), and its
        # count is the sum of theirs. Each member opens as a ranked row does.
        member_paths = [one(m) for m in row["members"]]
        row["row_count"] = sum(counts.get(p, 0) for p in member_paths)
        if as_of is not None:
            row["drill"] = encode(as_of=as_of, measure=fn, module_sha256=BUILTIN_MODULE_SHA256[fn],
                                  params=value_params, path=(), members=member_paths)


# ── a walk's two totals ─────────────────────────────────────────────────────────────────────

def annotate_walk(walk: dict[str, dict[str, Any]], df: Any, *, versions: Optional[dict[str, str]],
                  version_column: Optional[str], as_of: Optional[str], measure: str, module_sha256: str,
                  params: dict[str, str]) -> None:
    """In place: `row_count` on each end of `walk` ({start, end}), counted from `df` (the frame the
    totals were summed from), and a `drill` when `as_of` is a string. `versions` is None for a
    `minus` row, whose two ends were summed over EVERY row: each carries the root's count and the
    root's value. For a `compare` row it is `{"start": version_b, "end": version_a}`: an end counts
    the rows of its own version and its value adds `walk_end`."""
    counts = (dict(df.group_by(version_column).len().iter_rows()) if versions is not None else {})
    for name, end in walk.items():
        value_params = params if versions is None else {**params, "walk_end": name}
        end["row_count"] = df.height if versions is None else counts.get(versions[name], 0)
        if as_of is not None:
            end["drill"] = encode(as_of=as_of, measure=measure, module_sha256=module_sha256,
                                  params=value_params, path=(), members=None)


def walk_end_rows(df: Any, version_column: str, params: dict[str, str]) -> Any:
    """The rows of `df` a compare row's end was summed over: its version's. `params` is the value's,
    already checked to hold `walk_end` as "start" or "end"."""
    import polars as pl
    version = params["version_b"] if params["walk_end"] == "start" else params["version_a"]
    return df.filter(pl.col(version_column) == version)


# ── a series point ──────────────────────────────────────────────────────────────────────────

def annotate_series(rows: list[dict[str, Any]], df: Any, *, period_column: str, calendar: Sequence[str],
                    evidence: dict[str, str], as_of: Optional[str], measure: str, module_sha256: str,
                    program_id: str, extra_params: Optional[dict[str, str]] = None) -> None:
    """In place: on each row (a period), `evidence: {<series key>: {row_count, drill}}` for the series
    in `evidence` ({key: word}), counted from `df` (the frame the points were reduced from) in ONE
    pass over it; `drill` only when `as_of` is a string. `calendar` is the row's labels in order, so
    `through` runs in calendar order."""
    per_period = dict(df.group_by(period_column).len().iter_rows())
    through: dict[str, int] = {}
    running = 0
    for label in calendar:
        running += per_period.get(label, 0)
        through[label] = running
    for row in rows:
        period = row["period"]
        counts = {_asset_inputs.EVIDENCE_PERIOD: per_period.get(period, 0),
                  _asset_inputs.EVIDENCE_THROUGH: through.get(period, 0),
                  _asset_inputs.EVIDENCE_PROGRAM: df.height}
        row["evidence"] = {}
        for key, word in evidence.items():
            row["evidence"][key] = {"row_count": counts[word]}
            if as_of is not None:
                row["evidence"][key]["drill"] = encode(
                    as_of=as_of, measure=measure, module_sha256=module_sha256,
                    params={"program_id": program_id, "period": period, "series": key, "evidence": word,
                            **(extra_params or {})},
                    path=(), members=None)


def series_rows(df: Any, period_column: str, calendar: Sequence[str], word: str, period: str) -> Any:
    """The rows of `df` a series point was computed from: its own period's, every row up to and
    including it in the CALENDAR's order (never the labels', which sort P10 before P2), or all of them."""
    import polars as pl
    if word == _asset_inputs.EVIDENCE_PROGRAM:
        return df
    if word == _asset_inputs.EVIDENCE_PERIOD:
        return df.filter(pl.col(period_column) == period)
    order = {label: i for i, label in enumerate(calendar)}
    position = pl.col(period_column).replace_strict(order, return_dtype=pl.Int64)
    return df.filter(position <= order[period])


def series_scope(word: str, period: str) -> Optional[tuple[str, str]]:
    """`(period, basis)` for `dataset_provenance`, as the point's rows read: a `program` read names no period."""
    if word == _asset_inputs.EVIDENCE_PROGRAM:
        return None
    return (period, "period" if word == _asset_inputs.EVIDENCE_PERIOD else "cumulative")


# ── a variance candidate ────────────────────────────────────────────────────────────────────

def annotate_variances(rows: list[dict[str, Any]], paths: Sequence[Sequence[str]], frames: dict[str, Any],
                       levels: Sequence[str], *, ranges: dict[str, str], as_of: Optional[str], measure: str,
                       module_sha256: str, params: dict[str, str]) -> None:
    """In place: `row_count` on each candidate, counted from the rows its amount was computed from, and
    a `drill` when `as_of` is a string. `paths[i]` is the element of `rows[i]`; `frames` is
    `{range: the rows of that range}` and `ranges` is `{category id: its range}`."""
    counts = {name: prefix_counts(df, levels) for name, df in frames.items()}
    for row, path in zip(rows, paths, strict=True):
        category = row["category_id"]
        row["row_count"] = counts[ranges[category]].get(tuple(path), 0)
        if as_of is not None:
            row["drill"] = encode(as_of=as_of, measure=measure, module_sha256=module_sha256,
                                  params={**params, "category": category}, path=path, members=None)


# ── the rows under a path ───────────────────────────────────────────────────────────────────

def _key(column: str):
    """A level column as the text the read's paths hold: `str(v)`, a null as `None`."""
    import polars as pl
    return pl.col(column).cast(pl.String).fill_null(_NONE)


def prefix_counts(df: Any, levels: Sequence[str]) -> dict[tuple[str, ...], int]:
    """`{path prefix: rows under it}` over every prefix of every path the frame holds, the empty
    prefix (the root) counting them all. ONE PASS over the frame."""
    below = list(levels[1:])
    if not below:
        return {(): df.height}
    grouped = df.select([_key(c).alias(c) for c in below]).group_by(below).len()
    counts: dict[tuple[str, ...], int] = {}
    for *key, n in grouped.iter_rows():
        for k in range(len(key) + 1):
            prefix = tuple(key[:k])
            counts[prefix] = counts.get(prefix, 0) + n
    return counts


def annotate(edges: list[dict[str, Any]], df: Any, levels: Sequence[str], *,
             as_of: Optional[str], measure: str, module_sha256: str, params: dict[str, str]) -> None:
    """In place: `row_count` on every edge and every sink member, counted from `df` (the frame the
    amounts were reduced from), and a `drill` on each when `as_of` is a string. A sink edge counts,
    and drills, the rows under ITS MEMBERS (`path` is its parent's, `members` theirs); under
    `per_path: once` the count is still dataset rows, not groups."""
    counts = prefix_counts(df, levels)

    def drill(path: tuple[str, ...], members: Optional[list[tuple[str, ...]]]) -> dict[str, str]:
        if as_of is None:
            return {}
        return {"drill": encode(as_of=as_of, measure=measure, module_sha256=module_sha256,
                                params=params, path=path, members=members)}

    for edge in edges:
        path = tuple(edge["target"][1:])
        if "members" in edge:
            member_paths = [tuple(m["target"][1:]) for m in edge["members"]]
            for m, mp in zip(edge["members"], member_paths):
                m["row_count"] = counts.get(mp, 0)
                m.update(drill(mp, None))
            edge["row_count"] = sum(counts.get(mp, 0) for mp in member_paths)
            edge.update(drill(path[:-1], member_paths))
        else:
            edge["row_count"] = counts.get(path, 0)
            edge.update(drill(path, None))


def select(df: Any, levels: Sequence[str], path: Sequence[str],
           members: Optional[Sequence[Sequence[str]]]) -> Any:
    """The rows of `df` under `path`, or under any of `members` when they are given."""
    import polars as pl
    keys = [_key(c) for c in levels[1:]]
    prefixes = {tuple(path)} if members is None else {tuple(m) for m in members}
    by_length: dict[int, list[tuple[str, ...]]] = {}
    for prefix in prefixes:
        by_length.setdefault(len(prefix), []).append(prefix)
    if not by_length:
        return df.clear()
    if 0 in by_length:
        return df
    # One semi-join per prefix length: linear in the members plus the rows (an OR of one
    # condition per member is quadratic). The row ORDER of `df` is kept, no row is taken twice.
    index = "__drill_row"
    probe = df.select(pl.int_range(pl.len(), dtype=pl.UInt32).alias(index),
                      *[k.alias(f"__drill_k{i}") for i, k in enumerate(keys)])
    hits = []
    for n, group in by_length.items():
        cols = [f"__drill_k{i}" for i in range(n)]
        wanted = pl.DataFrame({c: [p[i] for p in group] for i, c in enumerate(cols)},
                              schema={c: pl.String for c in cols})
        hits.append(probe.join(wanted, on=cols, how="semi").get_column(index))
    rows = pl.concat(hits).unique().sort()
    return df[rows]


def ordered(df: Any, contract: Any) -> Any:
    """The rows in one order a person can page through: by the contract's grain columns, then by
    every remaining selected column (a list column excepted), stable."""
    import polars as pl
    key = [c for c in contract.key if c in df.columns]
    rest = [c for c in df.columns if c not in key
            and not isinstance(df.schema[c], (pl.List, pl.Array))]
    return df.sort([*key, *rest], maintain_order=True, nulls_last=True)


# ── the page and the file ───────────────────────────────────────────────────────────────────

def _numeric(contract: Any, columns: Sequence[str]) -> tuple[str, ...]:
    return tuple(c for c in columns if contract.types.get(c) in ("numeric", "float"))


def columns_of(df: Any, contract: Any) -> list[dict[str, str]]:
    """The contract columns the frame carries, in contract order. A contract declares no label or
    unit today, so `label` is the name and no `unit` is served."""
    return [{"name": c, "label": c} for c in df.columns]


def _cell(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (list, tuple)):
        return [_cell(x) for x in v]
    iso = getattr(v, "isoformat", None)
    return iso() if iso else str(v)


def rows_of(df: Any, contract: Any) -> list[dict[str, Any]]:
    """The frame's rows as JSON. A numeric value is `Decimal(str(x))` emitted by `_emit_money`: the
    cent-quantized float, and a `<name>_exact` string twin."""
    money = _numeric(contract, df.columns)
    rows = []
    for raw in df.iter_rows(named=True):
        row = {c: (Decimal(str(v)) if c in money and v is not None else _cell(v)) for c, v in raw.items()}
        _measures._emit_money([row], money_fields=money)
        rows.append(row)
    return rows


def filename(measure: str, program_id: str) -> str:
    return f"{_FILENAME_UNSAFE.sub('_', measure)}-{_FILENAME_UNSAFE.sub('_', program_id)}-rows.csv"


def _csv_cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        v = "; ".join(str(x) for x in v)
    text = str(v) if not isinstance(v, bool) else str(v).lower()
    # a cell a spreadsheet would read as a formula is prefixed, so it is read as text
    return "'" + text if isinstance(v, str) and text.startswith(_FORMULA_LEADERS) else text


def _exact_cell(v: Any) -> str:
    """A money cell: its exact string as it is (a negative amount starts with `-` and is no formula)."""
    return "" if v is None else str(v)


def csv_bytes(df: Any, contract: Any) -> bytes:
    """The header row of column names, then every row: a money column as its EXACT string, a string
    cell that starts like a formula prefixed with `'`. UTF-8, CRLF row ends."""
    money = set(_numeric(contract, df.columns))
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(df.columns)
    for row in rows_of(df, contract):
        writer.writerow([_exact_cell(row.get(f"{c}_exact")) if c in money else _csv_cell(row[c])
                         for c in df.columns])
    return out.getvalue().encode("utf-8")
