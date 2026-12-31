"""A request shape is never offered as a subject class (fault d, architect 2026-12-31).

THE ROWS. On D-1, D-3 and D-6 of the thirty, `/resolve` offered `mesh:DatasetAnalysisRequest` beside
`idp#Dataset`. On D-6 the model took it at 0.99 from its class line, "Input shape for analyzeDataset —
names a dataset and the analytical question." rev-c (12-31) ruled that the list should not have offered
the entry. The gate let it through on all three rows, so the live graph must still hold a verb edge on
the class or a parent: an inference, not yet read on the cluster.

THE POOLS ARE THE SAVED ONES. perf placed the class-choice call's input for each row exactly as it was
sent (12-31), and it is kept as `tests/fixtures/fault_d/d1_d3_d6_class_prompts.jsonl`, unedited. Each
row's pool is its prompt's `OntologyClass` block, in its order and with its class lines, and each
row's question is its prompt's "User query:" line. D-1 and D-3 offered the request shape, Dataset,
Dashboard and Column; D-6 offered the request shape, Dataset, Dashboard and InstanceIdentifier.

Drives the REAL `eo.resolve`. The doubles are the stores' answers and the model's reply; the model
double takes the FIRST class it is offered, and the request shape is listed first, so a pool that
still offers it resolves to it.
Run: uv run --frozen pytest tests/routing/test_a_request_shape_is_never_a_subject.py -v
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from agent_fleet.ontology_service import request_shapes as rs  # noqa: E402

MESH = "http://invincible-agent/mesh#"
IDP = "http://invincible-agent/idp#"
DATASET = IDP + "Dataset"
TABLE = IDP + "Table"
REQUEST = MESH + "DatasetAnalysisRequest"
IDENTIFIER = MESH + "InstanceIdentifier"
AGENT_TASK = MESH + "AgentTask"
TTL = _REPO / "setup" / "ontologies" / "mesh_system.ttl"

SAVED = _REPO / "tests" / "fixtures" / "fault_d" / "d1_d3_d6_class_prompts.jsonl"

#: The request shape's own class line, as the model read it on D-6.
REQUEST_LINE = "Input shape for analyzeDataset — names a dataset and the analytical question."


def _saved_rows() -> dict[str, tuple[str, list[tuple[str, str]]]]:
    """Each saved row: its question, and the classes its prompt offered, as (uri, class line)."""
    rows = {}
    for line in SAVED.read_text(encoding="utf-8").splitlines():
        saved = json.loads(line)
        text = "".join(b["text"] for m in saved["messages"] for b in m["content"])
        query = text.split("User query: ", 1)[1].split("\n", 1)[0]
        block = text.split("OntologyClass\n----\n", 1)[1].split("\n\n", 1)[0]
        offered = []
        for entry in block.splitlines():
            uri, _label, description = entry.removeprefix("- ").split(": ", 2)
            offered.append((uri, description))
        rows[saved["qid"]] = (query, offered)
    return rows


SAVED_ROWS = _saved_rows()
D_ROWS = {qid: [uri for uri, _d in offered] for qid, (_q, offered) in SAVED_ROWS.items()}
LINES = {uri: d for _q, offered in SAVED_ROWS.values() for uri, d in offered}

#: rev-c's inference: a leftover verb edge keeps the request shape in the served set.
SERVED = frozenset({DATASET, TABLE, REQUEST, IDENTIFIER, AGENT_TASK})


def _closure() -> set[str]:
    rdflib = pytest.importorskip("rdflib")
    g = rdflib.Graph()
    g.parse(TTL, format="turtle")
    root = rdflib.URIRef(MESH + "Request")
    return {str(x) for x in g.transitive_subjects(rdflib.RDFS.subClassOf, root)}


# ── The saved prompts are what the rows offered ─────────────────────────────────────────────────

def test_control_every_saved_row_offered_the_request_shape_with_its_own_line():
    assert sorted(D_ROWS) == ["D-1", "D-3", "D-6"]
    assert all(pool[0] == REQUEST and DATASET in pool for pool in D_ROWS.values()), D_ROWS
    assert LINES[REQUEST] == REQUEST_LINE
    assert {q for q, _o in SAVED_ROWS.values()} == {
        "analyze the dataset silver.sales.orders_fact", "analyze the dataset gold.sales.revenue_summary",
        "analyze the dataset sensor_readings_hourly"}


# ── The data is the ontology ────────────────────────────────────────────────────────────────────

def test_the_set_is_the_ontologys_closure_of_mesh_request():
    """A new request shape in mesh_system.ttl, or one removed, fails here until the set follows."""
    assert rs.REQUEST_SHAPES == _closure()


def test_control_the_closure_is_read_from_the_file_and_holds_the_row_class():
    found = _closure()
    assert REQUEST in found and MESH + "Request" in found and len(found) > 2, found
    assert DATASET not in found and TABLE not in found


def test_every_request_shape_says_it_is_input_in_its_own_words():
    """The rule rests on what the ontology says these classes are. Their own parent's comment is
    "anything an engine accepts as input"; a subclass that stopped being one would be caught by
    the closure seal, and this arm keeps the parent's sentence what the rule cites."""
    rdflib = pytest.importorskip("rdflib")
    g = rdflib.Graph()
    g.parse(TTL, format="turtle")
    comment = str(g.value(rdflib.URIRef(MESH + "Request"), rdflib.RDFS.comment))
    assert "accepts as input" in comment, comment


# ── The rule, pure ──────────────────────────────────────────────────────────────────────────────

def test_a_request_shape_is_removed_and_recorded_and_the_rest_keep_their_order():
    pool = [{"uri": u} for u in (REQUEST, DATASET, IDENTIFIER, TABLE)]
    kept, excluded = rs.without_request_shapes(pool)
    assert [c["uri"] for c in kept] == [DATASET, TABLE]
    assert excluded == [
        {"kind": "class", "uri": u, "gate": "request_shape", "disposal": "removed",
         "reason": "input_shape_not_a_subject"}
        for u in (REQUEST, IDENTIFIER)
    ]


def test_control_a_pool_without_a_request_shape_is_untouched():
    pool = [{"uri": DATASET}, {"uri": TABLE}, {"uri": None}]
    kept, excluded = rs.without_request_shapes(pool)
    assert kept == pool and excluded == []


# ── Through the real /resolve ───────────────────────────────────────────────────────────────────

class _Tb:
    def __init__(self):
        self.values = {}
        tb = self

        class _OC:
            @staticmethod
            def add_value(uri):
                class _V:
                    @staticmethod
                    def description(d):
                        tb.values[uri] = d
                        return _V
                return _V
        self.OntologyClass = _OC


class _Baml:
    def __init__(self):
        self.offered = None

    async def ClassifyDomainIntent(self, **kw):
        self.offered = list(kw["baml_options"]["tb"].values)
        first = self.offered[0]

        class _R:
            resolved_uri = first
            confidence_score = 0.99
            reasoning = ""
            instance_identifier = None
        return _R()


def _verb(verb, input_uri, score):
    return {"verb_iri": MESH + verb, "input_uri": input_uri, "output_uri": "", "endpoint": "http://e/x",
            "score": score, "description": "a verb"}


@pytest.fixture
def rig(monkeypatch):
    from agent_fleet.ontology_service import main as eo

    class R:
        pass

    r = R()
    r.eo = eo
    r.baml = _Baml()
    r.pool = D_ROWS["D-6"]
    r.rows = []
    r.served = SERVED

    async def _docs(request):
        return None

    async def _pool(**kw):
        return [{"uri": u, "label": u.rsplit("#", 1)[-1],
                 "description": LINES.get(u, REQUEST_LINE if u == REQUEST else "d"), "score": None}
                for u in r.pool], "hybrid"

    async def _served(domains, include_referents=False):
        return r.served

    async def _verbs(query, entitled_domains, limit=10, user_email="", verb_iris=None):
        return r.rows

    monkeypatch.setattr(eo, "_resolve_docs_subject", _docs)
    monkeypatch.setattr(eo, "class_pool_with_mode", _pool)
    monkeypatch.setattr(eo, "_served_class_uris", _served)
    monkeypatch.setattr(eo, "predicate_hybrid_search", _verbs)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    monkeypatch.setattr(eo, "_can_view_class", lambda email, uri: True)
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", None)
    monkeypatch.setattr(eo, "TypeBuilder", _Tb)
    monkeypatch.setattr(eo, "b", r.baml)

    async def run(query):
        return await eo.resolve(eo.ResolveRequest(
            query=query, domain="DATA_ENGINEERING", domains=["DATA_ENGINEERING"],
            user_email="bob@example.com"))
    r.run = run
    return r


@pytest.mark.asyncio
@pytest.mark.parametrize("row", sorted(D_ROWS))
async def test_the_d_rows_are_never_offered_the_request_shape(rig, row):
    """Each saved row's own pool and question. Every class on it is served (rev-c's inference), so the
    productive-option gate keeps them all and only the request-shape rule can take one away."""
    query, _offered = SAVED_ROWS[row]
    rig.pool = D_ROWS[row]
    rig.served = SERVED | set(D_ROWS[row])
    resp = await rig.run(query)
    assert rig.baml.offered is not None, "the model was never asked"
    assert not set(rig.baml.offered) & rs.REQUEST_SHAPES, rig.baml.offered
    assert rig.baml.offered == [u for u in D_ROWS[row] if u not in rs.REQUEST_SHAPES]
    assert rig.baml.offered[0] == DATASET and resp.resolved_uri == DATASET
    shapes = [e for e in resp.excluded if e["gate"] == "request_shape"]
    assert {e["uri"] for e in shapes} == set(D_ROWS[row]) & rs.REQUEST_SHAPES
    assert {(e["disposal"], e["reason"]) for e in shapes} == {("removed", "input_shape_not_a_subject")}
    assert not [e for e in resp.excluded if e["gate"] != "request_shape" and rs.is_request_shape(e["uri"])]


@pytest.mark.asyncio
async def test_a_served_request_shape_is_not_kept_by_the_productive_option_gate(rig):
    """A leftover verb edge puts the request shape in the served set. It is removed anyway, because
    the rule runs before the gate counts what is served."""
    assert REQUEST in rig.served
    rig.pool = [REQUEST, DATASET]
    await rig.run("analyze the dataset silver.sales.orders_fact")
    assert rig.baml.offered == [DATASET]


@pytest.mark.asyncio
async def test_a_pool_of_a_request_shape_alone_abstains_as_a_dead_end_pool_does(rig):
    """The 28-routes row e2e-anchor-fuel-pump: recall gives mesh:KnowledgeQuery alone. The pool is
    then a pool of dead ends, so the admission rule's reason holds (no_compatible_verbs, which reaches
    the generalist), not an empty recall's (subject_unknown, which abstains without it)."""
    rig.pool = [MESH + "KnowledgeQuery"]
    rig.served = SERVED | {MESH + "KnowledgeQuery"}
    resp = await rig.run("my fuel pump is noisy")
    assert rig.baml.offered is None
    assert resp.resolved_uri == "UNKNOWN"
    assert resp.provenance["abstention_reason"] == "no_compatible_verbs"
    assert resp.excluded == [{"kind": "class", "uri": MESH + "KnowledgeQuery", "gate": "request_shape",
                              "disposal": "removed", "reason": "input_shape_not_a_subject"}]


@pytest.mark.asyncio
async def test_a_lookup_that_serves_request_shapes_alone_is_an_answer_not_a_cold_graph(rig):
    """Whether the served lookup answered is read before the request shapes are taken out of it. A
    lookup that names only request shapes answered: no class in scope is served, so the gate holds
    and the dataset is a dead end like any other. Read after the subtraction, the same lookup would
    look like a cold graph, the gate would stand down, and the dataset would be offered on no verb."""
    rig.served = frozenset({REQUEST})
    rig.pool = [REQUEST, DATASET]
    resp = await rig.run("analyze the dataset silver.sales.orders_fact")
    assert rig.baml.offered is None
    assert resp.resolved_uri == "UNKNOWN"
    assert resp.provenance["abstention_reason"] == "no_compatible_verbs"
    assert [e["uri"] for e in resp.excluded if e["gate"] == "request_shape"] == [REQUEST]


@pytest.mark.asyncio
async def test_the_rule_holds_when_the_served_lookup_gives_nothing(rig):
    """The productive-option gate stands down on an empty served set. The request shape still goes;
    the rest of the pool is kept, as the stand-down keeps it."""
    rig.served = frozenset()
    rig.pool = [REQUEST, DATASET, TABLE]
    resp = await rig.run("analyze the dataset silver.sales.orders_fact")
    assert rig.baml.offered == [DATASET, TABLE]
    assert [e["uri"] for e in resp.excluded if e["gate"] == "request_shape"] == [REQUEST]


@pytest.mark.asyncio
async def test_a_request_shape_declared_as_a_verbs_input_is_not_injected(rig):
    """When every recalled class is a dead end, the input-declared pool offers the top verb's input.
    analyzeWithCodeAgent declares mesh:AgentTask, a request shape, so nothing is injected and the
    model is never asked."""
    rig.pool = [IDP + "Dashboard"]
    rig.rows = [_verb("analyzeWithCodeAgent", AGENT_TASK, 0.93)]
    resp = await rig.run("analyze the dataset silver.sales.orders_fact")
    assert rig.baml.offered is None
    assert resp.resolved_uri == "UNKNOWN"
    assert resp.provenance["input_declared"]["request_shapes_dropped"] == 1


@pytest.mark.asyncio
async def test_control_a_real_declared_input_is_still_injected(rig):
    """The same path with a verb whose input is a kind of thing: the input is offered."""
    rig.pool = [IDP + "Dashboard"]
    rig.rows = [_verb("analyzeDataset", DATASET, 0.93)]
    await rig.run("analyze the dataset silver.sales.orders_fact")
    assert rig.baml.offered == [DATASET]
