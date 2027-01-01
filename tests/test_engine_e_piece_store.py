"""ENGINE E OVER STORED PIECES: behind its own switch, off by default, with the same gate and refusal.

The real route, walk, reader and `_can_read_document`, as in `test_engine_e_manual_walks.py`, whose
`engine` and `Topaz` these are. The store answers with the rows doc-tools' piece writer makes
(`docs/test_the_stored_piece_reader.py`). Not Neo4j and not Topaz: no network here.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

from tests.docs.test_the_stored_piece_reader import (
    DOC, PAGE, PROC, SEC, STEP, SUB, TERM, TOP, W_PROC, W_TOP, StoredPieces, on_a_page)
from tests.test_engine_e_manual_walks import ANN, engine, main, mw  # noqa: F401  (`engine` is a fixture)

import agent_fleet.neo4j_expert.manual_question as mq  # noqa: E402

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


# ── the three aspects, gated ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("aspect, entry, holds, warned", [
    ("steps", PROC, STEP, True), ("warnings", PROC, W_PROC, True), ("warnings", TOP, W_TOP, True),
    ("contents", SEC, PROC, False)])
def test_each_is_served_to_a_reader_and_refused_to_anyone_else(stored, aspect, entry, holds, warned):
    r = stored.ask(aspect, entry)
    assert r.status_code == 200 and holds in [p["id"] for p in r.json()["pieces"]]
    assert r.json()["notes"] == ([mw.WARNINGS_UNCHECKED] if warned else [])
    assert {(a["subject_id"], a["object_id"], a["relation"]) for a in stored.topaz.asked} == {(ANN, DOC, "can_read")}
    assert said(stored.ask(aspect, entry, who="bob@example.test")) == REFUSED
    stored.topaz.may = {"ops-internal", "example-playbooks"}  # the scope and the repository admit nobody
    assert said(stored.ask(aspect, entry)) == REFUSED


def test_a_page_is_read_by_who_may_read_the_page_and_by_nobody_else(stored):
    """Nobody is granted a page by its `doc_id`, so a page stored without its name is shown to no one."""
    stored.topaz.may = {PAGE}
    assert said(stored.ask("steps", PROC)) == REFUSED
    stored.store = StoredPieces(change=on_a_page())
    r = stored.ask("steps", PROC)
    assert r.status_code == 200 and {p["source"] for p in r.json()["pieces"]} == {PAGE}
    stored.topaz.may = {DOC}
    assert said(stored.ask("steps", PROC)) == REFUSED


@pytest.mark.parametrize("aspect, ids", [
    ("tools", [PROC]), ("meaning", [TERM]), ("difference", [TERM, PROC]), ("tools", ["nowhere"])])
def test_what_is_not_stored_is_refused_before_any_read(stored, aspect, ids):
    """ "No tools" would be false. And the refusal is the same for an id that is not there."""
    assert said(stored.ask(aspect, *ids)) == REFUSED
    assert stored.store.asked == stored.topaz.asked == []


@pytest.mark.parametrize("aspect, entry, change", [
    ("steps", "nowhere", {}),
    ("steps", TERM, {}),
    ("steps", PROC, {PROC: {"review_status": "rejected"}}),
    ("steps", PROC, {PROC: {"review_status": "unreviewed", "review_required": True}}),
    ("steps", PROC, {PROC: {"access_scope": None}}),
    ("steps", PROC, {PROC: {"text": "altered"}}),
], ids=["absent", "of the wrong kind", "rejected", "not reviewed", "no scope", "altered text"])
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
