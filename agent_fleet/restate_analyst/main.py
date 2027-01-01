"""
Engine A — Restate + Smolagents Durable Analyst Microservice

A FastAPI server backed by the Restate SDK for durable execution.
Before running the smolagents CodeAgent, the handler calls Engine O
(the ontology reasoner) to resolve the user's intent into a canonical
IOF/MIMOSA URI and suggested dbt models. This semantic context is then
passed into the agent so it knows which database tables to query.

Also contains the BPMNWorkflowRunner — a Restate Workflow that processes
BPMN tasks sequentially.  ServiceTasks execute via ``ctx.run()``;
UserTasks pause durably via ``ctx.promise().value()`` until a human
resolves them through the ``POST /workflow/{wf}/task/{tid}/approve``
endpoint.  Zero-cost waiting, crash-proof, no polling loops.

Run: uvicorn agent_fleet.restate_analyst.main:app --host 0.0.0.0 --port 8081
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
import traceback
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional

import os

import httpx
import requests
import restate

import asyncio

# Add baml_shared to Python path so we can import telemetry
_CURRENT_FILE = Path(__file__).resolve()
try:
    _REPO_ROOT = _CURRENT_FILE.parents[2]
    _BAML_SHARED_PATH = _REPO_ROOT / "baml_shared"
    if _BAML_SHARED_PATH.exists() and str(_BAML_SHARED_PATH) not in sys.path:
        sys.path.insert(0, str(_BAML_SHARED_PATH))
except IndexError:
    pass

try:
    from telemetry import (safe_observe, safe_update_observation,
                           set_trace_standard, observed_trace, build_trace_values, MAPPING,
                           litellm_metadata, trace_id_for,
                           mint_boundary_ids, boundary_parent, emit_boundary, emit_misses,
                           instrument_model_calls)
except ImportError:
    def safe_observe(**kwargs):
        def decorator(func):
            return func
        return decorator
    def safe_update_observation(input_data=None, output_data=None):
        pass
    def set_trace_standard(*_a, **_k):
        pass
    from contextlib import contextmanager as _cm
    @_cm
    def observed_trace(*_a, **_k):
        yield
    def build_trace_values(**_k):
        return {}
    def litellm_metadata(operation, **_k):
        return {}
    def trace_id_for(seed):
        return None
    def mint_boundary_ids(_seed=None):
        return {"trace_id": None, "span_id": None}
    @_cm
    def boundary_parent(_ids, *, mapping=None, values=None):
        yield {"started_at": None, "ended_at": None}
    def emit_boundary(*_a, **_k):
        pass
    def emit_misses():  # None = no telemetry leaf here, so nothing emitted, nothing missed
        return None
    def instrument_model_calls(model, **_k):
        return model
    MAPPING = None

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from restate import Context, ObjectContext, Service, VirtualObject, Workflow, WorkflowContext, WorkflowSharedContext

# --- Replay seal (ADR-0038) — manufacture a replay by FAILING, not by killing ----
# Adapted from Engine D's DA_SEAL_FAIL_AFTER_WORK (afb8cc7). Env-gated, default 0 = no-op.
#
# WHY NOT A POD KILL, and why this re-witness exists: A's and E's original replay
# witnesses killed the pod mid-handler. That instrument SHARES A FATE with the subject —
# the killed pod's OTel batch exporter never flushes, so attempt 1's boundary span is lost
# and the trace reads boundary=1 WHETHER OR NOT the fix is present. The kill-based leg was
# structurally incapable of returning red (AGENTS.md, tenth probe-correctness instance).
#
# Failing AFTER the work keeps the process alive, so every counter — stdout, the exporter,
# the journal — survives to report honestly. Crucially it also DISCRIMINATES: attempt 1's
# boundary has already closed and exported by the time we fail, so the UNFIXED code would
# show two boundary spans here where the fixed code shows one. That is the same-mechanism
# before/after pair the kill could never supply.
#
# Plain RuntimeError, deliberately NOT TerminalError — Restate must RETRY it, which is the
# subject. Budget is per-process: attempt 1 fails, attempt 2 completes; a fresh pod resets
# it, bounding the cost to one extra execution per pod.
_SEAL_FAIL_AFTER_WORK = int(os.getenv("A_SEAL_FAIL_AFTER_WORK", "0") or 0)
_seal_failures_used = 0

# ---------------------------------------------------------------------------
# Add baml_shared to the Python path for the generated BAML types.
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

from baml_client.types import AgentResponse, AgentStatus, AgentTask, BPMNInterviewState, TopologyUI  # noqa: E402
from baml_client import b  # noqa: E402

# Initialize runtime BAML configuration logic
try:
    from llm_utils import init_baml_client
    b = init_baml_client(b)
except ImportError:
    # Fallback for local development
    try:
        from agent_fleet.llm_utils import init_baml_client
        b = init_baml_client(b)
    except ImportError:
        pass

# Smolagents imports — only used inside the Restate handler.
# ---------------------------------------------------------------------------
from smolagents import CodeAgent, ToolCallingAgent
try:
    from llm_utils import get_smolagent_model
except ImportError:
    from agent_fleet.llm_utils import get_smolagent_model


# Phase 3 source attribution: parse_datahub_urn lives in
# restate_analyst/urn_utils.py so unit tests can import it without
# pulling smolagents / Restate. See tests/test_engine_a_source_attribution.py.
try:
    from urn_utils import parse_datahub_urn
except ImportError:
    from agent_fleet.restate_analyst.urn_utils import parse_datahub_urn

# ---------------------------------------------------------------------------
# Fleet-standard utilities — memoized Weaviate client + shared mem0 singleton.
# The Memory object and its Weaviate-backed adapter are built once per pod,
# lazily, on a worker thread (see utils.mem0_utils). Previously this whole
# stack was rebuilt inside the async analyze() handler on every request,
# which blocked the event loop with sync gRPC and tripped the k8s readiness
# probe.
# ---------------------------------------------------------------------------
try:
    from utils.weaviate_utils import get_weaviate_client
    from utils.mem0_utils import get_mem0_memory
except ImportError:
    try:
        from agent_fleet.utils.weaviate_utils import get_weaviate_client
        from agent_fleet.utils.mem0_utils import get_mem0_memory
    except ImportError:
        # Fallback for flat layout in container
        from weaviate_utils import get_weaviate_client
        from mem0_utils import get_mem0_memory


# Module-level, not function-local: engine-a's image flattens agent_fleet/utils -> /app/utils.
# Same dance as the `engine_mint` import lower down, hoisted here because the outbound-header
# helper is needed by handlers, not only at registration.
try:  # pragma: no cover - import path differs by runtime
    from utils.service_identity import mint_service_token, outbound_auth_headers  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.service_identity import mint_service_token, outbound_auth_headers

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
ONTOLOGY_RESOLVE_URL = os.getenv(
    "ONTOLOGY_RESOLVE_URL",
    "http://iagent-engine-o:8084/resolve",
)
ONTOLOGY_TIMEOUT = 30  # seconds — ontology resolution is fast

# ---------------------------------------------------------------------------
# /workflow/start — DISABLED BY DEFAULT (verify-then-disable, 2026-08-11)
# ---------------------------------------------------------------------------
# RULED in docs/plans/endpoint-gating-undeclared-routes-recommendation.md: an ungated action
# route with no consumer is disabled rather than classified. The condition was "verify no
# consumer across ALL repos, THEN disable" — never disable-and-discover, which manufactures the
# silent-refusal class this arc spent a week removing.
#
# THE CONDITION IS MET, 5 of 5 repos: platform, iagent-mesh-sdk, dag-tools, doc-tools (all zero)
# and cortex-ui (a static SPA behind nginx — no server-side origin, so structurally incapable of
# being a consumer). The doc-tools and dag-tools negatives were established by ENDPOINT
# ENUMERATION rather than call-site grep, which is what makes "zero" a bound rather than a hope.
#
# DEFAULT-OFF, NOT DELETED, and the flag is the point: if the sweep missed a consumer, the
# failure must NAME ITSELF rather than 404 into a routing mystery. The route answers 410 with the
# ruling, the packet and the re-enable switch in the body — a disabled route that explains itself
# is the opposite of the silent refusal this decision exists to avoid.
ENABLE_WORKFLOW_START = os.getenv("ENABLE_WORKFLOW_START", "false").lower() in ("1", "true", "yes")


def _workflow_start_posture_line() -> str:
    """`workflow/start: DISABLED (default)` — posture AND its source.

    Announced because `[[flag-effects-must-be-observable]]`: a flag whose set and unset states
    look the same from outside is a lie with a config schema. Here the states differ loudly at
    the route, but an operator must be able to learn which one this pod is in WITHOUT sending a
    request to a route they have been told not to use.
    """
    state = "ENABLED" if ENABLE_WORKFLOW_START else "DISABLED"
    src = "explicit config" if os.getenv("ENABLE_WORKFLOW_START") is not None else "default"
    return f"workflow/start: {state} ({src}) [engine-a]"
AGENT_HTTP_TIMEOUT = int(os.getenv("AGENT_HTTP_TIMEOUT", "120"))
RESTATE_INGRESS_URL = os.getenv(
    "RESTATE_INGRESS_URL",
    "http://localhost:8081/restate",
)

# ---------------------------------------------------------------------------
# Per-verb prompt blocks (ADR-0017)
# ---------------------------------------------------------------------------
# Engine A advertises one verb per question shape (see registrations in
# lifespan() below). The router picks a verb based on Weaviate hybrid
# search over the predicate edges; the picked verb's IRI is passed back
# to /analyze in the request body as ``routed_verb_iri``. This handler
# selects the matching prompt block from the dict below, which carries:
#
#   - ``task_framing``: a short paragraph telling the agent what kind of
#     question this verb handles and what shape of answer to produce.
#   - ``reasoning_patterns``: only the reasoning patterns relevant to
#     this verb. Recursive lineage lives on lineage/impact verbs;
#     cross-feature predicate composability lives on tag/impact verbs;
#     simple lookups (ownership, schema, freshness) get neither, which
#     prevents over-recursion and over-search noise on those questions.
#   - ``output_uri``: the literal IRI the agent must echo back in
#     ``final_answer()`` so Engine F's /render_ui can do a deterministic
#     predicate-graph lookup for the presentation (ADR-0017 §6).
#
# When ``routed_verb_iri`` is missing or unknown, falls back to the
# generic ``mesh:analyzeWithCodeAgent`` block which retains the
# pre-ADR-0017 behavior (both reasoning patterns active, generic
# output_uri).

_REASONING_RECURSIVE_LINEAGE = (
    "REASONING PATTERN — RECURSIVE LINEAGE TRAVERSAL.\n"
    "When tracing the SOURCE OF TRUTH, the RAW source, what FEEDS an "
    "asset, or any phrasing that implies tracing all the way back (or "
    "all the way forward), do not stop at the first hop. The "
    "search_datahub response gives upstream and downstream names for "
    "the directly-matched asset only. To trace a full chain you MUST "
    "call search_datahub recursively on each name that appears in the "
    "upstream/downstream lines, walking the graph until you reach a "
    "node whose upstream list is empty (for source-of-truth questions) "
    "or downstream list is empty (for ultimate-consumer questions). "
    "Then report the full path. If the asset has 3 layers of upstream, "
    "you make 3 follow-up search_datahub calls — not 0, not 1.\n"
    "PLATFORM-NAMED QUESTIONS ARE TRAVERSAL QUESTIONS. When the user "
    "names a specific platform, database, or warehouse ('which <platform> "
    "tables does X use'), the immediate upstream datasets are usually NOT "
    "the answer — a BI tool's own virtual datasets sit between a "
    "dashboard and the physical tables. Every result line carries "
    "`platform=` (and lineage entries render as TYPE(platform):name): "
    "keep walking upstream until the platform matches the one the user "
    "named, or the upstream list is empty. Report ONLY datasets whose "
    "platform= the tool actually showed as matching — if the walk ends "
    "without reaching that platform, say so; never label a dataset with "
    "a platform the tool did not return.\n\n"
)

_REASONING_CROSS_FEATURE = (
    "REASONING PATTERN — CROSS-FEATURE PREDICATES.\n"
    "When the user's question requires assets to satisfy TWO OR MORE "
    "conditions simultaneously (e.g. \"tagged X AND consumed by Y\", "
    "\"in domain D AND owned by alice\", \"PII AND no owner\"), do not "
    "assume the search returns nothing just because a single search "
    "term doesn't surface the joint result. The search_datahub "
    "response carries multiple fields per asset on a single entry — "
    "for each search hit, inspect ALL of the fields the user's "
    "question mentions and select only those that satisfy EVERY "
    "condition. If a question mentions a tag AND a downstream "
    "relationship, search by the broader of the two, then check each "
    "result's other field. Do not give up after one search; do not "
    "say \"none found\" when you have not actually applied the second "
    "condition to the candidates the first search returned.\n\n"
)

_VERB_PROMPT_BLOCKS = {
    "mesh:lookupOwnership": {
        "task_framing": (
            "VERB SCOPE: mesh:lookupOwnership.\n"
            "Your task is to look up the OWNER of a specific named "
            "asset. Issue a single search_datahub call on the asset "
            "name and report the owner identity (email, team) plus the "
            "ownership timestamp if available. Do NOT walk lineage; do "
            "NOT inspect schema; do NOT search broadly. Stay focused "
            "on the ownership fields of the matched asset."
        ),
        "reasoning_patterns": "",
        "output_uri": "mesh:OwnershipFact",
    },
    "mesh:traceLineage": {
        "task_framing": (
            "VERB SCOPE: mesh:traceLineage.\n"
            "Your task is to TRACE THE LINEAGE of a named asset. The "
            "user wants the upstream chain (source of truth) or "
            "downstream chain (ultimate consumers). Apply the "
            "recursive-lineage-traversal pattern below — single-hop "
            "answers are insufficient when the user asks for the "
            "source or what feeds an asset."
        ),
        "reasoning_patterns": _REASONING_RECURSIVE_LINEAGE,
        "output_uri": "mesh:LineageTopology",
    },
    "mesh:assessImpact": {
        "task_framing": (
            "VERB SCOPE: mesh:assessImpact.\n"
            "Your task is to identify the BLAST RADIUS of a change to "
            "a named asset: which downstream dashboards, charts, and "
            "datasets depend on it and would break or change if it "
            "changes schema. Walk the downstream lineage and optionally "
            "filter by additional conditions the user mentions."
        ),
        "reasoning_patterns": _REASONING_RECURSIVE_LINEAGE + _REASONING_CROSS_FEATURE,
        "output_uri": "mesh:ImpactSet",
    },
    "mesh:findSchema": {
        "task_framing": (
            "VERB SCOPE: mesh:findSchema.\n"
            "Your task is to return the COLUMN SCHEMA of a named "
            "dataset: field names, data types, and field descriptions "
            "as they appear in the catalog. Do NOT read row data; do "
            "NOT walk lineage; do NOT search broadly."
        ),
        "reasoning_patterns": "",
        "output_uri": "mesh:SchemaDescription",
    },
    "mesh:checkFreshness": {
        "task_framing": (
            "VERB SCOPE: mesh:checkFreshness.\n"
            "Your task is to report the LAST UPDATED timestamp of a "
            "named dataset, compared against any SLA or staleness "
            "threshold the user mentions. Single search_datahub call, "
            "single timestamp read."
        ),
        "reasoning_patterns": "",
        "output_uri": "mesh:FreshnessReport",
    },
    "mesh:filterByTag": {
        "task_framing": (
            "VERB SCOPE: mesh:filterByTag.\n"
            "Your task is to identify assets matching a given tag, "
            "optionally composed with a secondary condition (e.g. "
            "tagged X AND exposed to a downstream dashboard, tagged Y "
            "AND owned by team Z). PII-exposure audits are the most "
            "common shape but the verb covers any tag-conditional "
            "query. Apply the cross-feature-predicate pattern below — "
            "do NOT report 'none found' until you have applied every "
            "condition to the candidates the tag search returned."
        ),
        "reasoning_patterns": _REASONING_CROSS_FEATURE,
        "output_uri": "mesh:TagFilterResult",
    },
    "mesh:describeAsset": {
        "task_framing": (
            "VERB SCOPE: mesh:describeAsset.\n"
            "Your task is to return a structured PROFILE of a named "
            "asset: owner, tags, domain, description, last-updated, "
            "and a short summary. The user wants an overview rather "
            "than any single attribute. Do NOT walk lineage; do NOT "
            "audit compliance."
        ),
        "reasoning_patterns": "",
        "output_uri": "mesh:AssetProfile",
    },
    "mesh:enumerateCatalog": {
        "task_framing": (
            "VERB SCOPE: mesh:enumerateCatalog.\n"
            "Your task is to ENUMERATE the data assets present in the "
            "DataHub catalog. The user wants a FLAT LIST of the "
            "available tables / datasets / dashboards — possibly "
            "scoped by tier (bronze / silver / gold), domain, or "
            "platform — not lineage, schema, ownership, or any "
            "single-asset attribute. Do NOT walk lineage; do NOT "
            "inspect columns; do NOT pick one asset to describe. "
            "Issue catalog-level searches and report the set of "
            "assets you find as a flat list. The downstream renderer "
            "is KNOWLEDGE_DOCUMENT, so emit `summary_text` describing "
            "what you found and `structured_data` with a `tables` (or "
            "`assets`) field listing the asset names."
        ),
        "reasoning_patterns": "",
        "output_uri": "mesh:CatalogListing",
    },
    # Generic fallback (ADR-0017 transition window). Both reasoning
    # patterns active since we don't know the question shape.
    "mesh:analyzeWithCodeAgent": {
        "task_framing": (
            "VERB SCOPE: mesh:analyzeWithCodeAgent (generic fallback).\n"
            "Your task is a general catalog Q&A question that didn't "
            "match a specialized verb. Use the broadest applicable "
            "approach: search the catalog, inspect the returned "
            "fields, apply both reasoning patterns below as needed."
        ),
        "reasoning_patterns": _REASONING_RECURSIVE_LINEAGE + _REASONING_CROSS_FEATURE,
        "output_uri": "http://invincible-agent/mesh#AgentResponse",
    },
}


def _select_verb_prompt_block(routed_verb_iri: str | None) -> dict:
    """Return the prompt block for a routed verb, falling back to the
    generic block when ``routed_verb_iri`` is missing or unknown.
    """
    if routed_verb_iri and routed_verb_iri in _VERB_PROMPT_BLOCKS:
        return _VERB_PROMPT_BLOCKS[routed_verb_iri]
    return _VERB_PROMPT_BLOCKS["mesh:analyzeWithCodeAgent"]


# ---------------------------------------------------------------------------
# Restate Service — AnalystService
# ---------------------------------------------------------------------------
try:  # pragma: no cover - import path differs by runtime
    from utils.restate_run_limit import (
        RunGivenUp, RunSettings, add_cancel_handler, begin_run, run_engine)
except ImportError:  # pragma: no cover
    from agent_fleet.utils.restate_run_limit import (
        RunGivenUp, RunSettings, add_cancel_handler, begin_run, run_engine)

try:  # pragma: no cover - import path differs by runtime
    from utils.failure_text import sha8 as _sha8
except ImportError:  # pragma: no cover
    from agent_fleet.utils.failure_text import sha8 as _sha8

try:  # pragma: no cover - import path differs by runtime
    from utils.prompt_ceiling import REFUSED_PROMPT, CeilingClient, PromptCeiling, ceiling_from_env, refusal_body
    from utils.model_generations import GenerationRecordingClient
except ImportError:  # pragma: no cover
    from agent_fleet.utils.prompt_ceiling import REFUSED_PROMPT, CeilingClient, PromptCeiling, ceiling_from_env, refusal_body
    from agent_fleet.utils.model_generations import GenerationRecordingClient

#: Read once, so a bad value stops the engine here rather than a run later.
PROMPT_CEILING_CHARS = ceiling_from_env("A")
b = CeilingClient(GenerationRecordingClient(b, text_enabled=False), PROMPT_CEILING_CHARS, "A",
                  refuse=lambda reason: restate.TerminalError(reason, status_code=REFUSED_PROMPT))

# The supervisor waits 1800 s for a specialist: the loop can take many minutes on a slow model host.
RUN_SETTINGS = RunSettings.from_env(default_limit_s=1800)
analyst_service = Service("AnalystService", **RUN_SETTINGS.service_options())
add_cancel_handler(analyst_service)


# Deterministic ontology-class → DataHub entity_type mapping lives in
# ``entity_type_mapping.py`` so pure-unit tests can pin it without
# dragging this file's heavy import chain (BAML / restate-sdk /
# smolagents). Imported under the legacy underscored name so the
# prompt-construction call site (run_smolagent) doesn't change.
#
# Three import shapes for cross-environment compatibility — the
# container Dockerfile flattens agent_fleet/restate_analyst/ into
# /app/ so the FIRST fallback is the flat module name; dev checkout
# uses the agent_fleet.* path.
try:
    from entity_type_mapping import (  # type: ignore[no-redef]
        recommended_entity_type as _recommended_entity_type,
    )
except ImportError:
    from agent_fleet.restate_analyst.entity_type_mapping import (
        recommended_entity_type as _recommended_entity_type,
    )

# The deterministic traceLineage assembler (ADR-0030 / D4). PURE module —
# no network, no smolagents — so the summary is written FROM the selected
# structure and cannot contradict it. Same flatten-aware import shape.
try:
    from lineage_answer import (  # type: ignore[no-redef]
        OUTCOME_LIST,
        OUTCOME_NONE,
        build_trace_lineage_answer,
        humanize_urn_label,
        resolve_urn_outcome,
    )
except ImportError:
    from agent_fleet.restate_analyst.lineage_answer import (
        OUTCOME_LIST,
        OUTCOME_NONE,
        build_trace_lineage_answer,
        humanize_urn_label,
        resolve_urn_outcome,
    )

# The tools a run called, read from the agent's memory (fault i, part b). PURE module.
try:
    from tools_called import tools_called_by  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.restate_analyst.tools_called import tools_called_by

# Where a lineage walk starts: the resolved asset, from either resolution path
# (supervisor-supplied or the legacy raw /resolve JSON). PURE module.
try:
    from lineage_start import (  # type: ignore[no-redef]
        start_of,
        supplied_instance,
        walk_body,
    )
except ImportError:
    from agent_fleet.restate_analyst.lineage_start import (
        start_of,
        supplied_instance,
        walk_body,
    )


# The hint set the ExtractPlatformScope extractor uses to tell a recognized
# data platform from a typo'd/unknown one. These are GENERIC VENDOR SLUGS
# (DataHub dataPlatform names) — not catalog assets — so they are safe to
# name in code. Ops can extend the set for a deployment without a code change
# via KNOWN_PLATFORMS (comma-separated); the authoritative recognition still
# happens at Engine D (an unrecognized slug yields no filter match). The list
# only steers the extractor's recognized-vs-unrecognized branch.
_KNOWN_PLATFORMS_DEFAULT = [
    "snowflake", "postgres", "mysql", "mssql", "oracle", "redshift",
    "bigquery", "databricks", "dbt", "s3", "hive", "kafka", "superset",
    "looker", "tableau", "presto", "trino", "clickhouse", "mongodb",
]


def _known_platforms_str() -> str:
    """Comma-separated known-platform hint for the extractor (env-overridable)."""
    override = (os.getenv("KNOWN_PLATFORMS") or "").strip()
    if override:
        slugs = [s.strip().lower() for s in override.split(",") if s.strip()]
    else:
        slugs = list(_KNOWN_PLATFORMS_DEFAULT)
    return ", ".join(slugs)


def _is_trace_lineage(verb_iri: str) -> bool:
    """True when the router matched the traceLineage verb, tolerant of the IRI
    form (``mesh:traceLineage`` or a fully-qualified ``…#traceLineage``)."""
    if not verb_iri:
        return False
    local = verb_iri.rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return local.strip().lower() == "tracelineage"


async def _TEMPORARY_urn_resolution_belongs_on_engine_d(
    *,
    asset_label: str,
    resolved_class_uri: str,
    wrapper_url: str,
    caller_persona: str,
    task_domain: str,
    caller_entitled_domains: List[str],
    caller_email: str,
) -> Dict[str, Any]:
    """MISPLACED — DataHub entity-model knowledge that belongs on Engine D.

    This resolves a subject NAME → a single URN: a DataHub search, an
    entity_type derived from the ontology class (Dashboard → DASHBOARD), and
    the top hit under the three-outcome ambiguity floor. That is DataHub
    entity-model reasoning, and it is running on the WRONG engine — Engine A
    should be a thin consumer, Engine D owns the DataHub client.

    CORRECT HOME: Engine D already has ``resolve_instance`` — this operation
    IS that operation. Engine A should call an Engine D endpoint
    (e.g. ``/resolve_subject_urn``), not reach into the entity model itself.
    The correct layering is ALREADY in place for the walk (Engine A calls
    Engine D's ``/lineage_by_platform`` over HTTP); only THIS sub-step leaked.

    WHY IT'S HERE ANYWAY: Engine D's ``resolve_instance`` registration is
    REJECTED at load time because ``mesh#InstanceIdentifier`` /
    ``mesh#InstanceResolution`` do not resolve in Neo4j — the partial
    mesh-ontology load gap, a [[bootstrap-state-debt]] thread. D4 routes
    around the broken endpoint by doing the resolution here. The function
    name is deliberately wrong-on-sight so the misplacement cannot calcify
    into "it works, leave it" — the fix-one-instance-of-a-class failure mode.

    TRIGGER TO MOVE (do NOT leave this past it): when Engine D's
    ``resolve_instance`` registers cleanly (the ``mesh#Instance*`` classes
    load), DELETE this function and call that endpoint. Tracked as an
    enumerated owed item in ADR-0030 ("Owed items").
    """
    import requests as _requests

    entity_type = _recommended_entity_type(resolved_class_uri) or None
    candidates: List[Dict[str, Any]] = []
    try:
        payload = {
            "user_query": asset_label,
            "persona": caller_persona,
            "domain": task_domain,
            "entitled_domains": caller_entitled_domains,
            "caller_email": caller_email,
        }
        if entity_type:
            payload["entity_type"] = entity_type
        r = await asyncio.to_thread(
            lambda: _requests.post(f"{wrapper_url}/query_metadata", json=payload, timeout=15.0)
        )
        r.raise_for_status()
        for a in (r.json().get("matched_assets") or []):
            if isinstance(a, dict) and a.get("urn"):
                candidates.append({"name": a.get("label") or a.get("urn"), "urn": a["urn"]})
    except Exception as exc:  # noqa: BLE001
        logger.warning("traceLineage: subject resolution search failed (%s)", exc)
    return resolve_urn_outcome(asset_label, candidates)


#: The outcomes the supervisor's generalist-fallback hop can send as ``resolution_outcome``.
#: Mirrors what ``_call_engine_a_fallback`` emits; a seal reads both sides so they cannot drift.
SUPERVISOR_RESOLUTION_OUTCOMES = frozenset({"resolved", "unknown", "unreachable"})


def _supplied_resolution(request: dict) -> dict | None:
    """The supervisor's resolution, as Engine A will use it -- or None when there is none and
    the legacy re-resolve is legal.

    Architect ruling 2026-10-20: "Engine A never re-resolves a subject the supervisor already
    resolved -- the resolution is passed in, not re-derived." The supervisor's OUTCOME counts as
    a resolution even when it is UNKNOWN or unreachable: re-deriving it re-sent the same prompt
    (measured 2026-10-20: 4 and 8 re-resolves of one prompt). An unrecognized outcome still
    suppresses the re-resolve (fail closed: the supervisor ran it).
    """
    supplied_subject_uri = str(request.get("resolved_subject_uri") or "").strip()
    if supplied_subject_uri:
        return {
            "resolved_uri": supplied_subject_uri,
            "confidence_score": 0.9,  # Trust the supervisor's resolution.
            "instance_id": str(request.get("resolved_instance_id") or "").strip(),
            "from_supervisor": True,
            "resolution_outcome": "resolved",
        }
    outcome = str(request.get("resolution_outcome") or "").strip()
    if outcome:
        return {
            "resolved_uri": "UNKNOWN",
            "confidence_score": 0.0,
            "instance_id": "",
            "from_supervisor": True,
            "resolution_outcome": (
                outcome if outcome in SUPERVISOR_RESOLUTION_OUTCOMES else "unknown"
            ),
        }
    return None


#: A provider refusing the person's own relayed token, in Engine O's `instance_match` vocabulary
#: (Engine O holds the same tuple, `_PERSON_TOKEN_REFUSALS`; a seal keeps them equal). Both are
#: terminal here.
_PERSON_TOKEN_REFUSALS = ("session_expired", "caller_refused")


def _person_token_refusal(reason: str) -> "restate.TerminalError":
    """The terminal error for a refused person token. FIXED text: never the token, never a body."""
    if reason == "session_expired":
        return restate.TerminalError(
            "session_expired: the person's session has expired; sign in again",
            status_code=401,
        )
    return restate.TerminalError(
        "caller_refused: Engine O refused the person's token; sign in again",
        status_code=403,
    )


def _resolve_ontology(
    task_description: str,
    user_email: str = "",
    entitled_domains: list | None = None,
    *,
    user_jwt: str = "",
) -> dict:
    """Call Engine O to resolve the task description into semantic context.

    THE PERSON'S OWN BEARER TRAVELS (ruled 2026-11-19, Q2, part 3): when the task carries its
    ``user_jwt`` it is relayed as the Authorization header, so Engine O binds the person from a
    verified token; without one the call carries this engine's service token, as before. The
    token is never printed and is in no error text.

    This function is executed inside ``ctx.run()`` for durable execution —
    if the pod crashes mid-flight, Restate will replay and skip this step
    if it already completed successfully.

    ADR-0025 ontology-IRI namespace: thread the caller's entitlement key
    (email) so Engine O's ``can_view`` candidate-filter discriminates on THIS
    subject here too — this is the SECOND call to O's ``/resolve`` gate (the
    supervisor's ``_resolve_subject`` is the first). The composed-path seal
    caught this path dropping identity (``caller=''``) when the supervisor's
    resolution returned UNKNOWN and Engine A re-resolved: the multi-path
    corollary of [[identity-reaches-enforcement-point]] — every call to an
    enforcement point must carry the subject, not just the primary one.

    NO PERSON IS A REFUSAL, NOT A QUERY (ruling (b), 2026-10-10: "scripts and
    restate_analyst send a real test persona or get refused — a domains list is
    never an entitlement"). This used to post a blank caller as honest-absent,
    still carrying the request's ``entitled_domains`` — a domains list standing in
    for the person who holds it. A blank ``user_email`` now raises a 422
    ``no_person`` TerminalError BEFORE any call to Engine O: terminal, because a
    replay cannot conjure a person the request never named.

    A TIMED-OUT CALL REFUSES, IT IS NOT RETRIED. A read timeout raises a terminal 504
    ``resolution_timeout`` (see the comment at the post): inside ``ctx.run`` an ordinary
    exception is retried by Restate, and each retry is another full model call.

    A REFUSED PERSON TOKEN IS TERMINAL, NEVER RETRIED (ruled 2026-11-19, Q2 condition 3). On a
    relayed token a 401, or a 403 naming ``ExpiredSignatureError``, is a terminal 401
    ``session_expired``; any other 403 is a terminal 403 ``caller_refused``. An Engine O answer
    whose ``provenance.instance_match`` names either reason is raised the same way, on both
    paths. The service-token path keeps ``raise_for_status`` (retryable), as before.
    """
    if not str(user_email or "").strip():
        raise restate.TerminalError(
            "no_person: re-resolving the ontology needs the person this runs for "
            "(user_email); a domains list is never an entitlement",
            status_code=422,
        )
    payload: dict = {"query": task_description, "user_email": user_email}

    # ── THE CALLER'S DOMAINS, OR THIS RESOLVES AGAINST MAINTENANCE ──────────────────────
    #
    # MEASURED ON THE WORK CLUSTER 2026-09-08, and this was posting `{query, user_email}`
    # and nothing else. Engine O's `ResolveRequest` declares `domain: str = "MAINTENANCE"`
    # and `domains: list[str] = []`, so EVERY re-resolve from this engine landed in the
    # maintenance ontology with the entitlement filter switched off — a no-op, since the
    # filter passes everything when `entitled_domains` is empty.
    #
    # WHAT IT COST: a PORTFOLIO_LEAD asked for a portfolio canvas, the router resolved
    # `idp#Portfolio` at 0.96, the fallback hop dropped it (fixed in the supervisor), this
    # function re-resolved from the raw phrase, and the model returned IOF
    # `SellingBusinessProcess` at 0.62 — a real class, a plausible score, and the wrong
    # ontology entirely. Engine O diagnosed itself in the same log:
    # `productive-option gate would have emptied the pool (10 candidate(s), 0 served) — NOT
    # filtering. Suspect a served-set computed against the wrong domains.` Zero served out
    # of ten IS the wrong-domain signature.
    #
    # SAME SHAPE AS THE SUPERVISOR'S CALL, deliberately: `domains` (the union Engine O
    # scopes the class pool to) plus `domain` for the BAML label, first entitled rather than
    # a literal. Two callers of one endpoint that disagree about scoping produce answers
    # that differ by which path asked, which is the class of defect this repo keeps paying
    # for. A caller with NO domains still sends none — honest-absent, and Engine O's gate
    # degrades open exactly as before rather than inheriting a fabricated scope.
    _domains = [str(d) for d in (entitled_domains or []) if str(d).strip()]
    if _domains:
        payload["domains"] = _domains
        payload["domain"] = _domains[0]
    # ── A TIMED-OUT MODEL CALL IS NEVER RETRIED AUTOMATICALLY ───────────────────────────
    #
    # Architect ruling 2026-10-20: "a Restate retry on a timed-out model call is never
    # automatic -- it refuses with `resolution_timeout` and the supervisor decides." MEASURED
    # 2026-10-20 (revision 199): this call runs inside `ctx.run("resolve_ontology")`, where an
    # ordinary exception is retried by Restate on every read timeout; one prompt was
    # re-resolved 4 and 8 times, each a full model call that Engine O completed. A ReadTimeout
    # therefore becomes a TERMINAL 504. ConnectionError and HTTPError stay retryable.
    _token = str(user_jwt or "").strip()
    if _token.lower() == "bearer":
        _token = ""
    elif _token.lower().startswith("bearer "):  # the gateway may store the header form
        _token = _token[7:].strip()
    _relay_headers = {"Authorization": f"Bearer {_token}"} if _token else {}
    try:
        resp = requests.post(
            ONTOLOGY_RESOLVE_URL,
            json=payload,
            timeout=ONTOLOGY_TIMEOUT,
            # svc:engine-a — TRANSPORT identity, named HERE. The enforcement SUBJECT stays
            # `user_email` in the payload above: this is the call whose dropped identity
            # [[identity-reaches-enforcement-point]] was written for, and the credential must not
            # be mistaken for the fix to that. Two identities, one request, on purpose.
            headers=_relay_headers or outbound_auth_headers(
                client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET",
            ),
        )
    except requests.exceptions.ReadTimeout as exc:
        raise restate.TerminalError(
            f"resolution_timeout: Engine O's /resolve did not answer inside "
            f"{ONTOLOGY_TIMEOUT}s; a timed-out model call is not retried automatically -- "
            f"the supervisor decides",
            status_code=504,
        ) from exc
    if _relay_headers and resp.status_code in (401, 403):
        if resp.status_code == 401 or "ExpiredSignatureError" in (resp.text or ""):
            raise _person_token_refusal("session_expired")
        raise _person_token_refusal("caller_refused")
    resp.raise_for_status()
    data = resp.json()
    _refusal = ((data or {}).get("provenance") or {}).get("instance_match")
    if _refusal in _PERSON_TOKEN_REFUSALS:
        raise _person_token_refusal(_refusal)
    return data


from orchestrator.auth import current_user_token, current_trace_id

@analyst_service.handler()
async def analyze(ctx: Context, request: dict) -> dict:
    """Durable handler: resolve ontology → run smolagent → return AgentResponse.

    Every side-effectful operation is wrapped in ``ctx.run()`` so Restate
    can guarantee exactly-once execution even across pod restarts.
    """
    ctx = begin_run(ctx, request, RUN_SETTINGS, optional=("save-memory",))
    # The supervisor sends `user_query` (and no `dataset_id` for analyst
    # tasks that aren't tied to a specific asset). AgentTask requires
    # task_description and dataset_id, so map defensively. Direct callers
    # sending the canonical AgentTask shape still work unchanged.
    request.setdefault("task_description", request.get("user_query") or "Analyze")
    request.setdefault("dataset_id", request.get("dataset_id", ""))
    task = AgentTask(**request)
    dynamic_schema_map = request.get("dynamic_schema_map", "")
    user_id = request.get("user_id")

    # ADR-0008 fallback context (when the supervisor escalates to Engine A
    # because no specialist predicate matched or the top hit's confidence
    # was below threshold). All three fields are optional; absence means
    # this is a normal request, not a fallback.
    fallback_reason = request.get("fallback_reason") or ""
    fallback_score = request.get("fallback_score")
    rejected_verb_iri = request.get("rejected_verb_iri") or ""
    # The router's own reason and Engine O's sentence, carried verbatim beside the ADR-0008
    # category (fault i, part a). READ AND LOGGED ONLY: the preamble still keys on
    # `fallback_reason`, so the prompt is unchanged by their arrival.
    # The message repeats what the caller typed, so the log carries only its sha8 and length,
    # as Engine O's own log does (tests/security/test_engine_o_logs_a_hash_of_what_the_caller_typed.py).
    router_reason = request.get("router_reason")
    router_message = request.get("router_message")
    if fallback_reason:
        logger.info(
            "generalist fallback hears the router: fallback_reason=%s router_reason=%s "
            "router_message sha8=%s len=%d",
            fallback_reason, router_reason,
            _sha8(str(router_message or "")), len(str(router_message or "")),
        )

    # ADR-0017 routing context: the router passes back the verb IRI it
    # matched (e.g. "mesh:lookupOwnership", "mesh:traceLineage"). This
    # handler selects a verb-specific prompt block — only the reasoning
    # patterns relevant to that verb make it into the agent's context —
    # and instructs the agent to echo the verb's declared output_uri in
    # final_answer(). When the router doesn't pass a verb, or passes one
    # we don't recognize, _select_verb_prompt_block returns the generic
    # fallback block (both reasoning patterns active, output_uri
    # mesh:AgentResponse).
    routed_verb_iri = request.get("routed_verb_iri") or ""
    verb_block = _select_verb_prompt_block(routed_verb_iri)

    # Extract the injected token from the proxy and set it into ContextVar
    auth_header = request.get("user_jwt")
    if auth_header:
        current_user_token.set(auth_header)

    trace_id = request.get("trace_id")
    if trace_id:
        current_trace_id.set(trace_id)

    # Step 1: Resolve semantic context. Prefer the supervisor's
    # already-resolved fields when present — the supervisor's
    # /resolve call already ran the routing chain (class recall +
    # phone-book instance preemption); calling Engine O AGAIN from
    # here is the [[resolution-discard-pattern]] failure mode the
    # supervisor's dispatch-payload comment at lines 1056-1086 of
    # dynamic_supervisor.py named as banked. Without this guard,
    # Engine A re-resolves task_description (which is just the
    # user's raw question), discards entity_refs and the phone-
    # book provenance, and routinely ends up with resolved_uri=
    # UNKNOWN even for queries the routing layer resolved at
    # score 0.9+. With UNKNOWN, the deterministic
    # class→entity_type recommendation (see _recommended_entity_type
    # below) can't fire, and the smolagent falls back to guessing
    # entity_type — which is the exact LLM-luck dependency the
    # 2026-06-26 demo investigation closed at the source.
    # ADR-0025: the caller's entitlement key (email), needed BEFORE the resolve
    # branch so the legacy re-resolve threads identity to O's /resolve gate.
    # (Also read again below at its Engine-D forwarding site; same value.)
    resolve_caller_email = request.get("user_email") or ""
    semantic_ctx = _supplied_resolution(request)
    if semantic_ctx is None:
        # Legacy path: no supervisor-supplied context (older callers,
        # direct test probes, the generalist fallback launched via
        # /analyze_proxy with no routing). Re-resolve via Engine O —
        # threading the caller's email so O's can_view gate discriminates
        # on THIS subject (composed-path seal: this path was caller='').
        semantic_ctx = await ctx.run(
            "resolve_ontology",
            # THE DOMAINS READ HERE rather than from `caller_entitled_domains`, which is
            # bound further down — this call happens first. Same source, same request key.
            lambda: _resolve_ontology(
                task.task_description,
                resolve_caller_email,
                request.get("entitled_domains") or [],
                user_jwt=auth_header or "",
            ),
        )

    # --------------------------------------------------------------------------
    # Acquire the shared mem0 Memory singleton (built once per pod, off-loop).
    # The Mem0CompatibleWeaviate adapter, the embedder selection, and the
    # Memory.from_config() call all live at module scope now — see
    # get_mem0_memory() / _build_mem0_memory() above. The first request pays
    # a ~5-30s cold-start cost on a worker thread; the event loop stays free
    # so /health remains responsive and readiness stays green.
    try:
        m = await get_mem0_memory()

        from smolagents import tool

        @safe_observe(as_type="retriever", name="mem0_context_retrieval")
        def fetch_user_memory(query: str, user_id: str):
            # ADR-0016 r2 Open Items: agent_id partition.
            # Engine A and Engine E share the Mem0 collection. Without
            # an agent_id filter, Engine A could surface past
            # transcripts from Engine E (a different agent voice with
            # different tools and a different grounding rule), and
            # vice versa. Filter writes by engine identity so the
            # "Relevant Past Experience" block surfaces only this
            # engine's own past sessions.
            results = m.search(
                query=query,
                filters={
                    "user_id": user_id,
                    "agent_id": "engine_a_restate_analyst",
                },
            )
            safe_update_observation(input_data=query, output_data=results)
            return results

        task_domain = request.get("domain", "ALL")

        # 2026-07-02 SECURITY: the REAL caller identity, threaded from
        # auth → supervisor → here. `search_datahub` MUST forward these
        # to Engine D rather than asserting a hardcoded privileged
        # persona. Absent identity → LEAST-PRIVILEGED, never steward
        # (`[[optimistic-defaults-are-dishonest]]` with an access blast
        # radius). See ADR-0025 "catalog is an enforcement surface".
        #
        #   caller_persona: the answerer/caller persona the supervisor
        #     already propagates (config.user_persona). Falls back to
        #     "" (least-privileged), NOT DATA_STEWARD.
        #   caller_entitled_domains: the caller's domain scope. Empty
        #     means "no entitlement asserted" → Engine D's gate denies.
        caller_persona = (
            request.get("user_persona")
            or request.get("persona")
            or ""  # least-privileged on absence — never DATA_STEWARD
        )
        caller_entitled_domains = request.get("entitled_domains") or []
        # ADR-0025 hop 2: the caller's entitlement key (email), threaded
        # alongside entitled_domains. Forwarded to Engine D so query_metadata
        # asks Topaz can_view about THIS subject. "" on absence → Engine D
        # denies (least-privileged), same posture as empty entitled_domains.
        caller_email = request.get("user_email") or ""

        # Phase 3 source attribution (closing the Engine A gap from
        # commit 20ed5f9, which covered Engines W and E only). Each tool
        # that retrieves data with an attributable URN appends a Source
        # record here; sources_seen_uris dedupes across repeat hits
        # within a single agent run. After the smolagent finishes, the
        # accumulated list rides on result_dict["sources"] so the
        # supervisor's subtask_sources materialization can project it
        # into the typed `sources` SSE event the cortex-ui SourcesTrail
        # consumes. Mirrors the pattern in
        # agent_fleet/weaviate_expert/service.py and
        # agent_fleet/neo4j_expert/service.py.
        sources_collected: List[Dict[str, Any]] = []
        sources_seen_uris: set[str] = set()
        # Catalog searches Engine D refused for this caller (fault i, part b): data the
        # supervisor reads, never text the model sees.
        refused_reads: List[Dict[str, Any]] = []
        # Every tool the generalist called, one name per call, set after the run from the
        # agent's memory. None when unread (a replay, or a path with no smolagent): the
        # supervisor then keeps the generalist's text.
        tools_called: Optional[List[str]] = None

        def _collect_datahub_source(
            urn: str,
            search_query: str,
            relevance: float | None = None,
            label_override: str | None = None,
            entity_type_override: str | None = None,
            snippet: str | None = None,
            open_url: str | None = None,
        ) -> None:
            """Project a DataHub URN into the cortex-ui Source shape and
            append to sources_collected. Dedupes by URN so repeat hits
            across multiple search_datahub calls don't multiply. Uses
            the module-level parse_datahub_urn helper for label/type
            fallback when the caller doesn't provide structured data.

            Phase 3 follow-up (2026-06-24): structured per-asset data
            now flows through datahub_wrapper's matched_assets list,
            so the caller can pass the authoritative
            label/type/description/open_url rather than re-parsing the
            URN. parse_datahub_urn stays as the fallback for cases
            where matched_assets isn't available (older response
            shape, error path, JIT-injected tool).
            """
            if not urn or urn in sources_seen_uris:
                return
            sources_seen_uris.add(urn)
            entity_type, label = parse_datahub_urn(urn)
            sources_collected.append({
                "type": entity_type_override or entity_type,
                "label": label_override or label or urn,
                "uri": urn,
                "snippet": snippet,
                "relevance": relevance,
                "open_url": open_url,
            })

        @tool
        def search_datahub(query: str, entity_type: str = None) -> str:
            """
            Searches the DataHub metadata catalog and returns matched assets
            with their owner, last_updated, tags, description, lineage, and
            schema as authoritative facts.

            Response shape — each matched asset starts with a header line
            of the form

                [TYPE] name | key=value | key=value | ...

            where the header keys include `owner`, `last_updated`, and
            `tags` when present. Indented continuation lines below the
            header may carry `description:`, `upstream:`, `downstream:`,
            and `columns:`. Read these fields verbatim — they are returned
            from DataHub, not inferred. To trace lineage end-to-end, you
            may issue follow-up search_datahub calls on the names that
            appear in `upstream:` or `downstream:`.

            Args:
                query: CRITICAL - You MUST extract 1-3 concise keywords (e.g. 'sales dashboard'). DO NOT pass full sentences.
                entity_type: The specific entity to search. You MUST choose a value from the 'Valid DataHub Entity Types' list provided in your system prompt. Do NOT use '*'.
            """
            import requests
            import os
            DATAHUB_WRAPPER_URL = os.getenv("DATAHUB_WRAPPER_URL", "http://iagent-engine-d:8085")
            try:
                # 2026-07-02 SECURITY: forward the REAL caller identity
                # (persona + entitled_domains), NOT a hardcoded
                # DATA_STEWARD. The prior `persona="DATA_STEWARD"` here
                # was the laundering step of a confirmed PII-metadata
                # bypass: the routing layer "denied" a non-entitled
                # caller, this fallback re-queried the catalog as the
                # most privileged persona, and Engine D enforced
                # nothing. Engine D's query_metadata now gates on
                # entitled_domains; forwarding the real (possibly empty)
                # scope makes that gate meaningful. Empty scope → Engine
                # D denies (least-privileged), which is correct.
                payload = {
                    "user_query": query,
                    "persona": caller_persona,
                    "domain": task_domain,
                    "entitled_domains": caller_entitled_domains,
                    # ADR-0025 hop 2: subject for Engine D's Topaz can_view ask.
                    "caller_email": caller_email,
                }
                if entity_type:
                    payload["entity_type"] = entity_type
                resp = requests.post(
                    f"{DATAHUB_WRAPPER_URL}/query_metadata",
                    json=payload,
                    timeout=15.0
                )
                resp.raise_for_status()
                data = resp.json()
                # Phase 3 source attribution: capture every asset this
                # call surfaced.
                #
                # Preferred path: matched_assets (Phase 3 follow-up
                # 2026-06-24) carries per-asset structured data, so
                # the Source records get authoritative label/type,
                # the description as snippet, and the external open_url
                # for click-through. This is what datahub_wrapper >=
                # 2026-06-24 returns.
                #
                # Fallback: referenced_uris (the flat-URN list) is
                # still emitted by every datahub_wrapper response.
                # If matched_assets is missing or empty for some
                # reason (older wrapper, JIT-injected tool that
                # follows the same protocol but skips the new field),
                # parse_datahub_urn derives label/type from the URN
                # alone and snippet stays None.
                conf = data.get("confidence_score")
                relevance = float(conf) if conf is not None else None
                matched = data.get("matched_assets") or []
                if matched:
                    for a in matched:
                        if not isinstance(a, dict):
                            continue
                        urn = a.get("urn") or ""
                        if not urn:
                            continue
                        _collect_datahub_source(
                            urn,
                            search_query=query,
                            relevance=relevance,
                            label_override=a.get("label") or None,
                            entity_type_override=a.get("type") or None,
                            snippet=a.get("description") or None,
                            open_url=a.get("open_url") or None,
                        )
                else:
                    refs = data.get("referenced_uris") or []
                    for u in refs:
                        if isinstance(u, str) and u:
                            _collect_datahub_source(
                                u, search_query=query, relevance=relevance,
                            )
                # A REFUSED SEARCH IS RECORDED AS DATA (fault i, part b). Engine D marks its
                # refusal with an `access_denied:` safety warning; the supervisor reads this
                # list so a refusal from a search the generalist chose is never the headline.
                # The text returned to the model below is unchanged.
                # One entry per refused CALL, so the supervisor can count calls against refusals.
                _denied = [
                    _w for _w in (data.get("data") or {}).get("safety_warnings") or []
                    if isinstance(_w, str) and _w.startswith("access_denied:")
                ]
                if _denied:
                    refused_reads.append({"tool": "search_datahub", "warning": _denied[0]})
                return data.get("data", {}).get("short_answer", "No results found.")
            except Exception as e:
                return f"Error executing DataHub search via Engine D: {str(e)}"

        @tool
        def superset_analytics_manager(
            action: str,
            sql_query: str,
            chart_title: str = "AI Generated Insights",
            viz_type: str = "dist_bar",
            database_id: int = 1
        ) -> str:
            """
            Manages headless analytics via Apache Superset. 
            Use 'preview' to run SQL and get data for a UI chart. 
            Use 'publish' to save the query as a permanent Superset Dashboard Chart.

            Args:
                action: 'preview' to get raw data, or 'publish' to save to Superset.
                sql_query: The validated SQL query to execute.
                chart_title: The name for the published chart.
                viz_type: Superset viz type (e.g., 'dist_bar', 'line', 'pie', 'area').
                database_id: The ID of the Superset database connection.
            """
            import os
            import json
            import requests
            import time

            SUPERSET_URL = os.getenv("SUPERSET_URL", "http://superset:8088")
            # In your environment, the Agent uses a pre-configured JWT or Admin creds
            headers = {
                "Authorization": f"Bearer {os.getenv('SUPERSET_ACCESS_TOKEN')}",
                "Content-Type": "application/json"
            }

            if action == "preview":
                # 1. Execute via SQL Lab API to get raw data for the Cortex UI preview
                payload = {
                    "database_id": database_id,
                    "sql": sql_query,
                    "run_async": False
                }
                resp = requests.post(f"{SUPERSET_URL}/api/v1/sqllab/execute/", json=payload, headers=headers)
                if resp.status_code != 200:
                    return f"Preview failed: {resp.text}"
                
                data = resp.json().get("data", [])
                return json.dumps(data)

            elif action == "publish":
                # 2. Register the Virtual Dataset
                ds_payload = {"database": database_id, "table_name": f"tmp_{int(time.time())}", "sql": sql_query}
                ds_resp = requests.post(f"{SUPERSET_URL}/api/v1/dataset/", json=ds_payload, headers=headers)
                if ds_resp.status_code != 201:
                    return f"Dataset creation failed: {ds_resp.text}"
                dataset_id = ds_resp.json().get("id")

                # 3. Create the Chart (Slice)
                chart_payload = {
                    "slice_name": chart_title,
                    "viz_type": viz_type,
                    "datasource_id": dataset_id,
                    "datasource_type": "table",
                    "params": json.dumps({"metrics": ["count"], "groupby": []})
                }
                chart_resp = requests.post(f"{SUPERSET_URL}/api/v1/chart/", json=chart_payload, headers=headers)
                if chart_resp.status_code != 201:
                    return f"Chart publication failed: {chart_resp.text}"
                
                chart_id = chart_resp.json().get("id")
                return f"PUBLISHED: Chart ID {chart_id}. URL: {SUPERSET_URL}/explore/?slice_id={chart_id}"

            return "Invalid action. Use 'preview' or 'publish'."

        @safe_observe(name="smolagents_restate_execution")
        @safe_observe(name="smolagents_analyst_execution")
        async def run_smolagent() -> tuple[str, str, float]:
            nonlocal tools_called
            try:
                resolved_uri = semantic_ctx.get("resolved_uri", "unknown")
                confidence = semantic_ctx.get("confidence_score", 0.0)

                # 🚀 JIT TOOL INJECTION: Fetch tools from Engine D based on resolved_uri
                from orchestrator.discovery import fetch_tools_by_uri, DynamicMeshTool, bind_mcp_server
                raw_tools = await fetch_tools_by_uri(resolved_uri)
                
                jit_tools = []
                for t in raw_tools:
                    try:
                        if t.get("type") == "MCPServer":
                            mcp_proxies = await bind_mcp_server(t)
                            jit_tools.extend(mcp_proxies)
                        else:
                            jit_tools.append(DynamicMeshTool(t))
                    except Exception as te:
                        logger.warning(f"Failed to bind JIT tool {t.get('urn')}: {te}")

                # Base system tools
                base_tools = [search_datahub, superset_analytics_manager]
                all_tools = base_tools + jit_tools
                
                logger.info(f"JIT Execution: Bound {len(jit_tools)} dynamic tools for URI {resolved_uri}")

                # ADR-0008 fallback preamble: when this engine is acting as
                # the generalist fallback (registry coverage gap or
                # low-confidence specialist match), tell the agent that
                # explicitly so its tone calibrates to uncertainty rather
                # than presenting as authoritative.
                fallback_preamble = ""
                if fallback_reason == "no_predicate_matched":
                    fallback_preamble = (
                        "ROUTING CONTEXT: You are operating as the GENERALIST "
                        "FALLBACK. The mesh's predicate registry has no "
                        "specialized engine for this request. Do your best "
                        "with the general-purpose tools below, and where the "
                        "answer is uncertain say so explicitly. Do not "
                        "present generalist judgment as specialist authority.\n\n"
                    )
                elif fallback_reason == "low_confidence":
                    fallback_preamble = (
                        f"ROUTING CONTEXT: You are operating as the GENERALIST "
                        f"FALLBACK. A specialist predicate did match this "
                        f"request ({rejected_verb_iri or 'unknown'}) but its "
                        f"confidence score ({fallback_score}) was below the "
                        f"threshold for confident routing. Do your best with "
                        f"the general-purpose tools below; where the answer "
                        f"is uncertain say so. Do not present generalist "
                        f"judgment as specialist authority.\n\n"
                    )

                # ADR-0017: per-verb prompt assembly. Reasoning patterns are
                # no longer always-on; only the patterns relevant to the routed
                # verb are included. The verb_block also carries the
                # output_uri the agent must echo in final_answer().
                #
                # Deterministic-threading: when the router resolved the
                # subject to an idp:* class that has a known DataHub
                # entity_type, surface that as the RECOMMENDED first
                # search. The smolagent historically had to INFER
                # entity_type from resolved_uri ("idp#Dashboard means
                # I should pass DASHBOARD") and got it wrong about
                # half the time, producing honest-but-frustrating
                # empty Sources cards. The recommendation eliminates
                # the variance; the "first search" framing preserves
                # the broaden-on-miss escape hatch so a wrong class
                # guess at routing time doesn't trap the agent in
                # the wrong DataHub partition.
                recommended_entity_type = _recommended_entity_type(resolved_uri)
                entity_type_hint = ""
                if recommended_entity_type:
                    entity_type_hint = (
                        f"  RECOMMENDED entity_type for the FIRST "
                        f"search_datahub call: {recommended_entity_type!r} "
                        f"(deterministically mapped from the resolved "
                        f"{resolved_uri} class). Use this as your first "
                        f"search. If it returns 0 results, broaden to "
                        f"another entity_type — but the routing layer "
                        f"already verified the asset class, so the "
                        f"deterministic mapping is the right starting "
                        f"point.\n"
                    )
                agent_prompt = (
                    f"{fallback_preamble}"
                    f"You are an enterprise data analyst operating across all domains (Maintenance, Manufacturing, Sustainment, etc.). Your ONLY source of truth is the output of the `search_datahub` tool.\n\n"
                    f"{verb_block['task_framing']}\n\n"
                    f"Task: {task.task_description}\n"
                    f"Dataset ID: {task.dataset_id}\n\n"
                    f"Semantic Context (from IOF/MIMOSA ontology):\n"
                    f"  Resolved URI: {resolved_uri}\n"
                    f"  Confidence: {confidence}\n"
                    f"{entity_type_hint}\n"
                    f"CRITICAL GROUNDING RULE: You must NEVER invent, guess, or extrapolate facts. Use only what the tools return. If a specific field the user asked about is genuinely absent from the tool result, state it is not available — but do NOT claim a field is missing if the tool returned it. See each tool's docstring for the shape of its response.\n\n"
                    f"PAST EXPERIENCE IS A HINT, NEVER A FACT.\n"
                    f"The \"Relevant Past Experience\" block (when present below) is drawn from earlier sessions in this engine's own memory partition — raw user questions and the agent's prior summaries of how it answered them. It MAY reflect summaries of your own previous answers — and you have been wrong before. Treat past experience as a possibly-stale starting hypothesis, NEVER as ground truth. You MUST verify against the current tool output before reporting anything. If past experience says \"no X exists\" for the current question, IGNORE that claim and run the tool anyway; an empty result must come from a fresh search, not from memory. Repeating a past wrong answer because it appears in past experience is the most common cascading failure in this system. The tool is authoritative; past experience is conversational background only.\n\n"
                    f"{verb_block['reasoning_patterns']}"
                )

                if dynamic_schema_map:
                    agent_prompt += f"{dynamic_schema_map}\n\n"

                agent_prompt += (
                    f"If you see a request for a 'chart' or 'visualization', you should:\n"
                    f"First, call superset_analytics_manager with action='preview'.\n"
                    f"Include the returned JSON in your final response so the UI Router can build the ChartUI object.\n\n"
                    f"You MUST return your final answer as a Python dictionary matching this Pydantic schema:\n"
                    f"class AgentFinalResponse(BaseModel):\n"
                    f"    status: str\n"
                    f"    summary_text: str = Field(description=\"A conversational summary. STRICT RULE: You must ONLY state facts returned by the DataHub tool. DO NOT guess business purposes.\")\n"
                    f"    structured_data: Optional[Dict[str, Any]] = Field(description=\"MUST be a raw JSON object. STRICT RULE: If a dashboard description is missing, UNAVAILABLE_IN_CATALOG, or empty, you MUST write 'No description available'. Do not infer or invent descriptions. DO NOT stringify this.\")\n"
                    f"    output_uri: str = Field(description=\"MUST be the literal string '{verb_block['output_uri']}'. This is the declared output shape of the verb you were routed to handle (ADR-0017). Downstream presentation routing depends on this exact value — echo it verbatim, do not modify, do not omit.\")\n\n"
                    # The argument-vs-call distinction is load-bearing: without
                    # it, models emit the dict AS the tool call (keys
                    # status/summary_text/... where 'name' belongs), smolagents
                    # rejects it, and a full LLM round-trip is wasted on the
                    # retry — observed live at step 7 of an 8-step run.
                    f"Pass this dictionary to the final_answer() tool as its single "
                    f"argument: call final_answer(answer=<the dictionary>). The "
                    f"dictionary is the ARGUMENT of final_answer — it is never "
                    f"itself the tool call."
                )

                memory_strings = ""
                if user_id:
                    # Bridge to a worker thread — m.search() is sync gRPC and
                    # must not block the asyncio loop.
                    past_memories_response = await asyncio.to_thread(
                        fetch_user_memory, task.task_description, user_id
                    )

                    if isinstance(past_memories_response, dict):
                        past_memories = past_memories_response.get("results", [])
                    else:
                        past_memories = past_memories_response
                        
                    if past_memories:
                        memory_strings = "\n".join([f"- {mem.get('memory', mem.get('text', ''))}" for mem in past_memories if isinstance(mem, dict)])
                        prompt_extension = f"\n\n### Relevant Past Experience\n{memory_strings}"
                        agent_prompt += prompt_extension

                tool_reminder = """
HOW TO ANSWER: call the provided tools to gather what you need, then call
final_answer with your answer. Call one tool at a time; use each tool's result
to decide the next call. Use only what the tools return — never invent data.
"""
                agent_prompt += f"\n\n{tool_reminder}"

                model = get_smolagent_model()
                model = instrument_model_calls(model, name="analyst.model")
                
                # Generation->trace linking (ADR-0038, v4): the replay-safe boundary at the
                # run-smolagent call below opens + JOINS + enriches the analyst trace on a
                # JOURNALED trace id (same seed, so the join is unchanged). Here, stamp the SAME
                # joined id (trace_id_for(request trace id): a 32-hex id is used verbatim, anything else is
                # hashed) onto the model's LiteLLM
                # metadata so smolagents' generations attach to that trace — they also nest via
                # the active OTel span. Per-request model -> request-scoped; fail-soft.
                try:
                    _tid = current_trace_id.get()
                    if _tid and isinstance(getattr(model, "kwargs", None), dict):
                        model.kwargs.setdefault("metadata", litellm_metadata(
                            "analyst generation",
                            trace_id=trace_id_for(_tid),
                            user_id=user_id,
                            session_id=request.get("session_id"),
                            tags=[t for t in ("restate_analyst", routed_verb_iri) if t],
                        ))
                except Exception:  # noqa: BLE001 — telemetry never breaks the run
                    pass
                
                # ToolCallingAgent (structured tool-calls) — NOT CodeAgent
                # (free-form Python in <code> tags). gpt-oss intermittently
                # fumbles the CodeAgent envelope (prose-glued-to-code parse
                # errors -> empty answers, the mesh-suite regression); the
                # structured tool-call format is low-load enough that it doesn't.
                # Proven on Engine E (1 step-error vs CodeAgent's 7). Requires the
                # litellm ollama_chat/ route (ollama/ dropped tool_calls).
                agent = ToolCallingAgent(tools=all_tools, model=model)
                
                # A prompt over the ceiling is refused in front of the call. smolagents wraps that
                # raise, or at its last step turns it into an answer, so the refusal is read here.
                ceiling = PromptCeiling(
                    PROMPT_CEILING_CHARS, "A", schema=str(dynamic_schema_map or ""), past=memory_strings)
                try:
                    result = await ctx.agent_run(agent, agent_prompt, before_call=ceiling.check)
                except Exception:
                    if not ceiling.refusal:
                        raise
                if ceiling.refusal:
                    raise restate.TerminalError(ceiling.refusal, status_code=REFUSED_PROMPT)
                tools_called = tools_called_by(agent)

                formatted_trace = "--- Agent Execution Trace ---\n"
                if hasattr(agent, 'logs'):
                    for log_entry in agent.logs:
                        if isinstance(log_entry, dict):
                            formatted_trace += f"Step: {log_entry.get('step', 'N/A')}\n"
                            if 'thought' in log_entry:
                                formatted_trace += f"Thought: {log_entry['thought']}\n"
                            if 'tool_call' in log_entry:
                                formatted_trace += f"Action: {log_entry['tool_call']}\n"
                            if 'tool_result' in log_entry:
                                formatted_trace += f"Result: {log_entry['tool_result']}\n"
                        else:
                            formatted_trace += f"Step: {getattr(log_entry, 'step', 'N/A')}\n"
                            if hasattr(log_entry, 'thought') and getattr(log_entry, 'thought'):
                                formatted_trace += f"Thought: {getattr(log_entry, 'thought')}\n"
                            if hasattr(log_entry, 'tool_call') and getattr(log_entry, 'tool_call'):
                                formatted_trace += f"Action: {getattr(log_entry, 'tool_call')}\n"
                            if hasattr(log_entry, 'tool_result') and getattr(log_entry, 'tool_result'):
                                formatted_trace += f"Result: {getattr(log_entry, 'tool_result')}\n"
                        formatted_trace += "-" * 40 + "\n"

                return result, formatted_trace, confidence
            except Exception as e:
                import traceback
                error_trace = traceback.format_exc()
                print(f"ERROR in run_smolagent: {error_trace}")
                raise e

        async def run_trace_lineage():
            """Deterministic traceLineage (ADR-0030 / D4).

            The original bug was a summary that contradicted its own evidence:
            the smolagent read a long upstream list, missed the matching rows,
            and reported "none." This branch removes the model from selection
            entirely — it resolves the subject to a single URN (three-outcome
            floor: never silently walk a guessed asset), asks Engine D to walk
            and platform-FILTER lineage server-side, and assembles the answer
            FROM that structure. Narrative cannot disagree with evidence
            because there is one source of truth. Produces the same
            (raw_agent_response, execution_trace, conf) tuple the smolagent
            path does, so all shared response assembly below runs unchanged.
            """
            import requests as _requests

            wrapper_url = os.getenv("DATAHUB_WRAPPER_URL", "http://iagent-engine-d:8085")
            # Both resolution paths land here: the supervisor's flattened context
            # (top-level instance_id) and the legacy raw /resolve JSON
            # (provenance.instance_id). supplied_instance reads either.
            # The supervisor's phone-book match carries the instance's DISPLAY
            # LABEL separately from its URN id (whose key can be a numeric
            # superset id). Prefer the label for prose so the card isn't titled
            # after the URN key; fall back to humanizing the URN only when no
            # label was threaded.
            raw_instance, resolved_instance_label = supplied_instance(
                semantic_ctx, request.get("resolved_instance_label") or "")
            user_query = request.get("user_query") or task.task_description

            # 1. Platform scope (BAML). known_platforms is a hint set so the
            #    extractor distinguishes a recognized platform from a typo.
            #    A failure here degrades to "no filter" (full lineage), never
            #    to a wrong filter.
            try:
                scope = await b.ExtractPlatformScope(
                    user_query, _known_platforms_str(), baml_options=ctx.baml_options())
                platform_scope = {
                    "platforms": [str(p).strip().lower() for p in (scope.platforms or []) if str(p).strip()],
                    "platform_mentioned": bool(scope.platform_mentioned),
                    "unrecognized": [str(u) for u in (scope.unrecognized or []) if str(u).strip()],
                }
            except Exception as exc:  # noqa: BLE001
                logger.warning("traceLineage: ExtractPlatformScope failed (%s); no platform filter", exc)
                platform_scope = {"platforms": [], "platform_mentioned": False, "unrecognized": []}

            # 2. Resolve the subject to a single URN.
            #    The router's phone-book step usually ALREADY resolved the
            #    instance to a URN and passes it as resolved_instance_id. In that
            #    case use it DIRECTLY: re-resolving a URN by NAME search is both
            #    wasteful and wrong — the URN string doesn't name-match the
            #    display label, so the search mis-scored a clean single hit as
            #    "ambiguous" and rendered the raw URN as the asset name (the
            #    Customer 360 bug). We derive a readable label for prose.
            #    Only when the instance arrives as a NAME (direct API callers,
            #    class-level queries) do we fall back to the name-search
            #    resolution — DataHub entity-model work that belongs on Engine D,
            #    quarantined in _TEMPORARY_urn_resolution_belongs_on_engine_d
            #    until its endpoint registers (ADR-0030 owed items). Either path
            #    is safe: the /lineage_by_platform walk below enforces
            #    entitlement, so skipping the resolution search never bypasses
            #    the gate.
            start = start_of(raw_instance)
            if start == "urn":
                resolve = {"outcome": "found", "urn": raw_instance, "candidate_count": 1}
                asset_label = resolved_instance_label or humanize_urn_label(raw_instance)
            elif start == "name":
                asset_label = raw_instance
                resolve = await _TEMPORARY_urn_resolution_belongs_on_engine_d(
                    asset_label=asset_label,
                    resolved_class_uri=semantic_ctx.get("resolved_uri", ""),
                    wrapper_url=wrapper_url,
                    caller_persona=caller_persona,
                    task_domain=task_domain,
                    caller_entitled_domains=caller_entitled_domains,
                    caller_email=caller_email,
                )
            else:
                # The router did NOT resolve an instance (phone-book miss, or the
                # subject was misclassified upstream so no instance matched).
                # Do NOT fall back to searching task.task_description — that is
                # the whole user question, and searching the catalog for a
                # sentence produced the "cannot locate an asset named '<entire
                # prompt>'" answer. Fail honestly instead: the assembler emits a
                # "couldn't identify which asset" message. This is a cosmetic
                # floor over an upstream (instance-discovery) failure — it does
                # NOT fix the misclassification, only stops it reading as garbage.
                asset_label = ""
                resolve = {"outcome": "no_instance"}

            # 3. Walk lineage ONLY when the subject resolved cleanly AND (if a
            #    platform was named) it was recognized. Otherwise the assembler
            #    emits the correct say-so outcome without a pointless walk.
            lineage_result = None
            body = None
            if resolve["outcome"] == "found":
                body = walk_body(resolve["urn"], platform_scope, caller_entitled_domains, caller_email)
            if body is not None:
                try:
                    lr = await asyncio.to_thread(lambda: _requests.post(
                        f"{wrapper_url}/lineage_by_platform",
                        json=body,
                        timeout=45.0,
                    ))
                    lr.raise_for_status()
                    lineage_result = lr.json()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("traceLineage: /lineage_by_platform failed (%s)", exc)
                    lineage_result = {"error": "lineage_unavailable"}

            answer = build_trace_lineage_answer(
                asset_label=asset_label,
                resolve=resolve,
                platform_scope=platform_scope,
                lineage_result=lineage_result,
            )
            sd = answer["structured_data"]
            trace = (
                "--- Deterministic traceLineage (ADR-0030) ---\n"
                f"subject={asset_label!r}\n"
                f"resolve={resolve['outcome']} candidates={resolve.get('candidate_count')}\n"
                f"platforms={platform_scope['platforms']} "
                f"mentioned={platform_scope['platform_mentioned']} "
                f"unrecognized={platform_scope['unrecognized']}\n"
                f"outcome={answer['outcome']} "
                f"considered={sd.get('considered_count')} matched={sd.get('match_count')} "
                f"truncated={sd.get('truncated')}\n"
            )
            # A clean list / genuine-none is a high-confidence deterministic
            # result; the say-so outcomes are honest low-confidence answers.
            confidence = {OUTCOME_LIST: 0.95, OUTCOME_NONE: 0.9}.get(answer["outcome"], 0.5)
            raw = {
                "summary_text": answer["summary"],
                "structured_data": sd,
                "output_uri": answer["output_uri"],
                "__sources": answer["sources"],
            }
            return raw, trace, confidence

        if _is_trace_lineage(routed_verb_iri):
            raw_agent_response, execution_trace, conf = await ctx.run(
                "deterministic-trace-lineage", run_trace_lineage
            )
            # Project the deterministically-selected upstreams into the same
            # sources_collected channel the smolagent path fills, reusing its
            # dedupe + cortex-ui Source shape. `__sources` is a transport-only
            # key; drop it before the shared assembly reads the dict.
            for s in (raw_agent_response.pop("__sources", []) or []):
                _collect_datahub_source(
                    s.get("uri", ""),
                    search_query="traceLineage",
                    relevance=s.get("relevance"),
                    label_override=s.get("label"),
                    entity_type_override=s.get("type"),
                )
        else:
            # v4 analyst-trace JOIN (ADR-0038): open the trace on the request's id
            # (X-Trace-Id seeds trace_id_for: a 32-hex id is used verbatim, anything else is hashed)
            # + enrich, so cortex-ui's trace id unifies the
            # analyst trace, its run_smolagent child span, and the LLM generations. Fail-soft.
            # REPLAY-SAFE boundary (ADR-0038). The previous shape wrapped this ctx.run in
            # `observed_trace`, which opens a RECORDING span with a fresh id on every entry
            # — and Restate re-enters the block on replay while the memoized ctx.run body
            # does not re-execute, so ONE run of the agent showed up as N `analyst` spans.
            # Now: the ids are journaled (ctx.run), the parent context emits nothing, and
            # the boundary observation is emitted from its own ctx.run. Replays add zero.
            _boundary_ids = await ctx.run(
                "mint-analyst-boundary-ids",
                lambda: mint_boundary_ids(current_trace_id.get()),
            )
            _boundary_values = build_trace_values(
                trace_id=current_trace_id.get(),
                authz_id=user_id,
                session_id=request.get("session_id"),
                engine="restate_analyst",
                verb=(routed_verb_iri or None),
                domain=(request.get("domain") or None),
                subject_class=(semantic_ctx.get("resolved_uri") or None),
                resolved_via=("supervisor" if semantic_ctx.get("from_supervisor") else "engine_o"),
            )
            refused_prompt = None
            with boundary_parent(_boundary_ids, mapping=MAPPING, values=_boundary_values) as _boundary_timing:
                try:
                    raw_agent_response, execution_trace, conf = await ctx.run("run-smolagent", run_smolagent)
                except restate.TerminalError as exc:
                    if exc.status_code != REFUSED_PROMPT:
                        raise
                    refused_prompt = exc.message
            await ctx.run(
                "emit-analyst-boundary",
                lambda: emit_boundary(MAPPING, _boundary_values, ids=_boundary_ids,
                                      name="analyst", timing=_boundary_timing),
            )
            if refused_prompt is not None:
                return refusal_body(refused_prompt)

            # REPLAY SEAL — placement is load-bearing. AFTER the work and AFTER the
            # boundary emit, so on replay both ctx.run steps are memoized and the only
            # thing that re-executes is the handler's own re-entry through
            # boundary_parent — which is exactly the defect under test. The enclosing
            # `except Exception` at the end of this handler RE-RAISES (`raise e`), so
            # Restate still sees the failure and retries; it is not swallowed.
            global _seal_failures_used
            if _seal_failures_used < _SEAL_FAIL_AFTER_WORK:
                _seal_failures_used += 1
                raise RuntimeError(
                    f"A_SEAL: deliberate post-work failure #{_seal_failures_used} to "
                    f"manufacture a Restate replay (A_SEAL_FAIL_AFTER_WORK="
                    f"{_SEAL_FAIL_AFTER_WORK}). The agent work and the boundary emit "
                    f"above ALREADY RAN — the replay re-enters the boundary only."
                )

        summary_text = str(raw_agent_response)
        structured_data_str = None
        # ADR-0017: the agent is instructed to echo the verb's declared
        # output_uri in final_answer(). If the agent obeyed, use what it
        # echoed (cheap drift detection — the audit table can compare
        # echoed vs declared). If it didn't, fall back to the declared
        # URI so the downstream presentation lookup still fires.
        echoed_output_uri = None

        if isinstance(raw_agent_response, dict):
            summary_text = raw_agent_response.get("summary_text", str(raw_agent_response))
            structured_data = raw_agent_response.get("structured_data")
            if structured_data is not None:
                structured_data_str = json.dumps(structured_data)
            echoed_output_uri = raw_agent_response.get("output_uri")

        output_uri = echoed_output_uri or verb_block["output_uri"]

        async def save_memory() -> str:
            if not user_id:
                return "no-user-id"

            # Bridge to a worker thread — m.add() is sync gRPC and must
            # not block the asyncio loop.
            #
            # ADR-0016 (r2) Tier 0(b): infer=False disables the Mem0
            # extractor LLM. Without it, mem0 v2.0.1's default
            # ADDITIVE_EXTRACTION_PROMPT mines the assistant message
            # (which is summary_text — the agent's own voice, an
            # inference) and reframes it as a fact attributed to the
            # user. That is the Q9 catalog-PII poisoning mechanism.
            # Setting infer=False stores the raw transcript only and
            # makes m.search a similarity lookup over user queries,
            # not over agent-derived claims about the world.
            #
            # Trailing-step semantics: the agent's answer was already
            # generated above. Persistence to long-term memory is a
            # trailing concern; a failure here MUST NOT propagate up to
            # restate as a step error, because restate would retry then
            # eventually mark the whole invocation failed — and the
            # gateway would surface "Timeout or failed to fetch UI
            # payload" to a user who in fact had a correct answer ready.
            # Catch broadly, log with the trace for diagnostics, return
            # a string that distinguishes the skipped case in restate's
            # journal. Real failures observed at work-cluster 2026-06-19
            # (vLLM tokenizer mismatch — Token id out of vocabulary)
            # were poisoning the user-facing path despite the agent
            # answering correctly; this guard breaks that chain. The
            # vLLM bug still needs its own fix to RESTORE persistence,
            # but never at the cost of the user's answer.
            try:
                await asyncio.to_thread(
                    m.add,
                    messages=[
                        {"role": "user", "content": task.task_description},
                        {"role": "assistant", "content": summary_text}
                    ],
                    user_id=user_id,
                    agent_id="engine_a_restate_analyst",
                    infer=False,
                )
            except Exception as e:
                logger.warning(
                    "save-memory mem0.add failed for user_id=%s "
                    "(non-fatal, answer already generated): %s",
                    user_id,
                    e,
                    exc_info=True,
                )
                return "skipped-error"
            return "saved"

        await ctx.run("save-memory", save_memory)

        agent_result = {
            "status": AgentStatus.SUCCESS.value,
            "summary": summary_text,
            "structured_data": structured_data_str,
            "extracted_metrics": {
                "ontology_confidence": conf,
            },
            "execution_trace": execution_trace,
        }

        response = AgentResponse(**agent_result)
        # ADR-0017 transition: output_uri rides as a top-level extra
        # field alongside the BAML-typed payload. When AgentResponse's
        # BAML source grows the field, this extra-key path becomes
        # schema-validated automatically without consumer-side change.
        result_dict = response.model_dump()
        result_dict["output_uri"] = output_uri
        result_dict["routed_verb_iri"] = routed_verb_iri
        # Phase 3 source attribution (Engine A): attach the accumulated
        # URN-attributed sources at the top of the response. The
        # supervisor's _log_subtask_sources_asset reads
        # `engine_response["sources"]` (top-level key); the gateway
        # then projects into the typed `sources` SSE event and the
        # cortex-ui SourcesTrail renders the citation list. Same field-
        # name contract Engines W and E shipped in commit 20ed5f9.
        logger.info(
            "[Phase 3 Engine A] sources_collected count=%d uris=%s",
            len(sources_collected),
            [s.get("uri") for s in sources_collected[:5]],
        )
        result_dict["sources"] = sources_collected
        result_dict["refused_reads"] = refused_reads
        result_dict["tools_called"] = tools_called
        return result_dict
    except Exception as e:
        print(f"[restate-analyst] Fatal error during agent execution: {e}")
        raise e
    # Note: We do NOT close the global client here


# ---------------------------------------------------------------------------
# Restate Workflow — BPMNWorkflowRunner
# ---------------------------------------------------------------------------
try:
    from spo_step_executor import workflow_options  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.restate_analyst.spo_step_executor import workflow_options

bpmn_workflow = Workflow("BPMNWorkflowRunner", **workflow_options(AGENT_HTTP_TIMEOUT))


def _execute_service_task(task: dict) -> dict:
    """Execute a BPMN ServiceTask by POSTing to the agent endpoint.

    This function runs inside ``ctx.run()`` for durable execution — if the
    pod crashes mid-flight, Restate replays and skips this step if it
    already completed.

    SUSPEND-VS-FAIL RULING (Situation C — the DoS-safe default): a mid-workflow
    ACCESS DENIAL (401/403) is a FAILURE, not a transient error. It MUST raise a
    Restate TerminalError so the workflow FAILS and RELEASES its durable state —
    never a retryable error that Restate would RETRY FOREVER and PARK (holding the
    durable execution open = the exact DoS surface: an actor who can trigger
    workflows that hit denials could accumulate parked state). A denial is NOT the
    designed-await that legitimately suspends (that's the UserTask branch); it's a
    failure, and failures release state. Transient errors (5xx / network) stay
    RETRYABLE via raise_for_status — those SHOULD retry. A timeout is not one of
    them: see `post_engine_run`.
    """
    agent_endpoint = task["agent_endpoint"]
    payload = {
        "task_description": task.get("name", task["id"]),
        "task_id": task["id"],
        "task_type": "service_task",
    }
    headers = {}
    if task.get("user_jwt"):
        payload["user_jwt"] = task["user_jwt"]           # body form (engine ContextVar auth)
        headers["Authorization"] = f"Bearer {task['user_jwt']}"  # header form (cortex-bff get_current_user)
    # General body-passthrough: a ServiceTask may specify (or override) the exact
    # request body its endpoint needs — a real capability (endpoints differ in the
    # shape they expect), not a test hook. When the body drives a Topaz-gated
    # endpoint as an unentitled identity, the endpoint's OWN gate returns the real
    # 401/403 that the denial handling above turns into a terminal fail-and-release.
    if isinstance(task.get("service_payload"), dict):
        payload.update(task["service_payload"])
    # An engine run ends before this wait does (utils/restate_run_limit.py).
    headers["X-Run-Deadline-S"] = str(AGENT_HTTP_TIMEOUT)
    try:
        from spo_step_executor import StepFailAndRelease, post_engine_run  # type: ignore[no-redef]  # noqa: PLC0415
    except ImportError:  # pragma: no cover — import path differs by runtime
        from agent_fleet.restate_analyst.spo_step_executor import StepFailAndRelease, post_engine_run  # noqa: PLC0415
    try:
        resp = post_engine_run(agent_endpoint, payload=payload, headers=headers,
                               timeout=AGENT_HTTP_TIMEOUT, what=f"service task {task['id']!r}")
    except StepFailAndRelease as exc:
        raise restate.TerminalError(str(exc), status_code=exc.status_code) from exc
    if resp.status_code in (401, 403):
        # TERMINAL — fail-and-release, do NOT retry-and-park. Situation C.
        raise restate.TerminalError(
            f"access denied ({resp.status_code}) on service task "
            f"{task['id']!r} -> {agent_endpoint}; failing workflow (state released)",
            status_code=403,
        )
    resp.raise_for_status()  # other 5xx / network stay RETRYABLE (transient, should retry)
    return resp.json()


CORTEX_BFF_URL = os.getenv("CORTEX_BFF_URL", "http://iagent-cortex-bff:8090")


def _check_can_act(audience: str, caller_authz_id: str) -> bool:
    """Topaz ``can_act`` for a caller on a task audience — the SINGLE DECIDER, reached
    through the same lazy dual-path import the rest of this module uses (the runtime
    import root differs between the Restate service and the test harness).

    Deny-by-default at every layer: an ImportError here means the decider is
    unreachable, which is a refusal — never an allow. A gate that opens when its
    authority is missing is the broken-closed inversion this repo has paid for before.
    """
    try:
        from spo_step_executor import check_can_act  # type: ignore[no-redef]  # noqa: PLC0415
    except ImportError:  # pragma: no cover — import path differs by runtime
        try:
            from agent_fleet.restate_analyst.spo_step_executor import check_can_act  # noqa: PLC0415
        except ImportError:
            logger.error("can_act decider unimportable — refusing (fail-closed)")
            return False
    try:
        return check_can_act(audience, caller_authz_id)
    except httpx.HTTPError as exc:  # unreachable, a non-2xx or a malformed answer: the outage class, never a "no"
        raise restate.TerminalError(
            "the authorizer could not be asked, or its answer could not be read", status_code=503) from exc


def _audience_key(promise_name: str) -> str:
    """ONE HOME: `spo_step_executor.audience_key`. Delegated, not re-implemented — the
    writer here and the two readers (this module's `approve`, grouped review's
    `submit_decision`) must compute the identical key, and a reader computing a wrong
    key would see `None` and fail closed, which is indistinguishable from "no audience
    journalled". A copy would fail silently in exactly the direction nobody checks."""
    try:
        from spo_step_executor import audience_key  # type: ignore[no-redef]  # noqa: PLC0415
    except ImportError:  # pragma: no cover — import path differs by runtime
        from agent_fleet.restate_analyst.spo_step_executor import audience_key  # noqa: PLC0415
    return audience_key(promise_name)


def _excluded_key(promise_name: str) -> str:
    """Where a step's declared `excludes` are journalled for the gate, beside its audience."""
    return f"excluded_{promise_name}"


def _register_human_task(workflow_id: str, task: dict, kind: str = "workflow_ack",
                         case_id: Optional[str] = None) -> dict:
    """Register a visible HumanTask for a UserTask's approval audience — the
    Situation-B designed-await made observable. cortex-bff resolves the audience's
    authorized actors from Topaz and materializes one queue row per actor; the
    workflow then suspends on the promise until one of them acts. Runs inside
    ctx.run() (durable, replay-safe). The task def MUST declare `audience`
    (e.g. 'promotion:DATA_ENGINEERING'). Payload is CLEARANCE-SAFE (reference +
    summary, never compartmented content).

    `kind` IS AN ARGUMENT, NEVER A FIELD OF `task`. The row's kind is what `/act` keys its
    decision vocabulary and its reason requirement on (`human_tasks.validate_decision`), so the
    kind decides which gate a decision must pass. A task dict is built from a definition and a
    caller's trigger, so a kind read out of it would let the caller choose the gate. Only a
    workflow that owns the process passes a kind (SafetyAcceptance passes the kind its
    review_request names); every other register stays `workflow_ack`. Until 2026-10-01 this was
    hard-coded, so HAZ-1003's acceptance registered as `workflow_ack` and its approval passed
    with no reason, through the gate that requires one for `risk_acceptance_medium`."""
    task_id = task["id"]
    audience = task.get("audience")
    if not audience:
        # CONFIG error, not transient — a UserTask with no audience can never be
        # approved (nobody is authorized). Fail TERMINALLY (release state), never
        # retry-and-park. Same DoS-safe discipline as an access denial.
        raise restate.TerminalError(
            f"user_task {task_id!r} has no `audience` — cannot register a HumanTask",
            status_code=400,
        )
    body = {
        "kind": kind,
        "task_id": task_id,
        "workflow_id": workflow_id,
        "audience": audience,
        "title": task.get("title") or task.get("name") or "Approve step",
        "summary": task.get("summary") or f"Approve workflow step {task_id}",
        "requested_by": task.get("requested_by", ""),
        "subject_ref": task.get("subject_ref"),
        # NEW — the owning service and the promise this step awaits, carried so cortex-bff's
        # `/act` can resume the RIGHT workflow by the RIGHT name instead of hardcoding
        # BPMNWorkflowRunner's `approve`. `.get` because the inline (non-definition-driven)
        # `user_task` loop below never sets either — both are honest-absent there, and the
        # register route and `/act` fall back to the legacy BPMNWorkflowRunner behaviour.
        "workflow_service": task.get("workflow_service"),
        "promise_name": task.get("promise_name"),
    }
    # Only when declared: every other register's body is unchanged.
    if task.get("excludes"):
        body["excludes"] = list(task["excludes"])
    # The options the approver chooses from (`chooses_from`), resolved at registration so the
    # case panel can read them off the task row. Only when the step declared them.
    if task.get("payload") is not None:
        body["payload"] = task["payload"]
    # The case the task belongs to (architect ruling 2026-10-17): a holder may read it. Only when
    # the caller is a case run; a standalone run's body is unchanged.
    if case_id:
        body["case_id"] = case_id
    # MINT AT USE -- the 2026-08-04 ruling `dispatch_driver._mint_dispatch_task` already follows,
    # applied to the register it named as its sibling. This used to send the trigger's stored
    # `user_jwt`, which failed two ways: a definition that suspends for human latency outlives
    # the token (600s), and a trigger that never carried one sent NO header at all.
    # SafetyAcceptance is the second case BY CONSTRUCTION -- `acceptance_trigger` is flat
    # scalars with no token -- so every risk acceptance died 401 -> fail-and-release, measured on
    # HAZ-1003 at rev 161 (2026-09-30). The token authorizes the EFFECT; `requested_by` in the
    # body records WHO asked. A ServiceTokenError propagates RETRYABLE: a Keycloak blip is
    # infra, not a denial.
    headers = {"Authorization": f"Bearer {mint_service_token()}"}
    resp = requests.post(
        f"{CORTEX_BFF_URL}/internal/human_tasks/register",
        json=body, headers=headers, timeout=AGENT_HTTP_TIMEOUT,
    )
    if resp.status_code in (401, 403):
        # SUSPEND-VS-FAIL (Situation C), same discipline as _execute_service_task: a
        # persistent auth DENIAL on the register is a FAILURE, not a transient error.
        # A 401 (the initiator's token rejected) or 403 won't heal on retry — a bare
        # raise_for_status here would make ctx.run RETRY FOREVER and PARK the durable
        # execution (the exact DoS surface a denial must release, not hold). 5xx /
        # network stay RETRYABLE below (cortex-bff momentarily down SHOULD retry).
        raise restate.TerminalError(
            f"access denied ({resp.status_code}) registering HumanTask {task_id!r} "
            f"(audience {audience!r}) -> {CORTEX_BFF_URL}; failing workflow (state released)",
            status_code=403,
        )
    # ANY OTHER 4xx IS TERMINAL TOO, through the sibling register's own classifier so the two
    # registers cannot drift (imported with dispatch_item at the bottom of this module).
    # Measured on HAZ-1003 (2026-10-01): a 422 `no_entitled_recipients` fell through to
    # raise_for_status, was retried, and Restate PAUSED the invocation, which then needed a
    # human resume. The register refusing an audience nobody holds does not heal on
    # retry. 429 stays retryable inside the classifier.
    _fail_terminal_on_4xx(
        resp, f"cortex-bff register of HumanTask {task_id!r} (audience {audience!r})")
    resp.raise_for_status()  # 5xx / 429 / network stay RETRYABLE (transient, should retry)
    return resp.json()


def _expire_human_task(workflow_id: str, task: dict) -> Optional[dict]:
    """Retire the queue row(s) `_register_human_task` materialized for `task`, after its await
    TIMED OUT -- otherwise the row stays `pending` for ever and REST and the feed both offer a task
    nobody can act on. Runs inside ctx.run(). The ids are the ones the register used
    (`task["id"]`, `workflow_id`). Mint-at-use bearer, like the register.

    HYGIENE, NOT A GATE: a 401/403 is logged and swallowed (the terminal stays `timed_out`; a
    denied hygiene write must not park or fail the workflow). 5xx / network stay RETRYABLE."""
    task_id = task["id"]
    headers = {"Authorization": f"Bearer {mint_service_token()}"}
    resp = requests.post(
        f"{CORTEX_BFF_URL}/internal/human_tasks/expire",
        json={"task_id": task_id, "workflow_id": workflow_id},
        headers=headers, timeout=AGENT_HTTP_TIMEOUT,
    )
    if resp.status_code in (401, 403):
        logger.warning(
            "expire of timed-out HumanTask %r (workflow %r) denied (%s); the row stays pending, "
            "the terminal stays timed_out", task_id, workflow_id, resp.status_code)
        return None
    resp.raise_for_status()  # 5xx / network stay RETRYABLE
    return resp.json()


# The placeholder grammar is shared with the interview, which must refuse an id this file could
# not bind. What each pattern accepts, and why, is written beside them.
try:  # pragma: no cover - import path differs by runtime
    from workflow_placeholders import NULL_SAFE_RE as _NULL_SAFE_RE  # type: ignore[no-redef]
    from workflow_placeholders import PLACEHOLDER_RE as _PLACEHOLDER_RE
except ImportError:  # pragma: no cover
    from agent_fleet.restate_analyst.workflow_placeholders import NULL_SAFE_RE as _NULL_SAFE_RE
    from agent_fleet.restate_analyst.workflow_placeholders import PLACEHOLDER_RE as _PLACEHOLDER_RE

_SCALAR = (str, int, float, bool)


def _resolve_path(context: dict, path: str, *, null_safe: bool = False) -> "tuple[bool, object]":
    """``(found, value)`` for a dotted path through nested mappings AND lists. FOUND IS SEPARATE
    FROM VALUE: a field that is present and None (``picture.nearest_spare`` when no site has
    stock) is a fact, and a field that is absent is a producer that did not say.

    A segment that is ALL DIGITS indexes a LIST at that position; an out-of-range index, or a
    numeric segment where the node is not a list, is ABSENT -- refused exactly like any other
    absent path, never treated as a literal dict key. A numeric segment where the node IS a dict
    stays an ordinary key lookup (only present when that literal string is a key there); a list
    is the only shape a numeric segment reads positionally.

    With ``null_safe``, a segment spelled ``name?`` that is present and None ends the walk as
    ``(True, None)``. Without it, ``name?`` is just a field no producer writes."""
    node: object = context
    for seg in path.split("."):
        safe = null_safe and seg.endswith("?")
        seg = seg[:-1] if safe else seg
        if isinstance(node, list):
            if not seg.isdigit():
                return False, None
            idx = int(seg)
            if idx >= len(node):
                return False, None
            node = node[idx]
        elif isinstance(node, dict) and seg in node:
            node = node[seg]
        else:
            return False, None
        if safe and node is None:
            return True, None
    return True, node


def _render(template: object, context: dict, *, where: str) -> object:
    """Render a declared template against the run's context. STRICT, and the strictness is the
    point: a proposal rendered with a blank where its spares record should be is a different
    proposal that reads as the same one.

    A string that is EXACTLY one ``{path}`` yields the RAW value -- a list stays a list, a mapping
    a mapping, a present None stays None. Any other string interpolates, and every placeholder in
    it must resolve to a non-None scalar. Mapping KEYS are never rendered."""
    if isinstance(template, str):
        whole = _NULL_SAFE_RE.fullmatch(template)
        if whole:
            found, value = _resolve_path(context, whole.group(1), null_safe=True)
            if not found:
                raise restate.TerminalError(
                    f"{where}: {template!r} resolves to nothing in the run's context "
                    f"(have: {sorted(context)}) -- refusing to render a blank", status_code=400)
            return copy.deepcopy(value)
        stray = sorted({m.group(1) for m in _NULL_SAFE_RE.finditer(template) if "?" in m.group(1)})
        if stray:
            raise restate.TerminalError(
                f"{where}: {stray} in {template!r} -- a null-safe step `?.` is allowed only in a "
                "whole placeholder, whose None is a value; interpolated, it would be a blank",
                status_code=400)
        bad: list[str] = []

        def _sub(m: "re.Match[str]") -> str:
            found, value = _resolve_path(context, m.group(1))
            if not found or value is None or not isinstance(value, _SCALAR):
                bad.append(m.group(1))
                return m.group(0)
            return str(value)

        out = _PLACEHOLDER_RE.sub(_sub, template)
        if bad:
            raise restate.TerminalError(
                f"{where}: {sorted(set(bad))} in {template!r} resolve to nothing or to a non-scalar "
                "-- an interpolated string takes scalars only", status_code=400)
        return out
    if isinstance(template, dict):
        return {k: _render(v, context, where=f"{where}.{k}") for k, v in template.items()}
    if isinstance(template, list):
        return [_render(v, context, where=f"{where}[{i}]") for i, v in enumerate(template)]
    return copy.deepcopy(template)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _signal_reason_key(signal: str) -> str:
    """Where a signal_await journals the statuses that must carry a reason, beside `accepts`."""
    return f"signal_reason_required_{signal}"


def _signal_accepts_key(signal: str) -> str:
    """Where a signal_await journals the statuses its resolver may deliver."""
    return f"signal_accepts:{signal}"


async def _race_deadline(ctx, promise, deadline_seconds: Optional[int]) -> "tuple[bool, object]":
    """``(expired, value)``. ONE HOME for the durable deadline race -- see human_await below."""
    if deadline_seconds:
        timer = ctx.sleep(timedelta(seconds=deadline_seconds))
        winner = await restate.select(approved=promise.value(), expired=timer)
        if winner[0] == "expired":
            return True, None
        return False, winner[1]
    return False, await promise.value()


def _cr_flatten(request: Any) -> dict:
    """The case's flattened trigger facts -- the base `chain` reads at the end of the definition."""
    try:
        import case_routing as _cr  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        from agent_fleet.restate_analyst import case_routing as _cr
    return _cr.flatten(request) if isinstance(request, dict) else {}


def _kind_accepts(kind: Optional[str]) -> Optional[tuple]:
    """The verbs a task kind accepts, from the SDK's declarations (seed, then every overlay's
    ``task_kinds/``), or None when the kind is not loadable here. None means "could not tell", never
    "accepts nothing": the renderer then trusts the step's own ``approves``."""
    if not kind:
        return None
    try:
        from iagent_mesh.task_kinds import compose  # noqa: PLC0415
        seed = Path(__file__).resolve().parents[2] / "policy" / "task_kinds"
        raw = (os.getenv("TASK_KIND_OVERLAY_DIRS") or "").strip()
        overlays = ([p for p in (x.strip() for x in raw.split(os.pathsep)) if p] if raw
                    else sorted(str(d) for d in (seed.parent / "overlays").glob("*/task_kinds")))
        for k in compose(seed, overlays):
            if str(getattr(k, "kind", "")) == kind:
                return tuple(getattr(k, "accepts", None) or ())
    except Exception:  # noqa: BLE001 -- unreadable declarations are "unknown", not "empty"
        return None
    return None


def _choice_consequence_text(definition_id: str, step, facts: Optional[dict],
                             labels: Optional[dict] = None) -> Optional[str]:
    """What each approving choice leads to, DERIVED from the chaining table (never restated).

    The routing rule (e.g. the supervisor rule) has one home, the table; a constant on the card
    claiming "choosing one approves it" contradicts a table that routes a verb to a second approval.
    A verb the table does not route is a declaration defect and is refused, not hidden.

    ``labels`` (verb -> label) names a verb as its button reads; a verb with no label is spelled
    as its id. Pure: a lookup, nothing journalled."""
    try:
        import case_routing as _cr  # type: ignore[no-redef]
        from workflow_definition import get_workflow_definition  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover -- import path differs by runtime
        from agent_fleet.restate_analyst import case_routing as _cr
        from agent_fleet.restate_analyst.workflow_definition import get_workflow_definition

    verbs = list(step.approves or [])
    accepts = _kind_accepts(getattr(step, "task_kind", None))
    if accepts is not None:
        verbs = [v for v in verbs if v in accepts]
    if not verbs:
        return None
    rows = _cr.verb_consequences(definition_id, verbs, facts or {})
    if not rows:
        return None
    unrouted = [r["verb"] for r in rows if not r["then"]]
    if unrouted:
        raise restate.TerminalError(
            f"step {step.id}: approved verb(s) {unrouted} are routed by no row of the chaining table "
            f"after {definition_id!r}; a card cannot say what they lead to", status_code=422)

    def _v(verb: str) -> str:
        return (labels or {}).get(verb, verb)

    def _name(did: str) -> str:
        try:
            return get_workflow_definition(did).name
        except Exception:  # noqa: BLE001
            return did

    def _cond(when: dict) -> str:
        return " and ".join(f"{k} is {str(v).lower() if isinstance(v, bool) else v}"
                            for k, v in when.items()) or "otherwise"

    groups: dict = {}
    sentences: list = []
    for r in rows:
        if r["conditional"]:
            legs = ", ".join(f"to {_name(leg['then'])} when {_cond(leg['when'])}" for leg in r["then"])
            sentences.append((r["verb"], f"Choosing {_v(r['verb'])} leads {legs}."))
        else:
            groups.setdefault(r["then"][0], []).append(r["verb"])
    out = [f"Choosing {' or '.join(_v(v) for v in vs)} leads to {_name(t)}."
           for t, vs in groups.items()]
    out += [text for _, text in sentences]
    return " ".join(out)


def _compose_summary(bound: Optional[str], derived: Optional[str]) -> Optional[str]:
    """The bound step summary and the derived consequence text, either alone if the other is empty."""
    parts = [x for x in (bound, derived) if x]
    return " ".join(parts) if parts else bound


def _bind_placeholders(
    value: Optional[str], bindings: dict, *, where: str, strict: bool = False,
    context: Optional[dict] = None,
) -> Optional[str]:
    """Bind ``{placeholder}`` occurrences in a declared string from the TRIGGER.

    A definition is generic over its subject — ``disposition_review:{compartment}``
    is one declaration serving every compartment, bound per invocation.

    ``strict`` is reserved for fields where an unbound placeholder is
    UNACTIONABLE rather than merely ugly. The audience is the case: a
    ``human_await`` registered against the literal ``disposition_review:{compartment}``
    matches no Topaz relation, so NOBODY can act on it and the workflow suspends
    forever with no error — the same silent failure class as a promise-name
    mismatch, one field over. That fails LOUDLY at bind time instead.

    Display/reference fields (title, summary, subject_ref) stay NON-strict, and
    that is a deliberate scope limit, not an oversight. ``promote_answer_artifact``
    declares ``{artifact_label}`` / ``{artifact_urn}``; it is DARK-LAUNCHED and
    live, and this branch re-executes on every replay BEFORE reaching the journaled
    register. Failing an incompletely-triggered instance here would terminate
    in-flight workflows on a path the grouped-review drain does not cover — the
    exact hazard class this build exists to close. Pass-through preserves today's
    behaviour byte-for-byte.
    KNOWN, PRE-EXISTING, NOT FIXED HERE: an unsupplied display placeholder renders
    literally on the reviewer's card (``Approve promotion of {artifact_label}``).
    Real triggers supply it; an incomplete one is cosmetically wrong, not unsafe.
    """
    if value is None:
        return None
    missing: list[str] = []

    def _sub(m: "re.Match[str]") -> str:
        key = m.group(1)
        if "." in key:
            found, v = _resolve_path(context or {}, key)
            if not found or v in (None, "") or not isinstance(v, _SCALAR):
                missing.append(key)
                return m.group(0)
            return str(v)
        if key not in bindings or bindings[key] in (None, ""):
            missing.append(key)
            return m.group(0)
        return str(bindings[key])

    bound = _PLACEHOLDER_RE.sub(_sub, value)
    if missing and strict:
        raise restate.TerminalError(
            f"{where}: unbound placeholder(s) {sorted(set(missing))} in {value!r} — "
            "the trigger must supply them (an unbound audience is unactionable)",
            status_code=400,
        )
    return bound


async def _run_grouped_human_await(
    ctx: WorkflowContext, workflow_id: str, step, promise_name: str,
    request: dict, bindings: dict, user_jwt: str, definition_id: Optional[str] = None,
) -> dict:
    """``completion.mode == "grouped"`` — one approval settles a SERVER-AUTHORED
    batch of N items. The sealed ``GroupedReview`` mechanics, lifted into the
    executor as the step kind's owned behaviour (M3.2 build 1) rather than
    living in a hand-coded class.

    Order is load-bearing and matches the sealed class VERBATIM:
      1. persist the server-authored batch FIRST — ``submit_decision`` validates
         against THIS, never client-supplied items;
      2. register the grouped HumanTask durably BEFORE suspending, so the
         audience can SEE it (register-then-suspend, never the reverse);
      3. suspend on ``promise_name`` — the name the SHARED ``submit_decision``
         handler resolves. A refusal never resolves it, so a policy-refused
         submission leaves the review suspended (refusal-stays-suspended);
      4. mark ``decision_consumed`` on wake, so a racing second submission is
         refused with the truth (an honest 409) instead of re-validated into a
         hollow ``accepted: true`` while nothing further happens;
      5. re-derive resolutions server-side and fan out N per-item dispatches.

    State keys are the SAME ones the shared handlers read, because delegation
    keeps ``submit_decision``/``get_batch`` unchanged — they must find the state
    where they already look.
    """
    try:  # same lazy-import dance as _run_definition
        from grouped_review_workflow import (  # type: ignore[no-redef]
            _reviewbatch_from_state, evaluate_submission,
        )
        from dispatch_driver import _mint_dispatch_task, fan_out_dispatch  # type: ignore[no-redef]
    except ImportError:
        from agent_fleet.restate_analyst.grouped_review_workflow import (
            _reviewbatch_from_state, evaluate_submission,
        )
        from agent_fleet.restate_analyst.dispatch_driver import (
            _mint_dispatch_task, fan_out_dispatch,
        )

    approver = request["approver"]
    notice_fingerprint = request["notice_fingerprint"]
    notice_id = request.get("notice_id", "")
    doc_type = request.get("doc_type", "PCN")
    batch_items = request["batch_items"]
    audience = _bind_placeholders(
        step.audience, bindings, where=f"step {step.id} audience", strict=True)

    # 1. Persist the server-authored batch (submit_decision validates against THIS).
    ctx.set("batch_items", batch_items)
    ctx.set("approver", approver)
    ctx.set("notice_fingerprint", notice_fingerprint)
    ctx.set("ingest_id", request.get("ingest_id") or "")
    ctx.set("notice_id", notice_id)
    ctx.set("doc_type", doc_type)
    ctx.set("pipeline_version", request.get("pipeline_version") or "")
    ctx.set("extraction_warnings", list(request.get("extraction_warnings") or []))
    # REPLAY-SAFE: a review suspended before this key existed has no journaled write for it, and
    # Restate replays the pre-await commands in order. Its journaled input lacks the key, so the
    # write is skipped for it; the reader treats the absent state as "" (grouped_review_workflow.py).
    if "artifact_uri" in request:
        ctx.set("artifact_uri", str(request.get("artifact_uri") or ""))
    # AUTHORITY GATE INPUT — the audience that may settle this review, journalled at the
    # site that derived it from the definition. `submit_decision` reads it back to ask
    # Topaz `can_act`; see `_audience_key` for why it cannot come from the submission.
    ctx.set(_audience_key(promise_name), audience)

    # 2. ONE grouped HumanTask for the whole batch — identity DERIVED from the
    #    workflow key (one identity, one derivation, N consumers).
    grouped_task = {
        "task_key": f"grouped:{ctx.key()}",
        "workflow_id": ctx.key(),
        "audience": audience,
        "kind": "grouped_review",
        "disposition": "grouped_review",
        "title": _bind_placeholders(step.title, bindings, where=f"step {step.id} title")
        or f"Review {len(batch_items)} affected part(s) — notice {notice_id or notice_fingerprint}",
        "summary": _compose_summary(
            _bind_placeholders(step.summary, bindings, where=f"step {step.id} summary"),
            _choice_consequence_text(definition_id, step, _cr_flatten(request)) if definition_id else None)
        or f"{len(batch_items)} affected part(s) need a disposition review",
        "mpn": "",
        "notice_fingerprint": notice_fingerprint,
        "requested_by": step.requested_by or approver,
        # The step's declared claiming policy travels to the UI as process content.
        "claiming": step.completion.claiming,
    }
    # Mints its own service-identity token at use (2026-08-04) — the stored user_jwt is no longer
    # threaded into task registration. Fresh here too, not only at dispatch: the same helper serves
    # both call sites, so the staleness class is closed rather than the one instance that bit.
    await ctx.run("register_grouped_task", lambda: _mint_dispatch_task(grouped_task))

    # 3. Suspend on the DECLARED promise name — the one submit_decision resolves.
    raw_decision = await ctx.promise(promise_name, type_hint=dict).value()
    # 4. Settled — a second submission gets the truth, not a hollow accept.
    ctx.set("decision_consumed", True)

    # 5. Re-derive server-side; authority never moves to the client.
    batch = _reviewbatch_from_state(approver, batch_items)
    submission = evaluate_submission(batch, raw_decision, notice_fingerprint=notice_fingerprint)
    if not submission.accepted:
        # submit_decision only ever resolves ACCEPTED decisions, so reaching here is a
        # broken invariant, not a user refusal — fail terminally (release), don't park.
        raise restate.TerminalError(
            f"grouped decision failed validation after wake: {submission.reason}", status_code=400,
        )

    acted_by_h = (raw_decision or {}).get("acted_by") or approver
    if submission.rejected:
        # NARROW REJECT (steward-correction ruling 2026-10-10): closes the review and WRITES NOTHING --
        # no fan_out_dispatch, so no write_item_state and no promotion. The decision record keeps the
        # code, the comment and the actor.
        return {
            "step_id": step.id, "kind": "human_await", "completion": "grouped",
            "status": "REJECTED", "dispatch_enqueued": 0, "count": 0, "dispatched_keys": [],
            "decision_record": {
                "verdict": "rejected", "reason_code": submission.reason_code,
                "comment": (raw_decision or {}).get("comment") or "", "acted_by": acted_by_h,
                "notice_fingerprint": notice_fingerprint,
            },
        }
    resolutions = list(submission.resolutions)
    edits = submission.edits
    if edits is not None and not edits.is_empty():
        # An ADDED row has no subject yet: resolve it in a JOURNALED step so a replay reuses the
        # answer. Unresolved -> subject stays None -> no graph write (the existing re-link path).
        try:
            from review_composer import resolve_subject_via_engine_o  # type: ignore[no-redef]
            from steward_correction import defect_task  # type: ignore[no-redef]
        except ImportError:
            from agent_fleet.restate_analyst.review_composer import resolve_subject_via_engine_o
            from agent_fleet.restate_analyst.steward_correction import defect_task
        from dataclasses import replace as _dc_replace
        added_lc = {str(r["mpn"]).strip().lower() for r in edits.added}
        for i, res in enumerate(resolutions):
            if res.subject is None and res.mpn.strip().lower() in added_lc:
                subj = await ctx.run(f"resolve_added_{i}", lambda m=res.mpn: resolve_subject_via_engine_o(m))
                resolutions[i] = _dc_replace(res, subject=subj)
        compartment_h = request.get("compartment") or ""
        if not compartment_h:
            raise restate.TerminalError(
                "an extraction_defect cannot be routed: no compartment on this review", status_code=500)
        # ONE extraction_defect per accepted decision, idempotent on (notice, decision id): the task
        # key is derived from both, so a replay registers the same task, never a second.
        defect = defect_task(
            notice=notice_fingerprint, decision_id=ctx.key(),
            pipeline_version=request.get("pipeline_version"), edits=edits,
            audience=f"dispatch_failure:{compartment_h}", requested_by=approver, acted_by=acted_by_h)
        await ctx.run("file_extraction_defect", lambda: _mint_dispatch_task(defect))

    keys = fan_out_dispatch(
        ctx, resolutions,
        notice_fingerprint=notice_fingerprint, notice_id=notice_id,
        # PROVENANCE-OF-INITIATION — who STARTED this review. In the canonical sensor-driven flow
        # that is `svc:review-starter`, and that is CORRECT for this field: it has always meant
        # "who requested the work", never "who decided". Left alone deliberately (2026-08-05) —
        # three surfaces read it, so changing its meaning would be a rename on a live identity
        # surface, i.e. expand/contract. The decision's actor gets its OWN field below instead.
        requested_by=approver,
        # PROVENANCE-OF-DECISION — the human `/act` authenticated and `check_can_act` authorized.
        # New field, added rather than repurposing one: readers were inferring "who decided" from
        # "who requested" because nothing carried the decider, and a row that named a SERVICE as
        # the approver is the lie that produced. Additive, so no consumer coordinates a change.
        #
        # Falls back to `approver` ONLY for a submission minted before this field existed (a
        # replay of an in-flight review). Not an optimistic default: on the live path the value is
        # always present, and a review resolved under the old shape genuinely has no better answer.
        acted_by=(raw_decision or {}).get("acted_by") or approver,
        # Routing DATA for the effect-failure path: if a dispatch dies terminally after this
        # approval, `dispatch_failure:<compartment>` is the audience that owns it. Supplied here
        # because the workflow is the last place that legitimately knows the compartment.
        compartment=request.get("compartment") or "",
    )
    # STATUS ASSERTS WHAT ITS AUTHOR WITNESSED (2026-08-05). This used to say `DISPATCHED`, which
    # is a claim about DELIVERY — and `ctx.object_send` is fire-and-forget, so this workflow cannot
    # possibly know it. Notice A returned `{"status": "DISPATCHED", "count": 2}` for two dispatches
    # that both failed 160ms later; the field was not merely optimistic, it was the surface that
    # made "approved with no effects" look normal.
    #
    # `RESOLVED` + `dispatch_enqueued` says exactly what happened and no more: the review is
    # settled and N dispatches were ENQUEUED. Whether they LANDED is a different fact, owned by the
    # per-item objects and — when one dies after approval — by the `dispatch_failure:<compartment>`
    # triage row. A stronger claim here would require awaiting outcomes, which is a design change
    # nobody has ordered.
    return {
        "step_id": step.id, "kind": "human_await", "completion": "grouped",
        "status": "RESOLVED", "dispatch_enqueued": len(keys),
        "count": len(keys), "dispatched_keys": keys,
    }


def _run_subject(request: dict) -> str:
    # Ruling 2026-10-11: step 1 of the maintenance fault walk runs on_behalf_of the event's
    # `dropped_by` (via svc:openddil); svc:case-runner is never a verb grantee, so no default
    # of the runner's own is added. The dropper is the LAST fallback: a person-started run wins.
    dropped = request.get("dropped_by")
    dropper = dropped.get("authz_id") if isinstance(dropped, dict) else None
    dropper = dropper.strip() if isinstance(dropper, str) else ""
    return request.get("authz_id") or request.get("caller_email") or dropper or ""


async def _run_definition(
    ctx: WorkflowContext, workflow_id: str, definition: dict, request: dict,
    *, task_kind: str = "workflow_ack",
    workflow_service: str = "BPMNWorkflowRunner",
    from_registry: bool = False,
    outputs: Optional[dict] = None,
    approval_chain: Optional[list] = None,
    case: Optional[dict] = None,
    case_input: Optional[dict] = None,
) -> dict:
    """ADR-0029 Slice 1 — execute a git-asserted SPO-native WorkflowDefinition.

    ADDITIVE path alongside the sealed inline-task loop (which is UNTOUCHED; it
    retires only after this seals). Per step kind:

      * ``human_await``  — the SEALED HITL mechanics VERBATIM: register a durable
        HumanTask (so the authorized approver sees it) THEN suspend on
        ``approval_{id}``; the ``approve`` handler resolves the SAME promise, so
        the loop is byte-identical to the sealed ``user_task`` path.
      * ``spo_operation`` — PRE-RESOLVED. Verify the DECLARED verb against the
        caller's eligibility (stage-2, Engine O ``/find_compatible_verbs``), then
        dispatch. An ineligible verb -> fail-and-release BEFORE any engine call.
      * ``direct_call``  — Topaz ``can_invoke(caller, capability)`` BEFORE the POST.

    A denial (``StepFailAndRelease``) becomes a ``restate.TerminalError`` INSIDE the
    durable step -> the workflow FAILS and RELEASES its journal (Situation C — a
    denial is a failure, never a suspend/park). A transient 5xx stays retryable
    (the executor's ``raise_for_status`` propagates un-caught).
    """
    try:
        from workflow_definition import (  # type: ignore[no-redef]
            WorkflowDefinition, WorkflowDefinitionError, load_query_verbs, load_stub_verbs,
        )
        from spo_step_executor import (  # type: ignore[no-redef]
            StepFailAndRelease, dispatch_spo_step, execute_declared_query, execute_direct_call,
            verify_spo_step,
        )
    except ImportError:
        from agent_fleet.restate_analyst.workflow_definition import (
            WorkflowDefinition, WorkflowDefinitionError, load_query_verbs, load_stub_verbs,
        )
        from agent_fleet.restate_analyst.spo_step_executor import (
            StepFailAndRelease, dispatch_spo_step, execute_declared_query, execute_direct_call,
            verify_spo_step,
        )

    wf = WorkflowDefinition.model_validate(definition)  # validate the git-asserted def

    # ── WHAT ONLY THE REGISTRY MAY DECLARE ─────────────────────────────────────────────────────
    # BPMNWorkflowRunner runs a CALLER-SUPPLIED definition. Every step kind and field below either
    # writes the case's record (an approval-chain entry, an emitted release, a chosen option), opens
    # a gate a system resolves, or skips the stage-2 verifier (a stub verb). A caller who could
    # declare them would author its own approvals, so they are refused BEFORE the first step runs
    # rather than at the step -- a refusal after an earlier step's effect is a half-run.
    try:
        _has_spo = any(s.kind == "spo_operation" for s in wf.steps)
        stubs = load_stub_verbs() if _has_spo else {}
        queries = load_query_verbs() if _has_spo else {}
    except WorkflowDefinitionError as exc:
        raise restate.TerminalError(f"stub verb registry: {exc}", status_code=500) from exc
    if not from_registry:
        authored = [
            s.id for s in wf.steps
            if s.kind in ("render", "signal_await", "wait", "emit")
            or (s.kind == "human_await" and (s.approves or s.chooses_from or s.role))
            or (s.kind == "spo_operation" and (s.verb in stubs or s.verb in queries))
        ]
        if authored:
            raise restate.TerminalError(
                f"steps {authored} of {wf.id!r} declare what only a registry definition may: a "
                "case record, a system gate, or a stub verb. Refused on a caller-supplied "
                "definition.", status_code=400)

    # ── THE RUN'S CONTEXT, which every dotted placeholder and template resolves against ────────
    # `outputs` arrives from the case (earlier definitions' results) and leaves with this run's
    # added, keyed `outputs.<definition id>.<step id>`. A re-run of a definition REPLACES its own
    # prior outputs -- a second proposal supersedes the first. Copies, so a caller's dict is never
    # mutated under it. The approval chain is NOT an output: no template can write it.
    outputs = copy.deepcopy(outputs or {})
    outputs[wf.id] = {}
    chain: list = copy.deepcopy(approval_chain or [])
    version = hashlib.sha256(
        json.dumps(wf.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()[:16]
    context = {
        "trigger": request,
        "outputs": outputs,
        # `case_id` and `trigger` come from the case runner (absent on a standalone run, so a
        # template reading them refuses there). The chain and the instance id are this run's
        # and are set LAST: nothing the caller supplies can overwrite them.
        "case": {**(case or {}), "approval_chain": chain, "instance_id": workflow_id},
        "definition": {"id": wf.id, "version": version},
        # WHICH REVISION OF THE CASE'S INPUT this instance reads (`input.revision`, 1 = the
        # original event). Absent on a standalone run, so a template citing it refuses there.
        **({"input": copy.deepcopy(case_input)} if case_input else {}),
    }
    user_jwt = request.get("user_jwt", "")
    identity = {
        "authz_id": _run_subject(request),
        "entitled_domains": list(request.get("entitled_domains") or []),
        "persona": request.get("user_persona"),
        "user_jwt": user_jwt,
    }
    results: list[dict] = []

    # Trigger-time bindings for the definition's {placeholders}. The definition is
    # generic; the invocation supplies the subject. `n` is derived so a title can
    # say how many items are under review without the trigger restating it.
    bindings = {k: v for k, v in request.items() if isinstance(v, (str, int, float))}
    if isinstance(request.get("batch_items"), list):
        bindings["n"] = len(request["batch_items"])

    for step in wf.steps:
        if step.kind == "human_await":
            # The DURABLE promise name — declared content, ONE derivation
            # (workflow_definition.resolved_promise_name), never re-derived here.
            promise_name = step.resolved_promise_name()

            if step.completion.quorum == "n_of_m":
                # DECLARABLE but not implemented. Fail LOUDLY: silently settling an
                # n_of_m review on the first approval would be the declaration lying
                # about the gate, which is worse than refusing to run it.
                raise restate.TerminalError(
                    f"step {step.id}: completion.quorum 'n_of_m' (threshold "
                    f"{step.completion.threshold}) is declarable but NOT implemented "
                    "by this runner — refusing rather than settling on one approval",
                    status_code=501,
                )

            # A grouped await has no deadline race. Declaring one would wait forever with no
            # error — an "unanswered escalates" that never escalates — so refuse it as n_of_m is
            # refused: declarable, not implemented, said out loud.
            if step.completion.mode == "grouped" and step.deadline_seconds:
                raise restate.TerminalError(
                    f"step {step.id}: deadline_seconds on a grouped await is declarable but NOT "
                    "implemented by this runner — refusing rather than waiting forever",
                    status_code=501,
                )

            if step.completion.mode == "grouped" and step.task_kind is not None:
                raise restate.TerminalError(
                    f"step {step.id}: task_kind on a grouped await is declarable but NOT "
                    "implemented by this runner — its register does not take one, so the "
                    "declared kind would be silently dropped",
                    status_code=501,
                )

            if step.completion.mode == "grouped":
                results.append(await _run_grouped_human_await(
                    ctx, workflow_id, step, promise_name, request, bindings, user_jwt, wf.id,
                ))
                continue

            # The step's options, resolved ONCE (pure: `_resolve_path` writes nothing). They go on
            # the task row as `payload.options` and name the verbs in the derived summary.
            _opt_found, _opt_list = (
                _resolve_path(context, step.chooses_from) if step.chooses_from else (False, None))
            _opt_labels = {
                o["verb"]: o["label"] for o in (_opt_list if isinstance(_opt_list, list) else [])
                if isinstance(o, dict) and isinstance(o.get("verb"), str)
                and isinstance(o.get("label"), str)} or None

            task = {
                # COMPOSITE, not bare `step.id`: the bare form is shared by every INSTANCE of
                # this definition (every SafetyAcceptance run for every hazard uses the step id
                # "acceptance"), so `mark_task_resolved`'s `WHERE task_id = %s` resolved every
                # pending row sharing that step id across unrelated workflow instances. The
                # inline (non-definition-driven) `user_task` loop below is UNCHANGED and keeps
                # emitting bare step ids — a second, separately-sealed mechanism this fix does
                # not touch.
                "id": f"{workflow_id}:{step.id}",
                "audience": _bind_placeholders(
                    step.audience, bindings, where=f"step {step.id} audience", strict=True, context=context),
                "title": _bind_placeholders(
                    step.title, bindings, where=f"step {step.id} title", context=context),
                "summary": _compose_summary(
                    _bind_placeholders(
                        step.summary, bindings, where=f"step {step.id} summary", context=context),
                    _choice_consequence_text(wf.id, step, _cr_flatten(request), _opt_labels)),
                "subject_ref": _bind_placeholders(
                    step.subject_ref, bindings, where=f"step {step.id} subject_ref", context=context),
                "requested_by": step.requested_by or identity["authz_id"],
                "user_jwt": user_jwt,
                # Carried so the resolver echoes it back — `approve` must resolve
                # the name this step AWAITS, and it cannot see the definition.
                "promise_name": promise_name,
                # WHICH SERVICE OWNS THIS RUN — cortex-bff's `/act` re-validates this against
                # its own allowlist before interpolating it into a Restate ingress URL; it is
                # never trusted bare off the row.
                "workflow_service": workflow_service,
            }
            # STRUCTURAL EXCLUSION, bound BEFORE the audience is journalled and before the row
            # exists: an exclusion that cannot bind fails the step while nothing about this promise
            # is resolvable yet, so there is no moment at which an audience stands without the
            # exclusion its definition declared. Bound STRICTLY -- a missing subject would refuse
            # nobody. Only written when declared: a journal without the key replays unchanged.
            # A PATH WRITTEN WITHOUT ITS BRACES binds to itself and names nobody, so whoever took the
            # excluded step could take this one too. Read off the DECLARED text: what a well-formed
            # placeholder brings back is a person's id, whatever it looks like. The roots are LISTED
            # because a run need not hold them all (`input` is absent without a case input).
            # `inputs` is no root, but it is an easy one to write by mistake.
            _roots = {"trigger", "outputs", "case", "definition", "input", "inputs", *context}
            _bare = [x for x in step.excludes
                     if x.strip().startswith(tuple(f"{root}." for root in _roots))]
            if _bare:
                raise restate.TerminalError(
                    f"step {step.id} excludes {_bare}: a path without braces is read as a person's "
                    "id, so it would exclude nobody. Write it as {path}", status_code=422)
            _excluded = [_bind_placeholders(x, bindings, where=f"step {step.id} excludes",
                                            strict=True, context=context)
                         for x in step.excludes]
            if not all(isinstance(x, str) and x.strip() for x in _excluded):
                raise restate.TerminalError(
                    f"step {step.id} excludes {step.excludes} bound to {_excluded}; an "
                    "exclusion that names nobody cannot refuse anybody", status_code=422)
            # A BRACE LEFT AFTER BINDING is a placeholder the grammar does not read (a step id with a
            # hyphen). `strict` cannot see it: nothing was looked up, so nothing was missing. The
            # text names no person, so whoever took the excluded step could take this one too.
            _unread = [x for x in _excluded if "{" in x or "}" in x]
            if _unread:
                raise restate.TerminalError(
                    f"step {step.id} excludes {_unread}: not a placeholder this runner can fill in, "
                    "so it would exclude nobody. An id inside one may hold only letters, digits "
                    "and underscores", status_code=422)
            # AUTHORITY GATE INPUT — journal the audience under the promise this step
            # awaits, so `approve` can check `can_act` against the DEFINITION's audience
            # rather than one the approver's request supplied. See `_audience_key`.
            ctx.set(_audience_key(promise_name), task["audience"])
            if _excluded:
                ctx.set(_excluded_key(promise_name), [x.strip() for x in _excluded])
                # ...AND NEVER ROUTED (ruled 2026-10-02): the register drops them from the
                # audience's actors before any row exists. The gate above stays the backstop.
                task["excludes"] = [x.strip() for x in _excluded]
            # THE OPTIONS, carried on the task row so a read-only observer (the case panel) can show
            # what the approver chooses from. PURE: `_resolve_path` reads the run's context and
            # writes nothing, and `task` is only the INPUT of the `ctx.run` below -- Restate
            # journals that run's RESULT, so an instance in flight replays unchanged. No
            # `ctx.set` / `ctx.run` here, deliberately. Unresolved -> nothing added; the post-await
            # check still raises exactly as before.
            if step.chooses_from:
                if _opt_found and isinstance(_opt_list, list):
                    task["payload"] = {"options": copy.deepcopy(_opt_list),
                                       "declaration": {"id": wf.id, "version": version}}
            # THE KIND: declared on the step when the definition came from the registry, else the
            # caller's argument. A DECLARED kind on a definition the CALLER supplied is refused,
            # not ignored -- ignoring it would register a kind other than the one the YAML reads
            # as declaring, and honouring it would let the caller pick its own `/act` gate.
            step_kind = task_kind
            if step.task_kind is not None:
                if not from_registry:
                    raise restate.TerminalError(
                        f"step {step.id} declares task_kind {step.task_kind!r} on a definition "
                        "the caller supplied. A kind decides which gate a decision must pass, so "
                        "it is honoured only from the registry.",
                        status_code=400,
                    )
                step_kind = _bind_placeholders(
                    step.task_kind, bindings, where=f"step {step.id} task_kind", strict=True,
                    context=context)
            # SEALED mechanics: durable register BEFORE suspend, then the promise.
            # `task_kind` is the CALLER-OF-THIS-FUNCTION's argument, never read from `request`:
            # BPMNWorkflowRunner hands a client's request straight in. See _register_human_task.
            await ctx.run(
                f"register_{step.id}",
                lambda t=task, k=step_kind, c=(case or {}).get("case_id"): _register_human_task(
                    workflow_id, t, k, c),
            )
            # Tell the case the id it just minted, so the door can ask the case for it (the first
            # task wins) instead of deriving the format.
            if workflow_service == "WorkflowRunner" and (case or {}).get("case_id"):
                await ctx.workflow_call(
                    task_opened, key=case["case_id"], arg={"task_id": task["id"]})
            # ── THE DEADLINE RACE, AND IT IS DURABLE ON BOTH ARMS ──────────────────────────────
            #
            # No `deadline_seconds` means wait forever — today's behaviour, and the default stays
            # that way. Adding a default timeout would silently change the meaning of every
            # existing definition, and "the approval expired" is not something any current
            # process has agreed to.
            #
            # `ctx.sleep` is a DURABLE timer, not `asyncio.sleep`: the deadline survives a
            # process restart, which is the only version worth having. A wall-clock timeout in
            # the handler would restart with the pod and a long-suspended approval would never
            # expire — the failure would be invisible because the task simply stays open.
            #
            # A TIMEOUT IS NOT A DISPOSITION. Nobody accepted and nobody rejected, so no verb is
            # written: `status` is TIMED_OUT and `approval` is None. ADR-0034 archives decision
            # records, and manufacturing `rejected` on expiry would put a decision in the archive
            # that no human made — worse than an absent one, because it is attributable.
            #
            # Its `outcome` is the TERMINAL `timed_out`, never a verb — and never the verb of an
            # EARLIER step. The first version left `outcome` to "the last step a human actually
            # disposed", which made a lone expiry None (so no row on `timed_out` could fire) and
            # a concurrence-then-expiry `concurred` (an unanswered acceptance auto-approved).
            # What happens next is a CHAINING ROW matching `timed_out` — escalate, widen the
            # audience, or abandon. That choice is policy and belongs in a row, not here.
            # Sealed by tests/test_an_unanswered_await_never_reads_as_approved.py.
            _expired, approval = await _race_deadline(
                ctx, ctx.promise(promise_name, type_hint=dict),
                getattr(step, "deadline_seconds", None))
            if _expired:
                results.append({
                    "step_id": step.id, "kind": "human_await",
                    "status": "TIMED_OUT", "approval": None,
                    "terminal": "timed_out",
                    "deadline_seconds": step.deadline_seconds,
                })
                # RETIRE THE QUEUE ROW. Nothing else writes the projection on a timeout, so
                # without this the row stays `pending` and both REST and the feed keep offering
                # a task nobody can act on. Same ids the register for this step used.
                await ctx.run(
                    f"expire_{step.id}",
                    lambda t=task: _expire_human_task(workflow_id, t),
                )
                # The definition ENDS here. Continuing would run later steps as though the
                # human had acted, which is the §4.3.7 defect in general form: proceeding
                # past an await that was never satisfied.
                break
            _verb = approval.get("status")
            _out = {"status": _verb, "acted_by": approval.get("acted_by"),
                    "comments": approval.get("comments", ""), "decided_at": None}
            if "acted_via" in approval:
                # R-089: only when the resolved promise carried one (a delegated act) -- never
                # add a None key to an existing entry, so in-flight journals and today's
                # chain-equality arms don't shift.
                _out["acted_via"] = approval["acted_via"]
            if step.approves or step.chooses_from:
                # STAMPED ONLY ON A STEP THAT DECLARES WHAT ITS ANSWER MEANS. A new journal entry
                # on every human_await would shift the journal of an in-flight multi-step instance
                # suspended past its first await, and Restate refuses a replay that diverges. These
                # fields are new, so no in-flight instance carries them. The time is when the run
                # RECEIVED the answer -- journalled, so a replay reads the same instant.
                _out["decided_at"] = await ctx.run(f"decided_at_{step.id}", _now_iso)
            if step.chooses_from:
                _found, _options = _resolve_path(context, step.chooses_from)
                if not _found or not isinstance(_options, list):
                    raise restate.TerminalError(
                        f"step {step.id}: chooses_from {step.chooses_from!r} is not a list of "
                        "options in the run's context", status_code=400)
                _hits = [o for o in _options if isinstance(o, dict) and o.get("verb") == _verb]
                if len(_hits) > 1:
                    raise restate.TerminalError(
                        f"step {step.id}: {len(_hits)} options answer to verb {_verb!r}",
                        status_code=400)
                if not _hits and _verb in step.approves:
                    raise restate.TerminalError(
                        f"step {step.id}: {_verb!r} approves and no option carries it -- an "
                        "approval of nothing", status_code=400)
                _out["chosen"] = copy.deepcopy(_hits[0]) if _hits else None
            if step.approves:
                if _verb in step.approves:
                    if step.chooses_from:
                        # A CHOICE OPENS A NEW PROPOSAL, SO ITS APPROVAL STARTS A NEW CHAIN. A
                        # proposal can be left without a "no": a later approval times out, an
                        # escalation reopens, and the case proposes again -- and nothing in that
                        # path cleared the chain, so the abandoned proposal's approver rode into
                        # the new one's release. Replay-safe: `chooses_from` is new, so no
                        # in-flight instance carries it.
                        chain.clear()
                    # WRITTEN BY THE EXECUTOR from the identity `approve` verified, never by a
                    # template. ADR-0046 §4's entry; the decision is `approved` because the step
                    # declared this verb an approval.
                    chain.append({
                        "step": len(chain) + 1,
                        "role": step.role,
                        "approver_sub": approval.get("acted_by"),
                        "decision": "approved",
                        "decided_at": _out["decided_at"],
                        "decision_record_ref": f"{workflow_id}:{step.id}",
                        # R-089: only when this approval was delegated -- never a None key, so
                        # an in-flight journal and today's chain-equality arms don't shift.
                        **({"acted_via": approval["acted_via"]} if "acted_via" in approval else {}),
                    })
                else:
                    # A rejection or a deferral ENDS the proposal this chain was approving; the
                    # next proposal starts its own. The transition record keeps who said no.
                    chain.clear()
            outputs[wf.id][step.id] = _out
            results.append({
                "step_id": step.id, "kind": "human_await",
                "status": approval.get("status", "APPROVED"), "approval": approval,
                "disposition": _verb,
            })

        elif step.kind == "spo_operation" and step.verb in stubs:
            # A DECLARED STUB: rendered from the context, no store read, no effect -- the only
            # reason it may skip the stage-2 verifier. Registry-only (refused above). The record
            # says STUB and names what retires it, so no reader takes the canned answer for the
            # verb's.
            _stub = stubs[step.verb]
            result = _render(_stub.returns, context, where=f"stub verb {step.verb}")
            outputs[wf.id][step.id] = result
            results.append({
                "step_id": step.id, "kind": "spo_operation", "status": "STUB", "result": result,
                "stub": {"verb": _stub.verb, "retired_by": _stub.retired_by},
            })

        elif step.kind == "spo_operation" and step.verb in queries:
            # A DECLARED QUERY: a mesh READ whose question is DATA (`agent_fleet/utils/
            # declared_query.py`). The runner renders its params strictly against the run's
            # context, runs the read inside `ctx.run` (journaled, exactly like any other
            # effectful call below), then renders `returns` from the shaped selects. Registry-only
            # (refused above, like a stub). The declaration -- domain, selects, capability -- is
            # engine-o's own; nothing here names what it reads.
            _decl = queries[step.verb]
            _params = {
                k: _render(v, context, where=f"declared query {step.verb}.params.{k}")
                for k, v in _decl.params.items()
            }

            def _do_query(decl=_decl, params=_params, ident=identity):
                try:
                    return execute_declared_query(decl, params, ident)
                except StepFailAndRelease as e:
                    # Denial -> TERMINAL (fail-and-release), never retry-and-park.
                    raise restate.TerminalError(str(e), status_code=e.status_code)
            _selects = await ctx.run(f"exec_{step.id}", _do_query)
            result = _render(
                # An answer journalled before a select was added has no entry for it.
                _decl.returns, {"params": _params, **_decl.not_asked, **_selects},
                where=f"declared query {step.verb}.returns",
            )
            outputs[wf.id][step.id] = result
            results.append({
                "step_id": step.id, "kind": "spo_operation", "status": "SUCCESS",
                "result": result,
                "declared": {
                    "verb": _decl.verb, "capability": _decl.capability, "domain": _decl.domain,
                },
            })

        elif step.kind == "spo_operation":
            def _do_spo(s=step, ident=identity):
                try:
                    verb = verify_spo_step(
                        s.subject, s.verb, ident["entitled_domains"],
                        on_behalf_of=ident.get("authz_id", ""),
                    )
                    return dispatch_spo_step(
                        verb, s.subject, ident,
                        rendered_intent=f"workflow {wf.id}: {s.verb} on {s.subject}",
                    )
                except StepFailAndRelease as e:
                    # Denial -> TERMINAL (fail-and-release), never retry-and-park.
                    raise restate.TerminalError(str(e), status_code=e.status_code)
            result = await ctx.run(f"exec_{step.id}", _do_spo)
            outputs[wf.id][step.id] = result
            results.append({
                "step_id": step.id, "kind": "spo_operation",
                "status": "SUCCESS", "result": result,
            })

        elif step.kind == "direct_call":
            def _do_dc(s=step, ident=identity, ctx_=context):
                try:
                    extra = (
                        _render(s.extra_payload, ctx_, where=f"step {s.id}.extra_payload")
                        if s.extra_payload is not None else None
                    )
                    return execute_direct_call(
                        {"id": s.id, "endpoint": s.endpoint, "capability": s.capability},
                        ident,
                        extra_payload=extra,
                    )
                except StepFailAndRelease as e:
                    raise restate.TerminalError(str(e), status_code=e.status_code)
            result = await ctx.run(f"exec_{step.id}", _do_dc)
            results.append({
                "step_id": step.id, "kind": "direct_call",
                "status": "SUCCESS", "result": result,
            })
            # OPT-IN DISPOSITION (ruled 2026-10-03): a call whose response IS the decision -- a
            # writer's `written`/`write_refused` -- names the field, and a chaining table matches
            # its value. A response without it is a TerminalError naming the field, never a None,
            # which a table reads as "decided nothing". Undeclared, a call disposes nothing.
            if step.outcome_from is not None:
                said = result.get(step.outcome_from) if isinstance(result, dict) else None
                if not isinstance(said, str) or not said:
                    raise restate.TerminalError(
                        f"direct_call {step.id!r} declares outcome_from {step.outcome_from!r}, and "
                        f"its response carries no non-empty string there: {result!r}"[:500],
                        status_code=502,
                    )
                results[-1]["disposition"] = said

        elif step.kind == "dispatch_fanout":
            # ── THE AUTONOMOUS COUNTERPART OF human_await, and its semantics live HERE ──────────
            # The definition declares WHAT (a capability-gated dispatch of this review's batch);
            # everything below is HOW, and it is executor-owned for the same reason human_await's
            # mechanics are: these behaviours are what the step MEANS, so no definition author can
            # omit them. Most importantly ESCALATION CANNOT BE FORGOTTEN, because it is not
            # authored — a definition that dispatches without an escalation path is unexpressible.
            try:  # lazy: review_starter imports the workflows, so a module-level import cycles
                from workflow_bulk_resolve import (  # type: ignore[no-redef]  # noqa: PLC0415
                    BatchRefusal, BulkDecision, resolve_batch,
                )
                from grouped_review_workflow import _reviewbatch_from_state  # type: ignore[no-redef]  # noqa: PLC0415
                from grouped_review_workflow import run as grouped_review_run  # type: ignore[no-redef]  # noqa: PLC0415
                from dispatch_driver import fan_out_dispatch  # type: ignore[no-redef]  # noqa: PLC0415
                from review_starter import compose_workflow_id, escalation_request_key  # type: ignore[no-redef]  # noqa: PLC0415
                from spo_step_executor import check_can_invoke  # type: ignore[no-redef]  # noqa: PLC0415
            except ImportError:  # pragma: no cover — import path differs by runtime
                from agent_fleet.restate_analyst.workflow_bulk_resolve import (  # noqa: PLC0415
                    BatchRefusal, BulkDecision, resolve_batch,
                )
                from agent_fleet.restate_analyst.grouped_review_workflow import (  # noqa: PLC0415
                    _reviewbatch_from_state,
                )
                from agent_fleet.restate_analyst.grouped_review_workflow import (  # noqa: PLC0415
                    run as grouped_review_run,
                )
                from agent_fleet.restate_analyst.dispatch_driver import fan_out_dispatch  # noqa: PLC0415
                from agent_fleet.restate_analyst.review_starter import (  # noqa: PLC0415
                    compose_workflow_id, escalation_request_key,
                )
                from agent_fleet.restate_analyst.spo_step_executor import check_can_invoke  # noqa: PLC0415

            _fp = request.get("notice_fingerprint") or request.get("notice_id") or ""
            _approver = request.get("approver") or identity["authz_id"]

            # 1. THE GATE, first and unconditionally — the capability the recorded [403] proved.
            #    Journaled via ctx.run because it is an HTTP decision, and TERMINAL on deny: a
            #    denial is a statement, never weather (fail-and-release, never retry-and-park).
            #    The translation is INSIDE the action: ctx.run journals a TerminalError as
            #    terminal and retries any other exception, whatever the code around it catches.
            def _gate(cap=step.capability, who=identity["authz_id"]):
                try:
                    if not check_can_invoke(cap, who):
                        raise StepFailAndRelease(
                            f"caller {who!r} is not authorized (can_invoke) for capability {cap!r} "
                            f"— failing and releasing.", status_code=403)
                except StepFailAndRelease as e:
                    raise restate.TerminalError(str(e), status_code=e.status_code) from e
                return {"capability": cap, "caller": who, "granted": True}
            _gate_result = await ctx.run(f"gate_{step.id}", _gate)

            # 2. THE DECISION, synthesized. An autonomous run's "decision" is accept-all-with-
            #    exceptions carrying NO exceptions — which is exactly the empty BulkDecision the
            #    shared core already understands. There is no proposal function: absent an override
            #    `resolve_batch` takes each row's own `proposed_disposition`.
            _batch = _reviewbatch_from_state(_approver, request.get("batch_items") or [])
            try:
                _resolutions = resolve_batch(
                    _batch, BulkDecision(overrides={}), notice_fingerprint=_fp)
            except BatchRefusal as refusal:
                # 3a. ESCALATE THE WHOLE NOTICE. The grain is the notice, not the row: resolve_batch
                #     refuses the batch on the first unverified/undispositioned row and returns NO
                #     resolutions — so NOTHING has been dispatched and escalation is a pure
                #     re-route with nothing to unwind.
                #
                #     A DERIVED IDENTITY, or the escalation is swallowed: workflow 1 and workflow 2
                #     take the SAME trigger, so re-sending it under the SAME key would collide with
                #     this very run. The derived key points back at the refusing workflow, and is
                #     deterministic so a Restate replay re-escalates onto the same admission rather
                #     than minting a second review for one notice.
                _esc_key = escalation_request_key(request.get("request_key", ""), workflow_id)
                ctx.workflow_send(
                    grouped_review_run,
                    key=compose_workflow_id(request.get("notice_id") or _fp, _approver, _esc_key),
                    arg={
                        **request,
                        # THE POSTURE THAT ROUTED IT, and it must say escalation rather than the
                        # rung that admitted it — a human is reviewing this because policy REFUSED,
                        # not because the format was unpromoted.
                        "admitted_by": "escalation",
                        "escalated_from_workflow": workflow_id,
                        "escalation_reason": str(refusal),
                        "request_key": _esc_key,
                    },
                )
                results.append({
                    "step_id": step.id, "kind": "dispatch_fanout", "status": "ESCALATED",
                    "result": {"reason": str(refusal), "escalated_from": workflow_id,
                               "dispatched": 0},
                })
                continue

            # 3b. DISPATCH — the SAME fan-out workflow 1 runs after a human decision, on the sealed
            #     per-item exactly-once path (`notice_fingerprint:mpn`). One dispatcher, two
            #     triggers. `acted_by` names POLICY, never a human: the field split made 2026-08-05
            #     exists precisely so a service is never recorded as an approver.
            _keys = fan_out_dispatch(
                ctx, _resolutions,
                notice_fingerprint=_fp, notice_id=request.get("notice_id") or "",
                requested_by=_approver,
                acted_by=f"policy:{request.get('trust_table_ref') or 'trust@unknown'}",
                compartment=request.get("compartment") or "",
            )
            results.append({
                "step_id": step.id, "kind": "dispatch_fanout", "status": "SUCCESS",
                "result": {"dispatched": len(_keys), "keys": _keys, "gate": _gate_result},
            })

        elif step.kind == "render":
            outputs[wf.id][step.id] = _render(step.template, context, where=f"step {step.id}")
            results.append({"step_id": step.id, "kind": "render", "status": "SUCCESS"})

        elif step.kind == "signal_await":
            # A SYSTEM's answer. No human task is registered; the audience and the vocabulary are
            # journalled so the resolving handler gates on the DEFINITION's, not the request's.
            ctx.set(_audience_key(step.signal), _bind_placeholders(
                step.audience, bindings, where=f"step {step.id} audience", strict=True,
                context=context))
            ctx.set(_signal_accepts_key(step.signal), list(step.accepts))
            if step.reason_required:
                ctx.set(_signal_reason_key(step.signal), list(step.reason_required))
            _expired, _sig = await _race_deadline(
                ctx, ctx.promise(step.signal, type_hint=dict), step.deadline_seconds)
            if _expired:
                results.append({
                    "step_id": step.id, "kind": "signal_await", "status": "TIMED_OUT",
                    "signal": None, "terminal": "timed_out",
                    "deadline_seconds": step.deadline_seconds,
                })
                break
            outputs[wf.id][step.id] = {"status": _sig.get("status"),
                                       "acted_by": _sig.get("acted_by"),
                                       "comments": _sig.get("comments", "")}
            results.append({
                "step_id": step.id, "kind": "signal_await", "status": _sig.get("status"),
                "signal": _sig, "disposition": _sig.get("status"),
            })

        elif step.kind == "wait":
            await ctx.sleep(timedelta(seconds=step.seconds))
            outputs[wf.id][step.id] = {"status": "elapsed"}
            results.append({"step_id": step.id, "kind": "wait", "status": "ELAPSED",
                            "disposition": "elapsed"})

        elif step.kind == "emit":
            _record = _render(step.template, context, where=f"step {step.id}")
            _box_key = f"outbox:{step.channel}"
            _box = list(await ctx.get(_box_key) or [])
            _box.append({"instance_id": workflow_id, "definition_id": wf.id,
                         "step_id": step.id, "record": _record})
            ctx.set(_box_key, _box)
            outputs[wf.id][step.id] = _record
            results.append({"step_id": step.id, "kind": "emit", "status": "EMITTED",
                            "channel": step.channel})
            # An emit that IS the decision declares its disposition (ruled 2026-10-28); undeclared,
            # it disposes nothing.
            if step.disposes is not None:
                results[-1]["disposition"] = step.disposes
                # A DISPOSING EMIT ENDS THE DEFINITION (ruled 2026-11-10): the decision is made
                # and sent, so the instance returns its outcome now. A step after it would keep
                # a decided case's workflow alive -- October's maint_release emitted `released`
                # and then waited on a `tier_ack` nobody sends, which held its episode open.
                break

    # ── THE TERMINAL OUTCOME, AND WHY IT IS NOT `status` ──────────────────────────────────────
    #
    # A DEFINITION MUST TERMINATE WITH ITS LAST STEP'S DISPOSITION, OR CHAINING HAS NOTHING TO
    # CHAIN ON. ADR-0039's decision tables select the NEXT definition from the outcome of the
    # one that just ran; `status: "COMPLETED"` is a constant, so every definition looked
    # identical from outside and a table could only ever match one row. Under §4.3.7 that is the
    # difference between "a concurrence happened" and "the concurrence was GIVEN" — the executor
    # proceeded past `human_await` unconditionally, so a NOT_CONCURRED read exactly like a
    # concurrence. Enforcing order while ignoring outcome is §4.3.7 satisfied on paper and
    # defeated in fact.
    #
    # `outcome` IS ADDITIVE; `status` IS UNTOUCHED. `status` is the RUN's fate — did the executor
    # finish — and `outcome` is the WORK's. Collapsing them would make "the workflow errored" and
    # "the human said no" the same value, which is the conflation the disposition rail exists to
    # prevent. Every current consumer reads `step_results`, so nothing moves under them.
    #
    # DERIVED FROM THE LAST DISPOSING STEP, not the last step: a definition ending in a dispatch
    # or a notification must still terminate with the human's verb, and asking "which step was
    # last" would make the outcome depend on trailing bookkeeping nobody thinks of as a decision.
    # THE VERB LIVES IN `approval["status"]`, NOT `approval["decision"]`. Written against
    # `decision` first — a key the approve handler does not produce (its payload is `status`,
    # `comments`, `task_id`, `acted_by`). That version was not a crash: it made `outcome`
    # PERMANENTLY None, indistinguishable from "this definition disposes nothing", and a
    # chaining table would have matched no row for every definition forever. Fail-by-passing,
    # caught by reading the resolve site instead of assuming the field.
    #
    # GENERALISED 2026-10-02 from "the last human_await's verb" to "the last record carrying a
    # `disposition`": a human's verb, a system's acknowledgement, or a timer's `elapsed`. Every
    # single human_await record carries its verb there. THE GROUPED PATH DOES NOT: its record comes
    # from `_run_grouped_human_await` with the verb only in `approval.status`, and reading
    # `disposition` alone made every grouped review terminate None (caught by the grouped control
    # in test_an_unanswered_await_never_reads_as_approved). So a human_await's verb is read from
    # either place, and the human-only definitions terminate exactly as they did.
    def _disposition_of(r: dict) -> Optional[str]:
        if r.get("disposition"):
            return r["disposition"]
        if r.get("kind") == "human_await":
            return (r.get("approval") or {}).get("status") or None
        return None

    _disposing = [r for r in results if _disposition_of(r)]
    _outcome = _disposition_of(_disposing[-1]) if _disposing else None
    _outcome_step_id = _disposing[-1].get("step_id") if _disposing else None
    # AN EXPIRY ENDS THE DEFINITION, so when one happened it is the last record and the run's
    # outcome is its terminal — whatever an earlier human said. See the deadline race above.
    if results and results[-1].get("terminal") == "timed_out":
        _outcome, _outcome_step_id = "timed_out", results[-1].get("step_id")
    return {
        "workflow_id": workflow_id,
        "definition_id": wf.id,
        "status": "COMPLETED",
        # None when a definition disposes nothing — honest, and distinguishable from a
        # disposition that happened to be absent. A chaining table matching on `outcome` then
        # fails to find a row rather than silently matching a default.
        "outcome": _outcome,
        "outcome_step_id": _outcome_step_id,
        "step_results": results,
        "definition_version": version,
        # The case's carried state, returned for the runner that chains on it. `outputs` includes
        # every earlier definition's; `approval_chain` is the current proposal's approvals.
        "outputs": outputs,
        "approval_chain": chain,
    }


@bpmn_workflow.main()
async def run(ctx: WorkflowContext, request: dict) -> dict:
    """Process a list of BPMN tasks sequentially with durable execution.

    For each task in the workflow:

    - **ServiceTask**: Executes immediately via ``ctx.run()`` — the HTTP
      POST to the agent endpoint is replay-safe.
    - **UserTask**: Pauses durably via ``ctx.promise().value()``.  The
      workflow suspends at zero infrastructure cost until a human calls
      the ``approve`` handler to resolve the promise.  Crash-proof:
      if the cluster loses power, Restate reads the journal on restart
      and goes right back to waiting.

    Args:
        ctx: Restate workflow context (provides run, promise, etc.).
        request: Dict with keys:
            - ``workflow_id`` (str)
            - ``tasks`` (list[dict]): Each dict has id, name, type,
              agent_endpoint.

    Returns:
        A dict with the workflow_id, overall status, and per-task results.
    """
    workflow_id = request["workflow_id"]
    # ADR-0029 Slice 1 (ADDITIVE): a git-asserted SPO-native WorkflowDefinition
    # drives the run when `definition` is present. The sealed inline-task loop
    # below is UNTOUCHED — it retires only after the definition path seals.
    if request.get("definition"):
        return await _run_definition(ctx, workflow_id, request["definition"], request)
    tasks = request.get("tasks", [])
    user_jwt = request.get("user_jwt", "")
    results: list[dict] = []

    for task in tasks:
        task_id = task["id"]
        task_type = task.get("type", "service_task")
        task_name = task.get("name", task_id)
        # Thread the initiator JWT so a service task can authenticate to a gated
        # engine (and hit a REAL Topaz denial — Situation C), and so UserTask
        # registration can authenticate to cortex-bff.
        task = {**task, "user_jwt": user_jwt}

        if task_type == "service_task":
            # ---- Durable HTTP call — replay-safe ----
            # A mid-run ACCESS DENIAL raises TerminalError inside _execute_service_task
            # -> this ctx.run fails TERMINALLY -> the workflow fails and RELEASES
            # state (Situation C, DoS-safe). A transient error retries (correct).
            result = await ctx.run(
                f"exec_{task_id}",
                lambda t=task: _execute_service_task(t),
            )
            results.append({
                "task_id": task_id,
                "task_name": task_name,
                "task_type": task_type,
                "status": result.get("status", "SUCCESS"),
                "result": result,
            })

        elif task_type == "user_task":
            # ---- Situation B: designed await on an authorized human ----
            # FIRST register the visible HumanTask (durable) so the authorized
            # approver(s) can SEE it, THEN suspend on the promise. Registration
            # is required — a UserTask with no audience is a config error (the
            # KeyError fails the workflow loudly rather than suspending invisibly).
            await ctx.run(
                f"register_{task_id}",
                lambda t=task: _register_human_task(workflow_id, t),
            )
            # The workflow suspends here indefinitely. No polling, no CPU, no
            # memory. Restate holds a few bytes of journal state until an
            # AUTHORIZED human resolves the promise (via /human_tasks/{id}/act ->
            # the approve handler). An unauthorized caller is refused by the
            # `approve` handler's OWN can_act gate — the workflow stays suspended,
            # correctly waiting for the right approver (not torn down).
            #
            # That gate used to live only at cortex-bff, and this comment used to say
            # so. It was true of the /act path and false of the other two ways to reach
            # `approve` (engine-a's HTTP route, and the Restate ingress directly), which
            # is precisely how `approval-bypass-bpmn-runner` stayed open: the mitigation
            # was real for the path everyone read, and absent for the ones they didn't.
            promise_name = f"approval_{task_id}"
            # AUTHORITY GATE INPUT — see `_audience_key`. `.get` rather than `[...]`
            # because this task dict is CLIENT-SUPPLIED: a missing audience must fail
            # the gate closed, not raise a KeyError on journal replay. (It cannot
            # actually be missing — `_register_human_task` above refuses without one —
            # but the gate's safety should not rest on another function's precondition.)
            ctx.set(_audience_key(promise_name), task.get("audience"))
            approval = await ctx.promise(promise_name, type_hint=dict).value()
            results.append({
                "task_id": task_id,
                "task_name": task_name,
                "task_type": task_type,
                "status": approval.get("status", "APPROVED"),
                "approval": approval,
            })

        else:
            # Unknown task type — skip with warning
            results.append({
                "task_id": task_id,
                "task_name": task_name,
                "task_type": task_type,
                "status": "SKIPPED",
                "reason": f"Unknown task type: {task_type}",
            })

    return {
        "workflow_id": workflow_id,
        "status": "COMPLETED",
        "task_results": results,
    }


async def _approve_impl(ctx: WorkflowSharedContext, request: dict) -> dict:
    """Resolve a durable promise to wake up a paused UserTask.

    Shared by BPMNWorkflowRunner's ``approve`` and SafetyAcceptance's ``approve`` — ONE
    function, not a copy, so the authority gate below is a single enforcement point
    regardless of which service's workflow is suspended. Called (via a thin per-service
    handler) by cortex-bff's ``/human_tasks/{task_id}/act`` resume path.

    This resolves the promise that the ``run`` handler is awaiting,
    causing the workflow to resume execution from exactly where it
    left off.

    Args:
        ctx: Restate shared workflow context.
        request: Dict with keys:
            - ``task_id`` (str): The task being approved.
            - ``status`` (str): e.g. "APPROVED" or "REJECTED".
            - ``comments`` (str): Optional human comments.

    Returns:
        Confirmation dict.
    """
    task_id = request["task_id"]
    # The RESOLVE site of the durable promise. It must resolve the name the runner
    # AWAITS, and it cannot see the definition — so a definition-driven step echoes
    # its declared `promise_name` back through the registered task, and the inline
    # BPMN path (which has no definition) keeps the `approval_{task_id}` convention
    # as the default. Resolving a name nothing awaits wakes nothing, silently.
    promise_name = request.get("promise_name") or f"approval_{task_id}"

    # R-089: `acted_via` is the delegate that is resolving this on a principal's behalf —
    # cortex-bff's act_on_human_task sends it only for a delegated act. ASSERTED, not
    # verified, by this pass (the ruling's own words): we merely require it to be
    # well-formed (non-blank, and not a no-op "acting via itself") before it is handed to
    # the excludes check below. Validated BEFORE `_authorize_resolution` runs, so a
    # malformed value fails fast on shape rather than after an audience lookup.
    acted_by_raw = request.get("acted_by")
    acted_via_raw = request.get("acted_via")
    acted_via: Optional[str] = None
    if acted_via_raw is not None:
        acted_via = str(acted_via_raw).strip()
        if not acted_via or acted_via.casefold() == str(acted_by_raw or "").strip().casefold():
            raise restate.TerminalError(
                f"acted_via {acted_via_raw!r} must be a non-blank string that differs "
                f"(casefolded) from acted_by {acted_by_raw!r} — a delegate cannot act via "
                "itself",
                status_code=400,
            )

    acted_by = await _authorize_resolution(ctx, promise_name, acted_by_raw, acted_via)

    approval_payload = {
        "status": request.get("status", "APPROVED"),
        "comments": request.get("comments", ""),
        "task_id": task_id,
        # PROVENANCE OF THE DECISION. An approval with no actor is unauditable; this is
        # the identity the gate above just verified, not one the payload asserted.
        "acted_by": acted_by,
    }
    if acted_via is not None:
        # R-089: only present for a delegated act — a plain person's payload stays
        # byte-identical to today's (no key at all, never a None value).
        approval_payload["acted_via"] = acted_via

    await ctx.promise(promise_name, type_hint=dict).resolve(approval_payload)

    return {
        "message": f"Promise '{promise_name}' resolved — workflow will resume",
        "task_id": task_id,
        "status": approval_payload["status"],
    }


async def _authorize_resolution(ctx, promise_name: str, acted_by_raw, acted_via: Optional[str] = None) -> str:
    """THE AUTHORITY GATE, once: every handler that resolves an awaited promise goes through it.

    Factored out of ``_approve_impl`` unchanged when WorkflowRunner's ``signal`` became a second
    resolver -- a copy would have been a second enforcement point free to drift from the first.
    Returns the verified actor.

    ``acted_via`` (R-089, optional): the delegate resolving this on ``acted_by``'s (the
    principal's) behalf. It is checked against the excludes list ALONGSIDE acted_by below --
    a delegate that seeded an artifact may not confirm it by speaking for someone else -- but
    it is NEVER asked `can_act`: that question is about the principal only."""
    # ── AUTHORITY GATE (approval-bypass-bpmn-runner) ───────────────────────────
    # This handler resolves an APPROVAL — the promise the whole trust architecture
    # treats as the enforcement point. It is its own entry point, not merely the
    # implementation of engine-a's route: the Restate ingress reaches it directly.
    # So it defends itself rather than trusting that something upstream did.
    acted_by = (acted_by_raw or "").strip()
    if not acted_by:
        raise restate.TerminalError(
            "approve requires `acted_by` (the caller's authz_id) — an approval with no "
            "actor is unauditable and cannot be authorized",
            status_code=401,
        )
    # STRUCTURAL EXCLUSION, before `can_act`: the definition refused this actor by name, and no
    # grant overrides that. Compared casefolded, so a case variant of the same id is refused too.
    excluded = await ctx.get(_excluded_key(promise_name)) or []
    excluded_cf = {str(x).casefold() for x in excluded}
    if acted_by.casefold() in excluded_cf:
        raise restate.TerminalError(
            f"caller {acted_by!r} is excluded from deciding promise {promise_name!r} by the "
            "definition (for example, an artifact's own dropper may not confirm its origin)",
            status_code=403,
        )
    if acted_via and str(acted_via).casefold() in excluded_cf:
        raise restate.TerminalError(
            f"caller {acted_via!r}, acting via on behalf of {acted_by!r} (R-089), is excluded "
            f"from deciding promise {promise_name!r} by the definition -- a delegate that "
            "seeded an artifact may not confirm it by speaking for someone else",
            status_code=403,
        )
    audience = await ctx.get(_audience_key(promise_name))
    if not audience:
        # FAIL CLOSED, and say which fact is missing. No journalled audience means
        # either nothing is awaiting this promise or the workflow predates the gate;
        # in both cases we cannot ask the authorization question, so we do not act.
        # (Resolving anyway would be the broken-closed inversion: a gate that waves
        # through precisely the cases it cannot evaluate.)
        raise restate.TerminalError(
            f"no audience journalled for promise {promise_name!r} — refusing to resolve "
            "an approval whose authority cannot be checked",
            status_code=403,
        )
    if not _check_can_act(audience, acted_by):
        raise restate.TerminalError(
            f"caller {acted_by!r} is not authorized (can_act) for audience {audience!r}",
            status_code=403,
        )
    return acted_by


@bpmn_workflow.handler()
async def approve(ctx: WorkflowSharedContext, request: dict) -> dict:
    """BPMNWorkflowRunner's approve — see `_approve_impl`, the shared implementation."""
    return await _approve_impl(ctx, request)


# ---------------------------------------------------------------------------
# Restate Service — ProcessInterviewer (VirtualObject for durable local state)
# ---------------------------------------------------------------------------
process_interviewer_service = VirtualObject("ProcessInterviewer")

@process_interviewer_service.handler()
async def process_message(ctx: ObjectContext, request: dict) -> dict:
    thread_id = ctx.key()  # Use the key as the thread_id since it is a VirtualObject
    user_msg = request.get("user_query", "")
    bootstrap_context = request.get("bootstrap_context", "")
    
    history_key = f"history_{thread_id}"
    graph_key = f"graph_{thread_id}"
    
    chat_history = await ctx.get(history_key) or ""
    current_graph_dict = await ctx.get(graph_key) or {"nodes": [], "edges": []}
    current_graph_json = json.dumps(current_graph_dict) if isinstance(current_graph_dict, dict) else current_graph_dict

    # 1. Initialize Bootstrap Context on the first turn
    if not chat_history and bootstrap_context:
        chat_history = f"SYSTEM: Use the following baseline data extracted from the Graph Database to help draft the initial process:\n{bootstrap_context}\n\n"
    # 2. Fetch Live Ontologies and Data Catalogs
    async def fetch_catalogs():
        import httpx
        ontologies = "- (No live ontology data available)"
        data_sources = "- (No live data sources available)"
        
        async with httpx.AsyncClient(timeout=10.0) as client:
            # Engine O: Ontology Service
            try:
                _ONTOLOGY_URL = os.getenv("ONTOLOGY_SERVICE_URL", "http://ontology-service:8084")
                resp = await client.get(f"{_ONTOLOGY_URL}/classes")
                if resp.status_code == 200:
                    classes = resp.json().get("classes", [])
                    ont_lines = [f"- {c.get('uri')}  ({c.get('label')})" for c in classes]
                    if ont_lines:
                        ontologies = "\n".join(ont_lines)
            except Exception:
                pass # Fallback to default
                
            # Engine D: DataHub Wrapper (Dynamic search enabled)
            data_sources = "- dbt_model: (Metadata discovered dynamically during execution via /query_metadata)"
                
        return {
            "ontologies": ontologies, 
            "data_sources": data_sources
        }
        
    catalog_data = await ctx.run("fetch_catalogs", fetch_catalogs)
    ontologies = catalog_data["ontologies"]
    data_sources = catalog_data["data_sources"]
    
    # 3. Call the Socratic BAML Compiler (Must return model_dump)
    async def call_baml_interview():
        state = await b.IterateBPMNGraph(
            chat_history=chat_history,
            user_message=user_msg,
            current_graph_json=current_graph_json,
            available_ontology_classes=ontologies,
            available_data_sources=data_sources
        )
        return state.model_dump() # 🟢 CRITICAL: Serialize Pydantic to Dict for Restate

    state_dict = await ctx.run("baml_interview", call_baml_interview)
    
    # 4. Extract variables from the dictionary safely
    is_complete = state_dict.get("is_ready_to_compile", False)
    agent_reply = state_dict.get("agent_reply", "")
    
    new_history = chat_history + f"\nUser: {user_msg}\nAgent: {agent_reply}"
    ctx.set(history_key, new_history)
    
    # 5. Format the UI Payload securely
    ui_nodes = []
    for n in state_dict.get("nodes", []):
        n_type = n["node_type"] if isinstance(n["node_type"], str) else str(n["node_type"])
        ui_nodes.append({
            "id": n["id"], 
            "name": n["name"], 
            "type": n_type, 
            "description": f"Ontology: {n.get('ontology_class')} | Data: {n.get('data_source')}"
        })
        
    ui_edges = [{"source": e["source_id"], "target": e["target_id"], "label": e.get("condition_expression", "")} for e in state_dict.get("edges", [])]
    
    new_graph_dict = {"nodes": ui_nodes, "edges": ui_edges}
    ctx.set(graph_key, new_graph_dict)
    
    return {
        "is_complete": is_complete,
        "chat_reply": agent_reply,
        "raw_bpmn_payload": {"tasks": ui_nodes, "gateways": [], "sequence_flows": ui_edges}, # Passed back for the compiler
        "ui_payload": {
            "components": [
                {
                    "archetype": "PROCESS_TOPOLOGY",
                    "subject_concept": "Live BPMN Draft",
                    "nodes": ui_nodes,
                    "edges": ui_edges
                }
            ]
        }
    }

@process_interviewer_service.handler()
async def get_status(ctx: ObjectContext, request: dict) -> dict:
    thread_id = ctx.key()
    history_key = f"history_{thread_id}"
    chat_history = await ctx.get(history_key) or []
    # An interview is active if there are messages and it hasn't concluded with the Graph payload
    is_active = len(chat_history) > 0 and chat_history[-1] != "[Process Graph Generated]"
    return {"is_active": is_active}


# ---------------------------------------------------------------------------
# Restate Service — ProcessInterviewerV2 (the SPO interview; ADR-0029 Slice 2)
# ---------------------------------------------------------------------------
# Supersedes ProcessInterviewer: re-aims the interview at the git-asserted
# WorkflowDefinition model (not a BPMN graph), adds the VERB question, and moves
# every enforcement decision SERVER-SIDE. This VirtualObject is a THIN durable
# shell over the pure, unit-tested core (spo_interview.py): it holds the
# InterviewState + chat history + focused subject across turns, computes the
# authorized sets from Engine O, calls the BAML shell for the next pick, and runs
# the pick through the enforcement funnel. The LLM only PROPOSES; the funnel
# DECIDES. Old ProcessInterviewer left in place (staged retirement).
process_interviewer_v2_service = VirtualObject("ProcessInterviewerV2")

_ENGINE_O_URL = os.getenv("ONTOLOGY_SERVICE_URL", "http://iagent-engine-o:8084")
# Audience-sourcing is a follow-up: the real set is the task_audience grants
# (policy/task_grants.yaml). Until wired, the caller supplies the audiences the
# author may route to; this default keeps the promotion workflow authorable.
_DEFAULT_AUDIENCES = [{"audience": "promotion:DATA_ENGINEERING"}]

_ISTATE_FIELDS = ("id", "name", "classification", "participants", "domain_stages",
                  "steps", "observable_state", "repeated_step_ids")


def _norm_set(items, key: str) -> list[dict]:
    """Accept a list of strings OR {key: value} dicts -> list of {key: value} dicts."""
    out = []
    for it in items or []:
        if isinstance(it, dict):
            out.append(it)
        elif it:
            out.append({key: str(it)})
    return out


def _render_subjects(subjects: list[dict]) -> str:
    return "\n".join(f"- {s.get('uri')}  ({s.get('label', '')})" for s in subjects) \
        or "- (no subjects visible to you yet)"


def _render_verbs(verbs: list[dict]) -> str:
    return "\n".join(f"- {v.get('verb_iri')}  (output: {v.get('output_uri', '')})" for v in verbs) \
        or "- (focus a subject first — verbs are computed for the chosen subject)"


def _render_audiences(auds: list[dict]) -> str:
    return "\n".join(f"- {a.get('audience')}" for a in auds) or "- (no audiences available)"


@process_interviewer_v2_service.handler()
async def spo_turn(ctx: ObjectContext, request: dict) -> dict:
    """One turn of the SPO interview.

    request: {user_query, caller_email, workflow_domain?, available_audiences?,
              available_capabilities?}. Durable VO state (keyed on ctx.key()):
    the accumulating InterviewState, the chat history, and the focused subject
    (whose compatible verbs are offered next turn)."""
    # Lazy dual-path import, matching this file's container/dev import dance.
    try:
        import spo_interview as si  # type: ignore[no-redef]
    except ImportError:
        from agent_fleet.restate_analyst import spo_interview as si

    user_msg = request.get("user_query", "")
    caller_email = request.get("caller_email") or request.get("user_email") or ""
    req_domain = request.get("workflow_domain")
    audiences = _norm_set(request.get("available_audiences") or _DEFAULT_AUDIENCES, "audience")
    capabilities = request.get("available_capabilities")
    capabilities = _norm_set(capabilities, "capability") if capabilities is not None else None

    raw_state = await ctx.get("state") or {}
    chat_history = await ctx.get("history") or ""
    focused_subject = await ctx.get("focused_subject") or ""

    state = si.InterviewState(**{k: v for k, v in raw_state.items() if k in _ISTATE_FIELDS})
    scope_domain = state.classification or req_domain or "MAINTENANCE"

    # 1. Compute the authorized sets (network — Engine O). The OPERATION-subject menu
    #    is sourced from the CAPABILITY GRAPH (Decision D — design §8): only subjects the
    #    mesh can act on (>=1 verb), domain- + can_view-scoped to the AUTHOR — so every
    #    offered subject leads to a verb (no 94%-dead-end ontology-vocabulary menu). Verbs
    #    are for the focused subject only. (Nameable-role menus — human_await subject_ref /
    #    participants — would source from si.authorized_subjects/`/classes`; that role-split
    #    is a follow-up once the BAML shell distinguishes the questions.)
    async def compute_sets():
        subjects = si.authorized_operation_subjects(caller_email, engine_o_url=_ENGINE_O_URL, domain=scope_domain)
        verbs = (si.authorized_verbs(focused_subject, workflow_domain=state.classification,
                                     engine_o_url=_ENGINE_O_URL,
                                     on_behalf_of=caller_email) if focused_subject else [])
        return {"subjects": subjects, "verbs": verbs}

    sets = await ctx.run("authorized_sets", compute_sets)
    subjects, verbs = sets["subjects"], sets["verbs"]

    # 2. Ask the BAML shell for the next pick (it PROPOSES; the funnel DECIDES).
    async def call_baml():
        turn = await b.InterviewSPOWorkflow(
            chat_history=chat_history,
            user_message=user_msg,
            partial_definition_json=json.dumps(state._assemble()),
            available_subjects=_render_subjects(subjects),
            available_verbs=_render_verbs(verbs),
            available_audiences=_render_audiences(audiences),
        )
        return turn.model_dump()

    turn_dict = await ctx.run("baml_turn", call_baml)
    agent_reply = turn_dict.get("agent_reply", "")
    pick = turn_dict.get("pick") or {"action": "NoPick"}
    action = str(pick.get("action") or "NoPick")

    # 3. Apply the pick through the SERVER-SIDE enforcement funnel.
    refusal = None
    applied = None
    if action == "FocusSubject":
        subj = str(pick.get("subject_uri") or "")
        try:
            si.validate_pick(subj, subjects, key="uri")  # can't focus an unseen subject
            focused_subject = subj
        except si.PickRefused as e:
            refusal = str(e)
    elif action == "AddSpoStep":
        # Recompute verbs for the EXACT proposed subject, so the verb is checked against
        # that subject's eligibility, never a stale/other set (defense-in-depth).
        subj = str(pick.get("subject_uri") or "")
        try:
            si.validate_pick(subj, subjects, key="uri")

            async def verbs_for_pick():
                return si.authorized_verbs(subj, workflow_domain=state.classification,
                                           engine_o_url=_ENGINE_O_URL,
                                           on_behalf_of=caller_email)

            fresh_verbs = await ctx.run("verbs_for_pick", verbs_for_pick)
            applied = si.apply_pick(state, pick, authorized_subjects=subjects,
                                    authorized_verbs=fresh_verbs, authorized_audiences=audiences,
                                    authorized_capabilities=capabilities)
        except (si.PickRefused, ValueError) as e:
            refusal = str(e)
    else:
        try:
            applied = si.apply_pick(state, pick, authorized_subjects=subjects,
                                    authorized_verbs=verbs, authorized_audiences=audiences,
                                    authorized_capabilities=capabilities)
        except (si.PickRefused, ValueError) as e:
            refusal = str(e)

    # 4. Termination = the definition VALIDATES (server-side, not an LLM flag).
    definition, gaps = si.try_finalize(state)
    definition_yaml = si.emit_definition_yaml(definition) if definition else None

    # 5. Persist durable state for the next turn.
    reply_suffix = f" (refused: {refusal})" if refusal else ""
    ctx.set("state", state.stored())
    ctx.set("history", f"{chat_history}\nUser: {user_msg}\nAgent: {agent_reply}{reply_suffix}")
    ctx.set("focused_subject", focused_subject)

    return {
        "agent_reply": agent_reply,
        "refusal": refusal,                       # set iff a pick was rejected out-of-set
        "applied_step": applied,                  # the step appended this turn, or null
        "focused_subject": focused_subject,
        "gaps": gaps,                             # what's still missing to validate
        "is_complete": definition is not None,    # true when the definition VALIDATES
        "definition_yaml": definition_yaml,       # the file a HUMAN commits (Decision C)
        "partial_definition": state._assemble(),
    }


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------
from contextlib import asynccontextmanager
import logging

logger = logging.getLogger("RestateAnalyst")

# Engine self-registration for the predicate-graph routing layer
# (iagent ADR-0004 Step D.1). Opt-in via MESH_REGISTER_ON_STARTUP; the helper
# logs a clear "skipping" message when disabled or when DataHub creds are
# missing, and never crashes the engine. Engine A is the first hardcoded
# engine to register; the others (E, DA, W, etc.) follow the same call
# pattern when D.1 propagates.
try:
    from utils.mesh_registration import engine_mint, register_engine_to_mesh
except ImportError:
    from agent_fleet.utils.mesh_registration import engine_mint, register_engine_to_mesh


# ---------------------------------------------------------------------------
# REGISTRY STARTUP INVARIANT — shipped is not registered
# ---------------------------------------------------------------------------
# THE CLASS, from two witnessed exhibits: an artifact arriving in the pod proves NOTHING about the
# runtime knowing it exists.
#   1. definitions present in the image, registry directory empty;
#   2. `AutonomousReview` present in the image and ABSENT from Restate's `deployments list` — every
#      workflow_send would have failed as service-not-found, and the phase-1.3 witness would have
#      MEASURED A REGISTRATION GAP WHILE LOOKING LIKE A ROUTING FAILURE. That misattribution is
#      this invariant's whole justification.
#
# Only the DEFINITION half is asserted here. The service half needs Restate's admin API, which is a
# different process — asserting it at startup would make this engine's boot depend on Restate being
# up, converting a deploy check into a liveness coupling. It is a DEPLOY STEP instead:
# `tests/sandbox_e2e/_probe_registered_services.py`.
#
# FAILS LOUD, NEVER DEGRADES. A missing definition means a workflow that can be TRIGGERED but not
# RUN — the trigger succeeds, the runner raises at first use, and the failure surfaces far from its
# cause. Refusing to boot is the honest alternative, and it surfaces at deploy time where the fix is.
# THE SAFETY PAIR IS DERIVED FROM THE TABLE, NOT LISTED BESIDE IT. `SafetyAcceptance` can be
# asked to run whichever definition `safety_acceptance_selection` names, so a hand-written list
# here would be a SAMPLE of the reachable set — and a tailoring that pointed a level at a third
# definition would ship an unloadable route with this invariant still green. Reading the table's
# own `then` values is the enumerate-before-asserting rule applied to the only register that
# knows. Degrades to the static pair if the table cannot be composed, because refusing to boot
# over an unreadable OVERLAY would take the whole engine down for a domain concern — and the
# selector itself refuses loudly at first use, which is the failure that belongs to that gap.
def _expected_definitions() -> tuple[str, ...]:
    static = ("grouped_review", "autonomous_review")
    try:
        try:
            import acceptance_selection  # type: ignore[no-redef]
        except ImportError:
            from agent_fleet.restate_analyst import acceptance_selection
        targets = acceptance_selection.selectable_definitions()
    except Exception as exc:  # noqa: BLE001 — see the comment above
        logger.warning(
            "could not derive the safety acceptance definitions from the decision table (%s: "
            "%s) — the boot invariant covers only %s. SafetyAcceptance will refuse loudly at "
            "first use if the table is still unreadable then.",
            type(exc).__name__, exc, static,
        )
        return static
    return static + targets


_EXPECTED_DEFINITIONS = _expected_definitions()


def _assert_definitions_registered() -> None:
    """Every definition this engine can be asked to run must be loadable BY NAME, at boot."""
    try:
        from workflow_definition import get_workflow_definition  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover — import path differs by runtime
        from agent_fleet.restate_analyst.workflow_definition import get_workflow_definition

    missing = []
    for wf_id in _EXPECTED_DEFINITIONS:
        try:
            get_workflow_definition(wf_id)
        except Exception as exc:  # noqa: BLE001
            missing.append(f"{wf_id} ({type(exc).__name__}: {exc})")
    if missing:
        raise RuntimeError(
            "REGISTRY INVARIANT FAILED — expected workflow definition(s) not loadable by name: "
            + "; ".join(missing)
            + ". The image shipped them or it did not; either way this engine can be asked to run a "
              "process it cannot load, so it refuses to start rather than fail at first use, far "
              "from the cause."
        )
    logger.info("registry invariant OK — definitions loadable by name: %s",
                ", ".join(_EXPECTED_DEFINITIONS))


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    # Boot Sequence
    logger.info("Initializing Engine A: Late Binding enabled (JIT Tool Injection).")

    # SHIPPED IS NOT REGISTERED — assert before advertising anything to the mesh, so a pod that
    # cannot run its own processes never becomes a routing target.
    _assert_definitions_registered()

    # Register as typed predicate edges in the mesh routing graph.
    #
    # Per ADR-0017, Engine A advertises one registration per question
    # shape it handles, each with a specific output_uri. Same pod, same
    # endpoint URL, six distinct verb edges in the predicate graph. The
    # inbound mesh task envelope carries the routed verb so this engine's
    # handler can select the per-verb prompt block and echo the matching
    # output_uri in the response.
    #
    # The pre-existing `mesh:analyzeWithCodeAgent` registration (with
    # output_uri `mesh:AgentResponse`) is retained at the end of this
    # block as a fallback for queries that don't match any specific verb's
    # synonyms. It is scheduled for removal once the audit table shows
    # the specific verbs cover the observed query distribution (ADR-0017
    # §1 open item).
    _engine_a_endpoint = os.getenv(
        "ENGINE_A_PUBLIC_URL",
        "http://iagent-engine-a:8081/analyze",
    )
    _engine_a_domains = ["MAINTENANCE", "MANUFACTURING", "SUSTAINMENT", "DATA_ENGINEERING"]

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_lookup_ownership",
        description=(
            "Answers who owns a specific dataset, dashboard, or chart in "
            "the DataHub catalog. Returns the owner identity (email, team) "
            "and the ownership timestamp. Does NOT walk lineage or inspect "
            "schema — use mesh:traceLineage or mesh:findSchema for those."
        ),
        verb="mesh:lookupOwnership",
        capability="metadata-catalog",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#OwnershipFact",
        verb_synonyms=[
            "who owns", "owner of", "ownership of",
            "list assets owned by", "who is responsible for",
            "owning team for", "who maintains",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_trace_lineage",
        description=(
            "Walks the upstream/downstream lineage graph from a named "
            "asset in DataHub. Returns the full lineage chain or topology, "
            "recursively traversing until the upstream-empty source-of-"
            "truth node is reached. Use this for 'what feeds X' or 'what "
            "is the source of truth for X' questions."
        ),
        verb="mesh:traceLineage",
        capability="metadata-catalog",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#LineageTopology",
        verb_synonyms=[
            "what is the lineage", "lineage of",
            "source of truth", "raw source of",
            "what feeds", "upstream of", "trace lineage",
            "underlying source systems", "raw tables behind",
        ],
        # ADR-0008 follow-up: explicitly repel catalog-enumeration phrasings.
        # The 5fee663d run scored this verb at 0.71 for "what tables do
        # you have" against the BM25 lexical match on "what" and "tables"
        # in the synonyms / description. Adding anti-synonyms drops the
        # BM25 score via Engine O's _anti_synonym_overlap re-rank so
        # mesh:enumerateCatalog (the right verb) wins the ranking.
        verb_anti_synonyms=[
            "what tables do you have", "what datasets do you have",
            "list tables", "list datasets", "list dashboards",
            "show me the catalog", "show all tables",
            "what's in the warehouse", "what's in the catalog",
            "enumerate catalog", "browse catalog",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_assess_impact",
        description=(
            "Identifies the set of downstream assets impacted by a change "
            "to a named asset. Walks the downstream lineage graph and "
            "returns the blast-radius set: which dashboards, datasets, "
            "and charts depend on this asset and would be affected if it "
            "changed schema or broke."
        ),
        verb="mesh:assessImpact",
        capability="metadata-catalog",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#ImpactSet",
        verb_synonyms=[
            "downstream impact", "what breaks if",
            "what is impacted by", "blast radius",
            "consumers of", "what depends on",
            "downstream of", "if X changes what breaks",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_find_schema",
        description=(
            "Returns the column schema of a named dataset in DataHub: "
            "field names, data types, and field descriptions. Use this "
            "for 'what columns does X have' or 'what is the schema of X' "
            "questions. Does NOT return row data — that's Engine DA's job."
        ),
        verb="mesh:findSchema",
        capability="metadata-catalog",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#SchemaDescription",
        verb_synonyms=[
            "what columns", "schema of", "data types",
            "fields of", "column descriptions",
            "what fields does", "describe schema",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_check_freshness",
        description=(
            "Reports the last-updated timestamp of a named dataset and "
            "compares it against an SLA or staleness threshold if "
            "provided. Use this for 'when was X last updated', 'is X "
            "stale', or freshness-SLA questions."
        ),
        verb="mesh:checkFreshness",
        capability="metadata-catalog",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#FreshnessReport",
        verb_synonyms=[
            "when was last updated", "last updated",
            "freshness", "is it stale", "data freshness",
            "how recent is", "is the data current",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_filter_by_tag",
        description=(
            "Returns datasets, dashboards, or charts matching a given tag "
            "in the DataHub catalog, optionally composed with a secondary "
            "condition (e.g. tagged X AND exposed to a downstream "
            "dashboard, tagged Y AND owned by team Z). Handles PII-"
            "exposure audits, sensitive-data compliance checks, and any "
            "other tag-conditional asset query. Composes the cross-"
            "feature predicate: tag-match AND optional-condition-check."
        ),
        verb="mesh:filterByTag",
        capability="metadata-catalog",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#TagFilterResult",
        verb_synonyms=[
            "tagged", "datasets tagged", "assets tagged",
            "filter by tag", "find assets with tag",
            "tagged pii", "pii datasets", "pii exposure",
            "compliance audit", "pii audit", "sensitive data exposed",
            "what pii is exposed", "pii datasets in dashboards",
            "datasets tagged X exposed to", "assets tagged X owned by",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_describe_asset",
        description=(
            "Returns a structured profile of a named asset in the DataHub "
            "catalog: owner, tags, domain, description, last-updated "
            "timestamp, and a high-level summary. Use this for general "
            "'tell me about X' or 'describe X' questions where the user "
            "wants an overview rather than a specific attribute. For "
            "single-attribute lookups (owner only, schema only, freshness "
            "only), the more specific verbs rank higher."
        ),
        verb="mesh:describeAsset",
        capability="metadata-catalog",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#AssetProfile",
        verb_synonyms=[
            "describe", "describe dataset", "describe dashboard",
            "tell me about", "profile of", "summarize",
            "what is", "overview of", "asset profile",
            "give me the rundown on", "summary of",
        ],
        # ADR-0008 follow-up: repel multi-asset / catalog-listing phrasings.
        # describeAsset is single-asset by contract; questions framed as
        # "list / show all / what tables" are asking for the enumeration
        # verb, not a single-asset profile.
        verb_anti_synonyms=[
            "list all", "show all", "what tables do you have",
            "what datasets do you have", "enumerate", "catalog listing",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )


    # ── idp:Column COVERAGE — the half of STEP0's coordinated change that never shipped ──
    #
    # STEP0_IDP_BUILD_SPEC.md deleted Table/Column/Pipeline/Job from Weaviate in June
    # because they "intercept queries they can't serve", and said the retirement "gets
    # undone in the same coordinated change as the verb migration extension to these
    # subjects." The undo happened — all six classes are in the pool today — and the
    # migration did not. Measured on sandbox 2026-08-15: idp:Column took 48% of catalog
    # probes and returned no_compatible_verbs on every one. The subject GROUNDED and the
    # instance path FIRED; the query died after everything upstream worked.
    #
    # "Verbs follow questions" (the ProcedureStep ruling in neo4j_expert/main.py:112-140):
    # when a resolver picks a DEFENSIBLE class that no verb serves, and the engine CAN
    # answer it, the engine declares a second registration. NOT a TTL change — subclassing
    # Column under Dataset would be semantically wrong AND would hand it enumerateCatalog
    # and checkFreshness, which are meaningless on a column.
    #
    # Engine A can serve these: `search_datahub` returns `columns:` on every asset and
    # accepts DataHub's SCHEMA_FIELD entity type, so column questions have a real answer
    # path rather than an advertised-but-unreachable one.
    #
    # NOT registered here, deliberately: enumerateCatalog and checkFreshness (set-level /
    # table-level, meaningless per column), filterByTag (a set operation), analyzeDataset
    # (Engine DA's query_datahub_asset takes a DATASET urn; a column urn would advertise a
    # read that cannot execute). A value query that resolves to Column is a SELECTION
    # defect, not a coverage one — see deterministic-decisions-made-by-llm.

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_find_schema_column",
        # DESCRIPTION IS BYTE-IDENTICAL TO THE PRIMARY, AND MUST STAY THAT WAY.
        # BAML's TypeBuilder dedupes enum values by NAME: when two candidate rows
        # share a verb_iri and disagree on description, the last one added wins and
        # the others are silently lost — and the LLM then REFUSES the subject whose
        # description got dropped ("operates on X, but subject is Y"). Engine E hit
        # exactly this with its ProcedureStep registration. The description is about
        # WHAT THE VERB DOES, never which subject path reached it.
        description=(
            "Returns the column schema of a named dataset in DataHub: "
            "field names, data types, and field descriptions. Use this "
            "for 'what columns does X have' or 'what is the schema of X' "
            "questions. Does NOT return row data — that's Engine DA's job."
        ),
        verb="mesh:findSchema",
        capability="metadata-catalog",
        # SECOND SUBJECT: a specific column's TYPE.
        # Authorised by idp_extension.ttl's own Column definition — "Queries about a
        # specific column's type, lineage, quality, or downstream consumers target
        # this class" — not by taste. idp:Column hangs off prov:Entity, NOT
        # idp:Dataset, and the compat-walk only CLIMBS, so nothing reaches it
        # sideways. Measured 2026-08-15: Column intercepted 48% of catalog probes
        # with ZERO compatible verbs.
        input_uri="http://invincible-agent/idp#Column",
        output_uri="http://invincible-agent/mesh#SchemaDescription",
        verb_synonyms=[
            "what columns", "schema of", "data types",
            "fields of", "column descriptions",
            "what fields does", "describe schema",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_trace_lineage_column",
        # DESCRIPTION IS BYTE-IDENTICAL TO THE PRIMARY, AND MUST STAY THAT WAY.
        # BAML's TypeBuilder dedupes enum values by NAME: when two candidate rows
        # share a verb_iri and disagree on description, the last one added wins and
        # the others are silently lost — and the LLM then REFUSES the subject whose
        # description got dropped ("operates on X, but subject is Y"). Engine E hit
        # exactly this with its ProcedureStep registration. The description is about
        # WHAT THE VERB DOES, never which subject path reached it.
        description=(
            "Walks the upstream/downstream lineage graph from a named "
            "asset in DataHub. Returns the full lineage chain or topology, "
            "recursively traversing until the upstream-empty source-of-"
            "truth node is reached. Use this for 'what feeds X' or 'what "
            "is the source of truth for X' questions."
        ),
        verb="mesh:traceLineage",
        capability="metadata-catalog",
        # SECOND SUBJECT: a specific column's LINEAGE ('what feeds the revenue column').
        # Authorised by idp_extension.ttl's own Column definition — "Queries about a
        # specific column's type, lineage, quality, or downstream consumers target
        # this class" — not by taste. idp:Column hangs off prov:Entity, NOT
        # idp:Dataset, and the compat-walk only CLIMBS, so nothing reaches it
        # sideways. Measured 2026-08-15: Column intercepted 48% of catalog probes
        # with ZERO compatible verbs.
        input_uri="http://invincible-agent/idp#Column",
        output_uri="http://invincible-agent/mesh#LineageTopology",
        verb_synonyms=[
            "what is the lineage", "lineage of",
            "source of truth", "raw source of",
            "what feeds", "upstream of", "trace lineage",
            "underlying source systems", "raw tables behind",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_assess_impact_column",
        # DESCRIPTION IS BYTE-IDENTICAL TO THE PRIMARY, AND MUST STAY THAT WAY.
        # BAML's TypeBuilder dedupes enum values by NAME: when two candidate rows
        # share a verb_iri and disagree on description, the last one added wins and
        # the others are silently lost — and the LLM then REFUSES the subject whose
        # description got dropped ("operates on X, but subject is Y"). Engine E hit
        # exactly this with its ProcedureStep registration. The description is about
        # WHAT THE VERB DOES, never which subject path reached it.
        description=(
            "Identifies the set of downstream assets impacted by a change "
            "to a named asset. Walks the downstream lineage graph and "
            "returns the blast-radius set: which dashboards, datasets, "
            "and charts depend on this asset and would be affected if it "
            "changed schema or broke."
        ),
        verb="mesh:assessImpact",
        capability="metadata-catalog",
        # SECOND SUBJECT: a column's DOWNSTREAM CONSUMERS ('which dashboards use the orders.amount column').
        # Authorised by idp_extension.ttl's own Column definition — "Queries about a
        # specific column's type, lineage, quality, or downstream consumers target
        # this class" — not by taste. idp:Column hangs off prov:Entity, NOT
        # idp:Dataset, and the compat-walk only CLIMBS, so nothing reaches it
        # sideways. Measured 2026-08-15: Column intercepted 48% of catalog probes
        # with ZERO compatible verbs.
        input_uri="http://invincible-agent/idp#Column",
        output_uri="http://invincible-agent/mesh#ImpactSet",
        verb_synonyms=[
            "downstream impact", "what breaks if",
            "what is impacted by", "blast radius",
            "consumers of", "what depends on",
            "downstream of", "if X changes what breaks",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_describe_asset_column",
        # DESCRIPTION IS BYTE-IDENTICAL TO THE PRIMARY, AND MUST STAY THAT WAY.
        # BAML's TypeBuilder dedupes enum values by NAME: when two candidate rows
        # share a verb_iri and disagree on description, the last one added wins and
        # the others are silently lost — and the LLM then REFUSES the subject whose
        # description got dropped ("operates on X, but subject is Y"). Engine E hit
        # exactly this with its ProcedureStep registration. The description is about
        # WHAT THE VERB DOES, never which subject path reached it.
        description=(
            "Returns a structured profile of a named asset in the DataHub "
            "catalog: owner, tags, domain, description, last-updated "
            "timestamp, and a high-level summary. Use this for general "
            "'tell me about X' or 'describe X' questions where the user "
            "wants an overview rather than a specific attribute. For "
            "single-attribute lookups (owner only, schema only, freshness "
            "only), the more specific verbs rank higher."
        ),
        verb="mesh:describeAsset",
        capability="metadata-catalog",
        # SECOND SUBJECT: the generic 'tell me about this column'.
        # Authorised by idp_extension.ttl's own Column definition — "Queries about a
        # specific column's type, lineage, quality, or downstream consumers target
        # this class" — not by taste. idp:Column hangs off prov:Entity, NOT
        # idp:Dataset, and the compat-walk only CLIMBS, so nothing reaches it
        # sideways. Measured 2026-08-15: Column intercepted 48% of catalog probes
        # with ZERO compatible verbs.
        input_uri="http://invincible-agent/idp#Column",
        output_uri="http://invincible-agent/mesh#AssetProfile",
        verb_synonyms=[
            "describe", "describe dataset", "describe dashboard",
            "tell me about", "profile of", "summarize",
            "what is", "overview of", "asset profile",
            "give me the rundown on", "summary of",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_enumerate_catalog",
        description=(
            "Returns a flat list of data assets (tables, datasets, "
            "dashboards) in the DataHub catalog, optionally scoped by "
            "tier (bronze/silver/gold), domain, or platform. Use this "
            "for catalog-enumeration questions where the user has no "
            "specific asset in mind and wants to see what is available: "
            "'what tables do you have', 'list datasets', 'show me the "
            "catalog', 'what's in the warehouse'. Does NOT walk lineage, "
            "inspect schema, or describe any single asset — use the "
            "asset-specific verbs for those. Outputs CatalogListing "
            "which renders as a flat KNOWLEDGE_DOCUMENT panel, NOT a "
            "lineage topology graph."
        ),
        verb="mesh:enumerateCatalog",
        capability="metadata-catalog",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#CatalogListing",
        verb_synonyms=[
            "what tables do you have",
            "what datasets do you have",
            "what data do you have",
            "list tables", "list datasets", "list dashboards",
            "list all tables", "list all datasets",
            "show all tables", "show all datasets",
            "show me the catalog", "show me what's available",
            "show me what's in datahub",
            "what's in the warehouse", "what's in the catalog",
            "what assets are available", "what data is available",
            "enumerate catalog", "catalog listing",
            "all tables in", "all datasets in",
            "browse catalog", "browse datasets",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",
    )

    # --- Fallback: generic catalog-Q&A verb (ADR-0017 transition window). ---
    # Retained for queries that don't match any specific verb's synonyms.
    # The router scores the specific verbs higher when their synonyms hit;
    # everything else falls through to this entry. Scheduled for removal
    # per ADR-0017 §1 open item.
    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_restate_analyst",
        description=(
            "Metadata analysis engine. Answers questions ABOUT datasets, "
            "dashboards, and charts in the DataHub catalog: who owns what, "
            "what feeds what (lineage), when was X last updated, what "
            "columns does Y have, which assets are tagged PII, what breaks "
            "if Z's schema changes. Searches the catalog via DataHub, "
            "follows lineage by chaining queries. Does NOT read the "
            "underlying rows of any dataset — that's a separate engine."
        ),
        verb="mesh:analyzeWithCodeAgent",
        capability="none",
        capability_reason="the general fallback; it serves no named capability",
        input_uri="http://invincible-agent/mesh#AgentTask",
        output_uri="http://invincible-agent/mesh#AgentResponse",
        verb_synonyms=[
            "catalog question", "metadata question",
            "who owns", "list assets owned by",
            "what is the lineage", "source of truth",
            "downstream impact", "what breaks if",
            "when was last updated", "freshness", "is it stale",
            "what columns", "schema of", "data types",
            "tagged pii", "compliance audit", "ownership audit",
            "describe dataset", "investigate metadata",
        ],
        endpoint_url=_engine_a_endpoint,
        owner_persona="DATA_STEWARD",
        domains=_engine_a_domains,
        cost_class="slow",  # smolagents loops are not cheap
    )

    # ---------------------------------------------------------------------
    # PCN/PDN disposition — the FIRST sustainment verb to wake.
    #
    # setup/ontologies/pcn_extension.ttl deliberately declared the pcn
    # subject CLASSES but registered NO disposition verbs, with the standing
    # rule: "they wake per-endpoint as each serving endpoint becomes real
    # (registering a verb against a stub endpoint would recreate a dead-end
    # menu)." That precondition is now met — ReviewStarter.start_review
    # is live and PROVEN end-to-end (the five-beats loop: notice -> batch ->
    # grouped review -> approve -> fan-out -> dispatch + state). So we wake
    # exactly one verb, bound to that real endpoint.
    #
    # input_uri is the PARENT pcn:SustainmentNotice, so find_compatible_verbs
    # offers it for both concrete subclasses (PCN, PDN) via the subClassOf
    # walk — one edge, whole-family coverage. This adds ZERO menu/UI code:
    # the SPO interview sources its menu from these verb edges, so registering
    # here is the entire change — the proof of the sourced-menu design.
    #
    # endpoint_url points at the real Restate ingress for start_review (NOT a
    # stub, NOT the /analyze LLM handler which can't drive a deterministic
    # workflow). The router->start_review payload adapter is the dispatch
    # concern of a later window; end-to-end invocation is already proven
    # directly. First user of ADR-0008 verb_anti_synonyms: repel pure-lookup
    # intents ("what does the notice say") so a read never routes to an action.
    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET"),
        name="engine_a_propose_disposition",
        description=(
            "Starts a grouped disposition review for a sustainment notice "
            "(PCN/PDN): composes the notice's affected parts into a server-"
            "authored batch under the current disposition ruleset, proposes a "
            "disposition per part (dispatch-to-qualification / last-time-buy / "
            "alternate-sourcing / archive), and opens ONE human review that, "
            "on approval, fans out per-part dispatch tasks. Use this to ACT on "
            "a notice; it does not merely describe one."
        ),
        verb="mesh:proposeDisposition",
        capability="sustainment",
        input_uri="http://internal/sustainment/pcn#SustainmentNotice",
        output_uri="http://invincible-agent/mesh#DispositionReview",
        verb_synonyms=[
            "propose disposition", "propose dispositions", "disposition review",
            "review the affected parts", "review dispositions",
            "what should we do about this notice", "act on the notice",
            "act on the PCN", "handle the PDN", "process the change notice",
            "disposition the parts", "start disposition review",
        ],
        verb_anti_synonyms=[
            "what does the notice say", "show the notice details",
            "list the affected parts", "who owns this part",
            "when was the notice issued", "summarize the notice",
        ],
        endpoint_url=os.getenv(
            "PCN_REVIEW_STARTER_URL",
            "http://iagent-restate:8080/ReviewStarter/start_review",
        ),
        owner_persona="SUSTAINMENT_ENGINEER",
        domains=["SUSTAINMENT"],
        cost_class="slow",
        requires_human_approval=True,  # the grouped review is HITL by design
    )

    yield

    # Teardown Sequence
    logger.info("Shutting down Engine A...")

from fastapi import Depends
# TRANSPORT AUTH (OBSERVE). One implementation, from the mesh membership package: validate
# whatever arrives, log the caller posture per request, REFUSE NOTHING until
# REQUIRE_TRANSPORT_AUTH flips. The announcement is the pre-positioned string the contract
# phase's fresh-deploy test asserts against — an engine that takes the dependency but loses
# the announcement has a real posture the gauge cannot read.
from iagent_mesh.transport_auth import CallerIdentity  # noqa: F401 — route annotation
from iagent_mesh.transport_auth import announce as _announce_transport_auth
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth
_announce_transport_auth(component="engine-a")


def _restate_error_message(resp) -> str:
    """Best-effort human-readable reason out of a Restate handler refusal.

    A TerminalError surfaces as JSON with a `message`, but the shape is not a contract
    we own, so every failure mode falls back to something a reader can act on rather
    than to an empty string. An error surface that degrades to silence is the reporter
    failing louder than what it reports — the one place a fallback must not be tidy.
    """
    try:
        body = resp.json()
    except Exception:
        return (resp.text or "").strip()[:500] or f"refused with {resp.status_code}"
    if isinstance(body, dict):
        for k in ("message", "detail", "error"):
            v = body.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return str(body)[:500]
# Announced beside the transport posture, deliberately: both are "what will this pod refuse, and
# did anyone decide it?" A disabled route whose disabling is only visible by calling it is the
# unobservable-flag defect.
logger.info(_workflow_start_posture_line())
app = FastAPI(
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("engine-a"))],
    title="Engine A — Restate Analyst",
    description=(
        "Durable analyst agent powered by Restate + HuggingFace Smolagents. "
        "Resolves ontology context via Engine O before analysis."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

try:  # pragma: no cover - import path differs by runtime
    from utils.process_log import ProcessLog  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.process_log import ProcessLog
app.add_middleware(ProcessLog)  # last, so outermost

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
_mount_version(app, "engine-a")


# ---------------------------------------------------------------------------
# Restate Virtual Object — DagsterRunTracker
# ---------------------------------------------------------------------------
# Lives in a sibling module so its handler logic can be unit-tested without
# importing the rest of this file (which pulls in smolagents / baml_client).
# Try/except needed because the container Dockerfile flattens this directory
# into /app/ (so the sibling is at /app/dagster_run_tracker.py without the
# `agent_fleet.restate_analyst.` prefix), while dev runs import via the
# full package path.
try:
    from dagster_run_tracker import run_tracker  # noqa: E402  — container path
except ImportError:
    from agent_fleet.restate_analyst.dagster_run_tracker import (  # noqa: E402
        run_tracker,
    )

# DispatchItem — the per-item PCN/PDN dispatch driver (two-write convergence, keyed by notice x
# part). Same flatten-the-dir import dance as run_tracker so the container path (/app/dispatch_driver.py)
# and the dev package path both resolve.
try:
    from dispatch_driver import _fail_terminal_on_4xx, dispatch_item  # noqa: E402  — container path
except ImportError:
    from agent_fleet.restate_analyst.dispatch_driver import (  # noqa: E402
        _fail_terminal_on_4xx,
        dispatch_item,
    )

# GroupedReview — the grouped-review orchestrator (register 1 HumanTask, suspend, fan out N on an
# ACCEPTED decision). Same flatten-the-dir import dance.
try:
    from grouped_review_workflow import grouped_review  # noqa: E402  — container path
except ImportError:
    from agent_fleet.restate_analyst.grouped_review_workflow import (  # noqa: E402
        grouped_review,
    )

# AutonomousReview — workflow 2's host (ADR-0034 phase 1.3). The SIBLING of GroupedReview: same
# runner, same executor, one step different. Registered unconditionally because reachability is not
# the same as liveness — nothing routes here until the trust table promotes a format, and even then
# the dispatch step denies until `mesh:dispatchDispositions` is granted at the ceremony.
try:
    from autonomous_review_workflow import autonomous_review  # noqa: E402  — container path
except ImportError:
    from agent_fleet.restate_analyst.autonomous_review_workflow import (  # noqa: E402
        autonomous_review,
    )

# ReviewStarter — the explicit entry that composes a notice into a running grouped review.
try:
    from review_starter import review_starter  # noqa: E402  — container path
except ImportError:
    from agent_fleet.restate_analyst.review_starter import (  # noqa: E402
        review_starter,
    )

# SafetyAcceptance — the `review_request` consumer (R-076). Reads the level off the draft's
# request, asks `safety_acceptance_selection` which definition opens an acceptance at that level,
# and runs THAT one. Registered unconditionally for the same reason AutonomousReview is:
# reachability is not liveness, and a service that exists only once something routes to it is a
# service nobody can probe before the first hazard needs it.
try:
    from safety_acceptance_workflow import safety_acceptance  # noqa: E402  — container path
except ImportError:
    from agent_fleet.restate_analyst.safety_acceptance_workflow import (  # noqa: E402
        safety_acceptance,
    )

# WorkflowRunner + CaseEpisode — ADR-0039's case runner: select at trigger, chain at termination,
# every definition its own instance. Generic: what it runs is entirely triggers, decision tables
# and definitions under policy/. Registered unconditionally, for the reason SafetyAcceptance is.
try:
    from workflow_runner import case_episode, task_opened, workflow_runner  # noqa: E402  — container path
except ImportError:
    from agent_fleet.restate_analyst.workflow_runner import (  # noqa: E402
        case_episode,
        task_opened,
        workflow_runner,
    )

# Mount the Restate SDK so it handles /restate/* routes
app.mount("/restate", restate.app(services=[analyst_service, bpmn_workflow, process_interviewer_service, process_interviewer_v2_service, run_tracker, dispatch_item, grouped_review, autonomous_review, review_starter, safety_acceptance, workflow_runner, case_episode]))


# ---------------------------------------------------------------------------
# Request model for the proxy endpoint
# ---------------------------------------------------------------------------
class AnalyzeRequest(BaseModel):
    """Proxy request model — mirrors AgentTask."""
    task_description: str
    dataset_id: str
    semantic_context: dict | None = None


# ---------------------------------------------------------------------------
# POST /analyze — proxy route for Dagster
# ---------------------------------------------------------------------------
@app.post("/analyze")
async def analyze_proxy(request: Request) -> JSONResponse:
    """Proxy that forwards incoming requests to the Restate AnalystService.

    Dagster (and other external callers) POST to ``/analyze`` with an
    ``AgentTask`` JSON body. This route forwards the payload to the Restate Ingress
    at /{ServiceName}/{MethodName} for durable execution.
    """
    # BODY PARSE IS ITS OWN FAILURE, NAMED SEPARATELY. This was inside the try below, so an
    # empty or malformed body raised JSONDecodeError, hit the bare `except Exception`, and
    # came back as a 502 reading "Restate proxy call failed" — a caller defect wearing a
    # downstream outage's clothes, which sends the next person to debug Restate. The Dagster
    # trigger asset posted no body at all and had produced exactly that reading.
    try:
        payload = await request.json()
    except Exception as exc:
        return JSONResponse(
            content={
                "status": AgentStatus.FAILED.value,
                "summary": (
                    f"/analyze requires a JSON AgentTask body (task_description, dataset_id); "
                    f"could not parse one: {exc}"
                ),
                "extracted_metrics": {},
            },
            status_code=400,
        )

    try:
        # Inject the incoming request Authorization into the Restate payload
        auth_header = request.headers.get("Authorization")
        if auth_header:
            payload["user_jwt"] = auth_header
            
        import uuid
        trace_id = request.headers.get("X-Trace-Id") or str(uuid.uuid4())
        payload["trace_id"] = trace_id
        # Session id groups a conversation's traces into one Langfuse Session (ADR-0038);
        # cortex-ui mints one per sitting in the same interceptor as X-Trace-Id. Adopted
        # like the trace id so it reaches the boundary emit as request["session_id"].
        session_id = request.headers.get("X-Session-Id")
        if session_id:
            payload["session_id"] = session_id

        resp = await run_engine(request, RUN_SETTINGS, ingress=RESTATE_INGRESS_URL,
                                service="AnalystService", handler="analyze", payload=payload)
        # Bubble up the exact response and status code from Restate
        return JSONResponse(
            status_code=resp.status_code,
            content=resp.json() if resp.text else {}
        )
    except RunGivenUp as exc:
        return JSONResponse(
            content={"status": AgentStatus.FAILED.value, "summary": str(exc), "extracted_metrics": {}},
            status_code=exc.status,
        )
    except Exception as exc:
        print(f"DEBUG: Restate proxy call failed for AnalystService: {exc}")
        return JSONResponse(
            content={
                "status": AgentStatus.FAILED.value,
                "summary": f"Restate proxy call failed: {exc}",
                "extracted_metrics": {},
            },
            status_code=502,
        )


# ---------------------------------------------------------------------------
# BPMN Workflow request models
# ---------------------------------------------------------------------------
class WorkflowStartRequest(BaseModel):
    """Request to start a BPMN workflow run."""
    workflow_id: str
    tasks: list[dict]
    # Initiator JWT — threaded into the run so service tasks can authenticate to
    # gated engines (and hit real Topaz denials) and UserTasks can register their
    # HumanTask against cortex-bff. Optional (empty = unauthenticated internal run).
    user_jwt: str = ""


class ApprovalRequest(BaseModel):
    """Request to approve (or reject) a paused UserTask."""
    status: str = "APPROVED"
    comments: str = ""


# ---------------------------------------------------------------------------
# POST /workflow/start — kick off a BPMN workflow
# ---------------------------------------------------------------------------
@app.post("/workflow/start")
async def start_workflow(req: WorkflowStartRequest) -> JSONResponse:
    """Start a new BPMN workflow execution via Restate.

    DISABLED BY DEFAULT since 2026-08-11 — see `ENABLE_WORKFLOW_START` above and
    `docs/plans/endpoint-gating-undeclared-routes-recommendation.md`. Sends the task list to the
    BPMNWorkflowRunner's ``run`` handler; the workflow_id is the Restate workflow key.
    """
    if not ENABLE_WORKFLOW_START:
        # 410 GONE, NOT 404. A 404 is indistinguishable from a routing mistake, a bad ingress or
        # a typo — it would send a caller hunting the wrong problem. 410 says "this existed, it
        # was withdrawn on purpose", and the body names WHO decided, WHY, and HOW TO UNDO IT.
        #
        # This is the verify-then-disable pair's second half: verification bounds the risk of
        # disabling, and a self-explaining refusal bounds the cost of having been WRONG about it.
        logger.warning(
            "/workflow/start called while DISABLED (workflow_id=%r) — the cross-repo sweep found "
            "zero consumers, so this call is either a new consumer or the sweep missed one; "
            "set ENABLE_WORKFLOW_START=true to restore and re-open the disposition",
            req.workflow_id,
        )
        return JSONResponse(
            status_code=410,
            content={
                "error": "workflow/start is disabled",
                "reason": (
                    "Ruled DISABLE after a 5-of-5-repo consumer sweep found zero consumers "
                    "(cortex-ui is a static SPA with no server-side origin). An ungated action "
                    "route with no consumer is withdrawn rather than classified."
                ),
                "decision": "docs/plans/endpoint-gating-undeclared-routes-recommendation.md",
                "re_enable": "set ENABLE_WORKFLOW_START=true",
                "if_you_are_a_real_consumer": (
                    "the sweep was wrong — say so on the packet above; do not silently re-enable "
                    "in one environment, because that recreates the undeclared-route state"
                ),
            },
        )
    try:
        resp = requests.post(
            f"{RESTATE_INGRESS_URL}/BPMNWorkflowRunner/{req.workflow_id}/run",
            json={"workflow_id": req.workflow_id, "tasks": req.tasks,
                  "user_jwt": req.user_jwt},
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        resp.raise_for_status()
        return JSONResponse(
            content={"message": f"Workflow '{req.workflow_id}' started", "workflow_id": req.workflow_id},
            status_code=202,
        )
    except requests.RequestException as exc:
        return JSONResponse(
            content={"error": f"Failed to start workflow: {exc}"},
            status_code=502,
        )


# ---------------------------------------------------------------------------
# POST /workflow/{workflow_id}/task/{task_id}/approve — resolve a UserTask
# ---------------------------------------------------------------------------
@app.post("/workflow/{workflow_id}/task/{task_id}/approve")
async def approve_task(
    workflow_id: str,
    task_id: str,
    req: ApprovalRequest,
    caller: "CallerIdentity" = Depends(_transport_auth("engine-a")),
) -> JSONResponse:
    """Approve (or reject) a paused BPMN UserTask.

    This endpoint calls the BPMNWorkflowRunner's ``approve`` handler
    via the Restate HTTP ingress.  The handler resolves the durable
    promise that the ``run`` handler is awaiting, causing the workflow
    to resume execution from exactly where it left off.

    Zero-cost waiting: the workflow consumes no compute while paused.
    Crash-proof: Restate replays from its journal on restart.

    IDENTITY IS REQUIRED HERE REGARDLESS OF TRANSPORT POSTURE (approval-bypass-bpmn-runner).
    The app-wide transport dependency runs in OBSERVE until the ENABLE_AGENTIC_AUTH flip,
    and OBSERVE refuses nothing — which is right for ordinary routes and wrong for this
    one. **An approval is not an ordinary route:** it resolves the promise the trust
    architecture treats as the enforcement point. Deferring this gate to the flip would
    leave the approval plane open until the highest-stakes, most-deferred change in the
    programme landed. So this route re-reads the caller and refuses an unverified one on
    its own authority.

    The authorization decision itself is NOT made here — it is made once, by the handler,
    against the audience in the workflow's journal. This route establishes WHO is calling;
    the single decider decides what they may do.
    """
    if not caller.verified or not caller.authz_id:
        # 401, not 403: the caller has not established WHO they are, which is a
        # different failure from being known and unauthorized. The handler returns
        # the 403 once an identity exists to deny.
        logger.warning(
            "approve_task refused: unverified caller (reason=%s) wf=%s task=%s",
            caller.reason, workflow_id, task_id,
        )
        return JSONResponse(
            status_code=401,
            content={"error": "identity_required",
                     "detail": f"transport auth: {caller.reason}",
                     "message": "approving a task requires a verified caller identity"},
        )
    try:
        resp = requests.post(
            f"{RESTATE_INGRESS_URL}/BPMNWorkflowRunner/{workflow_id}/approve",
            json={
                "task_id": task_id,
                "status": req.status,
                "comments": req.comments,
                # THE VERIFIED identity, threaded from the token — never from the body.
                # `ApprovalRequest` deliberately has no `acted_by` field, so a client
                # cannot supply one and Pydantic drops it if they try.
                "acted_by": caller.authz_id,
            },
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        if resp.status_code in (401, 403):
            # The handler's can_act gate refused. Surface it AS a refusal with its
            # reason — a 502 here would report the approval plane's denial as an
            # upstream outage, sending the caller to look for a broken service
            # instead of a missing grant.
            logger.warning("approve_task denied by handler: caller=%s wf=%s task=%s code=%s",
                           caller.authz_id, workflow_id, task_id, resp.status_code)
            return JSONResponse(
                status_code=403,
                content={"error": "not_authorized_to_act",
                         "message": _restate_error_message(resp),
                         "workflow_id": workflow_id, "task_id": task_id},
            )
        resp.raise_for_status()
        logger.info("approve_task accepted: caller=%s wf=%s task=%s status=%s",
                    caller.authz_id, workflow_id, task_id, req.status)
        return JSONResponse(
            content={
                "message": f"Task '{task_id}' in workflow '{workflow_id}' approved",
                "workflow_id": workflow_id,
                "task_id": task_id,
                "status": req.status,
                "acted_by": caller.authz_id,
            },
            status_code=200,
        )
    except requests.RequestException as exc:
        return JSONResponse(
            content={"error": f"Failed to approve task: {exc}"},
            status_code=502,
        )


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------
@app.get("/health")
async def health() -> dict:
    """Simple liveness probe."""
    return {"status": "ok", "engine": "restate_analyst", "telemetry_misses": emit_misses()}


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8081)
