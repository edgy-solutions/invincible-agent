"""The roll-up grammar gains `max(a, b)`: two arguments, one unit, evaluated in Decimal, and a formula with it
is rolled up (it is not linear), whether or not it divides."""
from __future__ import annotations

from decimal import Decimal

import pytest

from agent_fleet.utils import rollup

USD = {"required": "USD", "committed": "USD"}
CLAMP = "max(0, required - committed)"


def _raw(formula, comps=("required", "committed"), **extra):
    return {"components": {c: c for c in comps}, "formula": formula, **extra}


def _parse(formula, *, units=None, declared="USD", comps=("required", "committed"), **extra):
    units = units if units is not None else {c: "USD" for c in comps}
    return rollup.parse_rollup(_raw(formula, comps, **extra), components_units=units, declared_unit=declared)


def _refused(formula, match, **kw):
    with pytest.raises(ValueError, match=match):
        _parse(formula, **kw)


def _value(spec, required, committed):
    return rollup.evaluate(spec, {"required": Decimal(required), "committed": Decimal(committed)})


# ---- parse and evaluate ---------------------------------------------------------------------------

def test_the_clamp_parses_and_renders_its_text():
    spec = _parse(CLAMP)
    assert spec.formula == CLAMP and spec.tree.text == CLAMP
    assert _parse("max(0,required-committed)").formula == CLAMP      # whitespace is normalised


def test_max_of_zero_and_x_is_zero_for_a_negative_x_and_x_for_a_positive_x():
    spec = _parse(CLAMP)
    assert _value(spec, "1200", "1500") == 0                          # negative: clamped
    assert _value(spec, "1500", "1200") == 300                        # control: positive passes through
    assert _value(spec, "5", "5") == 0


def test_max_of_two_expressions_is_the_larger():
    spec = _parse("max(required, committed)")
    assert _value(spec, "3", "9") == 9 and _value(spec, "9", "3") == 9


def test_a_max_nests_and_sits_inside_arithmetic():
    spec = _parse("max(0, required - committed) + max(0, committed - required)")
    assert _value(spec, "3", "10") == 7 and _value(spec, "10", "3") == 7


def test_a_zero_divisor_inside_max_is_undefined_and_a_nonzero_one_is_not():
    spec = rollup.parse_rollup(_raw("max(0, required / committed)"), components_units=USD, declared_unit=None)
    got = _value(spec, "4", "0")
    assert isinstance(got, rollup.Undefined) and "committed" in got.reason
    assert _value(spec, "4", "2") == 2                                # control


# ---- the declaration rule -------------------------------------------------------------------------

def test_a_formula_with_max_and_no_division_loads_without_undefined_when():
    assert _parse(CLAMP).undefined_when is None


def test_a_formula_with_neither_division_nor_max_is_still_refused_and_says_why():
    _refused("required - committed", "no division and no `max`.*max.*not linear")
    assert _parse(CLAMP)                                              # control


def test_undefined_when_without_a_division_is_refused():
    _refused(CLAMP, "no division", undefined_when="committed == 0")
    spec = rollup.parse_rollup(_raw("max(0, required / committed)", undefined_when="committed == 0"),
                               components_units=USD, declared_unit=None)  # control: a divisor to name
    assert spec.undefined_when == "committed == 0"


# ---- the refusals ---------------------------------------------------------------------------------

def test_max_takes_exactly_two_arguments():
    _refused("max(required)", "exactly two arguments, found 1")
    _refused("max(0, required, committed)", "exactly two arguments, found 3")
    assert _parse("max(required, committed)")                         # control


def test_max_without_parentheses_is_refused():
    _refused("max + required", "`max` is a function")
    _refused("max", "`max` is a function")
    assert _parse("max(required, committed)")


def test_any_other_name_followed_by_a_parenthesis_is_refused_naming_it():
    _refused("min(required, committed)", "`min\\(` is a call")
    _refused("required(committed)", "`required\\(` is a call")
    assert _parse("max(required, committed)")


def test_a_component_may_not_be_called_max():
    with pytest.raises(ValueError, match="reserved"):
        rollup.parse_rollup({"components": {"max": "required", "committed": "committed"},
                             "formula": "max(max, committed)"}, components_units=USD, declared_unit="USD")
    assert _parse(CLAMP)                                              # control: another local name


def test_a_comma_outside_max_and_an_unclosed_max_are_refused():
    _refused("required, committed", "expected an operator")
    _refused("max(required, committed", "expected `,` or `\\)`")


# ---- units ----------------------------------------------------------------------------------------

def test_both_arguments_carry_one_unit_and_the_result_carries_it():
    _refused("max(required, committed)", "unlike units", units={"required": "USD", "committed": "EUR"})
    assert _parse("max(required, committed)", units={"required": "USD", "committed": "USD"}).formula
    _refused("max(required, committed)", "computes", declared=None)  # a USD result is not dimensionless


def test_a_zero_numeral_takes_the_other_arguments_unit_in_either_position_and_spelling():
    for f in ("max(0, required - committed)", "max(required - committed, 0)", "max(0.0, required - committed)"):
        assert _parse(f)
    _refused("max(0, required - committed)", "computes", declared=None)  # the unit really is USD


def test_a_nonzero_numeral_against_a_unit_bearing_argument_is_refused_naming_the_unit_mismatch():
    _refused("max(1, required - committed)", "unlike units")
    _refused("max(required - committed, 0.5)", "unlike units")
    assert _parse("max(0, required - committed)")                     # control: zero


def test_a_nonzero_numeral_against_a_dimensionless_argument_is_fine():
    spec = rollup.parse_rollup(_raw("max(1, required / committed)"), components_units=USD, declared_unit=None)
    assert rollup.evaluate(spec, {"required": Decimal(1), "committed": Decimal(4)}) == 1
