"""`sum`, `rank` and `top_n` at run time, with hand-computed expected values (R-136, R-143 to R-146)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from agent_fleet.utils.output_rows import Measure
from agent_fleet.utils.reducers import (NO_MEMBER_IDENTITY, Member, Ranked, Refused, Summed, TopN, load_reducers,
                                         rank, sum_members, top_n)

COST = Measure("Cost", "USD", ("program_id", "period"))
MONEY = Measure("Cost", "contract", ("program_id",))
INDEX = Measure("Index", None)


def usd(*pairs, unit="USD"):
    return [Member(iri, value, unit) for iri, value in pairs]


# ---- sum --------------------------------------------------------------------------------------------

def test_a_tenth_and_two_tenths_sum_to_exactly_three_tenths():
    got = sum_members(usd(("a", 0.1), ("b", 0.2)), measure=COST, dimension="program_id")
    assert isinstance(got, Summed)
    assert got.value == Decimal("0.3") and got.unit == "USD"
    assert (got.count_before, got.count_after) == (2, 2)
    assert got.members == (("a", Decimal("0.1")), ("b", Decimal("0.2")))
    assert got.label == "Total Cost over 2 members"


def test_the_total_is_additive_over_the_measures_other_names():
    got = sum_members(usd(("a", 1)), measure=COST, dimension="program_id")
    assert got.additive_over == ("period",)
    other = sum_members(usd(("a", 1)), measure=COST, dimension="period")
    assert other.additive_over == ("program_id",)


def test_the_same_member_twice_with_the_same_figure_counts_once():
    got = sum_members(usd(("a", 5), ("a", 5), ("b", 7)), measure=COST, dimension="program_id")
    assert got.value == Decimal("12") and (got.count_before, got.count_after) == (3, 2)


@pytest.mark.parametrize("members, rule", [
    ([Member("a", 1, "USD"), Member("b", None, "USD")], "member_failed"),
    ([Member("a", 1, "USD"), Member("b", 2, "EUR")], "unit"),
    ([Member("a", 1, "contract"), Member("b", 2, "contract")], "unit"),
    ([Member("a", 1, "USD"), Member("a", 2, "USD")], "dedupe"),
    ([Member("a", 1, "USD"), Member("", 2, "USD")], NO_MEMBER_IDENTITY),
    ([], "empty"),
    ([Member("a", 1, "EUR")], "unit_declared"),
])
def test_a_set_the_sum_cannot_stand_behind_is_refused_whole(members, rule):
    control = sum_members(usd(("a", 1), ("b", 2)), measure=COST, dimension="program_id")
    assert isinstance(control, Summed)
    got = sum_members(members, measure=COST, dimension="program_id")
    assert isinstance(got, Refused) and got.rule == rule


def test_a_nameless_row_is_named_by_its_index_before_dedupe_merges_it():
    got = sum_members([Member("a", 1, "USD"), Member("", 1, "USD"), Member("", 1, "USD")], measure=COST,
                      dimension="program_id")
    assert got.rule == NO_MEMBER_IDENTITY and "row 1" in got.detail and "row 2" in got.detail


def test_an_unread_hierarchy_and_a_nested_pair_are_refused():
    members = usd(("p", 1), ("c", 2))
    assert sum_members(members, measure=COST, dimension="program_id",
                       class_has_hierarchy=True).rule == "hierarchy"
    nested = sum_members(members, measure=COST, dimension="program_id", class_has_hierarchy=True,
                         ancestors={"c": frozenset({"p"}), "p": frozenset()})
    assert isinstance(nested, Refused) and nested.rule == "overlap"
    flat = sum_members(members, measure=COST, dimension="program_id", class_has_hierarchy=True,
                       ancestors={"c": frozenset(), "p": frozenset()})
    assert isinstance(flat, Summed) and flat.value == Decimal("3")


def test_a_money_measure_sums_in_the_one_currency_the_members_carry():
    got = sum_members(usd(("a", 1), ("b", 2), unit="EUR"), measure=MONEY, dimension="program_id")
    assert isinstance(got, Summed) and got.unit == "EUR"
    assert sum_members([Member("a", 1, None)], measure=MONEY, dimension="program_id").rule == "unit_declared"


# ---- rank -------------------------------------------------------------------------------------------

def test_each_direction_orders_the_members():
    members = usd(("a", 30), ("b", -5), ("c", 12))
    high = rank(members, measure=COST, direction="descending")
    assert isinstance(high, Ranked)
    assert [(e.position, e.iri, e.value) for e in high.entries] == [
        (1, "a", Decimal("30")), (2, "c", Decimal("12")), (3, "b", Decimal("-5"))]
    assert high.label == "Cost, highest first"
    low = rank(members, measure=COST, direction="ascending")
    assert [e.iri for e in low.entries] == ["b", "c", "a"] and low.label == "Cost, lowest first"
    assert all(e.unit == "USD" for e in low.entries)


@pytest.mark.parametrize("direction, rule", [(None, "no_direction"), ("", "no_direction"),
                                             ("worst", "bad_direction"), ("best", "bad_direction"),
                                             ("up", "bad_direction")])
def test_a_rank_names_its_direction_and_there_is_no_default(direction, rule):
    got = rank(usd(("a", 1), ("b", 2)), measure=COST, direction=direction)
    assert isinstance(got, Refused) and got.rule == rule


def test_a_tie_shares_a_position_and_the_order_is_the_same_reversed():
    members = usd(("c", 10), ("a", 20), ("b", 20), ("d", 5))
    forward = rank(members, measure=COST, direction="descending")
    backward = rank(list(reversed(members)), measure=COST, direction="descending")
    assert [(e.position, e.iri) for e in forward.entries] == [(1, "a"), (1, "b"), (3, "c"), (4, "d")]
    assert forward.entries == backward.entries


def test_a_member_with_no_figure_is_listed_apart_and_never_zero():
    members = usd(("a", 4), ("b", -1)) + [Member("c", None, "USD", "undefined: no actuals yet"),
                                            Member("d", None, "USD")]
    got = rank(members, measure=COST, direction="ascending")
    assert [e.iri for e in got.entries] == ["b", "a"]
    assert got.without_figure == (("c", "no actuals yet"), ("d", "has no figure"))
    assert got.count_after == 4
    assert got.label == "Cost, lowest first; 2 of 4 have no figure and are not ranked"
    one = rank(usd(("a", 1)) + [Member("c", None, "USD")], measure=COST, direction="descending")
    assert one.label == "Cost, highest first; 1 of 2 has no figure and is not ranked"


def test_a_set_with_no_figure_at_all_is_refused():
    got = rank([Member("a", None, None, "undefined: x"), Member("b", None, None)], measure=COST,
               direction="descending")
    assert isinstance(got, Refused) and got.rule == "no_figures" and "a" in got.detail and "b" in got.detail


def test_a_failed_member_refuses_the_set_naming_every_one():
    members = usd(("a", 1)) + [Member("b", 2, "USD", "denied"), Member("c", 3, "USD", "timed out")]
    got = rank(members, measure=COST, direction="descending")
    assert got.rule == "member_failed" and "b: denied" in got.detail and "c: timed out" in got.detail


def test_a_nameless_row_is_refused_not_dropped():
    got = rank([Member("a", 1, "USD"), Member("", 99, "USD"), Member("", 5, "USD")], measure=COST,
               direction="descending")
    assert got.rule == NO_MEMBER_IDENTITY and "row 1" in got.detail and "row 2" in got.detail


def test_rank_refuses_empty_dedupe_and_mixed_units():
    assert rank([], measure=COST, direction="descending").rule == "empty"
    assert rank(usd(("a", 1)) + usd(("a", 2)), measure=COST, direction="descending").rule == "dedupe"
    assert rank([Member("a", 1, "USD"), Member("b", 2, "EUR")], measure=COST, direction="descending").rule == "unit"
    assert rank([Member("a", 1, "EUR")], measure=COST, direction="descending").rule == "unit_declared"


def test_a_ranking_has_no_unit_and_no_total():
    got = rank(usd(("a", 1)), measure=COST, direction="descending")
    assert not hasattr(got, "unit") and not hasattr(got, "value") and not hasattr(got, "total")


# ---- top_n ------------------------------------------------------------------------------------------

def five():
    return usd(("a", 50), ("b", 40), ("c", 30), ("d", 20), ("e", 10))


def test_a_top_n_request_with_no_direction_is_refused_first():
    got = top_n(five(), measure=COST, direction=None, n=3, max_n=None)
    assert isinstance(got, Refused) and got.rule == "no_direction"


def test_a_nameless_row_is_refused_by_top_n_not_dropped():
    got = top_n(five() + [Member("", 999, "USD")], measure=COST, direction="descending", n=3, max_n=10)
    assert isinstance(got, Refused) and got.rule == NO_MEMBER_IDENTITY


def test_an_n_above_max_n_is_refused_never_cut_down():
    got = top_n(five(), measure=COST, direction="descending", n=11, max_n=10)
    assert isinstance(got, Refused) and got.rule == "over_max_n" and "11" in got.detail and "10" in got.detail


def test_an_n_equal_to_max_n_is_answered():
    got = top_n(five(), measure=COST, direction="descending", n=4, max_n=4)
    assert isinstance(got, TopN) and [e.iri for e in got.entries] == ["a", "b", "c", "d"]
    assert got.label == "4 of 5 by Cost, highest first"


def test_no_max_n_is_refused():
    assert top_n(five(), measure=COST, direction="descending", n=3, max_n=None).rule == "no_max_n"


def test_an_n_larger_than_the_set_shows_them_all_and_says_so():
    got = top_n(five(), measure=COST, direction="descending", n=10, max_n=10)
    assert len(got.entries) == 5 and got.n == 10 and got.tied_beyond == 0
    assert got.label == "5 of 5 by Cost, highest first"


@pytest.mark.parametrize("n", [0, -1, True, "3", 2.0, None])
def test_an_n_that_is_not_a_positive_integer_is_refused(n):
    got = top_n(five(), measure=COST, direction="descending", n=n, max_n=10)
    assert isinstance(got, Refused) and got.rule == "bad_n"


def test_a_tie_at_the_cut_is_stated():
    members = usd(("a", 9), ("b", 7), ("c", 7), ("d", 7), ("e", 1))
    got = top_n(members, measure=COST, direction="descending", n=2, max_n=10)
    assert [(e.position, e.iri) for e in got.entries] == [(1, "a"), (2, "b")]
    assert got.tied_beyond == 2
    assert got.label == "2 of 5 by Cost, highest first; 2 not shown have the same value as the last"
    one = top_n(usd(("a", 9), ("b", 7), ("c", 3)), measure=COST, direction="descending", n=2, max_n=10)
    assert one.tied_beyond == 0 and ";" not in one.label
    single = top_n(usd(("a", 9), ("b", 7), ("c", 7), ("d", 1)), measure=COST, direction="descending", n=2, max_n=10)
    assert single.tied_beyond == 1 and "1 not shown has the same value as the last" in single.label


def test_a_negative_value_comes_first_when_ascending():
    members = usd(("a", 3), ("b", -8), ("c", 0), ("d", -2))
    got = top_n(members, measure=COST, direction="ascending", n=2, max_n=10)
    assert [(e.iri, e.value) for e in got.entries] == [("b", Decimal("-8")), ("d", Decimal("-2"))]
    assert got.label == "2 of 4 by Cost, lowest first"


def test_the_label_counts_the_members_left_out_and_those_with_no_figure():
    members = usd(("a", 5), ("b", 4), ("c", 3)) + [Member("d", None, "USD", "undefined: zero base")]
    got = top_n(members, measure=COST, direction="descending", n=2, max_n=10)
    assert got.ranked == 3 and got.count_after == 4
    assert got.without_figure == (("d", "zero base"),)
    assert got.label == "2 of 4 by Cost, highest first; 1 of 4 has no figure and is not ranked"


def test_a_failed_refusal_from_rank_is_returned_as_it_is():
    got = top_n([Member("a", 1, "USD", "denied")], measure=COST, direction="descending", n=1, max_n=10)
    assert got.rule == "member_failed"


# ---- the rows ---------------------------------------------------------------------------------------

def test_the_three_new_rows_are_declared_with_the_words_they_use():
    rows = load_reducers()
    assert rows["sum"].result_additive_over == "measure_minus_dimension" and rows["sum"].result_unit == "measure"
    for name, applies in (("rank", "measure_declared"), ("top_n", "max_n_declared")):
        assert (rows[name].operands, rows[name].applies_when, rows[name].result_unit,
                rows[name].result_additive_over) == ("one_figure_per_member", applies, "none", [])
