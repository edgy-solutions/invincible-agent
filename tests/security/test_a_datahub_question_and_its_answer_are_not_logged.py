"""The DataHub wrapper logs what happened, never what was asked or what came back.

`/query_metadata` asks whether THIS caller may see the served domain. Whoever reads the service's log was
never asked that, so the log holds neither the question nor the answer (saf's ruling of 2026-12-24,
invincible-agent/lane/saf).

These call the real route with DataHub stubbed on loopback, and read both what is printed and what
the process's logger is handed.

A refusal, a failed call and a GraphQL error say a reason, a type, a hash and the NAME of a setting. An
account, an identifier and an asset's id are hashes. The last test reads every print and log call in the
wrapper, so a new line that prints anything else fails here."""
from __future__ import annotations

import ast
import asyncio
import inspect
import json
import logging
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent_fleet.datahub_wrapper import main as wrapper
from agent_fleet.utils import mesh_registration
from agent_fleet.utils.failure_text import REASONS, sha8

QUESTION = "which table holds zq-question-71f3"
NAME = "zq_asset_name_88ac"
ABOUT = "zq-description-5d10"
OWNER = "zq-owner-20be"
TAG = "zq-tag-c4c4"
PLANTED = (QUESTION, "zq-question-71f3", NAME, ABOUT, OWNER, TAG)

FOUND = {"data": {"searchAcrossEntities": {"searchResults": [{"entity": {
    "urn": f"urn:li:dataset:(urn:li:dataPlatform:hive,{NAME},PROD)",
    "type": "DATASET", "name": NAME, "properties": {"name": NAME, "description": ABOUT},
    "ownership": {"owners": [{"owner": {"username": OWNER}}]},
    "tags": {"tags": [{"tag": {"name": TAG, "properties": {"name": TAG}}}]},
}}] * 2}}}
NOTHING = {"data": {"searchAcrossEntities": {"searchResults": []}}}


@pytest.fixture
def datahub(monkeypatch):
    """A DataHub on loopback. `answer` is what it says, with `status`; `asked` is what it was sent."""
    stub = SimpleNamespace(answer=FOUND, asked=[], status=200)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            stub.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps(stub.answer).encode()
            self.send_response(stub.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # the stub's own access line is not the wrapper's
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(wrapper, "DATAHUB_GMS_URL", f"http://127.0.0.1:{server.server_port}/graphql")
    monkeypatch.setattr(wrapper, "DATAHUB_TOKEN", "")

    async def entitled(*_args, **_kwargs):
        return True, "test"
    monkeypatch.setattr(wrapper, "_domain_view_gate", entitled)
    yield stub
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def ask(capfd, caplog, **more):
    """The route's reply, and everything printed or logged while it was made."""
    caplog.clear()
    capfd.readouterr()
    with caplog.at_level(logging.DEBUG):
        reply = TestClient(wrapper.app).post(
            "/query_metadata",
            json={"user_query": QUESTION, "persona": "DATA_STEWARD",
                  "entitled_domains": [wrapper._ENGINE_D_SERVED_DOMAIN], **more})
    said = capfd.readouterr()
    return reply, said.out + said.err + "\n".join(
        f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)


def test_the_question_and_the_answer_are_in_no_line(datahub, capfd, caplog):
    reply, logged = ask(capfd, caplog, entity_type="dataset")

    # DataHub was sent the question and the caller was given the asset: neither check below is empty.
    assert datahub.asked[0]["variables"]["input"]["query"] == QUESTION
    assert reply.status_code == 200 and NAME in reply.text
    assert [w for w in PLANTED if w in logged] == []
    assert "[Engine D] DataHub answered: status=200 results=2 entity_type=DATASET" in logged


def test_an_answer_with_no_result_says_nought(datahub, capfd, caplog):
    datahub.answer = NOTHING
    reply, logged = ask(capfd, caplog)
    assert reply.status_code == 200
    assert "DataHub answered: status=200 results=0 entity_type=any" in logged
    assert [w for w in PLANTED if w in logged] == []


def test_a_type_that_is_not_datahubs_is_not_repeated(datahub, capfd, caplog):
    """The field is free text, so it can carry anything the caller typed."""
    reply, logged = ask(capfd, caplog, entity_type="zq-typed-9e02")
    assert reply.status_code == 200
    assert "entity_type=not-in-the-list" in logged
    assert "zq-typed-9e02" not in logged.lower()


def test_the_types_are_the_ones_datahub_listed_at_startup(datahub, monkeypatch, capfd, caplog):
    """A type the fallback five do not have is named once DataHub's own list has it."""
    monkeypatch.setattr(wrapper, "_ENTITY_TYPES", wrapper._ENTITY_TYPES)
    monkeypatch.setattr(wrapper, "_DYNAMIC_SCHEMA_CACHE", wrapper._DYNAMIC_SCHEMA_CACHE)
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "false")
    datahub.answer = {"data": {"__type": {"enumValues": [{"name": "GLOSSARY_TERM"}]}}}
    with TestClient(wrapper.app):
        datahub.answer = NOTHING
        _, logged = ask(capfd, caplog, entity_type="glossary_term")
    assert "entity_type=GLOSSARY_TERM" in logged


# a failure ------------------------------------------------------------------------------------------

MESSAGE = 'zq-message-61aa: Variable "input" got invalid value "zq-value-0d3e"'
ACCOUNT = "zq-person@example.test"
ASSET = "urn:li:dataset:(urn:li:dataPlatform:hive,zq_urn_4b7d,PROD)"
REFUSED = {"data": None, "errors": [{"message": MESSAGE, "path": ["zq-path-f1f1"]}, {"message": "zq-second"}]}
REFUSED_SAID = f"errors=2 sha8={sha8(MESSAGE + '; zq-second')}"
SAID = r"reason=[a-z_]+ type=[A-Za-z]+ sha8=[0-9a-f]{8}"


def call(capfd, caplog, path, body=None, **params):
    """The route's reply, and every line of the WRAPPER's own: httpx logs the test's request too."""
    caplog.clear()
    capfd.readouterr()
    client = TestClient(wrapper.app)
    with caplog.at_level(logging.DEBUG):
        reply = client.post(path, json=body) if body is not None else client.get(path, params=params)
    return reply, own_lines(capfd, caplog)


def own_lines(capfd, caplog):
    said = capfd.readouterr()
    ours = [r for r in caplog.records if r.name.split(".")[0] not in ("httpx", "httpcore", "asyncio")]
    # A traceback ends in the exception's message, whichever handler formats it.
    assert [r.getMessage() for r in ours if r.exc_info] == []
    return said.out + said.err + "\n".join(r.getMessage() for r in ours)


def clean(text, *also):
    """Nothing planted, no address, and no account in `text`."""
    held = [w for w in ("zq-", "zq_", "127.0.0.1", "example.test", *also) if w in text]
    assert held == [], text


def nobody_home(monkeypatch):
    monkeypatch.setattr(wrapper, "DATAHUB_GMS_URL", "http://127.0.0.1:1/zq-path-in-the-address")


def question(**more):
    return {"user_query": QUESTION, "caller_email": ACCOUNT,
            "entitled_domains": [wrapper._ENGINE_D_SERVED_DOMAIN], **more}


def short_answer(reply):
    assert reply.status_code == 200, reply.text
    return reply.json()["data"]["short_answer"]


def test_a_type_datahub_does_not_have_is_named_to_the_caller_with_the_valid_ones(datahub, capfd, caplog):
    datahub.answer = REFUSED
    reply, logged = call(capfd, caplog, "/query_metadata", question(entity_type="zqtyped"))
    said = short_answer(reply)
    assert "rejected" in said and "'zqtyped' is not an entity type" in said
    assert all(name in said for name in wrapper._ENTITY_TYPES)
    clean(reply.text)
    assert "not the same as 'no asset found'" in reply.text.lower()
    assert f"entity_type=not-in-the-list: {REFUSED_SAID}" in logged
    clean(logged, "zqtyped")


@pytest.mark.parametrize("asked", [{"entity_type": "dataset"}, {}])
def test_a_refusal_for_another_reason_is_not_an_empty_result(datahub, capfd, caplog, asked):
    datahub.answer = REFUSED
    reply, logged = call(capfd, caplog, "/query_metadata", question(**asked))
    said = short_answer(reply)
    assert "reason=datahub-rejected-query errors=2" in said and "not an empty result" in said
    assert "not an entity type" not in said
    clean(reply.text)
    assert "not the same as 'no asset found'" in reply.text.lower()
    assert f"entity_type={'DATASET' if asked else 'any'}: {REFUSED_SAID}" in logged
    clean(logged)


def test_an_error_datahub_did_not_put_in_the_usual_shape(datahub, capfd, caplog):
    datahub.answer = {"errors": ["zq-bare", {"message": None}]}
    reply, logged = call(capfd, caplog, "/query_metadata", question())
    assert "errors=2" in short_answer(reply)
    assert f"errors=2 sha8={sha8('zq-bare; ')}" in logged
    clean(reply.text + logged)


@pytest.mark.parametrize("errors", ["zq-bare", {"message": "zq-bare"}, 7734, True])
def test_errors_that_are_not_a_list_are_one_error(datahub, capfd, caplog, errors):
    datahub.answer = {**FOUND, "errors": errors}
    reply, logged = call(capfd, caplog, "/query_metadata", question())
    assert "reason=datahub-rejected-query errors=1." in short_answer(reply)
    assert f"entity_type=any: errors=1 type={type(errors).__name__}\n" in logged
    clean(reply.text + logged, "7734")


@pytest.mark.parametrize("errors", ["zq-bare", {"message": "zq-bare"}, 7734, True])
def test_errors_that_are_not_a_list_take_no_result_away(datahub, known_schema, capfd, caplog, errors):
    """What stands beside them is still given, and the line names their type, not their value."""
    said = f"errors=1 type={type(errors).__name__}"
    tool = {"entity": {"urn": "urn:li:zq-tool", "properties": {"name": "zq-tool"}}}
    datahub.answer = {"errors": errors, "data": {"searchAcrossEntities": {"searchResults": [tool]}}}
    reply, logged = call(capfd, caplog, "/find_tools", ontology_uri="http://zq-ontology/#Part")
    assert [t["name"] for t in reply.json()["tools"]] == ["zq-tool"], reply.json()
    assert "error" not in reply.json() and said in logged
    clean(logged, "7734")

    datahub.answer = {**FOUND, "errors": errors}
    reply, logged = call(capfd, caplog, "/resolve_instance", {"identifier": NAME})
    assert len(reply.json()["candidates"]) == 1, reply.json()
    assert said in logged
    clean(logged, "7734")


def test_an_answer_that_is_a_list_is_a_failure_with_a_reason(datahub, known_schema, capfd, caplog):
    datahub.answer = [FOUND]
    reply, logged = call(capfd, caplog, "/find_tools", ontology_uri="http://zq-ontology/#Part")
    assert reply.status_code == 200 and reply.json()["tools"] == []
    assert reply.json()["error"] in REASONS
    assert f"reason={reply.json()['error']} type=AttributeError" in logged
    clean(logged)


def test_a_store_that_answers_with_an_error_keeps_its_status(datahub, capfd, caplog):
    datahub.status, datahub.answer = 503, {"zq-body": MESSAGE}
    reply, logged = call(capfd, caplog, "/query_metadata", question())
    assert short_answer(reply) == "The DataHub API returned an error."
    assert re.search(r"status=503 reason=store_error type=HTTPStatusError sha8=[0-9a-f]{8} "
                     r"setting=DATAHUB_GMS_URL", logged), logged
    clean(reply.text + logged)


def test_a_store_that_is_not_there(datahub, monkeypatch, capfd, caplog):
    nobody_home(monkeypatch)
    reply, logged = call(capfd, caplog, "/query_metadata", question())
    assert short_answer(reply) == "The DataHub API is currently unreachable."
    assert re.search(r"RequestError\): reason=unreachable_refused type=ConnectError sha8=[0-9a-f]{8} "
                     r"setting=DATAHUB_GMS_URL", logged), logged
    clean(reply.text + logged)


def test_an_answer_that_cannot_be_read(datahub, monkeypatch, capfd, caplog):
    def broken(*_a, **_k):
        raise ValueError(MESSAGE)
    monkeypatch.setattr(wrapper.httpx, "AsyncClient", broken)
    reply, logged = call(capfd, caplog, "/query_metadata", question())
    assert short_answer(reply) == "The DataHub API is currently unreachable."
    assert f"search: reason=error type=ValueError sha8={sha8(MESSAGE)} setting=DATAHUB_GMS_URL" in logged
    clean(reply.text + logged)


@pytest.mark.parametrize("who, printed", [
    (ACCOUNT, f"sha8={sha8(ACCOUNT)}"), ("svc:engine-a", "'svc:engine-a'"),
    ("pipeline:nightly", "'pipeline:nightly'"),
    ("svc:engine-a zq-typed", f"sha8={sha8('svc:engine-a zq-typed')}")])
def test_a_refused_caller_is_a_hash_and_the_question_is_gone(datahub, monkeypatch, capfd, caplog, who, printed):
    async def refused(*_a, **_k):
        return False, "in_code_entitled_domains"
    monkeypatch.setattr(wrapper, "_domain_view_gate", refused)
    reply, logged = call(capfd, caplog, "/query_metadata", question(caller_email=who))
    assert short_answer(reply).startswith("Not entitled") and datahub.asked == []
    assert (f"QUERY_METADATA DENIED (in_code_entitled_domains): served_domain={wrapper._ENGINE_D_SERVED_DOMAIN} "
            f"caller={printed} entitled_domains=['{wrapper._ENGINE_D_SERVED_DOMAIN}'] "
            "persona=DATA_STEWARD") in logged
    clean(logged)


# the other routes -----------------------------------------------------------------------------------

@pytest.fixture
def known_schema(monkeypatch):
    async def known():
        return {"dataset_has_top_level_customProperties": False,
                "dataset_properties_has_customProperties": True}
    monkeypatch.setattr(wrapper, "_discover_schema_features", known)


def test_find_tools_says_why_and_not_what(datahub, known_schema, monkeypatch, capfd, caplog):
    uri = "http://zq-ontology/#Part"
    datahub.answer = REFUSED
    reply, logged = call(capfd, caplog, "/find_tools", ontology_uri=uri)
    assert reply.json() == {"tools": [], "ontology_uri": uri}
    assert f"ontology_uri sha8={sha8(uri)}: {REFUSED_SAID}" in logged
    clean(logged)

    nobody_home(monkeypatch)
    reply, logged = call(capfd, caplog, "/find_tools", ontology_uri=uri)
    assert reply.json() == {"tools": [], "error": "unreachable_refused"} and "unreachable_refused" in REASONS
    assert re.search(rf"ontology_uri sha8={sha8(uri)}: {SAID} setting=DATAHUB_GMS_URL", logged), logged
    clean(logged)


@pytest.mark.parametrize("errors", [None, []])
def test_find_tools_keeps_the_tools_when_the_errors_key_is_empty(datahub, known_schema, capfd, caplog, errors):
    """GraphQL lets a server send the key with nothing in it: that is an answer, not a refusal."""
    tool = {"entity": {"urn": "urn:li:zq-tool", "properties": {"name": "zq-tool"}}}
    datahub.answer = {"errors": errors, "data": {"searchAcrossEntities": {"searchResults": [tool]}}}
    reply, logged = call(capfd, caplog, "/find_tools", ontology_uri="http://zq-ontology/#Part")
    assert [t["name"] for t in reply.json()["tools"]] == ["zq-tool"], reply.json()
    assert "error" not in reply.json()
    assert "GraphQL errors" not in logged
    clean(logged)


def test_resolve_instance_says_why_and_not_what(datahub, monkeypatch, capfd, caplog):
    datahub.answer = REFUSED
    reply, logged = call(capfd, caplog, "/resolve_instance", {"identifier": "zq_named"})
    assert reply.json()["candidates"] == []
    assert f"identifier sha8={sha8('zq_named')}: {REFUSED_SAID}" in logged
    clean(logged)

    nobody_home(monkeypatch)
    reply, logged = call(capfd, caplog, "/resolve_instance", {"identifier": "zq_named"})
    assert reply.json()["candidates"] == []
    assert re.search(rf"identifier sha8={sha8('zq_named')}: {SAID} setting=DATAHUB_GMS_URL", logged), logged
    clean(logged)


def test_an_alias_is_counted_by_its_hashes(datahub, capfd, caplog):
    asked, label, urn = "zqsales 360 dashboard", "Zqsales 360", "urn:li:dashboard:(superset,zq77)"
    datahub.answer = {"data": {"searchAcrossEntities": {"searchResults": [
        {"entity": {"urn": urn, "type": "DASHBOARD", "info": {"name": label}}}]}}}
    reply, logged = call(capfd, caplog, "/resolve_instance", {"identifier": asked})
    [top] = reply.json()["candidates"]
    assert (top["label"], top["instance_id"]) == (label, urn) and top["score"] < 1.0
    assert (f"RESOLVE_INSTANCE_ALIAS identifier={sha8(asked)} resolved_to={sha8(label)} urn={sha8(urn)} "
            f"score={top['score']:.2f} reduced_query={sha8('zqsales 360')}") in logged
    clean(logged.lower(), "zqsales", "zq77")


def test_lineage_says_why_and_not_whose(datahub, monkeypatch, capfd, caplog):
    body = {"subjects": [{"urn": ASSET, "answer_id": "a"}, {"urn": ASSET + "2", "answer_id": "b"}],
            "caller_email": ACCOUNT, "entitled_domains": [wrapper._ENGINE_D_SERVED_DOMAIN]}
    nobody_home(monkeypatch)
    monkeypatch.setattr(wrapper, "ENABLE_AGENTIC_AUTH", False)
    reply, logged = call(capfd, caplog, "/lineage_edges", body)
    assert reply.json() == {"edges": [], "error": "lineage_unavailable"}
    assert re.search(rf"failed for 2 subjects: {SAID} setting=DATAHUB_GMS_URL", logged), logged
    clean(logged)

    async def refused(*_a, **_k):
        return False, "in_code_entitled_domains"
    monkeypatch.setattr(wrapper, "_domain_view_gate", refused)
    reply, logged = call(capfd, caplog, "/lineage_edges", {**body, "entitled_domains": []})
    assert f"LINEAGE_EDGES DENIED: caller=sha8={sha8(ACCOUNT)} entitled=[]" in logged
    clean(logged)


def test_lineage_by_platform_says_why_and_not_whose(datahub, monkeypatch, capfd, caplog):
    body = {"subject_urn": ASSET, "platforms": ["zq-platform"], "caller_email": ACCOUNT}
    subject = f"subject sha8={sha8(ASSET)}"

    datahub.answer = {"data": {"scrollAcrossLineage": {"searchResults": []}}}
    reply, logged = call(capfd, caplog, "/lineage_by_platform", body)
    assert reply.json()["platforms_requested"] == ["zq-platform"]
    assert f"{subject} platforms=1 considered=0 matched=0 truncated=False" in logged
    clean(logged)

    datahub.answer = REFUSED
    reply, logged = call(capfd, caplog, "/lineage_by_platform", body)
    assert reply.json()["error"] == "lineage_unavailable"
    assert re.search(rf"failed for {subject}: {SAID} setting=DATAHUB_GMS_URL", logged), logged
    clean(logged)

    async def refused(*_a, **_k):
        return False, "topaz_can_view"
    monkeypatch.setattr(wrapper, "_domain_view_gate", refused)
    reply, logged = call(capfd, caplog, "/lineage_by_platform", body)
    assert reply.json()["access_denied"] is True
    assert f"caller=sha8={sha8(ACCOUNT)}" in logged
    clean(logged)


def test_an_authorizer_that_cannot_be_asked(monkeypatch, capfd, caplog):
    monkeypatch.setattr(wrapper, "TOPAZ_AUTHORIZER_URL", "http://127.0.0.1:1/zq-topaz")
    with pytest.raises(wrapper.HTTPException) as refused:
        asyncio.run(wrapper._topaz_can_view(ACCOUNT, "SERVED"))
    assert refused.value.status_code == 503
    logged = own_lines(capfd, caplog)
    assert re.search(rf"unavailable for SERVED: {SAID} setting=TOPAZ_AUTHORIZER_URL", logged), logged
    clean(logged)

    def broken(*_a, **_k):
        raise ValueError(MESSAGE)
    caplog.clear()
    monkeypatch.setattr(wrapper.httpx, "AsyncClient", broken)
    assert asyncio.run(wrapper._topaz_can_view(ACCOUNT, "SERVED")) is False
    logged = own_lines(capfd, caplog)
    assert re.search(rf"FAILED for sha8={sha8(ACCOUNT)}/SERVED \(fail-closed DENY\): {SAID} "
                     "setting=TOPAZ_AUTHORIZER_URL", logged), logged
    clean(logged)


def test_a_startup_that_fails_says_which_setting(datahub, monkeypatch, capfd, caplog):
    monkeypatch.setattr(wrapper, "_ENTITY_TYPES", wrapper._ENTITY_TYPES)
    monkeypatch.setattr(wrapper, "_DYNAMIC_SCHEMA_CACHE", wrapper._DYNAMIC_SCHEMA_CACHE)
    monkeypatch.setattr(wrapper, "_schema_cache", None)

    def broken(*_a, **_k):
        raise ValueError(MESSAGE)
    # Both names the wrapper may import it by: another test may have made the flat one importable.
    stub = SimpleNamespace(**{**vars(mesh_registration), "register_engine_to_mesh": broken})
    for name in ("utils.mesh_registration", mesh_registration.__name__):
        monkeypatch.setitem(sys.modules, name, stub)
    nobody_home(monkeypatch)
    with TestClient(wrapper.app):
        logged = own_lines(capfd, caplog)
    assert re.search(rf"introspect DataHub schema at startup: {SAID} setting=DATAHUB_GMS_URL", logged), logged
    assert f"registration failed: reason=error type=ValueError sha8={sha8(MESSAGE)}" in logged
    clean(logged)

    caplog.clear()
    asyncio.run(wrapper._discover_schema_features())
    logged = own_lines(capfd, caplog)
    assert re.search(rf"introspection failed \({SAID} setting=DATAHUB_GMS_URL\)", logged), logged
    clean(logged)


# every line -----------------------------------------------------------------------------------------

#: What a line may print besides a constant. A helper's result is a reason, a type, a hash or a type
#: DataHub lists; a `len` is a number.
HELPERS = {"_answered", "_errors_said", "_type_said", "account", "failure", "len", "read_failure",
           "sha8"}
#: The rest, each with why it holds nothing that was asked or answered.
PLAIN = {
    "'ENFORCING' if ENABLE_AGENTIC_AUTH else 'DISABLED'": "one of two words",
    "'explicit config' if _AGENTIC_AUTH_RAW is not None else 'DEFAULT'": "one of two words",
    "_ENGINE_D_SERVED_DOMAIN": "this deployment's own domain",
    "domain": "the same: `_topaz_can_view` is only ever asked about the served domain",
    "gate_basis": "one of the gate's two words",
    "entitled": "the caller's domains; saf's ruling of 2026-12-24 keeps them",
    "request.persona": "saf's ruling of 2026-12-24 keeps it",
    "exc.response.status_code": "a number",
    "top.score": "a number",
    "features['dataset_has_top_level_customProperties']": "true or false",
    "features['dataset_properties_has_customProperties']": "true or false",
    "result['considered_count']": "a number",
    "result['match_count']": "a number",
    "result['truncated']": "true or false",
}
WRITERS = {"print", "debug", "info", "warning", "warn", "error", "exception", "critical", "log",
           "print_exc", "print_exception", "write"}


def printed(call):
    """The parts of a print or log call that are not constants. A keyword is one too: `exc_info=True`
    prints the whole exception."""
    for arg in call.args:
        if isinstance(arg, ast.JoinedStr):
            yield from (v.value for v in arg.values if isinstance(v, ast.FormattedValue))
        elif not isinstance(arg, ast.Constant):
            yield arg
    yield from (k for k in call.keywords if k.arg != "flush")


def test_every_line_the_wrapper_prints_is_accounted_for():
    calls = [n for n in ast.walk(ast.parse(inspect.getsource(wrapper))) if isinstance(n, ast.Call)
             and getattr(n.func, "attr", getattr(n.func, "id", "")) in WRITERS]
    assert len(calls) >= 25, "the reader found too few lines to have read the file"
    unlisted, used = [], set()
    for call_ in calls:
        for part in printed(call_):
            if isinstance(part, ast.Call) and getattr(part.func, "id", "") in HELPERS:
                continue
            text = ast.unparse(part)
            used.add(text)
            if text not in PLAIN:
                unlisted.append(f"line {call_.lineno}: {text}")
    assert unlisted == [], "print a reason, a hash or a number, or list the value with why it is safe"
    assert set(PLAIN) - used == set(), "a listed value no line prints"


def test_the_topaz_ask_is_only_about_the_served_domain():
    """`PLAIN` lists `domain` on this ground."""
    asked = [ast.unparse(n.args[1]) for n in ast.walk(ast.parse(inspect.getsource(wrapper)))
             if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_topaz_can_view"]
    assert asked and set(asked) == {"_ENGINE_D_SERVED_DOMAIN"}
