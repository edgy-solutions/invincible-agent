"""A built-in measure's unit is declared in its row (ruled 2026-12-07: "Move unit into the rows").

`policy/measure_verbs/*.yaml` carries `unit`: `contract` on the asset money verbs, the literal `USD` on the
seed's funding row, nothing on a ratio or a lookup. That field is the one source of which verbs answer in
money, and the loader and the boot check (`output_rows_check`) hold it. The code table `measures.VALUE_UNIT`
is gone.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_a_builtin_row_declares_its_unit.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import measure_verbs, measures  # noqa: E402
from agent_fleet.finance_agent import output_rows_check as check  # noqa: E402
from agent_fleet.utils import output_rows as orows  # noqa: E402

SEED_DIR = REPO / "policy" / "measure_verbs"
SHIPPED = REPO / "policy" / "outputs"
BUILTINS = (measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in engine.VERBS])
ASSET_MONEY = ["fin_burn_rate", "fin_eac_calculation", "fin_eac_comparison", "fin_variance_analysis",
               "fin_variance_drivers"]
SEED_MONEY = "fin_funding_status"
NO_UNIT = ["fin_calendar_periods", "fin_drill_rows", "fin_hierarchy_children", "fin_performance_indices"]
FUNDING = {"measure_id": SEED_MONEY, "source": "seed",
           "reason": "contract carries no funding lines yet", "ratified_by": "owner"}


def _dir(tmp_path, rows, name="ov"):
    d = tmp_path / name
    d.mkdir()
    for i, raw in enumerate(rows):
        (d / f"row{i}.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return d


def _sources(overlays=(), seed_dir=SEED_DIR):
    return {r.measure_id: r for r in measure_verbs.load_measure_sources(
        policy_dir=seed_dir, overlay_dirs=list(overlays), builtins=BUILTINS)}


def _refused(tmp_path, raw, *fragments):
    d = _dir(tmp_path, [raw])
    with pytest.raises(measure_verbs.MeasureVerbError) as ei:
        _sources([d], seed_dir=tmp_path / "no-seed")
    msg = str(ei.value)
    assert "row0.yaml" in msg, f"the refusal does not name the file: {msg}"
    for f in fragments:
        assert f in msg, f"expected {f!r} in: {msg}"


def _problems(overlay_rows, tmp_path, outputs=None):
    d = _dir(tmp_path, overlay_rows)
    return check.check_builtin_rows(outputs if outputs is not None else orows.load_output_rows(SHIPPED),
                                    _sources([d]))


# -- 1 the shipped rows ------------------------------------------------------------------------------------

def test_1_the_shipped_rows_declare_the_unit_each_verb_answers_in():
    rows = _sources()
    assert {fn: rows[fn].unit for fn in ASSET_MONEY} == dict.fromkeys(ASSET_MONEY, measures.CONTRACT)
    assert rows[SEED_MONEY].unit == measures.SEED_CURRENCY == "USD"
    assert {fn: rows[fn].unit for fn in NO_UNIT} == dict.fromkeys(NO_UNIT, "")
    assert set(rows) == {*ASSET_MONEY, SEED_MONEY, *NO_UNIT}, "a built-in row was added: say what its unit is"
    assert {fn for fn, r in rows.items() if r.unit} == set(check.MONEY_VERBS)


# -- 2 load refusals, naming the file ---------------------------------------------------------------------

@pytest.mark.parametrize("unit", ["EUR", "contract"])
def test_2_the_seed_row_says_the_seeds_dollars_and_nothing_else(tmp_path, unit):
    _refused(tmp_path, {**FUNDING, "unit": unit}, "fin_funding_status", "seed", repr(unit), "USD")


def test_2_an_asset_row_says_contract_never_a_literal_code(tmp_path):
    _refused(tmp_path, {"measure_id": "fin_burn_rate", "source": "asset", "unit": "USD"},
             "fin_burn_rate", "asset", "'USD'", "contract")


def test_2_a_unit_that_is_not_a_string_is_refused(tmp_path):
    _refused(tmp_path, {"measure_id": "fin_burn_rate", "source": "asset", "unit": 5},
             "fin_burn_rate", "string")


def test_2_the_good_forms_load(tmp_path):
    d = _dir(tmp_path, [{**FUNDING, "unit": "USD"}, {"measure_id": "fin_burn_rate", "source": "asset",
                                                      "unit": "contract"}])
    rows = _sources([d], seed_dir=tmp_path / "no-seed")
    assert (rows[SEED_MONEY].unit, rows["fin_burn_rate"].unit) == ("USD", "contract")


# -- 3 boot refusals --------------------------------------------------------------------------------------

def test_3_the_shipped_rows_give_no_problem():
    assert check.check_builtin_rows(orows.load_output_rows(SHIPPED), _sources()) == []


def test_3_a_money_verb_row_written_before_this_change_is_refused(tmp_path):
    problems = _problems([{"measure_id": "fin_burn_rate", "source": "asset"}], tmp_path)
    assert any(p.startswith("fin_burn_rate") and "declares no `unit`" in p for p in problems), problems


def test_3_a_tombstoned_money_verb_is_refused(tmp_path):
    """A money built-in's row cannot be deleted. The refusal says so and names the remedy, a full row,
    and the remedy boots."""
    problems = _problems([{"measure_id": "fin_eac_calculation", "deleted": True}], tmp_path)
    mine = [p for p in problems if p.startswith("fin_eac_calculation")]
    assert any("cannot be tombstoned" in p and "full row" in p and "declares `unit`" in p for p in mine), problems
    full = _dir(tmp_path, [{"measure_id": "fin_eac_calculation", "source": "asset", "unit": "contract"}], "full")
    replaced = check.check_builtin_rows(orows.load_output_rows(SHIPPED), _sources([full]))
    assert not [p for p in replaced if p.startswith("fin_eac_calculation")], replaced


def test_3_a_unit_on_the_index_verb_is_refused(tmp_path):
    problems = _problems([{"measure_id": "fin_performance_indices", "source": "asset", "unit": "contract"}],
                         tmp_path)
    assert any(p.startswith("fin_performance_indices") and "does not answer in money" in p
               for p in problems), problems


# -- 4 the code table is gone -----------------------------------------------------------------------------

def test_4_the_code_tables_are_gone():
    assert not hasattr(measures, "VALUE_UNIT")
    assert not hasattr(measures, "CURRENCY_ROWS")
    assert not hasattr(check, "LITERAL_UNIT")
