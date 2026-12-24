"""A VERB WHOSE INPUT CLASS THE CALLER MAY NOT SEE IS NOT OFFERED TO THAT CALLER (saf, 2026-12-24).

A verb's description and its `input_uri` name the class it works on. Engine O offers verbs on three
routes (`/find_compatible_verbs`, `/classify_predicate`, `/search_predicates`) and checked that class
on none of them, so a compartmented class reached the model's list and the reply through any verb
registered on it. Checking the subject's class does not help: the caller can see the subject.

The cut is per registration, so a verb also registered on a visible class stays, on that class. The
reply reads as it does when nobody registered the verb. An authorizer outage is a 503.

No model call, no network, no graph.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agent_fleet.ontology_service import main as eo  # noqa: E402
from agent_fleet.utils import follow_ons as fo  # noqa: E402
from tests.routing import test_a_compatible_verb_is_not_crowded_out_of_recall as _crowd  # noqa: E402
from tests.routing import test_find_compatible_verbs_via_mesh_graph as _route  # noqa: E402
from tests.routing import test_follow_on_offers as _follow  # noqa: E402
from tests.routing.test_find_compatible_verbs_via_mesh_graph import engine_o  # noqa: E402,F401
from tests.routing.test_the_classifier_writes_its_routing_decision import rows  # noqa: E402,F401
from tests.security.test_a_withheld_ancestor_leaves_every_chain import (  # noqa: E402,F401
    ANA,
    OTHER,
    PART,
    SECRET,
    TOP,
    _outage,
    asked,
)

OPEN, HIDDEN = "mesh:openVerb", "mesh:hiddenVerb"


def _hit(verb, cls, score=0.9):
    return eo._predicate_row("q", _crowd._row(verb, cls, [], score).properties, score)


@pytest.fixture()
def engine(asked, monkeypatch):  # noqa: F811
    """Engine O over a scripted predicate search. `box.hits` is what the search finds."""
    box = SimpleNamespace(hits=[], enums=[], pick="UNKNOWN", unoffered=frozenset())

    class _Recorder(_crowd._Enum):
        def __init__(self):
            super().__init__()
            box.enums.append(self.values)

    class _B:
        async def ClassifyPredicate(self, **_kw):
            return SimpleNamespace(resolved_verb_iri=box.pick, confidence_score=0.9, reasoning="stub")

    async def _search(*_a, **_k):
        return [dict(h) for h in box.hits]

    async def _same(request, **_k):
        return request, None

    async def _unoffered(*_a, **_k):
        return box.unoffered

    monkeypatch.setattr(eo, "predicate_hybrid_search", _search)
    monkeypatch.setattr(eo, "b", _B())
    monkeypatch.setattr(eo, "TypeBuilder", _Recorder)
    monkeypatch.setattr(eo, "_bound", _same)
    monkeypatch.setattr(eo, "_read_unoffered", _unoffered)
    monkeypatch.setattr(eo, "_WEAVIATE_CLIENT",
                        SimpleNamespace(collections=SimpleNamespace(exists=lambda _n: True)))
    return box


def _classify(verbs=(OPEN, HIDDEN), *, subject=PART, caller=ANA, **over):
    kw = {"query": "q", "subject_uri": subject, "entitled_domains": ["D"], "domain": "D",
          "user_email": caller, "compatible_verb_iris": list(verbs), "request_id": "r"}
    return asyncio.run(eo.classify_predicate(eo.ClassifyPredicateRequest(**{**kw, **over})))


def _search(caller=ANA):
    return asyncio.run(eo.search_predicates(eo.SearchPredicatesRequest(
        query="q", entitled_domains=["D"], user_email=caller, request_id="r")))


# -- /classify_predicate ----------------------------------------------------------------------

@pytest.mark.parametrize("caller", [ANA, ""])
@pytest.mark.parametrize("subject, verbs", [(PART, (OPEN, HIDDEN)), ("UNKNOWN", ())],
                         ids=["compatible", "unknown-subject"])
def test_a_verb_on_a_withheld_class_leaves_the_prompt_the_pool_and_the_audit_row(
        engine, asked, rows, caller, subject, verbs):  # noqa: F811
    engine.hits, engine.pick = [_hit(HIDDEN, SECRET), _hit(OPEN, PART, 0.8)], OPEN
    reply = _classify(verbs, subject=subject, caller=caller)
    assert set(engine.enums[-1]) == {OPEN, "UNKNOWN"}, "the control: a releasable class still offers its verb"
    assert reply.candidate_verb_iris == [OPEN] and reply.resolved_verb_iri == OPEN
    for told in (json.dumps(engine.enums[-1]), reply.model_dump_json(), json.dumps(rows)):
        assert HIDDEN not in told and SECRET not in told
    assert {who for who, _ in asked} == {caller}


def test_a_verb_also_registered_on_a_visible_class_stays_on_that_class(engine):
    """SECRET is the nearer ancestor of PART, so without the cut its registration would be chosen."""
    engine.hits, engine.pick = [_hit(OPEN, SECRET), _hit(OPEN, TOP, 0.8)], OPEN
    reply = _classify((OPEN,))
    assert reply.predicate["input_uri"] == TOP
    assert SECRET not in json.dumps(engine.enums[-1])


@pytest.mark.parametrize("subject, verbs", [(PART, (HIDDEN,)), ("UNKNOWN", ())],
                         ids=["compatible", "unknown-subject"])
def test_a_withheld_verb_reads_as_one_nobody_registered(engine, subject, verbs):
    engine.hits = [_hit(HIDDEN, SECRET)]
    withheld = _classify(verbs, subject=subject)
    engine.hits = []
    assert withheld == _classify(verbs, subject=subject)
    assert not withheld.classify_called and engine.enums == []


def test_a_withheld_verb_is_not_named_among_the_actions_not_offered(engine):
    engine.hits, engine.unoffered = [_hit(HIDDEN, SECRET), _hit(OPEN, PART)], frozenset({HIDDEN, OPEN})
    reply = _classify((), subject="UNKNOWN")
    assert reply.not_offered_verb_iris == [OPEN]
    assert HIDDEN not in reply.model_dump_json()


@pytest.mark.parametrize("parent_class, offered", [(SECRET, set()), (PART, {HIDDEN, OPEN})],
                         ids=["parent-withheld", "control"])
def test_a_follow_on_leaves_with_the_parent_its_text_names(engine, parent_class, offered):
    engine.hits = [_hit(HIDDEN, parent_class), _hit(OPEN, OTHER), _hit("mesh:third", PART)]
    _classify((HIDDEN, OPEN, "mesh:third"),
              verb_compatibility={OPEN: "follow_on"}, follow_on_of={OPEN: HIDDEN})
    assert set(engine.enums[-1]) == offered | {"mesh:third", "UNKNOWN"}


def test_an_input_class_that_is_also_an_ancestor_is_asked_once(engine, asked):  # noqa: F811
    engine.hits = [_hit(OPEN, TOP), _hit("mesh:part", PART), _hit(HIDDEN, SECRET)]
    _classify((OPEN, "mesh:part", HIDDEN))
    assert sorted(asked) == sorted({(ANA, PART), (ANA, SECRET), (ANA, TOP)})


@pytest.mark.parametrize("silent_on", [{PART}, {SECRET}], ids=["input-class", "ancestor"])
def test_an_outage_is_a_503_with_its_audit_row(engine, rows, monkeypatch, silent_on):  # noqa: F811
    engine.hits = [_hit(OPEN, PART)]
    monkeypatch.setattr(eo, "_can_view_class",
                        lambda who, uri: _outage(who, uri) if uri in silent_on else True)
    with pytest.raises(HTTPException) as refused:
        _classify((OPEN,))
    assert refused.value.status_code == 503
    assert refused.value.detail == {"error": "authorization_unavailable"}
    assert [r["fallback_reason"] for r in rows] == ["authorizer_unavailable"]
    assert engine.enums == [], "no prompt was built"


def test_with_agentic_auth_off_nothing_is_asked_and_every_verb_is_offered(
        engine, asked, monkeypatch):  # noqa: F811
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    engine.hits = [_hit(HIDDEN, SECRET), _hit(OPEN, PART)]
    _classify()
    assert {HIDDEN, OPEN} <= set(engine.enums[-1])
    assert [c.verb_iri for c in _search().candidates] == [HIDDEN, OPEN]
    assert asked == []


# -- /search_predicates -----------------------------------------------------------------------

@pytest.mark.parametrize("caller", [ANA, ""])
def test_the_search_names_no_verb_on_a_withheld_class(engine, asked, rows, caller):  # noqa: F811
    engine.hits = [_hit(HIDDEN, SECRET), _hit(OPEN, PART, 0.8)]
    reply = _search(caller)
    assert [(c.verb_iri, c.subject_uri) for c in reply.candidates] == [(OPEN, PART)]
    assert HIDDEN not in json.dumps(rows) and rows[-1]["picked_verb"] == OPEN
    assert {who for who, _ in asked} == {caller}


def test_a_search_that_finds_only_withheld_verbs_reads_as_no_match(engine):
    engine.hits = [_hit(HIDDEN, SECRET)]
    withheld = _search()
    engine.hits = []
    assert withheld == _search() and not withheld.found


def test_a_search_during_an_outage_is_a_503(engine, monkeypatch):
    engine.hits = [_hit(OPEN, PART)]
    monkeypatch.setattr(eo, "_can_view_class", _outage)
    with pytest.raises(HTTPException) as refused:
        _search()
    assert refused.value.status_code == 503


def test_a_registration_with_no_input_class_names_nothing_and_stays(engine, asked):  # noqa: F811
    engine.hits = [_hit(OPEN, "")]
    assert [c.verb_iri for c in _search().candidates] == [OPEN]
    assert asked == []


def test_the_log_counts_what_was_withheld_and_names_nothing(engine, caplog):
    engine.hits = [_hit(HIDDEN, SECRET), _hit(OPEN, PART)]
    with caplog.at_level(logging.INFO):
        _search()
    assert "search_predicates: 1 registration(s) not offered, input class withheld" in caplog.text
    assert HIDDEN not in caplog.text and SECRET not in caplog.text


# -- /find_compatible_verbs -------------------------------------------------------------------

@pytest.fixture()
def walked(engine_o, monkeypatch):  # noqa: F811
    """The route over its leg double, with SECRET compartmented. `walked.view` may be replaced."""
    box = SimpleNamespace(asked=[], view=lambda _who, uri: uri != SECRET)

    def _ask(who, uri):
        box.asked.append((who, uri))
        return box.view(who, uri)

    def _run(legs, *, via_mesh=True, **more):
        empty = {"subject": [], "referent": [], "universal": []}
        for subject, of in {_route.SUBJECT: legs, **more.get("walks", {})}.items():
            monkeypatch.setitem(_route._ROWS_BY_SUBJECT, subject, {**empty, **of})
        return _route._Stage(engine_o, monkeypatch, flag=via_mesh).ask(on_behalf_of=_route.PERSON)

    monkeypatch.setattr(engine_o, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(engine_o, "_can_view_class", _ask)
    monkeypatch.delenv(fo.OFFERS_ENV, raising=False)
    box.run = _run
    return box


def _on(verb, compatibility, input_uri, **over):
    return {**_route._row(verb, compatibility), "input_uri": input_uri, **over}


@pytest.mark.parametrize("via_mesh", [True, False], ids=["mesh", "one-statement"])
def test_no_leg_returns_a_verb_on_a_withheld_class(walked, via_mesh):
    reply = walked.run({
        "subject": [_on("covers", "subject", _route.SUBJECT), _on("hiddenCovers", "subject", SECRET)],
        "referent": [_on("takes", "referent", OTHER), _on("hiddenTakes", "referent", SECRET)],
        "universal": [_on("hiddenTopic", "universal", SECRET)],
    }, via_mesh=via_mesh)
    assert [v["verb_local"] for v in _route._verbs(reply)] == ["covers", "takes"]
    assert SECRET not in reply.text and "hidden" not in reply.text
    assert sorted(walked.asked) == sorted(
        (_route.PERSON, u) for u in (_route.SUBJECT, OTHER, SECRET)), "each class once, as the person"


def test_a_withheld_registration_does_not_displace_a_visible_one(walked):
    """One verb and one endpoint, admitted on SECRET as a subject and on OTHER as a referent. The
    subject row wins the dedupe, so a cut made after it would lose the verb."""
    reply = walked.run({"subject": [_on("both", "subject", SECRET)],
                        "referent": [_on("both", "referent", OTHER)]})
    assert [(v["verb_local"], v["input_uri"], v["compatibility"]) for v in _route._verbs(reply)] == [
        ("both", OTHER, "referent")]


def _follow_on_walk(walked, monkeypatch, input_uri):
    monkeypatch.setenv(fo.OFFERS_ENV, "true")
    parent = _on("noticeParts", "subject", _route.SUBJECT, output_uri=_follow.notice_parts.OUTPUT_URI)
    child = {**_follow._w_row(), "input_uri": input_uri}
    return walked.run({"subject": [parent]}, walks={_follow.PCN: {"subject": [child]}})


@pytest.mark.parametrize("input_uri, offered", [(SECRET, []), (_route.SUBJECT, ["mesh:fanOut"])],
                         ids=["withheld", "control"])
def test_a_follow_on_is_cut_too_and_shares_the_answers(walked, monkeypatch, input_uri, offered):
    reply = _follow_on_walk(walked, monkeypatch, input_uri)
    assert [v["verb_iri"] for v in _route._verbs(reply)][1:] == offered
    assert sorted(walked.asked) == sorted({(_route.PERSON, _route.SUBJECT), (_route.PERSON, input_uri)})


def test_an_outage_is_a_503_in_the_first_walk_and_in_a_follow_on_walk(walked, monkeypatch):
    """The follow-on offers are skipped when their walk fails. An outage must not be read that way."""
    walked.view = _outage
    assert walked.run({"subject": [_on("covers", "subject", _route.SUBJECT)]}).status_code == 503
    walked.view = lambda who, uri: _outage(who, uri) if uri == OTHER else True
    reply = _follow_on_walk(walked, monkeypatch, OTHER)
    assert reply.status_code == 503
    assert reply.json()["detail"] == {"error": "authorization_unavailable"}
