"""The export read answers the owner and nobody else, whichever way it reaches the store.

`_read_export_records` moved from a session of its own to `GatewayArtifacts.get`, the gateway's
implementation of the SDK's `MeshArtifacts`. That adapter also admits a SEEDING DELEGATE, which an
export never has. Every reply test here passes on the code before the move too; only
`test_the_read_goes_through_the_sdk_adapter` is about the move itself.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from neo4j import Record

from src.iagent import artifact_reads, gateway

_ARTIFACT = {
    "id": "art-1", "status": "complete", "summary": "s", "question_text": "q",
    "valid_as_of": "2026-12-01T00:00:00+00:00", "duration_ms": 12,
    "resolved_intent": '{"verb_iri": "https://edgysolutions.com/mesh#getX"}',
    "routing_inline": None, "derived_from": None, "origin_owner_domain": None,
    "origin_program": "P1", "seeded_by": "delegate-d", "rerun_of": None, "accepted_at": None,
    "outcome": None, "rerun_cause": None, "rendered_output": None,
}
_OWNER = "sub-owner"


class _Result:
    def __init__(self, rec): self._rec = rec
    def single(self): return self._rec


class _Session:
    def __init__(self, driver): self._driver = driver
    def __enter__(self): return self
    def __exit__(self, *a): return False

    def run(self, cypher, *, artifact_id, user_id):
        if self._driver.down:
            raise RuntimeError("store is down")
        self._driver.asked.append((cypher, artifact_id, user_id))
        if artifact_id != _ARTIFACT["id"]:
            return _Result(None)
        return _Result(Record({**_ARTIFACT, "is_owner": user_id == _OWNER}))


class _Driver:
    def __init__(self, down=False):
        self.down, self.asked = down, []

    def session(self): return _Session(self)


@pytest.fixture
def store(monkeypatch):
    driver = _Driver()
    monkeypatch.setattr(gateway, "neo4j_driver", driver)
    return driver


def _refusal(ids, user_id):
    with pytest.raises(HTTPException) as caught:
        gateway._read_export_records(ids, user_id)
    return caught.value.status_code, caught.value.detail


def _not_found(artifact_id):
    return 404, {"reason": "answer_not_found", "artifact_id": artifact_id}


def test_the_owner_gets_every_field_of_the_answer(store):
    (rec,) = gateway._read_export_records(["art-1"], _OWNER)
    assert dict(rec) == {**_ARTIFACT, "is_owner": True}
    assert store.asked == [(artifact_reads.ARTIFACT_BY_ID_CYPHER, "art-1", _OWNER)]


def test_a_stranger_is_told_the_answer_is_not_found(store):
    assert _refusal(["art-1"], "sub-stranger") == _not_found("art-1")


def test_the_delegate_that_seeded_the_answer_cannot_export_it(store, monkeypatch):
    """The delegate CAN open it (`GET /artifacts/{id}`), so the same map is in force here."""
    monkeypatch.setattr(gateway, "_delegate_principals", lambda: {"delegate-d": {}})
    row = artifact_reads.GatewayArtifacts(store, gateway._delegate_principals).read_row(
        "art-1", "delegate-d")
    assert artifact_reads.is_entitled(
        row, authz_id="delegate-d", delegates=gateway._delegate_principals())
    assert _refusal(["art-1"], "delegate-d") == _not_found("art-1")


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_a_blank_caller_is_told_not_found_and_not_that_the_store_is_down(store, blank):
    assert _refusal(["art-1"], blank) == _not_found("art-1")


def test_one_absent_id_refuses_the_whole_export_and_names_it(store):
    assert _refusal(["art-1", "art-absent"], _OWNER) == _not_found("art-absent")


def test_a_store_that_is_down_is_a_503(monkeypatch):
    monkeypatch.setattr(gateway, "neo4j_driver", _Driver(down=True))
    assert _refusal(["art-1"], _OWNER) == (503, "artifact store unavailable")


def test_the_read_goes_through_the_sdk_adapter(store, monkeypatch):
    seen = []
    real = artifact_reads.GatewayArtifacts.get

    def spy(self, initiator, **kw):
        seen.append((initiator.subject, initiator.kind, kw))
        return real(self, initiator, **kw)

    monkeypatch.setattr(artifact_reads.GatewayArtifacts, "get", spy)
    gateway._read_export_records(["art-1"], _OWNER)
    assert seen == [(_OWNER, "person",
                     {"kind": artifact_reads.ANSWER_ARTIFACT_KIND, "id": "art-1"})]
