"""The registrar's `/health` asks Neo4j through `MeshGraph.store_answers`, not the driver.

`/health` is the registrar's READINESS probe, so what it reads decides whether the Service routes
to it: `answered` is 200, anything else is 503 with `neo4j_error` saying why. Its
one direct driver call (`verify_connectivity`) left with this change, and the census baseline fell
with it (`direct_store_baseline.json`, `mesh_registrar/graph/calls`).

Two layers. A stand-in `Neo4jGraph` pins how `health` reads each outcome and that it hands the
probe the registrar's OWN driver; the real adapter over a stub driver pins the end-to-end wire,
including what a down graph reports: a reason, the exception's type and the sha8 of its text
(saf's ruling, 2026-12-24).
"""
from __future__ import annotations

import pytest
from fastapi import Response
from iagent_mesh.results import MeshResult

from agent_fleet.mesh_registrar import main as mr
from agent_fleet.utils.failure_text import sha8


@pytest.fixture(autouse=True)
def _quiet_neighbours(monkeypatch):
    """`health` also reports vector coverage and telemetry misses; neither is this test's subject,
    and the first would ask Weaviate."""
    monkeypatch.setattr(mr, "_vector_coverage", dict)
    monkeypatch.setattr(mr, "emit_misses", lambda: None)


class _Driver:
    """The registrar's driver as `store_answers` sees it: `verify_connectivity` only."""

    def __init__(self, raises: BaseException | None = None):
        self.raises = raises
        self.asked = 0

    def verify_connectivity(self):
        self.asked += 1
        if self.raises is not None:
            raise self.raises


class _BoltDown(Exception):
    pass


def _with_graph(monkeypatch, result):
    """Put a stand-in `Neo4jGraph` in `main`, answering `result`, recording the driver it got."""
    seen = []

    class _Graph:
        def __init__(self, *, driver):
            seen.append(driver)

        def store_answers(self):
            return result

    monkeypatch.setattr(mr, "Neo4jGraph", _Graph)
    return seen


def _health(monkeypatch, driver):
    monkeypatch.setattr(mr, "_get_neo4j_driver", lambda: driver)
    response = Response()
    body = mr.health(response)
    return response.status_code, body


# ── how health reads each outcome ────────────────────────────────────────────────────────────

def test_answered_is_ready_and_the_probe_gets_the_registrars_own_driver(monkeypatch):
    seen = _with_graph(monkeypatch, MeshResult.answered([{"answers": True}]))
    driver = _Driver()
    status, body = _health(monkeypatch, driver)
    assert status == 200
    assert (body["status"], body["neo4j_reachable"], body["neo4j_error"]) == ("ok", True, None)
    assert seen == [driver]
    assert driver.asked == 0, "the driver is asked by the probe, never by health itself"


def test_unreachable_is_not_ready_and_says_why_without_the_drivers_text(monkeypatch):
    _with_graph(monkeypatch, MeshResult.unreachable("store_answers: ServiceUnavailable: no route"))
    status, body = _health(monkeypatch, _Driver())
    assert status == 503
    assert (body["status"], body["neo4j_reachable"]) == ("degraded", False)
    assert body["neo4j_error"] == f"reason=unreachable type=ServiceUnavailable sha8={sha8('no route')}"


@pytest.mark.parametrize("result", [MeshResult.failed("store_answers: odd"), MeshResult.empty()],
                         ids=["failed", "empty"])
def test_only_answered_is_ready(monkeypatch, result):
    """`store_answers` returns answered or unreachable; anything else is still not an answer."""
    _with_graph(monkeypatch, result)
    status, body = _health(monkeypatch, _Driver())
    assert status == 503
    assert body["neo4j_reachable"] is False
    assert body["neo4j_error"] == f"reason=error type=- sha8={sha8(result.detail or '')}"


def test_what_is_reported_is_bounded(monkeypatch):
    _with_graph(monkeypatch, MeshResult.unreachable("x" * 500))
    _status, body = _health(monkeypatch, _Driver())
    assert body["neo4j_error"] == f"reason=unreachable type=- sha8={sha8('x' * 500)}"


def test_a_driver_that_cannot_be_built_is_not_ready(monkeypatch):
    """The `try` stays for the driver's construction (an unset password raises)."""
    seen = _with_graph(monkeypatch, MeshResult.answered([{"answers": True}]))

    def _refuse():
        raise RuntimeError("NEO4J_PASSWORD must be set")

    monkeypatch.setattr(mr, "_get_neo4j_driver", _refuse)
    response = Response()
    body = mr.health(response)
    assert response.status_code == 503
    assert body["neo4j_error"] == f"reason=error type=RuntimeError sha8={sha8('NEO4J_PASSWORD must be set')}"
    assert seen == [], "no probe is built without a driver"


# ── the real adapter, end to end ─────────────────────────────────────────────────────────────

def test_the_real_adapter_over_a_live_driver_is_ready(monkeypatch):
    driver = _Driver()
    status, body = _health(monkeypatch, driver)
    assert (status, body["neo4j_reachable"], body["neo4j_error"]) == (200, True, None)
    assert driver.asked == 1


def test_the_real_adapter_over_a_down_driver_reports_its_unreachable(monkeypatch):
    driver = _Driver(raises=_BoltDown("bolt is down"))
    status, body = _health(monkeypatch, driver)
    assert status == 503
    assert body["neo4j_error"] == f"reason=unreachable type=_BoltDown sha8={sha8('bolt is down')}"
    assert driver.asked == 1
