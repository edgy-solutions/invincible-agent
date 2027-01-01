"""`Neo4jRouteReads` (`agent_fleet/utils/mesh_route_reads.py`) keeps the SDK's `MeshGraphRouteReads`
contract.

The SDK's own check runs first. The rest covers what that check cannot see: which nodes the store
is asked about, what a raising gate or audit sink does, and nodes the owner declared no gate for.

The store here is a small in-memory graph that reads the adapter's Cypher by its shape. It shows
the adapter asks for the right labels, properties and parameters. It does not show that Neo4j
accepts the statements: nothing here has run against a real one.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/test_mesh_route_reads_conforms.py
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
    NeighboursFixture,
    RouteReadsFixture,
    check_graph_route_reads_contract,
    check_graph_route_reads_neighbours_contract,
)
from iagent_mesh.interfaces import (
    CountedPage,
    CursorRefused,
    EntityFields,
    Initiator,
    MeshGraphRouteReads,
)

from agent_fleet.utils.mesh_route_reads import Neo4jRouteReads, RouteEntity

SOURCE = Path(__file__).resolve().parents[1] / "agent_fleet" / "utils" / "mesh_route_reads.py"

ALICE = Initiator(subject="alice", kind="person")  # may not read what is in HIDDEN
BOB = Initiator(subject="bob", kind="person")  # reads everything
KEY = b"k" * 32

CROWD = [f"c{n}" for n in range(1, 6)]
#: name -> (labels, properties). An Item is named by `id`, a Node and a Party by `uri`.
NODES = {
    "visible": (["Item"], {"id": "visible", "key": "K1", "color": "red", "tag": "v", "rank": 5}),
    "hidden": (["Item"], {"id": "hidden", "key": "K2", "color": "red", "tag": "h", "rank": 6}),
    **{c: (["Item"], {"id": c, "key": c, "color": "blue", "tag": "c", "rank": 10 * n})
       for n, c in enumerate(CROWD, 1)},
    "chidden": (["Item"], {"id": "chidden", "key": "CH", "color": "blue", "tag": "c", "rank": 99}),
    **{u: (["Node"], {"uri": u}) for u in ("s", "z1", "z2", "b", "c", "e", "n-hidden", "behind")},
    **{u: (["Party"], {"uri": u}) for u in ("p1", "q1", "p2", "hp", "hs", "p3", "p4")},
    "actor": (["Actor"], {"actor_id": "actor"}),
    "both": (["Party", "Node"], {"uri": "both"}),
    "nameless": (["Party"], {}),
}
EDGES = [
    ("s", "DEPENDS_ON", "z1"), ("s", "DEPENDS_ON", "z2"), ("s", "DEPENDS_ON", "n-hidden"),
    ("z1", "DEPENDS_ON", "b"), ("b", "DEPENDS_ON", "c"), ("c", "DEPENDS_ON", "e"),
    ("c", "DEPENDS_ON", "s"), ("n-hidden", "DEPENDS_ON", "behind"),
    ("p1", "OWNS", "q1"), ("p2", "OWNS", "hp"), ("hs", "OWNS", "q1"),
    ("p3", "OWNS", "actor"), ("p3", "OWNS", "nameless"), ("p4", "OWNS", "both"),
]
HIDDEN = {"hidden", "chidden", "n-hidden", "hp", "hs"}

_COLUMNS = r"elementId\(\w\) AS eid, labels\(\w\) AS labels, \w \{(?:\.id|\.id, \.uri|\.uri)\} AS keys"
_FIND = re.compile(rf"MATCH \(n:(\w+)\) (?:WHERE (.+?) )?RETURN {_COLUMNS}, (\S+) AS sort_value")
_START = re.compile(rf"MATCH \(n:(\w+)\) WHERE n\.(\w+) IN \$uris RETURN n\.(\w+) AS asked, "
                    rf"{_COLUMNS}")
_HOP = re.compile(rf"MATCH \(n\)-\[:(\w+)\]->\(m\) WHERE elementId\(n\) IN \$eids "
                  rf"RETURN DISTINCT elementId\(n\) AS source, {_COLUMNS}")
_BESIDE = re.compile(
    r"MATCH \(n\)(-\[r\]->|<-\[r\]-)\(m:(\w+)\) WHERE elementId\(n\) IN \$eids "
    r"AND type\(r\) = \$relationship "
    rf"RETURN DISTINCT elementId\(n\) AS source, {_COLUMNS}, (\S+) AS sort_value"
    r"(?:, m \{(.+)\} AS fields)?")
_NEAR = re.compile(
    r"MATCH \(n\)-\[r\]->\(m\) WHERE elementId\(n\) IN \$eids "
    r"AND \(\$relationship IS NULL OR type\(r\) = \$relationship\) "
    r"AND \(\$to_label IS NULL OR \$to_label IN labels\(m\)\) "
    rf"RETURN DISTINCT elementId\(n\) AS source, {_COLUMNS}")


def _row(name: str, nodes: dict, **more) -> dict:
    labels, props = nodes[name]
    return {"eid": f"eid:{name}", "labels": labels,
            "keys": {"id": props.get("id"), "uri": props.get("uri")}, **more}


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

    def read_only(self):
        """Per session opened, whether it was read-only: the SDK check's hook."""
        return [m == {"default_access_mode": "READ"} for m in self.modes]

    def begin_transaction(self):
        if self.open_raises:
            raise self.open_raises
        self.transactions += 1
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, cypher: str, **params):
        self.runs.append((cypher, params))
        if self.run_raises:
            raise self.run_raises
        if m := _FIND.fullmatch(cypher):
            return self._find(*m.groups(), params["equals"])
        if m := _HOP.fullmatch(cypher):
            return self._near(params["eids"], m[1], None)
        if m := _BESIDE.fullmatch(cypher):
            return self._beside(*m.groups(), **params)
        if _NEAR.fullmatch(cypher):
            return self._near(params["eids"], params["relationship"], params["to_label"])
        rows = []
        for part in cypher.split(" UNION "):
            label, key, asked = _START.fullmatch(part).groups()
            assert key == asked
            rows += [_row(n, self.nodes, asked=props[key])
                     for n, (labels, props) in self.nodes.items()
                     if label in labels and props.get(key) in params["uris"]]
        return rows

    def _find(self, label, where, sort, equals):
        names, absent = [], []
        for term in where.split(" AND ") if where else []:
            m = re.fullmatch(r"n\.(\w+) (?:= \$equals\.(\w+)|IS NULL)", term)
            assert m[2] in (None, m[1]), term
            (names if m[2] else absent).append(m[1])
        assert sorted(names) == sorted(equals)
        prop = None if sort == "null" else sort.removeprefix("n.")
        return [_row(n, self.nodes, sort_value=props.get(prop))
                for n, (labels, props) in self.nodes.items()
                if label in labels and all(props.get(k) == v for k, v in equals.items())
                and all(props.get(k) is None for k in absent)]

    def _beside(self, arrow, label, sort, wanted, *, eids, relationship):
        prop = None if sort == "null" else sort.removeprefix("m.")
        names = [w.removeprefix(".") for w in wanted.split(", ")] if wanted else []
        rows = []
        for a, rel, b in self.edges:
            start, far = (a, b) if arrow.endswith(">") else (b, a)
            labels, props = self.nodes[far]
            if f"eid:{start}" in eids and rel == relationship and label in labels:
                more = {"fields": {n: props.get(n) for n in names}} if names else {}
                rows.append(_row(far, self.nodes, source=f"eid:{start}",
                                 sort_value=props.get(prop), **more))
        return rows

    def _near(self, eids, relationship, to_label):
        return [_row(b, self.nodes, source=f"eid:{a}") for a, rel, b in self.edges
                if f"eid:{a}" in eids and relationship in (None, rel)
                and (to_label is None or to_label in self.nodes[b][0])]


def _may_read(who, uris):
    return [u for u in uris if who.subject == "bob" or u not in HIDDEN]


def _every_label(who, labels):
    return labels


def _reads(store=None, *, audit=None, gate=_may_read, node_gate=None, cursor_key=KEY, **over):
    audit = [] if audit is None else audit
    args = {
        "driver": _Store() if store is None else store,
        "entities": {"Item": RouteEntity("id", gate), "Party": RouteEntity("uri", gate),
                     "Node": RouteEntity("uri", node_gate or gate)},
        "label_gate": _every_label, "audit": audit.append, "cursor_key": cursor_key, "result_cap": 2,
        "match_properties": {"Item": ("key", "color", "tag")},
        "order_properties": {"Item": ("rank",)},
        "closure_depths": {"DEPENDS_ON": 3},
        "field_properties": {"Item": ("key", "rank")},
    }
    return Neo4jRouteReads(**{**args, **over})


def _fixture() -> RouteReadsFixture:
    return RouteReadsFixture(
        reader=ALICE, full_reader=BOB, absent_uri="never", find_label="Item",
        visible_uri="visible", hidden_uri="hidden",
        pair_equals={"color": "red"}, hidden_equals={"tag": "h"}, empty_equals={"tag": "none"},
        key_equals={"key": "K1"}, undeclared_property="secret", order_property="rank",
        crowd_equals={"color": "blue"}, crowd_order_desc=list(reversed(CROWD)),
        crowd_hidden_uri="chidden",
        closure_relationship="DEPENDS_ON", undeclared_relationship="OTHER", closure_start="s",
        closure_expected={"z1": (1, "s"), "z2": (1, "s"), "b": (2, "z1"), "c": (3, "b")},
        closure_hidden="n-hidden", closure_behind_hidden="behind", closure_beyond_depth="e",
        neighbour_relationship="OWNS", start_with_readable="p1", start_with_only_hidden="p2",
        hidden_start="hs",
    )


def _counts(audit):
    return [(r.subject, r.operation, r.redacted_count) for r in audit]


# ── the contract ────────────────────────────────────────────────────────────────────────────


def test_it_keeps_the_sdks_contract():
    store, audit = _Store(), []
    check_graph_route_reads_contract(
        reads=_reads(store, audit=audit), fixture=_fixture(), read_audit=lambda: list(audit),
        read_only_transactions=store.read_only)


def test_the_sdks_check_fails_when_the_gate_admits_everyone():
    """Control: the check above can fail."""
    store, audit = _Store(), []
    with pytest.raises(ConformanceFailure, match="C1"):
        check_graph_route_reads_contract(
            reads=_reads(store, audit=audit, gate=lambda who, uris: uris), fixture=_fixture(),
            read_audit=lambda: list(audit), read_only_transactions=store.read_only)


def test_it_is_a_MeshGraphRouteReads_with_the_sdks_signatures():
    def shape(owner, name):
        params = inspect.signature(getattr(owner, name)).parameters.values()
        return [(p.name, p.kind, p.default) for p in params]

    assert isinstance(_reads(), MeshGraphRouteReads)
    for name in ("find", "closure", "has_neighbours", "neighbours"):
        assert shape(Neo4jRouteReads, name) == shape(MeshGraphRouteReads, name), name


def test_it_imports_the_sdk_and_the_standard_library_only():
    """Engine images carry `agent_fleet/utils` as `utils`, so an import of either name breaks one
    of the two layouts."""
    roots = set()
    for node in ast.walk(ast.parse(SOURCE.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            roots.add(node.module.split(".")[0])
    assert "iagent_mesh" in roots
    assert roots - {"iagent_mesh"} <= sys.stdlib_module_names


# ── what the store is asked ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("call", [
    lambda r: r.find(ALICE, label="Item", equals={"color": "red"}),
    lambda r: r.closure(ALICE, from_identity="s", relationship="DEPENDS_ON"),
    lambda r: r.has_neighbours(ALICE, from_identities=["p1", "p2"]),
    lambda r: r.neighbours(ALICE, of_identity="s", relationship="DEPENDS_ON", direction="out",
                           label="Node"),
])
def test_each_read_is_one_read_only_transaction(call):
    store = _Store()
    assert call(_reads(store)).outcome == "answered"
    assert store.modes == [{"default_access_mode": "READ"}]
    assert store.transactions == 1


def test_a_hidden_node_is_never_walked_from():
    store = _Store()
    _reads(store).closure(ALICE, from_identity="s", relationship="DEPENDS_ON")
    walked = {eid for _, params in store.runs for eid in params.get("eids", ())}
    assert walked == {"eid:s", "eid:z1", "eid:z2", "eid:b"}


def test_a_hidden_start_is_never_asked_about():
    store = _Store()
    assert _reads(store).has_neighbours(ALICE, from_identities=["hs"]).outcome == "empty"
    assert len(store.runs) == 1


def test_a_callers_values_are_parameters_and_never_text():
    store, bad = _Store(), "x}) DETACH DELETE n //"
    reads = _reads(store)
    reads.find(ALICE, label="Item", equals={"key": bad})
    reads.closure(ALICE, from_identity=bad, relationship="DEPENDS_ON")
    reads.has_neighbours(ALICE, from_identities=["p1", bad], relationship=bad, to_label=bad)
    assert len(store.runs) == 4
    assert not [cypher for cypher, _ in store.runs if bad in cypher]


# ── nodes with no gate, or more than one ────────────────────────────────────────────────────


def test_a_node_no_gate_can_be_asked_about_is_hidden_and_recorded():
    """`p3` owns an Actor, which has no declared label, and a Party with no identity."""
    audit: list = []
    result = _reads(audit=audit).has_neighbours(BOB, from_identities=["p3"])
    assert [(r.uri, r.has_neighbour) for r in result.rows] == [("p3", False)]
    assert _counts(audit) == [("bob", "graph.route.has_neighbours", 2)]


@pytest.mark.parametrize("node_gate,seen", [(_may_read, True), (lambda who, uris: [], False)])
def test_a_node_with_two_declared_labels_has_to_pass_both_gates(node_gate, seen):
    result = _reads(node_gate=node_gate).has_neighbours(ALICE, from_identities=["p4"])
    assert [r.has_neighbour for r in result.rows] == [seen]


def test_a_label_with_no_gate_hides_a_node_whose_other_label_passes():
    """Bob may read every Item. Nobody said who may read a Sealed."""
    nodes = {"open": (["Item"], {"id": "open", "color": "red"}),
             "shut": (["Item", "Sealed"], {"id": "shut", "color": "red"})}
    audit: list = []
    reads = _reads(_Store(nodes, [("open", "TO", "shut")]), audit=audit)
    found = reads.find(BOB, label="Item", equals={"color": "red"})
    assert [i.uri for i in found.rows[0].items] == ["open"]
    assert reads.has_neighbours(BOB, from_identities=["shut"]).outcome == "empty"
    assert [r.has_neighbour for r in reads.has_neighbours(BOB, from_identities=["open"]).rows] == [False]
    assert [count for _, _, count in _counts(audit)] == [1, 1, 1]


def test_find_refuses_a_label_that_was_not_declared():
    store = _Store()
    with pytest.raises(ValueError, match="Actor"):
        _reads(store).find(ALICE, label="Actor")
    assert store.runs == []


# ── two paths to one node, and two nodes with one identity ──────────────────────────────────


def _walk(nodes, pairs, who=ALICE, **over):
    store = _Store(nodes, [(a, "DEPENDS_ON", b) for a, b in pairs])
    result = _reads(store, result_cap=9, **over).closure(
        who, from_identity="s", relationship="DEPENDS_ON")
    return [(i.uri, i.hops, i.via) for p in result.rows for i in p.items]


def test_a_node_with_two_shortest_paths_names_the_first_predecessor_by_identity():
    nodes = {n: (["Node"], {"uri": n}) for n in "sabz"}
    pairs = [("s", "b"), ("s", "a"), ("b", "z"), ("a", "z")]
    want = [("a", 1, "s"), ("b", 1, "s"), ("z", 2, "a")]
    assert _walk(nodes, pairs) == _walk(nodes, pairs[::-1]) == want


def test_two_nodes_with_one_identity_are_listed_once_at_the_nearest_hop():
    nodes = {"s": (["Node"], {"uri": "s"}), "near": (["Node"], {"uri": "z"}),
             "a": (["Node"], {"uri": "a"}), "far": (["Node"], {"uri": "z"})}
    pairs = [("s", "near"), ("s", "a"), ("a", "far")]
    assert _walk(nodes, pairs) == [("a", 1, "s"), ("z", 1, "s")]


def test_a_walk_that_comes_back_to_the_start_does_not_list_it():
    nodes = {n: (["Node"], {"uri": n}) for n in "sa"}
    assert _walk(nodes, [("s", "a"), ("a", "s")]) == [("a", 1, "s")]


#: `s` names an Item and a Node.
TWINS = {"s-item": (["Item"], {"id": "s"}), "s-node": (["Node"], {"uri": "s"}),
         "a": (["Item"], {"id": "a"})}


def test_a_start_that_names_two_nodes_has_to_pass_both_gates():
    assert _walk(TWINS, [("s-item", "a")]) == [("a", 1, "s")]
    assert _walk(TWINS, [("s-item", "a")], node_gate=lambda who, uris: []) == []


# ── order ───────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("descending,want", [(False, ["d", "a", "c", "b", "e"]),
                                             (True, ["a", "c", "d", "b", "e"])])
def test_ties_go_by_identity_and_a_missing_value_goes_last_either_way(descending, want):
    ranks = {"e": None, "c": 2, "b": None, "a": 2, "d": 1}
    nodes = {n: (["Item"], {"id": n} if r is None else {"id": n, "rank": r})
             for n, r in ranks.items()}
    result = _reads(_Store(nodes), result_cap=5).find(
        ALICE, label="Item", order_by="rank", descending=descending)
    assert [i.uri for i in result.rows[0].items] == want


# ── failures ────────────────────────────────────────────────────────────────────────────────


def _raise(exc):
    def f(*_):
        raise exc
    return f


SECRET = RuntimeError("could not check 'hidden'")


@pytest.mark.parametrize("reads,outcome", [
    (lambda: _reads(driver=None), "unreachable"),
    (lambda: _reads(_Store(open_raises=SECRET)), "unreachable"),
    (lambda: _reads(_Store(run_raises=SECRET)), "failed"),
    (lambda: _reads(gate=_raise(SECRET)), "failed"),
    (lambda: _reads(gate=lambda who, uris: True), "failed"),
    (lambda: _reads(label_gate=lambda who, labels: True), "failed"),
    (_reads, "answered"),
])
def test_what_each_failure_answers(reads, outcome):
    result = reads().find(ALICE, label="Item", equals={"color": "red"})
    assert result.outcome == outcome
    if outcome != "answered":
        assert not result.rows
        assert "graph.route.find" in result.detail
        assert "hidden" not in result.detail


def test_no_answer_goes_out_when_the_audit_record_cannot_be_written():
    class Sink:
        append = staticmethod(_raise(SECRET))

    result = _reads(audit=Sink()).find(ALICE, label="Item", equals={"color": "red"})
    assert (result.outcome, list(result.rows)) == ("failed", [])
    assert "hidden" not in result.detail


#: A start that is hidden from Alice, one that does not exist, and one with nothing withheld.
STARTS = {"hidden": "hs", "absent": "never", "nothing withheld": "p1"}


@pytest.mark.parametrize("start", STARTS.values(), ids=STARTS)
@pytest.mark.parametrize("read", [
    lambda reads, uri: reads.has_neighbours(ALICE, from_identities=[uri]),
    lambda reads, uri: reads.closure(ALICE, from_identity=uri, relationship="DEPENDS_ON"),
    lambda reads, uri: reads.neighbours(ALICE, of_identity=uri, relationship="OWNS",
                                        direction="out", label="Party"),
], ids=["has_neighbours", "closure", "neighbours"])
def test_a_sink_outage_answers_every_start_alike(read, start):
    down = _reads(audit=type("Sink", (), {"append": staticmethod(_raise(SECRET))}))
    result = read(down, start)
    assert (result.outcome, result.detail.split(": ")[1], list(result.rows)) == (
        "failed", "RuntimeError", [])


#: Every read, of something that is there, something hidden from Alice and something absent.
READS = {
    **{f"{name}, {start}": (lambda r, u=uri, f=f: f(r, u)) for start, uri in STARTS.items()
       for name, f in {
           "has_neighbours": lambda r, u: r.has_neighbours(ALICE, from_identities=[u]),
           "closure": lambda r, u: r.closure(ALICE, from_identity=u, relationship="DEPENDS_ON"),
           "neighbours": lambda r, u: r.neighbours(ALICE, of_identity=u, relationship="OWNS",
                                                   direction="out", label="Party"),
       }.items()},
    **{f"find, {what}": (lambda r, e=equals: r.find(ALICE, label="Item", equals=e))
       for what, equals in {"found": {"key": "K1"}, "hidden": {"key": "K2"},
                            "absent": {"key": "none"}}.items()},
}


@pytest.mark.parametrize("read", READS.values(), ids=READS)
def test_an_authorizer_outage_answers_every_read_alike_and_the_store_is_never_asked(read):
    store = _Store()
    result = read(_reads(store, gate=_raise(SECRET), label_gate=_raise(SECRET)))
    assert (result.outcome, result.detail.split(": ")[1], list(result.rows)) == (
        "failed", "RuntimeError", [])
    assert (store.transactions, store.runs) == (0, [])


@pytest.mark.parametrize("name", [n for n in READS if "absent" in n])
def test_what_is_absent_is_empty_while_the_authorizer_answers(name):
    """Control for the test above."""
    assert READS[name](_reads()).outcome == "empty"


@pytest.mark.parametrize("read", READS.values(), ids=READS)
def test_the_label_gate_is_asked_once_about_every_declared_label(read):
    asked = []
    read(_reads(label_gate=lambda who, labels: asked.append((who, list(labels))) or labels))
    assert asked == [(ALICE, ["Item", "Node", "Party"])]


@pytest.mark.parametrize("read", READS.values(), ids=READS)
@pytest.mark.parametrize("may", [[], ["Actor"]], ids=["none", "an undeclared one"])
def test_a_person_who_may_read_no_declared_label_gets_nothing_and_a_record(read, may):
    store, audit = _Store(), []
    result = read(_reads(store, audit=audit, label_gate=lambda who, labels: may))
    assert (result.outcome, store.transactions) == ("empty", 0)
    assert [count for _, _, count in _counts(audit)] == [0]


def test_find_does_not_ask_the_store_about_a_label_the_person_may_not_read():
    store = _Store()
    reads = _reads(store, label_gate=lambda who, labels: ["Party", "Node"])
    assert reads.find(ALICE, label="Item", equals={"key": "K1"}).outcome == "empty"
    assert store.transactions == 0


@pytest.mark.parametrize("may", [["Party"], ["Node"]])
def test_a_node_is_hidden_when_one_of_its_labels_may_not_be_read(may):
    """`both` is a Party and a Node, and its own gates pass it."""
    audit: list = []
    reads = _reads(audit=audit, label_gate=lambda who, labels: may)
    assert reads.has_neighbours(ALICE, from_identities=["both"]).outcome == "empty"
    assert [count for _, _, count in _counts(audit)] == [1]


def test_every_read_that_ran_is_recorded_once_with_what_it_withheld():
    audit: list = []
    for uri in STARTS.values():
        _reads(audit=audit).has_neighbours(ALICE, from_identities=[uri])
    assert _counts(audit) == [("alice", "graph.route.has_neighbours", n) for n in (1, 0, 0)]


# ── cursors ─────────────────────────────────────────────────────────────────────────────────


def _crowd(reads, cursor=None):
    return reads.find(ALICE, label="Item", equals={"color": "blue"}, cursor=cursor)


def test_a_cursor_is_good_in_another_process_with_the_same_key_only():
    cursor = _crowd(_reads()).rows[0].next_cursor
    assert [i.uri for i in _crowd(_reads(), cursor).rows[0].items] == ["c3", "c4"]
    with pytest.raises(CursorRefused):
        _crowd(_reads(cursor_key=b"z" * 32), cursor)


def test_a_cursor_changed_anywhere_is_refused():
    reads = _reads()
    cursor = _crowd(reads).rows[0].next_cursor
    changed = [cursor[:i] + ("B" if cursor[i] == "A" else "A") + cursor[i + 1:]
               for i in range(len(cursor))]
    # base64 decoding skips characters outside its alphabet, so these decode to the same bytes
    for bad in (*changed, cursor + "\n", "!" + cursor, "é", "A", cursor[:-4], 7):
        with pytest.raises(CursorRefused, match="graph.route.find"):
            _crowd(reads, bad)


def test_a_cursor_is_not_good_for_a_value_of_another_type():
    nodes = {n: (["Item"], {"id": n, "key": 1}) for n in ("a", "b")}
    reads = _reads(_Store(nodes), result_cap=1)
    cursor = reads.find(ALICE, label="Item", equals={"key": 1}).rows[0].next_cursor
    with pytest.raises(CursorRefused):
        reads.find(ALICE, label="Item", equals={"key": "1"}, cursor=cursor)


def test_a_cursor_is_not_good_for_another_order_start_or_relationship():
    reads = _reads(closure_depths={"DEPENDS_ON": 3, "OWNS": 3})
    ranked = reads.find(ALICE, label="Item", equals={"color": "blue"}, order_by="rank")
    walk = {"from_identity": "s", "relationship": "DEPENDS_ON"}
    step = reads.closure(ALICE, **walk).rows[0].next_cursor
    assert reads.closure(ALICE, **walk, cursor=step).outcome == "answered"
    with pytest.raises(CursorRefused):
        _crowd(reads, ranked.rows[0].next_cursor)
    for other in ({"from_identity": "z1"}, {"relationship": "OWNS"}):
        with pytest.raises(CursorRefused):
            reads.closure(ALICE, **{**walk, **other}, cursor=step)


# ── what the owner may declare ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("over,why", [
    ({"entities": {}}, "at least one label"),
    ({"cursor_key": b"short"}, "cursor_key"),
    ({"result_cap": 0}, "result_cap"),
    ({"result_cap": True}, "result_cap"),
    ({"match_properties": {"Actor": ("x",)}}, "Actor"),
    ({"order_properties": {"Actor": ("x",)}}, "Actor"),
    ({"field_properties": {"Actor": ("x",)}}, "Actor"),
    ({"field_properties": {"Item": ("key} //",)}}, "plain"),
    ({"closure_depths": {"DEPENDS_ON": 0}}, "DEPENDS_ON"),
    ({"closure_depths": {"A]->() //": 1}}, "plain"),
    ({"match_properties": {"Item": ("a b",)}}, "plain"),
    ({"order_properties": {"Item": ("rank, 1 //",)}}, "plain"),
    ({"entities": {"Item) //": RouteEntity("id", _may_read)}, "match_properties": {},
      "order_properties": {}, "field_properties": {}}, "plain"),
    ({"entities": {"Item": RouteEntity("id} //", _may_read)}, "match_properties": {},
      "order_properties": {}, "field_properties": {}}, "plain"),
])
def test_a_wrong_declaration_is_refused(over, why):
    with pytest.raises(ValueError, match=why):
        _reads(**over)


def test_a_start_asked_about_twice_is_answered_once_at_its_first_position():
    out = _reads(result_cap=3).has_neighbours(
        ALICE, from_identities=["p2", "p1", "p2"], relationship="OWNS")
    assert [(c.uri, c.has_neighbour) for c in out.rows] == [("p2", False), ("p1", True)]


def test_one_string_is_not_a_batch_of_starts():
    with pytest.raises(ValueError, match="one string"):
        _reads().has_neighbours(ALICE, from_identities="p1")


# ── `absent` ────────────────────────────────────────────────────────────────────────────────

def _absent_store():
    return _Store(nodes={
        "with": (["Item"], {"id": "with", "color": "red", "tag": "t"}),
        "without": (["Item"], {"id": "without", "color": "red"}),
        "other": (["Item"], {"id": "other", "color": "blue"}),
        "hidden": (["Item"], {"id": "hidden", "color": "red"}),
    })


def test_absent_keeps_only_the_nodes_without_the_property():
    reads = _reads(_absent_store(), result_cap=5)
    found = reads.find(ALICE, label="Item", equals={"color": "red"}, absent=["tag"])
    assert [i.uri for i in found.rows[0].items] == ["without"]
    alone = reads.find(ALICE, label="Item", absent=("tag", "tag"))
    assert [i.uri for i in alone.rows[0].items] == ["other", "without"]


@pytest.mark.parametrize("equals, absent, says", [
    ({}, "tag", "one string"),
    ({"tag": "t"}, ["tag"], "both"),
    ({}, ["secret"], "match on"),
    ({}, [""], "match on"),
])
def test_a_bad_absent_is_refused_before_the_store_is_asked(equals, absent, says):
    store = _absent_store()
    with pytest.raises(ValueError, match=says):
        _reads(store).find(ALICE, label="Item", equals=equals, absent=absent)
    assert store.runs == []


def test_a_cursor_does_not_move_between_two_absents():
    reads = _reads(_absent_store(), result_cap=1)
    cursor = reads.find(ALICE, label="Item", absent=["tag"]).rows[0].next_cursor
    assert reads.find(ALICE, label="Item", absent=["tag"], cursor=cursor).answered_ok
    with pytest.raises(CursorRefused):
        reads.find(ALICE, label="Item", cursor=cursor)


# ── `neighbours` ────────────────────────────────────────────────────────────────────────────


def _item(name, **more):
    return ["Item"], {"id": name, **more}


SHUT = {"x-in", "x-out", "x-only", "x-start", "a-crowd"}
BESIDE = {
    **{n: _item(n) for n in ("start", "in1", "out1", "out2", "seen", "bare", "crowd", *SHUT)},
    "in2": _item("in2", key="K2"), "in3": _item("in3"), "party": (["Party"], {"uri": "party"}),
    **{f"w{n}": _item(f"w{n}", **({} if rank is None else {"rank": rank}))
       for n, rank in enumerate((2, None, 1, 2, 3), 1)},
}
BESIDE_EDGES = [
    *[(n, "HAS", "start") for n in ("in3", "in1", "in2", "in3", "x-in", "party")],
    *[("start", "HAS", n) for n in ("out2", "out1", "x-out")],
    ("seen", "SEES", "start"), ("x-only", "HAS", "bare"), ("in1", "HAS", "x-start"),
    *[(n, "HAS", "crowd") for n in ("w5", "w4", "w3", "w2", "w1", "a-crowd")],
]


def _beside(store=None, **over):
    gate = over.pop("gate", lambda who, uris: [u for u in uris
                                               if who.subject == "bob" or u not in SHUT])
    return _reads(store or _Store(BESIDE, BESIDE_EDGES), gate=gate, **over)


def _check_beside(**over):
    store, audit = _Store(BESIDE, BESIDE_EDGES), []
    check_graph_route_reads_neighbours_contract(
        reads=_beside(store, audit=audit, **over), read_audit=lambda: list(audit),
        read_only_transactions=store.read_only, fixture=NeighboursFixture(
            reader=ALICE, full_reader=BOB, absent_uri="never", relationship="HAS", label="Item",
            start="start", in_expected=("in1", "in2", "in3"), out_expected=("out1", "out2"),
            double_edge_uri="in3", hidden_in_uri="x-in", hidden_out_uri="x-out",
            other_relationship="SEES", other_relationship_uris=("seen",),
            other_label="Party", other_label_uris=("party",),
            start_with_only_hidden="bare", hidden_start="x-start", crowd_start="crowd",
            crowd_expected=("w1", "w2", "w3", "w4", "w5"), crowd_hidden_uri="a-crowd",
            order_property="rank", crowd_order_desc=("w5", "w1", "w4", "w3", "w2"),
            crowd_order_asc=("w3", "w1", "w4", "w5", "w2"), undeclared_property="secret",
            field_property="key", field_value="K2", with_field_uri="in2",
            without_field_uri="in1"))


def test_neighbours_keeps_the_sdks_contract():
    _check_beside()


def test_the_sdks_neighbours_check_fails_when_the_gate_admits_everyone():
    """Control: the check above can fail."""
    with pytest.raises(ConformanceFailure):
        _check_beside(gate=lambda who, uris: uris)


def _near(reads, of="start", who=ALICE, **over):
    return reads.neighbours(who, **{"of_identity": of, "relationship": "HAS", "direction": "in",
                                    "label": "Item", **over})


def test_the_neighbours_of_a_hidden_start_are_never_read_here_either():
    store = _Store(BESIDE, BESIDE_EDGES)
    assert _near(_beside(store), "x-start").outcome == "empty"
    assert len(store.runs) == 1


def test_a_readable_start_answers_when_the_person_may_not_read_the_neighbours_label():
    """`empty` would say that the start is absent."""
    audit: list = []
    reads = _beside(audit=audit, label_gate=lambda who, labels: ["Item"])
    result = _near(reads, label="Party")
    assert result.rows[0] == CountedPage(items=(), cap=2, offset=0, total=0)
    assert _counts(audit) == [("alice", "graph.route.neighbours", 1)]


def test_the_fields_come_back_in_the_order_asked():
    [page] = _near(_beside(), fields=("rank", "key"), offset=1).rows
    assert page.total == 3
    assert [type(i) for i in page.items] == [EntityFields] * 2
    assert [(i.uri, list(i.fields.items())) for i in page.items] == [
        ("in2", [("rank", None), ("key", "K2")]), ("in3", [("rank", None), ("key", None)])]


def test_a_label_with_no_gate_is_refused_and_a_relationship_is_a_parameter():
    store, bad = _Store(BESIDE, BESIDE_EDGES), "x]->() DETACH DELETE n //"
    for label in ("Actor", bad):
        with pytest.raises(ValueError, match="is not a label"):
            _near(_beside(store), label=label)
    assert store.runs == []
    assert _near(_beside(store), relationship=bad).rows[0].total == 0
    assert store.runs[-1][1]["relationship"] == bad
    assert not [cypher for cypher, _ in store.runs if bad in cypher]
