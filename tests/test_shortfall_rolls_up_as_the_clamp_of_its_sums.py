"""FundingGapSet's shortfall and at_risk roll up as the clamp of their summed components, never as a sum of
per-record clamps (architect, 12-06). Uses the SHIPPED row."""
from __future__ import annotations

from decimal import Decimal

import pytest

from agent_fleet.utils import rollup
from agent_fleet.utils.output_rows import load_output_rows
from agent_fleet.utils.reducers import NotOffered, member_dimension, roll_up_offer

URI = "http://invincible-agent/mesh#FundingGapSet"
ROW = load_output_rows()[URI]
# one record short by 500, one over by 300, so the clamp of the sums (200) and the sum of the clamps (500) differ
RECORDS = [{"required": 1000, "committed": 500, "secured": 500},
           {"required": 700, "committed": 1000, "secured": 1000}]


def _clamp(r, other):
    return max(Decimal(0), Decimal(r["required"]) - Decimal(r[other]))


@pytest.mark.parametrize("key,other", [("shortfall", "committed"), ("at_risk", "secured")])
def test_the_set_figure_is_the_clamp_of_the_sums(key, other):
    spec = ROW.measures[key].rolls_up
    assert spec is not None and ROW.measures[key].additive_over == ()
    both = rollup.roll_up(spec, RECORDS)
    assert both == 200                                                # max(0, 1700 - 1500)
    per_record = [rollup.roll_up(spec, [r]) for r in RECORDS]
    assert per_record == [500, 0]                                     # each record is its own clamp
    sum_of_clamps = sum(_clamp(r, other) for r in RECORDS)
    assert sum_of_clamps == 500 and sum_of_clamps != both             # the two readings are told apart


@pytest.mark.parametrize("key,other", [("shortfall", "committed"), ("at_risk", "secured")])
def test_a_surplus_set_clamps_to_zero_and_a_deficit_set_does_not(key, other):
    spec = ROW.measures[key].rolls_up
    surplus = [{"required": 100, "committed": 900, "secured": 900}]
    assert rollup.roll_up(spec, surplus) == 0
    assert rollup.roll_up(spec, RECORDS[:1]) == 500                   # control: a deficit passes through


def test_shortfall_is_not_offered_over_a_set_because_its_dimensions_are_attributes():
    reason = member_dimension(ROW, "http://invincible-agent/fin#Program")
    assert isinstance(reason, NotOffered) and "no grain dimension of" in reason.reason
    got = roll_up_offer(ROW, "shortfall", "http://invincible-agent/fin#Program")
    assert got == reason
    assert isinstance(roll_up_offer(ROW, "gap", "http://invincible-agent/fin#Program"), NotOffered)
