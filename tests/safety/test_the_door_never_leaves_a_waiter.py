"""The door never leaves a waiter on a case.

An HTTP timeout does not cancel a Restate invocation, so the door's old single POST to the waiting
`opened_task` left a `.value()` waiter suspended for ever on a case that never resolved, one more
per ask. The door now polls the non-waiting `opened_task_now` within `_ACCEPTANCE_TASK_WAIT_S`
and, if the case has answered nothing, takes the ONE open task the register holds for that case.

Arms (a stubbed ingress; answers are real `httpx.Response` objects)
  1  pending twice, then an id: the card carries that id (source: the case);
  2  pending for ever, the register holds one id: that id, within the bound;
  3  pending for ever, the register holds none: no id, a warning;
  4  pending for ever, the register holds two: no id;
  5  `{"task_id": None}`: no id, and the register is NOT read;
  6  ABSENCE with its control: across arms 1-5 no URL the door posted ends in `/opened_task`;
     the same predicate fires on a recorder that was fed one.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path

import httpx
import pytest

from ._engine_extra import requires_rdflib

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))
_REQUESTER = "requester@example.org"
_BOUND = 0.3
_POLL = 0.05


def _posts_to_the_waiting_form(urls) -> list[str]:
    """The URLs that end in exactly `/opened_task` (not `/opened_task_now`)."""
    return [u for u in urls if u.endswith("/opened_task")]


def _ingress(answers):
    """An `httpx.MockTransport` handler. `run/send` is accepted; every `opened_task_now` poll
    takes the next of `answers` (the last repeats). Every URL is recorded."""
    seen: list[str] = []
    polls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url).endswith("/opened_task_now"):
            i = min(polls["n"], len(answers) - 1)
            polls["n"] += 1
            return httpx.Response(200, json=answers[i], request=request)
        return httpx.Response(200, json={}, request=request)

    return httpx.MockTransport(handler), seen


def _open(monkeypatch, answers, register):
    import iagent.gateway as gw
    from iagent import human_tasks
    from iagent_pure import acceptance_request as ar
    from iagent.gateway import _ACCEPTANCE_TASK_WAIT_S  # noqa: F401  — the name exists
    from tests.safety.test_the_draft_card_task_id_is_the_minted_task_id import _card

    transport, seen = _ingress(answers)
    real = httpx.AsyncClient
    monkeypatch.setattr(gw.httpx, "AsyncClient",
                        lambda *a, **k: real(*a, transport=transport, **k))
    monkeypatch.setattr(gw, "_ACCEPTANCE_TASK_WAIT_S", _BOUND)
    monkeypatch.setattr(gw, "_ACCEPTANCE_TASK_POLL_S", _POLL)
    reads: list[str] = []

    def _register(case_id):
        reads.append(case_id)
        if isinstance(register, Exception):
            raise register
        return list(register)

    monkeypatch.setattr(human_tasks, "open_task_ids_for_case", _register)
    rr = ar.with_minted_ids(_card())
    bundle = {"id": "urn:li:answerArtifact:test", "resolved_intent": {},
              "produced_for": {"authz_id": _REQUESTER}}
    t0 = time.monotonic()
    err = asyncio.run(gw._open_safety_acceptance(bundle, rr, path="direct", stage_kind="x"))
    return err, rr, bundle, seen, reads, time.monotonic() - t0


@requires_rdflib
def test_pending_twice_then_an_id_is_that_id(monkeypatch):
    err, rr, bundle, seen, reads, _ = _open(
        monkeypatch, [{"pending": True}, {"pending": True}, {"task_id": "tid-1"}], [])
    assert err is None and rr["task_id"] == "tid-1" and reads == []
    assert bundle["resolved_intent"]["acceptance_dispatched"][0]["task_id"] == "tid-1"
    assert sum(u.endswith("/opened_task_now") for u in seen) == 3
    _check_no_waiting_form(seen)


@requires_rdflib
def test_pending_for_ever_the_register_holds_one_id_is_that_id_within_the_bound(monkeypatch):
    err, rr, _, seen, reads, took = _open(monkeypatch, [{"pending": True}], ["reg-1"])
    assert err is None and rr["task_id"] == "reg-1" and len(reads) == 1
    assert took < _BOUND + 1.0, took
    _check_no_waiting_form(seen)


@requires_rdflib
def test_pending_for_ever_the_register_holds_none_gives_no_id_and_a_warning(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        err, rr, bundle, seen, reads, _ = _open(monkeypatch, [{"pending": True}], [])
    assert err is None and "task_id" not in rr and len(reads) == 1
    assert "task_id" not in bundle["resolved_intent"]["acceptance_dispatched"][0]
    assert any("task id not answered" in r.getMessage() and "holds none" in r.getMessage()
               for r in caplog.records)
    _check_no_waiting_form(seen)


@requires_rdflib
def test_pending_for_ever_the_register_holds_two_gives_no_id(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        err, rr, _, seen, reads, _ = _open(monkeypatch, [{"pending": True}], ["a", "b"])
    assert err is None and "task_id" not in rr and len(reads) == 1
    assert any("2 open tasks" in r.getMessage() for r in caplog.records)
    _check_no_waiting_form(seen)


@requires_rdflib
def test_a_case_that_ended_with_no_task_gives_no_id_and_the_register_is_not_read(monkeypatch):
    err, rr, _, seen, reads, _ = _open(monkeypatch, [{"task_id": None}], ["reg-1"])
    assert err is None and "task_id" not in rr
    assert reads == [], "the register was read for a case that answered it ended"
    _check_no_waiting_form(seen)


@requires_rdflib
def test_a_register_failure_gives_no_id_and_names_it(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        err, rr, *_ = _open(monkeypatch, [{"pending": True}], RuntimeError("register down"))
    assert err is None and "task_id" not in rr
    assert any("register down" in r.getMessage() for r in caplog.records)


# ── 6. the absence, with its control ─────────────────────────────────────────────────────────

def _check_no_waiting_form(seen):
    assert _posts_to_the_waiting_form(seen) == [], seen


def test_control_the_predicate_fires_on_a_recorder_fed_the_waiting_form():
    transport, seen = _ingress([{"pending": True}])

    async def _post_the_old_way():
        async with httpx.AsyncClient(transport=transport) as c:
            await c.post("http://restate/WorkflowRunner/k/opened_task", json={})
            await c.post("http://restate/WorkflowRunner/k/opened_task_now", json={})

    asyncio.run(_post_the_old_way())
    assert _posts_to_the_waiting_form(seen) == ["http://restate/WorkflowRunner/k/opened_task"]
