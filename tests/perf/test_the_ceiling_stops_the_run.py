"""AN ANSWER THAT HITS ITS CEILING STOPS ITS DAGSTER RUN (architect, 2026-11-30).

Before: the stream gave up after 900 s, sent the person an error, and left the run going. The run
held one of Dagster's two slots, and its engine went on working, for a card nobody could see.

Driven through the real `_generate_dagster_stream_inner` with Dagster scripted at the helper seams;
the mutation is checked against Dagster's own schema. THE CONTROL is every other end of the stream:
none of them stops a run.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from tests.perf.test_a_failed_run_ends_with_a_card import (  # noqa: F401  (fixtures by name)
    ALICE, ANSWER, RUN, TOKEN, TRACE, _dagster, _drive, _of, _parse, _RealAsyncClient, _req, base,
    stubbed_stream,
)
from tests.perf.test_a_stalled_durable_answer_ends_with_a_card import (  # noqa: F401
    PLAN, _durable, clock,
)

import iagent.gateway as gw  # noqa: E402

_REAL_SLEEP = asyncio.sleep


@pytest.fixture
def stops(monkeypatch):
    got = []

    async def _stop(run_id):
        got.append(run_id)
        return True

    monkeypatch.setattr(gw, "_terminate_run", _stop, raising=False)
    return got


@pytest.fixture
def closed(base, monkeypatch):
    """The runs whose vault entry was closed, and the state the entry was in."""
    got = []
    real = gw.VAULT.close

    def _close(run_id):
        got.append((run_id, gw.VAULT.state(run_id)))
        real(run_id)

    monkeypatch.setattr(gw.VAULT, "close", _close)
    return got


async def _settle():
    for _ in range(20):
        await _REAL_SLEEP(0)


# the ceiling -----------------------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["STARTED", "STARTING", "QUEUED", None])
async def test_a_run_still_going_at_the_ceiling_is_stopped_once(base, stops, closed, monkeypatch, status):
    _dagster(monkeypatch, status=status, steps=[])
    pairs = _parse(await _drive())
    await _settle()
    assert stops == [RUN]
    assert closed == [(RUN, "live")] and gw.VAULT.state(RUN) is None
    assert [e["cause"] for e in _of(pairs, "pipeline_error")] == ["ui_payload_timeout"]
    assert not _of(pairs, "final_payload")


@pytest.mark.asyncio
async def test_the_run_gets_all_of_its_ceiling_first(base, stops, monkeypatch):
    _dagster(monkeypatch, status="STARTED", steps=[])
    polls = []

    async def _status(rid):
        polls.append(list(stops))
        return {"status": "STARTED"}

    monkeypatch.setattr(gw, "_get_run_status", _status)
    await _drive()
    await _settle()
    assert len(polls) == 900 and not any(polls) and stops == [RUN]


@pytest.mark.asyncio
async def test_a_stop_that_hangs_does_not_hold_the_error_back(base, monkeypatch):
    _dagster(monkeypatch, status="STARTED", steps=[])
    asked = []

    async def _hang(run_id):
        asked.append(run_id)
        await asyncio.Event().wait()

    monkeypatch.setattr(gw, "_terminate_run", _hang, raising=False)
    pairs = _parse(await asyncio.wait_for(_drive(), 30))
    await _settle()
    assert asked == [RUN]
    assert [e["cause"] for e in _of(pairs, "pipeline_error")] == ["ui_payload_timeout"]
    for task in list(gw._STOPPING_RUNS):
        task.cancel()
    await _settle()
    assert not gw._STOPPING_RUNS


@pytest.mark.asyncio
async def test_a_person_who_leaves_at_the_error_does_not_take_the_stop_with_them(base, monkeypatch):
    _dagster(monkeypatch, status="STARTED", steps=[])
    began, go, done = asyncio.Event(), asyncio.Event(), []

    async def _slow(run_id):
        began.set()
        await go.wait()
        done.append(run_id)

    monkeypatch.setattr(gw, "_terminate_run", _slow, raising=False)

    async def person():
        async for ev in gw._generate_dagster_stream_inner(
                _req(), trace_id=TRACE, user_email=ALICE, caller_token=TOKEN):
            if "ui_payload_timeout" in ev:
                await asyncio.Event().wait()

    task = asyncio.ensure_future(person())
    await asyncio.wait_for(began.wait(), 30)
    assert gw._STOPPING_RUNS
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    go.set()
    await _settle()
    assert done == [RUN] and not gw._STOPPING_RUNS


# every other end -------------------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["SUCCESS", "FAILURE", "CANCELED", "BUSY"])
async def test_the_CONTROL_a_run_that_ended_is_not_stopped(base, stops, closed, monkeypatch, status):
    _dagster(monkeypatch, status=status, steps=[], payload={"payload": ANSWER})
    await _drive()
    await _settle()
    assert stops == [] and [r for r, _ in closed] == [RUN]


@pytest.mark.asyncio
async def test_the_CONTROL_a_person_who_leaves_early_stops_nothing(base, stops, monkeypatch):
    """Leaving is not the ceiling: what happens to the run then is unchanged."""
    _dagster(monkeypatch, status="STARTED", steps=[])
    polls = []

    async def _status(rid):
        polls.append(rid)
        await _REAL_SLEEP(0)
        return {"status": "STARTED"}

    monkeypatch.setattr(gw, "_get_run_status", _status)
    task = asyncio.ensure_future(_drive())
    while len(polls) < 5:
        await _REAL_SLEEP(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await _settle()
    assert stops == [] and len(polls) < 900


@pytest.mark.asyncio
async def test_a_durable_answer_at_its_ceiling_closes_its_token_and_stops_no_dagster_run(
        base, clock, stops, monkeypatch):
    monkeypatch.setenv("IAGENT_DURABLE_STALL_S", "100000")
    reads = _durable(monkeypatch, lambda now, n: {
        "status": "STARTED", "events": [], "steps": [{**PLAN, "endTime": float(n)}], "result": None},
        clock=clock)
    pairs = _parse(await _drive())
    await _settle()
    assert [e["cause"] for e in _of(pairs, "pipeline_error")] == ["ui_payload_timeout"]
    assert reads["vault_while_running"] == "live" and gw.VAULT.state(reads["rid"]) is None
    assert stops == [] and not hasattr(gw._answer_backend(), "stop")


# the mutation ----------------------------------------------------------------------------------------

def _answering(monkeypatch, *answers):
    asked, left, waits = [], list(answers), []

    def h(req):
        asked.append((str(req.url), json.loads(req.content)))
        got = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(got, Exception):
            raise got
        status, body = got
        return httpx.Response(status, content=body)

    async def _sleep(s=0, *a, **k):
        waits.append(s)

    monkeypatch.setattr(gw.httpx, "AsyncClient", lambda **kw: _RealAsyncClient(
        transport=httpx.MockTransport(h), timeout=kw["timeout"]))
    monkeypatch.setattr(gw.asyncio, "sleep", _sleep)
    return asked, waits


def _said(typename, **more):
    return 200, json.dumps({"data": {"terminateRun": {"__typename": typename, **more}}}).encode()


OK = _said("TerminateRunSuccess")


def test_the_stop_asks_dagster_for_this_run_and_no_other(monkeypatch):
    asked, waits = _answering(monkeypatch, OK)
    assert asyncio.run(gw._terminate_run(RUN)) is True
    [(url, body)] = asked
    assert url == f"{gw._DAGSTER_WEBSERVER_URL}/graphql"
    assert body == {"query": gw._TERMINATE_RUN, "variables": {"runId": RUN}} and waits == []


def test_the_mutation_is_one_dagster_accepts_and_lets_the_run_stop_itself():
    from dagster_webserver.webserver import DagsterWebserver

    served = DagsterWebserver.build_graphql_schema(None)       # what the webserver answers with
    schema = served.graphql_schema
    call = "terminateRun(runId: $runId)"
    assert gw._TERMINATE_RUN.count(call) == 1
    skipped = gw._TERMINATE_RUN.replace(call, call + " @skip(if: true)")      # checked, never run
    result = served.execute(skipped, variables={"runId": RUN})
    assert result.errors is None and result.data == {}
    field = schema.mutation_type.fields["terminateRun"]
    # `terminateRun` also takes a policy that writes CANCELED at once and stops nothing.
    assert "terminatePolicy" in field.args and "olicy" not in gw._TERMINATE_RUN
    said = {t.name for t in schema.get_possible_types(field.type.of_type)}
    assert "TerminateRunSuccess" in said and len(said) > 1
    for name in said - {"TerminateRunSuccess"}:
        assert f"... on {name} {{ message }}" in gw._TERMINATE_RUN


@pytest.mark.parametrize("first", [
    httpx.ConnectError("no"), (503, OK[1]), (200, b""),
    (200, b'{"errors": [{"message": "x"}]}'), _said("PythonError", message="x"),
], ids=["unreachable", "503", "empty", "graphql-error", "python-error"])
def test_a_stop_that_was_not_taken_is_asked_again(monkeypatch, first):
    asked, waits = _answering(monkeypatch, first, OK)
    assert asyncio.run(gw._terminate_run(RUN)) is True
    assert len(asked) == 2 and waits == [1]


@pytest.mark.parametrize("always", [
    httpx.ConnectError("no"), (200, b"[]"), _said("TerminateRunFailure", message="it ended")],
    ids=["unreachable", "not-an-object", "refused"])
def test_a_stop_never_taken_is_logged_and_never_raises(monkeypatch, caplog, always):
    asked, waits = _answering(monkeypatch, always)
    with caplog.at_level("INFO"):
        assert asyncio.run(gw._terminate_run(RUN)) is False
    assert len(asked) == 3 and waits == [1, 2]
    [line] = [r for r in caplog.records if RUN in r.getMessage()]
    assert line.levelname == "ERROR" and "NOT stopped" in line.getMessage()
