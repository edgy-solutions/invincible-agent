"""Gateway v0.2 registration saga.

Per ADR-0006 §Addendum (2026-06-13): bounded forward-retry on each
step, durable compensation on exhausted retries, atomic from the
substrate's perspective once the saga completes.

**This file ships the saga LOGIC. The Restate VirtualObject wiring is
a v0.2.1 follow-up.** The architectural decision in the ADR addendum
specifies Restate as the durability layer for two reasons: forward-
retry semantics and virtual-object serialization on (verb_iri,
_tool_urn). The first is replicable in plain Python (this module);
the second is currently a single-process limitation (the FastAPI
process handles registrations serially within itself, but two gateway
replicas could race). The conjunctive-read invariant — which is what
makes rollback safe — does not depend on Restate; it depends on the
substrate writes being structured so a partial state is unrouted by
the routing layer. The Restate integration tightens the worst-case
bounds (gateway crash mid-saga, multi-replica races) but does not
change the safety class.

Sequence per request:
  1. Contract D check (read-only; the existing function).
  2. Neo4j MERGE.
  3. Weaviate upsert.
  4. Read-back probe against BOTH stores.
  5. (Async, fire-and-forget) DataHub MCP emit for governance history.
  6. Return 200.

On any step #2-4 failing:
  - Restart that step with exponential backoff up to the saga budget
    (REGISTER_SAGA_BUDGET_S env, default 15s).
  - On exhausted retries, compensate: best-effort DELETE of whatever
    wrote, in reverse order. Compensation failures log loudly but
    don't fail-the-fail — orphan half-writes are benign under the
    conjunctive-read invariant (an orphan Neo4j edge without its
    Weaviate row is not in the LLM's constrained enum, so it doesn't
    route).
  - Return 5xx so the caller retries against a clean (or benignly-
    orphan'd) substrate.

The saga is sequenced and synchronous from the caller's perspective.
It is reentrant on the same `(verb_iri, _tool_urn)` identity: the
substrate writers use deterministic identities and idempotent upserts,
so a retried registration sees the same end state.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Optional

# Dual import: container layout has v2_substrate as a sibling module
# (no package context); dev uses the full package path.
try:
    from agent_fleet.mesh_registrar import v2_substrate as substrate
except ImportError:
    import v2_substrate as substrate  # type: ignore[no-redef]
# A failure is told as a reason, the exception's type and the sha8 of its text: in the outcome's
# `reason`, which the caller reads and Restate stores, and in every line here (saf, 2026-12-24).
try:
    from utils.failure_text import failure  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.failure_text import failure

logger = logging.getLogger(__name__)


REGISTER_SAGA_BUDGET_S = float(os.getenv("REGISTER_SAGA_BUDGET_S", "15"))
"""Total wall-clock budget for a single registration's forward-retry
phase. Past this, the saga compensates and returns 5xx. Tuned per the
cluster's observed transient-blip floor; raise via the helm value
``meshRegistrar.registerSagaBudgetSeconds`` if exhaustion becomes
non-rare without an underlying-blip root cause."""

REGISTER_SAGA_STEP_INITIAL_BACKOFF_S = 0.2
REGISTER_SAGA_STEP_MAX_BACKOFF_S = 2.0


# ---------------------------------------------------------------------------
# Saga step result + retry harness
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SagaOutcome:
    """What the saga did. Returned to the gateway HTTP handler."""

    status: str  # "registered" | "compensated" | "rejected_contract_d"
    http_code: int
    reason: str
    neo4j_written: bool
    weaviate_written: bool
    probe: dict | None
    forward_retry_attempts: int
    elapsed_s: float


def _now() -> float:
    return time.monotonic()


def _told(exc: Exception) -> str:
    """`failure(exc)`; first our own sentence naming the store, when the read-back failed."""
    if isinstance(exc, substrate.RegistrationNotReadBack):
        words = substrate.NOT_READ_BACK[exc.store, exc.answered]
        return f"{words}: {failure(exc if exc.answered else exc.__cause__)}"
    return failure(exc)


def _retry_step(
    *,
    name: str,
    step_fn: Callable[[], None],
    deadline: float,
) -> int:
    """Run ``step_fn`` with bounded forward-retry up to ``deadline``.

    Returns the attempt count on success. Raises the last exception on
    exhausted retries. ``step_fn`` MUST be idempotent: a retried run
    of an already-successful step is a no-op via the substrate's
    deterministic identity.
    """
    backoff = REGISTER_SAGA_STEP_INITIAL_BACKOFF_S
    attempts = 0
    last_exc: Exception | None = None
    while _now() < deadline:
        attempts += 1
        try:
            step_fn()
            return attempts
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            remaining = deadline - _now()
            if remaining <= 0:
                break
            sleep_for = min(backoff, max(remaining * 0.5, 0.05))
            logger.warning(
                "saga step %r attempt %d failed (%s); retrying in %.2fs "
                "(remaining budget %.2fs)",
                name, attempts, _told(exc), sleep_for, remaining,
            )
            time.sleep(sleep_for)
            backoff = min(backoff * 2, REGISTER_SAGA_STEP_MAX_BACKOFF_S)
    # Exhausted
    assert last_exc is not None
    logger.error(
        "saga step %r EXHAUSTED retries after %d attempts: %s",
        name, attempts, _told(last_exc),
    )
    raise last_exc


# ---------------------------------------------------------------------------
# The saga itself
# ---------------------------------------------------------------------------


def run_registration_saga(
    *,
    driver: Any,
    weaviate_client: Any,
    verb_iri: str,
    input_uri: str,
    output_uri: str,
    tool_urn: str,
    rel_props: dict,
    description: str,
    endpoint_url: str | None,
    owner_persona: str,
    domains: list[str],
    cost_class: str,
    requires_human_approval: bool,
    synonyms: list[str],
    anti_synonyms: list[str],
    # SECOND SPECIES PAYLOAD, defaulted so every existing caller is unchanged.
    # A presentation row needs more than the triple: whose menu it is on, what
    # archetype to name, which fields that archetype needs, and whether it
    # recomputes. Without them the row carries the edge and not the MENU.
    tool_kind: str = "Engine",
    frontend_id: str = "",
    archetype: str = "",
    frontend_version: str = "",
    expected_fields: list[str] | None = None,
    recomputes: bool | None = None,
    budget_s: float | None = None,
) -> SagaOutcome:
    """Execute the v0.2 atomic registration saga end-to-end.

    Caller (the FastAPI ``/v1/register`` handler) is responsible for:
      - Contract D check BEFORE invoking this (already implemented at
        ``mesh_registrar/main.py``).
      - Building ``rel_props`` from the manifest's customProperties.
      - Awaiting the SagaOutcome and translating it into HTTP.
      - Enqueuing the DataHub MCP emit out-of-band (governance history
        is decorrelated from the substrate outcome per the priors).
    """
    budget = budget_s if budget_s is not None else REGISTER_SAGA_BUDGET_S
    started = _now()
    deadline = started + budget

    neo4j_written = False
    weaviate_written = False
    forward_retry_attempts = 0
    probe_result: dict | None = None

    # Step: Neo4j MERGE -----------------------------------------------------
    try:
        attempts = _retry_step(
            name="merge_neo4j_predicate_edge",
            step_fn=lambda: substrate.merge_neo4j_predicate_edge(
                driver=driver,
                verb_iri=verb_iri,
                input_uri=input_uri,
                output_uri=output_uri,
                tool_urn=tool_urn,
                rel_props=rel_props,
            ),
            deadline=deadline,
        )
        forward_retry_attempts += attempts
        neo4j_written = True

        # Step: PARAMETERISED_BY, so the pool reaches this verb from a class it TAKES ---------
        #
        # DERIVED FROM `rel_props["slots"]`, NOT FROM A SECOND PARAMETER, and that is the whole
        # point. The edges and the relationship property then state one declaration; a separate
        # `slots=` argument could carry a different value than the one written to the graph,
        # which is the two-readers-disagreeing defect the edge design exists to avoid.
        #
        # NON-FATAL BY DESIGN. The verb edge is already committed. A parameterisation failure
        # costs the WIDENING — the verb stays reachable through its own subject via the coverage
        # leg — so compensating the whole registration would remove a working verb to protect an
        # enhancement it never had. Logged at ERROR with the verb named, and the next
        # registration (the reregister hook backfills) retries the sync from scratch, because
        # the write is a SYNC rather than an append and so carries no partial state forward.
        try:
            _pb = substrate.sync_parameterised_by_edges(
                driver=driver,
                verb_iri=verb_iri,
                input_uri=input_uri,
                tool_urn=tool_urn,
                slots=json.loads(rel_props.get("slots") or "[]"),
            )
            if _pb["written"] or _pb["deleted"]:
                logger.info(
                    "parameterised_by: %s wrote %d edge(s), removed %d stale",
                    verb_iri, len(_pb["written"]), _pb["deleted"],
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "parameterised_by: sync FAILED for %s (%s). The verb is registered and "
                "reachable through its own subject, but NOT through classes it merely takes as "
                "parameters. This is a shortfall in the pool, not an outage: a question whose "
                "only resolvable instance is one of those parameters will not reach this verb.",
                verb_iri, failure(exc, "NEO4J_URI"),
            )
    except Exception as exc:  # noqa: BLE001
        # Nothing wrote (or N partially wrote but the retry harness
        # treated it as failure — apoc.merge.relationship is atomic per
        # transaction, so this is unambiguous). No compensation needed.
        return SagaOutcome(
            status="compensated",
            http_code=503,
            reason=(
                f"Neo4j merge failed: {failure(exc)}. "
                f"No substrate write landed; caller can retry."
            ),
            neo4j_written=False,
            weaviate_written=False,
            probe=None,
            forward_retry_attempts=forward_retry_attempts,
            elapsed_s=_now() - started,
        )

    # Step: Weaviate upsert -------------------------------------------------
    # ONE set of row arguments for both writes of this row: the upsert here and the
    # mark-complete at the commit point, which is a second full write (the SDK writer replaces
    # whole objects). Built once so the two cannot drift apart.
    predicate_row = {
        "weaviate_client": weaviate_client,
        "verb_iri": verb_iri,
        "input_uri": input_uri,
        "output_uri": output_uri,
        "description": description,
        "endpoint_url": endpoint_url,
        "owner_persona": owner_persona,
        "domains": domains,
        "cost_class": cost_class,
        "requires_human_approval": requires_human_approval,
        "synonyms": synonyms,
        "anti_synonyms": anti_synonyms,
        "tool_urn": tool_urn,
        "tool_kind": tool_kind,
        "frontend_id": frontend_id,
        "archetype": archetype,
        "frontend_version": frontend_version,
        "expected_fields": expected_fields,
        "recomputes": recomputes,
    }
    #: The `registered_at` the LAST successful upsert attempt stored; the mark-complete write
    #: carries it, so completing a registration does not move the row's write time.
    first_write: dict = {}

    def _upsert_predicate_row() -> None:
        first_write["registered_at"] = substrate.upsert_weaviate_predicate_row(**predicate_row)

    try:
        attempts = _retry_step(
            name="upsert_weaviate_predicate_row",
            step_fn=_upsert_predicate_row,
            deadline=deadline,
        )
        forward_retry_attempts += attempts
        weaviate_written = True
    except Exception as exc:  # noqa: BLE001
        # Compensation: DELETE the Neo4j edge we just wrote so the
        # substrate returns to its empty state.
        _compensate_neo4j_best_effort(
            driver=driver,
            verb_iri=verb_iri,
            input_uri=input_uri,
            output_uri=output_uri,
            tool_urn=tool_urn,
        )
        return SagaOutcome(
            status="compensated",
            http_code=503,
            reason=(
                f"Weaviate upsert failed after Neo4j merge succeeded: "
                f"{failure(exc)}. Neo4j edge compensated; "
                f"caller can retry against clean substrate."
            ),
            neo4j_written=False,  # compensation attempted; orphan is benign under invariant
            weaviate_written=False,
            probe=None,
            forward_retry_attempts=forward_retry_attempts,
            elapsed_s=_now() - started,
        )

    # Step: Compensate-on-rescope sweep -------------------------------------
    # Runs after the upsert succeeded — surgically deletes the engine's
    # OWN rename-stale rows (same tool_urn, same verb_iri, different
    # canonical input_uri). Cross-engine isolation is structural: the
    # tool_urn match prevents touching any other engine's records.
    # Failure here MUST NOT roll back the registration — the new row
    # is already in. Logged at WARNING; the dedup guard catches the
    # residue. See tests/test_compensate_on_rescope_sweep.py for the
    # surgical-scope assertions against the live contamination shape.
    try:
        deleted = substrate.sweep_stale_weaviate_predicate_rows(
            weaviate_client=weaviate_client,
            verb_iri=verb_iri,
            current_input_uri=input_uri,
            tool_urn=tool_urn,
        )
        if deleted:
            print(
                f"[saga] sweep_stale_weaviate_predicate_rows: "
                f"tool_urn={tool_urn} verb_iri={verb_iri} "
                f"deleted {len(deleted)} stale row(s): "
                f"{[d['input_uri'] for d in deleted]}"
            )
    except Exception as sweep_exc:  # noqa: BLE001
        print(
            f"[saga] WARNING sweep_stale_weaviate_predicate_rows failed "
            f"(non-fatal — registration succeeded; dedup guard will "
            f"surface residual duplicates): "
            f"tool_urn={tool_urn} verb_iri={verb_iri} "
            f"{failure(sweep_exc, 'WEAVIATE_HTTP_HOST', 'WEAVIATE_GRPC_HOST')}"
        )

    # Step: Read-back probe -------------------------------------------------
    try:
        attempts = _retry_step(
            name="probe_both_stores",
            step_fn=lambda: _capture_probe(
                box=lambda r: setattr(_probe_box, "value", r),
                fn=lambda: substrate.probe_both_stores(
                    driver=driver,
                    weaviate_client=weaviate_client,
                    verb_iri=verb_iri,
                    input_uri=input_uri,
                    output_uri=output_uri,
                    tool_urn=tool_urn,
                    frontend_id=frontend_id,
                    archetype=archetype,
                    frontend_version=frontend_version,
                ),
            ),
            deadline=deadline,
        )
        forward_retry_attempts += attempts
        probe_result = _probe_box.value
    except Exception as exc:  # noqa: BLE001
        # Compensation: BOTH writes claimed success but the probe
        # disagrees. Roll both back.
        _compensate_weaviate_best_effort(
            weaviate_client=weaviate_client,
            verb_iri=verb_iri,
            input_uri=input_uri,
            frontend_id=frontend_id,
            archetype=archetype,
            frontend_version=frontend_version,
        )
        _compensate_neo4j_best_effort(
            driver=driver,
            verb_iri=verb_iri,
            input_uri=input_uri,
            output_uri=output_uri,
            tool_urn=tool_urn,
        )
        return SagaOutcome(
            status="compensated",
            http_code=503,
            reason=(
                f"Read-back probe failed after both writes claimed "
                f"success: {_told(exc)}. Both stores "
                f"compensated; caller can retry."
            ),
            neo4j_written=False,
            weaviate_written=False,
            probe=None,
            forward_retry_attempts=forward_retry_attempts,
            elapsed_s=_now() - started,
        )

    # ── COMMIT POINT. The probe has confirmed BOTH stores; only now is this
    # registration COMPLETE, and only now may a single-store reader trust the
    # row. Stamped as the saga's final act so the field can never mean "a write
    # landed" — it means "this finished".
    #
    # Best-effort by design: the registration genuinely succeeded, and failing
    # the whole thing because the marker did not stick would compensate a good
    # write for a bookkeeping miss. An unmarked row is treated as incomplete by
    # readers, so the failure mode is a capability that is INVISIBLE until the
    # next registration — degraded and self-healing, never wrong.
    try:
        _marked = substrate.mark_registration_complete(
            registered_at=first_write["registered_at"],
            **predicate_row,
        )
        if not _marked:
            logger.warning(
                "registration completed but the row could not be marked complete "
                "(verb_iri=%r input_uri=%r frontend_id=%r): readers will treat it "
                "as incomplete until the next registration.",
                verb_iri, input_uri, frontend_id,
            )
        elif tool_kind == "Presentation":
            _evict_versions_best_effort(
                weaviate_client=weaviate_client,
                frontend_id=frontend_id,
                keep_version=frontend_version,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "registration completed but marking failed (%s); the capability "
            "stays invisible to readers until re-registered.",
            failure(exc, "WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST"),
        )

    return SagaOutcome(
        status="registered",
        http_code=200,
        reason="ok",
        neo4j_written=True,
        weaviate_written=True,
        probe=probe_result,
        forward_retry_attempts=forward_retry_attempts,
        elapsed_s=_now() - started,
    )


# ---------------------------------------------------------------------------
# Best-effort compensation — orphan half-writes are benign under the
# conjunctive-read invariant, so compensation failures log loudly but
# don't fail-the-fail.
# ---------------------------------------------------------------------------


def _compensate_neo4j_best_effort(
    *,
    driver: Any,
    verb_iri: str,
    input_uri: str,
    output_uri: str,
    tool_urn: str,
) -> None:
    try:
        deleted = substrate.compensate_neo4j_predicate_edge(
            driver=driver,
            verb_iri=verb_iri,
            input_uri=input_uri,
            output_uri=output_uri,
            tool_urn=tool_urn,
        )
        logger.info(
            "saga compensation: DELETE Neo4j edge for verb_iri=%r tool_urn=%r "
            "(deleted=%d)",
            verb_iri, tool_urn, deleted,
        )
    except Exception as exc:  # noqa: BLE001
        # ADR-0006 §Addendum: orphan half-writes are benign under the
        # conjunctive-read invariant. Log loudly and continue — the
        # next reconciliation cycle (or a future re-registration) will
        # converge the substrate.
        logger.error(
            "saga compensation FAILED to DELETE Neo4j edge for "
            "verb_iri=%r tool_urn=%r: %s. Orphan is benign under "
            "the conjunctive-read invariant (unrouted because Weaviate "
            "has no row); reconciliation will clean it up.",
            verb_iri, tool_urn, failure(exc, "NEO4J_URI"),
        )


def _evict_versions_best_effort(
    *, weaviate_client: Any, frontend_id: str, keep_version: str,
) -> None:
    """Drop menus of frontend versions that are no longer served.

    Presentation species only, and only after the new version's row is marked
    complete, so a failed registration never evicts the menu a stale tab is still
    using. Retention comes from ``FRONTEND_VERSION_RETENTION_S`` (default 86400).
    Best-effort: eviction is hygiene, and failing a good registration for it
    would compensate a good write.
    """
    try:
        retention_s = float(os.getenv("FRONTEND_VERSION_RETENTION_S", "86400"))
    except ValueError:
        retention_s = 86400.0
    try:
        evicted = substrate.evict_undeployed_frontend_versions(
            weaviate_client=weaviate_client,
            frontend_id=frontend_id,
            keep_version=keep_version,
            retention_s=retention_s,
            now=datetime.now(timezone.utc),
        )
        logger.info(
            "evicted undeployed frontend versions for frontend_id=%r keep=%r: %s",
            frontend_id, keep_version, evicted,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "frontend version eviction failed for frontend_id=%r: %s",
            frontend_id, failure(exc, "WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST"),
        )


def _compensate_weaviate_best_effort(
    *, weaviate_client: Any, verb_iri: str, input_uri: str,
    frontend_id: str = "", archetype: str = "", frontend_version: str = "",
) -> None:
    try:
        deleted = substrate.compensate_weaviate_predicate_row(
            weaviate_client=weaviate_client,
            verb_iri=verb_iri,
            input_uri=input_uri,
            frontend_id=frontend_id,
            archetype=archetype,
            frontend_version=frontend_version,
        )
        logger.info(
            "saga compensation: DELETE Weaviate Predicate row for "
            "verb_iri=%r input_uri=%r (deleted=%s)",
            verb_iri, input_uri, deleted,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "saga compensation FAILED to DELETE Weaviate Predicate row "
            "for verb_iri=%r input_uri=%r: %s. Orphan is benign "
            "under the conjunctive-read invariant (unrouted because "
            "Neo4j has no compat edge); reconciliation will clean it up.",
            verb_iri, input_uri, failure(exc, "WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST"),
        )


# ---------------------------------------------------------------------------
# Probe-capture box — gives _retry_step a way to return a value
# ---------------------------------------------------------------------------


class _ProbeBox:
    value: dict | None = None


_probe_box = _ProbeBox()


def _capture_probe(*, box: Callable[[dict], None], fn: Callable[[], dict]) -> None:
    """Run fn, capture its return into box. Wrapper to fit ``_retry_step``'s
    signature (which takes a void callable)."""
    result = fn()
    box(result)
