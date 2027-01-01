"""Engine O's two graph writes, sent by the SDK's `JenaOntologyWriter`.

The routes run for real, down to `httpx.post`: the store and the authorizer are stand-ins behind it, so
the capability is asked the way it is in a deployment. No live store is used here.

What must not have moved: every reply, the request that reaches the store, and what the store holds
afterwards. The last is read from a real in-memory RDF store that runs the old text and the new one.
What is new: the writer asks for the capability itself, and records the write before it makes it.
"""
from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import logging
import random
import re
import sys

import httpx
import pytest
from fastapi.testclient import TestClient
from iagent_mesh.transport_auth import CallerIdentity
from rdflib import Dataset

from agent_fleet.ontology_service import graph_writes
from agent_fleet.ontology_service import main as eo

_STORE = "http://fuseki.test:3030/ds/update"
_TOPAZ = "http://topaz.test"
_SUBJECT = "http://internal/components/NSR01L30NXT5G"
_STATE = {"subject_iri": _SUBJECT, "disposition_state": "last_time_buy", "disposition_ref": "N1:P1"}
_RECORD = {"record_id": "rec-1", "canonical": '{"a": "b\\\\u0022"}', "format_fingerprint": "f",
           "pipeline_version": "1", "outcome": "ok", "admitted_by": "zz-admitter", "trust_rung": "t",
           "ruleset_ref": "r", "trust_table_ref": "t", "emitted_at_ms": 1}
_ROUTES = [
    pytest.param("/write_item_state", _STATE, "ontology.replace_properties", "mesh:writeItemState",
                 "http://internal/SUSTAINMENT_INSTANCES", _SUBJECT, id="state"),
    pytest.param("/write_decision_record", _RECORD, "ontology.append", "mesh:writeDecisionRecord",
                 "http://internal/SUSTAINMENT_DECISIONS", "http://internal/decision#rec-1", id="record"),
]
both = pytest.mark.parametrize("route, body, operation, capability, graph, address", _ROUTES)
_YES, _NO = httpx.Response(200, json={"check": True}), httpx.Response(200, json={"check": False})


class _World:
    """What was asked and sent, in order, and what the stand-ins answer."""

    def __init__(self):
        self.events, self.updates, self.asks = [], [], []
        self.answers = itertools.repeat(_YES)
        self.store = httpx.Response(200)
        self.caller = CallerIdentity("svc:engine-a", True, "test")

    def post(self, url, **kw):
        if url.startswith(_TOPAZ):
            self.events.append("ask")
            self.asks.append(kw["json"])
            answer = next(self.answers)
        else:
            self.events.append("store")
            self.updates.append((url, kw))
            answer = self.store
        if isinstance(answer, Exception):
            raise answer
        answer.request = httpx.Request("POST", url)
        return answer


@pytest.fixture
def world(monkeypatch):
    w = _World()

    async def _nothing_there(query):
        return False

    monkeypatch.setattr(httpx, "post", w.post)
    monkeypatch.setattr(eo, "_run_ask", _nothing_there)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(eo, "TOPAZ_DIRECTORY_URL", _TOPAZ)
    monkeypatch.setattr(eo, "_JENA_UPDATE_ENDPOINT", _STORE)
    monkeypatch.setattr(eo, "_JENA", dataclasses.replace(eo._JENA, auth=("admin", "pw"), missing=()))
    for route in eo.app.routes:
        if getattr(route, "path", "") in ("/write_item_state", "/write_decision_record"):
            for dep in route.dependant.dependencies:
                if dep.call.__name__ == "transport_auth":
                    monkeypatch.setitem(eo.app.dependency_overrides, dep.call, lambda: w.caller)
    return w


def _call(route, body):
    return TestClient(eo.app, raise_server_exceptions=False).post(route, json=body)


def _records(capsys):
    return [x for x in capsys.readouterr().err.splitlines() if x.startswith("graph write operation=")]


# -- what did not move -------------------------------------------------------------------------------

@both
def test_the_request_to_the_store_is_the_one_it_was(world, route, body, operation, capability, graph, address):
    reply = _call(route, body)
    assert reply.status_code == 200
    ((url, sent),) = world.updates
    assert url == _STORE and list(sent["data"]) == ["update"] and sent["timeout"] == 5.0
    request = httpx.Request("POST", url)
    assert next(sent["auth"].auth_flow(request)).headers["authorization"] == \
        next(httpx.BasicAuth("admin", "pw").auth_flow(httpx.Request("POST", url))).headers["authorization"]


def test_the_replies_are_the_ones_they_were(world):
    assert _call("/write_item_state", _STATE).json() == {
        "ok": True, "subject_iri": _SUBJECT, "disposition_state": "last_time_buy"}
    assert _call("/write_decision_record", _RECORD).json() == {
        "ok": True, "record_id": "rec-1", "status": "appended",
        "graph": "http://internal/SUSTAINMENT_DECISIONS"}


@pytest.mark.parametrize("answer, said", [
    (httpx.Response(500, text="zz-store-said"), "store_error status=500"),
    (httpx.Response(503, text="zz-store-said"), "unreachable status=503"),
    (httpx.Response(401, text="zz-store-said"), "store_error status=401"),
    (httpx.Response(302, text="zz-store-said"), "store_error status=302"),
    (httpx.ConnectError("zz-store-said"), "unreachable status=None"),
    (httpx.ReadTimeout("zz-store-said"), "unreachable status=None"),
], ids=["500", "503", "401", "302", "connect", "timeout"])
@both
def test_a_store_that_does_not_take_the_write_is_still_a_500(
        world, caplog, capsys, answer, said, route, body, operation, capability, graph, address):
    caplog.set_level(logging.DEBUG)
    world.store = answer
    reply = _call(route, body)
    assert (reply.status_code, reply.text) == (500, "Internal Server Error")
    lines = [r.getMessage() for r in caplog.records]
    assert f"graph write stopped: reason={said} capability={capability} caller=svc:engine-a" in lines
    (uncaught,) = [x for x in lines if "an exception no route caught" in x]
    assert f"reason={said.split()[0]} type=WriteFailed" in uncaught
    assert "zz-store-said" not in caplog.text + capsys.readouterr().err


@both
def test_what_the_deployment_did_not_set_is_named_as_before(
        world, monkeypatch, route, body, operation, capability, graph, address):
    monkeypatch.setattr(eo, "_JENA", dataclasses.replace(eo._JENA, auth=None, missing=("FUSEKI_PASSWORD",)))
    reply = _call(route, body)
    assert (reply.status_code, reply.json()["detail"]) == (
        503, "deploy fault: Jena endpoint configured but FUSEKI_PASSWORD is not set")
    monkeypatch.setattr(eo, "_JENA_UPDATE_ENDPOINT", "")
    reply = _call(route, body)
    assert reply.status_code == 503
    assert reply.json()["detail"].startswith("deploy fault: JENA_UPDATE_ENDPOINT is not declared")
    assert world.updates == []


_NS = "http://internal/sustainment/pcn#"
_PROV = {"obtained_via": "obtainedVia", "corrected_by": "correctedBy", "extracted_value": "extractedValue",
         "corrected_value": "correctedValue", "evidence": "evidence"}


def _old_lit(v):
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "")


def _old_state_update(body):
    """The text the route sent before, copied from that version."""
    g, s = "http://internal/SUSTAINMENT_INSTANCES", body["subject_iri"]
    ins = [f'<{s}> <{_NS}dispositionState> "{_old_lit(body["disposition_state"])}" .',
           f'<{s}> <{_NS}dispositionRef> "{_old_lit(body["disposition_ref"])}" .']
    if body.get("proposed_by_ruleset"):
        ins.append(f'<{s}> <{_NS}proposedByRuleset> "{_old_lit(body["proposed_by_ruleset"])}" .')
    dropped = ["dispositionState", "dispositionRef", "proposedByRuleset"]
    for key, pred in _PROV.items():
        if key in body:
            dropped.append(pred)
            if body[key] is not None:
                ins.append(f'<{s}> <{_NS}{pred}> "{_old_lit(body[key])}" .')
    return "".join(f"DELETE WHERE {{ GRAPH <{g}> {{ <{s}> <{_NS}{p}> ?v{n} }} }} ;\n"
                   for n, p in enumerate(dropped)) + f"INSERT DATA {{ GRAPH <{g}> {{ {' '.join(ins)} }} }}"


def _old_record_update(body):
    d, s = "http://internal/decision#", f"http://internal/decision#{body['record_id']}"
    fields = [("canonical", "canonical"), ("formatFingerprint", "format_fingerprint"),
              ("pipelineVersion", "pipeline_version"), ("outcome", "outcome"), ("admittedBy", "admitted_by"),
              ("trustRung", "trust_rung"), ("era", "era"), ("rulesetRef", "ruleset_ref"),
              ("trustTableRef", "trust_table_ref"), ("emittedAtMs", "emitted_at_ms")]
    lines = [f"<{s}> a <{d}DecisionRecord> ."] + [
        f'<{s}> <{d}{p}> "{_old_lit(str(({"era": "commissioning"} | body)[k]))}" .' for p, k in fields]
    return "INSERT DATA { GRAPH <http://internal/SUSTAINMENT_DECISIONS> {\n" + "\n".join(lines) + "\n} }"


def _held():
    """A store that already holds: a stamp with every property on the subject and on another part, a fact
    of the subject the stamp does not own, and the subject's stamp in another graph."""
    ds, g = Dataset(), "http://internal/SUSTAINMENT_INSTANCES"
    props = ["dispositionState", "dispositionRef", "proposedByRuleset", *_PROV.values()]
    for s in (_SUBJECT, _SUBJECT + "-other"):
        ds.update(f"INSERT DATA {{ GRAPH <{g}> {{ " + " ".join(f'<{s}> <{_NS}{p}> "old" .' for p in props)
                  + f' <{s}> <{_NS}mpn> "kept" . }} }}')
    ds.update(f'INSERT DATA {{ GRAPH <http://internal/OTHER> {{ <{_SUBJECT}> <{_NS}dispositionState> "old" . }} }}')
    return ds


def _after(*updates):
    ds = _held()
    for u in updates:
        ds.update(u)
    return {tuple(map(str, q)) for q in ds.quads()}


_AWKWARD = ['plain', 'q"uote', 'back\\slash', 'line\nend', 'cr\r\nlf', '\\u0022', '\\"', '\\', '"', "} } ;", "Größe",
            "\u2028", "\u00a0", "", "> <", "{\"a\": \"b\\\\\"}", "\\U00000022 .", "a" * 300_000]


@pytest.mark.parametrize("more", [
    {}, {"proposed_by_ruleset": "rules@v1"},
    {"obtained_via": "steward", "corrected_by": "p", "extracted_value": None, "corrected_value": "c", "evidence": "e"},
    {"extracted_value": None}, {"evidence": ""},
    *({"disposition_ref": v, "corrected_value": v, "proposed_by_ruleset": v} for v in _AWKWARD),
], ids=lambda m: ascii(list(m.values())[:1])[:24])
def test_the_store_holds_the_same_after_a_stamp(world, more):
    body = _STATE | more
    for _ in range(2):
        assert _call("/write_item_state", body).status_code == 200
    sent = [kw["data"]["update"] for _, kw in world.updates]
    old = _old_state_update(body)
    assert _after(sent[0]) == _after(old) == _after(*sent) != _after()


@pytest.mark.parametrize("value", _AWKWARD, ids=lambda v: ascii(v)[:24])
def test_the_store_holds_the_same_after_a_record(world, value):
    body = _RECORD | {"canonical": value, "outcome": value, "era": value}
    assert _call("/write_decision_record", body).status_code == 200
    ((_, kw),) = world.updates
    assert _after(kw["data"]["update"]) == _after(_old_record_update(body)) != _after()
    assert "DELETE" not in kw["data"]["update"].replace(_old_lit(value), "")


def test_a_tab_is_sent_as_it_was(world):
    """On its own, because the in-memory store's parser turns a tab into spaces by its column."""
    assert _call("/write_decision_record", _RECORD | {"canonical": "a\tb"}).status_code == 200
    assert '"a\tb"' in world.updates[0][1]["data"]["update"]


def test_no_escaped_text_is_refused_by_the_writer():
    """The SDK checks the form of every statement. Whatever a caller sends as a value passes it."""
    from iagent_mesh.writers.jena import check_triple_shape

    from agent_fleet.ontology_service.state_sparql import sparql_lit

    rng = random.Random(7)
    pieces = ['\\', '"', "u0022", "U00000022", "\n", "\r", "'", " .", "<", ">", "{", "}", "a", "é", "\x00", "\x85", "@en", "^^"]
    texts = ["".join(rng.choices(pieces, k=rng.randint(0, 9))) for _ in range(20_000)]
    assert [t for t in texts if check_triple_shape("http://s", [f'<http://s> <http://p> "{sparql_lit(t)}" .'])] == []


# -- the writer asks for itself ----------------------------------------------------------------------

@both
def test_the_capability_is_asked_twice_and_the_record_comes_before_the_store(
        world, monkeypatch, route, body, operation, capability, graph, address):
    real = eo._graph_writes.print_record
    monkeypatch.setattr(
        eo._graph_writes, "print_record", lambda line: (world.events.append("record"), real(line)))
    assert _call(route, body).status_code == 200
    assert world.events == ["ask", "ask", "record", "store"]
    assert world.asks[0] == world.asks[1]
    assert (world.asks[1]["object_id"], world.asks[1]["relation"], world.asks[1]["subject_id"]) == (
        capability, "can_invoke", "svc:engine-a")


_OUTAGES = [httpx.ConnectError("down"), httpx.Response(500), httpx.Response(200, text="not json"),
            httpx.Response(200, json={"check": "yes"})]


@pytest.mark.parametrize("answer, status, reason", [
    (_NO, 403, "not_granted"), (httpx.Response(404), 403, "not_granted"),
    *((o, 503, "authorizer_unavailable") for o in _OUTAGES),
], ids=["no", "404", "down", "500", "not-json", "not-a-yes"])
@both
def test_a_second_ask_that_is_not_a_yes_writes_nothing_and_answers_as_the_first(
        world, caplog, capsys, answer, status, reason, route, body, operation, capability, graph, address):
    world.answers = iter([answer])
    first = _call(route, body)
    world.answers = iter([_YES, answer])
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    second = _call(route, body)
    assert first.status_code == second.status_code == status
    assert first.json() == second.json()
    assert world.updates == [] and _records(capsys) == []
    assert f"graph write stopped: reason={reason} capability={capability} caller=svc:engine-a" in [
        r.getMessage() for r in caplog.records]


@both
def test_with_enforcement_off_the_write_goes_on_for_a_caller_without_a_name(
        world, monkeypatch, capsys, route, body, operation, capability, graph, address):
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    world.caller = CallerIdentity(None, False, "test")
    assert _call(route, body).status_code == 200
    assert world.events == ["store"]
    (line,) = _records(capsys)
    assert line.endswith(" caller=none")


@both
def test_with_enforcement_on_a_caller_without_a_name_is_denied(
        world, route, body, operation, capability, graph, address):
    world.caller = CallerIdentity(None, False, "test")
    assert _call(route, body).status_code == 403
    assert world.events == []


# -- the record --------------------------------------------------------------------------------------

@both
def test_the_record_is_one_line_that_says_who_wrote_what(
        world, capsys, route, body, operation, capability, graph, address):
    assert _call(route, body).status_code == 200
    sha8 = hashlib.sha256(address.encode()).hexdigest()[:8]
    assert _records(capsys) == [(
        f"graph write operation={operation} capability={capability} graph={graph} "
        f"address_sha8={sha8} caller=svc:engine-a")]


@pytest.mark.parametrize("caller", [
    CallerIdentity("zz-person@example.test", True, "test"),
    CallerIdentity("svc:zz-person\nforged", False, "test"),
], ids=["person", "unverified"])
@both
def test_a_person_or_an_unverified_name_is_a_short_hash(
        world, caplog, capsys, caller, route, body, operation, capability, graph, address):
    world.caller = caller
    assert _call(route, body).status_code == 200
    (line,) = _records(capsys)
    assert re.search(r" caller=sha8=[0-9a-f]{8}$", line) and "zz-person" not in line


class _Broken:
    def write(self, text):
        if text.startswith("graph write operation="):
            raise OSError("zz-sink-said")

    def flush(self):
        pass


@pytest.mark.parametrize("stderr", [_Broken(), None], ids=["broken", "absent"])
@both
def test_a_write_that_cannot_be_recorded_is_not_made(
        world, monkeypatch, caplog, stderr, route, body, operation, capability, graph, address):
    caplog.set_level(logging.DEBUG)
    with monkeypatch.context() as m:
        m.setattr(sys, "stderr", stderr)
        reply = _call(route, body)
    assert (reply.status_code, reply.json()["detail"]) == (503, {
        "error": "write_not_recorded", "message": "the write could not be recorded, so nothing was written"})
    assert world.updates == [] and "store" not in world.events
    assert "reason=not_recorded" in caplog.text and "zz-sink-said" not in caplog.text


# -- the declared address ----------------------------------------------------------------------------

@pytest.mark.parametrize("endpoint, address", [
    ("http://iagent-fuseki:3030/ds/update", ("http://iagent-fuseki:3030", "ds")),
    ("https://h/a/b/ds/update", ("https://h/a/b", "ds")),
    ("http://h/update", None), ("http://h/ds/sparql", None), ("http://h/ds/update/", None),
    ("http://h/ds/update?x=1", None), ("http://u:p@h/ds/update", None), ("ftp://h/ds/update", None),
    ("http://h//ds/update", None), ("", None),
])
def test_the_declared_address_is_the_one_posted_to_or_none(endpoint, address):
    assert graph_writes.writer_address(endpoint) == address
    if address:
        assert f"{address[0].rstrip('/')}/{address[1]}/update" == endpoint


@both
def test_an_address_of_another_form_is_named_as_a_deploy_fault(
        world, monkeypatch, route, body, operation, capability, graph, address):
    monkeypatch.setattr(eo, "_JENA_UPDATE_ENDPOINT", "http://u:zz-pw@h/ds/update")
    reply = _call(route, body)
    assert reply.status_code == 503 and "JENA_UPDATE_ENDPOINT must have the form" in reply.json()["detail"]
    assert "zz-pw" not in reply.text and world.updates == []


def test_the_chart_declares_that_form():
    from pathlib import Path

    chart = Path(eo.__file__).parents[2] / "helm" / "invincible-agent"
    said = [line.split(":", 1)[1].strip().strip('"') for f in ("templates/configmap.yaml", "values-sandbox.yaml")
            for line in (chart / f).read_text(encoding="utf-8").splitlines()
            if line.strip().startswith("JENA_UPDATE_ENDPOINT:")]
    assert len(said) == 2
    for value in said:
        declared = re.sub(r"\{\{.*?\}\}", "http://fuseki:3030", value)
        assert graph_writes.writer_address(declared) == (declared.removesuffix("/ds/update"), "ds"), json.dumps(value)
