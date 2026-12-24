"""WorkflowRunner — ADR-0039's case runner: select at trigger, run, chain at termination.

A CASE is one Restate workflow keyed by the event's own key. It opens on a declared trigger, asks
the trigger's selection table which definition runs first, runs it, asks the table declared
``after:`` that definition what follows its outcome, and repeats until a table names a terminal.
Nothing here knows a domain: safety acceptance and a maintenance fault differ only in rows.

## EVERY DEFINITION IS ITS OWN INSTANCE, KEYED ``{case}~{n}``

ADR-0039: "loops are new instances" and "every instance is a record". It is also forced: a
definition's promise names derive from its step ids, so running it twice inside ONE workflow would
await a promise the first run already resolved, and the second approval would read the first
one's answer. A child is the same service, so ``/act`` and an ack both resume
``/WorkflowRunner/{instance}/...`` from what the task row or the emitted record names.

## A CHILD RUNS ONLY WHAT ITS CASE OPENED

The child is reachable on the Restate ingress, so it takes nothing from its request but
``(child_of, n)``: the definition, the trigger facts, the outputs and the approval chain come from
the CASE's state, written by the case's own ``run`` before the call. A forged child call can only
run what the case already chose -- and a case key may not contain ``~``, so no trigger can mint one.

## A RETURN TO A PROPOSAL READS THE PICTURE AS IT IS NOW

A chaining row may say ``refresh_input: true``. Before the definition it opens runs, the case reads
the newest revision of its input from both sources, in order: what the source PUSHED (the same
event_id again, through ``revise``, kept on the episode) and what the trigger's ``pull`` stub verb
returns. A newer one replaces the facts the next instance and the next chaining table read; the
case record keeps ``input_revisions[]`` and every instance sees ``input.revision``. The original
event is revision 1. Nothing is written to a store.

## EVERY CHOICE IS JOURNALLED

Selection, each chaining decision and each definition load run inside ``ctx.run``. A case lasts
days; a redeploy that tailored a table mid-case must not reroute it on replay, and the case
record must say which row of which table chose each step.
"""
from __future__ import annotations

import logging
import os
from datetime import timedelta
from typing import Any, Optional

import restate
try:
    from provenance_telemetry import parse_traceparent, parse_tracestate
except Exception:  # noqa: BLE001 -- leaf absent: no trace context can be validated, so none is kept
    def parse_traceparent(_v):  # type: ignore[misc]
        return None

    def parse_tracestate(_v):  # type: ignore[misc]
        return None
from restate import ObjectContext, VirtualObject, Workflow, WorkflowContext, WorkflowSharedContext
try:
    from spo_step_executor import workflow_options  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.restate_analyst.spo_step_executor import workflow_options
try:  # pragma: no cover - import path differs by runtime
    from utils.restate_edge import failures_without_text  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.restate_edge import failures_without_text
try:  # pragma: no cover - import path differs by runtime
    from utils.terminal_text import got, said, unlisted  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.terminal_text import got, said, unlisted

logger = logging.getLogger(__name__)

def _case_workflow_retention() -> timedelta:
    """How long Restate keeps a finished case's workflow (its state, `case` included) before it is
    garbage-collected: CASE_WORKFLOW_RETENTION_DAYS, default 30 (ruled 2026-10-16: Restate's own
    default is 1 day, which made the case record a clock, not evidence). Read once, at import.
    Fewer than one day, or not a whole number of days, REFUSES the import: a runner that silently
    kept a case for hours is worse than one that does not start. The durable record is the
    Postgres case summary; this is the belt."""
    raw = os.environ.get("CASE_WORKFLOW_RETENTION_DAYS", "30").strip() or "30"
    try:
        days = int(raw)
    except ValueError:
        days = 0
    if days < 1:
        raise RuntimeError(
            f"CASE_WORKFLOW_RETENTION_DAYS must be a whole number of days >= 1; got {raw!r}")
    return timedelta(days=days)


CASE_WORKFLOW_RETENTION = _case_workflow_retention()

#: FROZEN CONTRACT SURFACE — task rows name it, and ``/act`` and acks post to it.
workflow_runner = Workflow("WorkflowRunner", **workflow_options(),
    invocation_context_managers=[failures_without_text])

#: One open case per episode. Keyed by ``case_routing.episode_key``.
case_episode = VirtualObject("CaseEpisode", invocation_context_managers=[failures_without_text])

#: A table cycle with no human in it would spin forever; this bounds the damage. Not a policy
#: limit -- a case that legitimately loops this often has a different problem.
MAX_INSTANCES = 64


def _main():
    try:  # lazy — main imports THIS module at load time, so the edge must be call-time
        import main as _m  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover — import path differs by runtime
        from agent_fleet.restate_analyst import main as _m
    return _m


def _routing():
    try:
        import case_routing as _r  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover — import path differs by runtime
        from agent_fleet.restate_analyst import case_routing as _r
    return _r


#: The outcome at which the runner stamps `seeded_by` on the case's artifacts: `released`, the
#: disposition `maint_release`'s `action` emit declares (`disposes`; the supervisor's approval is
#: the release, ruled 2026-10-28), which closes the case in
#: `policy/overlays/openddil-lab/decisions/maint_release_chaining.yaml`. RULED 2026-10-08 (Chris):
#: `seeded_by` is stamped at `released` by the runner, not at open.
SEEDED_BY_STAMP_OUTCOME = "released"

#: `CaseEpisode.attach`'s answer when a delegate's occurrence meets an open case it did not seed
#: (Chris, 2026-11-06, for #283: "a delegate cannot attach to a case it didn't seed"). The door
#: answers it as a 403 of the same code.
NOT_THE_SEEDER = "delegate_not_seeder"

#: The case's promise that holds the id of the FIRST human task one of its instances registered
#: (Chris, 2026-11-07, saf: `task_id` is taken from the runner that mints the task). The id is
#: minted where the instance registers it, so the instance tells the case (`task_opened`) and the
#: door asks the case (`opened_task`) instead of deriving `{case}~n:step`, a copied format.
OPENED_TASK = "opened_task"


def _stamp_seeded_by(case_id: str, seeded_by: str) -> dict:
    """POST `{bff}/internal/cases/{case_id}/seeded-by`, as `svc:case-runner` (the same credential
    `spo_step_executor` mints for its own gateway calls). A non-2xx is TERMINAL: the case fails
    visibly rather than silently skipping the stamp. A transport error or a credential that cannot
    be minted is left to raise plainly, so Restate retries it."""
    try:
        import requests
        try:
            import spo_step_executor as _spo  # type: ignore[no-redef]
            import workflow_definition as _wd  # type: ignore[no-redef]
        except ImportError:  # pragma: no cover — import path differs by runtime
            from agent_fleet.restate_analyst import spo_step_executor as _spo
            from agent_fleet.restate_analyst import workflow_definition as _wd
    except ImportError as exc:  # pragma: no cover
        raise restate.TerminalError(f"cannot stamp seeded_by: {exc}", status_code=500) from exc
    token = _spo.mint_case_runner_token()
    resp = requests.post(
        f"{_wd.bff_base_url()}/internal/cases/{case_id}/seeded-by",
        json={"seeded_by": seeded_by},
        headers={"Authorization": f"Bearer {token}"},
        timeout=_spo.STEP_HTTP_TIMEOUT,
    )
    if not 200 <= resp.status_code < 300:
        raise restate.TerminalError(
            f"stamping seeded_by on case {case_id!r} was refused: HTTP {resp.status_code}",
            status_code=502)
    return {"stamped": True}


#: Attempts the case-summary write gets before it gives up. Bounded so a dead BFF cannot hold a
#: finished case open for ever; the summary is evidence, but a case that has ended has ended.
CASE_SUMMARY_MAX_ATTEMPTS = 5


def _write_case_summary(case_id: str, summary: dict) -> dict:
    """POST `{bff}/internal/cases/{case_id}/summary`, as `svc:case-runner`: the case's state, final
    reason, transitions and seeded_by, which the BFF writes to the Postgres case row together with
    the artifact ids it reads from the graph (ruled 2026-10-16: every terminal transition writes
    the summary, so the record outlives Restate). Same transport and posture as
    `_stamp_seeded_by`: a non-2xx is TERMINAL, a transport error raises plainly so Restate
    retries it. The upsert is idempotent, so a retry or a replay writes nothing twice."""
    try:
        import requests
        try:
            import spo_step_executor as _spo  # type: ignore[no-redef]
            import workflow_definition as _wd  # type: ignore[no-redef]
        except ImportError:  # pragma: no cover — import path differs by runtime
            from agent_fleet.restate_analyst import spo_step_executor as _spo
            from agent_fleet.restate_analyst import workflow_definition as _wd
    except ImportError as exc:  # pragma: no cover
        raise restate.TerminalError(f"cannot write the case summary: {exc}", status_code=500) from exc
    token = _spo.mint_case_runner_token()
    resp = requests.post(
        f"{_wd.bff_base_url()}/internal/cases/{case_id}/summary",
        json=summary,
        headers={"Authorization": f"Bearer {token}"},
        timeout=_spo.STEP_HTTP_TIMEOUT,
    )
    if not 200 <= resp.status_code < 300:
        raise restate.TerminalError(
            f"writing the summary of case {case_id!r} was refused: HTTP {resp.status_code}",
            status_code=502)
    return {"written": True}


async def _summarize(ctx, case: dict, *, state: str, final_reason: Optional[str]) -> None:
    """Write the case summary at a terminal, through the journal, bounded in attempts. A write that
    cannot be made is LOGGED and swallowed: it must neither turn a released case into a failed one
    nor replace the TerminalError a failed case is about to raise.

    ONLY TerminalError is swallowed: it is what a refused write raises and what the SDK answers once
    `max_attempts` is spent (restate-sdk 0.14.0 `create_run_coroutine` journals the failure, the
    await raises TerminalError). Anything else -- a disconnect, a wrong call -- propagates, so a
    defect in this write is loud rather than a summary that is silently never written."""
    summary = {"state": state, "final_reason": final_reason,
               "transitions": case["transitions"], "seeded_by": case.get("seeded_by")}
    try:
        await ctx.run("write_case_summary",
                      lambda: _write_case_summary(case["case_id"], summary),
                      max_attempts=CASE_SUMMARY_MAX_ATTEMPTS)
    except restate.TerminalError as exc:
        logger.warning("case %s: the %s summary was not written: %s", case["case_id"], state, exc)


#: The `emit` channel the maintenance case's ActionRecord rides on
#: (`policy/overlays/openddil-lab/workflows/maint_release.yaml`, step `action`,
#: `channel: maintenance_action`). At `released` the runner reads it off the instance and writes
#: it to the artifact store through cortex-bff (2026-10-09; before that nothing wrote it).
ACTION_RECORD_CHANNEL = "maintenance_action"


def _write_action_record(case_id: str, record: dict, seeded_by: Optional[str],
                         on_behalf_of: str) -> dict:
    """POST `{bff}/internal/cases/{case_id}/action-record`, as `svc:case-runner`. Same posture as
    `_stamp_seeded_by`: a non-2xx is TERMINAL (the case fails visibly rather than releasing with
    its record unwritten); a transport error or an unmintable credential raises plainly so
    Restate retries it. The route's artifact id is derived from the case and the action, so a
    retry of this call writes nothing twice."""
    try:
        import requests
        try:
            import spo_step_executor as _spo  # type: ignore[no-redef]
            import workflow_definition as _wd  # type: ignore[no-redef]
        except ImportError:  # pragma: no cover — import path differs by runtime
            from agent_fleet.restate_analyst import spo_step_executor as _spo
            from agent_fleet.restate_analyst import workflow_definition as _wd
    except ImportError as exc:  # pragma: no cover
        raise restate.TerminalError(f"cannot write the action record: {exc}", status_code=500) from exc
    token = _spo.mint_case_runner_token()
    resp = requests.post(
        f"{_wd.bff_base_url()}/internal/cases/{case_id}/action-record",
        json={"record": record, "seeded_by": seeded_by, "on_behalf_of": on_behalf_of},
        headers={"Authorization": f"Bearer {token}"},
        timeout=_spo.STEP_HTTP_TIMEOUT,
    )
    if resp.status_code == 503:
        # The route could not verify who the case may name (authorization_unavailable) or the
        # write failed: an outage, not a verdict. Raise plainly so Restate retries; the artifact id
        # is derived, so the retry writes nothing twice.
        resp.raise_for_status()
    if not 200 <= resp.status_code < 300:
        raise restate.TerminalError(
            f"writing the action record of case {case_id!r} was refused: HTTP {resp.status_code}",
            status_code=502)
    return {"written": True}


def _terminal(fn, status_code: int):
    """Run a routing call; a routing failure is TERMINAL inside ``ctx.run`` (a retry of an
    untailored table produces the same gap in thirty seconds)."""
    def _go():
        r = _routing()
        try:
            return fn()
        except r.CaseRoutingError as exc:
            raise restate.TerminalError(str(exc), status_code=status_code) from exc
    return _go


def _child_key(case_id: str, n: int) -> str:
    return f"{case_id}{_routing().CHILD_SEP}{n}"


@workflow_runner.main(workflow_retention=CASE_WORKFLOW_RETENTION)
async def run(ctx: WorkflowContext, request: dict) -> dict:
    if "child_of" in request:
        return await _run_instance(ctx, request)
    try:
        out = await _run_case(ctx, request)
    except restate.TerminalError:
        # A waiter on `opened_task` must never hang on a case that failed before any task.
        await _close_opened_task(ctx)
        raise
    await _close_opened_task(ctx)
    return out


async def _close_opened_task(ctx: WorkflowContext) -> None:
    """The case is over: if no instance opened a task, say so (`task_id` None) so a waiter returns."""
    await _hold_opened_task(ctx, {"task_id": None})


async def _hold_opened_task(ctx, value: dict) -> dict:
    """Resolve OPENED_TASK with `value` unless it already holds one; answer what it holds.

    peek-then-resolve is not atomic: two instances of one case (or an instance and the case's own
    close) can both see it empty. Restate refuses the second resolve with a TerminalError, which
    here means only "someone else won", so the loser reads the winner rather than failing."""
    promise = ctx.promise(OPENED_TASK, type_hint=dict)
    held = await promise.peek()
    if held is not None:
        return held
    try:
        await promise.resolve(value)
        return value
    except restate.TerminalError:
        return await promise.peek() or value


# ── THE CASE ────────────────────────────────────────────────────────────────────────────────

async def _record(ctx, case: dict, *, frm, outcome, to, by=None, reason=None, at_name: str,
                  **extra) -> None:
    """Append one transition -- who and when, always -- and publish the case record."""
    at = await ctx.run(at_name, _main()._now_iso)
    case["transitions"].append({"from": frm, "outcome": outcome, "to": to, "by": by,
                                "at": at, "reason": reason, **extra})
    case["state"] = to
    ctx.set("case", case)


async def _run_case(ctx: WorkflowContext, request: dict) -> dict:
    R = _routing()
    case_id = ctx.key()
    name = str(request.get("trigger") or "")
    facts = request.get("facts")
    if not isinstance(facts, dict):
        raise restate.TerminalError(
            f"a case opens on a trigger and its event's facts; got facts={type(facts).__name__}",
            status_code=400)

    def _intake():
        trig = R.load_trigger(name)
        flat = R.flatten(facts)
        R.check_intake(trig, flat, case_id, facts=facts)
        # REVISION 1'S PROVENANCE comes with the event, from the door that received it. A trigger
        # with an episode keeps a revision chain, so it needs one; without, it is kept if sent.
        block = request.get("provenance")
        if block is None and trig.episode:
            raise R.CaseRoutingError(
                f"trigger {name!r} keeps a revision chain (it declares an episode), so a case "
                "opens on the event's `provenance` as well as its facts; got none")
        prov = None if block is None else R.provenance_block(block).model_dump()
        return {"trigger": trig.model_dump(), "flat": flat, "episode": R.episode_key(trig, flat),
                "provenance": prov}

    intake = await ctx.run("intake", _terminal(_intake, 400))
    trig = R.Trigger.model_validate(intake["trigger"])
    flat, episode = intake["flat"], intake["episode"]

    # ADR-0041 §8.1: the declared delegate whose door seeded this case (None for a person's). Stamped
    # on the case's artifacts at SEEDED_BY_STAMP_OUTCOME; carried on the record from the open.
    seeded_by = request.get("seeded_by")
    if seeded_by is not None and (not isinstance(seeded_by, str) or not seeded_by.strip()):
        raise restate.TerminalError(
            f"seeded_by must be a non-blank string or absent; got {got(seeded_by)}", status_code=400)
    # The closed case this one follows on its episode (the door read it off `attach`).
    predecessor = request.get("predecessor")
    if predecessor is not None and (not isinstance(predecessor, str) or not predecessor.strip()):
        raise restate.TerminalError(
            f"predecessor must be a non-blank string or absent; got {got(predecessor)}",
            status_code=400)

    # The episode's NAME is the source system's when the event carries it; the platform's key
    # only when it does not, and then the case says so. Read off the journalled intake.
    source_id = flat.get(trig.episode_id) if trig.episode_id else None
    if isinstance(source_id, str) and source_id.strip():
        episode_id, episode_id_source = source_id, "event"
    else:
        episode_id, episode_id_source = episode, ("derived" if episode else None)

    case: dict = {"case_id": case_id, "trigger": name, "state": None, "terminal": None,
                  "episode": episode, "episode_id": episode_id,
                  "episode_id_source": episode_id_source, "instances": [], "transitions": [],
                  "seeded_by": seeded_by, "predecessor": predecessor, "intake": trig.intake}
    # W3C trace context from the door (data only: no span is opened here). Kept only when its
    # traceparent parses; its tracestate is re-validated. A case from an older BFF has no key.
    trace_context = _kept_trace_context(request.get("trace_context"))
    if trace_context is not None:
        case["trace_context"] = trace_context
    await _record(ctx, case, frm=None, outcome="received", to="received", by="system",
                  at_name="at_received")
    # THE ORIGINAL EVENT IS REVISION 1 (SDK ``ArtifactRevision``). ``input_revisions`` is the
    # chain as THIS CASE READ it: a refresh appends what it read; the instance sees the newest.
    current: Optional[dict] = None
    rev1: Optional[dict] = None
    if intake["provenance"] is not None:
        rev1 = _terminal(lambda: R.first_revision(
            case["transitions"][-1]["at"], intake["provenance"]).model_dump(), 400)()
        case["input_revisions"] = [rev1]
        current = _input_of(rev1, case_id)
    ctx.set("case", case)

    # ── TRIAGE: one open case per episode ───────────────────────────────────────────────────
    if episode:
        # The holder's claim plants revision 1 as the chain's head, so a push appends after it,
        # and records who seeded the holder, so an attach can refuse another delegate.
        owner = await ctx.object_call(claim, key=episode, arg={
            "case_id": case_id, "head": {"revision": rev1, "facts": facts},
            "seeded_by": seeded_by})
        if owner != case_id:
            # The race fallback: this occurrence saw no holder at the door. Record it on the
            # holder too, under the same rule as the door's: a delegate attaches only to a case
            # it seeded. A refused one is not attached, and its case does not name the holder.
            att = await ctx.object_call(attach, key=episode, arg={
                "event_id": case_id, "received_at": case["transitions"][-1]["at"],
                "ingest_id": None, "seeded_by": seeded_by})
            if att.get("refused"):
                await _record(ctx, case, frm="received", outcome=att["refused"], to="failed",
                              by="system", reason=f"episode {episode} is open in a case this "
                              "delegate did not seed", at_name="at_attach_refused")
                return {"case_id": case_id, "status": "FAILED",
                        "transitions": case["transitions"]}
            await _record(ctx, case, frm="received", outcome="duplicate", to="attached",
                          by="system", reason=f"episode {episode} is open in case {owner}",
                          at_name="at_attached")
            return {"case_id": case_id, "status": "ATTACHED", "attached_to": owner,
                    "transitions": case["transitions"]}
    await _record(ctx, case, frm="received", outcome="triaged", to="triaged", by="system",
                  at_name="at_triaged")

    try:
        sel = await ctx.run("select", _terminal(lambda: R.select(trig, flat), 422))
        definition_id = sel["then"]
        await _record(ctx, case, frm="triaged", outcome="selected", to=definition_id,
                      by="system", reason=f"{sel['table']} row {sel['row']}",
                      at_name="at_selected")

        outputs: dict = {}
        chain: list = []
        for n in range(1, MAX_INSTANCES + 1):
            instance = _child_key(case_id, n)
            # THE CASE'S OWN IDENTITY travels with every instance, so a record an instance emits
            # can name the case it belongs to as well as the definition that emitted it.
            ctx.set(f"instance:{n}", {"definition_id": definition_id, "trigger": facts,
                                      "outputs": outputs, "approval_chain": chain,
                                      "case": {"case_id": case_id, "trigger": name},
                                      "input": dict(current or {})})
            case["instances"].append({"n": n, "instance_id": instance,
                                      "definition_id": definition_id})
            ctx.set("case", case)

            env = await ctx.workflow_call(run, key=instance, arg={"child_of": case_id, "n": n})
            outputs = env.get("outputs") or {}
            chain = env.get("approval_chain") or []

            term = R.termination_facts(flat, env, definition_id, case["transitions"])
            nxt = await ctx.run(f"chain_{n}", _terminal(lambda: R.chain(definition_id, term), 422))
            step = (outputs.get(definition_id) or {}).get(env.get("outcome_step_id")) or {}
            by = step.get("acted_by")
            deciding = next((r.get("kind") for r in env.get("step_results") or []
                             if r.get("step_id") == env.get("outcome_step_id")), None)
            if not by and deciding == "emit":
                # THE APPROVAL IS THE RELEASE (ruled 2026-10-28): an emit that disposes acts on
                # the approval chain that reached it, so its actor is that chain's last approver,
                # not "system". A timer or a system step still has none.
                by = next((e.get("approver_sub") for e in reversed(chain)
                           if e.get("approver_sub")), None)
            refreshed: dict = {}
            if nxt.get("refresh_input") and not nxt["terminal"]:
                fresh = await _refresh(ctx, trig, case, episode, current, facts, n)
                if fresh:
                    facts, flat, current = fresh["facts"], fresh["flat"], fresh["current"]
                refreshed = {"input_revision": current["revision"]}
            await _record(
                ctx, case, frm=definition_id, outcome=env.get("outcome"), to=nxt["then"],
                # WHO: the actor the gate VERIFIED for the deciding step; a timer or a system
                # step has none, and the record says so rather than borrowing the trigger's.
                by=by or "system", reason=step.get("comments") or None,
                at_name=f"at_{n}", instance_id=instance,
                decided_by=f"{nxt['table']} row {nxt['row']}", **refreshed)
            if nxt["terminal"] and episode:
                # OPEN MEANS "NOT AT A TERMINAL STAGE", NEVER "A WORKFLOW IS ALIVE" (ruled
                # 2026-11-10). The episode is freed the moment a table names a terminal, before the
                # record, stamp and summary writes, so nothing this case still does after its
                # terminal can hold the episode. Releasing after the loop made "open" mean "the
                # run has not returned": October's released case held its episode for 12 days on
                # an instance that never ended, and the walk's new occurrence attached to it.
                # Sealed by tests/test_an_occurrence_attaches_to_its_open_episode.py.
                ctx.object_send(release, key=episode, arg={"case_id": case_id})
            if env.get("outcome") == SEEDED_BY_STAMP_OUTCOME:
                # THE RECORD IS WRITTEN BEFORE THE STAMP, so the stamp finds it. Read off the
                # instance's own outbox through `outbox` (a shared handler of this workflow;
                # the instance has finished, its state is still there), not off `env["outputs"]`,
                # which keeps only the LAST record a step emitted.
                emitted = await ctx.workflow_call(
                    outbox, key=instance, arg={"channel": ACTION_RECORD_CHANNEL})
                if emitted:
                    on_behalf_of = case["seeded_by"] or next(
                        (e.get("approver_sub") for e in reversed(chain) if e.get("approver_sub")),
                        None)
                    if not on_behalf_of:
                        raise restate.TerminalError(
                            f"case {case_id} released with an action record and neither a "
                            "seeding delegate nor an approver to write it on behalf of",
                            status_code=422)
                    for i, item in enumerate(emitted, start=1):
                        await ctx.run(
                            f"write_action_record_{n}_{i}",
                            lambda rec=item["record"], who=on_behalf_of: _write_action_record(
                                case_id, rec, case["seeded_by"], who))
            if env.get("outcome") == SEEDED_BY_STAMP_OUTCOME and case["seeded_by"]:
                await ctx.run(f"stamp_seeded_by_{n}",
                              lambda: _stamp_seeded_by(case_id, case["seeded_by"]))
            if nxt["terminal"]:
                case["terminal"] = nxt["then"]
                ctx.set("case", case)
                await _summarize(ctx, case, state=case["terminal"],
                                 final_reason=case["transitions"][-1].get("reason"))
                break
            definition_id = nxt["then"]
        else:
            raise restate.TerminalError(
                f"case {case_id} opened {MAX_INSTANCES} instances without reaching a terminal -- "
                "a chaining cycle with no human in it", status_code=500)
    except restate.TerminalError as exc:
        # A FAILED CASE IS STILL A RECORD, and it frees its episode: a refusal that held the
        # episode would make every later event for that fault a silent duplicate. A failure after
        # the terminal sends it twice; `release` by a case that no longer holds is a no-op.
        await _record(ctx, case, frm=case["state"], outcome="failed", to="failed", by="system",
                      reason=str(exc), at_name="at_failed")
        await _summarize(ctx, case, state="failed", final_reason=str(exc))
        if episode:
            ctx.object_send(release, key=episode, arg={"case_id": case_id})
        raise

    return {"case_id": case_id, "status": "CLOSED", "terminal": case["terminal"],
            "transitions": case["transitions"], "approval_chain": chain}


def _input_of(revision: dict, case_id: str) -> dict:
    """What an instance sees of the revision it reads: ``input.revision`` is the chain's ``rev``."""
    return {"revision": revision["rev"], "event_id": case_id,
            "received_at": revision["received_at"], "supersedes": revision["supersedes"],
            "provenance": revision["provenance"]}


async def _refresh(ctx, trig, case: dict, episode: Optional[str], current: Optional[dict],
                   facts: dict, n: int) -> Optional[dict]:
    """The revision further along the case's chain than ``current``, or None.

    THE CHAIN IS ONE LIST, HELD ON THE EPISODE: the holder's claim planted revision 1, and every
    push (``keep_revision``) appends the next ``ArtifactRevision`` after the head. So the newest
    is the head, by ``rev`` -- no sort, no tie-break: ``next_revision`` refuses a receipt earlier
    than the head's, so chain order IS receipt order (the ordering ruled 2026-10-03). A pull, when
    a trigger can declare one (``Trigger.refresh``), appends the same way. The revision read passes
    intake again and must stay in the case's episode: ``keep_revision`` is reachable on the
    ingress, so what was kept is never trusted as checked."""
    R = _routing()
    case_id = case["case_id"]
    if current is None:
        raise restate.TerminalError(
            f"a row refreshes the input of case {case_id!r}, whose trigger {case['trigger']!r} "
            "keeps no revision chain", status_code=500)
    kept = (await ctx.object_call(newest_revision, key=episode, arg={"case_id": case_id})
            if episode else None)
    best = await ctx.run(f"newest_{n}", _terminal(
        lambda: R.newer_revision(current["revision"], kept), 500))
    if best is None:
        return None
    flat = await ctx.run(f"refresh_{n}", _terminal(
        lambda: R.check_revision(trig, best["facts"], case_id, episode), 422))
    case["input_revisions"].append(best["revision"])
    return {"facts": best["facts"], "flat": flat,
            "current": _input_of(best["revision"], case_id)}


# ── ONE INSTANCE ────────────────────────────────────────────────────────────────────────────

async def _run_instance(ctx: WorkflowContext, request: dict) -> dict:
    case_id = str(request.get("child_of") or "")
    n = request.get("n")
    if not case_id or not isinstance(n, int) or isinstance(n, bool) or ctx.key() != _child_key(case_id, n):
        raise restate.TerminalError(
            f"instance key {ctx.key()!r} is not instance {n!r} of case {case_id!r}",
            status_code=400)
    spec = await ctx.workflow_call(instance_spec, key=case_id, arg={"n": n})
    if not spec:
        raise restate.TerminalError(
            f"case {case_id!r} opened no instance {n} -- an instance runs only what its case chose",
            status_code=403)

    def _load():
        try:
            from workflow_definition import (  # type: ignore[no-redef]
                UnboundPlaceholder, bind_placeholders, get_workflow_definition)
        except ImportError:  # pragma: no cover — import path differs by runtime
            from agent_fleet.restate_analyst.workflow_definition import (
                UnboundPlaceholder, bind_placeholders, get_workflow_definition)
        try:
            wf = get_workflow_definition(spec["definition_id"])
        except Exception as exc:  # noqa: BLE001
            raise restate.TerminalError(
                f"this case chose {spec['definition_id']!r} and this runtime cannot load it: "
                f"{said(exc)}", status_code=500) from exc
        # EVERY SINGLE AWAIT DECLARES ITS KIND. `/act` keys the decision's vocabulary and reason
        # on the row's kind; a case runner has no caller to supply one, and a shared default
        # would put every case's answers under one gate (the HAZ-1003 defect, generalised).
        undeclared = [s.id for s in wf.steps if s.kind == "human_await"
                      and s.completion.mode != "grouped" and not s.task_kind]
        if undeclared:
            raise restate.TerminalError(
                f"{wf.id}: human_await step(s) {undeclared} declare no task_kind; the case runner "
                "registers no row under a kind nobody declared", status_code=500)
        # A DIRECT CALL'S ENDPOINT IS DEPLOYMENT WIRING, BOUND HERE, AT ADMISSION. Nothing else on
        # this path binds it, so `{origin_write_endpoint}` reached the HTTP client verbatim and
        # the write failed as an unusable URL -- after `resolution` had already emitted. Bound
        # from CONFIG ONLY, never from the trigger: the call carries the case runner's own bearer
        # token, and a fact on an event must not choose where that token is sent.
        bound = wf.model_dump(mode="json")
        for st in bound["steps"]:
            if st["kind"] == "direct_call":
                try:
                    st["endpoint"] = bind_placeholders(
                        {"id": wf.id, "endpoint": st["endpoint"]}, {})["endpoint"]
                except UnboundPlaceholder as exc:
                    raise restate.TerminalError(
                        f"step {st['id']!r}: {exc}", status_code=500) from exc
        return bound

    definition = await ctx.run("definition", _load)
    return await _main()._run_definition(
        ctx, ctx.key(), definition, spec["trigger"],
        workflow_service="WorkflowRunner", from_registry=True,
        outputs=spec["outputs"], approval_chain=spec["approval_chain"], case=spec.get("case"),
        case_input=spec.get("input"))


# ── HANDLERS ────────────────────────────────────────────────────────────────────────────────

@workflow_runner.handler()
async def instance_spec(ctx: WorkflowSharedContext, request: dict) -> Optional[dict]:
    """What the case opened as instance ``n`` -- read by the instance, written only by ``run``."""
    return await ctx.get(f"instance:{int(request['n'])}")


@workflow_runner.handler()
async def task_opened(ctx: WorkflowSharedContext, request: dict) -> dict:
    """An instance of this case registered a human task: record its id as the case's opened task.

    The id is minted where the instance registers it; this is how the case learns it without
    anyone deriving `{case}~n:step`. The FIRST task wins; later calls change nothing."""
    held = await _hold_opened_task(ctx, {"task_id": str(request["task_id"])})
    return {"task_id": held["task_id"]}


@workflow_runner.handler()
async def opened_task(ctx: WorkflowSharedContext, request: Any = None) -> dict:
    """The id of the first task this case opened, as the instance minted it; ``{"task_id": None}``
    when the case ended without opening one. Waits for either -- the door asks the case, it never
    derives the id."""
    return await ctx.promise(OPENED_TASK, type_hint=dict).value()


@workflow_runner.handler()
async def opened_task_now(ctx: WorkflowSharedContext, request: Any = None) -> dict:
    """What the case holds for its opened task right now, and never a wait.

    ``{"task_id": "<id>"}`` once an instance registered one, ``{"task_id": None}`` once the case
    ended without one, ``{"pending": True}`` while the promise is unresolved. It exists because an
    HTTP timeout does not cancel a Restate invocation: a caller of ``opened_task`` that gives up
    leaves its ``.value()`` waiter suspended for ever on a case that never resolves. This reads
    with ``.peek()`` and returns at once. ``opened_task`` stays for callers built before it."""
    held = await ctx.promise(OPENED_TASK, type_hint=dict).peek()
    if held is not None:
        return held
    return {"pending": True}


@workflow_runner.handler()
async def approve(ctx: WorkflowSharedContext, request: dict) -> dict:
    """Resolve a human await on an instance -- the one shared gate, ``main._approve_impl``."""
    return await _main()._approve_impl(ctx, request)


@workflow_runner.handler()
async def signal(ctx: WorkflowSharedContext, request: dict) -> dict:
    """Resolve a ``signal_await`` -- a system's answer. The vocabulary check is HERE because no
    task row stands in front of a signal: ``accepts`` was journalled by the await itself."""
    m = _main()
    name = str(request.get("signal") or "")
    accepts = await ctx.get(m._signal_accepts_key(name))
    if not accepts:
        raise restate.TerminalError(
            f"the signal asked for, {unlisted(name)}, is not awaited on {ctx.key()!r}", status_code=403)
    status = request.get("status")
    if status not in accepts:
        raise restate.TerminalError(
            f"signal {name!r} accepts {accepts}, not {unlisted(status)}", status_code=400)
    if status in (await ctx.get(m._signal_reason_key(name)) or []) \
            and not str(request.get("comments") or "").strip():
        raise restate.TerminalError(
            f"signal {name!r} answered {status!r} needs a reason (the definition's "
            "`reason_required`); the case carries it onto the next hop", status_code=400)
    # R-089: no caller sends `acted_via` into a signal today (it answers a system, not a
    # delegated human act), but the field is wired through so the one authority gate stays
    # one enforcement point rather than drifting between its two callers.
    acted_by = await m._authorize_resolution(ctx, name, request.get("acted_by"), request.get("acted_via"))
    await ctx.promise(name, type_hint=dict).resolve(
        {"status": status, "comments": request.get("comments", ""), "acted_by": acted_by})
    return {"signal": name, "status": status}


def _kept_trace_context(raw: Any) -> Optional[dict]:
    """The door's `trace_context`, or None when its traceparent is absent or invalid."""
    if not isinstance(raw, dict):
        return None
    tp = raw.get("traceparent")
    if not isinstance(tp, str) or parse_traceparent(tp) is None:
        return None
    ts = raw.get("tracestate")
    return {"traceparent": tp.strip(),
            "tracestate": parse_tracestate(ts) if isinstance(ts, str) else None}


@workflow_runner.handler()
async def case(ctx: WorkflowSharedContext, request: Any = None) -> Optional[dict]:
    """The case record: state, transitions (from, outcome, to, by, at, reason), instances."""
    return await ctx.get("case")


@workflow_runner.handler()
async def revise(ctx: WorkflowSharedContext, request: dict) -> dict:
    """A NEWER PICTURE OF THE EVENT THIS CASE OPENED ON -- the same event_id, sent again.

    Restate runs a workflow key once, so a repeat event_id cannot start a second case; it arrives
    here instead. It passes the same intake as the original, must stay in the case's episode, and
    is kept on the episode as revision k (the original is 1). Nothing reads it until a chaining
    row says ``refresh_input``: a revision never changes an instance already running."""
    R = _routing()
    case_id = ctx.key()
    case = await ctx.get("case")
    if not case:
        raise restate.TerminalError(f"no case {case_id!r} to revise", status_code=404)
    if not case.get("episode"):
        raise restate.TerminalError(
            f"case {case_id!r}'s trigger declares no episode, so a revision has nowhere to be kept",
            status_code=409)
    facts = request.get("facts")

    def _intake():
        R.check_revision(R.load_trigger(case["trigger"]), facts, case_id, case["episode"])
    await ctx.run("revise_intake", _terminal(_intake, 400))
    at = await ctx.run("revise_at", _main()._now_iso)
    # THIS revision's own provenance (a push is obtained apart from the event it revises) is
    # validated where the chain is kept: keep_revision refuses a bad block with the same 400.
    # Validating it here too was measured redundant (2026-10-06: no arm could tell).
    return await ctx.object_call(keep_revision, key=case["episode"], arg={
        "case_id": case_id, "facts": facts, "received_at": at,
        "provenance": request.get("provenance")})


@workflow_runner.handler()
async def outbox(ctx: WorkflowSharedContext, request: dict) -> list:
    """What an instance has emitted on a channel. Read on the INSTANCE, which is where the
    emitting step waits for its answer; each record names the instance an answer goes to."""
    return list(await ctx.get(f"outbox:{request.get('channel')}") or [])


@case_episode.handler()
async def claim(ctx: ObjectContext, request: dict) -> str:
    """The open case for this episode: the caller's, if none was open. The caller that becomes
    the holder plants its revision 1 as the head of the episode's chain, and records who seeded
    it (`holder`: the delegate, or None for a person's case) for `attach` to compare against."""
    cur = await ctx.get("open")
    if cur:
        return cur
    ctx.set("open", request["case_id"])
    ctx.set("revision", request.get("head"))
    ctx.set("holder", {"seeded_by": request.get("seeded_by")})
    return request["case_id"]


@case_episode.handler()
async def release(ctx: ObjectContext, request: dict) -> None:
    """Close the episode -- only by the case that holds it -- and drop its chain, which belongs
    to that case: the next case on this episode opens on its own event, as revision 1. It
    remembers WHICH case closed last (`last_closed`: a case that closed and one that failed both
    reach here), so the next occurrence names it as its predecessor. The occurrences recorded
    against the case (`occurrences:{case}`) outlive the close: they are the case's history."""
    if await ctx.get("open") == request.get("case_id"):
        ctx.clear("open")
        ctx.clear("revision")
        ctx.clear("holder")
        ctx.set("last_closed", request["case_id"])


@case_episode.handler()
async def attach(ctx: ObjectContext, request: dict) -> dict:
    """An occurrence of this episode arrives. While a case holds the episode it ATTACHES: the
    occurrence is recorded under the holder (`occurrences:{holder}`, once per `event_id`, so the
    same occurrence twice is one entry) and no case opens. With none open it claims nothing and
    answers the last closed case, which the new case names as its `predecessor`; the run still
    claims at triage. A case is never recorded as its own occurrence.

    A DELEGATE ATTACHES ONLY TO A CASE IT SEEDED. `seeded_by` is the door's: the caller when it is
    a declared delegate, None for a person. A delegate whose id is not the holder's seeder --
    another delegate's case, or a person's -- records nothing and is answered `refused`, without
    the holder's id. A person attaches as #283 ruled."""
    event_id = request.get("event_id")
    if not isinstance(event_id, str) or not event_id.strip():
        raise restate.TerminalError(
            f"attach needs a non-blank event_id; got {got(event_id)}", status_code=400)
    seeded_by = request.get("seeded_by")
    if seeded_by is not None and (not isinstance(seeded_by, str) or not seeded_by.strip()):
        raise restate.TerminalError(
            f"seeded_by must be a non-blank string or absent; got {got(seeded_by)}", status_code=400)
    holder = await ctx.get("open")
    if not holder:
        return {"attached_to": None, "predecessor": await ctx.get("last_closed")}
    if holder != event_id:
        if seeded_by is not None and seeded_by != await _holder_seeded_by(ctx, holder):
            return {"attached_to": None, "predecessor": None, "refused": NOT_THE_SEEDER}
        seen = list(await ctx.get(f"occurrences:{holder}") or [])
        if not any(o.get("event_id") == event_id for o in seen):
            seen.append({"event_id": event_id, "received_at": request.get("received_at"),
                         "ingest_id": request.get("ingest_id")})
            ctx.set(f"occurrences:{holder}", seen)
    return {"attached_to": holder, "predecessor": None}


async def _holder_seeded_by(ctx: ObjectContext, holder: str) -> Optional[str]:
    """Who seeded the open case. `claim` records it; an episode claimed before it did is read
    once from the holder's own case record and kept, so an older open case is compared on its
    real seeder rather than refused or admitted on a guess."""
    rec = await ctx.get("holder")
    if rec is None:
        held = await ctx.workflow_call(case, key=holder, arg=None)
        rec = {"seeded_by": (held or {}).get("seeded_by")}
        ctx.set("holder", rec)
    return rec.get("seeded_by")


@case_episode.handler()
async def keep_revision(ctx: ObjectContext, request: dict) -> dict:
    """Append a pushed revision to the chain of the case holding this episode, as the SDK's
    ``ArtifactRevision`` after the head. A closed case, or another case's event, keeps nothing:
    its refresh would never read it, or would read the wrong one. A ``received_at`` before the
    head's, a missing provenance or facts that are not the event are refused HERE: this handler
    is reachable on the ingress, and the same value refused at the refresh would fail the case."""
    holder = await ctx.get("open")
    asked = request.get("case_id")
    if not holder or holder != asked:
        named = repr(asked) if isinstance(asked, str) and asked.strip() else f"({got(asked)})"
        raise restate.TerminalError(
            f"case {named} does not hold this episode (open: {holder!r}); "
            "a revision is kept only for the open case", status_code=409)
    head = await ctx.get("revision")
    if not head or not head.get("revision"):
        raise restate.TerminalError(
            f"case {holder!r} holds this episode with no revision 1 to append after",
            status_code=409)
    if not isinstance(request.get("facts"), dict):
        raise restate.TerminalError(
            f"a revision carries the event's facts; got {type(request.get('facts')).__name__}",
            status_code=400)
    rev = _terminal(lambda: _routing().next_revision(
        head["revision"], request.get("received_at"), request.get("provenance")), 400)()
    ctx.set("revision", {"revision": rev.model_dump(), "facts": request["facts"]})
    return {"case_id": holder, "revision": rev.rev}


@case_episode.handler()
async def newest_revision(ctx: ObjectContext, request: dict) -> Optional[dict]:
    """The head of this episode's chain (``{revision, facts}``), else None. IT IS THE HOLDER'S
    BY CONSTRUCTION: only the holder plants or appends one (``claim``, ``keep_revision``),
    ``release`` drops it with the episode, and only the holder refreshes -- an attached case
    returns before it runs anything."""
    return await ctx.get("revision")
