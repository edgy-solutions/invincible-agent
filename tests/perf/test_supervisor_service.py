"""Answers off Dagster: the Restate binding, with a fake WorkflowContext. No Restate runtime."""
import asyncio
import inspect
import subprocess
import sys
import threading
from pathlib import Path

from dagster import AssetMaterialization, MetadataValue, Output

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.iagent import supervisor_service as svc  # noqa: E402
from src.iagent.runless import live_sink  # noqa: E402

from tests.perf.test_runless_adapter import fake_ops, _mk  # noqa: E402

CFG = {"user_query": "q", "thread_id": "t"}


class FakeCtx:
    def __init__(self, key):
        self._key, self.state, self.runs = key, {}, []

    def key(self):
        return self._key

    def run_typed(self, name, fn, options=None, /, *a, **kw):
        self.runs.append((name, getattr(options, "max_attempts", None)))
        # As the SDK does: a coroutine function runs on the loop, a plain one on a thread.
        if inspect.iscoroutinefunction(fn):
            return asyncio.ensure_future(fn(*a, **kw))
        return asyncio.ensure_future(asyncio.to_thread(fn, *a, **kw))

    run = run_typed

    async def get(self, k):
        return self.state.get(k)

    def set(self, k, v):
        self.state[k] = v


def test_run_impl_journals_each_step_once_and_persists():
    ctx = FakeCtx("k1")
    out = asyncio.run(svc._run_impl(ctx, CFG, gather=asyncio.gather, ops=fake_ops()))
    assert out["status"] == "SUCCESS" and ctx.state["snapshot"] == out
    assert all(attempts == 1 for _, attempts in ctx.runs)
    # the journaled admission decision and the journaled wait come first
    names = [n for n, _ in ctx.runs if n not in ("admission", "queue_wait")]
    assert names[0] == "t_start" and "execute_subtask[task_1]" in names
    from src.iagent.runless import peek_live
    assert peek_live("k1") is None  # dropped in finally


def test_snapshot_serves_live_mid_run_then_durable_and_queued():
    started, release = threading.Event(), threading.Event()
    ops = fake_ops()

    def blocking_render(context, config, results):
        context.log_event(AssetMaterialization(asset_key=["mid_run"], metadata={"n": 1}))
        started.set()
        release.wait(5)
        yield Output({"ui": 1})

    ops["generate_ui_payload"] = _mk(blocking_render, "generate_ui_payload")

    async def scenario():
        ctx = FakeCtx("k2")
        task = asyncio.create_task(svc._run_impl(ctx, CFG, gather=asyncio.gather, ops=ops))
        await asyncio.to_thread(started.wait, 5)
        mid = await svc.snapshot(_Shared(ctx))
        release.set()
        final = await task
        after = await svc.snapshot(_Shared(ctx))
        unknown = await svc.snapshot(_Shared(FakeCtx("nope")))
        return mid, final, after, unknown

    mid, final, after, unknown = asyncio.run(scenario())
    assert mid["status"] == "STARTED"
    assert ["mid_run"] in [e["assetKey"]["path"] for e in mid["events"]]
    assert after == final and after["status"] == "SUCCESS"
    # Unknown to the gate, with no run record: LOST, never an admission (ruled 2026-11-24).
    assert unknown == {"status": "LOST", "events": [], "steps": [], "result": None,
                       "lost": {"reason": "restarted"}}


class _Shared:
    """A shared context over another context's state, keyed the same."""
    def __init__(self, ctx):
        self._c = ctx

    def key(self):
        return self._c.key()

    async def get(self, k):
        return await self._c.get(k)


def test_app_imports_serves_healthz_and_does_not_import_the_supervisor():
    from fastapi.testclient import TestClient
    r = TestClient(svc.app).get("/healthz")
    assert r.status_code == 200 and r.json() == {"ok": True}
    code = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); from src.iagent.supervisor_service import app; "
            "assert 'src.iagent.defs.dynamic_supervisor' not in sys.modules; print('clean')")
    p = subprocess.run([sys.executable, "-I", "-c", code], cwd=str(ROOT), capture_output=True,
                       text=True, timeout=120)
    assert p.returncode == 0 and "clean" in p.stdout, p.stderr[-800:]


# ---- the snapshot read has a retry limit, read from the manifest Restate is served ----------

def _manifest(version=4):
    """The discovery manifest as the SDK serves it over ASGI, not read off the Python object."""
    import json

    import restate

    app = restate.app(services=[svc.supervisor_answer])
    sent = []

    async def go():
        scope = {"type": "http", "method": "GET", "path": "/discover", "http_version": "2",
                 "headers": [(b"accept", f"application/vnd.restate.endpointmanifest.v{version}+json".encode())]}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            sent.append(msg)

        await app(scope, receive, send)

    asyncio.run(go())
    status = sent[0]["status"]
    body = b"".join(m.get("body", b"") for m in sent[1:])
    assert status == 200, body[-300:]
    out = json.loads(body)
    return {h["name"]: h for s in out["services"] if s["name"] == "SupervisorAnswer" for h in s["handlers"]}


def _bounded(h):
    return h.get("retryPolicyMaxAttempts") is not None and h.get("retryPolicyOnMaxAttempts") == "KILL"


def test_snapshot_declares_a_bounded_kill_policy_in_the_manifest():
    h = _manifest()["snapshot"]
    assert h["retryPolicyMaxAttempts"] == 3 and h["retryPolicyOnMaxAttempts"] == "KILL"
    assert (h["retryPolicyInitialInterval"], h["retryPolicyMaxInterval"], h["retryPolicyExponentiationFactor"]) \
        == (200, 1000, 2.0)


def test_no_other_handler_carries_a_retry_policy():
    handlers = _manifest()
    assert {"run", "snapshot", "reserve", "release", "withdraw"} <= set(handlers)
    for name in ("run", "reserve", "release", "withdraw"):
        assert not any(k.startswith("retryPolicy") and v is not None for k, v in handlers[name].items()), name


def test_every_handler_a_poll_read_calls_is_bounded():
    """Derive the handlers from DurableAnswers itself: drive each poll read against a recording transport."""
    import httpx

    from src.iagent.durable_answers import DurableAnswers

    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, json={"status": "STARTED", "events": [], "steps": [], "result": None})

    da = DurableAnswers("http://ingress.invalid", snapshot_ttl_s=0.0,
                        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def drive():
        for read in ("get_run_status", "get_run_events", "get_step_stats", "get_progress", "get_failure",
                     "get_queue", "get_ui_payload_output"):
            await getattr(da, read)("a1")

    asyncio.run(drive())
    called = {u.split("/SupervisorAnswer/a1/")[1].split("?")[0] for u in urls}
    assert len(urls) >= 7 and called, urls
    manifest = _manifest()
    for name in called:
        assert name in manifest and _bounded(manifest[name]), (name, manifest.get(name))


def test_the_policy_needs_discovery_v4_and_a_lower_version_is_refused_not_dropped():
    """Pins the SDK fact the roll depends on: below v4 the SDK answers 500, it does not serve a manifest without the field."""
    try:
        _manifest(version=3)
    except AssertionError as e:
        assert "retryPolicy" in str(e)
    else:
        raise AssertionError("v3 served a manifest that carries a retry policy")
