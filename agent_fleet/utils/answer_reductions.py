"""ANSWER REDUCTIONS: the one entry that reduces the rows of ONE answer (sum, average, rank, top_n).

Nothing calls it yet. Each reducer sits behind its own setting, `REDUCER_<NAME>`, off by default and read at
call time. The rows are the answer's own, and the checks that make a figure safe to reduce (the output, the
member dimension, the offer, one value of every other grain name, the measure present, each row's own
currency) run before any reducer does. No network call and no model call is made here.
"""
from __future__ import annotations

import os
from typing import Any, Mapping, Union

try:
    from agent_fleet.utils.output_rows import OutputRow
    from agent_fleet.utils.reducers import (Averaged, NotOffered, Member, Ranked, Refused, Summed, TopN, average,
                                            average_offer, rank, rank_offer, sum_members, sum_offer, top_n,
                                            top_n_offer)
except ImportError:  # pragma: no cover - container flat layout
    from utils.output_rows import OutputRow  # type: ignore[no-redef]
    from utils.reducers import (Averaged, NotOffered, Member, Ranked, Refused, Summed, TopN,  # type: ignore[no-redef]
                                average, average_offer, rank, rank_offer, sum_members, sum_offer, top_n,
                                top_n_offer)

BUILT = ("sum", "average", "rank", "top_n")


def setting_name(reducer: str) -> str:
    """`REDUCER_SUM`, `REDUCER_AVERAGE`, `REDUCER_RANK`, `REDUCER_TOP_N`."""
    return "REDUCER_" + reducer.upper()


def reducer_enabled(reducer: str) -> bool:
    """The reducer's setting read at CALL time; on only for `true`, `1` or `yes`, any case."""
    return os.getenv(setting_name(reducer), "").strip().lower() in ("true", "1", "yes")


def _undefined_text(row: Mapping[str, Any]) -> Union[str, None]:
    """The row's `undefined` text: a string, or a mapping with `reason`."""
    got = row.get("undefined")
    if isinstance(got, str) and got:
        return got
    if isinstance(got, Mapping) and isinstance(got.get("reason"), str) and got["reason"]:
        return got["reason"]
    return None


def _unevaluated_text(row: Mapping[str, Any]) -> Union[str, None]:
    """Why the engine could not evaluate the row: its `reason`, on a row it marks `unresolvable`."""
    why = row.get("reason")
    return why if row.get("unresolvable") is True and isinstance(why, str) and why else None


# Where a row says the currency of its money measures. An output whose primary measure is a ratio says it as
# `amount_unit`, so that the ratio is never read as money.
_CURRENCY_KEYS = ("value_unit", "amount_unit")


def _currencies(rows: list[Any], dimension: str, measure: str, expected: Union[str, None]
                ) -> Union[Refused, list[Union[str, None]]]:
    """The currency each row states for itself, for a measure in the contract's currency. `expected` only
    checks it: a row with a figure and no currency is refused, never given one."""
    out: list[Union[str, None]] = []
    for r in rows:
        said = {r[k] for k in _CURRENCY_KEYS if isinstance(r.get(k), str) and r[k]}
        if len(said) > 1:
            return Refused("unit", f"{r.get(dimension)}: the row states two currencies {sorted(said)}")
        unit = said.pop() if said else None
        if unit is None and r.get(measure) is not None:
            return Refused("unit_declared", f"{r.get(dimension)}: {measure} is in the contract's currency and the "
                                            f"row states none")
        if unit is not None and expected is not None and unit != expected:
            return Refused("unit", f"{r.get(dimension)}: the row is in {unit}, not the expected {expected}")
        out.append(unit)
    return out


def reduce_answer(answer: Mapping[str, Any], row: OutputRow, reducer: str, *, measure: str, dimension: str,
                  class_has_hierarchy: bool, contract_unit: Union[str, None] = None,
                  direction: Any = None, n: Any = None,
                  ancestors: Union[Mapping[str, frozenset[str]], None] = None
                  ) -> Union[Summed, Averaged, Ranked, TopN, Refused]:
    """Reduce measure key `measure` of `answer`'s rows over member dimension `dimension` of output row `row`.
    `class_has_hierarchy` has no default: the caller says. A measure in the contract's currency takes its unit
    from each row; `contract_unit`, when given, is a check on that and never fills one in. The rules run in
    the order written and every refusal is whole."""
    # 1. built, 2. on
    if reducer not in BUILT:
        return Refused("not_built", f"reducer {reducer!r} is not built for an answer's rows; built: {list(BUILT)}")
    if not reducer_enabled(reducer):
        return Refused("off", f"{setting_name(reducer)} is off")
    # 3. the answer is this row's output, and has rows
    if not isinstance(answer, Mapping) or answer.get("output_uri") != row.output:
        return Refused("wrong_output", f"the answer is not {row.output}")
    rows = answer.get("rows")
    if not isinstance(rows, list):
        return Refused("no_rows", "the answer carries no list of rows")
    # 4. the member dimension is a grain name
    grain = row.grain if isinstance(row.grain, tuple) else ()
    if dimension not in grain:
        return Refused("no_member_dimension", f"{dimension!r} is not a grain name of {row.output}")
    # 5. the offer
    if reducer in ("sum", "average"):
        spec = row.period if dimension == "period" else row.dimensions.get(dimension)
        if spec is None or spec.refers_to[0] != "class":
            return Refused("not_offered", f"{dimension!r} does not refer to a class; its values have no IRI to "
                                          f"sum or average over")
        offered = (sum_offer if reducer == "sum" else average_offer)(row, measure, spec.refers_to[1])
    else:
        offered = (rank_offer(row, measure) if reducer == "rank" else top_n_offer(row, measure))
    if isinstance(offered, NotOffered):
        return Refused("not_offered", offered.reason)
    # 6. every other grain name holds one value across the rows
    if rows:
        for name in grain:
            if name == dimension:
                continue
            if any(not isinstance(r, Mapping) or r.get(name) in (None, "") for r in rows):
                return Refused("not_pinned", f"a row has no {name}; nothing shows the rows share one")
            values: list[Any] = []
            for r in rows:
                v = r[name]
                if not any(v == seen and type(v) is type(seen) for seen in values):
                    values.append(v)
            if len(values) != 1:
                return Refused("not_pinned", f"the rows hold {len(values)} values of {name}; keep one before reducing")
    # 7. the measure's key is in every row. A ranking also takes a row the engine says it could not evaluate:
    #    that member has no figure, and the row says why
    ranking = reducer in ("rank", "top_n")
    if any(not isinstance(r, Mapping) or (measure not in r and not (ranking and _unevaluated_text(r)))
           for r in rows):
        return Refused("measure_missing", f"a row has no {measure!r}; a missing figure is not a zero")
    # 8. members
    declared = row.measures[measure]  # type: ignore[index]  # the offer checked it
    units: Union[Refused, list[Union[str, None]]] = [declared.unit] * len(rows)
    if declared.unit == "contract":
        units = _currencies(rows, dimension, measure, contract_unit)
        if isinstance(units, Refused):
            return units
    members: list[Member] = []
    for r, unit in zip(rows, units):
        who = r.get(dimension)
        iri = "" if who is None or who == "" else str(who)
        value = r.get(measure)
        why = (_undefined_text(r) or _unevaluated_text(r)) if value is None else None
        members.append(Member(iri, value, unit, f"undefined: {why}" if why else None))
    # 9. run the reducer
    if reducer == "sum":
        return sum_members(members, measure=declared, dimension=dimension, ancestors=ancestors,
                           class_has_hierarchy=class_has_hierarchy)
    if reducer == "average":
        return average(members, measure=declared, ancestors=ancestors, class_has_hierarchy=class_has_hierarchy)
    if reducer == "rank":
        return rank(members, measure=declared, direction=direction)
    return top_n(members, measure=declared, direction=direction, n=n, max_n=row.max_n)
