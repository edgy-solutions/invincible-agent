"""The reads SDK 0.9.38 adds, each adapter held to the SDK's own check for it.

The stores here are small ones that answer from memory. The RDF store runs the adapter's real
SPARQL, in rdflib. The graph store reads the labels out of the adapter's statement and refuses a
statement it does not know. Neither is Neo4j or Jena: what a Cypher statement does on a real
database is not shown here.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from iagent_mesh import conformance
from iagent_mesh.interfaces import (
    DelegateIdentityRefused,
    Initiator,
    ServiceIdentityRefused,
)

from agent_fleet.ontology_service.mesh_ontology import JenaMeshOntology
from agent_fleet.utils.mesh_graph import SCHEMA_TIME_LIMIT_S, Neo4jGraph
from src.iagent import artifact_reads
from src.iagent.artifact_reads import ANSWER_ARTIFACT_KIND, GatewayArtifacts

PERSON = Initiator(subject="reader@example.test", kind="person")
OTHER = Initiator(subject="other@example.test", kind="person")
SERVICE = Initiator(subject="svc:zq", kind="service")
DELEGATE = Initiator(subject="svc:zq", kind="delegate", on_behalf_of="reader@example.test")
SECRET_WORDS = "zq-words-of-the-store"


# -- the graph's shape ----------------------------------------------------------------------------

class TimedOut(Exception):
    code = "Neo.ClientError.Transaction.TransactionTimedOutClientConfiguration"


class Graph:
    """Nodes `(labels, uri)` and links `(from index, verb, to index)`. A label set comes back in
    a different order each time, as the order of a node's labels is not promised."""

    NODES = re.compile(r"MATCH \(n:`(\w+)`(?::`(\w+)`)?\) RETURN DISTINCT labels\(n\) AS labels")
    NAMED = re.compile(r"MATCH \(n:`(\w+)` \{uri: \$uri\}\) RETURN labels\(n\) AS labels")
    LINKS = re.compile(
        r"MATCH \(a:`(\w+)`(?::`(\w+)`)?\)-\[r\]->\(b:`(\w+)`(?::`(\w+)`)?\) RETURN DISTINCT "
        r"labels\(a\) AS source, type\(r\) AS verb, labels\(b\) AS target")

    def __init__(self, nodes=(), links=(), takes_s=0.0, raises=None):
        self.nodes, self.links, self.takes_s, self.raises = nodes, links, takes_s, raises
        self.asked: list[str] = []
        self.limits: list[float] = []
        self._turn = 0

    def session(self, **_config):
        return self

    def begin_transaction(self, timeout=None):
        self.limits.append(timeout)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def _labels(self, labels):
        self._turn += 1
        return list(labels) if self._turn % 2 else list(reversed(labels))

    def run(self, cypher, **params):
        self.asked.append(cypher)
        if self.raises:
            raise self.raises
        if self.takes_s > self.limits[-1]:
            raise TimedOut(SECRET_WORDS)

        def has(node, *wanted):
            return all(w is None or w in node[0] for w in wanted)

        if m := self.NODES.fullmatch(cypher):
            return [{"labels": self._labels(n[0])} for n in self.nodes if has(n, *m.groups())]
        if m := self.NAMED.fullmatch(cypher):
            return [{"labels": self._labels(n[0])} for n in self.nodes
                    if has(n, m[1]) and n[1] == params["uri"]]
        m = self.LINKS.fullmatch(cypher)
        assert m, f"a statement this store does not know: {cypher}"
        return [{"source": self._labels(self.nodes[a][0]), "verb": v,
                 "target": self._labels(self.nodes[b][0])} for a, v, b in self.links
                if has(self.nodes[a], m[1], m[2]) and has(self.nodes[b], m[3], m[4])]


NODES = [
    (("DOM", "Part", "Resource"), "u:part"), (("DOM", "Supplier"), "u:supplier"),
    (("DOM", "Notice"), "u:notice"), (("DOM", "Lonely"), "u:lonely"), (("Away",), "u:away"),
    (("DOM", "Supplier"), "u:part"), (("Part", "Resource", "DOM"), "u:part-2"),
]
LINKS = [(0, "MADE_BY", 1), (1, "SENT", 2), (6, "MADE_BY", 5), (4, "OUTSIDE", 0), (2, "OUTSIDE", 4)]
PART, SUPPLIER = ("DOM", "Part", "Resource"), ("DOM", "Supplier")
NOTICE, LONELY = ("DOM", "Notice"), ("DOM", "Lonely")
SHAPE = conformance.ShapeFixture(
    within="DOM", label_sets=(PART, SUPPLIER, NOTICE, LONELY),
    links=((PART, "MADE_BY", SUPPLIER), (SUPPLIER, "SENT", NOTICE)),
    touching="Part", touching_label_sets=(PART, SUPPLIER),
    touching_links=((PART, "MADE_BY", SUPPLIER),),
    outside_label="Away", outside_verb="OUTSIDE", empty_within="Nobody",
    uri="u:part", uri_label_sets=(PART, SUPPLIER), outside_uri="u:away",
    unlinked_touching="Lonely", unlinked_touching_label_sets=(LONELY,))

READS = pytest.mark.parametrize("read", [
    lambda g, who=PERSON: g.shape(who, within="DOM"),
    lambda g, who=PERSON: g.shape(who, within="DOM", touching="Part"),
    lambda g, who=PERSON: g.labels_of(who, within="DOM", uri="u:part"),
], ids=["shape", "shape-touching", "labels_of"])


def test_the_graphs_shape_keeps_the_sdks_contract():
    conformance.check_graph_shape_contract(
        Neo4jGraph(driver=Graph(NODES, LINKS)), SHAPE,
        timed_out=Neo4jGraph(driver=Graph(NODES, LINKS, takes_s=2), schema_time_limit_s=1))


def test_a_label_is_found_at_either_end_of_a_link():
    got = Neo4jGraph(driver=Graph(NODES, LINKS)).shape(PERSON, within="DOM", touching="Supplier")
    assert got.rows[0]["links"] == ((PART, "MADE_BY", SUPPLIER), (SUPPLIER, "SENT", NOTICE))
    assert got.rows[0]["labels"] == (NOTICE, PART, SUPPLIER)


@READS
def test_all_of_a_schema_read_runs_under_one_limit(read):
    store = Graph(NODES, LINKS)
    assert read(Neo4jGraph(driver=store)).outcome == "answered"
    assert store.limits == [SCHEMA_TIME_LIMIT_S] == [30.0]


@READS
def test_a_schema_read_says_why_it_has_no_answer_and_quotes_nothing(read):
    late = read(Neo4jGraph(driver=Graph(NODES, LINKS, takes_s=2), schema_time_limit_s=1))
    broken = read(Neo4jGraph(driver=Graph(raises=RuntimeError(SECRET_WORDS))))
    closed = Neo4jGraph(driver=SimpleNamespace(close=lambda: None))
    closed.close()
    assert (late.outcome, broken.outcome) == ("unreachable", "failed")
    assert "1 seconds" in late.detail and "RuntimeError" in broken.detail
    assert SECRET_WORDS not in late.detail + broken.detail
    assert read(closed).outcome == read(Neo4jGraph(driver=None)).outcome == "unreachable"


@READS
def test_only_a_person_reads_the_schema_and_no_setting_opens_it(read):
    from iagent_mesh.interfaces import MESH_GRAPH_SERVICE_READS
    store = Graph(NODES, LINKS)
    graph = Neo4jGraph(driver=store, service_reads=MESH_GRAPH_SERVICE_READS)
    with pytest.raises(ServiceIdentityRefused):
        read(graph, SERVICE)
    with pytest.raises(DelegateIdentityRefused):
        read(graph, DELEGATE)
    assert store.asked == []


# -- the ontology ---------------------------------------------------------------------------------

NS = "http://example.test/v#"
G1, G2, UNREAD, BARE = (f"http://example.test/g/{n}" for n in ("one", "two", "unread", "bare"))
DATA = f"""
@prefix v: <{NS}> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<{G1}> {{
  v:rule1 a v:Rule ; v:note "rule-note"@en ; v:when "2026-12-31"^^xsd:date .
  v:changed v:changeClass "minor-change" .
  v:thing a v:Content ; v:note "content-note" .
  v:split a v:Rule .
}}
<{G2}> {{ v:split v:note "split-note" . }}
<{UNREAD}> {{ v:rule9 a v:Rule ; v:note "unread-note" . }}
"""


class Jena:
    """Runs the adapter's SPARQL over `DATA`. `says` answers with that status and text instead."""

    def __init__(self, says=None, raises=None):
        from rdflib import Dataset
        self.says, self.raises, self.asked = says, raises, []
        self.data = Dataset()
        self.data.parse(data=DATA, format="trig")

    def __call__(self, _url, *, data, headers):
        self.asked.append(data["query"])
        if self.raises:
            raise self.raises
        if self.says:
            status, text = self.says
        else:
            fmt = {"text/turtle": "turtle", "application/sparql-results+json": "json"}[headers["Accept"]]
            status, text = 200, self.data.query(data["query"]).serialize(format=fmt).decode()
        import json
        return SimpleNamespace(status_code=status, text=text, json=lambda: json.loads(text))


def ontology(post=None, vocabulary=(NS + "Rule", NS + "changeClass")) -> JenaMeshOntology:
    return JenaMeshOntology("http://store.example.test/q", post=post or Jena(),
                            service_vocabulary=vocabulary)


def test_a_rule_set_read_keeps_the_sdks_contract():
    conformance.check_ontology_construct_where_contract(
        ontology(), graphs=(G1, G2), of_type=(NS + "Rule",), with_predicate=(NS + "changeClass",),
        type_terms=('"rule-note"@en', '"2026-12-31"^^xsd:date'), predicate_terms=('"minor-change"',),
        unselected_terms=("content-note", "unread-note"), cross_graph_terms=("split-note",),
        absent_type=NS + "Absent", service_vocabulary=(NS + "Rule", NS + "changeClass"),
        content_type=NS + "Content")


def test_whether_a_graph_holds_anything_keeps_the_sdks_contract():
    conformance.check_ontology_holds_triples_contract(ontology(), filled_graph=G1, empty_graph=BARE)


def test_the_rdf_store_answers_for_itself():
    conformance.check_store_answers_contract(
        ontology(), ontology(Jena(raises=OSError(SECRET_WORDS))))


@pytest.mark.parametrize("says", [(200, "<html>sign in</html>"), (200, "{}"), (200, "[]"),
                                  (200, '{"boolean": "true"}'), (401, ""), (503, "")])
def test_an_answer_that_is_not_the_stores_is_no_answer(says):
    got = ontology(Jena(says=says)).store_answers()
    assert got.outcome == "unreachable" and got.detail


@pytest.mark.parametrize("asked", [
    {"of_type": (NS + "Content",)},
    {"of_type": (NS + "Rule", NS + "Content")},
    {"of_type": (NS + "Rule",), "with_predicate": (NS + "note",)},
], ids=["content", "rule-and-content", "a-predicate-outside"])
def test_a_service_that_names_content_is_refused_before_the_store_is_asked(asked):
    store = Jena()
    with pytest.raises(ServiceIdentityRefused):
        ontology(store).construct_where(SERVICE, graphs=(G1,), **asked)
    assert store.asked == []
    assert ontology(store).construct_where(PERSON, graphs=(G1,), **asked).outcome == "answered"


def test_an_ontology_built_with_no_vocabulary_gives_a_service_no_triples():
    store = Jena()
    with pytest.raises(ServiceIdentityRefused):
        ontology(store, vocabulary=()).construct_where(SERVICE, graphs=(G1,), of_type=(NS + "Rule",))
    assert store.asked == []


@pytest.mark.parametrize("bad", [{"graphs": ("http://x> { ?s ?p ?o } #",), "of_type": (NS + "Rule",)},
                                 {"graphs": (G1,), "of_type": (NS + "Rule> . ?s ?p ?o } #",)},
                                 {"graphs": (G1,), "with_predicate": (NS + "a b",)}])
def test_what_is_not_an_iri_never_reaches_the_query(bad):
    store = Jena()
    with pytest.raises(ValueError):
        ontology(store).construct_where(PERSON, **bad)
    assert store.asked == []


@pytest.mark.parametrize("says,raises,outcome", [
    ((400, ""), None, "failed"), ((503, ""), None, "unreachable"),
    (None, OSError("down"), "unreachable"), ((200, f"<{SECRET_WORDS}"), None, "failed")])
def test_a_rule_read_that_got_no_answer_is_never_empty(says, raises, outcome):
    store = Jena(says=says, raises=raises)
    found = ontology(store)
    rules = found.construct_where(SERVICE, graphs=(G1,), of_type=(NS + "Rule",))
    holds = found.holds_triples(SERVICE, graphs=(G1,))
    assert (rules.outcome, holds.outcome) == (outcome, outcome)
    assert SECRET_WORDS not in rules.detail + holds.detail
    trail = found.provenance()
    assert [line.split()[0] for line in trail] == ["construct_where", "holds_triples"]
    assert all(f"initiator={SERVICE.subject}" in line and G1 in line for line in trail)


# -- the caller's own artifacts -------------------------------------------------------------------

class Artifacts:
    """Does what `OWN_ARTIFACTS_CYPHER` says, from its parameters, over `(owner, properties)`."""

    def __init__(self, held=(), raises=None):
        self.held, self.raises, self.asked = held, raises, []

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def run(self, cypher, **p):
        assert cypher == artifact_reads.OWN_ARTIFACTS_CYPHER
        self.asked.append(p)
        if self.raises:
            raise self.raises
        found = [a for owner, a in self.held if owner == p["user_id"]
                 and all(a.get(k) == v for k, v in p["equals"].items())
                 and all(a.get(k) is not None for k in p["present"])]
        found.sort(key=lambda a: a["id"])
        found.sort(key=lambda a: a.get(p["newest_by"], ""), reverse=True)
        return [{"id": a["id"], "carried": [[k, a[k]] for k in p["fields"] if k in a]}
                for a in found[:p["limit"]]]


HELD = [
    (PERSON.subject, {"id": "b", "valid_as_of": "2026-12-03", "status": "complete", "duration_ms": 7}),
    (PERSON.subject, {"id": "d", "valid_as_of": "2026-12-05", "status": "complete"}),
    (PERSON.subject, {"id": "a", "valid_as_of": "2026-12-03", "status": "failed", "duration_ms": 9}),
    (PERSON.subject, {"id": "c", "status": "failed"}),
    (OTHER.subject, {"id": "z", "valid_as_of": "2026-12-09", "status": "complete"}),
]


def mine(store, **given):
    return GatewayArtifacts(store, lambda: {}).list_mine(
        PERSON, **{"kind": ANSWER_ARTIFACT_KIND, "newest_by": "valid_as_of", "limit": 9, **given})


def test_the_callers_own_artifacts_keep_the_sdks_contract():
    conformance.check_mesh_artifacts_list_mine_contract(
        artifacts=GatewayArtifacts(Artifacts(HELD), lambda: {}),
        fixture=conformance.ListMineFixture(
            owner=PERSON, other=OTHER, kind=ANSWER_ARTIFACT_KIND, newest_by="valid_as_of",
            mine_newest_first=("d", "a", "b", "c"), others=("z",),
            equals_property="status", equals_value="complete", equals_ids=frozenset("bd"),
            present_property="duration_ms", present_ids=frozenset("ab"),
            field="duration_ms", field_values={"a": 9, "b": 7},
            other_kind="another-kind", owner_other_kind_id="k", empty_kind="no-such-kind"))


def test_the_statement_is_the_one_the_double_stands_for():
    """No double can run Cypher, so what the one above takes for granted is read here."""
    text = " ".join(artifact_reads.OWN_ARTIFACTS_CYPHER.split())
    for part in (
        "MATCH (a:AnswerArtifact)-[:PRODUCED_FOR]->(:Actor {actor_id: $user_id}) WHERE",
        "all(k IN keys($equals) WHERE a[k] = $equals[k]) AND all(k IN $present WHERE a[k] IS NOT NULL)",
        "[k IN $fields WHERE a[k] IS NOT NULL | [k, a[k]]] AS carried",
        "ORDER BY a[$newest_by] IS NULL, a[$newest_by] DESC, a.id LIMIT $limit",
    ):
        assert part in text


def test_a_list_that_could_not_be_read_is_not_an_empty_one():
    broken = mine(Artifacts(raises=RuntimeError(SECRET_WORDS)))
    assert broken.outcome == "failed" and SECRET_WORDS not in broken.detail
    assert mine(None).outcome == "unreachable"
    assert mine(Artifacts()).outcome == "empty"


@pytest.mark.parametrize("bad", [
    {"kind": " "}, {"newest_by": ""}, {"limit": 1.5}, {"present": "status"}, {"present": (" ",)},
    {"fields": ("",)}, {"equals": {" ": 1}}, {"equals": {"status": ["complete"]}}])
def test_a_malformed_ask_never_reaches_the_store(bad):
    store = Artifacts(HELD)
    with pytest.raises(ValueError):
        mine(store, **bad)
    assert store.asked == []
