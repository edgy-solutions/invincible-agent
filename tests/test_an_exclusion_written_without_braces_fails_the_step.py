"""An `excludes` entry that is a path without its braces fails the step (saf, 2026-12-24).

`outputs.obsolescence.decide.acted_by` holds no placeholder, so it binds to itself and the step
excluded that literal text. It is no person's id: whoever made the decision could approve it. An
entry that keeps a brace the runner cannot read is #934's.
"""
from __future__ import annotations

import pytest

from tests.test_a_case_runs_from_trigger_to_terminal import _answer, _Cluster, _refused, main, wd

DANA, LEE = "dana@x", "lee@x"
GOOD = "{outputs.obsolescence.decide.acted_by}"


@pytest.fixture
def rows(monkeypatch):
    seen: list = []
    monkeypatch.setattr(main, "_register_human_task",
                        lambda wf, task, kind="workflow_ack", case_id=None: seen.append(task) or {})
    monkeypatch.setattr(main, "_check_can_act", lambda aud, who: True)
    return seen


def _run(excludes, trigger=None, decided_by=DANA):
    definition = wd.WorkflowDefinition.model_validate({
        "id": "obsolescence", "name": "Two people", "steps": [
            {"kind": "human_await", "id": "decide", "audience": "decide:AIR"},
            {"kind": "human_await", "id": "approve", "audience": "approve:AIR",
             "excludes": excludes}]})
    ctx = _Cluster({("K", "approval_decide"): _answer("approved", decided_by),
                    ("K", "approval_approve"): _answer("approved", LEE)}).ctx("K")
    return ctx, main._run_definition(ctx, "K", definition.model_dump(), trigger or {}, outputs={})


@pytest.mark.asyncio
@pytest.mark.parametrize("bare", [
    "outputs.obsolescence.decide.acted_by",
    "outputs.part-obsolescence.decide.acted_by",
    "trigger.dropped_by.authz_id",
    "case.approval_chain",
    "definition.id",
    "input.revision",    # this run has no case input, so its context holds no `input`
    "inputs.dropped_by",
    " outputs.obsolescence.decide.acted_by ",
])
async def test_a_path_without_braces_fails_the_step(rows, bare):
    for excludes in ([bare], [GOOD, bare], [bare, GOOD]):
        rows.clear()
        ctx, run = _run(excludes, {"dropped_by": {"authz_id": "sam@x"}})
        assert "would exclude nobody" in await _refused(run, 422)
        # Nothing about the second step stands: no row, and no audience to approve it against.
        assert [r["id"] for r in rows] == ["K:decide"]
        assert main._audience_key("approval_approve") not in ctx.state
        assert main._excluded_key("approval_approve") not in ctx.state


@pytest.mark.asyncio
@pytest.mark.parametrize("excludes, bound", [
    ([GOOD], [DANA]),
    (["{trigger.dropped_by.authz_id}"], ["sam@x"]),
    (["sam@x"], ["sam@x"]),                      # a person named outright
    (["outputs@x", "trigger-happy@x"], ["outputs@x", "trigger-happy@x"]),
])
async def test_CONTROL_an_entry_that_names_a_person_still_binds(rows, excludes, bound):
    ctx, run = _run(excludes, {"dropped_by": {"authz_id": "sam@x"}})
    await run
    assert ctx.state[main._excluded_key("approval_approve")] == bound
    assert rows[1]["excludes"] == bound


@pytest.mark.asyncio
async def test_CONTROL_what_a_placeholder_brings_back_is_not_read_as_a_path(rows):
    """The check reads what the definition declares. A person's id is never refused for its look."""
    ctx, run = _run([GOOD], decided_by="outputs.team@x")
    await run
    assert ctx.state[main._excluded_key("approval_approve")] == ["outputs.team@x"]
