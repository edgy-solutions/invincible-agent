"""mesh-registrar — Contract D enforcement at registration time.

Per the deferred build plan in ``c:/tmp/plans/mesh_registrar_gateway.md``,
this service is the architecturally-correct registration mechanism for the
mesh: it accepts a tiny manifest from each engine, validates
``input_uri``/``output_uri`` against Neo4j (ADR-0019 Contract D), then
emits the DataHub MetadataChangeProposal that the doc-tools sensor
materializes into the predicate graph. The agent doesn't ship
``acryl-datahub``; this gateway does, once.

The standing guards in ``tests/routing/test_substrate_invariants.py``
catch Contract D regressions at CI time — that's the second-best version
of what this service does. The real revisit-trigger for shipping the
gateway was "non-CI registrants" (third-party engines, manual ops,
dynamic registration). Tonight ships the architecture; engines migrate
to it incrementally.

Companion components:
  - iagent-mesh-sdk/iagent_mesh/core.py: replaces ``_emit_to_datahub``
    with ``_emit_to_registrar`` (thin HTTP POST to this service).
  - helm/invincible-agent/templates/mesh-registrar.yaml: Deployment +
    Service + ConfigMap.
  - tests/routing/test_substrate_invariants.py: invariants stay; they
    cover regressions that slip past the gateway.

This first version focuses on Contract D enforcement + DataHub emit
+ idempotency. Contract C dual-store verification (wait for Neo4j +
Weaviate Predicate to confirm) and audit-log persistence to Postgres
are stubbed for a v0.2 follow-up.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, List, Literal, Optional

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from neo4j import GraphDatabase
from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://iagent-neo4j:7687")
NEO4J_USERNAME = os.environ.get("NEO4J_USERNAME", "neo4j")
# No default: read from configuration; `_get_neo4j_driver` refuses without it.
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "")

# Normalize the (overloaded) DATAHUB_GMS_URL for the REST emitter — the
# SAME shape collision fixed in the engines' direct-emit fallback: the
# shared agentFleet.env value is the GraphQL form (…/api/graphql, which
# the GraphQL readers need verbatim) while DatahubRestEmitter wants the
# bare GMS base and appends /aspects. Unnormalized, every governance
# emit 404'd at /api/graphql/aspects — fail-soft (saga already
# succeeded, routing unaffected) but the DataHub record never landed.
# One definition of the normalizer, imported with the same in-image/
# repo-root duality as utils.embed in v2_substrate.
try:
    from utils.mesh_registration import _gms_server_base
except ImportError:
    from agent_fleet.utils.mesh_registration import _gms_server_base

DATAHUB_GMS_URL = _gms_server_base(
    os.environ.get("DATAHUB_GMS_URL", "http://datahub-datahub-gms:8080")
)
DATAHUB_TOKEN = os.environ.get("DATAHUB_TOKEN", "")

REGISTRAR_VERSION = "0.1.0"

logger = logging.getLogger("mesh-registrar")
logging.basicConfig(level=logging.INFO)

from fastapi import Depends
# TRANSPORT AUTH (OBSERVE). One implementation, from the mesh membership package: validate
# whatever arrives, log the caller posture per request, REFUSE NOTHING until
# REQUIRE_TRANSPORT_AUTH flips. The announcement is the pre-positioned string the contract
# phase's fresh-deploy test asserts against — an engine that takes the dependency but loses
# the announcement has a real posture the gauge cannot read.
from iagent_mesh.transport_auth import announce as _announce_transport_auth
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth
_announce_transport_auth(component="mesh-registrar")


@asynccontextmanager
async def _refuse_to_start_without_a_delegate(_app: FastAPI):
    """The registrar does not start unless it knows whom it writes for.

    Ruled by the architect, 2026-12-18: every store write names the registrar as a delegate, so
    an unset MESH_REGISTRAR_ON_BEHALF_OF is a refusal at startup, by name
    (`RegistrarIdentityUnset`), and not a failure of the first registration an engine sends.
    The chart already requires the value (`meshRegistrar.onBehalfOfUser`); this is the same rule
    for a registrar started any other way.
    """
    _v2substrate.registrar_initiator()
    # One embedding request, off the event loop, so a run of reuses still knows what the
    # endpoint serves (ruled 2026-12-21). It never stops the start.
    await asyncio.to_thread(_v2substrate.observe_embed_endpoint_at_start)
    yield


app = FastAPI(
    lifespan=_refuse_to_start_without_a_delegate,
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("mesh-registrar"))],
    title="mesh-registrar",
    description="Contract D registration gateway for the agentic data mesh.",
    version=REGISTRAR_VERSION,
)

# ── /version ────────────────────────────────────────────────────────────────────────
# ONE IMPLEMENTATION, MOUNTED PER SERVICE. The import dance matches the other utils:
# engine images flatten `agent_fleet/utils` -> `/app/utils`, the bff image keeps the
# package path. Reports the sha BAKED INTO THE IMAGE, never one a chart injected.
try:  # pragma: no cover - import path differs by runtime
    from utils.version_endpoint import mount_version as _mount_version
except ImportError:  # pragma: no cover
    from agent_fleet.utils.version_endpoint import mount_version as _mount_version
_mount_version(app, "mesh-registrar")

try:  # pragma: no cover - import path differs by runtime
    from utils.process_log import ProcessLog  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.process_log import ProcessLog
app.add_middleware(ProcessLog)  # last, so outermost


# `/health` asks the graph through the SDK's `MeshGraph.store_answers`, the fleet's one probe of
# "does Neo4j answer", with engine-o's in-image/repo-root import duality. The module imports no
# driver: the registrar's own driver is handed to it.
try:
    from utils.mesh_graph import Neo4jGraph  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.mesh_graph import Neo4jGraph

# A store's failure is told as a reason, the exception's type and the sha8 of its text (saf's
# ruling, 2026-12-24).
try:
    from utils.failure_text import failure, read_failure  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.failure_text import failure, read_failure

# Lazy-init the Neo4j driver so /health works even when Neo4j is briefly
# unreachable. /v1/register requires it.
_NEO4J_DRIVER: Optional[Any] = None


def _get_neo4j_driver():
    global _NEO4J_DRIVER
    if _NEO4J_DRIVER is None:
        if not NEO4J_PASSWORD.strip():
            raise RuntimeError("NEO4J_PASSWORD must be set: the graph store's password has no default")
        _NEO4J_DRIVER = GraphDatabase.driver(
            NEO4J_URI, auth=(NEO4J_USERNAME, NEO4J_PASSWORD)
        )
    return _NEO4J_DRIVER


# ---------------------------------------------------------------------------
# Manifest model
# ---------------------------------------------------------------------------

class RegistrationManifest(BaseModel):
    """The body engines POST to ``/v1/register``.

    ADDING A FIELD HERE IS ONE OF SEVEN EDITS. See
    docs/plans/a-registration-property-must-be-enumerated-seven-times.md — the manifest
    accepting a value does not make it reach the router, and every hop that drops it does
    so in silence.

    Mirrors the doc-tools sensor's `mlModel.customProperties` shape so the
    gateway can emit the DataHub MCP without the engine knowing DataHub
    exists.
    """

    name: str = Field(
        description="Stable engine+verb identifier — e.g. 'engine_e_neo4j_expert'. "
                    "Used to derive the DataHub tool_urn; idempotent on this field."
    )
    # Defaulted to "" so a PRESENTATION may omit them -- it supplies the triple
    # form instead and the model validator normalises it onto these three. The
    # validator still REQUIRES all three for tool_kind='Engine', so the default
    # is not a relaxation of engine validation: omit them on an engine and the
    # registration is refused with a named reason.
    verb_iri: str = Field(
        default="",
        description="The verb's canonical IRI — e.g. 'mesh:queryKnowledgeGraph' "
                    "or 'http://invincible-agent/mesh#queryKnowledgeGraph'. "
                    "Engine only; presentations supply predicate_iri."
    )
    input_uri: str = Field(
        default="",
        description="OntologyClass URI for the verb's input. MUST resolve to an "
                    "existing :OntologyClass node in Neo4j (Contract D). "
                    "Engine only; presentations supply subject_uri."
    )
    output_uri: str = Field(
        default="",
        description="OntologyClass URI for the verb's output. MUST resolve to an "
                    "existing :OntologyClass node in Neo4j (Contract D). "
                    "Engine only; presentations supply object_uri."
    )
    endpoint_url: Optional[str] = Field(
        default=None,
        description="Engine's HTTP endpoint that serves this verb. REQUIRED for "
                    "tool_kind='Engine'; MUST BE ABSENT for 'Presentation'."
    )
    slots: List[dict] = Field(
        default_factory=list,
        description="What the verb TAKES — one record per parameter, "
                    "{name, kind, type, required, referent?, values?, default?}, kind being one of "
                    "spoken-mandatory | spoken-optional | handle | ceremony. Derived by "
                    "the engine from its own function signatures, never hand-written. "
                    "The router uses it as the acceptance schema for extracted slots: a "
                    "spoken value for a `handle` kind is refused rather than merged. "
                    "Absent means [] means the router refuses every spoken slot for this "
                    "verb, which is the pre-slot behaviour."
                    " — `referent` IS THE CLASS URI OF WHAT THE SLOT IDENTIFIES, and it was "
                    "missing from this description while engines emitted it: "
                    "utils/slot_declarations.py attaches it from a `referents` map and "
                    "cost_agent/slots.py from `_REFERENT_KIND`. ONLY SPOKEN SLOTS CARRY ONE "
                    "— a handle is resolved by the dispatcher and was never something a "
                    "speaker names, so a handle slot can never parameterise a verb. Listed "
                    "here because the PARAMETERISED_BY derivation reads exactly this field, "
                    "and a shape description that omits the field a consumer depends on is "
                    "read as that field not existing."
    )

    # ── SECOND SPECIES: presentations are triples, not verb edges ────────────
    # Per ADR-0017 a presentation advertises (subject, mesh:rendersAs, archetype).
    # Before this, the manifest modelled verb edges only, so presentations could
    # not go through the gateway at all -- they emitted direct-to-DataHub while
    # the DataHub->Weaviate materialiser was RETIRED (ADR-0006 Addendum), making
    # those emissions audit records that reached nothing. Measured 2026-08-21:
    # 11 presentation URNs in DataHub, 0 rendersAs rows in Weaviate.
    #
    # `tool_kind` DEFAULTS to "Engine" so every existing caller is byte-identical
    # -- no engine manifest changes, no version negotiation, no coordinated deploy.
    tool_kind: Literal["Engine", "Presentation"] = Field(
        default="Engine",
        description="Registration species. 'Engine' = verb edge (reached by "
                    "CALLING endpoint_url). 'Presentation' = rendersAs triple "
                    "(reached by REPLYING, identified by frontend_id).",
    )
    frontend_id: Optional[str] = Field(
        default=None,
        description="Which frontend advertises this presentation (e.g. 'cortex', "
                    "'openddil'). The reached-by-REPLYING counterpart of "
                    "endpoint_url. REQUIRED for tool_kind='Presentation'.",
    )
    subject_uri: Optional[str] = Field(
        default=None,
        description="Presentation only: the output-shape IRI this renders. FULL "
                    "form. Contract-D checked as the edge's input side.",
    )
    predicate_iri: Optional[str] = Field(
        default=None,
        description="Presentation only: constant 'mesh:rendersAs' (ADR-0017). "
                    "COMPACT form -- see the per-position convention below.",
    )
    object_uri: Optional[str] = Field(
        default=None,
        description="Presentation only: the archetype class IRI. FULL form. "
                    "Contract-D checked as the edge's output side.",
    )
    archetype: Optional[str] = Field(
        default=None,
        description="Presentation only: BAML archetype enum string, e.g. "
                    "'KNOWLEDGE_DOCUMENT'.",
    )
    expected_fields: list[str] = Field(
        default_factory=list,
        description="Presentation only: fields the archetype expects in "
                    "structured_data.",
    )
    recomputes: Optional[bool] = Field(
        default=None,
        description="Presentation only: does this view RECOMPUTE against moving "
                    "state? (ADR-0042 Ruling 9.) Tri-state ON PURPOSE — None "
                    "means the component never declared it and is NOT read as "
                    "live. False-by-default and live-by-accident are both lies "
                    "about a component nobody asked. Matches _is_live_view() in "
                    "capability_registry.py (ab0bcfd), which must keep the same "
                    "default or the ruling means different things at each end.",
    )
    owner_persona: str = Field(
        description="Persona for routing decisions — e.g. 'AUDITOR', 'TECH_WRITER'."
    )
    domains: list[str] = Field(
        default_factory=list,
        description="Routable domains this verb applies to — e.g. ['MAINTENANCE']."
    )
    description: Optional[str] = Field(
        default=None, description="Short verb description for hybrid search."
    )
    verb_synonyms: list[str] = Field(default_factory=list)
    verb_anti_synonyms: list[str] = Field(default_factory=list)
    # ADR argument-fit: argument KEYS this verb cannot run without (e.g.
    # ["tag"] for a filterByTag). The eligibility intersection's argument-fit
    # term drops the verb for a query that cannot supply these. Empty (default)
    # = unconstrained → never excluded (conservative, like a null `arity`). The
    # value→arg-key resolver (does the query supply arg X? — needs the arg's
    # vocabulary, e.g. DataHub tags) travels with the concrete verb, not here.
    required_args: list[str] = Field(default_factory=list)
    # QUERY-SHAPE eligibility (ADR-0008 follow-up). "set" = operates on the
    # collection, "single" = operates on one asset, "any"/None = neutral. The
    # supervisor drops POSITIVELY-single verbs for a set-shaped query, so a
    # collection question can never resolve to a single-asset verb.
    #
    # DECLARED, never inferred from definition prose — and until 2026-08-31 it
    # could not be declared: `required_args` reached this manifest but never the
    # Neo4j edge, and `arity` was not a field here at all, while the read side
    # (Cypher RETURN, CompatibleVerb, its constructor, the gate itself) was
    # complete. Both gates therefore ran on null for every verb, which they are
    # written to treat as "never exclude". None → any (never excluded), which
    # keeps an incomplete backfill from over-restricting.
    arity: Optional[str] = Field(default=None)
    cost_class: str = Field(default="medium")
    requires_human_approval: bool = Field(default=False)
    version: str = Field(default="0.1.0")
    openapi_schema: Optional[str] = Field(default=None)
    # Symbolic provider name used by the router's provenance — e.g.
    # 'engine_d' or 'engine_e'. The field exists so /resolve's
    # provenance can answer "which phone book said this?" with the
    # registration's identity instead of the verb's relationship-type
    # (which is what coalesce(r.provider, type(r)) was falling back to
    # before this field landed — and which would make every override
    # say provider=resolveInstance regardless of source the moment a
    # second provider joins). When omitted, the gateway derives it
    # from `name` by stripping the trailing snake_case verb local
    # name (e.g. 'engine_d_resolve_instance' → 'engine_d').
    provider: Optional[str] = Field(
        default=None,
        description=(
            "Symbolic provider name shown in /resolve provenance "
            "(e.g. 'engine_d'). Auto-derived from `name` if omitted."
        ),
    )
    # Per-provider fan-out timeout budget in seconds, advertised to the
    # router so providers can declare their own SLO instead of inheriting
    # the slowest provider's ceiling. Engine D (DataHub GraphQL) is
    # multi-second; Engine E (Neo4j Cypher) is sub-second. When omitted,
    # the router uses its global default (INSTANCE_RESOLVER_TIMEOUT_S).
    timeout_s: Optional[float] = Field(
        default=None,
        description=(
            "Provider-declared fan-out budget in seconds. Defaults to "
            "Engine O's INSTANCE_RESOLVER_TIMEOUT_S when omitted."
        ),
    )

    # THE IDENTIFIER NAMESPACES THIS PROVIDER CLAIMS. RULED 2026-10-12 (architect, lane/saf's
    # Q3): "an identifier namespace (a prefix pattern) is claimed by exactly one engine, declared
    # in that engine's registration. A resolver refuses a fuzzy match across namespaces."
    # Engine-o's resolveInstance fan-out reads this off the edge and refuses another provider's
    # fuzzy candidate for an identifier in a declared namespace. Empty (default) = claims none.
    id_namespaces: list[str] = Field(
        default_factory=list,
        description=(
            "Identifier prefixes this provider owns, e.g. ['HAZ-', 'CSI-']. Another provider's "
            "fuzzy match on an identifier with one of these prefixes is refused at the fan-out."
        ),
    )

    # False leaves the action out of the model's list of actions; it stays registered, callable and
    # authorized. Strict so the string "false" is a 422, not a truthy value. An older engine that
    # omits it registers as offered.
    offered: StrictBool = True

    @field_validator("id_namespaces")
    @classmethod
    def _real_prefixes(cls, v: list[str]) -> list[str]:
        """REFUSED, NOT STRIPPED. A blank prefix claims every identifier; one with whitespace can
        never match a token; a single character is the shape of a string iterated as a list
        (`list("HAZ-")`) and would claim a twenty-sixth of the alphabet. Each is a declaration
        that means something other than what was written, so the registration is refused."""
        out = []
        for p in v:
            q = (p or "").strip()
            if len(q) < 2 or any(ch.isspace() for ch in q):
                raise ValueError(
                    f"id_namespaces entry {p!r} is not a prefix: it must be at least two "
                    f"characters with no whitespace")
            out.append(q)
        return out

    @field_validator("verb_iri", "input_uri", "output_uri")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        # Blank is permitted HERE only so presentations may omit these three;
        # the per-species model validator below rejects blanks for Engines. A
        # whitespace-only value is still normalised to "" rather than passed on.
        return (v or "").strip()

    @model_validator(mode="after")
    def _validate_species(self) -> "RegistrationManifest":
        """Per-species required fields, enforced at ADMISSION.

        The branch must not become a bypass: a Presentation missing its own
        fields is still rejected. That failure mode has already shipped once in
        this arc -- doc-tools' linker demanded verb-shaped fields of every row,
        so presentations were refused as "incomplete" at ERROR level with a
        remedy ("re-register") that could not work. A guard correct for its
        population and blind to a species it was never told about.

        Presentations are NORMALISED onto the verb-edge shape here, so Contract
        D, the saga, the Neo4j MERGE and the Weaviate upsert all run unchanged:
            subject_uri   -> input_uri
            predicate_iri -> verb_iri
            object_uri    -> output_uri

        IRI CONVENTION IS PER-POSITION and is INHERITED, not invented. Verified
        against the 24 live rows on 2026-08-21: the predicate/verb position is
        stored COMPACT ('mesh:rendersAs', 'mesh:queryKnowledgeGraph') while the
        subject/object positions are stored FULL
        ('http://invincible-agent/mesh#OwnershipFact'). Reading "compact = stale"
        and expanding the predicate would make presentations the only row type
        with a full verb_iri. No expansion happens here.
        """
        if self.tool_kind == "Presentation":
            missing = [
                f for f in ("subject_uri", "predicate_iri", "object_uri",
                            "archetype", "frontend_id")
                if not (getattr(self, f) or "").strip()
            ]
            if missing:
                raise ValueError(
                    f"tool_kind='Presentation' requires {missing}. A presentation "
                    f"missing its own fields is rejected, not waved through."
                )
            if self.endpoint_url:
                # REJECTED, not ignored. A presentation is not callable. Silently
                # accepting an endpoint would let a caller advertise one and
                # produce a row that dispatch might later try to invoke -- a
                # field nobody calls is a claim nobody audits.
                raise ValueError(
                    "tool_kind='Presentation' must NOT carry endpoint_url: a "
                    "presentation is reached by REPLYING (frontend_id), not by "
                    "calling. Use frontend_id."
                )
            # Normalise onto the verb-edge shape the write path already speaks.
            object.__setattr__(self, "verb_iri", self.predicate_iri.strip())
            object.__setattr__(self, "input_uri", self.subject_uri.strip())
            object.__setattr__(self, "output_uri", self.object_uri.strip())
        else:
            if not (self.endpoint_url or "").strip():
                raise ValueError(
                    "tool_kind='Engine' requires endpoint_url (the verb is "
                    "reached by CALLING it)."
                )
            for f in ("verb_iri", "input_uri", "output_uri"):
                if not (getattr(self, f) or "").strip():
                    raise ValueError(f"tool_kind='Engine' requires {f}.")
        return self


class RegistrationResult(BaseModel):
    status: str = Field(description="'registered', 'updated', or 'rejected'.")
    tool_urn: str
    contract_d_check: dict
    datahub_response: Optional[dict] = None
    reason: Optional[str] = None


# ---------------------------------------------------------------------------
# Contract D — validate input/output URIs resolve to real OntologyClass nodes
# ---------------------------------------------------------------------------

def _derive_provider(name: str, verb_iri: str) -> str:
    """Derive a symbolic provider name from a registration ``name`` by
    stripping the verb's snake_case local-name suffix.

    Examples:
      ('engine_d_resolve_instance',  'mesh:resolveInstance') -> 'engine_d'
      ('engine_e_neo4j_expert',       'mesh:queryKnowledgeGraph') -> 'engine_e_neo4j_expert'
      ('engine_a_lookup_ownership',   'mesh:lookupOwnership')    -> 'engine_a'

    Falls back to ``name`` unchanged when the suffix doesn't match — at
    worst the provenance shows the full registration name, which is
    still more diagnostic than the relationship-type fallback the
    discovery Cypher would otherwise hit.
    """
    import re

    if ":" in verb_iri:
        verb_local = verb_iri.split(":", 1)[1]
    else:
        verb_local = verb_iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1]
    # camelCase → snake_case
    verb_snake = re.sub(r"(?<!^)(?=[A-Z])", "_", verb_local).lower()
    suffix = f"_{verb_snake}"
    if name.endswith(suffix):
        return name[: -len(suffix)] or name
    return name


# The class whose presence means THE ONTOLOGY INGEST REACHED ITS TERMINAL STATE.
#
# "Is the class graph populated?" has three plausible definitions and only one is safe:
#
#   count(:OntologyClass) > 0   — WRONG. True the instant the FIRST class lands, so the
#                                 window just gets narrower: registrations arriving mid-ingest
#                                 are told the substrate is ready and get a permanent 422 for
#                                 a class that was three seconds from existing.
#   "all classes present"       — unknowable. The registrar cannot enumerate what the manifest
#                                 was supposed to produce; that set lives in prime_databases.py
#                                 and in whatever domain TTLs a given deployment adds.
#   a SENTINEL class            — RIGHT, and the pattern this codebase already uses. The
#                                 re-register hook waits on exactly this node for exactly this
#                                 reason (helm values: primeSubstrate.reregisterEngines.
#                                 sentinelUri). Presence means the ingest RAN TO COMPLETION,
#                                 not that it started.
#
# Keep this in step with the helm sentinel; they are answering the same question and a drift
# between them means the hook and the registrar disagree about when the substrate is ready.
# COMMA-SEPARATED, and EVERY entry must be present for the substrate to count as
# ready. A single sentinel proves only that ONE ontology landed: prime launches
# its ingests concurrently and out of order, so idp#Dataset (10th of 12) goes
# green while mesh_system (12th) is still QUEUED. Observed 2026-08-21 on the helm
# side, where the single-uri wait reported ready on its FIRST poll and the
# re-register job finished in 47s with the mesh ingest still queued.
_SUBSTRATE_SENTINEL_URI = os.getenv(
    "MESH_REGISTRAR_SUBSTRATE_SENTINEL",
    "http://invincible-agent/idp#Dataset,http://invincible-agent/mesh#ChartWidget",
)


def _canonical_uri(uri: str) -> str:
    """Resolve a CURIE to the full IRI the graph stores, or return the value unchanged.

    THE ONE EXPANSION, done at the boundary so every downstream query — Contract D, the
    saga's MERGE, its COMPENSATE, its read-back PROBE — receives the canonical form. Four
    queries expanding independently is four things that must agree forever; one is one.

    THE NAMESPACE COMES FROM THE GRAPH, never a baked-in prefix map. This image carries
    neither the ontology TTLs nor `agent_fleet/utils`, so any map compiled in here would be
    a second copy that drifts out of step with the ontologies — which is precisely how this
    defect reached a fourth instance.

    Unchanged on every uncertainty: already an IRI, no colon, unknown prefix, ambiguous
    match, or an unreachable graph. Returning the input means the caller's own "missing"
    reporting still fires and says the same thing it always did. A silent wrong expansion
    would be far worse than a loud unresolved one.
    """
    if not uri or "://" in uri or ":" not in uri:
        return uri
    prefix, _, local = uri.partition(":")
    if not prefix or not local:
        return uri
    suffix = f"/{prefix}#{local}"
    try:
        driver = _get_neo4j_driver()
        with driver.session() as session:
            rec = session.run(
                """
                MATCH (c:OntologyClass) WHERE c.uri ENDS WITH $suffix
                RETURN collect(DISTINCT c.uri) AS uris
                """,
                suffix=suffix,
            ).single()
        uris = (rec["uris"] if rec else []) or []
    except Exception as exc:  # noqa: BLE001 -- never fail a registration on the lookup
        logger.warning(
            "CURIE expansion failed for %s: %s — passing through", uri, failure(exc, "NEO4J_URI"))
        return uri
    if len(uris) == 1:
        return uris[0]
    if len(uris) > 1:
        # AMBIGUOUS, AND SAID SO. Two namespaces ending `/cost#` make this CURIE genuinely
        # undecidable; guessing would bind a verb to a class nobody chose. `mesh:` really is
        # declared twice across the TTLs (invincible-agent and internal), so this is a live
        # possibility rather than a hypothetical.
        logger.warning(
            "CURIE %s is ambiguous — %d namespaces match %s: %s. Passing through unexpanded; "
            "declare the full IRI in the manifest.", uri, len(uris), suffix, sorted(uris),
        )
    return uri


def _contract_d_check(input_uri: str, output_uri: str) -> dict:
    """Verify both URIs exist as :OntologyClass nodes in Neo4j.

    Returns ``{"ok": bool, "missing": [..], "checked": [..], "substrate_ready": bool,
    "sentinel": str}``.

    ``substrate_ready`` is the DISCRIMINANT, and it exists because a bare "missing"
    answers two questions at once whose repairs are opposites:

      * the class graph is not populated YET (an engine booted ahead of the ontology
        ingest) — becomes true on its own, so the caller should RETRY;
      * these classes will NEVER exist (no TTL declares them) — a human must fix the
        ontology, so retrying is an infinite loop against a real defect.

    The ENGINE cannot tell these apart: from inside one rejection they are the same
    ``missing: [...]``. ADR-0006's addendum had to choose, and chose permanent — correct
    for the second case, and the reason a work cluster sat unrouted until someone
    restarted a pod by hand. The registrar CAN tell them apart, because it is the only
    party that sees both the requested URIs and the state of the graph. So it decides
    here and says which one it means in the status code (see the caller).

    Only probed when something is actually missing: the happy path keeps its single query.
    """
    driver = _get_neo4j_driver()
    with driver.session() as session:
        rec = session.run(
            """
            // CURIE OR FULL IRI. The canonical form is the full IRI and the graph holds
            // 1049 of them against 1 CURIE-shaped value — but manifests declare
            // `cost:CategoryBreakdown`, and this check was an EXACT string match on `uri`.
            // A CURIE therefore could never match, no matter how many times the substrate
            // was primed or the pods rolled.
            //
            // MEASURED 2026-09-08: six presentations refused with `missing` naming classes
            // that were present in the graph the whole time — CategoryBreakdown,
            // SupplierConcentration, RateComparison, UnitPriceTrend, LaborComposition,
            // RateAssumptions. The refusal reads as "the ontology is incomplete", which
            // sends an operator to the prime; the prime cannot fix a form mismatch, so the
            // remedy became "roll it again", and a roll is a retry storm that makes a
            // PERMANENT failure look intermittent.
            //
            // Fourth instance of the prefix defect in this repo. The others were caught by
            // the row not matching; here the check REPORTED the class absent, which is worse
            // — it accused the ontology.
            //
            // THE NAMESPACE IS RESOLVED AGAINST THE GRAPH, not a hand-list. The graph IS the
            // loaded ontologies, so a prefix map baked into this image would be a second
            // copy that drifts — which is how instance three became instance four. The
            // suffix is anchored on `/` so `cost:X` cannot match a namespace merely ENDING
            // in the letters "cost".
            //
            // Belt-and-braces only: `test_manifests_declare_full_iris` lints the declaring
            // side, so a CURIE should never reach here in the first place.
            UNWIND $uris AS uri
            WITH uri,
                 CASE WHEN uri CONTAINS '://' THEN null
                      ELSE '/' + split(uri, ':')[0] + '#' + split(uri, ':')[1] END AS suffix
            WITH uri, suffix
            WHERE NOT EXISTS {
                MATCH (c:OntologyClass)
                WHERE c.uri = uri OR (suffix IS NOT NULL AND c.uri ENDS WITH suffix)
            }
            RETURN collect(uri) AS missing
            """,
            uris=[input_uri, output_uri],
        ).single()
        missing = rec["missing"] if rec else [input_uri, output_uri]

        substrate_ready = True
        sentinels = [u.strip() for u in _SUBSTRATE_SENTINEL_URI.split(",") if u.strip()]
        if missing and sentinels:
            # ALL, not ANY. Answering "is the substrate ready" from one class is
            # what let the boot race survive a guard built specifically for it.
            srec = session.run(
                """
                // SAME RULE AS THE CHECK ABOVE, deliberately, even though sentinels are
                // configured as full IRIs today and match exactly. Leaving one `uri`-keyed
                // site un-expanded is precisely how the prefix defect reached its fourth
                // instance: each site looked fine in isolation and nobody held the
                // population. A sentinel set to a CURIE would otherwise report the
                // substrate permanently un-ready, which flips every Contract D rejection
                // from permanent to deferred — a silent inversion of the discriminant this
                // whole function exists to provide.
                UNWIND $sentinel_uris AS uri
                WITH uri,
                     CASE WHEN uri CONTAINS '://' THEN null
                          ELSE '/' + split(uri, ':')[0] + '#' + split(uri, ':')[1] END AS suffix
                WITH uri, suffix
                WHERE NOT EXISTS {
                    MATCH (c:OntologyClass)
                    WHERE c.uri = uri OR (suffix IS NOT NULL AND c.uri ENDS WITH suffix)
                }
                RETURN collect(uri) AS absent
                """,
                sentinel_uris=sentinels,
            ).single()
            substrate_ready = not (srec["absent"] if srec else sentinels)

    return {
        "ok": not missing,
        "missing": missing,
        "checked": [input_uri, output_uri],
        # An EMPTY sentinel setting disables the discrimination and restores the
        # always-permanent behaviour — an announced escape hatch for a deployment whose
        # ontology legitimately has no idp layer, so it is never silently in force.
        "substrate_ready": substrate_ready,
        "sentinel": _SUBSTRATE_SENTINEL_URI,
    }


# ---------------------------------------------------------------------------
# DataHub MCP emission
# ---------------------------------------------------------------------------

def _emit_to_datahub(manifest: RegistrationManifest, tool_urn: str) -> dict:
    """Build + emit the MetadataChangeProposalWrapper for this registration.

    Lazy-imported so the rest of the service starts even if acryl-datahub
    is mis-configured (only /v1/register exercises the path).
    """
    from datahub.emitter.mcp import MetadataChangeProposalWrapper
    from datahub.emitter.rest_emitter import DatahubRestEmitter
    from datahub.metadata.schema_classes import MLModelPropertiesClass

    # IMPORTANT: keys MUST use the ``mesh_`` prefix to match the
    # doc-tools aitool sensor's expected property names — it reads
    # ``mesh_verb_iri`` / ``mesh_input_uri`` / ``mesh_output_uri`` and
    # rejects with ``incomplete`` props otherwise. Bare names without the
    # prefix were the first real gateway↔sensor protocol bug, discovered
    # when engine-d/e/w opted in and silently failed materialization.
    # Mirror exactly the legacy direct-emit path in
    # ``agent_fleet/utils/mesh_registration.py``.
    custom_props = _build_custom_properties(manifest)

    props = MLModelPropertiesClass(
        description=manifest.description or "",
        customProperties=custom_props,
    )
    mcp = MetadataChangeProposalWrapper(
        entityType="mlModel",
        entityUrn=tool_urn,
        aspectName="mlModelProperties",
        aspect=props,
        changeType="UPSERT",
    )

    emitter = DatahubRestEmitter(
        gms_server=DATAHUB_GMS_URL,
        token=DATAHUB_TOKEN if DATAHUB_TOKEN else None,
    )
    emitter.emit(mcp)
    return {"tool_urn": tool_urn, "aspect": "mlModelProperties", "ok": True}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

# Telemetry census: /health reports spans the leaf lost. telemetry.py sits at /app in the
# fleet image; guarded so a missing shim never breaks startup (None = nothing emitted).
try:
    from telemetry import emit_misses
except Exception:  # pragma: no cover -- telemetry never load-bearing
    def emit_misses():  # type: ignore[misc]
        return None


@app.get("/health")
def health(response: Response) -> dict:
    """Readiness probe: DB-reachability check, through `MeshGraph.store_answers`.

    The `try` is for building the driver, which raises when the password is unset or the URI is
    bad; `store_answers` never raises, and a graph that does not answer is its `unreachable`.
    `neo4j_error` is a reason, the exception's type and a sha8.
    """
    db_ok = False
    db_error = None
    try:
        probe = Neo4jGraph(driver=_get_neo4j_driver()).store_answers()
        db_ok = probe.outcome == "answered"
        if not db_ok:
            db_error = read_failure(probe)
    except Exception as e:
        db_error = failure(e)
    # `/health` is the READINESS probe for this service
    # (helm/invincible-agent/templates/mesh-registrar.yaml) and `/v1/healthz` is the
    # LIVENESS probe. This endpoint already MEASURED bolt reachability and reported it in
    # the body, but returned 200 either way — and a kubelet probe reads the status code,
    # never the body. So the check ran, its premise was true, and the probe it was wired
    # to could not see the answer it had computed. A registrar that cannot reach bolt
    # cannot do its only job (it is the sole writer of predicate edges), so it belongs out
    # of the Service endpoints until it can.
    if not db_ok:
        response.status_code = 503
    return {
        "status": "ok" if db_ok else "degraded",
        "neo4j_reachable": db_ok,
        "neo4j_error": db_error,
        "version": REGISTRAR_VERSION,
        "telemetry_misses": emit_misses(),
        # WHICH MANIFEST SPECIES THIS BUILD ACCEPTS — a CHECKABLE FACT, so a
        # caller never has to infer capability from a rejection, and a
        # deploy-ordering fallback has an observable retirement condition
        # instead of a log line.
        #
        # The first version of engine-f's fallback keyed its retirement on
        # `kubectl logs | grep "VIA GATEWAY"`. That engine's logger was dropping
        # records, so the condition could never be observed even on success —
        # a condition that cannot be observed is not a condition. Reading it
        # from here cannot rot the same way: it is the server answering about
        # itself, and its absence is as meaningful as its content.
        "manifest_species": sorted(
            RegistrationManifest.model_fields["tool_kind"].annotation.__args__
        ),
        # ── VECTOR COVERAGE, EXPOSED SO IT CANNOT HIDE AGAIN ─────────────────
        # The write path embeds each Predicate row and, ON EMBED FAILURE, writes
        # the row WITHOUT a vector rather than blocking the saga — a correct
        # degrade-don't-block decision whose comment says "a backfill can
        # populate vectors once the gateway is restored".
        #
        # Nobody ever ran that backfill, because nobody knew the gateway had
        # never been up: LLM_BASE_URL was unset, every registration printed a
        # warning, and the Predicate collection sat at 65 rows and ZERO vectors
        # while verb nomination silently ran BM25-only for months. A whole
        # architecture bake-off was measured on the degraded path.
        #
        # The fallback worked exactly as designed AND BECAME PERMANENT — the
        # same shape as ADR-0006's preserved linker. What was missing was not
        # the embed and not the fallback; it was any surface on which
        # "rows without vectors" was VISIBLE. This is that surface.
        **_vector_coverage(),
        # Predicate rows whose stored vector was reused (embed skipped) since process start.
        "embeds_reused": _v2substrate._EMBED_REUSED["n"],
    }





def row_is_vectorized(vector_field) -> bool:
    """True only if the row carries at least one NON-EMPTY vector.

    Public and standalone so it can be tested against both shapes without a
    live Weaviate. The rule is one line; the reason it is a named function is
    that getting it wrong is silent and self-congratulatory.

    Weaviate returns ``{"default": []}`` for an unvectorized row — a TRUTHY
    dict holding an EMPTY vector. Testing the dict says "vectorized" for every
    row in a collection with zero vectors, which is exactly the state this
    counter exists to detect.
    """
    return any(len(v) > 0 for v in (vector_field or {}).values())


def _vector_coverage() -> dict:
    """How many Predicate rows carry a vector, as a health fact.

    Reported rather than asserted: a registrar that refuses to be healthy
    because an embedding endpoint is down would turn a degraded-but-working
    nomination path into an outage, which is the trade the write path already
    correctly declined to make. The number is here so the degradation is
    COUNTABLE — an unread warning is not a signal, and this defect survived by
    being representable only in a log line nobody grepped.
    """
    try:
        client = _get_weaviate_client()
        coll = client.collections.get("Predicate")
        total = 0
        vectorized = 0
        for obj in coll.iterator(include_vector=True):
            total += 1
            # MEASURE THE VECTOR, NOT THE DICT THAT HOLDS IT. The first version
            # of this guard tested `if getattr(obj, "vector", None) or {}` —
            # and Weaviate returns {"default": []} for an UNVECTORIZED row.
            # That dict is TRUTHY, so the check reported 65/65 vectorized on a
            # collection where 51 rows held an empty vector. The guard written
            # to expose this exact defect would have concealed it, and the
            # concealment would have looked like a fix.
            #
            # Same family as a token-check that matches its own explanatory
            # comment: the test inspected the CONTAINER when the claim was
            # about the CONTENT.
            if row_is_vectorized(getattr(obj, "vector", None)):
                vectorized += 1
        return {
            "predicate_rows": total,
            "predicate_rows_vectorized": vectorized,
            "predicate_vector_coverage": (
                round(vectorized / total, 3) if total else None
            ),
        }
    except Exception as exc:  # noqa: BLE001
        # A health endpoint must not fail because a diagnostic could not run.
        return {"predicate_vector_coverage_error": failure(exc)}


def _build_custom_properties(manifest: "RegistrationManifest") -> dict:
    """Build the DataHub ``customProperties`` bag for either species.

    Extracted so the two-species discrimination is testable without a DataHub,
    a Neo4j or a Weaviate. The alternative was two skipped tests, and a skipped
    arm proves nothing -- these cover the discriminator riding in the data and
    the popped endpoint, which are the design's load-bearing calls.
    """
    provider = manifest.provider or _derive_provider(manifest.name, manifest.verb_iri)
    custom_props = {
        "mesh_is_registration":         "true",
        "mesh_verb_iri":                manifest.verb_iri,
        "mesh_input_uri":               manifest.input_uri,
        "mesh_output_uri":              manifest.output_uri,
        "mesh_endpoint_url":            manifest.endpoint_url or "",
        "mesh_owner_persona":           manifest.owner_persona,
        "mesh_domains":                 ",".join(manifest.domains),
        "mesh_cost_class":              manifest.cost_class,
        "mesh_requires_human_approval": str(manifest.requires_human_approval).lower(),
        "mesh_verb_synonyms":           ",".join(manifest.verb_synonyms),
        "mesh_verb_anti_synonyms":      ",".join(manifest.verb_anti_synonyms),
        "mesh_required_args":           ",".join(manifest.required_args),
        "mesh_arity":                   manifest.arity or "",
        "mesh_version":                 manifest.version,
        "mesh_registrar_version":       REGISTRAR_VERSION,
        "mesh_provider":                provider,
        # Audit parity: the DataHub record should say everything the substrate was told.
        # JSON rather than the comma-join used by the list-of-strings fields next door —
        # these are records, and ",".join would flatten them into nonsense.
        "mesh_slots":                   json.dumps([dict(s) for s in (manifest.slots or [])]),
        "mesh_id_namespaces":           ",".join(manifest.id_namespaces),
        "mesh_offered":                 "true" if manifest.offered else "false",
    }
    # THE DISCRIMINATOR RIDES IN THE DATA. `mesh_tool_kind` is written for BOTH
    # species so a consumer never has to infer the shape from which fields
    # happen to be present. On the doc-tools side this key already existed and
    # nothing branched on it -- declared but unwired -- which is exactly how
    # presentations got rejected as malformed engines for weeks.
    custom_props["mesh_tool_kind"] = manifest.tool_kind

    if manifest.tool_kind == "Presentation":
        # The SPO triple, under the same key names the legacy direct-emit path
        # in agent_fleet/utils/mesh_registration.py writes, so a row emitted by
        # the gateway is byte-comparable with one emitted before the gateway
        # learned this species.
        custom_props["mesh_subject_uri"] = manifest.subject_uri or ""
        custom_props["mesh_predicate_iri"] = manifest.predicate_iri or ""
        custom_props["mesh_object_uri"] = manifest.object_uri or ""
        custom_props["mesh_archetype"] = manifest.archetype or ""
        custom_props["mesh_expected_fields"] = json.dumps(list(manifest.expected_fields))
        custom_props["mesh_frontend_id"] = manifest.frontend_id or ""
        # A presentation is not callable; there is no endpoint to advertise.
        # Popped rather than left blank so no consumer can read "" as a URL.
        custom_props.pop("mesh_endpoint_url", None)

    if manifest.timeout_s is not None:
        custom_props["mesh_timeout_s"] = str(manifest.timeout_s)
    if manifest.openapi_schema:
        custom_props["mesh_openapi_schema"] = manifest.openapi_schema
    return custom_props

def _refused_fields(errors) -> list[str]:
    """The manifest's own names for the fields a 422 refused, each once, and nothing else.

    An error's `input` and `msg` can repeat what was sent, and so can its location when a body
    names a field the manifest does not have. So a name is printed only when it is one of
    `RegistrationManifest`'s; a body refused as a whole, or anything unlisted, is `body`.
    """
    names = []
    for error in errors:
        loc = error.get("loc") or ()
        name = loc[1] if len(loc) > 1 and loc[1] in RegistrationManifest.model_fields else "body"
        if name not in names:
            names.append(name)
    return names


@app.exception_handler(RequestValidationError)
async def _log_a_malformed_registration(request: Request, exc: RequestValidationError):
    """FastAPI's own 422, unchanged, with one log line here: this is where an operator reads which
    fields were refused."""
    logger.warning("Refused a malformed request (422). Fields: %s", ", ".join(_refused_fields(exc.errors())))
    return await request_validation_exception_handler(request, exc)


@app.post("/v1/register", response_model=RegistrationResult)
def register(manifest: RegistrationManifest) -> RegistrationResult:
    """Register a verb in the mesh (v0.2 atomic-saga path).

    Per ADR-0006 §Addendum (2026-06-13):

      1. Contract D validation — input/output URIs MUST exist as
         :OntologyClass nodes in Neo4j. Rejected with 422 if not.
      2. v0.2 saga: bounded forward-retry on Neo4j MERGE → Weaviate
         upsert → dual-store read-back probe. On exhausted retries,
         compensate (DELETE whatever wrote) and return 503 against
         clean substrate. The conjunctive-read invariant
         (``/classify_predicate`` only sees verbs present in BOTH
         stores) makes any benignly-orphan'd half-write unrouted;
         compensation failure logs loudly but doesn't fail-the-fail.
      3. DataHub MCP emit is governance history, queued out-of-band
         AFTER the saga succeeds. Emit failure does NOT block the 200
         (per the priors: substrate writes are the gate; DataHub is
         the audit log). A failed emit logs loudly and the gateway
         continues; a future reconciler closes the gap.
    """
    tool_urn = (
        f"urn:li:mlModel:(urn:li:dataPlatform:mesh,{manifest.name},PROD)"
    )

    # Step 0: CANONICALISE THE URIs, ONCE, AT THE BOUNDARY.
    #
    # Canonical form is the full IRI. Manifests declare CURIEs (`cost:LaborComposition`),
    # and every Cypher below matches `uri` exactly — Contract D, the saga's MERGE, its
    # COMPENSATE and its read-back PROBE. Expanding inside each query would be four
    # expansions that must agree forever; expanding here is one, and everything downstream
    # sees the form the graph actually stores.
    #
    # MEASURED 2026-09-08, AND THE SEQUENCE IS THE LESSON. Fixing only Contract D let the
    # manifest through the gate and straight into `merge_neo4j_predicate_edge`, which failed
    # the same way one layer deeper — "MATCH returned no record. Input or output
    # OntologyClass missing? input_uri='cost:LaborComposition'" — and the saga retried it a
    # dozen times, which is what turned a silent refusal into 503s for every other engine
    # registering at the same time. A gate fix that does not follow the value to its
    # consumers moves the failure rather than removing it.
    #
    # The census in `tests/test_a_curie_is_not_a_missing_class.py` had already named
    # `v2_substrate.py` as an open site. It was right, and it was right one commit early.
    manifest = manifest.model_copy(update={
        "input_uri": _canonical_uri(manifest.input_uri),
        "output_uri": _canonical_uri(manifest.output_uri),
    })

    # Step 1: Contract D (unchanged — read-only check, runs before any write).
    cd = _contract_d_check(manifest.input_uri, manifest.output_uri)
    if not cd["ok"]:
        # THE SUBSTRATE IS NOT READY — this is a TIMING fact, not a contract violation.
        # The sentinel is absent, so the ontology ingest has not reached its terminal
        # state and these classes may be seconds from existing. 503 rather than 422 puts
        # it on the SDK's existing retry ladder (>=500 -> bounded exponential backoff),
        # so an engine that booted ahead of the ingest heals itself instead of serving
        # unregistered until a human notices. Bounded, so a sentinel that never arrives
        # still ends at the same loud named alarm rather than looping forever.
        if not cd["substrate_ready"]:
            logger.warning(
                "Contract D DEFERRED for %s: missing %s, but sentinel %s is absent — "
                "the ontology ingest has not completed. Returning 503 (retryable): this "
                "is an ordering race, not a contract violation.",
                tool_urn, cd["missing"], cd["sentinel"],
            )
            raise HTTPException(
                status_code=503,
                detail={
                    "status": "deferred",
                    "tool_urn": tool_urn,
                    "contract_d_check": cd,
                    "reason": (
                        f"Ontology substrate not ready: sentinel {cd['sentinel']} is "
                        "absent, so the class graph is not yet populated to its terminal "
                        "state. The requested URIs may exist once the ingest completes — "
                        "this is RETRYABLE and is NOT a Contract D violation."
                    ),
                },
            )

        # The substrate IS ready and these URIs still do not resolve. That is a real,
        # permanent contract violation: no source declares these classes, and no amount
        # of retrying or restarting will conjure them. Unchanged 422, unchanged alarm —
        # this is the case ADR-0006's ruling was written for.
        logger.warning(
            "Contract D rejection for %s: missing %s (substrate IS ready — sentinel %s "
            "present, so this is a genuine declaration gap, not a boot race)",
            tool_urn, cd["missing"], cd["sentinel"],
        )
        raise HTTPException(
            status_code=422,
            detail={
                "status": "rejected",
                "tool_urn": tool_urn,
                "contract_d_check": cd,
                "reason": (
                    "input_uri and/or output_uri don't resolve to any "
                    ":OntologyClass node in Neo4j, and the ontology ingest HAS "
                    "completed (sentinel present) — so no TTL declares them. "
                    "Declare the class in its ontology and re-ingest; retrying "
                    "cannot help. NB a seeder that MERGEs endpoint classes can mask "
                    "this locally while every fresh cluster fails (mesh#DispositionReview, "
                    "2026-08-14)."
                ),
            },
        )

    # Step 2: v0.2 atomic-saga path.
    # Derive provider here so it lands on the substrate edge, not just
    # the DataHub MCP — Engine O's discovery Cypher reads `r.provider`.
    provider = manifest.provider or _derive_provider(manifest.name, manifest.verb_iri)
    rel_props = _build_rel_props_for_saga(
        manifest=manifest,
        provider=provider,
        tool_urn=tool_urn,
    )
    try:
        saga_outcome = _run_saga(
            manifest=manifest,
            tool_urn=tool_urn,
            provider=provider,
            rel_props=rel_props,
        )
    except Exception as e:
        # Last-resort: saga itself crashed (not a step failure). Treat
        # as 503 with no compensation guaranteed.
        logger.error("v0.2 saga crashed for %s: %s", tool_urn, failure(e))
        raise HTTPException(
            status_code=503,
            detail={
                "status": "rejected",
                "tool_urn": tool_urn,
                "contract_d_check": cd,
                "reason": (
                    f"v0.2 saga crashed (not a step failure): "
                    f"{failure(e)}. "
                    f"Substrate state is undefined; retry will converge."
                ),
            },
        )

    if saga_outcome.http_code != 200:
        # Saga ran but compensated. The conjunctive-read invariant
        # guarantees the half-write (if any survived compensation) is
        # unroutable; caller can retry safely.
        raise HTTPException(
            status_code=saga_outcome.http_code,
            detail={
                "status": saga_outcome.status,
                "tool_urn": tool_urn,
                "contract_d_check": cd,
                "reason": saga_outcome.reason,
                "saga": {
                    "neo4j_written": saga_outcome.neo4j_written,
                    "weaviate_written": saga_outcome.weaviate_written,
                    "forward_retry_attempts": saga_outcome.forward_retry_attempts,
                    "elapsed_s": round(saga_outcome.elapsed_s, 3),
                },
            },
        )

    # Step 3: DataHub MCP emit (governance history, out-of-band — failure
    # does NOT block the 200 because the substrate is already consistent
    # via the saga). v0.2.1 will move this into a background queue with
    # retry + dead-letter; for now we attempt it inline and log on
    # failure.
    datahub_resp: Optional[dict] = None
    try:
        datahub_resp = _emit_to_datahub(manifest, tool_urn)
    except Exception as e:
        logger.warning(
            "DataHub emit failed AFTER saga succeeded for %s: %s. "
            "Substrate is consistent; governance record will be "
            "reconciled by a future tick. Not blocking the 200.",
            tool_urn, failure(e, "DATAHUB_GMS_URL"),
        )

    logger.info(
        "Registered %s (verb=%s) via v0.2 saga: retries=%d elapsed=%.2fs",
        tool_urn, manifest.verb_iri,
        saga_outcome.forward_retry_attempts, saga_outcome.elapsed_s,
    )
    return RegistrationResult(
        status="registered",
        tool_urn=tool_urn,
        contract_d_check=cd,
        datahub_response=datahub_resp,
    )


# ---------------------------------------------------------------------------
# v0.2 saga wiring — lifts the substrate writers into the request path.
# ---------------------------------------------------------------------------

# Dual import: dev uses the full package path; the container ships
# main.py at /app/main.py with v2_saga/v2_substrate as sibling modules
# (no package context), so the relative form fails on boot. Same shape
# as engine-o's instance_resolution import (commit 75a8011).
try:
    from agent_fleet.mesh_registrar import v2_saga
    from agent_fleet.mesh_registrar import v2_substrate as _v2substrate  # noqa: F401 — used by tests
except ImportError:
    import v2_saga  # type: ignore[no-redef]
    import v2_substrate as _v2substrate  # type: ignore[no-redef] # noqa: F401

_WEAVIATE_CLIENT_SINGLETON = None  # lazy-init via _get_weaviate_client()


def _get_weaviate_client():
    """Lazy-init the Weaviate client via the fleet-shared factory.

    Critically uses ``agent_fleet/utils/weaviate_utils.create_weaviate_client``
    which parses the ``host:port`` form ``WEAVIATE_HTTP_HOST`` is published
    as in the configmap (``iagent-weaviate:8080``). A naive
    ``http_host=os.getenv("WEAVIATE_HTTP_HOST")`` + ``http_port=8080``
    pair would try to dial ``iagent-weaviate:8080:8080`` — caught at
    cutover.
    """
    global _WEAVIATE_CLIENT_SINGLETON
    if _WEAVIATE_CLIENT_SINGLETON is not None:
        try:
            if _WEAVIATE_CLIENT_SINGLETON.is_connected():
                return _WEAVIATE_CLIENT_SINGLETON
        except Exception:
            _WEAVIATE_CLIENT_SINGLETON = None

    # Dual import — container has utils as a top-level path; dev uses
    # the full package path.
    try:
        from agent_fleet.utils.weaviate_utils import create_weaviate_client
    except ImportError:
        from utils.weaviate_utils import create_weaviate_client  # type: ignore[no-redef]

    _WEAVIATE_CLIENT_SINGLETON = create_weaviate_client()
    return _WEAVIATE_CLIENT_SINGLETON


def _build_rel_props_for_saga(
    *, manifest: RegistrationManifest, provider: str, tool_urn: str
) -> dict:
    """Build the property bag that lands on the Neo4j relationship.

    THE LIVE WRITE. doc-tools' `_build_relationship_properties` is RETIRED (ADR-0006
    §Addendum, 2026-06-13) and reaches no live edge; this function is what a reader
    looking for "where does the property get written" actually wants.

    NEO4J TAKES PRIMITIVES OR ARRAYS OF PRIMITIVES — never maps. Anything structured is
    stored as its JSON string and decoded on the read side. One of seven sites; see
    docs/plans/a-registration-property-must-be-enumerated-seven-times.md.

    Mirrors what ``aitool_linker._build_relationship_properties`` produced
    from the customProperties — but constructed directly from the
    manifest so v0.2's path doesn't pass through the sensor's allowlist
    drift bug class (doc-tools 540fbd5 family).
    """
    return {
        # The identity pair. merge_neo4j_predicate_edge CHECKS these two against the
        # EdgeIdentity it builds and then drops them from the payload: the SDK writer sets
        # both on MATCH and CREATE from the identity, and refuses a payload that names them.
        "iri": manifest.verb_iri,
        "_tool_urn": tool_urn,
        # Discoverable properties Engine O reads.
        "endpoint_url": manifest.endpoint_url,
        "owner_persona": manifest.owner_persona or "",
        "domains": list(manifest.domains or []),
        "cost_class": manifest.cost_class,
        "requires_human_approval": bool(manifest.requires_human_approval),
        "synonyms": list(manifest.verb_synonyms or []),
        "anti_synonyms": list(manifest.verb_anti_synonyms or []),
        "version": manifest.version,
        "provider": provider,
        # WHAT THE VERB TAKES, AS A JSON STRING — and the string is not laziness.
        #
        # A Neo4j property value may only be a primitive or an ARRAY OF PRIMITIVES, and
        # `slots` is a list of MAPS. Measured against the sandbox graph in a rolled-back
        # transaction, one property, three value shapes:
        #
        #   [{"name": "group_by", ...}]     REJECTED  Neo.ClientError.Statement.TypeError
        #                                             "Property values can only be of
        #                                              primitive types or arrays thereof"
        #   '[{"name": "group_by", ...}]'   ACCEPTED
        #   ["A", "B"]                      ACCEPTED  (control — the `domains` idiom)
        #
        # So the conversion happens HERE, at the Neo4j boundary where the constraint
        # actually lives, rather than in the manifest — which stays a typed list so the
        # gateway can validate what engines send it.
        #
        # The consumer decodes via iagent_pure.slot_acceptance.decode_declarations. Do NOT
        # `list()` this on the read side: that yields one entry per CHARACTER, which is the
        # same container-traded-for-elements defect that produced
        # "422 unknown fiscal period(s): F, Y, 2, 6, -, Q, 4".
        "slots": json.dumps([dict(s) for s in (manifest.slots or [])]),
        # THE ELIGIBILITY GATES' ONLY SOURCE, and for months this bag did not name them.
        #
        # `dynamic_supervisor._filter_verbs_by_arity` and `_filter_verbs_by_argument_fit`
        # read these off the compat walk. The walk RETURNs them, `CompatibleVerb` declares
        # them, its constructor passes them — the whole read half was wired. Nothing wrote
        # them. Every verb came back null, both gates read null as "never exclude", and the
        # arity gate has been structurally inert on every cluster since it shipped.
        #
        # IT HAD A TELL AND NOBODY WAS LISTENING: Neo4j emits
        # `the missing property name is: arity` on every single compat walk. Measured on
        # sandbox 2026-08-31, 0 of 10 verbs on idp#Portfolio carried either property.
        #
        # AND ITS UNIT TESTS WERE GREEN THROUGHOUT. tests/test_arity_gate.py builds its
        # verb dicts by hand (`_v(iri, arity="single")`), so it proves the FILTER's logic
        # and says nothing about whether a real verb can ever carry a non-null arity. The
        # claim was "single-asset verbs are excluded from set queries"; the assertion was
        # on the neighbouring claim that the function excludes what it is handed.
        #
        # required_args is a list of primitives — a legal Neo4j property. arity follows the
        # `timeout_s` idiom below and is written ONLY when declared, so an undeclared verb
        # holds no property at all rather than an empty string that reads as a value.
        "required_args": [str(a) for a in (manifest.required_args or [])],
        # An array of strings, a legal Neo4j property, and ALWAYS written -- `[]` when undeclared,
        # the `domains` idiom rather than the `timeout_s` one -- so a provider that withdraws a
        # declaration clears it on re-registration instead of leaving the old claim on the edge.
        "id_namespaces": [str(p) for p in (manifest.id_namespaces or [])],
        # ALWAYS written, so withdrawing the setting clears it at re-registration.
        "offered": bool(manifest.offered),
        **({"arity": str(manifest.arity)} if manifest.arity else {}),
        # timeout_s is optional — only set when the engine declared it.
        **(
            {"timeout_s": float(manifest.timeout_s)}
            if manifest.timeout_s is not None
            else {}
        ),
    }


def _run_saga(
    *,
    manifest: RegistrationManifest,
    tool_urn: str,
    provider: str,
    rel_props: dict,
) -> "v2_saga.SagaOutcome":
    """Invoke the v0.2 saga with the shared driver + weaviate client."""
    driver = _get_neo4j_driver()
    weaviate_client = _get_weaviate_client()
    return v2_saga.run_registration_saga(
        driver=driver,
        weaviate_client=weaviate_client,
        verb_iri=manifest.verb_iri,
        input_uri=manifest.input_uri,
        output_uri=manifest.output_uri,
        tool_urn=tool_urn,
        rel_props=rel_props,
        description=manifest.description or "",
        endpoint_url=manifest.endpoint_url,
        owner_persona=manifest.owner_persona or "",
        domains=list(manifest.domains or []),
        cost_class=manifest.cost_class,
        requires_human_approval=bool(manifest.requires_human_approval),
        synonyms=list(manifest.verb_synonyms or []),
        anti_synonyms=list(manifest.verb_anti_synonyms or []),
        # The species and its payload reach the ROW, not just the DataHub aspect.
        # They were already assembled for the audit record; a reader of the graph
        # could not see them, so `menu_for()` could not scope, `_satisfies()`
        # could not evaluate fit, and ADR-0042 Ruling 9 would have been silently
        # vacuous -- always-False `recomputes` reads as "no live views exist".
        tool_kind=manifest.tool_kind,
        frontend_id=manifest.frontend_id or "",
        archetype=manifest.archetype or "",
        # PRESENTATION ONLY: the manifest's `version` is the frontend bundle version for this
        # species. For an Engine it is the engine's own version and must not key anything.
        frontend_version=(manifest.version or "") if manifest.tool_kind == "Presentation" else "",
        expected_fields=list(manifest.expected_fields or []),
        recomputes=manifest.recomputes,
    )


# Deliberately DB-FREE: this is the LIVENESS probe. Wiring a slow dependency to liveness
# converts a Neo4j outage into a CrashLoopBackOff, which is worse than the outage it would
# be reporting. The bolt dependency belongs on readiness (`/health`) and only there.
#
# THE COMMENT GOES ABOVE THE DECORATOR, not between it and the def: a decorator binds to the
# NEXT definition, and anything inserted into that gap silently re-points the route. This
# repo has already paid for that once, with a 422 that accused the caller.
@app.get("/v1/healthz")
def healthz() -> dict:
    return {"status": "ok", "version": REGISTRAR_VERSION, "telemetry_misses": emit_misses()}


# ---------------------------------------------------------------------------
# v0.2.1 — Restate VirtualObject mount (architect's A1, 2026-06-12).
#
# The VirtualObject wraps the same saga `/v1/register` calls inline. The
# in-process path stays as the active write path for single-replica
# deployments (no race window); the VirtualObject is the durability +
# serialization wire for future multi-replica deployments and crash
# recovery. Per ADR-0006 §Addendum and v2_restate.py's docstring, the
# safety class is unchanged — the conjunctive-read invariant covers
# both paths.
#
# The mount is import-protected so the gateway still boots if
# restate-sdk isn't installed (CI, isolated test clusters), in which
# case only the in-process path is available.
# ---------------------------------------------------------------------------
try:
    try:
        from agent_fleet.mesh_registrar import v2_restate
    except ImportError:
        import v2_restate  # type: ignore[no-redef]
    import restate

    app.mount(
        "/restate",
        restate.app(services=[v2_restate.registration_saga_object]),
    )
    logger.info(
        "Mounted Restate VirtualObject %r at /restate (handler %r, key shape "
        "verb_iri::tool_urn)",
        v2_restate.SAGA_OBJECT_NAME, v2_restate.SAGA_HANDLER_NAME,
    )
except Exception as exc:  # noqa: BLE001
    logger.warning(
        "Restate mount skipped: %s. The in-process saga path "
        "(/v1/register) remains the active write path. Install "
        "restate-sdk and set RESTATE_INGRESS_URL to enable the "
        "VirtualObject.",
        failure(exc),
    )
