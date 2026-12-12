"""Seal: planning's relative-period cases D05-D10 survive the two-branch FillVerbSlots rule 5.

`FillVerbSlots` rule 5 in baml_shared/baml_src/contracts.baml has two branches: a finance
branch (taken when the slot spec carries "last quarter") that PICKS a phrase, and an else
branch that is master's anchor text, unchanged, which is what planning renders. This file
seals that planning still gets master's text, so the ruled cases D05-D10
(docs/measurements/slot-fill-accuracy-v1.md, ~line 241) cannot be removed by accident.

  A) the ruled expectations are the literal table below (battery JSON `phrasing`/`expect`);
  B) the three recorded runs' `got` equals those expectations resolved against FY26-Q4;
  C) the prompt that planning's real window spec renders carries master's rule-5 block
     verbatim and none of the finance branch's text;
  D) control: a spec carrying "last quarter" renders the finance branch and NOT the anchor
     text, so the absence assertions in C could fail.

This test makes NO model call and opens NO network connection: the render builds the HTTP
body only, in a subprocess (tests/conftest.py stubs baml_client in sys.modules, so the real
client is imported out of process).
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
MEAS = REPO / "docs" / "measurements"
ANCHOR_LABEL = "FY26-Q4"

# Part A: the ruling's table (slot-fill-accuracy-v1.md ~L241). ANCHOR is symbolic.
RULED = {
    "D05": ("what does spend look like this quarter", {"window": ["ANCHOR"]}),
    "D06": ("show me spend over the last two quarters", {"window": ["ANCHOR-1", "ANCHOR"]}),
    "D07": ("which sites exceed the threshold this quarter", {"window": ["ANCHOR"]}),
    "D08": ("what does spend look like next quarter", {"window": ["ANCHOR+1"]}),
    "D09": ("what does spend look like recently", {}),
    "D10": ("what does spend look like soon", {}),
}
FILES = [
    "slot-fill-battery-anchor-run1.json",
    "slot-fill-battery-anchor-run2.json",
    "slot-fill-battery-anchor-falsification.json",
]

# Master's FillVerbSlots rule 5, as rendered (dedented 4, TODAY IS: FY26-Q4); copied from
# `git show origin/master:baml_shared/baml_src/contracts.baml`.
MASTER_RULE5 = (
    "5. WHEN THE SPEAKER NAMES A PERIOD RELATIVE TO NOW, resolve it against the\n"
    "   anchor. TODAY IS: FY26-Q4\n"
    "\n"
    "   \"this quarter\" is the anchor period. \"last quarter\" / \"the previous\n"
    "   quarter\" is the one before it. \"next quarter\" is the one after. \"the last\n"
    "   two quarters\" is the previous one AND the anchor, in chronological order,\n"
    "   because a person asking that wants the period they are in.\n"
    "\n"
    "   THE ANCHOR GIVES YOU A NOW. IT DOES NOT GIVE YOU A HOW LONG. \"recently\",\n"
    "   \"soon\", \"lately\", \"in a while\" name no span \u2014 one quarter, two, six\n"
    "   months, all arguable and none of them said. LEAVE THE PARAMETER OUT for\n"
    "   those. Filling one is an invention with a plausible shape, which is worse\n"
    "   than leaving it empty because the answer looks scoped and is not.\n"
    "\n"
    "   If the anchor line above is empty or says unknown, treat every relative\n"
    "   period as unresolvable and leave it out."
)

# The finance branch of rule 5, as rendered: the ruled text of 2026-12-11, word for word. A heading alone let the
# off-list paragraph be deleted and the example reversed, so the whole rule is held, as MASTER_RULE5 holds planning's.
FINANCE_RULE5 = (
    "5. A PERIOD THE SPEAKER NAMES RELATIVE TO NOW IS PICKED, NEVER WORKED OUT.\n"
    "   You cannot see the calendar or the date the figures run to, so you cannot\n"
    "   turn \"last quarter\" into a period, and you must not try. This operation's\n"
    "   permitted period values include relative phrases, and rule 3 applies to\n"
    "   them as to any value: \"last quarter's variance\" and \"the previous\n"
    "   quarter\" name `last quarter`; \"the past two quarters\" names\n"
    "   `last 2 quarters`; \"so far this year\" names `year to date`. Emit the\n"
    "   phrase exactly as listed: [\"last quarter\"], never [\"FY26-Q2\"]. The\n"
    "   operation computes the periods from its own calendar.\n"
    "\n"
    "   A PERIOD PHRASE THAT IS NOT ON THE LIST IS PASSED ON IN THE SPEAKER'S\n"
    "   OWN WORDS: [\"since March\"], [\"the last five quarters\"], [\"recently\"].\n"
    "   The operation refuses it and the answer says so. This is the one\n"
    "   exception to leaving a parameter out, because a period left out is\n"
    "   answered over a default span and the speaker's words vanish without a\n"
    "   trace. Never swap those words for the nearest listed phrase or a period\n"
    "   label: \"recently\" is not `last quarter`, and \"since March\" is not\n"
    "   `year to date`."
)
FINANCE_MARKERS = ("IS PICKED, NEVER WORKED OUT", "PASSED ON IN THE SPEAKER'S")
VERB = "plan_cost_curve"  # a planning verb with a window slot; the battery JSON records none

_RENDER = r'''
import sys, json
sys.path.insert(0, sys.argv[1])
from baml_py import ClientRegistry
from baml_client.sync_client import b
cr = ClientRegistry()
cr.add_llm_client("offline", "openai-generic",
                  {"base_url": "http://offline.invalid/v1", "model": "none", "api_key": "x"})
cr.set_primary("offline")
cases = json.loads(sys.stdin.read())
out = []
for c in cases:
    req = b.request.FillVerbSlots(question=c["question"], verb=c["verb"], slot_spec=c["slot_spec"],
                                  today=c["today"], baml_options={"client_registry": cr})
    content = req.body.json()["messages"][0]["content"]
    if not isinstance(content, str):
        content = "".join(p.get("text", "") for p in content)
    out.append(content)
sys.stdout.buffer.write(json.dumps(out).encode("utf-8"))
'''


def _render(cases: list[dict]) -> list[str]:
    p = subprocess.run(
        [sys.executable, "-I", "-c", _RENDER, str(REPO / "baml_shared" / "baml_client")],
        input=json.dumps(cases).encode("utf-8"), capture_output=True, timeout=240,
    )
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")[-2000:]
    return json.loads(p.stdout.decode("utf-8").splitlines()[-1])


def _resolve(expect: dict) -> dict:
    from agent_fleet.planning_agent.entities import FISCAL_PERIODS

    order = list(FISCAL_PERIODS)
    a = order.index(ANCHOR_LABEL)

    def one(tok: str) -> str:
        off = 0 if tok == "ANCHOR" else int(tok[len("ANCHOR"):])
        return order[a + off]

    return {k: [one(t) for t in v] for k, v in expect.items()}


def _load(name: str) -> dict:
    rows = json.loads((MEAS / name).read_text(encoding="utf-8"))
    return {r["id"]: r for r in rows}


def _planning_spec() -> str:
    """Planning's real window spec, derived as engine O does (slots_for ->
    _attach_period_vocabulary, then ontology_service.main._slot_spec); rebuilt below if
    engine O does not import here."""
    from agent_fleet.planning_agent.entities import FISCAL_PERIODS
    from agent_fleet.planning_agent.slots import slots_for

    decls = slots_for(VERB)
    try:
        from agent_fleet.ontology_service import main as eo
        spec, _ = eo._slot_spec(decls)
    except ImportError:
        # Mirrors ontology_service.main._slot_spec's line format for the window slot.
        w = next(d for d in decls if d["name"] == "window")
        spec = f"- window ({w.get('type') or 'str'})  one of: " + ", ".join(FISCAL_PERIODS)
    return spec


FINANCE_SPEC = ("- program_id (str)  REQUIRED\n- window (list[str])  one of: FY26-01, FY26-Q1, "
                "FY26-H1, FY26, this month, last month, last 3 months, this quarter, "
                "last quarter, last 2 quarters, year to date")


@pytest.mark.parametrize("cid", sorted(RULED))
def test_a_ruled_expectations_are_the_table(cid):
    for name in FILES:
        row = _load(name)[cid]
        assert row["phrasing"] == RULED[cid][0], (name, cid)
        assert row["expect"] == RULED[cid][1], (name, cid)


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("cid", sorted(RULED))
def test_b_recorded_outputs_are_the_resolved_expectation(name, cid):
    assert _load(name)[cid]["got"] == _resolve(RULED[cid][1]), (name, cid)


def test_b_resolution_is_what_the_ruling_prints():
    assert _resolve({"window": ["ANCHOR-1", "ANCHOR"]}) == {"window": ["FY26-Q3", "FY26-Q4"]}
    assert _resolve({"window": ["ANCHOR+1"]}) == {"window": ["FY27-Q1"]}


def test_c_planning_prompt_is_masters_anchor_text():
    spec = _planning_spec()
    assert "last quarter" not in spec
    cases = [{"question": q, "verb": VERB, "slot_spec": spec, "today": ANCHOR_LABEL}
             for q, _ in RULED.values()]
    for (cid, (q, _)), text in zip(RULED.items(), _render(cases)):
        assert q in text, cid
        assert MASTER_RULE5 in text, cid
        for m in FINANCE_MARKERS:
            assert m not in text, (cid, m)


def test_d_control_finance_spec_renders_the_other_branch():
    assert "last quarter" in FINANCE_SPEC
    cases = [{"question": "what does spend look like this quarter", "verb": VERB,
              "slot_spec": FINANCE_SPEC, "today": ANCHOR_LABEL}]
    (text,) = _render(cases)
    # Rule 5 is exactly this text: nothing missing, changed or added between rule 4 and rule 6.
    assert 'never "FY26-Q4".\n' + FINANCE_RULE5 + "\n\n6. " in text
    assert "resolve it against the\n   anchor" not in text
