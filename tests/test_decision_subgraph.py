"""Decision-subgraph base layer — the two-layer diff map's foundation.

The decision-path MAP overlays the captured decision on a BOUNDED live
read of the graph neighborhood and renders their divergence honestly. This
file pins the honesty-critical parts of the base-layer read:

  1. _decision_layer — folds the rows of the SDK's `class_edges` into
     {live_nodes, live_edges, context_nodes, ancestor_chain}. Context =
     neighbors OUTSIDE the captured set (drawn dim). The diff (matched vs
     ghosted) is the frontend's job; this only reports what the live graph
     faithfully holds.
  2. The COULDN'T-CHECK contract: on a live-read failure the endpoint
     returns available=False (NOT a fabricated base layer), so the map
     labels itself "captured-only, cannot verify" instead of presenting
     historical structure as current. "Diffed, nothing changed" and
     "couldn't diff" are different facts — the three-state rule.

Hermetic: the fold is pure; the couldn't-check path is exercised with a
driver stub that raises. No live Neo4j. Which classes a caller may see is
held in tests/security/test_row_7_decision_subgraph_reads_only_visible_classes.py.

Run:  uv run --frozen --extra agent-fleet python -m pytest tests/test_decision_subgraph.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from iagent.gateway import _decision_layer  # noqa: E402

ME = SimpleNamespace(authz_id="emp-1")
SUB = "subClassOf"


def _layer(edges, captured, subject="", *, alone=(), hidden=()):
    """The fold over `class_edges` rows: nodes sorted, then edges sorted. `edges` are
    (source, target, relationship)."""
    uris = sorted({u for e in edges for u in e[:2]} | set(alone))
    rows = [{"kind": "node", "uri": u, "labels": ["OntologyClass"]} for u in uris]
    rows += [{"kind": "edge", "source": s, "target": t, "relationship": r}
             for s, t, r in sorted(edges)]
    return _decision_layer(tuple(rows), set(captured), subject, lambda iri: iri not in hidden)


def _live(out):
    return [n["uri"] for n in out["live_nodes"]]


def _edges(out):
    return [(e["source"], e["target"], e["type"]) for e in out["live_edges"]]


def _context(out):
    return [n["uri"] for n in out["context_nodes"]]


# ---------------------------------------------------------------------------
# The captured classes and their 1-hop neighbours
# ---------------------------------------------------------------------------
def test_live_nodes_are_the_captured_uris_that_exist():
    """A captured URI the graph no longer holds is absent, and the frontend draws it as a ghost."""
    out = _layer([], {"Dashboard", "Dataset", "Gone"}, alone=["Dashboard", "Dataset"])
    assert _live(out) == ["Dashboard", "Dataset"]


def test_an_edge_keeps_the_direction_the_graph_gives_it():
    out = _layer([("Dashboard", "Dataset", "R"), ("Tool", "Dashboard", "readsFrom")], {"Dashboard"})
    assert _edges(out) == [("Dashboard", "Dataset", "R"), ("Tool", "Dashboard", "readsFrom")]


def test_context_nodes_are_neighbors_outside_the_captured_set():
    """A 1-hop neighbor NOT in the captured decision is dim context — present now, not part of the
    decision, and never promoted into it."""
    out = _layer([("Dataset", "OwnershipFact", "lookupOwnership"), ("Dataset", "Resource", SUB),
                  ("Dataset", "Dashboard", "R")], {"Dataset", "Dashboard"})
    assert _context(out) == ["OwnershipFact", "Resource"]
    assert _live(out) == ["Dashboard", "Dataset"]


def test_a_neighbor_reached_by_two_edges_is_one_context_node():
    out = _layer([("A", "N", "uses"), ("N", "A", "feeds"), ("A", "N", "readsFrom")], {"A"})
    assert _context(out) == ["N"]
    assert len(_edges(out)) == 3


def test_node_with_no_relationships_still_present():
    out = _layer([], {"Lonely"}, alone=["Lonely"])
    assert (_live(out), _edges(out), _context(out)) == (["Lonely"], [], [])


# ---------------------------------------------------------------------------
# The COULDN'T-CHECK contract (three-state honesty). Exercised by stubbing
# the module's neo4j driver to raise, and asserting available=False rather
# than a fabricated base layer.
# ---------------------------------------------------------------------------
def test_couldnt_check_on_live_read_failure(monkeypatch):
    import asyncio
    import iagent.gateway as gw

    class _BoomSession:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def run(self, *a, **k): raise RuntimeError("neo4j unreachable")

    class _BoomDriver:
        def session(self): return _BoomSession()

    monkeypatch.setattr(gw, "neo4j_driver", _BoomDriver())
    monkeypatch.setattr(gw, "_can_view_ontology_class", lambda _who, _iri: True)

    req = gw.DecisionSubgraphRequest(class_uris=["idp#Dashboard"])
    resp = asyncio.run(gw.decision_subgraph(req, current_user=ME))

    assert resp.available is False, (
        "a failed live read is COULDN'T-CHECK — never a fabricated base "
        "layer presented as current"
    )
    assert resp.live_nodes == [] and resp.context_nodes == []
    assert "failed" in resp.reason.lower()


def test_the_read_that_takes_no_identity_has_one_caller():
    """`class_edges_for_nobody` refuses nobody, so each caller must gate every class itself. A new
    one goes to saf first. (`class_edges` is the other: it refuses all but a person, then calls it.)"""
    import ast

    root = _SRC.parent
    found = []
    for path in [*(root / "src").rglob("*.py"), *(root / "agent_fleet").rglob("*.py")]:
        if ".venv" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        if "class_edges_for_nobody" not in text:
            continue
        for fn in ast.walk(ast.parse(text)):
            if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                found += [(path.relative_to(root).as_posix(), fn.name) for n in ast.walk(fn)
                          if (isinstance(n, ast.Attribute) and n.attr == "class_edges_for_nobody")
                          or (isinstance(n, ast.Constant) and n.value == "class_edges_for_nobody")]
    assert sorted(found) == [("agent_fleet/utils/mesh_graph.py", "class_edges"),
                             ("src/iagent/gateway.py", "decision_subgraph")]


# ---------------------------------------------------------------------------
# The ancestor-chain walk (the map's structural prerequisite). The
# projection caps the captured decision at ONE ancestor + a "+N hops"
# count; the map needs every intermediate subClassOf class as a REAL node.
# ---------------------------------------------------------------------------
LADDER = [("Dashboard", "Dataset", SUB), ("Dataset", "Resource", SUB), ("Resource", "Thing", SUB)]


def test_ancestor_chain_full_walk_intermediate_hops_are_real_nodes():
    out = _layer(LADDER, {"Dashboard"}, "Dashboard")
    assert out["ancestor_chain"] == ["Dashboard", "Dataset", "Resource", "Thing"]
    assert _live(out) == ["Dashboard", "Dataset", "Resource", "Thing"]
    assert _edges(out) == LADDER


def test_a_subject_outside_the_capture_becomes_a_live_node():
    out = _layer(LADDER, {"Other"}, "Resource", alone=["Other"])
    assert _live(out) == ["Other", "Resource", "Thing"]
    assert _context(out) == []


def test_only_subclassof_is_walked_and_only_upwards():
    out = _layer([("Child", "Mid", SUB), ("Mid", "Top", SUB), ("Mid", "Side", "uses")],
                 {"Other"}, "Mid", alone=["Other"])
    assert out["ancestor_chain"] == ["Mid", "Top"]
    assert _live(out) == ["Other", "Mid", "Top"]


def test_ancestor_chain_longest_path_is_the_spine():
    """A branching hierarchy: every branch is drawn, and the LONGEST is the spine."""
    out = _layer([("A", "B", SUB), ("A", "C", SUB), ("C", "D", SUB)], {"A"}, "A")
    assert _live(out) == ["A", "B", "C", "D"]
    assert out["ancestor_chain"] == ["A", "C", "D"]


def test_between_equally_long_walks_the_spine_is_the_first_by_uri():
    out = _layer([("A", "C", SUB), ("A", "B", SUB)], {"A"}, "A")
    assert out["ancestor_chain"] == ["A", "B"]


def test_the_walk_stops_at_eight_hops():
    """The 1-hop read of a captured class high up may bring an edge the walk must not take."""
    ladder = [(f"c{i}", f"c{i + 1}", SUB) for i in range(9)]
    out = _layer(ladder, {"c0", "c9"}, "c0")
    assert out["ancestor_chain"] == [f"c{i}" for i in range(9)]


def test_two_walks_that_share_an_edge_both_take_it():
    """C to D is on both walks. An edge is used once per walk, not once per request."""
    out = _layer([("A", "B", SUB), ("B", "C", SUB), ("C", "D", SUB),
                  ("A", "X", SUB), ("X", "Y", SUB), ("Y", "C", SUB)], {"A"}, "A")
    assert out["ancestor_chain"] == ["A", "X", "Y", "C", "D"]


def test_a_cycle_ends():
    out = _layer([("A", "B", SUB), ("B", "A", SUB)], {"A"}, "A")
    assert _live(out) == ["A", "B"]
    assert out["ancestor_chain"] == ["A", "B", "A"]


def test_an_edge_above_a_withheld_ancestor_is_left_out():
    """`class_edges` returns it, and both its ends are visible. Only the walk shows it is cut off."""
    out = _layer(LADDER + [("Thing", "Top", SUB)], {"Dashboard"}, "Dashboard", hidden=["Dataset"])
    assert _live(out) == ["Dashboard"]
    assert _edges(out) == [] and _context(out) == []


def test_ancestor_chain_empty_when_the_subject_is_not_a_class_or_not_named():
    for subject in ("Nowhere", "", "  "):
        assert _layer(LADDER, {"Dashboard"}, subject)["ancestor_chain"] == []


@pytest.mark.parametrize("class_uris", [[], ["", "  "]])
def test_empty_captured_is_available_but_empty(class_uris):
    """No captured class nodes → the read trivially succeeds with an empty
    neighborhood (available=True), distinct from couldn't-check."""
    import asyncio
    import iagent.gateway as gw
    req = gw.DecisionSubgraphRequest(class_uris=class_uris)
    resp = asyncio.run(gw.decision_subgraph(req, current_user=None))
    assert resp.available is True
    assert resp.live_nodes == []
