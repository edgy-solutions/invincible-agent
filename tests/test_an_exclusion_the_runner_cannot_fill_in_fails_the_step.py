"""An `excludes` entry that still holds a brace after binding fails the step (saf, 2026-12-24).

`{outputs.part-obsolescence.decide.acted_by}` is not a placeholder to the runner, because its
grammar has no hyphen. Nothing was looked up, so the strict binding reported nothing missing, and
the step excluded that literal text. It is no person's id: whoever made the decision could approve
it. The interview refuses to write such an exclusion (#927); this covers a definition by hand.
"""
from __future__ import annotations

import pytest

from tests.test_a_case_runs_from_trigger_to_terminal import (
    _answer, _body, _Cluster, _refused, main, wd, wr)

DANA, LEE = "dana@x", "lee@x"


def _definition(workflow="obsolescence", step="decide", excludes=None):
    return wd.WorkflowDefinition.model_validate({
        "id": workflow, "name": "Two people", "steps": [
            {"kind": "human_await", "id": step, "audience": "decide:AIR"},
            {"kind": "human_await", "id": "approve", "audience": "approve:AIR",
             "excludes": excludes or [f"{{outputs.{workflow}.{step}.acted_by}}"]}]})


@pytest.fixture
def rows(monkeypatch):
    seen: list = []
    monkeypatch.setattr(main, "_register_human_task",
                        lambda wf, task, kind="workflow_ack", case_id=None: seen.append(task) or {})
    monkeypatch.setattr(main, "_check_can_act", lambda aud, who: True)
    return seen


async def _run(definition, trigger=None):
    first = definition.steps[0].id
    cluster = _Cluster({("K", f"approval_{first}"): _answer("approved", DANA),
                        ("K", "approval_approve"): _answer("approved", LEE)})
    ctx = cluster.ctx("K")
    return ctx, main._run_definition(ctx, "K", definition.model_dump(), trigger or {}, outputs={})


def _approve(ctx, who):
    return _body(wr.approve)(ctx, {"task_id": "K:approve", "promise_name": "approval_approve",
                                   "status": "approved", "comments": "", "acted_by": who})


@pytest.mark.asyncio
@pytest.mark.parametrize("workflow, step", [
    ("part-obsolescence", "decide"), ("obsolescence", "decide-it"), ("obsolescence", "decide it"),
    ("obsolescence", "2nd"), ("obsolescence", "d\u00e9cide"),
])
async def test_an_id_the_runner_cannot_read_fails_the_step(rows, workflow, step):
    ctx, run = await _run(_definition(workflow, step))
    assert "would exclude nobody" in await _refused(run, 422)
    # Nothing about the second step stands: no row, and no audience to approve it against.
    assert [r["id"] for r in rows] == [f"K:{step}"]
    assert main._audience_key("approval_approve") not in ctx.state
    assert main._excluded_key("approval_approve") not in ctx.state


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    "{trigger.owner?.id}",                  # null-safe steps are for whole declared values only
    "{ outputs.obsolescence.decide.acted_by }",
    "{outputs.obsolescence.decide.acted_by",
    "outputs.obsolescence.decide.acted_by}",
    "user:{outputs.part-obsolescence.decide.acted_by}:x",  # the braces are at neither end
])
async def test_one_bad_entry_among_good_ones_fails_the_step(rows, bad):
    good = "{outputs.obsolescence.decide.acted_by}"
    for excludes in ([good, bad], [bad, good]):
        _ctx, run = await _run(_definition(excludes=excludes), {"owner": {"id": "o@x"}})
        assert "would exclude nobody" in await _refused(run, 422)


@pytest.mark.asyncio
async def test_CONTROL_a_well_formed_exclusion_binds_and_refuses_that_person(rows):
    ctx, run = await _run(_definition())
    await run
    assert ctx.state[main._excluded_key("approval_approve")] == [DANA]
    assert [r.get("excludes") for r in rows] == [None, [DANA]]
    assert "excluded" in await _refused(_approve(ctx, DANA), 403)
    await _approve(ctx, LEE)


@pytest.mark.asyncio
async def test_CONTROL_an_exclusion_that_names_a_person_outright_still_works(rows):
    ctx, run = await _run(_definition(excludes=["sam@x"]))
    await run
    assert ctx.state[main._excluded_key("approval_approve")] == ["sam@x"]
