"""`/policy_rules` reads the graph the request names, as the caller the token check verified.

A name that is blank, or has no letter or digit in it, names no graph: the reply is an empty graph's
and no store is asked (saf, 2026-12-25). With no verified caller no store is asked either, and the
reply is the one for a store that did not answer (saf, 2026-12-31)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from iagent_mesh.transport_auth import CallerIdentity  # noqa: E402

import agent_fleet.ontology_service.main as eo  # noqa: E402
from agent_fleet.ontology_service import policy_rules_sparql as names  # noqa: E402
from agent_fleet.restate_analyst.policy_rules_client import parse_policy_rules  # noqa: E402

NAMES_NOTHING = ["", " ", "\t\n", "-", "_", " - _ ", "!?"]
TURTLE = "<http://x/s> <http://x/p> <http://x/o> ."
SERVICE = "svc:engine-a"
URL = "http://fuseki/ds/query"


class _Store:
    """Answers a CONSTRUCT with `turtle` and an ASK with `holds`; `status` and `down` are switches."""

    def __init__(self):
        self.turtle, self.holds, self.status, self.down, self.queries = TURTLE, True, 200, False, []

    def __call__(self, url, *, data, headers):
        assert url == URL
        self.queries.append(data["query"])
        if self.down:
            raise ConnectionError("refused at http://fuseki:3030 for query-text")
        return type("R", (), {"status_code": self.status, "text": self.turtle,
                              "json": lambda _s: {"boolean": self.holds}})()

    @property
    def graphs(self) -> list[list[str]]:
        return [re.findall(r"<http://internal/([^>]*)>", q.split("GRAPH")[0]) for q in self.queries]


@pytest.fixture
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(eo, "_JENA_ENDPOINT", URL)
    monkeypatch.setattr(eo, "_JENA_ONTOLOGY", eo._JenaMeshOntology(
        endpoint=URL, post=s, service_vocabulary=eo._JENA_ONTOLOGY._service_vocabulary))
    _call_as(monkeypatch, CallerIdentity(SERVICE, True, "verified"))
    return s


def _call_as(monkeypatch, caller):
    monkeypatch.setattr(eo, "_current_caller", lambda: caller)


def _post(**body):
    return TestClient(eo.app, raise_server_exceptions=False).post("/policy_rules", json=body)


@pytest.mark.parametrize("name", NAMES_NOTHING, ids=repr)
def test_a_name_that_names_no_graph_reads_nothing(store, capsys, name):
    r = _post(graph=name, ruleset_label="v1")
    assert r.status_code == 200, r.text
    assert r.json() == {"turtle": "", "graph_nonempty": False, "graph": name, "ruleset_label": "v1"}
    assert store.queries == []
    assert "[Engine O] policy_rules: not read, reason=blank_graph\n" in capsys.readouterr().out


@pytest.mark.parametrize("configured", ["", URL], ids=["no store", "a store"])
def test_the_reply_does_not_depend_on_the_store(store, monkeypatch, configured):
    monkeypatch.setattr(eo, "_JENA_ENDPOINT", configured)
    assert _post(graph=" ").status_code == 200 and store.queries == []


def test_the_consumer_reads_it_as_not_found(store):
    body = _post(graph=" ").json()
    assert parse_policy_rules(body["turtle"], graph_nonempty=body["graph_nonempty"])["status"] == "not_found"


@pytest.mark.parametrize("name,graph", [("SUSTAINMENT", "SUSTAINMENT"), ("NO_GRANT", "NO_GRANT"),
                                        ("A-1", "A1"), ("x> <y", "xy")])
def test_control_a_real_name_is_read_as_before(store, name, graph):
    r = _post(graph=name)
    assert r.json() == {"turtle": TURTLE, "graph_nonempty": True, "graph": name, "ruleset_label": ""}
    assert store.graphs == [[graph, f"{graph}_INSTANCES"]] * 2


def test_control_a_request_that_names_no_graph_field_is_a_422(store):
    assert _post(ruleset_label="v1").status_code == 422 and store.queries == []


@pytest.mark.parametrize("name", [*NAMES_NOTHING, None], ids=repr)
def test_no_graph_can_be_named_from_such_a_name(name):
    """Refused here too, so a second caller cannot read another graph by mistake."""
    with pytest.raises(ValueError, match="names no graph"):
        names.graphs_of(name)


# ── who reads ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("who,kind", [(SERVICE, "service"), ("SVC:engine-a", "service"),
                                      ("pipeline:nightly", "service"), ("ana@example.test", "person")])
def test_the_read_is_made_as_the_verified_caller(store, monkeypatch, who, kind):
    _call_as(monkeypatch, CallerIdentity(who, True, "verified"))
    asked_as, real = [], eo._JENA_ONTOLOGY

    class _Spy:
        def construct_where(self, initiator, **kw):
            asked_as.append((initiator.subject, initiator.kind))
            return real.construct_where(initiator, **kw)

        def holds_triples(self, initiator, **kw):
            asked_as.append((initiator.subject, initiator.kind))
            return real.holds_triples(initiator, **kw)

    monkeypatch.setattr(eo, "_JENA_ONTOLOGY", _Spy())
    # A name in the body is no one's identity.
    r = _post(graph="SUSTAINMENT", user_email="other@example.test", caller_email="other@example.test",
              on_behalf_of="other@example.test")
    assert r.json()["turtle"] == TURTLE
    assert asked_as == [(who, kind)] * 2


@pytest.mark.parametrize("caller", [
    None, CallerIdentity(SERVICE, False, "no_token"), CallerIdentity(None, False, "no_token"),
    CallerIdentity(None, True, "verified"), CallerIdentity("  ", True, "verified"),
], ids=["none", "unverified", "nobody", "no subject", "blank subject"])
def test_with_no_verified_caller_the_reply_is_a_silent_stores_and_no_store_is_asked(
        store, monkeypatch, capsys, caller):
    store.down = True
    silent = _post(graph="SUSTAINMENT")
    assert silent.status_code == 500 and store.queries
    store.down, store.queries = False, []
    capsys.readouterr()

    _call_as(monkeypatch, caller)
    r = _post(graph="SUSTAINMENT", user_email="ana@example.test")
    assert (r.status_code, r.text) == (silent.status_code, silent.text)
    assert store.queries == []
    assert "[Engine O] policy_rules: not read, reason=caller_not_verified\n" in capsys.readouterr().out


def test_this_engines_reader_lets_a_service_name_the_rule_vocabulary_and_nothing_else():
    assert set(eo._JENA_ONTOLOGY._service_vocabulary) == {
        "http://internal/sustainment/pcn#DispositionRule", names.OWL_ONTOLOGY,
        "http://internal/sustainment/pcn#changeClass"}


# ── what a store that fails answers ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("fault", [
    {"down": True}, {"status": 503}, {"status": 400}, {"turtle": "<html>a proxy page</html>"},
    {"holds": None}], ids=["down", "503", "400", "not turtle", "no boolean"])
def test_a_store_that_fails_is_an_error_and_never_an_empty_ruleset(store, fault):
    for name, value in fault.items():
        setattr(store, name, value)
    r = _post(graph="SUSTAINMENT")
    assert (r.status_code, r.text) == (500, "Internal Server Error")


def test_the_log_says_a_reason_and_never_the_stores_own_text(store, capsys, caplog):
    """The reader's `detail` can hold the transport error's text, so it is neither sent nor logged."""
    store.down = True
    with caplog.at_level("DEBUG"):
        r = _post(graph="SUSTAINMENT")
    out = capsys.readouterr()
    written = out.out + out.err + caplog.text
    assert "route=policy_rules reason=unreachable type=SubstrateUnavailable" in written
    for text in ("refused at", "fuseki", "query-text"):
        assert text not in written and text not in r.text


def test_no_store_configured_is_a_503_as_before(store, monkeypatch):
    monkeypatch.setattr(eo, "_JENA_ENDPOINT", "")
    r = _post(graph="SUSTAINMENT")
    assert (r.status_code, r.json()) == (503, {"detail": "Jena query endpoint not configured"})


@pytest.mark.parametrize("holds,status", [(True, "empty"), (False, "not_found")])
def test_a_graph_without_rules_reads_as_before_to_the_consumer(store, holds, status):
    """Jena serves a CONSTRUCT that selected nothing as its prefix lines alone."""
    store.turtle, store.holds = "@prefix pcn: <http://internal/sustainment/pcn#> .\n", holds
    body = _post(graph="SUSTAINMENT").json()
    assert body["turtle"] == "" and body["graph_nonempty"] is holds
    for turtle in (body["turtle"], store.turtle):
        assert parse_policy_rules(turtle, graph_nonempty=holds)["status"] == status
