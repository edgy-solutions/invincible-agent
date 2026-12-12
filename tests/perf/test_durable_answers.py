"""Answers off Dagster: the BFF client and the gateway seam. httpx MockTransport only."""
import asyncio
import inspect
import json
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.iagent.durable_answers import DurableAnswers  # noqa: E402
from tests.perf import _restate_wire as wire  # noqa: E402


def _client(handler, ttl=0.2):
    calls = []

    def h(req):
        calls.append((req.url.path, json.loads(req.content or b"null")))
        handler_name = req.url.path.split("/SupervisorAnswer/", 1)[-1].partition("/")[2]
        if "/SupervisorAnswer/" in req.url.path and wire.refuses(
                handler_name, has_body=wire.request_has_body(req)):
            return httpx.Response(400, json=wire.REFUSAL)
        return handler(req)

    da = DurableAnswers("http://r:8080", snapshot_ttl_s=ttl,
                        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(h)))
    return da, calls


SNAP = {"status": "SUCCESS", "events": [{"assetKey": {"path": ["x"]}, "metadataEntries": []}],
        "steps": [{"stepKey": "a", "status": "SUCCESS", "startTime": 1.0, "endTime": 2.0}],
        "result": {"payload": {"ui": 1}, "referenced_uris": ["u"]}}


# 14
def test_launch_posts_and_returns_the_id_or_none():
    da, calls = _client(lambda r: httpx.Response(200, json={}))
    aid = asyncio.run(da.launch({"user_query": "q"}))
    assert calls == [(f"/SupervisorAnswer/{aid}/run/send", {"user_query": "q"})]
    assert len(aid) == 36
    da, _ = _client(lambda r: httpx.Response(500))
    assert asyncio.run(da.launch({})) is None

    def boom(r):
        raise httpx.ConnectError("down")
    da, _ = _client(boom)
    assert asyncio.run(da.launch({})) is None


# 15
def test_one_tick_is_one_request_and_payload_is_fresh():
    async def go():
        da, calls = _client(lambda r: httpx.Response(200, json=SNAP), ttl=0.2)
        await da.get_run_status("a"); await da.get_run_events("a"); await da.get_step_stats("a")
        assert len(calls) == 1
        await asyncio.sleep(0.25)
        await da.get_run_status("a")
        assert len(calls) == 2
        await da.get_ui_payload_output("a"); await da.get_ui_payload_output("a")
        assert len(calls) == 4
    asyncio.run(go())


# 16
def test_mapping_of_snapshots_and_failed_reads():
    async def shapes(snap):
        da, _ = _client(lambda r: httpx.Response(200, json=snap))
        return (await da.get_run_status("a"), await da.get_run_events("a"),
                await da.get_step_stats("a"), await da.get_ui_payload_output("a"))

    st, ev, steps, pl = asyncio.run(shapes(SNAP))
    assert st == {"__typename": "Run", "status": "SUCCESS"} and ev == SNAP["events"]
    assert steps == [{"stepKey": "a", "status": "SUCCESS", "endTime": 2.0}]
    assert pl == {"payload": {"ui": 1}, "referenced_uris": ["u"]}
    fail = {**SNAP, "status": "FAILURE"}
    st, _, _, pl = asyncio.run(shapes(fail))
    assert st["status"] == "FAILURE" and pl["payload"] == {"ui": 1}
    queued = {"status": "QUEUED", "events": [], "steps": [], "result": None}
    st, ev, steps, pl = asyncio.run(shapes(queued))
    assert st["status"] == "QUEUED" and ev == [] and steps == [] and pl == {
        "error": "Durable answer has no UI payload"}
    da, calls = _client(lambda r: httpx.Response(500))

    async def bad():
        return (await da.get_run_status("a"), await da.get_run_events("a"),
                await da.get_step_stats("a"), await da.get_ui_payload_output("a"))
    st, ev, steps, pl = asyncio.run(bad())
    assert st == {} and ev == [] and steps == [] and "error" in pl
    # a failed read is remembered for the TTL: status, events and steps share ONE read, and the
    # payload read is always fresh
    assert len(calls) == 2


def test_get_failure_reads_the_snapshot():
    async def read(snap):
        da, _ = _client(lambda r: httpx.Response(200, json=snap))
        return await da.get_failure("a")

    got = asyncio.run(read({**SNAP, "status": "FAILURE", "failed_step": "execute_subtask[0]",
                            "trace_id": "trace-1"}))
    assert got == {"failed_step": "execute_subtask[0]", "trace_id": "trace-1"}
    got = asyncio.run(read({**SNAP, "status": "FAILURE", "failed_step": "", "trace_id": ""}))
    assert got == {"failed_step": None, "trace_id": None}
    da, _ = _client(lambda r: httpx.Response(500))
    assert asyncio.run(da.get_failure("a")) == {}


# ------------------------------------------------------------------ gateway
@pytest.fixture(scope="module")
def gw():
    from src.iagent import gateway
    return gateway


def test_answer_path_flag(gw, monkeypatch):
    monkeypatch.delenv("IAGENT_ANSWER_PATH", raising=False)
    assert gw._answer_path() == "dagster"
    for ok in ("dagster", "durable"):
        monkeypatch.setenv("IAGENT_ANSWER_PATH", ok)
        assert gw._answer_path() == ok
    for bad in (" Durable ", "DURABLE", "", "restate"):
        monkeypatch.setenv("IAGENT_ANSWER_PATH", bad)
        with pytest.raises(ValueError):
            gw._answer_path()


class _PastTheCheck(Exception):
    pass


def test_A_BAD_ANSWER_PATH_REFUSES_THE_START(gw, monkeypatch):
    async def boom():
        raise _PastTheCheck()
    monkeypatch.setattr(gw, "init_db", boom)

    async def start():
        async with gw.lifespan(gw.app):
            pass

    monkeypatch.setenv("IAGENT_ANSWER_PATH", "durabel")
    with pytest.raises(ValueError):
        asyncio.run(start())
    monkeypatch.setenv("IAGENT_ANSWER_PATH", "durable")
    with pytest.raises(_PastTheCheck):
        asyncio.run(start())
    monkeypatch.delenv("IAGENT_ANSWER_PATH", raising=False)
    with pytest.raises(_PastTheCheck):
        asyncio.run(start())


def test_dagster_backend_resolves_at_call_time(gw, monkeypatch):
    monkeypatch.delenv("IAGENT_ANSWER_PATH", raising=False)
    ab = gw._answer_backend()
    assert (ab.poll_s, ab.max_ticks) == (1.0, 900)

    async def patched(rid):
        return {"status": "PATCHED"}
    monkeypatch.setattr(gw, "_get_run_status", patched)
    assert asyncio.run(ab.status("r")) == {"status": "PATCHED"}


def test_durable_backend_keeps_the_fifteen_minute_ceiling(gw, monkeypatch):
    monkeypatch.setenv("IAGENT_ANSWER_PATH", "durable")
    ab = gw._answer_backend()
    assert ab.poll_s == 0.25 and ab.max_ticks == 3600 and ab.poll_s * ab.max_ticks == 900


def test_seam_seal_stream_uses_the_backend_only(gw):
    src = inspect.getsource(gw._generate_dagster_stream_inner)
    for name in ("_get_run_status(", "_get_run_events(", "_get_step_stats(",
                 "_get_ui_payload_output(", "_launch_supervisor_job("):
        assert name not in src, name
    assert "_ab.poll_s" in src and "_ab.max_ticks" in src
    assert "_get_run_status(" in inspect.getsource(gw._dagster_run_finished)


def test_open_acceptances_default_is_looked_up_at_call_time(gw, monkeypatch):
    seen = []

    async def fake(rid):
        seen.append(rid)
        return [{"assetKey": {"path": ["active_agent_roster"]}, "metadataEntries": []}]
    monkeypatch.setattr(gw, "_get_run_events", fake)
    asyncio.run(gw._open_acceptances_from_run("r1", {}))
    assert seen == ["r1"]


def test_supervisor_op_config_equals_what_launch_sends(gw, monkeypatch):
    sent = {}

    def h(req):
        sent.update(json.loads(req.content))
        return httpx.Response(200, json="run-1")
    real = httpx.AsyncClient
    monkeypatch.setattr(gw.httpx, "AsyncClient",
                        lambda *a, **k: real(transport=httpx.MockTransport(h)))
    kw = dict(domain="D", user_id="u", user_email="e@x", frontend_id="f", user_persona="P",
              entitled_domains=["D"], entity_refs=["r"], slots={"a": 1}, trace_id="t1",
              session_id="s1", task_plan_json="{}")
    assert asyncio.run(gw._launch_supervisor_job("q", "thr", **kw)) == "run-1"
    want = gw._supervisor_op_config("q", "thr", **kw)
    got = json.loads(sent["variables"]["runConfig"])["ops"]["create_task_plan"]["config"]
    assert got == want


def test_the_durable_launch_carries_the_callers_identity(gw, monkeypatch):
    """The identity-hop seal (test_the_person_reaches_the_migrated_route) traces the Dagster
    launcher only. On the durable path the caller's entitlement key travels through
    `_answer_backend().launch` into the workflow body; this seals that hop."""
    da, calls = _client(lambda r: httpx.Response(200, json={}))
    monkeypatch.setenv("IAGENT_ANSWER_PATH", "durable")
    monkeypatch.setattr(gw, "_DURABLE_ANSWERS", da)
    kw = dict(domain="D", user_id="u", user_email="e@x", frontend_id="f", user_persona="P",
              entitled_domains=["D"], entity_refs=["r"], slots={"a": 1}, trace_id="t1",
              session_id="s1", task_plan_json="{}")
    aid = asyncio.run(gw._answer_backend().launch("q", "thr", **kw))
    [(path, body)] = calls
    assert path == f"/SupervisorAnswer/{aid}/run/send"
    assert body["user_email"] == "e@x"
    assert body == gw._supervisor_op_config("q", "thr", **kw)


# -- the poll read's own timeout, and the remembered failure -------------------------------------

import src.iagent.durable_answers as da_mod  # noqa: E402


@pytest.fixture
def now(monkeypatch):
    t = {"now": 100.0}
    monkeypatch.setattr(da_mod, "_clock", lambda: t["now"], raising=False)
    return t


def _timed_client(handler, ttl=0.2):
    """Records the READ timeout each request carried; the client is built as production builds it."""
    calls = []

    def h(req):
        calls.append((req.url.path.rsplit("/", 1)[-1], req.extensions["timeout"]["read"]))
        return handler(req)

    return DurableAnswers("http://r:8080", snapshot_ttl_s=ttl,
                          client_factory=lambda: httpx.AsyncClient(
                              transport=httpx.MockTransport(h), timeout=30.0)), calls


def _boom(req):
    raise httpx.ReadTimeout("slow", request=req)


def test_one_tick_whose_read_fails_makes_one_read_and_the_next_tick_reads_again(now):
    async def go():
        da, calls = _timed_client(_boom)
        assert await da.get_run_status("a") == {}
        assert await da.get_progress("a") is None
        assert await da.get_failure("a") == {}
        assert await da.get_step_stats("a") == []
        assert await da.get_run_events("a") == []
        assert len(calls) == 1, calls
        assert da.last_read_failed("a") is True
        now["now"] += DurableAnswers.poll_interval_s       # the stream's sleep between ticks
        await da.get_run_status("a")
        assert len(calls) == 2, calls
    asyncio.run(go())


def test_the_failure_is_stamped_when_the_read_ended(now):
    async def go():
        def slow_fail(req):
            now["now"] += 5.0          # the read ran out its timeout
            raise httpx.ReadTimeout("slow", request=req)
        da, calls = _timed_client(slow_fail)
        await da.get_run_status("a")
        await da.get_progress("a")      # right after: still within the TTL of the END of the read
        assert len(calls) == 1, calls
    asyncio.run(go())


def test_a_good_read_after_failed_ones_is_used_at_once(now):
    async def go():
        ok = {"v": False}
        da, calls = _timed_client(
            lambda r: httpx.Response(200, json=SNAP) if ok["v"] else _boom(r))
        assert await da.get_run_status("a") == {}
        now["now"] += 0.25
        ok["v"] = True
        assert (await da.get_run_status("a"))["status"] == "SUCCESS"
        assert da.last_read_failed("a") is False
        assert (await da.get_run_events("a")) == SNAP["events"]      # served from the good read
        assert len(calls) == 2
    asyncio.run(go())


def test_a_good_snapshot_within_its_ttl_is_never_replaced_by_a_failure(now):
    async def go():
        ok = {"v": True}
        da, calls = _timed_client(
            lambda r: httpx.Response(200, json=SNAP) if ok["v"] else _boom(r))
        await da.get_run_status("a")
        ok["v"] = False
        now["now"] += 0.1                                              # inside the TTL
        assert (await da.get_run_status("a"))["status"] == "SUCCESS"
        assert len(calls) == 1 and da.last_read_failed("a") is False
    asyncio.run(go())


def test_only_the_cached_poll_read_has_the_short_timeout_and_the_rest_keep_the_clients(now):
    async def go():
        da, calls = _timed_client(lambda r: httpx.Response(
            200, json={"decision": "ADMIT", "released": True, "withdrawn": True, **SNAP}))
        await da.get_run_status("a")
        now["now"] += 1.0
        await da.get_ui_payload_output("a")
        await da.reserve("a"); await da.release("a"); await da.launch({"q": 1}, "a")
        await da.withdraw("a")
        return calls
    calls = asyncio.run(go())
    by_order = [t for _, t in calls]
    assert by_order[0] == da_mod._SNAPSHOT_TIMEOUT_S == 5.0, calls
    assert by_order[1:] == [30.0] * 5, calls        # payload read, reserve, release, launch, withdraw
    assert [n for n, _ in calls][1] == "snapshot"


def test_release_and_withdraw_drop_a_remembered_failure(now):
    async def go():
        da, calls = _timed_client(lambda r: _boom(r) if r.url.path.endswith("snapshot")
                                  else httpx.Response(200, json={"released": True, "withdrawn": True}))
        await da.get_run_status("a")
        assert da.last_read_failed("a") is True
        await da.release("a")
        assert da.last_read_failed("a") is False
        await da.get_run_status("a")
        await da.withdraw("a")
        assert da.last_read_failed("a") is False
    asyncio.run(go())


def test_the_cache_bound_holds_for_good_and_failed_entries(now):
    async def go():
        da, _ = _timed_client(lambda r: _boom(r) if "/bad" in r.url.path
                              else httpx.Response(200, json=SNAP))
        for i in range(300):
            await da.get_run_status(f"bad{i}" if i % 2 else f"ok{i}")
            now["now"] += 1.0
        assert len(da._cache) <= 256
    asyncio.run(go())
