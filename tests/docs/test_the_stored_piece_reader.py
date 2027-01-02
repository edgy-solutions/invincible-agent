"""The reader over what doc-tools' piece writer stores (`piece_graph.StoredPieceGraph`), on a store double.

THE ROWS ARE THE WRITER'S OWN. `tests/fixtures/piece_store/restore_cache.json` holds an invented
playbook and the node rows that doc-tools' extractor, stamp and `piece_writer.node_rows` made of it, at
the commit it names. So a property renamed there is a fixture to make again, and not a name guessed here.
The double joins them as the writer does, by `parent_id`, and answers the reader's own statements. It is
not Neo4j: no store and no network here.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re

import pytest
from iagent_mesh.interfaces import Initiator

from agent_fleet.utils import fixed_walks as fw
from agent_fleet.utils import piece_graph as pg
from agent_fleet.utils.fixed_walks import Gate, walk

FIXTURE = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "piece_store" / "restore_cache.json"
NODES = json.loads(FIXTURE.read_text(encoding="utf-8"))["nodes"]
DOC = NODES[0]["doc_id"]
TOP = f"{DOC}_restore-the-build-cache"
SEC = f"{TOP}__procedure"
PROC = f"{SEC}__procedure"
TERM = f"{TOP}__terms__term-001"
CHECK = f"{SEC}__check-it"
STEP, SUB = f"{PROC}__step-002", f"{PROC}__step-002-001"
W_TOP, W_PROC, W_SUB, W_STEP, W_LAST = (
    f"{TOP}__warning-001", *(f"{SEC}__warning-00{n}" for n in (1, 2, 3, 4)))
ANN = Initiator(subject="user:ann", kind="person")
STATEMENT = re.compile(
    r"MATCH \(a:Piece\)(?:(<?)-\[:PART_OF\]-(>?)\(b\))? WHERE a\.piece_id = \$id RETURN DISTINCT labels\((a|b)\) ")


class StoredPieces:
    """The writer's nodes and edges. `change` alters a node, `edges` replaces the edges it would make."""

    def __init__(self, change=None, extra=(), edges=None):
        self.nodes = [{"labels": ["Piece", "OPS"], **n, **(change or {}).get(n["piece_id"], {})}
                      for n in NODES] + [{"labels": ["Piece", "OPS"], **n} for n in extra]
        self.edges = edges if edges is not None else [
            (n["piece_id"], n["parent_id"]) for n in NODES if n["parent_id"] != DOC]
        self.asked = []

    def lost(self, doc_id):
        """What `STORED_LOST` asks: a piece of the document with no edge to a parent in it that it names,
        or a piece of no document or another that names a parent in this one."""
        pieces = [n for n in self.nodes if "Piece" in n["labels"]]
        here = {n["piece_id"] for n in pieces if n["doc_id"] == doc_id}
        return [{"lost": True} for n in pieces
                if (n["parent_id"] in here if n["doc_id"] != doc_id else
                    not (n["kind"] == "section" and n["parent_id"] == doc_id)
                    and not (n["parent_id"] in here and (n["piece_id"], n["parent_id"]) in self.edges))][:1]

    def page(self, page_iri, question):
        """What `STORED_PAGE` asks: the page's sections at the top, and its terms the question holds as text."""
        return [n for n in self.nodes if "Piece" in n["labels"] and n.get("page_iri") == page_iri and (
            (n["kind"] == "section" and n["parent_id"] == n["doc_id"])
            or (n["kind"] == "term" and n.get("attr_term") is not None and n["attr_term"].lower() in question))]

    def __call__(self, cypher, params):
        self.asked.append((cypher, params))
        if cypher == pg.STORED_PAGE:
            assert set(params) == {"id", "question"}
            return [{"labels": n["labels"], **{f: n.get(f) for f in pg._STORED_FIELDS}}
                    for n in reversed(self.page(params["id"], params["question"]))]
        if cypher == pg.STORED_LOST:
            assert set(params) == {"id"}
            return self.lost(params["id"])
        m = STATEMENT.match(cypher)
        assert m and set(params) == {"id"}, cypher
        here = params["id"]
        if m[3] == "a":
            ids = [here]
        else:
            assert bool(m[1]) != bool(m[2]), cypher  # one hop, one direction
            ids = [p for c, p in self.edges if c == here] if m[2] else [c for c, p in self.edges if p == here]
        return [{"labels": n["labels"], **{f: n.get(f) for f in pg._STORED_FIELDS}}
                for i in ids for n in self.nodes if n["piece_id"] == i]


def reader(**kw):
    return pg.StoredPieceGraph(read=StoredPieces(**kw), initiator=ANN)


def open_gate(**kw):
    return Gate(can_read=lambda s: True, **kw)


def ids(pieces):
    return [p.id for p in pieces]


PAGE = "https://docs.example.test/restore-cache"


def on_a_page(but=None):
    """The same document as a documentation page's: every piece names the page, but for those in `but`."""
    return {n["piece_id"]: {"page_iri": (but or {}).get(n["piece_id"], PAGE)} for n in NODES}


def text(new):
    return {"text": new, "text_sha256": hashlib.sha256(new.encode()).hexdigest()}


# ── the three aspects ──────────────────────────────────────────────────────────────────────────

def test_steps_come_in_file_order_with_every_warning_that_bears_on_them():
    r = walk("steps", [PROC], reader(), open_gate())
    views = {v.step.id: ids(v.warnings) for v in r.steps}
    assert [i for i in views if i.count("-00") == 1] == [f"{PROC}__step-00{n}" for n in (1, 2, 3)]
    assert views[f"{PROC}__step-001"] == [W_PROC, W_LAST]
    assert views[f"{PROC}__step-003"] == [W_STEP, W_PROC, W_LAST]
    assert {p.id: p.warning_type for p in r.pieces if p.kind == "warning"}.items() >= {
        W_PROC: "warning", W_LAST: "caution", W_STEP: "note"}.items()


def test_a_sections_own_warning_reaches_its_procedures_steps():
    nodes = {W_PROC: {"parent_id": SEC}}
    edges = [(c, SEC if c == W_PROC else p) for c, p in StoredPieces().edges]
    r = walk("steps", [PROC], reader(change=nodes, edges=edges), open_gate())
    assert all(W_PROC in ids(v.warnings) for v in r.steps)


def test_warnings_from_the_procedure_and_from_its_section():
    """What `walk` reaches. The sub-step's own warning may be there: the walk reaches sub-steps."""
    for entry in (PROC, SEC):
        found = set(ids(walk("warnings", [entry], reader(), open_gate()).pieces))
        assert {W_PROC, W_STEP, W_LAST} <= found <= {W_PROC, W_STEP, W_LAST, W_SUB}
    assert ids(walk("warnings", [TOP], reader(), open_gate()).pieces) == [W_TOP]


def test_contents_is_the_section_its_procedure_and_every_section_under_it():
    r = walk("contents", [SEC], reader(), open_gate())
    below = [(SEC, "Procedure"), (PROC, "Procedure"), (CHECK, "Check it"), (f"{CHECK}__procedure", "Check it")]
    assert [(p.id, p.title) for p in r.pieces] == below
    top = walk("contents", [TOP], reader(), open_gate())
    assert [(p.id, p.title) for p in top.pieces] == [
        (TOP, "Restore the build cache"), (f"{TOP}__terms", "Terms"), *below]
    assert all(p.text for p in top.pieces)


def test_nothing_under_a_rejected_section_is_served():
    r = walk("contents", [TOP], reader(change={SEC: {"review_status": "rejected"}}), open_gate())
    assert ids(r.pieces) == [TOP, f"{TOP}__terms"]


def test_meaning_is_the_terms_own_definition_and_reads_nothing_else():
    store = StoredPieces()
    r = walk("meaning", [TERM], pg.StoredPieceGraph(read=store, initiator=ANN), open_gate())
    assert [(p.id, p.title, p.text) for p in r.pieces] == [
        (TERM, "Warm copy", "Warm copy\nthe replica that is refreshed every hour.")]
    assert r.conflicts == () and len(store.asked) == 1


@pytest.mark.parametrize("path", [["Restore the build cache", "Check it"], ["Check it"], [], None], ids=str)
def test_a_section_whose_headings_are_not_under_its_parents_stops_the_walk(path):
    with pytest.raises(pg.PieceShapeError, match="headings"):
        walk("contents", [SEC], reader(change={CHECK: {"heading_path": path}}), open_gate())


def test_sections_stored_in_a_circle_stop_the_walk():
    edges = [*StoredPieces().edges, (TOP, CHECK)]
    with pytest.raises(pg.PieceShapeError, match="headings"):
        walk("contents", [TOP], reader(change={TOP: {"parent_id": CHECK}}, edges=edges), open_gate())


def test_a_section_at_the_top_is_under_nothing_and_any_other_must_have_its_edge():
    assert reader().into(TOP, fw.HAS_SECTION) == []
    assert ids(reader().into(CHECK, fw.HAS_SECTION)) == [SEC]
    lost = [e for e in StoredPieces().edges if e[0] != CHECK]
    with pytest.raises(pg.PieceShapeError, match="parent"):
        reader(edges=lost).into(CHECK, fw.HAS_SECTION)


def test_a_sub_step_is_reached_only_through_its_own_step():
    g = reader()
    assert ids(g.out(PROC, fw.CONTAINS_STEP)) == [f"{PROC}__step-00{n}" for n in (1, 2, 3)]
    assert ids(g.out(STEP, fw.CONTAINS_STEP)) == [SUB, f"{PROC}__step-002-002"]
    assert ids(g.into(SUB, fw.CONTAINS_STEP)) == [STEP]
    assert ids(g.into(SUB, fw.ATTACHES_TO)) == [W_SUB]
    assert ids(reader().into(SUB, fw.CONTAINS_STEP)) == [STEP]  # and with nothing read before


def test_each_relation_is_read_both_ways_and_only_between_its_kinds():
    g = reader()
    assert ids(g.out(SEC, fw.HAS_PROCEDURE)) == [PROC] and ids(g.into(PROC, fw.HAS_PROCEDURE)) == [SEC]
    assert ids(g.out(W_SUB, fw.ATTACHES_TO)) == [SUB] and ids(g.out(W_TOP, fw.ATTACHES_TO)) == [TOP]
    assert g.out(SEC, fw.CONTAINS_STEP) == g.out(STEP, fw.HAS_PROCEDURE) == g.into(W_TOP, fw.ATTACHES_TO) == []
    assert g.into(CHECK, fw.HAS_PROCEDURE) == g.into(W_TOP, fw.CONTAINS_STEP) == g.out(TERM, fw.ATTACHES_TO) == []
    assert g.out("nowhere", fw.CONTAINS_STEP) == []


# ── what the store does not hold ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("relation", sorted(set(fw.RELATIONS) - set(pg._PARTS)))
def test_a_relation_nothing_is_stored_for_is_not_an_empty_answer(relation):
    for ask in (reader().out, reader().into):
        with pytest.raises(pg.PieceReadFailed, match="holds nothing"):
            ask(f"{PROC}__step-001", relation)


def test_an_aspect_outside_the_stored_ones_cannot_be_walked():
    assert set(fw.ASPECTS) - pg.STORED_ASPECTS == {"tools", "difference"}
    with pytest.raises(pg.PieceReadFailed):
        walk("tools", [PROC], reader(), open_gate())


def test_the_relations_are_the_walks_and_an_unknown_one_is_refused():
    assert set(pg._PARTS) < set(fw.RELATIONS) and pg.STORED_ASPECTS < set(fw.ASPECTS)
    with pytest.raises(ValueError):
        reader().out(PROC, pg.PART_OF)


# ── access and review ──────────────────────────────────────────────────────────────────────────

def test_the_gate_is_asked_about_the_document_and_never_the_scope():
    asked = []
    assert walk("steps", [PROC], reader(), Gate(can_read=lambda s: asked.append(s) or True)).steps
    assert asked == [DOC]
    r = walk("steps", [PROC], reader(), Gate(can_read=lambda s: s in ("ops-internal", "example-playbooks")))
    assert r.pieces == r.steps == r.entries == ()


def test_a_page_is_asked_about_by_its_own_name_which_every_piece_of_it_carries():
    asked = []
    r = walk("steps", [PROC], reader(change=on_a_page()), Gate(can_read=lambda s: asked.append(s) or True))
    assert asked == [PAGE] and {p.source for p in r.pieces} == {PAGE}
    assert walk("steps", [PROC], reader(change=on_a_page()), Gate(can_read=lambda s: s == DOC)).pieces == ()


@pytest.mark.parametrize("one", [None, "", " ", "a b", "x" * 257, 7, f"{PAGE}-2"], ids=repr)
def test_a_page_with_a_piece_that_names_another_or_none_stops_the_walk(one):
    with pytest.raises(pg.PieceShapeError) as e:
        walk("steps", [PROC], reader(change=on_a_page({W_PROC: one})), open_gate())
    assert PAGE not in str(e.value)
    with pytest.raises(pg.PieceShapeError):  # and one that names a page in a document that is not one
        walk("steps", [PROC], reader(change={W_PROC: {"page_iri": PAGE}}), open_gate())


@pytest.mark.parametrize("name", ["", " ", "a b", "x" * 257, 7], ids=repr)
def test_a_page_whose_pieces_all_carry_the_same_bad_name_is_asked_about_by_no_name(name):
    """They agree, so only the check on the name itself stops it. It does not fall back to the `doc_id`."""
    asked = []
    change = {n["piece_id"]: {"page_iri": name} for n in NODES}
    with pytest.raises(pg.PieceShapeError, match="page"):
        walk("steps", [PROC], reader(change=change), Gate(can_read=lambda s: asked.append(s) or True))
    assert asked == []


@pytest.mark.parametrize("change, status", [
    ({}, "not_required"),
    ({"review_status": "rejected"}, "rejected"),
    ({"review_status": "approved", "review_required": True}, "approved"),
    ({"review_status": "unreviewed", "review_required": True}, "unreviewed"),
    ({"review_status": None}, None),
    ({"review_required": True}, None),
    ({"review_required": None}, None),
    ({"found_by": "model"}, None),
])
def test_the_stamped_status_is_kept_and_a_waiver_is_believed_only_of_a_fixed_rules_piece(change, status):
    assert reader(change={STEP: change}).get(STEP).review_status == status


def test_a_rejected_step_is_not_served_and_nothing_behind_it_is():
    r = walk("steps", [PROC], reader(change={STEP: {"review_status": "rejected"}}), open_gate())
    assert [i for i in ids(r.pieces) if i.startswith(STEP)] == [] and W_SUB not in ids(r.pieces)
    assert len(r.steps) == 2


# ── a read that cannot be trusted raises ───────────────────────────────────────────────────────

@pytest.mark.parametrize("change", [
    {W_PROC: {"kind": "hazard"}},
    {W_PROC: {"kind": None}},
    {W_PROC: {"labels": ["OPS"]}},
    {W_PROC: {"labels": ["CanonicalTool"]}},
    {W_PROC: {"first_line": None}},
    {W_PROC: {"text": "Step 2 is harmless."}},
    {W_PROC: {"text_sha256": None}},
    {W_PROC: {"parent_id": STEP}},
    {W_PROC: {"revision": "1" * 40}},
    {W_PROC: {"access_scope": "open"}},
    {STEP: {"access_scope": None}},
    {STEP: {"access_scope": " "}},
    {STEP: {"revision": None}},
    {STEP: {"parent_id": None}},
    {STEP: {"doc_id": None}},
    {STEP: {"doc_id": DOC[:-1]}},
    {STEP: {"doc_id": TOP}},
    {STEP: {"review_status": "Rejected"}},
    {STEP: {"review_status": "proposed"}},
    {SEC: {"kind": "term"}},
])
def test_a_broken_piece_stops_the_walk_and_is_not_named(change):
    with pytest.raises(pg.PieceShapeError) as e:
        walk("steps", [PROC], reader(change=change), open_gate())
    assert DOC not in str(e.value) and "__" not in str(e.value) and "harmless" not in str(e.value)


def test_a_procedure_that_lost_its_edge_to_its_section_stops_the_walk():
    """Else the section's warnings would be missing, and the steps would read as if it had none."""
    edges = [e for e in StoredPieces().edges if e != (PROC, SEC)]
    with pytest.raises(pg.PieceShapeError, match="parent"):
        walk("steps", [PROC], reader(edges=edges), open_gate())


@pytest.mark.parametrize("lost", StoredPieces().edges, ids=lambda e: e[0].removeprefix(DOC))
@pytest.mark.parametrize("aspect, entry", [("steps", PROC), ("warnings", SEC), ("contents", TOP)])
def test_any_part_that_lost_its_edge_stops_every_walk_of_its_document(lost, aspect, entry):
    """Seen from its parent it is not there. Without this the answer would leave it out and read as whole."""
    edges = [e for e in StoredPieces().edges if e != lost]
    with pytest.raises(pg.PieceLinkLost) as e:
        walk(aspect, [entry], reader(edges=edges), open_gate())
    assert DOC not in str(e.value)


@pytest.mark.parametrize("change", [
    {CHECK: {"parent_id": None}}, {CHECK: {"parent_id": f"{DOC}_gone"}}, {CHECK: {"parent_id": STEP}},
    {W_PROC: {"parent_id": DOC}}, {CHECK: {"labels": ["OPS"]}}], ids=str)
def test_a_part_whose_edge_is_not_to_the_parent_it_names_has_lost_it(change):
    with pytest.raises(pg.PieceLinkLost):
        walk("contents", [TOP], reader(change=change), open_gate())


def test_the_document_is_asked_once_and_before_anything_around_a_piece():
    store = StoredPieces()
    walk("contents", [TOP], pg.StoredPieceGraph(read=store, initiator=ANN), open_gate())
    asked = [c for c, _ in store.asked]
    assert asked[:2] == [pg.STORED_GET, pg.STORED_LOST] and asked.count(pg.STORED_LOST) == 1
    assert store.asked[1][1] == {"id": DOC}


@pytest.mark.parametrize("doc", ["other", None])
@pytest.mark.parametrize("edge", [True, False], ids=["edge kept", "edge lost"])
@pytest.mark.parametrize("part", [CHECK, W_PROC, STEP, SUB], ids=lambda i: i.removeprefix(DOC))
def test_a_part_that_says_it_is_of_another_document_or_of_none_is_lost(part, edge, doc):
    """With its edge gone too, nothing but the parent it names says that it belongs here."""
    edges = [e for e in StoredPieces().edges if edge or e[0] != part]
    for aspect, entry in (("contents", TOP), ("steps", PROC), ("warnings", SEC)):
        with pytest.raises(pg.PieceLinkLost):
            walk(aspect, [entry], reader(change={part: {"doc_id": doc}}, edges=edges), open_gate())


def test_a_part_whose_parent_is_another_documents_is_lost():
    other = {**next(n for n in NODES if n["piece_id"] == SEC), "doc_id": "other", "piece_id": "other_a"}
    edges = [e for e in StoredPieces().edges if e[0] != CHECK] + [(CHECK, "other_a")]
    graph = reader(change={CHECK: {"parent_id": "other_a"}}, extra=[{**other, "parent_id": "other"}], edges=edges)
    with pytest.raises(pg.PieceLinkLost):
        walk("contents", [TOP], graph, open_gate())


def test_another_documents_lost_part_does_not_stop_this_one():
    other = {**next(n for n in NODES if n["piece_id"] == CHECK),
             "doc_id": "other", "piece_id": "other_a", "parent_id": "other_gone"}
    assert walk("contents", [TOP], reader(extra=[other]), open_gate()).pieces


def test_two_pieces_under_one_id_are_refused():
    twin = {**next(n for n in NODES if n["piece_id"] == STEP), **text("Format another volume.")}
    with pytest.raises(pg.PieceShapeError, match="more than one"):
        reader(extra=[twin]).get(STEP)
    with pytest.raises(pg.PieceShapeError, match="more than one"):
        reader(extra=[twin]).out(PROC, fw.CONTAINS_STEP)


def test_a_document_replaced_part_way_through_is_not_mixed():
    store = StoredPieces()
    graph = pg.StoredPieceGraph(read=store, initiator=ANN)
    graph.get(PROC)
    for n in store.nodes:
        n["revision"] = "1" * 40
    with pytest.raises(pg.PieceShapeError, match="one ingest"):
        graph.out(PROC, fw.CONTAINS_STEP)
    with pytest.raises(pg.PieceShapeError, match="more than one"):
        graph.get(PROC)


def test_a_failed_read_is_not_an_empty_one_and_says_nothing_of_the_store():
    def down(cypher, params):
        raise ConnectionError(f"no route for {params['id']} at bolt://store")

    with pytest.raises(pg.PieceReadFailed) as e:
        pg.StoredPieceGraph(read=down, initiator=ANN).get(PROC)
    assert str(e.value) == "the piece store was not read: ConnectionError"


# ── the statements ─────────────────────────────────────────────────────────────────────────────

def test_every_statement_reads_one_hop_from_one_id_and_writes_nothing():
    for cypher in (pg.STORED_GET, pg.STORED_PARTS, pg.STORED_PARENT):
        assert "a.piece_id = $id" in cypher and "*" not in cypher
        assert not re.search(r"\b(CREATE|MERGE|SET|DELETE|REMOVE|CALL|LIMIT)\b", cypher)


def test_the_question_about_lost_parts_is_this_one():
    """Word for word, because the store here is a double that answers what it means, not what it says."""
    assert pg.STORED_LOST == (
        "MATCH (a:Piece) WHERE a.doc_id = $id "
        "AND NOT (coalesce(a.kind, '') = 'section' AND coalesce(a.parent_id, '') = a.doc_id) "
        "AND NOT EXISTS { MATCH (a)-[:PART_OF]->(b:Piece) "
        "WHERE b.piece_id = a.parent_id AND b.doc_id = $id } "
        "RETURN true AS lost LIMIT 1 "
        "UNION MATCH (b:Piece) WHERE b.doc_id = $id "
        "MATCH (a:Piece) WHERE a.parent_id = b.piece_id AND coalesce(a.doc_id, '') <> $id "
        "RETURN true AS lost LIMIT 1")


def test_every_field_it_reads_is_one_the_writer_writes():
    """`page_iri` is ruled and not written yet. When the fixture has it, this says so."""
    assert set(pg._STORED_FIELDS) - {k for n in NODES for k in n} == {"page_iri"}


def test_an_empty_id_asks_nothing_and_what_was_read_is_not_read_again():
    store = StoredPieces()
    graph = pg.StoredPieceGraph(read=store, initiator=ANN)
    assert graph.get("") is None and store.asked == []
    walk("steps", [PROC], graph, open_gate())
    asked = [(c, p["id"]) for c, p in store.asked]
    assert len(asked) == len(set(asked))


@pytest.mark.parametrize("kind", ["service", "delegate"])
def test_only_a_person_reads_pieces(kind):
    who = Initiator(subject="svc", kind=kind, **({"on_behalf_of": "user:ann"} if kind == "delegate" else {}))
    with pytest.raises(Exception, match="requires"):
        pg.StoredPieceGraph(read=StoredPieces(), initiator=who)


# ── where a question about a page may start ───────────────────────────────────────────────────

def test_a_page_gives_its_top_section_and_the_terms_the_question_holds_in_file_order():
    r = reader(change=on_a_page())
    assert ids(r.page(PAGE, "what is a WARM COPY?")) == [TOP, TERM]
    assert ids(r.page(PAGE, "what is this?")) == [TOP]
    assert {p.source for p in r.page(PAGE, "warm copy")} == {PAGE}
    assert r.page("https://docs.example.test/another", "warm copy") == []


def test_a_document_with_no_page_is_never_found_by_one():
    assert reader().page(PAGE, "warm copy") == [] == reader().page(DOC, "warm copy")


def _second(**more):
    top = next(n for n in NODES if n["piece_id"] == TOP)
    return {**top, "piece_id": "other_top", "parent_id": "other", "doc_id": "other", "page_iri": PAGE, **more}


@pytest.mark.parametrize("kw", [
    {"extra": [_second()]},                                                   # two documents, one page
    {"extra": [_second(piece_id=f"{DOC}_b", parent_id=DOC, doc_id=DOC, revision="older")]},
    {"extra": [_second(piece_id=TOP, parent_id=DOC, doc_id=DOC)]},            # one id twice
], ids=["two-documents", "two-ingests", "one-id-twice"])
def test_a_page_that_is_not_one_document_of_one_ingest_raises(kw):
    with pytest.raises(pg.PieceShapeError):
        reader(change=on_a_page(), **kw).page(PAGE, "warm copy")


def test_a_piece_of_another_page_is_not_taken_for_this_ones():
    rows = StoredPieces(change=on_a_page())
    r = pg.StoredPieceGraph(read=lambda c, p: rows(c, {**p, "id": PAGE}), initiator=ANN)
    with pytest.raises(pg.PieceShapeError, match="not of the page"):
        r.page("https://docs.example.test/another", "warm copy")


def test_the_page_statement_follows_no_edge_and_binds_what_it_is_given():
    """The store here is a double, so the words of the statement are held: they have been run on no Neo4j."""
    assert pg.STORED_PAGE.startswith(
        "MATCH (a:Piece) WHERE a.page_iri = $id AND ((a.kind = 'section' AND a.parent_id = a.doc_id) "
        "OR (a.kind = 'term' AND a.attr_term IS NOT NULL AND $question CONTAINS toLower(a.attr_term))) RETURN ")
    assert "]-" not in pg.STORED_PAGE
    store = StoredPieces(change=on_a_page())
    pg.StoredPieceGraph(read=store, initiator=ANN).page(PAGE, "Warm Copy' OR 1=1")
    assert store.asked == [(pg.STORED_PAGE, {"id": PAGE, "question": "warm copy' or 1=1"})]
