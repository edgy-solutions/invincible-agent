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
from pathlib import Path

import httpx
import pytest
import yaml

from tests.perf.test_a_failed_run_ends_with_a_card import (  # noqa: F401  (fixtures by name)
    ALICE, ANSWER, RUN, TOKEN, TRACE, _dagster, _drive, _of, _parse, _RealAsyncClient, _req, base,
    stubbed_stream,
)
from tests.perf.test_a_stalled_durable_answer_ends_with_a_card import (  # noqa: F401
    PLAN, _durable, clock,
)

import iagent.gateway as gw  # noqa: E402

_REAL_SLEEP = asyncio.sleep
ROOT = Path(__file__).resolve().parents[2]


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

asked_within: list = []               # the timeouts each ask in the test was sent with


def _answering(monkeypatch, *answers):
    asked, left, waits, limits = [], list(answers), [], asked_within
    limits.clear()

    def h(req):
        asked.append((str(req.url), json.loads(req.content)))
        limits.append(set(req.extensions["timeout"].values()))
        got = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(got, Exception):
            raise got
        status, body = got
        return httpx.Response(status, content=body)

    async def _sleep(s=0, *a, **k):
        waits.append(s)
        if len(waits) > 1_000:
            pytest.fail("the stop never gives up")

    monkeypatch.setattr(gw.httpx, "AsyncClient", lambda **kw: _RealAsyncClient(
        transport=httpx.MockTransport(h), timeout=kw["timeout"]))
    monkeypatch.setattr(gw.asyncio, "sleep", _sleep)
    return asked, waits


def _refused(status, message=None):
    """What Dagster answers when it does not stop a run: the run's status BEFORE the stop, and why."""
    return _said("TerminateRunFailure", run={"status": status},
                 message=message or f"could not be terminated due to having status {status}.")


def _said(typename, **more):
    return 200, json.dumps({"data": {"terminateRun": {"__typename": typename, **more}}}).encode()


OK = _said("TerminateRunSuccess")


def test_the_stop_asks_dagster_for_this_run_and_no_other(monkeypatch):
    asked, waits = _answering(monkeypatch, OK)
    assert asyncio.run(gw._terminate_run(RUN)) is True
    [(url, body)] = asked
    assert url == f"{gw._DAGSTER_WEBSERVER_URL}/graphql"
    assert body == {"query": gw._TERMINATE_RUN, "variables": {"runId": RUN}} and waits == []
    assert asked_within == [{gw._STOP_READ_S}]


def test_the_stop_listens_for_longer_than_dagster_waits_for_the_runs_process():
    """Else a code location that hangs is read as a stop: CANCELING is already written."""
    from dagster._grpc.client import DEFAULT_GRPC_TIMEOUT

    assert gw._STOP_READ_S > DEFAULT_GRPC_TIMEOUT == 60
    waits = {}
    for name in ("values.yaml", "values-sandbox.yaml"):
        values = yaml.safe_load((ROOT / "helm/invincible-agent" / name).read_text(encoding="utf-8"))
        waits[name] = values["dagster"].get("grpcTimeoutSeconds")
        assert not _sets_dagsters_wait(values), f"{name} sets the wait where this test does not read it"
    assert waits["values-sandbox.yaml"], "the sandbox sets no wait, so this compares nothing"
    for name, wait in waits.items():
        assert gw._STOP_READ_S > (wait or DEFAULT_GRPC_TIMEOUT), (name, wait)


def _sets_dagsters_wait(values) -> bool:
    """Is Dagster's wait set by its environment name, anywhere in these values?"""
    if isinstance(values, dict):
        return any(str(k).startswith("DAGSTER_GRPC_TIMEOUT") or _sets_dagsters_wait(v)
                   for k, v in values.items())
    if isinstance(values, list):
        return any(str(v).startswith("DAGSTER_GRPC_TIMEOUT") or _sets_dagsters_wait(v) for v in values)
    return False


def test_the_CONTROL_a_wait_set_by_its_environment_name_is_seen():
    assert _sets_dagsters_wait({"a": {"env": {"DAGSTER_GRPC_TIMEOUT_SECONDS": "300"}}})
    assert _sets_dagsters_wait({"a": [{"name": "DAGSTER_GRPC_TIMEOUT_SECONDS", "value": "300"}]})
    assert not _sets_dagsters_wait({"dagster": {"grpcTimeoutSeconds": 180}})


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
        assert f"... on {name} {{ message " in gw._TERMINATE_RUN
    assert "... on TerminateRunFailure { message run { status } }" in gw._TERMINATE_RUN


def test_the_statuses_the_stop_reads_are_dagsters():
    """Read from Dagster, so a status it adds or renames is a red here."""
    from dagster import DagsterRunStatus
    from dagster._core.storage.dagster_run import CANCELABLE_RUN_STATUSES, FINISHED_STATUSES

    every = {s.value for s in DagsterRunStatus}
    cancelable = {s.value for s in CANCELABLE_RUN_STATUSES}
    assert cancelable == {"STARTED", "QUEUED"}
    assert set(gw._RUN_OVER) == {s.value for s in FINISHED_STATUSES}
    assert set(gw._RUN_STARTING) == every - cancelable - set(gw._RUN_OVER) - {"CANCELING", "MANAGED"}


def test_the_wait_for_a_start_outlasts_dagsters_own():

    values = yaml.safe_load((ROOT / "helm/invincible-agent/values.yaml").read_text(encoding="utf-8"))
    monitoring = values["dagster"]["runMonitoring"]
    assert monitoring["enabled"] is True
    assert gw._STOP_STARTING_POLL_S * gw._STOP_STARTING_TRIES >= (
        monitoring["startTimeoutSeconds"] + monitoring["pollIntervalSeconds"])


@pytest.mark.parametrize("first", [
    httpx.ConnectError("no"), (503, OK[1]), (200, b""),
    (200, b'{"errors": [{"message": "x"}]}'), _said("PythonError", message="x"),
], ids=["unreachable", "503", "empty", "graphql-error", "python-error"])
def test_a_stop_that_was_not_taken_is_asked_again(monkeypatch, first):
    asked, waits = _answering(monkeypatch, first, OK)
    assert asyncio.run(gw._terminate_run(RUN)) is True
    assert len(asked) == 2 and waits == [1]


def _only_line(caplog):
    [line] = [r for r in caplog.records if RUN in r.getMessage()]
    return line.levelname, line.getMessage()


@pytest.mark.parametrize("starting", ["STARTING", "NOT_STARTED"])
def test_a_run_that_is_starting_is_stopped_once_it_has_started(monkeypatch, caplog, starting):
    asked, waits = _answering(monkeypatch, *[_refused(starting)] * 9, OK)
    with caplog.at_level("INFO"):
        assert asyncio.run(gw._terminate_run(RUN)) is True
    assert len(asked) == 10 and waits == [gw._STOP_STARTING_POLL_S] * 9
    assert _only_line(caplog)[0] == "WARNING"


def test_a_run_that_never_starts_is_given_up_on_and_says_so(monkeypatch, caplog):
    asked, waits = _answering(monkeypatch, _refused("STARTING"))
    with caplog.at_level("INFO"):
        assert asyncio.run(gw._terminate_run(RUN)) is False
    assert waits == [gw._STOP_STARTING_POLL_S] * gw._STOP_STARTING_TRIES
    level, text = _only_line(caplog)
    assert level == "ERROR" and "NOT stopped" in text and "STARTING" in text
    assert f"after {len(asked)} tries" in text


def test_a_lost_answer_while_the_run_starts_does_not_use_up_the_tries(monkeypatch):
    lost = httpx.ReadTimeout("lost")
    asked, waits = _answering(
        monkeypatch, lost, lost, _refused("STARTING"), lost, lost, _refused("STARTING"), lost, lost, OK)
    assert asyncio.run(gw._terminate_run(RUN)) is True and len(asked) == 9
    poll = gw._STOP_STARTING_POLL_S
    assert waits == [1, 2, poll, 1, 2, poll, 1, 2]


def test_a_dagster_that_goes_away_while_the_run_starts_is_asked_three_more_times(monkeypatch):
    asked, waits = _answering(monkeypatch, _refused("STARTING"), httpx.ConnectError("no way in"))
    assert asyncio.run(gw._terminate_run(RUN)) is False
    assert len(asked) == 4 and waits == [gw._STOP_STARTING_POLL_S, 1, 2]


@pytest.mark.parametrize("status", ["CANCELING", "CANCELED", "SUCCESS", "FAILURE"])
def test_a_stop_taken_whose_answer_was_lost_is_not_called_NOT_stopped(monkeypatch, caplog, status):
    asked, _ = _answering(monkeypatch, httpx.ReadTimeout("lost"), _refused(status))
    with caplog.at_level("INFO"):
        assert asyncio.run(gw._terminate_run(RUN)) is True
    level, text = _only_line(caplog)
    assert len(asked) == 2 and level == "WARNING" and status in text and "NOT stopped" not in text
    # CANCELING is what Dagster wrote before it told the process, so it confirms no stop.
    assert ("not confirmed" in text) is (status == "CANCELING")
    assert ("needs no further stop" in text) is (status != "CANCELING")


@pytest.mark.parametrize("first", [
    _refused("STARTED", "Unable to terminate it"), _refused("QUEUED", "Unable to terminate it"),
    _said("PythonError", message="Unable to terminate it")], ids=["STARTED", "QUEUED", "python-error"])
def test_a_stop_dagster_could_not_deliver_is_NOT_stopped_though_it_wrote_CANCELING(
        monkeypatch, caplog, first):
    """Dagster writes CANCELING and then asks the run's process. When it cannot, the work goes on."""
    asked, waits = _answering(monkeypatch, first, _refused("CANCELING"))
    with caplog.at_level("INFO"):
        assert asyncio.run(gw._terminate_run(RUN)) is False
    level, text = _only_line(caplog)
    assert len(asked) == 3 and waits == [1, 2]
    assert level == "ERROR" and "NOT stopped" in text and "Unable to terminate it" in text


def test_a_run_that_ended_after_a_stop_failed_is_over(monkeypatch, caplog):
    _answering(monkeypatch, _refused("STARTED", "Unable to terminate it"), _refused("SUCCESS"))
    with caplog.at_level("INFO"):
        assert asyncio.run(gw._terminate_run(RUN)) is True
    assert _only_line(caplog)[0] == "WARNING"


@pytest.mark.parametrize("always, why", [
    (httpx.ConnectError("no way in"), "no way in"), ((200, b"[]"), "AttributeError"),
    (_refused("STARTED", "Unable to terminate it"), "TerminateRunFailure: Unable to terminate it"),
    (_said("RunNotFoundError", message="no such run"), "RunNotFoundError: no such run")],
    ids=["unreachable", "not-an-object", "refused", "no-such-run"])
def test_a_stop_never_taken_is_logged_and_never_raises(monkeypatch, caplog, always, why):
    asked, waits = _answering(monkeypatch, always)
    with caplog.at_level("INFO"):
        assert asyncio.run(gw._terminate_run(RUN)) is False
    assert len(asked) == 3 and waits == [1, 2]
    level, text = _only_line(caplog)
    assert level == "ERROR" and "NOT stopped after 3 tries" in text and why in text
