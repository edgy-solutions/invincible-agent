"""The built-ins' `VALUE_UNIT` and `SERIES` are checked against the output rows.

`measures.VALUE_UNIT` and `measures.SERIES` say, in code, which unit a verb answers in and which of
its fields are series. The output rows (`policy/outputs/*.yaml`) say the same thing in the contract's
terms. This check holds the two to one answer: engine-fin runs it at startup, where it loads its other
policy, and raises on any problem. A problem is a string naming the verb and the measure.

For every verb in `measures.OUTPUT_URI`:
  (a) the class has a row;
  (b) every key in `SERIES[verb]` is a measure of that row, with exactly the SERIES unit (absent = absent);
  (c) a verb in `VALUE_UNIT` has its primary measure in that unit;
  (d) a verb not in `VALUE_UNIT` has every `SERIES` key dimensionless in the row;
  (e) every unit in the row of a verb in `VALUE_UNIT` is that unit or `"periods"`.

The lookups and the drill rows have no `SERIES` and no `VALUE_UNIT`, so only (a) applies to them.
(e) is not asked of a verb outside `VALUE_UNIT`: `fin_performance_indices` is outside it on purpose (an
index is a ratio) and its row still carries amounts in the program's unit.
"""
from __future__ import annotations

from typing import Any, Mapping

try:  # flat in the image (/app), packaged in the repo
    import measures as _measures
except ImportError:
    from agent_fleet.finance_agent import measures as _measures

#: THIS CHECK'S OWN, retired with `VALUE_UNIT`: the measure whose unit is the verb's `VALUE_UNIT`.
PRIMARY_MEASURE: dict[str, str] = {
    "fin_variance_analysis": "variance",
    "fin_eac_calculation": "eac",
    "fin_eac_comparison": "value",
    "fin_burn_rate": "burn",
    "fin_variance_drivers": "contribution",
    "fin_funding_status": "authorized",
}

_LENGTH_UNIT = "periods"


def check_builtin_rows(rows: Mapping[str, Any]) -> list[str]:
    """Problems between the built-ins' tables and `rows` (output URI -> `OutputRow`); empty when they agree."""
    problems: list[str] = []
    for verb, uri in sorted(_measures.OUTPUT_URI.items()):
        row = rows.get(uri)
        if row is None:  # (a)
            problems.append(f"{verb}: output {uri} has no output row")
            continue
        measures = row.measures if isinstance(row.measures, dict) else {}
        for series in _measures.SERIES.get(verb, []):  # (b)
            key, unit = series["key"], series.get("unit")
            if key not in measures:
                problems.append(f"{verb}: series {key!r} is not a measure of {uri}")
            elif measures[key].unit != unit:
                problems.append(f"{verb}: series {key!r} has unit {unit!r} and the row of {uri} says "
                                f"{measures[key].unit!r}")
        if verb in _measures.VALUE_UNIT:
            value_unit = _measures.VALUE_UNIT[verb]
            primary = PRIMARY_MEASURE.get(verb)
            if primary not in measures:  # (c)
                problems.append(f"{verb}: primary measure {primary!r} is not a measure of {uri}")
            elif measures[primary].unit != value_unit:
                problems.append(f"{verb}: primary measure {primary!r} has unit {measures[primary].unit!r} "
                                f"in the row of {uri}; VALUE_UNIT says {value_unit!r}")
            for key, m in measures.items():  # (e)
                if m.unit is not None and m.unit not in (value_unit, _LENGTH_UNIT):
                    problems.append(f"{verb}: measure {key!r} has unit {m.unit!r} in the row of {uri}; "
                                    f"expected {value_unit!r} or {_LENGTH_UNIT!r}")
        else:
            for series in _measures.SERIES.get(verb, []):  # (d)
                key = series["key"]
                if key in measures and measures[key].unit is not None:
                    problems.append(f"{verb}: series {key!r} is dimensionless in SERIES (verb not in "
                                    f"VALUE_UNIT) and has unit {measures[key].unit!r} in the row of {uri}")
    return problems
