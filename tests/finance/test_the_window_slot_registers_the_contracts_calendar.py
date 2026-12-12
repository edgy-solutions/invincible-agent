"""With a dataset and several calendars declared, every built-in's `window` slot registers the
dataset contract's calendar, in calendar order (the architect's order, 2026-12-01).

It was the seed's periods intersected with the calendar in force: the six the seed reports, not the
calendar the built-ins now answer from.
"""
from __future__ import annotations

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, fiscal_calendar  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    world,
)
from tests.finance.test_the_built_ins_read_the_contracts_calendar import CALS, declare  # noqa: E402


def _windows(calls):
    return {c["fn"]: [s for s in c["slots"] if s["name"] == "window"] for c in calls
            if any(s["name"] == "window" for s in c["slots"])}


def test_every_built_in_window_slot_is_the_dataset_contracts_calendar(world, monkeypatch):
    declare(monkeypatch, *CALS)
    labels = list(fiscal_calendar.calendar_for(world.contract.calendar).labels)
    assert labels and list(asset_inputs.dataset_calendar_labels()) == labels
    built_ins = {v["fn"] for v in engine.VERBS}
    seen = _windows([c for c in engine._registration_calls() if c["fn"] in built_ins])
    assert {"fin_performance_indices", "fin_variance_drivers"} <= set(seen)
    for fn, slots in seen.items():
        for slot in slots:
            assert slot["values"][:len(labels)] == labels  # then the quarter, half, year labels and phrases, fn


@pytest.mark.parametrize("world", ["ev_fixture"], indirect=True)
def test_with_no_dataset_the_slot_is_what_it_was(world, monkeypatch):
    """Control: the seed's own periods when no dataset is configured (one calendar declared)."""
    monkeypatch.delenv("FIN_DATASET_URN")
    fiscal_calendar._cache.clear()
    seeded = [p for p in engine.fiscal_periods() if any(f.period == p for f in engine.STATE.facts)]
    seen = _windows([c for c in engine._registration_calls() if c["fn"] == "fin_performance_indices"])
    for slot in seen["fin_performance_indices"]:
        assert slot["values"][:len(seeded)] == seeded
