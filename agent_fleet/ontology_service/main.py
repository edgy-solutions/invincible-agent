"""
Engine O — Ontology Reasoner Microservice

A lightweight FastAPI service that translates natural language into standard
IOF/MIMOSA sustainment terms using an RDF graph and BAML-based LLM
classification.

This service does NO compute or orchestration. It strictly:
1. Loads the IOF MRO ontology (.ttl) into an rdflib graph on startup.
2. Queries the graph for active ontology classes and their definitions.
3. Passes the user query + ontology context to BAML ClassifyDomainIntent.
4. Returns a SemanticResolution response.

Run: uvicorn agent_fleet.ontology_service.main:app --host 0.0.0.0 --port 8084
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import sys
import time
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

import rdflib
import weaviate
import weaviate.classes as wvc
from neo4j import GraphDatabase
from neo4j.exceptions import ServiceUnavailable, SessionExpired, TransientError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Add baml_shared to the Python path so we can import the generated client.
# In CNB containers, baml_client is copied locally — this is only for dev.
# ---------------------------------------------------------------------------
try:
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    _BAML_CLIENT_PATH = _REPO_ROOT / "baml_shared" / "baml_client"
    if str(_BAML_CLIENT_PATH) not in sys.path:
        sys.path.insert(0, str(_BAML_CLIENT_PATH))
except IndexError:
    pass  # Running in CNB container — baml_client is already in /workspace/

# Before the generated client: BAML prints every prompt and reply to the service log unless this runs first.
try:
    from utils import model_library_log  # noqa: F401
except ImportError:
    from agent_fleet.utils import model_library_log  # noqa: F401

from baml_client import b  # noqa: E402  — BAML async client
from baml_py import AbortController  # noqa: E402
from baml_py.errors import BamlAbortError, BamlValidationError  # noqa: E402
from baml_client.types import SemanticResolution as BamlSemanticResolution  # noqa: E402
from baml_client.type_builder import TypeBuilder

# Telemetry (ADR-0038): join Engine O's work to the caller's trace. telemetry.py sits at /app
# in the fleet image; guarded so the engine runs identically when the shim/leaf is absent.
try:
    from telemetry import observed_trace, MAPPING, build_trace_values, emit_misses  # noqa: E402
except Exception:  # pragma: no cover — telemetry never load-bearing
    from contextlib import contextmanager as _cm

    @_cm
    def observed_trace(*_a, **_k):  # type: ignore[misc]
        yield

    def emit_misses():  # None = no telemetry leaf here, so nothing emitted, nothing missed
        return None

    def build_trace_values(**_k):  # type: ignore[misc]
        return {}

    MAPPING = None

# Initialize runtime BAML configuration logic
def routing_call_options(call):  # fallback: no llm_utils, no per-call options
    return {}


try:
    from llm_utils import init_baml_client, routing_call_options
    b = init_baml_client(b)
except ImportError:
    try:
        from agent_fleet.llm_utils import init_baml_client, routing_call_options
        b = init_baml_client(b)
    except ImportError:
        pass

# ENGINE O JOINS AN IDENTICAL MODEL CALL THAT IS STILL RUNNING. Architect ruling 2026-10-20:
# "Engine O dedupes identical in-flight calls (prompt hash; a retry joins the running call
# instead of starting another)". MEASURED 2026-10-20 (revision 199): Engine A re-posted the same
# prompt 4 and 8 times while the first ClassifyDomainIntent call (max 52,553 ms) was still
# running, and every abandoned call completed as a full model call. A cache would have caught
# none of them; this does not cache -- see inflight.py.
try:
    from inflight import CoalescingClient  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.ontology_service.inflight import CoalescingClient
# A CONFIDENCE WRITTEN AS WORDS IS READ (Chris, 2026-12-03). Innermost, so the recorder records the
# one model call as it was made, and every caller gets the reply as read.
try:
    from readable_confidence import (  # type: ignore[no-redef]
        MARK as _CONFIDENCE_UNREAD, ReadableConfidenceClient, confidence_unread as _confidence_unread)
except ImportError:
    from agent_fleet.ontology_service.readable_confidence import (
        MARK as _CONFIDENCE_UNREAD, ReadableConfidenceClient, confidence_unread as _confidence_unread)
b = ReadableConfidenceClient(b)


def _with_unread_mark(provenance: dict | None, result) -> dict | None:
    """/resolve's provenance with the subject reply's mark beside `recall_override`, when the model's
    confidence could not be read. Unchanged otherwise: a confidence that was read carries no mark."""
    if not _confidence_unread(result):
        return provenance
    return {**(provenance or {}), _CONFIDENCE_UNREAD: True}


# EACH MODEL CALL IS RECORDED AS A LANGFUSE GENERATION (architect ruling 2026-11-24): model and
# version, parameters, tokens, a hash of the rendered prompt and of the reply; the TEXT only where
# a deployment setting turns it on (model_generations.TEXT_SETTING). INSIDE the coalescer, so a
# call that joins a running call makes no model call and records nothing.
try:  # pragma: no cover - import path differs by runtime
    from utils.prompt_ceiling import CeilingClient, ceiling_from_env
    from utils.model_generations import GenerationRecordingClient
except ImportError:  # pragma: no cover
    from agent_fleet.utils.prompt_ceiling import CeilingClient, ceiling_from_env
    from agent_fleet.utils.model_generations import GenerationRecordingClient

#: Read once, so a bad value stops the engine here rather than a call later.
PROMPT_CEILING_CHARS = ceiling_from_env("O")
b = CeilingClient(GenerationRecordingClient(b), PROMPT_CEILING_CHARS, "O")
b = CoalescingClient(b, log=logging.getLogger(__name__))
# WHAT ONE QUESTION KEEPS FOR A FEW SECONDS (Chris's order, via the architect, 2026-12-03): a
# provider's reply, and the one thing the question names. Both are off unless set; short_reuse.py
# holds the key and the settings.
try:
    import short_reuse as _short_reuse  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.ontology_service import short_reuse as _short_reuse
_LOOKUP_REPLIES = _short_reuse.ShortStore()
_NAMED_THINGS = _short_reuse.ShortStore()
_EARLY_SUBJECTS = _short_reuse.ShortStore(maxsize=64)

# Shared embedding helper (agent_fleet/utils/embed.py). Container flat-layout
# and source-layout both supported. embed_query is for READ paths — it
# applies the nomic-embed-text task prefix that pairs with embed_document's
# write-side prefix. NEVER call embed_document from a query path or vice
# versa; the prefixes split the embedding space.
#
# `observe_query_embedding` is the SAME call with its identity attached — one response carrying the
# vector AND the model that served it, which is what the mesh reader compares against a collection
# marker. It is imported through the same dual-layout dance rather than a second one, so a layout
# that breaks breaks in one place.
try:  # pragma: no cover - import path differs by runtime
    from utils.pdp_answer import check_answer, decision_answer  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.pdp_answer import check_answer, decision_answer
try:
    from utils.embed import embed_query, observe_query_embedding  # container flat layout
except ImportError:
    from agent_fleet.utils.embed import (  # source layout
        embed_query,
        observe_query_embedding,
    )

# Follow-on offers (ADR-0011, revision 2026-12-07): off unless FOLLOW_ON_OFFERS is set.
try:
    from utils.follow_ons import (  # container flat layout
        accept as follow_on_accept,
        offer_follow_ons,
        offers_enabled,
        row_class as follow_on_row_class,
    )
    from utils.output_rows import load_output_rows
except ImportError:  # pragma: no cover - source layout
    from agent_fleet.utils.follow_ons import (
        accept as follow_on_accept,
        offer_follow_ons,
        offers_enabled,
        row_class as follow_on_row_class,
    )
    from agent_fleet.utils.output_rows import load_output_rows

# ---------------------------------------------------------------------------
# Fleet-standard utilities
# ---------------------------------------------------------------------------
try:
    from utils.weaviate_utils import create_weaviate_client
except ImportError:
    try:
        from agent_fleet.utils.weaviate_utils import create_weaviate_client
    except ImportError:
        # Fallback for flat layout in container
        from weaviate_utils import create_weaviate_client

# ---------------------------------------------------------------------------
# ADR-0015 Phase 1: routing-decisions audit (structured-log substrate).
# ---------------------------------------------------------------------------
# The ADR proposes a Postgres `routing_decisions` table. Phase 1 emits the
# same row shape as a single-line JSON log, so:
#   (a) every /search_predicates decision is queryable via existing log
#       aggregation (Loki/Datadog/Langfuse — no new infra),
#   (b) ADR-0016 §5's revisit trigger has the per-decision substrate it
#       needs without waiting for Postgres ops,
#   (c) ADR-0017's X-Presentation-Path field gets a destination (cortex-bff
#       reads the header and emits its own routing_decision log with
#       presentation_path populated; Engine O writes the engine-routing
#       half).
# Phase 2 (deferred): swap the print() for an async INSERT into a
# bounded asyncio queue draining to Postgres. The row shape is intentionally
# isomorphic to the ADR §3 SQL DDL so the swap is mechanical.
_routing_audit_logger = logging.getLogger("iagent.routing.audit")
# Always emit to stdout so kubectl logs / fluentbit pick it up.
if not _routing_audit_logger.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(message)s"))
    _routing_audit_logger.addHandler(_h)
    _routing_audit_logger.setLevel(logging.INFO)
    _routing_audit_logger.propagate = False


def _routing_candidates_raw(hits: list[dict]) -> list[dict]:
    """The audit row's ``candidates_raw`` items, one per candidate; shared by both handlers."""
    return [
        {
            "verb_iri": h.get("verb_iri"),
            "endpoint": h.get("endpoint"),
            "score": h.get("score"),
            "domains": h.get("domains"),
            "cost_class": h.get("cost_class"),
        }
        for h in hits
    ]


def _emit_routing_decision(
    *,
    source: str,
    request_id: str | None,
    user_id: str | None,
    sub_query: str,
    entitled_domains: list[str],
    candidates_raw: list[dict],
    picked_engine: str | None,
    picked_verb: str | None,
    pick_score: float | None,
    pick_margin: float | None,
    fallback_reason: str | None,
    search_ms: int,
    total_ms: int,
    endpoint: str | None = None,
    classifier_confidence: float | None = None,
    classifier_reasoning: str | None = None,
) -> None:
    """Emit one routing-decision row as a single-line JSON log.

    Written by BOTH verb-picking handlers, ``/search_predicates`` and
    ``/classify_predicate`` (the supervisor's live path). ``endpoint``,
    ``classifier_confidence`` and ``classifier_reasoning`` are keys ADDED to the
    ADR-0015 §3 shape: always present, null when the writer has none (every
    ``/search_predicates`` row carries nulls for the classifier pair).

    The schema mirrors the ADR-0015 §3 SQL DDL exactly so the eventual
    Phase 2 INSERT is a column-for-column copy. ``candidates_filt`` is
    omitted here because the current ``predicate_hybrid_search`` returns
    the post-filter list directly; if we later split raw vs filtered the
    field gets added without breaking consumers.
    """
    try:
        record = {
            "event": "routing_decision",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "source": source,
            "request_id": request_id,
            "user_id": user_id,
            "sub_query": sub_query,
            "entitled_domains": entitled_domains,
            "candidates_raw": candidates_raw,
            "picked_engine": picked_engine,
            "picked_verb": picked_verb,
            "pick_score": pick_score,
            "pick_margin": pick_margin,
            "fallback_reason": fallback_reason,
            "search_ms": search_ms,
            "total_ms": total_ms,
            "endpoint": endpoint,
            "classifier_confidence": classifier_confidence,
            "classifier_reasoning": classifier_reasoning,
        }
        _routing_audit_logger.info(json.dumps(record, default=str))
    except Exception:  # noqa: BLE001 — never let audit emit kill a request
        pass


# ---------------------------------------------------------------------------
# RDF namespace constants
# ---------------------------------------------------------------------------
OWL = rdflib.Namespace("http://www.w3.org/2002/07/owl#")
RDFS = rdflib.Namespace("http://www.w3.org/2000/01/rdf-schema#")
SKOS = rdflib.Namespace("http://www.w3.org/2004/02/skos/core#")
IOF_ANN = rdflib.Namespace(
    "https://spec.industrialontologies.org/ontology/annotation/"
)
IOF_CONSTRUCT = rdflib.Namespace(
    "https://spec.industrialontologies.org/ontology/construct/"
)

# ---------------------------------------------------------------------------
# Global graph and Hybrid Setup
# ---------------------------------------------------------------------------
import os
import httpx

#: The `provider` this engine registers its own `mesh:resolveInstance` verb under. ONE constant,
#: read by the registration and by `_call_resolver`, which answers a row carrying it IN-PROCESS
#: (ruled 2026-11-19, Q2: "Engine O answers its own provider in-process").
_SELF_RESOLVE_PROVIDER = "engine_o_sustainment"

# A FAULT CODE, RESOLVED IN THE MAINTENANCE GRAPH (ruled 2026-12-31: Option A, every module that
# states the code, behind #1031's switch). The matching is `fault_code_provider.py`; the route is
# `/resolve_fault_code`. With the switch off, nothing is registered and the route answers nothing.
try:
    import fault_code_provider as _fc  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service import fault_code_provider as _fc
# A LITERAL, not _fc.PROVIDER: scripts/offered_palette.py reads this registration statically and
# cannot import the provider module; a test pins the two equal.
_FAULT_CODE_PROVIDER = "engine_o_maintenance_fault_code"
_FAULT_CODES_ASKED = os.getenv(_fc.SWITCH)
FAULT_CODES_RESOLVED = _fc.switched_on(_FAULT_CODES_ASKED)
print(
    f"fault codes resolved: {'ON' if FAULT_CODES_RESOLVED else 'OFF'} "
    f"({'explicit config' if _FAULT_CODES_ASKED is not None else 'DEFAULT (off)'}) "
    f"[ontology_service: {_fc.SWITCH}]",
    flush=True,
)

# ─── ADR-0025 ontology-IRI visibility gate ──────────────────────────────────
# Filters the OntologyClass candidate pool through Topaz can_view BEFORE BAML
# classifies (select-from-authorized-set). Single-decider: Topaz decides via the
# ontology_can_view rego; this only ASKS. Flag-gated (dark-launch OFF); when off,
# _can_view_class returns True (no filtering) so behavior is unchanged.
ENABLE_AGENTIC_AUTH = os.getenv("ENABLE_AGENTIC_AUTH", "false").lower() in ("true", "1", "yes")
# Authorizer (Is API) — same endpoint the DA-read gate uses (central_gateway).
TOPAZ_AUTHORIZER_URL = os.getenv("TOPAZ_AUTHORIZER_URL") or os.getenv("TOPAZ_URL") or "http://topaz-svc:8383"
# The per-deployment default for classes with NO compartment assignment. Passed
# to the rego as a POLICY INPUT (not hardcoded): "releasable" (demo/unclassified
# — ordinary vocabulary visible to all) or "deny" (classified — unassigned class
# invisible, fail-CLOSED; assign everything to compartments → whole ontology
# secret). THIS is the configurable-default the compartment ruling requires.
ONTOLOGY_DEFAULT_VISIBILITY = os.getenv("ONTOLOGY_DEFAULT_VISIBILITY", "releasable").lower()


#: The 503 of an authorizer that could not be asked about a class, on every route that asks.
_AUTHORIZER_UNAVAILABLE = {
    "error": "authorization_unavailable",
    "message": "the authorizer could not be asked, or its answer could not be read",
}


def _can_view_class(caller_email: str, iri: str) -> bool:
    """Ask Topaz whether ``caller_email`` may SEE ontology class ``iri``.

    Single-decider: evaluates the ``invincible_agent.ontology.can_view`` rego
    (compartment grant OR unassigned+releasable). Fail-CLOSED (deny) on any
    error — a security gate must not fail open. A malformed answer is a 503 (the
    outage class), not a deny. No-op (True) when the flag is off, so /resolve is
    unaffected until ENABLE_AGENTIC_AUTH flips.
    """
    if not ENABLE_AGENTIC_AUTH:
        return True
    if not iri:
        return False
    try:
        resp = httpx.post(
            f"{TOPAZ_AUTHORIZER_URL}/api/v2/authz/is",
            headers={"Content-Type": "application/json"},
            json={
                # identity_context is required by the authorizer's request
                # validation even though the decision reads resource_context
                # (input.user.id is empty — no identity→user objects seeded).
                "identity_context": {"identity": caller_email or "anonymous",
                                     "type": "IDENTITY_TYPE_MANUAL"},
                "policy_context": {"path": "invincible_agent.ontology.can_view",
                                   "decisions": ["allowed"]},
                "resource_context": {
                    "iri": iri,
                    "user_id": caller_email,
                    "default_visibility": ONTOLOGY_DEFAULT_VISIBILITY,
                },
            },
            timeout=5.0,
        )
        resp.raise_for_status()
        return decision_answer(resp, "allowed")
    except httpx.HTTPError as e:  # unreachable, a non-2xx or a malformed answer: the outage class, never a "no"
        logging.warning("ontology can_view unavailable for iri=%s: %s", iri, failure(e, "TOPAZ_AUTHORIZER_URL"))
        raise HTTPException(status_code=503, detail=_AUTHORIZER_UNAVAILABLE) from e
    except Exception as e:  # noqa: BLE001 — fail-closed on any error
        logging.warning("ontology can_view check failed for iri=%s (fail-closed deny): %s", iri, failure(e, "TOPAZ_AUTHORIZER_URL"))
        return False


# ---------------------------------------------------------------------------
# EFFECT-WRITE GATE — can_invoke on the SINGLE DECIDER (undeclared-routes residual)
# ---------------------------------------------------------------------------
# The manifest classed `/write_item_state` and `/write_decision_record` as
# `ungated_by_accident`: transport auth is app-wide, so an UNAUTHENTICATED caller is
# refused once REQUIRE flips — but nothing checked WHICH authenticated caller may
# perform the effect. Any minted service could stamp disposition state or append to the
# decision corpus. Gate-class-follows-the-effect: an effect write earns an authorization
# decision, not merely an identity.
#
# SAME DECIDER, SAME CONTRACT as `spo_step_executor.check_can_invoke` — capability object
# namespace, `can_invoke` relation, subject is the mint-contract `authz_id`. Deliberately
# NOT engine-o's `authz/is` rego path (used by `_can_view_class`): that one answers a
# visibility question about ontology classes. Two questions, two policies.
TOPAZ_DIRECTORY_URL = os.getenv("TOPAZ_DIRECTORY_URL", "")

# ENV IS WIRED — verified in the running pod 2026-08-13: engine-o resolves
# TOPAZ_DIRECTORY_URL=http://topaz-svc:9393 via the shared `iagent-config` configMap, and
# ENABLE_AGENTIC_AUTH=false. An earlier note here claimed the env was MISSING and called it
# an unmet precondition of the flip. That was WRONG, and the error is worth keeping visible:
# it came from reading `.spec.template.spec.containers[0].env[*]` only, which does not show
# `envFrom` configMap/secret refs. **Read the running pod, not the deployment's env array.**
#
# The fail-closed-on-unset behaviour below is therefore a DEFENSIVE property with a test, not
# an outstanding task. What remains genuinely coordinated is the FLIP itself: the caller's
# `outbound_auth_headers` is log-and-proceed, so a mint failure sends the call token-less, and
# `_fail_terminal_on_4xx` classes 403 as TERMINAL — a gate live before the caller is reliably
# minting would make disposition writes fail PERMANENTLY rather than retry.
CAP_WRITE_ITEM_STATE = "mesh:writeItemState"
CAP_WRITE_DECISION_RECORD = "mesh:writeDecisionRecord"


def _can_invoke_capability(caller_authz_id: str, capability: str) -> bool:
    """Ask the single decider whether ``caller_authz_id`` may invoke ``capability``.

    NO-OP (True) while ``ENABLE_AGENTIC_AUTH`` is off — the same phase discipline
    ``_can_view_class`` uses, and the reason this gate lands before the flip without
    breaking a write that works today. Fail-CLOSED (deny) on empty identity, empty
    capability, unset directory URL, a 404, or a defect here: a security gate must not fail open.
    A Topaz that cannot be reached, answers another non-2xx or answers malformed is a 503 (the
    outage class), not a deny.
    """
    if not ENABLE_AGENTIC_AUTH:
        return True
    return _directory_check("capability", capability, "can_invoke", caller_authz_id)


def _directory_check(object_type: str, object_id: str, relation: str, subject_id: str) -> bool:
    """One `/api/v3/directory/check` on a `user` subject, with NO flag: whether the question is
    asked at all is the caller's decision. Fail-CLOSED (deny) on an empty subject or object, an
    unset directory URL, a 404, or a defect here. A Topaz that cannot be reached, answers another
    non-2xx or answers malformed is a 503 (the outage class), never a "no"."""
    if not subject_id or not object_id or not TOPAZ_DIRECTORY_URL:
        return False
    try:
        r = httpx.post(
            f"{TOPAZ_DIRECTORY_URL}/api/v3/directory/check",
            json={
                "object_type": object_type,
                "object_id": object_id,
                "relation": relation,
                "subject_type": "user",
                "subject_id": subject_id,
            },
            timeout=5.0,
        )
        if r.status_code == 404:
            return False
        r.raise_for_status()
        return check_answer(r)
    except httpx.HTTPError as e:  # unreachable, a non-2xx or a malformed answer: the outage class, never a "no"
        logging.warning("%s unavailable %s=%s: %s", relation, object_type, object_id, failure(e, "TOPAZ_DIRECTORY_URL"))
        raise HTTPException(status_code=503, detail={
            "error": "authorization_unavailable",
            "message": "the authorizer could not be asked, or its answer could not be read",
        }) from e
    except Exception as e:  # noqa: BLE001 — fail-closed on any error
        logging.warning("%s check failed %s=%s caller=%s (fail-closed deny): %s",
                        relation, object_type, object_id, subject_id, failure(e, "TOPAZ_DIRECTORY_URL"))
        return False


def _verified_gate_subject() -> str:
    """The VERIFIED caller's authz_id for a per-source read gate, or "" (anonymous, unverified,
    forged or absent). Never a body field, never the email. "" is withheld without asking."""
    caller = _current_caller()
    if caller is None or not getattr(caller, "verified", False):
        return ""
    return str(getattr(caller, "authz_id", "") or "").strip()


async def _keep_documents_caller_may_read(items, iri_of, memo: dict | None = None) -> list:
    """The `items` whose own IRI (`iri_of(item)`) the verified caller may `can_read` as a `document`.

    ALWAYS ON (no flag read): a piece is shown only if the caller may read every
    one of its sources, and the source of a part or a DocPage is its own IRI. Withheld means left
    out, with no notice, and the kept items keep their order. A blank subject is withheld without
    asking. `memo` lives for ONE request (the caller passes it down; it is never module-level):
    each distinct IRI is asked once. A clean deny is withheld; a directory outage or malformed
    answer is the 503 `_directory_check` raises."""
    subject = _verified_gate_subject()
    if not subject:
        return []
    memo = {} if memo is None else memo
    kept = []
    for item in items:
        iri = str(iri_of(item) or "")
        if not iri:
            continue
        if iri not in memo:
            memo[iri] = await asyncio.to_thread(_directory_check, "document", iri, "can_read", subject)
        if memo[iri]:
            kept.append(item)
    return kept


def _capability_denied(who: str, capability: str) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail=f"caller {who or 'none'!r} is not authorized (can_invoke) for {capability!r}",
    )


def _require_capability(caller, capability: str, what: str) -> str:
    """Refuse an effect write the caller may not perform, and RECORD the caller either way.

    The log line is the audit half of the approval-bypass precedent: identity threaded to
    the gate AND written down, so a future reader can tell which service produced an effect.
    Recording the caller INSIDE the graph write is a schema change — the decision record's
    ``admitted_by`` is the trust authority, not the caller — and is left as its own decision
    rather than smuggled in here.
    """
    who = getattr(caller, "authz_id", None) or ""
    if not _can_invoke_capability(who, capability):
        logging.warning("effect write REFUSED: %s caller=%s capability=%s",
                        what, who or "none", capability)
        raise _capability_denied(who, capability)
    logging.info("effect write allowed: %s caller=%s capability=%s", what, who or "none", capability)
    return who or "none"


# Jena posture — endpoint, credential and the write endpoint — derived by a PURE module so the
# rule is testable without booting this one (rdflib/weaviate/baml are imported at module scope,
# so importing main.py in a test costs a stub harness — tests/test_predicate_hybrid_search.py
# has the only one). Flatten-aware import, same shape as registry_views.
# RULED 2026-09-13: FUSEKI_PASSWORD HAS NO DEFAULT. A configured endpoint without a credential
# fails READINESS naming the variable, instead of authenticating with a literal out of source.
try:
    from substrate_posture import jena_posture as _jena_posture, neo4j_posture as _neo4j_posture, missing_declarations as _missing_declarations  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service.substrate_posture import jena_posture as _jena_posture, neo4j_posture as _neo4j_posture, missing_declarations as _missing_declarations

_JENA = _jena_posture(os.environ)
_JENA_ENDPOINT = _JENA.endpoint
_JENA_UPDATE_ENDPOINT = _JENA.update_endpoint

# `JenaMeshOntology` — the SDK's `MeshOntology` Protocol over this same Jena. LEG 3 of
# `_FIND_COMPAT_VERBS_CYPHER` no longer reads it (ruling 2026-10-17: it reads the Neo4j node
# property); the instance is kept, unconsumed here, for the seal that proves LEG 3 never calls it.
# Flatten-aware import, same shape as `substrate_posture` above.
try:
    from mesh_ontology import JenaMeshOntology as _JenaMeshOntology  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service.mesh_ontology import JenaMeshOntology as _JenaMeshOntology

# `Neo4jGraph` — the SDK's `MeshGraph` over this same Neo4j, for LEG 1 of `/find_compatible_verbs`
# when `COMPATIBLE_VERBS_VIA_MESH` is on. Same flatten-aware shape.
try:
    from utils.mesh_graph import PATH_HOP_BOUNDS as _VERBS_FOR_HOP_BOUNDS  # type: ignore[no-redef]
    from utils.mesh_graph import Neo4jGraph  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.utils.mesh_graph import PATH_HOP_BOUNDS as _VERBS_FOR_HOP_BOUNDS
    from agent_fleet.utils.mesh_graph import Neo4jGraph
# Whether a question is explain-type, by rule on its wording (architect, 2026-12-31). Pure.
try:
    from utils.explain_wording import is_explain_question as _is_explain_question  # type: ignore[no-redef]
    from utils.explain_wording import nobody_knows as _nobody_knows  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.utils.explain_wording import is_explain_question as _is_explain_question
    from agent_fleet.utils.explain_wording import nobody_knows as _nobody_knows
# A failed read or call: a fixed reason to the caller, type and hash to the log, never its message.
try:
    from utils.failure_text import (  # type: ignore[no-redef]
        STORE_ERROR, failure, failure_reason, read_failure, read_reason, sha8)
    from utils.uncaught import UncaughtFailure  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.failure_text import (
        STORE_ERROR, failure, failure_reason, read_failure, read_reason, sha8)
    from agent_fleet.utils.uncaught import UncaughtFailure
_failure_log = logging.getLogger(__name__)


def _jena_ontology_post(url: str, *, data: dict, headers: dict):
    """Sync POST for `JenaMeshOntology`, carrying the SAME credential `_jena_client()` uses.

    `_jena_client()` returns an `httpx.AsyncClient`; `JenaMeshOntology`'s two operations are
    SYNC — measured, not assumed, in its own module docstring — so its default transport (no
    `post` supplied) is a bare `httpx.Client()` with no credential at all. Posting through this
    function instead keeps `_JENA.auth` the ONE place the Fuseki credential is derived, rather
    than growing a second copy of it beside a second client.
    """
    with httpx.Client(timeout=5.0, auth=_JENA.auth) as client:
        return client.post(url, data=data, headers=headers)


try:
    from policy_rules_sparql import OWL_ONTOLOGY, graphs_of, names_a_graph  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service.policy_rules_sparql import OWL_ONTOLOGY, graphs_of, names_a_graph

# Rule vocabulary config (v1: the one ingested ruleset). This is DATA/config, not surface — the route
# name is domain-free; when a second policy vocabulary lands it becomes a request parameter.
# Sorted for M2 in docs/plans/pcn-extraction-sort.md.
_RULE_TYPES = (os.getenv("POLICY_RULE_TYPE_IRI", "http://internal/sustainment/pcn#DispositionRule"), OWL_ONTOLOGY)
_CHANGE_CLASS_PRED = os.getenv("POLICY_CHANGE_CLASS_PRED", "http://internal/sustainment/pcn#changeClass")

# One instance, reused across requests — `JenaMeshOntology` holds only a bounded provenance
# ring (see its own docstring), so there is nothing per-request to isolate. A service may read the
# rule vocabulary through it and no other kind of subject (saf, 2026-12-31).
_JENA_ONTOLOGY = _JenaMeshOntology(
    endpoint=_JENA_ENDPOINT, post=_jena_ontology_post,
    service_vocabulary=(*_RULE_TYPES, _CHANGE_CLASS_PRED))


def _jena_client() -> httpx.AsyncClient:
    """THE ONE PLACE a Jena connection is constructed.

    Extracted at the fourth consumer. Two properties live here and nowhere else, which is the
    point of there being one factory: the credential comes from the posture (never a literal),
    and **no TLS verification override is passed**. The four call sites used to carry
    `verify=False` each. That was inert against today's `http://…:3030/ds/query` — TLS
    verification applies to https — which is exactly what made it dangerous: a latent override
    waiting for the first deployment to point `externalFuseki.url` at an https endpoint, where
    it would have disabled verification silently and nothing would have gone red.
    """
    return httpx.AsyncClient(timeout=5.0, auth=_jena_auth())


def _jena_auth():
    """The store's credential from the posture, or a 503 that names what the deployment did not set.
    The reads' client and the SDK writer both take it from here."""
    if _JENA.missing:
        raise HTTPException(
            status_code=503,
            detail=f"deploy fault: Jena endpoint configured but {', '.join(_JENA.missing)} is not set",
        )
    return _JENA.auth


_LOCAL_GRAPH = None

# Weaviate Configuration
_WEAVIATE_CLIENT = None

# Neo4j Configuration — RULED 2026-09-14: `NEO4J_URI` has NO DEFAULT.
# It was `bolt://iagent-neo4j:7687`: a hardcoded in-cluster address standing in for a missing
# declaration, the shape the service-URL ruling prohibited for peer URLs. Undeclared now fails
# readiness by name; declared-empty means "this deployment has no graph" and stays ready.
# The password lost its literal `"password"` default in the same arc — found by writing the
# credential check over the CLASS of secret-ish variables rather than the one that was reported.
_NEO4J = _neo4j_posture(os.environ)
_NEO4J_URI = _NEO4J.uri
_NEO4J_USER, _NEO4J_PASSWORD = _NEO4J.auth if _NEO4J.auth else ("neo4j", "")
_NEO4J_DRIVER = None

# ---------------------------------------------------------------------------
# Persona / Domain registry (ADR-0009 Step E')
# ---------------------------------------------------------------------------
# Per ADR-0009 the active personas and domains are derived from the predicate
# graph — every engine self-declares its `owner_persona` and `domains` at
# registration; doc-tools projects those into Neo4j relationship properties;
# Engine O reads them via the view-functions in registry_views.py. There is
# no MASTER_INTENTS replacement — intent collapses into the binary `mode`
# discriminator decided by ExtractIntent (Step F').
#
# The view-functions live in a sibling module so they can be unit-tested
# without pulling in this file's heavy import chain (rdflib, weaviate,
# baml_client). Try/except needed because the container Dockerfile flattens
# this directory into /app/ (so the sibling is at /app/registry_views.py
# without the `agent_fleet.ontology_service.` prefix), while dev runs
# import via the full package path.
try:
    from registry_views import (  # noqa: E402  — container path
        PERSONA_UI_METADATA as _PERSONA_UI_METADATA,
        DEFAULT_PERSONA_UI as _DEFAULT_PERSONA_UI,
        LEGACY_PERSONA_PROMPTS as _LEGACY_PERSONA_PROMPTS,
        LEGACY_DOMAIN_PROMPTS as _LEGACY_DOMAIN_PROMPTS,
        LEGACY_INTENT_PROMPTS as _LEGACY_INTENT_PROMPTS,
        fetch_active_personas as _fetch_personas_with_driver,
        fetch_active_domains as _fetch_domains_with_driver,
        get_baml_persona_string as _persona_string_with_driver,
        get_baml_domain_string as _domain_string_with_driver,
    )
except ImportError:
    from agent_fleet.ontology_service.registry_views import (  # noqa: E402
        PERSONA_UI_METADATA as _PERSONA_UI_METADATA,
        DEFAULT_PERSONA_UI as _DEFAULT_PERSONA_UI,
        LEGACY_PERSONA_PROMPTS as _LEGACY_PERSONA_PROMPTS,
        LEGACY_DOMAIN_PROMPTS as _LEGACY_DOMAIN_PROMPTS,
        LEGACY_INTENT_PROMPTS as _LEGACY_INTENT_PROMPTS,
        fetch_active_personas as _fetch_personas_with_driver,
        fetch_active_domains as _fetch_domains_with_driver,
        get_baml_persona_string as _persona_string_with_driver,
        get_baml_domain_string as _domain_string_with_driver,
    )


async def fetch_active_personas() -> list[str]:
    return await _fetch_personas_with_driver(_NEO4J_DRIVER)


async def fetch_active_domains() -> list[str]:
    return await _fetch_domains_with_driver(_NEO4J_DRIVER)


async def get_baml_persona_string() -> str:
    return await _persona_string_with_driver(_NEO4J_DRIVER)


async def get_baml_domain_string() -> str:
    return await _domain_string_with_driver(_NEO4J_DRIVER)

#: The classes a resolver must never OFFER as a subject. Derived from what a class
#: IS (`rdfs:subClassOf+` one of these roots), never from its namespace.
#: THIS ENGINE IS THE MASTER. doc-tools' `_RESPONSE_SHAPE_ROOTS`
#: (doc_tools/assets/ontology_assets.py) applies the same rule when it builds the
#: Weaviate index; tests/routing/test_response_shapes_are_not_groundable.py
#: cross-checks the two so a third copy cannot drift in silently.
_RESPONSE_SHAPE_ROOTS: tuple[str, ...] = (
    "http://invincible-agent/mesh#Response",
    "http://invincible-agent/mesh#Archetype",
)


def cold_start_fallback_domains(
    domains: list[str] | None, domain: str | None
) -> list[str]:
    """The domains `/resolve`'s cold-start fallback reads: the caller's own, plus MESH.

    A MODULE-LEVEL FUNCTION SO THE SEAL CAN CALL THE REAL ONE. This was three inline lines in
    the `/resolve` handler, which left the seal no choice but to MIRROR it — and a mirror is
    not a seal: with the mirror in place, disabling the MESH append here left
    `test_the_fallback_query_RUN_yields_DocPage_and_NO_response_shape` GREEN (measured
    2026-09-26, mutant B survived). The MESH half of the fix was uncovered by construction.
    Anything that changes which domains the fallback spans must change THIS function.

    MESH is unconditional because the archetype/system classes every domain's verbs declare as
    their `input_uri` — `mesh:DocPage`, the registered subject of `mesh:explain`, among them —
    are declared only in `mesh_system.ttl` and therefore live only in the MESH graph. A
    domain-scoped read structurally cannot offer them, however completely that domain's own
    ontology is indexed, which is why a DOCS caller saw a one-class pool holding the wrong class.
    """
    out = list(domains or ([domain] if domain else []))
    if "MESH" not in {d.upper() for d in out}:
        out.append("MESH")
    return out

# SPARQL: find all named OWL classes defined in the IOF maintenance namespace
# along with their labels and natural-language definitions.
#
# THE COLD-START FALLBACK APPLIES THE SAME EXCLUSION THE WEAVIATE INDEX APPLIES. Before the
# `FILTER NOT EXISTS` below existed, the two disagreed: doc-tools' ontology_assets.py excludes
# response shapes (classes under `_RESPONSE_SHAPE_ROOTS`) when it builds the Weaviate
# OntologyClass index, but this fallback query — taken only when Weaviate has nothing for the
# domain — read the raw RDF graph with no such exclusion, so it happily handed back the one
# class the index had refused. That disagreement is what produced the DOCS dead end:
# `docs:DocExplanation` (DOCS's only class) IS `rdfs:subClassOf mesh:Response`, so the index
# correctly holds zero rows for DOCS and the cold-start fallback then offered it right back.
_SPARQL_MAINTENANCE_CLASSES = """
PREFIX owl:  <http://www.w3.org/2002/07/owl#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX iof-ann: <https://spec.industrialontologies.org/ontology/annotation/>

SELECT ?cls ?label ?definition ?example
WHERE {{
    ?cls a owl:Class ;
         rdfs:label ?label .
    FILTER (isURI(?cls))
    FILTER NOT EXISTS {{
        ?cls rdfs:subClassOf+ ?__shape_root .
        VALUES ?__shape_root {{ {shape_roots} }}
    }}
    OPTIONAL {{ ?cls iof-ann:naturalLanguageDefinition ?definition . }}
    OPTIONAL {{ ?cls skos:example ?example . }}
}}
ORDER BY ?label
""".format(shape_roots=" ".join(f"<{_r}>" for _r in _RESPONSE_SHAPE_ROOTS))


# THE OUTCOME DECISION IS A PURE MODULE, so the rule separating "nothing matched" from "could not
# ask" is unit-testable where this file needs a stub harness. Placed beside its only consumer
# rather than in the import block below, because a reader of `execute_sparql` needs it here.
#
# **PACKAGE PATH FIRST, AND THIS ONE DEVIATES FROM THE CONVENTION ON PURPOSE.** Every other
# flatten-aware import in this file tries the flat name first. That is safe for FUNCTIONS and DATA:
# two module objects holding two equal functions behave identically. It is NOT safe for an
# EXCEPTION TYPE. Under the flat path this module is `read_outcome`; under the package path it is
# `agent_fleet.ontology_service.read_outcome` — two module objects, and therefore TWO DISTINCT
# CLASSES with the same name. A caller writing `except SubstrateUnavailable` against one of them
# does not catch the other, so the refusal this module exists to raise sails straight past the
# handler written to receive it, and the caller sees an unhandled error instead of the outage it
# was told about. Measured 2026-09-17: three arms using `pytest.raises` failed exactly this way in
# the full suite while passing standalone, because the suite put both paths on `sys.path`.
#
# Package-first costs nothing where the package is absent (it simply falls through to the flat
# import), and where the package IS importable it guarantees one canonical class.
try:
    from agent_fleet.ontology_service.read_outcome import (
        MeshResult, StoreAttempt, SubstrateUnavailable, outcome, rows_or_refuse)
except ImportError:  # pragma: no cover - flattened runtime has no `agent_fleet` package
    from read_outcome import (  # type: ignore[no-redef]
        MeshResult, StoreAttempt, SubstrateUnavailable, outcome, rows_or_refuse)


def _get_local_graph() -> rdflib.Graph:
    """Lazy-load the local rdflib fallback only when needed."""
    global _LOCAL_GRAPH
    if _LOCAL_GRAPH is None:
        print("Initializing local rdflib fallback graph...")
        _LOCAL_GRAPH = rdflib.Graph()
        service_dir = Path(__file__).parent
        real_rdf = service_dir / "Maintenance.rdf"
        ttl_path = service_dir / "iof_mro.ttl"
        
        if real_rdf.exists():
            _LOCAL_GRAPH.parse(str(real_rdf), format="xml")
        elif ttl_path.exists():
            _LOCAL_GRAPH.parse(str(ttl_path), format="turtle")
    return _LOCAL_GRAPH


async def execute_sparql(
    query: str, domain: str = "MAINTENANCE", *, domains: list[str] | None = None
) -> list[dict]:
    """
    Execute SPARQL query using the Hybrid Strategy:
    1. Try Apache Jena Fuseki (Fast/Enterprise)
    2. Fallback to local rdflib (Safe/Development)

    `domains`, WHEN NON-EMPTY, SUPERSEDES `domain` — it scopes the query to the UNION of every
    listed domain's two graphs (vocabulary + instances) rather than one domain's pair. Passing
    only `domain` (the pre-existing call shape) is untouched byte-for-byte: `domains=None`/`[]`
    falls straight back to the single-domain path below.

    A NAME THAT WAS SENT IS NEVER REPLACED. One that is blank, or has no letter or digit in it, names
    no graph: beside a real name it is dropped, and alone it returns `[]` with no store asked (saf,
    2026-12-25). `domain` left out, or None, is the documented default.
    """
    # Scope to the named graph the reproducible ingest actually writes:
    # doc-tools ontology_assets.py PUTs each domain's ontology to
    # http://internal/{DOMAIN} (uppercase, from the prime manifest's domain tag).
    # The old lowercase-semantic map (mro / sustainment / idp) matched NO graph the
    # ingest produced — a silent producer/consumer mismatch (the "core MRO/IOF graph"
    # it named no longer exists; the ingest folds core into MAINTENANCE). Only
    # /classes exercises this scoped path, so nothing broke until the SPO subject
    # menu read it (found 2026-07-22). Derive the graph from the REQUEST domain — the
    # consumer follows the producer's layout (source-authority), never a hardcoded
    # guess that goes stale silently. [[feedback_path_vs_semantic_domain]].
    #
    # CAVEAT (must land together): this is correct ONLY once the ingest's PUT-overwrite
    # bug is fixed. Today each domain's multiple TTLs all PUT to one graph and collapse
    # to the LAST file (MAINTENANCE = mil_extension alone, IOF core/MRO destroyed), so
    # {domain} points at a real-but-THIN graph until the producer switches to
    # append/merge. Shipping the name fix alone yields a thin menu, not a full one.
    # READ-SIDE UNION mirroring the write-side split (2026-07-23). A domain's triples live in TWO
    # graphs: its manifest-reproducible VOCABULARY graph <http://internal/{DOMAIN}> and its
    # non-reproducible runtime INSTANCE graph <http://internal/{DOMAIN}_INSTANCES> (doc-tools writes
    # instances there so prime's DROP-first never wipes them — producers with different
    # reproducibility must not share a graph). Scope reads to the UNION of both so ANY consumer on
    # this path sees vocab + instances without knowing the split — the convention lives in the
    # consumer's single derivation, not each provider's memory ([[feedback_path_vs_semantic_domain]]).
    # A domain with no instance graph (e.g. MAINTENANCE_INSTANCES absent) simply contributes nothing.
    # NOTE: this is why the split did NOT re-hide instances the way the default graph did — the
    # domain-scoped read now spans both graphs by construction.
    #
    # `domains` extends this same union across MULTIPLE domains in one query (e.g. the caller's
    # domain plus MESH) — each domain sanitised the SAME way `domain` always was, so a caller
    # passing one name via either parameter gets byte-identical graph scoping.
    _dom_list = list(domains or []) or ["MAINTENANCE" if domain is None else domain]
    _sanitised_doms = [
        "".join(c for c in d if c.isalnum() or c == "_")
        for d in _dom_list if any(c.isalnum() for c in d or "")
    ]
    if not _sanitised_doms:
        print("[Engine O] execute_sparql: not read, reason=blank_domains")
        return []
    _graph_uris: list[str] = []
    for _d in _sanitised_doms:
        _graph_uris.append(f"<http://internal/{_d}>")
        _graph_uris.append(f"<http://internal/{_d}_INSTANCES>")
    _graph_scope = f"VALUES ?__mesh_g {{ {' '.join(_graph_uris)} }} GRAPH ?__mesh_g"

    # 🛑 Strictly enforce data segregation by wrapping the query in the graph context.
    # This assumes the input query uses standard triple patterns that we want to scope.
    # For complex queries, we might need a more robust parser, but for our Agentic Mesh
    # standard patterns, this wrapping is effective.
    scoped_query = query
    # THE KEYWORD, NOT THE SUBSTRING. This was `"GRAPH" not in query.upper()`, so any query whose
    # LITERAL contained the letters g-r-a-p-h skipped the scope and ran against the default graph,
    # where nothing lives. `page_for_subject("…runbook-adding-a-graph")` returned [] for exactly
    # that reason. A GRAPH clause is the keyword followed by an IRI or a variable.
    import re as _re
    if (not _re.search(r"\bGRAPH\s*[<?$]", query, _re.IGNORECASE)
            and "SELECT" in query.upper()):
        # Simple injection: replace WHERE { with WHERE { VALUES ?g {vocab inst} GRAPH ?g {
        if "WHERE {" in query:
            scoped_query = query.replace("WHERE {", f"WHERE {{ {_graph_scope} {{", 1)
            last_brace_idx = scoped_query.rfind("}")
            if last_brace_idx != -1:
                scoped_query = scoped_query[:last_brace_idx] + "} }" + scoped_query[last_brace_idx+1:]
        elif "WHERE {" in query.upper():
            # Handle case-insensitive WHERE
            import re
            scoped_query = re.sub(r"WHERE\s*\{", f"WHERE {{ {_graph_scope} {{", query, flags=re.IGNORECASE, count=1)
            last_brace_idx = scoped_query.rfind("}")
            if last_brace_idx != -1:
                scoped_query = scoped_query[:last_brace_idx] + "} }" + scoped_query[last_brace_idx+1:]

    attempts: list[StoreAttempt] = []
    jena_reason = None  # goes on the refusal: a word, so the driver's message is in no traceback

    # 🚀 PATH A: Apache Jena Fuseki via HTTP
    if not _JENA_ENDPOINT:
        attempts.append(StoreAttempt("jena", declared=False, error="JENA_SPARQL_ENDPOINT unset"))
    else:
        try:
            async with _jena_client() as client:
                resp = await client.post(
                    _JENA_ENDPOINT,
                    data={"query": scoped_query},
                    headers={"Accept": "application/sparql-results+json"}
                )
            if resp.status_code == 200:
                bindings = resp.json().get("results", {}).get("bindings", [])
                attempts.append(StoreAttempt(
                    "jena", rows=[{k: v["value"] for k, v in b.items()} for b in bindings]
                ))
            else:
                # A NON-200 WAS ALREADY NOT A RETURN, it just fell through to a fallback that
                # cannot serve anyone. Now it is recorded as the failure it is.
                attempts.append(StoreAttempt("jena", status=resp.status_code,
                                             error=f"HTTP {resp.status_code}"))
                jena_reason = STORE_ERROR
        except Exception as e:  # noqa: BLE001
            jena_reason = failure_reason(e)
            attempts.append(StoreAttempt("jena", error=failure(e, "JENA_SPARQL_ENDPOINT")))

    # 🐢 PATH B: Local rdflib Fallback
    #
    # **MEASURED DEAD FOR ALL EIGHT CALL SITES (2026-09-17), AND LEFT IN PLACE DELIBERATELY.**
    # `_get_local_graph` returns a plain `rdflib.Graph`; the scoping wrap above injects
    # `GRAPH ?__mesh_g`; rdflib RAISES on a named-graph pattern against a single graph. Seven
    # callers pass a query the wrap scopes and the eighth already spells `GRAPH ?g` itself, so
    # every one of them takes this path only to raise. A ninth caller (the DOCS subject pool,
    # 2026-09-29) passes a scoped query too; the call-site arm in
    # `tests/test_an_outage_is_not_an_empty_answer.py` classifies it. The 44KB of real triples it parses is why
    # this reads as healthy from outside — the data is there and unreachable through the only
    # path that reads it.
    #
    # Removing a fallback another lane may depend on is not this lane's call, so the change here
    # is that its failure STOPS BEING AN EMPTY SUCCESS. If it is ever repaired (a `Dataset` with
    # the two named graphs), it starts answering and `mode` will say so without another edit.
    if not attempts or not attempts[0].answered:
        try:
            rows = _get_local_graph().query(scoped_query)
            attempts.append(StoreAttempt("rdflib", rows=[
                # Safely convert rdflib result row, preserving None types to avoid 'None' strings
                {str(k): str(v) if v is not None else None for k, v in row.asdict().items()}
                for row in rows
            ]))
        except Exception as e:  # noqa: BLE001
            attempts.append(StoreAttempt("rdflib", error=failure(e)))

    # A REFUSAL, NEVER A CONFIDENT ZERO. `empty` still returns `[]` — that is the case `[]` always
    # meant correctly — but a store that could not be asked now raises instead of agreeing that
    # nothing matched. See `read_outcome` and tests/test_an_outage_is_not_an_empty_answer.py.
    try:
        return rows_or_refuse(outcome(attempts, what="execute_sparql"), what="execute_sparql")
    except SubstrateUnavailable as refused:
        refused.failure_reason = jena_reason
        raise refused from None


async def _get_active_ontology_classes(domain: str = "MAINTENANCE") -> str:
    """Query the graph for domain-specific classes and format them as a
    newline-delimited string of ``URI — Label: Definition`` entries suitable
    for injection into the BAML prompt."""
    rows = await execute_sparql(_SPARQL_MAINTENANCE_CLASSES, domain=domain)
    lines: list[str] = []
    for row in rows:
        uri = row.get("cls")
        label = row.get("label")
        # Absent definitions render as NOTHING, not a filler sentence —
        # 'No definition available.' repeated across hundreds of classes
        # is pure token noise in the BAML prompt and teaches the model
        # to pattern-match the filler instead of the names.
        definition_text = row.get("definition")
        definition = f": {definition_text}" if definition_text else ""
        example_text = row.get("example")
        example = f" Examples: {example_text}" if example_text else ""
        lines.append(f"{uri} — {label}{definition}{example}")
    return "\n".join(lines)


def _enum_description(label: str | None, definition: str | None) -> str:
    """One class's line in a BAML enum, under the SAME RULING as the class list above.

    An absent definition renders as NOTHING -- not a trailing `": "`, not a filler sentence. See
    `_get_active_ontology_classes` for the reason, which is the fleet's and not this function's: a
    filler repeated across hundreds of classes is pure token noise in the prompt and teaches the
    model to pattern-match the filler instead of the names.

    IT TAKES `str | None` ON PURPOSE. A stored-null property and a missing one are the same absence
    here, and a helper that trusted its callers to have defaulted would put the burden back where
    the defect was: `.get("definition", "")` defaults a MISSING key and passes a null value
    straight through. The label is read with `.get` one line from where the definition is, so it
    gets the same treatment -- it is the same defect one field over.
    """
    text = (definition or "").strip()
    name = (label or "").strip()
    if name and text:
        return f"{name}: {text}"
    return name or text


async def _check_jena_populated():
    """Check if Apache Jena has data in the named graphs."""
    if not _JENA_ENDPOINT:
        return
        
    try:
        # Check if empty (attempt to select 1 triple from any named graph)
        rows = await execute_sparql("SELECT * WHERE { GRAPH ?g { ?s ?p ?o } } LIMIT 1")
        if rows:
            print("[ontology-service] Jena dataset is populated.")
        else:
            print("[ontology-service] WARNING: Jena dataset appears empty. Please run the setup script.")
    except Exception as e:
        print(f"[ontology-service] Error checking Jena dataset: {failure(e, 'JENA_SPARQL_ENDPOINT')}")


def _mesh_registration():
    """THE ONE resolution of the registration module this process uses: the container's flat
    layout first, the source layout second. The lifespan and its seal both call this, so a test
    patches the module object the lifespan actually reads, never a twin under the other name."""
    try:
        import utils.mesh_registration as mr  # type: ignore[no-redef]
    except ImportError:
        import agent_fleet.utils.mesh_registration as mr
    return mr


def _weaviate_answers() -> bool:
    """Weaviate is ready, connecting the client first if no earlier attempt could."""
    global _WEAVIATE_CLIENT
    if _WEAVIATE_CLIENT is None:
        _WEAVIATE_CLIENT = create_weaviate_client()
    return bool(_WEAVIATE_CLIENT.is_ready())


def _jena_answers() -> bool:
    """Jena ITSELF answers, asked through `MeshOntology.store_answers`.

    NOT THROUGH `execute_sparql`: its rdflib fallback answers when Jena does not, so a probe
    built on it would answer every time -- a gate that can never close."""
    return _JENA_ONTOLOGY.store_answers().outcome == "answered"


def _neo4j_answers() -> bool:
    """The graph ITSELF answers, asked through `MeshGraph.store_answers`. No driver is no answer."""
    return Neo4jGraph(driver=_NEO4J_DRIVER).store_answers().outcome == "answered"


# ---------------------------------------------------------------------------
# FastAPI lifespan — verify connectivity on startup
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    global _WEAVIATE_CLIENT, _NEO4J_DRIVER
    
    mr = _mesh_registration()

    # Weaviate: connected through the gate, so a boot it missed is retried rather than kept for
    # the pod's life. It reads `_WEAVIATE_CLIENT` is None until the first answer, as it always did.
    mr.when_stores_answer("engine-o:weaviate", {"weaviate": _weaviate_answers}, lambda: None)

    # Initialize Neo4j. The `try` is for the driver's constructor, which raises on a bad URI;
    # `store_answers` never raises, and a graph that is down is its `unreachable`.
    try:
        _NEO4J_DRIVER = GraphDatabase.driver(_NEO4J_URI, auth=(_NEO4J_USER, _NEO4J_PASSWORD))
        probe = Neo4jGraph(driver=_NEO4J_DRIVER).store_answers()
        if probe.outcome == "answered":
            print("[ontology-service] Connected to Neo4j (NEO4J_URI)")
        else:
            print(f"[ontology-service] FAILED to connect to Neo4j: Neo4jGraph {read_failure(probe, 'NEO4J_URI')}")
    except Exception as e:
        print(f"[ontology-service] FAILED to connect to Neo4j: {failure(e, 'NEO4J_URI')}")

    # Register engine-o as the SUSTAINMENT mesh:resolveInstance provider (Recipe v2 pattern, mirrors
    # Engine D). engine-o owns the SUSTAINMENT_INSTANCES graph, so it self-hosts /resolve_instance
    # and self-registers here — REPRODUCIBLE: runs every boot, survives re-prime, NOT a hand-run Cypher
    # (bootstrap-state-debt). The /resolve fan-out then discovers it like any other provider.
    #
    # GATED ON THE STORE THE VERB READS (2026-10-03): `/resolve_instance` reads Jena through
    # `execute_sparql`, whose rdflib fallback answers when Jena does not -- so a provider
    # registered while Jena is down abstains CONFIDENTLY. Not on Weaviate: the verb never reads it.
    # A deployment that declares no Jena answers from rdflib by design, and is not held.
    try:
        _pcn_endpoint = os.getenv(
            "ONTOLOGY_SVC_SELF_URL", "http://iagent-engine-o:8084"
        ).rstrip("/") + "/resolve_instance"

        def _register_resolve_instance():
            mr.register_engine_to_mesh(
                mint=mr.engine_mint(client_id="iagent-engine-o", secret_env="ENGINE_O_CLIENT_SECRET"),
                name="engine_o_sustainment_resolve_instance",
                description=(
                    "Resolves a PCN/PDN identifier — a manufacturer part number (e.g. NSR01L30NXT5G) or a "
                    "notice id (e.g. PCN IPCN25300X) — to its pcn: instance node in the SUSTAINMENT graph, "
                    "by deterministic-IRI exact match then descriptor-strip fuzzy match. Returns candidates "
                    "with class URI, label, IRI identity, and score sorted descending. An empty list is a "
                    "first-class answer — abstains below its floor rather than returning least-bad matches. "
                    "pcn/pdn are identifier fragments, never stripped; MPNs are matched verbatim."
                ),
                verb="mesh:resolveInstance",
                capability="entity-resolution",
                input_uri="http://invincible-agent/mesh#InstanceIdentifier",
                output_uri="http://invincible-agent/mesh#InstanceResolution",
                verb_synonyms=["resolve part", "look up MPN", "which component", "identify notice", "resolve PCN"],
                endpoint_url=_pcn_endpoint,
                owner_persona="OPS_OPERATOR",
                domains=["SUSTAINMENT"],
                cost_class="fast",
                requires_human_approval=False,
                provider=_SELF_RESOLVE_PROVIDER,
                timeout_s=5.0,
            )
            print(f"[ontology-service] registered SUSTAINMENT mesh:resolveInstance provider -> {_pcn_endpoint}")

        mr.when_stores_answer(
            "engine_o_sustainment_resolve_instance:stores",
            {"jena": _jena_answers} if _JENA_ENDPOINT else {},
            _register_resolve_instance,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[ontology-service] pcn mesh:resolveInstance registration failed: {failure(e)}")

    # THE MAINTENANCE FAULT-CODE PROVIDER, only with the switch on (Q3): off registers nothing, so
    # the live store gains no edge until a roll with the switch on. Gated on Jena like the one above.
    if FAULT_CODES_RESOLVED:
        try:
            _fc_endpoint = os.getenv(
                "ONTOLOGY_SVC_SELF_URL", "http://iagent-engine-o:8084"
            ).rstrip("/") + "/resolve_fault_code"

            def _register_resolve_fault_code():
                mr.register_engine_to_mesh(
                    mint=mr.engine_mint(client_id="iagent-engine-o", secret_env="ENGINE_O_CLIENT_SECRET"),
                    name="engine_o_maintenance_resolve_fault_code",
                    description=(
                        "Resolves a fault code to the data modules in the MAINTENANCE graph that state "
                        "it, by exact match on the code with whitespace runs collapsed. Returns only "
                        "modules the caller may read. An empty list is a first-class answer."
                    ),
                    verb="mesh:resolveInstance",
                    capability="entity-resolution",
                    input_uri="http://invincible-agent/mesh#InstanceIdentifier",
                    output_uri="http://invincible-agent/mesh#InstanceResolution",
                    endpoint_url=_fc_endpoint,
                    owner_persona="OPS_OPERATOR",
                    domains=["MAINTENANCE"],  # == _fc.DOMAIN; a literal for the static reader
                    cost_class="fast",
                    requires_human_approval=False,
                    provider=_FAULT_CODE_PROVIDER,
                    timeout_s=5.0,
                )
                print(f"[ontology-service] registered MAINTENANCE fault-code provider -> {_fc_endpoint}")

            mr.when_stores_answer(
                "engine_o_maintenance_resolve_fault_code:stores",
                {"jena": _jena_answers} if _JENA_ENDPOINT else {},
                _register_resolve_fault_code,
            )
        except Exception as e:  # noqa: BLE001
            print(f"[ontology-service] fault-code mesh:resolveInstance registration failed: {failure(e)}")

    # THE SUSTAINMENT READ "which parts does <notice> affect" (notice_parts.py). Registered on the
    # PARENT class so PCN and PDN both reach it by subClassOf, the same as proposeDisposition — the
    # act verb whose anti-synonyms already named this read as the one it must not be taken for.
    # GATED ON NEO4J, the only store it reads.
    try:
        _notice_parts_endpoint = os.getenv(
            "ONTOLOGY_SVC_SELF_URL", "http://iagent-engine-o:8084"
        ).rstrip("/") + "/notice_parts"

        def _register_notice_parts():
            mr.register_engine_to_mesh(
                mint=mr.engine_mint(client_id="iagent-engine-o", secret_env="ENGINE_O_CLIENT_SECRET"),
                name="engine_o_which_parts_does_this_notice_affect",
                description=(
                    "Lists the parts one sustainment notice (a PCN or PDN) affects, read from the "
                    "sustainment graph's SUBJECT_TO edges, one source per part. Every source carries "
                    "the notice's provenance as the graph records it: how it was obtained, the ingest "
                    "id, who dropped it and who promoted it; a seeded notice carries none. REFUSES an "
                    "unknown notice id (unknown_notice), which is a different fact from a known "
                    "notice naming no part (also a refusal: no_affected_parts). More than 100 parts "
                    "are paged (params.offset; the answer says total_available, completeness and "
                    "next_offset). READ-ONLY: proposes no disposition and opens no review. "
                    "OWNS the phrasings: which parts does this notice affect, affected parts, parts "
                    "subject to this notice."
                ),
                verb=_notice_parts.VERB,
                capability=_notice_parts.CAPABILITY,
                input_uri=_notice_parts.INPUT_URI,
                output_uri=_notice_parts.OUTPUT_URI,
                verb_synonyms=[
                    "which parts does this notice affect", "which parts does it affect",
                    "affected parts", "list the affected parts", "parts subject to this notice",
                    "what parts are affected by this notice",
                ],
                verb_anti_synonyms=[
                    "propose a disposition", "what should we do about this notice",
                    "last time buy", "dispatch qualification",
                ],
                endpoint_url=_notice_parts_endpoint,
                owner_persona="SUSTAINMENT_ENGINEER",
                domains=[_notice_parts.DOMAIN],
                cost_class="fast",
                requires_human_approval=False,
                provider="engine_o_sustainment",
                timeout_s=5.0,
            )
            print(f"[ontology-service] registered {_notice_parts.VERB} -> {_notice_parts_endpoint}")

        mr.when_stores_answer(
            "engine_o_which_parts_does_this_notice_affect:stores",
            {"neo4j": _neo4j_answers},
            _register_notice_parts,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[ontology-service] {_notice_parts.VERB} registration failed: {failure(e)}")

    # THE SUSTAINMENT READ "where is this part used" (where_used.py). Reads one repository
    # dataset, so it is gated on that dataset loading: the store it reads.
    try:
        _where_used_endpoint = os.getenv(
            "ONTOLOGY_SVC_SELF_URL", "http://iagent-engine-o:8084"
        ).rstrip("/") + "/where_used"

        def _where_used_answers() -> bool:
            try:
                _where_used.load_dataset()
                return True
            except _where_used.DatasetRefused:
                return False

        def _register_where_used():
            for name, input_uri in _where_used.REGISTRATIONS:
                mr.register_engine_to_mesh(
                    mint=mr.engine_mint(client_id="iagent-engine-o", secret_env="ENGINE_O_CLIENT_SECRET"),
                    name=name,
                    description=(
                        "Answers which end items use one part and which program each is sustained "
                        "under, one row per end item and program, with the part's quantity per end "
                        "item rolled up through every level of the product structure. Takes a "
                        "declared configuration (as_designed, as_built, as_maintained; default "
                        "as_designed) and every row states the configuration it was answered from. "
                        "REFUSES, never an empty table: part_required, unknown_part (also the answer "
                        "when every end item is withheld from the caller), ambiguous_part, "
                        "unknown_configuration, configuration_not_available (naming the end items "
                        "with no data for it) and no_usage. Population and stock have no source: "
                        "they are absent on every row, never 0. READ-ONLY."
                    ),
                    verb=_where_used.VERB,
                    capability=_where_used.CAPABILITY,
                    input_uri=input_uri,
                    output_uri=_where_used.OUTPUT_URI,
                    verb_synonyms=[
                        "where is this part used", "where used", "which end items use this part",
                        "what uses this part", "impact of this part",
                    ],
                    verb_anti_synonyms=["what failed on this part", "propose a disposition"],
                    endpoint_url=_where_used_endpoint,
                    owner_persona="SUSTAINMENT_ENGINEER",
                    domains=[_where_used.DOMAIN],
                    cost_class="fast",
                    requires_human_approval=False,
                    provider="engine_o_sustainment",
                    timeout_s=5.0,
                    slots=_where_used.slots(),
                )
                print(f"[ontology-service] registered {_where_used.VERB} on {input_uri} -> {_where_used_endpoint}")

        mr.when_stores_answer(
            "engine_o_where_is_this_part_used:stores",
            {"where_used_dataset": _where_used_answers},
            _register_where_used,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[ontology-service] {_where_used.VERB} registration failed: {failure(e)}")

    await _check_jena_populated()
    yield
    if _WEAVIATE_CLIENT:
        _WEAVIATE_CLIENT.close()
    if _NEO4J_DRIVER:
        _NEO4J_DRIVER.close()


from fastapi import Depends
# TRANSPORT AUTH (OBSERVE). One implementation, from the mesh membership package: validate
# whatever arrives, log the caller posture per request, REFUSE NOTHING until
# REQUIRE_TRANSPORT_AUTH flips. The announcement is the pre-positioned string the contract
# phase's fresh-deploy test asserts against — an engine that takes the dependency but loses
# the announcement has a real posture the gauge cannot read.
from iagent_mesh.interfaces import Initiator

# `WeaviateVectors` lives in `utils` (moved 2026-10-04, when Engine W became its second caller), so it
# takes the utils dual-layout try/except: engine images flatten `agent_fleet/utils` -> `/app/utils`,
# the source layout keeps the package path. Either failing fails at import time, i.e. the whole
# service, not the one route the flag governs.
try:
    from utils.mesh_vectors import WeaviateVectors  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.mesh_vectors import WeaviateVectors

# Sibling modules, PACKAGE-FIRST, as `read_outcome` above and for the same reason: where both
# forms are importable, flat-first gave engine O a second module object. A seal that patches
# `agent_fleet.ontology_service.notice_parts` then missed the code under test, and went red by
# test order (Q8, 11-16). The container has no `agent_fleet` package, so it falls through to the
# flat import exactly as before. Sealed by tests/security/test_engine_o_reads_one_sibling_module.py.
try:
    from agent_fleet.ontology_service import notice_parts as _notice_parts
except ImportError:  # pragma: no cover - flattened runtime has no `agent_fleet` package
    import notice_parts as _notice_parts  # type: ignore[no-redef]

try:
    from agent_fleet.ontology_service import not_offered as _not_offered
except ImportError:  # pragma: no cover - flattened runtime has no `agent_fleet` package
    import not_offered as _not_offered  # type: ignore[no-redef]

try:
    from agent_fleet.ontology_service import action_narrowing as _action_narrowing
except ImportError:  # pragma: no cover - flattened runtime has no `agent_fleet` package
    import action_narrowing as _action_narrowing  # type: ignore[no-redef]

try:
    from agent_fleet.ontology_service import where_used as _where_used
except ImportError:  # pragma: no cover - flattened runtime has no `agent_fleet` package
    import where_used as _where_used  # type: ignore[no-redef]

try:
    from utils import origin_entitlement as _origin_entitlement  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils import origin_entitlement as _origin_entitlement

try:  # the caller's FULL entitlement, for naming another domain only to one entitled to it
    from utils.entitled_domains import entitled_domains as _held_domains_of  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.entitled_domains import entitled_domains as _held_domains_of

# The caller's identity and grants come from the VERIFIED caller, never the body (order 11-19).
# Package-first, as the siblings above, so a seal patching the package module reaches this code.
try:
    from agent_fleet.ontology_service import caller_binding as _caller_binding
except ImportError:  # pragma: no cover - flattened runtime has no `agent_fleet` package
    import caller_binding as _caller_binding  # type: ignore[no-redef]
from iagent_mesh.transport_auth import _bearer_from as _sdk_bearer_from
from iagent_mesh.transport_auth import current_caller as _current_caller

#: The inbound bearer of THIS request, request-scoped: set by `_capture_inbound_bearer` (an async
#: app-level dependency, so the value reaches the handler), read ONLY by `_relay_authorization`.
#: Never logged, never stored anywhere else (ruled 2026-11-19, Q2).
_INBOUND_BEARER: ContextVar[str] = ContextVar("engine_o_inbound_bearer", default="")


async def _capture_inbound_bearer(request: Request) -> None:
    _INBOUND_BEARER.set(_sdk_bearer_from(request.headers.get("Authorization")) or "")


def _caller_session_expired() -> bool:
    """True when the verified caller's token is expired: the SDK names an expired signature, or
    the verified claims carry an `exp` at or before now (no leeway)."""
    caller = _current_caller()
    if caller is None:
        return False
    if "ExpiredSignatureError" in str(getattr(caller, "reason", "") or ""):
        return True
    raw = getattr(caller, "raw", None) if isinstance(getattr(caller, "raw", None), dict) else {}
    if getattr(caller, "verified", False) and raw.get("exp") is not None:
        try:
            return float(raw["exp"]) <= time.time()
        except (TypeError, ValueError):
            return False
    return False


def _relay_authorization() -> tuple[str, dict]:
    """How a provider call carries the person (ruled 2026-11-19, Q2).

    ``("relay", {"Authorization": "Bearer <t>"})`` only for a VERIFIED PERSON whose own bearer
    this request carried; ``("expired", {})`` when that token has expired (the caller must make no
    call and report an expired session); otherwise ``("none", {})``. A service caller relays
    nothing: declared delegation stays for calls with no live person token (ruling 1b)."""
    if _caller_session_expired():
        return "expired", {}
    caller = _current_caller()
    token = _INBOUND_BEARER.get()
    if (caller is not None and getattr(caller, "verified", False) and token
            and _caller_binding._is_person(str(getattr(caller, "authz_id", "") or ""))):
        return "relay", {"Authorization": f"Bearer {token}"}
    return "none", {}


def _asker_key(user_email: str, domains, query: str):
    """Who is asking, with which token, in which domains, in which words: the key of everything
    `short_reuse` keeps. None (keep nothing, read nothing) unless a VERIFIED PERSON's own bearer is
    on this request, the one case in which a provider call carries the person."""
    mode, headers = _relay_authorization()
    if mode != "relay" or not user_email:
        return None
    # The person twice: who the token verified, and who the body (bound from the token) names.
    person = (str(_current_caller().authz_id), user_email)
    return _short_reuse.asker_key(person, headers.get("Authorization", ""), domains, query)


def _session_expired_response() -> JSONResponse:
    return JSONResponse(status_code=401, content={
        "reason": "session_expired",
        "message": "the person's session has expired; sign in again"})


_bind_log = logging.getLogger("engine-o.caller_binding")
# The post-roll gate reads every route's binding line, whatever the root logger is set to.
if not _bind_log.handlers:
    _bh = logging.StreamHandler()
    _bh.setFormatter(logging.Formatter("%(message)s"))
    _bind_log.addHandler(_bh)
    _bind_log.setLevel(logging.INFO)
    _bind_log.propagate = False

# A declared delegation names BOTH identities on one line (architect 11-19). Its own handler, as
# _routing_audit_logger above, so the line arrives whatever the root logger is set to.
_delegation_audit_logger = logging.getLogger("engine-o.audit.delegation")
if not _delegation_audit_logger.handlers:
    _dh = logging.StreamHandler()
    _dh.setFormatter(logging.Formatter("%(message)s"))
    _delegation_audit_logger.addHandler(_dh)
    _delegation_audit_logger.setLevel(logging.INFO)
    _delegation_audit_logger.propagate = False


async def _bound(request, *, route: str, email_field: str | None = "user_email",
                 grant_field: str | None = "entitled_domains", asked=None,
                 delegate_field: str | None = None):
    """`(request, Binding)` with the body's identity and grant REPLACED by the verified caller's.

    ``asked`` (default: the body's own grant field) can only NARROW the caller's held domains. An
    unverified, forged, unsigned or absent token binds anonymous: subject "" and grant
    ``(NO_GRANT,)``, never an empty list (several sites below read empty as unscoped). A route with
    no grant field passes ``grant_field=None``, one with no identity field ``email_field=None``.
    ``delegate_field`` names the body field in which a service states whom it acts for; it is
    honoured only with a ``door: engine-o`` row (see caller_binding). The log line carries the
    route, kind, grant count, body_identity and delegation labels: no email, no domain. A delegated
    or not-declared call also writes one line to the audit logger naming both identities."""
    if asked is None and grant_field:
        asked = getattr(request, grant_field, None)
    binding = await asyncio.to_thread(
        _caller_binding.bind, _current_caller(),
        body_subject=str(getattr(request, email_field, "") or "") if email_field else "",
        asked=asked, held_of=lambda s: _held_domains_of(s),
        on_behalf_of=str(getattr(request, delegate_field, "") or "") if delegate_field else "",
        route=route)
    _bind_log.info("caller bound route=%s kind=%s grants=%d body_identity=%s delegation=%s",
                   route, binding.kind, len(binding.grants), binding.body_identity,
                   binding.delegation)
    if binding.delegation in ("delegated", "not_declared"):
        # both identities on the record: the service that authenticated, the person it stated.
        # `person` is %r: on not_declared it is an unverified statement, and quoting it means no
        # value can end the line and forge another.
        _delegation_audit_logger.info(
            "delegation route=%s service=%s person=%r outcome=%s", route,
            binding.via or binding.subject,
            binding.subject if binding.delegation == "delegated"
            else str(getattr(request, delegate_field, "") or ""),
            binding.delegation)
    update = {email_field: binding.subject} if email_field else {}
    if grant_field:
        grants = list(binding.grants)
        update[grant_field] = tuple(grants) if isinstance(getattr(request, grant_field, None), tuple) else grants
    return request.model_copy(update=update), binding


from iagent_mesh.transport_auth import announce as _announce_transport_auth
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs
from iagent_mesh.transport_auth import caller_for_log as _caller_for_log
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth
from iagent_mesh import Initiator
from iagent_mesh import ResolveInstanceRequest as _SdkResolveInstanceRequest
_announce_transport_auth(component="engine-o")
app = FastAPI(
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("engine-o")), Depends(_capture_inbound_bearer)],
    title="Engine O — Ontology Reasoner",
    description=(
        "Translates natural language into IOF/MIMOSA sustainment terms. "
        "No compute or orchestration — pure semantic resolution."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# Readiness waits for registration, with a deadline and a loud failure (see utils.mesh_registration).
try:  # pragma: no cover - import path differs by runtime
    from utils.mesh_registration import mount_readiness as _mount_readiness
except ImportError:  # pragma: no cover
    from agent_fleet.utils.mesh_registration import mount_readiness as _mount_readiness
_mount_readiness(app)

# ── /version ────────────────────────────────────────────────────────────────────────
# ONE IMPLEMENTATION, MOUNTED PER SERVICE. The import dance matches the other utils:
# engine images flatten `agent_fleet/utils` -> `/app/utils`, the bff image keeps the
# package path. Reports the sha BAKED INTO THE IMAGE, never one a chart injected.
try:  # pragma: no cover - import path differs by runtime
    from utils.version_endpoint import mount_version as _mount_version
except ImportError:  # pragma: no cover
    from agent_fleet.utils.version_endpoint import mount_version as _mount_version
_mount_version(app, "engine-o")



@app.middleware("http")
async def _telemetry_join(request: Request, call_next):
    # ADR-0038: join this engine's work to the CALLER's trace. The analyst forwards its trace
    # id as X-Trace-Id (discovery.py); observed_trace seeds trace_id_for on it (a 32-hex id is used verbatim,
    # anything else is hashed), so every
    # endpoint nests under the caller's trace. Fail-soft; no-op without a trace id / when off.
    tid = request.headers.get("X-Trace-Id")
    if not tid:
        return await call_next(request)
    with observed_trace(MAPPING, build_trace_values(
        trace_id=tid, engine="ontology_service", verb=request.url.path,
    ), name="engine-o " + request.url.path,
        parent_span_id=request.headers.get("X-Parent-Span-Id")):
        return await call_next(request)


# LAST, so it is outermost: an exception no route caught is logged without its message.
app.add_middleware(UncaughtFailure, log=_failure_log, engine="Engine O")

try:  # pragma: no cover - import path differs by runtime
    from utils.process_log import ProcessLog  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.process_log import ProcessLog
app.add_middleware(ProcessLog)  # last, so outermost


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------
class RouteAndPlanRequest(BaseModel):
    """Incoming request to the /route_and_plan endpoint."""
    query: str
    domain: str | None = None


class RouteIntentRequest(BaseModel):
    """Incoming request to the /route_intent endpoint (ADR-0009 Step F').

    Carries the user's natural-language query and (optionally) the caller's
    entitled domains so the supervisor can scope the downstream predicate
    match. ``user_persona`` is informational — the predicate's
    ``owner_persona`` drives answerer-persona selection; user_persona is
    the fallback when the matched predicate is persona-agnostic.
    """
    query: str
    user_persona: str | None = None
    entitled_domains: list[str] = []


class RouteIntentResponse(BaseModel):
    """Output of /route_intent — what the gateway uses to route.

    Per ADR-0009 Step F'.6 ``candidate_verb`` is gone — Engine O's
    /search_predicates runs Weaviate hybrid over the raw user query
    directly, so an LLM-extracted verb is a lossy intermediate step. The
    remaining LLM-derived fields are:

      * ``mode`` — binary routing discriminator (conversational vs
        one-shot). Real LLM judgment about intent shape.
      * ``entity_refs`` — concrete nouns for the supervisor's /resolve
        call when grounding subjects/objects to ontology URIs.

    ``user_persona`` and ``entitled_domains`` are echoed back so the
    gateway can thread them to the supervisor without re-decoding the JWT.
    """
    mode: str  # "ONE_SHOT" | "CONVERSATIONAL"
    entity_refs: list[str]
    confidence: float
    #: True when the model's confidence could not be read and stands at 0.5 (readable_confidence.py).
    #: A reply that carries it never seeds a workflow step.
    confidence_unread: bool = False
    reasoning: str
    user_persona: str | None = None
    entitled_domains: list[str] = []
    # THE SLOTS THE SPEAKER NAMED - {"group_by": "initiative"} for "where is funding short
    # by initiative". Distinct from `entity_refs`, which are untyped VALUES with no
    # argument name attached; these are argument NAME -> value, which is what a verb can
    # actually be called with.
    #
    # EMPTY TODAY, ON EVERY REQUEST, AND THAT IS THE POINT. Nothing fills it yet: BAML's
    # `RouteIntent` - the function that returns typed slot classes - has zero callers, and
    # this endpoint calls `ExtractIntent`, which decides MODE and pulls entity refs and was
    # never designed to do slot work. The field lands first so the three deterministic
    # joins downstream can be built and TESTED against fixtures before a model is put in
    # the loop, and so the last join becomes a call rather than a refactor.
    #
    # Additive and defaulted: a caller that never sets it is unchanged, and a consumer that
    # never reads it is unchanged.
    # See docs/plans/slots-are-extracted-then-dropped-at-dispatch.md.
    slots: dict[str, object] = {}


class PlanRequest(BaseModel):
    """Incoming request to the /plan endpoint."""
    query: str
    domain: str | None = None


class ResolveRequest(BaseModel):
    """Incoming request to the /resolve endpoint."""
    query: str
    # ADR-0025 ontology-IRI namespace (2026-07-08): the caller's ENTITLEMENT KEY
    # (email) — the subject of the per-IRI can_view gate that filters the
    # OntologyClass candidate pool BEFORE BAML classifies it (select-from-
    # authorized-set: the LLM can't pick a class it was never shown). THE BODY VALUE IS
    # IGNORED: `_bound` replaces it with the verified caller's (iagent_mesh current_caller()).
    # Empty when absent → the gate (when ENABLE_AGENTIC_AUTH is on) treats the
    # caller as ungranted → deny-by-default on compartmented classes. Identity
    # MUST reach this seam before the gate can discriminate on the subject.
    user_email: str = ""
    # Legacy single-domain field — kept for backward compat with any
    # direct callers (curl tests, /classes endpoint, etc.). The
    # supervisor's `_resolve_subject` was the only production caller
    # that hit this with a SINGLE domain, and it was picking
    # `entitled_domains[0]` — the routing_domain lock bug confirmed
    # 2026-06-28. New callers should populate `domains` instead.
    domain: str | None = None
    # NEW (2026-06-28): list of entitled domains to scope the
    # candidate pool. When provided (non-empty), supersedes `domain`.
    # The Weaviate hybrid search filters candidates by
    # `domain IN domains` so the LLM picks the best match ACROSS the
    # union — query-driven, not entitlement-order-driven. This fixes
    # the routing_domain lock at `dynamic_supervisor.py:895`.
    # Per `[[failure-mode-pluralism-in-fixes]]`: this lands as a
    # SEPARATE diagnosable change from the PROV-contamination cleanup.
    # The symptom should shift after this fix; the shift's direction
    # tells us which mechanism was load-bearing.
    domains: list[str] = []
    # Optional list of named-entity references the caller already
    # extracted (typically by /route_intent's BAML ExtractIntent step).
    # When class-recall (Weaviate hybrid + SPARQL fallback) returns no
    # candidates, /resolve fans these out to mesh:resolveInstance
    # providers BEFORE returning UNKNOWN — the original Recipe v2
    # intent: named entities preempt the class contest. Without this,
    # a query like "who owns customer 360" (no literal class token in
    # the query) sees Weaviate find 0 candidates and short-circuits to
    # UNKNOWN, even though engine_d's phone book would have returned
    # Customer 360 at score 1.0 if asked. The entity_refs gate is the
    # over-fire guard: instance fan-out fires ONLY when intent
    # extraction surfaced a named entity to resolve, never on raw query
    # text and never on every class-recall miss.
    #
    # ``list[str] = []`` (PEP 585) rather than ``List[str]`` because
    # this module uses ``from __future__ import annotations`` and
    # never imports ``List`` from typing — Pydantic v2's
    # forward-reference resolution at model build time would fail
    # with PydanticUserError otherwise. The builtin generic is
    # available natively on the project's Python 3.12 floor.
    entity_refs: list[str] = []


class SemanticResolutionResponse(BaseModel):
    """Mirrors the BAML SemanticResolution schema for the HTTP response.

    Carries optional instance-resolution provenance (Recipe v2) when the
    router's pre-step overrode the LLM's class guess with a phone-book
    answer. The provenance dict is what makes "LLM guessed Column,
    DataHub said Table, Table won" come for free in downstream traces;
    keys include instance_match (exact|fuzzy|mixed|empty), instance_id,
    instance_label, instance_provider, instance_score, and llm_guess.
    """
    resolved_uri: str
    confidence_score: float
    reasoning: str | None = None
    provenance: dict | None = None
    # 2026-07-02 (decision-path visualizer Part 0): the FULL subject-
    # class candidate pool the resolver considered, each with its
    # Weaviate match score — winner AND losers. Previously computed and
    # discarded; this is the capture-or-lose-forever data the
    # PROV-contamination class of bug needs (see the resolver stage of
    # the decision-path panel). Empty when resolution came from the
    # instance-preemption path (no class contest) or the UNKNOWN
    # fallback (no candidates at all). Shape: [{uri, label, score}].
    candidates: list[dict] = Field(default_factory=list)
    # WHAT THE PRODUCTIVE-OPTION GATE TOOK OUT, and why. `candidates` is what SURVIVED, and
    # on its own it cannot be told apart from "nothing else was ever there" — so a grounding
    # pool that lost the only answerable class looks identical to a thin pool. The gate
    # already printed this; printing is not carrying. Shape: [{kind, uri, gate, disposal,
    # reason}], matching the supervisor's verb-level trace so both layers render as one list.
    excluded: list[dict] = Field(default_factory=list)
    # HOW THE POOL IN HAND WAS RETRIEVED: "hybrid" (vector + BM25), "bm25" (the embedding
    # endpoint failed and we degraded), "rdf_graph" (both Weaviate arms returned nothing and
    # Step 1.5's SPARQL cold-start filled the pool instead), or None when no retrieval was
    # attempted at all — no client, or the collection is absent. FOUR STATES, because the fleet
    # ran sixty-seven days BM25-only with nothing in any result saying so, and "we never
    # searched" is not "we searched worse".
    #
    # THE VOCABULARY IS OPEN AND IS NOT `WeaviateVectors.MODES`. The first two literals come from
    # the retrieval arm; "rdf_graph" does not, because the cold-start branch REPLACES the pool
    # and a mode that named the arm that found nothing would be a stale claim about a pool it
    # never produced. A consumer that switches on this field needs a default branch; one that
    # asserts membership in MODES will red the moment a cold start happens.
    #
    # Carried by BOTH arms of the class-pool fork and with the same vocabulary, which is what makes
    # `ONTOLOGY_CLASS_POOL_VIA_MESH` measurable rather than merely switchable. A field only the
    # on-by-default arm populated would make the flag the only way to learn the mode.
    mode: str | None = None

class LegacyTableDossier(BaseModel):
    table_name: str
    columns_schema: str = "Unknown"
    dba_comments: str = "None provided"
    orm_class_name: str = "None provided"
    sample_data: str = "None provided"
    domain: str = "DATA_ENGINEERING"

class TableClassificationResponse(BaseModel):
    resolved_uri: str | None
    confidence_score: float
    #: True when the model's confidence could not be read and stands at 0.5 (readable_confidence.py).
    #: A reply that carries it never seeds a workflow step.
    confidence_unread: bool = False
    reasoning: str


# ---------------------------------------------------------------------------
# Predicate-graph routing (iagent ADR-0004 Step C)
# ---------------------------------------------------------------------------
# The models of ``/search_predicates``, the one routing read left here. The exact
# ``/find_tool`` lookup and the multi-hop ``/find_path`` were retired with
# ``/get_physical_assets``: no caller and no call. Path-finding returns as an SDK
# method bound to a person (ADR-0011).


class SearchPredicatesRequest(BaseModel):
    """ADR-0009 Step F'.6: NL-driven predicate lookup with domain scoping.

    ``query`` is the user's NL text. Engine O runs Weaviate hybrid search
    (BM25 + vector) over the ``Predicate.search_text`` blob (humanized verb
    form + synonyms + description) and returns ranked candidates. This is
    the only routing path.

    ``entitled_domains`` filters at the Weaviate layer: callers see
    predicates whose ``r.domains`` shares an entry with their scope OR is
    empty (domain-agnostic). The body's list is only an ASK that can narrow the verified
    caller's grant (`_bound`); the engine never sees an empty one, so no body means "no scope".
    """
    query: str = Field(..., description="NL phrasing — drives Weaviate hybrid search")
    entitled_domains: list[str] = Field(default_factory=list, description="Caller's entitled domain scopes")
    #: The person the read is attributed to, threaded from the supervisor's JWT the same way
    #: `ResolveRequest.user_email` is. The FIELD defaults to the empty string so no existing
    #: caller breaks; the FLAG is a separate default, and it is DEFAULT ON -- said here in the
    #: decided form because a window that names the flag beside the word "defaults" and leaves the
    #: polarity to the reader is an undecided claim, which the agreement seal reds on. With
    #: `ONTOLOGY_CLASS_POOL_VIA_MESH` on, a blank value is REFUSED rather than minted as an
    #: anonymous person -- see `_predicate_pool_via_mesh_sync`. Deliberately NOT `user_id` above:
    #: that field is an audit-log slice key documented as null for canary traffic, and an audit
    #: label borrowed as a provenance claim would make every canary read look like a person's.
    user_email: str = Field(default="", description="Caller identity; required when the mesh arm is on")
    # ADR-0015 Phase 1: optional audit context. Callers that want trace
    # correlation pass request_id; cron canaries set audit_source to
    # distinguish synthetic traffic from real (default user_request).
    # All three are optional so existing callers don't have to migrate.
    request_id: str | None = Field(default=None, description="Trace correlation ID")
    user_id: str | None = Field(default=None, description="Optional caller label; not written to the routing row, which records the verified caller")
    audit_source: str | None = Field(
        default=None,
        description="ADR-0015 audit source label: 'user_request' | 'canary' | 'registration_validation'. Defaults to user_request when unset.",
    )
    limit: int = Field(10, ge=1, le=50)


class PredicateCandidate(BaseModel):
    """One row of a /search_predicates result — includes subject_uri so the
    supervisor knows what concept this predicate operates over.

    ``score`` is the Weaviate hybrid score (0..1+). Always present since
    Weaviate is the only routing path.
    """
    subject_uri: str
    verb_type: str
    verb_iri: str
    endpoint: str
    output_uri: str
    owner_persona: str | None = None
    domains: list[str] = Field(default_factory=list)
    cost_class: str | None = None
    requires_human_approval: bool = False
    openapi_schema: str | None = None
    score: float | None = Field(None, description="Weaviate hybrid score")


class SearchPredicatesResponse(BaseModel):
    found: bool
    candidates: list[PredicateCandidate] = Field(default_factory=list)
    reason: str | None = None


#: What `class_scan_scope_domains` returns for a caller that sent only blank domain names. It is
#: a list with one blank name, so it stays apart from `[]`, a caller that sent no scope at all.
_BLANK_SCOPE = ("",)


def class_scan_scope_domains(
    domains: list[str] | None, domain: str | None
) -> list[str]:
    """The domains the OntologyClass scan's filter spans: the caller's own, plus MESH.

    A MODULE-LEVEL FUNCTION FOR THE SAME REASON `cold_start_fallback_domains` IS ONE — so the
    seal can call the REAL one. That docstring records what a mirror cost: with the rule inlined
    in the handler, disabling the MESH append left the seal green (mutant B survived, measured
    2026-09-26). Anything that changes which domains this scan spans must change THIS function.

    WHY MESH, AND WHY THIS IS THE SAME RULE AS THE FALLBACK'S: the archetype and system classes
    every domain's verbs declare as their `input_uri` — `mesh:DocPage`, the registered subject of
    `mesh:explain`, among them — are declared only in `mesh_system.ttl` and so carry `domain ==
    "MESH"` in the index. A read filtered to `domain == "DOCS"` structurally cannot return them,
    however completely DOCS is indexed. So `cold_start_fallback_domains` is CALLED here rather
    than restated: one rule, one site, and a change to it cannot land in one path only.

    WHAT IT COST, measured 2026-09-27 (roll #5, revision 153): `docs-what-is-an-archetype`
    routed, drew, and produced 0 rows under `sections` — an EMPTY document, not a missing verb.
    The DOCS-scoped scan returned nothing, so `/resolve` took the cold-start fallback every time;
    the fallback is what makes the verb resolvable and is not what fills a document.

    ⚠ AN UNSCOPED CALLER STAYS UNSCOPED. `cold_start_fallback_domains(None, None)` returns
    `["MESH"]`, and passing that through would NARROW a whole-index read to MESH alone — a
    regression wearing the fix's clothes. Empty in, empty out: the caller who scoped to nothing
    is asking for everything, and MESH is already inside everything.

    ⚠ A BLANK SCOPE IS NOT A MISSING ONE (saf, 2026-12-25: a blank domain never widens a read).
    A caller that sent only blank names gets `_BLANK_SCOPE` back, which both searches answer as
    no match. It is never stripped into `[]`, because `[]` reads the whole index.
    """
    sent = list(domains) if domains else [] if domain is None else [domain]
    if not sent:
        return []
    scope = [d.strip().upper() for d in sent if d and d.strip()]
    if not scope:
        return list(_BLANK_SCOPE)
    return [d.upper() for d in cold_start_fallback_domains(scope, None)]


def _weaviate_hybrid_search_sync(
    query: str,
    domain: str | None = None,
    domains: list[str] | None = None,
    limit: int = 10,
) -> tuple[list[dict], str | None]:
    """Synchronous hybrid search implementation. gRPC blocks here.

    RETURNS `(rows, mode)`, and the second half is not decoration.
    `test_a_substrate_failure_is_not_an_empty_result.py` has been carrying the note for twelve
    days — *"the BM25 fallback being SILENT is a separate, ruled defect: the retrieval mode
    belongs in the return"* — and this is that return. The fleet ran sixty-seven days BM25-only
    with nothing in any result saying so.

    `mode` is `"hybrid"`, `"bm25"`, or **None when no retrieval was attempted at all** (no client,
    or the collection is absent). None is a THIRD STATE, not a synonym for bm25: a caller that
    cannot tell "we searched with keywords only" from "we never searched" reads a missing substrate
    as a degraded one. The two real modes come from `WeaviateVectors.MODES`, imported rather than
    restated — see `_class_pool_via_mesh_sync`.

    Always invoke via ``await asyncio.to_thread(...)`` from async paths so
    the event loop stays free and /health keeps responding.

    Hybrid (BM25 + vector) — we compute the query vector explicitly via
    embed_text() (agent_fleet/utils/embed.py → LiteLLM /embeddings) and
    pass it as `vector=` to Weaviate. Weaviate is dumb storage: NO
    text2vec module is involved on the cluster side. See the embed.py
    docstring for the rationale (code owns the contract, not infra).

    Domain scoping (2026-06-28): `domains` (list) supersedes `domain`
    (single string) when provided non-empty. The filter is OR across
    the listed domains — entitlement-list scoping where the candidate
    pool spans every domain the user IS entitled to, and the LLM picks
    the best across the union (query-driven). When `domains` is empty
    or None, falls back to `domain` for backward compat. When NEITHER is
    given, no filter is applied. Only blank names given: no search, no rows.

    If the OntologyClass collection has no vectors stored (e.g. the
    ingest pipeline hasn't been re-run since this change), Weaviate's
    hybrid path effectively becomes BM25-only — same observable behavior
    as the old fallback, but the code path is identical regardless of
    cluster state.
    """
    if not _WEAVIATE_CLIENT:
        return [], None
    # Resolve which domains the filter spans. List supersedes
    # single-string per the routing_domain lock fix (2026-06-28), and MESH rides along
    # whenever the caller scoped at all — see `class_scan_scope_domains`, which is where
    # that rule lives so a seal can call it instead of mirroring it.
    scope_domains: list[str] = class_scan_scope_domains(domains, domain)
    if scope_domains == list(_BLANK_SCOPE):
        logging.warning("[Engine O] class pool: not searched, reason=blank_domains")
        return [], None
    if not _WEAVIATE_CLIENT.collections.exists("OntologyClass"):
        return [], None
    mode = "hybrid"
    try:
        collection = _WEAVIATE_CLIENT.collections.get("OntologyClass")
        if len(scope_domains) == 0:
            filters = None
        elif len(scope_domains) == 1:
            filters = wvc.query.Filter.by_property("domain").equal(scope_domains[0])
        else:
            filters = wvc.query.Filter.by_property("domain").contains_any(scope_domains)

        try:
            query_vector = embed_query(query)
        except Exception as e:
            # Embedding gateway is down or misconfigured — fall back to
            # BM25 so /resolve stays available. Surfaces as reduced
            # routing accuracy in observability, not a hard failure.
            print(f"embed_query failed, falling back to BM25 for OntologyClass: {failure(e, 'LLM_BASE_URL')}")
            # AND SAY SO IN THE RETURN. The print above is the whole reason the fleet could run
            # sixty-seven days BM25-only without noticing: a degradation announced only to stdout
            # is announced to nobody who has to decide anything.
            mode = "bm25"
            response = collection.query.bm25(
                query=query, limit=limit, filters=filters,
                # 2026-07-02 (decision-path visualizer Part 0): extract
                # the match score so the LOSING candidates carry their
                # scores out of /resolve. Previously discarded — which
                # is exactly the data the PROV-contamination diagnosis
                # needed (prov#Bundle at 0.66 beating idp#Pipeline) and
                # had to fish out of a manual Weaviate query because the
                # pipeline threw it away. Same MetadataQuery(score=True)
                # pattern the predicate search already uses.
                return_metadata=wvc.query.MetadataQuery(score=True),
            )
        else:
            response = collection.query.hybrid(
                query=query, vector=query_vector, limit=limit, filters=filters,
                return_metadata=wvc.query.MetadataQuery(score=True),
            )
        return [
            {
                "uri": obj.properties["uri"],
                "label": obj.properties["label"],
                "description": obj.properties.get("definition") or "",
                # score may be None if Weaviate didn't populate it (e.g.
                # a pure-BM25 path on a scoreless config); keep the key
                # present so downstream capture is uniform.
                "score": (
                    float(obj.metadata.score)
                    if obj.metadata is not None and obj.metadata.score is not None
                    else None
                ),
            }
            for obj in response.objects
        ], mode
    except Exception as e:
        # RULED 2026-09-14: A MID-QUERY FAILURE IS A REFUSAL, NEVER AN EMPTY SUCCESS.
        #
        # This used to `return []`, and the caller that reads it is `/resolve`, whose very next
        # step is the COLD START FALLBACK: it prints "WEAVIATE COLD START DETECTED", reads
        # `_SPARQL_MAINTENANCE_CLASSES` out of the RDF graph, and answers from the MAINTENANCE
        # ontology. So a transient Weaviate error did not produce a missing answer — it produced a
        # confident WRONG-DOMAIN one, under a banner announcing a diagnosis that was false.
        #
        # An empty RESULT still means cold start and still takes that path. Only the FAILURE is
        # separated out, which is the entire distinction: ADR-0009 makes Weaviate required routing
        # infrastructure and requires a 503 "rather than silently degrading".
        logging.error("Weaviate OntologyClass search failed: %s", failure(e, "WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST"))
        raise HTTPException(
            status_code=503,
            detail=(
                "Weaviate OntologyClass search failed — routing cannot proceed. This is a "
                "substrate failure, not an empty result; an empty result is a cold start and is "
                f"served from the graph instead. Reason: {failure_reason(e)}"
            ),
        ) from e


# ---------------------------------------------------------------------------
# ROUTE MIGRATION PILOT — ONE ROUTE, DEFAULT OFF (2026-09-26)
# ---------------------------------------------------------------------------
#: `/resolve`'s CLASS CANDIDATE POOL, served by the `MeshVectors` implementation instead of the
#: hand-rolled query above. OFF by default and it stays off: this exists to make the diff between
#: the two arms measurable, not to change what the fleet serves.
#:
#: WHY THIS ROUTE AND NOT `/classes`. `/classes` returns a domain's WHOLE class list from SPARQL,
#: so no relevance-ranked arm can be row-identical to it and the equality seal would have nothing
#: to assert. `/resolve` hits the SAME collection with the SAME domain filter — measured
#: byte-for-byte identical logic, `by_property("domain")`, `.equal` for one and `.contains_any`
#: for many, uppercased on both sides — so rows CAN be compared, and a difference means something.
#:
#: `WeaviateVectors` had exactly ONE consumer before this: its own conformance test. An
#: implementation whose only caller is its test is a claim about an interface, not a use of one.
ONTOLOGY_CLASS_POOL_VIA_MESH = os.getenv(
    "ONTOLOGY_CLASS_POOL_VIA_MESH", "true"
).lower() in ("true", "1", "yes")


def _class_pool_via_mesh_sync(
    query: str,
    domain: str | None = None,
    domains: list[str] | None = None,
    limit: int = 10,
    user_email: str = "",
) -> tuple[list[dict], str | None]:
    """The same candidate pool, through `WeaviateVectors.nominate`. Blocking; call via a thread.

    THE PROJECTION IS ADAPTED HERE, NOT IN THE IMPLEMENTATION. `nominate` returns the object's own
    properties; `/resolve`'s consumers read `{uri, label, description, score}`, where `description`
    is the `definition` property under another name and `score` is retrieval METADATA rather than a
    property at all. That mapping is this route's contract, not the mesh interface's, so it lives at
    the call site — the implementation stays the shape every other engine would get.

    THREE PLACES THE ARMS DIFFER, and each is reported rather than smoothed over:

    1. **Identity.** `nominate` refuses a service initiator, so this arm needs a person, and
       `ResolveRequest.user_email` defaults to `""`. An empty subject is minted as NOTHING here: it
       is refused, because `Initiator(subject="", kind="person")` would pass the interface's check
       while being exactly what that check exists to stop — a read whose provenance no person can
       be asked about, wearing the right label. The incumbent arm ignores identity entirely, so an
       anonymous `/resolve` succeeds with the flag off and is refused with it on. THAT IS THE
       DIFF, and it is the one that would have to be settled before any default moves.
    2. **The 503.** `MeshResult.failed` and `.unreachable` are mapped to HTTPException 503, not to
       an empty list. RULED 2026-09-14: `/resolve` reads an empty pool as WEAVIATE COLD START and
       answers from the maintenance ontology, so returning `[]` on a substrate failure produces a
       confident WRONG-DOMAIN answer under a banner announcing a false diagnosis. `MeshResult`
       distinguishes empty from failed, which is what makes this mapping possible at all — but the
       mapping still has to be written, and writing it wrong reinstates the exact defect.
    3. **The marker.** `nominate` checks the collection marker at open and REFUSES a model
       mismatch; the incumbent has no such check and would search a space its query vector does not
       live in. That is the new arm being stricter, so it can only turn an answer into a refusal,
       never a refusal into an answer.
    """
    if not _WEAVIATE_CLIENT:
        return [], None

    if not (user_email or "").strip():
        raise HTTPException(
            status_code=400,
            detail=(
                "ONTOLOGY_CLASS_POOL_VIA_MESH is on and this request carries no user_email. The "
                "mesh read is attributed to a person or it is not made: a blank subject is "
                "provenance nobody can be asked about. Thread identity to /resolve, or run with "
                "the flag off."
            ),
        )

    impl = WeaviateVectors(
        client=_WEAVIATE_CLIENT,
        embed=observe_query_embedding,
        filters=wvc.query.Filter,
        # THE SAME METADATA THE INCUMBENT ASKS FOR, from the same driver module. Without it the
        # mesh arm returns rows whose `score` is None for every candidate, which is not a row the
        # incumbent's pool can be compared against — the equality seal would red on a difference
        # this fork did not intend and the panel would lose the losers' scores.
        metadata=wvc.query.MetadataQuery,
        report=lambda m: logging.warning("[Engine O] mesh class pool: %s", m),
    )

    # THE SAME SCOPE RULE AS THE INCUMBENT, CALLED AND NOT RESTATED: `class_scan_scope_domains`
    # adds MESH whenever the caller scoped at all. This arm used to build its own scope from the
    # caller's domains alone, so with the flag on a DOCS caller lost `mesh:DocPage` from the pool
    # (Lane 1 measured the two arms sending different queries, 2026-09-29).
    scope: list[str] = class_scan_scope_domains(domains, domain)
    result = impl.nominate(
        Initiator(subject=user_email, kind="person"),
        collection="OntologyClass",
        text=query,
        domains=scope,
        limit=limit,
        # MODE IS EXPLICIT. SDK 0.9.8's default is `vector_only`; this pool has always been ranked
        # by `hybrid`, so taking the default would change the ranking without changing a line.
        mode="hybrid",
    )

    if result.outcome in ("failed", "unreachable"):
        # See point 2 above. An EMPTY result still means cold start and still takes that path;
        # only the FAILURE is separated out, which is the entire distinction ADR-0009 asks for.
        logging.error("Weaviate OntologyClass search failed (mesh arm): WeaviateVectors %s", read_failure(result, "WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST"))
        raise HTTPException(
            status_code=503,
            detail=(
                "Weaviate OntologyClass search failed — routing cannot proceed. This is a "
                "substrate failure, not an empty result; an empty result is a cold start and is "
                f"served from the graph instead. Reason: {read_reason(result)}"
            ),
        )

    # THE PROJECTION IS THE INCUMBENT'S, EXPRESSION FOR EXPRESSION, and the differences that
    # remain are deliberate and named:
    #
    #   `.get("definition") or ""`, which is now what the INCUMBENT writes too. Through the
    #   migration this read was `.get("definition", "")` here because that is what the incumbent
    #   wrote, null-passing included: row identity was the thing the flag's seal asserted, and a
    #   repair smuggled into a migration that was supposed to change nothing is the one change no
    #   arm could see. The repair landed separately, on BOTH arms in one commit, so the equality
    #   arms stayed green and could not see it either -- which is why the arms that prove it assert
    #   the VALUE (`test_a_STORED_NULL_definition_reaches_the_wire_as_a_STRING`). The consumer was
    #   repaired with it: see `_enum_description`, because `"Stored Null: "` is the same defect one
    #   character shorter.
    #
    #   `.get("uri")` where the incumbent writes `obj.properties["uri"]`. The incumbent RAISES on a
    #   row with no uri and that raise lands in its own except-clause, which turns it into the 503;
    #   this arm would emit a None-uri candidate instead. Not aligned, because the mesh arm's
    #   refusals are structured (`MeshResult.failed`) and a KeyError is not one of them — and a
    #   uri-less OntologyClass row has never been observed. STATED, so the next reader does not
    #   discover it as a surprise.
    rows = [
        {
            "uri": r.get("uri"),
            "label": r.get("label"),
            "description": r.get("definition") or "",
            "score": r.get("score"),
        }
        for r in (result.rows or ())
    ]
    return rows, result.mode


async def weaviate_hybrid_search(
    query: str,
    domain: str | None = None,
    domains: list[str] | None = None,
    limit: int = 10,
) -> list[dict]:
    """Async wrapper that runs the blocking hybrid search on a worker thread.

    `domains` (list) supersedes `domain` (single string) when provided
    non-empty — query-driven cross-domain pool scoping per the
    routing_domain lock fix (2026-06-28). Backward-compatible with
    callers passing only `domain`.

    Keeps the `list[dict]` contract its existing callers read. `/resolve` wants the mode too and
    uses `class_pool_with_mode`; `/classify_legacy_table` does not and is unchanged.
    """
    rows, _mode = await asyncio.to_thread(
        _weaviate_hybrid_search_sync, query, domain, domains, limit
    )
    return rows


async def class_pool_with_mode(
    query: str,
    domain: str | None = None,
    domains: list[str] | None = None,
    limit: int = 10,
    user_email: str = "",
) -> tuple[list[dict], str | None]:
    """`/resolve`'s candidate pool, from whichever arm the flag selects, with its retrieval mode.

    THE FORK IS HERE AND NOWHERE ELSE, so there is one place to read to know which arm served a
    request. Both arms return `(rows, mode)` with the same vocabulary, which is what makes the
    equality seal a comparison rather than two separate descriptions.

    NO `try/except` IN THIS FUNCTION, and that is load-bearing rather than tidy: a handler here
    would sit ABOVE both sync bodies and re-swallow the 503 they raise, and every assertion in
    `test_a_substrate_failure_is_not_an_empty_result.py` would still pass. That seal names its
    wrappers, so this one is in its population — derived from the module, not typed into a list.
    """
    if ONTOLOGY_CLASS_POOL_VIA_MESH:
        return await asyncio.to_thread(
            _class_pool_via_mesh_sync, query, domain, domains, limit, user_email
        )
    return await asyncio.to_thread(
        _weaviate_hybrid_search_sync, query, domain, domains, limit
    )


# ---------------------------------------------------------------------------
# Predicate hybrid search (ADR-0009 Step F'.6)
# ---------------------------------------------------------------------------
#: Name of the Weaviate collection where doc-tools mirrors registered
#: predicates. Created by doc-tools' AITool sync on first registration.
_PREDICATE_COLLECTION = "Predicate"

#: ADR-0008 follow-up — anti-synonym penalty. Each candidate's BM25 score
#: from Weaviate gets reduced by ``ANTI_SYN_PENALTY_ALPHA * overlap`` where
#: ``overlap`` is the Jaccard similarity between the query's lowercased
#: token n-grams and the candidate's verb_anti_synonyms. Tunable via env
#: var so operators can dial penalty strength without a redeploy.
#:
#: The penalty is computed in Python (not Weaviate) because the
#: Predicate collection's vectorizer-less BM25 setup can't easily express
#: a "score against this field, subtract from primary score" query in
#: one round trip. A Python-side overlap check after the candidate list
#: lands is simpler and observable.
_ANTI_SYN_PENALTY_ALPHA = float(os.getenv("PREDICATE_ANTI_SYNONYM_ALPHA", "0.50"))


def _anti_synonym_overlap(query: str, anti_synonyms: list[str]) -> float:
    """Return a 0..1 lexical-overlap score between ``query`` and the union
    of ``anti_synonyms``.

    Lowercases both sides, tokenizes on whitespace, computes Jaccard
    similarity between the query's token set and the union of all
    anti-synonym phrase token sets. Cheap, deterministic, and works
    without a vectorizer.

    Returns 0.0 if anti_synonyms is empty or there is no overlap — the
    common case until doc-tools propagation lands.
    """
    if not anti_synonyms:
        return 0.0
    q_tokens = set(query.lower().split())
    if not q_tokens:
        return 0.0
    anti_tokens: set[str] = set()
    for phrase in anti_synonyms:
        if isinstance(phrase, str):
            anti_tokens.update(phrase.lower().split())
    if not anti_tokens:
        return 0.0
    inter = q_tokens & anti_tokens
    union = q_tokens | anti_tokens
    return len(inter) / len(union) if union else 0.0


def _predicate_row(query: str, props: dict, score: float | None) -> dict:
    """One verb candidate, from a store object's properties and its retrieval score.

    **SHARED BY BOTH ARMS OF THE MIGRATION, AND THE CHOICE HAS A PRICE THIS DOCSTRING OWES THE
    READER.** The class-pool pilot duplicated its projection expression-for-expression so the
    equality seal compared two independent expressions; that projection was four keys. This one is
    fourteen, with an anti-synonym penalty, two JSON-string tolerances and a re-rank, and two copies
    of it would agree only for as long as nobody edited one of them.

    What sharing costs is exactly what item 3 of the overnight packet measured: **a defect sitting
    identically on both sides of an equality seal is invisible to it**, however many ways the
    equality is parametrized. Reverting one arm of the `definition` repair reddened 22 arms;
    reverting both reddened 4 and the parity arms stayed silent. So the seal for this function is
    NOT the parity arms — it is the arms that assert the VALUE (the penalty's arithmetic, the floor
    at zero, the two serializations, the re-rank order, a scoreless row sorting last), plus an arm
    that there is no SECOND implementation of it. Shared code with value arms; never shared code
    with parity arms alone.

    `props` is whatever the arm's driver handed back: `obj.properties` on the incumbent, and on the
    mesh arm the `nominate` row, which is the properties plus a `score` key. The extra key is
    ignored here on purpose — the score this row reports is the ARGUMENT, so the caller decides
    which number is the ranking one and the two arms cannot disagree about it silently.
    """
    # Read verb_anti_synonyms if doc-tools has propagated them to
    # the Predicate collection. Missing/empty → penalty is 0; this
    # path is the graceful-degradation phase before doc-tools
    # ships its propagation update. See ADR-0008 follow-up.
    raw_anti = props.get("verb_anti_synonyms") or []
    if isinstance(raw_anti, str):
        # doc-tools may serialize as JSON string for parity with
        # mesh_verb_anti_synonyms; tolerate either shape.
        try:
            parsed = json.loads(raw_anti)
            raw_anti = parsed if isinstance(parsed, list) else []
        except (ValueError, TypeError):
            raw_anti = []
    anti_overlap = _anti_synonym_overlap(query, list(raw_anti))
    adjusted_score = score
    if score is not None and anti_overlap > 0.0:
        # Penalize by alpha * overlap. Floor at 0.0 — a candidate
        # never gets a negative score even if its anti-synonyms
        # tokenize-overlap the query completely.
        adjusted_score = max(0.0, score - _ANTI_SYN_PENALTY_ALPHA * anti_overlap)
    # verb_synonyms may be stored as a JSON-string (older sync) or
    # a list (newer sync). Tolerate either.
    raw_syn = props.get("verb_synonyms") or []
    if isinstance(raw_syn, str):
        try:
            parsed = json.loads(raw_syn)
            raw_syn = parsed if isinstance(parsed, list) else []
        except (ValueError, TypeError):
            raw_syn = []
    # A PRESENT KEY HOLDING NULL IS NOT AN ABSENT KEY. Weaviate returns every schema property on
    # every row, null where the row never set it, so a `.get(k, "")` default never fires for it.
    # The 77 `mesh:rendersAs` rows are frontend renderers with a `frontend_id` and no
    # `endpoint_url`, and their None reached `PredicateCandidate.endpoint: str` -- one such row
    # anywhere in the window 500ed the whole /search_predicates response (measured 2026-10-01, 3 of
    # 3). Coerced HERE, for every string field a consumer types `str`, so both arms get it.
    return {
        "verb_iri": props.get("verb_iri") or "",
        "verb_type": props.get("verb_local") or "",
        "input_uri": props.get("input_uri") or "",
        "output_uri": props.get("output_uri") or "",
        "endpoint": props.get("endpoint_url") or "",
        "owner_persona": props.get("owner_persona") or None,
        "domains": list(props.get("domains") or []),
        "cost_class": props.get("cost_class") or None,
        "requires_human_approval": bool(props.get("requires_human_approval", False)),
        "score": adjusted_score,
        # Diagnostic fields — let the supervisor / structured log
        # see exactly how much the anti-synonym pass shifted things.
        "raw_score": score,
        "anti_synonym_overlap": anti_overlap,
        # ADR-0008 yellow-zone verifier needs these so the BAML LLM
        # has the verb's documentation in hand when judging the
        # match. Empty strings fall through cleanly when doc-tools
        # hasn't propagated the field.
        "description": props.get("description") or "",
        "verb_synonyms": list(raw_syn),
    }


def _predicate_ranked(rows: list[dict]) -> list[dict]:
    """The pool ordered by the ADJUSTED score, with a scoreless row sorting last.

    Re-rank by adjusted score so the supervisor's top-1 reflects the penalty. Without this the
    order would still be Weaviate's BM25 ranking and a penalty on the top-1 wouldn't change
    selection — which is the whole point of computing the penalty at all.

    `sorted` rather than `list.sort` because both arms hand it a list they built; it is stable, so
    the order this returns is byte-identical to the in-place sort it replaced (measured across the
    extraction, not argued).
    """
    return sorted(
        rows, key=lambda r: (r["score"] if r["score"] is not None else -1.0), reverse=True
    )


#: THE CEILING ON A RECALL THE GRAPH HAS ALREADY BOUNDED. When the caller hands in the verbs
#: Neo4j says are compatible, the query is filtered to them, so what comes back is every admitted
#: registration of those verbs: a set the graph sized, not a ranking window. The limit is then
#: only a guard against an unbounded read. One verb can hold many rows (MEASURED 2026-09-30:
#: `mesh:rendersAs` is 77 rows, 35 of them admitted for a DOCS caller), so a ranking-sized limit
#: here is exactly the defect this replaced.
_COMPAT_RECALL_CEILING = 1000


def _predicate_scope(entitled_domains: list[str]):
    """The domain filter for a Predicate read, or None for an unscoped caller.

    It keeps predicates that declare a domain the caller is entitled to, and those that declare none
    (domain-agnostic engines, e.g. Engine A's fallback path).
    """
    if not entitled_domains:
        return None
    return wvc.query.Filter.any_of([
        wvc.query.Filter.by_property("domains").contains_any(entitled_domains),
        # Weaviate v4 rejects `.equal([])` ("Filtering on empty lists is not supported"), so an
        # empty domains array is matched by its length.
        wvc.query.Filter.by_property("domains", length=True).equal(0),
    ])


def _question_vector(query: str) -> list[float] | None:
    """The question's embedding, or None when the gateway fails: the search is then BM25 only."""
    try:
        return embed_query(query)
    except Exception as e:
        print(f"embed_query failed, falling back to BM25 for Predicate: {failure(e, 'LLM_BASE_URL')}")
        return None


def _predicate_hybrid_search_sync(
    query: str,
    entitled_domains: list[str],
    limit: int,
    verb_iris: list[str] | None = None,
    without: list | None = None,
    vector=(),
    renderers: bool = False,
) -> list[dict]:
    """Blocking Weaviate hybrid search over the Predicate collection.

    Returns one dict per candidate with the routing fields the supervisor
    needs (verb_iri, endpoint, owner_persona, domains, ...) plus the
    Weaviate hybrid ``score`` so the caller can rank or threshold. Empty
    list means the collection is empty, missing, or unreachable — caller
    should fall back to Cypher exact-match.

    Domain scoping is done as a Weaviate filter when the caller supplied
    entitled_domains AND we want to keep domain-agnostic predicates too
    (r.domains == []). We express that as an OR of two filters; if neither
    branch matches, the candidate is dropped.

    ``without`` holds object ids to leave out. They are left out by the query, so they take no
    place under ``limit`` and no part in the scores, which are relative to the rows returned. When
    it is given, even empty, each row carries its ``id``.

    ``vector`` is the question's embedding, or None if the gateway failed. Left out, it is
    asked for here.

    ``renderers`` keeps the renderer rows. The listing asks for them, because a renderer takes a
    place and shapes the scores like a verb.
    """
    if not _WEAVIATE_CLIENT:
        return []
    try:
        if not _WEAVIATE_CLIENT.collections.exists(_PREDICATE_COLLECTION):
            return []
        collection = _WEAVIATE_CLIENT.collections.get(_PREDICATE_COLLECTION)

        filters = _predicate_scope(entitled_domains)

        # THE COMPAT SET IS APPLIED BEFORE THE LIMIT, NOT AFTER IT.
        #
        # MEASURED 2026-09-30 (rev 159): "how do I add a canvas template" resolved its DocPage and
        # Neo4j named `mesh:explain` compatible, yet `/classify_predicate` answered UNKNOWN without
        # calling the LLM. The limit (25) applied to ROWS across every verb the caller may see, and
        # the 35 domain-agnostic `mesh:rendersAs` rows outranked the one `mesh:explain` row on the
        # vector half, so the window held 25 rendersAs rows and the intersection taken AFTERWARDS
        # was empty. "How do I add an engine" ranks explain first, which is why it passed: the
        # outcome depended on a rival verb's row count and the question's wording.
        #
        # `verb_iri` is WORD-tokenized, so `.equal(v)` matches a row whose tokens contain v's
        # tokens: it can over-admit, and it never under-admits a row spelled v. The caller keeps
        # its EXACT intersection, so over-admission costs nothing, and dedup/ranking still happen
        # downstream.
        if verb_iris:
            compat_filter = wvc.query.Filter.any_of([
                wvc.query.Filter.by_property("verb_iri").equal(v) for v in verb_iris
            ])
            filters = (
                compat_filter if filters is None
                else wvc.query.Filter.all_of([filters, compat_filter])
            )
            limit = max(limit, _COMPAT_RECALL_CEILING)
        if without:
            # By id, one by one: `input_uri` is WORD-tokenized, so a filter on it would also leave
            # out a class whose IRI merely contains the withheld one's words.
            filters = wvc.query.Filter.all_of([
                *([] if filters is None else [filters]),
                *(wvc.query.Filter.by_id().not_equal(i) for i in without),
            ])

        # Hybrid: compute the query vector via embed_query() and hand it to
        # Weaviate explicitly. No text2vec module on the cluster — code owns
        # the contract. If the embedding gateway fails, Weaviate hybrid()
        # degrades gracefully: BM25 still scores normally; the vector
        # contribution is just zero / no-op.
        #
        # THIS COMMENT USED TO SAY the Predicate collection "has no vectors
        # stored yet (current state — only re-ingest will backfill them)".
        # That was TRUE, and it stayed true for months, because LLM_BASE_URL
        # was never set in sandbox: every embed raised, the registrar's write
        # path caught it and stored the row without a vector, and this
        # graceful degradation ran as the ONLY path. Verb nomination was
        # BM25-only for the entire life of the deployment, and an
        # architecture bake-off was measured on it.
        #
        # The comment is the whole lesson. A KNOWN defect written down as
        # "current state" reads to every later reader as a description of how
        # things are rather than a bug with an owner. Prose cannot hold a
        # temporary condition — it has no expiry and nothing re-reads it. If
        # a degraded state matters, it needs a COUNTER somewhere a human
        # looks (the registrar now reports predicate_rows_vectorized on
        # /health), because that is the only form of the fact that can go
        # from true to false and have anyone notice.
        #
        # Fixed 2026-08-24; coverage verified non-zero on the running pod.
        query_vector = _question_vector(query) if vector == () else vector
        if query_vector is None:
            response = collection.query.bm25(
                query=query,
                limit=limit,
                filters=filters,
                return_metadata=wvc.query.MetadataQuery(score=True),
            )
        else:
            response = collection.query.hybrid(
                query=query,
                vector=query_vector,
                limit=limit,
                filters=filters,
                return_metadata=wvc.query.MetadataQuery(score=True),
            )

        out: list[dict] = []
        for obj in response.objects:
            score = None
            if obj.metadata and obj.metadata.score is not None:
                try:
                    score = float(obj.metadata.score)
                except (TypeError, ValueError):
                    score = None
            # THE PROJECTION MOVED OUT, THE DRIVER UNWRAP STAYED. `obj.metadata` is a Weaviate
            # concept and the mesh arm never sees one, so sharing the unwrap would have made the
            # shared function take a driver object from one caller and a plain float from the other.
            # What both arms genuinely have in common is (properties, score) and nothing above it.
            row = _predicate_row(query, obj.properties, score)
            if without is not None:
                row["id"] = obj.uuid
            # A renderer (a `mesh:rendersAs` row) has no endpoint and is not a routable verb.
            if renderers or row["endpoint"]:
                out.append(row)
        return _predicate_ranked(out)
    except Exception as e:
        # RULED 2026-09-14, same rule as the OntologyClass search above.
        #
        # The comment here used to read "Routing accelerator — failures degrade the system, not
        # crash it." That stance predates ADR-0009, which makes Weaviate REQUIRED routing
        # infrastructure and has `/search_predicates` return 503 when it is unavailable "rather
        # than silently degrading to exact-match". The route already honours that for an absent
        # client or collection; this handler was the hole underneath it — the same failure, one
        # frame down, answered with an empty success.
        #
        # An empty list from here means NO PREDICATE MATCHED, and that is now its only meaning.
        logging.error("[ontology-service] Predicate hybrid search failed: %s", failure(e, "WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST"))
        raise HTTPException(
            status_code=503,
            detail=(
                "Weaviate Predicate search failed — routing cannot proceed. This is a substrate "
                f"failure, not an empty candidate set. Reason: {failure_reason(e)}"
            ),
        ) from e


def _require_a_person_for_the_mesh_arm(user_email: str) -> None:
    """400 for a verb search by the mesh arm that names nobody."""
    if not (user_email or "").strip():
        raise HTTPException(
            status_code=400,
            detail=(
                "ONTOLOGY_CLASS_POOL_VIA_MESH is on and this request carries no user_email. The "
                "mesh read is attributed to a person or it is not made: a blank subject is "
                "provenance nobody can be asked about. Thread identity to /search_predicates and "
                "/classify_predicate, or run with the flag off."
            ),
        )


def _predicate_pool_via_mesh_sync(
    query: str,
    entitled_domains: list[str],
    limit: int,
    user_email: str = "",
) -> list[dict]:
    """The same verb-candidate pool, through `WeaviateVectors.nominate`. Blocking; call via a thread.

    THE SECOND ROUTE ONTO THE SHARED IMPLEMENTATION, behind the same flag as the first. The class
    pool proved the interface can serve one route; a second route is what turns it from a shape that
    fits one caller into an interface — `nominate`'s docstring already says `domains` is a SEQUENCE
    because "both live call sites scope by an entitlement LIST", and this is the second of those two
    call sites finally reaching it through the interface rather than around it.

    WHAT IS SHARED AND WHAT IS NOT. Retrieval forks; the projection does not. `_predicate_row` and
    `_predicate_ranked` are called by both arms, so the anti-synonym penalty, the two JSON-string
    tolerances and the re-rank cannot drift between them — and because a defect in shared code is
    invisible to a parity seal, those functions are sealed by arms asserting their VALUES. See
    `_predicate_row`'s docstring for the measurement that decided this.

    FOUR PLACES THE ARMS DIFFER, each reported rather than smoothed over:

    1. **Identity.** `nominate` refuses a service initiator, so this arm needs a person, and
       neither `SearchPredicatesRequest` nor `ClassifyPredicateRequest` carried one before this
       change. A blank subject is refused here rather than minted, for the reason the class pool
       gives: `Initiator(subject="", kind="person")` passes the interface's check while being
       exactly what that check exists to stop. `SearchPredicatesRequest.user_id` was NOT reused for
       it — that field is documented as an audit-log slice key that is "null for canary", and
       borrowing an audit label as a provenance claim would make every canary read look like a
       person's.
    2. **The entitlement scope is CASE-FOLDED on this arm and is not on the incumbent — and no
       caller can reach the difference, which is a fact about the CALLERS and not about either
       arm.** `WeaviateVectors._domain_filter` upper-cases the scope; `_predicate_hybrid_search_sync`
       passes `entitled_domains` to `contains_any` verbatim. What makes the difference unreachable
       today is two lines in the routes above, not anything in either search: `/search_predicates`
       and `/classify_predicate` BOTH compute `entitled = [d.upper() for d in ...]` before calling,
       one of them calling it "defensive" against a mis-cased POST. So the guard lives with the
       consumer, and it is written down here because a defect this arm cannot express is worth less
       than the reason it cannot. Direction, if either route ever drops that line: against an
       upper-case store the mesh arm matches rows a lower-case scope would have missed, which is a
       scope WIDENING — and row identity against a scripted store cannot see it, because a double
       ignores the filter it is handed (measured by the class pilot's `domain scope dropped`
       mutant). The seal therefore asserts BOTH halves: the arms differ on a lower-case scope, and
       every call site upper-cases so they never do.
    3. **The 503.** `MeshResult.failed` and `.unreachable` become a 503, never an empty list.
       RULED 2026-09-14 for this route specifically: an empty list from the predicate search means
       NO PREDICATE MATCHED and the supervisor falls back to the generalist on it, so a substrate
       outage returned as `[]` is a confident no-match under a false diagnosis.
    4. **A row owning its own `score` property.** `nominate` keeps the stored property and DROPS the
       retrieval score, reporting the collision; the incumbent ignores any stored `score` and always
       reports the retrieval one. No Predicate row has ever carried that property, so the behaviour
       is PINNED by an arm rather than aligned by guess — the same treatment the class pilot gave a
       `uri`-less row.
    """
    if not _WEAVIATE_CLIENT:
        return []

    _require_a_person_for_the_mesh_arm(user_email)

    impl = WeaviateVectors(
        client=_WEAVIATE_CLIENT,
        embed=observe_query_embedding,
        filters=wvc.query.Filter,
        # The same metadata the incumbent asks for, from the same driver module — without it every
        # row's `score` is None, and on THIS route the score is not decoration: the anti-synonym
        # penalty is computed from it and the pool is re-ranked by the result.
        metadata=wvc.query.MetadataQuery,
        report=lambda m: logging.warning("[Engine O] mesh predicate pool: %s", m),
    )

    result = impl.nominate(
        Initiator(subject=user_email, kind="person"),
        collection=_PREDICATE_COLLECTION,
        text=query,
        domains=list(entitled_domains or []),
        limit=limit,
        # MODE IS EXPLICIT. SDK 0.9.8's default is `vector_only`; this pool has always been ranked
        # by `hybrid`, so taking the default would change the ranking without changing a line.
        mode="hybrid",
    )

    if result.outcome in ("failed", "unreachable"):
        # See point 3 above. An EMPTY result still means "no predicate matched" and still returns
        # `[]`; only the FAILURE is separated out.
        logging.error(
            "[ontology-service] Predicate hybrid search failed (mesh arm): WeaviateVectors %s",
            read_failure(result, "WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST"),
        )
        raise HTTPException(
            status_code=503,
            detail=(
                "Weaviate Predicate search failed — routing cannot proceed. This is a substrate "
                f"failure, not an empty candidate set. Reason: {read_reason(result)}"
            ),
        )

    return _predicate_ranked(
        [
            row
            for row in (_predicate_row(query, r, r.get("score")) for r in (result.rows or ()))
            # A renderer has no endpoint and is not a routable verb.
            if row["endpoint"]
        ]
    )


def _predicate_registrations_sync(
    query: str, entitled_domains: list[str], verb_iris: list[str] | None = None, vector=(),
    renderers: bool = False,
) -> list[dict]:
    """Every verb registration in scope that a search for `query`, among `verb_iris` when given, can
    return, with its `id`; and every renderer's, with `renderers`. Blocking.

    It is that search with a limit of `_COMPAT_RECALL_CEILING` rows. Below it a poor match comes late,
    it is not left out. A scope that holds more is cut there, and a warning says so. The caller then
    cannot leave out what it was not told of, so its last check cuts it: a reply can be shorter than
    the verbs the store holds for this caller, or empty. It never holds a withheld one.
    """
    rows = _predicate_hybrid_search_sync(
        query, entitled_domains, _COMPAT_RECALL_CEILING, verb_iris, [], vector, renderers)
    if len(rows) >= _COMPAT_RECALL_CEILING:
        logging.warning("[ontology-service] the Predicate listing is full: %d row(s) at a limit of %d",
                        len(rows), _COMPAT_RECALL_CEILING)
    # Not cut to `verb_iris`: their filter is a token match and may admit another verb, and a search
    # that is to leave a withheld one out has to be told of it.
    return rows


def _require_predicate_collection_sync(user_email: str) -> None:
    """503 unless the Predicate collection is there to search. Blocking; call via a thread.

    ADR-0009: Weaviate is required routing infrastructure, so an absent collection is an outage and
    never "no predicate matched". Asked through `MeshVectors.collection_present`, on the caller's
    behalf. A store that raises was an uncaught 500 here; it is the 503 the route documents.

    A CALLER WHO NAMES NOBODY IS ASKED FOR DIRECTLY, as before, and their replies do not change.
    The reader takes a person, and nobody is not one. Letting them past unasked would answer "no
    predicate matched" over a store with nothing to search (saf, 2026-12-24). The direct call goes
    when there is a read engine O may make as itself.
    """
    if _WEAVIATE_CLIENT and not (user_email or "").strip():
        if _WEAVIATE_CLIENT.collections.exists(_PREDICATE_COLLECTION):
            return
    elif _WEAVIATE_CLIENT:
        result = WeaviateVectors(
            client=_WEAVIATE_CLIENT, embed=observe_query_embedding,
            filters=wvc.query.Filter, metadata=wvc.query.MetadataQuery,
        ).collection_present(Initiator(subject=user_email, kind="person"),
                             collection=_PREDICATE_COLLECTION)
        if result.outcome == "answered":
            return
        if result.outcome != "empty":
            logging.error("[ontology-service] the Predicate collection could not be asked for: %s",
                          result.outcome)
    raise HTTPException(
        status_code=503,
        detail=(
            "Weaviate Predicate collection is unavailable. Routing "
            "cannot proceed until doc-tools has synced at least one "
            "registered engine."
        ),
    )


async def predicate_hybrid_search(
    query: str, entitled_domains: list[str], limit: int = 10, user_email: str = "",
    verb_iris: list[str] | None = None, without: list | None = None, vector=(),
) -> list[dict]:
    """Async wrapper for the predicate hybrid search — and the second migrated route's FORK.

    THE FORK IS HERE AND NOWHERE ELSE, so there is one place to read to know which arm served a
    request, and both of this route's call sites (`/search_predicates`, `/classify_predicate`) get
    the same answer to that question.

    THE FLAG IS DELIBERATELY THE CLASS POOL'S, and its name is now narrower than its scope.
    `ONTOLOGY_CLASS_POOL_VIA_MESH` gates this route too, which the order asked for ("behind the same
    flag"): one switch rolls both routes back, and one switch is what an operator can use under
    load. The cost is a name that says CLASS and gates two pools — recorded here rather than
    renamed. No tracked values file sets the variable (`git grep`, 2026-10-01), so a rename is a
    code change; it is still the operator's rollback switch, and its name is reported for the
    naming decision rather than taken unilaterally.

    NO `try/except` IN THIS FUNCTION, for the reason `class_pool_with_mode` gives: a handler here
    would sit above both sync bodies and re-swallow the 503 they raise, and every arm asserting that
    a substrate failure is not an empty result would still pass.
    """
    # A COMPAT-SCOPED CALL STAYS ON THE INCUMBENT, WHATEVER THE FLAG SAYS. `verb_iris` puts the
    # compatible verbs INTO the query so the limit cannot crowd them out (measured 2026-09-30, see
    # `_predicate_hybrid_search_sync`), and `MeshVectors.nominate` (SDK v0.9.5) has no parameter
    # that restricts a field to a set. Sending the call to the mesh arm anyway would re-open that
    # defect with the flag on; forking it here keeps the fix and leaves the gap with the SDK, which
    # is where it was reported. The mesh arm serves the unscoped call only.
    #
    # So does every call with agentic auth on, for the same reason: such a call may leave rows out
    # (`without`, object ids), and `nominate` cannot be told which. That holds when there are none to
    # leave out, too: the arm must not depend on what was withheld (saf, 2026-12-25).
    if ONTOLOGY_CLASS_POOL_VIA_MESH and not ENABLE_AGENTIC_AUTH and not verb_iris:
        return await asyncio.to_thread(
            _predicate_pool_via_mesh_sync, query, entitled_domains, limit, user_email
        )
    return await asyncio.to_thread(
        _predicate_hybrid_search_sync, query, entitled_domains, limit, verb_iris, without, vector
    )


# ---------------------------------------------------------------------------
# Instance-resolution pre-step (Recipe v2) — registry-discovered providers.
# ---------------------------------------------------------------------------
# When ClassifyDomainIntent extracts a `instance_identifier`, /resolve fans
# the token out to every engine that has registered as a mesh:resolveInstance
# provider and applies the pure decision table from instance_resolution.py.
# NO backend names live in this code path; providers are discovered from
# Neo4j like any other capability in the system. Adding a new instance
# registry (Engine E, the docs pipeline, etc.) is a REGISTRATION, not a
# router code change — that's the generality acceptance test.

# Dual import for dev (full repo path) vs container (main.py and
# instance_resolution.py colocated at /app/). The standing guard
# ``test_engine_o_imports_decision_table_from_pure_module`` still
# matches against the dev path.
try:
    from agent_fleet.ontology_service.instance_resolution import (  # noqa: E402
        InstanceCandidate as _IRCandidate,
        decide as _ir_decide,
        narrow_to_most_specific as _ir_narrow_to_most_specific,
        identifier_name_and_qualifiers as _ir_split_identifier,
        decide_instance_abstention as _ir_abstention,
        instance_not_found_message as _ir_not_found_msg,
        instance_out_of_domain_message as _ir_out_of_domain_msg,
        OUT_OF_DOMAIN_REASON as _IR_OUT_OF_DOMAIN,
        DEFAULT_EXACT_THRESHOLD as _IR_DEFAULT_EXACT,
        DEFAULT_MIN_SCORE as _IR_DEFAULT_MIN,
        declared_id_namespaces as _ir_declared_namespaces,
        refuse_cross_namespace as _ir_refuse_cross_namespace,
        rejected_match_note as _ir_rejected_match_note,
    )
except ImportError:
    from instance_resolution import (  # noqa: E402
        InstanceCandidate as _IRCandidate,
        decide as _ir_decide,
        narrow_to_most_specific as _ir_narrow_to_most_specific,
        identifier_name_and_qualifiers as _ir_split_identifier,
        decide_instance_abstention as _ir_abstention,
        instance_not_found_message as _ir_not_found_msg,
        instance_out_of_domain_message as _ir_out_of_domain_msg,
        OUT_OF_DOMAIN_REASON as _IR_OUT_OF_DOMAIN,
        DEFAULT_EXACT_THRESHOLD as _IR_DEFAULT_EXACT,
        DEFAULT_MIN_SCORE as _IR_DEFAULT_MIN,
        declared_id_namespaces as _ir_declared_namespaces,
        refuse_cross_namespace as _ir_refuse_cross_namespace,
        rejected_match_note as _ir_rejected_match_note,
    )

# Canonical full-IRI form for the InstanceIdentifier subject. Session 2's
# A3 sweep migrated every resolveInstance edge from the compact form
# (`mesh:InstanceIdentifier`) to the canonical full IRI; this query
# missed that migration and survived only because the in-memory
# _INSTANCE_RESOLVERS_CACHE held provider entries discovered pre-A3.
# B3 (third resolveInstance provider) restarted Engine O and exposed
# the stale URI — third Phase-5-prophecy occurrence (the masks rule
# one more time: cache was the mask, restart closed it, latent
# A3-miss surfaced where it actually lived).
# Provider-agnostic by construction — walks ALL edges from this node,
# names no specific provider. The B3 guard pin
# (test_b3_engine_o_provider_agnostic) asserts this property.
_INSTANCE_RESOLVERS_CYPHER = """
MATCH (i:OntologyClass {uri: 'http://invincible-agent/mesh#InstanceIdentifier'})-[r]->(o:OntologyClass)
WHERE r.iri = 'mesh:resolveInstance' AND r.endpoint_url IS NOT NULL
RETURN DISTINCT
  r.endpoint_url   AS endpoint_url,
  coalesce(r.provider, type(r)) AS provider,
  r.timeout_s      AS timeout_s,
  r.domains        AS domains,
  r.id_namespaces  AS id_namespaces
"""

#: WHO CAN LIST THE MEMBERS OF A CLASS. Mirrors the resolver discovery above, because the
#: defect it fixes is the same one `/resolve` already solved for identifiers: a single
#: hard-wired endpoint answers for the whole mesh, and every class it does not own comes back
#: unlistable.
#:
#: MEASURED 2026-09-06. TWO providers are registered on `mesh#InstanceClass`:
#:
#:     engine_p_planning    PORTFOLIO_PLANNING   :8095/enumerate_instances
#:     engine_fin_finance   PROGRAM_FINANCE      :8096/enumerate_instances
#:
#: and the supervisor's `ENUMERATE_INSTANCES_URL` pointed at engine-p alone. So `Capability`
#: got a nine-option menu and `fin:Program` reported "cannot be listed" — not because nothing
#: could list it, but because the one thing that could was never asked. Engine-fin registered
#: the capability and nothing called it: a registration with no caller, which is the shape
#: this repo has now removed three times.
_ENUMERATE_VERB = "mesh:enumerateInstances"
_ENUMERATE_SUBJECT = "http://invincible-agent/mesh#InstanceClass"

_ENUMERATE_PROVIDERS_CACHE: list[dict] | None = None
_ENUMERATE_PROVIDERS_CACHE_TS: float = 0.0

_INSTANCE_RESOLVERS_CACHE: list[dict] | None = None
# Monotonic timestamp of last cache fill. Paired with _INSTANCE_RESOLVERS_TTL_S
# to give the cache a bounded staleness window — see _discover_instance_resolvers.
# Set to 0.0 means "never filled yet" (the cache is None in that case anyway).
_INSTANCE_RESOLVERS_CACHE_TS: float = 0.0
# Cache TTL: how long the resolver list can be stale before the next
# /resolve call triggers a re-read of Neo4j. Default 30s — fast enough
# that a newly-registered provider becomes visible within half a minute
# (which is well under the typical "user reports the wrong route was
# taken" feedback loop), and slow enough that the steady-state /resolve
# overhead is one Neo4j read per minute, not per call.
#
# This closes the latent-staleness window the never-refresh cache had:
# the docstring banked an /admin/refresh endpoint as "not built here",
# which meant any new provider registration (e.g. engine_d on a fresh
# bootstrap when engine-o started before engine_d's MESH_REGISTER_ON_STARTUP
# completed) was silently invisible to /resolve forever. The failure
# mode was the Recipe v2 preemption fan-out returning empty for catalog
# assets, /resolve falling through to the LLM class guess, and the
# router routing to fallback when it should have routed to engine_d.
# Caught 2026-06-23 by the first end-to-end UI smoke test of Phase 1+3;
# the matrix didn't catch it because matrix conditions made the LLM
# pick the right class directly.
_INSTANCE_RESOLVERS_TTL_S = float(os.getenv("INSTANCE_RESOLVERS_TTL_S", "30"))
# Router-level FLOOR for the fan-out budget — used when a provider
# hasn't declared its own ``timeout_s`` at registration time. The recipe's
# "~2s" was sized for an in-memory phone book; real catalog providers
# (Engine D → DataHub GraphQL) routinely take 3-5s. A timeout below the
# provider's p95 silently kills lookups and the abstention contract
# masks the kill as a miss — so the default has to clear the slowest
# UNDECLARED provider. Once every provider declares its own budget,
# this floor stops being load-bearing.
_INSTANCE_RESOLVER_FANOUT_TIMEOUT_S = float(
    os.getenv("INSTANCE_RESOLVER_TIMEOUT_S", "8.0")
)
_INSTANCE_RESOLVE_EXACT = float(
    os.getenv("INSTANCE_RESOLVE_EXACT_THRESHOLD", str(_IR_DEFAULT_EXACT))
)
_INSTANCE_RESOLVE_MIN_SCORE = float(
    os.getenv("INSTANCE_RESOLVE_MIN_SCORE", str(_IR_DEFAULT_MIN))
)

# Per-provider call outcome. Carrying this through the fan-out is what
# lets the router distinguish "provider declined" (empty) from
# "provider exceeded its budget" (timeout) at the provenance layer —
# the fold that hid Engine D's 2s strangle bug last night.
class _ResolverOutcome:
    __slots__ = ("status", "candidates", "provider", "endpoint_url", "elapsed_s", "truncated")
    def __init__(self, *, status: str, candidates: list, provider: str,
                 endpoint_url: str, elapsed_s: float, truncated: bool = False) -> None:
        #: the provider said its list was, or may have been, cut short (strictly `is True`)
        self.truncated = truncated
        self.status = status              # "ok" | "timeout" | "error" | "session_expired"
        self.candidates = candidates
        self.provider = provider
        self.endpoint_url = endpoint_url
        self.elapsed_s = elapsed_s


def _outcome_truncated(o) -> bool:
    """True only when the outcome says its list was cut, strictly `is True`. A double that
    carries no `truncated` is read as not cut."""
    return getattr(o, "truncated", False) is True


def _discover_enumerate_providers(user_email: str, refresh: bool = False) -> MeshResult:
    """Registered `mesh:enumerateInstances` providers, cached on the resolver TTL.

    Read through `Neo4jGraph.providers_for` as the person `user_email` names, whom the route has
    already checked. The cache is shared between people: the registry holds nothing scoped to one.

    Deliberately the same shape and the same cache discipline as
    `_discover_instance_resolvers` — one registry, one staleness window, and a reader who
    learns one of these knows the other.
    """
    global _ENUMERATE_PROVIDERS_CACHE, _ENUMERATE_PROVIDERS_CACHE_TS
    now = time.time()
    if (not refresh and _ENUMERATE_PROVIDERS_CACHE is not None
            and (now - _ENUMERATE_PROVIDERS_CACHE_TS) < _INSTANCE_RESOLVERS_TTL_S):
        return (MeshResult.answered(_ENUMERATE_PROVIDERS_CACHE)
                if _ENUMERATE_PROVIDERS_CACHE else MeshResult.empty())
    if not _NEO4J_DRIVER:
        # THE REGISTRY WAS NEVER CONFIGURED. Distinct from "the registry is empty", which is a
        # claim about the data, and from "the registry could not be read", which is an outage.
        return MeshResult.unreachable(
            "enumerate-provider discovery: no Neo4j driver is configured"
        )
    read = Neo4jGraph(
        driver=_NEO4J_DRIVER, providers_subject_uri=_ENUMERATE_SUBJECT,
    ).providers_for(Initiator(subject=user_email, kind="person"), _ENUMERATE_VERB)
    if read.outcome in ("failed", "unreachable"):
        # **THE LOG ALREADY KNEW AND THE RETURN VALUE COULD NOT SAY.** This printed "no providers
        # this call" and returned `[]`, which the caller rendered as "no provider is registered" —
        # a confident claim about the REGISTRY made from an OUTAGE. The caller is careful about
        # exactly this distinction one level down (it counts an unreachable provider apart from a
        # provider that answered empty); it was handed a `[]` that could not carry it.
        print(f"[Engine O] enumerate-provider discovery failed (Neo4jGraph {read_failure(read, 'NEO4J_URI')}) — "
              f"the registry could not be READ; this is not an empty registry")
        return read
    discovered = []
    for r in read.rows:
        if not r.get("endpoint_url"):
            continue
        raw = r.get("timeout_s")
        try:
            timeout_s = float(raw) if raw not in (None, "") else None
        except (TypeError, ValueError):
            timeout_s = None
        discovered.append({
            "endpoint_url": r["endpoint_url"],
            "provider": r.get("provider") or "unknown",
            "timeout_s": timeout_s,
            "domains": r.get("domains") or [],
        })
    _ENUMERATE_PROVIDERS_CACHE = discovered
    _ENUMERATE_PROVIDERS_CACHE_TS = now
    print(f"Discovered {len(discovered)} mesh:enumerateInstances provider(s): "
          f"{[(d['provider'], d['timeout_s']) for d in discovered]}")
    return MeshResult.answered(discovered) if discovered else MeshResult.empty()


def _discover_instance_resolvers(refresh: bool = False) -> MeshResult:
    """Read the registry for engines registered as mesh:resolveInstance.

    Returns a list of ``{endpoint_url, provider, timeout_s, domains}``
    dicts. ``timeout_s`` is the provider's declared SLO from registration
    when present, else None (falls back to the router floor in
    ``_call_resolver``).

    Cache discipline: ``_INSTANCE_RESOLVERS_CACHE`` is reused for up to
    ``_INSTANCE_RESOLVERS_TTL_S`` seconds since the last fill, then
    re-read from Neo4j. The TTL closes the never-refresh window that
    silently dropped engine_d when engine-o booted before engine_d's
    mesh-registrar registration completed; see the cache constants
    above for the full failure-mode write-up. ``refresh=True`` forces
    a re-read regardless of TTL (kept for explicit-refresh code paths;
    no /admin/refresh endpoint built yet).
    """
    global _INSTANCE_RESOLVERS_CACHE, _INSTANCE_RESOLVERS_CACHE_TS
    now = time.monotonic()
    if (
        _INSTANCE_RESOLVERS_CACHE is not None
        and not refresh
        and (now - _INSTANCE_RESOLVERS_CACHE_TS) < _INSTANCE_RESOLVERS_TTL_S
    ):
        return (MeshResult.answered(_INSTANCE_RESOLVERS_CACHE)
                if _INSTANCE_RESOLVERS_CACHE else MeshResult.empty())
    if not _NEO4J_DRIVER:
        return MeshResult.unreachable(
            "instance-resolver discovery: no Neo4j driver is configured"
        )
    # **NO `try` HERE, AND THAT IS A REAL ASYMMETRY WITH THE TWIN**, whose docstring says "a reader
    # who learns one of these knows the other". `_discover_enumerate_providers` SWALLOWS a query
    # failure; this one lets it propagate. Both are defensible and they are not the same, so the
    # shared sentence was doing work it had not earned. Left propagating — an exception a caller
    # can see beats a swallowed one — and NAMED rather than quietly aligned, because making them
    # identical is a behaviour change for whoever depends on this raising.
    with _NEO4J_DRIVER.session() as session:
        rows = session.run(_INSTANCE_RESOLVERS_CYPHER).data()
    discovered = []
    for r in rows:
        if not r.get("endpoint_url"):
            continue
        # timeout_s comes through as either a Cypher number, a stringified
        # float (the sensor pipes everything through as strings), or None.
        raw_timeout = r.get("timeout_s")
        try:
            timeout_s = float(raw_timeout) if raw_timeout not in (None, "") else None
        except (TypeError, ValueError):
            timeout_s = None
        discovered.append({
            "endpoint_url": r["endpoint_url"],
            "provider": r.get("provider") or "unknown",
            "timeout_s": timeout_s,
            "domains": r.get("domains") or [],
            # The identifier namespaces this provider claims (ruled 2026-10-12). Read through
            # the decoder, never `list(...)`: a string here would split into one-letter prefixes.
            "id_namespaces": _ir_declared_namespaces(r.get("id_namespaces")),
        })
    _INSTANCE_RESOLVERS_CACHE = discovered
    _INSTANCE_RESOLVERS_CACHE_TS = now

    # UNSCOPED PROVIDERS ARE NAMED, NOT SILENTLY TOLERATED. RULED 2026-09-11.
    #
    # Domain scoping treats a provider declaring NO domains as unscoped rather than
    # excluded — absence of a declaration is not evidence of a boundary, and defaulting the
    # other way would silently mute a provider that simply never declared. But it is
    # evidence of an UNDECLARED PROVIDER, and that is a third state rather than a tidy
    # binary: declared-and-matching, declared-and-not, and never-declared.
    #
    # So the registry names them at discovery, so the list can be driven to zero and the
    # NEXT provider registered without domains is a review question rather than a silent
    # default. An unscoped provider can still override a same-domain answer, which is the
    # defect this whole arc is about — it is simply not fixable by guessing its domain.
    _unscoped = sorted(d["provider"] for d in discovered if not d.get("domains"))
    if _unscoped:
        print(
            f"[Engine O] UNSCOPED instance providers ({len(_unscoped)}), exempt from domain "
            f"scoping until they declare `domains` at registration: {', '.join(_unscoped)}"
        )
    print(
        f"Discovered {len(_INSTANCE_RESOLVERS_CACHE)} mesh:resolveInstance "
        f"providers (TTL={_INSTANCE_RESOLVERS_TTL_S}s): "
        f"{[(r['provider'], r['endpoint_url'], r['timeout_s']) for r in _INSTANCE_RESOLVERS_CACHE]}"
    )
    return (MeshResult.answered(_INSTANCE_RESOLVERS_CACHE)
            if _INSTANCE_RESOLVERS_CACHE else MeshResult.empty())


async def _call_resolver(
    resolver: dict, identifier: str, query: str, *,
    user_email: str = "", entitled_domains: list | tuple = (),
) -> _ResolverOutcome:
    """Call one mesh:resolveInstance provider with the provider's own
    declared timeout budget (falling back to the router floor).

    Returns a ``_ResolverOutcome`` whose ``status`` distinguishes
    ``ok`` from ``timeout`` from ``error`` — the fold that hid the
    2s-strangle bug. Candidates are always returned (possibly empty);
    the caller decides whether the empty list represents abstention
    or a kill upstream.

    THE CALLER TRAVELS WITH THE TERM (2026-10-10). A provider whose instances carry an origin
    (engine-o's SUSTAINMENT store holds drop-derived notices) cannot gate what it returns on a
    caller it was never told. Both fields go on EVERY call, empty when the asker named nobody,
    so a provider reads "no caller" as an explicit empty value, never as a field it was not
    sent. The names match `/notice_parts` (`user_email`, `entitled_domains`). The gate is the
    provider's, not this router's.
    """
    import time
    provider = resolver.get("provider") or ""
    endpoint_url = resolver.get("endpoint_url", "")
    # Provider-declared budget wins. Router floor only applies when the
    # provider hasn't told us its SLO.
    budget_s = resolver.get("timeout_s") or _INSTANCE_RESOLVER_FANOUT_TIMEOUT_S
    started = time.monotonic()

    def _outcome(status: str, candidates: list | None = None,
                 truncated: bool = False) -> _ResolverOutcome:
        return _ResolverOutcome(
            status=status, candidates=candidates or [], provider=provider,
            endpoint_url=endpoint_url, elapsed_s=time.monotonic() - started,
            truncated=truncated,
        )

    # THE PERSON TRAVELS AS THEMSELVES (ruled 2026-11-19, Q2). An expired token makes NO call:
    # the session is reported expired, never answered as an anonymous caller would be.
    relay_mode, _ = _relay_authorization()
    if relay_mode == "expired":
        return _outcome("session_expired")

    if provider in (_SELF_RESOLVE_PROVIDER, _FAULT_CODE_PROVIDER):
        # ENGINE O ANSWERS ITS OWN PROVIDERS IN-PROCESS: the handler binds from the SAME request's
        # verified caller, so no bearer is needed and none leaves the process. Each handler is
        # CALLED BY NAME (not looked up from a table) so the caller censuses can follow it.
        try:
            if provider == _FAULT_CODE_PROVIDER:
                result = await resolve_fault_code(ResolveInstanceRequest(
                    identifier=identifier, query=query, user_email=user_email,
                    entitled_domains=tuple(entitled_domains or ()),
                ))
            else:
                result = await resolve_instance(ResolveInstanceRequest(
                    identifier=identifier, query=query, user_email=user_email,
                    entitled_domains=tuple(entitled_domains or ()),
                ))
        except HTTPException as exc:
            # AN OUTAGE IS NOT A PROVIDER'S MISS. A 5xx here is engine O's own store or PDP
            # failing; folding it into "error" would resolve from the other providers and serve
            # an answer missing this one's rows as though it were whole. It escapes the fan-out
            # (gather does not return exceptions) and the route answers it as the outage it is.
            if exc.status_code >= 500:
                raise
            print(f"mesh:resolveInstance provider {provider!r} (in-process) REFUSED on "
                  f"identifier sha8={sha8(identifier)}: HTTP {exc.status_code}")
            return _outcome("session_expired" if exc.status_code == 401 else "error")
        except Exception as exc:  # noqa: BLE001 -- no exception escapes the fan-out
            print(f"mesh:resolveInstance provider {provider!r} (in-process) ERRORED on "
                  f"identifier sha8={sha8(identifier)}: {type(exc).__name__}")
            return _outcome("error")
        if isinstance(result, JSONResponse):  # the handler's own refusal (expired session)
            return _outcome("session_expired" if result.status_code == 401 else "error")
        return _outcome("ok", _parse_resolver_candidates(
            (result or {}).get("candidates"), provider),
            truncated=(result or {}).get("truncated") is True)

    try:
        async with httpx.AsyncClient(timeout=budget_s) as client:
            resp = await client.post(
                endpoint_url,
                json={"identifier": identifier, "query": query,
                      "user_email": user_email or "",
                      "entitled_domains": list(entitled_domains or [])},
                headers=_relay_authorization()[1],
            )
            if relay_mode == "relay" and resp.status_code in (401, 403):
                # The provider refused the person's own token, never an error to be folded and
                # never an answer from the other providers. Expired when it says so (401, or a
                # 403 naming ExpiredSignatureError); any other refusal is `caller_refused`.
                # Nothing of resp.text is printed or kept.
                return _outcome(_relayed_refusal_reason(resp.status_code, resp.text))
            resp.raise_for_status()
            data = resp.json() or {}
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        elapsed = time.monotonic() - started
        print(
            f"mesh:resolveInstance provider {provider!r} ({endpoint_url}) "
            f"EXCEEDED its budget of {budget_s}s on identifier "
            f"sha8={sha8(identifier)}: {type(exc).__name__} after {elapsed:.2f}s"
        )
        return _outcome("timeout")
    except Exception as exc:  # noqa: BLE001 — non-timeout failures stay distinct from kept-empty
        # A call carrying a bearer prints the exception TYPE only: no hash of a text that could
        # name the token.
        detail = type(exc).__name__ if relay_mode == "relay" else failure(exc)
        print(
            f"mesh:resolveInstance provider {provider!r} ({endpoint_url}) "
            f"ERRORED on identifier sha8={sha8(identifier)}: {detail}"
        )
        return _outcome("error")
    return _outcome("ok", _parse_resolver_candidates(data.get("candidates"), provider),
                    truncated=data.get("truncated") is True)


async def _call_or_reuse_resolver(
    resolver: dict, identifier: str, query: str, *,
    user_email: str = "", entitled_domains: list | tuple = (),
) -> _ResolverOutcome:
    """`_call_resolver`, or its reply to the same asker's same question and name from a few seconds
    ago when `IAGENT_ROUTING_LOOKUP_REUSE_S` is set (off when unset).

    ONLY AN ANSWER IS KEPT: an `ok` outcome, empty or not. A timeout, an error and a refused token
    are asked again. The whole outcome is copied in and out, so nothing a caller edits reaches the
    next one. Each caller still scopes, narrows and decides for itself."""
    keep_s = _short_reuse.seconds("IAGENT_ROUTING_LOOKUP_REUSE_S", _short_reuse.LOOKUP_REUSE_MAX_S)
    asker = _asker_key(user_email, entitled_domains, query) if keep_s else None
    key = (resolver.get("provider") or "", resolver.get("endpoint_url", ""), identifier, asker)
    if asker is not None and (kept := _LOOKUP_REPLIES.get(key)) is not None:
        print(f"mesh:resolveInstance provider {key[0]!r}: reply reused for identifier "
              f"sha8={sha8(identifier)}")
        reused = copy.deepcopy(kept)
        reused.elapsed_s = 0.0
        return reused
    outcome = await _call_resolver(resolver, identifier, query,
                                   user_email=user_email, entitled_domains=entitled_domains)
    if asker is not None and outcome.status == "ok":
        _LOOKUP_REPLIES.put(key, copy.deepcopy(outcome), keep_s)
    return outcome


def _parse_resolver_candidates(raw, provider: str) -> list:
    """A provider's `candidates` list as `_IRCandidate`s, skipping malformed rows. ONE parser for
    the HTTP answer and the in-process answer."""
    out: list[_IRCandidate] = []
    for c in raw or []:
        try:
            out.append(
                _IRCandidate(
                    instance_id=str(c.get("instance_id") or ""),
                    class_uri=str(c.get("class_uri") or ""),
                    label=str(c.get("label") or ""),
                    score=float(c.get("score") or 0.0),
                    provider=provider,
                    matched_on=str(c.get("matched_on") or ""),
                )
            )
        except Exception:  # noqa: BLE001 — skip malformed candidate
            continue
    return out


_PERSON_TOKEN_REFUSALS = ("session_expired", "caller_refused")


def _relayed_refusal_reason(status: int, text: str) -> str:
    """Why a provider refused the person's relayed token (status is 401 or 403).

    The SDK has no structured code: REQUIRE answers 403 with the TEXT
    ``transport auth failed: invalid: <ExceptionName>``, so expiry is read from the exception
    name. The structured code belongs to a later SDK release; a seal (G11) turns red if the SDK's
    wording moves. Leeway agrees with `_caller_session_expired`: the SDK's jwt.decode has none.
    """
    if status == 401 or "ExpiredSignatureError" in (text or ""):
        return "session_expired"
    return "caller_refused"
# A provider refusing the person's own relayed token. Both halt the fan-out and both are terminal
# in engine A (which holds the same tuple; a seal keeps them equal).
_PERSON_TOKEN_REFUSAL_DETAIL = {
    "session_expired": "the person's session has expired; sign in again",
    "caller_refused": "a provider refused the person's token; sign in again",
}


def _session_expired_resolution(provenance: dict, mode):
    """The /resolve answer for a refused person token: UNKNOWN with the reason, never the LLM's
    class guess (which would be an answer given to nobody in particular)."""
    reason = provenance.get("instance_match")
    return SemanticResolutionResponse(
        resolved_uri="UNKNOWN", confidence_score=0.0,
        reasoning=_PERSON_TOKEN_REFUSAL_DETAIL.get(
            reason, _PERSON_TOKEN_REFUSAL_DETAIL["session_expired"]),
        provenance=provenance, mode=mode,
    )


def _person_token_refusal_provenance(reason: str = "session_expired") -> dict:
    return {
        "instance_resolved": False,
        "instance_match": reason,
        "instance_n": 0,
        "instance_detail": _PERSON_TOKEN_REFUSAL_DETAIL[reason],
    }


def _session_expired_provenance() -> dict:
    return _person_token_refusal_provenance("session_expired")


async def _resolve_instance(
    identifier: str, query: str, asked_domains: list | None = None, *,
    user_email: str = "", entitled_domains: list | None = None,
) -> tuple[str | None, dict]:
    """Run the instance-resolution pre-step.

    ``asked_domains`` RANKS (demotes out-of-domain hits); ``entitled_domains`` is the caller's
    grant and is only forwarded, with ``user_email``, to every provider. They are separate
    parameters because a routing domain is not an entitlement.

    Returns ``(subject_uri or None, provenance)``. ``None`` means
    abstain → the caller keeps the LLM's class guess. Provenance
    distinguishes ``empty`` (every provider returned ok with zero
    candidates — registry genuinely doesn't know) from ``timeout``
    (one or more providers ran out of budget — the failure mode that
    used to hide as ``empty`` until the 2s strangle bug was caught).
    """
    if _relay_authorization()[0] == "expired":
        # RULED 2026-11-19 (Q2): an expired token is reported as an expired session. NO provider
        # is called (engine O's own included) and nothing is answered as an anonymous caller.
        return None, _session_expired_provenance()
    discovery = _discover_instance_resolvers()
    if discovery.outcome in ("failed", "unreachable"):
        # THE REGISTRY COULD NOT BE READ. This function's docstring is proud of separating `empty`
        # from `timeout` one level down — "the failure mode that used to hide as empty". Discovery
        # had no way to make that same distinction until now, and reported `no_providers`.
        return None, {
            "instance_resolved": False,
            "instance_match": "registry_unavailable",
            "instance_n": 0,
            "instance_detail": f"the resolver registry could not be read: {read_reason(discovery)}",
        }
    resolvers = list(discovery.rows)
    if not resolvers:
        return None, {
            "instance_resolved": False,
            "instance_match": "no_providers",
            "instance_n": 0,
        }
    # NORMALIZE AT THE FAN-OUT, NOT AT SCORING (2026-08-20). The specificity gate scores
    # candidates and was correct; it was STARVED. A qualified identifier (`publog.p_cage`)
    # was sent to the providers verbatim, they matched nothing on the literal string, and
    # the gate then rejected an empty set — reported as `not_specific`, which read as "the
    # token is not a name" when the truth was "nobody was asked a question they could
    # answer". Measured: n=0, rejected_n=0.
    #
    # So the qualifier is stripped BEFORE the phone book is asked. The ORIGINAL identifier
    # still goes to `decide`, because specificity must be judged on what the user said —
    # stripping for the lookup must not also loosen the check.
    _name, _quals = _ir_split_identifier(identifier)
    _lookup_terms = [identifier]
    if _name and _name != identifier.strip().lower():
        # R-004 AT THE PLACE THE TERM IS MADE: a bare digit is not an identifier, and this is
        # the line that MANUFACTURES one. `_ir_split_identifier("lot 4")` returns name `4`,
        # quals `[lot]`, so the fan-out asked every provider about `'4'` — a term the user
        # never said.
        #
        # MEASURED 2026-09-18, and it is the first of the three defects behind the lot 4
        # regression. Engine-o's sustainment resolver answered `'4'` with TWENTY
        # `pcn#Component` part numbers at 0.9 — FK1220014, FNA000074, FNC500134 — every one of
        # them merely CONTAINING a 4. That made a second claimant naming a second class, and
        # `ambiguous_in_domain` fired correctly on a question with one exact match. The lot
        # slot never bound, and the ask offered Lot 1-9 while rejecting the lot it offered.
        #
        # The qualified form still goes: `'lot 4'` resolves `cost#ProductionLot` exactly. What
        # is withheld is the unqualified numeric, which cannot be a name in any vocabulary and
        # can only ever match by accident. This does not fix the provider that scores a digit
        # at 0.9 (eo's) nor the missing domain scope (below) — all three were ruled, because
        # fixing one leaves the shape for the next provider that scores a digit.
        if _name.isdigit():
            print(
                f"mesh:resolveInstance: withholding bare numeric sub-term sha8={sha8(_name)} from "
                f"identifier sha8={sha8(identifier)} (R-004) — the qualified form is still asked",
                flush=True,
            )
        else:
            _lookup_terms.append(_name)

    _entitled = list(entitled_domains or [])
    tasks = [_call_or_reuse_resolver(r, term, query,
                                     user_email=user_email, entitled_domains=_entitled)
             for r in resolvers for term in _lookup_terms]
    outcomes: list[_ResolverOutcome] = await asyncio.gather(
        *tasks, return_exceptions=False
    )
    if any(o.status in _PERSON_TOKEN_REFUSALS for o in outcomes):
        # A provider refused the person's own token. Do NOT resolve from the others' answers.
        # session_expired wins when both reasons are present.
        _reason = ("session_expired" if any(o.status == "session_expired" for o in outcomes)
                   else "caller_refused")
        return None, _person_token_refusal_provenance(_reason)

    # AN OUT-OF-DOMAIN HIT IS A CANDIDATE, NOT AN AUTHORITY. RULED 2026-09-11.
    #
    # Measured by invincible-agent-81 across all 33 cost instances against all 28 finance
    # instances, AFTER the bare-digit fix closed the numeric collisions:
    #
    #     'Notional Program Meridian'  -> cost 'Notional Production Program Vermilion'  0.533
    #     'Program Support'            -> cost 'Notional Production Program Vermilion'  0.500
    #     'Program Management'         -> cost 'Notional Production Program Vermilion'  0.500
    #
    # NO DIGITS. Neither scorer is wrong — each is confident about its own vocabulary and
    # "program" is genuinely a word in both. NOTHING INSIDE A SINGLE ENGINE'S SCORING CAN
    # RESOLVE THIS, which is why it is fixed here and not there: the only thing separating
    # the two readings is which domain the question was asked in.
    #
    # Tightening either engine's overlap tier until the cross-domain hit falls below the
    # floor would make that engine worse at its OWN job — when the question IS a cost
    # question, "the notional program" is the right answer — and would solve a cross-domain
    # problem at a layer where the next engine has to rediscover it.
    #
    # SCOPE BY THE ASKED DOMAIN, NOT BY SCORE. The original failure was not that a provider
    # answered; it was that a CROSS-DOMAIN hit overrode a SAME-DOMAIN 0.92. A score rule
    # fixes neither case: 0.533 still beats nothing, because the other engine had no
    # competing claim on that name and never will.
    _asked = {d for d in (asked_domains or []) if d}
    _provider_domains = {r.get("provider"): set(r.get("domains") or [])
                         for r in resolvers}
    candidates: list[_IRCandidate] = []
    demoted: list[dict] = []
    #: the demoted providers' own claims, kept ONLY to tell "nobody knows this name" from
    #: "it is known outside the asked domains". Never resolves the question.
    demoted_candidates: list[_IRCandidate] = []
    #: RULED 2026-12-03: a provider that cut its list short makes a one-word match not unique.
    #: Kept apart by standing: an in-domain cut bears on the decision, a demoted one only on the
    #: shadow decision, so a demoted provider's cut never weakens an in-domain unique word.
    _list_cut = False
    _shadow_list_cut = False
    for o in outcomes:
        owns = _provider_domains.get(o.provider) or set()
        # Empty `_asked` = the caller named no domain, so there is nothing to scope
        # against and every provider keeps its standing. A provider declaring no domains
        # is likewise unscoped rather than silently excluded — absence of a declaration
        # is not evidence of a boundary.
        if _asked and owns and not (owns & _asked):
            demoted.append({"provider": o.provider, "provider_domains": sorted(owns),
                            "n_candidates": len(o.candidates)})
            demoted_candidates.extend(o.candidates)
            _shadow_list_cut = _shadow_list_cut or _outcome_truncated(o)
            continue
        candidates.extend(o.candidates)
        _list_cut = _list_cut or _outcome_truncated(o)

    # SAY WHICH NAMES MATCHED, not just how many. RULED 2026-10-12 after HAZ-1004: this line
    # said `candidates=3` and nothing else, so "which component did engine-o match?" could only
    # be answered by re-asking the provider by hand. Bounded, because a bare fragment once drew
    # twenty part numbers.
    _matched = [(c.provider, c.label, round(float(c.score), 3)) for c in candidates]

    # ONE IDENTIFIER NAMESPACE, ONE CLAIMANT. RULED 2026-10-12 -- the measurement and the rule
    # are in instance_resolution.refuse_cross_namespace. Applied AFTER domain scoping and BEFORE
    # the claimant set is taken, because the defect is a second claimant: two part numbers
    # matched 'HAZ-1004' on a difflib ratio and made `ambiguous_in_domain` refuse a hazard
    # Engine S resolves exactly. The namespaces come from the providers' own registrations; a
    # provider that declared none claims nothing and loses nothing.
    candidates, _ns_refused, _ns_claimed = _ir_refuse_cross_namespace(
        candidates, terms=_lookup_terms, resolvers=resolvers)
    _ns_contested = sorted(p for p, o in _ns_claimed.items() if len(o) > 1)
    if _ns_contested:
        # The ruling is ONE engine per namespace. Two declarers is a registration defect; both
        # are kept as owners rather than one chosen by registry order, and the conflict is named.
        print(f"mesh:resolveInstance: CONTESTED id namespace(s) {_ns_contested}: "
              f"{ {p: sorted(_ns_claimed[p]) for p in _ns_contested} }", flush=True)

    # RULED 2026-10-15 (Chris): ONE `rdfs:subClassOf` CHAIN -> THE MOST SPECIFIC CLASS WINS.
    # PN-8802 is safety#SafetyCriticalItem (engine_safety_sustainment) and pcn#Component
    # (engine_o_sustainment); the first is a subclass of the second, so it is one part seen
    # twice, not two readings. The chain is read from the ontology (same reach as
    # `/find_compatible_verbs`) ONLY when more than one class is present. A graph failure leaves
    # `_chains` empty: nothing narrows and today's `ambiguous_in_domain` stands, with the
    # axis status on it saying the read was unavailable.
    _classes = sorted({c.class_uri for c in candidates if c.class_uri})
    _chains, _axis_status, _axis = {}, "not_needed", None
    if len(_classes) > 1:
        _chains, _axis_status = await _read_class_chains(_classes, caller=user_email)
        candidates, _axis = _ir_narrow_to_most_specific(candidates, _chains, identifier)

    # TWO IN-DOMAIN CLAIMS ON ONE NOUN IS AN ASK, NOT A PICK. RULED 2026-09-11.
    #
    # The scoping above removes the CROSS-domain override. It cannot help when both
    # claimants are legitimately in the asked domain — and then neither provider is wrong,
    # so choosing by score is choosing by an accident of each engine's tokeniser. The
    # architect's shape: *"Notional Program Meridian: the finance program or the cost
    # program?"* — the question goes back to the person who asked it.
    #
    # Abstaining here rather than emitting a card: the ENGINE's job is to refuse to guess
    # and to hand back what the competing readings ARE. Rendering the choice is cortex's.
    # An abstention carrying the options is actionable; a silent winner is not.
    # NO SCORE THRESHOLD HERE, AND THAT IS THE RULING RATHER THAN AN OVERSIGHT.
    # A first cut gated this on `_INSTANCE_RESOLVE_MIN_SCORE` (0.7) and the ask could then
    # never fire on the case that produced it: 81 measured finance at 0.9 against cost at
    # 0.533, so the cost claim sat below the gate and the ask was written for a situation
    # that cannot occur. That is the same defect as a walk sheet specifying a refusal the
    # wire never sends.
    #
    # THE REASON THERE IS NO THRESHOLD: cross-engine scores are NOT COMPARABLE. 0.9 from
    # finance and 0.533 from cost were computed by different scorers over different
    # vocabularies; the gap between them measures tokeniser behaviour, not relative
    # confidence. Picking the larger number is picking by an accident of implementation.
    # A provider RETURNING a candidate at all is its own assertion that the name means
    # something in its vocabulary, and that is the only comparable signal available.
    _claimants = {c.provider for c in candidates}
    _subjects = {c.class_uri for c in candidates if c.class_uri}
    _above = candidates
    # SAY WHAT THE AMBIGUITY IS MADE OF, at the moment it is decided.
    #
    # This branch refuses and hands the competing readings to the CALLER, which the comment
    # above rightly calls the point — and it logged nothing, so an operator seeing
    # `ambiguous_in_domain` on the wire could not tell WHO claimed the name. Diagnosing one
    # such refusal on 2026-09-18 cost a day: every provider polled by hand returned a single
    # claimant, the branch fired anyway, and there was no way to see the set the branch saw.
    #
    # A refusal that names its competing readings to the caller and not to its own log is
    # still opaque to the person who has to fix it.
    print(
        f"mesh:resolveInstance fan-out for identifier sha8={sha8(identifier)}: "
        f"terms_sha8={[sha8(t) for t in _lookup_terms]} "
        f"candidates={len(candidates)} claimants={sorted(_claimants)} "
        f"subjects={sorted(_subjects)} asked_domains={sorted(_asked)} "
        f"demoted={[d.get('provider') for d in demoted]} "
        f"matched={_matched[:12]}{f' (+{len(_matched) - 12} more)' if len(_matched) > 12 else ''} "
        f"namespace_refused={[(c.provider, c.label) for c in _ns_refused]} "
        f"namespaces={ {p: sorted(o) for p, o in _ns_claimed.items()} } "
        f"axis={_axis_status}:{(_axis or {}).get('kept_class')}",
        flush=True,
    )
    if len(_claimants) > 1 and len(_subjects) > 1:
        return None, {
            "instance_resolved": False,
            "instance_match": "ambiguous_in_domain",
            "instance_n": len(_above),
            "instance_asked_domains": sorted(_asked),
            "instance_class_axis_status": _axis_status,
            # Named so the caller can FORM the question. A refusal that withholds the
            # competing readings is a dead end wearing a refusal's clothes — the same
            # defect as a slot refusal that will not say what a valid value looks like.
            "instance_ambiguous_options": sorted(
                {(c.provider, c.class_uri, c.label) for c in _above},
                key=lambda t: (t[0], t[1]),
            ),
            # AND THE CANDIDATES THEMSELVES, in the shape `decide()` emits on its asks. MEASURED
            # on 195 (safety sheet Q6): "what failed on this part PN-8801" drew CSI-5001 from saf
            # and notice fuzzies from engine-o, this branch refused, and `/fill_slots` -- which
            # builds its candidates from this field or `instance_id` -- had none, so the slot's
            # referent (pcn#Component, which CSI-5001's chain holds) never got to choose. Still a
            # refusal of the INSTANCE; only a slot's declared class can make it a bind, and a tie
            # inside that class still asks. Unbounded: the referent's candidate may rank last.
            "instance_top_candidates": [
                {"instance_id": c.instance_id, "class_uri": c.class_uri, "label": c.label,
                 "score": c.score, **({"matched_on": c.matched_on} if c.matched_on else {})}
                for c in sorted(_above, key=lambda c: (-float(c.score), c.instance_id))
            ],
            "instance_provider_outcomes": [
                {"provider": o.provider, "status": o.status,
                 "n_candidates": len(o.candidates), "elapsed_s": round(o.elapsed_s, 3),
                 **({"truncated": True} if _outcome_truncated(o) else {})}
                for o in outcomes
            ],
        }

    decision = _ir_decide(
        candidates,
        exact_threshold=_INSTANCE_RESOLVE_EXACT,
        min_score=_INSTANCE_RESOLVE_MIN_SCORE,
        # The identifier reaches the decision table for the first time (2026-08-17).
        # Without it the table could only rank candidates; it could not ask whether the
        # token NAMES any of them, which is what let `cage` win. See the segment
        # specificity gate in instance_resolution.py.
        identifier=identifier,
        class_chains=_chains,
        list_truncated=_list_cut,
    )
    provenance = dict(decision.provenance)
    if _axis is not None:
        provenance.setdefault("instance_class_axis", _axis)
    if demoted:
        # Recorded rather than silent: "nobody knew this name" and "somebody knew it, in
        # another domain" are different answers and the trace must distinguish them.
        provenance["instance_out_of_domain_demoted"] = demoted
        provenance["instance_asked_domains"] = sorted(_asked)
        # KNOWN, BUT NOT HERE (2026-11-16). When nothing in the asked domains resolves the name,
        # ask the SAME decision table whether the demoted claims would have. If they would, the
        # name is known outside the asked domains and the abstention must say so, rather than
        # "no provider recognizes it". The shadow subject is recorded as a fact and never used:
        # the question still does not resolve, because the caller did not ask in that domain.
        if decision.subject_uri is None and demoted_candidates:
            _shadow = _ir_decide(
                demoted_candidates,
                exact_threshold=_INSTANCE_RESOLVE_EXACT,
                min_score=_INSTANCE_RESOLVE_MIN_SCORE,
                identifier=identifier,
                class_chains=None,
                list_truncated=_shadow_list_cut,
            )
            if _shadow.subject_uri is not None:
                _winner = _shadow.provenance.get("instance_provider")
                _where = (_provider_domains.get(_winner) if _winner
                          else set().union(*(set(d["provider_domains"]) for d in demoted
                                             if d["n_candidates"])))
                # RULED 2026-11-16 (Chris): "The answer names the other domain only when the
                # caller is entitled to that domain; otherwise it is a plain 'not found'."
                # `_entitled` is the caller's ACTIVE domains, so it cannot answer that. The
                # caller's FULL entitlement is read from the directory, and ONLY here (the shadow
                # path), so no other resolution pays for it. Only the held domains are named,
                # never the rest of the provider's set. A non-person, an empty answer, or a
                # directory failure is not entitled (fail closed): no flag is set, the gate
                # returns `instance_not_found`, and the answer is byte-identical to a name nobody
                # knows. The trace key below is internal and carries no domain name.
                _held: set[str] = set()
                _unnamed = "not_entitled"
                if not _origin_entitlement.is_person(user_email):
                    _unnamed = "no_person"
                else:
                    try:
                        _held = {str(d).upper() for d in
                                 await asyncio.to_thread(_held_domains_of, user_email)}
                    except Exception:  # noqa: BLE001 -- fail closed; nothing logged names a domain
                        _held = set()
                        _unnamed = "directory_unavailable"
                _named = sorted(set(_where or ()) & _held)
                if _named:
                    provenance["instance_resolves_out_of_domain"] = True
                    provenance["instance_out_of_domain_domains"] = _named
                else:
                    provenance["instance_out_of_domain_unnamed"] = _unnamed

    # Per-provider audit so the trace shows which phone book said what.
    provenance["instance_provider_outcomes"] = [
        {
            "provider": o.provider,
            "status": o.status,
            "n_candidates": len(o.candidates),
            "elapsed_s": round(o.elapsed_s, 3),
            **({"truncated": True} if _outcome_truncated(o) else {}),
        }
        for o in outcomes
    ]

    # If the decision was abstain-via-empty AND any provider actually
    # timed out, promote the provenance marker to ``timeout`` so the
    # router operator can tell "we don't know" from "we didn't ask in
    # time." The architect's note on the 2s-strangle bug: a folded
    # timeout/empty log is exactly the ambiguity you don't want with
    # Engine E's millisecond budget sitting next to DataHub's seconds.
    if decision.subject_uri is None and provenance.get("instance_match") == "empty":
        any_timeout = any(o.status == "timeout" for o in outcomes)
        any_error = any(o.status == "error" for o in outcomes)
        if any_timeout:
            provenance["instance_match"] = "timeout"
        elif any_error:
            provenance["instance_match"] = "error"

    return decision.subject_uri, provenance


# Honest-degradation guard for subject resolution (recall-override). Pure logic
# in a dep-free sibling so it unit-tests without the engine-o import chain;
# flatten-aware import, same shape as registry_views above.
try:
    from recall_guard import recall_override_guard as _recall_override_guard  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.ontology_service.recall_guard import recall_override_guard as _recall_override_guard

# Input-declared grounding (ruled 2026-10-20): when every recalled class is a dead end, ground on the
# class the question's top verb declares as its input. Pure logic in a dep-free sibling.
try:
    from input_declared import input_declared_classes as _input_declared_classes, DEFAULT_MIN_SCORE as _INPUT_DECLARED_DEFAULT  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.ontology_service.input_declared import input_declared_classes as _input_declared_classes, DEFAULT_MIN_SCORE as _INPUT_DECLARED_DEFAULT

# A request shape is never offered as a subject class (fault d, architect 2026-12-31). Pure logic in a
# dep-free sibling; the class set is the ontology's, sealed against mesh_system.ttl by a test.
try:
    from request_shapes import (  # type: ignore[no-redef]
        as_request_shape_record as _as_request_shape_record,
        is_request_shape as _is_request_shape,
        removed_by_this_rule as _removed_by_request_shape_rule,
        request_shapes_only_msg as _request_shapes_only_msg,
        without_request_shapes as _without_request_shapes,
    )
except ImportError:
    from agent_fleet.ontology_service.request_shapes import (
        as_request_shape_record as _as_request_shape_record,
        is_request_shape as _is_request_shape,
        removed_by_this_rule as _removed_by_request_shape_rule,
        request_shapes_only_msg as _request_shapes_only_msg,
        without_request_shapes as _without_request_shapes,
    )

_INPUT_DECLARED_MIN_SCORE = float(os.getenv("INPUT_DECLARED_MIN_SCORE", str(_INPUT_DECLARED_DEFAULT)))


def _with_dropped(trace: dict, n_dropped: int) -> dict:
    # A count only, never a name; no key at all when nothing was dropped.
    if n_dropped:
        trace["not_offered_dropped"] = n_dropped
    return trace


def _local_name(uri: str) -> str:
    return uri.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


#: ENGINE O READING ITS OWN SCHEMA, AS ITSELF (saf's ruling 2, 2026-12-23). The identity is this
#: engine's own registration identity, fixed here and never taken from a request: these reads fill
#: answers every caller shares, so a person's name on them would be decorative. What a caller may
#: SEE is decided where it always was, by the route's own per-class check on what comes back.
_SCHEMA_READER = Initiator(subject="svc:engine-o", kind="service")

#: The reads made through it, and nothing else. A read of instance data can never be added: the
#: adapter refuses any name outside the SDK's service-readable list.
_SCHEMA_READS = ("classes_with_a_verb", "ancestors", "ancestors_batch", "not_offered", "labels_for")


def _schema_graph() -> Neo4jGraph:
    """The one graph that admits `_SCHEMA_READER`. Built over the driver as it is NOW: `lifespan`
    sets the driver after this module loads."""
    return Neo4jGraph(driver=_NEO4J_DRIVER, service_reads=_SCHEMA_READS)


async def _read_class_labels(uris: list[str]) -> dict[str, str]:
    """The label of each class in `uris` that has one. The caller asks only for classes it may show.

    A label is only wording: an outage is said once and answers {}, and the caller uses the local name.
    """
    read = await asyncio.to_thread(_schema_graph().labels_for, _SCHEMA_READER, uris)
    if read.outcome in ("failed", "unreachable"):
        print(f"[Engine O] input-declared label read did not answer ({read.outcome})")
    return {r["uri"]: r["label"] for r in read.rows}


async def _read_unoffered(where: str, effect: str) -> frozenset:
    """The set of not-offered action IRIs. A failed or missing read is empty (and warned once).

    The setting only tidies the model's list, it is not a permission, so a failure offers everything.
    """
    unoffered = (
        await asyncio.to_thread(_not_offered.read_not_offered, _schema_graph(), _SCHEMA_READER)
        if _NEO4J_DRIVER else None
    )
    if unoffered is None:
        logging.getLogger(__name__).warning(
            "%s: the not-offered setting could not be read; %s", where, effect)
        return frozenset()
    return frozenset(unoffered)


async def _input_declared_pool(request, domains) -> tuple[list[dict], dict]:
    """Classes the question's top verb declares as input, or ([], trace). Raises only the 503 of an
    authorizer that cannot answer.

    `domains` is the BOUND grant (the verified caller's, see `_bound`) and `request.user_email` the
    bound subject; the verb recall and the served lookup are scoped by it, by keyword.

    Degrades to today's behaviour on any other failure: it must not fail /resolve.
    """
    # Upper-cased as /search_predicates and /classify_predicate do: the incumbent's domain filter is
    # case-sensitive and the mesh arm's is not, so an un-normalised scope makes the two arms differ.
    entitled = [str(d).upper() for d in domains]
    try:
        # A verb that names a class this caller may not see is not among them: it must not be the top
        # verb, and the trace, the reply and the prompt must not name it.
        rows = await _visible_predicate_search(
            request.query, _ClassView(request.user_email).viewable, route="resolve",
            entitled_domains=entitled, limit=10, user_email=request.user_email)
    except _AuthorizerOutage:
        raise
    except Exception as exc:
        print(f"[Engine O] input-declared verb recall failed ({type(exc).__name__}) - "
              "keeping the recalled pool")
        return [], {"reason": "verb_recall_failed", "error": type(exc).__name__}
    # An action that is not offered must not pick the subject either. Dropped BEFORE ranking, with
    # the search limit unchanged: its scores are relative to the rows it returns.
    n_dropped = 0
    try:
        unoffered = await _read_unoffered("_input_declared_pool", "using every action")
        if unoffered and rows:
            kept = [r for r in rows if r.get("verb_iri") not in unoffered]
            n_dropped = len(rows) - len(kept)
            if not kept:
                return [], {"reason": "only_not_offered_actions"}
            rows = kept
    except Exception as exc:
        print(f"[Engine O] input-declared not-offered read failed ({type(exc).__name__})")
    # include_referents=False IS THIS QUESTION'S FORM, passed explicitly: "can this class be
    # ANSWERED", the post-preemption check's question, not the gate's "may it be offered".
    try:
        served = await _served_class_uris(list(domains), include_referents=False)
    except Exception as exc:
        print(f"[Engine O] input-declared served lookup failed ({type(exc).__name__})")
        return [], {"reason": "served_lookup_failed", "error": type(exc).__name__}
    if not served:
        return [], _with_dropped({"reason": "served_lookup_empty"}, n_dropped)
    classes, trace = _input_declared_classes(rows, served=served, floor=_INPUT_DECLARED_MIN_SCORE)
    trace = _with_dropped(trace, n_dropped)
    # A verb's declared input may be a request shape (a leftover edge on mesh:DatasetAnalysisRequest,
    # rev-c's inference for D-1). It describes what the engine accepts, not what the person asks
    # about, so it is not offered here either (fault d). The three classes under mesh:Request that a
    # working verb of their own takes (AgentTask, InstanceClass, InstanceIdentifier) are not request
    # shapes and are offered as any declared input is (ruled 2026-12-31).
    classes, _shapes = _without_request_shapes(classes)
    if _shapes:
        trace = {**trace, "request_shapes_dropped": len(_shapes)}
    if not classes:
        return [], trace
    # `classes` is what `visible` let through, so only labels this caller may see are asked for.
    labels = await _read_class_labels([c["uri"] for c in classes])
    for c in classes:
        c["label"] = labels.get(c["uri"]) or _local_name(c["uri"])
        c["description"] = f"Declared input of {c['via_verb']}. {c['verb_description']}".strip()
    return classes, trace

try:
    from sustainment_instance_provider import resolve_sustainment_candidates as _resolve_sustainment_candidates, SUSTAINMENT_INSTANCES_QUERY as _SUSTAINMENT_INSTANCES_QUERY  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service.sustainment_instance_provider import resolve_sustainment_candidates as _resolve_sustainment_candidates, SUSTAINMENT_INSTANCES_QUERY as _SUSTAINMENT_INSTANCES_QUERY

try:
    from doc_pages import (  # type: ignore[no-redef]
        DOCPAGE_CLASS as _DOCPAGE_CLASS,
        build_all_pages_query as _build_all_pages_query,
        build_page_for_subject_query as _build_page_query,
        match_pages as _match_doc_pages,
        order_pages as _order_doc_pages,
        rows_to_pages as _doc_rows_to_pages,
    )
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service.doc_pages import (
        DOCPAGE_CLASS as _DOCPAGE_CLASS,
        build_all_pages_query as _build_all_pages_query,
        build_page_for_subject_query as _build_page_query,
        match_pages as _match_doc_pages,
        order_pages as _order_doc_pages,
        rows_to_pages as _doc_rows_to_pages,
    )

try:
    from state_sparql import INSTANCES_GRAPH as _INSTANCES_GRAPH, item_state_statements as _item_state_statements  # type: ignore[no-redef]
    from state_sparql import build_instances_by_property_query as _build_parts_query, sparql_lit as _sparql_lit  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service.state_sparql import INSTANCES_GRAPH as _INSTANCES_GRAPH, item_state_statements as _item_state_statements
    from agent_fleet.ontology_service.state_sparql import build_instances_by_property_query as _build_parts_query, sparql_lit as _sparql_lit

try:
    from write_address import is_domain_name, is_internal_address, value_sha8  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service.write_address import is_domain_name, is_internal_address, value_sha8

try:
    import graph_writes as _graph_writes  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service import graph_writes as _graph_writes


#: EVERY OPTION IN THE POOL MUST BE PRODUCTIVE — menu integrity, applied to grounding.
#:
#: A class nothing serves is not a useful answer to subject resolution. It grounds at high
#: confidence, `/find_compatible_verbs` returns nothing, and the supervisor falls to the
#: generalist — which answers from the catalog wearing the CALLER's persona, and is
#: indistinguishable from a real answer until a human reads the card. Measured across three
#: engines in one week: cost#CostCategory, idp#Job, idp#Pipeline, fin#EarnedValueTechnique.
#:
#: AND IT IS WHY WINNER-INSTABILITY LOOKED LIKE NOISE. The row "show me SPI over time"
#: flipped between PerformanceMeasurementBaseline and EarnedValueTechnique across draws and
#: was recorded as an unstable sampler. One of those winners routes and the other cannot be
#: answered at all, so half its draws were a different KIND of event — and a run scored on
#: class names cannot see the difference, because both produce a class name.
#:
#: DOMAIN-RELATIVE BY CONSTRUCTION, which is the half a global check gets wrong. idp:Dashboard
#: carries nine verbs under DATA_ENGINEERING and none under PORTFOLIO_PLANNING; that is the
#: domain filter working, not a gap. Restricting per the caller's own domains keeps it
#: available to the caller who can use it and absent from the one who cannot.
#:
#: The `*0..5` walk mirrors `/find_compatible_verbs` exactly: a class is served when IT or an
#: ANCESTOR carries a verb, because that is the walk the router will perform next. A filter
#: with a different reach than the consumer it feeds would drop classes that do route.
#:
#: THE STATEMENT IS `CLASSES_WITH_A_VERB_CYPHER` in `utils/mesh_graph.py`, with the declared
#: exemption (groundable on purpose, served by no verb: mesh:ResolvableReferent in
#: mesh_system.ttl) beside it.

#: (domains-key) -> (expiry, frozenset). Verb edges change only at registration, so a short
#: TTL is ample and keeps a per-request graph walk off the hot path.
_SERVED_CACHE: dict = {}
_SERVED_TTL_S = float(os.getenv("SERVED_CLASSES_TTL_S", "120"))


async def _served_class_uris(domains: list, include_referents: bool = False) -> frozenset:
    """Classes carrying a verb in these domains, and the referents only if asked for them.

    THE DEFAULT IS THE STRICT QUESTION, DELIBERATELY, AND FLIPPING IT CHANGED NO BEHAVIOUR.
    Both call sites pass the flag explicitly, so today's answers are identical either way; what
    moved is which question a THIRD caller gets for free. Of the two mistakes available by
    omission, "forgot to include referents" narrows the candidate pool and surfaces as a
    refusal someone reports, while "accidentally included them" widens it and surfaces as the
    generalist answering confidently about a class no verb can answer — the exact failure the
    productive-option gate and the post-preemption check both exist to remove. The recoverable
    mistake is the one that gets to be the default.

    RETURNS AN EMPTY SET ON ANY FAILURE, AND THE CALLER MUST READ THAT AS "DO NOT FILTER".
    That direction is not a detail: an empty served-set applied as a filter would empty the
    candidate pool and take routing down globally, turning a Neo4j hiccup into a total
    outage. Degrading OPEN restores exactly the pre-filter behaviour — a dead end reachable
    again — which is the failure this filter reduces rather than one it creates.

    ``include_referents`` SELECTS BETWEEN TWO DIFFERENT QUESTIONS, and conflating them is a
    live trap rather than a nicety:

      * ``True``  -- *may the resolver OFFER this class?* A declared `mesh:ResolvableReferent`
        is groundable on purpose ("lot 4" is a real thing a caller names), so it belongs in
        the candidate pool. That is the productive-option gate's question.
      * ``False`` -- *can this class be ANSWERED?* A referent is precisely a class that
        grounds and cannot be answered, so it must NOT count as served here. That is the
        post-preemption check's question.

    THE TRAP IS DELAYED, WHICH IS WHY THIS IS PARAMETERISED RATHER THAN LEFT TO THE CALLER.
    Measured 2026-09-04: the referent set is EMPTY in the live graph, so today both questions
    return the same answer for `fin:WBSElement` and one shared predicate would look correct.
    The day someone declares WBSElement a referent -- which the ruling says is the RIGHT thing
    to do -- a shared predicate would silently stop abstaining on it. Doing the correct thing
    would disable the protection, with nothing going red.

    ONE Cypher for both, with the referent UNION switched off by a null root, so the two
    reaches cannot drift the way two copies would.
    """
    key = f"{','.join(sorted(domains or []))}|ref={int(include_referents)}"
    now = time.time()
    hit = _SERVED_CACHE.get(key)
    if hit and hit[0] > now:
        return hit[1]
    if not _NEO4J_DRIVER:
        return frozenset()

    read = await asyncio.to_thread(
        _schema_graph().classes_with_a_verb, _SCHEMA_READER, list(domains or []),
        include_referents=include_referents)
    if read.outcome in ("failed", "unreachable"):
        print(f"[Engine O] productive-option gate: served-class lookup did not answer "
              f"({read.outcome}) — NOT filtering this request")
        return frozenset()
    # `empty` is an answer (no class is served in these domains) and is cached like any other.
    served = frozenset(str(r["uri"]) for r in read.rows if r.get("uri"))
    _SERVED_CACHE[key] = (now + _SERVED_TTL_S, served)
    return served


async def _served_class_uris_for_explain(domains: list) -> frozenset:
    """The offer question for an EXPLAIN-WORDED question: today's served classes and every class the
    universal verb serves (architect, 2026-12-31; `CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER`).

    CALLED ONLY AFTER `_served_class_uris(..., include_referents=True)` ANSWERED, AND UNIONED WITH
    THAT ANSWER, so it can widen the served set and never narrow it. A lookup that does not answer
    gives the empty set, which the union reads as "explain counts for nothing here": today's set
    stands. Not widening is the recoverable direction, as the strict default above argues.
    """
    key = f"{','.join(sorted(domains or []))}|ref=1|explain=1"
    now = time.time()
    hit = _SERVED_CACHE.get(key)
    if hit and hit[0] > now:
        return hit[1]
    if not _NEO4J_DRIVER:
        return frozenset()

    read = await asyncio.to_thread(
        _schema_graph().classes_with_a_verb_for_explain, _SCHEMA_READER, list(domains or []))
    if read.outcome in ("failed", "unreachable"):
        print(f"[Engine O] productive-option gate: the explain lookup did not answer "
              f"({read.outcome}) — today's served set stands")
        return frozenset()
    served = frozenset(str(r["uri"]) for r in read.rows if r.get("uri"))
    _SERVED_CACHE[key] = (now + _SERVED_TTL_S, served)
    return served


#: The reach of the class-chain read, the same `*0..5` as the served-class walk and
#: `/find_compatible_verbs`. A different reach would let a slot admit a subclass the router then
#: cannot route.
_CLASS_CHAIN_HOPS = 5


class _AuthorizerOutage(HTTPException):
    """The authorizer could not say whether a class may be seen. A step that carries on after a graph
    failure must let this one through: an outage is not a withholding."""


class _ClassView:
    """Which classes one caller may see. Make one per request: each distinct class is asked once for as
    long as it is kept.

    A blank caller is asked as `""`, which holds no grant. An authorizer that cannot answer raises
    `_can_view_class`'s 503, as an `_AuthorizerOutage`.
    """

    def __init__(self, caller: str):
        self._caller = caller or ""
        self._answers: dict[str, bool] = {}

    async def viewable(self, uris) -> set[str]:
        wanted = {str(u) for u in uris if u}
        if not ENABLE_AGENTIC_AUTH:
            return wanted
        new = sorted(wanted - self._answers.keys())
        try:
            seen = await asyncio.gather(
                *(asyncio.to_thread(_can_view_class, self._caller, u) for u in new))
        except HTTPException as exc:
            raise _AuthorizerOutage(status_code=503, detail=_AUTHORIZER_UNAVAILABLE) from exc
        self._answers.update(zip(new, seen))
        return {u for u in wanted if self._answers[u]}


async def _viewable_ancestors(caller: str, uris) -> set[str]:
    """The classes in `uris` that `caller` may see. A compartmented ancestor of a visible class is
    still compartmented: it reaches neither a reply nor a prompt (saf's ruling 1, 2026-12-23)."""
    return await _ClassView(caller).viewable(uris)


def _named_classes(rows: list[dict]) -> list:
    """The classes that the verb registrations in `rows` name: what each works on and what it returns."""
    return [r.get(k) for r in rows for k in ("input_uri", "output_uri")]


def _is_offerable(row: dict, viewable: set[str]) -> bool:
    """A registration is offered only when its input and its output class are both viewable. One that
    names no input class cannot be checked and is not offered (saf, 2026-12-25). One that names no
    output class stays. With `ENABLE_AGENTIC_AUTH` off nothing is checked and every one stays."""
    if ENABLE_AGENTIC_AUTH and not row.get("input_uri"):
        return False
    return all(not u or str(u) in viewable for u in _named_classes([row]))


def _offerable(rows: list[dict], viewable: set[str], *, route: str) -> list[dict]:
    """The verb registrations in `rows` whose classes are all in `viewable` (saf, 2026-12-24).

    A verb's text, its `input_uri` and its `output_uri` name classes, so a verb on or returning a
    compartmented class is not offered. The whole registration leaves, not the field. The cut is per
    registration: a verb also registered on visible classes stays, on those. The reply does not say
    that anything was withheld. It reads as a verb nobody registered.
    """
    kept = [r for r in rows if _is_offerable(r, viewable)]
    if len(kept) < len(rows):
        logging.getLogger(__name__).info(
            "%s: %d registration(s) not offered, class withheld", route, len(rows) - len(kept))
    return kept


async def _visible_predicate_search(
    query: str, view, *, route: str, entitled_domains: list[str], limit: int, user_email: str = "",
    verb_iris: list[str] | None = None,
) -> list[dict]:
    """`predicate_hybrid_search`, among the registrations whose classes `view` lets this caller see
    (saf, 2026-12-25). With `ENABLE_AGENTIC_AUTH` off it is that search and nothing else.

    LIST FIRST, SEARCH ONCE. The scores are relative to the rows that were ranked, and a row ranked
    past the limit is one of them. So the withheld registrations are found by a listing and named to
    the one search, which leaves them out of what it ranks. Do not search first and cut after.

    A renderer is never a verb to offer, but it is ranked like one, so its classes are asked too. One
    on visible classes stays among the ranked rows: the floors that read the scores were measured so.

    The last check is the second line, for a registration that the listing did not hold: one past its
    limit, or a new one.
    """
    if not ENABLE_AGENTIC_AUTH:
        return await predicate_hybrid_search(
            query=query, entitled_domains=entitled_domains, limit=limit, user_email=user_email,
            verb_iris=verb_iris)
    if ONTOLOGY_CLASS_POOL_VIA_MESH and not verb_iris and _WEAVIATE_CLIENT:
        # Before the listing, so that whether a row is withheld decides neither who may ask nor what is read.
        _require_a_person_for_the_mesh_arm(user_email)
    # One embedding for both reads: a gateway that fails in between must not leave a short listing.
    vector = await asyncio.to_thread(_question_vector, query)
    listed = await asyncio.to_thread(
        _predicate_registrations_sync, query, entitled_domains, verb_iris, vector, True)
    seen = await view(_named_classes(listed))
    withheld = [r["id"] for r in listed if not _is_offerable(r, seen)]
    if withheld:
        logging.getLogger(__name__).info(
            "%s: %d registration(s) left out of the search, class withheld", route, len(withheld))
    rows = await predicate_hybrid_search(
        query=query, entitled_domains=entitled_domains, limit=limit, user_email=user_email,
        verb_iris=verb_iris, without=withheld, vector=vector)
    # `id` is the store's own, and no reply has carried one.
    return [{k: v for k, v in r.items() if k != "id"}
            for r in _offerable(rows, await view(_named_classes(rows)), route=route)]


async def _attach_class_chains(candidates: list, *, caller: str) -> list:
    """Return copies of `candidates` carrying `class_chain` (own class, then the ancestors
    `caller` may see).

    Ruling 3: a slot accepts a subclass of its referent, and `slot_disposition` is pure, so the
    hierarchy rides on the candidate. ONE query per response, not per candidate. A graph failure
    never raises and nothing is invented: that, or a class with no node, leaves the candidate
    without `class_chain`, and the consumer falls back to exact match. An authorizer outage is a 503.
    """
    out = [dict(c) if isinstance(c, dict) else c for c in candidates]
    uris = sorted({str(c.get("class_uri")) for c in out if isinstance(c, dict) and c.get("class_uri")})
    if not uris or not _NEO4J_DRIVER:
        return out
    chains, _status = await _read_class_chains(uris, caller=caller)
    for c in out:
        if not isinstance(c, dict) or not c.get("class_uri"):
            continue
        chain = chains.get(str(c["class_uri"]))
        if chain:
            c["class_chain"] = list(chain)
    return out


async def _read_class_chains(uris, *, caller: str) -> tuple[dict[str, list[str]], str]:
    """One batched `ancestors_batch` read: class -> [itself, then the ancestors `caller` may see].

    Returns `(chains, "read")`, or `({}, "unavailable")` when there is no driver or the store
    does not answer (one line saying why). A graph failure NEVER RAISES; an authorizer outage
    is a 503. A class with no node is simply absent from `chains`; nothing is invented.

    `caller` has no default, so a new site cannot forget it. The class itself always stays: the
    candidate already names it, and whether it may be shown is decided where it is chosen.
    """
    uris = sorted({str(u) for u in uris if u})
    if not uris or not _NEO4J_DRIVER:
        return {}, "unavailable"
    read = await asyncio.to_thread(
        _schema_graph().ancestors_batch, _SCHEMA_READER, uris, max_hops=_CLASS_CHAIN_HOPS)
    if read.outcome in ("failed", "unreachable"):
        print(f"[Engine O] class-chain lookup did not answer ({read.outcome}) — "
              f"candidates go out without class_chain")
        return {}, "unavailable"
    raw = {r["iri"]: list(r["chain"]) for r in read.rows}
    viewable = await _viewable_ancestors(
        caller, (u for own, chain in raw.items() for u in chain if u != own))
    chains: dict[str, list[str]] = {}
    for own, chain in raw.items():
        if chain:
            chains[own] = [own] + [u for u in chain if u != own and u in viewable]
    return chains, "read"


def _unadmitted_pool_msg(candidates: list[dict]) -> str:
    """An abstention for a recall whose every class is a dead end for this caller.

    Same voice as _unserved_subject_msg: say what WAS found, then what cannot be done
    about it. Used when the admission rule empties the pool (Step 1.56), where the
    recall was not empty, so "No ontology classes found" would be a wrong account.
    """
    names = []
    for c in candidates[:3]:
        uri = str(c.get("uri") or "")
        names.append(str(c.get("label") or "") or uri.rsplit("#", 1)[-1].rsplit("/", 1)[-1] or uri)
    return (
        f"I found what your question is about — {', '.join(names)} — but nothing in "
        f"your current scope answers questions about {'it' if len(names) == 1 else 'any of them'}. "
        f"Name what you want to know, or ask about the larger thing it belongs to."
    )


def _unserved_subject_msg(identifier: str, resolved_uri: str) -> str:
    """An abstention that KEEPS the resolution it just made.

    The instance lookup succeeded — saying so is strictly more useful than a bare refusal,
    and it is the difference between "I don't know what you mean" and "I know what you mean
    and cannot answer that about it". The caller can act on the second.
    """
    label = resolved_uri.rsplit("#", 1)[-1].rsplit("/", 1)[-1] or resolved_uri
    return (
        f"I found {identifier!r} — it resolves to {label} — but nothing in your current "
        f"scope answers questions about a {label} directly. Try asking about the larger "
        f"thing it belongs to, or name what you want to know."
    )


async def _preempted_subject_is_unanswerable(resolved_uri: str, domains: list) -> bool:
    """THE POST-PREEMPTION PRODUCTIVITY CHECK (ruled 2026-09-04).

    There are two paths into `resolved_uri` and until now only one was gated. The
    productive-option gate restricts what the resolver may CHOOSE; instance preemption then
    OVERRIDES that choice with a unanimous provider answer, unchecked — so a phone-book match
    can install a class no verb serves. Measured by the engine-cost lane: 10 of 18 draws had a
    winner outside the candidate pool, every one of them `fin:WBSElement`, which carries no
    verb in any domain. The DOMINANT dead end, reached by the one path the gate cannot see.

    THE OVERRIDE IS NOT THE DEFECT and this does not block it. A caller named "lot 4", a
    provider resolved it, and that resolution is correct. What was missing is that nothing
    then noticed the resolved subject cannot be answered, so the router fell through to the
    generalist — which answers from the catalog wearing the caller's own persona and is
    indistinguishable from a real answer until a human reads the card.

    ``include_referents=False`` IS THE LOAD-BEARING ARGUMENT, not a default worth skimming.
    The gate asks "may we offer this?", where a declared referent belongs. This asks "can this
    be answered?", where a referent is exactly the thing that cannot. See `_served_class_uris`.

    DEGRADES OPEN, on the same discipline as the gate: an empty served-set means the lookup
    failed, and the override then stands. That restores today's behaviour rather than
    converting a Neo4j hiccup into a refusal storm.
    """
    if not resolved_uri or resolved_uri == "UNKNOWN":
        return False
    answerable = await _served_class_uris(domains, include_referents=False)
    if not answerable:
        return False
    return resolved_uri not in answerable


# ---------------------------------------------------------------------------
# POST /resolve
# ---------------------------------------------------------------------------
class EnumerateInstancesRequest(BaseModel):
    """Ask the mesh to list the members of a class.

    `bound_slots` IS SCOPING CONTEXT, NOT A FILTER THIS ENDPOINT APPLIES (ruled 2026-09-16,
    `sessions/2026-09-17-dispatch-cost-provider-scoped-by.md`). A provider MAY narrow its list
    using the slots already bound in the turn, and MUST report whether it did — which is the
    whole of the `scoped_by` contract:

        scoped_by: ["lot"]   the provider honoured the bound slots; this list is lot-scoped
        scoped_by: []        it answered CLASS-WIDE, whatever it was given
        (no response)        no enumeration happened — no provider, or a refusal

    **NEVER A CLASS-WIDE LIST WEARING A SCOPED MENU.** `cost#RateTable` enumerates to 12 while
    lot 3 accepts two, so a class-wide list offered as a lot-scoped menu makes ten of twelve
    picks produce the very `not_in_model` refusal the menu exists to prevent. The ask builder
    can only refuse that menu if this field travels, which is why it travels.

    THE FIELD IS DEFAULTED, NOT REQUIRED, AND THAT IS THE COMPATIBILITY HALF. This is the
    ROUTER's inbound shape and a v0.8 caller sends only `class_uri`; a required field would 422
    every existing caller at the moment of the roll. `iagent_mesh.enumeration` is the shape
    PROVIDERS answer, and a seal asserts the two agree rather than a comment claiming it.
    """
    class_uri: str
    # BUILTIN `dict`, NOT `typing.Dict`. This module carries
    # `from __future__ import annotations`, so every annotation is a STRING that Pydantic v2
    # resolves at model-build time — and `Dict` is not imported here, which would have been a
    # 500 on the first request to this endpoint rather than an error at import.
    # `test_no_typing_generics_in_pydantic_models` caught it; the file's own idiom is `list[str]`
    # and `dict` matches it.
    bound_slots: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Slots already bound in this turn, offered to providers as scoping context. "
            "A provider that ignores them answers class-wide and says so via scoped_by."
        ),
    )
    # WHO ASKED, under the names and shape the resolveInstance fan-out sends (`_call_resolver`),
    # so a provider gates both verbs on one pair of fields. Forwarded to every provider AND gated
    # on here, after the fan-out, by `_filter_sustainment_candidates` -- the same origin verdict
    # `/resolve_instance` and `/notice_parts` apply (ruled 2026-10-10, (d)). Defaulted for the same
    # reason `bound_slots` is — a caller on the old shape must not 422 at the roll.
    user_email: str = ""
    entitled_domains: list[str] = Field(default_factory=list)


async def _gate_enumerated_members(request: "EnumerateInstancesRequest",
                                   body: dict) -> tuple[list[dict], int]:
    """THE SAME GATE `/resolve_instance` RUNS, applied after the enumerate fan-out to a provider's
    `members` body. Returns (kept, count). The count is the provider's own minus what was
    withheld, floored at len(kept), so it never reveals how many were withheld. A lookup failure
    is the 503 that route answers, never an unfiltered list."""
    members = body["members"]
    try:
        kept = await _filter_sustainment_candidates(
            members, user_email=request.user_email or "",
            entitled_domains=list(request.entitled_domains or []))
    except _VISIBILITY_OUTAGE as exc:  # NARROWED ON PURPOSE: a defect answers 500, see _VISIBILITY_OUTAGE
        _failure_log.error("[Engine O] pcn instance visibility check failed: %s", failure(exc, "JENA_SPARQL_ENDPOINT", "NEO4J_URI", "TOPAZ_DIRECTORY_URL"))
        raise HTTPException(
            status_code=503, detail=f"pcn instance visibility check failed: {failure_reason(exc)}") from exc
    provider_count = int(body.get("count") or len(members))
    return kept, max(len(kept), provider_count - (len(members) - len(kept)))


@app.post("/enumerate_instances")
async def enumerate_instances(request: EnumerateInstancesRequest):
    """Fan a class out to every registered `mesh:enumerateInstances` provider.

    THE DEFECT THIS REPLACES. The supervisor held ONE hard-wired
    `ENUMERATE_INSTANCES_URL` pointing at engine-p, so every class engine-p does not own came
    back unlistable. `Capability` got a nine-option menu; `fin:Program` reported "cannot be
    listed" — not because nothing could list it, but because the one thing that could was
    never asked. Engine-fin had registered `mesh:enumerateInstances` and nothing called it.

    Symmetric with `/resolve`'s instance fan-out on purpose: same registry, same cache, same
    per-provider declared budget. A reader who understands one understands this.

    PRECEDENCE, STATED RATHER THAN EMERGENT, because providers CAN disagree and the ordering
    decides what a person sees:

      members   > too_many > empty > no_provider

    `members` first because a concrete list is the only outcome that becomes a menu, and a
    provider that can list a class is the one that owns it. `too_many` over `empty` because
    "real and larger than a menu" is a fact about the class while `empty` from a provider that
    does not own it is a fact about the provider — treating those alike is how a listable class
    came to look unlistable in the first place, one layer down.

    A provider that fails or times out CANNOT make the answer `empty`. `empty` is a claim that
    nothing of that kind exists, and an unreachable provider has not made a claim. That is why
    the two are counted apart below.

    THE PERSON TRAVELS AS THEMSELVES: each provider post carries the person's own verified bearer,
    as `/resolve`'s fan-out does (ruling 2026-11-19 Q2); a provider's 401/403 on it ends the call.
    """
    if _caller_session_expired():
        # REFUSED BEFORE THE BIND, as `/resolve_instance` is (ruled 2026-11-19, Q2): the SDK leaves an
        # expired token unverified, so `_bound` would bind no person, and the `no_person` check
        # below would answer 422. An expired session is reported as one, never as an absent caller.
        return _session_expired_response()
    request, _ = await _bound(request, route="enumerate_instances")
    # THIS VERB ANSWERS FOR A PERSON. Two rulings: Chris, 2026-10-10 (b) -- "scripts and
    # restate_analyst send a real test persona or get refused -- a domains list is never an
    # entitlement"; architect, 2026-10-14 -- "a svc: literal counts as absent in every arm, same
    # as blank; a service identity is never a person." Until now this route ANSWERED a caller with
    # no person (the gate showed it seeded content only, gov #39); the refusal waited for its
    # callers to carry a person. They do: census rows 3 (supervisor, TOKEN) and 7 (in-process
    # `_bind_from_scope`, FORWARD) in tests/security/test_every_engine_o_caller_is_classified.py.
    # REFUSED: blank, whitespace, absent and a `svc:` head. Nothing is sent -- neither the registry
    # nor any provider is asked. The body copies safety's `no_person`
    # (safety_agent/main.py, `except measures.NoPerson`) so the fleet has one shape.
    if not _origin_entitlement.is_person(request.user_email):
        return JSONResponse(status_code=422, content={
            "error": "no_person",
            "message": "this verb answers for a person; the caller carries none",
            "fn": "enumerate_instances"})
    # THE PERSON TRAVELS AS THEMSELVES on this fan-out too, exactly as in `/resolve`
    # (`_call_resolver`, ruling 2026-11-19 Q2): their own verified bearer, only to a registered
    # provider endpoint, for this request. An expired session makes no registry read and no call.
    relay_mode, relay_headers = _relay_authorization()
    if relay_mode == "expired":
        return _session_expired_response()
    discovery = _discover_enumerate_providers(user_email=request.user_email)
    if discovery.outcome in ("failed", "unreachable"):
        # **AN OUTAGE IS NOT AN EMPTY REGISTRY**, and this function already knows the difference —
        # it counts a provider that answered empty apart from one that was unreachable. The same
        # care now reaches the DISCOVERY step, which previously collapsed into `no_provider`.
        return {"outcome": "registry_unavailable", "members": [], "count": 0,
                "detail": f"the provider registry could not be read: {read_reason(discovery)}"}
    providers = list(discovery.rows)
    if not providers:
        return {"outcome": "no_provider", "members": [], "count": 0,
                "detail": "no mesh:enumerateInstances provider is registered"}

    best_too_many: dict | None = None
    answered_empty = 0
    unreachable: list[str] = []
    # A FOURTH OUTCOME THE PROVIDERS ACTUALLY EMIT: `unsupported` — "I answered, and I do not
    # hold this class." Measured 2026-09-06: engine-p returns it with a reason string. It is
    # neither `empty` (which claims the class exists and has no members) nor unreachable
    # (which claims nothing at all), and counting it as either produces a false statement in
    # the very field a person reads.
    declined: list[str] = []

    for prov in providers:
        budget = prov.get("timeout_s") or _INSTANCE_RESOLVER_FANOUT_TIMEOUT_S
        # httpx.AsyncClient, mirroring `_call_resolver` exactly — this module has no
        # `requests` import, and the first version of this loop called `requests.post`.
        # The NameError was caught by the broad handler below and REPORTED AS
        # "provider unreachable", so a coding error arrived wearing an infrastructure
        # costume and every class looked unlistable. That is the same
        # error-class-confusion this endpoint's own precedence rule exists to prevent,
        # committed one layer down while writing the rule.
        try:
            async with httpx.AsyncClient(timeout=budget) as client:
                resp = await client.post(
                    prov["endpoint_url"],
                    # THE CONTEXT TRAVELS, AND THE PROVIDER DECIDES. Passing bound slots is not
                    # a demand: a provider that cannot scope answers class-wide and reports
                    # `scoped_by: []`, which the ask builder reads as "do not draw a scoped
                    # menu from this". Sent unconditionally — an empty dict is the same request
                    # this endpoint made before the field existed, so a provider still on the
                    # old shape sees no change in behaviour, only an extra key.
                    # THE CALLER TRAVELS ON EVERY POST, empty rather than absent when nobody
                    # was named, so "no caller" reaches a gate as a value it can refuse on.
                    json={"class_uri": request.class_uri,
                          "bound_slots": dict(request.bound_slots or {}),
                          "user_email": request.user_email or "",
                          "entitled_domains": list(request.entitled_domains or [])},
                    headers=relay_headers,
                )
                # A PROVIDER REFUSING THE PERSON'S OWN TOKEN (ruling 2026-11-19 Q2): the whole
                # call is refused as 401, as `/fill_slots` does. It is never folded into
                # `declined`/`empty`/`no_provider` and never answered from the other providers.
                # The body is read for the reason only and is neither logged nor kept.
                if relay_mode == "relay" and resp.status_code in (401, 403):
                    reason = _relayed_refusal_reason(resp.status_code, resp.text)
                    return JSONResponse(status_code=401, content={
                        "reason": reason, "message": _PERSON_TOKEN_REFUSAL_DETAIL[reason]})
                body = resp.json() if resp.status_code == 200 else {}
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError) as exc:
            # NARROWED ON PURPOSE. `except Exception` here swallows NameError,
            # AttributeError and TypeError — every way this loop can be WRONG — and files
            # them under "the provider could not be reached". A defect that reports itself
            # as an outage is a defect nobody looks for in the code.
            unreachable.append(f"{prov['provider']}({type(exc).__name__})")
            continue
        outcome = str(body.get("outcome") or "")
        # WHAT THE PROVIDER CLAIMS ABOUT ITS OWN ANSWER, read from the SAME body as the
        # members it claims it about. ABSENT MEANS CLASS-WIDE, and the asymmetry is
        # deliberate (iagent_mesh.enumeration): a provider that scoped and forgot the field
        # is reported as class-wide, so its menu is REFUSED — it under-claims. The opposite
        # default would dress a forgetful provider's class-wide list as a scoped menu, which
        # is the exact defect this contract exists to prevent. A provider still on the old
        # shape therefore behaves correctly here without being changed.
        _scoped_by = [str(s) for s in (body.get("scoped_by") or []) if str(s).strip()]
        if outcome == "members" and (body.get("members") or []):
            kept, count = await _gate_enumerated_members(request, body)
            if not kept:  # WITHHELD IS UNKNOWN: as `empty`
                answered_empty += 1
                continue
            print(f"[Engine O] enumerate {request.class_uri} -> members ({len(kept)}) "
                  f"from {prov['provider']} scoped_by={_scoped_by or '[] (class-wide)'}")
            return {"outcome": "members", "members": kept, "count": count,
                    "provider": prov["provider"],
                    # WHICH slots, not whether. A provider handed `{lot, category}` that
                    # honours only `lot` produced a list scoped by one of two, and a boolean
                    # would let the ask builder believe both were applied.
                    "scoped_by": _scoped_by,
                    # WHAT WAS OFFERED, beside what was honoured. The gap is only computable
                    # from both, and the caller that built the menu is not always the one
                    # reading this record.
                    "bound_slots_offered": sorted(dict(request.bound_slots or {})),
                    }
        if outcome == "too_many" and best_too_many is None:
            best_too_many = {"outcome": "too_many", "members": [],
                             "count": int(body.get("count") or 0),
                             "provider": prov["provider"],
                             # A too_many THAT WAS SCOPED IS A DIFFERENT FACT from one that
                             # was not: "this lot has more than a menu's worth" versus "this
                             # class does". Carried so the reason a user sees is the true one.
                             "scoped_by": _scoped_by,
                             "bound_slots_offered": sorted(dict(request.bound_slots or {}))}
        elif outcome == "unsupported":
            declined.append(prov["provider"])
        elif outcome in ("empty", "members"):
            answered_empty += 1
        else:
            # An outcome this endpoint does not know. NOT silently dropped: an unrecognised
            # answer is still an answer, and filing it as nothing would report a reachable
            # provider as unreachable — which is how `unsupported` was mis-reported before it
            # was handled.
            declined.append(f"{prov['provider']}(outcome={outcome or 'missing'!r})")

    if best_too_many is not None:
        print(f"[Engine O] enumerate {request.class_uri} -> too_many "
              f"({best_too_many['count']}) from {best_too_many['provider']}")
        return best_too_many
    if answered_empty:
        return {"outcome": "empty", "members": [], "count": 0}
    # NOBODY ANSWERED. Distinct from `empty`, and the distinction is the whole point: a menu
    # that could not be built because the providers were unreachable must not be reported as
    # a class with no members, or a transient outage renders as a fact about the ontology.
    # NOBODY COULD LIST IT, and the DETAIL must say which of the two reasons applies. They
    # are different facts and a person acts on them differently: a provider that declined
    # does not hold the class (ask a different way), one that was unreachable might hold it
    # and could not be asked (try again).
    parts = []
    if declined:
        parts.append(f"no registered provider holds this class ({', '.join(declined)})")
    if unreachable:
        parts.append(f"unreachable: {', '.join(unreachable)}")
    detail = "; ".join(parts) or "no provider answered"
    print(f"[Engine O] enumerate {request.class_uri} -> no_provider ({detail})")
    return {"outcome": "no_provider", "members": [], "count": 0, "detail": detail}


# ---------------------------------------------------------------------------
# THE DOCS SUBJECT POOL: a DOCS question's subject is a DocPage.
#
# "how do I add an engine" names no class: nothing is labelled engine or canvas template, and
# ADR-0037 refuses minting one. `mesh:explain`'s `subject` declares the universal referent
# `mesh:Thing`, so `/fill_slots` refused every class the fan-out found as `wrong_class`, and no
# `mesh:resolveInstance` provider knows a page. Both census rows died at subject binding, before
# any page lookup. The pool is the DocPage individuals in `internal/DOCS`, scored by
# `doc_pages.match_pages`, and it is consulted ONLY when the caller acts in DOCS.
#
# EVERY FAILURE FALLS THROUGH to the path that existed before: a pool that cannot be read, a
# question no page wins, a caller who may not see `mesh:DocPage`, or a DocPage no verb serves.
# This branch can add a binding and can never remove one the old path would have made.
# ---------------------------------------------------------------------------
_DOCS_POOL_PROVIDER = "engine_o_docs_pool"


def _acts_in_docs(domains) -> bool:
    return any(str(d or "").strip().upper() == "DOCS" for d in (domains or []))


def _docs_pool_applies(domains, subject_uri) -> bool:
    """May `/fill_slots` score a slot against the DOCS page pool?

    Yes under the old gate (the caller is acting in DOCS), and ALSO when `/resolve` already
    routed the question to `mesh:DocPage` — the route has already decided the question is
    ABOUT a page whatever domain the picker sent. MEASURED 2026-09-30: the UI sent
    domains=['MESH'] (cortex hides DOCS from the picker), /resolve scored subject=mesh:DocPage
    at 0.97, and `/fill_slots` still gated on `_acts_in_docs(['MESH'])` — false — so the
    subject pool never ran and the supervisor abstained on "how do I add an engine". A route to
    any other class leaves the old gate exactly as it was.
    """
    return _acts_in_docs(domains) or subject_uri == _DOCPAGE_CLASS


def _docs_pool_accepts(referent) -> bool:
    """May a slot declaring `referent` hold a DocPage? Yes for DocPage and for a universal referent.

    THE PYTHON LITERAL, deliberately. The question here is a TYPE fact about the declaration —
    `mesh:Thing` accepts anything — not the pool membership LEG 3 reads off the node property.
    """
    return bool(referent) and (
        referent == _DOCPAGE_CLASS or referent in _CANDIDATE_UNIVERSAL_REFERENTS
    )


async def _bind_from_scope(referent: str, spoken: str, bound: dict[str, str],
                           narrowed_by: list[str], *, user_email: str = "",
                           entitled_domains: list[str] | None = None) -> dict | None:
    """Bind `spoken` from the referent's enumeration (asked WITH the bound slots and the caller), or None.

    `scoped_by` IS METADATA, NEVER A PRECONDITION (Q4, ruled 2026-10-12; this relaxes the
    2026-09-16 "never a class-wide list wearing a scoped menu" for the bind as for the menu).
    Any member list binds an exact hit, and `scoped_by` travels on the record verbatim so a
    consumer can see the list was not narrowed by `narrowed_by`. A value the lot does not accept
    is the verb's `not_in_model` to refuse; refusing here instead only reached the fan-out, which
    cannot match a bare member (the vintage regression) and so asked for what was already said.
    Exact match only (id, or label case-folded), and exactly one member: this replaces no
    scoring — a near-miss still reaches the fan-out and the ask, where its menu lives.

    A MEMBER LIST WITH NO HIT IS KEPT, NOT DROPPED (thirty-run row C-5, fault c). "the 2021-02-01
    rate table ... for lot 4": lot 4's one vintage is 2022-02-01, the spoken value was not it,
    and returning None threw that list away. The fan-out then found nothing, and the reply said
    "I could not find anything called '2021-02-01'" with the valid choice already in hand. So a
    miss returns a `not_in_scope` record carrying the members. It binds nothing; the caller still
    runs the fan-out first and uses this record only when the fan-out says `empty`.
    """
    enum = await enumerate_instances(EnumerateInstancesRequest(
        class_uri=referent, bound_slots=bound,
        user_email=user_email, entitled_domains=list(entitled_domains or []),
    ))
    if not isinstance(enum, dict):
        # A refusal (422 `no_person`) is not a member list. A `/fill_slots` caller with no person
        # is census rows 15/16 (NO_PERSON), left to be refused at `/fill_slots`, not here; the slot
        # goes on to the gated fan-out below, which shows a non-person seeded content only.
        return None
    if enum.get("outcome") != "members":
        return None
    members = [m for m in (enum.get("members") or []) if m.get("instance_id")]
    said = spoken.strip()
    hits = [m for m in members
            if str(m["instance_id"]) == said or str(m.get("label") or "").casefold() == said.casefold()]
    menu = [{"instance_id": m["instance_id"], "class_uri": referent,
             "label": m.get("label", ""), "score": 1.0} for m in members]
    if not hits and menu:
        # Not a bind: the lot's own list, kept for the ask. See the docstring.
        return {"outcome": "not_in_scope", "spoken": spoken, "instance_id": None,
                "bound_from": "scope", "scoped_by": list(enum.get("scoped_by") or []),
                "candidates": menu}
    if len(hits) != 1:
        return None
    hit = hits[0]
    return {"outcome": "exact", "spoken": spoken, "instance_id": hit["instance_id"],
            "instance_label": hit.get("label", ""), "referent_disambiguated": False,
            "bound_from": "scope", "scoped_by": list(enum.get("scoped_by") or []),
            "candidates": menu}


async def _bind_docs_slot(spoken: str, query: str, memo: dict | None = None) -> dict | None:
    """The `/fill_slots` resolution record for a page bind, or None when no page wins.

    The spoken words first, the whole question second: "an engine" is enough on its own, and a
    spoken value too vague to win ("it") still has the question it came from.
    """
    for source, text in (("spoken", spoken), ("question", query)):
        if not (text or "").strip():
            continue
        match = await _match_docs_subject(text, memo)
        page = match.get("page")
        if page:
            return {
                "outcome": "fuzzy",
                "spoken": spoken or "",
                "instance_id": page["iri"],
                "instance_label": page.get("title", ""),
                "referent_disambiguated": False,
                "instance_provider": _DOCS_POOL_PROVIDER,
                "bound_from": source,
                "candidates": list(match.get("candidates") or [])[:10],
            }
    return None


async def _match_docs_subject(identifier: str, memo: dict | None = None) -> dict:
    """Score `identifier` against every DocPage the caller may read. An unreadable pool binds
    nothing; a directory outage raises the 503 (never "no page"). `memo` is the request's own."""
    try:
        rows = await execute_sparql(_build_all_pages_query(), domain="DOCS")
    except Exception as exc:  # noqa: BLE001 - the old path must still run
        logging.warning("DOCS subject pool unreadable (%s)", failure(exc, "JENA_SPARQL_ENDPOINT"))
        return {"page": None, "candidates": [], "error": failure_reason(exc)}
    # The pool is cut to the pages the caller may read BEFORE scoring: a withheld page never wins,
    # is no candidate and moves no score or runner-up. This sits OUTSIDE the try above on purpose:
    # a directory outage is the 503 `_directory_check` raises, never "no page".
    pages = await _keep_documents_caller_may_read(_doc_rows_to_pages(rows), lambda p: p.get("iri"),
                                                  memo)
    return _match_doc_pages(identifier, pages)


def _docs_pool_provenance(match: dict) -> dict:
    page = match.get("page") or {}
    return {
        "instance_id": page.get("iri", ""),
        "instance_label": page.get("title", ""),
        "instance_provider": _DOCS_POOL_PROVIDER,
        "instance_match": "fuzzy",
        "instance_resolved": bool(page),
        "instance_class_uri": _DOCPAGE_CLASS,
        "instance_score": match.get("score", 0.0),
        "instance_coverage": match.get("coverage", 0.0),
        "instance_runner_up": match.get("runner_up", 0.0),
        "instance_top_candidates": list(match.get("candidates") or [])[:10],
    }


async def _resolve_docs_subject(request: ResolveRequest) -> SemanticResolutionResponse | None:
    """Bind a DOCS question to `mesh:DocPage` with the winning page as its instance, or None."""
    domains = request.domains or ([request.domain] if request.domain else [])
    if not _acts_in_docs(domains):
        return None
    match = await _match_docs_subject(request.query)
    if not match.get("page"):
        print(f"[Engine O] DOCS subject pool bound nothing for question sha8={sha8(request.query)} "
              f"(score={match.get('score')}, coverage={match.get('coverage')}, "
              f"runner_up={match.get('runner_up')}) - falling through to class recall")
        return None
    if not _can_view_class(request.user_email, _DOCPAGE_CLASS):
        print(f"[Engine O] DOCS subject pool: {request.user_email!r} may not see "
              f"{_DOCPAGE_CLASS} - falling through")
        return None
    if await _preempted_subject_is_unanswerable(_DOCPAGE_CLASS, domains):
        print(f"[Engine O] DOCS subject pool: {_DOCPAGE_CLASS} carries no verb in "
              f"domains={domains!r} - falling through")
        return None
    provenance = _docs_pool_provenance(match)
    provenance["preemption_path"] = "docs_subject_pool"
    return SemanticResolutionResponse(
        resolved_uri=_DOCPAGE_CLASS,
        confidence_score=0.9,
        reasoning=(
            f"DOCS subject pool: {request.query!r} names page {provenance['instance_id']} "
            f"(score {match.get('score')}, runner-up {match.get('runner_up')}, "
            f"coverage {match.get('coverage')})."
        ),
        provenance=provenance,
    )


# ── INTENT AND SUBJECT SENT TOGETHER (Chris, 2026-12-03) ────────────────────────────
#
# OFF unless IAGENT_ROUTING_SUBJECT_WITH_INTENT is on. It is for a deployment whose model host
# answers requests concurrently; on a host that takes one call at a time it gains nothing.
#
# /route_intent starts the subject step beside the intent call. That step is `resolve` itself, run
# up to its model call, so the list of classes is the one /resolve would build for this person.
# /resolve then builds its OWN list as it does today, and uses the early reply only when its own
# request to the model is the same, byte for byte. Anything else calls the model as today.
_STOP_AT_SUBJECT_CALL: ContextVar[bool] = ContextVar("engine_o_stop_at_subject_call", default=False)
_EARLY_TASKS: set = set()  # a running task needs a strong reference


class _SubjectCallReady(Exception):
    """Raised by `resolve` in the early step only, in place of its model call."""

    def __init__(self, call: dict, top_uri: str) -> None:
        super().__init__("the subject call is ready")
        self.call, self.top_uri = call, top_uri


class _EarlySubject:
    """One early subject call: the hash of the request sent, and the running call. Both are None
    until the class list is ready."""

    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.key: str | None = None
        self.call: asyncio.Future | None = None


def _early_subject_log(outcome: str) -> None:
    print(f"[Engine O] early subject call: {outcome}", flush=True)


async def _ask_subject_early(request: ResolveRequest, early: _EarlySubject, held_as: str) -> None:
    _STOP_AT_SUBJECT_CALL.set(True)
    try:
        await resolve(request)
        return  # answered without the model: there is no call to make early
    except _SubjectCallReady as ready:
        call, top_uri = ready.call, ready.top_uri
    except Exception as exc:  # noqa: BLE001 -- /resolve meets and reports the same failure itself
        _early_subject_log(f"not started ({type(exc).__name__})")
        return
    if await _preempted_subject_is_unanswerable(top_uri, list(request.domains)):
        return  # /resolve asks the providers about intent's names first, and may need no model call
    key = await b._key("ClassifyDomainIntent", (), call)
    if key is None:
        return
    # The awaits above take time. /resolve may have taken the entry in it, or a conversational
    # question dropped it: then nobody reads a reply, so no call starts. No await from here on.
    if _EARLY_SUBJECTS.get(held_as) is not early:
        return
    early.call = asyncio.ensure_future(b.ClassifyDomainIntent(**call))
    # Retrieve it: an early call nobody takes must not warn about its exception.
    early.call.add_done_callback(lambda t: t.cancelled() or t.exception())
    early.key = key
    _early_subject_log("started")


def _start_subject_early(query: str, user_email: str, domain: str | None, domains: list[str]):
    """Start the subject step for this question, and return its key; None when nothing started.
    ``domain`` is the caller's own first domain, as the supervisor sends it to /resolve."""
    if not _short_reuse.flag_on("IAGENT_ROUTING_SUBJECT_WITH_INTENT"):
        return None
    key = _asker_key(user_email, domains, query)
    if key is None:
        return None
    early = _EarlySubject()
    _EARLY_SUBJECTS.put(key, early, _short_reuse.EARLY_SUBJECT_TTL_S)
    task = asyncio.create_task(_ask_subject_early(
        ResolveRequest(query=query, user_email=user_email, domain=domain, domains=domains), early, key))
    _EARLY_TASKS.add(task)
    task.add_done_callback(_EARLY_TASKS.discard)
    return key


async def _early_subject_reply(request: ResolveRequest, call: dict):
    """The early reply to exactly this request, waited for if it is still running; None: ask the
    model. One use: a second /resolve for the same question asks."""
    if not _short_reuse.flag_on("IAGENT_ROUTING_SUBJECT_WITH_INTENT"):
        return None
    key = _asker_key(request.user_email, request.domains, request.query)
    early = _EARLY_SUBJECTS.take(key) if key is not None else None
    if early is None:
        return None
    if early.call is None or early.loop is not asyncio.get_running_loop():
        _early_subject_log("not used (it had not started)")
        return None
    if early.key != await b._key("ClassifyDomainIntent", (), call):
        _early_subject_log("not used (the request is different)")
        return None
    try:
        result = await early.call
    except Exception as exc:  # noqa: BLE001 -- the model is asked again, as today
        _early_subject_log(f"failed ({type(exc).__name__}), asking again")
        return None
    _early_subject_log("used")
    return result


# ── THE CLASS LOOKUP BEFORE THE SUBJECT CALL (architect, via Chris, 2027-01-01) ────────────
#
# OFF unless IAGENT_ROUTING_LOOKUP_BEFORE_SUBJECT is on. When the question names ONE thing and the
# name lookup places it, unanimously, in a class that can be answered, that class is the subject and
# the subject's model call is not made. perf's avoidable-calls page counted nine such calls.
#
# THE GUARD IS perf's C-2. "Where did the money go on lot 6, which buckets took the most?" names a
# lot, and the subject is Cost Category, whose verb takes the lot as its required `lot` parameter.
# So the lookup decides only when no OTHER class offered to the model has a verb that takes the
# named thing's class (or a class above it) as a REQUIRED parameter: the `referent` rows of
# `verbs_for`, which the registrar writes from each verb's required referent slots. Where such a
# class is offered, the thing may be a parameter and not the subject, and the model is asked as
# today. A `universal` row is not a taker: it takes every class, so it would block every question.
#
# EVERY FAILED READ ASKS THE MODEL. A lookup that raises or places nothing, a served-class read or
# a verbs read that does not answer, or no person to read as: today's path runs. An authorizer
# outage is still a 503, as at every site (ruled 2026-11-02).
_LOOKUP_BEFORE_SUBJECT = "IAGENT_ROUTING_LOOKUP_BEFORE_SUBJECT"
_TAKER_HOPS = 5  # the hops `/find_compatible_verbs` walks by default


def _the_one_name(entity_refs) -> str | None:
    """The one name intent heard, or None when it heard none or more than one."""
    names = [str(n).strip() for n in entity_refs or () if str(n).strip()]
    return names[0] if len({n.casefold() for n in names}) == 1 else None


async def _classes_that_take(class_uri: str, user_email: str) -> frozenset | None:
    """The classes with a verb that takes `class_uri`, or a class above it, as a REQUIRED
    parameter: the `input_uri` of each `referent` row of `verbs_for`, read as the person `user_email`
    names, whom `/resolve` has bound (hops 31-32 of tests/test_the_person_reaches_the_migrated_route.py).
    None when the read did not answer, which the caller reads as "ask the model"."""
    if not _NEO4J_DRIVER or not (user_email or "").strip():
        return None
    try:
        answer = await asyncio.to_thread(
            Neo4jGraph(driver=_NEO4J_DRIVER).verbs_for,
            Initiator(subject=user_email, kind="person"), class_uri, max_hops=_TAKER_HOPS)
    except Exception as exc:  # noqa: BLE001 -- not an answer: the model is asked
        print(f"[Engine O] lookup before the subject call: verbs read raised ({type(exc).__name__})")
        return None
    if answer.outcome not in ("answered", "empty"):
        print(f"[Engine O] lookup before the subject call: verbs read did not answer ({answer.outcome})")
        return None
    return frozenset(str(r.get("input_uri")) for r in answer.rows or ()
                     if r.get("compatibility") == "referent" and r.get("input_uri"))


async def _subject_by_lookup_first(request: ResolveRequest, candidates: list[dict],
                                   looked_up: dict) -> tuple[str, dict, str] | None:
    """(subject, provenance, name) when the lookup decides the subject with no model call; None:
    ask the model. See the block above."""
    if not _short_reuse.flag_on(_LOOKUP_BEFORE_SUBJECT):
        return None
    name = _the_one_name(request.entity_refs)
    if name is None:
        return None
    domains = request.domains or ([request.domain] if request.domain else [])
    try:
        subject, provenance = looked_up.get(name) or await _resolve_instance(
            identifier=name, query=request.query, asked_domains=domains,
            user_email=request.user_email, entitled_domains=list(request.domains or []))
    except HTTPException:
        raise  # an authorizer outage is a 503 at every site (ruled 2026-11-02)
    except Exception as exc:  # noqa: BLE001 -- not an answer: the model is asked, and its step 4 reports it
        print(f"[Engine O] lookup before the subject call: the lookup raised ({type(exc).__name__})")
        return None
    if not subject:
        return None
    answerable = await _served_class_uris(domains, include_referents=False)
    if subject not in answerable:  # an empty set is a read that did not answer
        return None
    takers = await _classes_that_take(subject, user_email=request.user_email)
    if takers is None:
        return None
    offered_takers = sorted(takers & {str(c.get("uri") or "") for c in candidates} - {subject})
    if offered_takers:
        print(f"[Engine O] lookup before the subject call: name sha8={sha8(name)} is in {subject}, "
              f"which {offered_takers} take as a parameter; asking the model")
        return None
    return subject, dict(provenance), name


@app.post("/resolve", response_model=SemanticResolutionResponse)
async def resolve(request: ResolveRequest) -> SemanticResolutionResponse:
    """Resolve a natural-language query to a canonical ontology URI using Late Binding.

    Steps:
    1. Hybrid Search in Weaviate for the Top 10 most relevant classes.
    2. Inject these candidates into BAML TypeBuilder as a dynamic enum.
    3. Call BAML ClassifyDomainIntent to strictly select the best match.
    """
    request, _ = await _bound(request, route="resolve", grant_field="domains")
    _forget_named_thing(request)
    # Step 0: a DOCS caller's subject is a page. None means "not a DOCS question, or no page
    # won", and the class contest below runs exactly as before.
    _docs_bound = await _resolve_docs_subject(request)
    if _docs_bound is not None:
        return _docs_bound

    # Step 1: Hybrid Search for candidates in Weaviate. The `domains`
    # field (when non-empty) supersedes `domain` — the supervisor's
    # entitled_domains list spans the candidate pool query-driven,
    # rather than locking to entitled_domains[0]. See ResolveRequest
    # docstring + [[failure-mode-pluralism-in-fixes]] for the
    # diagnose-each-mechanism rationale.
    #
    # THE ONE MIGRATED ROUTE (2026-09-26). `class_pool_with_mode` forks on
    # ONTOLOGY_CLASS_POOL_VIA_MESH, which is ON by default since 2026-10-01 (flipped after an
    # in-process census of every walk row moved no row), so this line serves the mesh arm unless
    # the variable says otherwise. It also adds `retrieval_mode`, which both arms report. `user_email` is threaded because the
    # mesh arm attributes the read to a person and refuses a blank subject; the incumbent arm
    # ignores it, as it always has.
    candidates, retrieval_mode = await class_pool_with_mode(
        query=request.query,
        domain=request.domain,
        domains=request.domains,
        limit=10,
        user_email=request.user_email,
    )

    # Step 1.5: COLD START FALLBACK -> If Weaviate is empty, read the RDF graph
    if not candidates:
        print("="*60)
        print(f"⚠️ [WARNING] WEAVIATE COLD START DETECTED: {request.domain}")
        print("⚠️ No vectors found. Falling back to raw SPARQL/RDF Graph.")
        print("⚠️ Action Required: doc-tools pipeline must sync ontologies into Weaviate.")
        print("="*60)

        # THE FALLBACK PREVIOUSLY READ THE SINGULAR `domain` WHILE THE SUPERVISOR SENDS BOTH — a
        # DOCS-scoped caller (request.domains == ["DOCS"], request.domain unset/stale) silently
        # answered from MAINTENANCE instead of DOCS, because only `request.domain` reached
        # `execute_sparql`. Span every domain the caller actually sent.
        #
        # MESH MUST ALWAYS BE SPANNED TOO: the archetype/system classes every domain's verbs
        # declare as their `input_uri` (e.g. `mesh:DocPage`, the registered subject of
        # `mesh:explain`) live in the MESH system graph, not in any single domain's graph — a
        # domain-scoped pool structurally cannot contain them, however completely that domain's
        # own ontology is indexed.
        _fallback_domains = cold_start_fallback_domains(request.domains, request.domain)
        rows = await execute_sparql(_SPARQL_MAINTENANCE_CLASSES, domains=_fallback_domains)
        for row in rows:
            candidates.append({
                "uri": row.get("cls"),
                "label": row.get("label"),
                "description": row.get("definition") or ""
            })
        # AND THE MODE FOLLOWS THE POOL, because this branch REPLACES it. `retrieval_mode`
        # documents how the candidates IN HAND were retrieved; leaving it at the Weaviate
        # arm's answer would report "hybrid" over a pool that came from SPARQL — a precise,
        # confident, wrong account of a retrieval that returned nothing. That is the failure
        # this field was added to end, one branch below where it was added.
        #
        # ONLY WHEN ROWS ACTUALLY ARRIVED. If SPARQL is empty too, both attempts failed and
        # the pool is empty either way; the Weaviate arm's mode is then the only retrieval
        # there is to report, and overwriting it would erase the one fact still available —
        # whether the vector arm was tried at all, or had already degraded to BM25.
        #
        # A THIRD LITERAL, so this field's vocabulary is NOT WeaviateVectors.MODES. Any
        # reader keying on it must treat the set as open; see SemanticResolutionResponse.mode.
        if rows:
            retrieval_mode = "rdf_graph"

    # ── Step 1.55: ONTOLOGY-IRI VISIBILITY GATE (ADR-0025, select-from-
    # authorized-set). Filter the candidate pool to the classes the caller may
    # SEE, BEFORE BAML classifies — so the LLM cannot pick (and /resolve cannot
    # return) a class the caller isn't granted. Single-decider: Topaz's
    # ontology_can_view rego decides (compartment grant OR unassigned+releasable);
    # deny-by-default; fail-CLOSED. No-op when ENABLE_AGENTIC_AUTH is off. Covers
    # BOTH recall paths (Weaviate + SPARQL fallback). This is the ontology-namespace
    # sibling of Engine W's before-synthesis chunk filter.
    if ENABLE_AGENTIC_AUTH and candidates:
        _visible = [c for c in candidates if _can_view_class(request.user_email, c.get("uri", ""))]
        _dropped = len(candidates) - len(_visible)
        if _dropped:
            print(f"[Engine O] ontology-visibility gate DROPPED {_dropped} ungated "
                  f"class(es) BEFORE classification (caller={request.user_email!r})")
        candidates = _visible

    # ── Step 1.56: THE PRODUCTIVE-OPTION GATE (ruled 2026-09-04) ──────────────────
    #
    # Every option the resolver may pick must be one the router can then serve, for the
    # caller's own domains. See _served_class_uris for the measured defect and why this is
    # domain-relative.
    #
    # DEGRADES OPEN, DELIBERATELY, AND THE ORDER OF THESE TWO CHECKS IS THE SAFETY. An empty
    # `served` means the lookup failed or the graph is cold, and filtering against it would
    # empty the pool and take routing down for every caller — a far worse outcome than the
    # dead end this gate exists to remove.
    #
    # SUPERSEDED 2026-10-20: the sentence that used to follow ("Likewise a filter that would
    # remove EVERYTHING is refused ... answering from a dead end beats answering nothing")
    # is replaced by the admission rule. Architect ruling 2026-10-20: "a class enters the
    # candidate pool only if some verb declares it as input." Two measurements retired the
    # old sentence. On revision 201, for caller bob / SAFETY_ENGINEER / [SUSTAINMENT], safety
    # Q4 and Q3 each recalled 10 classes, none served; the retained dead ends cost a
    # ClassifyDomainIntent call (measured p100 52.6 s on revision 199) and the router fell
    # to the generalist anyway. On the work cluster, 2026-09-08, the same stand-down let the
    # model answer IOF SellingBusinessProcess at 0.62: a real class, a plausible confidence,
    # the wrong ontology. An empty pool reaches the generalist directly, with a reason.
    _gate_excluded: list[dict] = []
    _input_declared_trace: dict | None = None
    _admission_trace: dict | None = None
    _unadmitted: list[dict] = []
    # What the instance providers said about each name, when the explain check below asked them.
    # The fan-out after the gate reads it rather than asking about the same name twice.
    _names_looked_up: dict[str, tuple] = {}
    if candidates:
        # include_referents=True IS THE GATE'S QUESTION AND IS PASSED EXPLICITLY, not defaulted.
        # "May the resolver OFFER this class?" — a declared mesh:ResolvableReferent is groundable
        # on purpose, so it belongs in the candidate pool. Dropping this kwarg silently narrows
        # the pool by every declared referent, which reads as a routing regression nowhere near
        # this line. The post-preemption check at :2192 asks the OTHER question and says so too.
        _served = await _served_class_uris(request.domains or ([request.domain] if request.domain else []), include_referents=True)
        # A REQUEST SHAPE IS NEVER A SERVED OPTION (fault d, architect 2026-12-31). The six classes
        # under `mesh:Request` that are purely a verb's input shape describe what an engine accepts,
        # not what a person asks about; the three a working verb of their own takes stay. On D-1,
        # D-3 and D-6 `mesh:DatasetAnalysisRequest` was served (a leftover verb edge, rev-c's
        # inference) and won over `idp#Dataset`. Taken out of the served set, not out of the pool,
        # so the branches below decide what a pool of nothing else means, exactly as they do for any
        # dead end. Whether the lookup answered is read BEFORE the subtraction: a served set of
        # request shapes alone is an answer, not a cold graph.
        _lookup_answered = bool(_served)
        _served = {u for u in (_served or ()) if not _is_request_shape(u)}
        if not _lookup_answered:
            # The gate stands down on a lookup that gave nothing. The rule does not.
            candidates, _shapes_removed = _without_request_shapes(candidates)
            _gate_excluded = list(_shapes_removed)
        # AN EXPLAIN-WORDED QUESTION COUNTS THE UNIVERSAL VERB, AND NO OTHER DOES (architect,
        # 2026-12-31). The wording is read by rule ("what is", "explain", "what does ... mean",
        # "describe"). Every other question takes the line above alone, so its offered list is
        # today's. Asked only when the lookup answered: an empty lookup still means "do not filter".
        _explain_served: frozenset = frozenset()
        # AND THE QUESTION NAMES NO SPECIFIC INSTANCE (architect, 2026-12-31, evening, after F-3's
        # list grew from 3 to 10 on "what is the funding status on" a program). Each name the
        # question carries is looked up first, with the same arguments the fan-out below uses. The
        # universal verb counts only when every one is a clean "nobody knows this"; a name that
        # resolved, is ambiguous or is known elsewhere, or a lookup that failed, leaves today's list.
        # A question with no names asks nobody. The first name that is not a "no" ends the check.
        # A lookup that RAISES is not a "no" either: today's list stays, and nothing is stored for
        # that name, so the fan-out below asks again and reports the outage as it does today. An
        # HTTPException is the exception: an authorizer outage is a 503 at every site (ruled
        # 2026-11-02), and this check is a site. So an explain question that names something
        # answers 503 when Engine O's own lookup answers 5xx, even where the fan-out would not run.
        # A real "no" from the authorizer is a 200 with `check: false`, which does not raise.
        _names_no_instance = False
        if _lookup_answered and _is_explain_question(request.query):
            _names_no_instance = True
            for _ref in request.entity_refs or ():
                try:
                    _looked_up = await _resolve_instance(
                        identifier=_ref, query=request.query,
                        asked_domains=request.domains or ([request.domain] if request.domain else []),
                        user_email=request.user_email, entitled_domains=list(request.domains or []),
                    )
                except HTTPException:
                    raise  # an authorizer outage is a 503 at every site (ruled 2026-11-02)
                except Exception:  # noqa: BLE001 -- not a "no"; the fan-out asks again and reports it
                    _names_no_instance = False
                    break
                _names_looked_up[_ref] = _looked_up
                if not _nobody_knows(*_looked_up):
                    _names_no_instance = False
                    break
        if _names_no_instance:
            _explain_served = await _served_class_uris_for_explain(
                request.domains or ([request.domain] if request.domain else []))
            # The universal verb serves every class in the graph, request shapes included. The
            # request-shape rule holds for it too (#1035), or the union below would put them back.
            _explain_served = frozenset(u for u in _explain_served if not _is_request_shape(u))
        if _lookup_answered:
            # TODAY'S SET CHOOSES THE BRANCH; THE UNIVERSAL VERB ONLY ADDS TO WHAT IT OFFERS (rev-c,
            # #1014). Choosing by the widened set would skip the dead-end branch below on an
            # explain-worded question, and with it the declared inputs offered today. So every
            # class offered today is still offered, and the universal verb's classes come after it.
            # For any other question `_explain_served` is empty, `_widened` is `_served`, and every
            # branch is today's.
            #
            # TODAY'S CLASSES COME FIRST, AS THE DECLARED INPUTS DO BELOW (rev-c, #1014 at
            # 9b6f8b39). The step after the gate reads the FIRST class: one with no verb in the
            # asked domains sends the question to the instance providers before the model is
            # asked, and their answer becomes the subject. A class only the universal verb serves
            # carries no such verb, so in recall order it could come first and decide "what is the
            # cost of the wiring loom" where today the model decides it. The list is rebuilt on an
            # explain-worded question even when nothing is dropped, because the order alone
            # changes the subject; for any other question the added list is empty and the order
            # is recall order, as today.
            _today = [c for c in candidates if c.get("uri") in _served]
            _widened = _served | _explain_served
            _productive = _today + [
                c for c in candidates
                if c.get("uri") in _widened and c.get("uri") not in _served]
            _unproductive = len(candidates) - len(_productive)
            if _today and (_unproductive or _explain_served):
                if _unproductive:
                    print(f"[Engine O] productive-option gate DROPPED {_unproductive} "
                          f"unserved class(es) from the pool "
                          f"(domains={request.domains or request.domain!r})")
                    # STRUCTURED, not just printed. A log line cannot reach the artifact, and
                    # the artifact is where a reader asks why there was no answer.
                    _gate_excluded = [
                        {
                            "kind": "class",
                            "uri": str(c.get("uri") or ""),
                            "gate": "productive_option",
                            "disposal": "removed",
                            "reason": "no_verb_in_scope",
                        }
                        for c in candidates if c.get("uri") not in _widened
                    ]
                candidates = _productive
            elif not _today:
                print("[Engine O] productive-option gate would have emptied the pool "
                      f"({len(candidates)} candidate(s), 0 served) — NOT filtering. "
                      "Suspect a served-set computed against the wrong domains.")
                # A GATE THAT HOLDS SILENTLY IS A GUARD THAT CANNOT FIRE. The branch above
                # records what it REMOVES; the else-branch below used to retain every
                # candidate and record it as "retained". What it retained is now REMOVED and
                # recorded as such (admission rule, 2026-10-20), so the artifact shows the
                # gate acted rather than stood down.
                # THE BOUND GRANT (`_bound` above made `request.domains` the verified caller's),
                # never the legacy `request.domain`, which defaults to a domain nobody granted.
                _injected, _input_declared_trace = await _input_declared_pool(
                    request, list(request.domains))
                if _injected:
                    print("[Engine O] input-declared grounding: every recalled class is a dead end; "
                          f"offering the declared input(s) of {_input_declared_trace.get('verb_iri')}: "
                          f"{[c['uri'] for c in _injected]}")
                    _gate_excluded = [
                        {
                            "kind": "class",
                            "uri": str(c.get("uri") or ""),
                            "gate": "productive_option",
                            "disposal": "removed",
                            "reason": "input_declared_preferred",
                        }
                        for c in candidates if c.get("uri") not in _widened
                    ]
                    _offered_today = {str(c.get("uri") or "") for c in _injected}
                    candidates = _injected + [
                        c for c in _productive if str(c.get("uri") or "") not in _offered_today]
                elif _productive:
                    # No verb declares an input, but the universal verb serves some recalled
                    # classes (explain-worded questions only). Those are offered; the rest are
                    # removed as the branch above removes them.
                    _gate_excluded = [
                        {
                            "kind": "class",
                            "uri": str(c.get("uri") or ""),
                            "gate": "productive_option",
                            "disposal": "removed",
                            "reason": "no_verb_in_scope",
                        }
                        for c in candidates if c.get("uri") not in _widened
                    ]
                    candidates = _productive
                else:
                    # THE POOL IS EMPTY WHEN NO CLASS IS SERVED AND NO VERB DECLARES AN INPUT.
                    # This covers every reason _injected is empty, verb_recall_failed
                    # included: the recalled classes are KNOWN not to be served, and a failed
                    # verb search only blinds us to extra classes, it does not make these
                    # admissible. Measured on revision 201: retained, they went to the
                    # generalist anyway after a model call.
                    _unadmitted = list(candidates)
                    _admission_trace = {
                        "rule": "verb_declared_input",
                        "recalled": len(_unadmitted),
                        "admitted": 0,
                    }
                    _gate_excluded = [
                        {
                            "kind": "class",
                            "uri": str(c.get("uri") or ""),
                            "gate": "productive_option",
                            "disposal": "removed",
                            "reason": "no_verb_in_scope",
                        }
                        for c in _unadmitted
                    ]
                    candidates = []
                    print(f"[Engine O] admission rule: 0 of {len(_unadmitted)} recalled class(es) "
                          "is served and no verb in scope declares an input for this question "
                          "— pool EMPTY")

    # A class the gate removed for being a request shape is recorded as that, not as having no verb.
    _gate_excluded = [_as_request_shape_record(e) for e in _gate_excluded]

    # Step 1.6: Class-recall failed (both Weaviate hybrid and SPARQL
    # fallback returned zero candidates). Before declaring UNKNOWN,
    # try the phone book — when the caller supplied entity_refs from
    # /route_intent, fan them out to registered mesh:resolveInstance
    # providers. This is the precedence-fix from the 2026-06-25
    # "who owns customer 360" surface: the original Recipe v2 intent
    # was "named entities preempt the class contest," but the code
    # had it wired as a sub-step that ran only AFTER class recall
    # succeeded — meaning when class recall failed (exactly when the
    # phone book is most needed), it never fired.
    #
    # Tight over-fire guard: this branch fires ONLY when entity_refs
    # is non-empty AND class recall was zero. A genuinely
    # unrecognizable query (no entity_refs, no class) STILL goes to
    # UNKNOWN below — Engine A generalist, the safe fallback. The
    # instance fan-out is the safety net for "Weaviate missed the
    # class but intent extraction found a real named entity," not a
    # blanket "try the phone book on any query."
    #
    # Per [[feedback-integration-probe-per-contract]]:
    # tests/routing/test_resolve_instance_preemption_probe.py asserts
    # BOTH directions — named-instance query with entity_refs
    # resolves via preemption; genuinely-unknown query with no
    # entity_refs (or with entity_refs that all return 0) still
    # abstains to UNKNOWN. The probe is the property guard against
    # this branch over-firing or being silently removed.
    # ── A CLASS HIT THAT CANNOT ANSWER IS NOT EVIDENCE THE ENTITY WAS UNDERSTOOD ────────
    #
    # RULED 2026-09-15, and it loosens the guard above by exactly one term. The original
    # condition was `not candidates` — the phone book fires only when class recall returned
    # NOTHING. Measured: "tell me about the wiring loom" with `entity_refs=['wiring loom']`
    # recalls `pcn#SustainmentNotice`, which is WRONG and non-empty, so the fan-out never
    # fired and engine-safety's provider — registered, discoverable, and able to resolve the
    # hazard — was never asked.
    #
    # That is the guard's OWN original defect one step over. Its comment records the first
    # one: the fan-out "ran only AFTER class recall succeeded — meaning when class recall
    # failed, it never fired." The fix handled the case that failed and left its sibling
    # inverted, which is a fix measured on one input.
    #
    # THE SIGNAL IS THE ONE THAT EXISTS TODAY. The ruled form was "no candidate cleared the
    # confidence floor" — and there is no floor to clear: every class candidate comes back
    # with `score: None` because hybrid search is running lexical-only, so the same three
    # classes answer three unrelated queries. A floor comparison would either never fire or
    # always fire. `_preempted_subject_is_unanswerable` is already computed two branches
    # down and needs no score: a class carrying NO VERB in the asked domains cannot answer
    # the question, whatever recall thought of it.
    #
    # THE PRECEDENCE RULE SURVIVES UNCHANGED, which is what makes this narrow rather than
    # blanket: an ANSWERABLE class hit still wins, and raw text with no `entity_refs` still
    # never reaches the phone book. When real scores exist the floor becomes a SECOND
    # condition beside this one, not a replacement.
    _recall_is_non_evidence = not candidates
    if candidates and request.entity_refs:
        _top_uri = str((candidates[0] or {}).get("uri") or "")
        _guard_domains = request.domains or (
            [request.domain] if request.domain else [])
        if _top_uri and await _preempted_subject_is_unanswerable(
            _top_uri, _guard_domains
        ):
            _recall_is_non_evidence = True
            print(
                f"[Engine O] class recall returned {_top_uri} which carries no verb in "
                f"domains={_guard_domains!r} — treating it as non-evidence and asking the "
                f"instance providers about names sha8={[sha8(r) for r in request.entity_refs or ()]}"
            )

    if _recall_is_non_evidence and request.entity_refs:
        for entity_ref in request.entity_refs:
            # The explain check above may have asked already, with these same arguments.
            instance_subject, instance_provenance = _names_looked_up.get(entity_ref) or await _resolve_instance(
                identifier=entity_ref, query=request.query,
                asked_domains=request.domains or ([request.domain] if request.domain else []),
                user_email=request.user_email, entitled_domains=list(request.domains or []),
            )
            instance_provenance["instance_identifier"] = entity_ref
            instance_provenance["llm_guess"] = None
            if instance_provenance.get("instance_match") in _PERSON_TOKEN_REFUSALS:
                return _session_expired_resolution(instance_provenance, retrieval_mode)
            # THE LABEL NAMES WHICH CONDITION FIRED. It was hard-coded
            # `class_recall_empty_fallback`, which was true while the only condition was an
            # EMPTY recall. This branch now also fires on a non-empty recall whose top class
            # cannot answer, and a reader of that provenance would have been told the recall
            # was empty when it was not — a precise, confident, wrong account of why the
            # phone book was asked.
            # AN EMPTIED POOL IS NOT AN EMPTY RECALL. When the admission rule emptied the
            # pool, recall found classes and none was admissible; say so.
            instance_provenance["preemption_path"] = (
                "class_recall_empty_fallback"
                if not candidates and _admission_trace is None
                else "class_recall_unanswerable_fallback"
            )
            if instance_subject is not None:
                # POST-PREEMPTION PRODUCTIVITY CHECK — site 1 of 2. BOTH preemption
                # returns need it: a check on one is silent by construction on the other,
                # and this branch is the one that fires when class recall found NOTHING,
                # so it is the LEAST likely to have a servable subject.
                # THE DOMAINS ARE COMPUTED ONCE AND NAMED, so the log line can print the
                # VALUE. It used to interpolate nothing and emit the expression's SOURCE
                # TEXT verbatim — `no verb in request.domains or ([request.domain] if
                # request.domain else [])` — because that fragment sits outside the
                # f-string's braces. A diagnostic that cannot say WHICH domains were
                # checked is why four abstaining cost questions reached a human as
                # "the cards are not routing".
                _checked_domains = request.domains or (
                    [request.domain] if request.domain else [])
                if await _preempted_subject_is_unanswerable(
                    instance_subject, _checked_domains
                ):
                    instance_provenance["abstention_reason"] = "no_compatible_verbs"
                    instance_provenance["unanswerable_subject"] = instance_subject
                    instance_provenance["domains_checked"] = _checked_domains
                    print(f"[Engine O] post-preemption check ABSTAINED: "
                          f"name sha8={sha8(entity_ref)} resolved to {instance_subject} which carries "
                          f"no verb in domains={_checked_domains!r}")
                    return SemanticResolutionResponse(
                        resolved_uri="UNKNOWN",
                        confidence_score=0.0,
                        reasoning=_unserved_subject_msg(entity_ref, instance_subject),
                        provenance=instance_provenance,
                        mode=retrieval_mode,
                    )
                _remember_named_thing(request, entity_ref, instance_subject)
                return SemanticResolutionResponse(
                    resolved_uri=instance_subject,
                    confidence_score=0.9,
                    reasoning=(
                        f"Routed via mesh:resolveInstance preemption "
                        f"(no class-recall candidates for query in domain "
                        f"{request.domain!r}; entity_ref={entity_ref!r} "
                        f"resolved by "
                        f"{instance_provenance.get('instance_provider')}, "
                        f"match={instance_provenance.get('instance_match')})."
                    ),
                    provenance=instance_provenance,
                    mode=retrieval_mode,
                )
        # All entity_refs returned no candidates — fall through.

    # Step 1.7: Ultimate Fallback (Prevents Restate infinite loops)
    if not candidates and _admission_trace is not None:
        # THE ADMISSION RULE EMPTIED THE POOL: abstain with the reason and the record, not
        # the "nothing found" message of a true empty recall. no_compatible_verbs is already
        # in the supervisor's closed set of Engine O abstention reasons.
        return SemanticResolutionResponse(
            resolved_uri="UNKNOWN", confidence_score=0.0,
            reasoning=_unadmitted_pool_msg(_unadmitted),
            provenance={"abstention_reason": "no_compatible_verbs",
                        "admission": _admission_trace,
                        **({"input_declared": _input_declared_trace} if _input_declared_trace is not None else {})},
            candidates=candidates, excluded=_gate_excluded, mode=retrieval_mode)
    # THE LOOKUP GAVE NOTHING AND RECALL FOUND ONLY REQUEST SHAPES (rev-c, 12-31). The gate stood
    # down and the request-shape rule emptied the pool, so recall was not empty: say what the rule
    # removed and record it, not "no classes found". Only this rule's removals are named; a class
    # the access gate took out above was never recorded and is neither named nor counted (saf).
    _shapes_removed_here = _removed_by_request_shape_rule(_gate_excluded)
    if not candidates and _shapes_removed_here:
        print(f"[Engine O] request-shape rule emptied the pool: removed "
              f"{[e['uri'] for e in _shapes_removed_here]} and nothing else was recalled")
        return SemanticResolutionResponse(
            resolved_uri="UNKNOWN", confidence_score=0.0,
            reasoning=_request_shapes_only_msg(_shapes_removed_here),
            excluded=_shapes_removed_here, mode=retrieval_mode)
    if not candidates:
        return SemanticResolutionResponse(
            resolved_uri="UNKNOWN",
            confidence_score=0.0,
            reasoning=f"No ontology classes found in Weaviate OR the RDF graph for domain {request.domain}.",
            mode=retrieval_mode,
        )

    # Step 1.8: THE CLASS LOOKUP BEFORE THE SUBJECT CALL, off unless set (see
    # `_subject_by_lookup_first`). Not when step 1.6 already asked the providers about these names.
    _first = None if _recall_is_non_evidence else await _subject_by_lookup_first(
        request, candidates, _names_looked_up)
    # The same check every preemption return makes (test_post_preemption_productivity). The
    # helper already required the subject to be answerable, so this is a second read of the
    # same set; if it disagrees, the subject call is made as before. This path never refuses.
    if _first is not None and await _preempted_subject_is_unanswerable(
        _first[0], request.domains or ([request.domain] if request.domain else [])
    ):
        _first = None
    if _first is not None:
        instance_subject, instance_provenance, entity_ref = _first
        instance_provenance["instance_identifier"] = entity_ref
        instance_provenance["llm_guess"] = None
        instance_provenance["preemption_path"] = "entity_ref_pre_call"
        if _input_declared_trace is not None:
            instance_provenance["input_declared"] = _input_declared_trace
        print(f"[Engine O] lookup before the subject call: name sha8={sha8(entity_ref)} decided "
              f"{instance_subject}; no subject model call")
        _remember_named_thing(request, entity_ref, instance_subject)
        return SemanticResolutionResponse(
            resolved_uri=instance_subject,
            confidence_score=0.9,
            reasoning=(
                f"Routed via mesh:resolveInstance before the subject call "
                f"(entity_ref={entity_ref!r} resolved by "
                f"{instance_provenance.get('instance_provider')}, "
                f"match={instance_provenance.get('instance_match')}; no offered class takes it "
                f"as a parameter, so no model call was made)."
            ),
            provenance=instance_provenance,
            candidates=candidates,
            excluded=_gate_excluded,
            mode=retrieval_mode,
        )

    # Step 2: Build BAML TypeBuilder
    tb = TypeBuilder()
    for cls in candidates:
        tb.OntologyClass.add_value(cls["uri"]).description(
            _enum_description(cls["label"], cls["description"])
        )

    # Step 3: Call BAML function with strictly constrained enum
    _call = {"query": request.query, "domain": request.domain,
             "baml_options": {"tb": tb, **routing_call_options("SUBJECT")}}
    if _STOP_AT_SUBJECT_CALL.get():
        raise _SubjectCallReady(_call, str(candidates[0].get("uri") or ""))
    try:
        result = await _early_subject_reply(request, _call)
        if result is None:
            result = await b.ClassifyDomainIntent(**_call)
    except Exception as exc:
        _failure_log.error("[Engine O] BAML classification failed: %s", failure(exc))
        raise HTTPException(
            status_code=502,
            detail=f"BAML classification failed: {failure_reason(exc)}",
        ) from exc

    # Step 4: Instance-resolution pre-step (Recipe v2).
    # If the LLM extracted a named-individual identifier, fan it out to
    # registered mesh:resolveInstance providers. A unanimous-class
    # answer OVERRIDES the LLM's guess; mixed/empty → LLM guess stands.
    identifier = getattr(result, "instance_identifier", None)
    if identifier:
        instance_subject, instance_provenance = await _resolve_instance(
            identifier=identifier,
            query=request.query,
            asked_domains=request.domains or ([request.domain] if request.domain else []),
            # The grant is `domains` ONLY. The legacy single `domain` defaults to None
            # and ranks; forwarding it as an entitlement would grant what nobody granted.
            user_email=request.user_email, entitled_domains=list(request.domains or []),
        )
        instance_provenance["instance_identifier"] = identifier
        instance_provenance["llm_guess"] = str(result.resolved_uri)
        if instance_provenance.get("instance_match") in _PERSON_TOKEN_REFUSALS:
            return _session_expired_resolution(instance_provenance, retrieval_mode)
        if _input_declared_trace is not None:
            instance_provenance["input_declared"] = _input_declared_trace
        if instance_subject is not None:
            # POST-PREEMPTION PRODUCTIVITY CHECK — site 2 of 2. This is the path the
            # engine-cost lane measured: 10 of 18 draws overridden onto fin:WBSElement.
            # `candidates` is carried into the abstention too, so the decision path can
            # still show the class contest that ran before the override.
            # Site 2 of 2 — same fix as site 1. A check on one is silent by construction
            # on the other, which is why both carry it.
            _checked_domains = request.domains or (
                [request.domain] if request.domain else [])
            if await _preempted_subject_is_unanswerable(
                instance_subject, _checked_domains
            ):
                instance_provenance["abstention_reason"] = "no_compatible_verbs"
                instance_provenance["unanswerable_subject"] = instance_subject
                instance_provenance["domains_checked"] = _checked_domains
                print(f"[Engine O] post-preemption check ABSTAINED: "
                      f"identifier sha8={sha8(identifier)} resolved to {instance_subject} which carries "
                      f"no verb in domains={_checked_domains!r}")
                return SemanticResolutionResponse(
                    resolved_uri="UNKNOWN",
                    confidence_score=0.0,
                    reasoning=_unserved_subject_msg(identifier, instance_subject),
                    provenance=_with_unread_mark(instance_provenance, result),
                    candidates=candidates,
                    excluded=_gate_excluded,
                    mode=retrieval_mode,
                )
            _remember_named_thing(request, identifier, instance_subject)
            return SemanticResolutionResponse(
                resolved_uri=instance_subject,
                confidence_score=max(result.confidence_score, 0.9),
                reasoning=(
                    f"Routed via mesh:resolveInstance "
                    f"(match={instance_provenance.get('instance_match')}, "
                    f"provider={instance_provenance.get('instance_provider')}). "
                    f"LLM guess: {result.resolved_uri}."
                ),
                provenance=_with_unread_mark(instance_provenance, result),
                # The class contest DID run before instance preemption
                # overrode it — carry the pool so the decision path can
                # show "LLM guessed X from these candidates; instance
                # resolution then overrode to Y".
                candidates=candidates,
                excluded=_gate_excluded,
                mode=retrieval_mode,
            )

        # STRUCTURAL ABSTENTION GATE (ADR-0026 abstention-gate arc).
        # The instance didn't resolve. Before this gate, we fell straight
        # through to the LLM's class guess (`result.resolved_uri`) — so
        # whether a query naming a NON-EXISTENT specific individual
        # (foo.bar.zzz_nope) abstained or got a confident-wrong class
        # answer rode on the LLM's sampling. The gate replaces that
        # LLM-mediated abstention with a deterministic decision over two
        # recorded facts: the identifier's FORM and the resolution
        # ``instance_match``. When it fires, we emit UNKNOWN (the router's
        # honest short-circuit) with an ACTIONABLE message — NOT another
        # LLM re-judgment. See [[project_abstention_gate_llm_mediated]].
        _abstain = _ir_abstention(
            identifier=identifier,
            instance_subject=instance_subject,   # None on this branch
            instance_match=str(instance_provenance.get("instance_match") or ""),
            resolves_out_of_domain=bool(
                instance_provenance.get("instance_resolves_out_of_domain")),
        )
        if _abstain in ("instance_not_found", _IR_OUT_OF_DOMAIN):
            instance_provenance["abstention_reason"] = _abstain
            return SemanticResolutionResponse(
                resolved_uri="UNKNOWN",
                confidence_score=0.0,
                reasoning=(
                    _ir_out_of_domain_msg(
                        identifier,
                        instance_provenance.get("instance_out_of_domain_domains"))
                    if _abstain == _IR_OUT_OF_DOMAIN
                    else _ir_not_found_msg(identifier)),
                provenance=_with_unread_mark(instance_provenance, result),
                candidates=candidates,
                excluded=_gate_excluded,
                mode=retrieval_mode,
            )

        # Gate did NOT fire: either a generic term the extractor
        # over-eagerly flagged (not instance-shaped → the class contest is
        # the right answer) or an infra non-answer (timeout/error/
        # no_providers — we didn't get a trustworthy "no", so we must not
        # tell the user "no provider knows it"). Keep the LLM's class guess,
        # but the phone-book did NOT confirm it — apply the recall-override
        # honesty guard so an override of strong recall reads as weak.
        _conf, _reason, _prov = _recall_override_guard(
            str(result.resolved_uri), result.confidence_score,
            candidates, result.reasoning, instance_provenance,
        )
        # RULED 2026-11-21: a refused claimant is recorded with why, so the weak path says
        # which match the gate turned away. Which subject is returned does not change.
        _rejected_note = _ir_rejected_match_note(instance_provenance)
        if _rejected_note:
            _reason = f"{_reason} {_rejected_note}".strip()
        return SemanticResolutionResponse(
            resolved_uri=str(result.resolved_uri),
            confidence_score=_conf,
            reasoning=_reason,
            provenance=_with_unread_mark(_prov, result),
            candidates=candidates,
            excluded=_gate_excluded,
            mode=retrieval_mode,
        )

    # Step 5: Return structured response (no identifier extracted).
    # This is the common class-contest path — the LLM picked
    # result.resolved_uri from `candidates`. Carry the full pool with
    # scores so the decision-path resolver stage can show the winner
    # AND the losers (the PROV-contamination diagnosis lived exactly
    # here: the winner was prov#Bundle at 0.66, and the losers-with-
    # scores are what made "contaminated pool" a glance).
    #
    # No phone-book ran (no identifier), so this is the LLM standing alone —
    # apply the recall-override honesty guard: if the LLM overrode a strong
    # vector-recall winner, discount + flag so it reads as the weak path.
    _conf, _reason, _prov = _recall_override_guard(
        str(result.resolved_uri), result.confidence_score,
        candidates, result.reasoning, None,
    )
    if _input_declared_trace is not None:
        _prov["input_declared"] = _input_declared_trace
    return SemanticResolutionResponse(
        resolved_uri=str(result.resolved_uri),
        confidence_score=_conf,
        reasoning=_reason,
        provenance=_with_unread_mark(_prov, result),
        candidates=candidates,
        excluded=_gate_excluded,
        mode=retrieval_mode,
    )


@app.post("/search_predicates", response_model=SearchPredicatesResponse)
async def search_predicates(request: SearchPredicatesRequest) -> SearchPredicatesResponse:
    """ADR-0009 Step F'.6: NL → predicate routing via Weaviate hybrid search.

    Weaviate is the only routing path. If the client is unreachable or
    the Predicate collection doesn't exist, this returns 503 so callers
    (gateway, supervisor) see a hard routing failure rather than a silent
    degradation. Engine startup-time concerns are doc-tools' problem —
    once an engine has registered to DataHub, the AITool sensor mirrors
    it into both Neo4j and Weaviate within seconds, so Weaviate being
    "cold" is a brand-new-cluster transient that self-heals.

    Scope semantics:
      * The scope is the verified caller's grant (`_bound`); no grant is `NO_GRANT`, which
        matches no domain. An empty list is unscoped here but is never what arrives.
      * Domain-agnostic predicates (``r.domains == []``) are always kept.
      * Domain-scoped predicates require at least one shared entry.
      * With ENABLE_AGENTIC_AUTH on, a predicate is returned only when the caller may see every
        class it names, input and output (`_can_view_class`). An authorizer that cannot answer is a 503.

    This endpoint is exclusively NL-driven.
    """
    request, _ = await _bound(request, route="search_predicates")
    # ADR-0015 Phase 1: capture timings + decision context for the
    # routing-decision audit log emit at the end of the handler.
    _total_t0 = time.perf_counter()
    _request_id = request.request_id or str(uuid.uuid4())
    await asyncio.to_thread(_require_predicate_collection_sync, user_email=request.user_email)

    # Defensive: domains arrive uppercase from the auth layer but a
    # mis-cased POST still scopes correctly.
    entitled = [d.upper() for d in (request.entitled_domains or [])]

    _search_t0 = time.perf_counter()
    hits = await _visible_predicate_search(
        request.query, _ClassView(request.user_email).viewable, route="search_predicates",
        entitled_domains=entitled, limit=request.limit, user_email=request.user_email,
    )
    _search_ms = int((time.perf_counter() - _search_t0) * 1000)

    if not hits:
        _emit_routing_decision(
            source=(request.audit_source or "user_request"),
            request_id=_request_id,
            user_id=request.user_email,
            sub_query=request.query,
            entitled_domains=entitled,
            candidates_raw=[],
            picked_engine=None,
            picked_verb=None,
            pick_score=None,
            pick_margin=None,
            fallback_reason="no_predicate_matched",
            search_ms=_search_ms,
            total_ms=int((time.perf_counter() - _total_t0) * 1000),
            endpoint="/search_predicates",
        )
        return SearchPredicatesResponse(
            found=False,
            reason=(
                f"No predicate matched query={request.query!r} under "
                f"entitled_domains={entitled}. Either no engine is "
                f"registered for what this NL describes, or no "
                f"domain-scoped engine serves it for this caller."
            ),
        )

    candidates = [
        PredicateCandidate(
            subject_uri=h["input_uri"],  # SPO: input concept = subject
            verb_type=h["verb_type"],
            verb_iri=h["verb_iri"],
            endpoint=h["endpoint"],
            output_uri=h["output_uri"],
            owner_persona=h["owner_persona"],
            domains=h["domains"],
            cost_class=h["cost_class"],
            requires_human_approval=h["requires_human_approval"],
            openapi_schema=None,  # not stored in Weaviate; retrieve from Neo4j when needed
            score=h["score"],
        )
        for h in hits
    ]

    # ADR-0015 Phase 1: emit the routing decision row. pick_margin is
    # top-1 minus top-2 absolute score; useful for the confidence-gating
    # follow-up but already valuable as drift telemetry.
    _top = hits[0]
    _second_score = hits[1]["score"] if len(hits) > 1 and hits[1].get("score") is not None else None
    _pick_score = _top.get("score")
    _pick_margin = (
        _pick_score - _second_score
        if _pick_score is not None and _second_score is not None
        else None
    )
    _emit_routing_decision(
        source=(request.audit_source or "user_request"),
        request_id=_request_id,
        user_id=request.user_email,
        sub_query=request.query,
        entitled_domains=entitled,
        candidates_raw=_routing_candidates_raw(hits),
        picked_engine=_top.get("endpoint"),
        picked_verb=_top.get("verb_iri"),
        pick_score=_pick_score,
        pick_margin=_pick_margin,
        fallback_reason=None,
        search_ms=_search_ms,
        total_ms=int((time.perf_counter() - _total_t0) * 1000),
        endpoint="/search_predicates",
    )

    return SearchPredicatesResponse(found=True, candidates=candidates)


# ---------------------------------------------------------------------------
# POST /classify_legacy_table
# ---------------------------------------------------------------------------
@app.post("/classify_legacy_table", response_model=TableClassificationResponse)
async def classify_legacy_table(request: LegacyTableDossier) -> TableClassificationResponse:
    """
    Ingests a Rich Context Dossier from Dagster and semantically maps 
    the legacy table to an IOF Ontology URI using Late Binding.
    """
    # 1. Search for candidates in Weaviate using the table name/metadata
    query_text = f"{request.table_name} {request.dba_comments}"
    candidates = await weaviate_hybrid_search(query=query_text, domain=request.domain, limit=15)
    
    # 1.5. COLD START FALLBACK -> If Weaviate is empty, read the RDF graph. Not for a blank domain:
    # that pool is empty because the scope matches nothing, and the graph read would replace the
    # blank name with MAINTENANCE.
    if not candidates and request.domain.strip():
        print("="*60)
        print(f"⚠️ [WARNING] WEAVIATE COLD START DETECTED: {request.domain}")
        print("⚠️ No vectors found. Falling back to raw SPARQL/RDF Graph.")
        print("⚠️ Action Required: doc-tools pipeline must sync ontologies into Weaviate.")
        print("="*60)
        
        rows = await execute_sparql(_SPARQL_MAINTENANCE_CLASSES, domain=request.domain)
        for row in rows:
            candidates.append({
                "uri": row.get("cls"),
                "label": row.get("label"),
                "description": row.get("definition") or ""
            })
            
    # 1.6. Ultimate Fallback
    if not candidates:
        return TableClassificationResponse(
            resolved_uri=None,
            confidence_score=0.0,
            reasoning=f"No active ontology classes found in Weaviate OR the RDF graph for domain {request.domain}."
        )

    # 2. Build BAML TypeBuilder
    tb = TypeBuilder()
    for cls in candidates:
        # Use the URI as the enum value for zero-hallucination selection
        tb.OntologyClass.add_value(cls["uri"]).description(
            _enum_description(cls["label"], cls["description"])
        )

    # 3. Ask the LLM to reason over the dossier with strict constraints
    try:
        result = await b.ClassifyLegacyTable(
            table_name=request.table_name,
            columns_schema=request.columns_schema,
            dba_comments=request.dba_comments,
            orm_class_name=request.orm_class_name,
            sample_data=request.sample_data,
            domain=request.domain,
            baml_options={"tb": tb}
        )
    except Exception as exc:
        _failure_log.error("[Engine O] BAML Table Classification failed: %s", failure(exc))
        raise HTTPException(status_code=502, detail=f"BAML Table Classification failed: {failure_reason(exc)}") from exc

    # 4. Return the structured decision
    return TableClassificationResponse(
        resolved_uri=str(result.resolved_uri) if result.resolved_uri else None,
        confidence_score=result.confidence_score,
        confidence_unread=_confidence_unread(result),
        reasoning=result.reasoning
    )


# ---------------------------------------------------------------------------
# POST /plan
# ---------------------------------------------------------------------------
_plan_logger = logging.getLogger("iagent.plan")


def _planner_unparseable_plan(request: PlanRequest) -> dict:
    """The plan served when the planner's answer cannot be parsed: one task holding the person's
    question, no persona (the zero-task passthrough's default awaits its own ruling), flagged."""
    return {
        "tasks": [{
            "sub_query": request.query,
            "target_persona": "",
            "tools_needed": [],
            "expected_output": "Direct response to the user's query.",
        }],
        "extracted_concepts": [],
        "reasoning": "",
        "domain": request.domain,
        "degraded": "planner_unparseable",
    }


@app.post("/plan")
async def plan_query(request: PlanRequest) -> dict:
    """
    Decompose a complex user query into a list of specific sub-tasks
    assigned to different personas using the LLM.
    """
    try:
        # INJECT active_personas HERE (view-function — see ADR-0009 Step E'), TWICE:
        # once as the ROSTER PROSE the prompt reads, and once as the VALUES of the
        # `PersonaTarget` dynamic enum the ANSWER IS PARSED AGAINST. Only the first
        # was supplied, and the second is not optional.
        #
        # `PersonaTarget` is declared `@@dynamic` with NO static members
        # (baml_shared/baml_src/contracts.baml). A call that ships no TypeBuilder hands
        # BAML an EMPTY enum, so `AgentTaskDefinition.target_persona` has no legal value
        # and EVERY task fails to parse. The model answers correctly — a live sandbox
        # trace shows it returning one well-formed `{"target_persona": "PORTFOLIO_LEAD"}`
        # task — and the parser then drops it, leaving `tasks: []` with `reasoning` and
        # `extracted_concepts` fully populated. The passthrough below fires and stamps
        # DATA_STEWARD on it.
        #
        # WHY IT SURVIVED: the shape is indistinguishable from a small model declining to
        # decompose, and the comment on that passthrough said exactly that. A wrong
        # explanation that fits is stickier than no explanation. The tell is in the
        # RENDERED PROMPT, not the response — `target_persona: ,` with nothing after the
        # colon, where the enum members should be listed.
        #
        # `/route_and_plan` further down builds this TypeBuilder correctly. This endpoint
        # is the one the supervisor actually calls, and it did not. Both reads come from
        # `fetch_active_personas` so the enum and the prose cannot disagree.
        tb = TypeBuilder()
        for persona_name in await fetch_active_personas():
            tb.PersonaTarget.add_value(persona_name).description(
                _LEGACY_PERSONA_PROMPTS.get(persona_name, "Persona-specific specialist.")
            )
        plan = await b.DecomposeQuery(
            raw_query=request.query,
            active_personas=await get_baml_persona_string(),
            baml_options={"tb": tb},
        )
        result = {**plan.model_dump(), "domain": request.domain}

        # ── THE QUESTION IS THE USER'S, BYTE FOR BYTE ───────────────────────────────────
        #
        # `DecomposeQuery` writes each task's `sub_query` freely, and it PARAPHRASES. Measured
        # 2026-09-05: "what is the capability path" came back as "Explain what a capability
        # path is, including its purpose and typical usage within system architecture or
        # capability modeling." The classifier was then handed a GLOSSARY question, honestly
        # refused it at 0.22 — no verb explains what a term means — and the card read "no verb
        # classified". Every gate and classifier downstream behaved correctly on a question
        # nobody asked.
        #
        # ENFORCED HERE RATHER THAN INSTRUCTED IN THE PROMPT. A model told not to paraphrase
        # still paraphrases, on the draws nobody is watching. Overwriting is a property of the
        # code; an instruction is a property of a good day.
        #
        # The model's phrasing is KEPT, as `model_phrasing`, because it is a real signal about
        # how the planner read the question — it is simply not the question. That is the whole
        # distinction this fixes: an implementation string became what a person read.
        _rewrites = 0
        for _task in (result.get("tasks") or []):
            if not isinstance(_task, dict):
                continue
            _written = str(_task.get("sub_query") or "")
            if _written != request.query:
                _task["model_phrasing"] = _written
                _rewrites += 1
            _task["sub_query"] = request.query
        if _rewrites:
            print(f"[Engine O] plan: {_rewrites} task(s) had their sub_query REWRITTEN by the "
                  f"planner and were reset to the user's phrase. The model's wording is kept "
                  f"on `model_phrasing` for observability, never as the query.")

        # ── Silent-degrade detection ────────────────────────────────────
        # Reject BAML responses that have NO content at all — empty
        # tasks AND empty extracted_concepts AND empty reasoning. That
        # combination doesn't occur on a working LLM: even a legitimate
        # gpt-oss reasoning-only response populates reasoning and
        # extracted_concepts when tasks=[]. All-three-empty indicates
        # the LLM was unreachable / misconfigured (LiteLLM returned 200
        # with malformed body, or the configured model produced
        # degenerate output) and BAML coerced the result into a
        # zero-valued model rather than raising.
        #
        # Without this check, the passthrough-synthesis below masks the
        # outage: empty tasks → synthesized passthrough → supervisor
        # fans out a vacuous task → Engine A fallback produces an
        # apologetic empty answer → final_payload arrives → UI marks
        # every stage green. The user sees "success" when nothing
        # actually happened. This is the silent-degrade composition
        # class (2026-06-25); the standing rule
        # [[feedback-verification-must-fail]] mandates positive-signal
        # detection of degradation, not success-by-default.
        if (
            not result.get("tasks")
            and not result.get("extracted_concepts")
            and not (result.get("reasoning") or "").strip()
        ):
            raise HTTPException(
                status_code=502,
                detail=(
                    "BAML DecomposeQuery returned an empty model "
                    "(tasks=[], extracted_concepts=[], reasoning=''). "
                    "The LLM appears unreachable or misconfigured — "
                    "the configured backend produced no usable output."
                ),
            )

        # ── Legitimate degraded passthrough ─────────────────────────────
        # ⚠️ THIS COMMENT USED TO BLAME THE MODEL, AND THAT WAS WRONG. It read:
        # "gpt-oss via Ollama (and similar reasoning-heavy small models) sometimes
        # populates reasoning + extracted_concepts but leaves tasks=[]". Measured on
        # the sandbox cluster 2026-08-31, that never happened: the model returned a
        # well-formed task every time and the EMPTY `PersonaTarget` enum above discarded
        # it. `tasks=[]` was deterministic, not occasional, and this branch fired on
        # 100% of calls — stamping DATA_STEWARD on every query the fleet ever planned.
        #
        # The branch is KEPT, because a genuinely task-less response is still possible
        # and spawning nothing is still worse. But it is now a fallback rather than the
        # only path, and `degraded` in a response is now real signal about the model
        # instead of a constant. If you see it on every call again, suspect the
        # TypeBuilder before you suspect the LLM.
        #
        # STILL OPEN: DATA_STEWARD is a hardcoded guess and a wrong one for most
        # domains. Left as-is deliberately — changing it is a routing change and wants
        # its own ruling, not a ride-along on a wiring fix.
        #
        # Synthesizing a single passthrough task keeps the
        # supervisor's dynamic_tasks.map() from spawning nothing. The
        # `degraded` flag lets downstream callers (supervisor, gateway)
        # know this is the degraded path rather than a normal plan —
        # callers can surface a "partial confidence" signal in the
        # final UI rather than rendering an empty answer as full
        # success. The flag is the architectural-follow-up hook for
        # the gateway's banked `pipeline_warn` (see
        # [[silent-degrade-composition]]); for now it rides through
        # the response unused, but the contract is in place.
        if not result.get("tasks"):
            result["tasks"] = [{
                "sub_query": request.query,
                "target_persona": "DATA_STEWARD",
                "tools_needed": [],
                "expected_output": "Direct response to the user's query.",
            }]
            result["degraded"] = "synthesized_passthrough_zero_tasks"
        return result
    except HTTPException:
        # Pass through our deliberate 502 (silent-degrade detection)
        # without rewrapping it.
        raise
    except BamlValidationError as exc:
        # The planner answered in prose, not in the contract's shape: one degraded task holding
        # the person's question, never a failed run. DecomposeQuery is the only BAML call in this
        # try. The exception's str carries the system prompt, the persona roster and the raw
        # output, so it is never interpolated or logged: the class name is the whole record.
        _plan_logger.warning("plan: planner answer unparseable (%s)", type(exc).__name__)
        return _planner_unparseable_plan(request)
    except Exception as exc:
        # The class only, whatever the error: a BAML error's str carries the prompt and roster.
        raise HTTPException(
            status_code=502,
            detail=f"BAML decomposition failed: {type(exc).__name__}",
        ) from exc


# ---------------------------------------------------------------------------
# POST /fill_slots — what the SPEAKER named, once the verb is known
# ---------------------------------------------------------------------------
#
# THE LAST JOIN of the slot pipeline. Routing decides WHICH verb; this decides what
# that verb was asked to be called WITH. Before it existed every verb ran on its
# signature defaults, and the seeded question "where is funding short by initiative"
# returned eleven ORGANISATIONS — rendering cleanly, with clean provenance, and with no
# surface on which a reader could notice.
# See docs/plans/slots-are-extracted-then-dropped-at-dispatch.md.
#
# WHY HERE AND NOT IN /route_intent, which is where the original ruling put it: that
# endpoint receives ONLY the query. ADR-0009 Step F'.6 deliberately removed
# `candidate_verb` — an LLM-extracted verb is a lossy intermediate when
# /search_predicates runs hybrid over the raw query — so at /route_intent time there is
# no verb, no declarations, and nothing to fill against. The supervisor calls this AFTER
# it has resolved a predicate, which is the first moment the phrase and the verb are
# both in hand. See docs/plans/the-slot-filler-belongs-where-the-verb-is-known.md.


class FillSlotsRequest(BaseModel):
    query: str
    verb_iri: str
    #: The verb's own declarations, as `mesh_slots` carries them: either the JSON string
    #: the graph holds or an already-decoded list. The CALLER supplies them rather than
    #: this service re-reading the graph, because the supervisor already holds the
    #: predicate it resolved and a second read could disagree with the first.
    #: `object`, not `Any`: this module uses `from __future__ import annotations` and
    #: imports nothing from `typing`, because Pydantic v2 cannot resolve those names as
    #: forward refs — the same reason the model further down documents using `str = ""`
    #: over `Optional[str]`. The first draft used `Any` and every request raised
    #: PydanticUserError at model-build time. Builtin generics (`list[str]`, `dict`) are
    #: fine; names imported from `typing` are not.
    declarations: object = None
    #: THE CALLER'S ACTING DOMAINS, forwarded so the resolver fan-out can demote providers
    #: outside them. `_resolve_instance` has taken `asked_domains` all along and `fill_slots`
    #: never passed it, so `asked_domains=[]` reached the fan-out on every request and the
    #: demotion never ran — a correct mechanism with a wire nobody connected (R-076).
    #:
    #: MEASURED 2026-09-18. A COST_ANALYST asking "how concentrated is purchasing on lot 4"
    #: had engine-o's SUSTAINMENT resolver answer alongside engine-cost, because nothing told
    #: the fan-out the caller was in PRODUCTION_COST. Two claimants, two classes,
    #: `ambiguous_in_domain` on a question with one exact match, and the lot slot never bound.
    #:
    #: DEFAULTS TO EMPTY, which is today's behaviour exactly: a caller that sends nothing gets
    #: an unscoped fan-out, as before. This restores an intended behaviour rather than
    #: inventing one — the demote logic, its `demoted` reporting and its comment all predate
    #: this line.
    acting_domains: list = []
    #: THE CLASS `/resolve` ROUTED THIS QUESTION TO, forwarded by the supervisor from the same
    #: `telemetry["subject_uri"]` it already logs. `str = ""`, not `Optional[str]` — see the
    #: comment on `declarations` above. Empty is today's behaviour: the DOCS pool gate below
    #: falls back to `_acts_in_docs` alone.
    subject_uri: str = ""
    #: THE PERSON ASKING, forwarded with `acting_domains` to every `mesh:resolveInstance`
    #: provider so a provider holding origin-scoped instances can gate on who asked (2026-10-10,
    #: gov's origin-at-read report). `/resolve` has carried it since ADR-0025; `/fill_slots`
    #: never did. Empty is an explicit "no caller", which a gating provider must refuse on.
    user_email: str = ""


class FillSlotsResponse(BaseModel):
    #: Parameter name -> value. `{}` is the common and honest case.
    slots: dict = {}
    confidence: float = 0.0
    #: True when the model's confidence could not be read and stands at 0.5 (readable_confidence.py).
    #: A reply that carries it never seeds a workflow step.
    confidence_unread: bool = False
    reasoning: str = ""
    #: Names the model offered that were NOT accepted, with the reason. Surfaced rather
    #: than swallowed: a dropped slot is a question the system did not answer as asked,
    #: and the whole finding this endpoint closes was about that happening in silence.
    refused: list[str] = []
    #: The same refusals, STRUCTURED: `{"name", "reason", "spoken"}`. Additive; `refused` stays as the prose.
    #: A `not_on_list` record never carries the declared values (vocabulary the person may not see).
    refusals: list[dict] = []
    #: PER-SLOT RESOLUTION OUTCOME for slots that name a referent, keyed by slot name:
    #: `{"outcome": exact|fuzzy|mixed|not_specific|empty|not-attempted,
    #:   "spoken": "Aurora", "instance_id": "S1", "candidates": [...]}`.
    #:
    #: THREE-VALUED, NEVER PASS-THROUGH-ON-FAILURE. An unresolvable name left in `slots`
    #: as the raw string is INDISTINGUISHABLE at the dispatch point from a successful
    #: fill: the supervisor sees a value, dispatches, and the engine 422s. The `ask`
    #: disposition — whose trigger is a spoken-mandatory slot ABSENT after filling —
    #: cannot fire on a slot that is present and wrong. So an unresolved referent is
    #: removed from `slots` and reported here instead.
    #:
    #: CANDIDATES ARE KEPT even though nothing consumes them yet. A `fuzzy` or `mixed`
    #: outcome is holding exactly the options a disambiguation ask would offer, and
    #: `resolveInstance` is the only source of such a menu that exists today (enumeration
    #: does not). Discarding them at this boundary would leave the elicitation lane with
    #: no option source for the one case it can otherwise answer.
    resolution: dict = {}


#: Kinds the ROUTE supplies. Never shown to the model — see `_slot_spec`.
_ROUTE_SUPPLIED_KINDS = frozenset({"handle", "ceremony"})

#: This module has no module-level `logger`; the first draft of /fill_slots used one and
#: would have raised NameError inside its own failure branches — the ones that exist so a
#: bad model reply degrades to defaults rather than 500-ing the route. Caught by AST scope
#: check, not by a test, because no test enters those branches.
_slots_logger = logging.getLogger("iagent.slots")


def _decode_declarations(raw: Any) -> list[dict]:
    """Mirror of iagent_pure.slot_acceptance.decode_declarations.

    Mirrored rather than imported because this service does not ship `iagent_pure`, and
    it is stdlib-only by that package's rule anyway. `list()` on the JSON string the
    graph holds would yield one entry PER CHARACTER — the same container-traded-for-
    elements defect that produced "422 unknown fiscal period(s): F, Y, 2, 6, -, Q, 4".
    """
    if raw is None or raw == "":
        return []
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return []
    if not isinstance(raw, list):
        return []
    return [d for d in raw if isinstance(d, dict) and d.get("name")]


def _is_empty_slot_value(value: Any) -> bool:
    """Mirror of iagent_pure.slot_acceptance.is_empty_value, for the reason above: None, a
    blank string, or an empty collection names nothing; `0` and `False` are answers."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        return not value
    return False


def _bound_value(decl: dict, cand: dict) -> str:
    """What a slot receives for a resolved candidate. Mirror of iagent_pure.slot_disposition.bound_value.

    A slot declaring `binds: identifier` wants the bare identifier the caller's words matched
    (`matched_on`), falling back to `instance_id` when the provider set none. Every other slot
    gets the `instance_id`, as before. The IRI stays in `resolution` for provenance.
    """
    if (decl or {}).get("binds") == "identifier":
        return str(cand.get("matched_on") or cand.get("instance_id") or "")
    return str(cand.get("instance_id") or "")


def _anchor_period(declarations: list[dict], today: str = "") -> str:
    """Which fiscal period contains today — the ANCHOR that makes "this quarter" answerable.

    DERIVED FROM THE DECLARATION'S OWN CALENDAR, never from a copy. `period_end` rides on
    every period slot precisely so this can be computed without a second fiscal table, which
    would be the two-registries shape and would drift the first time a fiscal year moved.

    The anchor is the EARLIEST period whose end date is not before today. Returns "" when no
    period slot is declared, when the calendar is absent, or when today falls outside it —
    and "" is an honest answer that the prompt is told to treat as "resolve nothing", rather
    than a nearest-period guess. A wrong anchor silently rescopes every relative question.
    """
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    boundaries: dict[str, str] = {}
    for d in declarations:
        if d.get("period_end"):
            boundaries = dict(d["period_end"])
            break
    if not boundaries:
        return ""
    for label, end in sorted(boundaries.items(), key=lambda kv: kv[1]):
        if end >= today:
            return label
    return ""


def _slot_spec(declarations: list[dict]) -> tuple[str, dict[str, dict]]:
    """Render the SPOKEN slots as a prompt spec, and return the lookup for validation.

    ROUTE-SUPPLIED SLOTS ARE NOT SHOWN. `baseline_state`, `ops`, `scenario_name` and
    friends are resolved by the dispatcher from the store; a caller who can name them is
    not parameterising a question, they are supplying the evidence the answer is computed
    from. The guard downstream refuses them regardless — not offering them means they
    cannot be offered back, which is defence in depth rather than a substitute for it.
    """
    spoken = [d for d in declarations if d.get("kind") not in _ROUTE_SUPPLIED_KINDS]
    lines = []
    for d in spoken:
        bits = [f"- {d['name']} ({d.get('type') or 'str'})"]
        if d.get("required"):
            bits.append("REQUIRED")
        if d.get("values"):
            # The verb's OWN vocabulary, read out of its signature's Literal — so the
            # model is choosing from what the code accepts, not from what it can imagine.
            bits.append("one of: " + ", ".join(str(v) for v in d["values"]))
        if d.get("referent"):
            # NAME IT AS THE SPEAKER SAID IT. This slot holds an opaque id and the model has
            # no way to know which id; a separate resolver does. Left unsaid, the model
            # renders an id-SHAPE from the name — `order_to_cash` for "Order to Cash" — which
            # is neither the id nor the words anyone said, and which cost a live regression:
            # the resolver scored it 0.0 against its own label and the slot came back
            # unresolved. Passing the words through is what lets the resolver do its job.
            bits.append("give the NAME exactly as the speaker said it, not an id or an "
                        "id-like rendering of it; the system resolves names to ids")
        if d.get("default") is not None:
            bits.append(f"defaults to {d['default']!r} if the speaker says nothing")
        lines.append("  ".join(bits))
    return ("\n".join(lines) or "(this operation takes no parameters)"), {
        d["name"]: d for d in spoken
    }


#: One `key: value` pair of a flat map that was turned into a string: an identifier key, then the
#: value up to the next pair or the end.
_STRINGIFIED_PAIR = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*?)\s*$", re.DOTALL)


def _parse_slots_reply(text: Any) -> Any:
    """`slots_json` as JSON, or as the one other form measured on the wire. Raises ValueError otherwise.

    MEASURED 2026-11-16 (rehearsal, "where is part 5530-182 used as built"): the model's reply
    held `"slots_json": {"configuration": "as_built"}`, an OBJECT where the contract declares a
    string. The parser turned that object into the string `{configuration: as_built}`. That
    string is not JSON, so this endpoint returned no slots, the verb ran on its default
    (`as_designed`), and an `as_built` question was answered with as-designed rows and no word
    that it had been substituted.

    The second form accepted here is exactly that: a FLAT map of identifier keys to scalar values.
    Each value is read as JSON when it is valid JSON (a number, true/false, null or a quoted
    string), and kept as the bare string otherwise. Anything nested, any piece without a key, or a
    key named twice still raises, because the reader cannot tell where such a value ends. A slot
    that arrives here still goes through the same acceptance checks below as a JSON one does.
    """
    if text is None or text == "":
        return {}
    if not isinstance(text, str):
        raise TypeError(f"slots_json is a {type(text).__name__}, not a string")
    try:
        return json.loads(text)
    except ValueError:
        pass
    body = text.strip()
    if not (body.startswith("{") and body.endswith("}")):
        raise ValueError("neither JSON nor a stringified flat map")
    inner = body[1:-1].strip()
    if not inner:
        return {}
    if any(ch in inner for ch in "{}[]\"'"):
        raise ValueError("a stringified map with nested or quoted values is not read")
    out: dict[str, Any] = {}
    for piece in inner.split(","):
        m = _STRINGIFIED_PAIR.match(piece)
        if m is None or not m.group(2):
            raise ValueError(f"not a key: value pair: {piece!r}")
        key, value = m.group(1), m.group(2)
        if key in out:
            raise ValueError(f"key named twice: {key!r}")
        try:
            out[key] = json.loads(value)
        except ValueError:
            out[key] = value
    return out


class _KnownSlot(BaseModel):
    """What the slots model call would have returned, when there was no need to make it."""
    slots_json: str
    confidence: float = 0.9
    reasoning: str = ""


def _forget_named_thing(request: ResolveRequest) -> None:
    """Drop what an earlier ask of the same words kept. `/resolve` calls this before it decides
    anything, so no path out of it leaves an older answer for `/fill_slots`."""
    if _short_reuse.flag_on("IAGENT_ROUTING_SKIP_KNOWN_SLOT"):
        key = _asker_key(request.user_email, request.domains, request.query)
        if key is not None:
            _NAMED_THINGS.take(key)


def _remember_named_thing(request: ResolveRequest, name: str, class_uri: str) -> None:
    """Keep the ONE thing this question names for `/fill_slots`. Nothing is kept when intent or
    the subject call heard any other name: which of two names a slot takes is the model's to say."""
    if not _short_reuse.flag_on("IAGENT_ROUTING_SKIP_KNOWN_SLOT"):
        return
    key = _asker_key(request.user_email, request.domains, request.query)
    heard = {str(n).strip().casefold() for n in (name, *request.entity_refs) if str(n).strip()}
    if key is not None and len(heard) == 1:
        _NAMED_THINGS.put(key, (name, class_uri), _short_reuse.NAMED_THING_TTL_S)


async def _known_slot(request: FillSlotsRequest, by_name: dict[str, dict]) -> _KnownSlot | None:
    """The slots reply without a model call, or None: ask the model.

    Not None only when `IAGENT_ROUTING_SKIP_KNOWN_SLOT` is on, the verb declares exactly ONE
    spoken slot, that slot takes one thing of a declared kind, and `/resolve` found, for this same
    asker and question, one named thing of that kind. It gives the NAME, as the model does: the
    acceptance and the resolving below run unchanged and put the value in the slot's own form."""
    if not _short_reuse.flag_on("IAGENT_ROUTING_SKIP_KNOWN_SLOT") or len(by_name) != 1:
        return None
    (slot, decl), = by_name.items()
    referent = decl.get("referent")
    if (not referent or decl.get("values") or decl.get("narrowed_by")
            or str(decl.get("type") or "").startswith(("list[", "set[", "tuple["))
            or _docs_pool_applies(request.acting_domains, request.subject_uri)):
        return None
    key = _asker_key(request.user_email, request.acting_domains, request.query)
    found = _NAMED_THINGS.get(key) if key is not None else None
    if found is None:
        return None
    name, class_uri = found
    if class_uri != referent:
        chained = await _attach_class_chains(
            [{"instance_id": name, "class_uri": class_uri}], caller=request.user_email)
        if not any(referent in (c.get("class_chain") or []) for c in chained):
            return None
    return _KnownSlot(slots_json=json.dumps({slot: name}),
                      reasoning=f"{name!r} is the one thing the question names and {slot} is the "
                                "verb's one spoken parameter; no model call was made")


@app.post("/fill_slots", response_model=FillSlotsResponse)
async def fill_slots(request: FillSlotsRequest):
    """Extract the parameters the speaker named, for an already-routed verb.

    HONEST-EMPTY ON EVERY FAILURE. No declarations, an unparseable model reply, or a
    model error all return `{}` — which is exactly the pre-slot behaviour (the verb runs
    on its defaults). This endpoint must never be able to make routing worse than it was
    before it existed, so it degrades to the old behaviour rather than to an exception.
    """
    request, _ = await _bound(request, route="fill_slots", grant_field="acting_domains")
    # THIS VERB ANSWERS FOR A PERSON. Two rulings: Chris, 2026-10-10 (b) -- "scripts and
    # restate_analyst send a real test persona or get refused -- a domains list is never an
    # entitlement"; architect, 2026-10-14 -- "a svc: literal counts as absent in every arm, same
    # as blank; a service identity is never a person." Chris, 2026-10-16: "Battery scripts:
    # /fill_slots refuses no-person callers in 190 -- your PR, same shape as #59." The census
    # (tests/security/test_every_engine_o_caller_is_classified.py) names the callers now refused:
    # rows 15/16 (scripts/elicitation_battery.py, scripts/slot_fill_battery.py, NO_PERSON); row 2
    # (the supervisor, TOKEN) carries a person. REFUSED: blank, whitespace, absent and a `svc:`
    # head. Nothing is resolved, enumerated or sent. The body copies safety's `no_person`
    # (safety_agent/main.py, `except measures.NoPerson`) so the fleet has one shape. A refusal is
    # NOT the honest-empty `{}` below: the caller is told why it got nothing.
    if not _origin_entitlement.is_person(request.user_email):
        return JSONResponse(status_code=422, content={
            "error": "no_person",
            "message": "this verb answers for a person; the caller carries none",
            "fn": "fill_slots"})
    declarations = _decode_declarations(request.declarations)
    spec, by_name = _slot_spec(declarations)
    if not by_name:
        # Nothing spoken is fillable — every declared slot is route-supplied, or the verb
        # was never projected. Do not spend a model call to be told nothing.
        return FillSlotsResponse(reasoning="verb declares no spoken parameters")

    filled = await _known_slot(request, by_name)
    if filled is not None:
        print(f"[Engine O] fill_slots: model call skipped for {request.verb_iri}, its one slot is known")
    try:
        # THE ANCHOR. Empty when nothing declares a calendar, and the prompt treats empty as
        # "resolve no relative period" — so a verb with no period slot is unaffected and a
        # missing calendar degrades to the pre-anchor behaviour rather than to a guess.
        anchor = _anchor_period(declarations)
        _slots_kw = {}
        if _slots_opts := routing_call_options("SLOTS"):
            _slots_kw["baml_options"] = _slots_opts
        if filled is None:
            filled = await b.FillVerbSlots(
                question=request.query,
                verb=request.verb_iri,
                slot_spec=spec,
                today=anchor or "unknown",
                **_slots_kw,
            )
    except Exception as exc:  # noqa: BLE001 — degrade to defaults, never 500 the route
        _slots_logger.warning("fill_slots: model call failed for %s: %s", request.verb_iri, failure(exc))
        return FillSlotsResponse(reasoning=f"slot extraction unavailable: {failure_reason(exc)}")

    try:
        raw = _parse_slots_reply(filled.slots_json)
    except (ValueError, TypeError):
        _slots_logger.warning(
            "fill_slots: %s returned unparseable slots_json, length=%d sha8=%s",
            request.verb_iri, len(filled.slots_json or ""), sha8(filled.slots_json or ""),
        )
        return FillSlotsResponse(confidence=filled.confidence, confidence_unread=_confidence_unread(filled),
                                 reasoning="model returned unparseable slots")
    if not isinstance(raw, dict):
        return FillSlotsResponse(confidence=filled.confidence, confidence_unread=_confidence_unread(filled),
                                 reasoning="model returned a non-object")

    # ACCEPTANCE, here as well as at the supervisor. Not redundant: this is the layer
    # that can say WHICH name the model invented, and saying so is the point — the
    # finding this endpoint closes was a parameter vanishing without a word anywhere.
    accepted: dict[str, Any] = {}
    refused: list[str] = []
    refusals: list[dict] = []
    for name, value in raw.items():
        decl = by_name.get(name)
        if decl is None:
            refused.append(f"{name} (not declared by {request.verb_iri})")
            refusals.append({"name": name, "reason": "undeclared", "spoken": value})
            continue
        if decl.get("kind") == "spoken-mandatory" and _is_empty_slot_value(value):
            # A REQUIRED SLOT NEVER TAKES THE SAFE-EMPTY VALUE. Accepted, `""` is PRESENT, and
            # the supervisor's `ask` fires only on an ABSENT mandatory slot; on a referent slot
            # it would go on to `resolveInstance("")`, whose `empty` is an ABSTAIN, not an ask.
            # Left absent with no resolution, the disposition asks for it (`slot-unfilled`).
            refused.append(f"{name}={value!r} (required; empty is never its answer, so it is asked)")
            refusals.append({"name": name, "reason": "required_empty", "spoken": value})
            continue
        values = decl.get("values")
        if values:
            offered = value if isinstance(value, list) else [value]
            if any(v not in values for v in offered):
                refused.append(f"{name}={value!r} (not one of {values})")
                refusals.append({"name": name, "reason": "not_on_list", "spoken": value})
                continue
        declared_type = str(decl.get("type") or "")
        if declared_type.startswith(("list[", "set[", "tuple[")) and isinstance(value, str):
            # Refused, not coerced: wrapping as [value] is a guess, and the guess is
            # wrong the moment a speaker names two periods.
            refused.append(f"{name}={value!r} (needs {declared_type}, got a bare string)")
            refusals.append({"name": name, "reason": "bare_string_for_list", "spoken": value})
            continue
        accepted[name] = value

    if refused:
        # `refused` is the reply's and repeats what the caller said; the log gets its hash.
        _slots_logger.warning("fill_slots: %s refused %s", request.verb_iri, "; ".join(
            f"{r['name']} ({r['reason']}) sha8={sha8(str(r['spoken']))}" for r in refusals))

    docs_read_memo: dict = {}  # this request's page-read answers (one directory check per IRI)

    # ── RESOLVE REFERENTS ────────────────────────────────────────────────────────
    # A slot declaring `referent` holds an opaque id, and a speaker says "the Aurora
    # site". The model has no way to know that is `S1`; `mesh:resolveInstance` does, and
    # has since before this endpoint existed — four providers, a fan-out and a scoring
    # gate. Engine P was simply not one of the providers until now.
    resolution: dict[str, Any] = {}

    # THE DOCS SUBJECT POOL, for a slot the speaker did not name. "how do I add an engine" is
    # ABOUT its subject, and a model that extracts nothing for `subject` would leave the one slot
    # `mesh:explain` needs unfilled, so under DOCS the whole question is scored against the
    # pages. A spoken value takes the loop below, which tries the spoken words first.
    if _docs_pool_applies(request.acting_domains, request.subject_uri):
        for name, decl in by_name.items():
            if name in accepted or not _docs_pool_accepts(decl.get("referent")):
                continue
            bound = await _bind_docs_slot("", request.query, docs_read_memo)
            if bound is not None:
                accepted[name] = _bound_value(decl, bound)
                resolution[name] = bound

    # A NARROWED SLOT RESOLVES LAST. Its scoped bind below reads the narrowing slots' RESOLVED
    # ids (`lot` is itself a referent), and the model's key order is not a contract. Stable
    # sort: every other slot keeps the order it had.
    for name in sorted(accepted, key=lambda n: bool((by_name.get(n) or {}).get("narrowed_by"))):
        decl = by_name.get(name) or {}
        referent = decl.get("referent")
        if not referent:
            continue
        if name in resolution:
            continue  # bound by the DOCS pool above, from the question
        spoken_value = accepted[name]
        if not isinstance(spoken_value, str):
            continue

        # A SLOT THAT ACCEPTS A PAGE, ASKED IN DOCS, BINDS FROM THE PAGES. The fan-out below
        # cannot serve it: no provider knows a DocPage, and a universal referent turns every
        # class it does find into `wrong_class`. No page winning falls through to the fan-out.
        if _docs_pool_applies(request.acting_domains, request.subject_uri) and _docs_pool_accepts(referent):
            bound = await _bind_docs_slot(spoken_value, request.query, docs_read_memo)
            if bound is not None:
                accepted[name] = _bound_value(decl, bound)
                resolution[name] = bound
                continue

        # A SLOT NARROWED BY ANOTHER BINDS FROM ITS SCOPED MENU. MEASURED 2026-10-03 (roll #16
        # census, lot-3 vintage row): `rate_vintage` gained a referent at bcaf2455 so its chips
        # could be lot-scoped, and from then on a correct read ("2021-02-01") went through the
        # fan-out below, which matches CLASS-WIDE ids of the form `<fy>-<vintage>` — a bare
        # vintage can never equal one. Outcome `empty`, slot removed, and the ask offered the
        # very value the model had already read. The scoped enumeration is the one list in the
        # form the slot accepts, so a spoken value that IS a member binds from it; anything
        # else falls through to the old path and asks.
        narrowed_by = [str(n) for n in (decl.get("narrowed_by") or [])]
        scoped_miss: dict | None = None  # the lot's own list when the spoken value is not in it
        if narrowed_by and all(accepted.get(n) not in (None, "") for n in narrowed_by):
            scoped = await _bind_from_scope(
                referent, spoken_value, {n: str(accepted[n]) for n in narrowed_by}, narrowed_by,
                user_email=request.user_email, entitled_domains=list(request.acting_domains or []),
            )
            if scoped is not None and scoped.get("outcome") == "not_in_scope":
                scoped_miss = scoped
            elif scoped is not None:
                accepted[name] = _bound_value(decl, scoped)
                resolution[name] = scoped
                continue

        # DELIBERATELY UNSCOPED. This path builds a MENU of what anything knows by that
        # name, and the comment below already rules that candidates are not filtered by the
        # slot's referent class for the same reason. Scoping here would hide the very
        # cross-domain match a person needs to see when disambiguating.
        _subject, prov = await _resolve_instance(
            spoken_value, request.query, asked_domains=list(request.acting_domains or []),
            user_email=request.user_email, entitled_domains=list(request.acting_domains or []),
        )
        outcome = str(prov.get("instance_match") or "empty")
        if outcome in _PERSON_TOKEN_REFUSALS:
            # NOT a slot outcome: `slot_disposition` knows neither ASK nor ABSTAIN for it and
            # would fall through to a menu built for nobody. The whole call is refused.
            raise HTTPException(status_code=401, detail={
                "reason": outcome,
                "message": _PERSON_TOKEN_REFUSAL_DETAIL[outcome]})
        # ALL candidates, UNFILTERED, and deliberately so. The first draft filtered them
        # by the slot's referent class — which would have emptied the list for exactly the
        # case that most needs a menu: "the ERP Modernization project" resolves to an
        # Initiative, so a Project-filtered list is empty and the disambiguation ask has
        # nothing to offer. `resolveInstance` resolves but does not enumerate, so these
        # are the ONLY menu source that exists today; discarding them here would leave the
        # elicitation lane with none. The class rides on each candidate, so a consumer that
        # wants only same-class options can filter — a consumer cannot un-discard.
        cands = list(prov.get("instance_top_candidates") or [])
        # `decide()` only populates `instance_top_candidates` on the `mixed` branch — an
        # exact or fuzzy match reports the winner in flat provenance fields instead. So the
        # menu was empty in exactly the case that most needs one: "the ERP Modernization
        # project" resolves cleanly to I1 and is then type-rejected, and a disambiguation
        # ask offering nothing is an elicitation with no options. Synthesised from the
        # winner so every non-empty outcome carries at least the candidate it found.
        if not cands and prov.get("instance_id"):
            cands = [{
                "instance_id": prov.get("instance_id"),
                "class_uri": _subject or "",
                "label": prov.get("instance_label", ""),
                "score": prov.get("instance_score", 0.0),
                **({"matched_on": prov["instance_matched_on"]} if prov.get("instance_matched_on") else {}),
            }]

        # Ruling 3: the chain rides on each candidate so the pure consumer can admit a subclass.
        # Attached HERE (once), before the referent compares below, which read it.
        cands = await _attach_class_chains(cands, caller=request.user_email)

        def _in_referent(c: dict) -> bool:
            # RULED 2026-10-15: a candidate of a SUBCLASS of the referent is the referent's
            # kind. `class_chain` is [own class, ancestors]; absent, only the exact compare.
            return bool(referent) and (
                str(c.get("class_uri") or "") == referent
                or referent in (c.get("class_chain") or [])
            )

        # TYPE-CHECKED AGAINST THE SLOT'S DECLARED CLASS. A name can resolve perfectly and
        # still be the wrong KIND of thing: "the ERP Modernization project" resolves to
        # initiative I1, and `project_id` wants a Project. Filling it would be a resolution
        # success and a dispatch failure — the worst combination, because everything
        # upstream looks healthy.
        resolved_id = prov.get("instance_id") if prov.get("instance_resolved") else None
        resolved_class = prov.get("instance_class_uri") or _subject

        # ── THE REFERENT IS THE DISCRIMINATOR WHEN BINDING ──────────────────────────────
        #
        # MEASURED 2026-09-15. "the chafed wiring loom hazard" extracts to `wiring loom`,
        # and at that width the fan-out returns CSI-5001 at 0.70 and HAZ-1001 at 0.70 — a
        # TIE ACROSS TWO CLASSES, with nothing in either engine's scoring able to separate
        # them. Whichever the fan-out picked, the type check below rejected half the time as
        # `wrong_class`, and the slot went unfilled WITH THE RIGHT ANSWER IN THE CANDIDATE
        # LIST. The `banana 4` shape one layer over: a token generic enough to be a word in
        # two vocabularies.
        #
        # **IT IS NOT A TIE FOR THIS SLOT.** `draftRiskAssessment.hazard_id` declares
        # `safety:Hazard`; the slot already said which class it wants, and the declaration is
        # exactly the discriminator the scorers lack. So the bind is chosen from the
        # referent's own class rather than taken blind and then refused.
        #
        # THE MENU STAYS UNSCOPED, which is the distinction that makes this safe. `cands`
        # above is untouched — every class, every name-match, so a person disambiguating
        # still sees the collision. The comment above rules that filtering the MENU would
        # empty it for the case that most needs one; this filters only the ANSWER. Show
        # everything by that name; bind the kind that was asked for.
        _referent_bound = False
        # The winner is already the referent's kind when its class IS the referent or its chain
        # holds it (a SafetyCriticalItem for a Component slot). Computed ONCE: a winner in the
        # referent must never be re-picked by the referent pass below (a silent swap of decide()'s
        # choice for another instance).
        _resolved_in_referent = bool(resolved_id and referent) and (
            resolved_class == referent
            or any(c.get("instance_id") == resolved_id and referent in (c.get("class_chain") or [])
                   for c in cands if isinstance(c, dict))
        )
        # RULED 2026-12-03: on a list a provider cut short, the referent's one candidate may not
        # be the only one of that kind, so the referent pass binds nothing. The slot stays
        # unbound, `cands` stays the menu, `outcome` stays what the decision said.
        _list_truncated = prov.get("instance_list_truncated") is True
        if referent and cands and not _list_truncated:
            _same_class = [
                c for c in cands
                if _in_referent(c) and c.get("instance_id")
            ]
            if _same_class and (not resolved_id or not _resolved_in_referent):
                _top_score = max(float(c.get("score") or 0.0) for c in _same_class)
                _tied_ids = {
                    c.get("instance_id") for c in _same_class
                    if abs(float(c.get("score") or 0.0) - _top_score) <= 1e-9
                }
                if len(_tied_ids) > 1:
                    # RULED 2026-10-15: THE REFERENT BIND MUST NOT BREAK A TIE. Two distinct
                    # instances sharing the top score is an ask; `max` would pick the first
                    # by list order. Nothing binds, `cands` stays the menu.
                    resolved_id = None
                    outcome = "ambiguous_in_class"
                    _same_class = []
            if _same_class and (not resolved_id or not _resolved_in_referent):
                _pick = max(_same_class, key=lambda c: float(c.get("score") or 0.0))
                _slots_logger.info(
                    "fill_slots: %s.%s bound %s from the slot's referent %s "
                    "(the fan-out's winner was %s) - the declaration disambiguated a "
                    "cross-class tie the scorers could not",
                    request.verb_iri, name, _pick.get("instance_id"), referent,
                    resolved_id or "none",
                )
                resolved_id = _pick.get("instance_id")
                resolved_class = referent
                prov = {**prov, "instance_label": _pick.get("label", "")}
                _referent_bound = True
                # `outcome` IS DELIBERATELY UNCHANGED. It is a shared vocabulary —
                # `slot_disposition` partitions it into ASK_WITH_CANDIDATES and
                # ABSTAIN_OUTCOMES — and a fifth value would pass BOTH sets unrecognised and
                # fall through to "bound" by accident rather than by decision. That is the
                # prefix-registry shape: an unknown value is accepted, routes nowhere, and
                # reports success. The file's own rule above says an addition is flagged to
                # the elicitation lane, not smuggled in.
                #
                # The fact still travels, as its own field, where a reader can act on it
                # without any partition having to recognise it.

        # `_resolved_in_referent` (above) admits a winner whose class_chain contains the referent;
        # with no chain, the exact compare as before. A referent pick that bound a candidate sets
        # resolved_class = referent, so recompute for the guard.
        _resolved_in_referent = _resolved_in_referent or resolved_class == referent
        if (resolved_id and referent and resolved_class and resolved_class != referent
                and not _resolved_in_referent):
            _slots_logger.warning(
                "fill_slots: %s.%s resolved the value sha8=%s to %s, which is a %s and not a %s",
                request.verb_iri, name, sha8(str(spoken_value)), resolved_id, resolved_class, referent,
            )
            resolved_id = None
            # EXTENDS the instance_match vocabulary rather than reusing a value that does
            # not mean this. `mixed` means candidates of DIFFERENT classes; here there is
            # one class and it is the wrong one. `not_specific` means the identifier was
            # too vague; this one was perfectly specific and named something real. Calling
            # either of those "wrong class" would make the vocabulary lie to keep its size.
            # Flagged to the elicitation lane as an addition, not smuggled in.
            outcome = "wrong_class"

        if resolved_id:
            _chosen = next((c for c in cands if c.get("instance_id") == resolved_id), None) or {}
            accepted[name] = _bound_value(decl, {
                "instance_id": resolved_id,
                "matched_on": _chosen.get("matched_on")
                or (prov.get("instance_matched_on") if prov.get("instance_id") == resolved_id else ""),
            })
            resolution[name] = {"outcome": outcome, "spoken": spoken_value,
                                "instance_id": resolved_id,
                                "instance_label": prov.get("instance_label", ""),
                                "referent_disambiguated": _referent_bound,
                                "candidates": cands,
                                **({"list_truncated": True} if _list_truncated else {})}
        elif outcome == "empty" and scoped_miss is not None:
            # THE FAN-OUT FOUND NOTHING AND THE SCOPED LIST WAS IN HAND (row C-5): offer the
            # list rather than say nothing exists. Only an `empty` is replaced, so anything the
            # old path found still decides. `not_in_scope` is in slot_disposition's ask set.
            accepted.pop(name, None)
            outcome = "not_in_scope"
            resolution[name] = scoped_miss
            refused.append(f"{name}={spoken_value!r} (unresolved: {outcome})")
            refusals.append({"name": name, "reason": f"unresolved:{outcome}", "spoken": spoken_value})
            _slots_logger.warning(
                "fill_slots: %s.%s value sha8=%s is not in the scoped list, %d option(s) kept",
                request.verb_iri, name, sha8(str(spoken_value)), len(scoped_miss["candidates"]),
            )
        else:
            # REMOVED, not left as the raw string. See FillSlotsResponse.resolution.
            accepted.pop(name, None)
            resolution[name] = {"outcome": outcome, "spoken": spoken_value,
                                "instance_id": None, "candidates": cands,
                                **({"list_truncated": True} if _list_truncated else {})}
            refused.append(f"{name}={spoken_value!r} (unresolved: {outcome})")
            refusals.append({"name": name, "reason": f"unresolved:{outcome}", "spoken": spoken_value})
            _slots_logger.warning(
                "fill_slots: %s.%s could not resolve the value sha8=%s (%s), %d candidate(s)",
                request.verb_iri, name, sha8(str(spoken_value)), outcome, len(cands),
            )

    return FillSlotsResponse(
        slots=accepted,
        confidence=filled.confidence,
        confidence_unread=_confidence_unread(filled),
        reasoning=filled.reasoning,
        refused=refused,
        refusals=refusals,
        resolution=resolution,
    )


def _route_intent_model_timeout_s(env=os.environ) -> float:
    """How long /route_intent's model call (ExtractIntent) may run before BAML aborts it:
    ROUTE_INTENT_MODEL_TIMEOUT_S, 150 s by default.

    THE INNER OF TWO LIMITS. The BFF waits ROUTE_INTENT_TIMEOUT_S (180 s by default) for this
    route, so this must be SHORTER: the model call then ends, and this route answers, while its
    caller is still waiting. Unset, the call ran to BAML's own limit (300 s, as measured) and
    could finish after the BFF had gone (2026-11-28: 204 s against 180 s). The chart refuses to
    render the pair in the wrong order. Read at import: a value that is not a positive number
    stops engine O at start."""
    raw = env.get("ROUTE_INTENT_MODEL_TIMEOUT_S") or "150"
    value = float(raw)
    if not value > 0:
        raise ValueError(
            f"ROUTE_INTENT_MODEL_TIMEOUT_S must be a positive number of seconds, not {raw!r}"
        )
    return value


_ROUTE_INTENT_MODEL_TIMEOUT_S = _route_intent_model_timeout_s()


# ---------------------------------------------------------------------------
# POST /route_and_plan
# ---------------------------------------------------------------------------
@app.post("/route_intent", response_model=RouteIntentResponse)
async def route_intent(request: RouteIntentRequest) -> RouteIntentResponse:
    """ADR-0009 Step F': verb-extractor + mode discriminator.

    Replaces /route_and_plan's 3-axis classifier. No hardcoded enums beyond
    the binary ``mode``; the candidate_verb feeds the supervisor's
    predicate-graph lookup against r.iri and r.synonyms; entity_refs feed
    /resolve when the supervisor needs to ground them to ontology URIs.

    Behavior is deliberately stateless and side-effect-free — the gateway
    can call this on every request without worrying about ordering.
    """
    _first_domain = next(iter(request.entitled_domains), None)  # as sent, before `_bound` replaces them
    request, _binding = await _bound(request, route="route_intent", email_field=None)
    _early_key = _start_subject_early(
        request.query, getattr(_binding, "subject", ""), _first_domain, list(request.entitled_domains))
    try:
        # A controller per call: BAML aborts the model request itself at the limit (the
        # in-flight coalescer shields its task, so cancelling our await would not stop it).
        intent = await b.ExtractIntent(
            user_query=request.query,
            baml_options={"abort_controller": AbortController(
                timeout_ms=int(_ROUTE_INTENT_MODEL_TIMEOUT_S * 1000)),
                **routing_call_options("INTENT")},
        )
    except Exception as exc:
        _failure_log.error("[Engine O] BAML ExtractIntent failed: %s", failure(exc))
        said = (
            f"the model did not answer within ROUTE_INTENT_MODEL_TIMEOUT_S="
            f"{_ROUTE_INTENT_MODEL_TIMEOUT_S:g} s" if isinstance(exc, BamlAbortError) else failure_reason(exc)
        )
        raise HTTPException(
            status_code=502,
            detail=f"BAML ExtractIntent failed: {said}",
        ) from exc

    # Silent-degrade detection (paired with /plan above). All-empty
    # ExtractIntent result indicates the LLM produced no usable output
    # — see /plan's detection block for the full rationale. Without
    # this, the gateway treats the empty intent as ONE_SHOT and
    # proceeds to launch a Dagster job that ultimately produces a
    # green-with-empty-answer false-positive (silent-degrade
    # composition class, [[silent-degrade-composition]]).
    extracted_refs = list(intent.entity_refs or [])
    extracted_reasoning = (intent.reasoning or "").strip()
    extracted_mode = intent.mode.value if hasattr(intent.mode, "value") else str(intent.mode)
    if (
        not extracted_refs
        and not extracted_reasoning
        and not extracted_mode
    ):
        raise HTTPException(
            status_code=502,
            detail=(
                "BAML ExtractIntent returned an empty model "
                "(mode='', entity_refs=[], reasoning=''). "
                "The LLM appears unreachable or misconfigured."
            ),
        )

    if _early_key is not None and extracted_mode == "CONVERSATIONAL":
        # No /resolve follows, so nothing will ask for it.
        if _EARLY_SUBJECTS.take(_early_key) is not None:
            _early_subject_log("not used (the question is conversational)")

    return RouteIntentResponse(
        mode=extracted_mode,
        entity_refs=extracted_refs,
        confidence=float(intent.confidence),
        confidence_unread=_confidence_unread(intent),
        reasoning=intent.reasoning,
        user_persona=request.user_persona,
        entitled_domains=request.entitled_domains,
    )


@app.post("/route_and_plan")
async def route_and_plan(request: RouteAndPlanRequest) -> dict:
    """
    Legacy 3-axis BAML classifier — kept temporarily so the gateway keeps
    working through the ADR-0009 migration. Step F' replaces this endpoint
    with ExtractIntent (mode + verb extraction); when that lands this body
    becomes ``raise HTTPException(410, "use /route_intent")`` until callers
    migrate.
    """
    try:
        # Per ADR-0009 view-functions: persona/domain lists come from the
        # predicate graph (graceful fallback to the local legacy keys when
        # Neo4j is empty/unreachable). Intent has no graph source — kept as
        # the legacy hardcoded set until Step F' deletes the whole classifier.
        active_personas = await fetch_active_personas()
        active_domains = await fetch_active_domains()

        tb = TypeBuilder()

        for intent_name, description in _LEGACY_INTENT_PROMPTS.items():
            tb.Intent.add_value(intent_name).description(description)

        for domain_name in active_domains:
            tb.Domain.add_value(domain_name).description(
                _LEGACY_DOMAIN_PROMPTS.get(domain_name, "Domain scope.")
            )

        for persona_name in active_personas:
            tb.PersonaTarget.add_value(persona_name).description(
                _LEGACY_PERSONA_PROMPTS.get(persona_name, "Persona-specific specialist.")
            )

        # Execute BAML, passing the TypeBuilder via baml_options
        decision = await b.RouteAndPlan(
            user_query=request.query,
            baml_options={"tb": tb}
        )
        res = decision.model_dump()
        if _confidence_unread(decision):
            res[_CONFIDENCE_UNREAD] = True

        # 🛡️ Guardhouse intercept: short-circuit out-of-scope queries
        if res.get("intent") == "SYSTEM_META_AND_REJECTION":
            res["reasoning"] = "I am the routing interface for a grounded military technical data mesh. I can assist with Graph part lookups, Diagnostic troubleshooting, and Policy retrieval. I cannot engage in general conversation or process out-of-scope requests."
            res["task_plan"] = None

        # Inject domain into tasks for downstream consumers
        if res.get("task_plan") and res["task_plan"].get("tasks"):
            for task in res["task_plan"]["tasks"]:
                task["domain"] = res.get("domain")

        return res
    except Exception as exc:
        _failure_log.error("[Engine O] BAML routing failed: %s", failure(exc))
        raise HTTPException(status_code=502, detail=f"BAML routing failed: {failure_reason(exc)}") from exc


# ---------------------------------------------------------------------------
# POST /classes — list active ontology classes for a domain
# ---------------------------------------------------------------------------
@app.post("/classes")
async def classes(request: ResolveRequest) -> dict:
    """Return active ontology classes for the requested domain, FILTERED to what the
    caller may SEE (Topaz ``can_view`` — the sealed ontology-visibility gate).

    This is the SPO interview's authorized SUBJECT source (ADR-0029 Slice 2, design §7):
    the menu an author sees is bounded by their compartment grants, so the interview can
    only author over vocabulary the author can view (Ruling A — self-gating via threaded
    identity). It reuses ``_can_view_class`` EXACTLY like ``/resolve`` (same single decider,
    same rego), so the two seams cannot disagree. No-op when ``ENABLE_AGENTIC_AUTH`` is off
    (dark-launch), so plain discovery / UI-dropdown use is unchanged until the flag flips.

    Identity reaches this seam via ``ResolveRequest.user_email`` (threaded by the interview's
    ``authorized_subjects``); empty caller → ungranted → deny-by-default on compartmented
    classes when the gate is on. [[feedback_identity_reaches_enforcement_point]].
    """
    request, _ = await _bound(request, route="classes", grant_field="domains")
    rows = await execute_sparql(_SPARQL_MAINTENANCE_CLASSES, domain=request.domain)
    results = []
    dropped = 0
    for row in rows:
        uri = row.get("cls")
        # Per-IRI can_view — same gate /resolve applies to the candidate pool.
        if not _can_view_class(request.user_email, uri):
            dropped += 1
            continue
        results.append({
            "uri": uri,
            "label": row.get("label"),
            "definition": row.get("definition"),
            "example": row.get("example"),
        })
    if dropped:
        logging.info(
            "/classes: %d class(es) hidden from %r by can_view (compartment gate)",
            dropped, request.user_email or "anonymous",
        )
    return {"classes": results, "count": len(results), "domain": request.domain}


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------
@app.get("/health")
async def health():
    """READINESS. The chart probes this path; liveness is a separate TCP probe, so refusing here
    removes the pod from the Service without restarting it — the right failure for a deploy fault.

    A configured Jena endpoint with no credential is exactly that fault, and the refusal NAMES the
    variable: a 503 that does not say which one is a crash with better manners.

    `jena_configured` replaces the former `jena_reachable`, which reported `endpoint != ""` — a
    CONFIGURATION read wearing a reachability name. Nothing consumed the old key.

    THE MISSING LIST COMES FROM ONE FUNCTION covering every substrate, never from a condition
    restated here. A probe that checks two of three postures is the unasserted-join defect and it
    reads exactly like a complete check.
    """
    missing = _missing_declarations(os.environ)
    if missing:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not-ready",
                "detail": (
                    "deploy fault: "
                    + ", ".join(missing)
                    + " is not declared — engine-o will not substitute a default for it. "
                    "Declare it, or declare it EMPTY to say this deployment has no such substrate."
                ),
                "missing": list(missing),
            },
        )
    return {
        "status": "ok",
        "jena_configured": _JENA.configured,
        "neo4j_configured": _NEO4J.configured,
        "telemetry_misses": emit_misses(),
    }

@app.get("/personas")
async def list_personas() -> dict:
    """List active answerer-personas (ADR-0009 view-function).

    Each persona is the distinct ``r.owner_persona`` value across every
    predicate edge in the runtime substrate, dressed with UI metadata for
    the frontend. Unknown personas (engines registering a new one) get a
    default UI treatment until the frontend adds chrome for them.
    """
    personas = await fetch_active_personas()
    return {
        "personas": [
            {
                "name": p,
                "ui": _PERSONA_UI_METADATA.get(p, _DEFAULT_PERSONA_UI),
            }
            for p in personas
        ]
    }


@app.get("/domains")
async def list_domains() -> dict:
    """List active domain scopes (ADR-0009 view-function).

    Each domain is the distinct entry across every predicate edge's
    ``r.domains`` JSON array. /search_predicates filters predicate matches against
    the caller's ``user.entitled_domains``; this endpoint is the source of
    truth the UI uses to populate scope pickers.
    """
    domains = await fetch_active_domains()
    return {"domains": domains}


# ---------------------------------------------------------------------------
# POST /find_compatible_verbs — Neo4j IS the (S,P) compatibility reasoner
# ---------------------------------------------------------------------------
#
# ADR-0018 addendum (proper SPO). Given a resolved subject_uri, return the
# verbs that Neo4j marks as edges originating at that subject — directly
# OR via subClassOf traversal up to N hops. This is the constraint that
# makes (S, P) pair routing correct by construction: the LLM never sees
# verbs whose graph edges don't include the subject's class, so it
# cannot pick an incompatible pair.
#
# This is the Cypher leg ADR-0004 originally proposed for routing. The
# /classify_predicate step that ADR-0018 added on top of it is the LLM
# precision step that picks among the compatible set when there are
# multiple choices.

# ---------------------------------------------------------------------------
# POST /operable_subjects — the CAPABILITY-GRAPH subject menu (ADR-0029 Slice 2,
# Decision D — docs/reference/slice-2-spo-interview.md §8). The INVERSE of
# /find_compatible_verbs: "which subjects have ANY verb?" instead of "which verbs
# for this subject?". This is the source for the SPO interview's OPERATION-subject
# question — the subjects the mesh can ACT on (OntologyClass nodes carrying >=1
# registered verb edge), domain-scoped + can_view-filtered. Distinct from /classes
# (the full ontology VOCABULARY, used for nameable roles like a human_await
# subject_ref / participant): /classes is what EXISTS, this is what's ACTIONABLE.
# Sourcing the operation menu HERE (not filtering /classes) means it GROWS
# automatically as verbs are registered on new classes — consumer-derives-from-
# producer, the same rule the graph-name fix taught.
# ---------------------------------------------------------------------------
class OperableSubjectsRequest(BaseModel):
    domain: str | None = None
    # Author's entitlement key (email) — same per-IRI can_view gate /classes and
    # /resolve apply. Empty → ungranted → deny-by-default on compartmented subjects
    # once ENABLE_AGENTIC_AUTH flips.
    user_email: str = ""


class OperableSubject(BaseModel):
    uri: str
    label: str | None = None


class OperableSubjectsResponse(BaseModel):
    subjects: list[OperableSubject] = Field(default_factory=list)
    count: int = 0
    domain: str | None = None


_OPERABLE_SUBJECTS_CYPHER = """
MATCH (s:OntologyClass)-[r]->()
WHERE r.iri IS NOT NULL
  AND coalesce(r.endpoint_url, '') <> ''
  AND ($domain IS NULL OR s.domain = $domain)
RETURN DISTINCT s.uri AS uri, s.label AS label
ORDER BY label
"""


@app.post("/operable_subjects", response_model=OperableSubjectsResponse)
async def operable_subjects(request: OperableSubjectsRequest) -> OperableSubjectsResponse:
    """The subjects an SPO workflow step can be built on — OntologyClass nodes that
    carry at least one registered verb edge — domain-scoped and can_view-filtered
    (Decision D). The interview offers THESE for the operation-subject question, so
    every offered subject leads to >=1 compatible verb (no 94%-dead-end menu)."""
    request, _ = await _bound(request, route="operable_subjects", grant_field=None)
    if not _NEO4J_DRIVER:
        raise HTTPException(status_code=503, detail="Neo4j driver not initialized.")

    def _run() -> list[dict]:
        with _NEO4J_DRIVER.session() as session:
            return [
                dict(r)
                for r in session.run(_OPERABLE_SUBJECTS_CYPHER, domain=request.domain)
            ]

    try:
        rows = await asyncio.to_thread(_run)
    except Exception as exc:
        _failure_log.error("[Engine O] operable_subjects query failed: %s", failure(exc, "NEO4J_URI"))
        raise HTTPException(status_code=500, detail=f"operable_subjects query failed: {failure_reason(exc)}") from exc

    out: list[OperableSubject] = []
    dropped = 0
    for row in rows:
        uri = row.get("uri")
        if not uri:
            continue
        # Same sealed ontology-visibility gate /resolve + /classes apply.
        if not _can_view_class(request.user_email, uri):
            dropped += 1
            continue
        out.append(OperableSubject(uri=uri, label=row.get("label")))
    if dropped:
        logging.info(
            "/operable_subjects: %d verb-bearing subject(s) hidden from %r by can_view",
            dropped, request.user_email or "anonymous",
        )
    return OperableSubjectsResponse(subjects=out, count=len(out), domain=request.domain)


# ---------------------------------------------------------------------------
# POST /resolve_instance — the pcn mesh:resolveInstance provider endpoint.
# engine-o self-hosts it (it owns the SUSTAINMENT_INSTANCES graph) and registers
# itself in the capability graph as a provider for SUSTAINMENT; the /resolve
# fan-out then discovers + calls it like any other provider. Registry-discovered,
# not hardcoded (ADR-0031). NB: engine-o is here both router AND a provider — a
# mild smell accepted because engine-o owns the Jena instances; if a dedicated
# sustainment engine appears, move this route to it and re-point the registration.
# ---------------------------------------------------------------------------
_NOTICE_IRI_PREFIX = "http://internal/sustainment/doc/"
_COMPONENT_IRI_PREFIX = "http://internal/components/"
_SUBJECT_TO_NOTICE = "http://internal/sustainment/pcn#subjectToNotice"


def _iri_is_safe(iri: str) -> bool:
    return not any(ch in iri for ch in ('>', '"')) and not any(ch.isspace() for ch in iri)


# WHAT THE VISIBILITY CHECK'S STORES RAISE WHEN THEY ARE DOWN, and nothing else. The two routes
# that run `_filter_sustainment_candidates` answer 503 for exactly these (a garbled Topaz body is
# one: `MalformedPdpAnswer` is an `httpx.HTTPError`); every other exception (TypeError, KeyError,
# AttributeError, a ValueError from our own code, ...) is a DEFECT and answers 500. A defect filed as "the lookup failed" is a defect nobody looks for in the code
# (same reasoning as the NARROWED ON PURPOSE catch in enumerate_instances). Each 500 still fails
# closed: no candidate list is returned. Sealed in
# tests/security/test_the_visibility_check_answers_503_only_for_an_outage.py.
_VISIBILITY_OUTAGE: tuple[type[BaseException], ...] = (
    SubstrateUnavailable,  # execute_sparql's link query; also raised below for a missing driver
    ServiceUnavailable, SessionExpired, TransientError,  # neo4j, via notice_parts.visible_notice_ids
    httpx.HTTPError,  # utils.program_membership -> the Topaz directory
)


async def _filter_sustainment_candidates(candidates: list[dict], *, user_email: str,
                                         entitled_domains: list[str]) -> list[dict]:
    """Withhold the candidates the SAME origin rule `/notice_parts` applies would withhold
    (`notice_parts.notice_visible`): a drop-derived notice no caller may yet see, and a component
    reachable only through such notices. A withheld candidate is simply absent, so the answer is
    the one a Jena without that row would give. Raises one of `_VISIBILITY_OUTAGE` on a lookup
    failure (the route answers 503); any other exception is a defect and answers 500.
    Components with no linked notice and every non-sustainment IRI pass untouched."""
    notice_ids: dict[str, str] = {}
    comp_iris: list[str] = []
    unsafe: set[str] = set()
    for c in candidates:
        iri = str(c.get("instance_id") or "")
        if iri.startswith(_NOTICE_IRI_PREFIX):
            notice_ids[iri] = _notice_parts.notice_id_of({}, iri)
        elif iri.startswith(_COMPONENT_IRI_PREFIX):
            if _iri_is_safe(iri):
                comp_iris.append(iri)
            else:
                unsafe.add(iri)
    links: dict[str, set[str]] = {}
    if comp_iris:
        values = " ".join(f"<{i}>" for i in comp_iris)
        link_rows = await execute_sparql(
            f"SELECT ?c ?n WHERE {{ VALUES ?c {{ {values} }} ?c <{_SUBJECT_TO_NOTICE}> ?n }}",
            domain="SUSTAINMENT",
        )
        for r in link_rows or []:
            links.setdefault(str(r.get("c") or ""), set()).add(str(r.get("n") or ""))
    linked_ids = {n: _notice_parts.notice_id_of({}, n)
                  for ns in links.values() for n in ns if n.startswith(_NOTICE_IRI_PREFIX)}
    all_ids = {i for i in [*notice_ids.values(), *linked_ids.values()] if i}
    visible: set[str] = set()
    if all_ids:
        if _NEO4J_DRIVER is None:
            raise SubstrateUnavailable("the sustainment graph is not connected")
        visible = await asyncio.to_thread(
            _notice_parts.visible_notice_ids, _NEO4J_DRIVER, all_ids,
            caller_id=user_email, viewer_domains=entitled_domains,
            table=_load_domain_consumption_for_notice_parts(),
            can_view_program=_notice_parts_can_view_program,
        )
    out: list[dict] = []
    for c in candidates:
        iri = str(c.get("instance_id") or "")
        if iri in unsafe:
            continue
        if iri in notice_ids:
            if notice_ids[iri] and notice_ids[iri] not in visible:
                continue
        elif iri in links:
            tied = [linked_ids[n] for n in links[iri] if linked_ids.get(n)]
            if tied and not any(t in visible for t in tied):
                continue
        out.append(c)
    return out


class ResolveInstanceRequest(_SdkResolveInstanceRequest):
    """The SDK's wire shape plus one field (the SDK model forbids extras, so it is added here)."""
    #: The person a declared service delegate acts for, honoured only with a `door: engine-o` row in
    #: the delegates file (architect 11-19). Ignored from anyone else.
    on_behalf_of: str = ""


@app.post("/resolve_instance")
async def resolve_instance(request: ResolveInstanceRequest) -> dict:
    """Resolve an identifier to pcn instance candidates (matcher: agent_fleet/ontology_service/
    sustainment_instance_provider.py). Contract matches _call_resolver's expectation: returns
    ``{candidates: [{instance_id, class_uri, label, score}]}``; an empty list is a first-class
    ABSTAIN. The async Jena fetch lives here; the matching is the pure, unit-tested core."""
    if _caller_session_expired():
        # REFUSED BEFORE ANY READ (ruled 2026-11-19, Q2): an expired token is never bound anonymous.
        return _session_expired_response()
    request, _ = await _bound(request, route="resolve_instance", delegate_field="on_behalf_of")
    try:
        rows = await execute_sparql(_SUSTAINMENT_INSTANCES_QUERY, domain="SUSTAINMENT")
    except SubstrateUnavailable as exc:  # execute_sparql's only outage; a defect answers 500
        _failure_log.error("[Engine O] pcn instance query failed: %s", failure(exc, "JENA_SPARQL_ENDPOINT"))
        raise HTTPException(status_code=502, detail=f"pcn instance query failed: {failure_reason(exc)}") from exc
    candidates = _resolve_sustainment_candidates(request.identifier, rows=rows)
    try:
        candidates = await _filter_sustainment_candidates(
            candidates, user_email=request.user_email,
            entitled_domains=request.entitled_domains,
        )
    except _VISIBILITY_OUTAGE as exc:  # NARROWED ON PURPOSE: a defect answers 500, see _VISIBILITY_OUTAGE
        _failure_log.error("[Engine O] pcn instance visibility check failed: %s", failure(exc, "JENA_SPARQL_ENDPOINT", "NEO4J_URI", "TOPAZ_DIRECTORY_URL"))
        raise HTTPException(
            status_code=503, detail=f"pcn instance visibility check failed: {failure_reason(exc)}") from exc
    return {"candidates": await _attach_class_chains(candidates, caller=request.user_email)}


@app.post("/resolve_fault_code")
async def resolve_fault_code(request: ResolveInstanceRequest) -> dict:
    """The data modules that state a fault code, among those the caller may read (matcher:
    `fault_code_provider.py`). The switch off answers no candidates and reads nothing.

    THE GATE IS PER DOCUMENT AND ALWAYS ON, like #1031's title count: each module is asked
    `can_read` as a `document` for the VERIFIED caller, and a blank caller reads none. A module
    withheld is left out, so one the person may not read and a code nobody states are the same
    empty list, and the gate answers today's `instance_not_found` for both. A directory outage is
    the 503 `_directory_check` raises, which the fan-out lets through as the outage it is."""
    if not FAULT_CODES_RESOLVED:
        return {"candidates": []}
    if _caller_session_expired():
        return _session_expired_response()
    # THE VERIFIED CALLER ONLY: no delegate field. The gate below asks about the transport caller,
    # so a delegate here would need the gate to ask about the bound subject first (saf's ruling).
    request, _ = await _bound(request, route="resolve_fault_code")
    query = _fc.fault_code_query(request.identifier)
    if query is None:
        return {"candidates": []}
    try:
        rows = await execute_sparql(query, domain=_fc.DOMAIN)
    except SubstrateUnavailable as exc:  # execute_sparql's only outage; a defect answers 500
        _failure_log.error("[Engine O] fault-code query failed: %s", failure(exc, "JENA_SPARQL_ENDPOINT"))
        raise HTTPException(status_code=502, detail=f"fault-code query failed: {failure_reason(exc)}") from exc
    modules = _fc.modules_stating(rows)
    return {"candidates": await _keep_documents_caller_may_read(modules, lambda m: m["instance_id"])}


class NoticePartsRequest(BaseModel):
    """The specialist dispatch body, read for the three fields this verb uses. Everything else the
    supervisor sends is accepted and ignored."""
    params: dict = Field(default_factory=dict)
    resolved_instance_id: str = ""
    entitled_domains: list[str] = Field(default_factory=list)
    #: The caller's authz_id. The supervisor's dispatch body carries it here (dynamic_supervisor
    #: dispatch body; the gateway sets `user_email=current_user.authz_id`). It is body-asserted at
    #: the same trust level as `entitled_domains` -- specialists receive no user token.
    user_email: str = ""


def _load_domain_consumption_for_notice_parts() -> dict:
    """The consumption table, read per request (no cache). FAIL CLOSED: an unreadable file is
    `{}` (nobody consumes any origin) plus one WARNING, the posture of gateway.py's loader."""
    path = os.getenv("DOMAIN_CONSUMPTION_FILE", "/app/policy/domain_consumption.yaml")
    try:
        import yaml  # noqa: PLC0415
        with open(path) as f:
            raw = yaml.safe_load(f) or {}
    except Exception as exc:  # noqa: BLE001 -- fail closed, never 500
        logging.getLogger("iagent.notice_parts").warning(
            "domain_consumption.yaml unreadable at %s (%s) -- notice_parts sources of a "
            "drop-derived notice are withheld from everyone but its dropper until this is fixed",
            path, failure(exc),
        )
        return {}
    return _origin_entitlement.load_domain_consumption(raw)


def _notice_parts_can_view_program(program: str, caller_id: str) -> bool:
    try:
        from utils.program_membership import can_view_program  # noqa: PLC0415
    except ImportError:
        from agent_fleet.utils.program_membership import can_view_program  # type: ignore[no-redef]
    return can_view_program(program, caller_id)


@app.post("/notice_parts")
async def notice_parts_route(request: NoticePartsRequest) -> dict:
    """`mesh:whichPartsDoesThisNoticeAffect` (matcher and shaping: notice_parts.py). READ.

    DOMAIN-SCOPED, deny by default: a caller whose entitled domains do not include SUSTAINMENT is
    refused before the graph is read, so an empty scope can never read as "no parts"."""
    request, _ = await _bound(request, route="notice_parts")
    if _notice_parts.DOMAIN not in (request.entitled_domains or []):
        return {
            "status": "refused",
            "refused": True,
            "outcome": "refused",
            "reason": "not_entitled",
            "verb": _notice_parts.VERB,
            "message": "This read needs the SUSTAINMENT domain, which the caller is not entitled to.",
            "parts": [],
            "sources": [],
        }
    if _NEO4J_DRIVER is None:
        raise HTTPException(status_code=503, detail="the sustainment graph is not connected")
    notice_id = _notice_parts.notice_id_of(request.params, request.resolved_instance_id)
    try:
        return await asyncio.to_thread(
            _notice_parts.read_notice_parts, _NEO4J_DRIVER, notice_id,
            (request.params or {}).get("offset"),
            caller_id=request.user_email, viewer_domains=request.entitled_domains,
            table=_load_domain_consumption_for_notice_parts(),
            can_view_program=_notice_parts_can_view_program,
        )
    except _VISIBILITY_OUTAGE as exc:  # NARROWED ON PURPOSE: a defect answers 500, see _VISIBILITY_OUTAGE
        _failure_log.error("[Engine O] notice parts read failed: %s", failure(exc, "NEO4J_URI", "TOPAZ_DIRECTORY_URL"))
        raise HTTPException(status_code=503, detail=f"notice parts read failed: {failure_reason(exc)}") from exc


class WhereUsedRequest(BaseModel):
    """The specialist dispatch body, read for the fields this verb uses; the rest is ignored."""
    params: dict = Field(default_factory=dict)
    resolved_instance_id: str = ""
    entitled_domains: list[str] = Field(default_factory=list)
    #: The caller's authz_id, body-asserted at the same trust level as `entitled_domains`.
    user_email: str = ""


@app.post("/where_used")
async def where_used_route(request: WhereUsedRequest) -> dict:
    """`mesh:whereIsThisPartUsed` (dataset and shaping: where_used.py). READ.

    DOMAIN-SCOPED, deny by default: a caller whose entitled domains do not include SUSTAINMENT is
    refused before the dataset is read."""
    request, _ = await _bound(request, route="where_used")
    if _where_used.DOMAIN not in (request.entitled_domains or []):
        return {
            "status": "refused",
            "refused": True,
            "outcome": "refused",
            "reason": "not_entitled",
            "verb": _where_used.VERB,
            "message": "This read needs the SUSTAINMENT domain, which the caller is not entitled to.",
        }
    try:
        dataset = await asyncio.to_thread(_where_used.load_dataset)
    except _where_used.DatasetRefused as exc:
        _failure_log.error("[Engine O] the where-used dataset is unreadable: %s", failure(exc))
        raise HTTPException(
            status_code=503, detail=f"the where-used dataset is unreadable: {failure_reason(exc)}") from exc
    configuration = (request.params or {}).get("configuration") or _where_used.DEFAULT_CONFIGURATION
    # The program check reads the Topaz directory: its outage is a 503, every other raise a 500
    # (the _VISIBILITY_OUTAGE rule). Either way no row is returned.
    try:
        return await asyncio.to_thread(
            _where_used.where_used, dataset,
            _where_used.part_of(request.params, request.resolved_instance_id), configuration,
            caller_id=request.user_email, can_view_program=_notice_parts_can_view_program,
        )
    except _VISIBILITY_OUTAGE as exc:
        _failure_log.error("[Engine O] where used read failed: %s", failure(exc, "TOPAZ_DIRECTORY_URL"))
        raise HTTPException(status_code=503, detail=f"where used read failed: {failure_reason(exc)}") from exc


# ---------------------------------------------------------------------------
# Disposition state — the dispatch effect's graph write + the step-5 read query.
# State lives in SUSTAINMENT_INSTANCES (DECIDED: runtime state with the instances);
# the write is idempotent (delete-then-insert) so the two-write convergence can
# re-stamp safely, and the read rides the deployed read-union.
# ---------------------------------------------------------------------------
async def _write_graph(caller, capability: str, *, graph: str, iri: str, triples: list[str],
                       predicates: list[str] | None = None) -> None:
    """One graph write through the SDK writer: append, or with ``predicates`` replace those properties.

    The writer asks for the capability itself, after the route's own check and not told its answer, and
    a no there is the route's own denial. It records the write in one line before it writes."""
    if not _JENA_UPDATE_ENDPOINT:
        # NAMED. "not configured" sends the reader to the code; the variable sends them to the
        # chart, which is where the fix is. Since 2026-09-14 this endpoint is never derived from
        # the query endpoint, so an absent declaration is the only way to arrive here.
        raise HTTPException(
            status_code=503,
            detail=(
                "deploy fault: JENA_UPDATE_ENDPOINT is not declared — engine-o will not derive a "
                "write endpoint from the query endpoint"
            ),
        )
    auth = _jena_auth()
    address = _graph_writes.writer_address(_JENA_UPDATE_ENDPOINT)
    if address is None:
        raise HTTPException(
            status_code=503,
            detail="deploy fault: JENA_UPDATE_ENDPOINT must have the form <base>/<dataset>/update",
        )
    who = getattr(caller, "authz_id", None) or ""

    def stopped(reason: str) -> None:
        logging.warning("graph write stopped: reason=%s capability=%s caller=%s",
                        reason, capability, _caller_for_log(caller))

    try:
        await asyncio.to_thread(
            _graph_writes.write, address, auth, caller=_caller_for_log(caller), capability=capability,
            granted=lambda: _can_invoke_capability(who, capability),
            graph=graph, iri=iri, triples=triples, predicates=predicates)
    except _graph_writes.NotGranted:
        stopped("not_granted")
        raise _capability_denied(who, capability) from None
    except HTTPException:  # `_can_invoke_capability`'s own 503
        stopped("authorizer_unavailable")
        raise
    except _graph_writes.NotRecorded:
        stopped("not_recorded")
        raise HTTPException(status_code=503, detail={
            "error": "write_not_recorded",
            "message": "the write could not be recorded, so nothing was written",
        }) from None
    except _graph_writes.WriteFailed as exc:  # stays the 500 it was
        stopped(f"{failure_reason(exc)} status={exc.status_code}")
        raise


def _malformed_write_field(field: str, value: str, detail: str) -> HTTPException:
    """The 400 for a write whose address or domain has the wrong form. Neither the reply nor the log line
    holds the value."""
    logging.warning("write refused: reason=malformed_field field=%s sha8=%s", field, value_sha8(value))
    return HTTPException(status_code=400, detail=detail)


class WriteItemStateRequest(BaseModel):
    subject_iri: str
    disposition_state: str
    disposition_ref: str
    # str = "" not Optional[str]: this module uses `from __future__ import annotations`, and Pydantic
    # v2 can't resolve `Optional` as a forward-ref (same reason list[str] is used over List[str], §657).
    proposed_by_ruleset: str = ""
    # Steward-correction provenance, STORED beside the item's identity (never a re-key). All
    # optional; absent means unchanged, so existing callers are untouched. `extracted_value` is
    # null for a steward-ADDED row. (`str = ""`-style note above: the module uses
    # `from __future__ import annotations`; `str | None` resolves, `Optional` does not.)
    obtained_via: str | None = None
    corrected_by: str | None = None
    extracted_value: str | None = None
    corrected_value: str | None = None
    evidence: str | None = None


@app.post("/write_item_state")
async def write_item_state(
    request: WriteItemStateRequest,
    caller=Depends(_transport_auth("engine-o")),
) -> dict:
    """Stamp disposition state onto a component node in SUSTAINMENT_INSTANCES — the dispatch effect's
    graph write. IDEMPOTENT: deletes any prior state for the subject then inserts, so the two-write
    convergence can re-stamp on resume without duplicating. subject_iri must be a controlled component
    IRI; values are escaped."""
    _require_capability(caller, CAP_WRITE_ITEM_STATE, "write_item_state")
    s = request.subject_iri
    if not is_internal_address(s):
        raise _malformed_write_field("subject_iri", s, "subject_iri must be an internal component/notice IRI")
    # Only the provenance fields the caller actually SENT are stamped (absent = unchanged).
    _prov = {k: getattr(request, k) for k in request.model_fields_set
             if k in ("obtained_via", "corrected_by", "extracted_value", "corrected_value", "evidence")}
    predicates, triples = _item_state_statements(s, request.disposition_state, request.disposition_ref,
                                                 request.proposed_by_ruleset, _prov or None)
    await _write_graph(caller, CAP_WRITE_ITEM_STATE, graph=_INSTANCES_GRAPH, iri=s, triples=triples,
                       predicates=predicates)
    return {"ok": True, "subject_iri": s, "disposition_state": request.disposition_state}


class WriteDecisionRecordRequest(BaseModel):
    """ADR-0034 Phase 1: one notice's decision record, appended to the domain's DECISIONS graph.

    GENERIC AT BIRTH: the route carries no domain name — `domain` selects the graph
    (`<DOMAIN>_DECISIONS`), exactly as it does for the instance graphs. A second domain
    emitting records needs no new surface."""
    record_id: str
    domain: str = "SUSTAINMENT"
    # The record as built by iagent's decision_record.build_decision_record — already
    # schema-validated there and re-validated at emit. Stored as one canonical JSON literal:
    # the record is EVIDENCE, and evidence is read back whole, never partially re-assembled
    # from triples that might have drifted. The indexed fields below are projections FOR
    # querying, not the record itself.
    canonical: str
    # Projections that make the corpus queryable by property — the shape every named consumer
    # has (promotion: "corrections across the last N records for format F"; the demotion
    # tripwire: a standing query over recent records). Indexing these is the whole reason the
    # store is the graph rather than a blob.
    format_fingerprint: str
    pipeline_version: str
    outcome: str
    admitted_by: str
    trust_rung: str
    # WHICH RECORDS THE CORPUS COUNTS. Indexed as its own triple, not left inside the
    # canonical blob: the whole point of the era flag is that promotion queries EXCLUDE the
    # commissioning period, and an exclusion that requires parsing a JSON literal in every row
    # is not a filter anyone will write. A declaration that cannot be queried is a comment.
    era: str = "commissioning"
    ruleset_ref: str
    trust_table_ref: str
    emitted_at_ms: int


_DECISION_NS = "http://internal/decision#"


def _decisions_graph(domain: str) -> str:
    """`<http://internal/{DOMAIN}_DECISIONS>` — a DEDICATED RUNTIME graph.

    NEVER a vocabulary graph and NEVER prime: decision records are non-reproducible runtime
    output with a different reproducibility class than the ontologies, and mixing producers of
    different reproducibility into one graph is what the collision incident wrote in blood.
    Separate graph, separate lifecycle, separate blast radius.

    Spaces around a domain are trimmed. What is left must be a plain name, or the write is refused
    with 400 before the graph's name is built."""
    domain = (domain or "SUSTAINMENT").strip()
    if not is_domain_name(domain):
        raise _malformed_write_field("domain", domain, "domain must be letters, digits and underscores only")
    return f"http://internal/{domain.upper()}_DECISIONS"


@app.post("/write_decision_record")
async def write_decision_record(
    request: WriteDecisionRecordRequest,
    caller=Depends(_transport_auth("engine-o")),
) -> dict:
    """APPEND a decision record. Append-only, with IMMUTABILITY ENFORCED HERE at the writer.

    A record already present is REFUSED (409), never overwritten. Corrections JOIN to a record;
    they do not rewrite it — an audit trail that can be edited in place is not one, and the
    whole point of the corpus is that a promotion decision can be re-examined against what was
    actually recorded at the time. Convention is not enough for this: "append-only by
    convention" is a comment, and a comment is not a gate, so the refusal is executable.

    Idempotent-safe for the caller: a re-emitted IDENTICAL record returns ok with
    `already_present`, so a retry after a transport failure is not an error — only a DIFFERENT
    record under an existing id is a conflict."""
    _require_capability(caller, CAP_WRITE_DECISION_RECORD, "write_decision_record")
    rid = (request.record_id or "").strip()
    if not rid or not rid.replace("-", "").isalnum():
        raise HTTPException(status_code=400, detail="record_id must be a simple slug")
    graph = _decisions_graph(request.domain)
    subject = f"{_DECISION_NS}{rid}"

    exists = await _run_ask(
        f"ASK {{ GRAPH <{graph}> {{ <{subject}> ?p ?o }} }}"
    )
    if exists:
        same = await _run_ask(
            f"ASK {{ GRAPH <{graph}> {{ <{subject}> <{_DECISION_NS}canonical> "
            f'"{_sparql_lit(request.canonical)}" }} }}'
        )
        if same:
            return {"ok": True, "record_id": rid, "status": "already_present", "graph": graph}
        raise HTTPException(status_code=409, detail={
            "error": "decision_record_immutable",
            "record_id": rid,
            "message": "a DIFFERENT record already exists under this id — records are "
                       "append-only; corrections join, they do not overwrite",
        })

    def lit(v):
        return f'"{_sparql_lit(str(v))}"'

    triples = [
        f"<{subject}> a <{_DECISION_NS}DecisionRecord> .",
        f"<{subject}> <{_DECISION_NS}canonical> {lit(request.canonical)} .",
        f"<{subject}> <{_DECISION_NS}formatFingerprint> {lit(request.format_fingerprint)} .",
        f"<{subject}> <{_DECISION_NS}pipelineVersion> {lit(request.pipeline_version)} .",
        f"<{subject}> <{_DECISION_NS}outcome> {lit(request.outcome)} .",
        f"<{subject}> <{_DECISION_NS}admittedBy> {lit(request.admitted_by)} .",
        f"<{subject}> <{_DECISION_NS}trustRung> {lit(request.trust_rung)} .",
        f"<{subject}> <{_DECISION_NS}era> {lit(request.era)} .",
        f"<{subject}> <{_DECISION_NS}rulesetRef> {lit(request.ruleset_ref)} .",
        f"<{subject}> <{_DECISION_NS}trustTableRef> {lit(request.trust_table_ref)} .",
        f"<{subject}> <{_DECISION_NS}emittedAtMs> {lit(request.emitted_at_ms)} .",
    ]
    await _write_graph(caller, CAP_WRITE_DECISION_RECORD, graph=graph, iri=subject, triples=triples)
    return {"ok": True, "record_id": rid, "status": "appended", "graph": graph}


class InstancesByPropertyRequest(BaseModel):
    disposition_state: str
    domain: str = "SUSTAINMENT"


@app.post("/instances_by_property")
async def instances_by_property(request: InstancesByPropertyRequest) -> dict:
    """Step-5 query: all parts in a disposition state, via the read-union (which spans
    SUSTAINMENT_INSTANCES) — the disposition dashboard's source. No dashboard store; the UI queries
    the same graph the policy lives in."""
    query = _build_parts_query(request.disposition_state)
    rows = await execute_sparql(query, domain=request.domain)
    # Each part is shown only if the caller may read it: `can_read` on `document <?part IRI>`,
    # always on, withheld parts left out and `count` the number returned.
    rows = await _keep_documents_caller_may_read(rows, lambda r: r.get("part"))
    return {"disposition_state": request.disposition_state, "parts": rows, "count": len(rows)}


# ---------------------------------------------------------------------------
# POST /policy_rules — GENERIC policy-rules reader (born generic per the birth rule).
# engine-o is a thin typed-triples WINDOW onto a named graph: it CONSTRUCTs the rule
# subgraph and returns Turtle (types intact — CONSTRUCT, not SELECT, because the SELECT
# path stringifies RDF terms and `bool("false")` is truthy). It makes NO rules-judgment:
# whether the graph holds valid rules, an empty ruleset, or garbage is the CONSUMER's call
# (restate_analyst's loader/validator, which is the only thing that interprets rulesets).
# Raw /policy_rules Turtle is NOT a rules API — consumers go through the loader/validator.
# ---------------------------------------------------------------------------
async def _run_ask(query: str) -> bool:
    if not _JENA_ENDPOINT:
        raise HTTPException(status_code=503, detail="Jena query endpoint not configured")
    async with _jena_client() as client:
        resp = await client.post(_JENA_ENDPOINT, data={"query": query},
                                 headers={"Accept": "application/sparql-results+json"})
        resp.raise_for_status()
        return bool(resp.json().get("boolean", False))


class PolicyRulesRequest(BaseModel):
    graph: str                       # the named graph / domain to read (e.g. "SUSTAINMENT")
    ruleset_label: str = ""          # advisory (v1: one ruleset per graph); echoed for traceability


# ---------------------------------------------------------------------------
# POST /page_for_subject — engine-docs' one mesh read (ADR-0037's corpus).
#
# THE STORE IS JENA, NOT NEO4J, AND THAT IS THE FINDING THIS ROUTE ENCODES. `DocPage`
# individuals declare zero `owl:Class`, so doc-tools' `sync_jena_ontologies_to_neo4j` takes its
# class-less third case and SKIPS the Neo4j write — `prime_databases.py:456`: *"the Jena
# named-graph load, which is where the doc route reads, still succeeds."* There are no DocPage
# rows in Neo4j by design, so this is a MeshOntology operation and lives on engine-o's SPARQL
# executor rather than its driver.
#
# WHY A ROUTE AND NOT AN IMPORT. `doc_pages` holds no driver and engine-docs could import it —
# but it would then need an executor, which means a Jena client, which is the driver that engine
# being "born without one" exists to demonstrate. Calling a named operation on a peer is the
# permitted pattern; holding a store address is not.
#
# EMPTY IS AN ANSWER AND NEVER A FAILURE. engine-docs turns `[]` into an abstain naming the
# subject; a 500 here would make "nothing explains this yet" — the normal state of a young
# corpus — indistinguishable from a broken read.
# ---------------------------------------------------------------------------
class PageForSubjectRequest(BaseModel):
    subject: str
    # `str | None`, NOT `Optional[str]`, AND THE COMMENT ABOVE IS WHY IT MATTERS. This file carries
    # `from __future__ import annotations`, `Optional` is never imported here, and Pydantic v2
    # resolves field annotations at runtime — so the original spelling made this route return 500
    # on EVERY call, including the empty-is-an-answer case the comment above exists to protect.
    audience: str | None = None


@app.post("/page_for_subject")
async def page_for_subject_route(request: PageForSubjectRequest) -> dict:
    """Pages whose `mesh:explains` includes `subject`, in the ruled order.

    `subject` is the RAW SLOT VALUE — a CURIE in the happy case and sometimes a NAME, because the
    verb is polymorphic over every class and the slot declares no referent.
    """
    rows = await execute_sparql(_build_page_query(request.subject), domain="DOCS")
    pages = _order_doc_pages(_doc_rows_to_pages(rows), request.audience)
    # A page is shown only if the caller may `can_read` its own IRI (always on; order unchanged).
    pages = await _keep_documents_caller_may_read(pages, lambda p: p.get("iri"))
    return {"subject": request.subject, "pages": pages, "count": len(pages)}


def _verified_initiator() -> Initiator | None:
    """Who called, as the token check verified them, or None. Never a name from a request body."""
    caller = _current_caller()
    who = str(getattr(caller, "authz_id", None) or "").strip()
    if not who or not getattr(caller, "verified", False):
        return None
    service = who.casefold().startswith(_caller_binding.NON_PERSON_PREFIXES)
    return Initiator(subject=who, kind="service" if service else "person")


def _rules_read(result: MeshResult) -> list:
    """The rows, or the raise that answers 500 as an unanswered store always has on this route."""
    try:
        return rows_or_refuse(result, what="policy_rules")
    except SubstrateUnavailable as refused:
        refused.failure_reason = read_reason(result)
        raise


@app.post("/policy_rules")
async def policy_rules(request: PolicyRulesRequest) -> dict:
    """Return the rule subgraph of a named graph as Turtle, plus whether the graph holds any triples.
    engine-o interprets NOTHING: the consumer (restate_analyst's loader+validator) parses the Turtle,
    loads the ruleset, and decides not_found / empty / invalid / ok. Turtle preserves RDF term types so
    boolean rule conditions survive (a SELECT would not). A name with no letter or digit in it names no
    graph: the reply is an empty graph's, and no store is asked. The read is made as the verified
    caller. With no verified caller no store is asked either, and the reply is the one for a store
    that did not answer."""
    if not names_a_graph(request.graph):
        print("[Engine O] policy_rules: not read, reason=blank_graph")
        return {"turtle": "", "graph_nonempty": False,
                "graph": request.graph, "ruleset_label": request.ruleset_label}
    if not _JENA_ENDPOINT:
        raise HTTPException(status_code=503, detail="Jena query endpoint not configured")
    who = _verified_initiator()
    if who is None:
        print("[Engine O] policy_rules: not read, reason=caller_not_verified")
        raise SubstrateUnavailable("policy_rules: no verified caller to read as")
    graphs = graphs_of(request.graph)
    rules = _rules_read(await asyncio.to_thread(
        _JENA_ONTOLOGY.construct_where, who, graphs=graphs,
        of_type=_RULE_TYPES, with_predicate=(_CHANGE_CLASS_PRED,)))
    held = _rules_read(await asyncio.to_thread(_JENA_ONTOLOGY.holds_triples, who, graphs=graphs))
    return {"turtle": rules[0] if rules else "", "graph_nonempty": bool(held),
            "graph": request.graph, "ruleset_label": request.ruleset_label}


# ---------------------------------------------------------------------------
# POST /declared_query — a declared-query verb, served by NAME (ADR-0046-adjacent; see
# `agent_fleet/utils/declared_query.py`). A mesh read whose question is DATA: the caller names a
# verb and passes parameter values, and engine-o loads the declaration from its OWN baked policy
# tree. THE QUERY TEXT NEVER CROSSES THE WIRE — a route that executed caller-supplied SPARQL would
# let any holder of a service token read any graph, and leave the domain scoping to the caller.
# ---------------------------------------------------------------------------
try:  # pragma: no cover - import path differs by runtime
    from utils.declared_query import (  # type: ignore[no-redef]
        DeclaredQueryError, build_selects, documents_read, load_query_verbs, policy_root,
        shape_selects, to_projection, verb_dirs,
    )
except ImportError:  # pragma: no cover - flattened runtime has no `agent_fleet` package
    from agent_fleet.utils.declared_query import (
        DeclaredQueryError, build_selects, documents_read, load_query_verbs, policy_root,
        shape_selects, to_projection, verb_dirs,
    )


class DeclaredQueryRequest(BaseModel):
    verb: str
    params: dict[str, str] = Field(default_factory=dict)
    # Whom a service caller acts for. Honoured only for a verified service with a `door: engine-o`
    # row naming `declared_query` (policy/gateway_delegates.yaml); see caller_binding.
    on_behalf_of: str = ""


def _declared_query_refused(capability: str) -> HTTPException:
    return HTTPException(status_code=403, detail={
        "error": "not_entitled",
        "message": f"You may not run this declared query ({capability}). You can request access.",
        "refusal": {
            "policy_id": f"capability_grants:{capability}",
            "missing_binding": f"can_invoke {capability}",
            "candidates": [],
        },
    })


def _declared_query_document_refused() -> HTTPException:
    # The document is NOT named: the refusal says what to request, never what the person may not
    # read or whether it exists.
    return HTTPException(status_code=403, detail={
        "error": "not_entitled",
        "message": "This answer is drawn from a document you may not read. You can request access.",
        "refusal": {
            "policy_id": "asset_grants",
            "missing_binding": "reader(document)",
            "candidates": [],
        },
    })


@app.post("/declared_query")
async def declared_query_route(request: DeclaredQueryRequest) -> dict:
    """Load the named verb from the registry, bind its params, run its selects and shape the
    rows. Unknown verb -> 404 (nothing to serve); bad params or an unshapeable answer ->
    422 (the caller's request); a registry that fails to load -> 500 (engine-o's own tree, not the
    caller's). Each select runs through the SAME `execute_sparql` scope wrap every other route
    uses, so a substrate outage surfaces exactly as it does at `/instances_by_property` — a raise
    that reaches the caller as a 5xx, never a quiet `[]`.

    WHO MAY ASK, before any select runs. The caller is the VERIFIED caller (`_bound`); a service
    that states `on_behalf_of` is bound as that person only with a declared delegate row. No
    verified caller -> 401. The bound subject must hold `can_invoke` on the verb's declared
    capability, asked of the directory EVERY time, not behind ENABLE_AGENTIC_AUTH: the case runner
    asks the same question for the same person, unconditionally, before it calls. No -> 403.

    WHAT THE ANSWER READS, while ENABLE_AGENTIC_AUTH is on (the flag E and W's document gates
    follow). Each select's declared `documents` are projected too, each distinct id is asked
    `can_read` once, and the rows are cut back to the declared projection. One unreadable
    document, or a row naming none, refuses the WHOLE answer (403): a walk with a row taken out
    reads as a walk with nothing there. A directory outage at either check -> 503."""
    _, binding = await _bound(request, route="declared_query", email_field=None,
                              grant_field=None, delegate_field="on_behalf_of")
    if binding.kind == _caller_binding.ANONYMOUS or not binding.subject:
        raise HTTPException(status_code=401, detail={
            "error": "unauthenticated",
            "message": "a declared query is answered only to a verified caller",
        })
    try:
        verbs = load_query_verbs(verb_dirs(policy_root()))
    except DeclaredQueryError as exc:
        _failure_log.error("[Engine O] declared-query registry could not be read: %s", failure(exc))
        raise HTTPException(status_code=500, detail=f"declared-query registry: {failure_reason(exc)}") from exc
    decl = verbs.get(request.verb)
    if decl is None:
        raise HTTPException(
            status_code=404, detail=f"no declared-query verb named {request.verb!r}")
    if not await asyncio.to_thread(_directory_check, "capability", decl.capability, "can_invoke",
                                   binding.subject):
        logging.warning("declared query REFUSED: verb=%s capability=%s subject=%s via=%s",
                        decl.verb, decl.capability, binding.subject, binding.via or "-")
        raise _declared_query_refused(decl.capability)
    check_documents = ENABLE_AGENTIC_AUTH
    try:
        built = build_selects(decl, request.params, documents=check_documents)
    except DeclaredQueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    rows_by_select: dict[str, list[dict]] = {}
    for name, q in built.items():
        rows_by_select[name] = await execute_sparql(q, domain=decl.domain)
    if check_documents:
        ids: set[str] = set()
        for name, s in decl.selects.items():
            got, unbound = documents_read(s, rows_by_select[name])
            if unbound:
                logging.warning("declared query REFUSED: verb=%s select=%s has %d row(s) naming "
                                "no document", decl.verb, name, unbound)
                raise _declared_query_document_refused()
            ids |= got
        for doc_id in sorted(ids):
            if not await asyncio.to_thread(_directory_check, "document", doc_id, "can_read",
                                           binding.subject):
                logging.warning("declared query REFUSED: verb=%s subject=%s may not read %s",
                                decl.verb, binding.subject, doc_id)
                raise _declared_query_document_refused()
        rows_by_select = {name: to_projection(s, rows_by_select[name])
                          for name, s in decl.selects.items()}
    try:
        selects = shape_selects(decl, rows_by_select)
    except DeclaredQueryError as exc:
        _failure_log.warning("[Engine O] declared query %s: the rows do not have the declared shape: %s",
                           decl.verb, failure(exc))
        raise HTTPException(
            status_code=422, detail=f"the rows of {decl.verb!r} do not have the shape it declares"
        ) from exc
    return {"verb": decl.verb, "domain": decl.domain, "selects": selects}


class FindCompatibleVerbsRequest(BaseModel):
    subject_uri: str
    # How many subClassOf hops to walk. 0 = direct edges only;
    # 5 is a sensible default for most ontologies. Set higher when the
    # class hierarchy is deep.
    max_hops: int = 5
    # When set, only return verbs whose domains overlap with these
    # (or are domain-agnostic). Mirrors the entitled_domains filter on
    # /search_predicates.
    entitled_domains: list[str] = Field(default_factory=list)
    # THE PERSON THE ASK IS FOR, as the gateway names them (its `on_behalf_of`, the caller's
    # authz_id). With `COMPATIBLE_VERBS_VIA_MESH` on, every read this route makes is attributed to
    # this person, minted `kind="person"`, and a blank value is refused. NOT the SDK's
    # `Initiator.on_behalf_of`, which makes a DELEGATE, and `MeshGraph`/`MeshOntology` reads refuse
    # a delegate. With the flag off it is accepted and unused, so a caller can send it first.
    on_behalf_of: str = ""


class CompatibleVerb(BaseModel):
    """One candidate verb from the compat walk.

    A FIELD HERE IS THE SIXTH OF SEVEN SITES a registration property must be named at,
    and the Cypher RETURN (5) and the constructor below (7) are the neighbours most often
    forgotten with it. See
    docs/plans/a-registration-property-must-be-enumerated-seven-times.md.
    """
    verb_iri: str
    verb_local: str
    input_uri: str
    output_uri: str
    endpoint_url: str | None = None
    owner_persona: str | None = None
    domains: list[str] = Field(default_factory=list)
    cost_class: str | None = None
    requires_human_approval: bool = False
    hops: int = 0
    #: WHICH RULE ADMITTED THIS VERB, and it decides how the classifier must be told
    #: about it. `subject` = the verb operates ON this class. `referent` = the verb is
    #: PARAMETERISED BY it and answers about its own class.
    #:
    #: NOT COSMETIC. Measured 2026-09-16: the classifier was handed a referent-admitted
    #: verb under the enum's uniform "operates on X" framing, scored it SECOND of seven
    #: on semantics, and refused it on SUBSTRATE grounds — "none of the predicates that
    #: operate on ProductionLot provide supplier-concentration information". It was
    #: right about the framing and the framing was wrong.
    compatibility: str = "subject"
    #: `compatibility` may also be `follow_on` (FOLLOW_ON_OFFERS on): the verb acts on the rows of
    #: `follows`, whose row class is `follow_on_class`, keyed by `follow_on_key`.
    follows: str | None = None
    follow_on_class: str | None = None
    follow_on_key: str | None = None
    # WHAT THE VERB TAKES — the same family as `arity` and `required_args` below: a
    # DECLARED fact asserted at registration and never inferred. Carried as the JSON
    # STRING the graph holds, because a Neo4j property cannot hold a list of maps;
    # decoded by the supervisor through slot_acceptance.decode_declarations.
    #
    # DEFAULTED so an unregistered or older verb is unchanged, and "[]" is what the
    # guard reads as declare-nothing-accept-nothing.
    #
    # This model is the SIXTH place in the chain that enumerates properties by name, and
    # every earlier one dropped the key in silence when it was not listed. A field
    # missing here is indistinguishable from a verb that declares nothing.
    slots: str = "[]"
    # ARITY (query-shape eligibility, ADR-0008 follow-up). A DECLARED fact
    # about the verb's input cardinality: "set" (operates on the collection
    # — enumerateCatalog), "single" (operates on one asset — describeAsset),
    # or "any"/null (neutral). Asserted at registration, NEVER inferred from
    # definition prose. The supervisor gates verb eligibility on
    # (query-arity from instance_resolved) so a set-query never resolves to
    # a single-asset verb. null → treated as "any" (never excluded).
    arity: str | None = None
    # ARGUMENT-FIT (eligibility intersection's 4th term). DECLARED argument
    # keys the verb cannot run without (e.g. ["tag"]); the supervisor drops the
    # verb for a query that cannot supply them. Asserted at registration, never
    # inferred. Empty/absent → unconstrained (never excluded — like null arity).
    required_args: list[str] = Field(default_factory=list)


class FindCompatibleVerbsResponse(BaseModel):
    subject_uri: str
    verbs: list[CompatibleVerb] = Field(default_factory=list)
    # Diagnostic: how Neo4j answered. Helps when the answer is empty.
    cypher_executed: str | None = None


# THE SENTINEL FOR "NOT IN THE SUBJECT'S ANCESTOR CHAIN". Module-level so it has exactly ONE
# declaration: `_pick_best_per_verb` (below, inside `classify_predicate`) reads ancestor distance
# against it, and LEG 3 of `_FIND_COMPAT_VERBS_CYPHER` is substituted with it the same way
# `$MAXHOPS$` is — a second `10**6` written into the Cypher would be a second declaration of one
# sentinel, free to drift the day either changes. LEG 3 admits a verb with no real hop count (the
# referent's FLAG admits it, not a walk from `start`), and this is the value that tells
# `_pick_best_per_verb` "treat this exactly as unreachable", same as a LEG 1/2 candidate that
# never returned.
UNREACHABLE = 10**6

# THE CANDIDATE UNIVERSAL REFERENTS, AS A TYPE FACT. LEG 3 no longer uses this set (it reads the
# node property `universal_referent`, see the comment in `_FIND_COMPAT_VERBS_CYPHER`); it survives
# for `_docs_pool_accepts`, which asks whether a slot's DECLARED referent is universal. A second
# universal referent needs its IRI added here the same way it needs adding to
# `agent_fleet/docs_agent/slots.py`'s `REFERENTS`. `mesh:Thing` is the one
# declared today (`setup/ontologies/mesh_system.ttl:736`) — engines are independently deployed
# with no shared import path between them, so this is not a second copy of a Python constant, it
# is the SAME IRI read out of the SAME ttl by two engines that cannot import one another.
_CANDIDATE_UNIVERSAL_REFERENTS: tuple[str, ...] = (
    "http://invincible-agent/mesh#Thing",
)

# NB on the shape of this query: the `*0..N` form is the trick that
# unifies "the subject's own class" with "any registered ancestor"
# under a single MATCH — at hop=0, `scope` rebinds to `start`. We
# initially tried an OPTIONAL MATCH variant that mixed
# `collect(DISTINCT ancestor) + [start]` in a single WITH clause; Neo4j
# rejects it on implicit-grouping grounds. The form below is the one
# that passes cypher-shell validation against the live graph.
_FIND_COMPAT_VERBS_CYPHER = """
// LEG 1 - COVERAGE. Verbs whose registered `input_uri` covers the subject's class chain.
// This is ADR-0018's original rule and it is unchanged.
MATCH (start:OntologyClass {uri: $subject_uri})
MATCH (start)-[:subClassOf*0..$MAXHOPS$]->(scope:OntologyClass)
WITH start, collect(DISTINCT scope) AS scopes
UNWIND scopes AS scope
MATCH (scope)-[r]->(o:OntologyClass)
WHERE r.iri IS NOT NULL
  AND coalesce(r.endpoint_url, '') <> ''
RETURN DISTINCT
    r.iri                         AS verb_iri,
    type(r)                       AS verb_local,
    scope.uri                     AS input_uri,
    o.uri                         AS output_uri,
    r.endpoint_url                AS endpoint_url,
    r.owner_persona               AS owner_persona,
    coalesce(r.domains, [])       AS domains,
    r.cost_class                  AS cost_class,
    coalesce(r.requires_human_approval, false) AS requires_human_approval,
    r.arity                       AS arity,
    r.required_args               AS required_args,
    // WHAT THE VERB TAKES. A JSON STRING (a Neo4j property cannot hold a list of maps),
    // decoded by the supervisor via iagent_pure.slot_acceptance.decode_declarations.
    //
    // COMMENT SYNTAX IS `//`, NOT `--`. The first version of this block used SQL-style
    // `--`; Neo4j rejected the ENTIRE query with a SyntaxError and /find_compatible_verbs
    // returned 500 - routing down, from a comment. Verified on the live graph:
    // `RETURN 1 -- c` raises CypherSyntaxError, `RETURN 1 // c` returns normally.
    //
    // THE FIFTH ENUMERATION IN THIS CHAIN, and every earlier one dropped a key in
    // silence: the doc-tools allowlist (retired), the registrar's rel_props builder,
    // the registration manifest, the DataHub custom props, and now this RETURN. A
    // property that exists on the relationship still reaches nobody unless it is named
    // HERE, and the failure looks exactly like "the verb declared nothing".
    coalesce(r.slots, '[]')       AS slots,
    length(shortestPath((start)-[:subClassOf*0..$MAXHOPS$]->(scope))) AS hops,
    'subject'                     AS compatibility

UNION ALL

// LEG 2 - PARAMETERISATION. Verbs that declare a REQUIRED slot whose referent covers the
// subject. Such a verb is still compatible with the subject under ADR-0018 - it is
// PARAMETERISED BY it rather than ABOUT it - so the guarantee is preserved: a verb with
// neither coverage nor a referent match still never enters the classifier's enum.
//
// WHY THIS LEG EXISTS, measured 2026-09-15. `how concentrated is purchasing on lot 4`
// resolved its subject to cost#ProductionLot (0.90) over cost#Supplier (0.29), because the
// only resolvable instance in the sentence is the lot. `costSupplierConcentration` hangs off
// cost#Supplier and declares `lot` as a REQUIRED slot with referent cost#ProductionLot - so
// the verb that answers the question could not enter the enum, and the classifier picked
// correctly from the five ProductionLot verbs it was given. The synonym
// "how concentrated is purchasing" sits on the right verb and never got to compete.
//
// EDGES, NOT A PARSE. `r.slots` is a JSON string, so reading referents in Cypher would mean
// parsing the declaration at query time - a SECOND implementation of it, which is how two
// readers of one declaration come to disagree. The registrar derives this edge from the row
// it already holds, and the pool reads edges through the same door coverage uses.
MATCH (start:OntologyClass {uri: $subject_uri})
MATCH (start)-[:subClassOf*0..$MAXHOPS$]->(ref:OntologyClass)
MATCH (vsubj:OntologyClass)-[p:PARAMETERISED_BY]->(ref)
WHERE coalesce(p.required, false) = true
  AND p.verb_iri IS NOT NULL AND p._tool_urn IS NOT NULL
MATCH (vsubj)-[r]->(o:OntologyClass)
// IDENTITY IS (verb_iri, _tool_urn), THE SAME PAIR THE PREDICATE EDGE USES. Joining on
// verb_iri alone would let ONE provider's parameterisation admit ANOTHER provider's verb:
// measured 2026-09-15, 13 verbs are registered by more than one provider and 4 of those
// carry referent slots - `mesh:finVarianceDrivers` is offered by engine_fin_finance FROM
// Program and by engine_fin_finance_by_subject FROM ControlAccount, both declaring
// program_id. The registrar file already records this lesson for the predicate edge:
// "without _tool_urn in the match-key, N providers offering the same predicate collapse
// into one edge with last-write-wins".
WHERE r.iri = p.verb_iri AND r._tool_urn = p._tool_urn
  AND coalesce(r.endpoint_url, '') <> ''
RETURN DISTINCT
    r.iri                         AS verb_iri,
    type(r)                       AS verb_local,
    // THE VERB'S OWN SUBJECT, not the resolved one. This is the half that makes the binding
    // correct downstream: the answer is about SUPPLIERS, and the resolved lot goes into the
    // slot. Returning the resolved subject here would say the verb is about the lot.
    vsubj.uri                     AS input_uri,
    o.uri                         AS output_uri,
    r.endpoint_url                AS endpoint_url,
    r.owner_persona               AS owner_persona,
    coalesce(r.domains, [])       AS domains,
    r.cost_class                  AS cost_class,
    coalesce(r.requires_human_approval, false) AS requires_human_approval,
    r.arity                       AS arity,
    r.required_args               AS required_args,
    coalesce(r.slots, '[]')       AS slots,
    length(shortestPath((start)-[:subClassOf*0..$MAXHOPS$]->(ref))) AS hops,
    'referent'                    AS compatibility

UNION ALL

// LEG 3 - UNIVERSAL REFERENT. A verb whose REQUIRED slot's referent is flagged UNIVERSAL is
// compatible with EVERY class subject - not because the referent covers the subject's ancestor
// chain (LEG 2's rule), but because the referent declares itself unconstrained. `mesh:explain`
// is the first verb this reaches: its subject is "every class in the graph", so no single domain
// class is an honest referent for it.
//
// NOTHING IS `subClassOf` `mesh:Thing`, BY DESIGN (setup/ontologies/mesh_system.ttl:736).
// Asserting a hierarchy - every routable class a subclass of `mesh:Thing` - would be a ratified
// superclass over ~24,000 nodes for one verb's benefit, and it would widen every class-chain
// query in the system. So the universality is a DECLARED FLAG on the referent class, never a
// position in the class tree, and this leg admits on the flag rather than on coverage - which is
// exactly why LEG 2's `subClassOf*` walk can never reach `mesh:Thing` and why that is correct.
//
// THE FLAG IS READ FROM THE NEO4J NODE PROPERTY `universal_referent`, ABSENT = FALSE (architect
// ruling 2026-10-17, on 7f's ruling 5). doc-tools' ontology sync writes it onto the
// `:OntologyClass` node (`doc_tools/assets/ontology_assets.py UNIVERSAL_REFERENT_PROPERTY`, snake_case;
// today exactly `mesh#Thing` carries it, `true`), so this leg reads the graph it already queries and
// no longer asks Jena. The Jena read it replaces was refused for the service initiator on every call
// and degraded to an empty list, so LEG 3 never fired. `coalesce(..., false)` is the rule for a
// class that was never flagged AND for one whose flag was withdrawn: a Cypher `SET c.prop = null`
// REMOVES the property, so "absent" is the only shape an un-flagged class can take, and it must
// read as false. The IRI is still never baked into this query - the flag is the data.
//
// SCOPED TO CLASSES ON BOTH ENDS. `start` must already be a registered `:OntologyClass` - never
// a bare string that happens to match `$subject_uri` - and the referent match requires
// `ref:OntologyClass`, so a universal-referent IRI that is not a graph class admits nothing.
MATCH (start:OntologyClass {uri: $subject_uri})
MATCH (ref:OntologyClass)
WHERE coalesce(ref.universal_referent, false) = true
MATCH (vsubj:OntologyClass)-[p:PARAMETERISED_BY]->(ref)
WHERE coalesce(p.required, false) = true
  AND p.verb_iri IS NOT NULL AND p._tool_urn IS NOT NULL
// IDENTITY IS (verb_iri, _tool_urn), THE SAME PAIR LEG 2 JOINS ON. Joining on verb_iri alone
// would let one provider's parameterisation admit ANOTHER provider's verb - LEG 2's comment
// above records the measurement (13 verbs registered by more than one provider) and the same
// arithmetic applies here.
MATCH (vsubj)-[r]->(o:OntologyClass)
WHERE r.iri = p.verb_iri AND r._tool_urn = p._tool_urn
  AND coalesce(r.endpoint_url, '') <> ''
RETURN DISTINCT
    r.iri                         AS verb_iri,
    type(r)                       AS verb_local,
    // THE VERB'S OWN SUBJECT, exactly as LEG 2 returns it - `mesh:explain`'s answer is about
    // `mesh:DocPage`, never about `start`, whatever class actually asked the question.
    vsubj.uri                     AS input_uri,
    o.uri                         AS output_uri,
    r.endpoint_url                AS endpoint_url,
    r.owner_persona               AS owner_persona,
    coalesce(r.domains, [])       AS domains,
    r.cost_class                  AS cost_class,
    coalesce(r.requires_human_approval, false) AS requires_human_approval,
    r.arity                       AS arity,
    r.required_args               AS required_args,
    coalesce(r.slots, '[]')       AS slots,
    // NO REAL HOP COUNT EXISTS - `start` was never walked to `ref`, only checked for existing as
    // a class. The sentinel says "not in the subject's ancestor chain", exactly as it does
    // inside `_pick_best_per_verb`'s ranking below: this verb is admitted by the referent's
    // FLAG, not by any distance from `start`, and substituted the same way `$MAXHOPS$` is so
    // there is exactly one declaration of the sentinel, not a literal re-typed into the Cypher.
    $UNREACHABLE$                 AS hops,
    'universal'                   AS compatibility
"""

# THE THREE LEGS, SPLIT WHERE THE STATEMENT JOINS THEM. With `COMPATIBLE_VERBS_VIA_MESH` on, all
# three are read through `MeshGraph.verbs_for`, in one statement. The conformance test holds the
# adapter's legs equal to these, comments stripped, but for LEG 3's `hops`: the adapter returns
# `None` there and `_compat_rows_via_mesh_sync` maps it to `UNREACHABLE`, which is what the text
# above writes on that line. This module runs the text above only with the switch off.
_COMPAT_LEGS = _FIND_COMPAT_VERBS_CYPHER.split("\nUNION ALL\n")

#: `/find_compatible_verbs` through the mesh interfaces: all three legs via `MeshGraph.verbs_for`
#: as the person the request names in `on_behalf_of`. ON by default: every
#: caller of the route now hands the person down (the seal derives the callers and holds each to
#: it), so the 400 for a request with no person is reached only by a caller that is itself wrong.
#: LEG 3 reads the node flag on both paths (ruling 2026-10-17), so the pool gains `mesh:explain`
#: on every class subject either way; LEGs 1 and 2 answer what they answer off. Turn it off with
#: `COMPATIBLE_VERBS_VIA_MESH=false` (one statement, no identity, no 400s).
#: `tests/routing/test_find_compatible_verbs_via_mesh_graph.py` is the flag on/off seal.
COMPATIBLE_VERBS_VIA_MESH = os.getenv(
    "COMPATIBLE_VERBS_VIA_MESH", "true"
).lower() in ("true", "1", "yes")


def _compat_rows_via_mesh_sync(
    subject_uri: str, max_hops: int, on_behalf_of: str
) -> tuple[list[dict], str]:
    """The flag-on rows: all three legs from `Neo4jGraph.verbs_for`, one read, as the person.
    Blocking; call via a thread.

    THREE PLACES THIS DIFFERS FROM THE FLAG-OFF ROUTE, each a refusal or a 5xx, never a
    different list:

    1. **Identity.** A blank `on_behalf_of` is a 400 before any read, as `/resolve`'s mesh arm
       refuses a blank `user_email`: `Initiator(subject="", kind="person")` passes the type and is
       provenance nobody can be asked about. The incumbent route takes no identity at all.
    2. **The hop bound.** `verbs_for` walks `_VERBS_FOR_HOP_BOUNDS`; the incumbent clamps to
       0..10. A `max_hops` outside the bound is a 400 naming it, not a quiet clamp.
    3. **The 503.** `failed` and `unreachable` from `verbs_for` is a 503, not the incumbent's
       500. Both are 5xx to every caller.

    ONE PLACE IT IS MADE THE SAME. `verbs_for` reports a LEG 3 row's `hops` as `None`: the verb was
    admitted by the referent's flag and never walked to. The incumbent statement writes
    `UNREACHABLE` on that row and everything after this function ranks against it, so the `None`
    becomes `UNREACHABLE` HERE, for `'universal'` rows only. Left unmapped, the response model's
    `int(hops or 0)` would read it as distance ZERO, the closest possible verb.
    """
    person = (on_behalf_of or "").strip()
    if not person:
        raise HTTPException(
            status_code=400,
            detail=(
                "COMPATIBLE_VERBS_VIA_MESH is on and this request carries no on_behalf_of. The "
                "mesh reads are attributed to a person or they are not made. Send the person the "
                "ask is for, or run with the flag off."
            ),
        )
    lo, hi = _VERBS_FOR_HOP_BOUNDS
    if not lo <= max_hops <= hi:
        raise HTTPException(
            status_code=400,
            detail=(
                f"COMPATIBLE_VERBS_VIA_MESH is on and max_hops={max_hops} is outside the "
                f"[{lo}, {hi}] MeshGraph.verbs_for walks."
            ),
        )
    initiator = Initiator(subject=person, kind="person")
    answer = Neo4jGraph(driver=_NEO4J_DRIVER).verbs_for(initiator, subject_uri, max_hops=max_hops)
    if answer.outcome in ("failed", "unreachable"):
        _failure_log.error("[Engine O] verbs_for did not answer: Neo4jGraph %s", read_failure(answer, "NEO4J_URI"))
        raise HTTPException(
            status_code=503,
            detail=f"MeshGraph.verbs_for did not answer: {read_reason(answer)}",
        )
    rows = [dict(r) for r in (answer.rows or [])]
    for row in rows:
        if row.get("compatibility") == "universal" and row.get("hops") is None:
            row["hops"] = UNREACHABLE
    return rows, "// LEGs 1, 2 and 3: MeshGraph.verbs_for, as the person, one statement"


@app.post("/find_compatible_verbs", response_model=FindCompatibleVerbsResponse)
async def find_compatible_verbs(
    request: FindCompatibleVerbsRequest,
) -> FindCompatibleVerbsResponse:
    """Cypher-only: which predicates can operate on this subject?

    The Cypher walks ``(subject)-[:subClassOf*0..max_hops]->(ancestor)``
    then collects every ``(ancestor)-[r]->(_)`` where ``r.iri`` is set
    (i.e., the edge is a registered predicate). The result is the set
    of verbs whose registered ``input_uri`` covers the resolved subject
    via the class hierarchy. Returns an empty list when:

      - The subject_uri isn't in the OntologyClass graph (cold ontology
        load, typo, or a UNKNOWN subject from /resolve).
      - No verb has a registered edge that the subject's class chain
        reaches in max_hops hops.

    Empty list → the supervisor's caller routes to the generalist
    fallback. Non-empty list → caller passes the verb_iris into
    /classify_predicate as compatible_verb_iris.
    """
    request, _ = await _bound(request, route="find_compatible_verbs", email_field="on_behalf_of")
    if not _NEO4J_DRIVER:
        raise HTTPException(status_code=503, detail="Neo4j driver not initialized.")

    max_hops = max(0, min(10, int(request.max_hops or 5)))
    view = _ClassView(request.on_behalf_of)  # one for the request: the follow-on walks share it
    async def _walk(subject_uri: str) -> tuple[list[CompatibleVerb], str]:
        """Today's rows, dedupe and entitled-domain filter, for one subject class."""
        if COMPATIBLE_VERBS_VIA_MESH:
            rows, cypher = await asyncio.to_thread(
                _compat_rows_via_mesh_sync, subject_uri, max_hops, request.on_behalf_of
            )
        else:
            cypher = (
                _FIND_COMPAT_VERBS_CYPHER
                .replace("$MAXHOPS$", str(max_hops))
                .replace("$UNREACHABLE$", str(UNREACHABLE))
            )
            def _run() -> list[dict]:
                with _NEO4J_DRIVER.session() as session:
                    return [
                        dict(r)
                        for r in session.run(cypher, subject_uri=subject_uri)
                    ]

            try:
                rows = await asyncio.to_thread(_run)
            except Exception as exc:
                _failure_log.error("[Engine O] Neo4j compatibility query failed: %s", failure(exc, "NEO4J_URI"))
                raise HTTPException(
                    status_code=500,
                    detail=f"Neo4j compatibility query failed: {failure_reason(exc)}",
                ) from exc

        # Before the dedupe: a withheld registration must not displace one the caller may see.
        rows = _offerable(rows, await view.viewable(_named_classes(rows)), route="find_compatible_verbs")

        # ── DEDUPE THE TWO LEGS, SUBJECT WINNING ────────────────────────────────────────────
        #
        # A verb that declares a required slot whose referent IS its own subject class is admitted
        # by BOTH legs — `costLotBreakdown` operates on ProductionLot and takes a `lot`. Measured
        # 2026-09-15 on the live graph: twelve rows for cost#ProductionLot, SEVEN DISTINCT VERBS,
        # five of them returned twice.
        #
        # It is not a correctness bug — the classifier picks one verb and a duplicate candidate
        # cannot produce a wrong answer — but it is a WRONG COUNT everywhere a count is shown, and
        # padding in the enum the LLM reads. `candidate_count: 12` on a card is a statement about
        # seven things.
        #
        # SUBJECT WINS, and the direction matters rather than being arbitrary: a verb reachable
        # BOTH ways is one that operates on the subject, and that is the stronger claim. Reporting
        # it as `referent` would say the answer is about some other class when it is about this one,
        # which is the binding that decides whether an instance is bound or goes in a slot.
        _seen: dict = {}
        _deduped: list[dict] = []
        for _r in rows:
            _key = (_r.get("verb_iri"), _r.get("endpoint_url"))
            _prev = _seen.get(_key)
            if _prev is None:
                _seen[_key] = len(_deduped)
                _deduped.append(_r)
            elif _r.get("compatibility") == "subject" and _deduped[_prev].get("compatibility") != "subject":
                _deduped[_prev] = _r
        rows = _deduped

        entitled = {d.upper() for d in (request.entitled_domains or [])}
        verbs: list[CompatibleVerb] = []
        for row in rows:
            verb_domains = [d.upper() for d in (row.get("domains") or [])]
            # required_args: robust to native list (Neo4j array) OR comma-joined
            # string (some registrars serialize lists as CSV for parity).
            _raw_req = row.get("required_args")
            if isinstance(_raw_req, str):
                verb_required_args = [a.strip() for a in _raw_req.split(",") if a.strip()]
            else:
                verb_required_args = [str(a).strip() for a in (_raw_req or []) if str(a).strip()]
            # Scope filter: same semantics as /search_predicates. Empty entitled
            # = pass through; empty verb domains = domain-agnostic (always
            # keep); intersection > 0 = compatible.
            if entitled and verb_domains:
                if not entitled.intersection(verb_domains):
                    continue
            verbs.append(CompatibleVerb(
                verb_iri=str(row["verb_iri"]),
                verb_local=str(row["verb_local"]),
                input_uri=str(row["input_uri"]),
                output_uri=str(row["output_uri"]),
                endpoint_url=row.get("endpoint_url"),
                owner_persona=row.get("owner_persona"),
                domains=verb_domains,
                cost_class=row.get("cost_class"),
                requires_human_approval=bool(row.get("requires_human_approval", False)),
                arity=row.get("arity"),
                required_args=verb_required_args,
                # THE SEVENTH AND LAST ENUMERATION on this key's journey. The Cypher must
                # RETURN it, the model must declare it, and this constructor must pass it —
                # miss any one and the verb reports declaring nothing, with no error anywhere.
                slots=str(row.get("slots") or "[]"),
                hops=int(row.get("hops") or 0),
                compatibility=str(row.get("compatibility") or "subject"),
            ))
        return verbs, cypher

    verbs, cypher = await _walk(request.subject_uri)
    if offers_enabled():
        try:
            _rows = load_output_rows()
            _s = [v.model_dump() for v in verbs]
            _found = (follow_on_row_class(_rows[_v["output_uri"]]) for _v in _s
                      if _v["output_uri"] in _rows)
            _of = list(dict.fromkeys(_k[1] for _k in _found if _k is not None))
            # A follow-on names its row class, so a withheld one is not walked and offers nothing.
            _seen_of = await view.viewable(_of)
            _walks: dict[str, list[dict]] = {
                k: [w.model_dump() for w in (await _walk(k))[0]] if k in _seen_of else [] for k in _of}
            _offered = offer_follow_ons(_s, _rows, lambda k: _walks[k])
            _more = [CompatibleVerb(**o) for o in _offered]
        except _AuthorizerOutage:
            raise
        except Exception as exc:  # never a 500 and never a partial follow-on list
            logging.getLogger(__name__).warning("follow-on offers skipped: %s", failure(exc))
        else:
            verbs = verbs + _more

    return FindCompatibleVerbsResponse(
        subject_uri=request.subject_uri,
        verbs=verbs,
        cypher_executed=cypher.strip(),
    )


# ---------------------------------------------------------------------------
# POST /classify_predicate  (symmetric of /resolve)
# ---------------------------------------------------------------------------
#
# /resolve does vector-recall + LLM-precision for OntologyClass subjects.
# /classify_predicate does the same for predicates (verbs). The pair restores
# the symmetry ADR-0004 originally proposed and ADR-0009 Step F'.6 simplified
# away. The supervisor now calls /resolve then /classify_predicate as the
# two-step routing decision; VerifyVerbChoice + the yellow-zone gate are
# obsolete because the LLM IS the classifier, not a second-guess gate.

class ClassifyPredicateRequest(BaseModel):
    """Incoming request to the /classify_predicate endpoint."""
    query: str
    # Resolved subject from a prior /resolve call. Pass "UNKNOWN" when the
    # subject classifier returned UNKNOWN; the LLM falls back to judging
    # the predicate against the raw query alone.
    subject_uri: str = "UNKNOWN"
    subject_reasoning: str = ""
    # Domain scope from the JWT entitled_domains claim. The Weaviate
    # candidate set is filtered to predicates this caller is entitled to.
    entitled_domains: list[str] = Field(default_factory=list)
    # The person the read is attributed to, threaded from the supervisor's JWT the same way
    # ResolveRequest.user_email is. The FIELD defaults to the empty string so no existing caller
    # breaks; the FLAG is a separate default, and it is DEFAULT ON -- said in the decided form
    # because naming the flag beside the word "defaults" without a polarity is an undecided claim.
    # With ONTOLOGY_CLASS_POOL_VIA_MESH on, a blank value is refused rather than minted as an
    # anonymous person. See _predicate_pool_via_mesh_sync.
    user_email: str = ""
    # Primary domain used as the BAML domain field. Match what /resolve
    # was called with for consistency.
    domain: str | None = None
    # How many Weaviate candidates to put in front of the LLM. Higher =
    # better recall, more tokens. 10 mirrors /resolve's default.
    candidate_limit: int = 10
    # Audit context, the same two fields `SearchPredicatesRequest` carries. The audit row's
    # user_id is `user_email` above; there is deliberately no second identity field.
    # request_id is trace correlation (the supervisor sends its run id); audit_source labels
    # synthetic traffic ('user_request' | 'canary' | ...), defaulting to user_request when unset.
    request_id: str | None = None
    audit_source: str | None = None
    # ADR-0018 addendum (proper SPO): when populated, the LLM is
    # constrained to picking among ONLY these verb_iris — sourced from
    # the supervisor's prior call to /find_compatible_verbs (Cypher walk
    # of (subject)-[:subClassOf*]->()-[verb]->(o) over the predicate
    # graph). Bad (subject, verb) pairs become impossible because they
    # never enter the candidate enum. When empty list / None, the
    # endpoint falls back to the prior behavior of using Weaviate hybrid
    # as the recall step (subject is reasoning context only).
    compatible_verb_iris: list[str] = Field(default_factory=list)
    #: verb_iri -> "subject" | "referent": WHICH RULE ADMITTED EACH CANDIDATE.
    #: Absent or unknown reads as "subject", which is the pre-widening behaviour, so a
    #: supervisor that has not learned the field gets exactly the old enum text.
    verb_compatibility: dict[str, str] = Field(default_factory=dict)
    #: follow-on verb_iri -> the verb_iri whose rows it runs on (FOLLOW_ON_OFFERS). Empty = today.
    follow_on_of: dict[str, str] = Field(default_factory=dict)


class ClassifyPredicateResponse(BaseModel):
    """Response shape: the LLM's chosen verb + confidence + reasoning.

    The ``predicate`` field carries the full Weaviate record for the chosen
    verb (endpoint URL, owner_persona, domains, etc.) so the supervisor can
    dispatch without a second lookup. None when verb_iri == "UNKNOWN".
    """
    resolved_verb_iri: str
    confidence_score: float
    #: True when the model's confidence could not be read and stands at 0.5 (readable_confidence.py).
    #: A reply that carries it never seeds a workflow step.
    confidence_unread: bool = False
    reasoning: str | None = None
    # The full predicate record the supervisor needs to dispatch the
    # subtask: endpoint URL, owner_persona, domains, cost_class, etc.
    # Sourced from the Weaviate candidate that matched the LLM's pick.
    predicate: dict | None = None
    # For audit: the candidate verbs the LLM was permitted to choose from.
    candidate_verb_iris: list[str] = Field(default_factory=list)
    # Per-candidate semantic scores (Weaviate hybrid query→verb match) —
    # the "how close was each runner-up predicate" signal the decision-path
    # map draws as the alternate fan. Shape: [{verb_iri, score}]. Same axis
    # as the chosen verb's confidence context; captured so the map can sort
    # and label the alternates instead of showing anonymous dashed lines.
    candidate_scores: list[dict] = Field(default_factory=list)
    # Contract B observability: True when the LLM was actually invoked,
    # False when /classify_predicate short-circuited (subject resolved +
    # zero compatible verbs → NO_MATCH without burning an LLM call). The
    # standing-guard tests assert classify_called=False for known
    # zero-verb subjects so a future regression where the LLM gets
    # invoked anyway turns red immediately, before the cost or
    # confidently-wrong dispatch leaks downstream.
    classify_called: bool = True
    # Actions left out of the model's list for THIS request, sorted. Only the ones this request
    # would have reached (compatible ones, or the search's own candidates), never the whole
    # graph's list: a caller must not learn the name of an action outside its domains.
    not_offered_verb_iris: list[str] = Field(default_factory=list)


async def _get_subject_ancestor_chain(subject_uri: str, max_hops: int = 5) -> MeshResult:
    """Walk the subClassOf chain from ``subject_uri`` up to ``max_hops``.

    Returns ordered list of ``{uri, label, hops}`` dicts, where hops=0 is
    the subject itself. The chain is what the LLM in /classify_predicate
    needs to see in order to validate a verb's compatibility against
    inheritance rather than against the raw input_uri string —
    addresses the subClassOf-LLM-gap ADR-0018 amendment from 2026-06-11.

    Empty list when subject doesn't exist as :OntologyClass.

    **"WE DEGRADE SILENTLY RATHER THAN FAIL THE ROUTE" WAS THE OLD SENTENCE, AND WHAT IT COST IS
    WORTH STATING.** The consumer builds `ancestor_hops` from this chain and `_inheritance_phrase`
    returns `None` for every candidate when it is empty — so a Neo4j outage sends the LLM back to
    validating a verb against the raw `input_uri` string, which is the EXACT regression ADR-0018's
    2026-06-11 amendment exists to fix. The ADR still reads as satisfied, because all the code is
    there. An absent chain and an unreadable one produced the same `[]`.

    The route still does not fail — that part of the old choice stands — but the two are now
    DISTINGUISHABLE, and the caller logs the difference instead of proceeding as if inheritance
    had been checked and found nothing.

    **STILL UNRULED AND FLAGGED RATHER THAN DECIDED HERE:** whether `/classify_predicate` should
    tell its own caller that inheritance validation was unavailable. That needs a response-contract
    field, `reasoning` is parsed by consumers and is not the place to smuggle it, and a contract
    change is the architect's call, not this lane's.
    """
    if not subject_uri or subject_uri == "UNKNOWN":
        return MeshResult.empty()
    return await asyncio.to_thread(
        _schema_graph().ancestors, _SCHEMA_READER, subject_uri, max_hops=max_hops)


@app.post("/classify_predicate", response_model=ClassifyPredicateResponse)
async def classify_predicate(request: ClassifyPredicateRequest) -> ClassifyPredicateResponse:
    """Two-stage predicate classification: Weaviate recall + BAML precision.

    Mirrors /resolve's flow so the supervisor's routing decision is
    symmetric across subject and predicate:

      1. predicate_hybrid_search → top-N predicate candidates filtered by
         entitled_domains.
      2. TypeBuilder dynamic enum populated from those N candidates
         (each value's description is the verb description so the LLM
         can reason about substrate fit, not just verb names).
      3. ClassifyPredicate BAML call. Constrained-enum return guarantees
         a valid verb_iri or UNKNOWN.

    Confidence is the LLM's own assessment; the supervisor thresholds
    against it the same way ADR-0008 thresholded against the BM25 score.
    """
    request, _ = await _bound(request, route="classify_predicate")
    entitled = [d.upper() for d in (request.entitled_domains or [])]
    compatible = set(request.compatible_verb_iris or [])

    # Routing-decision audit row: exactly one per request, on every exit below. Never raises
    # (`_emit_routing_decision` swallows), so it cannot change a response or a status.
    _total_t0 = time.perf_counter()
    _request_id = request.request_id or str(uuid.uuid4())
    _search_ms = 0

    def _audit(*, cands: list[dict], picked: dict | None, fallback_reason: str | None,
               confidence: float | None, reasoning: str | None) -> None:
        _pick_score = picked.get("score") if picked else None
        _others = [
            c.get("score") for c in cands
            if c is not picked and c.get("score") is not None
        ]
        # May be NEGATIVE: the classifier chose a verb that the hybrid search ranked below
        # another candidate. That is the point of recording it.
        _pick_margin = (
            _pick_score - max(_others)
            if _pick_score is not None and _others
            else None
        )
        _emit_routing_decision(
            source=(request.audit_source or "user_request"),
            request_id=_request_id,
            user_id=request.user_email,
            sub_query=request.query,
            entitled_domains=entitled,
            candidates_raw=_routing_candidates_raw(cands),
            picked_engine=picked.get("endpoint") if picked else None,
            picked_verb=picked.get("verb_iri") if picked else None,
            pick_score=_pick_score,
            pick_margin=_pick_margin,
            fallback_reason=fallback_reason,
            search_ms=_search_ms,
            total_ms=int((time.perf_counter() - _total_t0) * 1000),
            endpoint="/classify_predicate",
            classifier_confidence=confidence,
            classifier_reasoning=reasoning,
        )

    # ADR-0019 Contract B — subject valid + zero compatible verbs →
    # hard NO_MATCH → generalist, WITHOUT burning an LLM call. The
    # caller resolved a real subject (not "UNKNOWN") and queried
    # /find_compatible_verbs, which returned []. That means Neo4j
    # already authoritatively answered "no verb in the predicate
    # graph operates on this subject (or any ancestor)." Calling the
    # LLM at this point lets it pick anything from the open
    # vocabulary — exactly the confidently-wrong dispatch this
    # contract was specified to prevent. R4 (2026-06-12) was the
    # first matrix row to surface this hole: idp:Column has zero
    # verbs typed against it until Wave-3, and "what feeds X.amount"
    # was getting routed to mesh:traceLineage from the unconstrained
    # Weaviate pool.
    #
    # The conjunction is load-bearing: an UNKNOWN subject + empty
    # compat list is the LEGACY unconstrained path (the resolver
    # couldn't place the subject so the LLM judges the predicate
    # against the raw query alone). Only "subject resolved AND zero
    # compatible verbs" short-circuits.
    if (
        request.subject_uri
        and request.subject_uri != "UNKNOWN"
        and request.compatible_verb_iris is not None
        and len(request.compatible_verb_iris) == 0
    ):
        _cb_reasoning = (
            f"Contract B short-circuit: subject {request.subject_uri!r} "
            f"resolved but Neo4j's compat-walk returned zero verbs "
            f"typed against it (or any ancestor via subClassOf). "
            f"Routing to generalist fallback without invoking the "
            f"LLM — the predicate graph already authoritatively "
            f"said no registered verb operates on this kind."
        )
        _audit(cands=[], picked=None, fallback_reason="contract_b_no_compatible_verb",
               confidence=0.0, reasoning=_cb_reasoning)
        return ClassifyPredicateResponse(
            resolved_verb_iri="UNKNOWN",
            confidence_score=0.0,
            reasoning=_cb_reasoning,
            candidate_verb_iris=[],
            classify_called=False,
        )

    _classes = _ClassView(request.user_email)

    async def _view(uris) -> set[str]:
        try:
            return await _classes.viewable(uris)
        except _AuthorizerOutage:
            # An outage is an exit too: one row, then the 503.
            _audit(cands=[], picked=None, fallback_reason="authorizer_unavailable",
                   confidence=None, reasoning="_AuthorizerOutage")
            raise

    # The "not offered" setting only tidies the model's list, it is not a permission. A failed or
    # missing read therefore offers everything, as before, and must never stop routing.
    _unoffered_all = await _read_unoffered("classify_predicate", "offering every action")
    # A follow-on's text names its parent ("FOR EACH ROW OF <parent>"), so it is offered only with a
    # parent that is registered, visible to this caller and offered. A verb that is compatible in its
    # own right does not name the parent and stays offered.
    _follows = {v: parent for v, parent in (request.follow_on_of or {}).items()
                if (request.verb_compatibility or {}).get(v) == "follow_on"}
    _parent_of = {v: parent for v, parent in _follows.items() if parent in _unoffered_all}
    #: Named by the request, with no registration that this caller may see: withheld or never made.
    _hidden: set[str] = set()
    _named = (_unoffered_all & compatible) | _follows.keys() | set(_follows.values())
    if _named and ENABLE_AGENTIC_AUTH:
        # `not_offered_verb_iris` names a verb, so it may hold only one that this caller could be
        # offered. The others go to the search below like a verb nobody registered, and leave there.
        # No domain scope: a verb outside the caller's domains has always been named here.
        try:
            _regs = await asyncio.to_thread(_predicate_registrations_sync, request.query, [], sorted(_named))
        except HTTPException as exc:
            _audit(cands=[], picked=None, fallback_reason="search_error",
                   confidence=None, reasoning=type(exc).__name__)
            raise
        _regs_seen = await _view(_named_classes(_regs))
        _hidden = _named - {r["verb_iri"] for r in _regs
                            if _is_offerable(r, _regs_seen)}
        _unoffered_all -= _hidden
        _parent_of = {v: parent for v, parent in _parent_of.items() if not {v, parent} & _hidden}
    _unoffered = _unoffered_all | _parent_of.keys()
    _dropped = sorted(compatible & _unoffered)
    # `verb_iris=[]`/None means "no filter" in the search, so an empty set must not be passed on.
    searchable = compatible - _unoffered

    if compatible and not searchable:
        _no_reason = (
            "The only actions that match are not offered to the model "
            f"({_dropped}); they stay registered and callable but are left out of its list."
        )
        logging.getLogger(__name__).info(
            "classify_predicate: %d action(s) not offered, dropped: %s", len(_dropped), _dropped)
        _audit(cands=[], picked=None, fallback_reason="only_not_offered_actions",
               confidence=0.0, reasoning=_no_reason)
        return ClassifyPredicateResponse(
            resolved_verb_iri="UNKNOWN",
            confidence_score=0.0,
            reasoning=_no_reason,
            candidate_verb_iris=[],
            classify_called=False,
            not_offered_verb_iris=_dropped,
        )

    _search_t0 = time.perf_counter()
    try:
        _limit = max(request.candidate_limit, 25)  # widen so the filter survives
        # The compat set goes INTO the query, so the limit cannot crowd a compatible verb out
        # (see `_predicate_hybrid_search_sync`). Sorted for a stable filter.
        _only = sorted(searchable) or None
        # A verb that names a class this caller may not see is left out here, before anything below
        # can name it: the enum, the reply, the reasons and the audit row.
        candidates = await _visible_predicate_search(
            request.query, _view, route="classify_predicate", entitled_domains=entitled,
            limit=_limit, user_email=request.user_email, verb_iris=_only,
        )
    except _AuthorizerOutage:
        raise  # `_view` wrote its row
    except Exception as exc:
        # A search error is an exit too: one row, then the same exception as before.
        _search_ms = int((time.perf_counter() - _search_t0) * 1000)
        _audit(cands=[], picked=None, fallback_reason="search_error",
               confidence=None, reasoning=type(exc).__name__)  # the type only: an exception message can carry a URL
        raise
    _search_ms = int((time.perf_counter() - _search_t0) * 1000)

    # ADR-0018 addendum + ADR-0006 §Addendum conjunctive-read invariant
    # (2026-06-13): when the caller has resolved the subject and asked
    # /find_compatible_verbs which predicates Neo4j says can operate on
    # it, filter the Weaviate candidate set to that subset BEFORE the
    # LLM sees anything. The LLM cannot then pick an incompatible
    # (subject, verb) pair because the offending verb never enters the
    # constrained enum.
    #
    # If the intersection is empty — the subject's compatible verbs
    # aren't present in Weaviate — the verb DOES NOT enter the LLM's
    # enum. The earlier fabrication-fallback that synthesized candidate
    # dicts from the bare IRIs was removed 2026-06-13 because it broke
    # the conjunctive-read invariant the rollback decision in ADR-0006
    # §Addendum rests on: a half-registered verb (Neo4j edge present,
    # Weaviate row missing) was getting fabricated into the enum and
    # the LLM could pick it. That defeated the safety argument for
    # gateway v0.2's rollback path.
    #
    # The "predicate-registry-vs-Weaviate sync gap" the fabrication was
    # working around is what v0.2 closes structurally: the gateway
    # writes both stores atomically in the request path, so a "Neo4j
    # has it but Weaviate doesn't" steady state is no longer reachable
    # through the normal registration path. If it ever IS reachable
    # (e.g., a partial restore from backup), the routing correctly
    # treats the verb as unregistered until the substrate is
    # reconciled — which is the truthful state.
    if compatible:
        # EXACT, and kept although the query is already filtered: the Weaviate filter is a
        # token match on a WORD-tokenized property and may over-admit.
        candidates = [c for c in candidates if c.get("verb_iri") in searchable]

        # ADR-0019 Contract A — cardinality is not fit. The previous
        # "N=1 Neo4j-decisive shortcut" returned the lone candidate at
        # 0.99 confidence without consulting the LLM, which made
        # off-topic queries against valid subjects return confidently
        # wrong (e.g. "what color was Napoleon's horse?" against a
        # WorkInstruction returned mesh:queryKnowledgeGraph at 0.99).
        # The graph constraint supplies the candidate *set*; the LLM
        # validates *fit*. At N=1 the general path below builds a
        # two-value enum ({the_verb, UNKNOWN}) and calls BAML — that
        # preserves the Cypher-decisive shape while keeping the
        # "or none fit" escape. Removing the shortcut entirely is the
        # implementation: the general path already handles N≥1.
        #
        # The only sound way to skip the LLM at N=1 is an explicit
        # ``is_default: true`` flag on the registered predicate (ADR-
        # 0019 open item — not authored today, so no skip applies).

    # A follow-on leaves the same way whether its parent is withheld or was never registered: the
    # reply is the same in both cases.
    # A hidden verb leaves too: the search can return one that the listing missed (its embedding
    # failed), and it may be one that is not offered.
    candidates = [c for c in candidates
                  if not {c.get("verb_iri"), _follows.get(c.get("verb_iri"))} & _hidden]

    # Drop what is not offered. On the compatible path the filter above already did; this covers
    # the UNKNOWN-subject path, which has no compatible list.
    if not compatible:
        _dropped = sorted({c.get("verb_iri") for c in candidates
                           if c.get("verb_iri") in _unoffered})
        candidates = [c for c in candidates if c.get("verb_iri") not in _unoffered]
    if _dropped:
        logging.getLogger(__name__).info(
            "classify_predicate: %d action(s) not offered, dropped: %s", len(_dropped), _dropped)

    if not candidates and _dropped and not compatible:
        _no_reason = (
            "The only actions that match are not offered to the model "
            f"({_dropped}); they stay registered and callable but are left out of its list."
        )
        _audit(cands=[], picked=None, fallback_reason="only_not_offered_actions",
               confidence=0.0, reasoning=_no_reason)
        return ClassifyPredicateResponse(
            resolved_verb_iri="UNKNOWN",
            confidence_score=0.0,
            reasoning=_no_reason,
            candidate_verb_iris=[],
            classify_called=False,
            not_offered_verb_iris=_dropped,
        )

    if not candidates:
        # No registered predicate this caller is entitled to. Caller
        # routes to the generalist fallback (ADR-0008 no_match path).
        # Two distinct failure paths land here (both are forms of
        # "no predicate available"); the reason names which.
        reason = (
            f"No registered predicate matched query={request.query!r} "
            f"under entitled_domains={entitled}."
        )
        if compatible:
            # ADR-0006 §Addendum conjunctive-read invariant: a verb in
            # the Cypher compat list that's missing from Weaviate is
            # treated as unregistered until both stores agree. Pre-v0.2
            # this branch would also fire because of allowlist drift +
            # sensor dedup leaving stale Weaviate rows; v0.2 closes
            # those bug classes by writing both stores atomically.
            reason = (
                f"Conjunctive-read invariant: Neo4j marks "
                f"{sorted(searchable)} as compatible with the resolved "
                f"subject, but none of those verbs survived the "
                f"Weaviate intersection (registered in Cypher but with "
                f"no predicate search row this caller's domains admit; "
                f"the search is filtered to those verbs, so this is "
                f"absence, not ranking). Routes to generalist until the "
                f"substrate is reconciled."
            )
        _audit(
            cands=[], picked=None,
            fallback_reason=("conjunctive_read_invariant" if compatible else "no_predicate_matched"),
            confidence=0.0, reasoning=reason,
        )
        return ClassifyPredicateResponse(
            resolved_verb_iri="UNKNOWN",
            confidence_score=0.0,
            reasoning=reason,
            candidate_verb_iris=[],
            classify_called=False,
            not_offered_verb_iris=_dropped,
        )

    # Walk the subject's subClassOf chain from Neo4j so the LLM can see
    # WHY a verb is compatible via inheritance, not just the raw
    # input_uri string. Without this annotation the LLM (correctly,
    # per Contract A) refuses a Dataset-typed verb against a Table
    # subject as a "substrate mismatch" — the graph's subClassOf walk
    # found the match, but its reasoning never reached the prompt.
    # See STATE_2026_06_11.md "subClassOf doesn't reach the LLM" and
    # the ADR-0018 amendment it cites.
    _chain = await _get_subject_ancestor_chain(request.subject_uri or "")
    if _chain.outcome in ("failed", "unreachable"):
        # **THE INHERITANCE CHECK DID NOT HAPPEN, AND THAT IS NOT THE SAME AS FINDING NO ANCESTORS.**
        # Proceeding is still the ruled behaviour (a 500 here would be worse), but it proceeds
        # WITHOUT the subClassOf evidence ADR-0018's amendment added — so it says so, once, loudly,
        # instead of looking identical to a subject that genuinely has no parents.
        print(f"[Engine O] classify_predicate: subClassOf chain UNAVAILABLE for "
              f"{request.subject_uri!r} ({read_failure(_chain, 'NEO4J_URI')}) — the LLM is validating against the raw "
              f"input_uri string, which is the ADR-0018 gap, not a subject with no ancestors")
    # An ancestor this caller may not see leaves the chain before the prompt is built from it. The
    # verb then reads as it does for a subject with no known inheritance.
    _viewable = await _view(a["uri"] for a in _chain.rows if a["hops"] > 0)
    ancestor_chain = [a for a in _chain.rows if a["hops"] == 0 or a["uri"] in _viewable]
    # Quick-lookup map: ancestor_uri -> hops (0 = subject itself).
    ancestor_hops: dict[str, int] = {a["uri"]: a["hops"] for a in ancestor_chain}
    # Pretty-printed chain like "idp:Table ⊆ idp:Dataset", used when
    # annotating a candidate whose input_uri matches an ancestor at hops>0.
    def _inheritance_phrase(input_uri: str) -> str | None:
        if not input_uri or input_uri not in ancestor_hops:
            return None
        h = ancestor_hops[input_uri]
        if h == 0:
            return None  # subject IS the verb's input — no inheritance hint needed
        # Build the chain text. We have the linear order from the Cypher
        # (sorted by hops). Include only the steps from subject up to the
        # matched ancestor.
        chain_uris = [a["uri"] for a in ancestor_chain if a["hops"] <= h]
        return " ⊆ ".join(chain_uris)

    # Deduplicate candidates by verb_iri before building the enum.
    # When an engine registers the same verb against multiple input
    # subjects (engine_e_neo4j_expert + engine_e_neo4j_expert_procedure_step
    # both ship mesh:queryKnowledgeGraph), Weaviate returns one row per
    # registration. BAML's TypeBuilder.add_value(name) dedupes by enum
    # value name, so calling add_value(verb_iri) twice keeps only the
    # LAST description — and the last description's "operates on X"
    # clause may be incompatible with the resolved subject. The LLM
    # then refuses on substrate grounds even though a compatible
    # registration exists.
    #
    # The right pick per (verb_iri) is the candidate whose input_uri is
    # most-specifically compatible with the resolved subject:
    #   1. exact match on subject_uri (hops=0)
    #   2. ancestor in the subClassOf chain (hops > 0, prefer SMALLER
    #      hops as the more specific compatibility)
    #   3. fall back to ANY candidate if none are in the ancestor chain
    #      — preserves the existing behavior of letting the LLM see and
    #      refuse on substrate (Contract A) when the registration is
    #      genuinely incompatible.
    def _pick_best_per_verb(rows: list[dict]) -> list[dict]:
        # First pass: pick the best candidate per verb_iri (most specific
        # ancestor match). UNREACHABLE sentinel keeps non-ancestor
        # candidates as the fallback.
        best: dict[str, dict] = {}
        best_hops: dict[str, int] = {}
        first_seen_index: dict[str, int] = {}
        # Module-level constant (declared once, above `_FIND_COMPAT_VERBS_CYPHER`) — LEG 3 of
        # that query is substituted with the SAME value, so a candidate it admits with no real
        # hop count reads here exactly as unreachable, the same as a LEG 1/2 candidate that
        # never returned.
        for i, cand in enumerate(rows):
            v = cand.get("verb_iri") or ""
            if not v:
                continue
            if v not in first_seen_index:
                first_seen_index[v] = i
            in_uri = cand.get("input_uri") or ""
            hops = ancestor_hops.get(in_uri, UNREACHABLE)
            if v not in best or hops < best_hops[v]:
                best[v] = cand
                best_hops[v] = hops
        # Emit one entry per verb, preserving the order of the
        # first time the verb was seen in the BM25-ranked input.
        ordered: list[dict] = []
        for v in sorted(first_seen_index, key=first_seen_index.get):
            ordered.append(best[v])
        return ordered

    candidates = _pick_best_per_verb(candidates)

    # Narrow one domain's actions in code before the model sees them (action_narrowing.py). OFF
    # unless PREDICATE_NARROWING is set. It only shortens the list: the model is still asked, at
    # one survivor as at twenty, and every guard gives the list back whole.
    if candidates and _action_narrowing.enabled():
        _narrowing = _action_narrowing.narrow(
            request.query, candidates,
            subject_resolved=bool(request.subject_uri) and request.subject_uri != "UNKNOWN")
        logging.getLogger(__name__).info(
            "classify_predicate: narrowing %s, %d of %d offered, ask_subject=%s",
            _narrowing.reason, len(_narrowing.offered), len(candidates), _narrowing.ask_subject)
        candidates = _narrowing.offered

    # Build TypeBuilder dynamic enum from the Weaviate candidates. Each
    # enum value's description is the verb's description string — the LLM
    # sees that when picking, which lets it judge substrate fit
    # ("operates on WorkInstruction" vs "operates on catalog assets"
    # rather than just the verb name's lexical proximity).
    candidate_iris: list[str] = []
    tb = TypeBuilder()
    for cand in candidates:
        verb_iri = cand.get("verb_iri") or ""
        if not verb_iri:
            continue
        candidate_iris.append(verb_iri)
        desc_bits = []
        if cand.get("description"):
            desc_bits.append(cand["description"])
        if cand.get("verb_type") and cand["verb_type"] not in desc_bits:
            desc_bits.append(f"verb_type={cand['verb_type']}")
        input_uri = cand.get("input_uri") or ""
        # HOW THIS VERB RELATES TO THE SUBJECT, and there are now TWO ANSWERS.
        #
        # `/find_compatible_verbs` admits a verb either because its `input_uri` covers the
        # subject (`subject`) or because it declares a REQUIRED SLOT whose referent covers it
        # (`referent`). Describing both with "operates on X" is true of the first and FALSE of
        # the second, and the LLM reasons on this text.
        #
        # MEASURED 2026-09-16: "how concentrated is purchasing on lot 4" returned
        # NO_VERB_CLASSIFIED with the reasoning "none of the predicates that operate on
        # ProductionLot provide supplier-concentration information".
        # `costSupplierConcentration` scored 0.269 — SECOND of seven — and was refused on
        # SUBSTRATE grounds. The model was right about the framing; the framing was wrong.
        # This is the same refusal the `_pick_best_per_verb` comment above already records,
        # reached by a new road.
        _compat = (request.verb_compatibility or {}).get(verb_iri) or "subject"
        _parent = (request.follow_on_of or {}).get(verb_iri)
        if _compat == "follow_on" and _parent:
            desc_bits.append(
                f"FOR EACH ROW OF {_parent}: runs once per member that {_parent} returns, "
                f"with that member as its subject. Choose it only when the question also asks {_parent}."
            )
        elif _compat == "referent" and input_uri:
            # The verb answers about ITS OWN class and takes the resolved subject as a
            # PARAMETER. Said in the terms the answer path already uses, because the binding
            # is the same fact: the instance goes in the slot, not in the subject.
            desc_bits.append(
                f"answers about {input_uri}, PARAMETERISED BY the subject — the subject is an "
                f"argument to this verb rather than the thing it operates on, so a question "
                f"naming the subject is served by this verb when it asks about {input_uri}"
            )
        elif _compat == "universal" and input_uri:
            # ADMITTED BY THE UNIVERSAL-REFERENT LEG (LEG 3): the verb takes ANY class as its
            # topic, so "operates on <its input class>" is false of the subject in hand, the
            # same trap as the referent branch above. `mesh:explain` is the one verb this
            # reaches today, and its input class is mesh:DocPage. Measured in the stage-1
            # action-qualifier census of 2026-12-16: under "operates on DocPage", 61 of 76
            # computing calls on 12 questions declined explain for no action.
            #
            # The condition and the NOT-clause follow the architect's ownership ruling of
            # 2026-12-17: explain owns what a term or concept means and the difference between
            # two concepts, for a subject of any class; the knowledge graph owns what a
            # procedure contains or tells you to do. A subject's class decides which subjects
            # an action accepts, never which action wins. The source is said as where answers
            # come from, never as a class name (the architect, 2026-12-17: "no bare class name
            # in explain's line"); a full stop, not a semicolon, because "; " separates the enum
            # description's elements. This draft is measured by the stage-2 declared examples
            # and merged only after that take.
            desc_bits.append(
                f"takes a subject of any class as its topic when the question asks what a term "
                f"or concept means, or how two terms or concepts differ. It answers only from "
                f"reviewed write-ups, and says so when none covers the subject. NOT for what a "
                f"procedure contains or tells you to do, a what-if "
                f"question, comparing figures or values, or finding which document covers something"
            )
        elif input_uri:
            inh = _inheritance_phrase(input_uri)
            if inh:
                # The graph walked subClassOf* and confirmed the subject
                # is a subclass of this verb's typed input. Tell the LLM
                # that explicitly so it doesn't treat the input_uri
                # string mismatch as a fit failure.
                desc_bits.append(
                    f"operates on {input_uri} — compatible with subject "
                    f"via inheritance ({inh})"
                )
            else:
                desc_bits.append(f"operates on {input_uri}")
        if cand.get("owner_persona"):
            desc_bits.append(f"owner persona {cand['owner_persona']}")
        enum_desc = "; ".join(desc_bits) if desc_bits else verb_iri
        tb.Predicate.add_value(verb_iri).description(enum_desc)
    # Always offer UNKNOWN so the LLM can decline without inventing a
    # poor match — same pattern as ClassifyDomainIntent's UNKNOWN.
    # REFUSAL IS A FIRST-CLASS LINEUP MEMBER, and it needs the same kind of
    # discriminating text every other option gets. Measured 2026-08-23: "what is
    # the ROI on ERP Modernization" flipped between UNKNOWN and a plausible-
    # looking verb (planDiff, "effects of a scenario against a baseline"),
    # STABLE-refusing on a cold call and STABLE-choosing planDiff across five
    # rapid ones. A near-tie, and it was near-tied because UNKNOWN said only
    # "nothing fits" while its rivals described what they compute.
    #
    # An option that cannot say what it OWNS loses to any option that can.
    #
    # Stated domain-neutrally on purpose: this enum serves every domain, so the
    # rule is the CLASS of question ("a quantity this system does not compute"),
    # never one domain's vocabulary list. The examples are illustrative of the
    # class, not an enumeration to be matched.
    tb.Predicate.add_value("UNKNOWN").description(
        "No registered predicate in the candidate set is a sensible fit "
        "for this query given the resolved subject. Use this when every "
        "candidate would be the wrong substrate or wrong intent. "
        "USE THIS ESPECIALLY when the question asks for a QUANTITY OR JUDGEMENT "
        "THIS SYSTEM DOES NOT COMPUTE, even though it names real entities and "
        "sounds like it belongs — return on investment, payback, NPV, valuation, "
        "benefit, headcount or staffing, risk ownership. Naming a real subject "
        "does not make a question answerable: a candidate that merely operates on "
        "the same subject is the WRONG ANSWER, not the nearest one. Prefer this "
        "over a verb whose output would not actually answer what was asked."
    )

    try:
        result = await b.ClassifyPredicate(
            query=request.query,
            subject_uri=request.subject_uri or "UNKNOWN",
            subject_reasoning=request.subject_reasoning or "",
            domain=request.domain,
            baml_options={"tb": tb, **routing_call_options("VERB")},
        )
    except Exception as exc:
        _audit(cands=candidates, picked=None, fallback_reason="classifier_error",
               confidence=None, reasoning=type(exc).__name__)  # the type only: an exception message can carry a URL
        _failure_log.error("[Engine O] BAML ClassifyPredicate failed: %s", failure(exc))
        raise HTTPException(
            status_code=502,
            detail=f"BAML ClassifyPredicate failed: {failure_reason(exc)}",
        ) from exc

    resolved_verb_iri = str(result.resolved_verb_iri)
    if resolved_verb_iri in (request.follow_on_of or {}):
        # One verb is returned today, so a follow-on is always chosen without its subject verb.
        _refusal = follow_on_accept([resolved_verb_iri], request.follow_on_of).refused
        _why = _refusal[0][1] if _refusal else "follow-on chosen without its subject verb"
        _audit(cands=candidates, picked=None, fallback_reason="follow_on_without_subject",
               confidence=result.confidence_score, reasoning=_why)
        return ClassifyPredicateResponse(
            resolved_verb_iri="UNKNOWN",
            confidence_score=0.0,
            reasoning=_why,
            candidate_verb_iris=candidate_iris,
            not_offered_verb_iris=_dropped,
        )
    # Find the full predicate record for the chosen verb so the supervisor
    # can dispatch without a second Weaviate hit. UNKNOWN → None.
    matched_predicate: dict | None = None
    if resolved_verb_iri and resolved_verb_iri != "UNKNOWN":
        for cand in candidates:
            if cand.get("verb_iri") == resolved_verb_iri:
                matched_predicate = cand
                break

    _audit(
        cands=candidates, picked=matched_predicate,
        fallback_reason=(None if matched_predicate else "classifier_unknown"),
        confidence=result.confidence_score, reasoning=result.reasoning,
    )
    return ClassifyPredicateResponse(
        resolved_verb_iri=resolved_verb_iri,
        confidence_score=result.confidence_score,
        confidence_unread=_confidence_unread(result),
        reasoning=result.reasoning,
        predicate=matched_predicate,
        candidate_verb_iris=candidate_iris,
        not_offered_verb_iris=_dropped,
        # Per-candidate semantic scores (Weaviate hybrid), for the map's
        # alternate fan. One entry per candidate verb, in ranked order.
        candidate_scores=[
            {"verb_iri": c.get("verb_iri"), "score": c.get("score")}
            for c in candidates
            if c.get("verb_iri")
        ],
    )


@app.get("/mesh/config")
async def get_mesh_config():
    """Serves the UI configuration derived from the predicate registry.

    Backward-compatible response shape — ``personas`` is still a dict keyed
    by persona name with UI metadata as the value, for callers that haven't
    moved to the new ``/personas`` listing endpoint.
    """
    personas = await fetch_active_personas()
    ui_personas = {
        p: _PERSONA_UI_METADATA.get(p, _DEFAULT_PERSONA_UI)
        for p in personas
    }
    return {"personas": ui_personas, "status": "ONLINE"}


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8084)
