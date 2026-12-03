"""Program C's rows, generated: a notional fixture, every name invented, no randomness (2026-12-02).

`python make_program_c.py` writes `program_c.csv` beside this file; `render()` returns the same bytes
in memory, which `tests/finance/test_program_c_answers_every_function.py` compares to the checked-in
file. 2 projects x 2 org units x 2 cost accounts x 2 tasks x 13 periods x 2 scenarios = 416 rows.

FORECAST differs from BASELINE only in `ac_usd` (x1.15) and `ev_usd` (x0.95), from the 9th period on.
All amounts are whole cents.
"""
from __future__ import annotations

import csv
import io
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

HEADER = ["project", "project_title", "org_unit", "cost_account", "task_code", "acct_period", "scenario",
          "pv_usd", "ev_usd", "ac_usd", "task_budget", "vendor", "note"]
PROJECTS = {"NC-ALDER": ("Alder Works (notional)", "AL"), "NC-BIRCH": ("Birch Yard (notional)", "BI")}
SCENARIOS = ("BASELINE", "FORECAST")
PERIODS = [f"FY27-P{n}" for n in range(1, 14)]
FORECAST_FROM = 9  # the period number FORECAST departs from BASELINE

# per cost account (four per project, in order): the share of plan earned, and the cost efficiency
# (earned per dollar spent). ALDER's accounts 1 and 2 are over cost, 2 and 3 behind schedule;
# BIRCH's 1 and 3 are over cost and 1 and 2 are behind schedule.
SCHEDULE = {"AL": ("1.00", "0.90", "0.93", "1.04"), "BI": ("0.95", "0.88", "1.02", "1.06")}
EFFICIENCY = {"AL": ("0.92", "0.88", "1.03", "1.05"), "BI": ("0.90", "1.04", "0.97", "1.01")}
CENT = Decimal("0.01")


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _tasks():
    """`(project, code, org_unit, cost_account, task_code, task_index, account_index)` in generation order."""
    out, task_no = [], 0
    for project, (_title, tag) in PROJECTS.items():
        for a in range(4):  # four cost accounts a project, two to an org unit, two tasks to an account
            org = f"OU-{tag}-{'DESIGN' if a < 2 else 'BUILD'}"
            for t in range(2):
                task_no += 1
                out.append((project, tag, org, f"ACCT-{tag}-{a + 1}", f"TSK-{tag}-{task_no:02d}", task_no, a))
    return out


def rows() -> list[dict[str, str]]:
    out = []
    for project, tag, org, account, task, i, a in _tasks():
        plan = {n: Decimal(1_000_000 + 50_000 * i + 10_000 * n + 17 * i * n) / 100 for n in range(1, 14)}
        budget = cents(sum(plan.values()) * Decimal("1.15"))
        for n, period in enumerate(PERIODS, start=1):
            pv = cents(plan[n])
            ev = cents(pv * (Decimal(SCHEDULE[tag][a]) + Decimal(n % 3) / 100))
            ac = cents(ev / Decimal(EFFICIENCY[tag][a]))
            for scenario in SCENARIOS:
                e, c = ev, ac
                if scenario == "FORECAST" and n >= FORECAST_FROM:
                    e, c = cents(ev * Decimal("0.95")), cents(ac * Decimal("1.15"))
                out.append({
                    "project": project, "project_title": PROJECTS[project][0], "org_unit": org,
                    "cost_account": account, "task_code": task, "acct_period": period, "scenario": scenario,
                    "pv_usd": f"{pv:.2f}", "ev_usd": f"{e:.2f}", "ac_usd": f"{c:.2f}",
                    "task_budget": f"{budget:.2f}",
                    "vendor": f"VND-{tag}-{(i % 3) + 1}",
                    "note": "" if (i + n) % 4 else f"rework {task}"})
    return sorted(out, key=lambda r: tuple(r[c] for c in HEADER[:7]))


def render() -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=HEADER, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows())
    return buf.getvalue().encode("utf-8")


if __name__ == "__main__":
    (Path(__file__).resolve().parent / "program_c.csv").write_bytes(render())
