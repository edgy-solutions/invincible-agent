"""The interview core can author a decision that one person makes and a DIFFERENT person approves.

ADR-0029 slice 2 names the part-obsolescence workflow as the interview's first target. Its two
people are the shape the core could not write: `add_human_await` took an audience, a title and a
summary, so an authored step had no task kind, no options, no approver role and no `excludes`.

ONLY THE CORE. The model-facing contract (`SPOPick`) has none of these fields, so no conversation
can produce them yet. These tests pass the picks a person's answers would become.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_fleet.restate_analyst import spo_interview as si
from agent_fleet.restate_analyst.workflow_definition import load_workflow_definition

REPO = Path(__file__).resolve().parent.parent
OPTIONS = ["aftermarket", "alternate", "bridge", "last_time_buy", "redesign"]
KINDS = [
    {"task_kind": "obsolescence_decision", "accepts": OPTIONS},
    {"task_kind": "obsolescence_approval", "accepts": ["approved", "rejected"]},
]
AUDIENCES = [{"audience": "obsolescence_decision:SUSTAINMENT"},
             {"audience": "obsolescence_approval:SUSTAINMENT"}]

META = {"action": "SetMetadata", "workflow_id": "obsolescence", "workflow_name": "Obsolescence",
        "participants": ["decider", "approver"],
        "domain_stages": ["decision_pending", "approval_pending", "disposed"],
        "visible": ["domain_stages", "decide.status", "approve.status"]}
DECIDE = {"action": "AddHumanAwait", "step_id": "decide",
          "audience": "obsolescence_decision:SUSTAINMENT", "task_kind": "obsolescence_decision",
          "options": OPTIONS}
APPROVE = {"action": "AddHumanAwait", "step_id": "approve",
           "audience": "obsolescence_approval:SUSTAINMENT", "task_kind": "obsolescence_approval",
           "role": "approver", "approves": ["approved"], "excludes_steps": ["decide"]}


def _author(*picks: dict, state: si.InterviewState | None = None, kinds=KINDS) -> si.InterviewState:
    state = state or si.InterviewState()
    for pick in picks:
        si.apply_pick(state, pick, authorized_subjects=[], authorized_verbs=[],
                      authorized_audiences=AUDIENCES, authorized_task_kinds=kinds)
    return state


def test_the_two_person_decision_is_authored_and_survives_the_file(tmp_path):
    definition, gaps = si.try_finalize(_author(META, DECIDE, APPROVE))
    assert gaps == []
    path = tmp_path / "obsolescence.yaml"
    path.write_text(si.emit_definition_yaml(definition), encoding="utf-8")
    loaded = load_workflow_definition(path)
    assert loaded == definition

    decide, approve = loaded.steps
    assert (decide.task_kind, list(decide.options)) == ("obsolescence_decision", OPTIONS)
    assert (approve.task_kind, approve.role, approve.approves) == (
        "obsolescence_approval", "approver", ("approved",))
    assert approve.excludes == ("{outputs.obsolescence.decide.acted_by}",)
    assert [p["role"] if isinstance(p, dict) else p.role for p in loaded.participants] == [
        "decider", "approver"]


def test_the_state_survives_the_durable_store_between_turns():
    """The driver keeps the state as JSON, so nothing in it may change on the way through."""
    state = _author(META, DECIDE)
    again = si.InterviewState(**json.loads(json.dumps(vars(state))))
    assert again == state
    assert si.try_finalize(_author(APPROVE, state=again))[1] == []


@pytest.mark.parametrize("excluded", ["approve", "nobody"])
def test_only_an_earlier_step_can_be_excluded(excluded):
    state = _author(META, DECIDE)
    with pytest.raises(ValueError, match="not an earlier step a person acts on"):
        _author({**APPROVE, "excludes_steps": [excluded]}, state=state)
    assert len(state.steps) == 1  # a refused pick leaves nothing behind


def test_a_step_no_person_acts_on_has_no_actor_to_exclude():
    state = _author(META)
    si.add_direct_call(state, endpoint="http://x/y", capability="mesh:x", step_id="decide")
    with pytest.raises(ValueError, match="not an earlier step a person acts on"):
        _author(APPROVE, state=state)


def test_an_exclusion_needs_the_workflow_named_first():
    state = _author({k: v for k, v in META.items() if k != "workflow_id"}, DECIDE)
    with pytest.raises(ValueError, match="name the workflow"):
        _author(APPROVE, state=state)


def test_the_workflow_cannot_be_renamed_under_an_exclusion():
    state = _author(META, DECIDE, APPROVE)
    with pytest.raises(ValueError, match="cannot change"):
        _author({"action": "SetMetadata", "workflow_id": "other"}, state=state)
    _author({"action": "SetMetadata", "workflow_id": "obsolescence", "workflow_name": "New"},
            state=state)
    assert (state.id, state.name) == ("obsolescence", "New")
    # With no exclusion to break, a rename is allowed.
    assert _author(META, DECIDE, {"action": "SetMetadata", "workflow_id": "other"}).id == "other"


@pytest.mark.parametrize("kinds", [KINDS[1:], [], None])
def test_a_task_kind_outside_the_set_is_refused(kinds):
    state = _author(META)
    with pytest.raises(si.PickRefused):
        _author(DECIDE, state=state, kinds=kinds)
    assert state.steps == []


@pytest.mark.parametrize("change", [
    {"options": OPTIONS + ["do_nothing"]},
    {"approves": ["approved"], "role": "approver"},
    {"task_kind": None},  # options with no kind to accept them
])
def test_an_answer_the_kind_does_not_accept_is_refused(change):
    state = _author(META)
    with pytest.raises(ValueError, match="not an answer the step's task kind accepts"):
        _author({**DECIDE, **change}, state=state)
    assert state.steps == []


def test_a_pick_with_none_of_the_new_fields_builds_the_step_it_always_did():
    """What the live driver sends today: `SPOPick` has none of the new fields."""
    state = _author({"action": "AddHumanAwait", "audience": AUDIENCES[0]["audience"],
                     "step_title": "T"})
    assert state.steps == [{"kind": "human_await", "id": "approve_1",
                            "audience": AUDIENCES[0]["audience"], "title": "T"}]


def test_the_model_facing_contract_still_has_none_of_the_new_fields():
    """If this fails, a conversation can reach them, and the driver must pass a real kind set."""
    source = (REPO / "baml_shared/baml_src/spo_interview_contracts.baml").read_text(encoding="utf-8")
    pick = source.split("class SPOPick {")[1].split("\n}")[0]
    fields = {line.split()[0] for line in pick.splitlines() if line.split()}
    assert "audience" in fields, "the pick's fields were not read"
    assert not fields & {"participants", "domain_stages", "visible", "task_kind", "options", "role",
                         "approves", "excludes_steps"}
