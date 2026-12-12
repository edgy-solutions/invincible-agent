"""The roll-up grammar has no `max` and no function at all (architect, 8 December, flag 9). A clamp is not in
the grammar: a measure whose own formula is a clamp declares `engine_formula: true` and the engine applies it
to the summed components."""
from __future__ import annotations

import pytest

from agent_fleet.utils import rollup


def test_max_in_a_formula_is_refused():
    with pytest.raises(ValueError):
        rollup.parse_formula("max(0, a - b)")


def test_a_rolls_up_whose_formula_is_the_clamp_is_refused():
    raw = {"components": {"required": "required", "committed": "committed"},
           "formula": "max(0, required - committed)"}
    with pytest.raises(ValueError):
        rollup.parse_rollup(raw, components_units={"required": "USD", "committed": "USD"}, declared_unit="USD")


def test_the_control_a_division_over_the_same_names_parses():
    assert rollup.parse_formula("required / committed").text == "required / committed"
