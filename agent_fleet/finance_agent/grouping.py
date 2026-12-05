"""Group by and filter on DECLARED dimensions: a dataset row drawn as MULTI_SERIES, over_periods form.

Pure over a contract and a polars frame; no I/O, no web framework. A row opts in under
`inputs.params` (`group_by: {dimensions: declared, max: N}` and/or `filter: {dimensions: declared}`,
checked at load by `measure_verbs`); a request then names the controls, `main` reads the rows as the
caller and this module checks every control, filters, and cuts the frame into groups.

A refusal is a `Refused`: the route's 422 body, `{"refused": <code>, ...}`. No value the caller
named is ever in one (a value's presence in an asset is the caller's grant to know, not the
request's to probe), and the SAME body answers every cause of one code.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional, Sequence

#: Groups an over_periods run may produce (proposal section 4.3.1); more is refused, never truncated.
MAX_GROUPS = 500
#: The most dimensions a row may allow in one `group_by`.
MAX_GROUP_BY = 3
#: How a null reads in a group value and a filter value (the drill's `None`).
NULL_TEXT = "None"
CONTROL_PARAMS = ("group_by", "filter")


class Refused(Exception):
    """A refusal of a control: `detail` is the whole 422 body's `detail`."""

    def __init__(self, detail: dict[str, Any]):
        super().__init__(detail.get("refused", ""))
        self.detail = detail


def _bad(param: str) -> Refused:
    return Refused({"refused": "bad_control", "param": param})


def declared_dimensions(contract: Any, *, row_params: Iterable[str],
                        exclude: Iterable[str] = ()) -> tuple[str, ...]:
    """The columns a row may group or filter by, in order, deduplicated: the contract's hierarchy
    levels, its `dimensions` columns, its grain columns that are not the scope, the period or the
    version column, then the version column when the contract declares one and the row takes no
    version param. Never the scope, the period, a personal_data column, or a column the contract
    does not declare. `exclude` adds columns the ROW names in those roles."""
    scope, period, version = contract.scope, contract.period_column, contract.version_column
    row_params = set(row_params)
    # New form: `dimension_decls` holds every declared dimension, an `attribute` one included; `dimensions`
    # holds its class entries only, a subset. Old form: `dimensions` is all there is.
    declared = ([c for c, _, _ in contract.dimension_decls]
                if contract.form == "new" else [c for c, _ in contract.dimensions])
    out: list[str] = [*contract.hierarchy, *declared,
                      *(k for k in contract.key if k not in (scope, period, version))]
    if version and not row_params & {"version", "version_a", "version_b"}:
        out.append(version)
    never = {scope, period, *exclude} | set(contract.personal)
    return tuple(c for c in dict.fromkeys(out) if c not in never and c in contract.types)


def parse(params: dict[str, Any], *, max_group_by: int, group_by_declared: bool,
          filter_declared: bool) -> tuple[list[str], list[dict[str, Any]]]:
    """`(group_by, filter)` as the request names them, the shapes checked (`bad_control`). A control
    the row did not declare is not here: the route's unknown-param 400 came first."""
    group_by: list[str] = []
    filters: list[dict[str, Any]] = []
    if group_by_declared and params.get("group_by") is not None:
        group_by = check_group_by(params["group_by"], max_group_by)
    if filter_declared and params.get("filter") is not None:
        filters = check_filter(params["filter"])
    return group_by, filters


def check_group_by(value: Any, max_group_by: int) -> list[str]:
    if (not isinstance(value, list) or len(value) > max_group_by
            or not all(isinstance(d, str) and d for d in value) or len(set(value)) != len(value)):
        raise _bad("group_by")
    return list(value)


def check_filter(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise _bad("filter")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in value:
        if (not isinstance(item, dict) or set(item) != {"dimension", "in"}
                or not isinstance(item["dimension"], str) or not item["dimension"]
                or item["dimension"] in seen
                or not isinstance(item["in"], list) or not item["in"]
                or not all(isinstance(v, str) for v in item["in"])):
            raise _bad("filter")
        seen.add(item["dimension"])
        out.append({"dimension": item["dimension"], "in": list(item["in"])})
    return out


def check_dimensions(group_by: Sequence[str], filters: Sequence[dict[str, Any]],
                     offered: Sequence[str]) -> None:
    """`dimension_not_offered`: one body for every cause (unknown, undeclared, personal, the scope,
    the period), naming the control and never the dimension."""
    if any(d not in offered for d in group_by):
        raise Refused({"refused": "dimension_not_offered", "param": "group_by"})
    if any(f["dimension"] not in offered for f in filters):
        raise Refused({"refused": "dimension_not_offered", "param": "filter"})


def _text(column: str):
    import polars as pl
    return pl.col(column).cast(pl.String).fill_null(NULL_TEXT)


def check_values(frame: Any, filters: Sequence[dict[str, Any]]) -> None:
    """`value_not_offered`: each filter value is among the DISTINCT values of its column in `frame`,
    the rows this caller was authorised to read. The same body whether a value is nowhere in the
    asset or only in rows the caller cannot read."""
    for f in filters:
        present = set(frame.select(_text(f["dimension"]).unique()).to_series().to_list())
        if not set(f["in"]) <= present:
            raise Refused({"refused": "value_not_offered", "param": "filter"})


def apply_filter(frame: Any, filters: Sequence[dict[str, Any]]) -> Any:
    """The rows of `frame` every filter keeps (AND across dimensions)."""
    for f in filters:
        frame = frame.filter(_text(f["dimension"]).is_in(f["in"]))
    return frame


def check_additive(contract: Any, group_by: Sequence[str], period_column: str,
                   per_period: dict[str, str], scope: str = "") -> None:
    """`not_additive`: a `per_period` column is summed over the grain columns the grouping collapses
    (the key less the group_by, the period and the scope); every one must be in the column's
    `additive_over`, and absent `additive_over` is additive over nothing."""
    collapsed = set(contract.key) - set(group_by) - {period_column, scope, contract.scope}
    for keyword, column in per_period.items():
        over = collapsed - set(contract.additive_over.get(column, ()))
        if over:
            raise Refused({"refused": "not_additive", "keyword": keyword, "column": column,
                           "over": sorted(over)[0]})


def count_groups(frame: Any, group_by: Sequence[str]) -> int:
    """How many groups `groups` would make, counted on the keys alone, so the cap refuses before
    any frame is split."""
    if frame.height == 0:
        return 0
    if not group_by:
        return 1
    return frame.select(*(_text(d).alias(f"__g{i}") for i, d in enumerate(group_by))).unique().height


def groups(frame: Any, group_by: Sequence[str]) -> list[tuple[dict[str, str], Any]]:
    """`[(group, sub-frame)]`, `group` as `{dimension: text}` in `group_by` order, sorted by the
    key tuple. No `group_by` is one group over the whole frame, with an empty `group`. A frame
    with no rows has no groups."""
    if frame.height == 0:
        return []
    if not group_by:
        return [({}, frame)]
    keyed = frame.with_columns(*(_text(d).alias(f"__g{i}") for i, d in enumerate(group_by)))
    names = [f"__g{i}" for i in range(len(group_by))]
    out = []
    for key, sub in keyed.group_by(names, maintain_order=True):
        out.append((dict(zip(group_by, key)), sub.drop(names)))
    out.sort(key=lambda g: tuple(g[0].values()))
    return out


def match_group(frame: Any, group: dict[str, str]) -> Any:
    """The rows of `frame` in one group (a drill's read)."""
    for d, v in group.items():
        frame = frame.filter(_text(d) == v)
    return frame


def check_cap(count: int) -> None:
    if count > MAX_GROUPS:
        raise Refused({"refused": "overlay_input_too_large"})


def token_params(group: dict[str, str], filters: Sequence[dict[str, Any]]) -> dict[str, str]:
    """What a drill token carries of the controls: a token's params are text, so each is JSON."""
    import json
    out: dict[str, str] = {}
    if group:
        out["group"] = json.dumps(group, separators=(",", ":"), ensure_ascii=False)
    if filters:
        out["filter"] = json.dumps(list(filters), separators=(",", ":"), ensure_ascii=False)
    return out


def from_token(params: dict[str, str], offered: Sequence[str], max_group_by: int
               ) -> Optional[tuple[dict[str, str], list[dict[str, Any]]]]:
    """`(group, filters)` a token's params name, or None when they are not ones this row serves
    (the caller answers `drill_invalid`)."""
    import json
    try:
        group = json.loads(params["group"]) if "group" in params else {}
        filters = check_filter(json.loads(params["filter"])) if "filter" in params else []
        if (not isinstance(group, dict) or len(group) > max_group_by
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in group.items())):
            return None
        check_dimensions(list(group), filters, offered)
    except (ValueError, TypeError, Refused):
        return None
    return group, filters
