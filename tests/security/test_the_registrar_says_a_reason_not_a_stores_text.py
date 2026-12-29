"""The registrar's `/health` and its 422 log carry a reason, a type and a hash.

saf's rulings of 2026-12-24. `/health`'s two failure fields carry a reason, the exception's type
and the sha8 of its text. A malformed registration is logged by the
manifest's own field names, never by what was sent. Every test goes through the real app.

The planted text names a host and carries a value, so a leak of either half shows.
"""
from __future__ import annotations

import logging
import re

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from agent_fleet.mesh_registrar import main as mr

HOST = "graph-store.planted.example"
VALUE = "planted-value-7f3a"
TEXT = f"could not reach {HOST}:7687 as {VALUE}"
MARK = re.compile(r"reason=[a-z_]+ type=(\w+) sha8=[0-9a-f]{8}")


class _StoreDown(Exception):
    pass


class _Driver:
    def __init__(self, raises=None):
        self.raises = raises

    def verify_connectivity(self):
        if self.raises is not None:
            raise self.raises


def _raise():
    raise _StoreDown(TEXT)


def _without_the_text(said: str) -> bool:
    return not any(part in said for part in (HOST, VALUE, "could not reach"))


@pytest.fixture()
def client(monkeypatch):
    """The real app. Both stores answer unless a test says otherwise; nothing leaves the process."""
    monkeypatch.setattr(mr, "_get_neo4j_driver", lambda: _Driver())
    monkeypatch.setattr(mr, "_vector_coverage", dict)
    return TestClient(mr.app)  # no `with`: the lifespan asks for configuration this test has none of


# ── /health ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("driver", [lambda: _Driver(_StoreDown(TEXT)), _raise],
                         ids=["the probe fails", "the driver cannot be built"])
def test_a_graph_failure_is_told_without_its_text(client, monkeypatch, driver):
    monkeypatch.setattr(mr, "_get_neo4j_driver", driver)
    reply = client.get("/health")
    assert reply.status_code == 503
    assert _without_the_text(reply.text), reply.text
    assert MARK.fullmatch(reply.json()["neo4j_error"])[1] == "_StoreDown"


def test_a_vector_store_failure_is_told_without_its_text(monkeypatch):
    """The coverage count is not stubbed here: its own `except` is the subject. It stays a
    diagnostic, so the reply is still 200."""
    monkeypatch.setattr(mr, "_get_neo4j_driver", lambda: _Driver())
    monkeypatch.setattr(mr, "_get_weaviate_client", _raise)
    reply = TestClient(mr.app).get("/health")
    assert reply.status_code == 200
    assert _without_the_text(reply.text), reply.text
    assert MARK.fullmatch(reply.json()["predicate_vector_coverage_error"])[1] == "_StoreDown"


class ServiceUnavailable(Exception):
    """Named as the Neo4j driver names it: the reason is read from an exception's type."""


@pytest.mark.parametrize("built_by, field", [
    ("_get_neo4j_driver", "neo4j_error"),
    ("_get_weaviate_client", "predicate_vector_coverage_error"),
])
def test_a_store_that_is_down_reads_as_unreachable(monkeypatch, built_by, field):
    def down():
        raise ServiceUnavailable(TEXT)

    monkeypatch.setattr(mr, "_get_neo4j_driver", lambda: _Driver())
    monkeypatch.setattr(mr, built_by, down)
    said = TestClient(mr.app).get("/health").json()[field]
    assert said.startswith("reason=unreachable type=ServiceUnavailable sha8="), said


# ── the 422 ──────────────────────────────────────────────────────────────────────────────────

def _manifest(**over) -> dict:
    return {"name": "engine_x", "verb_iri": "mesh:x", "input_uri": "mesh:In", "output_uri": "mesh:Out",
            "endpoint_url": "http://engine-x:8000/x", "owner_persona": "AUDITOR", **over}


def _refused(client, caplog, **request) -> tuple:
    """The 422's body and the registrar's log for it."""
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        reply = client.post("/v1/register", **request)
    assert reply.status_code == 422
    said = [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "mesh-registrar"]
    assert [level for level, _ in said] == ["WARNING"], said
    assert _without_the_text(caplog.text), caplog.text
    return reply.json(), said[0][1]


def test_a_malformed_field_is_logged_by_name_and_its_value_is_not(client, caplog):
    body, said = _refused(client, caplog, json=_manifest(
        offered=VALUE, timeout_s=TEXT, id_namespaces=[f"{VALUE} {HOST}"]))
    assert said == "Refused a malformed request (422). Fields: timeout_s, id_namespaces, offered"
    assert {e["loc"][1] for e in body["detail"]} == {"timeout_s", "id_namespaces", "offered"}, (
        "the reply is FastAPI's own, field by field, as before")


def _plain_register(manifest: mr.RegistrationManifest) -> None:
    raise AssertionError("every body in this file is refused")


_plain_register.__annotations__ = {"manifest": mr.RegistrationManifest, "return": None}


@pytest.mark.parametrize("request_", [
    {"json": _manifest(offered=VALUE, timeout_s=TEXT)},
    {"json": _manifest(endpoint_url="", description=TEXT)},
    {"content": f'{{"name": "{TEXT}', "headers": {"content-type": "application/json"}},
], ids=["two fields", "a rule over the whole manifest", "not JSON"])
def test_the_reply_is_fastapis_own_and_nothing_is_printed(client, capsys, request_):
    """The same body to an app without the registrar's handler gets the same reply. `caplog` does
    not see a `print`; the container's log does."""
    plain = FastAPI()
    plain.post("/v1/register")(_plain_register)
    reply = client.post("/v1/register", **request_)
    printed = capsys.readouterr()
    expected = TestClient(plain).post("/v1/register", **request_)
    assert expected.status_code == 422
    assert (reply.status_code, reply.json()) == (expected.status_code, expected.json())
    assert _without_the_text(printed.out + printed.err), printed


def test_a_field_refused_twice_is_named_once(client, caplog):
    _body, said = _refused(client, caplog, json=_manifest(domains=[1, 2]))
    assert said.endswith("Fields: domains")


@pytest.mark.parametrize("request_", [
    {"json": _manifest(endpoint_url="", description=TEXT)},
    {"json": [TEXT]},
    {"content": f'{{"name": "{TEXT}', "headers": {"content-type": "application/json"}},
], ids=["a rule over the whole manifest", "not an object", "not JSON"])
def test_a_body_refused_as_a_whole_names_no_field(client, caplog, request_):
    _body, said = _refused(client, caplog, **request_)
    assert said.endswith("Fields: body")


class _Forbids(mr.RegistrationManifest, extra="forbid"):
    """The manifest as it would be if it came to refuse fields it does not have."""


def _strict_register(manifest: _Forbids) -> None:
    raise AssertionError("every body in this file is refused")


_strict_register.__annotations__ = {"manifest": _Forbids, "return": None}


@pytest.mark.parametrize("forbids", [False, True], ids=["ignored, as today", "if the manifest forbids it"])
def test_a_field_name_the_manifest_does_not_have_is_never_logged(client, caplog, forbids):
    """Today such a field is ignored, so only the malformed one is refused. When it is refused, its
    name is the sender's own text and reads as `body`."""
    if forbids:
        app = FastAPI(exception_handlers={RequestValidationError: mr._log_a_malformed_registration})
        app.post("/v1/register")(_strict_register)
        client = TestClient(app)
    body, said = _refused(client, caplog, json=_manifest(timeout_s="soon", **{VALUE: 1, HOST: 2}))
    assert said.endswith("Fields: timeout_s, body" if forbids else "Fields: timeout_s")
    assert forbids == any(VALUE in e["loc"] for e in body["detail"]), "the planted name was really refused"


def test_only_the_fields_own_name_is_taken_from_a_location():
    errors = [{"loc": ("body", "name", VALUE)}, {"loc": (VALUE,)}, {}]
    assert mr._refused_fields(errors) == ["name", "body"]
