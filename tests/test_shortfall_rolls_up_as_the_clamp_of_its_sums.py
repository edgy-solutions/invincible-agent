"""Shortfall and at_risk of a set are the measure's own formula over the SUMMED components: max(0, sum(a) -
sum(b)), never a sum of per-record clamps (architect, 8 December, flag 9; no `max` in the grammar). Uses the
SHIPPED rows and each engine's own registered formula."""
from __future__ import annotations

from decimal import Decimal

import pytest

from agent_fleet.finance_agent.measure_modules import funding_grid
from agent_fleet.planning_agent import measures as planning
from agent_fleet.utils.output_rows import SUBJECT, load_output_rows
from agent_fleet.utils.reducers import EngineFormula, NotOffered, RollMember, Refused, RolledUp, member_dimension, \
    roll_up_offer, roll_up_set

ROWS = load_output_rows()
REGISTERED = {(o, k): EngineFormula.from_plain((o, k, c, f, t))
              for o, k, c, f, t in (*planning.ROLL_UP_FORMULAS, *funding_grid.ROLL_UP_FORMULAS)}
PAIRS = sorted(REGISTERED)


def _ids(p):
    return p[0].split("#")[1] + "." + p[1]


def _measure(pair):
    return ROWS[pair[0]].measures[pair[1]]


def _member(iri, pair, a, b):
    ef = REGISTERED[pair]
    first, second = ef.components
    return RollMember(iri, ({first: a, second: b},), {first: "USD", second: "USD"})


def _run(pair, members, **kw):
    kw.setdefault("engine_formula", REGISTERED[pair])
    return roll_up_set(members, measure=_measure(pair), output=pair[0], key=pair[1], **kw)


# a deficit member (short by 500) and a surplus member (over by 300): the clamp of the sums is 200, the sum of
# the clamps is 500
@pytest.mark.parametrize("pair", PAIRS, ids=_ids)
def test_the_set_figure_is_the_function_of_the_sums_and_not_the_sum_of_the_clamps(pair):
    fn = REGISTERED[pair].fn
    got = _run(pair, [_member("m1", pair, 1000, 500), _member("m2", pair, 700, 1000)])
    assert isinstance(got, RolledUp)
    assert got.value == fn(Decimal(1700), Decimal(1500)) == 200
    assert dict(got.members) == {"m1": 500, "m2": 0}
    sum_of_clamps = sum(v for _, v in got.members)
    assert sum_of_clamps == 500 and sum_of_clamps != got.value        # the two readings are told apart
    first, second = REGISTERED[pair].components
    text = REGISTERED[pair].text
    assert got.working == f"{text} = {text.replace(first, '1700').replace(second, '1500')} = 200"
    assert got.unit == "USD"


@pytest.mark.parametrize("pair", PAIRS, ids=_ids)
def test_a_surplus_set_is_zero_and_a_deficit_set_is_the_difference(pair):
    assert _run(pair, [_member("m1", pair, 100, 900)]).value == 0
    assert _run(pair, [_member("m1", pair, 1000, 500)]).value == 500   # control: a deficit passes through


@pytest.mark.parametrize("pair", PAIRS, ids=_ids)
def test_a_set_without_the_engine_formula_or_with_a_mismatched_one_is_refused(pair):
    members = [_member("m1", pair, 1000, 500)]
    with pytest.raises(ValueError, match=pair[1]):
        roll_up_set(members, measure=_measure(pair), output=pair[0], key=pair[1])
    ef = REGISTERED[pair]
    other = next(p for p in PAIRS if p != pair and REGISTERED[p].components != ef.components)
    with pytest.raises(ValueError, match="does not match"):
        _run(pair, members, engine_formula=REGISTERED[other])
    renamed = EngineFormula(ef.output, "no_such_key", ef.components, ef.fn, ef.text)
    with pytest.raises(ValueError, match="does not match"):
        _run(pair, members, engine_formula=renamed)
    assert isinstance(_run(pair, members), RolledUp)                   # control: the right one runs


@pytest.mark.parametrize("pair", PAIRS, ids=_ids)
def test_components_in_another_unit_than_the_declared_one_are_refused(pair):
    """The engine path has no grammar to compute a unit from: the components' one literal must be the
    measure's declared unit (USD on every shipped row), and two different literals are refused."""
    first, second = REGISTERED[pair].components
    eur = RollMember("m1", ({first: 1000, second: 500},), {first: "EUR", second: "EUR"})
    got = _run(pair, [eur])
    assert isinstance(got, Refused) and got.rule == "unit_declared" and "'EUR'" in got.detail
    mixed = RollMember("m1", ({first: 1000, second: 500},), {first: "USD", second: "EUR"})
    got = _run(pair, [mixed])
    assert isinstance(got, Refused) and got.rule == "unit_declared"
    assert _run(pair, [_member("m1", pair, 1000, 500)]).unit == "USD"   # control: USD components pass


def test_an_engine_formula_passed_to_a_grammar_row_is_refused():
    cpi_row = ROWS["http://invincible-agent/fin#EstimateAtCompletion"]
    ef = REGISTERED[PAIRS[0]]
    m = RollMember("p1", ({"bcwp": 1, "acwp": 1},), {"bcwp": "USD", "acwp": "USD"})
    with pytest.raises(ValueError, match="ignored"):
        roll_up_set([m], measure=cpi_row.measures["cpi"], engine_formula=ef)
    assert isinstance(roll_up_set([m], measure=cpi_row.measures["cpi"]), RolledUp)   # control


def test_shortfall_is_not_offered_over_a_set_because_its_components_are_not_additive_over_subject():
    # FundingGapSet's dimensions are attributes, so a set of programs is the reserved `subject` (#736, flag
    # 1); required and committed do not declare `subject` in additive_over, so no roll-up is offered over it
    row = ROWS["http://invincible-agent/mesh#FundingGapSet"]
    assert member_dimension(row, "http://invincible-agent/fin#Program") == SUBJECT
    for key in ("shortfall", "at_risk"):
        got = roll_up_offer(row, key, "http://invincible-agent/fin#Program")
        assert isinstance(got, NotOffered) and "not additive over subject" in got.reason
    assert isinstance(roll_up_offer(row, "gap", "http://invincible-agent/fin#Program"), NotOffered)
