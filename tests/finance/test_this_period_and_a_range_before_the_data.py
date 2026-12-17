"""`this period`, `last N periods`, and a range that starts before the data does (Chris, 2026-12-12).

"Last quarter" is the most recent complete quarter. A range that starts before the data does is answered for
the part that exists, with a sentence saying so, and is not refused. The expected values below are worked out
by hand from the sample calendar (FY26-01 to FY26-12) and were written before the change.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_this_period_and_a_range_before_the_data.py
"""
from __future__ import annotations

import dataclasses

import polars as pl
import pytest

from iagent_pure.answer_account import account_entry, render_account
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import _two_programs, world  # noqa: F401
from tests.finance.test_a_ranked_driver_opens_to_its_rows import serve, served  # noqa: F401
from tests.finance.test_fin_inputs_resolver import _clean_env, declared, frame_of  # noqa: F401
from tests.finance.test_period_phrases import CAL, SETTINGS, _refused, _res
from tests.finance.test_to_date_counts_from_the_start import ev_world, over_the_asset, over_the_seed  # noqa: F401

ALL = [f"FY26-0{i}" for i in range(1, 7)]
LATE_START = ALL[1:]                  # the data starts in the second month of the first quarter
BEFORE_02 = "; nothing is reported before FY26-02"


@pytest.mark.parametrize("phrase,periods,note", [
    ("this period", ["FY26-06"], "this period = FY26-06"),
    ("last period", ["FY26-06"], "last period = FY26-06"),
    ("last 2 periods", ["FY26-05", "FY26-06"], "last 2 periods = FY26-05 to FY26-06"),
    ("last 3 periods", ["FY26-04", "FY26-05", "FY26-06"], "last 3 periods = FY26-04 to FY26-06"),
    ("last 5 periods", ALL[1:], "last 5 periods = FY26-02 to FY26-06"),
    ("last 6 periods", ALL, "last 6 periods = FY26-01 to FY26-06"),
    ("last 12 periods", ALL,
     "last 12 periods = 6 of the 12 periods asked: FY26-01 to FY26-06; nothing is reported before FY26-01"),
    ("this month", ["FY26-06"], "this month = FY26-06"),
])
def test_1_a_period_phrase_is_read_against_the_reporting_period(phrase, periods, note):
    r = _res([phrase])
    assert (r.periods, r.source, r.asked, r.note) == (periods, "asked", [phrase], note)


def test_1_the_period_before_this_one_when_last_means_before_the_current():
    before = dataclasses.replace(SETTINGS, last_means="before_current")
    assert _res(["last period"], settings=before).periods == ["FY26-05"]
    assert _res(["last 3 periods"], settings=before).periods == ["FY26-03", "FY26-04", "FY26-05"]


def test_1_the_shipped_file_holds_the_two_decisions_and_every_count_to_a_year():
    assert (SETTINGS.last_means, SETTINGS.before_first_reported) == ("most_recent_complete", "partial")
    for n in range(2, 13):
        assert SETTINGS.phrases[f"last {n} periods"].n == n


def test_1_last_quarter_is_the_last_complete_one_in_a_part_reported_quarter():
    reported = list(CAL.labels[:8])           # two months into the third quarter
    assert _res(["last quarter"], reported=reported).periods == ["FY26-04", "FY26-05", "FY26-06"]


@pytest.mark.parametrize("asked,note", [
    (["last 2 quarters"], "last 2 quarters = FY26-Q1 to FY26-Q2: FY26-02 to FY26-06" + BEFORE_02),
    (["last 4 quarters"], "last 4 quarters = 2 of the 4 quarters asked: FY26-Q1 to FY26-Q2" + BEFORE_02),
    (["last 12 periods"], "last 12 periods = 5 of the 12 periods asked: FY26-02 to FY26-06" + BEFORE_02),
    (["FY26-H1"], "FY26-H1: FY26-02 to FY26-06" + BEFORE_02),
    (["this half"], "this half = FY26-H1: FY26-02 to FY26-06" + BEFORE_02),
    (["year to date"], "FY26 so far: FY26-02 to FY26-06 (reported through FY26-06)" + BEFORE_02),
    (["FY26-Q1", "FY26-H1"], "FY26-Q1: FY26-02 to FY26-03; FY26-H1: FY26-02 to FY26-06" + BEFORE_02),
])
def test_2_a_range_that_starts_before_the_data_is_answered_in_part_and_says_so(asked, note):
    r = _res(asked, reported=LATE_START)
    assert r.periods == LATE_START and r.note == note


@pytest.mark.parametrize("asked", [["last quarter"], ["last 5 periods"], ["FY26-Q2"], ["to date"], ["this period"]])
def test_2_a_range_the_data_covers_says_nothing_of_the_start(asked):
    assert "nothing is reported" not in _res(asked, reported=LATE_START).note


def test_2_a_range_wholly_before_the_data_is_refused():
    _refused(["FY26-Q1"], "window_before_first_reported", reported=ALL[3:])
    strict = dataclasses.replace(SETTINGS, before_first_reported="refuse")
    assert "nothing is reported before FY26-02" in _refused(
        ["last 2 quarters"], "window_before_first_reported", reported=LATE_START, settings=strict)


def _said(env):
    return render_account(account_entry({"sub_query": "q", "expert_response": env})).split("\n")[0]


def test_3_the_person_reads_it(monkeypatch):
    from agent_fleet.finance_agent import main as engine
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    status, env = over_the_seed("fin_burn_rate", ["last 12 periods"])
    assert status == 200 and env["window"] == ALL and [r["period"] for r in env["rows"]] == ALL
    assert _said(env) == ("Last 12 periods = 6 of the 12 periods asked: FY26-01 to FY26-06; "
                          "nothing is reported before FY26-01.")


@pytest.mark.parametrize("fn", ["fin_burn_rate", "fin_variance_analysis", "fin_tcpi"])
def test_3_exact_labels_that_start_before_the_data_say_so_too(over_the_asset, fn):
    w = over_the_asset.world
    serve(w, _two_programs(frame_of(), w.contract).filter(pl.col("period").is_in(ALL[2:])))
    status, env = over_the_asset(fn, ALL[1:4])
    assert status == 200, env
    assert {r["period"] for r in env["rows"] if "period" in r} <= set(ALL[2:4])
    assert _said(env) == "Periods asked: FY26-02, FY26-03, FY26-04; nothing is reported for FY26-02."
    status, env = over_the_asset(fn, ALL[2:4])
    assert status == 200 and _said(env) == "Periods asked: FY26-03, FY26-04."


def test_4_the_window_slot_offers_the_period_phrases():
    from agent_fleet.finance_agent.slots import slots_for, with_live_vocabularies
    slots = with_live_vocabularies(slots_for("fin_burn_rate"), periods=ALL, calendar=CAL)
    (w,) = [s for s in slots if s["name"] == "window"]
    assert {"this period", "last period", "last 3 periods", "last 12 periods"} <= set(w["values"])
    assert w["value_labels"]["last period"] == "last period (most recent complete period)"
