"""One question about a manual, answered in the ruled order: walk, ask, passages, nothing found.

Every request goes through the real route, the real walk and the real `_can_read_document`. The
doubles are at the edges: the two stores' answers, and what Topaz answers over HTTP. The search's own
query is held by tests/test_engine_e_manual_search_via_mesh.py; here it is a list of hits.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/test_engine_e_manual_question.py -q
"""
from __future__ import annotations

import ast
import itertools
import json
import types

import pytest
from markdown_it import MarkdownIt

from tests.docs.test_the_walk_answer import shown
from tests.test_engine_e_manual_walks import (  # noqa: F401  (`engine` is a fixture)
    ANN, DOC, ENGINE, OTHER, PROC, SEC, STEP, TERM, THEIRS, Store, engine, main, mw)

from fastapi.testclient import TestClient  # noqa: E402

import agent_fleet.neo4j_expert.manual_question as mq  # noqa: E402

CARD = "https://docs.test/pump.pdf"


_ids = itertools.count(1)


def hit(text, score=0.5, uuid=None, **properties):
    return types.SimpleNamespace(properties={"text": text, **properties}, uuid=uuid or f"id-{next(_ids)}",
                                 metadata=types.SimpleNamespace(score=score, certainty=None, distance=None))


@pytest.fixture
def desk(engine, monkeypatch):  # noqa: F811
    """`put(aspects, subjects)` posts to the route, switched on. `hits` is what the store holds, nearest first."""
    engine.hits, engine.searched, engine.ranked = [], [], []

    def ranking(_client, **asked):
        engine.searched.append(asked)

        def rank(limit, without=()):
            engine.ranked.append((limit, list(without)))
            if isinstance(engine.hits, Exception):
                raise engine.hits
            return [h for h in engine.hits if h.uuid not in without][:limit]
        return rank

    client = TestClient(main.app)
    monkeypatch.setattr(mq, "get_weaviate_client", lambda: "client")
    monkeypatch.setattr(mq.manual_search, "ranking", ranking)
    engine.put = lambda aspects=(), subjects=(), others=(), who=ANN, **more: client.post("/manual_question", json={
        "question": "how do I restore the cache?", "domain": "flight test", "aspects": list(aspects),
        "subjects": list(subjects), "others": list(others), "user_email": who, **more})
    return engine


def outcome(reply):
    assert reply.status_code == 200, reply.text
    return reply.json()["outcome"]


# ── 1. one aspect, one subject ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("aspect, subject, other", [
    ("steps", PROC, None), ("tools", PROC, None), ("warnings", SEC, None), ("contents", SEC, None),
    ("meaning", TERM, None), ("difference", TERM, THEIRS),
])
def test_one_of_each_is_the_walks_own_answer_and_nothing_is_searched(desk, aspect, subject, other):
    r = desk.put([aspect], [subject], [other] if other else [])
    walk = desk.ask(aspect, *[i for i in (subject, other) if i]).json()
    assert outcome(r) == "answered" and r.json()["answer"] == walk["answer"]
    assert r.json()["walk"] == {k: v for k, v in walk.items() if k != "answer"}
    assert desk.searched == [] and desk.opened == desk.closed == 2


@pytest.mark.parametrize("subjects", [[PROC, TERM], [PROC, "nowhere"], [PROC, PROC], ["no such id", PROC]])
def test_a_candidate_the_aspect_cannot_start_from_is_no_choice(desk, subjects):
    assert outcome(desk.put(["steps"], subjects)) == "answered"


# ── 2. ask ─────────────────────────────────────────────────────────────────────────────────────

def test_two_subjects_ask_which(desk):
    r = desk.put(["meaning"], [TERM, THEIRS])
    ask = r.json()["ask"]
    assert outcome(r) == "choose" and ask["slot"] == "subject" and "walk" not in r.json()
    assert [o["value"] for o in ask["options"]] == [TERM, THEIRS]
    labels = [o["label"] for o in ask["options"]]
    assert len(set(labels)) == 2 and all("(term, " in x for x in labels)
    assert all(x in shown(r.json()["answer"]["summary"]) for x in [ask["message"], *labels])
    assert desk.searched == []


def test_two_aspects_ask_what_about_it(desk):
    ask = desk.put(["tools", "steps"], [PROC]).json()["ask"]
    assert ask["slot"] == "aspect"
    assert ask["options"] == [{"value": "tools", "label": "The tools a procedure needs"},
                              {"value": "steps", "label": "The steps of a procedure"}]


def test_one_thing_is_asked_at_a_time_and_each_answer_goes_back_in(desk):
    first = desk.put(["meaning", "steps"], [TERM, THEIRS, PROC]).json()["ask"]
    assert first["slot"] == "subject" and len(first["options"]) == 3
    assert outcome(desk.put(["meaning", "steps"], [first["options"][2]["value"]])) == "answered"
    second = desk.put(["meaning", "difference"], [TERM], [THEIRS]).json()["ask"]
    assert second["slot"] == "aspect"
    assert outcome(desk.put([second["options"][1]["value"]], [TERM], [THEIRS])) == "answered"


def test_two_things_to_compare_it_with_ask_which(desk):
    third = f"{DOC}_terms__term-003"
    desk.store = Store(extra=[{**next(n for n in Store().nodes if n["id"] == TERM), "id": third}])
    ask = desk.put(["difference"], [TERM], [THEIRS, third]).json()["ask"]
    assert ask["slot"] == "other" and [o["value"] for o in ask["options"]] == [THEIRS, third]


def test_a_term_is_not_compared_with_itself(desk):
    assert outcome(desk.put(["difference"], [TERM], [TERM])) == "nothing"
    assert outcome(desk.put(["difference"], [TERM], [TERM, THEIRS])) == "answered"


def test_the_things_to_compare_with_are_called_by_their_own_names(desk):
    third = f"{DOC}_terms__term-003"
    desk.store = Store(extra=[{**next(n for n in Store().nodes if n["id"] == TERM), "id": third}])
    theirs, other = (o["label"] for o in desk.put(["difference"], [TERM], [THEIRS, third]).json()["ask"]["options"])
    assert OTHER in theirs and OTHER not in other


def test_two_terms_with_one_name_in_one_document_are_told_apart(desk):
    third = f"{DOC}_terms__term-003"
    desk.store = Store(extra=[{**next(n for n in Store().nodes if n["id"] == TERM), "id": third}])
    a, b = (o["label"] for o in desk.put(["meaning"], [TERM, third]).json()["ask"]["options"])
    assert a != b


def test_what_she_may_not_read_is_never_an_option_nor_a_reason_to_ask(desk):
    desk.topaz.may = {DOC}
    r = desk.put(["meaning"], [TERM, THEIRS])
    assert outcome(r) == "answered" and OTHER not in r.text
    desk.topaz.may = set()
    withheld, absent = desk.put(["meaning"], [TERM]), desk.put(["meaning"], ["nowhere"])
    assert outcome(withheld) == "nothing" and withheld.content == absent.content


# ── 3. passages ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("aspects, subjects", [([], [PROC]), (["steps"], []), (["steps"], [TERM]), (["why"], [PROC])])
def test_nothing_fits_so_the_passages_are_shown_whole_with_their_sources(desk, aspects, subjects):
    long = "Drain it first.\n\n1. Open *the* valve <A_1>.\n" + "Wait. " * 200 + "END"
    desk.hits = [hit(long, doc_id="TM-9", page_number=4, source_url=CARD), hit("Second.", doc_id=DOC, uuid="u2"),
                 hit("Same page.", doc_id="TM-9", page_number=4, source_url=CARD)]
    desk.topaz.may = {CARD, DOC}
    r = desk.put(aspects, subjects)
    assert outcome(r) == "passages"
    a = r.json()["answer"]
    words = shown(a["summary"])
    for text, n in ((long, 1), ("Second.", 2), ("Same page.", 1)):
        assert f"{' '.join(text.split())} [{n}]" in words
    assert [(s["label"], s["uri"], s["open_url"]) for s in a["sources"]] == [
        ("TM-9 · p.4", CARD, CARD), (DOC, "weaviate://DocumentChunks/u2", None)]
    assert "A step or a safety warning may be outside them." in words
    [asked] = desk.searched
    assert asked == {"collection_name": "DocumentChunks", "domain_label": "FLIGHT_TEST",
                     "query": "how do I restore the cache?"}
    assert desk.ranked == [(3, [])]


def test_two_pages_of_one_document_are_two_sources(desk):
    desk.hits = [hit(f"Page {n}.", doc_id="TM-9", page_number=n, source_url=CARD) for n in (4, 7)]
    desk.topaz.may = {CARD}
    a = desk.put().json()["answer"]
    assert [s["label"] for s in a["sources"]] == ["TM-9 · p.4", "TM-9 · p.7"]
    assert "Page 4. [1]" in shown(a["summary"]) and "Page 7. [2]" in shown(a["summary"])


@pytest.mark.parametrize("signs", ["=======", "=", "-------", "***", "___", "+++", "~~~"])
def test_a_line_of_signs_in_a_passage_is_shown_and_makes_no_heading(desk, signs):
    desk.hits, desk.topaz.may = [hit(f"WARNING\n{signs}\nHot.", doc_id=DOC)], {DOC}
    page = desk.put().json()["answer"]["summary"]
    assert f"WARNING {signs} Hot. [1]" in shown(page)
    assert not {t.type for t in MarkdownIt().parse(page)} & {"heading_open", "hr", "fence"}


def test_a_passage_whose_document_or_text_is_stored_as_a_number_is_shown(desk):
    desk.hits, desk.topaz.may = [hit(1500, doc_id=42, page_number=3, source_url=CARD)], {CARD}
    a = desk.put().json()["answer"]
    assert "1500 [1]" in shown(a["summary"]) and [s["label"] for s in a["sources"]] == ["42 · p.3"]


@pytest.mark.parametrize("properties", [
    {"source_url": CARD, "doc_id": DOC}, {"uri": CARD, "doc_id": DOC}, {"doc_id": "TM-9"}, {},
    {"doc_id": "Unknown Document"}, {"doc_id": "a name with spaces"}, {"doc_id": "x" * 257}, {"doc_id": 7},
])
def test_a_passage_is_gated_on_its_own_document_and_a_withheld_one_leaves_no_trace(desk, properties):
    """The doc_id she may read does not open a hit whose own address she may not."""
    nothing = desk.put()
    desk.topaz.may = {DOC, "Unknown Document", "a name with spaces", "x" * 257, "7"}
    desk.hits = [hit("SECRET", **properties)]
    withheld = desk.put()
    assert outcome(withheld) == "nothing" and withheld.content == nothing.content
    desk.hits.append(hit("Hers.", doc_id=DOC))
    both = desk.put()
    assert outcome(both) == "passages" and "SECRET" not in both.text and "withheld" not in both.text


def test_the_log_counts_a_withheld_passage_and_names_nothing(desk, capsys):
    desk.hits = [hit("SECRET", doc_id="TM-9", source_url=CARD)]
    assert outcome(desk.put()) == "nothing"
    log = capsys.readouterr().out
    assert "withheld 1 passage(s)" in log
    assert not [x for x in ("SECRET", "TM-9", CARD, ANN, "restore the cache") if x in log]


def test_the_search_is_gated_as_the_person_who_asks(desk):
    desk.hits = [hit("Hers.", doc_id=DOC)]
    assert outcome(desk.put()) == "passages"
    assert outcome(desk.put(who="bob@example.test")) == "nothing"
    assert [a["subject_id"] for a in desk.topaz.asked] == [ANN, "bob@example.test"]


def _hers(*texts):
    return [hit(t, doc_id=DOC) for t in texts]


#: Each is a passage that is never shown, beside `DOC`, which she reads.
NOT_SHOWN = {
    "not hers": {"doc_id": "TM-9"}, "no name": {"doc_id": "Unknown Document"},
    "rejected": {"doc_id": DOC, "review_status": "rejected"},
    "a model found it": {"doc_id": DOC, "found_by": "model"},
    "approved": {"doc_id": DOC, "review_status": "approved"},
    "proposed": {"doc_id": DOC, "review_status": "proposed"},
    "a status nobody knows": {"doc_id": DOC, "review_status": "Unreviewed?"},
}


@pytest.mark.parametrize("properties", NOT_SHOWN.values(), ids=NOT_SHOWN)
@pytest.mark.parametrize("order", ["xxxxabcd", "axbxxxcd", "abcxxxxd", "xaxxxxxx", "xxxx"])
def test_the_reply_is_the_one_a_store_without_those_passages_gives(desk, properties, order):
    desk.topaz.may = {DOC}
    held = [hit("SECRET", **properties) if c == "x" else hit(c, doc_id=DOC, uuid=f"hers-{c}") for c in order]
    desk.hits = [h for h in held if h.properties["text"] != "SECRET"]
    without = desk.put()
    assert outcome(without) == ("passages" if desk.hits else "nothing")
    desk.hits = held
    assert desk.put().content == without.content


def test_the_store_is_told_what_to_leave_out(desk):
    """The last search is the one shown, and it names each passage that came before what she reads."""
    desk.topaz.may = {DOC}
    desk.hits = [hit("SECRET", doc_id="TM-9", uuid=f"x{i}") for i in range(5)] + _hers("a", "b", "c")
    desk.hits.append(hit("SECRET", doc_id="TM-9", uuid="after"))
    assert outcome(desk.put()) == "passages"
    assert desk.ranked == [(3, []), (mq.CEILING, ["x0", "x1", "x2"]), (3, [f"x{i}" for i in range(5)])]


def test_a_blank_passage_takes_no_place(desk):
    desk.hits, desk.topaz.may = _hers(" ", "a", "b", "c"), {DOC}
    r = desk.put()
    assert all(f"{t} [{n}]" in shown(r.json()["answer"]["summary"]) for n, t in enumerate("abc", 1))


def test_more_than_one_look_holds_is_looked_through(desk, monkeypatch, capsys):
    monkeypatch.setattr(mq, "CEILING", 4)
    desk.topaz.may = {DOC}
    desk.hits = [hit("SECRET", doc_id="TM-9") for _ in range(20)] + _hers("a", "b", "c")
    r = desk.put()
    assert all(f"{t} [{n}]" in shown(r.json()["answer"]["summary"]) for n, t in enumerate("abc", 1))
    log = capsys.readouterr().out
    assert "withheld 20 passage(s)" in log and "WARNING" not in log
    assert not [h for h in desk.hits if h.uuid in log] and "TM-9" not in log


def test_the_looks_end_and_still_nothing_withheld_is_shown(desk, monkeypatch, capsys):
    monkeypatch.setattr(mq, "CEILING", 4)
    desk.topaz.may = {DOC}
    desk.hits = [hit("SECRET", doc_id="TM-9") for _ in range(36)] + _hers("a")
    r = desk.put()
    assert outcome(r) == "passages" and "SECRET" not in r.text
    desk.hits[:0] = [hit("SECRET", doc_id="TM-9") for _ in range(100)]
    assert outcome(desk.put()) == "nothing" and len(desk.ranked) == 2 * (1 + 2 * mq.ROUNDS)
    log = capsys.readouterr().out
    assert log.count("WARNING") == 2 and "SECRET" not in log and "TM-9" not in log
    assert not [h for h in desk.hits if h.uuid in log]


def test_a_last_look_that_met_nothing_to_leave_out_warns_of_nothing(desk, monkeypatch, capsys):
    monkeypatch.setattr(mq, "CEILING", 4)
    desk.topaz.may = {DOC}
    desk.hits = [hit("SECRET", doc_id="TM-9") for _ in range(7 * mq.ROUNDS)] + _hers("a")
    assert "a [1]" in shown(desk.put().json()["answer"]["summary"]) and len(desk.ranked) == 1 + 2 * mq.ROUNDS
    log = capsys.readouterr().out
    assert "withheld 35 passage(s)" in log and "WARNING" not in log


def test_each_document_is_asked_about_once(desk):
    desk.topaz.may = {DOC}
    desk.hits = [hit("SECRET", doc_id="TM-9") for _ in range(5)] + _hers("a", "b", "c")
    desk.put()
    assert sorted(a["object_id"] for a in desk.topaz.asked) == sorted(["TM-9", DOC])


@pytest.mark.parametrize("properties, marked", [
    ({}, False), ({"found_by": "structure"}, False), ({"review_status": "not_required"}, False),
    ({"review_status": "", "found_by": ""}, False), ({"review_required": False}, False),
    ({"review_status": "unreviewed"}, True), ({"review_required": True}, True),
    ({"review_status": "not_required", "review_required": True}, True),
])
def test_a_passage_nobody_has_reviewed_says_so(desk, properties, marked):
    desk.topaz.may = {DOC}
    desk.hits = [hit("Drain it.", doc_id=DOC, **properties), hit("Plain.", doc_id=DOC)]
    words = shown(desk.put().json()["answer"]["summary"])
    assert ("Drain it. (not reviewed) [1]" if marked else "Drain it. [1]") in words and "Plain. [2]" in words


# ── 4. nothing found ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("hits", [[], [hit("  ", doc_id=DOC)]])
def test_nothing_found_says_so_and_what_can_be_asked(desk, hits):
    desk.hits = hits
    r = desk.put()
    assert outcome(r) == "nothing" and r.json()["answer"]["sources"] == []
    words = shown(r.json()["answer"]["summary"])
    assert "Nothing was found for this question." in words
    assert set(mq.ASKS) == set(mq.ASPECTS)
    assert all(f"{a[0].upper()}{a[1:]}" in words for a in mq.ASKS.values())


# ── an outage is never "nothing" ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ids", [[PROC], []], ids=["on a candidate", "on a passage"])
@pytest.mark.parametrize("down", ["unreachable", "malformed", 500])
def test_an_authorizer_that_does_not_answer_is_a_503(desk, down, ids):
    desk.topaz.out, desk.hits = down, [hit("Hers.", doc_id=DOC)]
    r = desk.put(["steps"], ids)
    assert (r.status_code, r.json()) == (503, {"detail": mw.AUTHORIZER_OUT})


@pytest.mark.parametrize("first, looks", [("TM-9", 2), ("TM-0", 1)])
def test_an_outage_while_looking_ends_the_search(desk, first, looks):
    """It is not a no: nothing is left out for it, and nothing found before it is shown."""
    desk.hits = [hit("SECRET", doc_id=first), *_hers("a", "b"), hit("c", doc_id="TM-0")]
    desk.topaz.may, desk.topaz.out = {DOC}, lambda source: "unreachable" if source == "TM-0" else None
    r = desk.put()
    assert (r.status_code, r.json()) == (503, {"detail": mw.AUTHORIZER_OUT})
    assert len(desk.ranked) == looks


def test_an_outage_on_one_candidate_is_not_answered_from_the_other(desk):
    desk.topaz.out = lambda source: "unreachable" if source == OTHER else None
    assert desk.put(["meaning"], [TERM, THEIRS]).status_code == 503


def test_a_store_or_a_search_that_does_not_answer_is_a_503_that_quotes_nothing(desk, capsys):
    desk.hits = RuntimeError("SECRET-HOST")
    r = desk.put()
    assert (r.status_code, r.json()) == (503, {"detail": mq.SEARCH_OUT})

    def down(*_a):
        raise mw.PieceReadFailed("SECRET-HOST")
    desk.store, desk.hits = down, []
    r = desk.put(["steps"], [PROC])
    assert (r.status_code, r.json()) == (503, {"detail": mw.STORE_OUT})
    assert "SECRET-HOST" not in capsys.readouterr().out and desk.opened == desk.closed == 1


# ── the switch, the caller, the log, the loop ──────────────────────────────────────────────────

def test_off_or_with_no_caller_nothing_is_asked(desk, monkeypatch):
    assert desk.put(["steps"], [PROC], who=" ").status_code == 400
    monkeypatch.setattr(mw, "MANUAL_WALKS_ENABLED", False)
    r = desk.put(["steps"], [PROC])
    assert (r.status_code, r.json()) == (404, {"detail": "Not Found"})
    assert desk.store.asked == desk.topaz.asked == desk.searched == [] and desk.opened == 0


def test_too_many_candidates_are_refused_before_any_read(desk):
    assert desk.put(["steps"], [f"x{i}" for i in range(11)]).status_code == 422
    assert desk.store.asked == []


def test_the_log_has_the_outcome_and_the_times_and_no_words(desk, capsys):
    desk.hits = [hit("SECRET-TEXT", doc_id=DOC), hit("SECRET-TEXT", doc_id="SECRET-DOC")]
    desk.put()
    desk.put(["meaning"], [TERM, THEIRS])
    out = capsys.readouterr().out
    lines = [json.loads(x.split("] ", 1)[1]) for x in out.splitlines() if x.startswith("[Engine E QUESTION]")]
    assert [(x["outcome"], x["pieces"], "search_ms" in x) for x in lines] == [
        ("passages", 1, True), ("choose", 2, False)]
    assert "withheld 1 passage(s)" in out
    assert not [w for w in ("SECRET", ANN, "restore the cache", TERM) if w in out]


def test_the_agent_loop_is_out_of_reach():
    """Nothing in the file names it, the Restate service or the model client."""
    names = {n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else n.name
             for n in ast.walk(ast.parse((ENGINE / "manual_question.py").read_text(encoding="utf-8")))
             if isinstance(n, (ast.Name, ast.Attribute, ast.alias))}
    assert "manual_search" in names
    assert not names & {"query_graph", "query_graph_proxy", "CodeAgent", "expert_service", "service", "b"}
