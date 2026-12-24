"""The fin output rows say `unit: contract` for dataset money, and the check holds them to it (PR 2 of the
currency ruling, 2026-12-06).

A money measure of a dataset verb's row says `contract`: the dataset's currency, declared by the dataset's
contract and never written in a row. The seed's own grid (`FundingStatusGrid`) states the literal "USD". The
boot check (`output_rows_check`, which reads each verb's `unit` from its measure row) refuses `contract` anywhere no verb answering in money outputs it, refuses a
literal "USD" on a dataset row, and the answer never carries the word `contract` as a unit.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_output_rows_say_contract.py
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import measure_verbs, measures  # noqa: E402
from agent_fleet.finance_agent import output_rows_check as check  # noqa: E402
from agent_fleet.finance_agent.seed import PROGRAM_ID  # noqa: E402
from agent_fleet.utils import output_rows as orows  # noqa: E402
from tests.finance.test_a_contract_declares_its_currency import MONEY, ask, ew  # noqa: E402,F401
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import world_ev  # noqa: E402,F401

SHIPPED = Path(__file__).resolve().parents[2] / "policy" / "outputs"
URI = measures.OUTPUT_URI


def rows():
    return orows.load_output_rows(SHIPPED)


def sources():
    """The built-ins' measure rows: where each verb's `unit` is declared."""
    return dict(engine.SOURCES)


def alter(all_rows, uri, key, unit):
    row = all_rows[uri]
    changed = dataclasses.replace(
        row, measures={**row.measures, key: dataclasses.replace(row.measures[key], unit=unit)})
    return {**all_rows, uri: changed}


# -- 1-5 the check ---------------------------------------------------------------------------------------

def test_1_the_shipped_rows_pass_the_check():
    assert check.check_builtin_rows(rows(), sources()) == []


@pytest.mark.parametrize("unit", ["contract", "USD"])
def test_2_a_unit_on_the_index_cpi_is_refused_naming_cpi(unit):
    uri = URI["fin_performance_indices"]
    problems = check.check_builtin_rows(alter(rows(), uri, "cpi", unit), sources())
    assert any("'cpi'" in p and uri in p and "fin_performance_indices" in p for p in problems), problems


def test_3_contract_on_a_row_no_fin_verb_outputs_is_refused_naming_the_row_and_measure():
    all_rows = rows()
    money_uris = {URI[v] for v in check.CURRENCY_ROWS}
    (uri,) = [u for u in all_rows if u.endswith("#PeriodCostSeries")]  # a planning row, in memory only
    assert uri not in money_uris
    key = next(k for k, m in all_rows[uri].measures.items() if m.unit is not None)
    assert check.check_builtin_rows(all_rows, sources()) == [], "the control: as shipped it is accepted"
    problems = check.check_builtin_rows(alter(all_rows, uri, key, "contract"), sources())
    assert any(f"'{key}'" in p and uri in p for p in problems), problems


def test_3_contract_on_a_lookup_row_is_refused_too():
    all_rows = rows()
    uri = URI["fin_hierarchy_children"]
    key = next(iter(all_rows[uri].measures), None)
    if key is None:
        pytest.skip("the lookup row declares no measure to alter")
    problems = check.check_builtin_rows(alter(all_rows, uri, key, "contract"), sources())
    assert any(f"'{key}'" in p and uri in p for p in problems), problems


def test_4_contract_on_the_funding_grid_is_refused():
    uri = URI["fin_funding_status"]
    problems = check.check_builtin_rows(alter(rows(), uri, "authorized", "contract"), sources())
    assert any("fin_funding_status" in p and "'authorized'" in p and "'USD'" in p for p in problems), problems


def test_4_a_literal_usd_on_a_dataset_row_is_refused():
    uri = URI["fin_burn_rate"]
    problems = check.check_builtin_rows(alter(rows(), uri, "burn", "USD"), sources())
    assert any("fin_burn_rate" in p and "'burn'" in p and "'USD'" in p for p in problems), problems


def test_4_a_literal_usd_on_the_index_row_is_refused():
    """The index verb answers a ratio, so its measure row declares no unit, but its row carries money measures:
    rule (e) holds it because it runs over CURRENCY_ROWS, not over MONEY_VERBS."""
    assert not measure_verbs.row_unit(engine.SOURCES["fin_performance_indices"])
    uri = URI["fin_performance_indices"]
    assert rows()[uri].measures["bcws"].unit == "contract", "the control: as shipped it says contract"
    problems = check.check_builtin_rows(alter(rows(), uri, "bcws", "USD"), sources())
    assert any("fin_performance_indices" in p and "'bcws'" in p and "'USD'" in p for p in problems), problems


def test_5_the_same_row_with_contract_on_a_money_verb_loads():
    all_rows = rows()
    uri = URI["fin_burn_rate"]
    assert all_rows[uri].measures["burn"].unit == "contract"
    assert check.check_builtin_rows(alter(all_rows, uri, "cum_burn", "contract"), sources()) == []
    assert check.check_builtin_rows(alter(all_rows, uri, "burn", "contract"), sources()) == []


# -- 6 the tables ----------------------------------------------------------------------------------------

def test_6_the_tables_agree():
    money = {fn for fn, row in engine.SOURCES.items() if row.unit}
    assert check.CURRENCY_ROWS >= money
    assert check.CURRENCY_ROWS - money == {"fin_performance_indices"}
    seed_verbs = {fn for fn, row in engine.SOURCES.items()
                  if row.source == measure_verbs.SOURCE_SEED and fn in check.CURRENCY_ROWS}
    assert seed_verbs, "no row says `source: seed`: the control is gone"
    assert {fn for fn in money if engine.SOURCES[fn].unit != measures.CONTRACT} == seed_verbs
    assert set(check.PRIMARY_MEASURE) == money == set(check.MONEY_VERBS)
    assert {engine.SOURCES[fn].unit for fn in seed_verbs} == {measures.SEED_CURRENCY}


# -- 7 the answers ---------------------------------------------------------------------------------------

def test_7_an_empty_answer_states_the_contracts_currency(ew):
    """`_answer_unit` is the one place an answer with no rows gets its unit. Over an asset it is the contract's
    currency (EUR; USD for one release when none is declared); over the seed, or no source, the seed's."""
    asset = {"kind": "asset", "urn": "urn:test"}
    seed = {"kind": "seed"}
    ew.serve("EUR")
    for fn in sorted(check.MONEY_VERBS):
        # a seed row declares the literal USD: it is dollars whatever source it is asked over. A seed row over an
        # explicit asset source is an input the engine never produces (answer_source returns seed for a seed row).
        want = "USD" if engine.SOURCES[fn].unit == measures.SEED_CURRENCY else "EUR"
        assert engine._answer_unit(fn, [], asset) == want, fn
        assert engine._answer_unit(fn, [], seed) == "USD", fn
        assert engine._answer_unit(fn, [], None) == "USD", fn
    assert engine._answer_unit("fin_performance_indices", [], asset) is None
    ew.serve(None)
    for fn in sorted(check.MONEY_VERBS):
        assert engine._answer_unit(fn, [], asset) == measures.UNDECLARED_CURRENCY == "USD", fn


def test_7_rows_win_over_the_fallback(ew):
    ew.serve("EUR")
    assert engine._answer_unit("fin_burn_rate", [{"value_unit": "GBP"}], {"kind": "asset", "urn": "u"}) == "GBP"
    with pytest.raises(RuntimeError):
        engine._answer_unit("fin_burn_rate", [{"value_unit": "GBP"}, {"value_unit": "EUR"}], None)


def _units(node):
    """Every value under a key named `unit` or `value_unit`, anywhere in the body."""
    found = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("unit", "value_unit"):
                found.append(v)
            found += _units(v)
    elif isinstance(node, list):
        for v in node:
            found += _units(v)
    return found


@pytest.mark.parametrize("currency", ["EUR", None])
def test_7_no_envelope_over_a_dataset_carries_contract_as_a_unit(ew, currency):
    ew.serve(currency)
    want = currency or "USD"
    for fn, extra in MONEY + (("fin_performance_indices", {}),):
        body = ask(ew, fn, extra)
        units = _units(body)
        assert "contract" not in units, (fn, units)
        if fn in check.MONEY_VERBS:
            assert body["value_unit"] == want, fn


def test_7_no_envelope_over_the_seed_carries_contract_as_a_unit(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(engine, "can_view_program", lambda program, caller_id, **kw: True)
    with TestClient(engine.app) as client:
        for fn in sorted(measures.OUTPUT_URI):
            if fn not in check.CURRENCY_ROWS:
                continue
            params = {"program_id": PROGRAM_ID, **({"method": "CPI"} if fn == "fin_eac_calculation" else {})}
            r = client.post(f"/measure/{fn}", json={"params": params, "user_email": "alice@example.com"})
            assert r.status_code == 200, (fn, r.text[:200])
            body = r.json()
            assert "contract" not in _units(body), (fn, json.dumps(_units(body)))
            if fn in check.MONEY_VERBS:
                assert body["value_unit"] == "USD", fn


def test_4_a_unit_on_a_row_measure_that_is_neither_primary_nor_series_is_held_too():
    """Only the (e) rule sees these: the measure is not a series and not the primary one."""
    burn, grid = URI["fin_burn_rate"], URI["fin_funding_status"]
    assert any("'cum_burn'" in p for p in check.check_builtin_rows(alter(rows(), burn, "cum_burn", "USD"), sources()))
    other = next(k for k, m in rows()[grid].measures.items() if m.unit == "USD" and k != "authorized")
    assert any(f"'{other}'" in p for p in check.check_builtin_rows(alter(rows(), grid, other, "contract"), sources()))
