"""ADR-0065 D -- the `obsolescence_resolution` rows, through the real loader, server and runner.

WHAT IT PINS, written here rather than read from the files:
  * one definition, two acts: `decide` offers the five options of ADR-0065 section 5, then `approve`;
  * the decide kind accepts exactly those options. The runner goes on to `approve` whatever the
    answer was, so a verb that declines to choose would open an approval of nothing;
  * every option has its row in option_deciders.yaml, and no row names an option that is not offered;
  * the person who chose cannot approve: driven through the real runner, not read off the YAML;
  * nothing selects the definition yet. Its header lists what must be true first.

It does not show that the option rail is enforced. No code reads option_deciders.yaml, and the runner
does not read `options`.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
_POLICY = _REPO / "policy"
_RA = _REPO / "agent_fleet" / "restate_analyst"
for _p in (str(_RA), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

pytest.importorskip("restate")
import main  # noqa: E402  -- the real executor, imported as its siblings import it
import workflow_definition as wd  # noqa: E402

_ID = "obsolescence_resolution"
_FILE = _POLICY / "workflows" / f"{_ID}.yaml"
_OPTIONS = ["aftermarket", "alternate", "bridge", "last_time_buy", "redesign"]
_DECIDE = "obsolescence_decision"
_APPROVE = "obsolescence_approval"


def _load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _steps():
    return {s.id: s for s in wd.load_workflow_definition(_FILE).steps}


@pytest.fixture
def kinds(monkeypatch):
    """The rows as `/act` reads them: the server's own composition over the chart's overlay list."""
    from iagent import human_tasks as ht

    cm = (_REPO / "helm/invincible-agent/templates/configmap.yaml").read_text(encoding="utf-8")
    [value] = re.findall(r'^\s*TASK_KIND_OVERLAY_DIRS: "([^"]*)"', cm, flags=re.M)
    monkeypatch.setenv("TASK_KIND_OVERLAY_DIRS", os.pathsep.join(
        str(_REPO / p.strip()[len("/app/"):]) for p in value.split(":") if p.strip()))
    ht._DECLARED_KINDS_CACHE = None
    try:
        assert ht._declared_kinds() is not None, "the served overlay list was UNREADABLE, not empty"
        yield dict(ht._DECLARED_ROWS)
    finally:
        ht._DECLARED_KINDS_CACHE = None
        ht._DECLARED_ROWS.clear()


def test_it_is_one_definition_with_a_choice_and_then_an_approval():
    wf = wd.load_workflow_definition(_FILE)
    assert wf.id == _ID
    assert [s.id for s in wf.steps] == ["decide", "approve"]
    assert [s.task_kind for s in wf.steps] == [_DECIDE, _APPROVE]


def test_the_decide_step_offers_the_five_options():
    steps = _steps()
    assert list(steps["decide"].options) == _OPTIONS
    assert not steps["approve"].options, "the approver answers a choice; they do not make one"


def test_the_decide_kind_accepts_the_options_and_nothing_else(kinds):
    assert list(kinds[_DECIDE].accepts) == _OPTIONS, (
        "the runner opens `approve` after ANY answer to `decide`. A verb that is not an option would "
        "open an approval of nothing: split the definition first (see safety_concurrence.yaml).")
    assert "last_time_buy" in kinds[_DECIDE].reason_required, "ltb_decision.rationale is required"


def test_the_approve_kind_can_say_no_and_must_say_why(kinds):
    assert list(kinds[_APPROVE].accepts) == ["approved", "rejected"]
    assert list(kinds[_APPROVE].reason_required) == ["rejected"]


def test_every_option_has_one_decider_row_and_no_row_names_another():
    rows = [r["option"] for r in _load(_POLICY / "option_deciders.yaml")["option_deciders"]
            if r["workflow"] == _ID]
    assert sorted(rows) == sorted(_OPTIONS)


def test_the_two_acts_have_two_audiences():
    steps = _steps()
    assert steps["decide"].audience != steps["approve"].audience


# ── THE RUN: the real executor over the committed file ──────────────────────────────────────────

class _Ctx:
    def __init__(self, answers):
        self.state, self.answers = {}, answers

    def key(self):
        return "seal-key"

    def set(self, k, v):
        self.state[k] = v

    async def run(self, name, fn):
        return fn()

    def promise(self, name, type_hint=None):
        answer = self.answers[name]

        class _P:
            def value(self):
                async def _v():
                    return answer
                return _v()
        return _P()


async def _drive(monkeypatch, decided_by="decider@example.com"):
    rows: list = []
    monkeypatch.setattr(main, "_register_human_task",
                        lambda wf, task, kind="workflow_ack", case_id=None:
                        rows.append((kind, task)) or {})
    steps = _steps()
    ctx = _Ctx({
        steps["decide"].resolved_promise_name():
            {"status": "last_time_buy", "acted_by": decided_by, "comments": "why"},
        steps["approve"].resolved_promise_name():
            {"status": "approved", "acted_by": "approver@example.com"},
    })
    await main._run_definition(ctx, "wf-seal", _load(_FILE),
                               {"authz_id": "opener@example.com"},
                               from_registry=True)
    return ctx, rows, steps


@pytest.mark.asyncio
async def test_THE_PERSON_WHO_CHOSE_CANNOT_APPROVE(monkeypatch):
    ctx, rows, steps = await _drive(monkeypatch)
    assert [k for k, _ in rows] == [_DECIDE, _APPROVE]
    decide, approve = (t for _, t in rows)
    assert "excludes" not in decide
    assert approve["excludes"] == ["decider@example.com"], "never routed to the decider"
    gate = main._excluded_key(steps["approve"].resolved_promise_name())
    assert ctx.state[gate] == ["decider@example.com"], "and refused at the gate"


@pytest.mark.asyncio
async def test_the_approver_is_shown_what_was_chosen(monkeypatch):
    _ctx, rows, _s = await _drive(monkeypatch)
    _kind, approve = rows[1]
    assert "last_time_buy" in approve["summary"], approve["summary"]
    assert "{" not in approve["summary"] + approve["title"], "a placeholder reached the approver"


@pytest.mark.asyncio
async def test_A_CHOICE_WITH_NO_ACTOR_OPENS_NO_APPROVAL(monkeypatch):
    """An exclusion that names nobody would refuse nobody, so the run stops instead."""
    import restate

    with pytest.raises(restate.TerminalError) as exc:
        await _drive(monkeypatch, decided_by=None)
    assert "exclu" in str(exc.value)


# ── NOT YET SELECTED ────────────────────────────────────────────────────────────────────────────

def _selectors(policy: Path) -> list[str]:
    """Every trigger or decision file, seed or overlay, that names the definition in a value."""
    def names(node) -> bool:
        if isinstance(node, dict):
            return any(names(v) for v in node.values())
        if isinstance(node, list):
            return any(names(v) for v in node)
        return node == _ID

    roots = [policy, *sorted((policy / "overlays").glob("*"))]
    files = [f for r in roots for d in ("triggers", "decisions", "content_kinds")
             for f in sorted((r / d).glob("*.yaml"))]
    assert files, "no trigger or decision file was found: the search is broken, not the data"
    return [str(f.relative_to(policy)) for f in files if names(_load(f))]


def test_nothing_selects_it_until_its_header_says_it_may():
    assert _selectors(_POLICY) == [], (
        "obsolescence_resolution can now start. Before it does, all four conditions in its header "
        "must hold: the runner reads `options`, the choice is checked against option_deciders.yaml, "
        "both audiences are granted, and the trigger is ruled and its tasks name the part.")


def test_CONTROL_the_search_finds_a_row_that_selects_it(tmp_path):
    (tmp_path / "decisions").mkdir()
    (tmp_path / "decisions" / "x.yaml").write_text(
        yaml.safe_dump({"decision": "x", "rows": [{"when": {}, "then": _ID}]}), encoding="utf-8")
    assert _selectors(tmp_path) == ["decisions/x.yaml"]
