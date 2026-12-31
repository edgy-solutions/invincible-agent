"""The Neo4j reader behind the fixed walks (page B §5, step 3), over a store double.

The double holds nodes and edges AS doc-tools WOULD STORE THEM and answers the reader's own
statements: it reads the edge type, the direction and the depth out of the Cypher. So a wrong edge
name or a flipped arrow changes what these tests see. It is not Neo4j; no store and no network here.

The document is the worked example of `doc-tools/docs/contracts/playbook-structure.md` §8, with one
sub-step added.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pytest
from iagent_mesh.interfaces import Initiator

from agent_fleet.utils import fixed_walks as fw
from agent_fleet.utils import piece_graph as pg
from agent_fleet.utils.fixed_walks import Gate, walk

ANN = Initiator(subject="user:ann", kind="person")
DOC = "example-playbooks/ops/restore-cache.md"
SEC = f"{DOC}_procedure-heading"  # `<doc_id>_<slug>`, as doc-tools writes a section's id
PROC = f"{SEC}__procedure"
STATEMENT = re.compile(r"MATCH \(a\)(<?)-\[:(\w+)\]-(>?)\(b\) WHERE a\.id = \$id AND ")


def row(id, kind, line, text="", *, doc=DOC, by="structure", labels=("Piece",), **attrs):
    return {"labels": list(labels), "id": id, "kind": kind, "doc_id": doc, "text": text,
            "first_line": line, "found_by": by, "review_required": by != "structure",
            "source": "example-playbooks", **attrs}


def canonical(id, name, label="CanonicalConcept"):
    return {"labels": [label], "id": id, "name": name}


OTHER = "example-manual"
NODES = [
    row(f"{DOC}_terms", "section", 5, "## Terms", heading_path=["Restore the build cache", "Terms"]),
    row(f"{DOC}_terms__term-001", "term", 7, "Warm copy\nthe replica", attr_term="Warm copy"),
    row(SEC, "section", 9, "## Procedure", heading_path=["Restore the build cache", "Procedure"]),
    row(PROC, "procedure", 9, "## Procedure", heading_path=["Restore the build cache", "Procedure"]),
    row(f"{SEC}__warning-001", "warning", 11, "Step 2 erases the volume.", attr_type="warning"),
    row(f"{PROC}__step-001", "step", 14, "Pause the build queue with `queuectl pause`."),
    row(f"{PROC}__step-002", "step", 15, "Format the cache volume."),
    row(f"{PROC}__step-002-001", "step", 16, "Unmount it first."),
    row(f"{SEC}__warning-002", "warning", 17, "Unmounting drops the lock.", attr_type="caution"),
    row(f"{PROC}__step-003", "step", 18, "Copy the warm copy back with `cachesync restore`."),
    row(f"{PROC}__step-001__tool-001", "tool_mention", 14, "queuectl", by="model"),
    row(f"{SEC}__chunk-3", "chunk", 9),
    row(f"{OTHER}_terms__term-001", "term", 40, "Warm copy\nanother", doc=OTHER, attr_term="Warm copy"),
    canonical("canon-warm-copy", "warm copy"),
    canonical("canon-queuectl", "queuectl", "CanonicalTool"),
    {"labels": ["Concept", "Training"], "id": "course-1__concept", "name": "warm copy"},
]
EDGES = [
    (SEC, "REQUIRES_PROCEDURE", PROC),
    (PROC, "CONTAINS_STEP", f"{PROC}__step-003"),
    (PROC, "CONTAINS_STEP", f"{PROC}__step-001"),
    (PROC, "CONTAINS_STEP", f"{PROC}__step-002"),
    (f"{PROC}__step-002", "CONTAINS_STEP", f"{PROC}__step-002-001"),
    (f"{SEC}__warning-001", "ATTACHES_TO", PROC),
    (f"{SEC}__warning-002", "ATTACHES_TO", f"{PROC}__step-002-001"),
    (f"{PROC}__step-001", "REQUIRES_TOOL", f"{PROC}__step-001__tool-001"),
    (f"{PROC}__step-001__tool-001", "ALIGNS_TO", "canon-queuectl"),
    (SEC, "HAS_CHUNK", f"{SEC}__chunk-3"),
    (f"{DOC}_terms__term-001", "ALIGNS_TO", "canon-warm-copy"),
    (f"{OTHER}_terms__term-001", "ALIGNS_TO", "canon-warm-copy"),
    ("course-1__concept", "ALIGNS_TO", "canon-warm-copy"),
    (f"{OTHER}_terms__term-001", "CONFLICTS_WITH", f"{DOC}_terms__term-001"),
]


class Store:
    def __init__(self, nodes=NODES, edges=EDGES, change=None, extra=()):
        self.nodes = [{**n, **(change or {}).get(n["id"], {})} for n in nodes] + list(extra)
        self.edges = list(edges)
        self.asked = []

    def __call__(self, cypher, params):
        self.asked.append((cypher, params))
        assert set(params) == {"id"}
        anchor = [n for n in self.nodes if n["id"] == params["id"]
                  and set(n["labels"]) & {"Piece", "CanonicalConcept", "CanonicalTool"}]
        if cypher.startswith("MATCH (a) WHERE a.id = $id AND "):
            return self._rows(anchor)
        m = STATEMENT.match(cypher)
        assert m and bool(m[1]) != bool(m[3]), cypher  # one hop, one direction
        at = [n["id"] for n in anchor[:1]]
        reached = dict.fromkeys((d if m[3] else s) for s, t, d in self.edges
                                if t == m[2] and (s if m[3] else d) in at)
        return self._rows([n for i in reached for n in self.nodes if n["id"] == i])

    @staticmethod
    def _rows(nodes):
        return [{"labels": n["labels"], **{f: n.get(f) for f in pg._FIELDS}} for n in nodes]


def reader(**kw):
    return pg.Neo4jPieceGraph(read=Store(**kw), initiator=ANN)


def open_gate(**kw):
    return Gate(can_read=lambda s: True, **kw)


def tails(pieces):
    return [p.id.rsplit("__", 1)[-1] for p in pieces]


# ── through the walks ──────────────────────────────────────────────────────────────────────────

def test_steps_come_in_file_order_with_their_warnings():
    r = walk("steps", [PROC], reader(), open_gate())
    # `walk` asks for a procedure's steps only. It does not yet ask each step for its sub-steps.
    assert [t for t in tails(v.step for v in r.steps) if t.count("-") == 1] == [
        "step-001", "step-002", "step-003"]
    by = {v.step.id.rsplit("__", 1)[-1]: tails(v.warnings) for v in r.steps}
    assert by["step-003"] == ["warning-001"]


def test_a_sub_step_is_reached_only_through_its_own_step():
    """One hop each way. Reached past its step, a sub-step would be served when the step is withheld."""
    g = reader()
    assert sorted(tails(g.out(PROC, "contains_step"))) == ["step-001", "step-002", "step-003"]
    assert tails(g.out(f"{PROC}__step-002", "contains_step")) == ["step-002-001"]
    assert tails(g.into(f"{PROC}__step-002-001", "contains_step")) == ["step-002"]
    assert tails(g.into(f"{PROC}__step-002-001", "attaches_to")) == ["warning-002"]


@pytest.mark.parametrize("change", [
    {"doc_id": PROC}, {"doc_id": None}, {"review_status": "rejected"},
], ids=["a document she may not read", "no document", "rejected"])
def test_nothing_behind_a_withheld_step_is_served(change):
    """saf's ruling on this reader (2026-12-24). The sub-step's own document would allow it."""
    gate = Gate(can_read=lambda s: s == DOC)
    r = walk("steps", [PROC], reader(change={f"{PROC}__step-002": change}), gate)
    assert tails(v.step for v in r.steps) == ["step-001", "step-003"]


@pytest.mark.parametrize("relation", sorted(pg.EDGES))
def test_no_statement_follows_a_chain(relation):
    assert "*" not in pg.neighbours_cypher(relation, into=False) + pg.neighbours_cypher(relation, into=True)


def test_tools_are_the_steps_mentions():
    r = walk("tools", [PROC], reader(), open_gate())
    assert {tails([v.step])[0]: tails(v.tools) for v in r.steps if v.tools} == {"step-001": ["tool-001"]}


@pytest.mark.parametrize("entry", [PROC, SEC])
def test_warnings_from_the_procedure_and_from_the_section(entry):
    r = walk("warnings", [entry], reader(), open_gate())
    assert "warning-001" in tails(r.pieces)
    assert {p.warning_type for p in r.pieces if p.id.endswith("-001")} == {"warning"}


def test_contents_from_a_chunk_reads_the_edge_the_store_keeps_the_other_way():
    r = walk("contents", [f"{SEC}__chunk-3"], reader(), open_gate())
    assert [p.kind for p in r.pieces] == ["section", "procedure"]


def test_meaning_finds_the_other_documents_term_and_skips_a_course_concept():
    r = walk("meaning", [f"{DOC}_terms__term-001"], reader(), open_gate())
    assert {p.source for p in r.pieces} == {DOC, OTHER}
    assert {p.title for p in r.pieces} == {"Warm copy"}
    assert len(r.conflicts) == 1


def test_the_gate_is_asked_about_the_document_not_the_repository():
    asked = []
    walk("meaning", [f"{DOC}_terms__term-001"], reader(),
         Gate(can_read=lambda s: asked.append(s) or True))
    assert set(asked) == {DOC, OTHER}


def test_a_withheld_document_gives_no_piece_and_counts_once():
    r = walk("meaning", [f"{DOC}_terms__term-001"], reader(), Gate(can_read=lambda s: s == DOC))
    assert {p.source for p in r.pieces} == {DOC}
    assert r.notice.withheld_sources == 1 and r.notice.value_contested


def test_a_piece_with_no_document_is_withheld():
    r = walk("steps", [PROC], reader(change={f"{PROC}__step-002": {"doc_id": None}}), open_gate())
    assert "step-002" not in tails(v.step for v in r.steps)


def test_only_what_a_model_found_is_marked_unreviewed():
    r = walk("tools", [PROC], reader(), open_gate())
    assert {i.rsplit("__", 1)[-1]: m for i, m in r.marks.items()} == {"tool-001": ("unreviewed",)}


def test_a_stamped_rejection_is_not_served():
    r = walk("tools", [PROC], reader(change={
        f"{PROC}__step-001__tool-001": {"review_status": "rejected"}}), open_gate())
    assert all(not v.tools for v in r.steps)


# ── entries ────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entry", ["", "nowhere", "canon-warm-copy", "canon-queuectl",
                                   "course-1__concept"])
def test_an_id_that_is_not_a_piece_is_an_unknown_entry(entry):
    assert reader().get(entry) is None
    with pytest.raises(ValueError, match="unknown entry"):
        walk("meaning", [entry], reader(), open_gate())


def test_an_empty_id_asks_the_store_nothing():
    store = Store()
    assert pg.Neo4jPieceGraph(read=store, initiator=ANN).get("") is None
    assert store.asked == []


# ── a read that cannot be trusted raises ───────────────────────────────────────────────────────

STEP = f"{PROC}__step-002"
WARN = f"{SEC}__warning-001"


def test_a_failed_read_is_not_an_empty_one_and_says_nothing_of_the_store():
    def down(cypher, params):
        raise ConnectionError(f"no route for {params['id']} at bolt://store")

    graph = pg.Neo4jPieceGraph(read=down, initiator=ANN)
    for call in (lambda: graph.get(PROC), lambda: graph.into(PROC, fw.ATTACHES_TO)):
        with pytest.raises(pg.PieceReadFailed) as e:
            call()
        assert str(e.value) == "the piece store was not read: ConnectionError"
        assert e.value.__cause__ is None and e.value.__suppress_context__


@pytest.mark.parametrize("change", [
    {WARN: {"kind": "hazard"}},
    {WARN: {"kind": None}},
    {WARN: {"labels": ["Hazard"]}},
    {WARN: {"labels": ["Piece", "CanonicalTool"]}},
    {WARN: {"first_line": None}},
    {WARN: {"doc_id": "another-document"}},
    {WARN: {"doc_id": DOC[:-1]}},  # the id starts with it, and it is another document
    {STEP: {"first_line": None}},
    {STEP: {"review_status": "Rejected"}},
    {STEP: {"labels": ["MaintenanceStep"]}},
])
def test_a_broken_piece_stops_the_walk_and_is_not_named(change):
    with pytest.raises(pg.PieceShapeError) as e:
        walk("steps", [PROC], reader(change=change), open_gate())
    assert DOC not in str(e.value) and "__" not in str(e.value)


def test_a_piece_is_its_own_documents_and_not_a_shorter_named_ones():
    theirs = row("example-manual-2_terms__term-001", "term", 3, "Warm copy", doc="example-manual-2")
    assert reader(extra=[theirs]).get(theirs["id"]).source == "example-manual-2"
    with pytest.raises(pg.PieceShapeError, match="document's id"):
        reader(extra=[{**theirs, "doc_id": "example-manual"}]).get(theirs["id"])


def test_a_stranger_is_passed_over_only_when_reading_into_a_canonical_node():
    """A course's concept shares the canonical node. A mention that aligns to one is a broken graph."""
    mention = f"{DOC}_terms__term-001"
    assert [p.source for p in reader().into("canon-warm-copy", fw.ALIGNS_TO)] == [DOC, OTHER]
    graph = reader(edges=[*EDGES, (mention, "ALIGNS_TO", "course-1__concept")])
    with pytest.raises(pg.PieceShapeError, match="not a piece"):
        graph.out(mention, fw.ALIGNS_TO)


@pytest.mark.parametrize("change", [{"id": None}, {"kind": "hazard"}, {"kind": None}])
def test_a_broken_mention_is_not_passed_over_as_a_stranger(change):
    with pytest.raises(pg.PieceShapeError):
        pg._piece({"labels": ["Piece"], "id": f"{OTHER}_terms__term-001", "kind": "term",
                   "doc_id": OTHER, "first_line": 40, **change})


def test_a_canonical_node_needs_an_id():
    with pytest.raises(pg.PieceShapeError, match="no id"):
        pg._piece({"labels": ["CanonicalConcept"], "id": None, "name": "warm copy"})


def test_a_sections_title_is_its_own_heading():
    """The last of its path. The first is the document's title, the same for every section."""
    assert reader().get(SEC).title == "Procedure"


def test_two_pieces_under_one_id_are_refused():
    twin = row(STEP, "step", 15, "Format another volume.")
    with pytest.raises(pg.PieceShapeError, match="more than one"):
        reader(extra=[twin]).out(PROC, fw.CONTAINS_STEP)
    with pytest.raises(pg.PieceShapeError, match="more than one"):
        reader(extra=[twin]).get(STEP)


def test_an_unknown_warning_type_is_shown_as_untyped():
    [w] = reader(change={WARN: {"attr_type": "danger"}}).into(PROC, fw.ATTACHES_TO)
    assert w.warning_type == "untyped"


@pytest.mark.parametrize("change, status", [
    ({}, "not_required"),
    ({"found_by": "model"}, None),
    ({"found_by": None}, None),
    ({"review_required": None}, None),
    ({"review_required": True}, None),
    ({"review_status": "approved"}, "approved"),
])
def test_review_is_waived_only_when_the_row_says_both(change, status):
    assert reader(change={STEP: change}).get(STEP).review_status == status


@pytest.mark.parametrize("kind", ["service", "delegate"])
def test_only_a_person_reads_pieces(kind):
    who = Initiator(subject="svc", kind=kind, **({"on_behalf_of": "user:ann"} if kind == "delegate" else {}))
    store = Store()
    with pytest.raises(Exception, match="requires"):
        pg.Neo4jPieceGraph(read=store, initiator=who)
    assert store.asked == []


# ── the statements ─────────────────────────────────────────────────────────────────────────────

def test_every_relation_of_the_walks_has_an_edge_and_no_other():
    assert set(pg.EDGES) == set(fw.RELATIONS)
    assert set(pg._KINDS.values()) | set(pg.CANONICAL_LABELS.values()) == set(fw.KINDS)
    with pytest.raises(ValueError):
        reader().out(PROC, "REQUIRES_PROCEDURE")


def test_the_id_is_a_parameter_and_every_statement_only_reads():
    texts = [pg.get_cypher(), *(pg.neighbours_cypher(r, into=i) for r in fw.RELATIONS for i in (0, 1))]
    for text in texts:
        assert "a.id = $id" in text
        assert not re.search(r"\b(CREATE|MERGE|SET|DELETE|REMOVE|CALL|LIMIT)\b", text)


def test_the_proposed_names_are_the_ones_the_module_uses():
    used = {e.type for e in pg.EDGES.values()} | {pg.PIECE_LABEL, *pg.CANONICAL_LABELS}
    assert pg.PROPOSED < used


def test_only_engine_es_gated_walk_builds_the_reader():
    """It reads ungated pieces. A second caller is a second gate to check: see manual_walks.py."""
    root = pathlib.Path(pg.__file__).resolve().parents[2]
    users = []
    for top in ("agent_fleet", "src"):
        for path in (root / top).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "piece_graph" not in text or path == pathlib.Path(pg.__file__).resolve():
                continue
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.Import, ast.ImportFrom)) and "piece_graph" in ast.dump(node):
                    users.append(path.relative_to(root).as_posix())
    # `module_graph.py` takes the names of the two errors and of `not_required`, and builds no reader:
    # `test_the_data_module_reader.py` checks that, and who builds that one.
    assert set(users) == {"agent_fleet/neo4j_expert/manual_walks.py", "agent_fleet/utils/module_graph.py"}
