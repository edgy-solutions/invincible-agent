"""`/policy_rules` reads the graph the request names. A name that is blank, or has no letter or digit in
it, names no graph: the reply is an empty graph's and no store is asked (saf, 2026-12-25)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import agent_fleet.ontology_service.main as eo  # noqa: E402
from agent_fleet.ontology_service import policy_rules_sparql as builders  # noqa: E402
from agent_fleet.restate_analyst.policy_rules_client import parse_policy_rules  # noqa: E402

NAMES_NOTHING = ["", " ", "\t\n", "-", "_", " - _ ", "!?"]
TURTLE = "<http://x/s> <http://x/p> <http://x/o> ."


@pytest.fixture
def asked(monkeypatch):
    """The graphs each query named, in order. The store holds triples in every graph."""
    named: list[list[str]] = []

    class _Jena:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def post(self, _url, data, headers):
            named.append(re.findall(r"<http://internal/([^>]*)>", data["query"].split("GRAPH")[0]))
            return type("R", (), {"text": TURTLE, "raise_for_status": lambda _s: None,
                                  "json": lambda _s: {"boolean": True}})()

    monkeypatch.setattr(eo, "_JENA_ENDPOINT", "http://fuseki/ds/query")
    monkeypatch.setattr(eo, "_jena_client", _Jena)
    return named


def _post(**body):
    return TestClient(eo.app, raise_server_exceptions=False).post("/policy_rules", json=body)


@pytest.mark.parametrize("name", NAMES_NOTHING, ids=repr)
def test_a_name_that_names_no_graph_reads_nothing(asked, capsys, name):
    r = _post(graph=name, ruleset_label="v1")
    assert r.status_code == 200, r.text
    assert r.json() == {"turtle": "", "graph_nonempty": False, "graph": name, "ruleset_label": "v1"}
    assert asked == []
    assert "[Engine O] policy_rules: not read, reason=blank_graph\n" in capsys.readouterr().out


@pytest.mark.parametrize("configured", ["", "http://fuseki/ds/query"], ids=["no store", "a store"])
def test_the_reply_does_not_depend_on_the_store(asked, monkeypatch, configured):
    monkeypatch.setattr(eo, "_JENA_ENDPOINT", configured)
    assert _post(graph=" ").status_code == 200 and asked == []


def test_the_consumer_reads_it_as_not_found(asked):
    body = _post(graph=" ").json()
    assert parse_policy_rules(body["turtle"], graph_nonempty=body["graph_nonempty"])["status"] == "not_found"


@pytest.mark.parametrize("name,graph", [("SUSTAINMENT", "SUSTAINMENT"), ("NO_GRANT", "NO_GRANT"),
                                        ("A-1", "A1"), ("x> <y", "xy")])
def test_control_a_real_name_is_read_as_before(asked, name, graph):
    r = _post(graph=name)
    assert r.json() == {"turtle": TURTLE, "graph_nonempty": True, "graph": name, "ruleset_label": ""}
    assert asked == [[graph, f"{graph}_INSTANCES"]] * 2


def test_control_a_request_that_names_no_graph_field_is_a_422(asked):
    assert _post(ruleset_label="v1").status_code == 422 and asked == []


@pytest.mark.parametrize("name", [*NAMES_NOTHING, None], ids=repr)
def test_no_query_can_be_built_for_such_a_name(name):
    """The builders refuse it too, so a second caller of theirs cannot read another graph by mistake."""
    with pytest.raises(ValueError, match="names no graph"):
        builders.build_graph_probe_ask(name)
    with pytest.raises(ValueError, match="names no graph"):
        builders.build_rules_construct(name, rule_type_iri="http://x/R", change_class_pred="http://x/c")
