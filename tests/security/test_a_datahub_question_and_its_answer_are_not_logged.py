"""`/query_metadata` logs that DataHub answered, never what was asked or what came back.

The route asks whether THIS caller may see the served domain. Whoever reads the service's log was
never asked that. Until 2026-12-24 the wrapper printed the whole request and the whole answer, so
every asset name, description, owner and tag DataHub returned went to that log (saf's ruling of
2026-12-24, invincible-agent/lane/saf).

These call the real route with DataHub stubbed on loopback, and read both what is printed and what
the process's logger is handed.

NOT COVERED HERE: the lines for a refusal, a failed call and a GraphQL error still repeat text. They
are the next change, under the error-text rule."""
from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent_fleet.datahub_wrapper import main as wrapper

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
    """A DataHub on loopback. `answer` is what it says; `asked` is what it was sent."""
    stub = SimpleNamespace(answer=FOUND, asked=[])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            stub.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps(stub.answer).encode()
            self.send_response(200)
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
