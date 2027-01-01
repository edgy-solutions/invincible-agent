"""The rule read behind engine-o's `/policy_rules`: one selection, and Turtle that loses nothing.

engine-o's `/policy_rules` is a thin typed-triples window: it reads the rule subgraph through
`MeshOntology.construct_where` and serves the Turtle, interpreting nothing. Three seals, each run
against the real rule file in a named graph:

1. SAME SELECTION. The text the route sent before it went through the SDK is kept below, and both
   select the same triples, one subject typed in one graph and described in the other included.
2. TURTLE-FIDELITY. The served Turtle gives the real loader the known-good answer
   (rules@2915ddb229e4).
3. TERM TYPES. A boolean rule condition (`whenHasReplacement true`) survives as a boolean Literal. A
   SELECT would hand back the string "true", which `bool()` reads as truthy either way.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib")

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from fastapi.testclient import TestClient  # noqa: E402
from iagent_mesh.transport_auth import CallerIdentity  # noqa: E402

import agent_fleet.ontology_service.main as eo  # noqa: E402
from agent_fleet.ontology_service.policy_rules_sparql import OWL_ONTOLOGY, graphs_of  # noqa: E402
from agent_fleet.restate_analyst.policy_rules_loader import load_disposition_rules  # noqa: E402

_TTL = _REPO / "setup" / "ontologies" / "pcn_disposition_rules.ttl"
_PCN = "http://internal/sustainment/pcn#"
_VOCAB, _INSTANCES = graphs_of("SUSTAINMENT")

#: What the route sent before, word for word.
_BEFORE = (
    "CONSTRUCT { ?s ?p ?o } WHERE { "
    f"VALUES ?__g {{ <{_VOCAB}> <{_INSTANCES}> }} GRAPH ?__g {{ "
    "?s ?p ?o . "
    f"{{ ?s a <{_PCN}DispositionRule> }} "
    f"UNION {{ ?s a <{OWL_ONTOLOGY}> }} "
    f"UNION {{ ?s <{_PCN}changeClass> ?__cc }} "
    "} }"
)


@pytest.fixture(scope="module")
def store():
    """The real rules in the vocabulary graph. In the instances graph: one more rule, a subject the
    rules do not select, and a label for a rule that is typed only in the vocabulary graph."""
    ds = rdflib.Dataset()
    ds.graph(rdflib.URIRef(_VOCAB)).parse(str(_TTL), format="turtle")
    typed = next(ds.graph(rdflib.URIRef(_VOCAB)).subjects(
        rdflib.RDF.type, rdflib.URIRef(_PCN + "DispositionRule")))
    inst = ds.graph(rdflib.URIRef(_INSTANCES))
    inst.add((rdflib.URIRef(_PCN + "extra"), rdflib.RDF.type, rdflib.URIRef(_PCN + "DispositionRule")))
    inst.add((rdflib.URIRef(_PCN + "part"), rdflib.RDFS.label, rdflib.Literal("not a rule")))
    inst.add((typed, rdflib.RDFS.label, rdflib.Literal("a label in the other graph")))
    other = ds.graph(rdflib.URIRef("http://internal/MANUFACTURING"))
    other.add((rdflib.URIRef(_PCN + "foreign"), rdflib.RDF.type, rdflib.URIRef(_PCN + "DispositionRule")))
    return ds


@pytest.fixture
def served(monkeypatch):
    """What the route serves from a dataset, parsed. engine-a asks, as its token check verified it."""
    def read(ds) -> rdflib.Graph:
        def post(_url, *, data, headers):
            found = ds.query(data["query"])
            if found.type == "ASK":
                return type("R", (), {"status_code": 200, "json": lambda _s: {"boolean": found.askAnswer}})()
            assert headers == {"Accept": "text/turtle"}
            return type("R", (), {"status_code": 200, "text": found.graph.serialize(format="turtle")})()

        monkeypatch.setattr(eo, "_JENA_ENDPOINT", "http://fuseki/ds/query")
        monkeypatch.setattr(eo, "_JENA_ONTOLOGY", eo._JenaMeshOntology(
            endpoint="http://fuseki/ds/query", post=post,
            service_vocabulary=eo._JENA_ONTOLOGY._service_vocabulary))
        monkeypatch.setattr(eo, "_current_caller", lambda: CallerIdentity("svc:engine-a", True, "verified"))
        r = TestClient(eo.app).post("/policy_rules", json={"graph": "SUSTAINMENT"})
        assert r.status_code == 200 and r.json()["graph_nonempty"] is True, r.text
        return rdflib.Graph().parse(data=r.json()["turtle"], format="turtle")
    return read


def test_the_same_triples_are_selected_as_before(store, served):
    now, before = set(served(store)), set(store.query(_BEFORE))
    assert now and now == before
    assert rdflib.Literal("a label in the other graph") not in {o for _s, _p, o in now}
    subjects = {str(s) for s, _p, _o in now}
    assert _PCN + "extra" in subjects
    assert not subjects & {_PCN + "part", _PCN + "foreign"}


def _rules_only():
    ds = rdflib.Dataset()
    ds.graph(rdflib.URIRef(_VOCAB)).parse(str(_TTL), format="turtle")
    return ds


def test_the_served_turtle_gives_the_loader_what_the_file_does(served):
    loaded = load_disposition_rules(served(_rules_only()))
    assert loaded == load_disposition_rules(rdflib.Graph().parse(str(_TTL), format="turtle"))
    assert loaded[2] == "rules@2915ddb229e4", f"ruleset_ref drifted: {loaded[2]}"


def test_a_boolean_condition_stays_a_boolean(served):
    found = list(served(_rules_only()).objects(None, rdflib.URIRef(_PCN + "whenHasReplacement")))
    assert found, "whenHasReplacement is not in the served subgraph"
    assert all(o.datatype == rdflib.XSD.boolean for o in found)


def test_a_domain_names_its_two_graphs():
    assert graphs_of("MANUFACTURING") == (
        "http://internal/MANUFACTURING", "http://internal/MANUFACTURING_INSTANCES")
