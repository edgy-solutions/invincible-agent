"""Tests for the DagsterRunTracker virtual object.

Covers the bug fix where the tracker used to short-circuit on any cached
``dagster_run_id`` regardless of whether that run was still active. After
the fix, the tracker consults Dagster's GraphQL ``runOrError.status`` and
only dedupes against non-terminal runs.

Two surfaces are tested:

1. ``_fetch_dagster_run_status`` — the small helper that calls Dagster's
   GraphQL and maps responses to a Dagster ``RunStatus`` string.
2. ``get_or_launch_run`` — the handler logic, exercised through a hand-
   rolled FakeObjectContext that records ``get`` / ``set`` / ``clear`` /
   ``run`` calls without booting the Restate runtime.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest


# Make agent_fleet importable from the iagent repo root.
_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from agent_fleet.restate_analyst import dagster_run_tracker as tracker_mod  # noqa: E402


# ---------------------------------------------------------------------------
# Hand-rolled ObjectContext stand-in
# ---------------------------------------------------------------------------
class FakeObjectContext:
    """Minimal stand-in for restate.ObjectContext.

    Stores ``get`` state in a dict, treats ``run`` as "call the lambda
    immediately and return its awaited result." Records every state-mutation
    call so tests can assert behavior.
    """

    def __init__(self, initial_state: dict | None = None):
        self._state: dict[str, Any] = dict(initial_state or {})
        self.calls: list[tuple] = []

    async def get(self, key: str):
        return self._state.get(key)

    def set(self, key: str, value: Any) -> None:
        self.calls.append(("set", key, value))
        self._state[key] = value

    def clear(self, key: str) -> None:
        self.calls.append(("clear", key))
        self._state.pop(key, None)

    async def run(self, name: str, fn):
        # In real Restate this is durably journaled; for tests we just call it.
        result = fn()
        if hasattr(result, "__await__"):
            result = await result
        self.calls.append(("run", name))
        return result


# ---------------------------------------------------------------------------
# httpx stub plumbed via monkeypatch
# ---------------------------------------------------------------------------
class _StubResponse:
    def __init__(self, json_data: dict, status_code: int = 200):
        self._json = json_data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._json


class _StubAsyncClient:
    """Captures POSTs and returns scripted responses."""

    last_post: dict | None = None

    def __init__(self, scripted: list[_StubResponse] | _StubResponse):
        if isinstance(scripted, _StubResponse):
            scripted = [scripted]
        self._queue = list(scripted)
        self.posts: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url: str, json: dict):
        self.posts.append({"url": url, "json": json})
        _StubAsyncClient.last_post = self.posts[-1]
        return self._queue.pop(0)


@pytest.fixture
def httpx_scripted(monkeypatch):
    """Returns a callable that scripts the next N httpx responses."""
    holder: dict[str, _StubAsyncClient] = {}

    def _install(*responses: _StubResponse):
        client = _StubAsyncClient(list(responses))
        # Each `async with httpx.AsyncClient(...) as c:` produces the same
        # instance so tests can read .posts off it.
        monkeypatch.setattr(
            tracker_mod.httpx, "AsyncClient",
            lambda *a, **k: client,
        )
        holder["client"] = client
        return client

    return _install


# ---------------------------------------------------------------------------
# Unwrap the @handler-decorated coroutine so we can call it directly
# ---------------------------------------------------------------------------
_HANDLER = tracker_mod.get_or_launch_run.__wrapped__


# ---------------------------------------------------------------------------
# _fetch_dagster_run_status
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_fetch_status_returns_run_status(httpx_scripted):
    httpx_scripted(_StubResponse({
        "data": {"runOrError": {"__typename": "Run", "status": "STARTED"}}
    }))
    status = await tracker_mod.fetch_dagster_run_status(
        "http://dagster", "run-123"
    )
    assert status == "STARTED"


@pytest.mark.asyncio
async def test_fetch_status_terminal_success(httpx_scripted):
    httpx_scripted(_StubResponse({
        "data": {"runOrError": {"__typename": "Run", "status": "SUCCESS"}}
    }))
    status = await tracker_mod.fetch_dagster_run_status(
        "http://dagster", "run-123"
    )
    assert status == "SUCCESS"


@pytest.mark.asyncio
async def test_fetch_status_run_not_found_maps_to_canceled(httpx_scripted):
    """If Dagster lost the run entirely, treat it as terminal so we relaunch."""
    httpx_scripted(_StubResponse({
        "data": {"runOrError": {"__typename": "RunNotFoundError"}}
    }))
    status = await tracker_mod.fetch_dagster_run_status(
        "http://dagster", "run-gone"
    )
    assert status == "CANCELED"


@pytest.mark.asyncio
async def test_fetch_status_dagster_unreachable_returns_none(monkeypatch):
    """Transient Dagster outage → return None → caller keeps cached id."""
    class _ExplodingClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False
        async def post(self, *a, **k):
            raise RuntimeError("connection refused")
    monkeypatch.setattr(
        tracker_mod.httpx, "AsyncClient", lambda *a, **k: _ExplodingClient()
    )
    status = await tracker_mod.fetch_dagster_run_status(
        "http://dagster", "run-123"
    )
    assert status is None


# ---------------------------------------------------------------------------
# get_or_launch_run — empty slot → launch
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_empty_slot_launches_new_run(httpx_scripted):
    """No cached run_id → launch a fresh Dagster run."""
    httpx_scripted(_StubResponse({
        "data": {"launchRun": {
            "__typename": "LaunchRunSuccess",
            "run": {"runId": "new-run-1"},
        }}
    }))
    ctx = FakeObjectContext()
    result = await _HANDLER(ctx, {
        "dagster_url": "http://dagster",
        "mutation": "mutation { launchRun ... }",
        "variables": {"foo": "bar"},
    })
    assert result == "new-run-1"
    # State was set with the new run id
    assert ("set", "dagster_run_id", "new-run-1") in ctx.calls


# ---------------------------------------------------------------------------
# get_or_launch_run — active cached run → DEDUPE (return existing)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_active_run_is_returned_without_relaunching(httpx_scripted):
    """Cached run is still STARTED → return existing id, do not launch."""
    client = httpx_scripted(_StubResponse({
        "data": {"runOrError": {"__typename": "Run", "status": "STARTED"}}
    }))
    ctx = FakeObjectContext({"dagster_run_id": "active-run"})
    result = await _HANDLER(ctx, {
        "dagster_url": "http://dagster",
        "mutation": "...",
        "variables": {},
    })
    assert result == "active-run"
    # Only the status query was made — no launchRun mutation.
    assert len(client.posts) == 1
    # State was not mutated.
    assert not any(c[0] == "set" for c in ctx.calls)
    assert not any(c[0] == "clear" for c in ctx.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "active_status",
    ["QUEUED", "NOT_STARTED", "STARTING", "STARTED", "CANCELING", "MANAGED"],
)
async def test_all_non_terminal_statuses_dedupe(httpx_scripted, active_status):
    client = httpx_scripted(_StubResponse({
        "data": {"runOrError": {"__typename": "Run", "status": active_status}}
    }))
    ctx = FakeObjectContext({"dagster_run_id": "active-run"})
    result = await _HANDLER(ctx, {
        "dagster_url": "http://dagster",
        "mutation": "...",
        "variables": {},
    })
    assert result == "active-run"
    assert len(client.posts) == 1


# ---------------------------------------------------------------------------
# get_or_launch_run — terminal cached run → CLEAR + LAUNCH fresh
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("terminal_status", ["SUCCESS", "FAILURE", "CANCELED"])
async def test_terminal_run_is_replaced_with_fresh_launch(
    httpx_scripted, terminal_status,
):
    """Cached run is terminal → clear it, launch a new run, save new id."""
    client = httpx_scripted(
        _StubResponse({
            "data": {"runOrError": {"__typename": "Run", "status": terminal_status}}
        }),
        _StubResponse({
            "data": {"launchRun": {
                "__typename": "LaunchRunSuccess",
                "run": {"runId": "fresh-run"},
            }}
        }),
    )
    ctx = FakeObjectContext({"dagster_run_id": "old-finished-run"})
    result = await _HANDLER(ctx, {
        "dagster_url": "http://dagster",
        "mutation": "...",
        "variables": {},
    })
    assert result == "fresh-run"
    assert len(client.posts) == 2  # status check + launch
    assert ("clear", "dagster_run_id") in ctx.calls
    assert ("set", "dagster_run_id", "fresh-run") in ctx.calls


# ---------------------------------------------------------------------------
# Defensive: Dagster status unknown → treat as still-active, keep dedup
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_unknown_status_keeps_existing_run(monkeypatch):
    """If we cannot reach Dagster to confirm the cached run's status, we
    must NOT relaunch — otherwise a Dagster outage would cause every
    subsequent request to mint a duplicate run."""
    class _Unreachable:
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return False
        async def post(self, *a, **k):
            raise RuntimeError("dagster down")
    monkeypatch.setattr(
        tracker_mod.httpx, "AsyncClient", lambda *a, **k: _Unreachable()
    )
    ctx = FakeObjectContext({"dagster_run_id": "active-run"})
    result = await _HANDLER(ctx, {
        "dagster_url": "http://dagster",
        "mutation": "...",
        "variables": {},
    })
    assert result == "active-run"
    assert not any(c[0] == "clear" for c in ctx.calls)
    assert not any(c[0] == "set" for c in ctx.calls)


# ---------------------------------------------------------------------------
# Missing payload fields short-circuit safely
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_missing_dagster_url_returns_none():
    ctx = FakeObjectContext()
    result = await _HANDLER(ctx, {"mutation": "...", "variables": {}})
    assert result is None
    assert ctx.calls == []


@pytest.mark.asyncio
async def test_missing_mutation_returns_none():
    ctx = FakeObjectContext()
    result = await _HANDLER(ctx, {"dagster_url": "http://dagster"})
    assert result is None
    assert ctx.calls == []


# ---------------------------------------------------------------------------
# Failed launch (Dagster validation error) does not poison state
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_failed_launch_does_not_save_run_id(httpx_scripted):
    httpx_scripted(_StubResponse({
        "data": {"launchRun": {
            "__typename": "RunConfigValidationInvalid",
            "errors": [{"message": "bad config"}],
        }}
    }))
    ctx = FakeObjectContext()
    result = await _HANDLER(ctx, {
        "dagster_url": "http://dagster",
        "mutation": "...",
        "variables": {},
    })
    assert result is None
    assert not any(c[0] == "set" for c in ctx.calls)


# ---------------------------------------------------------------------------
# A refused launch says why (and only why)
# ---------------------------------------------------------------------------
import logging  # noqa: E402

_SENTINEL = "SENTINEL-RUNCONFIG-9f3a"


async def _launch(httpx_scripted, body: dict):
    httpx_scripted(_StubResponse(body))
    return await tracker_mod._launch_dagster_run(
        "http://dagster.invalid", "mutation { launchRun }",
        {"runConfig": json.dumps({"x": _SENTINEL})},
    )


def _warnings(caplog):
    return [r for r in caplog.records if r.levelno == logging.WARNING]


_EMAIL = "sentinel-person@example.org"
_QUESTION = "what did sentinel-question-7c1 cost last quarter?"


async def _launch_cfg(httpx_scripted, body: dict, run_config: dict):
    httpx_scripted(_StubResponse(body))
    return await tracker_mod._launch_dagster_run(
        "http://dagster.invalid", "mutation { launchRun }",
        {"runConfig": json.dumps(run_config)},
    )


def _all_text(caplog) -> str:
    return " ".join(r.getMessage() + " " + str(r.args) for r in caplog.records)


@pytest.mark.asyncio
async def test_refused_validation_logs_only_the_kind_never_message_or_path(httpx_scripted, caplog):
    caplog.set_level(logging.DEBUG)
    msg = (f'Invalid scalar at path root:ops:supervisor:config:question. Value "{_QUESTION}" of type '
           f'"<class \'str\'>" is not valid for expected type "Int". Value "{_EMAIL}" also bad.')
    cfg = {"ops": {"supervisor": {"config": {"question": _QUESTION, "email": _EMAIL}}}}
    got = await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
        "__typename": "RunConfigValidationInvalid",
        "errors": [{"message": msg, "reason": "RUNTIME_TYPE_MISMATCH",
                    "path": ["ops", "supervisor", "config", "slots", "a-key-the-person-typed"]},
                   {"message": "second", "reason": "X", "path": ["z"]}]}}}, cfg)
    assert got is None
    w = _warnings(caplog)
    assert len(w) == 1
    text = w[0].getMessage()
    assert "RunConfigValidationInvalid" in text
    assert "RUNTIME_TYPE_MISMATCH" in text
    # Dagster 1.12 sends path=[]; a later one might fill it, and a map key can be a value the
    # person supplied. The path is never logged.
    assert "a-key-the-person-typed" not in _all_text(caplog) and "supervisor" not in text
    everything = _all_text(caplog)
    assert "sentinel-person" not in everything and "sentinel-question" not in everything
    assert "Invalid scalar" not in everything and "is not valid for expected" not in everything


@pytest.mark.asyncio
async def test_refused_validation_without_reason_or_path(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    await _launch(httpx_scripted, {"data": {"launchRun": {
        "__typename": "RunConfigValidationInvalid", "errors": [{"message": "SECRETMSG"}]}}})
    text = _all_text(caplog)
    assert "no reason given" in text and "SECRETMSG" not in text


@pytest.mark.asyncio
async def test_python_error_quoting_run_config_values_is_redacted(httpx_scripted, caplog):
    caplog.set_level(logging.DEBUG)
    tricky = "it's a\nmulti-line \"quoted\" value"
    cfg = {"ops": {"s": {"config": {"q": tricky, "e": _EMAIL}}}}
    msgs = [f"bad {tricky} end", f"bad {json.dumps(tricky)[1:-1]} end", f"bad {tricky!r} end",
            f"mail {_EMAIL}"]
    for m in msgs:
        caplog.clear()
        await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
            "__typename": "PythonError", "message": m}}}, cfg)
        everything = _all_text(caplog)
        assert "<redacted>" in everything
        assert "multi-line" not in everything and "sentinel-person" not in everything


@pytest.mark.asyncio
async def test_a_value_inside_another_is_redacted_longest_first(httpx_scripted, caplog):
    # A slot value that also appears inside the question. Replacing the shorter value first
    # would break the longer one apart and leave the rest of the question in the log.
    caplog.set_level(logging.WARNING)
    slot = "Q3-sentinel-slot"
    question = f"what was {slot} by sentinel-region-north"
    cfg = {"ops": {"s": {"config": {"slot": slot, "question": question}}}}
    await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
        "__typename": "PythonError", "message": f"bad {question} end"}}}, cfg)
    everything = _all_text(caplog)
    assert "<redacted>" in everything
    assert "sentinel-region-north" not in everything and "what was" not in everything


@pytest.mark.asyncio
async def test_graphql_level_error_is_redacted_too(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    await _launch_cfg(httpx_scripted, {"errors": [{"message": f"oops {_EMAIL}"}], "data": None},
                      {"ops": {"s": {"config": {"e": _EMAIL}}}})
    everything = _all_text(caplog)
    assert "sentinel-person" not in everything and "<redacted>" in everything


@pytest.mark.asyncio
async def test_redaction_cut_happens_before_truncation(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    value = "SENTINELVALUE-" + "z" * 30
    await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
        "__typename": "PythonError", "message": "a" * 270 + value}}},
        {"ops": {"s": {"config": {"q": value}}}})
    everything = _all_text(caplog)
    assert "SENTINELVALUE" not in everything and "zzzz" not in everything


@pytest.mark.asyncio
async def test_run_config_that_is_not_json_withholds_the_reason(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    httpx_scripted(_StubResponse({"data": {"launchRun": {
        "__typename": "PythonError", "message": f"boom {_EMAIL}"}}}))
    got = await tracker_mod._launch_dagster_run(
        "http://dagster.invalid", "m", {"runConfig": "this is {not json"})
    assert got is None
    text = _all_text(caplog)
    assert len(_warnings(caplog)) == 1
    assert "reason withheld (could not be redacted)" in text and "sentinel-person" not in text


def _nest(leaf, n):
    node = leaf
    for i in range(n):
        node = {"k": node} if i % 2 == 0 else [node]
    return node


@pytest.mark.asyncio
async def test_value_at_depth_twelve_is_redacted(httpx_scripted, caplog):
    caplog.set_level(logging.DEBUG)
    deep = "sentinel-deep-5b9"
    in_string = json.dumps(_nest("sentinel-instr-8e1", 12))
    cfg = {"ops": {"s": {"config": {"a": _nest(deep, 12), "task_plan_json": in_string}}}}
    for m in (f"x {deep} y", "x sentinel-instr-8e1 y"):
        caplog.clear()
        await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
            "__typename": "PythonError", "message": m}}}, cfg)
        everything = _all_text(caplog)
        assert "sentinel-deep" not in everything and "sentinel-instr" not in everything
        assert "<redacted>" in everything


@pytest.mark.asyncio
async def test_nesting_past_the_cap_withholds_the_reason(httpx_scripted, caplog):
    caplog.set_level(logging.DEBUG)
    cfg = {"ops": _nest("sentinel-toodeep-3c", 70)}
    got = await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
        "__typename": "PythonError", "message": "x sentinel-toodeep-3c y"}}}, cfg)
    assert got is None
    everything = _all_text(caplog)
    assert "reason withheld (could not be redacted)" in everything
    assert "sentinel-toodeep" not in everything


@pytest.mark.asyncio
async def test_missing_variables_still_logs(httpx_scripted):
    httpx_scripted(_StubResponse({"data": {"launchRun": {
        "__typename": "PythonError", "message": "boom"}}}))
    assert await tracker_mod._launch_dagster_run("http://d.invalid", "m", None) is None


@pytest.mark.asyncio
async def test_empty_and_short_values_do_not_mangle_the_reason(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
        "__typename": "PythonError", "message": "Apple banana failed"}}},
        {"ops": {"s": {"config": {"a": "", "b": "A", "c": "ab"}}}})
    text = _warnings(caplog)[0].getMessage()
    assert text.endswith("PythonError: Apple banana failed")
    assert "<redacted>" not in text


@pytest.mark.asyncio
async def test_json_string_values_and_double_escapes_are_redacted(httpx_scripted, caplog):
    caplog.set_level(logging.DEBUG)
    inner = "sentinel-plan-4d2 with \"quotes\""
    plan = json.dumps({"steps": [{"ask": inner}], "n": 3})
    cfg = {"ops": {"supervisor": {"config": {"task_plan_json": plan, "slots": json.dumps([inner])}}}}
    once = json.dumps(inner)[1:-1]
    twice = json.dumps(json.dumps(inner))[1:-1]
    for m in (f"x {inner} y", f"x {once} y", f"x {twice} y", f"x {json.dumps(plan)[1:-1]} y"):
        caplog.clear()
        await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
            "__typename": "PythonError", "message": m}}}, cfg)
        assert "sentinel-plan" not in _all_text(caplog)


@pytest.mark.asyncio
async def test_redaction_failure_logs_fixed_reason_and_returns_none(
        httpx_scripted, caplog, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("redaction broke " + _EMAIL)
    monkeypatch.setattr(tracker_mod, "_redact_run_config", boom)
    caplog.set_level(logging.WARNING)
    got = await _launch_cfg(httpx_scripted, {"data": {"launchRun": {
        "__typename": "PythonError", "message": f"bad {_EMAIL}"}}},
        {"ops": {"s": {"config": {"e": _EMAIL}}}})
    assert got is None
    text = _all_text(caplog)
    assert "PythonError" in text and "reason withheld (could not be redacted)" in text
    assert "sentinel-person" not in text


@pytest.mark.asyncio
async def test_refused_python_error_logs_message_not_stack(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    got = await _launch(httpx_scripted, {"data": {"launchRun": {
        "__typename": "PythonError", "message": "location failed to load",
        "stack": ["STACKTEXT-line-1", "STACKTEXT-line-2"]}}})
    assert got is None
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "PythonError" in text and "location failed to load" in text
    assert "STACKTEXT" not in text


@pytest.mark.asyncio
async def test_refused_not_found_error_logs_message(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    got = await _launch(httpx_scripted, {"data": {"launchRun": {
        "__typename": "RepositoryNotFoundError", "message": "no such repository"}}})
    assert got is None
    text = " ".join(r.getMessage() for r in _warnings(caplog))
    assert "RepositoryNotFoundError" in text and "no such repository" in text


@pytest.mark.asyncio
async def test_graphql_level_errors_are_logged(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    got = await _launch(httpx_scripted, {
        "errors": [{"message": "Cannot query field launchRun"}], "data": None})
    assert got is None
    text = " ".join(r.getMessage() for r in _warnings(caplog))
    assert "Cannot query field launchRun" in text


@pytest.mark.asyncio
async def test_reason_is_truncated_to_300(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    await _launch(httpx_scripted, {"data": {"launchRun": {
        "__typename": "PythonError", "message": "x" * 1000}}})
    text = _warnings(caplog)[0].getMessage()
    assert text.count("x") == 300


@pytest.mark.asyncio
async def test_variables_and_run_config_never_logged(httpx_scripted, caplog):
    caplog.set_level(logging.DEBUG)
    await _launch(httpx_scripted, {"data": {"launchRun": {
        "__typename": "PythonError", "message": "boom"}}})
    for r in caplog.records:
        assert _SENTINEL not in r.getMessage()
        assert _SENTINEL not in str(r.args)
        assert "dagster.invalid" not in r.getMessage()


@pytest.mark.asyncio
async def test_launch_success_returns_run_id_and_logs_no_warning(httpx_scripted, caplog):
    caplog.set_level(logging.WARNING)
    got = await _launch(httpx_scripted, {"data": {"launchRun": {
        "__typename": "LaunchRunSuccess", "run": {"runId": "run-ok"}}}})
    assert got == "run-ok"
    assert _warnings(caplog) == []
