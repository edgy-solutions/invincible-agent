"""A verb admitted only by a universal referent is not offered to the model once the subject resolved.

Question A, "Which data module covers removing the array module?", resolved to a procedure data
module and was offered two verbs: the knowledge-graph query and `mesh:explain`. The same input
picked each of them on different asks. `/find_compatible_verbs` labels explain `universal` there
(LEG 3), `subject` when the subject is a documentation page (LEG 1), and sends no label when
nothing resolved. These arms drive `/classify_predicate` and read the enum the model was given.

The control is the same request with the label `subject`: explain is offered, so an absence here
is the rule and not a verb the stub never returned.
"""
from __future__ import annotations

import asyncio

import pytest

from tests.routing.test_adr0019_engine_o_contract_a import ontology_main  # noqa: F401
from tests.routing.test_the_classifier_writes_its_routing_decision import _stub, rows  # noqa: F401

EXPLAIN, GRAPH = "mesh:explain", "mesh:queryKnowledgeGraph"
PROCEDURE = "http://edgy-solutions.com/ontology/mil#ProcedureDataModule"
DOCPAGE = "http://invincible-agent/mesh#DocPage"


def _cand(verb, input_uri):
    return {"verb_iri": verb, "endpoint": "http://e/x", "score": 0.5, "domains": [],
            "cost_class": "cheap", "input_uri": input_uri, "description": verb,
            "verb_type": "ObjectProperty", "owner_persona": "AUDITOR"}


CANDS = [_cand(GRAPH, PROCEDURE), _cand(EXPLAIN, DOCPAGE)]


def _ask(eo, monkeypatch, *, subject, compat, cands=CANDS, pick="UNKNOWN"):
    _stub(eo, monkeypatch, pick=pick, cands=cands)
    req = eo.ClassifyPredicateRequest(
        query="Which data module covers removing the array module?", subject_uri=subject,
        compatible_verb_iris=list(compat), verb_compatibility=compat,
        user_email="alice@example.invalid", entitled_domains=["MAINTENANCE"])
    return asyncio.run(eo.classify_predicate(req))


def _offered(rows):  # noqa: F811
    assert len(rows) == 1
    return {c["verb_iri"] for c in rows[0]["candidates_raw"]}


def test_explain_is_not_offered_when_the_subject_is_an_ordinary_class(ontology_main, monkeypatch, rows):  # noqa: F811
    resp = _ask(ontology_main, monkeypatch, subject=PROCEDURE, pick=GRAPH,
                compat={GRAPH: "subject", EXPLAIN: "universal"})
    assert _offered(rows) == {GRAPH}
    assert resp.candidate_verb_iris == [GRAPH]
    assert resp.resolved_verb_iri == GRAPH


def test_control_the_same_request_labelled_subject_offers_both(ontology_main, monkeypatch, rows):  # noqa: F811
    _ask(ontology_main, monkeypatch, subject=PROCEDURE, compat={GRAPH: "subject", EXPLAIN: "subject"})
    assert _offered(rows) == {GRAPH, EXPLAIN}


@pytest.mark.parametrize("label", ["referent", "follow_on", "a label this engine has not learned"])
def test_only_the_universal_label_is_dropped(ontology_main, monkeypatch, rows, label):  # noqa: F811
    _ask(ontology_main, monkeypatch, subject=PROCEDURE, compat={GRAPH: "subject", EXPLAIN: label})
    assert _offered(rows) == {GRAPH, EXPLAIN}


def test_explain_is_offered_on_a_documentation_page(ontology_main, monkeypatch, rows):  # noqa: F811
    resp = _ask(ontology_main, monkeypatch, subject=DOCPAGE, compat={EXPLAIN: "subject"}, pick=EXPLAIN)
    assert _offered(rows) == {EXPLAIN}
    assert resp.resolved_verb_iri == EXPLAIN


@pytest.mark.parametrize("compat", [{}, {EXPLAIN: "universal"}])
def test_explain_is_offered_when_nothing_resolved(ontology_main, monkeypatch, rows, compat):  # noqa: F811
    resp = _ask(ontology_main, monkeypatch, subject="UNKNOWN", compat=compat, pick=EXPLAIN)
    assert EXPLAIN in _offered(rows)
    assert resp.resolved_verb_iri == EXPLAIN


def test_when_explain_was_the_only_verb_the_model_is_not_called_and_the_reason_says_why(
        ontology_main, monkeypatch, rows):  # noqa: F811
    resp = _ask(ontology_main, monkeypatch, subject=PROCEDURE, compat={EXPLAIN: "universal"})
    assert resp.resolved_verb_iri == "UNKNOWN" and resp.classify_called is False
    assert rows[0]["fallback_reason"] == "no_predicate_matched"
    assert EXPLAIN in resp.reasoning and "Conjunctive-read" not in resp.reasoning
