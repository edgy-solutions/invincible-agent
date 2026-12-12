"""`unsummarised` retired: every finance verb now leads with a figure, not with a pointer.

The brief's `_headline` reads `headline` / `summary` / `value` / `verdict` from a payload and
falls back to **`"reported (see artifact)"`** — a sentence that tells a reader the figure exists
and not what it is.

── THE CENSUS, WHICH WAS FIVE AND NOT TWO ───────────────────────────────────────────────────
Two verbs were reported as falling back. Measured against every verb the engine declares:

    fin_variance_analysis      FELL BACK   (reported)
    fin_funding_status         FELL BACK   (reported)
    fin_eac_calculation        FELL BACK   (not reported)
    fin_eac_comparison         FELL BACK   (not reported)
    fin_variance_drivers       FELL BACK   (not reported)

**The brief renders all of them**, so fixing the two named would have left it still saying
"reported (see artifact)" three times. A filed defect is a sample.

── THE SCOPE RULE THESE LIVE UNDER ──────────────────────────────────────────────────────────
A verdict is a **MECHANICAL restatement of the data against a declared reference** — arithmetic
a reader could redo from the chart. It says nothing about whether the figure is ACCEPTABLE,
which is a programmatic judgement this engine has no standing to make and no inputs for.

"CPI below 1.0" is a restatement. "CPI is concerning" is not.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agent_fleet.finance_agent import lookups, measures as m
from agent_fleet.finance_agent import main as fmain
from agent_fleet.finance_agent.main import app
from agent_fleet.finance_agent.seed import build_seed

STATE = build_seed()
PARAMS = {"program_id": "NP-MERIDIAN"}
EXTRA = {"fin_eac_calculation": {"method": "CPI"}}


@pytest.fixture(scope="module")
def client():
    with pytest.MonkeyPatch.context() as mp, TestClient(app) as c:
        mp.setattr(fmain, "can_view_program", lambda program, caller_id, **kw: True)
        yield c


def _payload(client, fn):
    return client.post(f"/measure/{fn}",
                       json={"params": {**PARAMS, **EXTRA.get(fn, {})},
                             "user_email": "alice@example.com"}).json()


#: The two built-in lookups answer a list, no amount and no verdict (ruled 2026-11-25), are asset-only,
#: and are no source of the brief; a "figure" is not a thing they lead with. Their own tests carry them.
_LOOKUPS = lookups.LOOKUP_FNS | {"fin_drill_rows"}  # a page of rows beside the lookups: no figure, no verdict


@pytest.mark.parametrize("fn", sorted(set(m.OUTPUT_URI) - _LOOKUPS))
def test_EVERY_verb_leads_with_a_figure_and_not_with_a_pointer(client, fn):
    """DERIVED FROM `OUTPUT_URI`, so a tenth verb is covered by the commit that adds it.

    Listing the verbs here would reproduce the defect this seal exists to close — two were
    reported and five were falling back.
    """
    from agent_fleet.graph_host.graphs.fin_program_brief import _headline

    headline = _headline(_payload(client, fn))
    assert headline != "reported (see artifact)", (
        f"{fn} leads the brief with a pointer; add a VERDICT entry"
    )
    assert headline.strip(), f"{fn} produced an empty headline, which renders as a blank line"


@pytest.mark.parametrize("fn", sorted(m.VERDICT))
def test_a_verdict_is_ABSENT_when_there_is_nothing_to_say(fn):
    """Silence is the honest state. A card with no caption reads correctly; one saying
    "0 lines short" has spent a line to say nothing.

    Checked by handing each verdict an EMPTY row set — the one input every one of them must
    survive, and the one a live call never produces.
    """
    assert m.VERDICT[fn]([]) is None, f"{fn} invented a verdict from no rows"


@pytest.mark.parametrize("fn", sorted(m.VERDICT))
def test_no_verdict_makes_a_JUDGEMENT_about_acceptability(fn):
    """THE SCOPE RULE, checked as far as a string check honestly can.

    ⚠ WHAT THIS CANNOT DO: tell a restatement from a judgement in general. It matches a word
    list, and a judgement phrased without those words passes. It is a floor — the cheap half of
    a rule whose real enforcement is review — and it is written down as such rather than left
    to imply more coverage than it has.
    """
    verdict = m.VERDICT[fn](_rows_for(fn))
    if verdict is None:
        return
    banned = ("concerning", "acceptable", "unacceptable", "poor", "good", "bad",
              "healthy", "unhealthy", "risk", "alarming", "should", "must")
    hit = [w for w in banned if w in verdict.lower()]
    assert not hit, (
        f"{fn} verdict {verdict!r} contains {hit}, which reads as a judgement about whether "
        f"the figure is acceptable — a call the finance group makes, not this engine"
    )


def _rows_for(fn):
    if fn == "fin_eac_calculation":
        return m.fin_eac_calculation(STATE, program_id="NP-MERIDIAN", method="CPI")
    return getattr(m, fn)(STATE, program_id="NP-MERIDIAN")


def test_the_EAC_verdict_NAMES_the_method_and_does_not_fall_back_to_the_word_forecast():
    """⛔ THE ARM THAT MAKES THE ROW-KEY RENAME OBSERVABLE (ruling 5, 2026-09-26).

    `_verdict_eac` reads the method off the row **with a silent default** —
    `row.get("method_label", "forecast")`. Every other arm in this module was already green
    against the *unrenamed* key, and would have stayed green: the fallback returns `"forecast"`,
    which is non-None, carries no banned judgement word, and leads with a figure. So the rename
    at `measures.py:805` could have been landed while this verdict quietly stopped naming CPI,
    and **nothing in the suite would have said so**.

    That makes this the arm, not the comment beside the read. It asserts the verdict names the
    method the row actually carries — derived from the row, never typed — and asserts the
    fallback word is ABSENT, because the fallback is the exact failure mode.

    THE MUTANT IT IS OWED, RUN 2026-09-26. Reverting `measures.py`'s read to
    `row.get("method", "forecast")` reds it, on the FIRST assertion, with the verdict measured as

        'forecast: 2,152,381 USD above budget'

    — a grammatical, judgement-free, figure-leading sentence that names no method. That string is
    the whole argument for this arm existing: nothing else in the suite can tell it from the
    right answer.

    WHICH HALF CATCHES WHAT, since assertions short-circuit and only the first one reported.
    `label in verdict` catches the read drifting off the key. `"forecast:" not in verdict` is NOT
    redundant to it: it catches the caption gaining the fallback word while still interpolating
    the label (`f"forecast: {row.get('method_label')}…"`), which the first half would pass. The
    mutant above was killed by the first half; the second is unexercised by it and is kept on
    that stated distinction rather than on habit.
    """
    rows = _rows_for("fin_eac_calculation")
    rows = rows["rows"] if isinstance(rows, dict) else rows
    label = rows[0]["method_label"]
    assert label, "the row carries no method label; the assertion below would be vacuous"

    verdict = m.VERDICT["fin_eac_calculation"](rows)
    assert verdict is not None, (
        "the EAC verdict is absent on seed data, so this arm cannot see whether it names the "
        "method — the forecast does not land on the budget here, which is its only honest None")
    assert label in verdict, (
        f"the EAC verdict {verdict!r} does not name the method {label!r} the row carries. The "
        f"figure without its method is the ambiguity `mesh:ForecastMeasure` exists to refuse, "
        f"and the likely cause is the row key and this read having drifted apart")
    assert "forecast:" not in verdict, (
        f"the EAC verdict {verdict!r} led with the FALLBACK word, which means `_verdict_eac`'s "
        f"`.get` missed the row's key entirely and defaulted. The verdict is still a valid "
        f"sentence, which is exactly why this needs its own assertion")


def test_the_spread_verdict_reads_the_EXACT_column_and_not_the_float_edge():
    """THE SPREAD IS THE FINDING (R-001), and it is the subtraction the money ruling names.

    Reading `eac` here would make the exact column decorative — carried, then unused by the one
    calculation that needed it. Asserted by recomputing from the exact columns.
    """
    from decimal import Decimal

    rows = m.fin_eac_comparison(STATE, program_id="NP-MERIDIAN")
    exact = [Decimal(r["eac_exact"]) for r in rows if r.get("eac_exact") is not None]
    assert len(exact) >= 2, "fewer than two methods answered; the spread cannot discriminate"
    assert f"{float(max(exact) - min(exact)):,.0f}" in m._verdict_eac_spread(rows)


def test_the_spread_verdict_is_ABSENT_when_only_ONE_method_answered():
    """A spread over one figure is zero BY CONSTRUCTION and reads as agreement between methods
    rather than as the absence of a comparison — the two states a reader must not confuse."""
    one = [{"eac_exact": "100.00", "value_unit": "USD"}]
    assert m._verdict_eac_spread(one) is None


def test_the_drivers_verdict_reads_the_RANKING_rather_than_re_sorting():
    """The rows arrive ranked. A second ordering here could disagree with the one the card
    draws, and a caption naming a different row than the chart's first is worse than none."""
    rows = m.fin_variance_drivers(STATE, program_id="NP-MERIDIAN")
    assert rows[0].get("rank") == 1
    assert str(rows[0]["entity_name"]) in m.VERDICT["fin_variance_drivers"](rows)


def test_EVERY_declared_verb_leads_with_a_figure_and_not_with_a_pointer(monkeypatch):
    """The overlay-declared verbs (sample overlay) are verbs too: the brief reads their verdict by
    the same `_headline`, and a declared row without one would lead with the pointer."""
    from pathlib import Path

    from agent_fleet.graph_host.graphs.fin_program_brief import _headline

    sample = Path(__file__).resolve().parents[2] / "policy" / "overlays" / "sample" / "measure_verbs"
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(sample))
    from agent_fleet.finance_agent import measure_verbs

    declared = fmain._load_declared()
    assert declared
    # A dataset row answers only a bearer holding the asset grant, so it is served, and its headline
    # asserted, in its own test (test_variance_decomposition_* and test_a_dataset_series_row_*:
    # the brief leads with its verdict). Named here, so a new dataset row is a red until a test serves it.
    dataset = {fn for fn, r in declared.items() if r.kind == measure_verbs.KIND_DATASET}
    # The variance-candidates row is served in tests/finance/test_a_program_declares_its_variance_selection.py.
    assert dataset == {"fin_flow_acwp", "fin_flow_eac_variance", "fin_flow_cost_variance",
                       "fin_ev_cumulative", "fin_eac_trend", "fin_variance_candidates",
                       # served in tests/finance/test_every_flow_function_has_a_sample.py:
                       "fin_flow_acwp_for_period", "fin_flow_version_amount",
                       "fin_flow_version_difference", "fin_waterfall_cost_variance"}, dataset
    monkeypatch.setattr(fmain, "DECLARED", declared)
    monkeypatch.setattr(fmain, "can_view_program", lambda program, caller_id, **kw: True)
    with TestClient(app) as c:
        for fn in sorted(set(declared) - dataset):
            headline = _headline(_payload(c, fn))
            assert headline != "reported (see artifact)", f"{fn} leads the brief with a pointer"
            assert headline.strip(), fn
