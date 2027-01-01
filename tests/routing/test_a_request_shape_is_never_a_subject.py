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

THE RULING (architect, 12-31). "A class with a working verb of its own stays offered. Only a class that
is purely a verb's input shape is removed." InstanceIdentifier, InstanceClass and AgentTask stay; on D-6
InstanceIdentifier is still offered. The six removed classes are sealed below against the code: no
verb registered in this repo takes one as input, and each kept class's verb is registered on it.
`tests/routing/test_substrate_invariants.py` is the cluster's counterpart for the live graph.

Drives the REAL `eo.resolve`. The doubles are the stores' answers and the model's reply; the model
double takes the FIRST class it is offered, and the request shape is listed first, so a pool that
still offers it resolves to it.
Run: uv run --frozen pytest tests/routing/test_a_request_shape_is_never_a_subject.py -v
"""
from __future__ import annotations

import json
import re
import subprocess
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
INSTANCE_CLASS = MESH + "InstanceClass"
KNOWLEDGE_QUERY = MESH + "KnowledgeQuery"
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

def test_the_closure_is_the_ontologys_closure_of_mesh_request():
    """A new class under mesh:Request in mesh_system.ttl, or one removed, fails here until the closure
    follows, and the next test then makes it land on one side of the ruling."""
    assert rs.REQUEST_CLOSURE == _closure()


def test_the_ruling_splits_the_closure_into_six_removed_and_three_kept():
    assert rs.REQUEST_SHAPES | set(rs.KEPT_WITH_A_VERB) == rs.REQUEST_CLOSURE
    assert not rs.REQUEST_SHAPES & set(rs.KEPT_WITH_A_VERB)
    assert set(rs.KEPT_WITH_A_VERB) == {AGENT_TASK, INSTANCE_CLASS, IDENTIFIER}
    assert sorted(u.rsplit("#", 1)[1] for u in rs.REQUEST_SHAPES) == [
        "CatalogAssetQuery", "CatalogScopeQuery", "DatasetAnalysisRequest", "GraphQuery",
        "KnowledgeQuery", "Request"]


def _tracked_python() -> dict[str, str]:
    out = subprocess.run(["git", "-C", str(_REPO), "ls-files", "*.py"], capture_output=True,
                         text=True, check=True, stdin=subprocess.DEVNULL).stdout.split()
    return {f: (_REPO / f).read_text(encoding="utf-8", errors="replace")
            for f in out if (_REPO / f).is_file()}


def _registers(text: str, verb: str, input_uri: str) -> bool:
    name = verb.rsplit("#", 1)[1]
    return re.search(rf'verb="mesh:{name}",(?:\n[^\n]*){{0,6}}?\n\s*input_uri="{re.escape(input_uri)}"',
                     text) is not None


def test_each_kept_class_is_the_input_of_its_own_working_verb():
    """What makes a class stay, read from the registrations: its verb declares it as input."""
    files = _tracked_python()
    for cls, verb in rs.KEPT_WITH_A_VERB.items():
        where = [f for f, text in files.items() if _registers(text, verb, cls)
                 and not f.startswith("tests/")]
        assert where, (cls, verb)


def test_no_verb_in_this_repo_takes_a_removed_class_as_input():
    """What makes a class go: it is purely an input shape, and no registration types a verb on it."""
    files = _tracked_python()
    for cls in rs.REQUEST_SHAPES:
        forms = (f'input_uri="{cls}"', f'input_uri="mesh:{cls.rsplit("#", 1)[1]}"')
        hits = [f for f, text in files.items() if not f.startswith("tests/")
                and any(form in text for form in forms)]
        assert not hits, (cls, hits)


def test_control_the_registration_reader_sees_a_registration_and_refuses_a_near_miss():
    text = 'register(\n    verb="mesh:analyzeDataset",\n    capability="x",\n    input_uri="%s",\n)' % DATASET
    assert _registers(text, MESH + "analyzeDataset", DATASET)
    assert not _registers(text, MESH + "analyzeDataset", TABLE)
    assert not _registers(text, MESH + "resolveInstance", DATASET)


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
    pool = [{"uri": u} for u in (REQUEST, DATASET, IDENTIFIER, KNOWLEDGE_QUERY, TABLE)]
    kept, excluded = rs.without_request_shapes(pool)
    assert [c["uri"] for c in kept] == [DATASET, IDENTIFIER, TABLE]
    assert excluded == [
        {"kind": "class", "uri": u, "gate": "request_shape", "disposal": "removed",
         "reason": "input_shape_not_a_subject"}
        for u in (REQUEST, KNOWLEDGE_QUERY)
    ]


def test_a_kept_class_is_not_a_request_shape():
    for cls in rs.KEPT_WITH_A_VERB:
        assert not rs.is_request_shape(cls)
    kept, excluded = rs.without_request_shapes([{"uri": u} for u in rs.KEPT_WITH_A_VERB])
    assert len(kept) == 3 and excluded == []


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
    if IDENTIFIER in D_ROWS[row]:
        assert IDENTIFIER in rig.baml.offered, "a class with a working verb of its own stays offered"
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
async def test_the_three_kept_classes_stay_offered(rig):
    """The ruling through the real /resolve: served, the three are offered and only the shape goes."""
    rig.pool = [REQUEST, AGENT_TASK, INSTANCE_CLASS, IDENTIFIER]
    rig.served = SERVED | {INSTANCE_CLASS}
    resp = await rig.run("which sites are there")
    assert rig.baml.offered == [AGENT_TASK, INSTANCE_CLASS, IDENTIFIER]
    assert [e["uri"] for e in resp.excluded if e["gate"] == "request_shape"] == [REQUEST]


@pytest.mark.asyncio
async def test_a_pool_of_a_request_shape_alone_abstains_as_a_dead_end_pool_does(rig):
    """The 28-routes row e2e-anchor-fuel-pump: recall gives mesh:KnowledgeQuery alone. The pool is
    then a pool of dead ends, so the admission rule's reason and record hold (no_compatible_verbs, and
    what was removed), not an empty recall's (no reason, and nothing recorded). Both reach the
    generalist in the supervisor; the reason and the record are what differ."""
    rig.pool = [KNOWLEDGE_QUERY]
    rig.served = SERVED | {KNOWLEDGE_QUERY}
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
async def test_an_empty_lookup_and_a_pool_of_shapes_alone_says_what_was_removed(rig):
    """rev-c (12-31): the lookup gives nothing and recall found only a request shape. Recall was not
    empty, so the reply names what the rule removed and records it, not "no classes found"."""
    rig.served = frozenset()
    rig.pool = [KNOWLEDGE_QUERY]
    resp = await rig.run("my fuel pump is noisy")
    assert rig.baml.offered is None
    assert resp.resolved_uri == "UNKNOWN"
    assert "KnowledgeQuery" in resp.reasoning and "No ontology classes found" not in resp.reasoning
    assert resp.excluded == [{"kind": "class", "uri": KNOWLEDGE_QUERY, "gate": "request_shape",
                              "disposal": "removed", "reason": "input_shape_not_a_subject"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("found", [None, DATASET], ids=["the-providers-find-nothing", "a-provider-answers"])
async def test_a_pool_of_shapes_alone_asks_the_instance_providers_first(rig, monkeypatch, found):
    """rev-c (#1035 at 4ded5041): a pool of one request shape plus a name in `entity_refs`. An empty
    pool is non-evidence, so the instance providers are asked about the name BEFORE the new reply is
    given. When they find nothing, the reply names what the rule removed. When one answers, its
    subject stands and the reply is never given."""
    seen: list = []

    async def _resolve_instance(identifier, **kw):
        seen.append(identifier)
        return found, {}
    monkeypatch.setattr(rig.eo, "_resolve_instance", _resolve_instance)
    rig.served = frozenset()
    rig.pool = [KNOWLEDGE_QUERY]
    resp = await rig.eo.resolve(rig.eo.ResolveRequest(
        query="my fuel pump is noisy", domain="DATA_ENGINEERING", domains=["DATA_ENGINEERING"],
        user_email="bob@example.com", entity_refs=["pump 7"]))
    assert seen == ["pump 7"]
    assert rig.baml.offered is None
    if found is None:
        assert resp.resolved_uri == "UNKNOWN"
        assert resp.reasoning == rs.request_shapes_only_msg(resp.excluded)
        assert [e["uri"] for e in resp.excluded] == [KNOWLEDGE_QUERY]
    else:
        assert resp.resolved_uri == DATASET
        assert "KnowledgeQuery" not in resp.reasoning


@pytest.mark.asyncio
@pytest.mark.parametrize("readable", [False, True])
async def test_the_reply_names_the_shape_and_never_a_class_the_caller_may_not_read(rig, monkeypatch, readable):
    """saf (12-31): a pool of one request shape and one class the caller may not read. The reply names
    the shape, and neither names nor counts the other. The readable arm is the control: the same class,
    readable, is offered, so it was the access gate that took it out."""
    secret = IDP + "Dashboard"
    monkeypatch.setattr(rig.eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(rig.eo, "_can_view_class", lambda email, uri: readable or uri != secret)
    rig.served = frozenset()
    rig.pool = [REQUEST, secret]
    resp = await rig.run("analyze the dataset silver.sales.orders_fact")
    if readable:
        assert rig.baml.offered == [secret]
        return
    assert rig.baml.offered is None and resp.resolved_uri == "UNKNOWN"
    assert "DatasetAnalysisRequest" in resp.reasoning
    assert "Dashboard" not in resp.reasoning and secret not in resp.reasoning
    assert not re.search(r"\d", resp.reasoning), resp.reasoning
    assert [e["uri"] for e in resp.excluded] == [REQUEST]


@pytest.mark.asyncio
async def test_a_request_shape_declared_as_a_verbs_input_is_not_injected(rig):
    """When every recalled class is a dead end, the input-declared pool offers the top verb's input.
    A leftover edge declares mesh:DatasetAnalysisRequest, a request shape, as analyzeDataset's input,
    so nothing is injected and the model is never asked."""
    rig.pool = [IDP + "Dashboard"]
    rig.rows = [_verb("analyzeDataset", REQUEST, 0.93)]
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


@pytest.mark.asyncio
async def test_a_kept_class_declared_as_a_verbs_input_is_injected(rig):
    """The ruling on the same path: analyzeWithCodeAgent declares mesh:AgentTask, which a working verb
    takes, so it is offered as any declared input is."""
    rig.pool = [IDP + "Dashboard"]
    rig.rows = [_verb("analyzeWithCodeAgent", AGENT_TASK, 0.93)]
    await rig.run("analyze the dataset silver.sales.orders_fact")
    assert rig.baml.offered == [AGENT_TASK]
