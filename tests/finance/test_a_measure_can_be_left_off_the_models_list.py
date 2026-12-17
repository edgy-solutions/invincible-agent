"""A measure row's `offered: false` leaves the action off the list the model picks from; the sandbox's four
refusal probes say it, and every other finance action is offered.

The action itself is unchanged: the probes' routes are held by test_the_refusal_probes_refuse_as_derived.py.
What the registration helper and the ontology service do with the flag is held by
tests/routing/test_an_action_can_be_registered_and_not_offered.py.

Run: .venv/Scripts/python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_a_measure_can_be_left_off_the_models_list.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import types
from pathlib import Path

import pytest

from agent_fleet.finance_agent import main as engine
from tests.finance.test_a_measure_is_an_overlay_row import _load, _refused, _sample_row, _write

REPO = Path(__file__).resolve().parents[2]
OVERLAYS = REPO / "policy" / "overlays"
PROBES = {"fin_probe_refusal_series", "fin_probe_refusal_path",
          "fin_probe_missing_column", "fin_probe_wrong_type"}


@pytest.fixture
def sandbox_rows(monkeypatch):
    """The rows the sandbox loads: the two folders values-sandbox.yaml names."""
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", os.pathsep.join(
        str(OVERLAYS / d / "measure_verbs") for d in ("sample", "sandbox")))
    rows = engine._load_declared()
    monkeypatch.setattr(engine, "DECLARED", rows)
    return rows


def _not_offered(calls):
    return {c["fn"] for c in calls if c["offered"] is False}


def test_only_the_four_probes_are_not_offered(sandbox_rows):
    calls = engine._registration_calls()
    fns = {c["fn"] for c in calls}
    assert PROBES < fns and {v["fn"] for v in engine.VERBS} < fns   # both populations are registered
    assert all(isinstance(c["offered"], bool) for c in calls)
    assert _not_offered(calls) == PROBES


def test_the_lifespan_hands_the_flag_to_the_registration_helper(sandbox_rows, monkeypatch):
    seen: list[dict] = []
    fake = types.ModuleType("utils.mesh_registration")
    fake.engine_mint = lambda **kw: (lambda: "stub-token")
    fake.register_engine_to_mesh = lambda **kw: seen.append(kw)
    pkg = types.ModuleType("utils")
    pkg.__path__ = []
    pkg.mesh_registration = fake
    monkeypatch.setitem(sys.modules, "utils", pkg)
    monkeypatch.setitem(sys.modules, "utils.mesh_registration", fake)

    async def go():
        async with engine.lifespan(engine.app):
            pass

    asyncio.run(go())
    measures = [k for k in seen if "/measure/" in k.get("endpoint_url", "")]
    assert len(measures) == len(engine._registration_calls())
    sent = {k["endpoint_url"].rsplit("/", 1)[1]: k["offered"] for k in measures}
    assert {fn for fn, offered in sent.items() if offered is False} == PROBES
    assert {offered for fn, offered in sent.items() if fn not in PROBES} == {True}


def test_a_row_without_the_key_is_offered():
    assert _sample_row().offered is True


@pytest.mark.parametrize("value", [True, False])
def test_a_row_says_either(tmp_path, value):
    d = _write(tmp_path, lambda raw: raw.update(offered=value))
    assert [r.offered for r in _load([d], tmp=tmp_path)] == [value]


@pytest.mark.parametrize("value", ["false", "true", "", 0, 1, None, []])
def test_a_value_that_is_not_a_boolean_is_refused_at_load(tmp_path, value):
    _refused(tmp_path, lambda raw: raw.update(offered=value), "`offered`", "true or false", repr(value))
