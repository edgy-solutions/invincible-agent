"""DataHub Metadata Wrapper — Engine D.

A lightweight FastAPI microservice that acts as a dynamic, intelligent proxy 
for DataHub's GraphQL Search API. Discovers available datasets, dashboards, 
and charts to provide LLM-friendly context for the DATA_STEWARD persona.

Port 8085 · POST /query_metadata · GET /health

Environment variables:
    DATAHUB_GMS_URL  — DataHub GraphQL endpoint (default: http://localhost:8080/api/graphql)
    DATAHUB_TOKEN    — Optional DataHub personal access token for authentication
"""

from __future__ import annotations

import asyncio
import unicodedata
import os
import logging
import difflib
import httpx
from fastapi import FastAPI, HTTPException
from iagent_mesh.interfaces import Initiator
from iagent_mesh.results import MeshResult
from pydantic import BaseModel
from typing import Callable, List, Dict, Any, Optional, Union

# Pure selection helpers (platform filter, dedupe, structured result,
# honest truncation). NO service imports there, so it stays unit-testable
# with no cluster. Container flattens agent_fleet/datahub_wrapper/ into
# /app, so the flat import wins in-image; the dev checkout uses the package
# path — same duality as the mesh_registration imports elsewhere.
try:  # pragma: no cover - import path differs by runtime
    from utils.pdp_answer import decision_answer  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.pdp_answer import decision_answer
try:  # pragma: no cover - import path differs by runtime
    from utils.failure_text import _NOT_A_PERSON, account, failure, failure_reason, read_failure, sha8  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.failure_text import _NOT_A_PERSON, account, failure, failure_reason, read_failure, sha8
try:  # pragma: no cover - import path differs by runtime
    from utils.mesh_catalogue import DataHubCatalogue  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.mesh_catalogue import DataHubCatalogue
try:
    import datahub_answers as answers  # type: ignore[no-redef]
    from lineage_filter import build_lineage_result  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.datahub_wrapper import datahub_answers as answers
    from agent_fleet.datahub_wrapper.lineage_filter import build_lineage_result

# What the raw routes ask and how they read the answer is shared with `DataHubCatalogue`. The
# underscored names are this module's own, kept for its routes and its tests.
_GENERIC_SEARCH_QUERY = answers.GENERIC_SEARCH_QUERY
_INTROSPECTION_QUERY = answers.INTROSPECTION_QUERY
_SchemaFeatures = answers.SchemaFeatures
_build_find_tools_query = answers.build_find_tools_query
_extract_custom_properties = answers.extract_custom_properties
_RESOLVE_INSTANCE_SEARCH_COUNT = answers.RESOLVE_INSTANCE_SEARCH_COUNT

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("DataHubWrapper")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DATAHUB_GMS_URL = os.getenv(
    "DATAHUB_GMS_URL", "http://localhost:8080/api/graphql"
)
DATAHUB_TOKEN = os.getenv("DATAHUB_TOKEN", "")

# Platform Mapping Dictionary for deterministic URN resolution
PLATFORM_MAP = {
    "SUPERSET": "urn:li:dataPlatform:superset",
    "DBT": "urn:li:dataPlatform:dbt",
    "POSTGRES": "urn:li:dataPlatform:postgres",
    "SNOWFLAKE": "urn:li:dataPlatform:snowflake",
    "KAFKA": "urn:li:dataPlatform:kafka"
}

# ---------------------------------------------------------------------------
# DataHub's schema, asked once
# ---------------------------------------------------------------------------
_schema_cache: Optional[_SchemaFeatures] = None
_schema_cache_lock = asyncio.Lock()


async def _discover_schema_features() -> _SchemaFeatures:
    """Introspect the deployed DataHub GMS once; cache the result.

    Returns a dict with two booleans:
      - dataset_has_top_level_customProperties:
          True when GMS exposes `customProperties` as a direct field of
          the Dataset type (newer DataHub).
      - dataset_properties_has_customProperties:
          True when GMS exposes `customProperties` nested inside the
          DatasetProperties type (legacy / v1.1.0 shape).

    Both can be true on transitional GMS builds. The query builder
    prefers the top-level shape when present (richer data path in
    newer DataHub); falls back to nested when only that's available.

    On introspection failure (network error, GMS unreachable, schema
    response malformed), assumes the legacy nested shape — that's the
    safer default because the nested shape works on more DataHub
    versions historically and was what this wrapper started with
    before being updated to the new shape.
    """
    global _schema_cache
    if _schema_cache is not None:
        return _schema_cache
    async with _schema_cache_lock:
        # Re-check after acquiring the lock (another coroutine may
        # have raced in and populated the cache while we waited).
        if _schema_cache is not None:
            return _schema_cache

        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if DATAHUB_TOKEN:
            headers["Authorization"] = f"Bearer {DATAHUB_TOKEN}"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    DATAHUB_GMS_URL,
                    json={"query": _INTROSPECTION_QUERY},
                    headers=headers,
                )
                resp.raise_for_status()
                payload = resp.json()
            features = answers.schema_features(payload)
            logger.info(
                "DataHub schema introspection complete: "
                "Dataset.customProperties=%s, "
                "DatasetProperties.customProperties=%s",
                features["dataset_has_top_level_customProperties"],
                features["dataset_properties_has_customProperties"],
            )
        except Exception as exc:
            logger.warning(
                "DataHub schema introspection failed (%s); assuming "
                "legacy nested customProperties shape "
                "(DatasetProperties.customProperties).",
                failure(exc, "DATAHUB_GMS_URL"),
            )
            features = answers.LEGACY_SCHEMA

        _schema_cache = features
        return features


def _reset_schema_cache_for_tests() -> None:
    """Test-only helper: clear the introspection cache so the next
    `_discover_schema_features()` call re-probes the GMS. Lets unit
    tests simulate a DataHub version change without restarting the
    process.
    """
    global _schema_cache
    _schema_cache = None


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------
class MetadataQueryRequest(BaseModel):
    user_query: str
    # 2026-07-02 SECURITY: `persona` and `domain` were ACCEPTED BUT
    # IGNORED — query_metadata enforced no access control at all, so
    # any caller (any persona incl. garbage, any domain) got full
    # PII-tagged catalog metadata. Confirmed live: a
    # DATA_ENGINEER·DEFENSE user's routing "denial" was laundered by
    # Engine A's generalist fallback, which called this endpoint with
    # a HARDCODED `persona=DATA_STEWARD`. See ADR-0025 "Catalog is an
    # enforcement surface" amendment + `[[project_adr0026_topaz_authz]]`.
    #
    # `entitled_domains` is the caller's REAL domain scope (threaded
    # from auth → supervisor → Engine A). The whole DataHub catalog is
    # the DATA_ENGINEERING domain (Engine D registers
    # domains=["DATA_ENGINEERING"]), so the coarse honest gate is: the
    # caller must be entitled to this engine's served domain.
    #
    # INTERIM POSTURE (explicitly): this is domain-granularity access.
    # The successor is per-asset Topaz `can_view` (ADR-0025 enforcement
    # session). Domain-gate stops the live PII leak today; can_view is
    # the durable model.
    #
    # Default is EMPTY, which the gate treats as DENY (least-privileged
    # per `[[optimistic-defaults-are-dishonest]]`) — a request with no
    # asserted entitlement gets nothing, never everything.
    persona: str = "DATA_STEWARD"
    domain: str = "DATA_ENGINEERING"
    entitled_domains: List[str] = []
    # ADR-0025 hop 2: the caller's ENTITLEMENT KEY (email), threaded from
    # auth → supervisor → Engine A. The SUBJECT of the Topaz can_view ask
    # that supersedes the in-code entitled_domains gate. Empty → the ask
    # denies (Topaz has no `user:` object for ""), matching the least-
    # privileged posture of an empty entitled_domains.
    caller_email: str = ""
    entity_type: Optional[str] = None
    # EXPLICIT platform scope, threaded from the router as structured data —
    # NOT inferred by scanning user_query for platform words. Slug
    # ('warehouse') or full 'urn:li:dataPlatform:<slug>'; empty = all
    # platforms (no filter). Replaces a substring heuristic that was
    # fragile both ways: a dashboard named after a platform triggered a
    # spurious filter, a paraphrase triggered none, and the caller passed
    # the narrowed entity name rather than the question so it could not fire
    # even in principle.
    platforms: List[str] = []


# The domain this DataHub catalog serves. Engine D registers
# domains=["DATA_ENGINEERING"]; the coarse access gate checks the
# caller's entitled_domains against this. Env-overridable for
# deployments that scope the catalog differently.
_ENGINE_D_SERVED_DOMAIN = os.getenv("ENGINE_D_SERVED_DOMAIN", "DATA_ENGINEERING")

# ── ADR-0025 hop 2: the ASK that supersedes the in-code domain gate ──────
# When ENABLE_AGENTIC_AUTH is ON, query_metadata ASKS Topaz can_view instead
# of evaluating entitled_domains in-code. Single-decider: the predicate lives
# in catalog_domain_view.rego (package invincible_agent.catalog.can_view),
# NOT here. The flag stays OFF until every enforcement point is migrated + the
# directory is seeded (hop 1) — it flips LAST. OFF → the in-code gate holds,
# behavior unchanged (dark launch).
# Posture ANNOUNCED at import, naming its SOURCE (2026-08-07): a dark-launched gate that says
# nothing is indistinguishable from an absent one. After the ADR-0025 flip, "DISABLED (DEFAULT)"
# must be impossible — a line that cannot tell "nobody configured this" from "someone chose
# this" cannot show that. Same wording in core/authz.py and weaviate_expert/service.py.
_AGENTIC_AUTH_RAW = os.getenv("ENABLE_AGENTIC_AUTH")
ENABLE_AGENTIC_AUTH = (_AGENTIC_AUTH_RAW or "false").lower() in ("true", "1", "yes")
print(
    f"agentic auth: {'ENFORCING' if ENABLE_AGENTIC_AUTH else 'DISABLED'} "
    f"({'explicit config' if _AGENTIC_AUTH_RAW is not None else 'DEFAULT'}, "
    f"dark-launch ADR-0025) [datahub_wrapper: query_metadata can_view]",
    flush=True,
)
TOPAZ_AUTHORIZER_URL = os.getenv("TOPAZ_AUTHORIZER_URL", "http://topaz-svc:8383")
_CATALOG_VIEW_POLICY_PATH = "invincible_agent.catalog.can_view"


async def _topaz_can_view(caller_email: str, domain: str) -> bool:
    """Ask Topaz whether ``caller_email`` may view the ``domain`` catalog.

    The single-decider ASK: Topaz DERIVES readership from the caller's own
    seeded cells (catalog_domain_view.rego walks persona×domain grants) —
    query_metadata does not evaluate any policy predicate. The subject is
    passed in resourceContext (this Topaz has no identity→user resolution
    objects; identityContext is present only to satisfy request validation).

    Fail-CLOSED: any error, timeout, or unreachable authorizer returns False.
    An auth-service problem must DENY the PII catalog, never open it — the
    inverse of the fail-open bug the ADR-0025 amendment names. A MALFORMED answer
    is the outage class and answers 503: it never opens the catalog, and it never
    claims policy said no (architect ruling 2026-11-02). So does a Topaz that cannot be reached or
    answers a non-2xx. A policy path Topaz does not know is a 400, which is misconfiguration, not a no.
    """
    payload = {
        "identityContext": {
            "identity": caller_email or "anonymous",
            "type": "IDENTITY_TYPE_MANUAL",
        },
        "resourceContext": {"user_id": caller_email, "domain": domain},
        "policyContext": {
            "path": _CATALOG_VIEW_POLICY_PATH,
            "decisions": ["allowed"],
        },
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(
                f"{TOPAZ_AUTHORIZER_URL}/api/v2/authz/is", json=payload
            )
            r.raise_for_status()
            return decision_answer(r, "allowed")
    except httpx.HTTPError as e:  # unreachable, a non-2xx or a malformed answer: the outage class, never a "no"
        logging.error("QUERY_METADATA: Topaz can_view unavailable for %s: %s", domain,
                      failure(e, "TOPAZ_AUTHORIZER_URL"))
        raise HTTPException(status_code=503, detail={
            "error": "authorization_unavailable",
            "message": "the authorizer could not be asked, or its answer could not be read",
        }) from e
    except Exception as e:  # noqa: BLE001 — fail-closed on ANY failure
        logging.error(
            "QUERY_METADATA: Topaz can_view ask FAILED for %s/%s "
            "(fail-closed DENY): %s",
            account(caller_email),
            domain,
            failure(e, "TOPAZ_AUTHORIZER_URL"),
        )
        return False


async def _domain_view_gate(
    caller_email: str, entitled_domains: Optional[List[str]]
) -> tuple[bool, str]:
    """THE single catalog-metadata `can_view` gate for Engine D.

    Every metadata-plane reader — /query_metadata, /lineage_edges, and the
    platform-scoped /lineage_by_platform below — calls THIS, so "the new
    endpoint inherits the gate by construction" is the same function call,
    not similar code copied to a new site (which is exactly how the DA-read
    gate went broken-closed for months: helper present, call site threading
    the wrong identity). Returns ``(allowed, gate_basis)``; the caller
    renders an honest-empty / access_denied response on deny.

    Two branches, per the ADR-0025 dark launch:
      * ENABLE_AGENTIC_AUTH → Topaz ``can_view`` ask (fail-closed on any
        error/timeout/unreachable authorizer).
      * else → in-code ``ENGINE_D_SERVED_DOMAIN in entitled_domains``.

    SEAL STATE (2026-07-20): the IN-CODE branch is sealed on sandbox with a
    three-caller probe — entitled-to-served-domain allowed; empty denied;
    and, load-bearingly, entitled-to-the-WRONG-domain (MAINTENANCE) denied,
    which proves the check is on the SPECIFIC served domain rather than the
    mere presence of an entitlement list. The TOPAZ branch is a COLD PATH:
    unexercised in any armed environment, so it must be sealed with the
    same three-caller shape at the terminal flip before it is trusted.
    """
    entitled = [d.upper() for d in (entitled_domains or [])]
    if ENABLE_AGENTIC_AUTH:
        allowed = await _topaz_can_view(caller_email, _ENGINE_D_SERVED_DOMAIN)
        return allowed, "topaz_can_view"
    return (_ENGINE_D_SERVED_DOMAIN.upper() in entitled), "in_code_entitled_domains"


# Recipe v2 instance-resolution contract.
# Engine D registers (mesh:InstanceIdentifier)-[mesh:resolveInstance]->(mesh:InstanceResolution)
# at startup; the router fans an identifier here and reads the class
# from the candidate list. An EMPTY list is a first-class answer.
class InstanceCandidate(BaseModel):
    instance_id: str    # DataHub URN
    class_uri: str      # idp:* class — what the resolver consumes
    label: str
    score: float        # provider relevance, 0.0–1.0


class ResolveInstanceResponse(BaseModel):
    candidates: List[InstanceCandidate]
    #: True when a search may have been cut short (it returned a full page). Absent = False.
    truncated: bool = False


# Identifier patterns that suggest a column (last segment after the dataset
# path) — used to prefer idp:Column over idp:Table when the DataHub-returned
# schema mentions the trailing token. The classification still comes from
# DataHub's authoritative entity type; this only chooses Column when the
# query identifier ends in `.<schema-field-name>`.
RESOLVE_INSTANCE_MIN_SCORE = float(os.getenv("RESOLVE_INSTANCE_MIN_SCORE", "0.7"))


class DataStewardResponse(BaseModel):
    tool_list: List[str] = []
    safety_warnings: List[str] = []
    short_answer: str


class MatchedAsset(BaseModel):
    """Structured per-asset record returned alongside the formatted
    short_answer. Carries the same fields the formatter renders into
    text, but as named fields so downstream consumers (cortex-ui
    SourcesTrail via Engine A's Phase 3 source attribution) can pull
    per-asset descriptions and external URLs without parsing the
    formatted string. The original ``referenced_uris`` flat-URN list
    stays for backwards compatibility — this is additive.
    """
    urn: str
    type: str                       # idp-style: "dataset" | "dashboard" | "chart"
    label: str                      # friendly name (e.g. gold.sales.revenue_summary)
    owner: Optional[str] = None
    last_updated: Optional[str] = None
    description: Optional[str] = None
    tags: List[str] = []
    upstream: List[str] = []
    downstream: List[str] = []
    columns: Optional[str] = None   # comma-separated "name:type" list, capped
    open_url: Optional[str] = None  # external DataHub UI link, when configured


class ExpertResponse(BaseModel):
    confidence_score: float
    referenced_uris: List[str]
    # Phase 3 follow-up (2026-06-24): structured per-asset list so
    # consumers can build rich Source records (snippet, link) without
    # re-parsing short_answer. Empty when no assets matched.
    matched_assets: List[MatchedAsset] = []
    data: DataStewardResponse


from contextlib import asynccontextmanager

# Global cache for our minified schema
_DYNAMIC_SCHEMA_CACHE = "DataHub Schema Map: Not loaded."

#: The same list as names. The type a caller sends is free text, so a log line prints it only when
#: it is one of these. The five are the fallback map's, until startup has read DataHub's own list.
_ENTITY_TYPES = ("DATASET", "DASHBOARD", "CHART", "DATA_FLOW", "DATA_JOB")

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Boot-time introspection to cache the DataHub schema."""
    global _DYNAMIC_SCHEMA_CACHE, _ENTITY_TYPES
    
    introspection_query = """
    query IntrospectEntityTypes {
      __type(name: "EntityType") {
        enumValues {
          name
        }
      }
    }
    """
    
    try:
        async with httpx.AsyncClient() as client:
            headers = {}
            if DATAHUB_TOKEN:
                headers["Authorization"] = f"Bearer {DATAHUB_TOKEN}"
                
            response = await client.post(
                DATAHUB_GMS_URL,
                json={"query": introspection_query},
                headers=headers
            )
            response.raise_for_status()
            data = response.json()
            
            enum_values = data.get("data", {}).get("__type", {}).get("enumValues", [])
            valid_types = [val["name"] for val in enum_values if val and "name" in val]
            
            if valid_types:
                _ENTITY_TYPES = tuple(valid_types)
                _DYNAMIC_SCHEMA_CACHE = (
                    "### Valid DataHub Entity Types\n"
                    "When searching DataHub, you MUST use one of the following exact strings for the entity_type:\n"
                    f"{', '.join(valid_types)}\n"
                )
                print("[Engine D] Successfully cached dynamic DataHub schema map.")
            else:
                raise ValueError("No enum values found in response")
            
    except Exception as e:
        print(f"[Engine D] Failed to introspect DataHub schema at startup: {failure(e, 'DATAHUB_GMS_URL')}")
        _DYNAMIC_SCHEMA_CACHE = "### Valid DataHub Entity Types\nFallback: DATASET, DASHBOARD, CHART, DATA_FLOW, DATA_JOB"

    # Recipe v2: register Engine D as the v1 mesh:resolveInstance provider.
    # The router fans an identifier-shaped token here when /resolve's LLM
    # extracts one, and the candidate list returned (class + score) drives
    # the routing subject override. This is Engine D's FIRST registered
    # mesh predicate — it was a silent backend tool before.
    try:
        try:
            from utils.mesh_registration import engine_mint, register_engine_to_mesh
        except ImportError:
            from agent_fleet.utils.mesh_registration import engine_mint, register_engine_to_mesh

        _engine_d_endpoint = os.getenv(
            "DATAHUB_WRAPPER_SVC_URL",
            "http://iagent-engine-d:8085",
        ).rstrip("/") + "/resolve_instance"

        register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-d", secret_env="ENGINE_D_CLIENT_SECRET"),
            name="engine_d_resolve_instance",
            description=(
                "Resolves a named individual (catalog asset path, dotted "
                "dataset name, dashboard title, or other identifier-shaped "
                "token) to its canonical idp:* class via authoritative "
                "DataHub search. Used by the router's instance-resolution "
                "pre-step (Recipe v2). Returns candidate instances with "
                "class URI, label, identity URN, and provider relevance "
                "score sorted descending. An empty list is a first-class "
                "answer — the provider abstains below "
                "RESOLVE_INSTANCE_MIN_SCORE rather than returning least-"
                "bad matches. The lexical SHAPE of the identifier never "
                "decides the class — only DataHub's authoritative entity "
                "type does."
            ),
            verb="mesh:resolveInstance",
            capability="entity-resolution",
            input_uri="http://invincible-agent/mesh#InstanceIdentifier",
            output_uri="http://invincible-agent/mesh#InstanceResolution",
            verb_synonyms=[
                "resolve instance", "look up named asset",
                "what kind of asset", "identify catalog path",
                "classify identifier",
            ],
            endpoint_url=_engine_d_endpoint,
            owner_persona="DATA_STEWARD",
            domains=["DATA_ENGINEERING"],
            cost_class="fast",
            requires_human_approval=False,
            provider="engine_d",
            # DataHub's searchAcrossEntities p95 in sandbox is 3-5s
            # (cold-cache), so the budget needs headroom above that.
            # 8s is the same value the router was holding as a global
            # default before per-provider budgets landed; declaring it
            # at the provider site moves the truth to where the SLO
            # actually lives.
            timeout_s=8.0,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[Engine D] mesh:resolveInstance registration failed: {failure(e)}")

    yield

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
from fastapi import Depends
# TRANSPORT AUTH (OBSERVE). One implementation, from the mesh membership package: validate
# whatever arrives, log the caller posture per request, REFUSE NOTHING until
# REQUIRE_TRANSPORT_AUTH flips. The announcement is the pre-positioned string the contract
# phase's fresh-deploy test asserts against — an engine that takes the dependency but loses
# the announcement has a real posture the gauge cannot read.
from iagent_mesh.transport_auth import announce as _announce_transport_auth
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth
from iagent_mesh import ResolveInstanceRequest
_announce_transport_auth(component="engine-d")
app = FastAPI(
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("engine-d"))],
    title="DataHub Metadata Wrapper",
    description="Engine D — Dynamic proxy for DataHub GraphQL Search API",
    version="0.2.0",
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
_mount_version(app, "engine-d")


@app.get("/dynamic_context")
async def get_dynamic_context():
    """Returns the minified, token-efficient DataHub schema map."""
    return {"schema_map": _DYNAMIC_SCHEMA_CACHE}


# Telemetry census: /health reports spans the leaf lost. telemetry.py sits at /app in the
# fleet image; guarded so a missing shim never breaks startup (None = nothing emitted).
try:
    from telemetry import emit_misses
except Exception:  # pragma: no cover -- telemetry never load-bearing
    def emit_misses():  # type: ignore[misc]
        return None


@app.get("/health")
def health() -> dict:
    """Liveness probe."""
    return {"status": "ok", "service": "datahub_wrapper", "port": 8085, "telemetry_misses": emit_misses()}


# ── ADR-0028 canvas lineage edges (deterministic, non-agentic, GATED) ─────────
# Direct 1-hop DataHub lineage among the caller's ANSWERED subjects, so the
# canvas GRAPH mode can draw DIRECTED lineage edges. This is a STRUCTURAL query
# (no LLM in the path — we know exactly what we want), but it stays behind Engine
# D's metadata gate: lineage is CATALOG METADATA, so it inherits the SAME domain
# can_view gate as query_metadata (NOT the data-plane can_read — that gates
# reading dataset CONTENTS). DataHub access stays in ONE gated boundary (Engine
# D); the gateway proxies here, never calls GMS itself.
#
# Enforcement properties: (1) denied → honest empty (no lineage without
# entitlement). (2) edges are ONLY returned between subjects the caller already
# has answers about (both endpoints in `subjects`) — an un-answered / unreadable
# upstream is NEVER revealed. Transitive lineage (a path THROUGH an unseen
# intermediate) is deliberately NOT done here — that's the existence-oracle
# question to settle before extending past 1-hop.
class LineageSubject(BaseModel):
    answer_id: str
    urn: str


class LineageEdgesRequest(BaseModel):
    subjects: List[LineageSubject] = []
    entitled_domains: List[str] = []
    caller_email: str = ""


def _person(caller_email: str) -> Optional[Initiator]:
    """The person a request names, or None: lineage is read for a person only. The name is the
    request's own statement, read by engine O's rule for one (`caller_binding._is_stated_person`)."""
    if not caller_email or caller_email.casefold().startswith(_NOT_A_PERSON) or any(
            c.isspace() or unicodedata.category(c).startswith("C") for c in caller_email):
        return None
    return Initiator(subject=caller_email, kind="person")


async def _ask_catalogue(
    who: Initiator, entitled_domains: List[str], timeout: float,
    read: Callable[[DataHubCatalogue], MeshResult],
) -> tuple[Optional[MeshResult], str]:
    """One catalogue read for `who`, in a worker thread, and the gate's basis. The gate is asked for
    this read, whatever the route's own check said. If it says no there is no result, and the route
    gives its denied reply; an authorizer that cannot answer raises its 503 from here."""
    allowed, basis = await _domain_view_gate(who.subject, entitled_domains)
    if not allowed:
        return None, basis

    def ask() -> MeshResult:
        with httpx.Client(timeout=timeout) as client:
            return read(DataHubCatalogue(
                address=DATAHUB_GMS_URL, token=DATAHUB_TOKEN, client=client,
                may_view=lambda asked: asked == who,
                min_score=RESOLVE_INSTANCE_MIN_SCORE,
            ))
    return await asyncio.to_thread(ask), basis


@app.post("/lineage_edges")
async def lineage_edges(req: LineageEdgesRequest) -> dict:
    """The direct lineage edges between the subjects the caller sent, and no others.

    A read that could not be completed says `error`: a page with no lines on it must not be taken
    for assets that are not related (ruled 2026-12-31)."""
    # SAME gate as query_metadata (lineage = catalog metadata → domain can_view).
    entitled = [d.upper() for d in (req.entitled_domains or [])]
    who = _person(req.caller_email)

    def denied() -> dict:
        logging.warning(
            "LINEAGE_EDGES DENIED: caller=%s entitled=%s",
            account(req.caller_email),
            entitled,
        )
        return {"edges": []}  # honest empty — no lineage without entitlement

    if who is None or not (await _domain_view_gate(req.caller_email, req.entitled_domains))[0]:
        return denied()

    by_urn: Dict[str, List[str]] = {}
    for s in req.subjects:
        if s.urn:
            by_urn.setdefault(s.urn, []).append(s.answer_id)
    urns = list(by_urn.keys())
    if len(urns) < 2:
        return {"edges": []}

    result, _ = await _ask_catalogue(
        who, req.entitled_domains, 10.0, lambda c: c.lineage_edges(who, urns))
    if result is None:
        return denied()
    if result.outcome in ("failed", "unreachable"):
        logging.warning("lineage_edges: the read failed for %d subjects: %s",
                        len(urns), read_failure(result, "DATAHUB_GMS_URL"))
        return {"edges": [], "error": "lineage_unavailable"}

    edges = [
        {"from": a_up, "to": a_down, "kind": "lineage", "directed": True}
        for edge in result.rows
        for a_up in by_urn[edge.upstream]
        for a_down in by_urn[edge.downstream]
    ]
    logging.info(
        "LINEAGE_EDGES: %d subjects → %d edges (caller=%s)",
        len(urns), len(edges), account(req.caller_email),
    )
    return {"edges": edges}


# ---------------------------------------------------------------------------
# Platform-scoped upstream lineage — the server-side, filtered walk.
# ---------------------------------------------------------------------------
class LineageByPlatformRequest(BaseModel):
    subject_urn: str
    platforms: List[str] = []          # empty = all platforms (no filter)
    entitled_domains: List[str] = []
    caller_email: str = ""


@app.post("/lineage_by_platform")
async def lineage_by_platform(req: LineageByPlatformRequest) -> dict:
    """Platform-scoped UPSTREAM lineage of a single asset — server-side,
    exact, in code.

    Replaces the accumulate-by-name-search-then-let-the-LLM-pick pattern
    that produced a confident wrong answer: the model read a long
    repetitive list, missed the matching rows, and reported "none" while
    the matches sat in its own evidence. Selection is done HERE
    (lineage_filter.build_lineage_result); the model only narrates the
    small result.

    GATE — metadata plane, inherited VERBATIM. Calls the same
    ``_domain_view_gate`` helper as /query_metadata, fail-closed,
    honest-empty on deny. Its safety rests on a CHECKED fact: past the
    domain gate /query_metadata is per-asset-UNFILTERED (only a platform
    orFilter, no per-asset predicate in the query or the result parsing),
    so every entity this UPSTREAM walk can surface is already reachable by
    name through /query_metadata — the walk's exposure is a SUBSET. It does
    NOT rely on /lineage_edges' "edges only between subjects already seen"
    property, which does NOT survive an 8-11-hop walk.

    IF the metadata-plane ruling ever flips to per-asset ``can_read``, THIS
    endpoint is the FIRST that must adopt per-asset filtering — its
    aperture (deep upstream traversal) is the widest in the system. That
    dependency is recorded in the substrate runbook at the point it will
    break, not just here.
    """
    requested = sorted({str(p).strip().lower() for p in (req.platforms or []) if str(p).strip()})

    def denied(gate_basis: str) -> dict:
        logging.warning(
            "LINEAGE_BY_PLATFORM DENIED (%s): served_domain=%s caller=%s",
            gate_basis, _ENGINE_D_SERVED_DOMAIN, account(req.caller_email),
        )
        # Honest-empty, same discriminating shape as the other metadata-plane
        # denials: access_denied True distinguishes "gate blocked" from
        # "walk ran and found nothing".
        return {
            "match_count": 0, "matches": [], "considered_count": 0,
            "platforms_requested": requested, "platform_histogram": {},
            "truncated": False, "access_denied": True, "gate_basis": gate_basis,
        }

    who = _person(req.caller_email)
    if who is None:
        return denied("no_person_in_request")
    allowed, gate_basis = await _domain_view_gate(req.caller_email, req.entitled_domains)
    if not allowed:
        return denied(gate_basis)

    read, gate_basis = await _ask_catalogue(
        who, req.entitled_domains, 30.0,
        lambda c: c.lineage_by_platform(who, req.subject_urn, platforms=req.platforms))
    if read is None:
        return denied(gate_basis)
    if read.outcome in ("failed", "unreachable"):
        logging.warning(
            "LINEAGE_BY_PLATFORM: scroll failed for subject sha8=%s: %s",
            sha8(req.subject_urn), read_failure(read, "DATAHUB_GMS_URL"),
        )
        # Honest error, NOT a fabricated empty — the caller must be able to
        # tell "lineage unavailable" from "no matching lineage".
        return {
            "match_count": 0, "matches": [], "considered_count": 0,
            "platforms_requested": requested, "platform_histogram": {},
            "truncated": False, "error": "lineage_unavailable",
        }

    rows = [{"urn": node.urn, "degree": node.degree} for node in read.rows]
    result = build_lineage_result(
        rows, platforms=req.platforms, truncated=read.mode == "truncated")
    result["access_denied"] = False
    logging.info(
        "LINEAGE_BY_PLATFORM: subject sha8=%s platforms=%d considered=%d matched=%d truncated=%s",
        sha8(req.subject_urn), len(result["platforms_requested"]),
        result["considered_count"], result["match_count"], result["truncated"],
    )
    return result


@app.get("/tables")
async def get_tables() -> dict:
    """Legacy endpoint — now deprecated in favor of /query_metadata."""
    return {"available_tables": "Dynamic search enabled via /query_metadata"}


# ---------------------------------------------------------------------------
# Instance resolution — Recipe v2 Piece 2.
# ---------------------------------------------------------------------------
# The queries, the scoring and the class table live in dep-free siblings (`datahub_answers.py`,
# `instance_match.py`) so they unit-test without the httpx/fastapi/datahub import chain.
@app.post("/resolve_instance", response_model=ResolveInstanceResponse)
async def resolve_instance(request: ResolveInstanceRequest) -> ResolveInstanceResponse:
    """Instance-resolution endpoint for the mesh:resolveInstance predicate.

    Given an identifier-shaped token, search DataHub and return the
    candidate instances above ``RESOLVE_INSTANCE_MIN_SCORE`` with their
    canonical idp:* class, label, identity URN, and provider relevance
    score. An empty list is a first-class answer — do NOT return
    least-bad matches when nothing meets the floor.

    Contract:
      - The score is the provider's honest relevance, not inflated.
      - Class assignment comes from DataHub's authoritative entity type
        (or a column-field match), never from the identifier's shape.
      - Both DATASET-trailing-by-field (Column) and DATASET-as-whole
        (Table) are returned when the identifier matches both — the
        router's decision table handles the mixed-class case.
    """
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if DATAHUB_TOKEN:
        headers["Authorization"] = f"Bearer {DATAHUB_TOKEN}"

    search_queries, reduced = answers.resolve_queries(request.identifier)

    all_results: List[Dict[str, Any]] = []
    truncated = False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            for q in search_queries:
                payload = {
                    "query": _GENERIC_SEARCH_QUERY,
                    "variables": {"input": {"query": q, "start": 0,
                                            "count": _RESOLVE_INSTANCE_SEARCH_COUNT}},
                }
                resp = await client.post(DATAHUB_GMS_URL, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json() or {}
                # LOUD error path: DataHub returns HTTP 200 with
                # `errors[]` + `data=null` on GraphQL validation
                # failures. The previous code's `data.get("search")` ->
                # empty list pattern silently swallowed those, which
                # masked the missing-`type` bug for who knows how long.
                # Empty candidates must be REAL empties (no asset
                # found), never a polite shape over a malformed query.
                gql_errors = data.get("errors") or []
                if gql_errors:
                    logger.error(
                        "DataHub GraphQL errors for /resolve_instance "
                        "identifier sha8=%s: %s",
                        sha8(request.identifier), _errors_said(gql_errors),
                    )
                _page = answers.search_results(data)
                if len(_page) >= _RESOLVE_INSTANCE_SEARCH_COUNT:
                    truncated = True
                all_results.extend(_page)
    except Exception as exc:  # noqa: BLE001 — empty answer is a first-class result
        logger.warning(
            "resolve_instance: DataHub search failed for identifier sha8=%s: %s",
            sha8(request.identifier), failure(exc, "DATAHUB_GMS_URL"),
        )
        return ResolveInstanceResponse(candidates=[])

    found, dropped = answers.instance_candidates(
        request.identifier, all_results, RESOLVE_INSTANCE_MIN_SCORE)
    candidates = [InstanceCandidate(**c) for c in found]
    truncated = truncated or dropped

    # Alias telemetry (log-only, zero behavior change). When the descriptor-strip
    # fallback was applied AND a NON-exact candidate resolved, the user's
    # phrasing is an ALIAS for the asset (they said it a way that isn't its
    # catalog name). The line counts how often that happens and how close the
    # match was: the signal for whether an LLM candidate-generator rung is ever
    # worth building (ADR-0031). It holds NO phrasing and no asset, only their
    # hashes: whoever reads this log was never asked whether they may see the
    # asset (saf's ruling of 2026-12-24). Alias mining that needs the words
    # needs a store whose readers are checked.
    # Grep marker: RESOLVE_INSTANCE_ALIAS.
    if reduced and reduced.strip().lower() != request.identifier.strip().lower() and candidates:
        top = candidates[0]
        if top.score < 1.0:
            logger.info(
                "RESOLVE_INSTANCE_ALIAS identifier=%s resolved_to=%s urn=%s "
                "score=%.2f reduced_query=%s (each a sha8) — descriptor-strip bridged a "
                "non-exact name; LLM-rung-need signal (ADR-0031).",
                sha8(request.identifier), sha8(top.label), sha8(top.instance_id), top.score,
                sha8(reduced),
            )

    return ResolveInstanceResponse(candidates=candidates, truncated=truncated)


@app.get("/find_tools")
async def find_tools(ontology_uri: str):
    """
    Search for AITool or MCPServer entities tagged with a specific ontology_uri.
    Returns metadata for JIT tool injection in Engine A.
    """
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if DATAHUB_TOKEN:
        headers["Authorization"] = f"Bearer {DATAHUB_TOKEN}"

    search_variables = answers.find_tools_variables(ontology_uri)

    # Build the query dynamically based on which `customProperties`
    # shape the deployed DataHub supports (introspected once, cached).
    # See `_discover_schema_features` for the version-skew rationale.
    schema_features = await _discover_schema_features()
    find_tools_query = _build_find_tools_query(schema_features)

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                DATAHUB_GMS_URL,
                json={"query": find_tools_query, "variables": search_variables},
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()

            # Check for GraphQL-level errors
            if data.get("errors"):
                logger.error("DataHub GraphQL errors for /find_tools ontology_uri sha8=%s: %s",
                             sha8(ontology_uri), _errors_said(data["errors"]))

    except Exception as exc:
        logger.error("find_tools failed for ontology_uri sha8=%s: %s",
                     sha8(ontology_uri), failure(exc, "DATAHUB_GMS_URL"))
        return {"tools": [], "error": failure_reason(exc)}

    tools = answers.tools_found(answers.search_results(data))

    return {"tools": tools, "ontology_uri": ontology_uri}


def _type_said(entity_type: Optional[str]) -> str:
    """The type as a log line may give it. The field is free text, so it is named only when DataHub
    lists it."""
    asked = (entity_type or "").upper()
    return asked if asked in _ENTITY_TYPES else "not-in-the-list" if asked else "any"


def _errors_said(errors: Any) -> str:
    """A GraphQL refusal as a log line may give it: how many errors, and a hash of their messages.

    A value that is not a list is one error, and only its type is given: a line never changes a reply."""
    if not isinstance(errors, list):
        return f"errors=1 type={type(errors).__name__}"
    messages = [str(e.get("message") or "") if isinstance(e, dict) else str(e) for e in errors]
    return f"errors={len(messages)} sha8={sha8('; '.join(messages))}"


def _refusal(entity_type: Optional[str], errors: Any) -> str:
    """What the caller is told when DataHub refused the query: never DataHub's own words."""
    if entity_type and entity_type.upper() not in _ENTITY_TYPES:
        return (f"DataHub rejected the query: {entity_type!r} is not an entity type of this DataHub "
                f"deployment. Valid types: {', '.join(_ENTITY_TYPES)}. Use one of those, not a "
                "guessed value.")
    count = len(errors) if isinstance(errors, list) else 1
    return (f"DataHub rejected the query: reason=datahub-rejected-query errors={count}. This is "
            "not an empty result: the query was refused, so nothing was searched.")


def _answered(status: int, data: Dict[str, Any], entity_type: Optional[str]) -> str:
    """The one line `/query_metadata` logs for an answer: never the question, never the answer.

    The gate above asked whether THIS caller may see the served domain. Whoever reads the log was
    never asked, so nothing DataHub returned and nothing the caller typed is in it."""
    found = data.get("data") or {}
    found = found.get("searchAcrossEntities") or found.get("search") or {}
    return (f"[Engine D] DataHub answered: status={status} "
            f"results={len(found.get('searchResults') or [])} entity_type={_type_said(entity_type)}")


@app.post("/query_metadata", response_model=ExpertResponse)
async def query_metadata(request: MetadataQueryRequest):
    """
    Active agent endpoint for the DATA_STEWARD persona.
    Takes a natural language query, dynamically applies platform filters,
    searches DataHub, and returns formatted metadata context.
    """
    # ── ACCESS GATE — deny BEFORE any DataHub query ─────────────────
    # Two paths, selected by ENABLE_AGENTIC_AUTH (ADR-0025 hop 2):
    #
    #   ON  → ASK Topaz can_view(caller_email, served_domain). Topaz is the
    #         single decider; the predicate lives in catalog_domain_view.rego
    #         (it derives readership from the caller's seeded cells). This is
    #         the migration of the in-code predicate to an ASK.
    #   OFF → the 2026-07-02 in-code gate: served_domain ∈ entitled_domains.
    #         Unchanged behavior; the flag flips LAST (after all enforcement
    #         points migrate + the directory is seeded). Dark launch.
    #
    # Either way: empty/denied → an HONEST "not entitled" answer (fail-CLOSED,
    # least-privileged), distinct from "no assets matched". This closes the
    # confirmed bypass where any caller got full PII-tagged metadata.
    entitled = [d.upper() for d in (request.entitled_domains or [])]
    allowed, gate_basis = await _domain_view_gate(
        request.caller_email, request.entitled_domains
    )

    if not allowed:
        logging.warning(
            "QUERY_METADATA DENIED (%s): served_domain=%s caller=%s "
            "entitled_domains=%s persona=%s",
            gate_basis,
            _ENGINE_D_SERVED_DOMAIN,
            account(request.caller_email),
            entitled,
            request.persona,
        )
        return ExpertResponse(
            confidence_score=0.0,
            referenced_uris=[],
            matched_assets=[],
            data=DataStewardResponse(
                short_answer=(
                    f"Not entitled: this catalog serves the "
                    f"{_ENGINE_D_SERVED_DOMAIN} domain, and your access "
                    f"scope does not include it. "
                    f"No metadata was retrieved. Request "
                    f"{_ENGINE_D_SERVED_DOMAIN} entitlement to query it."
                ),
                safety_warnings=[
                    f"access_denied: served_domain={_ENGINE_D_SERVED_DOMAIN} "
                    f"basis={gate_basis}"
                ],
            ),
        )

    # Platform scope is an EXPLICIT parameter now (see MetadataQueryRequest.
    # platforms). The old `for term in PLATFORM_MAP if term in
    # user_query.upper()` heuristic is deleted, not layered over: two
    # mechanisms deciding the same thing, one of them silently wrong, is
    # the shape this codebase keeps getting bitten by.
    wanted_platforms = [p for p in (request.platforms or []) if str(p).strip()]
    or_filters = []
    if wanted_platforms:
        or_filters.append({"and": [{"field": "platform", "values": [
            p if str(p).startswith("urn:li:dataPlatform:")
            else f"urn:li:dataPlatform:{p}"
            for p in wanted_platforms
        ]}]})

    # Construct the dynamic DataHub SearchInput
    search_variables = {
        "input": {
            "query": request.user_query,
            "start": 0,
            "count": 10,
        }
    }
    
    if request.entity_type:
        # searchAcrossEntities takes a list of types; legacy callers pass
        # a single type string, so wrap it.
        search_variables["input"]["types"] = [request.entity_type.upper()]

    if or_filters:
        search_variables["input"]["orFilters"] = or_filters

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if DATAHUB_TOKEN:
        headers["Authorization"] = f"Bearer {DATAHUB_TOKEN}"

    # Execute GraphQL Request
    import json
    try:
        payload = {"query": _GENERIC_SEARCH_QUERY, "variables": search_variables}
        print("DEBUG: Sending request to DataHub GMS (DATAHUB_GMS_URL)")
        
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                DATAHUB_GMS_URL,
                json=payload,
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.RequestError as exc:
        print(f"ERROR: DataHub connection failed (RequestError): {failure(exc, 'DATAHUB_GMS_URL')}")
        return ExpertResponse(
            confidence_score=0.0,
            referenced_uris=[],
            data=DataStewardResponse(
                short_answer="The DataHub API is currently unreachable.",
                tool_list=["DataHub"],
                safety_warnings=["System offline: Cannot verify current data definitions."]
            )
        )
    except httpx.HTTPStatusError as exc:
        print(f"ERROR: DataHub returned HTTP error (HTTPStatusError): status={exc.response.status_code} "
              f"{failure(exc, 'DATAHUB_GMS_URL')}")
        return ExpertResponse(
            confidence_score=0.0,
            referenced_uris=[],
            data=DataStewardResponse(
                short_answer="The DataHub API returned an error.",
                tool_list=["DataHub"],
                safety_warnings=["System error: Cannot verify current data definitions."]
            )
        )
    except Exception as exc:
        print(f"ERROR: Unexpected error during DataHub search: {failure(exc, 'DATAHUB_GMS_URL')}")
        return ExpertResponse(
            confidence_score=0.0,
            referenced_uris=[],
            data=DataStewardResponse(
                short_answer="The DataHub API is currently unreachable.",
                tool_list=["DataHub"],
                safety_warnings=["System offline: Cannot verify current data definitions."]
            )
        )

    # LOUD GraphQL-error path. DataHub returns HTTP 200 with
    # ``{"errors": [...], "data": null}`` on validation failures
    # (e.g. an entity_type the deployed schema doesn't expose as an
    # enum value). The previous ``data.get("data") or {}`` pattern
    # silently collapsed that to an empty result set — the smolagent
    # saw "0 results found", broadened to another entity_type, hit
    # another validation error, broadened again, and so on, while
    # the actual error message DataHub returned (which would have
    # been actionable) was discarded. Same silent-swallow shape the
    # /resolve_instance endpoint already guards against; mirror that
    # discipline here so the smolagent's broaden-on-miss loop gets
    # honest feedback instead of looping on fabricated empties.
    data = data or {}
    print(_answered(resp.status_code, data, request.entity_type))
    gql_errors = data.get("errors") or []
    if gql_errors:
        print(
            f"ERROR: DataHub GraphQL errors for /query_metadata "
            f"entity_type={_type_said(request.entity_type)}: {_errors_said(gql_errors)}",
            flush=True,
        )
        # The smolagent reads the short_answer and reacts to it. It must see
        # that this is a refusal, not an empty result, and it must be able to
        # pick a valid type next time. DataHub's own message does neither
        # better than the list does, and it repeats the query's values and can
        # name parts of the schema (saf's ruling of 2026-12-24).
        return ExpertResponse(
            confidence_score=0.0,
            referenced_uris=[],
            matched_assets=[],
            data=DataStewardResponse(
                short_answer=_refusal(request.entity_type, gql_errors),
                tool_list=["DataHub"],
                safety_warnings=[
                    "Query validation failed at DataHub. Not the same "
                    "as 'no asset found' — the query itself was malformed."
                ],
            ),
        )

    # Parse Results Generically
    search_results = answers.search_results(data)
    matched_assets = []
    referenced_uris = []
    # Phase 3 follow-up: structured per-asset list built alongside
    # the formatted text. Same source data, two shapes — the smolagent
    # gets the text (short_answer), the supervisor's source-attribution
    # path gets the structured list. No double DataHub call.
    matched_assets_structured: List[MatchedAsset] = []
    # Optional external DataHub UI link prefix; empty string ⇒ no
    # open_url is emitted (UI handles missing gracefully). Configured
    # via the chart's agentFleet.env so a single switch controls the
    # whole fleet's external-link policy.
    datahub_frontend_url = (os.getenv("DATAHUB_FRONTEND_URL") or "").rstrip("/")

    for result in search_results:
        entity = result.get("entity", {})
        urn = entity.get("urn", "")
        entity_type = entity.get("type", "UNKNOWN")

        name, desc = answers.name_and_description(entity)
        owners = answers.owners(entity)
        tags = answers.tags(entity)
        upstream = answers.lineage_names(entity, "upstream")
        downstream = answers.lineage_names(entity, "downstream")
        last_updated = answers.last_updated(entity)

        line = f"[{entity_type}] {name}"
        plat = answers.platform_from_urn(urn)
        if plat:
            line += f" | platform={plat}"
        if owners:
            line += f" | owner={','.join(owners)}"
        if last_updated:
            line += f" | last_updated={last_updated}"
        if tags:
            line += f" | tags={','.join(tags)}"
        if desc:
            line += f"\n    description: {desc}"
        if upstream:
            line += f"\n    upstream: {', '.join(upstream)}"
        if downstream:
            line += f"\n    downstream: {', '.join(downstream)}"

        columns_str = answers.columns(entity)
        if columns_str:
            line += f"\n    columns: {columns_str}"

        matched_assets.append(line)
        referenced_uris.append(urn)

        # Phase 3 follow-up: build the structured per-asset record.
        # Type is lowercased to match the idp-style consumer convention
        # (cortex-ui SourcesTrail expects "dataset" not "DATASET").
        # open_url is omitted when no DATAHUB_FRONTEND_URL is set —
        # consumer treats empty as "no link available".
        open_url = answers.open_url(datahub_frontend_url, urn, entity_type)

        matched_assets_structured.append(MatchedAsset(
            urn=urn,
            type=entity_type.lower(),
            label=name,
            owner=(owners[0] if owners else None),
            last_updated=last_updated,
            description=(desc or None),
            tags=tags,
            upstream=upstream,
            downstream=downstream,
            columns=columns_str,
            open_url=open_url,
        ))

    # Construct the final ExpertResponse
    if matched_assets:
        asset_list_str = "\n".join([f"- {a}" for a in matched_assets])
        answer = f"I searched the data catalog and found the following relevant assets:\n{asset_list_str}"
        confidence = 0.90
    else:
        answer = f"I could not find any data assets matching your request in the catalog."
        confidence = 0.10

    return ExpertResponse(
        confidence_score=confidence,
        referenced_uris=referenced_uris,
        matched_assets=matched_assets_structured,
        data=DataStewardResponse(
            short_answer=answer,
            tool_list=["DataHub GraphQL Search"],
            safety_warnings=["Verify access controls before querying underlying data sources."]
        )
    )


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8085))
    uvicorn.run(app, host="0.0.0.0", port=port)
