"""Spend pace: cumulative actual cost over the program's budget at completion. INVENTED example.

    spend pace = ACWP / BAC

A dimensionless fraction of the budget spent so far. UNDEFINED when BAC is 0: there is no budget
to take a fraction of, and `None` is the answer (the caller carries the reason).

Pure and Decimal: nothing is read or written, nothing is kept between calls, and the module imports
only what the measure-row loader allows.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

VERSION = "1.0.0"
INTERFACE = 1


def spend_pace(*, bac: Decimal, acwp: Decimal) -> Optional[Decimal]:
    """`acwp / bac`, or `None` when `bac` is 0."""
    if bac == 0:
        return None
    return acwp / bac
