"""`average` at run time: its eight refusal rules, each with a control that passes (item 4b)."""
from __future__ import annotations

from decimal import Decimal, localcontext

from agent_fleet.utils import rollup
from agent_fleet.utils.output_rows import Measure
from agent_fleet.utils.reducers import Averaged, Member, Refused, average

EAC = Measure("Estimate at completion", "contract", ("program_id",))
EAC_USD = Measure("Estimate at completion", "USD", ("program_id",))


def three(unit="USD"):
    return [Member("p1", 100, unit), Member("p2", 200, unit), Member("p3", 450.5, unit)]


def test_three_programs_average_to_the_exact_decimal():
    got = average(three(), measure=EAC)
    with localcontext() as ctx:
        ctx.prec = 34
        want = (rollup.to_decimal(100) + rollup.to_decimal(200) + rollup.to_decimal(450.5)) / 3
    assert isinstance(got, Averaged)
    assert got.value == want and str(got.value).startswith("250.1666")
    assert got.additive_over == ()
    assert got.unit == "USD"
    assert got.count_before == got.count_after == 3
    assert got.members == (("p1", Decimal("100")), ("p2", Decimal("200")), ("p3", Decimal("450.5")))
    assert got.label == "Average Estimate at completion over 3 members"


def test_the_declared_unit_is_the_only_unit_accepted():
    assert isinstance(average(three("USD"), measure=EAC_USD), Averaged)
    got = average(three("EUR"), measure=EAC_USD)
    assert isinstance(got, Refused) and got.rule == "unit_declared"


def test_a_money_measure_refuses_members_that_carry_no_unit():
    """`contract` accepts any ONE literal, never none: a money average must say what currency it is in."""
    assert isinstance(average(three("EUR"), measure=EAC), Averaged)  # the control: one literal
    got = average(three(None), measure=EAC)
    assert isinstance(got, Refused) and got.rule == "unit_declared"


def test_a_dimensionless_measure_refuses_members_that_carry_a_unit():
    count = Measure("Count", None, ("program_id",))
    assert isinstance(average(three(None), measure=count), Averaged)  # the control: no unit on either side
    got = average(three("USD"), measure=count)
    assert isinstance(got, Refused) and got.rule == "unit_declared"


def test_dedupe_refuses_one_iri_with_two_figures():
    clash = three() + [Member("p1", 999, "USD")]
    got = average(clash, measure=EAC)
    assert isinstance(got, Refused) and got.rule == "dedupe" and "p1" in got.detail
    assert isinstance(average(three() + [Member("p1", 100, "USD")], measure=EAC), Averaged)  # control


def test_an_exact_duplicate_is_counted_once():
    got = average(three() + [Member("p2", 200, "USD")], measure=EAC)
    assert isinstance(got, Averaged) and (got.count_before, got.count_after) == (4, 3)
    assert got.value == Decimal("250.1666666666666666666666666666667") and len(got.members) == 3  # 750.5 / 3, not / 4


def test_empty_is_refused():
    got = average([], measure=EAC)
    assert isinstance(got, Refused) and got.rule == "empty"
    assert isinstance(average(three()[:1], measure=EAC), Averaged)


def test_a_failed_member_refuses_the_set_and_every_one_is_named():
    ms = three() + [Member("p4", None, "USD", failure="refused: no grant"),
                    Member("p5", 5, "USD", failure="failed: timeout")]
    got = average(ms, measure=EAC)
    assert isinstance(got, Refused) and got.rule == "member_failed"
    assert "p4: refused: no grant" in got.detail and "p5: failed: timeout" in got.detail
    assert "p1" not in got.detail
    assert isinstance(average(three(), measure=EAC), Averaged)


def test_a_member_with_no_figure_is_refused():
    got = average(three() + [Member("p4", None, "USD")], measure=EAC)
    assert isinstance(got, Refused) and got.rule == "member_failed" and "p4" in got.detail


def test_undefined_is_never_zero():
    ms = three() + [Member("p4", None, "USD", failure="undefined: a divisor is zero")]
    got = average(ms, measure=EAC)
    assert isinstance(got, Refused) and got.rule == "member_failed" and "a divisor is zero" in got.detail


def test_mixed_units_are_refused_and_never_converted():
    ms = [Member("p1", 1, "USD"), Member("p2", 1000, "kUSD")]
    got = average(ms, measure=EAC)
    assert isinstance(got, Refused) and got.rule == "unit" and "USD" in got.detail and "kUSD" in got.detail
    assert isinstance(average([Member("p1", 1, "USD"), Member("p2", 2, "USD")], measure=EAC), Averaged)
    assert average([Member("p1", 1, "USD"), Member("p2", 2, None)], measure=EAC).rule == "unit"  # None only equals None


def test_the_word_contract_is_not_a_literal():
    got = average(three("contract"), measure=EAC)
    assert isinstance(got, Refused) and got.rule == "unit"
    assert isinstance(average(three("USD"), measure=EAC), Averaged)


def test_a_hierarchy_class_with_no_readable_hierarchy_is_refused():
    got = average(three(), measure=EAC, class_has_hierarchy=True)
    assert isinstance(got, Refused) and got.rule == "hierarchy"
    assert isinstance(average(three(), measure=EAC, class_has_hierarchy=True, ancestors={}), Averaged)


def test_an_ancestor_in_the_set_is_refused_naming_descendant_then_ancestor():
    up = {"p2": frozenset({"p1"}), "p3": frozenset({"p9"})}
    got = average(three(), measure=EAC, ancestors=up, class_has_hierarchy=True)
    assert isinstance(got, Refused) and got.rule == "overlap"
    assert "p2" in got.detail and got.detail.index("p2") < got.detail.index("p1")
    ok = {"p2": frozenset({"p8"}), "p3": frozenset({"p9"})}
    assert isinstance(average(three(), measure=EAC, ancestors=ok, class_has_hierarchy=True), Averaged)


def test_each_value_is_converted_once(monkeypatch):
    calls = []
    real = rollup.to_decimal
    monkeypatch.setattr(rollup, "to_decimal", lambda x: calls.append(x) or real(x))
    assert isinstance(average(three() + [Member("p1", 100, "USD")], measure=EAC), Averaged)
    assert calls == [100, 200, 450.5]
