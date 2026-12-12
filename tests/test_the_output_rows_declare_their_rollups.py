"""The output rows declare how a ratio rolls up, and the declaration agrees with the engine.

`rolls_up` lives on an OUTPUT ROW measure (`policy/outputs/*.yaml`), never on a measure-verb row's
`render.series`, because the reducers read the output row's `unit` and `additive_over` and the components
must be sibling measures with their own units. The loader's refusals each have a control that loads; the
shipped declarations are exactly the twelve the spec names; and, THE JOIN, the declared formula reproduces
every ratio the finance verbs actually serve.
"""
from __future__ import annotations

from decimal import Context, Decimal
from pathlib import Path

import pytest
import yaml

from agent_fleet.finance_agent import measures
from agent_fleet.finance_agent.seed import build_seed
from agent_fleet.planning_agent import measures as plan_measures
from agent_fleet.planning_agent.seed import build_seed as build_plan_seed
from agent_fleet.planning_agent.state import PlanStore
from agent_fleet.utils import output_rows as orows
from agent_fleet.utils.rollup import Undefined, roll_up, to_decimal
from tests.finance.test_output_rows import VALID, _write

SHIPPED = Path(__file__).resolve().parents[1] / "policy" / "outputs"
FIN = "http://invincible-agent/fin#"
CPI = {"components": {"bcwp": "bcwp", "acwp": "acwp"}, "formula": "bcwp / acwp", "undefined_when": "acwp == 0"}
SPI = {"components": {"bcwp": "bcwp", "bcws": "bcws"}, "formula": "bcwp / bcws", "undefined_when": "bcws == 0"}
PCT = {"components": {"bcwp": "bcwp", "bac": "bac"}, "formula": "bcwp / bac", "undefined_when": "bac == 0"}

# the twelve (row, measure) pairs that carry `rolls_up`, with their formulas (None: the engine's own formula)
EXPECTED = {
    ("EstimateAtCompletion", "cpi"): "bcwp / acwp",
    ("EstimateAtCompletion", "spi"): "bcwp / bcws",
    ("EstimateAtCompletion", "percent_complete"): "bcwp / bac",
    ("EstimateAtCompletionComparison", "cpi"): "bcwp / acwp",
    ("EstimateAtCompletionComparison", "spi"): "bcwp / bcws",
    ("EstimateAtCompletionComparison", "percent_complete"): "bcwp / bac",
    ("PerformanceIndexSeries", "cpi"): "bcwp / acwp",
    ("PerformanceIndexSeries", "spi"): "bcwp / bcws",
    ("FundingGapSet", "shortfall"): None,
    ("FundingGapSet", "at_risk"): None,
    ("FundingStatusGrid", "shortfall"): None,
    ("FundingStatusGrid", "at_risk"): None,
}


# ── loader refusals, each with a control that loads ───────────────────────────────────────────────────

def _text(measures_block: dict) -> str:
    raw = yaml.safe_load(VALID)
    raw["measures"] = measures_block
    return yaml.safe_dump(raw, sort_keys=False)


def _money(**extra) -> dict:
    base = {"label": "x", "unit": "contract", "additive_over": ["thing_id"]}
    return {"bcwp": {**base, "label": "Earned"}, "acwp": {**base, "label": "Cost"},
            "cum_bcwp": {"label": "Cum", "unit": "contract"}, **extra}


def _load(tmp_path, block):
    return orows.load_output_rows(_write(tmp_path, _text(block)))


def test_the_control_a_declared_ratio_loads_and_knows_its_dimensions(tmp_path):
    row = _load(tmp_path, _money(cpi={"label": "CPI", "rolls_up": CPI}))["http://invincible-agent/fin#Thing"]
    assert row.measures["cpi"].rolls_up.formula == "bcwp / acwp"
    assert orows.rollup_dimensions(row, "cpi") == ("thing_id",)
    assert orows.rollup_dimensions(row, "bcwp") == ()


def test_additive_over_and_rolls_up_are_one_or_the_other(tmp_path):
    bad = {"label": "CPI", "additive_over": ["thing_id"], "rolls_up": CPI}
    with pytest.raises(ValueError, match="one or the other"):
        _load(tmp_path, _money(cpi=bad))


def test_a_component_naming_a_missing_key_is_refused(tmp_path):
    bad = {"label": "CPI", "rolls_up": {**CPI, "components": {"bcwp": "bcwp", "acwp": "nope"}}}
    with pytest.raises(ValueError, match="not a measure of this row"):
        _load(tmp_path, _money(cpi=bad))


def test_a_component_naming_the_measure_itself_is_refused(tmp_path):
    bad = {"label": "CPI", "rolls_up": {**CPI, "components": {"bcwp": "bcwp", "acwp": "cpi"}}}
    with pytest.raises(ValueError, match="names the measure itself"):  # its own phrase, not the later check's
        _load(tmp_path, _money(cpi=bad))


def test_a_component_that_is_not_additive_is_refused(tmp_path):
    bad = {"label": "CPI", "rolls_up": {**CPI, "components": {"bcwp": "cum_bcwp", "acwp": "acwp"}}}
    with pytest.raises(ValueError, match="additive"):
        _load(tmp_path, _money(cpi=bad))


def test_a_component_that_itself_rolls_up_is_refused(tmp_path):
    blk = _money(cpi={"label": "CPI", "rolls_up": CPI})
    blk["cpi2"] = {"label": "CPI2", "rolls_up": {**CPI, "components": {"bcwp": "bcwp", "acwp": "cpi"}}}
    with pytest.raises(ValueError, match="which itself declares rolls_up"):  # not the non-additive check's
        _load(tmp_path, blk)


def test_the_loader_hands_each_components_unit_to_the_unit_check(tmp_path):
    """The loader passes each component's OWN unit to the parser. `bcwp / hours` computes contract per
    hour, and an index declares no unit, so the row is refused by file and measure. Were the loader to
    pass no units, the formula would compute dimensionless and load."""
    blk = _money(hours={"label": "Hours", "unit": "hours", "additive_over": ["thing_id"]})
    blk["cpi"] = {"label": "CPI", "rolls_up": {**CPI, "components": {"bcwp": "bcwp", "acwp": "hours"}}}
    with pytest.raises(ValueError, match=r"Thing\.yaml.*cpi.*computes unit"):
        _load(tmp_path, blk)


def test_a_ratio_rolls_up_only_over_the_dimensions_every_component_is_additive_over(tmp_path):
    """The intersection, never the union: bcwp is additive over both grain names and acwp over
    `thing_id` only, so the ratio rolls up over `thing_id` alone. The control: when both components
    are additive over both, both come back, in grain order."""
    both = {"label": "Earned", "unit": "contract", "additive_over": ["period", "thing_id"]}
    row = _load(tmp_path / "a", _money(bcwp=both, cpi={"label": "CPI", "rolls_up": CPI}))[f"{FIN}Thing"]
    assert orows.rollup_dimensions(row, "cpi") == ("thing_id",)
    wide = _money(bcwp=both, acwp={**both, "label": "Cost"}, cpi={"label": "CPI", "rolls_up": CPI})
    row = _load(tmp_path / "b", wide)[f"{FIN}Thing"]
    assert orows.rollup_dimensions(row, "cpi") == ("thing_id", "period")


def test_a_rolls_up_formula_that_breaks_a_rule_is_named_by_file_and_measure(tmp_path):
    bad = {"label": "CPI", "rolls_up": {**CPI, "held": True}}
    with pytest.raises(ValueError, match=r"Thing\.yaml.*cpi.*withdrawn"):
        _load(tmp_path, _money(cpi=bad))


ENGINE = {"components": {"bcwp": "bcwp", "acwp": "acwp"}, "engine_formula": True}


def test_the_control_an_engine_formula_loads_with_no_grammar(tmp_path):
    row = _load(tmp_path, _money(cpi={"label": "Short", "unit": "USD", "rolls_up": ENGINE}))[f"{FIN}Thing"]
    spec = row.measures["cpi"].rolls_up
    assert spec.engine and spec.formula is None and spec.tree is None
    assert orows.rollup_dimensions(row, "cpi") == ("thing_id",)


@pytest.mark.parametrize("rolls_up,match", [
    ({**ENGINE, "formula": "bcwp / acwp"}, "exactly one of `formula` and `engine_formula`.*both"),
    ({"components": ENGINE["components"]}, "exactly one of `formula` and `engine_formula`.*neither"),
    ({**ENGINE, "engine_formula": "true"}, "literal `true`"),
    ({**ENGINE, "engine_formula": False}, "literal `true`"),
    ({**ENGINE, "undefined_when": "acwp == 0"}, "undefined_when"),
])
def test_an_engine_formula_declaration_that_breaks_a_rule_is_refused(tmp_path, rolls_up, match):
    with pytest.raises(ValueError, match=match):
        _load(tmp_path, _money(cpi={"label": "Short", "unit": "USD", "rolls_up": rolls_up}))


def test_an_engine_formula_on_a_measure_with_no_unit_is_refused(tmp_path):
    with pytest.raises(ValueError, match="declares no `unit`"):
        _load(tmp_path, _money(cpi={"label": "Short", "rolls_up": ENGINE}))


def test_the_shipped_rows_load_clean():
    assert orows.load_output_rows(SHIPPED)


# ── the shipped declarations ───────────────────────────────────────────────────────────────────────────

def _shipped():
    return {k.split("#")[1]: v for k, v in orows.load_output_rows(SHIPPED).items()}


def test_exactly_the_twelve_pairs_carry_rolls_up_with_those_formulas():
    found = {}
    for local, row in _shipped().items():
        if isinstance(row.measures, dict):
            for key, m in row.measures.items():
                if m.rolls_up is not None:
                    found[(local, key)] = m.rolls_up.formula
    assert found == EXPECTED


def test_the_dimensions_a_ratio_may_roll_up_over():
    rows = _shipped()
    assert orows.rollup_dimensions(rows["EstimateAtCompletion"], "cpi") == ("program_id",)
    assert orows.rollup_dimensions(rows["EstimateAtCompletionComparison"], "cpi") == ("program_id",)
    assert orows.rollup_dimensions(rows["PerformanceIndexSeries"], "cpi") == ("period",)
    assert orows.rollup_dimensions(rows["PerformanceIndexSeries"], "cum_cpi") == ()


# ── THE JOIN: the declaration agrees with what the engine serves ───────────────────────────────────────

# Served ratios are `float(Decimal)` of an exact quotient, with the exact figure beside it as
# `<key>_exact` (measures._emit_money: ratios are carried exact, NOT quantized; money is quantized to the
# cent as a float with the exact string beside it). So the components are read from `<key>_exact` where
# present, and the computed figure is compared with the served `<key>_exact`, which the engine divided at
# Decimal's default precision (28 digits); ours divides at 34, so the comparison rounds ours to 28.
_SERVED = Context(prec=28)


@pytest.fixture(scope="module")
def served():
    state = build_seed()
    out = {"EstimateAtCompletion": [], "EstimateAtCompletionComparison": [], "PerformanceIndexSeries": [],
           "FundingGapSet": []}
    for p in state.programs:
        pid = p.program_id
        for method in measures.EAC_METHODS:
            out["EstimateAtCompletion"] += measures.fin_eac_calculation(state, program_id=pid, method=method)
        out["EstimateAtCompletionComparison"] += measures.fin_eac_comparison(state, program_id=pid)
        out["PerformanceIndexSeries"] += measures.fin_performance_indices(state, program_id=pid)
    for group_by in ("org", "initiative"):
        out["FundingGapSet"] += plan_measures.plan_funding_gap(PlanStore(build_plan_seed()).resolve("baseline"),
                                                               group_by=group_by)
    return out


def _exact(row, key):
    return row.get(f"{key}_exact", row[key])


@pytest.mark.parametrize("local,key", sorted(k for k, v in EXPECTED.items() if v is not None))
def test_the_declared_formula_reproduces_every_served_ratio(served, local, key):
    rollup = _shipped()[local].measures[key].rolls_up
    rows = served[local]
    assert rows, f"no served rows for {local}"
    defined = 0
    for row in rows:
        member = {m: _exact(row, m) for _, m in rollup.components}
        got = roll_up(rollup, [member])
        want = row[key]
        if want is None:
            assert isinstance(got, Undefined), (local, key, row)
            continue
        defined += 1
        assert not isinstance(got, Undefined), (local, key, row)
        if f"{key}_exact" in row:
            assert _SERVED.plus(got) == to_decimal(row[f"{key}_exact"]), (local, key, row)
            assert float(got) == want
        else:
            # The comparison verb serves plain floats (no `_exact` column, components included): the
            # served figure is a float quotient, so agreement is to float precision (one ulp).
            assert float(got) == pytest.approx(want, rel=1e-15), (local, key, row)
    assert defined, f"{local}.{key}: no served row where the ratio is defined; the join proved nothing"
