"""The newest answer in a fold of re-runs, as its owner sees it.

A re-run stores a new answer that names the one it re-ran (`rerun_of`). Only the newest answer of a
fold can be re-run again. Both reads here go through the SDK's `MeshGraphRouteReads.find`.

Who may read a re-run is ownership, not a class: the answer must be PRODUCED_FOR the person. A re-run
they do not own counts as missing, so its id never reaches them (saf, 2026-12-24). The walk stops at
the first answer the person may not read. It never looks behind it, even for one the person owns.
"""
from __future__ import annotations

import logging
import secrets
from collections.abc import Sequence
from typing import Any

from iagent_mesh import Initiator
from iagent_mesh.interfaces import MeshGraphRouteReads, RedactionRecord

from agent_fleet.utils.mesh_route_reads import Neo4jRouteReads, RouteEntity

from .artifact_reads import ANSWER_ARTIFACT_KIND, GatewayArtifacts

logger = logging.getLogger(__name__)

_ANSWER = "AnswerArtifact"
#: The longest chain of re-runs that is walked.
_MAX_STEPS = 200


def _audit(record: RedactionRecord) -> None:
    logger.info("redaction operation=%s subject=%s withheld=%d",
                record.operation, record.subject, record.redacted_count)


def _reads(driver: Any, answer_id: str) -> MeshGraphRouteReads:
    """The reads for one step up from `answer_id`.

    Both gates ask `GatewayArtifacts.get` whether an answer was PRODUCED_FOR the person. The delegate
    map is empty, so a workflow's delegate is admitted to nothing. The label gate asks it about the
    answer the step starts from: a person who does not own that one may read no re-run of it.
    """
    answers = GatewayArtifacts(driver, dict)

    def owned(who: Initiator, ids: Sequence[str]) -> list[str]:
        return [i for i in ids if answers.get(who, kind=ANSWER_ARTIFACT_KIND, id=i).rows]

    def label_gate(who: Initiator, labels: Sequence[str]) -> list[str]:
        return list(labels) if owned(who, [answer_id]) else []

    return Neo4jRouteReads(
        driver=driver,
        entities={_ANSWER: RouteEntity(key="id", may_read=owned)},
        label_gate=label_gate,
        audit=_audit,
        cursor_key=secrets.token_bytes(32),  # only the first page is ever read
        result_cap=1,
        match_properties={_ANSWER: ("rerun_of", "canvas_id")},
        order_properties={_ANSWER: ("accepted_at",)},
        closure_depths={},
    )


def newest_rerun(driver: Any, user_id: str, answer_id: str) -> str | None:
    """The latest re-run of `answer_id` that this person owns and that is on no canvas, or None.
    Raises when the store or an ownership check could not answer: that is not a None."""
    read = _reads(driver, answer_id).find(
        Initiator(subject=user_id, kind="person"),
        label=_ANSWER, equals={"rerun_of": answer_id}, absent=["canvas_id"],
        order_by="accepted_at", descending=True,
    )
    if not read.answered_ok:
        raise RuntimeError(f"the re-runs of an answer could not be read ({read.outcome})")
    return read.rows[0].items[0].uri if read.rows else None


def newest_in_fold(driver: Any, user_id: str, answer_id: str) -> str:
    """The last answer reached by going from each answer to its latest re-run."""
    for _ in range(_MAX_STEPS):
        later = newest_rerun(driver, user_id, answer_id)
        if later is None:
            break
        answer_id = later
    return answer_id
