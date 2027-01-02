"""ENGINE E OVER STORED PIECES: behind its own switch, off by default, with the same gate and refusal.

The real route, walk, reader and `_can_read_document`, as in `test_engine_e_manual_walks.py`, whose
`engine` and `Topaz` these are. The store answers with the rows doc-tools' piece writer makes
(`docs/test_the_stored_piece_reader.py`). Not Neo4j and not Topaz: no network here.
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

import pytest
from fastapi import HTTPException

from agent_fleet.utils import piece_graph as pg
from tests.docs.test_the_stored_piece_reader import (
    CHECK, DOC, PAGE, PROC, SEC, STEP, SUB, TERM, TOP, W_PROC, W_TOP, StoredPieces, on_a_page)
from tests.docs.test_the_walk_answer import shown
from tests.test_engine_e_manual_walks import ANN, engine, main, mw  # noqa: F401  (`engine` is a fixture)

import agent_fleet.neo4j_expert.manual_question as mq  # noqa: E402
import agent_fleet.neo4j_expert.manual_routing as mr  # noqa: E402

REFUSED = (404, {"detail": mw.REFUSED})


@pytest.fixture
def stored(engine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mw, "PIECE_STORE_WALKS_ENABLED", True)
    engine.store, engine.topaz.may = StoredPieces(), {DOC}
    return engine


def said(r):
    return r.status_code, r.json()


# ── the switch ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("asked, walks, on", [
    (None, True, False), ("false", True, False), ("true", True, True), ("true", False, False)])
def test_it_is_on_only_when_asked_for_and_the_walks_are_on(asked, walks, on):
    assert mw._switched_on(asked, walks) is on


@pytest.mark.parametrize("asked, line", [
    (None, "OFF (DEFAULT (off)"), ("true", "OFF (explicit config; manual walks are off)")])
def test_the_start_says_which_it_is(asked, line):
    """A fresh process, with the walks themselves not asked for."""
    env = {k: v for k, v in os.environ.items() if k not in ("PIECE_STORE_WALKS_ENABLED", "MANUAL_WALKS_ENABLED")}
    env |= {} if asked is None else {"PIECE_STORE_WALKS_ENABLED": asked}
    code = ("import sys, types; m = types.ModuleType('baml_client'); m.b = types.SimpleNamespace("
            "with_options=lambda **_k: None); sys.modules['baml_client'] = m; "
            "import agent_fleet.neo4j_expert.manual_walks as w; assert w.PIECE_STORE_WALKS_ENABLED is False")
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                          cwd=pathlib.Path(__file__).resolve().parents[1])
    assert done.returncode == 0, done.stderr[-2000:]
    assert f"walks over stored pieces: {line}" in done.stdout


def test_off_the_stored_shape_is_not_read(stored, monkeypatch):
    monkeypatch.setattr(mw, "PIECE_STORE_WALKS_ENABLED", False)
    asked = []
    stored.store = lambda cypher, params: asked.append(cypher) or []
    assert said(stored.ask("steps", PROC)) == REFUSED
    assert len(asked) == 1 and "piece_id" not in asked[0] and "PART_OF" not in asked[0]


# ── the four aspects, gated ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("aspect, entry, holds, notes", [
    ("steps", PROC, STEP, [mw.WARNINGS_UNCHECKED]), ("warnings", PROC, W_PROC, [mw.WARNINGS_UNCHECKED]),
    ("warnings", TOP, W_TOP, [mw.WARNINGS_UNCHECKED]), ("contents", TOP, CHECK, mw.PIECE_NOTES["contents"]),
    ("meaning", TERM, TERM, mw.PIECE_NOTES["meaning"])])
def test_each_is_served_to_a_reader_and_refused_to_anyone_else(stored, aspect, entry, holds, notes):
    r = stored.ask(aspect, entry)
    assert r.status_code == 200 and holds in [p["id"] for p in r.json()["pieces"]]
    assert r.json()["notes"] == notes and all(n in shown(r.json()["answer"]["summary"]) for n in notes)
    assert {(a["subject_id"], a["object_id"], a["relation"]) for a in stored.topaz.asked} == {(ANN, DOC, "can_read")}
    assert said(stored.ask(aspect, entry, who="bob@example.test")) == REFUSED
    stored.topaz.may = {"ops-internal", "example-playbooks"}  # the scope and the repository admit nobody
    assert said(stored.ask(aspect, entry)) == REFUSED


def test_a_page_is_read_by_who_may_read_the_page_and_by_nobody_else(stored):
    """Nobody is granted a page by its `doc_id`, so a page stored without its name is shown to no one."""
    stored.topaz.may = {PAGE}
    assert said(stored.ask("contents", SEC)) == REFUSED
    stored.store = StoredPieces(change=on_a_page())
    r = stored.ask("contents", SEC)
    assert r.status_code == 200 and {p["source"] for p in r.json()["pieces"]} == {PAGE}
    stored.topaz.may = {DOC}
    assert said(stored.ask("contents", SEC)) == REFUSED


# ── what is held off over a documentation page ────────────────────────────────────────────────

@pytest.mark.parametrize("aspect, entry", [("steps", PROC), ("warnings", PROC), ("warnings", TOP)])
def test_steps_and_warnings_over_a_page_are_refused_like_what_is_not_there(stored, aspect, entry):
    """Her grant on the page opens its pieces, so only this keeps them off. It costs what an absent one does."""
    assert stored.ask(aspect, entry).status_code == 200  # the same piece, and no page
    stored.store, stored.topaz.may = StoredPieces(change=on_a_page()), {PAGE}
    stored.topaz.asked.clear()
    assert said(stored.ask(aspect, entry)) == REFUSED
    assert len(stored.store.asked) == len(stored.topaz.asked) == 1


def test_it_is_steps_and_warnings_that_are_held_and_no_setting_says_so():
    assert mw.HELD_ON_PAGES == {"steps", "warnings"}
    text = pathlib.Path(mw.__file__).read_text(encoding="utf-8")
    assert set(re.findall(r'getenv\("([A-Z_]+)"', text)) == {
        "MANUAL_WALKS_ENABLED", "PIECE_STORE_WALKS_ENABLED", "MANUAL_CONTENTS_LIMIT_CHARS"}


def test_a_question_about_a_page_is_not_offered_what_is_held(stored):
    ask = lambda: mq.manual_question(mq.ManualQuestionRequest(  # noqa: E731
        question="what is here?", domain="OPS", aspects=["steps", "warnings", "contents"], subjects=[SEC], user_email=ANN))
    assert [o["value"] for o in ask()["ask"]["options"]] == ["warnings", "contents"]
    stored.store, stored.topaz.may = StoredPieces(change=on_a_page()), {PAGE}
    assert ask()["outcome"] == "answered" and ask()["walk"]["aspect"] == "contents"


# ── a part that lost its link ─────────────────────────────────────────────────────────────────

def lost(child):
    return StoredPieces(edges=[e for e in StoredPieces().edges if e[0] != child])


@pytest.mark.parametrize("aspect, entry, child", [
    ("contents", TOP, CHECK), ("steps", PROC, W_PROC), ("steps", PROC, STEP), ("warnings", TOP, W_TOP),
    ("steps", PROC, CHECK)])
def test_a_document_with_a_lost_part_is_a_503_that_says_so(stored, capfd, aspect, entry, child):
    stored.store = lost(child)
    assert said(stored.ask(aspect, entry)) == (503, {"detail": mw.LINK_LOST})
    out = "".join(capfd.readouterr())
    assert '"outcome": "link_lost"' in out and DOC not in out
    assert mw.LINK_LOST != mw.STORE_OUT and "lost its link" in mw.LINK_LOST and "Nothing is shown" in mw.LINK_LOST


def test_a_lost_part_that_says_it_is_of_another_document_is_said_too(stored):
    """Its edge is gone and its own `doc_id` is wrong: only the parent it names says it belongs here."""
    stored.store = StoredPieces(change={W_PROC: {"doc_id": "other"}}, edges=lost(W_PROC).edges)
    assert said(stored.ask("steps", PROC)) == (503, {"detail": mw.LINK_LOST})


@pytest.mark.parametrize("aspect, entry", [("contents", TOP), ("steps", PROC), ("warnings", SEC)])
def test_when_only_the_question_about_lost_parts_fails_nothing_is_served(stored, capfd, aspect, entry):
    """A question that was not answered is not one answered "none"."""
    whole = stored.store

    def all_but_that(cypher, params):
        if cypher == pg.STORED_LOST:
            raise ConnectionError("no route")
        return whole(cypher, params)

    stored.store = all_but_that
    assert said(stored.ask(aspect, entry)) == (503, {"detail": mw.STORE_OUT})
    assert '"outcome": "store_out"' in "".join(capfd.readouterr())


def test_only_who_may_read_the_document_is_told_it_lost_a_part(stored):
    stored.store = lost(CHECK)
    assert said(stored.ask("contents", TOP, who="bob@example.test")) == REFUSED
    assert pg.STORED_LOST not in [c for c, _ in stored.store.asked]


def test_a_definition_needs_no_link_and_is_still_served(stored):
    stored.store = lost(CHECK)
    assert stored.ask("meaning", TERM).status_code == 200 and len(stored.store.asked) == 1


def test_a_question_and_the_manual_route_say_it_too(stored, capfd):
    stored.store = lost(CHECK)
    with pytest.raises(HTTPException) as e:
        mq.manual_question(mq.ManualQuestionRequest(
            question="what is here?", domain="OPS", aspects=["contents"], subjects=[TOP], user_email=ANN))
    assert (e.value.status_code, e.value.detail) == (503, mw.LINK_LOST)
    assert '"outcome": "link_lost"' in "".join(capfd.readouterr())
    assert mr.failed(mw.LINK_LOST)["summary"] == mw.LINK_LOST


# ── contents longer than the limit ────────────────────────────────────────────────────────────

def test_long_contents_are_cut_and_every_section_can_still_be_read(stored, monkeypatch):
    full = stored.ask("contents", TOP).json()
    assert full["cut"] is None and all(p["text"] for p in full["pieces"])
    monkeypatch.setattr(mw, "CONTENTS_LIMIT", len(full["answer"]["summary"]) - 1)
    r = stored.ask("contents", TOP)
    reply = r.json()
    assert "This answer was cut" in shown(reply["answer"]["summary"]) and reply["cut"]["limit"] == mw.CONTENTS_LIMIT
    assert [p["id"] for p in reply["pieces"]] == [p["id"] for p in full["pieces"]]
    assert [p["id"] for p in reply["pieces"] if p["text"]] == [TOP]
    assert "Use this when the cache volume fails" in r.text
    assert mw.PIECE_NOTES["contents"] and reply["notes"] == full["notes"]
    for note in mw.PIECE_NOTES["contents"]:  # in what is read, and not only beside it
        assert note in reply["notes"] and note in shown(reply["answer"]["summary"])
    ours = {p["id"]: p for p in full["pieces"]}
    monkeypatch.setattr(mw, "CONTENTS_LIMIT", 1)
    assert SEC in [s["value"] for s in reply["cut"]["sections"]]
    for s in reply["cut"]["sections"]:
        words = ours[s["value"]]["text"].splitlines()[-1]
        assert words not in reply["answer"]["summary"] and ours[s["value"]]["title"] in s["label"]
        alone = stored.ask("contents", s["value"]).json()
        assert words in shown(alone["answer"]["summary"]) and alone["pieces"][0]["text"] == ours[s["value"]]["text"]


@pytest.mark.parametrize("aspect, entry", [("steps", PROC), ("warnings", PROC), ("meaning", TERM)])
def test_steps_warnings_and_a_definition_are_never_cut(stored, monkeypatch, aspect, entry):
    full = stored.ask(aspect, entry).json()
    monkeypatch.setattr(mw, "CONTENTS_LIMIT", 1)
    assert stored.ask(aspect, entry).json() == full and full["cut"] is None


@pytest.mark.parametrize("asked, limit, why", [
    (None, 20_000, "DEFAULT"), ("", 20_000, "DEFAULT"), (" 5000 ", 5000, "explicit config"),
    *((bad, 20_000, "not a whole number above 0") for bad in ("0", "-1", "20k", "1e4", "5.5", "none", "٥"))])
def test_the_limit_is_what_is_set_and_a_bad_one_is_the_default_and_said(asked, limit, why):
    assert mw._limit(asked)[0] == limit and why in mw._limit(asked)[1]


def test_the_start_says_what_is_held_and_the_limit_when_stored_pieces_are_walked():
    """A fresh process, both switches asked for, on a walk that has the sub-step field."""
    env = {**os.environ, "MANUAL_WALKS_ENABLED": "true", "PIECE_STORE_WALKS_ENABLED": "true",
           "MANUAL_CONTENTS_LIMIT_CHARS": "5000"}
    code = ("import sys, types; m = types.ModuleType('baml_client'); m.b = types.SimpleNamespace("
            "with_options=lambda **_k: None); sys.modules['baml_client'] = m; "
            "import agent_fleet.utils.fixed_walks as f; f.StepView.__dataclass_fields__.setdefault('parent', None); "
            "import agent_fleet.neo4j_expert.manual_walks as w; assert w.PIECE_STORE_WALKS_ENABLED is True; "
            "assert w.CONTENTS_LIMIT == 5000")
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                          cwd=pathlib.Path(__file__).resolve().parents[1])
    assert done.returncode == 0, done.stderr[-2000:]
    assert "walks over stored pieces: ON (explicit config)" in done.stdout
    assert "over documentation pages, held off: steps, warnings" in done.stdout
    assert "contents answers are cut over 5000 characters (explicit config)" in done.stdout


@pytest.mark.parametrize("aspect, entry, says", [
    ("contents", TOP, ["Use this when the cache volume fails its nightly check.", "Never restore during a release.",
                       "1. Unmount it first.", "Do not resume the queue until the copy reports complete.",
                       "1. Read the nightly check again."]),
    ("meaning", TERM, ["Warm copy: the replica that is refreshed every hour. [1]"])])
def test_a_page_says_it_in_its_own_words_to_who_may_read_the_page(stored, aspect, entry, says):
    stored.store = StoredPieces(change=on_a_page())
    assert said(stored.ask(aspect, entry)) == REFUSED  # she may read the `doc_id`, which is not the page
    stored.topaz.asked.clear()
    stored.topaz.may = {PAGE}
    r = stored.ask(aspect, entry)
    assert r.status_code == 200 and {a["object_id"] for a in stored.topaz.asked} == {PAGE}
    assert [s["uri"] for s in r.json()["answer"]["sources"]] == [PAGE]
    words, at = shown(r.json()["answer"]["summary"]), 0
    for line in says:
        at = words.index(line, at)


def test_a_page_with_a_section_from_another_page_is_a_503_and_not_the_rest_of_it(stored):
    stored.topaz.may = {PAGE}
    stored.store = StoredPieces(change=on_a_page({CHECK: f"{PAGE}-2"}))
    assert said(stored.ask("contents", TOP)) == (503, {"detail": mw.STORE_OUT})


@pytest.mark.parametrize("aspect, ids", [
    ("tools", [PROC]), ("difference", [TERM, PROC]), ("tools", ["nowhere"])])
def test_what_is_not_stored_is_refused_before_any_read(stored, aspect, ids):
    """ "No tools" would be false. And the refusal is the same for an id that is not there."""
    assert said(stored.ask(aspect, *ids)) == REFUSED
    assert stored.store.asked == stored.topaz.asked == []


@pytest.mark.parametrize("aspect, entry, change", [
    ("steps", "nowhere", {}),
    ("steps", TERM, {}),
    ("meaning", SEC, {}),
    ("contents", TERM, {}),
    ("meaning", TERM, {TERM: {"found_by": "model", "review_required": True, "review_status": "unreviewed"}}),
    ("steps", PROC, {PROC: {"review_status": "rejected"}}),
    ("steps", PROC, {PROC: {"review_status": "unreviewed", "review_required": True}}),
    ("steps", PROC, {PROC: {"access_scope": None}}),
    ("steps", PROC, {PROC: {"text": "altered"}}),
], ids=["absent", "of the wrong kind", "not a term", "not a section", "a term not reviewed", "rejected", "not reviewed", "no scope", "altered text"])
def test_every_refused_entry_costs_one_read_and_one_question(stored, aspect, entry, change):
    stored.store = StoredPieces(change=change)
    assert said(stored.ask(aspect, entry)) == REFUSED
    assert len(stored.store.asked) == len(stored.topaz.asked) == 1


@pytest.mark.parametrize("status", ["approved", "unreviewed"])
def test_a_piece_that_needs_review_is_withheld_and_said(stored, status):
    stored.store = StoredPieces(change={W_PROC: {"review_status": status, "review_required": True}})
    r = stored.ask("steps", PROC)
    assert r.status_code == 200 and W_PROC not in r.text
    assert r.json()["notice"]["warning_withheld"] is True


@pytest.mark.parametrize("change", [{"kind": "hazard"}, {"text": "altered"}, {"access_scope": "open"}], ids=str)
def test_a_broken_warning_is_a_503_and_not_steps_without_it(stored, capfd, change):
    stored.store = StoredPieces(change={W_PROC: change})
    r = stored.ask("steps", PROC)
    assert said(r) == (503, {"detail": mw.STORE_OUT})
    assert DOC not in "".join(capfd.readouterr())


def test_a_sub_step_is_shown_when_the_walk_reaches_them(stored):
    assert (SUB in stored.ask("steps", PROC).text) is mw._SUB_STEPS


# ── the question route ─────────────────────────────────────────────────────────────────────────

def test_a_question_is_answered_from_the_aspects_that_are_stored(stored, monkeypatch):
    """Tools are not an option to choose, so what is left is one aspect, and it is answered."""
    monkeypatch.setattr(mq, "_passages", lambda *_a: [])
    ask = lambda *aspects: mq.manual_question(mq.ManualQuestionRequest(  # noqa: E731
        question="what do I need?", domain="OPS", aspects=list(aspects), subjects=[PROC], user_email=ANN))
    reply = ask("tools", "steps")
    assert reply["outcome"] == "answered" and reply["walk"]["aspect"] == "steps"
    assert ask("tools")["outcome"] == "nothing"


def test_the_notes_say_what_was_not_looked_at():
    """Their wording, because the tests above compare with the constant."""
    assert "It was not checked" in mw.PIECE_NOTES["meaning"][0]
    assert "may be in another part of the document" in mw.PIECE_NOTES["contents"][0]
