"""A ratio rolls up from its additive components: the set's figure is the ratio of the SUMS.

Pure: no engine, no network. `agent_fleet/utils/rollup.py` parses a closed arithmetic grammar into frozen
nodes (never eval/compile/a Python parser), checks the units the formula carries through, and evaluates
exactly in Decimal. A zero divisor is an `Undefined` value, never 0, 1 or infinity. Every refusal below
has a control that passes.
"""
from __future__ import annotations

import re
from decimal import Context, Decimal
from pathlib import Path

import pytest

from agent_fleet.utils import rollup
from agent_fleet.utils.rollup import Undefined, evaluate, parse_formula, parse_rollup, roll_up, to_decimal

C = "contract"
UNITS = {"bcwp": C, "acwp": C, "bac": C, "bcws": C}


def _make(formula, comps=("bcwp", "acwp"), unit=None, uw="acwp == 0", units=None):
    raw = {"components": {n: n for n in comps}, "formula": formula}
    if uw is not None:
        raw["undefined_when"] = uw
    return parse_rollup(raw, components_units=units or UNITS, declared_unit=unit)


def _refuses(match, **kw):
    with pytest.raises(ValueError, match=match):
        _make(**kw)


# 1. the grammar --------------------------------------------------------------------------------------

@pytest.mark.parametrize("formula", ["bcwp / acwp", "(bac - bcwp) / (bac - acwp)", "bac / (bcwp / acwp)"])
def test_the_grammar_accepts(formula):
    assert parse_formula(formula).text.replace(" ", "") == formula.replace(" ", "")


def test_the_node_keeps_its_whitespace_normalised_source():
    assert parse_formula("bcwp/   acwp").text == "bcwp / acwp"
    assert parse_formula("(bac-bcwp)/(bac - acwp)").text == "(bac - bcwp) / (bac - acwp)"


@pytest.mark.parametrize("formula", ["__import__('os')", "bcwp ** 2", "-bcwp / acwp", "max(bcwp, acwp)",
                                     "bcwp / acwp; x", "", "   ", "bcwp acwp", "bcwp /", "(bcwp / acwp",
                                     "bcwp / acwp)", "BCWP / acwp", "1.5.2 / bcwp"])
def test_the_grammar_refuses(formula):
    with pytest.raises(ValueError, match="formula"):
        parse_formula(formula)


def test_the_module_source_calls_no_evaluator():
    src = Path(rollup.__file__).read_text(encoding="utf-8")
    # `re.compile(` is the regex module's own and is not an evaluator; a bare or builtin call is.
    assert not re.search(r"(?<![\w.])(eval|compile|exec)\(", src)
    assert not re.search(r"\bast\.|import ast|literal_eval", src)


# 2. load rules ---------------------------------------------------------------------------------------

def test_the_control_a_cpi_loads():
    r = _make("bcwp / acwp")
    assert r.components == (("bcwp", "bcwp"), ("acwp", "acwp"))
    assert r.formula == "bcwp / acwp" and r.undefined_when == "acwp == 0"
    assert _make("bcwp / acwp", uw=None).undefined_when is None


def test_an_undeclared_name_is_refused():
    _refuses("not declared", formula="bcwp / bac")
    assert _make("bcwp / acwp")


def test_a_declared_component_must_be_used():
    _refuses("not used", formula="bcwp / acwp", comps=("bcwp", "acwp", "bac"))
    assert _make("bcwp / acwp", comps=("bcwp", "acwp"))


def test_a_formula_without_a_division_is_additive_itself():
    _refuses("additive_over", formula="bcwp - acwp", unit=C)
    assert _make("bcwp / acwp")


def test_a_formula_that_computes_another_unit_is_refused():
    _refuses("computes unit", formula="bcwp * acwp / bac", comps=("bcwp", "acwp", "bac"), unit=None)  # contract^1
    _refuses("computes unit", formula="bcwp * acwp / acwp", unit=None)
    assert _make("bcwp / acwp", unit=None)                                  # contract / contract
    assert _make("bcwp * acwp / bac", comps=("bcwp", "acwp", "bac"), unit=C, uw=None)


def test_a_square_of_the_unit_is_refused_and_unlike_base_units_do_not_cancel():
    _refuses("computes unit", formula="bcwp * bcwp / acwp / acwp / acwp", unit=None)
    days = {"bcwp": C, "acwp": "days"}
    raw = {"components": {"bcwp": "bcwp", "acwp": "acwp"}, "formula": "bcwp / acwp"}
    with pytest.raises(ValueError, match="computes unit"):
        parse_rollup(raw, components_units=days, declared_unit=None)      # contract / days is not dimensionless
    with pytest.raises(ValueError, match="computes unit"):
        parse_rollup(raw, components_units=days, declared_unit="contract")


def test_plus_across_units_is_refused():
    _refuses("unlike units", formula="bcwp + bac / acwp", comps=("bcwp", "acwp", "bac"))
    assert _make("(bcwp + bac) / acwp", comps=("bcwp", "acwp", "bac"))


def test_held_is_withdrawn_at_top_level_and_inside_a_component():
    top = {"components": {"bcwp": "bcwp", "acwp": "acwp"}, "formula": "bcwp / acwp", "held": []}
    with pytest.raises(ValueError, match="withdrawn"):
        parse_rollup(top, components_units=UNITS, declared_unit=None)
    inner = {"components": {"bcwp": "bcwp", "acwp": {"measure": "acwp", "held": True}}, "formula": "bcwp / acwp"}
    with pytest.raises(ValueError, match="withdrawn"):
        parse_rollup(inner, components_units=UNITS, declared_unit=None)


def test_an_unknown_key_and_missing_keys_are_refused():
    ok = {"components": {"bcwp": "bcwp", "acwp": "acwp"}, "formula": "bcwp / acwp"}
    assert parse_rollup(ok, components_units=UNITS, declared_unit=None)
    with pytest.raises(ValueError, match="carries"):
        parse_rollup({**ok, "when": "x"}, components_units=UNITS, declared_unit=None)
    with pytest.raises(ValueError, match="formula"):
        parse_rollup({"components": ok["components"]}, components_units=UNITS, declared_unit=None)
    with pytest.raises(ValueError, match="components"):
        parse_rollup({"formula": "bcwp / acwp"}, components_units=UNITS, declared_unit=None)
    with pytest.raises(ValueError, match="non-empty"):
        parse_rollup({"components": {}, "formula": "1 / 2"}, components_units=UNITS, declared_unit=None)


def test_undefined_when_names_a_component_and_is_only_name_equals_zero():
    _refuses("not a declared component", formula="bcwp / acwp", uw="bac == 0")
    _refuses("not `<name> == 0`", formula="bcwp / acwp", uw="acwp > 0")
    _refuses("not `<name> == 0`", formula="bcwp / acwp", uw="acwp == 1")
    assert _make("bcwp / acwp", uw="acwp==0").undefined_when == "acwp == 0"


# 3. the set's CPI is the sum over the sum, never the mean (74's flag 5) -------------------------------

def test_a_sets_cpi_is_sum_bcwp_over_sum_acwp_never_the_mean():
    cpi = _make("bcwp / acwp")
    a, b = {"bcwp": 100, "acwp": 50}, {"bcwp": 300, "acwp": 400}
    assert roll_up(cpi, [a]) == 2
    assert roll_up(cpi, [b]) == Decimal("0.75")
    whole = roll_up(cpi, [a, b])
    # roll_up divides at 34 digits (rollup._CTX); Decimal's default context is 28, so the quotient the
    # spec names is taken in the module's own context.
    assert whole == Context(prec=34).divide(Decimal(400), Decimal(450))
    assert whole.quantize(Decimal(1).scaleb(-20)) == (Decimal(400) / Decimal(450)).quantize(Decimal(1).scaleb(-20))
    assert whole != Decimal("1.375")


# 4. the ask-5 seal: EAC by CPI, bac / (bcwp / acwp) ----------------------------------------------------

def _eac_by_cpi():
    return _make("bac / (bcwp / acwp)", comps=("bac", "bcwp", "acwp"), unit=C)


def test_eac_by_cpi_with_zero_earned_value_is_undefined_by_a_generic_reason():
    r = roll_up(_eac_by_cpi(), [{"bac": 100, "bcwp": 0, "acwp": 10}])
    assert isinstance(r, Undefined) and not isinstance(r, Decimal)
    assert r.declared is False
    assert "bcwp / acwp" in r.reason and r.reason.startswith("undefined:")


def test_eac_by_cpi_with_zero_actual_cost_is_undefined_by_the_declared_reason():
    r = roll_up(_eac_by_cpi(), [{"bac": 100, "bcwp": 5, "acwp": 0}])
    assert isinstance(r, Undefined) and not isinstance(r, Decimal)
    assert r.declared is True and r.reason == "undefined: acwp == 0"


def test_eac_by_cpi_control_is_a_decimal():
    assert roll_up(_eac_by_cpi(), [{"bac": 100, "bcwp": 5, "acwp": 10}]) == Decimal(200)


# 5. a zero divisor with no undefined_when ---------------------------------------------------------------

def test_a_zero_divisor_without_undefined_when_is_the_generic_undefined():
    cpi = _make("bcwp / acwp", uw=None)
    r = roll_up(cpi, [{"bcwp": 7, "acwp": 0}])
    assert isinstance(r, Undefined) and r.declared is False
    assert r.reason == "undefined: a divisor is zero (acwp)"
    nested = _make("bac / (bcwp - acwp)", comps=("bac", "bcwp", "acwp"), unit=None, uw=None)
    r2 = roll_up(nested, [{"bac": 1, "bcwp": 4, "acwp": 4}])
    assert isinstance(r2, Undefined) and "bcwp - acwp" in r2.reason


# 6. to_decimal ------------------------------------------------------------------------------------------

def test_to_decimal_is_the_one_conversion():
    assert to_decimal(0.1) == Decimal("0.1")
    assert to_decimal(3) == Decimal(3) and to_decimal("2.50") == Decimal("2.50")
    assert to_decimal(Decimal("1.5")) == Decimal("1.5")


@pytest.mark.parametrize("bad", [True, False, None, float("nan"), float("inf"), float("-inf"), "x", [1]])
def test_to_decimal_refuses(bad):
    with pytest.raises(ValueError):
        to_decimal(bad)


# 7. roll_up refuses what is not a figure ----------------------------------------------------------------

def test_roll_up_raises_on_no_rows_and_on_a_missing_component():
    cpi = _make("bcwp / acwp")
    with pytest.raises(ValueError, match="no rows"):
        roll_up(cpi, [])
    with pytest.raises(ValueError, match="not a zero"):
        roll_up(cpi, [{"bcwp": 1, "acwp": 2}, {"bcwp": 3}])
    with pytest.raises(ValueError, match="not a zero"):
        roll_up(cpi, [{"bcwp": 1, "acwp": None}])
    assert roll_up(cpi, [{"bcwp": 1, "acwp": 2}, {"bcwp": 3, "acwp": 2}]) == 1


def test_evaluate_refuses_missing_or_extra_keys():
    cpi = _make("bcwp / acwp")
    with pytest.raises(ValueError):
        evaluate(cpi, {"bcwp": Decimal(1)})
    with pytest.raises(ValueError):
        evaluate(cpi, {"bcwp": Decimal(1), "acwp": Decimal(1), "bac": Decimal(1)})
    assert evaluate(cpi, {"bcwp": Decimal(1), "acwp": Decimal(4)}) == Decimal("0.25")
