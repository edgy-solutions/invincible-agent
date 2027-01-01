"""ENGINE E'S FIXED WALKS: behind a switch that is off, gated as the person, with one refusal.

Every request goes through the real route, the real walk, the real reader and the real
`_can_read_document`. The doubles are at the two edges: what the store answers (the piece graph
reader's own `Store`) and what Topaz answers over HTTP. So a gate that is not asked, or is asked about
somebody else, changes what these tests see. Not Neo4j and not Topaz: no network here.

What only a person can check before the switch goes on is listed in `manual_walks.py`.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/test_engine_e_manual_walks.py -q
"""
from __future__ import annotations

import ast
import json
import types
from pathlib import Path

import httpx
import pytest

from tests.conftest import stub_modules
from tests.docs.test_the_piece_graph_reader import DOC, EDGES, OTHER, PROC, SEC, Store, row

_stub = types.ModuleType("baml_client")
_stub.b = types.SimpleNamespace(with_options=lambda **_k: None)
pytest.importorskip("baml_py")
with stub_modules({"baml_client": _stub}):
    import agent_fleet.neo4j_expert.main as main
    import agent_fleet.neo4j_expert.manual_walks as mw
    import agent_fleet.neo4j_expert.service as service

from fastapi.testclient import TestClient  # noqa: E402

ENGINE = Path(__file__).resolve().parents[1] / "agent_fleet" / "neo4j_expert"
ANN = "ann@example.test"
TERM = f"{DOC}_terms__term-001"
THEIRS = f"{OTHER}_terms__term-001"
STEP = f"{PROC}__step-002"
SUB = f"{PROC}__step-002-001"
WARN = f"{SEC}__warning-001"


class Topaz:
    """The directory check, over HTTP. `may` says which documents ann reads; nobody else reads any."""

    def __init__(self, may):
        self.may, self.asked, self.out = may, [], None

    def post(self, url, json, timeout):
        self.asked.append(json)
        request = httpx.Request("POST", url)
        down = self.out(json["object_id"]) if callable(self.out) else self.out
        if down == "unreachable":
            raise httpx.ConnectError("SECRET-TOPAZ", request=request)
        if down == "malformed":
            return httpx.Response(200, json={"check": "no"}, request=request)
        if down:
            return httpx.Response(down, json={}, request=request)
        yes = json["subject_id"] == ANN and json["object_id"] in self.may
        return httpx.Response(200, json={"check": yes}, request=request)


@pytest.fixture
def engine(monkeypatch):
    """`ask(aspect, *ids)` posts to the route, switched on, with ENABLE_AGENTIC_AUTH off."""
    s = types.SimpleNamespace(store=Store(), topaz=Topaz({DOC, OTHER}), opened=0, closed=0)

    class Driver:
        def __init__(self):
            s.opened += 1

        def close(self):
            s.closed += 1

    client = TestClient(main.app)  # not entered: the lifespan would register the engine
    monkeypatch.setattr(service, "ENABLE_AGENTIC_AUTH", False)
    monkeypatch.setattr(service.httpx, "post", s.topaz.post)
    monkeypatch.setattr(mw, "MANUAL_WALKS_ENABLED", True)
    monkeypatch.setattr(mw, "get_neo4j_driver", Driver)
    monkeypatch.setattr(mw, "read_rows", lambda _driver, cypher, params, _s: s.store(cypher, params))
    s.ask = lambda aspect, *ids, who=ANN: client.post(
        "/manual_walk", json={"aspect": aspect, "entry_ids": list(ids), "user_email": who})
    return s


def tails(ids):
    return [i.rsplit("__", 1)[-1] for i in ids]


def steps(reply):
    return tails(v["id"] for v in reply.json()["steps"])


# ── the switch ─────────────────────────────────────────────────────────────────────────────────

def test_off_it_answers_404_and_asks_nobody(engine, monkeypatch):
    monkeypatch.setattr(mw, "MANUAL_WALKS_ENABLED", False)
    r = engine.ask("steps", PROC)
    assert (r.status_code, r.json()) == (404, {"detail": "Not Found"})
    assert engine.store.asked == engine.topaz.asked == [] and engine.opened == 0


@pytest.mark.parametrize("asked, sub_steps, on", [
    (None, True, False), ("", True, False), ("false", True, False), ("on?", True, False),
    ("true", True, True), (" TRUE ", True, True), ("1", True, True),
    ("true", False, False),
])
def test_it_is_on_only_when_asked_for_and_the_walk_reaches_sub_steps(asked, sub_steps, on):
    assert mw._switched_on(asked, sub_steps) is on


def test_the_sub_step_check_says_what_the_walk_does(engine):
    """`_SUB_STEPS` is read off a field's name, so it is held to the walk's own behaviour."""
    shown = engine.ask("steps", PROC)
    assert (tails([SUB])[0] in steps(shown)) is mw._SUB_STEPS
    if mw._SUB_STEPS:
        assert {v["id"]: v["parent"] for v in shown.json()["steps"]}[SUB] == STEP


def test_nothing_offers_it_to_a_model_or_the_router():
    """It is a route and no more: not in a registration, a prompt, a tool or the Restate service."""
    calls = [ast.unparse(n) for n in ast.walk(ast.parse((ENGINE / "main.py").read_text(encoding="utf-8")))
             if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "register_engine_to_mesh"]
    assert calls
    others = [p.read_text(encoding="utf-8") for p in ENGINE.glob("*.py")
              if p.name not in ("main.py", "manual_walks.py", "manual_question.py", "manual_routing.py")]
    assert not [t for t in calls + others if "manual_walk" in t or "manual_question" in t]


def test_the_routing_module_is_a_route_and_no_more():
    """manual_routing.py (lane 74, the architect's order of 12-31) sends a person's question to
    /manual_question's order when its switch is on. It may name the walks; it registers nothing,
    offers no tool and is no Restate service. Its one model call is Engine E's slot filler, given
    the question and the six aspect names (tests/test_engine_e_manual_routing.py)."""
    text = (ENGINE / "manual_routing.py").read_text(encoding="utf-8")
    for forbidden in ("register_engine_to_mesh", "restate.Service", "@tool", "Tool(", "tools=["):
        assert forbidden not in text, forbidden


@pytest.mark.parametrize("aspect, entry, said", [
    ("steps", PROC, True), ("tools", PROC, True), ("warnings", SEC, True), ("contents", SEC, None), ("meaning", TERM, False)])
def test_no_number_is_read_for_a_piece_so_an_answer_with_warnings_says_so(engine, aspect, entry, said):
    reply = engine.ask(aspect, entry).json()
    said = any(p["kind"] == "warning" for p in reply["pieces"]) if said is None else said
    assert reply["notes"] == ([mw.WARNINGS_UNCHECKED] if said else [])


# ── the gate ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("aspect, ids", [
    ("steps", [PROC]), ("tools", [PROC]), ("warnings", [SEC]), ("contents", [SEC]),
    ("meaning", [TERM]), ("difference", [TERM, THEIRS]),
])
def test_every_aspect_is_served_to_a_reader_and_refused_to_anyone_else(engine, aspect, ids):
    """The control is the first half. An allow-all in the gate's place fails the second."""
    served = engine.ask(aspect, *ids)
    assert served.status_code == 200 and served.json()["pieces"]
    assert engine.ask(aspect, *ids, who="bob@example.test").status_code == 404
    engine.topaz.may = set()
    assert engine.ask(aspect, *ids).status_code == 404
    assert engine.opened == engine.closed == 3


def test_topaz_is_asked_as_the_person_about_each_document(engine):
    engine.ask("meaning", TERM)
    assert {tuple(sorted(a.items())) for a in engine.topaz.asked} == {tuple(sorted({
        "object_type": "document", "object_id": d, "relation": "can_read",
        "subject_type": "user", "subject_id": ANN}.items())) for d in (DOC, OTHER)}


def test_a_withheld_document_is_counted_and_never_named(engine):
    engine.topaz.may = {DOC}
    r = engine.ask("meaning", TERM)
    assert [p["id"] for p in r.json()["pieces"]] == [TERM]
    assert r.json()["notice"] == {
        "withheld_sources": 1, "warning_withheld": False, "value_contested": True}
    assert OTHER not in r.text and r.json()["conflicts"] == []


@pytest.mark.parametrize("change", [
    {"doc_id": PROC}, {"doc_id": None}, {"review_status": "rejected"},
], ids=["a document she may not read", "no document", "rejected"])
def test_nothing_behind_a_withheld_step_is_served(engine, change):
    """saf's table on the reader, here through the route."""
    engine.store = Store(change={STEP: change})
    r = engine.ask("steps", PROC)
    assert steps(r) == ["step-001", "step-003"] and STEP not in r.text


def test_a_step_comes_with_its_warnings(engine):
    r = engine.ask("steps", PROC).json()
    assert all(WARN in v["warnings"] for v in r["steps"])
    assert {p["id"]: p["warning_type"] for p in r["pieces"]}[WARN] == "warning"


@pytest.mark.parametrize("change", [{"found_by": "model"}, {"doc_id": None}],
                         ids=["not reviewed", "no document"])
def test_a_withheld_warning_is_said(engine, change):
    """The reader is told that a safety warning exists which they were not shown."""
    engine.store = Store(change={WARN: change})
    r = engine.ask("steps", PROC)
    assert r.status_code == 200 and WARN not in r.text
    assert r.json()["notice"]["warning_withheld"] is True


# ── one refusal ────────────────────────────────────────────────────────────────────────────────

def _theirs(piece_id):
    return row(piece_id, "term", 7, "theirs", attr_term="Theirs") | {"doc_id": OTHER}


TWIN = row(TERM, "term", 7, "another", attr_term="Warm copy")
LONG = f"{OTHER}_".ljust(512, "x")
REFUSALS = {
    "absent": ("meaning", ["nowhere"], {}),
    "an empty id": ("meaning", [""], {}),
    "an id with a space": ("meaning", [f"{OTHER}_a b"], {}),
    "an id with a space, withheld": ("meaning", [f"{OTHER}_a b"], {"extra": [_theirs(f"{OTHER}_a b")]}),
    "an id with a line end": ("meaning", [f"{TERM}\n"], {}),
    "an id too long": ("meaning", ["x" * 513], {}),
    "an id too long, withheld": ("meaning", ["x" * 513], {"extra": [_theirs("x" * 513)]}),
    "longer than a document's name, and absent": ("meaning", ["x" * 512], {}),
    "longer than a document's name, and withheld": ("meaning", [LONG], {"extra": [_theirs(LONG)]}),
    "in a document whose name is too long": ("meaning", ["x" * 300 + "_t"], {"extra": [
        _theirs("x" * 300 + "_t") | {"doc_id": "x" * 300}]}),
    "one of two with a space": ("difference", [TERM, "x y"], {}),
    "a document id with a space": ("meaning", [TERM], {"change": {TERM: {"doc_id": "a b"}}}),
    "a document id too long": ("meaning", [TERM], {"change": {TERM: {"doc_id": "x" * 257}}}),
    "a canonical node": ("meaning", ["canon-warm-copy"], {}),
    "withheld": ("meaning", [THEIRS], {}),
    "withheld, and of the wrong kind": ("steps", [THEIRS], {}),
    "readable, of the wrong kind": ("steps", [TERM], {}),
    "no document": ("meaning", [TERM], {"change": {TERM: {"doc_id": None}}}),
    "rejected": ("meaning", [TERM], {"change": {TERM: {"review_status": "rejected"}}}),
    "not reviewed": ("meaning", [TERM], {"change": {TERM: {"found_by": "model"}}}),
    "broken": ("meaning", [TERM], {"change": {TERM: {"kind": "hazard"}}}),
    "broken, in a document she may not read": ("meaning", [THEIRS], {"change": {THEIRS: {"kind": None}}}),
    "two under one id": ("meaning", [TERM], {"extra": [TWIN]}),
    "one of two absent": ("difference", [TERM, "nowhere"], {}),
    "one of two withheld": ("difference", [TERM, THEIRS], {}),
    "one of two broken": ("difference", [TERM, THEIRS], {"change": {THEIRS: {"kind": None}}}),
    "an unknown aspect": ("everything", [TERM], {}),
    "too few": ("difference", [TERM], {}),
    "none": ("meaning", [], {}),
}
#: Refused before any entry is read, whatever the store holds, so an outage changes nothing.
NOT_ASKABLE = {c for c in REFUSALS if c.startswith("an id ")} | {"one of two with a space"}
BEFORE_ANY_READ = {"an empty id", "an unknown aspect", "too few", "none"} | NOT_ASKABLE
BROKEN = {"in a document whose name is too long", "a document id with a space", "a document id too long", "broken", "broken, in a document she may not read", "two under one id", "one of two broken"}


def _by_its_own_rule(document):
    """The authorizer answers an id with whitespace in it, or a longer one than 256, with an error."""
    return 400 if len(document) > 256 or any(c.isspace() for c in document) else None


@pytest.mark.parametrize("case", REFUSALS)
def test_every_refusal_is_the_same_answer(engine, capfd, case):
    """The log may say that an entry was broken. It names neither the entry nor the person."""
    aspect, ids, held = REFUSALS[case]
    engine.store, engine.topaz.may, engine.topaz.out = Store(**held), {DOC}, _by_its_own_rule
    r = engine.ask(aspect, *ids)
    assert (r.status_code, r.content) == (404, b'{"detail":"%s"}' % mw.REFUSED.encode())
    said = "".join(capfd.readouterr())
    assert not [s for s in (ANN, *ids) if s and s in said]
    assert ("not a piece" in said) is (case in BROKEN)
    if case in BEFORE_ANY_READ:
        assert engine.store.asked == engine.topaz.asked == []


def test_an_id_longer_than_a_documents_name_is_served(engine):
    longest = f"{DOC}_".ljust(512, "x")
    engine.store = Store(extra=[row(longest, "term", 7, "t", attr_term="t")])
    engine.topaz.out = _by_its_own_rule
    assert [p["id"] for p in engine.ask("meaning", longest).json()["pieces"]] == [longest]


@pytest.mark.parametrize("down", ["unreachable", "malformed", 500, 401])
@pytest.mark.parametrize("case", ["served", *(c for c in REFUSALS if c not in BEFORE_ANY_READ)])
def test_an_authorizer_outage_is_the_same_503_whether_or_not_the_entry_is_there(engine, case, down):
    aspect, ids, held = {**REFUSALS, "served": ("steps", [PROC], {})}[case]
    engine.store, engine.topaz.out = Store(**held), down
    r = engine.ask(aspect, *ids)
    assert (r.status_code, r.json()) == (503, {"detail": mw.AUTHORIZER_OUT})
    assert len(engine.topaz.asked) == 1  # the walk is lost, so nothing waits out a second timeout


def test_an_outage_part_way_is_not_a_shorter_answer(engine):
    engine.topaz.out = lambda document: "unreachable" if document == OTHER else None
    assert engine.ask("meaning", TERM).status_code == 503


@pytest.mark.parametrize("who", ["", "   "])
def test_a_request_that_names_nobody_reads_nothing(engine, who):
    r = engine.ask("steps", PROC, who=who)
    assert (r.status_code, r.json()) == (400, {"detail": mw.CALLER_REQUIRED})
    assert engine.store.asked == engine.topaz.asked == []


FIRST = {  # what "difference" can be handed first, none of which may be shown
    "missing": ("nowhere", {}),
    "withheld": (THEIRS, {}),
    "rejected": (THEIRS, {THEIRS: {"review_status": "rejected"}}),
    "not reviewed": (THEIRS, {THEIRS: {"found_by": "model"}}),
    "of the wrong kind": (SEC, {}),
    "broken": (THEIRS, {THEIRS: {"kind": None}}),
}
READABLE = {"rejected", "not reviewed"}  # so that the review is what refuses them, and not the gate


@pytest.mark.parametrize("first", FIRST)
@pytest.mark.parametrize("second", ["an id the authorizer refuses", "a readable term", "a broken neighbour",
                                    "an outage from the second question on"])
def test_the_second_entry_cannot_say_whether_the_first_is_there(engine, first, second):
    """`walk` stops at a missing entry and goes on past a withheld one, so both are settled first."""
    first_id, change = FIRST[first]
    store = Store(change=change)
    engine.topaz.may = {DOC, OTHER} if first in READABLE else {DOC}
    second_id, status = (TERM, 404)
    if second == "an id the authorizer refuses":
        second_id, status = "x-y", 503
        engine.topaz.out = lambda document: 400 if document == "x-y" else None
    elif second == "an outage from the second question on":
        status = 503
        engine.topaz.out = lambda _document: "unreachable" if len(engine.topaz.asked) > 1 else None

    def held(cypher, params):
        if second == "a broken neighbour" and params["id"] == TERM and "(b)" in cypher:
            return [{"labels": ["Piece"], "id": None}]
        return store(cypher, params)

    engine.store = held
    r = engine.ask("difference", first_id, second_id)
    assert (r.status_code, r.json()) == (
        status, {"detail": mw.AUTHORIZER_OUT if status == 503 else mw.REFUSED})
    assert len(engine.topaz.asked) == 2
    assert [params["id"] for _c, params in store.asked] == [first_id, second_id]  # and nothing around them


# ── how long it took ───────────────────────────────────────────────────────────────────────────

def said(capfd):
    lines = [x for x in "".join(capfd.readouterr()).splitlines() if x.startswith("[Engine E WALK] ")]
    assert len(lines) == 1, lines
    return json.loads(lines[0].removeprefix("[Engine E WALK] "))


def test_a_walk_says_how_long_it_took_and_where(engine, capfd, monkeypatch):
    """The clock moves only at the two edges: 20 ms a read and 3 ms a question."""
    now = [100.0]
    monkeypatch.setattr(mw, "time", types.SimpleNamespace(perf_counter=lambda: now[0]))
    store, post = engine.store, engine.topaz.post

    def read(cypher, params):
        now[0] += 0.020
        return store(cypher, params)

    def ask(*a, **kw):
        now[0] += 0.003
        return post(*a, **kw)

    engine.store = read
    monkeypatch.setattr(service.httpx, "post", ask)
    r = engine.ask("meaning", TERM)
    line = said(capfd)
    reads, questions = len(store.asked), len(engine.topaz.asked)
    assert reads > 1 and questions == 2
    assert line == {
        "aspect": "meaning", "outcome": "served", "elapsed_ms": 20 * reads + 3 * questions,
        "store_ms": 20 * reads, "store_reads": reads,
        "authorizer_ms": 3 * questions, "authorizer_questions": questions,
        "pieces": len(r.json()["pieces"])}


@pytest.mark.parametrize("case", [c for c in REFUSALS if c not in BEFORE_ANY_READ])
def test_the_time_line_of_a_refusal_does_not_say_why(engine, capfd, case):
    aspect, ids, held = REFUSALS[case]
    engine.store, engine.topaz.may = Store(**held), {DOC}
    engine.ask(aspect, *ids)
    line = said(capfd)
    assert {k: v for k, v in line.items() if not k.endswith("_ms")} == {
        "aspect": aspect, "outcome": "refused", "store_reads": len(ids),
        "authorizer_questions": len(ids), "pieces": 0}


@pytest.mark.parametrize("ask, down, outcome", [
    (("SECRET-ASPECT", TERM), None, "refused"),
    (("steps", PROC), "topaz", "authorizer_out"),
    (("steps", PROC), "store", "store_out"),
    (("steps", PROC), "a defect", "failed"),
])
def test_a_walk_that_gives_no_answer_still_says_how_long_it_took(engine, capfd, monkeypatch, ask, down, outcome):
    def broken(*_a):
        raise ConnectionError("SECRET-HOST")

    if down == "topaz":
        engine.topaz.out = "unreachable"
    elif down == "store":
        engine.store = broken
    elif down == "a defect":
        monkeypatch.setattr(mw, "_reply", broken)
    if down == "a defect":
        with pytest.raises(ConnectionError):
            engine.ask(*ask)
    else:
        engine.ask(*ask)
    line = said(capfd)
    assert line["outcome"] == outcome and line["pieces"] == 0
    assert line["aspect"] == ("steps" if down else "unknown")
    assert not [v for v in line.values() if isinstance(v, str) and v not in ("unknown", "steps", outcome)]


def test_with_the_switch_off_there_is_no_walk_to_time(engine, capfd, monkeypatch):
    monkeypatch.setattr(mw, "MANUAL_WALKS_ENABLED", False)
    engine.ask("steps", PROC)
    assert "WALK" not in "".join(capfd.readouterr())


# ── the store ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entry", [TERM, THEIRS, "nowhere"])
def test_a_store_that_is_down_is_a_503_and_says_nothing(engine, capfd, entry):
    def down(_cypher, _params):
        raise ConnectionError("SECRET-HOST")

    engine.store, engine.topaz.may = down, {DOC}
    r = engine.ask("meaning", entry)
    assert (r.status_code, r.json()) == (503, {"detail": mw.STORE_OUT})
    out = "".join(capfd.readouterr())
    assert "a manual walk was not read" in out
    assert not [s for s in ("SECRET", ANN, DOC, OTHER, "nowhere") if s in out + r.text]
    assert engine.closed == 1


def test_a_broken_neighbour_is_a_503_and_not_a_step_without_its_warning(engine, capfd):
    engine.store = Store(change={WARN: {"kind": "hazard"}})
    r = engine.ask("steps", PROC)
    assert r.status_code == 503
    assert DOC not in r.text + "".join(capfd.readouterr())


# ── review ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("change", [{}, {"review_status": "approved"}, {"review_status": "proposed"}],
                         ids=["no stamp", "approved", "proposed"])
def test_a_piece_that_needs_review_is_withheld_until_the_ledger_is_read(engine, change):
    """A stamp is from the ingest. The ledger may have rejected the piece since (page B, R1)."""
    tool = f"{PROC}__step-001__tool-001"
    engine.store = Store(change={tool: change})
    r = engine.ask("tools", PROC)
    assert tool not in r.text and r.json()["notice"]["withheld_sources"] == 1
    engine.store = Store(change={tool: {"found_by": "structure", "review_required": False}})
    assert tool in engine.ask("tools", PROC).text


def test_a_rejected_piece_is_dropped_and_not_counted(engine):
    engine.store = Store(change={STEP: {"review_status": "rejected"}}, edges=[
        e for e in EDGES if e[1] != "REQUIRES_TOOL"])
    assert engine.ask("steps", PROC).json()["notice"]["withheld_sources"] == 0
