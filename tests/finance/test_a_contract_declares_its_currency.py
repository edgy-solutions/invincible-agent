"""A dataset's contract may declare its currency and the built-ins read it (ruled 2026-12-06).

`currency:` is an optional top-level contract key: three capital ASCII letters. A built-in over a dataset
whose contract declares it labels its rows, its envelope `value_unit` and its series with it. A contract
declaring none is answered as it always was ("USD", for one release), and `check_config` warns once at boot.
The seed's funding grid keeps "USD": its rows say so.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_a_contract_declares_its_currency.py
"""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, measures  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.utils import dataset_contracts  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, ONE, world,
)
from tests.finance.test_a_ranked_driver_opens_to_its_rows import _with_variance  # noqa: E402
from tests.finance.test_contract_new_form import OLD_TEXT, new_text  # noqa: E402
from tests.finance.test_the_built_ins_read_the_roles import call, write_contract  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
EV = REPO / "contracts" / "ev_fixture.yaml"
MONEY = (("fin_eac_calculation", {"method": "CPI"}), ("fin_variance_analysis", {}), ("fin_burn_rate", {}))


# -- the parser ------------------------------------------------------------------------------------------

def load(tmp_path, text, cid="nf"):
    path = tmp_path / f"{cid}.yaml"
    path.write_text(text, encoding="utf-8")
    return dataset_contracts.load_contracts(path)[cid]


def test_1_a_three_capital_letter_currency_parses(tmp_path):
    assert load(tmp_path, "currency: EUR\n" + new_text()).currency == "EUR"


def test_1_no_currency_is_none(tmp_path):
    assert load(tmp_path, new_text()).currency is None


def test_1_the_old_form_carries_it_too(tmp_path):
    old = load(tmp_path, "currency: GBP\n" + OLD_TEXT, "of")
    assert (old.form, old.currency) == ("old", "GBP")
    assert load(tmp_path, OLD_TEXT, "of").currency is None
    assert load(tmp_path, "currency: EUR\n" + new_text()).form == "new"


@pytest.mark.parametrize("bad", ['"kUSD"', '"usd"', '"EURO"', '""', "840", "null", '"US"', '"EU1"', '"ÉUR"'])
def test_1_each_refused_currency_raises_naming_it(tmp_path, bad):
    with pytest.raises(ValueError) as err:
        load(tmp_path, f"currency: {bad}\n" + new_text())
    assert "currency" in str(err.value) and "ISO 4217" in str(err.value)
    assert str(yaml.safe_load(bad)) in str(err.value) or repr(yaml.safe_load(bad)) in str(err.value)


def test_1_a_refusal_in_the_old_form_is_the_same(tmp_path):
    with pytest.raises(ValueError, match="currency"):
        load(tmp_path, "currency: kUSD\n" + OLD_TEXT, "of")


# -- the answers -----------------------------------------------------------------------------------------

@pytest.fixture
def ew(world, monkeypatch, tmp_path):
    """The EV world; `ew.serve(currency)` re-serves the same asset under the EV contract declaring it."""
    if world.contract.contract_id != "ev_fixture":
        pytest.skip("the EV fixture's contract is what these tests extend")
    world.gate.frame = _with_variance(world.frame).lazy()

    def serve(currency):
        raw = yaml.safe_load(EV.read_text(encoding="utf-8"))
        raw["contract_id"] = f"ev_cur_{currency or 'none'}"
        if currency is not None:
            raw["currency"] = currency
        contract = write_contract(tmp_path / "currency_contracts", raw)
        monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path / "currency_contracts"))
        monkeypatch.setenv("FIN_DATASET_CONTRACT", raw["contract_id"])
        return contract

    world.serve = serve
    return world


def ask(w, fn, extra):
    status, body = call(w, fn, {"program_id": ONE, **extra})
    assert status == 200, body
    return body


@pytest.mark.parametrize("fn,extra", MONEY)
def test_2_a_euro_dataset_answers_in_euro(ew, fn, extra):
    ew.serve("EUR")
    body = ask(ew, fn, extra)
    assert body["rows"], "the claim is about rows; an empty answer proves nothing"
    assert {r["value_unit"] for r in body["rows"]} == {"EUR"}
    assert body["value_unit"] == "EUR"
    assert "USD" not in json.dumps(body)


def test_2_the_burn_rate_series_are_in_euro_and_the_table_is_not_touched(ew):
    before = copy.deepcopy(measures.SERIES)
    ew.serve("EUR")
    body = ask(ew, "fin_burn_rate", {})
    assert [s["unit"] for s in body["series"]] == ["EUR", "EUR"]
    assert [s["key"] for s in body["series"]] == ["burn", "planned"]
    assert body["series"][1]["dashed"] is True
    assert measures.SERIES == before
    assert [s["unit"] for s in measures.SERIES["fin_burn_rate"]] == [measures.CONTRACT, measures.CONTRACT]


@pytest.mark.parametrize("fn,extra", MONEY)
def test_3_control_a_contract_without_currency_answers_in_dollars(ew, fn, extra):
    ew.serve(None)
    body = ask(ew, fn, extra)
    assert body["rows"]
    assert {r["value_unit"] for r in body["rows"]} == {"USD"}
    assert body["value_unit"] == "USD"
    if fn == "fin_burn_rate":
        assert [s["unit"] for s in body["series"]] == ["USD", "USD"]


def test_3_the_euro_answer_differs_from_the_dollar_one_only_in_the_unit(ew):
    ew.serve(None)
    usd = ask(ew, "fin_variance_analysis", {})
    ew.serve("EUR")
    eur = ask(ew, "fin_variance_analysis", {})
    assert usd["artifact_id"] != eur["artifact_id"]  # content-addressed: the rows say a different unit

    def unitless(x):
        s = json.dumps(x, sort_keys=True)
        return s.replace('"USD"', '"U"').replace('"EUR"', '"U"')
    drop = ("artifact_id", "data_source", "sources", "data_provenance")
    assert unitless({k: v for k, v in usd.items() if k not in drop}) == \
        unitless({k: v for k, v in eur.items() if k not in drop})


def test_4_a_ratio_verb_sends_no_unit_whatever_the_currency(ew):
    ew.serve("EUR")
    body = ask(ew, "fin_performance_indices", {})
    assert "value_unit" not in body
    assert body["series"] and all("unit" not in s for s in body["series"])
    assert all("value_unit" not in r for r in body["rows"])


def test_5_the_seed_funding_grid_stays_in_dollars_under_a_euro_contract(ew):
    ew.serve("EUR")
    seed = engine.STATE.programs[0].program_id
    status, body = call(ew, "fin_funding_status", {"program_id": seed})
    assert status == 200, body
    assert body["value_unit"] == "USD"
    assert {r["value_unit"] for r in body["rows"]} == {"USD"}


# -- the warning -----------------------------------------------------------------------------------------

class _Catch(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def boot_warnings(contract_id):
    catch = _Catch()
    asset_inputs.log.addHandler(catch)  # the logger does not propagate
    try:
        asset_inputs.check_config()
    finally:
        asset_inputs.log.removeHandler(catch)
    return [r.getMessage() for r in catch.records if "currency" in r.getMessage()]


def test_6_check_config_warns_once_when_the_contract_declares_no_currency(ew):
    ew.serve(None)
    said = boot_warnings("ev_cur_none")
    assert len(said) == 1
    assert "ev_cur_none" in said[0] and "one release" in said[0]


def test_6_check_config_is_silent_when_a_currency_is_declared(ew):
    ew.serve("EUR")
    assert boot_warnings("ev_cur_EUR") == []


def test_6_the_contract_reader_never_warns_about_currency(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        load(tmp_path, new_text())
    assert not [r for r in caplog.records if "currency" in r.getMessage()]


def test_7_the_engine_reads_the_currency_through_one_helper(tmp_path):
    assert asset_inputs.contract_currency(load(tmp_path, "currency: EUR\n" + new_text())) == "EUR"
    assert asset_inputs.contract_currency(load(tmp_path, new_text())) == "USD"
