"""The unit a money verb is listed in is the unit it answers in (PR 3 of the currency ruling, 2026-12-06/07).

`measure_verbs.declared_unit(fn, row)` is the one rule: the menu reads it before any answer (cortex-bff), and
the engine states it for an answer with no rows (`main._answer_unit` through `unit_of_source`). Its source half,
`answer_source`, is the rule `main._measure_source` follows. This asserts, for every money verb, that the
function and the engine's real answer agree in the three states a deployment can be in:

- no `FIN_DATASET_URN`: the seed answers; USD;
- a dataset whose contract declares EUR: the asset verbs say EUR, and the row that says `source: seed`
  (`fin_funding_status`) says USD;
- a dataset whose contract declares no currency: USD, the undeclared one, for one release.

And where the named contract cannot be read the function raises; it never guesses dollars.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_the_menu_and_the_answer_state_one_unit.py
"""
from __future__ import annotations

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, measure_verbs, measures  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent.seed import PROGRAM_ID  # noqa: E402
from tests.finance.test_a_contract_declares_its_currency import MONEY, ask, ew  # noqa: E402,F401
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import world_ev  # noqa: E402,F401
from tests.finance.test_the_built_ins_read_the_roles import call  # noqa: E402

SEED_PROGRAM = PROGRAM_ID
SEED_ROW_VERB = "fin_funding_status"
EXTRA = dict(MONEY)


def rows() -> dict:
    """The built-ins' rows, as the menu loads them (`load_askable_builtins` reads the same composition)."""
    return {r.measure_id: r for r in measure_verbs.load_measure_sources()}


def listed(fn: str):
    return measure_verbs.declared_unit(fn, rows().get(fn))


def test_the_tables_this_reads():
    """Control: the states below exist at this head. One money verb's row says `source: seed`, and the
    others read the asset."""
    seed_rows = {fn for fn, r in rows().items() if r.source == measure_verbs.SOURCE_SEED}
    money = {fn for fn, r in rows().items() if r.unit}
    assert seed_rows & money == {SEED_ROW_VERB}
    assert set(EXTRA) | {SEED_ROW_VERB} <= money


# -- 1 no FIN_DATASET_URN: the seed ------------------------------------------------------------------------

def test_1_without_a_dataset_the_list_and_the_answer_say_the_seeds_unit(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.delenv(asset_inputs.URN_ENV, raising=False)
    monkeypatch.setattr(engine, "can_view_program", lambda program, caller_id, **kw: True)
    assert measure_verbs.answer_source(rows().get("fin_burn_rate")) is None
    with TestClient(engine.app) as client:
        for fn in sorted(fn for fn, r in rows().items() if r.unit):
            params = {"program_id": SEED_PROGRAM, **EXTRA.get(fn, {})}
            r = client.post(f"/measure/{fn}", json={"params": params, "user_email": "alice@example.com"})
            assert r.status_code == 200, (fn, r.text[:200])
            assert listed(fn) == r.json()["value_unit"] == measures.SEED_CURRENCY, fn
    assert listed("fin_performance_indices") is None


# -- 2 a dataset whose contract declares EUR ---------------------------------------------------------------

def test_2_over_a_euro_contract_the_asset_verbs_say_euros_and_the_seed_row_says_dollars(ew, monkeypatch):
    ew.serve("EUR")
    for fn, extra in MONEY:
        assert measure_verbs.answer_source(rows().get(fn)) == measure_verbs.SOURCE_ASSET, fn
        assert listed(fn) == ask(ew, fn, extra)["value_unit"] == "EUR", fn
    monkeypatch.setattr(engine, "can_view_program", lambda program, caller_id, **kw: True)
    status, body = call(ew, SEED_ROW_VERB, {"program_id": SEED_PROGRAM})
    assert status == 200, body
    assert measure_verbs.answer_source(rows()[SEED_ROW_VERB]) == measure_verbs.SOURCE_SEED
    assert body["data_source"]["kind"] == measure_verbs.SOURCE_SEED
    assert listed(SEED_ROW_VERB) == body["value_unit"] == measures.SEED_CURRENCY


def test_2_an_empty_answer_over_the_asset_states_what_is_listed(ew):
    ew.serve("EUR")
    for fn, _ in MONEY:
        assert engine._answer_unit(fn, [], {"kind": "asset", "urn": "u"}) == listed(fn) == "EUR", fn


# -- 3 a dataset whose contract declares no currency ------------------------------------------------------

def test_3_over_a_contract_with_no_currency_both_say_the_undeclared_unit(ew):
    ew.serve(None)
    for fn, extra in MONEY:
        assert listed(fn) == ask(ew, fn, extra)["value_unit"] == measures.UNDECLARED_CURRENCY, fn


# -- the contract cannot be read -------------------------------------------------------------------------

def test_an_unreadable_contract_raises_and_never_guesses(ew, monkeypatch):
    ew.serve("EUR")
    monkeypatch.setenv(asset_inputs.CONTRACT_ENV, "no_such_contract")
    with pytest.raises(asset_inputs.AssetUnavailable):
        listed("fin_burn_rate")
    assert listed(SEED_ROW_VERB) == measures.SEED_CURRENCY, "a seed row reads no contract"
    assert listed("fin_performance_indices") is None, "a ratio reads no contract"
