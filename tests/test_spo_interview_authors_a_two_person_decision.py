"""The interview core can author a decision that one person makes and a DIFFERENT person approves.

ADR-0029 slice 2 names the part-obsolescence workflow as the interview's first target. Its two
people are the shape the core could not write: `add_human_await` took an audience, a title and a
summary, so an authored step had no task kind, no options, no approver role and no `excludes`.

ONLY THE CORE. The model-facing contract (`SPOPick`) has none of these fields, so no conversation
can produce them yet. These tests pass the picks a person's answers would become.
"""
from __future__ import annotations

import ast
import asyncio
import dataclasses
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
for _p in (_REPO, _REPO / "src", _REPO / "agent_fleet" / "restate_analyst"):  # the runner's imports
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.restate_analyst import spo_interview as si  # noqa: E402
from agent_fleet.restate_analyst.workflow_definition import load_workflow_definition  # noqa: E402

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
    assert list(loaded.domain_stages) == META["domain_stages"]
    assert list(loaded.observable_state["visible"]) == META["visible"]


def test_every_excluded_step_is_kept():
    second = {**DECIDE, "step_id": "review"}
    state = _author(META, DECIDE, second, {**APPROVE, "excludes_steps": ["decide", "review"]})
    assert state.steps[-1]["excludes"] == ["{outputs.obsolescence.decide.acted_by}",
                                           "{outputs.obsolescence.review.acted_by}"]


@pytest.mark.parametrize("workflow,step,binds", [
    ("obsolescence", "decide", True), ("Wf_2", "_Decide9", True), ("7", "0", True),
    ("part-obsolescence", "decide", False), ("obsolescence", "decide-it", False),
    ("part obsolescence", "decide", False), ("obsolescence", "decide it", False),
    ("wf.2", "decide", False), ("obsolescence", "v1.decide", False),
    ("2wf", "decide", False), ("obsolescence", "2nd", False),
    ("obsolescence", "d\u00e9cide", False), ("obsolescence", "decide\n", False),
])
def test_an_exclusion_is_written_only_when_the_runner_can_bind_it(workflow, step, binds):
    """Bound with the RUNNER's own function: an id it does not read leaves the placeholder as text,
    reports nothing unbound, and the step then excludes a string that is no person."""
    pytest.importorskip("restate")
    from agent_fleet.restate_analyst import main

    written = f"{{outputs.{workflow}.{step}.acted_by}}"
    context = {"outputs": {workflow: {step: {"acted_by": "user:dana"}}}}
    try:
        bound = main._bind_placeholders(written, {}, where="excludes", strict=True, context=context)
    except main.restate.TerminalError:
        bound = None
    assert (bound == "user:dana") is binds, "the runner changed which ids it binds"

    picks = ({**META, "workflow_id": workflow}, {**DECIDE, "step_id": step},
             {**APPROVE, "excludes_steps": [step]})
    if binds:
        assert _author(*picks).steps[-1]["excludes"] == [written]
        return
    state = _author(*picks[:2])
    with pytest.raises(ValueError, match="cannot be used in an exclusion"):
        _author(picks[2], state=state)
    assert len(state.steps) == 1


def _where_names_come_from(path):
    """{name: {where it is bound}} for a file's module level, `try` blocks included."""
    found, todo = {}, list(ast.parse(path.read_text(encoding="utf-8")).body)
    while todo:
        node = todo.pop()
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                found.setdefault(a.asname or a.name, set()).add(f"{node.module}.{a.name}")
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in getattr(node, "targets", None) or [node.target]:
                for n in (x for x in ast.walk(t) if isinstance(x, ast.Name)):
                    found.setdefault(n.id, set()).add("its own assignment")
        elif isinstance(node, (ast.Try, ast.If)):
            todo += node.body + node.orelse
            for handler in getattr(node, "handlers", []):
                todo += handler.body
    return found


def test_the_runner_and_the_interview_read_ids_with_one_definition():
    """Not a copy that agrees today: each file only imports its pattern from the grammar module.
    Read from the source. Comparing the objects fails when a run has loaded that module under
    both of its names, and passes for an equal copy, because `re` caches what it compiles."""
    from agent_fleet.restate_analyst import workflow_placeholders as grammar

    engine = _REPO / "agent_fleet" / "restate_analyst"
    runner = _where_names_come_from(engine / "main.py")
    interview = _where_names_come_from(engine / "spo_interview.py")
    for names, local, shared in ((runner, "_PLACEHOLDER_RE", "PLACEHOLDER_RE"),
                                 (runner, "_NULL_SAFE_RE", "NULL_SAFE_RE"),
                                 (interview, "SEGMENT_RE", "SEGMENT_RE")):
        assert names[local] == {f"workflow_placeholders.{shared}",
                                f"agent_fleet.restate_analyst.workflow_placeholders.{shared}"}
    for pattern in (grammar.PLACEHOLDER_RE, grammar.NULL_SAFE_RE):
        assert grammar.SEGMENT_RE.pattern in pattern.pattern
    # What a run in flight was bound with. A change here changes what the runner binds.
    assert grammar.PLACEHOLDER_RE.pattern == (
        r"\{([a-zA-Z_][a-zA-Z0-9_]*(?:\.(?:[a-zA-Z_][a-zA-Z0-9_]*|[0-9]+))*)\}")
    assert grammar.NULL_SAFE_RE.pattern == (
        r"\{([a-zA-Z_][a-zA-Z0-9_]*(?:\??\.(?:[a-zA-Z_][a-zA-Z0-9_]*|[0-9]+))*)\}")


SECOND_DECIDE = {**DECIDE, "audience": "obsolescence_approval:SUSTAINMENT"}


def test_an_id_given_to_two_steps_cannot_be_excluded():
    """The second step quietly gets another id. An exclusion naming the shared one would cover the
    first person only, and whoever acted on the second step could approve."""
    state = _author(META, DECIDE, SECOND_DECIDE)
    assert [s["id"] for s in state.steps] == ["decide", "approve_1"]
    with pytest.raises(ValueError, match="two steps were given the id 'decide'"):
        _author(APPROVE, state=state)
    assert len(state.steps) == 2
    # The id the second step really got names one step, so it can be excluded.
    _author({**APPROVE, "excludes_steps": ["approve_1"]}, state=state)
    assert state.steps[-1]["excludes"] == ["{outputs.obsolescence.approve_1.acted_by}"]


def test_a_step_cannot_take_the_id_it_excludes():
    state = _author(META, DECIDE)
    with pytest.raises(ValueError, match="two steps were given the id 'decide'"):
        _author({**APPROVE, "step_id": "decide"}, state=state)
    # The refused step was not added, so the id is still one step's and can be excluded.
    assert state.repeated_step_ids == []
    assert _author(APPROVE, state=state).steps[-1]["excludes"] == [
        "{outputs.obsolescence.decide.acted_by}"]


def test_any_kind_of_step_can_repeat_an_id():
    state = _author(META, DECIDE)
    si.add_direct_call(state, endpoint="http://x/y", capability="mesh:x", step_id="decide")
    with pytest.raises(ValueError, match="two steps were given the id 'decide'"):
        _author(APPROVE, state=state)


def test_a_repeated_id_is_not_part_of_the_definition():
    state = _author(META, DECIDE, SECOND_DECIDE)
    definition, gaps = si.try_finalize(state)
    assert gaps == [] and "repeated" not in si.emit_definition_yaml(definition)
    # A conversation that repeated nothing is stored exactly as it was before this field.
    assert _author(META, DECIDE).stored() == _author(META, DECIDE)._assemble()


@pytest.mark.parametrize("picks", [(META, DECIDE), (META, DECIDE, SECOND_DECIDE)])
def test_the_state_survives_the_durable_store_between_turns(picks):
    """The driver keeps the state as JSON, so nothing in it may change on the way through."""
    state = _author(*picks)
    assert si.InterviewState(**json.loads(json.dumps(state.stored()))) == state


def test_the_driver_remembers_a_repeated_id_from_one_turn_to_the_next(monkeypatch):
    """Through the driver itself, which stores the state after each turn and reads back only the
    fields it lists. No conversation can name an exclusion yet, so the model's reply is planted."""
    pytest.importorskip("restate")
    from agent_fleet.restate_analyst import main

    assert set(main._ISTATE_FIELDS) == {f.name for f in dataclasses.fields(si.InterviewState)}
    human = {"action": "AddHumanAwait", "audience": "promotion:DATA_ENGINEERING"}
    replies = [{"action": "SetMetadata", "workflow_id": "wf", "workflow_name": "W"},
               {**human, "step_id": "decide"}, {**human, "step_id": "decide"},
               {**human, "step_id": "approve", "excludes_steps": ["decide"]}]

    class _Turn:
        def __init__(self, pick):
            self.pick = pick

        def model_dump(self):
            return {"agent_reply": "", "pick": self.pick}

    class _Model:
        async def InterviewSPOWorkflow(self, **_kwargs):
            return _Turn(replies.pop(0))

    class _Ctx:
        store: dict = {}

        async def get(self, key):
            return json.loads(self.store[key]) if key in self.store else None

        def set(self, key, value):
            self.store[key] = json.dumps(value)

        async def run(self, _name, action):
            return await action()

    monkeypatch.setattr(main, "b", _Model())
    import spo_interview as drivers_copy  # the name the driver imports it by, on each turn

    monkeypatch.setattr(drivers_copy, "authorized_operation_subjects", lambda *a, **k: [])
    monkeypatch.setattr(drivers_copy, "authorized_verbs", lambda *a, **k: [])

    ctx = _Ctx()
    turns = [asyncio.run(main.spo_turn(ctx, {"user_query": "x"})) for _ in range(4)]
    assert [t["refusal"] for t in turns[:3]] == [None, None, None]
    assert "two steps were given the id 'decide'" in (turns[3]["refusal"] or "")
    assert [s["id"] for s in turns[3]["partial_definition"]["steps"]] == ["decide", "approve_1"]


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


def test_an_approval_must_be_one_of_the_options_the_step_offers():
    state = _author(META)
    offers = {**DECIDE, "options": ["bridge"], "role": "decider"}
    with pytest.raises(ValueError, match="not among the options"):
        _author({**offers, "approves": ["redesign"]}, state=state)
    assert state.steps == []
    assert _author({**offers, "approves": ["bridge"]}, state=state).steps[0]["approves"] == ["bridge"]


def test_a_pick_with_none_of_the_new_fields_builds_the_step_it_always_did():
    """What the live driver sends today: `SPOPick` has none of the new fields."""
    state = _author({"action": "AddHumanAwait", "audience": AUDIENCES[0]["audience"],
                     "step_title": "T"})
    assert state.steps == [{"kind": "human_await", "id": "approve_1",
                            "audience": AUDIENCES[0]["audience"], "title": "T"}]


def test_the_model_facing_contract_still_has_none_of_the_new_fields():
    """If this fails, a conversation can reach them, and the driver must pass a real kind set."""
    source = (_REPO / "baml_shared/baml_src/spo_interview_contracts.baml").read_text(encoding="utf-8")
    pick = source.split("class SPOPick {")[1].split("\n}")[0]
    fields = {line.split()[0] for line in pick.splitlines() if line.split()}
    assert "audience" in fields, "the pick's fields were not read"
    assert not fields & {"participants", "domain_stages", "visible", "task_kind", "options", "role",
                         "approves", "excludes_steps"}
