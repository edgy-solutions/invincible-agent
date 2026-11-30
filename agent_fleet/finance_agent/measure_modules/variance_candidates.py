"""Variance candidates: every element's variances, ranked by size, none chosen.

For each element at the declared level the caller supplies the period's and the cumulative sums of
planned, earned and actual, and for the completion variance the budget and the estimate summed over
the element's work packages. This module computes the amounts and ranks them. It does NOT select:
nothing is truncated, nothing is marked selected, and which of the candidates is worth a
corrective-action review is for the people responsible for the program.

    cv = earned - actual            percent = cv / earned * 100
    sv = earned - planned           percent = sv / planned * 100
    vac = budget - estimate         percent = vac / budget * 100

A zero base gives a percent of `None`, never zero. A zero amount is counted, not listed. Equal
absolute amounts SHARE a rank (1, 2, 2, 4), and are listed by path then category order.

`meets` (only for the forms that have it) says whether a row is at or above the declaration: a
threshold row compares `|amount|` and `|percent|` with the bounds (at or above, either sign), and
`either` / `both` combine the two with a null percent as unknown (None); a named row meets when its
path is declared. Rows that do not meet are still listed.

PURE AND DECIMAL. Inputs are `Decimal`, nothing is read, and the module imports nothing outside the
standard library. `VERSION` is the string the row must match and travels beside the figure.
"""
from __future__ import annotations

from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Any, Optional

VERSION = "1.0.0"

_BASE = {"cv": "earned", "sv": "planned"}


def _amount_and_base(cat: dict, el: dict) -> tuple[Optional[Decimal], Optional[Decimal]]:
    measure, rng = cat["measure"], cat["range"]
    if measure == "vac":
        v = el.get("vac")
        if v is None:
            return None, None
        return v["budget"] - v["estimate"], v["budget"]
    s = el[rng]
    earned, actual, planned = s["earned"], s["actual"], s["planned"]
    amount = earned - actual if measure == "cv" else earned - planned
    return amount, s[_BASE[measure]]


def _percent(amount: Decimal, base: Decimal) -> Optional[Decimal]:
    if base == 0:
        return None
    with localcontext() as c:
        c.prec = 60
        return amount * 100 / base


def _bound_meets(amount: Decimal, percent_f: Optional[Fraction], bound: dict) -> Optional[bool]:
    parts: list[Optional[bool]] = []
    if bound.get("amount") is not None:
        parts.append(abs(amount) >= bound["amount"])
    if bound.get("percent") is not None:
        parts.append(None if percent_f is None else abs(percent_f) >= Fraction(bound["percent"]))
    if len(parts) == 1:
        return parts[0]
    if bound["rule"] == "either":
        if any(p is True for p in parts):
            return True
        return None if any(p is None for p in parts) else False
    if any(p is False for p in parts):
        return False
    return None if any(p is None for p in parts) else True


def variance_candidates(*, elements: list[dict[str, Any]], selection: dict[str, Any]) -> dict[str, Any]:
    """Rank every non-zero (element, category) amount. See the module docstring for the shapes.

    `elements`: `{"path": tuple, "current": {planned, earned, actual}, "cumulative": {...},
    "vac": {"budget", "estimate"} | None}`. `selection`: `form`, `categories` (each `id`, `measure`,
    `range`, in display order), `thresholds` (id -> `{amount, percent, rule}`), `named` (paths),
    `carries_vac`.
    """
    form = selection["form"]
    cats = list(selection["categories"])
    carries_vac = selection["carries_vac"]
    not_carried = [c["id"] for c in cats if c["measure"] == "vac" and not carries_vac]
    live = [c for c in cats if c["id"] not in not_carried]
    named = {tuple(p) for p in selection.get("named", ())}
    thresholds = selection.get("thresholds", {})
    order = {c["id"]: n for n, c in enumerate(cats)}
    found: list[dict[str, Any]] = []
    at_zero = 0
    for el in elements:
        path = tuple(el["path"])
        for cat in live:
            amount, base = _amount_and_base(cat, el)
            if amount is None or amount == 0:
                at_zero += 1
                continue
            percent = _percent(amount, base)
            row: dict[str, Any] = {"path": path, "category_id": cat["id"], "amount": amount, "percent": percent}
            if form == "threshold":
                pf = None if percent is None else Fraction(amount) * 100 / Fraction(base)
                row["meets"] = _bound_meets(amount, pf, thresholds[cat["id"]])
            elif form == "named":
                row["meets"] = path in named
            found.append(row)
    found.sort(key=lambda r: (-abs(r["amount"]), r["path"], order[r["category_id"]]))
    rank, prev = 0, None
    for n, r in enumerate(found, start=1):
        a = abs(r["amount"])
        if a != prev:
            rank, prev = n, a
        r["rank"] = rank
    out: dict[str, Any] = {"rows": found, "at_zero": at_zero, "not_carried": not_carried}
    if form == "named":
        present = {tuple(e["path"]) for e in elements}
        out["named_absent"] = [list(p) for p in sorted(named - present)]
    if form in ("threshold", "named"):
        out["meets_count"] = sum(1 for r in found if r["meets"] is True)
        out["unknown_count"] = sum(1 for r in found if r["meets"] is None)
    return out
