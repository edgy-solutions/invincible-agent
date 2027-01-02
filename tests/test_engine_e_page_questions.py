"""A person's question about a documentation page, answered from the page's stored pieces. Off by default.

The real `/query_graph`, route, walk, reader and `_can_read_document`. The store holds the rows doc-tools'
piece writer makes, each naming its page; it, Topaz, the titles, the search and the model are doubles. Not
Neo4j: `STORED_PAGE` has not been run on one.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/test_engine_e_page_questions.py -q
"""
from __future__ import annotations

import pytest

from agent_fleet.utils import piece_graph as pg
from tests.docs.test_the_stored_piece_reader import DOC, NODES, PAGE, TERM, TOP, StoredPieces, on_a_page
from tests.docs.test_the_walk_answer import presentation, shown  # noqa: F401  (`presentation` is a fixture)
from tests.test_engine_e_manual_question import desk  # noqa: F401  (a fixture)
from tests.test_engine_e_manual_routing import PERSON, VERB, filled, routed  # noqa: F401  (`routed` is a fixture)
from tests.test_engine_e_manual_walks import ANN, engine, mw  # noqa: F401  (`engine` is a fixture)

import agent_fleet.neo4j_expert.manual_routing as mr  # noqa: E402

EXPLAIN = "mesh:explain"
ABOUT = {"resolved_subject_uri": mr.PAGE_CLASS, "resolved_instance_id": PAGE}
ELSEWHERE = "https://docs.example.test/another"


@pytest.fixture
def page(routed, monkeypatch):  # noqa: F811
    """`explain(question)` posts an explain question about PAGE. Every switch is on; she may read the page."""
    monkeypatch.setattr(mw, "PIECE_STORE_WALKS_ENABLED", True)
    routed.store, routed.topaz.may = StoredPieces(change=on_a_page()), {PAGE}
    routed.explain = lambda question="Explain this page", **body: routed.send(
        question, **{"routed_verb_iri": EXPLAIN, **ABOUT, **body})
    return routed


def manual(r):
    assert r.status_code == 200, r.text
    return r.json()["manual"]


def reads(s):
    return [c for c, _ in s.store.asked]


# ── the answer ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("question, leg, aspect, entry", [
    ("Explain this page", "explain", "contents", TOP),
    ("Describe the restore page", "explain", "contents", TOP),
    ("What is in this page?", "rule", "contents", TOP),
    ("What is the meaning of warm copy?", "rule", "meaning", TERM),
])
def test_it_is_the_walks_own_answer_and_no_model_is_asked(page, question, leg, aspect, entry):
    r = page.explain(question)
    assert manual(r) == {"outcome": "answered", "aspect_leg": leg, "ask": None}
    walk = page.ask(aspect, entry).json()["answer"]
    assert {k: r.json()[k] for k in ("summary", "sources", "notice")} == {
        "summary": walk["summary"], "sources": walk["sources"] or [], "notice": walk["notice"]}
    assert all(n in shown(r.json()["summary"]) for n in mw.PIECE_NOTES[aspect])
    assert page.model.asked == page.forwarded == page.searched == page.titles.asked == []


@pytest.mark.parametrize("question", ["What is a warm copy?", "Explain the Warm Copy", "What does warm copy mean?"])
def test_a_term_the_page_defines_fits_too_so_she_is_asked_which(page, question):
    r = page.explain(question)
    asked = manual(r)
    assert (asked["outcome"], asked["aspect_leg"], asked["ask"]["slot"]) == ("choose", "explain", "subject")
    assert [o["value"] for o in asked["ask"]["options"]] == [TERM, TOP]
    assert page.model.asked == page.searched == []


def test_part_of_a_word_is_not_the_term(page):
    assert manual(page.explain("Explain the lukewarm copying"))["outcome"] == "answered"  # the page alone
    assert manual(page.explain("What is the meaning of lukewarm copy?"))["outcome"] != "answered"


@pytest.mark.parametrize("question", ["What are the steps?", "What warnings are there?", "What tools?"])
def test_what_is_held_off_over_a_page_is_neither_answered_nor_offered(page, question):
    asked = manual(page.explain(question))
    assert (asked["outcome"], asked["aspect_leg"], asked["ask"]) == ("nothing", "rule", None)


def test_a_question_with_neither_a_cue_nor_an_explain_wording_asks_the_slot_filler_as_before(page):
    page.model.reply = filled('{"aspect": "contents"}')
    assert manual(page.explain("Restore page?"))["aspect_leg"] == "model"
    assert len(page.model.asked) == 1


def test_the_manuals_verb_about_a_page_is_answered_from_the_page_too(page):
    assert manual(page.explain(routed_verb_iri=VERB))["outcome"] == "answered"
    assert page.titles.asked == []


def test_more_places_to_start_than_the_route_takes_is_none(page):
    top = next(n for n in NODES if n["piece_id"] == TOP)
    extra = [{**top, "piece_id": f"{DOC}_more-{i}", "page_iri": PAGE} for i in range(mr._MOST)]
    page.store = StoredPieces(change=on_a_page(), extra=extra[1:])
    assert len(manual(page.explain())["ask"]["options"]) == mr._MOST
    page.store = StoredPieces(change=on_a_page(), extra=extra)
    assert manual(page.explain())["outcome"] == "nothing"


# ── the gate is the page's own name ───────────────────────────────────────────────────────────

def test_only_the_page_is_asked_about_and_only_its_readers_are_answered(page):
    assert manual(page.explain())["outcome"] == "answered"
    assert {(a["subject_id"], a["object_id"], a["relation"]) for a in page.topaz.asked} == {(ANN, PAGE, "can_read")}


def test_withheld_absent_and_broken_read_the_same_and_cost_the_same(page):
    def seen(r):
        cost = (len(page.store.asked), len(page.topaz.asked), len(page.searched))
        page.topaz.asked.clear(), page.searched.clear()
        return r.status_code, r.json(), cost

    page.topaz.may = {DOC}  # a grant on the document's id opens no page
    withheld = seen(page.explain("What is a warm copy?"))
    assert withheld[1]["manual"]["outcome"] == "nothing" and withheld[2] == (1, 1, 1)
    page.store, page.topaz.may = StoredPieces(change=on_a_page()), {PAGE}
    assert seen(page.explain("What is a warm copy?", user_email="bob@example.test")) == withheld
    for store, may in [
        (StoredPieces(), {PAGE, DOC}),                                            # no piece names a page
        (StoredPieces(change=on_a_page({TOP: ELSEWHERE, TERM: ELSEWHERE})), {PAGE, ELSEWHERE}),
        (StoredPieces(change={**on_a_page(), TOP: {"page_iri": PAGE, "text": "changed"}}), {PAGE}),
        (StoredPieces(change=on_a_page(), extra=[{**NODES[0], "piece_id": "other_a", "doc_id": "other",
                                                  "parent_id": "other", "page_iri": PAGE}]), {PAGE}),
    ]:
        page.store, page.topaz.may = store, may
        assert seen(page.explain("What is a warm copy?")) == withheld


def test_the_name_asked_about_is_the_one_on_the_pieces_and_not_the_one_in_the_request(page, monkeypatch):
    """The reader lets by only pieces of the page looked for, so the two differ here by a stubbed reader alone."""
    stored = mw.Piece(id=TOP, kind="section", title="T", text="t", source="https://docs.example.test/stored")
    monkeypatch.setattr(mw.StoredPieceGraph, "page", lambda *_a: [stored])
    with mw.Reading(ANN, mw._Times()) as reading:
        assert reading.page(PAGE, "") == []
    assert {a["object_id"] for a in page.topaz.asked} == {stored.source}


def test_with_the_pieces_switched_off_the_reader_looks_for_no_page(page, monkeypatch):
    monkeypatch.setattr(mw, "PIECE_STORE_WALKS_ENABLED", False)
    with mw.Reading(ANN, mw._Times()) as reading:
        assert reading.page(PAGE, "warm copy") == []
    assert page.store.asked == page.topaz.asked == []


@pytest.mark.parametrize("store", [StoredPieces(), StoredPieces(change={**on_a_page(), TOP: {
    "page_iri": PAGE, "text": "changed"}})], ids=["absent", "broken"])
def test_with_nothing_found_a_fixed_name_is_asked_about_and_a_yes_to_it_serves_nothing(page, store):
    page.store, page.topaz.may = store, {pg.NO_PAGE, PAGE}
    assert manual(page.explain())["outcome"] == "nothing"
    assert [a["object_id"] for a in page.topaz.asked] == [pg.NO_PAGE]


def test_the_fixed_name_is_no_pages_name(page):
    """A stored page that claims it is a broken one, so a grant on it opens nothing."""
    page.store = StoredPieces(change=on_a_page({n["piece_id"]: pg.NO_PAGE for n in NODES}))
    page.topaz.may = {pg.NO_PAGE}
    assert manual(page.explain(resolved_instance_id=pg.NO_PAGE))["outcome"] == "nothing"
    assert mw.DOCUMENT_NAME.fullmatch(pg.NO_PAGE)  # or the authorizer would answer with an error, not a no


def test_the_log_does_not_say_which_page(page, capsys):
    page.explain("What is a warm copy?")
    page.topaz.may = set()
    page.explain("What is a warm copy?")
    out = capsys.readouterr().out
    assert "[Engine E MANUAL ROUTE] leg=explain aspects=2 subjects=2" in out
    assert "leg=explain aspects=2 subjects=0" in out
    assert PAGE not in out and DOC not in out and ANN not in out and "warm copy" not in out.lower()


@pytest.mark.parametrize("name", ["two words", "x" * 257])
def test_a_name_that_cannot_be_asked_about_is_asked_of_nobody(page, name):
    assert manual(page.explain(resolved_instance_id=name))["outcome"] == "nothing"
    assert page.store.asked == page.topaz.asked == []


@pytest.mark.parametrize("there", [True, False])
def test_an_authorizer_that_does_not_answer_is_a_503_whether_the_page_is_there_or_not(page, there):
    page.topaz.out = "unreachable"
    r = page.explain(resolved_instance_id=PAGE if there else ELSEWHERE)
    assert (r.status_code, r.json()) == (503, {"status": "FAILED", "summary": mw.AUTHORIZER_OUT})
    assert page.searched == []


def test_a_store_that_does_not_answer_is_a_503_and_not_nothing_found(page):
    def down(_cypher, _params):
        raise ConnectionError("SECRET-STORE")
    page.store = down
    r = page.explain()
    assert (r.status_code, r.json()) == (503, {"status": "FAILED", "summary": mw.STORE_OUT})


def test_no_caller_reads_nothing(page):
    assert page.explain(user_email="  ").status_code == 400
    assert page.store.asked == page.topaz.asked == []


# ── what is routed, and what is as it was ─────────────────────────────────────────────────────

@pytest.mark.parametrize("body, yes", [
    ({}, True), ({"routed_verb_iri": "http://invincible-agent/mesh#explain"}, True),
    ({"routed_verb_iri": "mesh:explainMore"}, False),
    ({"resolved_subject_uri": "http://invincible-agent/mesh#Thing"}, False), ({"resolved_subject_uri": None}, False),
    ({"resolved_instance_id": ""}, False), ({"resolved_instance_id": " "}, False), ({"resolved_instance_id": 7}, False),
    ({"question_source": "workflow"}, False),
])
def test_explain_is_routed_for_a_persons_question_about_a_page_and_for_nothing_else(page, body, yes):
    r = page.explain(**body)
    assert r.status_code == 200 and (page.forwarded == []) is yes and ("manual" in r.json()) is yes


@pytest.mark.parametrize("off", ["MANUAL_QUESTIONS_ROUTED", "MANUAL_WALKS_ENABLED", "PIECE_STORE_WALKS_ENABLED"])
def test_with_any_switch_off_explain_goes_where_it_went(page, monkeypatch, off):
    monkeypatch.setattr(mr if off == "MANUAL_QUESTIONS_ROUTED" else mw, off, False)
    page.explain()
    assert [f["handler"] for f in page.forwarded] == ["query_graph"]
    assert page.store.asked == page.topaz.asked == page.titles.asked == []


@pytest.mark.parametrize("pieces_on, body", [
    (False, ABOUT), (True, {}), (True, {**ABOUT, "resolved_subject_uri": "http://example.test/mil#DataModule"})])
def test_any_other_question_of_the_manuals_verb_finds_its_subject_by_title_as_before(page, monkeypatch, pieces_on, body):
    monkeypatch.setattr(mw, "PIECE_STORE_WALKS_ENABLED", pieces_on)
    page.store = lambda cypher, _params: [] if cypher != pg.STORED_PAGE else pytest.fail("the page was read")
    r = page.send("Explain the Pump Manual", **body)
    assert r.status_code == 200 and len(page.titles.asked) == 1
    assert len(page.model.asked) == 1 and r.json()["manual"]["aspect_leg"] == "ask"  # no explain leg here


def test_the_page_class_is_the_one_engine_o_resolves_to():
    from agent_fleet.ontology_service.doc_pages import DOCPAGE_CLASS
    assert mr.PAGE_CLASS == DOCPAGE_CLASS


@pytest.mark.parametrize("question", ["Explain this page", "What is a warm copy?"])
def test_the_presentation_engine_shows_the_reply_as_it_is(page, presentation, question):  # noqa: F811
    """`explain`'s card is a document. It takes `summary` whole, and none of the docs engine's own fields."""
    reply = page.explain(question).json()
    drawn = presentation._render_document_deterministic({"expert_response": reply}, "MECHANIC", None)
    assert drawn["components"][0]["markdown_content"].startswith(reply["summary"])
    assert presentation._docs_explanation_passthrough(reply) == {}
