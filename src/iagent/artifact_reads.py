"""The gateway's implementation of the SDK's `MeshArtifacts` Protocol (iagent-mesh 0.9.9).

GET /artifacts/{id} is its first caller. Entitlement is an obligation on THIS implementation
(the Protocol carries no mechanism): a read the initiator is not entitled to comes back
`outcome="empty"`, byte-for-byte what an absent id comes back as -- the existence side channel
the Protocol exists to close.

ENTITLED = the OWNER (the artifact is PRODUCED_FOR the initiator), OR the SEEDING DELEGATE.
ADR-0041 §8.1: a delegate reads what its workflows produced. ADR-0047 §5.1 as amended
(RULED 2026-10-08): a `svc:` delegate is a recipient only as the seeding delegate. The
confused-deputy reason does not apply, because the read is scoped to what that delegate's own
workflows produced (`seeded_by`), not to what the service can reach for any caller.

This module does not import gateway: the delegate map arrives as a callable.
"""
from __future__ import annotations

from types import MappingProxyType
from typing import Any, Callable, Mapping, Optional, Sequence

from iagent_mesh import Initiator
from iagent_mesh.interfaces import MeshResult, RecordValue

# DEPARTURE: the Protocol says `kind` is a registered ContentKindRegistration.kind; AnswerArtifact
# is an OUTPUT, not an ingested kind, and no row registers it -- routed to
# iagent-mesh-sdk/lane/ca 2026-10-08.
ANSWER_ARTIFACT_KIND = "answer-artifact"

_RETURN = """
RETURN a.id                    AS id,
       a.status                AS status,
       a.summary               AS summary,
       a.question_text         AS question_text,
       a.valid_as_of           AS valid_as_of,
       a.duration_ms           AS duration_ms,
       a.resolved_intent       AS resolved_intent,
       a.routing_inline        AS routing_inline,
       parent.id               AS derived_from,
       owner IS NOT NULL       AS is_owner,
       a.origin_owner_domain   AS origin_owner_domain,
       a.origin_program        AS origin_program,
       a.seeded_by             AS seeded_by,
       a.rerun_of              AS rerun_of,
       a.accepted_at           AS accepted_at,
       a.outcome               AS outcome,
       a.rerun_cause           AS rerun_cause
"""

ARTIFACT_BY_ID_CYPHER = """
MATCH (a:AnswerArtifact {id: $artifact_id})
OPTIONAL MATCH (a)-[:PRODUCED_FOR]->(owner:Actor {actor_id: $user_id})
OPTIONAL MATCH (a)-[:DERIVED_FROM]->(parent:AnswerArtifact)
""" + _RETURN.rstrip() + """,
       a.rendered_output       AS rendered_output
"""

# Every AnswerArtifact the subject owns or seeded. The seeding arm is added in Python only when
# the subject is a declared delegate, so a person whose id equals some `seeded_by` matches nothing.
ARTIFACTS_VISIBLE_CYPHER = """
MATCH (a:AnswerArtifact)
OPTIONAL MATCH (a)-[:PRODUCED_FOR]->(owner:Actor {actor_id: $user_id})
OPTIONAL MATCH (a)-[:DERIVED_FROM]->(parent:AnswerArtifact)
WITH a, owner, parent
WHERE owner IS NOT NULL OR ($is_delegate AND a.seeded_by = $authz_id)
""" + _RETURN


# The artifacts of ONE case, with exactly the fields `is_entitled` decides on (`is_owner`,
# `seeded_by`) plus what GET /ingest/{id}/status lists (`kind`, `released_at`). The caller filters
# with `is_entitled`; this statement scopes nothing by caller on its own.
CASE_ARTIFACTS_CYPHER = """
MATCH (a:AnswerArtifact {case_id: $case_id})
OPTIONAL MATCH (a)-[:PRODUCED_FOR]->(owner:Actor {actor_id: $user_id})
RETURN a.id          AS id,
       a.kind        AS kind,
       a.released_at AS released_at,
       owner IS NOT NULL AS is_owner,
       a.seeded_by   AS seeded_by
ORDER BY id
"""


# How long the caller's own answers took, newest first: the source of the time an answer is
# expected to take. Scoped to the caller by the PRODUCED_FOR edge, the writer's key, so a row the
# caller cannot open is never read. `duration_ms` is stamped only on a complete answer.
RECENT_DURATIONS_CYPHER = """
MATCH (a:AnswerArtifact)-[:PRODUCED_FOR]->(:Actor {actor_id: $user_id})
WHERE a.status = 'complete' AND a.duration_ms IS NOT NULL
RETURN a.duration_ms AS duration_ms
ORDER BY a.valid_as_of DESC
LIMIT $limit
"""


# The caller's own artifacts, by the PRODUCED_FOR edge. Every property name is a parameter, so no
# caller's text is ever part of the statement. Neo4j sorts a missing value first in a descending
# order, so the artifacts without one are put last by the key before it.
OWN_ARTIFACTS_CYPHER = """
MATCH (a:AnswerArtifact)-[:PRODUCED_FOR]->(:Actor {actor_id: $user_id})
WHERE all(k IN keys($equals) WHERE a[k] = $equals[k])
  AND all(k IN $present WHERE a[k] IS NOT NULL)
WITH DISTINCT a
RETURN a.id AS id, [k IN $fields WHERE a[k] IS NOT NULL | [k, a[k]]] AS carried
ORDER BY a[$newest_by] IS NULL, a[$newest_by] DESC, a.id
LIMIT $limit
"""


def _names(argument: str, names: Any) -> list[str]:
    if isinstance(names, str):
        raise ValueError(f"{argument} is one string, not a sequence of names")
    out = list(names)
    if any(not isinstance(n, str) or not n.strip() for n in out):
        raise ValueError(f"{argument} holds a blank name")
    return out


def _as_dict(rec: Any) -> dict:
    return rec.data() if hasattr(rec, "data") else dict(rec)


def is_entitled(rec: Any, *, authz_id: str, delegates: dict) -> bool:
    """Owner, or the seeding delegate. A planted `seeded_by` equal to a person's id admits
    nobody: the caller must itself be a key of the delegate map."""
    if rec.get("is_owner"):
        return True
    seeded_by = rec.get("seeded_by")
    return bool(seeded_by) and seeded_by == authz_id and authz_id in delegates


class GatewayArtifacts:
    """`MeshArtifacts` over the gateway's neo4j driver."""

    def __init__(self, driver: Any, delegate_principals: Callable[[], dict]):
        self._driver = driver
        self._delegates = delegate_principals

    @staticmethod
    def _require_kind(kind: str) -> None:
        if kind != ANSWER_ARTIFACT_KIND:
            raise ValueError(
                f"unsupported artifact kind {kind!r}; only {ANSWER_ARTIFACT_KIND!r} is held here"
            )

    def _rows(self, statement: str, **parameters: Any) -> list[Any]:
        with self._driver.session() as session:
            return list(session.run(statement, **parameters))

    def read_row(self, artifact_id: str, user_id: str) -> Optional[Any]:
        """The raw record, UNGATED -- for the route's origin-entitlement fallback only. Not part
        of the Protocol; never return its result to a caller without a gate."""
        with self._driver.session() as session:
            return session.run(
                ARTIFACT_BY_ID_CYPHER, artifact_id=artifact_id, user_id=user_id
            ).single()

    def get(self, initiator: Initiator, *, kind: str, id: str,
            authz_id: Optional[str] = None) -> MeshResult:
        """`authz_id` is an extension beyond the Protocol: PRODUCED_FOR is keyed on the JWT
        `sub` (`initiator.subject`) while the delegate map is keyed on authz_id, and the two
        differ. Omitted, the subject stands for both."""
        self._require_kind(kind)
        rec = self.read_row(id, initiator.subject)
        if rec is None or not is_entitled(
            rec, authz_id=authz_id or initiator.subject, delegates=self._delegates()
        ):
            return MeshResult(outcome="empty")
        return MeshResult(outcome="answered", rows=(_as_dict(rec),))

    def list_by_kind(self, initiator: Initiator, *, kind: str,
                     authz_id: Optional[str] = None) -> MeshResult:
        self._require_kind(kind)
        who = authz_id or initiator.subject
        recs = self._rows(
            ARTIFACTS_VISIBLE_CYPHER, user_id=initiator.subject, authz_id=who,
            is_delegate=who in self._delegates(),
        )
        if not recs:
            return MeshResult(outcome="empty")
        return MeshResult(outcome="answered", rows=tuple(_as_dict(r) for r in recs))

    def list_mine(
        self,
        initiator: Initiator,
        *,
        kind: str,
        newest_by: str,
        limit: int,
        equals: Mapping[str, RecordValue] = MappingProxyType({}),
        present: Sequence[str] = (),
        fields: Sequence[str] = (),
    ) -> MeshResult:
        """The caller's own artifacts, newest first. Owner only: what a delegate seeded is not
        its own, so the delegate map is not read."""
        initiator.require_person("artifacts.list_mine")
        _names("kind and newest_by", (kind, newest_by))
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError(f"limit is a whole number of 1 or more, got {limit!r}")
        _names("equals", equals)
        if any(not isinstance(v, (str, bool, int, float)) for v in equals.values()):
            raise ValueError("equals compares with a str, a bool or a number")
        present, fields = _names("present", present), _names("fields", fields)
        if "id" in fields or len(set(fields)) != len(fields):
            raise ValueError("fields names id, which is always returned, or names one twice")
        # One kind is held here, so the caller owns none of any other.
        if kind != ANSWER_ARTIFACT_KIND:
            return MeshResult.empty()
        if self._driver is None:
            return MeshResult.unreachable("artifacts.list_mine: no Neo4j driver is configured")
        try:
            rows = [{"id": r["id"], **dict(r["carried"])} for r in self._rows(
                OWN_ARTIFACTS_CYPHER, user_id=initiator.subject, equals=dict(equals),
                present=present, newest_by=newest_by, fields=fields, limit=limit)]
        except Exception as exc:  # noqa: BLE001 - the store's failure, whatever shape it takes
            return MeshResult.failed(f"artifacts.list_mine: {type(exc).__name__}")
        return MeshResult.answered(rows) if rows else MeshResult.empty()
