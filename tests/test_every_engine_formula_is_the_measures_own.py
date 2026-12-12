"""An `engine_formula: true` row is held to the engine's own per-row formula (architect, 8 December, flag 9).

(a) the census, both ways: every such row in `policy/outputs` has exactly one registration across the engine
modules (`ROLL_UP_FORMULAS`), and every registration names such a row, with the same component names.
(b) the registered function is the one the per-row producer calls: patch it, and the producer's figure moves.
"""
from __future__ import annotations

import importlib
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from agent_fleet.finance_agent.measure_modules import funding_grid
from agent_fleet.planning_agent import measures as planning
from agent_fleet.planning_agent.seed import build_seed
from agent_fleet.planning_agent.state import PlanStore
from agent_fleet.utils.output_rows import load_output_rows

ROOT = Path(__file__).resolve().parents[1]


def _modules():
    out = subprocess.run(["git", "grep", "-l", "^ROLL_UP_FORMULAS = ", "--", "agent_fleet"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.split()
    return [importlib.import_module(p[:-3].replace("/", ".")) for p in out]


def _declared():
    return {(uri, key): tuple(local for local, _ in m.rolls_up.components)
            for uri, row in load_output_rows().items() if isinstance(row.measures, dict)
            for key, m in row.measures.items() if m.rolls_up is not None and m.rolls_up.engine}


def _registered():
    return [(t[0], t[1], tuple(t[2])) for mod in _modules() for t in mod.ROLL_UP_FORMULAS]


def test_the_census_finds_both_engine_modules():                       # the control: the census is not empty
    assert {m.__name__ for m in _modules()} == {planning.__name__, funding_grid.__name__}


def test_every_engine_formula_row_has_exactly_one_registration_and_the_reverse():
    declared, registered = _declared(), _registered()
    assert len(declared) == 4
    counts = Counter((o, k) for o, k, _ in registered)
    assert set(counts) == set(declared)                                 # no row without one, none without a row
    assert all(n == 1 for n in counts.values()), counts                 # exactly one each
    assert {(o, k): c for o, k, c in registered} == declared            # equal component local names


# ---- (b) the registered function is the per-row producer's own ---------------------------------------

SENTINEL = -12345.0


def _gap_rows():
    state = PlanStore(build_seed()).resolve("baseline")
    return [r for g in ("org", "initiative") for r in planning.plan_funding_gap(state, group_by=g)]


def _grid_rows():
    return funding_grid.build([("L1", "Line", "P1", 100, 40, 10), ("L2", "Line 2", "P1", 10, 40, 40)],
                              verdict=lambda a, o, e: "short", order=lambda s: s)


def test_the_unpatched_producers_serve_max_of_zero_and_the_difference():       # the control
    rows = _gap_rows()
    assert rows and any(r["shortfall"] > 0 for r in rows)
    assert any(r["gap"] < 0 for r in _grid_rows())                      # a surplus cell, so the clamp is reached
    for r in rows:
        assert r["shortfall"] == max(0, r["required"] - r["committed"])
        assert r["at_risk"] == max(0, r["required"] - r["secured"])
    for r in _grid_rows():
        assert r["shortfall"] == max(0, r["authorized"] - r["obligated"])
        assert r["at_risk"] == max(0, r["authorized"] - r["expended"])


@pytest.mark.parametrize("name", ["shortfall_of", "at_risk_of"])
def test_planning_serves_the_registered_function(monkeypatch, name):
    monkeypatch.setattr(planning, name, lambda a, b: SENTINEL)
    key = "shortfall" if name == "shortfall_of" else "at_risk"
    rows = _gap_rows()
    assert rows and all(r[key] == SENTINEL for r in rows)


@pytest.mark.parametrize("name", ["shortfall_of", "at_risk_of"])
def test_the_funding_grid_serves_the_registered_function(monkeypatch, name):
    monkeypatch.setattr(funding_grid, name, lambda a, b: SENTINEL)
    key = "shortfall" if name == "shortfall_of" else "at_risk"
    assert all(r[key] == SENTINEL for r in _grid_rows())


def test_the_registered_functions_are_the_modules_named_ones():
    for mod in (planning, funding_grid):
        fns = {t[1]: t[3] for t in mod.ROLL_UP_FORMULAS}
        assert fns == {"shortfall": mod.shortfall_of, "at_risk": mod.at_risk_of}
