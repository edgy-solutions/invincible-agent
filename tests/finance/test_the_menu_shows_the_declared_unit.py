"""The menu shows the unit the deployment declares (currency PR 3; architect ruling 2026-12-07).

`load_askable_builtins` takes a money verb's unit from `measure_verbs.declared_unit`, the rule the engine
states its own units by. If the named contract cannot be read the entry carries no unit and a warning
names the verb: a currency is never guessed. cortex-bff is given the two dataset settings by the chart,
from `engineFinance.env` only, so the menu reads what engine F reads.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_the_menu_shows_the_declared_unit.py
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, measure_verbs, measures  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.utils import dataset_contracts  # noqa: E402
from src.iagent import menu_blocks  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CHART = REPO / "helm" / "invincible-agent"
EV = REPO / "contracts" / "ev_fixture.yaml"
URN = "urn:li:dataset:(urn:li:dataPlatform:s3,ev_fixture,PROD)"
SEED_ROW_VERB = "fin_funding_status"

def _listed_money():
    """The money verbs the menu lists (a verb with no `name` is not listed)."""
    return sorted(fn for fn in measures.VALUE_UNIT
                  if fn in {r.measure_id for r in measure_verbs.load_measure_sources() if r.name})


MONEY = _listed_money()
ASSET_MONEY = [fn for fn in MONEY if fn != SEED_ROW_VERB]


_FN_OF = {v["verb"]: v["fn"] for v in engine.VERBS}


def _fn(entry):
    return _FN_OF[entry["verb"]]


def _units(entries):
    return {_fn(e): e.get("unit") for e in entries}


def _direct():
    return measure_verbs.load_askable_builtins()


def _menu():
    menu_blocks._BUILTINS_CACHE.clear()
    try:
        return menu_blocks._builtin_measures()
    finally:
        menu_blocks._BUILTINS_CACHE.clear()


@pytest.fixture(params=["loader", "menu"])
def listed(request):
    """The list as the loader returns it, and as the menu serves it: every case runs through both."""
    return _direct if request.param == "loader" else _menu


def _env(monkeypatch, urn=None, contract=None):
    for k, v in ((asset_inputs.URN_ENV, urn), (asset_inputs.CONTRACT_ENV, contract)):
        monkeypatch.delenv(k, raising=False) if v is None else monkeypatch.setenv(k, v)


def _contract_dir(tmp_path, monkeypatch, currency):
    raw = yaml.safe_load(EV.read_text(encoding="utf-8"))
    raw["contract_id"] = "ev_cur_menu"
    raw["currency"] = currency
    d = tmp_path / "cur"
    d.mkdir()
    (d / "ev_cur_menu.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(d))
    return "ev_cur_menu"


def test_the_money_verbs_this_reads():
    """Control: money verbs exist, one row says `source: seed`, and a non-money verb exists."""
    rows = {r.measure_id: r for r in measure_verbs.load_measure_sources()}
    assert rows[SEED_ROW_VERB].source == measure_verbs.SOURCE_SEED and SEED_ROW_VERB in MONEY
    assert ASSET_MONEY, "no asset-reading money verb is listed"
    assert "fin_performance_indices" not in measures.VALUE_UNIT


# -- (a, b) the three states, through the loader and through the menu --------------------------------------

def test_without_a_dataset_every_money_verb_has_the_seeds_unit(listed, monkeypatch):
    _env(monkeypatch)
    units = _units(listed())
    for fn in MONEY:
        assert units[fn] == measures.SEED_CURRENCY, fn
    assert units["fin_performance_indices"] is None
    assert "unit" not in next(e for e in listed() if _fn(e) == "fin_performance_indices")


def test_over_the_ev_fixture_contract_money_verbs_have_the_currency_it_declares(listed, monkeypatch):
    _env(monkeypatch, URN, "ev_fixture")
    want = asset_inputs.contract_currency(dataset_contracts.load_contract("ev_fixture"))
    units = _units(listed())
    for fn in MONEY:
        assert units[fn] == (measures.SEED_CURRENCY if fn == SEED_ROW_VERB else want), fn
    assert units["fin_performance_indices"] is None


def test_over_a_contract_declaring_euros_the_asset_verbs_say_euros_and_the_seed_row_dollars(
        listed, monkeypatch, tmp_path):
    """The ev_fixture contract declares no currency, so its answer cannot tell a contract's unit from the
    seed's. A contract that declares EUR can."""
    _env(monkeypatch, URN, _contract_dir(tmp_path, monkeypatch, "EUR"))
    units = _units(listed())
    for fn in MONEY:
        assert units[fn] == ("USD" if fn == SEED_ROW_VERB else "EUR"), fn


def test_an_unreadable_contract_shows_no_unit_names_the_verb_and_still_loads(listed, monkeypatch, caplog):
    _env(monkeypatch, URN, "no_such_contract")
    # asset_inputs' logger does not propagate (its own handler prints it); let caplog see the cause too.
    monkeypatch.setattr(asset_inputs.log, "propagate", True)
    with caplog.at_level(logging.WARNING):
        entries = listed()
    # "Logs why", the cause: the contract reader names the setting and why it cannot be read.
    causes = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING
              and r.name == asset_inputs.log.name]
    assert any(asset_inputs.CONTRACT_ENV in m and "cannot be read" in m for m in causes), causes
    assert [e["verb"] for e in entries] == sorted(e["verb"] for e in _direct_without_contract(monkeypatch))
    # Only the seed row, which never reads the contract, carries a unit: no entry has a guessed one.
    with_unit = {_fn(e): e["unit"] for e in entries if "unit" in e}
    assert with_unit == {SEED_ROW_VERB: measures.SEED_CURRENCY}, with_unit
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING
            and r.name.endswith("measure_verbs")]
    assert all(any(fn in m and "no unit" in m for m in msgs) for fn in ASSET_MONEY), msgs


def _direct_without_contract(monkeypatch):
    """The list's verbs, read with no dataset: the same set must load when the contract cannot."""
    with monkeypatch.context() as mp:
        _env(mp)
        return _direct()


# -- (c) the chart ------------------------------------------------------------------------------------------

needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


def _bff_env(*args):
    r = subprocess.run(["helm", "template", "t", str(CHART), *args], capture_output=True, text=True,
                       encoding="utf-8", timeout=300)
    assert r.returncode == 0, f"helm template failed:\n{r.stderr[-1500:]}"
    deps = [d for d in yaml.safe_load_all(r.stdout)
            if d and d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-cortex-bff")]
    assert len(deps) == 1
    return [e for c in deps[0]["spec"]["template"]["spec"]["containers"] for e in (c.get("env") or [])]


SANDBOX = ["-f", str(CHART / "values-sandbox.yaml")]
KEYS = (asset_inputs.URN_ENV, asset_inputs.CONTRACT_ENV)


def _sandbox_fin_env():
    return yaml.safe_load((CHART / "values-sandbox.yaml").read_text("utf-8"))["engineFinance"]["env"]


@needs_helm
def test_the_sandbox_values_give_the_bff_both_keys_from_engine_finance():
    env = _bff_env(*SANDBOX)
    fin = _sandbox_fin_env()
    for k in KEYS:
        assert [e["value"] for e in env if e["name"] == k] == [fin[k]], k
    assert "FIN_DATASET_BANNER" not in {e["name"] for e in env}


@needs_helm
def test_with_engine_finance_disabled_neither_key_is_rendered():
    env = _bff_env(*SANDBOX, "--set", "engineFinance.enabled=false")
    assert not [e for e in env if e["name"] in KEYS]


@needs_helm
def test_a_hand_set_bff_key_loses_to_engine_finance():
    env = _bff_env(*SANDBOX, "--set", "cortexBff.env.FIN_DATASET_CONTRACT=hand_set")
    vals = [e["value"] for e in env if e["name"] == asset_inputs.CONTRACT_ENV]
    assert vals[-1] == _sandbox_fin_env()[asset_inputs.CONTRACT_ENV] and "hand_set" in vals


# -- (d) the contract loads as cortex-bff would load it -----------------------------------------------------

@needs_helm
def test_with_the_values_the_chart_renders_for_the_bff_a_money_verb_has_a_declared_unit(monkeypatch):
    env = {e["name"]: e["value"] for e in _bff_env(*SANDBOX) if e["name"] in KEYS}
    assert set(env) == set(KEYS)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    rows = {r.measure_id: r for r in measure_verbs.load_measure_sources()}
    # The sandbox's contract declares no currency, so the menu shows the one-release default (the
    # CHANGELOG's "the sandbox menu shows USD"); the seed row shows the seed's.
    assert dataset_contracts.load_contract(env[asset_inputs.CONTRACT_ENV]).currency is None
    for fn in MONEY:
        want = measures.SEED_CURRENCY if fn == SEED_ROW_VERB else measures.UNDECLARED_CURRENCY
        assert measure_verbs.declared_unit(fn, rows.get(fn)) == want, fn
