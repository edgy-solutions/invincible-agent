"""The periods an answer STATES are the periods its figures SUM, over an asset whose rows run past its status period.

A verb called with no window sums every period in the data. The contract's status column says how far the data is
reported, and a phrase ("last quarter") is read against it; it decides no default figure, so a default states every
period summed and says when they run past the status period. Through the real route and the real asset read; the
oracle is the served frame, filtered to the periods the answer states.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_the_stated_window_is_the_one_summed.py
"""
from __future__ import annotations

import json
import re
from decimal import Decimal

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import period_phrases  # noqa: E402
from tests.finance import test_group_by_state_rows as gb  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, ONE, world,
)
from tests.finance.test_a_ranked_driver_opens_to_its_rows import call, exact, serve, served, walk  # noqa: E402,F401
from tests.finance.test_fin_inputs_resolver import _clean_env  # noqa: E402,F401  (autouse)
from tests.finance.test_group_by_state_rows import build  # noqa: E402,F401

pytestmark = pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")

ALL = [f"FY26-0{i}" for i in range(1, 7)]
THROUGH = ALL[:4]          # the status period is FY26-04: past a quarter's end, short of the data's
LAST_QUARTER = ALL[:3]
AMOUNTS = ("bcws", "bcwp", "acwp")
# the one window verb kept on the seed reads no asset (its row declares `source: seed`)
OVER_THE_ASSET = sorted(engine.WINDOW_VERBS - {"fin_funding_status"})
ev_only = pytest.mark.parametrize("world", ["ev_fixture"], indirect=True)  # Program B names no status column


def ask(w, fn, window=None, **extra):
    params = {"program_id": ONE, **({"method": "CPI"} if fn == "fin_eac_calculation" else {}), **extra}
    return call(w, ALICE, fn, {**params, **({"window": window} if window else {})})


def with_status(w, status):
    assert w.contract.status_column and sorted(w.frame["period"].unique()) == ALL
    serve(w, w.frame.with_columns(pl.lit(status).alias(w.contract.status_column)))
    return w


def assert_the_figures_are_those_periods(w, fn, env):
    """Every amount the answer carries is the served rows' over the periods it states, and no others."""
    held = w.one.filter(pl.col("period").is_in(env["window"]))
    rows = env["rows"]
    if "period" in rows[0]:         # one row a period
        assert [r["period"] for r in rows] == env["window"], fn
        answered = [(r, held.filter(pl.col("period") == r["period"])) for r in rows]
    else:                           # one figure for the whole window; the drivers' rows add up to it
        answered = [(r, held) for r in (rows if fn != "fin_variance_drivers" else
                                        [{c: sum(r[c] for r in rows) for c in AMOUNTS}])]
    names = {"acwp": "burn", "bcws": "planned"} if fn == "fin_burn_rate" else {c: c for c in AMOUNTS}
    assert answered, fn
    for row, frame in answered:
        assert {c: float(row[said]) for c, said in names.items()} == {c: frame[c].sum() for c in names}, fn


@ev_only
@pytest.mark.parametrize("fn", OVER_THE_ASSET)
def test_1_no_window_states_every_period_it_sums_and_that_they_run_past_the_status_period(served, fn):
    w = with_status(served, "FY26-04")
    extra = {"top_n": 1000} if fn == "fin_variance_drivers" else {}
    status, env = ask(w, fn, **extra)
    assert status == 200, env
    assert (env["window"], env["window_source"]) == (ALL, "default")
    assert_the_figures_are_those_periods(w, fn, env)
    assert env["window_note"] == ("no period was asked: every period in the data, FY26-01 to FY26-06, including those "
                                  "after its reporting period, FY26-04")


@ev_only
def test_1_nothing_is_after_a_status_period_that_is_the_last_one_in_the_data(served):
    _, env = ask(with_status(served, "FY26-06"), "fin_burn_rate")
    assert env["window_note"] == "no period was asked: every reported period, FY26-01 to FY26-06"


@ev_only
@pytest.mark.parametrize("phrase,periods", [("last quarter", LAST_QUARTER), ("year to date", THROUGH)])
@pytest.mark.parametrize("fn", OVER_THE_ASSET)
def test_2_a_phrase_is_read_against_the_status_period_and_its_periods_are_the_ones_summed(served, fn, phrase, periods):
    w = with_status(served, "FY26-04")
    extra = {"top_n": 1000} if fn == "fin_variance_drivers" else {}
    status, env = ask(w, fn, [phrase], **extra)
    assert status == 200, env
    assert (env["window"], env["window_source"], env["window_asked"]) == (periods, "asked", [phrase])
    assert_the_figures_are_those_periods(w, fn, env)


@ev_only
@pytest.mark.parametrize("fn", OVER_THE_ASSET)
def test_3_a_status_period_the_calendar_does_not_hold_refuses_a_phrase_and_no_other_question(served, fn):
    strip = lambda env: [{k: v for k, v in r.items() if k != "drill"} for r in env["rows"]]  # noqa: E731
    _, plain = ask(served, fn)
    w = with_status(served, "NOT-A-PERIOD")
    status, env = ask(w, fn)
    assert status == 200, env
    assert strip(env) == strip(plain) and env["window"] == plain["window"] == ALL
    assert env["window_note"] == "no period was asked: every reported period, FY26-01 to FY26-06"
    status, body = ask(w, fn, ["last quarter"])
    assert status == 422 and body["detail"]["window_refused"] == "window_cutoff_ambiguous"
    assert "NOT-A-PERIOD" in body["detail"]["message"]


def test_3_two_status_periods_refuse_a_phrase():
    """The contract check refuses such rows first (the scope determines the column), so the rule is held here."""
    cal = period_phrases.labels_only_calendar(ALL)
    with pytest.raises(period_phrases.WindowRefused) as exc:
        engine._through_cutoff(ALL, {"FY26-03", "FY26-04"}, cal)
    assert exc.value.code == "window_cutoff_ambiguous" and "FY26-03, FY26-04" in exc.value.message
    assert engine._through_cutoff(ALL, {"FY26-04"}, cal) == THROUGH
    assert engine._through_cutoff(ALL, set(), cal) == ALL


@ev_only
def test_4_a_drill_opens_to_the_rows_of_the_stated_periods(served):
    w = with_status(served, "FY26-04")
    for window, periods in ((None, ALL), (["last quarter"], LAST_QUARTER), (LAST_QUARTER, LAST_QUARTER)):
        status, env = ask(w, "fin_variance_drivers", window, top_n=1000)
        assert status == 200 and env["window"] == periods
        items = [r for r in env["rows"] if r["node_kind"] == "item"]
        assert items
        for row in items:
            rows, total = walk(w, row["drill"], limit=50)
            assert sorted({r["period"] for r in rows}) == periods and total == row["row_count"]
            assert {c: exact(rows, c) for c in AMOUNTS} == {c: Decimal(row[f"{c}_exact"]) for c in AMOUNTS}


def test_5_a_grouped_answer_states_the_periods_the_ungrouped_one_does(build, monkeypatch):  # noqa: F811
    fn, shipped = "fin_performance_indices", gb.frame
    monkeypatch.setattr(gb, "frame", lambda variant="prog": shipped(variant).with_columns(
        pl.lit("FY26-04").alias("status_period")))
    post = build()
    for asked, periods in ((None, ALL), (["last quarter"], LAST_QUARTER), (["year to date"], THROUGH)):
        window = {"window": asked} if asked else {}
        one, many = post(window, fn=fn), post({**window, "group_by": ["region"]}, fn=fn)
        assert (one[0], many[0]) == (200, 200), (one[1], many[1])
        stated = {k: one[1][k] for k in one[1] if k.startswith("window")}
        assert stated["window"] == periods
        assert {k: many[1][k] for k in many[1] if k.startswith("window")} == stated
        groups = gb.split(many[1]["rows"])
        assert len(groups) == 2 and all([r["period"] for r in rows] == periods for rows in groups.values())
        # `shift` alternates by period: no group holds them all, and the statement is still every period summed
        status, by_shift = post({**window, "group_by": ["shift"]}, fn=fn)
        assert status == 200 and by_shift["window"] == periods
        assert sorted(r["period"] for r in by_shift["rows"]) == periods


def said(env):
    """The answer without what names the request: the words asked, its address, and the ticket each read is given."""
    answer = {k: v for k, v in env.items() if not k.startswith("window_") and k != "artifact_id"}
    return json.loads(re.sub(r"ticket: tkt-\d+", "ticket: ", json.dumps(answer)))


@ev_only
@pytest.mark.parametrize("phrase,status,periods", [("last quarter", "FY26-04", LAST_QUARTER),
                                                   ("last 2 quarters", "FY26-07", ALL)])
@pytest.mark.parametrize("fn,level", [(fn, None) for fn in OVER_THE_ASSET if fn != "fin_variance_drivers"] + [
    ("fin_variance_drivers", "control_account"), ("fin_variance_drivers", "work_package")])
def test_6_a_phrase_and_the_periods_it_names_are_one_answer(served, fn, level, phrase, status, periods):
    """Rows, counts and drills. The data runs past the periods, and one account has no row in them: the labels
    never list it."""
    w, one_more = served, "FY26-07"
    frame = pl.concat([w.frame, w.frame.filter(pl.col("period") == ALL[-1]).with_columns(
        pl.lit(one_more).alias("period"))])
    gone = w.one["control_account"][0]
    frame = frame.filter(~((pl.col("control_account") == gone) & pl.col("period").is_in(periods)))
    serve(w, frame.with_columns(pl.lit(status).alias(w.contract.status_column)))
    assert {gone} == set(w.one["control_account"]) - set(w.one.filter(pl.col("period").is_in(periods))["control_account"])
    extra = {"top_n": 1000, "level": level} if level else {}
    asked, labels = (ask(w, fn, window, **extra) for window in ([phrase], periods))
    assert (asked[0], labels[0]) == (200, 200), (asked[1], labels[1])
    assert asked[1]["window"] == periods and asked[1]["window_asked"] == [phrase]
    assert labels[1]["rows"] and said(asked[1]) == said(labels[1])


def test_6_a_group_with_no_row_in_the_periods_is_in_neither_answer(build, monkeypatch):  # noqa: F811
    fn, shipped = "fin_performance_indices", gb.frame
    monkeypatch.setattr(gb, "frame", lambda variant="prog": shipped(variant).filter(
        ~((pl.col("region") == "west") & pl.col("period").is_in(LAST_QUARTER))).with_columns(
        pl.lit("FY26-04").alias("status_period")))
    post = build()
    phrase, labels = (post({"window": window, "group_by": ["region"]}, fn=fn)
                      for window in (["last quarter"], LAST_QUARTER))
    assert (phrase[0], labels[0]) == (200, 200), (phrase[1], labels[1])
    assert list(gb.split(labels[1]["rows"])) == [(("region", "east"),)]
    assert said(phrase[1]) == said(labels[1])


@ev_only
@pytest.mark.parametrize("periods", [LAST_QUARTER, [ALL[-1]]])
def test_7_a_state_narrowed_to_periods_is_the_one_read_over_them(served, periods):
    """Every collection, the frame and the budget. An account with no row in the periods is in neither: no verb
    here shows that account, so the answers alone would not say if it stayed."""
    w, read = served, engine.asset_inputs
    gone = w.one["control_account"][0]
    frame = w.one.filter(~((pl.col("control_account") == gone) & pl.col("period").is_in(periods)))
    whole = read.state_from_rows(frame, ONE, w.contract)
    labels = read.state_from_rows(frame, ONE, w.contract, periods=periods)
    narrowed = read.state_in_periods(whole, w.contract, periods)
    assert gone in {c.ca_id for c in whole.control_accounts} - {c.ca_id for c in labels.control_accounts}
    assert {k: getattr(narrowed, k) for k in read.CARRIED} == {k: getattr(labels, k) for k in read.CARRIED}
    assert narrowed.frame.equals(labels.frame)
    assert read.state_in_periods(whole, w.contract, ["FY27-01"]) is None


@ev_only
@pytest.mark.parametrize("fn", OVER_THE_ASSET)
def test_8_a_phrase_for_a_month_with_no_rows_is_the_labels_refusal(served, fn):
    """The status period can be later than the last period with data."""
    w = with_status(served, "FY26-08")
    phrase, label = ask(w, fn, ["last month"]), ask(w, fn, ["FY26-08"])
    assert phrase[0] == label[0] == 422 and phrase[1]["detail"] == label[1]["detail"]


def test_8_a_grouped_phrase_for_a_month_with_no_rows_is_the_labels_refusal(build, monkeypatch):  # noqa: F811
    shipped = gb.frame
    monkeypatch.setattr(gb, "frame", lambda variant="prog": shipped(variant).with_columns(
        pl.lit("FY26-08").alias("status_period")))
    post = build()
    phrase, label = (post({"window": x, "group_by": ["region"]}, fn="fin_performance_indices")
                     for x in (["last month"], ["FY26-08"]))
    assert phrase[0] == label[0] == 422 and phrase[1]["detail"] == label[1]["detail"]
