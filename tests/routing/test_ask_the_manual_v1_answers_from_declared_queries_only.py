"""Engine O's `POST /ask_the_manual`, version 1: declared queries only, no model, behind a flag that
is OFF.

WHAT IT IS. A question the deployment DECLARED (`policy/overlays/*/manual_questions.yaml`) is
answered from declared-query verbs (`verbs/*.yaml`) through the SAME helper `/declared_query` uses
(`_run_declared_query`: the verified caller, the capability, each module the answer reads). The text
returned is the graph's own literal; no model is called, and no Python names the manual, a verb, a
question or a module code.

WHAT IS REAL: the route, the helper, the verb registry and the questions file read from the real
policy tree, the selects, `execute_sparql`'s scope wrap, `_directory_check` down to `httpx.post`, the
RS256 token path. WHAT IS A DOUBLE: Jena (answers from the committed fixture
`tests/fixtures/s1000d_mrad/mrad.ttl`) and Topaz -- both IMPORTED from #627's seal
(`test_the_declared_query_route_checks_the_person_and_each_module.py`), not rebuilt. That seal owns
the helper's checks; the arms here are one each, through the new route.

THE TEN (docs/measurements/2026-10-25-ask-the-manual-mrad-arr-0417.md), run over the fixture: the
count of questions whose source answer is present in the card is asserted below as the number
that was MEASURED (`TEN`), not as 10. The misses, and why:
  * q3 (when do I replace, and with what?): the condition ("Replace array module.") is returned,
    the two modules it sends the mechanic to are NOT. `s1000d_isolation_steps` does not read the
    answer's `mil:refersToDataModule`, and its projection is the spec's. The modules are in the
    walk's `remove_install`, a different verb: a question names one verb. (q2 and q3 are
    `procedure` questions, so their cards lead with the warnings of those two modules, each with
    its dmc. That is a warning list, not q3's answer, and the count reads `answer` only.)
  * q5 (what tools?): the part number (ODM-SE-0001) and the two procedure modules are returned, the
    tool's NAME ("array module extraction tool") is NOT. The walk's `tools` select projects the
    part number only; the name is on the tool node (`mil:hasName`) and no declared select reads it.
    (The name is in the step text of q4, which is another question.)
  Everything else (q1, q2, q4, q6, q7, q8, q9, q10) carries its source answer. q9 is mapped to
  both `ipd` (the ICN) and `ipd_items` (the figure title), because neither select holds both.

Run: uv run pytest tests/routing/test_ask_the_manual_v1_answers_from_declared_queries_only.py
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

import httpx
import pytest
import rdflib
from rdflib import RDF, RDFS, URIRef

from agent_fleet.ontology_service import main as eo
from agent_fleet.utils.declared_query import load_query_verbs, policy_root, verb_dirs
from agent_fleet.utils.manual_questions import (
    WARNINGS_SELECT, ManualQuestionsError, load_manual_questions, question_files)
from tests.routing.test_engine_o_binds_the_verified_caller import (  # noqa: F401 -- fixtures
    ALICE, BOB, _bearer, _forged, _unsigned, client, mesh,
)
from tests.routing.test_the_declared_query_route_checks_the_person_and_each_module import (  # noqa: F401 -- jena is a fixture
    MODULES, RUNNER, _may_read, _may_walk, _topaz, jena,
)
from tests.routing.test_the_declared_query_route_checks_the_person_and_each_module import (
    _ask as _declared_query_ask,
)
from agent_fleet.ontology_service import caller_binding as cb
from tests.test_a_declared_query_walks_the_manual import _DOMAIN_NAMES, _code_words, _function
from tests.test_the_fault_walk_reads_through_the_domain_scope import (
    INSTANCES, MIL, PARAMS, _dataset, _Jena)

REPO = Path(__file__).resolve().parents[2]
TTL = REPO / "tests" / "fixtures" / "s1000d_mrad" / "mrad.ttl"
NO_WARNINGS_NOTE = "None in the required-safety section"
DM = "ODMRAD-A-34-10-01-00A-{}-A".format
FI, RM, INS, IPD, PLAN = DM("421A"), DM("520A"), DM("720A"), DM("941A"), DM("320A")
REMOVE_STEPS = ["Open the array access panel at the reported array module position.",
                "Disconnect the array module connector.",
                "Remove the two mounting screws using the array module extraction tool, ODM-SE-0001.",
                "Withdraw the array module from its position."]
INSTALL_STEPS = ["Position the replacement array module, ODM-AM-0001, in the open array module position.",
                 "Install the two mounting screws using the array module extraction tool, ODM-SE-0001.",
                 "Connect the array module connector; confirm the connector gasket seats fully.",
                 "Restore power to the array.",
                 "Run BIT; confirm MRAD-ARR-0417 clears."]
WARNING = "Disconnect power before removal."
IDS = [f"q{n}" for n in range(1, 11)]


@pytest.fixture(autouse=True)
def _real_policy(monkeypatch):
    monkeypatch.delenv("WORKFLOW_DEFINITIONS_DIR", raising=False)


@pytest.fixture()
def edge_on(monkeypatch):
    monkeypatch.setattr(eo, "ENABLE_EDGE_MANUAL", True)


def _ask(client, question, headers=None, **body):
    return client.post("/ask_the_manual", json={"question": question, "params": PARAMS, **body},
                       headers=headers if headers is not None else _bearer(ALICE))


def _card(client, question):
    r = _ask(client, question)
    assert r.status_code == 200, r.text
    return r.json()


def _values(obj) -> list[str]:
    if isinstance(obj, dict):
        return [v for x in obj.values() for v in _values(x)]
    if isinstance(obj, (list, tuple)):
        return [v for x in obj for v in _values(x)]
    return [] if obj is None else [str(obj)]


# -- the flag --------------------------------------------------------------------------------------

@pytest.mark.parametrize("env,want", [
    (None, False), ("false", False), ("", False), ("0", False), ("no", False),
    ("true", True), ("TRUE", True), ("1", True), ("yes", True),
], ids=lambda v: repr(v))
def test_the_flag_is_read_as_the_fleet_flag_is_read_and_is_off_unless_set(monkeypatch, env, want):
    """Evaluates the module's own assignment under each environment, beside ENABLE_AGENTIC_AUTH's."""
    src = (REPO / "agent_fleet" / "ontology_service" / "main.py").read_text(encoding="utf-8")
    exprs = {}
    for n in ast.parse(src).body:
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) \
                and n.targets[0].id in ("ENABLE_EDGE_MANUAL", "ENABLE_AGENTIC_AUTH"):
            exprs[n.targets[0].id] = compile(ast.Expression(n.value), "main.py", "eval")
    assert set(exprs) == {"ENABLE_EDGE_MANUAL", "ENABLE_AGENTIC_AUTH"}
    for name in ("ENABLE_EDGE_MANUAL", "ENABLE_AGENTIC_AUTH"):
        if env is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, env)
    assert eval(exprs["ENABLE_EDGE_MANUAL"], {"os": os}) is want
    assert eval(exprs["ENABLE_AGENTIC_AUTH"], {"os": os}) is want


@pytest.mark.parametrize("off", [False, None], ids=["false", "unset"])
def test_flag_off_is_404_and_nothing_is_read_asked_or_run(client, jena, monkeypatch, off):
    """The shipped default is off; this arm sets it so, and the control below differs only in the
    flag. Nothing: no identity read, no directory ask, no SPARQL."""
    monkeypatch.setattr(eo, "ENABLE_EDGE_MANUAL", bool(off))
    topaz = _topaz(monkeypatch, allow=_may_walk() | _may_read())
    bound = []
    real_bound = eo._bound

    async def spy(*a, **kw):
        bound.append(1)
        return await real_bound(*a, **kw)
    monkeypatch.setattr(eo, "_bound", spy)
    r = _ask(client, "q1")
    assert r.status_code == 404, r.text
    assert (bound, topaz.asked, jena.posted) == ([], [], []), (bound, topaz.asked, jena.posted)


def test_flag_on_is_200_the_control_of_the_arm_above(client, jena, monkeypatch, edge_on):
    topaz = _topaz(monkeypatch, allow=_may_walk())
    r = _ask(client, "q1")
    assert r.status_code == 200, r.text
    assert topaz.asked and jena.posted


def test_the_flag_is_not_in_the_chart_values():
    """Off is the shipped state: no chart value sets it."""
    hits = [p for p in (REPO / "helm").rglob("*") if p.is_file() and p.suffix in
            (".yaml", ".yml", ".tpl") and "ENABLE_EDGE_MANUAL" in p.read_text(encoding="utf-8")]
    assert hits == [], hits


# -- who asks, through the new route (the helper is sealed by #627) --------------------------------

@pytest.mark.parametrize("headers", [
    pytest.param(dict, id="no-token"), pytest.param(_forged, id="forged"),
    pytest.param(_unsigned, id="unsigned"),
])
def test_an_unverified_caller_is_401_and_nothing_is_asked_or_read(
        client, jena, monkeypatch, edge_on, headers):
    topaz = _topaz(monkeypatch, allow=_may_walk() | _may_read())
    r = _ask(client, "q1", headers())
    assert r.status_code == 401, r.text
    assert (topaz.asked, jena.posted) == ([], [])


def test_a_person_without_the_capability_is_403_before_any_select_runs(
        client, jena, monkeypatch, edge_on):
    topaz = _topaz(monkeypatch, allow=_may_walk(BOB))
    r = _ask(client, "q4")
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["refusal"]["policy_id"].startswith("capability_grants:"), r.text
    assert [q[0] for q in topaz.asked] == ["capability"] and jena.posted == []


def _a_row_naming_both_routes(tmp_path, monkeypatch):
    p = tmp_path / "delegates.yaml"
    p.write_text("gateway_delegates:\n"
                 f"  - service: {RUNNER}\n"
                 "    door: engine-o\n"
                 "    routes: [declared_query, ask_the_manual]\n", encoding="utf-8")
    monkeypatch.setenv("ENGINE_O_DELEGATES_FILE", str(p))


def test_ask_the_manual_is_not_a_delegate_route():
    """Version 1 expects the person's own token. Naming it a delegate route is a ruling (11-19)."""
    assert "ask_the_manual" not in cb.DELEGATE_ROUTES


def test_even_a_row_naming_ask_the_manual_binds_the_service_as_itself(
        client, jena, monkeypatch, tmp_path, edge_on):
    """The service states a person; the row is dropped, so the service is checked as itself and
    holds no capability: 403 before any select runs, and the person is never asked about."""
    _a_row_naming_both_routes(tmp_path, monkeypatch)
    topaz = _topaz(monkeypatch, flag=True, allow=_may_walk() | _may_read())
    r = _ask(client, "q1", _bearer(RUNNER), on_behalf_of=ALICE)
    assert r.status_code == 403, r.text
    assert topaz.subjects() == {RUNNER}, topaz.asked
    assert jena.posted == [], jena.posted


def test_the_same_row_is_honoured_on_declared_query_the_control_of_the_arm_above(
        client, jena, monkeypatch, tmp_path):
    """Same file, service, person and directory; only the route differs."""
    _a_row_naming_both_routes(tmp_path, monkeypatch)
    topaz = _topaz(monkeypatch, flag=True, allow=_may_walk() | _may_read())
    r = _declared_query_ask(client, _bearer(RUNNER), on_behalf_of=ALICE)
    assert r.status_code == 200, r.text
    assert topaz.subjects() == {ALICE}, topaz.asked


def test_with_the_fleet_flag_on_one_unreadable_module_refuses_the_whole_answer(
        client, jena, monkeypatch, edge_on):
    """q4 reads the isolation module and both procedures; hide one. The control is the
    all-readable arm below (the same call, 200)."""
    hidden = eo_module(RM)
    topaz = _topaz(monkeypatch, flag=True,
                   allow=_may_walk() | _may_read([m for m in MODULES if m != hidden]))
    r = _ask(client, "q4")
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["refusal"]["policy_id"] == "asset_grants", r.text
    assert "dmc-" not in r.text and WARNING not in r.text, r.text
    assert ("document", hidden, "can_read", ALICE) in topaz.asked


def test_with_the_fleet_flag_on_and_every_module_readable_the_answer_is_the_flag_off_answer(
        client, jena, monkeypatch, edge_on):
    _topaz(monkeypatch, allow=_may_walk())
    off = _ask(client, "q4")
    topaz = _topaz(monkeypatch, flag=True, allow=_may_walk() | _may_read())
    on = _ask(client, "q4")
    assert (off.status_code, on.status_code) == (200, 200), (off.text, on.text)
    assert on.json() == off.json()
    asked = [q[1] for q in topaz.of("document")]
    assert asked == sorted({eo_module(m) for m in (FI, RM, INS)}), asked  # the three it reads


def eo_module(dmc: str) -> str:
    return MIL + "dmc-" + dmc


@pytest.fixture()
def walker(client, jena, monkeypatch, edge_on):
    _topaz(monkeypatch, allow=_may_walk())
    return client


# -- warnings come first ---------------------------------------------------------------------------

def test_q8_warnings_are_the_first_key_with_both_modules_text_verbatim_and_cited(walker):
    card = _card(walker, "q8")
    assert list(card) == ["warnings", "question", "answer", "copy"], list(card)
    assert card["warnings"] == [{"dmc": RM, "text": WARNING}, {"dmc": INS, "text": WARNING}]
    assert card["answer"] == {"warnings": card["warnings"]}
    assert "warnings_note" not in card


def test_q4_leads_with_warnings_although_its_own_selects_do_not_name_them(walker):
    decl_q = load_manual_questions(policy_root(), load_query_verbs(verb_dirs(policy_root())))
    assert decl_q.questions["q4"].selects == ["steps"]  # the premise
    card = _card(walker, "q4")
    assert list(card) == ["warnings", "question", "answer", "copy"], list(card)
    assert [(w["dmc"], w["text"]) for w in card["warnings"]] == [(RM, WARNING), (INS, WARNING)]
    assert list(card["answer"]) == ["steps"]
    steps = card["answer"]["steps"]
    assert [(s["dmc"], s["position"], s["text"]) for s in steps] == (
        [(RM, i, t) for i, t in enumerate(REMOVE_STEPS, 1)]
        + [(INS, i, t) for i, t in enumerate(INSTALL_STEPS, 1)])


@pytest.mark.parametrize("q", ["q2", "q3"])
def test_the_isolation_questions_lead_with_the_warnings_of_the_modules_they_send_to(walker, q):
    """The isolation steps tell a mechanic what to do: a `procedure` question, so its card leads
    with warnings although its own selects name only `steps`."""
    card = _card(walker, q)
    assert list(card) == ["warnings", "question", "answer", "copy"], list(card)
    assert [(w["dmc"], w["text"]) for w in card["warnings"]] == [(RM, WARNING), (INS, WARNING)]
    assert list(card["answer"]) == ["steps"]


def test_a_reference_question_has_neither_warnings_key(walker):
    card = _card(walker, "q1")
    assert list(card) == ["question", "answer", "copy"], list(card)


class _Stripped(_Jena):
    pass


def _without_warnings():
    ds = _dataset(INSTANCES)
    g = ds.graph(URIRef(INSTANCES))
    for p in (MIL.hasWarningNode, MIL.hasWarning, MIL.hasWarningText):
        g.remove((None, p, None))
    assert (None, MIL.hasWarningText, None) not in g
    return ds


@pytest.mark.parametrize("q", ["q4", "q8"])
def test_an_empty_warning_list_says_what_it_means_and_never_says_no_warnings(
        client, jena, monkeypatch, edge_on, q):
    """The fixture with the warning nodes removed. The control is the arms above: the same
    question over the whole fixture has both."""
    _topaz(monkeypatch, allow=_may_walk())
    monkeypatch.setattr(eo, "_jena_client", lambda: _Stripped(_without_warnings()))
    card = _card(client, q)
    assert card["warnings"] == [], card
    assert card["warnings_note"] == NO_WARNINGS_NOTE, card
    assert list(card)[:2] == ["warnings", "warnings_note"], list(card)
    assert "no warnings" not in str(card).lower() and "no warning" not in str(card).lower()


def test_a_long_list_is_not_cut_short(client, jena, monkeypatch, edge_on):
    """The position is a UNION of one branch per place, to 12. Lengthen the install procedure's
    list to 15: every step is still returned, the 13th to 15th with a null position."""
    _topaz(monkeypatch, allow=_may_walk())
    ds = _dataset(INSTANCES)
    g = ds.graph(URIRef(INSTANCES))
    last = MIL["proclist-DMC-ODMRAD-A-34-10-01-00A-720A-A_001-00_EN-US.xml-1-5"]
    g.remove((last, RDF.rest, RDF.nil))
    prev = last
    extra = [f"Extra step {n}." for n in range(6, 16)]
    for n, text in enumerate(extra, 6):
        cell, step = MIL[f"xcell-{n}"], MIL[f"xstep-{n}"]
        g.add((prev, RDF.rest, cell))
        g.add((cell, RDF.first, step))
        g.add((step, MIL.hasStepText, rdflib.Literal(text)))
        prev = cell
    g.add((prev, RDF.rest, RDF.nil))
    monkeypatch.setattr(eo, "_jena_client", lambda: _Stripped(ds))
    steps = [s for s in _card(client, "q4")["answer"]["steps"] if s["dmc"] == INS]
    assert len(steps) == 15, steps
    placed = {s["position"]: s["text"] for s in steps if s["position"] is not None}
    assert sorted(placed) == list(range(1, 13))
    assert placed[12] == "Extra step 12."
    assert sorted(s["text"] for s in steps if s["position"] is None) == sorted(extra[-3:])


# -- verbatim, and the ten ------------------------------------------------------------------------

def _literals() -> set[str]:
    g = rdflib.Graph()
    g.parse(str(TTL), format="turtle")
    return {str(o) for o in g.objects() if isinstance(o, rdflib.Literal)}


def _all_ten(client) -> dict[str, dict]:
    return {q: _card(client, q) for q in IDS}


def test_every_string_in_every_answer_is_a_literal_of_the_graph_verbatim(walker):
    lits = _literals()
    seen = 0
    for q, card in _all_ten(walker).items():
        for v in _values(card["answer"]):
            if re.match(r"^[a-z][a-z0-9+.-]*://", v) or v.isdigit():  # an IRI or a number
                continue
            assert v in lits, (q, v)
            seen += 1
    assert seen > 60, seen  # the control: the loop looked at something


#: Each question's source answer (the measurement doc's table): strings the answer must carry.
SOURCE = {
    "q1": [FI, "Array module fault, section 3."],
    "q2": [FI, "Re-run BIT. Does fault code MRAD-ARR-0417 report again?",
           "Check the array module power LED at the reported position. Is the LED illuminated?",
           "Reseat the array module connector and re-run BIT. Does MRAD-ARR-0417 report again?"],
    "q3": ["Replace array module.", RM, INS],
    "q4": [RM, INS, *REMOVE_STEPS, *INSTALL_STEPS],
    "q5": ["array module extraction tool", "ODM-SE-0001", RM, INS],
    "q6": [IPD, "ODM-AM-0001", "1"],
    "q7": ["ODM-GS-0002", "connector gasket", "ODM-SC-0003", "screw", "2"],
    "q8": [RM, INS, WARNING],
    "q9": [IPD, "ICN-ODMRAD-00001", "Array Module Assembly"],
    "q10": [PLAN, "Every 180 days, inspect the array face for physical damage and inspect each "
            "array module connector for corrosion or looseness.", "180", "days"],
}
#: MEASURED, not asserted to be ten (module docstring: the two misses and why).
TEN = ["q1", "q2", "q4", "q6", "q7", "q8", "q9", "q10"]


def test_the_ten_questions_the_count_that_was_measured(walker):
    cards = _all_ten(walker)
    got = {q: [s for s in SOURCE[q] if s not in set(_values(cards[q]["answer"]))] for q in IDS}
    hit = [q for q in IDS if not got[q]]
    assert hit == TEN, {q: m for q, m in got.items() if m}
    assert len(hit) == 8
    # the misses are the ones the docstring names, and each lacks exactly what it says
    assert got["q3"] == [RM, INS] and got["q5"] == ["array module extraction tool"], got
    # the answers of q2 and q4 come in the manual's order, not the store's
    firsts = [t for t in SOURCE["q2"][1:] if t in _values(cards["q2"]["answer"])]
    assert _values(cards["q2"]["answer"]).index(firsts[0]) < _values(
        cards["q2"]["answer"]).index(firsts[-1])
    tests = [s["test"] for s in cards["q2"]["answer"]["steps"]]
    assert [tests.index(t) for t in SOURCE["q2"][1:]] == sorted(tests.index(t) for t in SOURCE["q2"][1:])


def test_every_answer_carries_the_copy_with_three_nulls_and_the_note(walker):
    unstated = load_manual_questions(
        policy_root(), load_query_verbs(verb_dirs(policy_root()))).unstated_copy_text
    for q, card in _all_ten(walker).items():
        assert card["copy"] == {"revision": None, "digest": None, "age": None,
                                "note": unstated}, q
        assert list(card)[-1] == "copy", q


def test_an_unknown_question_is_404_after_the_caller_is_verified(client, jena, monkeypatch, edge_on):
    _topaz(monkeypatch, allow=_may_walk())
    r = _ask(client, "q99")
    assert r.status_code == 404, r.text
    assert "q99" in r.json()["detail"]
    # CONTROL: unverified, the same unknown id is a 401 and says nothing of what exists
    assert _ask(client, "q99", {}).status_code == 401


# -- the loader ------------------------------------------------------------------------------------

def _verbs():
    return load_query_verbs(verb_dirs(policy_root()))


def _file(tmp_path, text, where="manual_questions.yaml"):
    p = tmp_path / where
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


_HEAD = ('empty_warnings_text: "none here"\nunstated_copy_text: "not stated"\n')


def _q(id="a", verb="s1000d_procedure_steps", selects="[steps]", kind="procedure"):
    return (f'  - id: {id}\n    ask: "x"\n    verb: {verb}\n    selects: {selects}\n'
            f'    kind: {kind}\n')


def test_the_shipped_file_loads_the_control_of_the_loader_arms():
    got = load_manual_questions(policy_root(), _verbs())
    assert sorted(got.questions, key=lambda i: int(i[1:])) == IDS
    assert got.empty_warnings_text == NO_WARNINGS_NOTE
    assert question_files(policy_root())


def test_a_loader_refuses_a_procedure_question_whose_verb_has_no_warnings_select(tmp_path):
    """The control differs only in `kind`: the same verb and select load as a reference question."""
    plan = dict(verb="s1000d_planning_text", selects="[planning]")
    assert WARNINGS_SELECT not in _verbs()[plan["verb"]].selects
    ok = _file(tmp_path / "ok", _HEAD + "questions:\n" + _q(**plan, kind="reference"))
    assert "a" in load_manual_questions(ok.parent, _verbs()).questions
    bad = _file(tmp_path / "bad", _HEAD + "questions:\n" + _q(**plan, kind="procedure"))
    with pytest.raises(ManualQuestionsError, match="warnings"):
        load_manual_questions(bad.parent, _verbs())


@pytest.mark.parametrize("missing", ["empty_warnings_text", "unstated_copy_text"])
def test_a_loader_refuses_a_missing_sentence_and_a_blank_one(tmp_path, missing):
    keep = "unstated_copy_text" if missing == "empty_warnings_text" else "empty_warnings_text"
    gone = _file(tmp_path / "gone", f'{keep}: "x"\nquestions:\n' + _q())
    with pytest.raises(ManualQuestionsError, match=missing):
        load_manual_questions(gone.parent, _verbs())
    blank = _file(tmp_path / "blank", f'{keep}: "x"\n{missing}: "  "\nquestions:\n' + _q())
    with pytest.raises(ManualQuestionsError, match=missing):
        load_manual_questions(blank.parent, _verbs())


def test_a_loader_refuses_an_unknown_select_verb_or_kind_and_a_stray_field(tmp_path):
    for name, text, why in [
        ("sel", _q(selects="[steps, nope]"), "nope"),
        ("verb", _q(verb="not_a_verb"), "not loaded"),
        ("kind", _q(kind="guess"), "kind"),
        ("extra", _q() + "    colour: red\n", "colour"),
    ]:
        f = _file(tmp_path / name, _HEAD + "questions:\n" + text)
        with pytest.raises(ManualQuestionsError, match=why):
            load_manual_questions(f.parent, _verbs())


def test_a_loader_refuses_a_duplicate_id_in_a_file_and_across_the_roots_files(tmp_path):
    twice = _file(tmp_path / "one", _HEAD + "questions:\n" + _q() + _q())
    with pytest.raises(ManualQuestionsError, match="twice"):
        load_manual_questions(twice.parent, _verbs())
    root = tmp_path / "two"
    _file(root, _HEAD + "questions:\n" + _q())
    _file(root, _HEAD + "questions:\n" + _q(), "overlays/lab/manual_questions.yaml")
    with pytest.raises(ManualQuestionsError, match="twice"):
        load_manual_questions(root, _verbs())
    # control: the same two files with distinct ids load, both read
    root = tmp_path / "three"
    _file(root, _HEAD + "questions:\n" + _q())
    _file(root, _HEAD + "questions:\n" + _q(id="b"), "overlays/lab/manual_questions.yaml")
    assert sorted(load_manual_questions(root, _verbs()).questions) == ["a", "b"]


# -- no model --------------------------------------------------------------------------------------

def test_the_request_reaches_only_the_two_doubles_and_no_network(client, jena, monkeypatch, edge_on):
    """Every real transport raises. The only calls are Topaz's `httpx.post` double (which asserts
    its own URL) and the Jena double (which answers SPARQL only)."""
    reached = []

    def fuse(*a, **kw):
        reached.append(a)
        raise AssertionError("a request left the process")

    async def afuse(*a, **kw):
        fuse()
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", afuse)
    import requests
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fuse)
    topaz = _topaz(monkeypatch, allow=_may_walk())
    # CONTROL: the fuse is live on each real transport
    with pytest.raises(AssertionError):
        httpx.Client().get("http://model.invalid/")
    with pytest.raises(AssertionError):
        requests.get("http://model.invalid/")
    reached.clear()
    for q in IDS:
        assert _ask(client, q).status_code == 200, q
    assert reached == []
    assert {x[0] for x in topaz.asked} == {"capability"}
    assert jena.posted and all("SELECT" in p for p in jena.posted)


# -- no Python names the case ---------------------------------------------------------------------

def _hits(node, extra):
    words = _code_words(node)
    return sorted({w for w in words if _DOMAIN_NAMES.search(w) or w in extra})


def _case_names():
    verbs = _verbs()
    asked = load_manual_questions(policy_root(), verbs)
    return set(verbs) | set(asked.questions)


MAIN = "agent_fleet/ontology_service/main.py"
LOADER = "agent_fleet/utils/manual_questions.py"
_ON_THE_PATH = {
    "the shared helper": lambda: _function(MAIN, "_run_declared_query"),
    "the reader route": lambda: _function(MAIN, "ask_the_manual_route"),
    "the reader's request": lambda: [n for n in ast.walk(ast.parse((REPO / MAIN).read_text(
        encoding="utf-8"))) if isinstance(n, ast.ClassDef) and n.name == "AskTheManualRequest"][0],
    "the loader": lambda: ast.parse((REPO / LOADER).read_text(encoding="utf-8")),
}


@pytest.mark.parametrize("where", list(_ON_THE_PATH))
def test_no_python_on_the_reader_path_names_the_manual_a_verb_a_question_or_a_code(where):
    node = _ON_THE_PATH[where]()
    assert len(_code_words(node)) > 5, where
    assert _hits(node, _case_names()) == [], (where, _hits(node, _case_names()))


def test_the_loader_source_names_none_of_them_even_in_prose():
    src = (REPO / LOADER).read_text(encoding="utf-8")
    assert not re.search(r"s1000d|mrad|(?<!de)fault", src, re.IGNORECASE)
    assert re.search(r"s1000d|mrad|(?<!de)fault", "an S1000D fault", re.IGNORECASE)  # control


def test_the_detector_sees_a_verb_name_a_question_id_and_a_code():
    node = ast.parse("def f():\n    return 's1000d_planning_text', 'q4', 'ODMRAD-A-34'\n")
    assert _hits(node, _case_names()) == ["ODMRAD-A-34", "q4", "s1000d_planning_text"]
