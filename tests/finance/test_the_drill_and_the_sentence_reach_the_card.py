"""The drill keys and the suggested sentence reach the card: REAL producer envelopes, through the projector.

`limits`, `drill_unavailable`, `explanations` and `explanations_withheld` are envelope keys the finance
engine emits and the projector carried none of (2026-12-02, the architect's order via Chris). Each seal
feeds a real envelope to `_project_planning_archetype` and asserts the keys arrive unchanged; the control
in the same test is an envelope without the key, which projects with the key ABSENT (never None, never {}).

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_the_drill_and_the_sentence_reach_the_card.py
"""
from __future__ import annotations

import pytest

pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs  # noqa: E402
from tests.finance.test_a_ranked_driver_opens_to_its_rows import (  # noqa: E402,F401
    FN as FN_RANKED, answer as ranked_answer, served,
)
from tests.finance.test_a_series_point_and_a_walk_total_open_to_their_rows import (  # noqa: E402,F401
    FN_BS, FN_CMP, PROG_B, GOV, PMB, answer, aw, sw, vw,
)
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import world  # noqa: E402,F401
from tests.finance.test_fin_inputs_resolver import _clean_env  # noqa: E402,F401
from tests.planning.test_planning_archetypes_are_projected import _fns  # noqa: E402

KEYS = ("limits", "drill_unavailable", "explanations", "explanations_withheld")


def _project(archetype, env):
    raw = [{"persona": "PROGRAM_FINANCE_ANALYST", "expert_response": env}]
    return _fns()["_project_planning_archetype"](archetype, raw, "PROGRAM_FINANCE_ANALYST", None)


def _absent(component, keys):
    assert component is not None
    assert [k for k in keys if k in component] == [], "an absent key is silent: never None, never {}"


def test_the_ranking_carries_its_limits_and_its_suggested_sentence(served):
    env = ranked_answer(served, level="control_account", top_n=1000)
    assert env["limits"] == {"max_rows": asset_inputs.drill_max_rows()} and env["explanations"], env
    got = _project("CONTRIBUTION_RANKING", env)
    assert got is not None
    assert got["limits"] == env["limits"] and got["explanations"] == env["explanations"]
    assert got["rows"] == env["rows"]
    # the control: the same envelope without the keys projects with them absent
    bare = {k: v for k, v in env.items() if k not in KEYS}
    _absent(_project("CONTRIBUTION_RANKING", bare), KEYS)


def test_the_ranking_carries_withheld_sentences_when_the_engine_sends_them(served):
    env = ranked_answer(served, level="control_account", top_n=1000)
    withheld = [{"id": "x", "reason": "r"}]
    got = _project("CONTRIBUTION_RANKING", {**env, "explanations_withheld": withheld, "drill_unavailable": "as_of_unavailable"})
    assert got["explanations_withheld"] == withheld and got["drill_unavailable"] == "as_of_unavailable"
    _absent(_project("CONTRIBUTION_RANKING", {k: v for k, v in env.items() if k != "explanations_withheld"}),
            ("explanations_withheld",))


@pytest.mark.parametrize("archetype,fn,params", [
    ("MULTI_SERIES", FN_BS, {}),
    ("FLOW_DECOMPOSITION", FN_CMP, {"version_a": GOV, "version_b": PMB}),
])
def test_a_series_point_and_a_walk_total_carry_the_drill_keys(sw, archetype, fn, params):
    has = answer(sw, fn, PROG_B, **params)
    assert has["limits"] and "drill_unavailable" not in has, "the control: the engine sends limits, and no unavailability"
    sw.gate.as_of = None
    env = answer(sw, fn, PROG_B, **params)
    assert env["drill_unavailable"] == "as_of_unavailable"
    got = _project(archetype, env)
    assert got is not None
    assert got["limits"] == env["limits"] and got["drill_unavailable"] == "as_of_unavailable"
    _absent(_project(archetype, has), ("drill_unavailable",))                   # sent -> absent, silent
    assert _project(archetype, has)["limits"] == has["limits"]
    _absent(_project(archetype, {k: v for k, v in has.items() if k != "limits"}), ("limits",))


def test_a_waterfall_carries_the_drill_keys():
    env = {"rows": [{"label": "a"}], "walk": {"start": {}, "end": {}},
           "limits": {"max_rows": 5}, "drill_unavailable": "as_of_unavailable"}
    got = _project("WATERFALL", env)
    assert got["limits"] == env["limits"] and got["drill_unavailable"] == env["drill_unavailable"]
    _absent(_project("WATERFALL", {k: v for k, v in env.items() if k not in KEYS}), KEYS)
