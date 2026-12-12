"""The built-ins' money verbs and `SERIES` are checked against the output rows and the measure rows.

The tables in `measures` say, in code, which of a verb's fields are series. The measure rows
(`policy/measure_verbs/*.yaml`) say which verbs answer in money and in what unit: the row declares
`unit` (a `source: asset` row says `contract`, a `source: seed` row says the seed's `USD`). The output
rows (`policy/outputs/*.yaml`) say the same thing in the contract's terms. This check holds the three
to one answer: engine-fin runs it at startup, where it loads its other policy, and raises on any
problem. A problem is a string naming the verb (if any), the measure and the row.

A money measure of a dataset verb says `unit: contract`: the dataset's currency, which the contract
declares and the rows never name. The seed's own grid (`fin_funding_status`, `source: seed`) always
answers in the seed's dollars, so its output row says that literal. A verb's money unit is its measure
row's `unit` when declared, else the seed's if its row is `source: seed`, else `contract`.

`MONEY_VERBS` are the verbs whose answer is money (their keys are `PRIMARY_MEASURE`'s). For every verb in
`measures.OUTPUT_URI`:
  (a) the class has a row;
  (b) every key in `SERIES[verb]` is a measure of that row, with exactly the SERIES unit (absent = absent);
  (c) a verb in `MONEY_VERBS` has a measure row that declares a `unit`, and its primary measure has
      exactly that unit in the output row;
  (d) a verb not in `MONEY_VERBS` has every `SERIES` key dimensionless in the row;
  (e) every unit in the row of a verb in `CURRENCY_ROWS` is `"periods"` or the verb's money unit:
      a literal "USD" on a dataset row is refused, and `"contract"` on the funding grid is refused;
  (g) a verb not in `MONEY_VERBS` whose measure row declares a `unit` is refused: a unit on a ratio or a
      lookup is a lie the producer told;
and over every row in `rows`:
  (f) `unit: contract` is refused on a measure of a row that no verb in `CURRENCY_ROWS` outputs.
A unit of any kind on a series that `SERIES` declares dimensionless (cpi) is already refused by (b) and (d).

The lookups and the drill rows have no `SERIES` and are not money verbs, so only (a), (f) and (g) apply to
them. `fin_performance_indices` is in `CURRENCY_ROWS` and not in `MONEY_VERBS` on purpose: an index is a
ratio (its measure row declares no unit, so the envelope sends none) and its output row still carries
amounts in the program's currency.
"""
from __future__ import annotations

from typing import Any, Mapping

try:  # flat in the image (/app), packaged in the repo
    import measures as _measures
except ImportError:
    from agent_fleet.finance_agent import measures as _measures

#: THIS CHECK'S OWN; its keys are the money built-ins: the measure whose unit is the verb's money unit.
PRIMARY_MEASURE: dict[str, str] = {
    "fin_variance_analysis": "variance",
    "fin_eac_calculation": "eac",
    # the row declares the figure once, as `eac`; `value` is the card's alias, carried on the wire only
    "fin_eac_comparison": "eac",
    "fin_burn_rate": "burn",
    "fin_variance_drivers": "contribution",
    "fin_funding_status": "authorized",
}

#: The verbs whose ANSWER is money: the ones whose measure row must declare a `unit`.
MONEY_VERBS: frozenset[str] = frozenset(PRIMARY_MEASURE)

#: The verbs whose output ROWS carry amounts in the program's currency: `MONEY_VERBS` plus
#: `fin_performance_indices`, whose rows carry bcws/bcwp/acwp although its answer is a ratio, so it is
#: in this set and NOT in `MONEY_VERBS` (its measure row declares no unit and the envelope sends none).
CURRENCY_ROWS: frozenset[str] = MONEY_VERBS | {"fin_performance_indices"}

_LENGTH_UNIT = "periods"

#: The word a row uses for a money measure in the dataset's currency.
_CONTRACT = _measures.CONTRACT


def _money_unit(verb: str, source: Any) -> str:
    """The unit the verb's money measures say in the output row: the measure row's declared `unit`, else
    the seed's for a `source: seed` row, else the dataset's (`contract`)."""
    declared = getattr(source, "unit", "")
    if declared:
        return declared
    if getattr(source, "source", None) == "seed":
        return _measures.SEED_CURRENCY
    return _CONTRACT


def check_builtin_rows(rows: Mapping[str, Any], sources: Mapping[str, Any]) -> list[str]:
    """Problems between the built-ins' tables, the measure rows `sources` (measure_id -> `SourceRow`) and
    `rows` (output URI -> `OutputRow`); empty when they agree."""
    problems: list[str] = []
    for verb, uri in sorted(_measures.OUTPUT_URI.items()):
        row = rows.get(uri)
        if row is None:  # (a)
            problems.append(f"{verb}: output {uri} has no output row")
            continue
        source = sources.get(verb)
        declared = getattr(source, "unit", "")
        measures = row.measures if isinstance(row.measures, dict) else {}
        for series in _measures.SERIES.get(verb, []):  # (b)
            key, unit = series["key"], series.get("unit")
            if key not in measures:
                problems.append(f"{verb}: series {key!r} is not a measure of {uri}")
            elif measures[key].unit != unit:
                problems.append(f"{verb}: series {key!r} has unit {unit!r} and the row of {uri} says "
                                f"{measures[key].unit!r}")
        money = _money_unit(verb, source)
        if verb in MONEY_VERBS:
            if source is None:  # (c), the measure row is gone: a tombstone removed it
                problems.append(f"{verb} answers in money and has no measure row, so nothing declares "
                                f"its `unit`: a money built-in's row cannot be tombstoned. To change it, "
                                f"overlay a full row of the same `measure_id` that declares `unit`")
            elif not declared:  # (c), the measure row
                problems.append(f"{verb} answers in money and its measure row declares no `unit` (a "
                                f"`source: asset` row says `unit: {_CONTRACT}`, a `source: seed` row "
                                f"says `unit: {_measures.SEED_CURRENCY}`)")
            primary = PRIMARY_MEASURE.get(verb)
            if primary not in measures:  # (c), the output row
                problems.append(f"{verb}: primary measure {primary!r} is not a measure of {uri}")
            elif measures[primary].unit != money:
                problems.append(f"{verb}: primary measure {primary!r} has unit {measures[primary].unit!r} "
                                f"in the row of {uri}; expected {money!r}")
        else:
            if declared:  # (g)
                problems.append(f"{verb}: its measure row declares `unit: {declared}` but {verb} does not "
                                f"answer in money; a unit on a ratio or a lookup is refused")
            for series in _measures.SERIES.get(verb, []):  # (d)
                key = series["key"]
                if key in measures and measures[key].unit is not None:
                    problems.append(f"{verb}: series {key!r} is dimensionless in SERIES (verb not in "
                                    f"MONEY_VERBS) and has unit {measures[key].unit!r} in the row of {uri}")
        if verb in CURRENCY_ROWS:
            for key, m in measures.items():  # (e)
                if m.unit is not None and m.unit not in (money, _LENGTH_UNIT):
                    problems.append(f"{verb}: measure {key!r} has unit {m.unit!r} in the row of {uri}; "
                                    f"expected {money!r} or {_LENGTH_UNIT!r}")
    money_uris = {_measures.OUTPUT_URI[v] for v in CURRENCY_ROWS if v in _measures.OUTPUT_URI}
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
