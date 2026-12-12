"""PLANNING OFF: NO PLANNING CALL, AND THE PLAN IS THE QUESTION AS ASKED (Lane 1's order for
0.4.98, scope agreed with 74 on 2026-12-05).

`IAGENT_ROUTING_SKIP_PLAN` switches off the supervisor's `/plan` call (Engine O's DecomposeQuery
model call). While it is on, the plan is ONE task whose `sub_query` is the person's whole question,
byte-equal. Unset is off, which is today's behaviour.

  a  off (unset, empty, or a plain "off" word): `/plan` is called once, with the person's token,
     and its tasks are what fan out. This is the control for b.
  b  on: nothing is posted, no token is redeemed for a plan, and exactly one task fans out whose
     `sub_query` is the question verbatim; the HUD's roster and concepts are empty.
  c  a plan the gateway already built wins over the switch, as it does today.
  d  a value that is not on or off warns and is off: `/plan` is called.
  e  the chart default is off: values.yaml declares the switch commented out, and no template sets
     it. values-sandbox.yaml is the one values file that turns it on (Chris, 2026-12-12).
"""
from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

import httpx
import pytest
import yaml
from dagster import AssetMaterialization, DynamicOutput

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
_CLIENT = _ROOT / "baml_shared" / "baml_client"
if str(_CLIENT) not in sys.path:
    sys.path.insert(0, str(_CLIENT))

from src.iagent.defs import dynamic_supervisor as ds  # noqa: E402

FLAG = "IAGENT_ROUTING_SKIP_PLAN"
#: Odd spacing, punctuation and case on purpose: any rewording, trimming or completion shows.
QUESTION = "  which control accounts drive the variance on NP-MERIDIAN,  and how fast is its burn?? "
PLANNER_PLAN = {
    "tasks": [
        {"target_persona": "FINANCE", "sub_query": "which control accounts drive the variance"},
        {"target_persona": "FINANCE", "sub_query": "how fast is the burn"},
    ],
    "extracted_concepts": ["NP-MERIDIAN"],
}


class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


class _Ctx:
    run_id = "run-1"
    log = _Log()

    def log_event(self, ev):
        pass

    def add_output_metadata(self, *a, **k):
        pass


@pytest.fixture
def run(monkeypatch):
    """Runs `create_task_plan`; returns what it posted, which token legs it redeemed, the
    fanned-out tasks and the roster materialization's metadata."""
    seen: dict = {"posts": [], "tokens": []}

    def post(url, json=None, **_k):
        seen["posts"].append((url, json))
        return httpx.Response(200, json=PLANNER_PLAN, request=httpx.Request("POST", url))

    def token(context, who, leg):
        seen["tokens"].append(leg)
        return ""

    monkeypatch.setattr(ds.requests, "post", post)
    monkeypatch.setattr(ds, "_caller_token_for", token)

    def go(**cfg_kw):
        cfg = ds.SupervisorQueryConfig(user_query=QUESTION, thread_id="th",
                                       entitled_domains=["FINANCE"], **cfg_kw)
        outs = list(ds.create_task_plan.compute_fn.decorated_fn(_Ctx(), cfg))
        seen["tasks"] = [o.value for o in outs if isinstance(o, DynamicOutput)]
        mats = [o for o in outs if isinstance(o, AssetMaterialization)]
        assert len(mats) == 1, outs
        seen["roster"] = {k: v.value for k, v in mats[0].metadata.items()}
        return seen

    return go


def _plan_posts(seen):
    return [body for url, body in seen["posts"] if url == f"{ds.ONTOLOGY_SVC_URL}/plan"]


# -- a: off, the control ----------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, "", "0", "off", "false", "no"])
def test_a_off_the_planner_is_asked_and_its_tasks_fan_out(run, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)
    seen = run()
    assert _plan_posts(seen) == [{"query": QUESTION}]
    assert seen["tokens"] == ["plan"]
    assert seen["tasks"] == PLANNER_PLAN["tasks"]
    assert seen["roster"] == {"personas": '["FINANCE", "FINANCE"]',
                              "extracted_concepts": '["NP-MERIDIAN"]'}


# -- b: on ------------------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["1", "true", "yes", "on", " ON "])
def test_b_on_nothing_is_posted_and_one_task_is_the_question_verbatim(run, monkeypatch, value):
    monkeypatch.setenv(FLAG, value)
    seen = run()
    assert seen["posts"] == []
    assert seen["tokens"] == []
    assert seen["tasks"] == [{"target_persona": "", "sub_query": QUESTION}]
    assert seen["roster"] == {"personas": "[]", "extracted_concepts": "[]"}


def test_b_on_the_legacy_domain_does_not_bring_the_planner_back(run, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    seen = run(domain="FINANCE")
    assert seen["posts"] == [] and seen["tasks"] == [{"target_persona": "", "sub_query": QUESTION}]


# -- c: a plan the gateway built ---------------------------------------------------------------

@pytest.mark.parametrize("value", ["1", None])
def test_c_a_prebuilt_plan_wins_over_the_switch(run, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)
    prebuilt = '{"tasks": [{"target_persona": "SAFETY", "sub_query": "q"}], "extracted_concepts": []}'
    seen = run(task_plan_json=prebuilt)
    assert seen["posts"] == []
    assert seen["tasks"] == [{"target_persona": "SAFETY", "sub_query": "q"}]


# -- d: an unknown value ------------------------------------------------------------------------

def test_d_an_unknown_value_warns_and_is_off(run, monkeypatch, caplog):
    monkeypatch.setenv(FLAG, "maybe")
    with caplog.at_level(logging.WARNING):
        seen = run()
    assert _plan_posts(seen) == [{"query": QUESTION}]
    assert f"{FLAG}='maybe' is not 1/true/yes/on; it is OFF" in caplog.text


# -- e: the chart -------------------------------------------------------------------------------

def test_e_only_the_sandbox_values_turn_the_switch_on():
    chart = _ROOT / "helm" / "invincible-agent"
    declared = re.compile(rf"^\s*#\s*{FLAG}:", re.M)
    set_ = re.compile(rf"^\s*{FLAG}\s*:", re.M)
    assert declared.search((chart / "values.yaml").read_text(encoding="utf-8"))
    files = sorted(chart.glob("values*.yaml")) + sorted((chart / "templates").glob("*"))
    assert files, chart
    setting = [p.name for p in files if set_.search(p.read_text(encoding="utf-8"))]
    assert setting == ["values-sandbox.yaml"], setting
    sandbox = yaml.safe_load((chart / "values-sandbox.yaml").read_text(encoding="utf-8"))
    # The string "1", under the block the supervisor's shared config map is rendered from.
    assert sandbox["agentFleet"]["env"].get(FLAG) == "1"


def test_e_control_the_pattern_finds_a_set_switch():
    assert re.search(rf"^\s*{FLAG}\s*:", f'    {FLAG}: "1"\n', re.M)
    assert not re.search(rf"^\s*{FLAG}\s*:", f'    # {FLAG}: "1"\n', re.M)
