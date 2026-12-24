"""`Neo4jExplore` (`agent_fleet/utils/mesh_graph_explore.py`) keeps the SDK's `MeshGraphExplore`
contract.

The SDK's own check runs first. The rest covers what that check cannot see: what the store is asked
about and in what order, what a raising gate or audit sink does, and nodes that have no identity or
share one.

The store here is a small in-memory graph that reads the adapter's Cypher by its shape. It shows the
adapter asks for the right labels, properties and parameters. It does not show that Neo4j accepts
the statements: nothing here has run against a real one.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/test_mesh_graph_explore_conforms.py
"""
from __future__ import annotations

import ast
import inspect
import re
import sys
from pathlib import Path

import pytest
from iagent_mesh.conformance import (
    ConformanceFailure,
    ExploreFixture,
    check_graph_explore_contract,
)
from iagent_mesh.interfaces import EXPLORE_OPERATIONS, Initiator, MeshGraphExplore

from agent_fleet.utils.mesh_graph_explore import Neo4jExplore

SOURCE = Path(__file__).resolve().parents[1] / "agent_fleet" / "utils" / "mesh_graph_explore.py"

ALICE = Initiator(subject="alice", kind="person")  # may not read what is in HIDDEN
BOB = Initiator(subject="bob", kind="person")  # reads everything
D, T, F, C = EXPLORE_OPERATIONS

TASKS = ["t1", "t2", "t3"]
#: node -> (labels, properties)
NODES = {
    "apollo": (["Dom", "Program"], {"uri": "apollo", "label": "Apollo", "budget": 10}),
    "zephyr": (["Dom", "Program"], {"uri": "zephyr", "label": "Zephyr", "budget": 99}),
    "hub": (["Dom", "Portfolio"], {"uri": "hub", "label": "Hub"}),
    **{t: (["Dom", "Task"], {"uri": t, "label": t}) for t in TASKS},
    "secret": (["Dom", "Task"], {"uri": "secret", "label": "secret"}),
}
EDGES = [("hub", "HOLDS", "apollo"), ("zephyr", "PART_OF", "hub")]
HIDDEN = {"zephyr", "secret"}

_MATCHING = re.compile(
    r"MATCH \(n((?::\w+)+)\) (WHERE toLower\(coalesce\(toStringOrNull\(n\.label\), ''\)\) "
    r"CONTAINS toLower\(\$name\) )?RETURN elementId\(n\) AS eid, n\.uri AS uri")
_NAMED = "MATCH (n) WHERE n.uri IN $uris RETURN elementId(n) AS eid, n.uri AS uri"
_NEAR = ("MATCH (n)-[r]-(m) WHERE elementId(n) IN $eids "
         "AND ($relationship IS NULL OR type(r) = $relationship) "
         "AND ($to_label IS NULL OR $to_label IN labels(m)) "
         "RETURN DISTINCT elementId(m) AS eid, m.uri AS uri, labels(m) AS labels")
_CONTENT = ("MATCH (n) WHERE elementId(n) IN $eids "
            "RETURN elementId(n) AS eid, properties(n) AS properties")


class _Store:
    """Driver, session and transaction in one: the adapter uses each as a context manager."""

    def __init__(self, nodes=NODES, edges=EDGES, *, open_raises=None, run_raises=None):
        self.nodes, self.edges = nodes, edges
        self.open_raises, self.run_raises = open_raises, run_raises
        self.modes: list = []
        self.transactions = 0
        self.runs: list = []

    def session(self, **config):
        self.modes.append(config)
        return self

    def begin_transaction(self):
        if self.open_raises:
            raise self.open_raises
        self.transactions += 1
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def _row(self, name, **more):
        return {"eid": f"eid:{name}", "uri": self.nodes[name][1].get("uri"), **more}

    def run(self, cypher: str, **params):
        self.runs.append((cypher, params))
        if self.run_raises:
            raise self.run_raises
        if cypher == _NAMED:
            return [self._row(n) for n, (_, p) in self.nodes.items()
                    if p.get("uri") in params["uris"]]
        if cypher == _NEAR:
            near = {(m, rel) for a, rel, b in self.edges for n, m in ((a, b), (b, a))
                    if f"eid:{n}" in params["eids"]}
            return [self._row(m, labels=self.nodes[m][0]) for m, rel in sorted(near)
                    if params["relationship"] in (None, rel)
                    and (params["to_label"] is None or params["to_label"] in self.nodes[m][0])]
        if cypher == _CONTENT:
            return [{"eid": f"eid:{n}", "properties": p} for n, (_, p) in self.nodes.items()
                    if f"eid:{n}" in params["eids"]]
        labels, named = _MATCHING.fullmatch(cypher).groups()
        assert bool(named) == ("name" in params)
        return [self._row(n) for n, (has, p) in self.nodes.items()
                if set(labels[1:].split(":")) <= set(has)
                and params.get("name", "").lower() in str(p.get("label", "")).lower()]


def _may_read(who, uris):
    return [u for u in uris if who.subject == "bob" or u not in HIDDEN]


def _explore(store=None, *, audit=None, **over):
    audit = [] if audit is None else audit
    args = {"driver": _Store() if store is None else store, "may_read": _may_read,
            "audit": audit.append, "result_cap": 2, "scope_label": "Dom"}
    return Neo4jExplore(**{**args, **over})


def _fixture() -> ExploreFixture:
    return ExploreFixture(
        label="Program", visible_uri="apollo", hidden_uri="zephyr", hub_uri="hub",
        absent_uri="never", visible_name="apol", hidden_name="ZEPH", empty_name="nothing",
        reader=ALICE, full_reader=BOB, crowded_label="Task", crowded_readable=len(TASKS))


def _uris(result):
    return [i.uri for page in result.rows for i in page.items]


def _counts(audit):
    return [(r.subject, r.operation, r.redacted_count) for r in audit]


# ── the contract ────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("scope", ["Dom", None])
def test_it_keeps_the_sdks_contract(scope):
    audit: list = []
    check_graph_explore_contract(explore=_explore(audit=audit, scope_label=scope),
                                 fixture=_fixture(), read_audit=lambda: list(audit))


def test_the_sdks_check_fails_when_the_gate_admits_everyone():
    """Control: the check above can fail."""
    audit: list = []
    with pytest.raises(ConformanceFailure, match="C1"):
        check_graph_explore_contract(
            explore=_explore(audit=audit, may_read=lambda who, uris: uris), fixture=_fixture(),
            read_audit=lambda: list(audit))


def test_it_is_a_MeshGraphExplore_with_the_sdks_signatures():
    def shape(owner, name):
        params = inspect.signature(getattr(owner, name)).parameters.values()
        return [(p.name, p.kind, p.default) for p in params]

    assert isinstance(_explore(), MeshGraphExplore)
    for name in ("discover", "traverse", "fetch_content", "count_accessible"):
        assert shape(Neo4jExplore, name) == shape(MeshGraphExplore, name), name


def test_it_imports_the_sdk_the_standard_library_and_its_sibling_only():
    """Engine images carry `agent_fleet/utils` as `utils`, so an absolute import of either name
    breaks one of the two layouts. A relative one works in both."""
    roots, siblings = set(), set()
    for node in ast.walk(ast.parse(SOURCE.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level:
            siblings.add((node.level, node.module))
        elif isinstance(node, ast.ImportFrom):
            roots.add(node.module.split(".")[0])
    assert siblings == {(1, "mesh_route_reads")}
    assert roots - {"iagent_mesh"} <= sys.stdlib_module_names


# ── what the store is asked ─────────────────────────────────────────────────────────────────


CALLS = {
    D: lambda e: e.discover(ALICE, label="Program"),
    T: lambda e: e.traverse(ALICE, from_identity="hub"),
    F: lambda e: e.fetch_content(ALICE, identities=["apollo", "zephyr"]),
    C: lambda e: e.count_accessible(ALICE, label="Program"),
}


@pytest.mark.parametrize("op", CALLS)
def test_each_read_is_one_read_only_transaction(op):
    store = _Store()
    assert CALLS[op](_explore(store)).outcome == "answered"
    assert store.modes == [{"default_access_mode": "READ"}]
    assert store.transactions == 1


def test_the_neighbours_of_a_hidden_start_are_never_read():
    store, audit = _Store(), []
    explore = _explore(store, audit=audit)
    assert explore.traverse(ALICE, from_identity="zephyr").outcome == "empty"
    assert [cypher for cypher, _ in store.runs] == [_NAMED]
    assert _counts(audit) == [("alice", T, 1)]


def test_the_properties_of_a_hidden_node_are_never_read():
    store = _Store()
    result = _explore(store).fetch_content(ALICE, identities=["zephyr", "apollo"])
    assert [i.model_dump() for i in result.rows[0].items] == [
        {"uri": "apollo", "properties": NODES["apollo"][1]}]
    assert [p["eids"] for cypher, p in store.runs if cypher == _CONTENT] == [["eid:apollo"]]


def test_properties_are_read_only_for_what_fits_the_page():
    store = _Store()
    result = _explore(store).fetch_content(ALICE, identities=["t3", "t1", "t3", "t2", "never"])
    assert _uris(result) == ["t3", "t1"]
    assert result.rows[0].cut_short_by == 1
    assert store.runs[-1][1]["eids"] == ["eid:t3", "eid:t1"]


def test_a_callers_values_are_parameters_and_never_text():
    store, bad = _Store(), "x}) DETACH DELETE n //"
    explore = _explore(store)
    explore.discover(ALICE, label="Program", name_contains=bad)
    explore.count_accessible(ALICE, label="Program", name_contains=bad)
    explore.traverse(ALICE, from_identity=bad)
    explore.traverse(ALICE, from_identity="hub", relationship=bad, to_label=bad)
    explore.fetch_content(ALICE, identities=[bad])
    assert len(store.runs) == 6
    assert not [cypher for cypher, _ in store.runs if bad in cypher]


@pytest.mark.parametrize("label", ["", "a b", "A) DETACH DELETE n //", "Program:Task", "A\n", None])
@pytest.mark.parametrize("read", ["discover", "count_accessible"])
def test_a_label_that_is_not_a_plain_name_is_refused_before_the_store_is_asked(read, label):
    store = _Store()
    with pytest.raises(ValueError, match="plain"):
        getattr(_explore(store), read)(ALICE, label=label)
    assert store.runs == []


def test_one_string_is_not_a_batch_of_identities():
    with pytest.raises(ValueError, match="one string"):
        _explore().fetch_content(ALICE, identities="apollo")


# ── scope, direction and labels ─────────────────────────────────────────────────────────────


OUTSIDE = {**NODES, "far": (["Other", "Program"], {"uri": "far", "label": "Far"})}


@pytest.mark.parametrize("scope,want", [("Dom", ["apollo"]), (None, ["apollo", "far"])])
def test_the_scope_narrows_discover_and_the_count(scope, want):
    explore = _explore(_Store(OUTSIDE), scope_label=scope)
    assert _uris(explore.discover(ALICE, label="Program")) == want
    assert explore.count_accessible(ALICE, label="Program").rows == (len(want),)


def test_traverse_and_content_may_leave_the_scope_and_are_gated_there():
    store = _Store(OUTSIDE, [("hub", "HOLDS", "far")])
    assert _uris(_explore(store).traverse(ALICE, from_identity="hub")) == ["far"]
    assert _uris(_explore(store).fetch_content(ALICE, identities=["far"])) == ["far"]
    closed = _explore(store, may_read=lambda who, uris: [u for u in uris if u != "far"])
    assert closed.traverse(ALICE, from_identity="hub").outcome == "empty"
    assert closed.fetch_content(ALICE, identities=["far"]).outcome == "empty"


def test_a_relationship_is_followed_both_ways_and_can_be_narrowed():
    def near(**narrow):
        result = _explore().traverse(BOB, from_identity="hub", **narrow)
        return [(i.uri, i.label) for page in result.rows for i in page.items]

    assert near() == [("apollo", "Program"), ("zephyr", "Program")]
    assert near(relationship="PART_OF") == [("zephyr", "Program")]
    assert near(to_label="Dom") == [("apollo", "Dom"), ("zephyr", "Dom")]
    assert near(to_label="Task") == []


# ── nodes with no identity, and two nodes with one ──────────────────────────────────────────


@pytest.mark.parametrize("uri", [None, "", 7])
def test_a_node_with_no_usable_identity_is_hidden_and_recorded(uri):
    asked, audit = [], []

    def gate(who, uris):
        asked.extend(uris)
        return uris

    nodes = {"hub": NODES["hub"], "blank": (["Dom", "Task"], {"uri": uri, "label": "b"})}
    explore = _explore(_Store(nodes, [("hub", "HOLDS", "blank")]), audit=audit, may_read=gate)
    assert explore.discover(BOB, label="Task").outcome == "empty"
    assert explore.traverse(BOB, from_identity="hub").outcome == "empty"
    assert explore.count_accessible(BOB, label="Task").rows == (0,)
    assert asked == ["hub"]
    assert _counts(audit) == [("bob", D, 1), ("bob", T, 1), ("bob", C, 1)]


def test_two_nodes_with_one_identity_are_one_entity():
    twins = {f"{u}{n}": (["Task"], {"uri": u, "n": n}) for u in ("a", "zephyr") for n in (2, 1)}
    audit: list = []
    explore = _explore(_Store(twins, []), audit=audit, scope_label=None)
    assert _uris(explore.discover(ALICE, label="Task")) == ["a"]
    assert explore.count_accessible(ALICE, label="Task").rows == (1,)
    content = explore.fetch_content(ALICE, identities=["a", "zephyr"])
    assert [i.properties for i in content.rows[0].items] == [{"uri": "a", "n": 1}]
    assert _counts(audit) == [("alice", D, 1), ("alice", C, 1), ("alice", F, 1)]


# ── failures ────────────────────────────────────────────────────────────────────────────────


def _raise(exc):
    def f(*_):
        raise exc
    return f


SECRET = RuntimeError("could not check 'zephyr'")


@pytest.mark.parametrize("op", CALLS)
@pytest.mark.parametrize("explore,outcome", [
    (lambda: _explore(driver=None), "unreachable"),
    (lambda: _explore(_Store(open_raises=SECRET)), "unreachable"),
    (lambda: _explore(_Store(run_raises=SECRET)), "failed"),
    (lambda: _explore(may_read=_raise(SECRET)), "failed"),
    (lambda: _explore(may_read=lambda who, uris: True), "failed"),
    (lambda: _explore(audit=type("Sink", (), {"append": staticmethod(_raise(SECRET))})), "failed"),
])
def test_what_each_failure_answers(op, explore, outcome):
    """A count that could not finish is `failed` too, never a smaller number."""
    result = CALLS[op](explore())
    assert (result.outcome, list(result.rows)) == (outcome, [])
    assert op in result.detail
    assert "zephyr" not in result.detail


# ── what the owner may declare ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("over,why", [
    ({"result_cap": 0}, "result_cap"),
    ({"result_cap": True}, "result_cap"),
    ({"key": "uri} //"}, "plain"),
    ({"name_property": "a b"}, "plain"),
    ({"scope_label": "Dom) //"}, "plain"),
    ({"scope_label": ""}, "plain"),
])
def test_a_wrong_declaration_is_refused(over, why):
    with pytest.raises(ValueError, match=why):
        _explore(**over)


def test_the_gate_has_no_default():
    assert inspect.signature(Neo4jExplore).parameters["may_read"].default is inspect.Parameter.empty
