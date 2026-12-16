"""An index condition that holds in EVERY period of an answer: `every_period {index, below|above}`.

Pure: no I/O, no import of `main`. `parse` checks the request's value; `apply` keeps the groups (parts) whose
PERIOD index (`cpi` / `spi`, never `cum_*`) strictly compares with the bound in every period the answer read,
and reports what it did. A group with no row in one of those periods, or no figure in one, does not meet.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

try:  # flat in the image (/app), packaged in the repo: the one `Refused` the engine's `grouping` raises
    from grouping import Refused
except ImportError:
    from agent_fleet.finance_agent.grouping import Refused

PARAM = "every_period"
OPS = ("below", "above")


@dataclass(frozen=True)
class Condition:
    index: str
    op: str  # "below" | "above"
    bound: Decimal


def _bad(reason: str) -> Refused:
    return Refused({"refused": "bad_condition", "param": PARAM, "reason": reason})


def parse(value: Any, offered: tuple[str, ...]) -> Condition:
    """The condition `value` states, or `Refused` (`bad_condition`) naming what is wrong. No value the caller
    sent is echoed."""
    if not isinstance(value, dict):
        raise _bad("it is a mapping {index, below|above}")
    unknown = sorted(str(k) for k in value if k not in ("index", *OPS))
    if unknown:
        raise _bad("it carries a key other than index, below and above")
    named = [op for op in OPS if op in value]
    if len(named) != 1:
        raise _bad("it names exactly one of below and above")
    index = value.get("index")
    if not isinstance(index, str) or index not in offered:
        raise _bad(f"index is one of {list(offered)}")
    raw = value[named[0]]
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str, Decimal)):
        raise _bad(f"{named[0]} is a number")
    try:
        bound = Decimal(str(raw))
    except InvalidOperation:
        raise _bad(f"{named[0]} is a number") from None
    if not bound.is_finite():
        raise _bad(f"{named[0]} is a finite number")
    return Condition(index, named[0], bound)


def _figure(row: dict[str, Any], index: str) -> Decimal | None:
    exact = row.get(f"{index}_exact")
    if exact is not None:
        return Decimal(str(exact))
    plain = row.get(index)
    return None if plain is None else Decimal(str(plain))


def apply(parts: list[list[dict[str, Any]]], cond: Condition) -> tuple[list[list[dict[str, Any]]], dict[str, Any]]:
    """`(the parts that meet, report)`. The periods are those the rows of ALL the parts give, in order of first
    appearance: a window period no part has a row for is not one of them."""
    periods = list(dict.fromkeys(r["period"] for part in parts for r in part))
    kept: list[list[dict[str, Any]]] = []
    without = 0
    for part in parts:
        by_period = {r["period"]: _figure(r, cond.index) for r in part}
        figures = [by_period.get(p) for p in periods]
        if any(f is None for f in figures):
            without += 1
            continue
        if all((f < cond.bound) if cond.op == "below" else (f > cond.bound) for f in figures):
            kept.append(part)
    return kept, {"index": cond.index, cond.op: str(cond.bound), "periods": periods,
                  "groups_considered": len(parts), "groups_meeting": len(kept),
                  "groups_without_a_figure": without}
