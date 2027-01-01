"""Engine O's two write routes check the form of the address and the graph's name before writing.

A malformed one is refused with 400, the store is not called, and neither the reply nor the log repeats
the value. The accepted form is the SDK writer's own pattern for an address, so every address the ingest
makes for a part stays writable.

The routes run for real, down to the HTTP client that would reach the store.
"""
from __future__ import annotations

import dataclasses
import logging
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_fleet.ontology_service import main as eo
from agent_fleet.ontology_service import write_address
from agent_fleet.ontology_service.sustainment_instance_provider import (
    resolve_sustainment_candidates,
)
from agent_fleet.restate_analyst.dispatch_plan import ItemResolution, plan_dispatch

_PART = "http://internal/components/"
_SUBJECT_DETAIL = "subject_iri must be an internal component/notice IRI"
_DOMAIN_DETAIL = "domain must be letters, digits and underscores only"


class _Answer:
    def raise_for_status(self):
        pass

    def json(self):
        return {"boolean": False}


@pytest.fixture
def store(monkeypatch):
    """What reaches the store: one entry per request, in order."""
    sent = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, *, data, **kw):
            sent.append(next(iter(data.values())))
            return _Answer()

    monkeypatch.setattr(eo, "_jena_client", _Client)
    monkeypatch.setattr(eo, "_JENA_ENDPOINT", "http://store/query")
    monkeypatch.setattr(eo, "_JENA_UPDATE_ENDPOINT", "http://store/ds/update")
    monkeypatch.setattr(eo, "_JENA", dataclasses.replace(eo._JENA, missing=()))

    def _post(url, *, data, **kw):
        assert url == "http://store/ds/update"
        sent.append(data["update"])
        return httpx.Response(200)

    monkeypatch.setattr(httpx, "post", _post)
    monkeypatch.setattr(eo, "_can_invoke_capability", lambda who, capability: True)
    return sent


def _write_state(subject):
    return TestClient(eo.app).post("/write_item_state", json={
        "subject_iri": subject, "disposition_state": "last_time_buy", "disposition_ref": "N1:P1"})


def _write_record(**fields):
    body = {"record_id": "r-1", "canonical": "{}", "format_fingerprint": "f", "pipeline_version": "1",
            "outcome": "ok", "admitted_by": "a", "trust_rung": "t", "ruleset_ref": "r",
            "trust_table_ref": "t", "emitted_at_ms": 1}
    return TestClient(eo.app).post("/write_decision_record", json=body | fields)


# -- what is refused --------------------------------------------------------------------------------

_BAD_SUBJECTS = [
    _PART + "P1> } } zzplanted {",
    _PART + "P1>zzplanted",
    _PART + "P1<zzplanted",
    _PART + "P1}zzplanted",
    _PART + "P1{zzplanted",
    _PART + 'P1"zzplanted',
    _PART + "P1|zzplanted",
    _PART + "P1^zzplanted",
    _PART + "P1`zzplanted",
    _PART + "P1\\u003ezzplanted",
    _PART + "P1 zzplanted",
    _PART + "P1\tzzplanted",
    _PART + "P1\nzzplanted",
    _PART + "zzplanted\n",
    _PART + "P1\x00zzplanted",
    _PART + "P1\x1fzzplanted",
    _PART + "P1\x7fzzplanted",
    "http://internal/",
    "http://elsewhere/zzplanted",
    " " + _PART + "zzplanted",
    "",
]


@pytest.mark.parametrize("subject", _BAD_SUBJECTS)
def test_a_malformed_address_is_refused_before_the_store_is_asked(store, caplog, subject):
    caplog.set_level(logging.DEBUG)
    reply = _write_state(subject)
    assert (reply.status_code, reply.json()) == (400, {"detail": _SUBJECT_DETAIL})
    assert store == []
    assert "zzplanted" not in caplog.text
    (line,) = [r.getMessage() for r in caplog.records if "write refused" in r.getMessage()]
    assert re.fullmatch(r"write refused: reason=malformed_field field=subject_iri sha8=[0-9a-f]{8}", line)


@pytest.mark.parametrize("domain", [
    "X> { } } zzplanted", "X>zzplanted", "zzplanted}", "X zzplanted", "X\nzzplanted", " zzplanted> ", "   ",
    "X/zzplanted", "X#zzplanted", "X-zzplanted", "zzplantéd",
])
def test_a_malformed_domain_is_refused_before_the_store_is_asked(store, caplog, domain):
    caplog.set_level(logging.DEBUG)
    reply = _write_record(domain=domain)
    assert (reply.status_code, reply.json()) == (400, {"detail": _DOMAIN_DETAIL})
    assert store == []
    assert "zzplant" not in caplog.text
    (line,) = [r.getMessage() for r in caplog.records if "write refused" in r.getMessage()]
    assert re.fullmatch(r"write refused: reason=malformed_field field=domain sha8=[0-9a-f]{8}", line)


def test_a_domain_name_is_matched_whole():
    # The route trims first. The check itself takes no line end.
    assert write_address.is_domain_name("LINE_2") and not write_address.is_domain_name("LINE_2\n")


def test_a_lone_surrogate_is_refused_too():
    # JSON can carry one and UTF-8 cannot, so the reply is the 400 and not a failure to send the write.
    assert not write_address.is_internal_address(_PART + "P1\ud800")
    assert re.fullmatch("[0-9a-f]{8}", write_address.value_sha8("P1\ud800"))


def test_a_caller_without_the_capability_is_refused_for_that_first(store, monkeypatch):
    monkeypatch.setattr(eo, "_can_invoke_capability", lambda who, capability: False)
    assert _write_state(_PART + "P1>").status_code == 403
    assert _write_record(domain="X>").status_code == 403
    assert store == []


# -- what stays writable ----------------------------------------------------------------------------

# Addresses as the ingest makes them for a part: it keeps `#`, `/`, `,` and every letter outside ASCII,
# turns a space into `_`, and percent-encodes what an address may not hold.
_REAL = [
    ("NSR01L30NXT5G", _PART + "NSR01L30NXT5G"),
    ("LTC6226HDC#TRMPBF", _PART + "LTC6226HDC#TRMPBF"),
    ("BYVB32-200-E3/81", _PART + "BYVB32-200-E3/81"),
    ("%224503-5023-00%22", _PART + "%224503-5023-00%22"),
    ("SN74LS00N,518", _PART + "SN74LS00N,518"),
    ("PCN_23_0120", "http://internal/sustainment/doc/PCN_23_0120"),
    ("Größe-1", _PART + "Größe-1"),
    ("AB\u00a0123", _PART + "AB\u00a0123"),
    ("A+B=C&D;(1)*'x'~y@z!$:?[2]", _PART + "A+B=C&D;(1)*'x'~y@z!$:?[2]"),
]


@pytest.mark.parametrize("asked, address", _REAL, ids=[a for a, _ in _REAL])
def test_a_part_that_engine_o_resolved_can_still_be_written(store, asked, address):
    """From engine O's own resolver, through engine A's plan, to the route."""
    # The resolver names a part by what follows the last `/` or `#`.
    (found,) = resolve_sustainment_candidates(re.split("[/#]", asked)[-1], rows=[{"s": address, "type": "t"}])
    plan = plan_dispatch(ItemResolution(
        mpn=asked, subject=found["instance_id"], disposition="last_time_buy", idempotency_key="N1:P1",
        needs_review=False, override_reason=None, proposed_by_ruleset=None), notice_fingerprint="N1")
    reply = _write_state(plan.graph_write.subject_iri)
    assert reply.status_code == 200
    assert reply.json() == {"ok": True, "subject_iri": address, "disposition_state": "last_time_buy"}
    assert len(store) == 1 and f"<{address}>" in store[0]


@pytest.mark.parametrize("sent, graph", [
    ({}, "SUSTAINMENT"), ({"domain": ""}, "SUSTAINMENT"), ({"domain": "SUSTAINMENT"}, "SUSTAINMENT"),
    ({"domain": "sustainment"}, "SUSTAINMENT"), ({"domain": "Line_2"}, "LINE_2"),
    ({"domain": " SUSTAINMENT "}, "SUSTAINMENT"), ({"domain": "\tline_2\n"}, "LINE_2"),
])
def test_a_plain_domain_still_picks_its_graph(store, sent, graph):
    reply = _write_record(**sent)
    assert (reply.status_code, reply.json()["graph"]) == (200, f"http://internal/{graph}_DECISIONS")
    assert len(store) == 2 and all(f"GRAPH <http://internal/{graph}_DECISIONS>" in text for text in store)


def test_the_pattern_is_the_sdk_writers_own():
    """A no-break space, which the ingest keeps in a part's address, is accepted by both."""
    from iagent_mesh.writers import jena

    assert write_address._ADDRESS == re.compile(jena._IRI)
    address = _PART + "AB\u00a0123"
    assert write_address.is_internal_address(address)
    assert re.fullmatch(jena._IRI, f"<{address}>")
