"""`roll_up_offer` and `roll_up_set`: a ratio over a set of programs is recomputed from the summed components,
never averaged; every run-time rule refuses with a control (aggregation page, section 3)."""
from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest

from agent_fleet.planning_agent import measures as planning
from agent_fleet.utils import reducers, rollup
from agent_fleet.utils.output_rows import SUBJECT, Measure, load_output_rows
from agent_fleet.utils.reducers import (FUNCTIONS, EngineFormula, NotOffered, Offer, Refused, RollMember, RolledUp, roll_up_offer,
                                        roll_up_set)

ROWS = load_output_rows()
FIN = "http://invincible-agent/fin#"
EAC = ROWS[FIN + "EstimateAtCompletion"]
CPI = EAC.measures["cpi"]
PROGRAM = FIN + "Program"
UNITS = {"bcwp": "USD", "acwp": "USD"}
DECLARED = {"bcwp": "contract", "acwp": "contract"}


def member(iri, bcwp, acwp, units=UNITS, **kw):
    return RollMember(iri, ({"bcwp": bcwp, "acwp": acwp},), units, **kw)


def two():
    # p1: 100/50 = 2.0 ; p2: 10/100 = 0.1 ; the mean of those is 1.05, the pooled 110/150 is 0.7333...
    return [member("p1", 100, 50), member("p2", 10, 100)]


def run(members, **kw):
    return roll_up_set(members, measure=CPI, component_units=DECLARED, **kw)


def refused(got, rule):
    assert isinstance(got, Refused) and got.rule == rule, got
    return got


# ---- the offer ------------------------------------------------------------------------------------

def test_cpi_is_offered_over_a_set_of_programs_and_the_text_never_says_average_or_sum_of():
    got = roll_up_offer(EAC, "cpi", PROGRAM)
    assert got == Offer("roll_up", "program_id", "Cost performance index of the set, recomputed from its summed components")
    assert "average" not in got.text.lower() and "sum of" not in got.text


def test_a_measure_without_rolls_up_is_not_offered_a_roll_up():
    got = roll_up_offer(EAC, "bcwp", PROGRAM)
    assert isinstance(got, NotOffered) and "declares no rolls_up" in got.reason
    assert isinstance(roll_up_offer(EAC, "cpi", PROGRAM), Offer)       # control


def test_a_class_the_row_does_not_range_over_is_the_subject_and_cpi_is_not_rolled_up_over_it():
    # #736 (flag 1): a class no grain dimension names is the reserved `subject`; cpi's components do not
    # declare `subject` in additive_over, so the roll-up over it is refused
    assert reducers.member_dimension(EAC, FIN + "Nothing") == SUBJECT
    got = roll_up_offer(EAC, "cpi", FIN + "Nothing")
    assert isinstance(got, NotOffered) and "not additive over subject" in got.reason
    assert isinstance(roll_up_offer(EAC, "cpi", PROGRAM), Offer)          # control: program_id is a grain dimension


def test_an_unknown_measure_is_not_offered():
    assert isinstance(roll_up_offer(EAC, "nope", PROGRAM), NotOffered)


def test_a_component_not_additive_over_the_dimension_names_it():
    measures = dict(EAC.measures)
    measures["acwp"] = dataclasses.replace(measures["acwp"], additive_over=())
    got = roll_up_offer(dataclasses.replace(EAC, measures=measures), "cpi", PROGRAM)
    assert isinstance(got, NotOffered) and "['acwp']" in got.reason and "program_id" in got.reason
    assert "bcwp" not in got.reason.split("components")[1]            # only the stuck component is named


def test_no_roll_up_is_a_declared_reducer():
    assert "roll_up" not in FUNCTIONS and "roll_up" not in reducers.load_reducers()


GOLDEN = [
    ("EstimateAtCompletion", "cpi", FIN + "Program", "program_id"),
    ("EstimateAtCompletion", "percent_complete", FIN + "Program", "program_id"),
    ("EstimateAtCompletion", "spi", FIN + "Program", "program_id"),
    ("EstimateAtCompletionComparison", "cpi", FIN + "Program", "program_id"),
    ("EstimateAtCompletionComparison", "percent_complete", FIN + "Program", "program_id"),
    ("EstimateAtCompletionComparison", "spi", FIN + "Program", "program_id"),
    ("FundingStatusGrid", "at_risk", FIN + "FundingLine", "line_id"),
    ("FundingStatusGrid", "shortfall", FIN + "FundingLine", "line_id"),
    ("PerformanceIndexSeries", "cpi", FIN + "FiscalPeriod", "period"),
    ("PerformanceIndexSeries", "spi", FIN + "FiscalPeriod", "period"),
]


def _offered():
    return sorted((uri.split("#")[1], key, cls, o.dimension)
                  for uri, row in ROWS.items() if isinstance(row.measures, dict)
                  for key in row.measures
                  for cls in sorted({s.refers_to[1] for r in ROWS.values()
                                     for s in list(r.dimensions.values()) + ([r.period] if r.period else [])
                                     if s.refers_to[0] == "class"})
                  for o in [roll_up_offer(row, key, cls)] if isinstance(o, Offer))


def test_the_offered_set_is_the_golden_list():
    assert _offered() == GOLDEN


# ---- the figure -----------------------------------------------------------------------------------

def test_the_set_figure_is_the_pooled_ratio_not_the_mean_of_the_ratios():
    got = run(two())
    assert isinstance(got, RolledUp)
    mean_of_ratios = (Decimal(2) + Decimal("0.1")) / 2
    assert mean_of_ratios == Decimal("1.05")
    assert got.value == rollup._CTX.divide(Decimal(110), Decimal(150)) and str(got.value).startswith("0.7333")
    assert got.value != mean_of_ratios                                 # the two readings differ
    assert dict(got.members) == {"p1": Decimal(2), "p2": Decimal("0.1")}
    assert got.totals == (("bcwp", Decimal(110)), ("acwp", Decimal(150)))
    assert got.unit is None and got.count == 2 and got.additive_over == ()
    assert got.working.startswith("bcwp / acwp = 110 / 150 = 0.7333")
    assert "average" not in got.label.lower() and "average" not in got.working.lower()


def test_a_members_figure_is_the_formula_over_its_own_rows():
    one = run([member("p1", 100, 50)])
    assert isinstance(one, RolledUp) and one.value == Decimal(2) == dict(one.members)["p1"]


def test_a_zero_total_divisor_is_undefined_with_its_reason_not_a_refusal():
    got = run([member("p1", 100, 0), member("p2", 10, 0)])
    assert isinstance(got, RolledUp) and isinstance(got.value, rollup.Undefined)
    assert "acwp" in got.value.reason and got.working.endswith(f"= undefined ({got.value.reason})")
    assert all(isinstance(v, rollup.Undefined) for _, v in got.members)
    assert isinstance(run(two()), RolledUp) and not isinstance(run(two()).value, rollup.Undefined)  # control


def test_an_undefined_member_figure_is_kept_while_the_set_is_defined():
    got = run([member("p1", 100, 0), member("p2", 10, 100)])
    assert isinstance(got.value, Decimal) and got.value == Decimal(110) / 100
    assert isinstance(dict(got.members)["p1"], rollup.Undefined) and dict(got.members)["p2"] == Decimal("0.1")


# ---- the run-time rules, each with a control --------------------------------------------------------

def test_a_no_members_is_refused():
    refused(run([]), "empty")
    assert isinstance(run(two()), RolledUp)


def test_b_a_failed_member_refuses_the_set_naming_every_failure():
    got = refused(run(two() + [member("p3", 1, 1, failure="boom"), member("p4", 1, 1, failure="bang")]),
                  "member_failed")
    assert "p3: boom" in got.detail and "p4: bang" in got.detail and "p1" not in got.detail


def test_c_overlap_and_the_hierarchy_are_averages_rules():
    up = {"p2": frozenset({"p1"})}
    refused(run(two(), ancestors=up, class_has_hierarchy=True), "overlap")
    assert isinstance(run(two(), ancestors={"p2": frozenset({"p9"})}, class_has_hierarchy=True), RolledUp)
    refused(run(two(), class_has_hierarchy=True), "hierarchy")
    assert isinstance(run(two(), class_has_hierarchy=True, ancestors={}), RolledUp)


def test_a_member_listed_twice_is_refused_not_counted_twice():
    refused(run(two() + [member("p1", 100, 50)]), "dedupe")


def test_d_a_member_with_no_rows_is_refused_naming_it():
    got = refused(run(two() + [RollMember("p3", (), UNITS)]), "component_missing")
    assert "p3" in got.detail


@pytest.mark.parametrize("bad", [None, "absent"])
def test_d_a_missing_or_none_component_is_refused_not_read_as_zero(bad):
    row = {"bcwp": 10} if bad == "absent" else {"bcwp": 10, "acwp": None}
    got = refused(run(two() + [RollMember("p3", (row,), UNITS)]), "component_missing")
    assert "p3" in got.detail and "acwp" in got.detail
    assert isinstance(run(two() + [member("p3", 10, 0)]), RolledUp)    # control: a real zero is a figure


def test_e_members_that_disagree_on_a_components_unit_are_refused():
    got = refused(run([member("p1", 1, 1), member("p2", 1, 1, units={"bcwp": "EUR", "acwp": "EUR"})]), "unit")
    assert "bcwp" in got.detail
    assert isinstance(run([member("p1", 1, 1, units={"bcwp": "EUR", "acwp": "EUR"}),
                           member("p2", 1, 1, units={"bcwp": "EUR", "acwp": "EUR"})]), RolledUp)


def test_e_an_unresolved_contract_unit_is_refused():
    refused(run([member("p1", 1, 1, units={"bcwp": "contract", "acwp": "contract"})]), "unit")


def test_e_a_money_component_with_no_unit_is_refused_when_it_is_declared_money():
    refused(run([member("p1", 1, 1, units={"bcwp": None, "acwp": None})]), "unit_declared")
    assert isinstance(run([member("p1", 1, 1)]), RolledUp)


def test_e_components_of_unlike_currencies_are_refused_by_the_formula():
    got = refused(run([member("p1", 1, 1, units={"bcwp": "USD", "acwp": "EUR"})]), "unit_declared")
    assert "bcwp" in got.detail or "unlike" in got.detail or "computes" in got.detail


def test_e_a_dimensionless_component_is_refused_when_members_carry_a_unit():
    count = {"bcwp": None, "acwp": None}
    refused(roll_up_set([member("p1", 1, 1)], measure=CPI, component_units={"bcwp": None, "acwp": None}),
            "unit_declared")
    assert isinstance(roll_up_set([member("p1", 1, 1, units=count)], measure=CPI,
                                  component_units={"bcwp": None, "acwp": None}), RolledUp)


def test_e_a_money_result_resolves_contract_to_the_members_literal():
    shortfall = load_output_rows()["http://invincible-agent/mesh#FundingGapSet"].measures["shortfall"]
    m = Measure("Shortfall", "contract", (), shortfall.rolls_up)
    rows = ({"required": 1700, "committed": 1500},)
    ef = EngineFormula.from_plain(next(t for t in planning.ROLL_UP_FORMULAS if t[1] == "shortfall"))
    uri = "http://invincible-agent/mesh#FundingGapSet"
    got = roll_up_set([RollMember("a", rows, {"required": "EUR", "committed": "EUR"})], measure=m,
                      engine_formula=ef, output=uri, key="shortfall")
    assert isinstance(got, RolledUp) and got.unit == "EUR" and got.value == 200
    assert got.working == "max(0, required - committed) = max(0, 1700 - 1500) = 200"
    low = roll_up_set([RollMember("a", ({"required": 1200, "committed": 1500},), {"required": "EUR", "committed": "EUR"})],
                      measure=m, engine_formula=ef, output=uri, key="shortfall")
    assert low.value == 0 and low.working.endswith("= max(0, 1200 - 1500) = 0")


def test_e_a_declared_literal_result_must_match_the_formula():
    wrong = Measure("Cost performance index", "USD", (), CPI.rolls_up)
    refused(run_with(wrong), "unit_declared")


def run_with(measure):
    return roll_up_set(two(), measure=measure, component_units=DECLARED)
