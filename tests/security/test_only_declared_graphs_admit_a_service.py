"""A `Neo4jGraph` admits a service only where this file says it may (saf's ruling 2, 2026-12-23).

`Neo4jGraph(service_reads=...)` lets a service make the named schema reads as itself. Every other
instance refuses a service everywhere. What is held here:

  S1  every construction that passes `service_reads` is in DECLARED, and the constructions are
      found in the source rather than listed from memory; each is made in a function that takes
      no arguments, so no call can vary the identity or the reads;
  S2  engine O's service identity is a module-level constant, never built from a request: one for the
      schema reads, and one in graph_writes.py for the two writes, which reaches no read;
  S3  the reads it makes match class nodes only, so an instance's IRI cannot come back;
  S4  an outage of the not-offered read still offers every action, and a REFUSAL is not an outage;
  plus: no write accepts that identity, and a caller with no name still sees only the classes the
  route's own check allows.

Run: uv run --frozen pytest tests/security/test_only_declared_graphs_admit_a_service.py -v
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import re
import types
from collections import Counter
from pathlib import Path

import httpx
import pytest
from iagent_mesh import DelegateIdentityRefused, Initiator, ServiceIdentityRefused
from iagent_mesh.conformance import check_offline
from iagent_mesh.interfaces import (
    MESH_GRAPH_SERVICE_READS,
    EdgeIdentity,
    EdgeIdentityFilter,
)

from agent_fleet.ontology_service import main as m
from agent_fleet.utils import mesh_graph
from agent_fleet.utils.mesh_graph import Neo4jGraph
from agent_fleet.utils.mesh_writers.neo4j_graph import Neo4jGraphWriter

_REPO = Path(__file__).resolve().parents[2]
_ADAPTER = "agent_fleet/utils/mesh_graph.py"
_ENGINE_O = "agent_fleet/ontology_service/main.py"

#: THE ONE LIST: (file, enclosing function) -> the reads that instance admits a service to.
#: Adding a row is a ruling, not a fix for a red. The ruling allows two: engine O's schema reader,
#: here, and the registrar's, whose row arrives with the construction itself.
DECLARED: dict[tuple[str, str], tuple[str, ...]] = {
    (_ENGINE_O, "_schema_graph"): (
        "classes_with_a_verb", "ancestors", "ancestors_batch", "not_offered", "labels_for"),
}

PERSON = Initiator(subject="emp-1", kind="person")
SERVICE = Initiator(subject="svc:any", kind="service")
DELEGATE = Initiator(subject="svc:any", kind="delegate", on_behalf_of="emp-1")


# ── S1: the constructions, found in the source ──────────────────────────────────────────────


def _walk_with_function(tree: ast.AST):
    def walk(node, where):
        for child in ast.iter_child_nodes(node):
            inside = child.name if isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else where
            yield child, where
            yield from walk(child, inside)
    yield from walk(tree, "<module>")


def _loose_uses(tree: ast.AST, name: str) -> list[str]:
    """Where the class `name` is used as anything but a plain import, an annotation, or a direct
    call that spells out its arguments.

    An alias, a subclass, `partial(X, ...)`, `X.model_validate(...)` and `X(**options)` each make
    one without the call saying what it was made with, so each is a finding rather than something
    to follow."""
    plain, annotations = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and None not in {k.arg for k in node.keywords}:
            plain.add(id(node.func))
        for note in (getattr(node, "annotation", None), getattr(node, "returns", None)):
            if note is not None:
                annotations |= {id(n) for n in ast.walk(note)}
    found = []
    for node, where in _walk_with_function(tree):
        if isinstance(node, ast.alias):
            loose = node.name.split(".")[-1] == name and node.asname not in (None, name)
        elif isinstance(node, (ast.Name, ast.Attribute)):
            loose = (node.id if isinstance(node, ast.Name) else node.attr) == name
        else:
            loose = isinstance(node, ast.Constant) and node.value == name
        if loose and id(node) not in plain | annotations:
            found.append(where)
    return found


def _grants_in(source: str) -> list[str]:
    """The enclosing function of every place that could give a graph `service_reads`, outside the
    adapter: a loose use of `Neo4jGraph`, the keyword on ANY call, the name as a string (a dict
    that is splatted, `setattr`), and any mention of the two private names that decide."""
    tree = ast.parse(source)
    found = _loose_uses(tree, "Neo4jGraph")
    private = ("_service_reads", "_admit")
    for node, where in _walk_with_function(tree):
        if ((isinstance(node, ast.Call) and "service_reads" in {k.arg for k in node.keywords})
                or (isinstance(node, ast.Constant) and node.value in ("service_reads", *private))
                or (isinstance(node, ast.Attribute) and node.attr in private)):
            found.append(where)
    return found


def _makes_a_graph(source: str) -> list[str]:
    """Inside the adapter: every way its own class could be made or extended there. `type(x)` is
    let through only as `type(x).__name__`, which an error message uses."""
    tree = ast.parse(source)
    spoken = {id(n.value) for n in ast.walk(tree)
              if isinstance(n, ast.Attribute) and n.attr == "__name__"}
    found = _loose_uses(tree, "Neo4jGraph")
    for node, where in _walk_with_function(tree):
        if ((isinstance(node, ast.Call) and ast.unparse(node.func) in ("Neo4jGraph", "type")
             and id(node) not in spoken)
                or (isinstance(node, ast.Name) and node.id == "cls")
                or (isinstance(node, ast.Attribute) and node.attr == "__class__")):
            found.append(where)
    return found


def _source_files() -> list[Path]:
    return [p for top in ("agent_fleet", "src", "scripts", "setup")
            for p in sorted((_REPO / top).rglob("*.py"))
            if not {".venv", "__pycache__", "node_modules"} & set(p.parts)]


def test_S1_every_graph_that_admits_a_service_is_declared():
    files = _source_files()
    assert len(files) > 200, f"only {len(files)} files scanned; the scan has lost the tree"
    found: Counter = Counter()
    for path in files:
        rel = path.relative_to(_REPO).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        if rel != _ADAPTER and any(n in text for n in ("service_reads", "Neo4jGraph", "_admit")):
            found.update((rel, where) for where in _grants_in(text))
    assert dict(found) == {site: 1 for site in DECLARED}, (
        f"the graphs that admit a service are {dict(found)}; DECLARED names {sorted(DECLARED)}. "
        f"A new one needs saf's ruling before its row.")


@pytest.mark.parametrize("planted", [
    "Neo4jGraph(driver=d, service_reads=('registry',))",
    "mesh_graph.Neo4jGraph(driver=d, service_reads=names)",
    "partial(Neo4jGraph, service_reads=names)",
    "Neo4jGraph(driver=d, **options)",
    "build(driver=d, options={'service_reads': names})",
    "setattr(g, '_service_reads', names)",
    "g._service_reads.union(names)",
    "partial(Neo4jGraph, **options)",
    "getattr(mesh_graph, 'Neo4jGraph')(driver=d, **options)",
    "setattr(g, '_admit', print)",
])
def test_S1_the_scan_sees_a_third_construction(planted):
    """The seal's own control: each way of making another one is found, and named by function."""
    source = f"def elsewhere(d, g, names, options):\n    return {planted}\n"
    assert set(_grants_in(source)) == {"elsewhere"}


@pytest.mark.parametrize("planted", [
    "from agent_fleet.utils.mesh_graph import Neo4jGraph as G\n",
    "G = Neo4jGraph\ng = G(driver=d, **options)\n",
    "class Open(Neo4jGraph):\n    def _admit(self, initiator, operation):\n        return None\n",
    "class Open(mesh_graph.Neo4jGraph):\n    pass\n",
    "g = Neo4jGraph(driver=d)\ng._admit = lambda *a: None\n",
])
def test_S1_the_scan_sees_an_alias_a_subclass_and_a_patched_check(planted):
    assert _grants_in(planted)


@pytest.mark.parametrize("innocent", [
    "from agent_fleet.utils.mesh_graph import Neo4jGraph\n",
    "def f(d) -> Neo4jGraph:\n    return Neo4jGraph(driver=d, report=print)\n",
    "def f(g: Neo4jGraph | None):\n    return g\n",
])
def test_S1_the_scan_ignores_a_graph_that_admits_nobody(innocent):
    assert _grants_in(innocent) == []


def _parameters(source: str, function: str) -> list[list[str]]:
    """The parameters of every function of that name, wherever it is defined."""
    every = (ast.FunctionDef, ast.AsyncFunctionDef)
    return [[a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg)]
            for node in ast.walk(ast.parse(source))
            if isinstance(node, every) and node.name == function]


def test_S1_a_declared_constructor_takes_no_arguments():
    for rel, function in DECLARED:
        source = (_REPO / rel).read_text(encoding="utf-8")
        assert _parameters(source, function) == [[]], f"{function} must be one function of no arguments"


@pytest.mark.parametrize("planted", [
    "reads", "reads=_SCHEMA_READS", "*reads", "*, reads=_SCHEMA_READS", "reads, /", "**options",
])
def test_S1_a_parameter_on_the_constructor_is_seen(planted):
    source = (_REPO / _ENGINE_O).read_text(encoding="utf-8")
    changed = source.replace("def _schema_graph()", f"def _schema_graph({planted})")
    assert changed != source
    assert _parameters(changed, "_schema_graph") != [[]]


@pytest.mark.parametrize("function", ["_schema_graph", "_another_graph"])
def test_S1_a_second_construction_in_engine_o_is_seen(function):
    source = (_REPO / _ENGINE_O).read_text(encoding="utf-8")
    assert _grants_in(source) == ["_schema_graph"]
    again = f"def {function}():\n    return Neo4jGraph(driver=None, service_reads=_SCHEMA_READS)\n"
    assert _grants_in(source + "\n\n" + again) == ["_schema_graph", function]


def test_S1_the_adapter_makes_no_graph_of_its_own():
    """The scan above skips the adapter's file, because the class and its checks live there. So a
    factory there, or a subclass, would go unseen by it."""
    source = (_REPO / _ADAPTER).read_text(encoding="utf-8")
    assert _makes_a_graph(source) == []
    for planted in (
        "def reader(d):\n    return Neo4jGraph(driver=d, service_reads=MESH_GRAPH_SERVICE_READS)\n",
        "class Open(Neo4jGraph):\n    pass\n",
        "def again(g, d):\n    return type(g)(driver=d)\n",
        "def again(g, d):\n    return g.__class__(driver=d)\n",
        "class A:\n    @classmethod\n    def make(cls, d):\n        return cls(driver=d)\n",
    ):
        assert _makes_a_graph(source + "\n\n" + planted), planted


def test_S1_the_reads_admitted_are_the_ones_declared():
    assert m._schema_graph()._service_reads == set(DECLARED[(_ENGINE_O, "_schema_graph")])
    assert set(DECLARED[(_ENGINE_O, "_schema_graph")]) <= set(MESH_GRAPH_SERVICE_READS)


# ── S2: whose name is on the read ───────────────────────────────────────────────────────────


def _engine_tree() -> ast.Module:
    return ast.parse((_REPO / _ENGINE_O).read_text(encoding="utf-8"))


def test_S2_each_service_identity_is_a_constant_made_of_literals():
    services = []
    for path in sorted((_REPO / "agent_fleet" / "ontology_service").glob("*.py")):
        for node, where in _walk_with_function(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call)
                    and ast.unparse(node.func).split(".")[-1] == "Initiator"):
                continue
            kind = next((k.value for k in node.keywords if k.arg == "kind"), None)
            if not (isinstance(kind, ast.Constant) and kind.value == "person"):
                services.append((path.name, where, node))
    assert [(name, where) for name, where, _ in services] == [
        ("graph_writes.py", "<module>"), ("main.py", "<module>"), ("main.py", "_verified_initiator")]
    # The last is no identity of engine-o's: it is the caller the token check verified. What it may
    # read its subject from is sealed in tests/test_the_person_reaches_the_migrated_route.py.
    for _, _, call in services[:-1]:
        assert not call.args and all(isinstance(k.value, ast.Constant) for k in call.keywords)
    writer = ast.parse((_REPO / "agent_fleet" / "ontology_service" / "graph_writes.py")
                       .read_text(encoding="utf-8"))
    names = [(where, type(node.ctx)) for node, where in _walk_with_function(writer)
             if isinstance(node, ast.Name) and node.id == "_WRITER"]
    assert names == [("<module>", ast.Store), ("write", ast.Load), ("write", ast.Load)]
    assert "_WRITER" not in (_REPO / _ENGINE_O).read_text(encoding="utf-8")
    assert (m._SCHEMA_READER.subject, m._SCHEMA_READER.kind) == ("svc:engine-o", "service")

    # No other way of making one, or of turning one into another. The one copy is a request's.
    makers = {"model_copy", "model_construct", "model_validate", "model_validate_json",
              "model_validate_strings", "construct", "parse_obj", "parse_raw"}
    copies: Counter = Counter()
    for path in sorted((_REPO / "agent_fleet" / "ontology_service").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert _loose_uses(tree, "Initiator") == [], path.name
        copies.update((path.name, ast.unparse(node)) for node in ast.walk(tree)
                      if isinstance(node, ast.Attribute) and node.attr in makers)
    assert dict(copies) == {("main.py", "request.model_copy"): 1}

    writes = [n for n in ast.walk(_engine_tree()) if isinstance(n, ast.Name)
              and n.id == "_SCHEMA_READER" and isinstance(n.ctx, ast.Store)]
    assert len(writes) == 1, "the identity is assigned more than once"


def test_S2_the_reader_and_the_graph_are_used_together_and_nowhere_else():
    """Six functions make the schema reads. None of them is handed a request, and the identity
    reaches no other call (a write, or a graph that was not declared).

    The sixth, `_served_class_uris_for_explain`, is the offer question for an explain-worded
    question (architect, 2026-12-31, #1014). It reads the same admitted operation and is handed
    only the domains."""
    def users(name):
        return Counter(where for node, where in _walk_with_function(_engine_tree())
                       if isinstance(node, ast.Name) and node.id == name
                       and isinstance(node.ctx, ast.Load))
    expected = {"_read_unoffered": 1, "_served_class_uris": 1, "_read_class_chains": 1,
                "_get_subject_ancestor_chain": 1, "_read_class_labels": 1,
                "_served_class_uris_for_explain": 1}
    assert users("_SCHEMA_READER") == expected
    assert users("_schema_graph") == expected
    for name in expected:
        assert "request" not in inspect.signature(getattr(m, name)).parameters

    borrowed = {}
    for path in _source_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        if "_schema_graph" in text or "_SCHEMA_READER" in text:
            borrowed[path.relative_to(_REPO).as_posix()] = _borrows(text)
    assert borrowed == {_ENGINE_O: []}, f"used from another module, or by name: {borrowed}"


def _borrows(source: str) -> list[str]:
    """Every mention of the reader or its graph that is not the module's own bare name."""
    names = ("_schema_graph", "_SCHEMA_READER")
    return [ast.unparse(n) if not isinstance(n, ast.alias) else n.name
            for n in ast.walk(ast.parse(source))
            if (isinstance(n, ast.Attribute) and n.attr in names)
            or (isinstance(n, ast.alias) and n.name in names)
            or (isinstance(n, ast.Constant) and n.value in names)]


@pytest.mark.parametrize("planted", [
    "main._schema_graph().ancestors(main._SCHEMA_READER, iri, max_hops=5)",
    "from agent_fleet.ontology_service.main import _schema_graph",
    "getattr(main, '_SCHEMA_READER')",
])
def test_S2_a_borrowed_reader_is_seen(planted):
    assert _borrows(planted)


@pytest.mark.parametrize("planted", [
    "who = Initiator.model_validate({'subject': s, 'kind': 'service'})",
    "who = Initiator(**fields)",
    "I = Initiator",
])
def test_S2_an_identity_made_another_way_is_seen(planted):
    assert _loose_uses(ast.parse(planted), "Initiator")


# ── S3: class nodes only ────────────────────────────────────────────────────────────────────

CLASS_X, ANCESTOR = "http://a/schema#Widget", "http://a/schema#Thing"
INSTANCE = "http://a/instances#Widget"  # ends as the class does, and is not a class
NODES = {CLASS_X: "OntologyClass", ANCESTOR: "OntologyClass", INSTANCE: "Item"}


class _Store:
    """Answers the class-chain statement over NODES, taking each node's label from the TEXT it is
    sent: a statement that names no label matches every node, as Neo4j would."""

    def __init__(self, rows=None, raises=None):
        self.rows, self.raises, self.calls = rows, raises, []

    def session(self): return self
    def __enter__(self): return self
    def __exit__(self, *a): return False

    def run(self, cypher, **params):
        self.calls.append((cypher, params))
        if self.raises:
            raise self.raises
        if self.rows is not None:
            return list(self.rows)
        label = re.search(r"MATCH \(c(?::(\w+))?\)", cypher).group(1)
        up = re.search(r"->\(a(?::(\w+))?\)", cypher).group(1)
        return [{"uri": u, "chain": [x for x in (u, ANCESTOR) if up in (None, NODES[x])]}
                for u in params["uris"] if label in (None, NODES[u])]


def _chains(store, monkeypatch):
    monkeypatch.setattr(m, "_NEO4J_DRIVER", store)
    return asyncio.run(m._read_class_chains([CLASS_X, INSTANCE], caller="ana@x"))


def test_S3_an_instance_that_ends_like_a_class_is_not_returned(monkeypatch):
    chains, status = _chains(_Store(), monkeypatch)
    assert status == "read"
    assert chains == {CLASS_X: [CLASS_X, ANCESTOR]}


def test_S3_dropping_the_label_would_return_the_instance(monkeypatch):
    """The control: the store above holds the instance and gives it up when the text lets it."""
    text = mesh_graph.ANCESTORS_BATCH_CYPHER
    assert "MATCH (c:OntologyClass)" in text
    monkeypatch.setattr(mesh_graph, "ANCESTORS_BATCH_CYPHER",
                        text.replace("MATCH (c:OntologyClass)", "MATCH (c)"))
    chains, _ = _chains(_Store(), monkeypatch)
    assert INSTANCE in chains


def _unlabelled(cypher: str) -> list[str]:
    """Node patterns that can match something other than a class: not labelled `OntologyClass`,
    and not a variable an earlier pattern already labelled."""
    bound, loose = set(), []
    for var, label in re.findall(r"(?<!\w)\((\w*)(?::(\w+))?(?:\s*\{[^}]*\})?\)", cypher):
        if label == "OntologyClass":
            bound.add(var)
        elif label or not var or var not in bound:
            loose.append(f"({var}:{label})")
    return loose


def test_S3_every_statement_the_reader_sends_matches_classes_only(monkeypatch):
    store = _Store(rows=[])
    monkeypatch.setattr(m, "_NEO4J_DRIVER", store)
    monkeypatch.setattr(m, "_SERVED_CACHE", {})
    asyncio.run(m._served_class_uris(["D"], include_referents=True))
    asyncio.run(m._read_class_chains([CLASS_X], caller="ana@x"))
    asyncio.run(m._read_unoffered("test", "offering"))
    asyncio.run(m._get_subject_ancestor_chain(CLASS_X))
    asyncio.run(m._read_class_labels([CLASS_X]))
    assert len(store.calls) == len(m._SCHEMA_READS)
    for cypher, _ in store.calls:
        assert "OntologyClass" in cypher
        assert _unlabelled(cypher) == [], cypher


@pytest.mark.parametrize("statement,parts", [
    ("CLASSES_WITH_A_VERB_CYPHER", [
        "MATCH (c:OntologyClass)-[:subClassOf*0..5]->(anc:OntologyClass) MATCH (anc)-[r]->",
        "MATCH (c:OntologyClass)-[:subClassOf*1..5]->(m:OntologyClass) WHERE m.uri = $referent_root",
    ]),
    ("ANCESTORS_CYPHER", [
        "MATCH (start:OntologyClass {uri: $subject_uri})",
        "(start)-[:subClassOf*0..$MAXHOPS$]->(scope:OntologyClass)",
        "length(path) AS hops ORDER BY hops ASC",
        "RETURN scope.uri AS uri, scope.label AS label, hops",
    ]),
    ("LABELS_FOR_CYPHER", ["c.uri IN $uris RETURN c.uri AS uri, c.label AS label"]),
])
def test_the_statement_walks_up_in_order_and_returns_the_right_column(statement, parts):
    """The text is asserted because no double can run a walk. Engine O's own copies used to hold
    it, by an agreement check; there is one copy now. A walk turned round answers with subclasses,
    and the prompt's inheritance phrase is written in the order the ancestors come back."""
    text = " ".join(getattr(mesh_graph, statement).split())
    assert [p for p in parts if p not in text] == []


def test_S3_the_pattern_reader_can_say_no():
    assert _unlabelled("MATCH (c:OntologyClass)-[r]->(x) RETURN x") == ["(x:)"]
    assert _unlabelled("MATCH (:OntologyClass)-[r]->() RETURN r") == ["(:)"]
    assert _unlabelled("MATCH (c:Item {uri: $u}) RETURN c") == ["(c:Item)"]
    assert _unlabelled("MATCH (c:OntologyClass) MATCH (c)-[r]->(d:OntologyClass) RETURN d") == []


# ── the adapter: admitted by name, and only a service ───────────────────────────────────────


def _operations(g: Neo4jGraph) -> dict:
    return {
        "ancestors": lambda i: g.ancestors(i, CLASS_X, max_hops=5),
        "ancestors_batch": lambda i: g.ancestors_batch(i, [CLASS_X], max_hops=5),
        "not_offered": lambda i: g.not_offered(i),
        "labels_for": lambda i: g.labels_for(i, [CLASS_X]),
        "classes_named": lambda i: g.classes_named(i, [CLASS_X]),
        "classes_with_a_verb": lambda i: g.classes_with_a_verb(i, ["D"]),
        "providers_for": lambda i: g.providers_for(i, "mesh:v"),
        "registry": lambda i: g.registry(i),
        "verbs_for": lambda i: g.verbs_for(i, CLASS_X, max_hops=5),
        "operable_subjects": lambda i: g.operable_subjects(i, "D"),
        "edge": lambda i: g.edge(i, CLASS_X, "mesh:v"),
        "path": lambda i: g.path(i, CLASS_X, ANCESTOR, cost_classes=["fast"]),
        "data_assets_for": lambda i: g.data_assets_for(i, CLASS_X),
    }


@pytest.mark.parametrize("admitted", [
    (), ("not_offered",), m._SCHEMA_READS, MESH_GRAPH_SERVICE_READS,
], ids=["none", "one", "engine-o", "all-eight"])
def test_a_graph_admits_a_service_to_the_reads_it_names_and_no_others(admitted):
    store = _Store(rows=[])
    ops = _operations(Neo4jGraph(driver=store, service_reads=admitted))
    check_offline(None, operations=list(ops.items()), service_admitted=admitted)
    store.calls.clear()
    for name, call in ops.items():
        if name not in admitted:
            with pytest.raises(ServiceIdentityRefused):
                call(SERVICE)
        with pytest.raises((DelegateIdentityRefused, ServiceIdentityRefused)):
            call(DELEGATE)
    assert store.calls == [], "a refused caller still reached the store"


@pytest.mark.parametrize("bad", ["not_offered", ("verbs_for",), ("not_offered", "typo")])
def test_a_name_the_sdk_does_not_open_to_a_service_is_refused_at_construction(bad):
    with pytest.raises((TypeError, ValueError), match="service_reads"):
        Neo4jGraph(driver=None, service_reads=bad)


def test_no_write_accepts_the_schema_reader():
    store = _Store(rows=[])
    writer = Neo4jGraphWriter(driver=store, node_label="OntologyClass", node_key="uri",
                              relationship_type="V", verb_property="iri", key_property="key")
    only = EdgeIdentityFilter(key="k")
    for call in (
        lambda i: writer.write_edge(
            i, identity=EdgeIdentity(subject=CLASS_X, verb="mesh:v", object=ANCESTOR, key="k")),
        lambda i: writer.delete_edges(i, identity_filter=only),
        lambda i: writer.has_edges(i, identity_filter=only),
        lambda i: writer.write_node(i, label="OntologyClass", id=CLASS_X),
    ):
        with pytest.raises(ServiceIdentityRefused):
            call(m._SCHEMA_READER)
    assert store.calls == []


# ── the three reads: an answer, an outage, a refusal ────────────────────────────────────────


@pytest.fixture()
def store(monkeypatch):
    def use(**kw):
        s = _Store(**kw)
        monkeypatch.setattr(m, "_NEO4J_DRIVER", s)
        monkeypatch.setattr(m, "_SERVED_CACHE", {})
        return s
    return use


def test_a_served_answer_is_cached_even_when_it_is_empty_and_an_outage_is_not(store):
    def ask():
        return asyncio.run(m._served_class_uris(["D"]))
    for rows, want in (([{"uri": CLASS_X}], {CLASS_X}), ([], set())):
        s = store(rows=rows)
        assert (ask(), ask()) == (want, want)
        assert len(s.calls) == 1
    s = store(raises=RuntimeError("down"))
    assert (ask(), ask()) == (frozenset(), frozenset())
    assert len(s.calls) == 2, "an outage was remembered as an answer"


def test_the_served_classes_are_asked_for_in_the_callers_domains(store):
    s = store(rows=[])
    asyncio.run(m._served_class_uris(["sustainment"]))
    assert [p["domains"] for _, p in s.calls] == [["SUSTAINMENT"]]


def test_the_class_chain_says_when_it_was_not_read(store):
    store(raises=RuntimeError("down"))
    assert asyncio.run(m._read_class_chains([CLASS_X], caller="ana@x")) == ({}, "unavailable")
    store(rows=[])
    assert asyncio.run(m._read_class_chains([CLASS_X], caller="ana@x")) == ({}, "read")


def test_S4_an_outage_offers_every_action_and_a_refusal_is_not_an_outage(store):
    store(raises=RuntimeError("down"))
    assert asyncio.run(m._read_unoffered("test", "offering")) == frozenset()
    s = store(rows=[{"verb_iri": "mesh:hidden"}])
    assert asyncio.run(m._read_unoffered("test", "offering")) == {"mesh:hidden"}
    with pytest.raises(ServiceIdentityRefused):
        m._not_offered.read_not_offered(Neo4jGraph(driver=s), m._SCHEMA_READER)


# ── ruling 1: a caller with no name ─────────────────────────────────────────────────────────

COMPARTMENTED, RELEASABLE = "http://a/schema#Restricted", "http://a/schema#Open"


def test_a_caller_with_no_name_is_offered_only_the_classes_the_route_allows(store, monkeypatch):
    """The served classes are read as engine O, so the store answers with both. What the caller
    may see is the route's own question to the authorizer, asked with no name."""
    asked = []

    def authorizer(url, *, json, **kw):
        ctx = json["resource_context"]
        asked.append((ctx["user_id"], ctx["iri"]))
        allowed = ctx["iri"] != COMPARTMENTED and ctx["default_visibility"] == "releasable"
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"decisions": [{"decision": "allowed", "is": allowed}]})

    registered = [{"id": uri, "verb_iri": "mesh:v", "input_uri": uri, "output_uri": "", "score": 0.95,
                   "endpoint": "http://e/x", "description": "d"}
                  for uri in (COMPARTMENTED, RELEASABLE)]

    async def verbs(*a, **kw):
        return registered

    def again(_query, _domains, _limit, _verbs, without, _vector):
        return [r for r in registered if r["id"] not in without]

    s = store(rows=[{"uri": COMPARTMENTED}, {"uri": RELEASABLE}])
    monkeypatch.setattr(m, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(m, "ONTOLOGY_DEFAULT_VISIBILITY", "releasable")
    monkeypatch.setattr(m.httpx, "post", authorizer)
    monkeypatch.setattr(m, "predicate_hybrid_search", verbs)
    monkeypatch.setattr(m, "_question_vector", lambda _query: None)
    monkeypatch.setattr(m, "_predicate_registrations_sync", lambda *_a: registered)
    monkeypatch.setattr(m, "_predicate_hybrid_search_sync", again)
    request = types.SimpleNamespace(query="q", user_email="")

    classes, _ = asyncio.run(m._input_declared_pool(request, ["D"]))

    assert [c["uri"] for c in classes] == [RELEASABLE]
    assert set(asked) == {("", COMPARTMENTED), ("", RELEASABLE)}
    assert s.calls, "the served classes were not read at all"
    # The labels are read as engine O too, so a class the caller may not see is not even asked for.
    assert [p["uris"] for c, p in s.calls if c == mesh_graph.LABELS_FOR_CYPHER] == [[RELEASABLE]]


# ── the subject's chain and the labels ──────────────────────────────────────────────────────


def test_the_chain_keeps_the_stores_rows_and_says_when_it_could_not_ask(monkeypatch):
    rows = [{"uri": CLASS_X, "label": None, "hops": 0}, {"uri": ANCESTOR, "label": "T", "hops": 1}]

    def chain(driver, subject=CLASS_X):
        monkeypatch.setattr(m, "_NEO4J_DRIVER", driver)
        return asyncio.run(m._get_subject_ancestor_chain(subject))

    asked = _Store(rows=rows)
    got = chain(asked)
    assert (got.outcome, list(got.rows)) == ("answered", rows)
    assert asked.calls[0][1] == {"subject_uri": CLASS_X} and "*0..5]" in asked.calls[0][0]
    assert chain(_Store(rows=[])).outcome == "empty"
    assert chain(_Store(raises=RuntimeError("down"))).outcome == "failed"
    assert chain(None).outcome == "unreachable"
    for blank in ("", "UNKNOWN"):
        unasked = _Store(rows=rows)
        assert chain(unasked, blank).outcome == "empty" and unasked.calls == []


def test_a_label_that_cannot_be_read_leaves_the_local_name(monkeypatch, capsys):
    def labels(driver):
        monkeypatch.setattr(m, "_NEO4J_DRIVER", driver)
        return asyncio.run(m._read_class_labels([CLASS_X, ANCESTOR]))

    assert labels(_Store(rows=[{"uri": CLASS_X, "label": "Widget"},
                               {"uri": ANCESTOR, "label": None}])) == {CLASS_X: "Widget"}
    assert labels(_Store(rows=[])) == {}
    assert capsys.readouterr().out == "", "a class with no label is an answer, not an outage"
    for driver in (_Store(raises=RuntimeError("down")), None):
        assert labels(driver) == {}
        assert "label read did not answer" in capsys.readouterr().out
