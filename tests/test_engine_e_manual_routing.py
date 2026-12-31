"""A person's manual question reaches `/manual_question` when MANUAL_QUESTIONS_ROUTED is on. Off by default.

The aspect comes from a rule first, then from the slot filler limited to the six names, then the
person is asked. The subject comes from the title only (architect, 2026-12-31). The end-to-end tests
post to the real `/query_graph`, which runs the real route, walk and `_can_read_document`. The
doubles sit at the edges: the stores' answers, Topaz over HTTP, the model's reply and the Restate
forward.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/test_engine_e_manual_routing.py -q
"""
from __future__ import annotations

import asyncio
import types

import pytest

from tests.test_engine_e_manual_question import desk  # noqa: F401  (a fixture)
from tests.test_engine_e_manual_walks import (  # noqa: F401  (`engine` is a fixture)
    ANN, DOC, PROC, SEC, TERM, engine, main, service)

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import agent_fleet.neo4j_expert.manual_routing as mr  # noqa: E402
from agent_fleet.utils.fixed_walks import ASPECTS  # noqa: E402
from agent_fleet.utils.manual_aspects import CUES, UNCUED  # noqa: E402

VERB = "mesh:queryKnowledgeGraph"
QUESTION = "How do I restore the cache from the Pump Manual?"


class Titles:
    """The store's answer to TITLES: every title the question holds as text, as Cypher's CONTAINS does."""

    def __init__(self, titles):
        self.titles = titles if isinstance(titles, Exception) else dict(titles)
        self.asked = []

    def __call__(self, cypher, params):
        self.asked.append((cypher, params))
        if isinstance(self.titles, Exception):
            raise self.titles
        return [{"uri": u, "label": t} for u, t in self.titles.items()
                if t.lower() in params["question"]][:params["limit"]]


class Model:
    """The slot filler's reply, and what it was asked."""

    def __init__(self, reply=None):
        self.reply, self.asked = reply, []

    async def __call__(self, question, verb, spec, today):
        self.asked.append((question, verb, spec))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def filled(value):
    return types.SimpleNamespace(slots_json=value)


@pytest.fixture
def routed(desk, monkeypatch):  # noqa: F811
    """`send(question, **body)` posts the supervisor's dispatch to /query_graph, both switches on."""
    s = desk
    s.titles, s.model, s.forwarded = Titles({PROC: "Pump Manual"}), Model(), []

    async def forward(_request, _settings, **kw):
        s.forwarded.append(kw)
        return types.SimpleNamespace(status_code=200, text="{}", json=lambda: {"status": "SUCCESS"})

    monkeypatch.setattr(mr, "MANUAL_QUESTIONS_ROUTED", True)
    monkeypatch.setattr(mr, "_read", lambda c, p: s.titles(c, p))
    monkeypatch.setattr(mr, "_fill", lambda *a: s.model(*a))
    monkeypatch.setattr(main, "run_engine", forward)
    client = TestClient(main.app)
    s.send = lambda question=QUESTION, **body: client.post("/query_graph", json={
        "user_query": question, "user_email": ANN, "domain": "flight test",
        "routed_verb_iri": VERB, "trace_id": "t-1", **body})
    return s


# ── the cue lists are data, held to the six names ─────────────────────────────────────────────

def _norm(phrase):
    return tuple(mr._words(phrase))


def test_every_aspect_has_cues_and_no_cue_belongs_to_two():
    assert set(CUES) == set(ASPECTS) and all(CUES[a] for a in ASPECTS)
    owners = {}
    for aspect, phrases in CUES.items():
        for p in phrases:
            # Held as #1010 §2 wrote them; matching lowercases both sides, so case is free.
            assert p == p.strip() and _norm(p), p
            assert owners.setdefault(_norm(p), aspect) == aspect, f"{p!r} cues two aspects"


@pytest.mark.parametrize("phrase", UNCUED)
def test_a_phrase_ruled_uncued_cues_nothing(phrase):
    assert _norm(phrase) not in {_norm(p) for ps in CUES.values() for p in ps}
    assert mr.cued(f"{phrase} the pump?") == []


def test_the_model_is_offered_the_six_names_in_engine_os_own_form():
    pytest.importorskip("rdflib")
    from agent_fleet.ontology_service import main as eo
    assert mr.ASPECT_SPEC == eo._slot_spec([mr.ASPECT_SLOT])[0]
    assert mr.ASPECT_SLOT["values"] == list(ASPECTS)


# ── the aspect: rule, then the model, then ask ────────────────────────────────────────────────

@pytest.mark.parametrize("question, aspects", [
    ("How do I remove the pump?", ["steps"]),
    ("Walk me through the pump removal", ["steps"]),
    ("What tools are needed?", ["tools"]),
    ("What warnings apply, and how to remove it?", ["steps", "warnings"]),
    ("what does it mean", ["meaning"]),
    ("What is the difference between A and B?", ["difference"]),
    ("showhow tooling", []),          # whole words only
    ("What is a pump?", []),
    ("", []),
])
def test_the_question_cues_whole_phrases_only(question, aspects):
    assert mr.cued(question) == aspects


def test_one_cue_decides_and_no_model_is_asked():
    model = Model(filled('{"aspect": "tools"}'))
    assert asyncio.run(mr.aspects_for("How do I remove it?", VERB, model)) == (["steps"], "rule")
    assert model.asked == []


def test_two_cues_ask_which_and_no_model_is_asked():
    model = Model(filled('{"aspect": "tools"}'))
    got = asyncio.run(mr.aspects_for("What tools and what warnings?", VERB, model))
    assert got == (["tools", "warnings"], "ask") and model.asked == []


@pytest.mark.parametrize("reply", [filled('{"aspect": "tools"}'), filled({"aspect": "tools"})])
def test_no_cue_asks_the_model_for_one_of_the_six(reply):
    model = Model(reply)
    assert asyncio.run(mr.aspects_for("Pump?", VERB, model)) == (["tools"], "model")
    assert model.asked == [("Pump?", VERB, mr.ASPECT_SPEC)]


@pytest.mark.parametrize("reply", [
    filled('{"aspect": "repair"}'), filled('{"aspect": "Tools"}'), filled('{"aspect": null}'),
    filled("{}"), filled("not json"), filled('["tools"]'), filled(None), None,
    RuntimeError("SECRET-MODEL-REPLY"),
])
def test_a_reply_that_is_not_one_of_the_six_asks_the_person(reply, capsys):
    assert asyncio.run(mr.aspects_for("Pump?", VERB, Model(reply))) == (list(ASPECTS), "ask")
    assert "SECRET-MODEL-REPLY" not in capsys.readouterr().out


def test_the_model_is_engine_es_own_slot_filler(monkeypatch):
    asked = []

    async def fill_verb_slots(**kw):
        asked.append(kw)
        return filled('{"aspect": "contents"}')

    monkeypatch.setattr(service, "b", types.SimpleNamespace(FillVerbSlots=fill_verb_slots))
    assert asyncio.run(mr.aspects_for("Pump?", VERB)) == (["contents"], "model")
    assert [{k: v for k, v in a.items() if k != "today"} for a in asked] == [
        {"question": "Pump?", "verb": VERB, "slot_spec": mr.ASPECT_SPEC}]


# ── the subject, by title only ────────────────────────────────────────────────────────────────

def test_a_title_is_found_only_as_whole_words():
    titles = Titles({PROC: "Pump Manual", SEC: "Cache"})
    assert mr.subjects_by_title("Is the pump manually primed?", titles) == []
    assert mr.subjects_by_title("Open the pump manual", titles) == [PROC]


def test_a_one_word_title_counts_only_when_it_is_the_only_one_found():
    titles = Titles({PROC: "Pump Manual", SEC: "Cache"})
    assert mr.subjects_by_title("restore the cache", titles) == [SEC]
    assert mr.subjects_by_title("restore the cache with the pump manual", titles) == [PROC]


def test_more_titles_than_the_route_takes_is_none():
    many = {f"{DOC}-{i}": f"pump {i}" for i in range(mr._MOST + 1)}
    question = " ".join(many.values())
    assert mr.subjects_by_title(question, Titles(many)) == []
    assert mr.subjects_by_title(question, Titles(dict(list(many.items())[:mr._MOST]))) == list(many)[:mr._MOST]


def test_the_titles_are_read_only_under_the_markup_sources_prefixes():
    titles = Titles({})
    mr.subjects_by_title("Pump", titles)
    [(cypher, params)] = titles.asked
    assert cypher == mr.TITLES and params["question"] == "pump" and params["limit"] == mr._MOST + 1
    assert params["prefixes"] and all(p.startswith("http") for p in params["prefixes"])


def test_a_store_that_does_not_answer_is_a_503_that_quotes_nothing(capsys):
    with pytest.raises(HTTPException) as e:
        mr.subjects_by_title("Pump", Titles(RuntimeError("SECRET-STORE")))
    assert (e.value.status_code, e.value.detail) == (503, mr.walks.STORE_OUT)
    assert "SECRET-STORE" not in capsys.readouterr().out


# ── which bodies are routed ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("routed_on, walks_on, body, yes", [
    (True, True, {"routed_verb_iri": VERB, "user_query": "q"}, True),
    (True, True, {"routed_verb_iri": "http://invincible-agent/mesh#queryKnowledgeGraph", "user_query": "q"}, True),
    (False, True, {"routed_verb_iri": VERB, "user_query": "q"}, False),
    (True, False, {"routed_verb_iri": VERB, "user_query": "q"}, False),
    (True, True, {"user_query": "q"}, False),                       # the analyst's discovery tool
    (True, True, {"routed_verb_iri": "mesh:findSafetyRules", "user_query": "q"}, False),
    (True, True, {"routed_verb_iri": VERB, "user_query": "  "}, False),
])
def test_only_the_supervisors_dispatch_of_the_verb_is_routed(monkeypatch, routed_on, walks_on, body, yes):
    monkeypatch.setattr(mr, "MANUAL_QUESTIONS_ROUTED", routed_on)
    monkeypatch.setattr(mr.walks, "MANUAL_WALKS_ENABLED", walks_on)
    assert mr.routes(body) is yes


@pytest.mark.parametrize("asked, on", [
    (None, False), ("", False), ("false", False), ("on?", False), ("0", False),
    ("true", True), (" TRUE ", True), ("1", True), ("yes", True),
])
def test_the_switch_is_on_only_when_it_is_asked_for(asked, on):
    assert mr._switched_on(asked) is on


# ── end to end, through /query_graph ──────────────────────────────────────────────────────────

def test_a_cued_question_naming_a_title_is_the_walks_own_answer(routed):
    r = routed.send()
    assert r.status_code == 200, r.text
    walk = routed.ask("steps", PROC).json()["answer"]
    assert r.json()["manual"] == {"outcome": "answered", "aspect_leg": "rule", "ask": None}
    assert (r.json()["summary"], r.json()["sources"]) == (walk["summary"], walk["sources"] or [])
    # The notice travels beside the summary as its own key, and is never folded into it.
    assert r.json()["notice"] == walk["notice"]
    assert routed.model.asked == routed.forwarded == [] and routed.searched == []
    assert {a["subject_id"] for a in routed.topaz.asked} == {ANN}


def test_two_cued_aspects_ask_which_one(routed):
    r = routed.send("What tools and how do I restore the cache from the Pump Manual?")
    manual = r.json()["manual"]
    assert (manual["outcome"], manual["aspect_leg"], manual["ask"]["slot"]) == ("choose", "ask", "aspect")
    assert [o["value"] for o in manual["ask"]["options"]] == ["steps", "tools"]
    assert manual["ask"]["message"] in r.json()["summary"]


def test_a_title_she_may_not_read_is_never_named(routed):
    routed.topaz.may = set()
    r = routed.send()
    assert r.status_code == 200 and r.json()["manual"]["outcome"] != "answered"
    assert "Pump Manual" not in r.text and PROC not in r.text


def test_off_it_forwards_to_the_agent_loop_and_asks_nothing(routed, monkeypatch):
    monkeypatch.setattr(mr, "MANUAL_QUESTIONS_ROUTED", False)
    r = routed.send()
    assert r.status_code == 200 and [f["handler"] for f in routed.forwarded] == ["query_graph"]
    assert routed.titles.asked == routed.model.asked == routed.topaz.asked == []


def test_the_analysts_lookup_still_reaches_the_agent_loop(routed):
    r = routed.send(routed_verb_iri=None)
    assert r.status_code == 200 and len(routed.forwarded) == 1 and routed.titles.asked == []


@pytest.mark.parametrize("detail", sorted(mr.SAYABLE))
def test_a_fixed_sentence_is_said_as_it_is(detail):
    assert mr.failed(detail) == {"status": "FAILED", "summary": detail}


def test_a_detail_outside_the_fixed_sentences_is_never_said(routed, monkeypatch):
    """Whatever raised it, a detail that is not one of the walks' own sentences is replaced."""
    async def raises(payload, *a, **k):
        raise HTTPException(status_code=503, detail="SECRET-DETAIL bolt://store:7687")
    monkeypatch.setattr(mr, "routed", raises)
    r = routed.send(QUESTION)
    assert (r.status_code, r.json()) == (503, {"status": "FAILED", "summary": mr.FAILED})
    assert "SECRET" not in r.text


def test_a_store_that_does_not_answer_is_a_503_not_nothing_found(routed):
    routed.titles.titles = RuntimeError("SECRET-STORE")
    r = routed.send()
    assert (r.status_code, r.json()) == (503, {"status": "FAILED", "summary": mr.walks.STORE_OUT})
    assert routed.forwarded == []


def test_the_log_says_which_leg_and_how_many_and_never_the_question(routed, capsys):
    routed.send()
    out = capsys.readouterr().out
    assert "[Engine E MANUAL ROUTE] leg=rule aspects=1 subjects=1" in out
    assert "restore the cache" not in out.lower() and "pump manual" not in out.lower()
