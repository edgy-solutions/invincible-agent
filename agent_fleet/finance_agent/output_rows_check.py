"""The built-ins' `VALUE_UNIT`, `CURRENCY_ROWS` and `SERIES` are checked against the output rows.

The tables in `measures` say, in code, which verbs answer in money and which of their fields are
series. The output rows (`policy/outputs/*.yaml`) say the same thing in the contract's terms. This
check holds the two to one answer: engine-fin runs it at startup, where it loads its other policy,
and raises on any problem. A problem is a string naming the verb (if any), the measure and the row.

A money measure of a dataset verb says `unit: contract`: the dataset's currency, which the contract
declares and the rows never name. The seed's own grid (`fin_funding_status`, `source: seed`) always
answers in the seed's dollars, so its row says the literal `LITERAL_UNIT` gives.

For every verb in `measures.OUTPUT_URI`:
  (a) the class has a row;
  (b) every key in `SERIES[verb]` is a measure of that row, with exactly the SERIES unit (absent = absent);
  (c) a verb in `VALUE_UNIT` has its primary measure in `LITERAL_UNIT[verb]` if listed, else `"contract"`;
  (d) a verb not in `VALUE_UNIT` has every `SERIES` key dimensionless in the row;
  (e) every unit in the row of a verb in `CURRENCY_ROWS` is `"periods"` or the verb's money unit
      (`LITERAL_UNIT[verb]` if listed, else `"contract"`): a literal "USD" on a dataset row is refused,
      and `"contract"` on the funding grid is refused;
and over every row in `rows`:
  (f) `unit: contract` is refused on a measure of a row that no verb in `CURRENCY_ROWS` outputs.
A unit of any kind on a series that `SERIES` declares dimensionless (cpi) is already refused by (b) and (d).

The lookups and the drill rows have no `SERIES` and no `VALUE_UNIT`, so only (a) and (f) apply to them.
`fin_performance_indices` is in `CURRENCY_ROWS` and not in `VALUE_UNIT` on purpose: an index is a ratio
(the envelope sends no unit) and its row still carries amounts in the program's currency.
"""
from __future__ import annotations

from typing import Any, Mapping

try:  # flat in the image (/app), packaged in the repo
    import measures as _measures
except ImportError:
    from agent_fleet.finance_agent import measures as _measures

#: THIS CHECK'S OWN; its keys are `VALUE_UNIT`: the measure whose unit is the verb's money unit.
PRIMARY_MEASURE: dict[str, str] = {
    "fin_variance_analysis": "variance",
    "fin_eac_calculation": "eac",
    "fin_eac_comparison": "value",
    "fin_burn_rate": "burn",
    "fin_variance_drivers": "contribution",
    "fin_funding_status": "authorized",
}

_LENGTH_UNIT = "periods"

#: The word a row uses for a money measure in the dataset's currency.
_CONTRACT = _measures.CONTRACT

#: A `source: seed` verb always answers from the seed, so its row states the seed's literal unit.
LITERAL_UNIT: dict[str, str] = {"fin_funding_status": _measures.SEED_CURRENCY}


def _money_unit(verb: str) -> str:
    return LITERAL_UNIT.get(verb, _CONTRACT)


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
            money = _money_unit(verb)
            primary = PRIMARY_MEASURE.get(verb)
            if primary not in measures:  # (c)
                problems.append(f"{verb}: primary measure {primary!r} is not a measure of {uri}")
            elif measures[primary].unit != money:
                problems.append(f"{verb}: primary measure {primary!r} has unit {measures[primary].unit!r} "
                                f"in the row of {uri}; expected {money!r}")
        else:
            for series in _measures.SERIES.get(verb, []):  # (d)
                key = series["key"]
                if key in measures and measures[key].unit is not None:
                    problems.append(f"{verb}: series {key!r} is dimensionless in SERIES (verb not in "
                                    f"VALUE_UNIT) and has unit {measures[key].unit!r} in the row of {uri}")
        if verb in _measures.CURRENCY_ROWS:
            money = _money_unit(verb)
            for key, m in measures.items():  # (e)
                if m.unit is not None and m.unit not in (money, _LENGTH_UNIT):
                    problems.append(f"{verb}: measure {key!r} has unit {m.unit!r} in the row of {uri}; "
                                    f"expected {money!r} or {_LENGTH_UNIT!r}")
    money_uris = {_measures.OUTPUT_URI[v] for v in _measures.CURRENCY_ROWS if v in _measures.OUTPUT_URI}
    verbs_of: dict[str, list[str]] = {}
    for verb, uri in _measures.OUTPUT_URI.items():
        verbs_of.setdefault(uri, []).append(verb)
    for uri, row in sorted(rows.items()):  # (f), a row no money verb outputs
        if uri in money_uris:
            continue
        for key, m in (row.measures if isinstance(row.measures, dict) else {}).items():
            if m.unit == _CONTRACT:
                named = ", ".join(sorted(verbs_of.get(uri, []))) or "no fin verb"
                problems.append(f"measure {key!r} says unit {_CONTRACT!r} in the row of {uri}, which "
                                f"no verb answering in money outputs ({named})")
    return problems
