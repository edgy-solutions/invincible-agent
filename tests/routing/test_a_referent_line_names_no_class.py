"""A referent action's offered line states only that it takes the subject as an argument.

Architect, via Chris, 2026-12-17, fix 5 of the confusion fixes: "in the referent branch of the
line builder, remove 'when it asks about <class>'. Keep only the fact of acceptance: 'takes
the subject as an argument'."

Read from the enum the model is OFFERED by the real `/classify_predicate`; the search and BAML
are fakes. Controls: a subject-admitted action still says "operates on <class>", and a
follow-on still carries its FOR EACH ROW text, so the branch that changed is the only one.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests.routing.test_adr0019_engine_o_contract_a import (  # noqa: E402,F401
    _BAMLRecorder,
    ontology_main,
)

_REF = "mesh:finFlowEacVariance"
_REF_CLASS = "fin:PerformanceMeasurementBaseline"
_SUBJ = "mesh:finVarianceDrivers"
_KID = "mesh:finKid"
_PROGRAM = "fin:Program"


def _cand(iri, input_uri):
    return {"verb_iri": iri, "input_uri": input_uri, "description": f"does {iri} (test stub).",
            "verb_type": "ObjectProperty", "owner_persona": "AUDITOR"}


async def _offered(eo, monkeypatch, compat):
    recorder = _BAMLRecorder()
    monkeypatch.setattr(eo, "b", recorder)
    cands = [_cand(_REF, _REF_CLASS), _cand(_SUBJ, _PROGRAM), _cand(_KID, _PROGRAM)]

    async def _hybrid(*_a, **_k):
        return cands
    monkeypatch.setattr(eo, "predicate_hybrid_search", _hybrid)

    request = eo.ClassifyPredicateRequest(
        query="where does the overrun at completion sit across the breakdown?",
        subject_uri=_PROGRAM,
        subject_reasoning="Program matches.",
        entitled_domains=[],
        domain="FIN",
        compatible_verb_iris=[c["verb_iri"] for c in cands],
        verb_compatibility=compat,
        follow_on_of={_KID: _SUBJ},
    )
    await eo.classify_predicate(request)
    return recorder.calls[0]["tb_values"] or {}


@pytest.mark.asyncio
async def test_a_referent_line_states_acceptance_and_names_no_class(ontology_main, monkeypatch):
    enum = await _offered(ontology_main, monkeypatch,
                          {_REF: "referent", _SUBJ: "subject", _KID: "follow_on"})
    line = enum[_REF]
    assert "takes the subject as an argument" in line.split("; "), line
    assert _REF_CLASS not in line, line
    assert "asks about" not in line and "answers about" not in line, line
    assert "operates on" not in line, line


@pytest.mark.asyncio
async def test_the_other_branches_are_unchanged(ontology_main, monkeypatch):
    enum = await _offered(ontology_main, monkeypatch,
                          {_REF: "referent", _SUBJ: "subject", _KID: "follow_on"})
    assert f"operates on {_PROGRAM}" in enum[_SUBJ].split("; "), enum[_SUBJ]
    assert "takes the subject as an argument" not in enum[_SUBJ]
    assert "FOR EACH ROW OF" in enum[_KID], enum[_KID]


@pytest.mark.asyncio
async def test_control_the_same_action_admitted_by_subject_names_its_class(ontology_main, monkeypatch):
    # The clause comes from the compatibility, not from the action: admitted by subject, the
    # same action is described by its class, which is what the subject branch is for.
    enum = await _offered(ontology_main, monkeypatch,
                          {_REF: "subject", _SUBJ: "subject", _KID: "follow_on"})
    assert f"operates on {_REF_CLASS}" in enum[_REF].split("; "), enum[_REF]
