"""The two reads that ask "is this the caller's own answer?" go through `GatewayArtifacts.get`.

`_pre_resolved_from_ask` (the route an earlier ask established) and `_artifact_is_the_callers`
(may this turn claim that ask as its parent) each ran a statement of their own with the ownership
edge in the MATCH. They now make the adapter's read, under saf's ruling 4 of 2026-12-23. The reply
tests here pass on the code before the move too; only `test_the_adapters_gate_is_what_refuses` is
about the move itself.
"""
from __future__ import annotations

import logging

import pytest
from iagent_mesh import Initiator

from src.iagent import artifact_reads, gateway

_SITES = [(gateway._pre_resolved_from_ask, {}), (gateway._artifact_is_the_callers, False)]
_each_site = pytest.mark.parametrize("site, refusal", _SITES, ids=["route", "lineage"])


@_each_site
def test_the_owner_is_answered(answers, site, refusal):
    assert site("art-1", "sub-owner") != refusal


@_each_site
@pytest.mark.parametrize("artifact_id", ["art-1", "art-absent"])
def test_a_strangers_real_id_and_an_unknown_id_look_the_same(answers, site, refusal, artifact_id):
    assert site(artifact_id, "sub-stranger") == refusal


@_each_site
@pytest.mark.parametrize("artifact_id, user_id", [
    ("", "sub-owner"), ("art-1", ""), ("art-1", "   "), ("art-1", None), (None, "sub-owner")])
def test_a_blank_id_or_caller_is_refused(answers, site, refusal, artifact_id, user_id):
    assert site(artifact_id, user_id) == refusal


@_each_site
def test_a_store_that_raises_is_a_refusal(answers, site, refusal):
    answers.down = True
    assert site("art-1", "sub-owner") == refusal


@_each_site
def test_the_delegate_that_seeded_the_answer_is_refused(answers, monkeypatch, site, refusal):
    """The same delegate CAN open the answer by id, so the refusal is this site's own."""
    monkeypatch.setattr(gateway, "_delegate_principals", lambda: {"delegate-d": frozenset()})
    opened = artifact_reads.GatewayArtifacts(answers, gateway._delegate_principals).get(
        Initiator(subject="delegate-d", kind="person"), kind=artifact_reads.ANSWER_ARTIFACT_KIND, id="art-1")
    assert opened.outcome == "answered"
    assert site("art-1", "delegate-d") == refusal


@_each_site
def test_a_strangers_row_reaches_no_log(answers, caplog, site, refusal):
    caplog.set_level(logging.DEBUG)
    assert site("art-1", "sub-stranger") == refusal
    assert answers.artifact["summary"] not in caplog.text
    assert answers.artifact["resolved_intent"] not in caplog.text


@_each_site
def test_the_adapters_gate_is_what_refuses(answers, monkeypatch, site, refusal):
    """Open the gate and the stranger is answered: nothing else at either site would stop them."""
    monkeypatch.setattr(artifact_reads, "is_entitled", lambda *a, **k: True)
    assert site("art-1", "sub-stranger") != refusal
