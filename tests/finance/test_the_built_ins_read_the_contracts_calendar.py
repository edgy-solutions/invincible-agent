"""With several fiscal calendars declared, the built-ins over the dataset read the contract's.

A contract names its calendar (ruled 2026-11-23). The built-in measures and their period names read
"the only declared calendar", which is none when two are declared, so an engine with a dataset and
two calendars refused to boot. Each shipped contract is served here through the real boot
(`lifespan`, so `check_config` runs) with BOTH calendars declared, and every built-in's answer is
held to the same question's answer with the contract's calendar alone.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_the_built_ins_read_the_contracts_calendar.py
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, entities, fiscal_calendar, lookups  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.utils.dataset_contracts import ContractViolation  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, B_DIR, ONE, SAMPLE_CAL, _clean_env, token, world,
)
from tests.finance.test_fin_inputs_resolver import _BUILT_IN_PARAMS  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
ENV = "FIN_CALENDAR_OVERLAY_DIRS"
CALS = {"us_federal_fy26": SAMPLE_CAL, "program_b_445": B_DIR / "fin_calendar"}
BUILT_INS = sorted({v["fn"] for v in engine.VERBS} - set(lookups.LOOKUP_FNS))


def declare(monkeypatch, *calendar_ids):
    monkeypatch.setenv(ENV, os.pathsep.join(str(CALS[c]) for c in calendar_ids))
    fiscal_calendar._cache.clear()
    assert set(fiscal_calendar.declared_calendars()) == set(calendar_ids)


def ask(world, client, fn, **extra):
    world._bearer(ALICE)
    r = client.post(f"/measure/{fn}", headers={"Authorization": f"Bearer {token(ALICE)}"},
                    json={"params": {"program_id": ONE, **_BUILT_IN_PARAMS.get(fn, {}), **extra}, "user_email": ALICE})
    return r.status_code, r.json()


def unticketed(answer):
    """The answer without the one thing that is per read by design: the ticket's number."""
    status, body = answer
    return status, re.sub(r"tkt-\d+", "tkt", json.dumps(body, sort_keys=True))


@pytest.fixture(params=["sample-first", "b-first"])
def both(request, world, monkeypatch):
    """`world`'s contract, answered with its own calendar alone, then rebooted with both declared."""
    world.own = tuple(fiscal_calendar.calendar_for(world.contract.calendar).labels)
    world.alone = {fn: ask(world, world.client, fn) for fn in BUILT_INS}
    declare(monkeypatch, *(list(CALS) if request.param == "sample-first" else reversed(list(CALS))))
    (world.other_id,) = set(CALS) - {world.contract.calendar}
    world.other = tuple(fiscal_calendar.calendar_for(world.other_id).labels)
    assert not set(world.other) & set(world.own), "control: the two calendars share no label"
    with TestClient(engine.app) as c:  # the boot check runs here
        world.two = c
        yield world


def one_program(world):
    return world.frame.filter(pl.col(world.contract.scope) == ONE)


def moved(world):
    """The program's rows, each period replaced by the other calendar's label at its position."""
    return one_program(world).with_columns(
        pl.col("period").replace_strict(dict(zip(world.own, world.other)), return_dtype=pl.Utf8))


def test_every_built_in_answers_as_it_does_with_its_own_calendar_alone(both):
    answered = []
    for fn in BUILT_INS:
        got = ask(both, both.two, fn)
        assert unticketed(got) == unticketed(both.alone[fn]), fn
        if got[0] == 200:
            answered.append(fn)
    assert {"fin_performance_indices", "fin_variance_drivers", "fin_eac_calculation"} <= set(answered)


def test_a_window_is_in_the_contracts_calendar_and_anothers_label_reads_nothing(both):
    first, second = both.own[:2]
    status, body = ask(both, both.two, "fin_performance_indices", window=[second, first])
    assert status == 200 and [r["period"] for r in body["rows"]] == [first, second]
    reads = []
    both.gate.granted = _Counting(both.gate.granted, reads)
    assert ask(both, both.two, "fin_performance_indices", window=[first])[0] == 200 and reads, "control"
    reads.clear()
    status, body = ask(both, both.two, "fin_performance_indices", window=[both.other[0]])
    assert status == 422 and both.other[0] in str(body) and not reads


class _Counting(set):
    """The gate's grants, recording each time the gate consults them (once per read)."""

    def __init__(self, members, seen):
        super().__init__(members)
        self.seen = seen

    def __contains__(self, who):
        self.seen.append(who)
        return super().__contains__(who)


@pytest.mark.parametrize("fn", ["fin_performance_indices", "fin_variance_drivers"])
def test_a_phrase_is_read_in_the_contracts_calendar(both, fn):
    """With two calendars declared no single one is in force, so a phrase needs the contract's."""
    status, body = ask(both, both.two, fn, window=["last quarter"])
    assert status == 200, body
    labels = ask(both, both.two, fn, window=body["window"])
    assert len(body["window"]) == 3 and set(body["window"]) <= set(both.own)
    assert labels[0] == 200
    assert [r.get("period") for r in labels[1]["rows"]] == [r.get("period") for r in body["rows"]]


def test_the_period_names_are_the_contracts_calendars(both):
    assert entities.fiscal_periods() == both.own
    assert entities.period_order() == {p: i for i, p in enumerate(both.own)}
    assert entities.periods_in(None) == list(both.own)
    for fn in ("fin_performance_indices", "fin_variance_drivers"):
        (slot,) = [s for s in engine.with_live_vocabularies(engine.slots_for(fn)) if s["name"] == "window"]
        assert slot["values"][:len(both.own)] == list(both.own), fn


def test_rows_in_another_declared_calendar_are_outside(both):
    asset_inputs.state_from_rows(one_program(both), ONE, both.contract)
    with pytest.raises(ContractViolation) as e:
        asset_inputs.state_from_rows(moved(both), ONE, both.contract)
    assert e.value.rule == "period_outside_calendar"


def test_a_calendar_is_not_the_contracts_by_being_the_only_one(both, monkeypatch):
    declare(monkeypatch, both.other_id)
    for frame in (one_program(both), moved(both)):
        with pytest.raises(ContractViolation) as e:
            asset_inputs.state_from_rows(frame, ONE, both.contract)
        assert e.value.rule == "period_outside_calendar"


def test_several_calendars_and_no_dataset_contract_is_no_calendar_in_force(both, monkeypatch):
    assert entities.fiscal_periods() == both.own, "control"
    with monkeypatch.context() as m:
        m.delenv("FIN_DATASET_URN")
        assert entities.fiscal_periods() == ()
    with monkeypatch.context() as m:
        m.setenv("FIN_DATASET_CONTRACT", "no_such_contract")
        assert entities.fiscal_periods() == ()
        with pytest.raises(entities.NotInModel):
            entities.periods_in(None)
    with monkeypatch.context() as m:
        m.setattr(asset_inputs, "dataset_contract",
                  lambda: dataclasses.replace(both.contract, calendar="undeclared"))
        assert entities.fiscal_periods() == ()


@pytest.mark.parametrize("contract, contracts, calendar", [
    ("ev_fixture", REPO / "contracts", "us_federal_fy26"),
    ("program_b", B_DIR / "contracts", "program_b_445")])
def test_the_seed_is_in_the_dataset_contracts_calendar(contract, contracts, calendar):
    """The seed is built at import, so each reading is a fresh interpreter."""
    code = "from agent_fleet.finance_agent import seed; print(*seed.REPORTED_PERIODS, sep='\\n')"

    def reported(calendars, **more):
        env = {k: v for k, v in os.environ.items() if not k.startswith("FIN_DATASET")}
        env.update(more, **{ENV: os.pathsep.join(str(CALS[c]) for c in calendars),
                            "DATASET_CONTRACT_DIR": str(contracts)})
        r = subprocess.run([sys.executable, "-c", code], env=env, cwd=REPO, capture_output=True, text=True,
                           timeout=60)
        assert r.returncode == 0, r.stderr[-800:]
        return tuple(filter(None, r.stdout.splitlines()))

    alone = reported([calendar])
    assert len(alone) == 6
    assert reported(CALS, FIN_DATASET_URN="x", FIN_DATASET_CONTRACT=contract) == alone
    assert reported(CALS) == (), "control: no dataset, no calendar in force"
