"""contracts/ev_fixture.yaml says what the governed read refuses on; the reader holds no copy.

A dataset measure row's read loads the contract and enforces it (`dataset_contracts`, ruled
2026-11-10), and so does the `FIN_DATASET_URN` read (`state_from_rows`), which reads the contract
the deployment names (`FIN_DATASET_CONTRACT`). There is one home for the key and the dependencies:
the contract. What is left to agree is engine-fin's roles, the columns its state is built from,
which the contract must carry. So every fact
the contract states about the reader is read FROM the reader here: its column sets, the rule ids
it raises (found by the form `ContractViolation("<id>"` in its source, so a new refusal site is a
red until it is registered in code, `RULES` of either file; the contract need not name it, since
absence disables nothing, ruled 2026-11-14), its period vocabulary and its row cap. The reader's
source is two files since the contract checks moved to the shared reader
(`agent_fleet/utils/dataset_contracts.py`): `asset_inputs` and that module, and the rules are read
from both.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_the_ev_contract_agrees_with_the_reader.py
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest
import yaml

from agent_fleet.finance_agent import asset_inputs, entities, fiscal_calendar
from agent_fleet.utils import dataset_contracts

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "contracts" / "ev_fixture.yaml"
DATASET_OVERLAYS = ROOT / "policy" / "overlays" / "sample" / "measure_verbs"
SANDBOX_VALUES = ROOT / "helm" / "invincible-agent" / "values-sandbox.yaml"
LIVE_CASE = ROOT / "tests" / "sandbox_e2e" / "variance_set_live.yaml"
RAISED = re.compile(r"""ContractViolation\(\s*["']([a-z_]+)["']""")
READER_SOURCES = (Path(asset_inputs.__file__), Path(dataset_contracts.__file__))


@pytest.fixture(scope="module")
def contract():
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))


def _columns(c):
    return {col["name"]: col for col in c["columns"]}


def test_the_ev_contract_carries_engine_fins_roles():
    ev = dataset_contracts.load_contract("ev_fixture", CONTRACT.parent)
    assert asset_inputs.contract_problems(ev) == []
    # the control: the contract without program_name determined by program_id is refused, by name
    cut = tuple((by, tuple(c for c in cols if c != "program_name")) for by, cols in ev.dependencies)
    problems = asset_inputs.contract_problems(dataclasses.replace(ev, dependencies=cut))
    assert len(problems) == 1 and "ev_fixture" in problems[0] and "program_name" in problems[0]


def test_a_required_column_is_already_produced(contract):
    # A required column the fixture does not yet carry would refuse every read.
    unproduced = [n for n, col in _columns(contract).items() if col["required"] and not col["produced_since"]]
    assert not unproduced


def test_every_rule_the_reader_raises_is_registered():
    raised = {r for p in READER_SOURCES for r in RAISED.findall(p.read_text(encoding="utf-8"))}
    assert raised == set(dataset_contracts.RULES) | asset_inputs.RULES
    assert not set(dataset_contracts.RULES) & asset_inputs.RULES, "a rule has one home"


def test_no_reader_raises_a_producer_checked_rule():
    """Ruled 2026-11-14: the producer's checks are names a block may carry, and no reader raises
    them. Every module under agent_fleet/ is read for the raising form, not only engine-fin's."""
    sources = sorted((ROOT / "agent_fleet").rglob("*.py"))
    assert Path(dataset_contracts.__file__).resolve() in {p.resolve() for p in sources}
    raised = {r for p in sources for r in RAISED.findall(p.read_text(encoding="utf-8"))}
    assert not raised & dataset_contracts.PRODUCER_CHECKED
    assert not dataset_contracts.PRODUCER_CHECKED & (set(dataset_contracts.RULES) | asset_inputs.RULES)


def test_the_ev_contract_names_no_rule_nobody_raises():
    ev = dataset_contracts.load_contract("ev_fixture", CONTRACT.parent)
    assert dataset_contracts.unknown_rules(ev, asset_inputs.RULES) == []


def test_the_rule_detector_sees_the_form():
    # Positive control: a planted call in either quoting, across a line break, is found.
    src = 'raise ContractViolation(\n    "planted_rule", "m")\nraise ContractViolation(\'other\', "m")'
    assert RAISED.findall(src) == ["planted_rule", "other"]


def test_the_period_vocabulary_and_row_cap_are_the_readers(contract):
    # the contract names a declared calendar of the sample (the `fin_calendar` kind), and the parser reads it
    declared = fiscal_calendar.load_calendars([ROOT / "policy" / "overlays" / "sample" / "fin_calendar"])
    assert contract["period"]["calendar"] in declared
    assert dataset_contracts.load_contract("ev_fixture", CONTRACT.parent).calendar == contract["period"]["calendar"]
    cap = contract["limits"]["max_rows"]
    assert (cap["env"], cap["default"]) == (asset_inputs.MAX_ROWS_ENV, asset_inputs.DEFAULT_MAX_ROWS)


def test_every_name_the_contract_uses_is_a_declared_column(contract):
    cols = _columns(contract)
    named = {*contract["grain"], contract["scope"]["column"], contract["period"]["column"], contract["status_period"]}
    for col in cols.values():
        named |= set(col.get("constant_within", ())) | set(col.get("additive_over", ()))
    for dep in contract["dependencies"]:
        named |= {dep["by"], *dep["determines"]}
    assert named <= set(cols), sorted(named - set(cols))


def test_the_dataset_overlays_name_their_contracts_urn_and_banner():
    files = sorted(DATASET_OVERLAYS.rglob("*.yaml"))
    rows = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in files]
    datasets = [r["inputs"]["dataset"] for r in rows if isinstance(r, dict) and "dataset" in r.get("inputs", {})]
    assert datasets, "positive control: some sample row reads a dataset"
    assert any("per_period" in ds for ds in datasets), "positive control: a series row is held"
    by_id = {c["contract_id"]: c for c in (yaml.safe_load(p.read_text(encoding="utf-8"))
                                           for p in sorted(CONTRACT.parent.glob("*.yaml")))}
    assert {ds["contract"] for ds in datasets} == set(by_id), "every shipped contract is read by a sample row"
    for ds in datasets:
        contract = by_id[ds["contract"]]
        assert (ds["urn"], ds["banner"]) == (contract["dataset"]["urn"], contract["dataset"]["banner"])
        cols = _columns(contract)
        if "per_period" in ds:          # drawn as series: tests/finance/test_a_dataset_series_row_*
            named = [ds["scope"], ds["period"], *ds["per_period"].values(), *ds.get("per_program", {}).values(),
                     *([ds["status"]] if "status" in ds else [])]
            assert set(named) <= set(cols), ds
            continue
        value = ds["value"]
        if "variances" in value:        # the variance-candidates row: its columns are the values of the map
            named = list(value["variances"].values())
        elif "compare" in value:        # two versions: the amount and the contract's version column
            named = list(value["compare"].values())
            assert value["compare"]["by"] == contract["version_dimension"]["column"], ds
        else:
            named = value["minus"] if isinstance(value, dict) else [value]
        assert set(ds["levels"]) | set(named) <= set(cols), ds


def test_the_sandbox_flag_names_this_contracts_asset(contract):
    # The flag is the only place the running engine learns the URN; a typo there reads nothing.
    env = yaml.safe_load(SANDBOX_VALUES.read_text(encoding="utf-8"))["engineFinance"]["env"]
    assert (env["FIN_DATASET_URN"], env["FIN_DATASET_BANNER"]) == (contract["dataset"]["urn"], contract["dataset"]["banner"])
    assert env["FIN_DATASET_CONTRACT"] == contract["contract_id"]
    live = yaml.safe_load(LIVE_CASE.read_text(encoding="utf-8"))
    assert live["asset"] == contract["dataset"]["urn"]
    assert live["banner_must_say"].lower() in env["FIN_DATASET_BANNER"].lower()


def test_a_role_the_contract_leaves_nullable_is_named_by_contract_problems():
    ev = dataset_contracts.load_contract("ev_fixture", CONTRACT.parent)
    assert asset_inputs.contract_problems(ev) == []
    loose = dataclasses.replace(ev, non_nullable=tuple(c for c in ev.non_nullable if c != "bcws"))
    problems = asset_inputs.contract_problems(loose)
    assert len(problems) == 1 and "nullable: false" in problems[0] and "bcws" in problems[0]
