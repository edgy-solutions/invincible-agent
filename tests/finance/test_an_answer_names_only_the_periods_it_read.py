"""An answer names only the periods it read (the architect's ruling on fin's audit, 2026-12-14).

Two findings, one rule:
  * an estimate at completion said it was "as of" the last period ASKED, or, with no window, the last period of
    the calendar (FY26-12), when nothing after FY26-06 was ever read;
  * a window reaching past the end of the data listed the later periods as used, and said nothing of them.
    A window starting before the data already said so (#800); one ending after it now says so too, and on both
    sides the periods with no data are left out of `window`, which is the list of periods used.

THE EXPECTED VALUES ARE TYPED HERE, worked out by hand from the notional program's table (facts FY26-01 to
FY26-06, see `test_to_date_counts_from_the_start.py`), and were written before the change.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_an_answer_names_only_the_periods_it_read.py
"""
from __future__ import annotations

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import seed  # noqa: E402
from iagent_pure.answer_account import account_entry, render_account  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import _two_programs, world  # noqa: E402,F401
from tests.finance.test_a_ranked_driver_opens_to_its_rows import serve, served  # noqa: E402,F401
from tests.finance.test_fin_inputs_resolver import _clean_env, declared, frame_of  # noqa: E402,F401
from tests.finance.test_to_date_counts_from_the_start import (  # noqa: E402,F401
    ALICE, ALL, METHOD, ONE, TestClient, ask, call, engine, ev_world, over_the_asset, over_the_seed,
)

pytestmark = pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")

LAST = ALL[-1]                                   # FY26-06, the last period with a fact
PAST = ["FY26-05", "FY26-06", "FY26-07", "FY26-08"]
EAC = ("fin_eac_calculation", "fin_eac_comparison")
#: every finance answer that states a window: the seven built-ins and the two declared rows
WINDOWED = ("fin_burn_rate", "fin_performance_indices", "fin_funding_status", "fin_variance_analysis",
            "fin_variance_drivers", "fin_eac_calculation", "fin_eac_comparison", "fin_tcpi", "fin_vac_cpi")
#: the funding status does not read a catalogued dataset, so it is asked over the seed only
FUNDING = "fin_funding_status"
BOTH = tuple(f for f in WINDOWED if f != FUNDING)


def _ok(answer):
    status, env = answer
    assert status == 200, env
    return env


@pytest.fixture
def seed_only(monkeypatch):
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    return over_the_seed


def _said(env):
    return render_account(account_entry({"sub_query": "q", "expert_response": env})).split("\n")[0]


def _used(env):
    (w,) = [c for c in account_entry({"sub_query": "q", "expert_response": env})["conditions"]
            if c["slot"] == "window" and c["code"] is None]
    return w["periods"]


# -- 1. "as of" is the last period read --------------------------------------------------------------------

@pytest.mark.parametrize("fn", EAC)
@pytest.mark.parametrize("window,as_of", [
    (None, LAST),                                # was FY26-12: the calendar's end, never read
    (PAST, LAST),                                # was FY26-08: asked, never read
    (["FY26-06", "FY26-07", "FY26-08"], LAST),
    (["FY26-03"], "FY26-03"),                    # a window inside the data is as asked
    (["FY26-02", "FY26-04"], "FY26-04"),
], ids=["none", "05-08", "06-08", "03", "02+04"])
def test_1_an_estimate_is_as_of_the_last_period_it_read(ask, fn, window, as_of):
    rows = _ok(ask(fn, window))["rows"]
    assert rows and {r["as_of_period"] for r in rows} == {as_of}


@pytest.mark.parametrize("fn", EAC)
def test_1_the_count_of_periods_read_agrees_with_as_of(ask, fn):
    rows = _ok(ask(fn, PAST))["rows"]
    assert {r["reported_periods"] for r in rows} == {6}    # FY26-01 to FY26-06, to date


# -- 2. a period after the data holds no data, and is not listed as used -----------------------------------

def _past_the_data(env):
    assert env["window"] == ["FY26-05", "FY26-06"]
    assert env["window_asked"] == PAST
    assert _said(env) == ("Periods asked: FY26-05, FY26-06, FY26-07, FY26-08; "
                          "nothing is reported for FY26-07, FY26-08.")
    assert _used(env) == ["FY26-05", "FY26-06"]


@pytest.mark.parametrize("fn", BOTH)
def test_2_a_window_past_the_data_says_the_later_periods_hold_nothing(ask, fn):
    _past_the_data(_ok(ask(fn, PAST)))


def test_2_the_funding_status_past_the_data_too(seed_only):
    _past_the_data(_ok(seed_only(FUNDING, PAST)))


def _inside_the_data(env):
    assert env["window"] == ["FY26-05", "FY26-06"]
    assert _said(env) == "Periods asked: FY26-05, FY26-06."


@pytest.mark.parametrize("fn", BOTH)
def test_2_a_window_inside_the_data_is_stated_as_asked(ask, fn):
    _inside_the_data(_ok(ask(fn, ["FY26-05", "FY26-06"])))


def test_2_the_funding_status_inside_the_data_too(seed_only):
    _inside_the_data(_ok(seed_only(FUNDING, ["FY26-05", "FY26-06"])))


@pytest.mark.parametrize("fn", ["fin_burn_rate", "fin_variance_analysis", "fin_tcpi"])
def test_2_a_window_before_the_data_lists_only_what_was_read_too(over_the_asset, fn):
    w = over_the_asset.world
    serve(w, _two_programs(frame_of(), w.contract).filter(pl.col("period").is_in(ALL[2:])))
    env = _ok(over_the_asset(fn, ALL[1:4]))
    assert env["window"] == ALL[2:4]
    assert _said(env) == "Periods asked: FY26-02, FY26-03, FY26-04; nothing is reported for FY26-02."


def test_2_a_window_wholly_past_the_data_is_refused_over_the_seed_too(seed_only):
    """Was 200 with `window: []`: an answer that read no period. The seed now refuses as the asset does
    (test_a_window_with_nothing_read_is_refused.py, the architect's order on #820, 2026-12-15)."""
    status, env = seed_only("fin_burn_rate", ["FY26-07", "FY26-08"])
    assert status == 422 and env["detail"]["not_in_model"] == (
        f"the seed holds no rows for program {seed.PROGRAM_ID!r} in this window"), env


def test_2_over_the_asset_a_window_wholly_past_the_data_is_refused(over_the_asset):
    """The asset is read by period, so a window holding none of its rows is refused, as before: nothing is
    answered, so no period is listed as used."""
    status, env = over_the_asset("fin_burn_rate", ["FY26-07", "FY26-08"])
    assert status == 422 and "no rows" in env["detail"]["not_in_model"], env


# -- 3. the count of a variance tree is of the periods read (ruled 2026-12-16) -----------------------------
# The world: facts FY26-01 to FY26-06 with FY26-03 taken out, over the seed and over the asset. The calendar
# runs to FY26-12, so a count of the calendar or of the window asked is never the count of what was read.

from tests.finance.test_a_month_with_no_data_is_named_not_used import GAP, gap  # noqa: E402,F401

READ = ["FY26-01", "FY26-02", "FY26-04", "FY26-05", "FY26-06"]
EXACT_PAST = ["FY26-02", GAP, "FY26-04", "FY26-07"]
DEEP = {"materiality": 0.001, "max_depth": 3}


def _counts(node):
    yield node["period_count"]
    for kid in node.get("contributors") or ():
        yield from _counts(kid)


def test_3_no_window_counts_the_periods_read_at_every_node(gap):
    from agent_fleet.finance_agent import main
    env = _ok(gap("fin_variance_analysis", None, **DEEP))
    assert env["window"] == READ
    assert len(env["window"]) < len(main.periods_in(None))      # not by accident: the calendar is longer
    counts = list(_counts(env["rows"][0]))
    assert len(counts) > 1, "no children over this world: the root alone is asserted"
    assert set(counts) == {len(env["window"])}


def test_3_a_phrase_over_a_gap_counts_the_periods_read(gap):
    env = _ok(gap("fin_variance_analysis", ["FY26"], **DEEP))
    assert env["window"] == READ
    assert set(_counts(env["rows"][0])) == {len(env["window"])}


def test_3_an_exact_window_past_the_data_and_over_the_gap_counts_two(gap):
    env = _ok(gap("fin_variance_analysis", EXACT_PAST, **DEEP))
    assert env["window"] == ["FY26-02", "FY26-04"]
    assert set(_counts(env["rows"][0])) == {2}


@pytest.mark.parametrize("fn", ["fin_variance_analysis", "fin_burn_rate"])
def test_3_no_window_equals_the_exact_window_of_the_periods_read(gap, fn):
    default = _ok(gap(fn, None))
    exact = _ok(gap(fn, list(default["window"])))
    assert default["rows"] == exact["rows"]          # `period_count` included


# -- 4. pin: the EAC's as-of and count over the gap ---------------------------------------------------------

@pytest.mark.parametrize("window,as_of,reported", [
    (None, "FY26-06", 5),
    (["FY26"], "FY26-06", 5),
    (EXACT_PAST, "FY26-06", 5),                      # asked through FY26-07: the last period WITH data is FY26-06
    (["FY26-02", GAP, "FY26-04"], "FY26-04", 3),     # to date from the first: FY26-01, 02, 04
], ids=["none", "phrase", "exact-past", "exact-inside"])
def test_4_pin_the_eac_is_as_of_the_last_period_with_data(gap, window, as_of, reported):
    for row in _ok(gap("fin_eac_calculation", window, method="CPI"))["rows"]:
        assert row["as_of_period"] == as_of and row["reported_periods"] == reported
        assert row["as_of_period"] != GAP


# -- 5. pin: a period with no data is named, not listed ---------------------------------------------------

def test_5_pin_an_exact_window_names_the_gap_and_the_trailing_period(gap):
    env = _ok(gap("fin_variance_analysis", EXACT_PAST))
    assert GAP in env["window_note"] and "FY26-07" in env["window_note"]
    assert GAP not in env["window"] and "FY26-07" not in env["window"]


def test_5_pin_a_phrase_resolves_no_further_than_the_last_reported_period(gap):
    env = _ok(gap("fin_variance_analysis", ["FY26"]))
    assert env["window"][-1] == "FY26-06"
    assert not any(p in env["window_note"] for p in ("FY26-07", "FY26-08", "FY26-12"))


def test_5_pin_a_half_past_the_cut_off_is_refused(gap):
    status, env = gap("fin_variance_analysis", ["FY26-H2"])
    assert status == 422 and env["detail"]["window_refused"] == "window_after_cutoff", env


# -- 6. a to-date answer states where the span it read ENDS, as it states where it starts ----------------

def _span(env):
    return env.get("to_date_from"), env.get("to_date_through")


def test_6_a_to_date_answer_ends_where_its_figure_read_not_where_the_window_asked(ask):
    env = _ok(ask("fin_eac_calculation", ["FY26-02", "FY26-03", "FY26-04", "FY26-07"]))
    # The figure to date is counted up to FY26-07, the window's last period. FY26-07 holds no data, so the last
    # period it read is FY26-06: the span ends there, where the estimate is as of, and not at FY26-07.
    assert _span(env) == ("FY26-01", "FY26-06")
    assert env["to_date_through"] == env["rows"][0]["as_of_period"]


def test_6_an_exact_window_inside_the_data_over_a_gap_ends_at_its_last_period(gap):
    env = _ok(gap("fin_eac_calculation", ["FY26-02", GAP, "FY26-04"], method="CPI"))
    assert _span(env) == ("FY26-01", "FY26-04")
    assert env["to_date_through"] == env["rows"][0]["as_of_period"]


def test_6_a_phrase_ends_at_the_last_period_reported(ask):
    assert _span(_ok(ask("fin_burn_rate", ["FY26"]))) == ("FY26-01", "FY26-06")


def test_6_a_measure_not_to_date_states_neither(ask):
    env = _ok(ask("fin_variance_analysis", ["FY26-05", "FY26-06"]))
    assert "to_date_from" not in env and "to_date_through" not in env


def test_6_the_person_reads_both_ends():
    env = {"window_source": "asked", "window": ["FY26-05", "FY26-06"], "window_asked": ["FY26-05", "FY26-06"],
           "to_date_from": "FY26-01", "to_date_through": "FY26-06"}
    said = render_account(account_entry({"sub_query": "q", "expert_response": env}))
    assert "Figures to date count from FY26-01 through FY26-06." in said.split("\n")


def test_6_an_envelope_with_only_the_start_says_the_old_line():
    env = {"window_source": "asked", "window": ["FY26-05", "FY26-06"], "window_asked": ["FY26-05", "FY26-06"],
           "to_date_from": "FY26-01"}
    said = render_account(account_entry({"sub_query": "q", "expert_response": env}))
    assert "Figures to date count from FY26-01." in said.split("\n")
    assert "through" not in said


def test_6_a_window_past_the_data_ends_at_the_last_period_with_data(ask):
    env = _ok(ask("fin_eac_calculation", PAST))
    assert _span(env) == ("FY26-01", "FY26-06")
    assert env["to_date_through"] == env["rows"][0]["as_of_period"]


def _with_an_empty_window(ask, fn):
    """`(program, answer)`: `fn` asked with `"window": []`. The list is sent as it is, because `ask` drops an
    empty window as none."""
    world = getattr(ask, "world", None)
    program = seed.PROGRAM_ID if world is None else ONE
    params = {"program_id": program, **METHOD.get(fn, {}), "window": []}
    if world is not None:
        return program, call(world, ALICE, fn, params)
    with TestClient(engine.app) as c:
        r = c.post(f"/measure/{fn}", json={"params": params, "user_email": ALICE})
    return program, (r.status_code, r.json())


def _refused_as_reading_nothing(answer, where, program):
    status, env = answer
    assert status == 422 and env["detail"] == {
        "not_in_model": f"the {where} holds no rows for program {program!r} in this window"}, env


@pytest.mark.parametrize("fn", BOTH)
def test_6_an_empty_window_is_refused_over_the_seed_as_over_the_asset(ask, fn):
    """Over the seed this was a 200, computed over every period as if no window had been asked, while the asset
    refused it. An empty window names no period, so it reads none, and it is refused on every path in the same
    words (the architect's Q7 of 2026-12-22, under the 2026-12-16 ruling of #828)."""
    program, answer = _with_an_empty_window(ask, fn)
    _refused_as_reading_nothing(answer, "seed" if getattr(ask, "world", None) is None else "asset", program)


def test_6_the_funding_status_refuses_an_empty_window_too(seed_only):
    program, answer = _with_an_empty_window(seed_only, FUNDING)
    _refused_as_reading_nothing(answer, "seed", program)


@pytest.mark.parametrize("fn", ["fin_tcpi", "fin_vac_cpi"])
def test_6_a_declared_row_over_a_split_window_past_the_data_ends_at_the_last_period_with_data(ask, fn):
    # The window's last period, FY26-08, holds no data, so the span ends at FY26-06 where the read stopped. It
    # does not end at FY26-02, the last period the window shows that holds data.
    env = _ok(ask(fn, ["FY26-02", "FY26-08"]))
    assert _span(env) == ("FY26-01", LAST)
