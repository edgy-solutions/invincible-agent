"""A window asked for in which the program has no data at all is refused, over the seed as over the asset; and a
seed fact with a measure missing is named at boot, never a TypeError (the architect's order on #820, 2026-12-15:
"the seed's TypeError on a missing measure, and the seed refusing a window that falls wholly in a gap, go
together in your follow-up PR").

#820 named a month inside the reported span that holds no data, and left it out of the periods used. A window
made only of such months read nothing. The asset refused it at its read (422, `not_in_model`, "the asset holds
no rows for program ... in this window"), but the seed answered 200 with `window: []` and no rows: an answer
that says it read no period. Now the seed gives the asset's refusal, in the same words, with "seed" in place of
"asset".

The seed is not read by period, so it can't tell a window wholly IN a gap from one wholly BEFORE or AFTER the
data: in each case the window holds no period with data. One rule covers all three, so a window wholly past the
data is refused over the seed too. #813 had pinned 200 with `window: []` there, and that test now expects this
refusal (test_an_answer_names_only_the_periods_it_read.py).

THE EXPECTED VALUES ARE TYPED HERE and were written before the change.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_a_window_with_nothing_read_is_refused.py
"""
from __future__ import annotations

import dataclasses

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import seed  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import ONE, _two_programs, world  # noqa: E402,F401
from tests.finance.test_a_ranked_driver_opens_to_its_rows import serve, served  # noqa: E402,F401
from tests.finance.test_a_month_with_no_data_is_named_not_used import BOTH, GAP, gap  # noqa: E402,F401
from tests.finance.test_fin_inputs_resolver import _clean_env, declared, frame_of  # noqa: E402,F401
from tests.finance.test_to_date_counts_from_the_start import (  # noqa: E402,F401
    ALL, ask, engine, ev_world, over_the_asset, over_the_seed,
)

pytestmark = pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")


def _refused(answer, where):
    status, env = answer
    assert status == 422, env
    message = env["detail"]["not_in_model"]
    assert message.startswith(f"the {where} holds no rows for program ") and message.endswith(" in this window"), message
    return message


# -- 1. a window wholly in the gap: refused over both, in the same words --------------------------------------
#: the program each source is asked about: the seed's own, and the first of the dataset's two
PROGRAM = {"seed": seed.PROGRAM_ID, "asset": ONE}


@pytest.mark.parametrize("fn", BOTH)
def test_1_a_window_wholly_in_the_gap_is_refused_in_the_same_words(gap, request, fn):
    where = request.node.callspec.params["gap"]
    message = _refused(gap(fn, [GAP]), where)
    assert message == f"the {where} holds no rows for program {PROGRAM[where]!r} in this window"


# -- 2. a window with one period of data still answers, as #820 left it --------------------------------------

@pytest.mark.parametrize("fn", BOTH)
def test_2_a_window_with_one_period_of_data_answers(gap, fn):
    status, env = gap(fn, [GAP, "FY26-04"])
    assert status == 200, env
    assert env["window"] == ["FY26-04"]


# -- 3. the seed past the data: the same rule ---------------------------------------------------------------

@pytest.mark.parametrize("fn", ["fin_burn_rate", "fin_variance_analysis", "fin_tcpi"])
def test_3_over_the_seed_a_window_wholly_past_the_data_is_refused(declared, monkeypatch, fn):
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    _refused(over_the_seed(fn, ["FY26-07", "FY26-08"]), "seed")


def test_3_no_window_still_answers_over_the_seed(declared, monkeypatch):
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    status, env = over_the_seed("fin_burn_rate")
    assert status == 200, env
    assert env["window"] == ALL[:6]


# -- 3b. nothing resolved: a program with no reported period, asked with no window, answers as it did ----------
#: Measured 2026-12-16 before this test was written: over a seed with no fact, each answers 200 with no window
#: stated. The refusal has nothing to read here (`_resolve_window` gives None), and must not stand in the way.

@pytest.mark.parametrize("fn", ["fin_burn_rate", "fin_tcpi"])  # the single-state call site; the declared one
def test_3_a_program_with_no_reported_period_and_no_window_answers_as_before(declared, monkeypatch, fn):
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    monkeypatch.setattr(engine.STATE, "facts", [])
    status, env = over_the_seed(fn)
    assert status == 200, env
    assert env.get("window") is None and env["rows"] == []


# -- 4. a seed fact with a measure missing is named, never a TypeError ---------------------------------------

@pytest.mark.parametrize("measure", ["bcws", "bcwp", "acwp"])
def test_4_a_missing_seed_measure_is_named(measure):
    state = seed.build_seed()
    first = state.facts[0]
    state.facts[0] = dataclasses.replace(first, **{measure: None})
    problems = seed.check_consistency(state)
    assert f"{first.wp_id} {first.period} {measure} is missing - a period fact carries all three measures" in problems


def test_4_the_seed_as_shipped_has_no_problem():
    assert seed.check_consistency(seed.build_seed()) == []
