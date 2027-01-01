"""A person's manual question reaches `/manual_question` when MANUAL_QUESTIONS_ROUTED is on. Off by default.

The aspect comes from a rule first, then from the slot filler limited to the six names, then the
person is asked. The subject comes from the title only (architect, 2026-12-31). The end-to-end tests
post to the real `/query_graph`, which runs the real route, walk and `_can_read_document`. The
doubles sit at the edges: the stores' answers, Topaz over HTTP, the model's reply and the Restate
forward.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/test_engine_e_manual_routing.py -q
"""
from __future__ import annotations

import ast
import asyncio
import types
from pathlib import Path

import pytest

from tests.test_engine_e_manual_question import desk  # noqa: F401  (a fixture)
from tests.test_engine_e_manual_walks import (  # noqa: F401  (`engine` is a fixture)
    ANN, DOC, PROC, SEC, TERM, THEIRS, engine, main, service)

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import agent_fleet.neo4j_expert.manual_routing as mr  # noqa: E402
from agent_fleet.utils.fixed_walks import ASPECTS  # noqa: E402
from agent_fleet.utils.manual_aspects import CUES, EXAMPLES, UNCUED  # noqa: E402

VERB = "mesh:queryKnowledgeGraph"
QUESTION = "How do I restore the cache from the Pump Manual?"
PERSON = {"question_source": "person"}
REPO = Path(__file__).resolve().parents[1]


def EVERYONE(uris):
    """A gate that reads every module: the title rules alone."""
    return list(uris)


class Titles:
    """The store's answer to TITLES: every title the question holds as text, as Cypher's CONTAINS does,
    in uri order, one page of it."""

    def __init__(self, titles):
        self.titles = titles if isinstance(titles, Exception) else dict(titles)
        self.asked = []

    def __call__(self, cypher, params):
        self.asked.append((cypher, params))
        if isinstance(self.titles, Exception):
            raise self.titles
        rows = [{"uri": u, "label": t} for u, t in sorted(self.titles.items())
                if t.lower() in params["question"]]
        return rows[params["skip"]:params["skip"] + params["limit"]]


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
    s.post = lambda body: client.post("/query_graph", json=body)
    s.send = lambda question=QUESTION, **body: s.post({
        "user_query": question, "user_email": ANN, "domain": "flight test",
        "routed_verb_iri": VERB, "trace_id": "t-1", **PERSON, **body})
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


def test_every_cue_declares_a_question_it_wins_and_one_it_must_not_steal():
    cues = [p for ps in CUES.values() for p in ps]
    assert sorted(EXAMPLES) == sorted(cues)
    assert all(win.strip() and keep.strip() and win != keep for win, keep in EXAMPLES.values())


def _owner(cue):
    [aspect] = [a for a, ps in CUES.items() if cue in ps]
    return aspect


@pytest.mark.parametrize("cue", [p for ps in CUES.values() for p in ps])
def test_a_cue_wins_its_example_alone(cue):
    win, _keep = EXAMPLES[cue]
    assert mr._inside(_norm(cue), mr._words(win)), f"{cue!r} is not in its own example"
    assert mr.cued(win) == [_owner(cue)]


@pytest.mark.parametrize("cue", [p for ps in CUES.values() for p in ps])
def test_a_cue_does_not_steal_its_near_miss(cue):
    _win, keep = EXAMPLES[cue]
    assert not mr._inside(_norm(cue), mr._words(keep))
    assert _owner(cue) not in mr.cued(keep)


@pytest.mark.parametrize("question, aspects", [
    ("What are the warnings?", ["warnings"]),
    ("Any cautions?", ["warnings"]),
    ("Which tools?", ["tools"]),
    ("Give me the steps", ["steps"]),
    ("What warnings and what tools for the wheel change?", ["tools", "warnings"]),  # two: it asks
    ("Is step 3 done, with the right tool, after the warning?", []),                # singular: none
])
def test_the_aspects_own_noun_is_caught_by_rule(question, aspects):
    assert mr.cued(question) == aspects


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
    assert mr.subjects_by_title("Is the pump manually primed?", titles, readable=EVERYONE) == []
    assert mr.subjects_by_title("Open the pump manual", titles, readable=EVERYONE) == [PROC]


def test_a_one_word_title_counts_only_when_it_is_the_only_one_found():
    titles = Titles({PROC: "Pump Manual", SEC: "Cache"})
    assert mr.subjects_by_title("restore the cache", titles, readable=EVERYONE) == [SEC]
    assert mr.subjects_by_title("restore the cache with the pump manual", titles, readable=EVERYONE) == [PROC]


def test_more_titles_than_the_route_takes_is_none():
    many = {f"{DOC}-{i}": f"pump {i}" for i in range(mr._MOST + 1)}
    question = " ".join(many.values())
    assert mr.subjects_by_title(question, Titles(many), readable=EVERYONE) == []
    fewer = Titles(dict(list(many.items())[:mr._MOST]))
    assert mr.subjects_by_title(question, fewer, readable=EVERYONE) == list(many)[:mr._MOST]


def test_the_titles_are_read_only_under_the_markup_sources_prefixes():
    titles = Titles({})
    mr.subjects_by_title("Pump", titles, readable=EVERYONE)
    [(cypher, params)] = titles.asked
    assert cypher == mr.TITLES and params["question"] == "pump"
    assert (params["skip"], params["limit"]) == (0, mr._PAGE) and "ORDER BY a.uri SKIP $skip" in cypher
    assert params["prefixes"] and all(p.startswith("http") for p in params["prefixes"])


def test_a_store_that_does_not_answer_is_a_503_that_quotes_nothing(capsys):
    with pytest.raises(HTTPException) as e:
        mr.subjects_by_title("Pump", Titles(RuntimeError("SECRET-STORE")), readable=EVERYONE)
    assert (e.value.status_code, e.value.detail) == (503, mr.walks.STORE_OUT)
    assert "SECRET-STORE" not in capsys.readouterr().out


# ── which bodies are routed ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("routed_on, walks_on, body, yes", [
    (True, True, {"routed_verb_iri": VERB, "user_query": "q", **PERSON}, True),
    (True, True, {"routed_verb_iri": "http://invincible-agent/mesh#queryKnowledgeGraph", "user_query": "q",
                  **PERSON}, True),
    (False, True, {"routed_verb_iri": VERB, "user_query": "q", **PERSON}, False),
    (True, False, {"routed_verb_iri": VERB, "user_query": "q", **PERSON}, False),
    (True, True, {"user_query": "q", **PERSON}, False),            # the analyst's discovery tool
    (True, True, {"routed_verb_iri": "mesh:findSafetyRules", "user_query": "q", **PERSON}, False),
    (True, True, {"routed_verb_iri": VERB, "user_query": "  ", **PERSON}, False),
    (True, True, {"routed_verb_iri": VERB, "user_query": "q"}, False),  # no word that it is a person's
    (True, True, {"routed_verb_iri": VERB, "user_query": "q", "question_source": "workflow"}, False),
    (True, True, {"routed_verb_iri": VERB, "user_query": "q", "question_source": "Person"}, False),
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


# ── only a person's question: a workflow step never takes the route ──────────────────────────

def _supervisor_bodies(path):
    """Every dict literal in `path` that names `routed_verb_iri`, as {key: constant or None}."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
            if "routed_verb_iri" in keys:
                yield {k: (v.value if isinstance(v, ast.Constant) else None) for k, v in zip(keys, node.values)}


def test_no_supervisor_literal_says_it_is_a_persons_question():
    """The marker is set after the literal, and only for a person (rev-c, #1031 at cf9bc961)."""
    bodies = list(_supervisor_bodies(REPO / "src" / "iagent" / "defs" / "dynamic_supervisor.py"))
    assert bodies and all(mr.QUESTION_SOURCE not in b for b in bodies)


def _dispatched(monkeypatch, who):
    """The body the real `execute_subtask` sends for a run launched with `user_email=who`, off the wire."""
    from tests.identity.test_the_dispatch_forwards_the_caller import _drive
    engine_calls, _, _ = _drive(monkeypatch, user_email=who, verb=VERB)
    [(_url, _headers, body)] = engine_calls
    return body


def test_the_supervisor_says_a_persons_question_in_engine_es_own_words(monkeypatch):
    who = "alice@example.com"
    body = _dispatched(monkeypatch, who)
    assert body[mr.QUESTION_SOURCE] == mr.PERSON and body["user_email"] == who
    monkeypatch.setattr(mr, "MANUAL_QUESTIONS_ROUTED", True)
    monkeypatch.setattr(mr.walks, "MANUAL_WALKS_ENABLED", True)
    assert mr.routes(body) is True


@pytest.mark.parametrize("who", ["", "   ", "svc:supervisor", "SVC:other"])
def test_a_run_with_no_person_never_says_it_and_reaches_the_agent_loop(routed, monkeypatch, who):
    body = _dispatched(monkeypatch, who)
    assert mr.QUESTION_SOURCE not in body and body["routed_verb_iri"] == VERB
    assert mr.routes(body) is False
    r = routed.post(body)
    assert r.status_code == 200 and [f["handler"] for f in routed.forwarded] == ["query_graph"]
    assert routed.titles.asked == routed.model.asked == []


def test_no_workflow_step_says_it_is_a_persons_question():
    executor = REPO / "agent_fleet" / "restate_analyst" / "spo_step_executor.py"
    assert list(_supervisor_bodies(executor))  # the census found the step's body
    assert mr.QUESTION_SOURCE not in executor.read_text(encoding="utf-8")


def test_a_workflow_steps_own_body_reaches_the_agent_loop(routed, monkeypatch):
    """The body `dispatch_spo_step` builds, read off the wire, even with a step intent that reads as a question."""
    from agent_fleet.restate_analyst import spo_step_executor as spo
    sent = []

    def post(_endpoint, **kw):
        sent.append(kw["payload"])
        return types.SimpleNamespace(status_code=200, json=lambda: {}, raise_for_status=lambda: None)

    monkeypatch.setattr(spo, "post_engine_run", post)
    spo.dispatch_spo_step({"verb_iri": VERB, "endpoint_url": "http://engine-e/query_graph"}, PROC,
                          {"authz_id": ANN, "entitled_domains": ["MAINTENANCE"]}, rendered_intent=QUESTION)
    [body] = sent
    assert (body["routed_verb_iri"], body["user_query"]) == (VERB, QUESTION)
    assert mr.routes(body) is False and mr.routes({**body, **PERSON}) is True  # the marker alone decides
    r = routed.post(body)
    assert r.status_code == 200 and [f["handler"] for f in routed.forwarded] == ["query_graph"]
    assert routed.titles.asked == routed.model.asked == routed.topaz.asked == []


# ── the titles count only what she may read (saf, 2026-12-31) ─────────────────────────────────

def _route_lines(out):
    return [line for line in out.splitlines() if line.startswith("[Engine E MANUAL ROUTE]")]


def test_a_withheld_title_does_not_unseat_a_one_word_title(routed, capsys):
    """"Pump" is the only title she may read. The withheld "Warm Copy" must not make it one of two."""
    question = "How do I restore the cache from the pump in the warm copy?"
    routed.topaz.may = {DOC}
    replies = []
    for titles in ({PROC: "Pump"}, {PROC: "Pump", THEIRS: "Warm Copy"}):
        routed.titles = Titles(titles)
        capsys.readouterr()
        r = routed.send(question)
        assert r.status_code == 200, r.text
        replies.append((r.json(), _route_lines(capsys.readouterr().out)))
    assert replies[0] == replies[1]
    assert replies[0][0]["manual"]["outcome"] == "answered"
    assert replies[0][1] == ["[Engine E MANUAL ROUTE] leg=rule aspects=1 subjects=1"]


def test_a_withheld_title_does_not_push_the_count_over_the_limit(monkeypatch, capsys):
    many = {f"{DOC}-{i}": f"pump {i}" for i in range(mr._MOST)}
    withheld = f"{DOC}-x"
    question = "How do I fit " + " ".join([*many.values(), "pump x"]) + "?"
    asked = []

    def route(request):
        asked.append(list(request.subjects))
        return {"outcome": "choose", "ask": {"subjects": list(request.subjects)}, "answer": {}}

    monkeypatch.setattr(mr.mq, "manual_question", route)
    hers = lambda uris: [u for u in uris if u != withheld]  # noqa: E731
    replies = []
    for titles in (many, {**many, withheld: "pump x"}):
        capsys.readouterr()
        reply = asyncio.run(mr.routed({"user_query": question, "routed_verb_iri": VERB, "user_email": ANN},
                                      read=Titles(titles), readable=hers))
        replies.append((reply, _route_lines(capsys.readouterr().out)))
    assert replies[0] == replies[1] and asked == [sorted(many)] * 2
    assert replies[0][1] == ["[Engine E MANUAL ROUTE] leg=rule aspects=1 subjects=10"]


def test_titles_past_the_first_page_are_read_and_the_reading_stops_past_the_limit():
    near = {f"{DOC}-a{i:03d}": "pump" for i in range(mr._PAGE + 5)}  # text, never whole words
    titles = Titles({**near, f"{DOC}-z": "valve manual"})
    assert mr.subjects_by_title("open the pumps and the valve manual", titles, readable=EVERYONE) == [f"{DOC}-z"]
    assert [p["skip"] for _c, p in titles.asked] == [0, mr._PAGE]
    many = Titles({f"{DOC}-{i:03d}": f"pump {i}" for i in range(2 * mr._PAGE)})
    question = " ".join(f"pump {i}" for i in range(2 * mr._PAGE))
    assert mr.subjects_by_title(question, many, readable=EVERYONE) == []
    assert [p["skip"] for _c, p in many.asked] == [0]  # more than the route takes: no further page


def test_a_store_that_ignores_the_page_is_read_once_more_and_no_further():
    titles = lambda _c, _p: [{"uri": PROC, "label": "Pump Manual"}] * mr._PAGE  # noqa: E731
    assert mr.subjects_by_title("open the pump manual", titles, readable=EVERYONE) == [PROC]


def test_a_module_with_no_source_is_no_subject(routed):
    ask = lambda: mr.subjects_by_title("open the pump manual", Titles({PROC: "Pump Manual"}), caller=ANN)
    assert ask() == [PROC]
    [node] = [n for n in routed.store.nodes if n["id"] == PROC]
    node["doc_id"] = None
    assert ask() == []


def test_an_eleventh_title_on_the_next_page_is_counted():
    pad = {f"{DOC}-b{i:03d}": "pump" for i in range(mr._PAGE - mr._MOST)}  # text, never whole words
    ten = {f"{DOC}-a{i:03d}": f"valve {i}" for i in range(mr._MOST)}
    titles = Titles({**ten, **pad, f"{DOC}-z": "valve z"})
    question = "the pumps " + " ".join([*ten.values(), "valve z"])
    assert mr.subjects_by_title(question, titles, readable=EVERYONE) == []


def test_no_caller_names_no_subject_and_asks_nobody(routed):
    assert mr.subjects_by_title("open the pump manual", Titles({PROC: "Pump Manual"})) == []
    assert routed.topaz.asked == []


def test_a_gate_that_cannot_answer_is_a_503_before_anything_is_said(routed, capsys):
    routed.topaz.out = "unreachable"
    r = routed.send()
    assert (r.status_code, r.json()) == (503, {"status": "FAILED", "summary": mr.walks.AUTHORIZER_OUT})
    assert routed.forwarded == [] and _route_lines(capsys.readouterr().out) == []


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
