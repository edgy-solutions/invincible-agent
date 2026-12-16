"""Prime a deployable cluster (sandbox or work) from zero.

Purpose: bring a fresh deployment from "k8s manifests applied" to "engines
can register and the matrix can pass." This is the DEPLOYABILITY artifact
the architect named in the Session-1/Session-2 close — what the cluster
state minus the running-cluster's historical drift looks like.

What it does (idempotent across all steps):

  1. Neo4j constraints + indexes for the instance label set
     (Procedure, ManufacturingStep, Part, Hazard).
  2. Apache Jena (Fuseki) dataset provisioning.
  3. UPLOAD the canonical TTLs to MinIO so the dagster sensor +
     ingest_ontology_job + sync_jena_ontologies_to_neo4j (Session-2's
     Option-3 fix, doc-tools 5c185fb) can do the full
     Jena+Weaviate+Neo4j ingest.

What changed (Session 2, 2026-06-13):

  - Added the 4 missing extension TTLs (mro/maintenance/mesh_system/idp)
    plus the new mil_extension (B0). Before: only 5 raw ontologies
    loaded directly to Jena, bypassing the canonical pipeline. Result:
    the resolver's MAINTENANCE vocabulary was mostly missing and the
    fresh-cluster matrix would degrade silently.
  - **Explicit domain mapping replaces path-derived defaults.** Before:
    `mro/MIL_Unified.ttl` got tagged with domain "mro" (path-derived) but
    the resolver queries with domain="MAINTENANCE"; everything landed
    invisible. The Session-1 audit named this exact bug.
  - **Pinned URLs.** Before: master-tracking URLs (`/master/`). Now:
    pinned to specific SHAs where available; upstream-master only for
    repos we own (edgy-solutions/*).
  - **Guarded --wipe.** Before: `--wipe` dropped Neo4j + Weaviate
    with no safety. Now: requires both `--wipe` AND `--i-mean-it` AND
    a `--namespace` confirming the cluster (so a typo doesn't nuke prod).
  - **MinIO upload + canonical pipeline path.** The TTLs no longer go
    direct to Jena via PUT (which left Neo4j uncovered). They go to
    MinIO, where the Session-2 canonical pipeline picks them up and
    propagates to Jena+Weaviate+Neo4j in one observable seam per file.

Usage:

    # Initial prime (idempotent — safe to re-run):
    python prime_databases.py

    # Wipe before priming (guarded; requires three flags):
    python prime_databases.py --wipe --i-mean-it --namespace=sandbox

    # Just upload TTLs to MinIO (skip Neo4j constraints + Jena provisioning):
    python prime_databases.py --upload-only

Architecture note: this script does the SETUP that survives across
deploys. The runtime registration of engine verbs (via
register_engine_to_mesh → gateway saga) happens at engine startup
and reproduces from source on every restart. The boundary between
the two: this script primes the SUBSTRATE the engines need to
register against; the engines own everything downstream of that.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
import urllib3

# Resolved at import time so subsequent path-based manifest entries
# resolve regardless of CWD. The script lives at setup/prime_databases.py;
# vendored TTLs live at setup/ontologies/. So SCRIPT_DIR points at
# .../invincible-agent/setup/ and `SCRIPT_DIR / entry["path"]` resolves
# to the right file whether the script is invoked from the repo root
# (local dev), from /app (Helm Job in dagster-server image), or from
# anywhere else.
SCRIPT_DIR = Path(__file__).resolve().parent
from neo4j import GraphDatabase

try:
    import weaviate
except ImportError:
    weaviate = None

try:
    import boto3
except ImportError:
    boto3 = None


def _minio_compat_config():
    """Return a botocore Config that keeps boto3 1.36+ MinIO-compatible.

    boto3 1.36 switched the default request-checksum algorithm from
    Content-Md5 (sent as a header) to x-amz-checksum-crc32 (sent as a
    trailer). MinIO's DeleteObjects still requires Content-Md5 and
    rejects the new shape with:

        MissingContentMD5 — Missing required header for this request: Content-Md5.

    Setting request_checksum_calculation="when_required" restores the
    pre-1.36 behavior: boto3 sends Content-Md5 on the requests that
    historically needed it (DeleteObjects, PutBucketLifecycle, etc.).

    Apply to every boto3 S3 client pointed at MinIO. Cheap and safe
    against real AWS too — AWS accepts both shapes.
    """
    if boto3 is None:
        return None
    from botocore.config import Config
    return Config(request_checksum_calculation="when_required")


proxy_int = None

# The Dagster code location that owns `ingest_ontology_job`. One name, read by the launcher
# (`repositoryLocationName`) and by `_read_loader_identity`, so the two cannot drift apart.
DAGSTER_INGEST_LOCATION = "doc-tools"

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# ============================================================================
# Canonical TTL manifest — what a deployable cluster needs to have available
# in MinIO for the dagster pipeline to ingest.
#
# Domain mapping is EXPLICIT (Session-1 audit lesson): the resolver queries
# with semantic domain names (MAINTENANCE, MESH, IDP, MIL) and a TTL's
# semantic domain may differ from its source path. Always pass
# extra_metadata={"domain": "<SEMANTIC>"} when triggering the ingest.
#
# URLs pinned where possible. For repos we own (edgy-solutions/*), main is
# tracked so the Session-2 work + mil_extension.ttl propagate immediately;
# for upstream repos, pin to the commit that was current as of
# 2026-06-13 so a fresh-bootstrap rehearsal reproduces the substrate
# exactly. To bump a pin, follow the source-substrate reconciliation
# discipline (re-ingest + matrix-verify) — never patch the substrate
# directly.
# ============================================================================

#: The doc-tools row of the chart's `dagster.runTagConcurrencyLimits` (prime's ingests run in
#: that code location). N ingests serialise into ceil(N/2) batches. Sealed equal to the row by
#: tests/test_prime_timeout_bounds_agree.py.
_INGEST_CONCURRENCY = 2
#: Measured 2026-08-22: 10 runs completed within 1800s on this cluster.
_SECONDS_PER_SLOT = 360
#: Margin over the measured queue. Not decoration -- the measurement is a median-ish observation
#: on arm64 nodes whose per-slot time varies, and a bound sized to the observation exactly is a
#: bound that fails on the first slow run.
_QUEUE_MARGIN = 1.2


def derived_ingest_timeout(manifest=None) -> int:
    """Seconds to wait for the ingest queue, DERIVED FROM THE MANIFEST THIS RUN WILL EXECUTE.

    WHY THIS IS COMPUTED AND NOT CONFIGURED. The bound and the work were set independently, and
    on 2026-09-14 they disagreed: the docs-corpus merge added an eleventh manifest entry, taking
    the queue to 11 -> ceil(11/2) = 6 batches x 360s = 2160s... and the chart still said 3600s
    while `test_prime_timeout_bounds_agree` computed the real requirement and went red.

    THE FIRST FIX WAS TO RAISE THE NUMBER, AND THAT IS THE MOVE THE SEAL EXISTS TO PREVENT.
    Raising a bound to clear a red and raising it because the work grew are indistinguishable in
    a diff -- both are a bigger integer. The difference only survives if the value is WRITTEN BY
    THE ACT: adding an ontology moves the bound by construction, and there is no number anyone
    can forget to update.

    Same rule as the census reading `helm get values` rather than restating a pin, and as a
    decision table's `domain` coming from outside its rows.
    """
    import math
    rows = CANONICAL_TTL_MANIFEST if manifest is None else manifest
    batches = math.ceil(len(rows) / _INGEST_CONCURRENCY)
    return int(batches * _SECONDS_PER_SLOT * _QUEUE_MARGIN)


def graph_only(entry: dict) -> bool:
    """True when doc-tools must load this entry into Jena only (no vector or Neo4j writes)."""
    return entry.get("vectorize", True) is False


CANONICAL_TTL_MANIFEST = [
    # ----- LAYER 1: MAINTENANCE (the operating domain the routing matrix exercises) -----
    {
        "domain": "MAINTENANCE",
        "name": "IOF_Core",
        "s3_key": "maintenance/IOF_Core.rdf",
        "url": "https://raw.githubusercontent.com/iofoundry/ontology/master/core/Core.rdf",
        # IOF upstream; pin to a SHA once we have a known-good ref.
        # Graph only. The same upstream file is loaded as IOF_Core_sustainment,
        # which owns the vector and Neo4j rows. This entry stays in the
        # MAINTENANCE Jena graph, which Engine O's MAINTENANCE class queries read.
        "vectorize": False,
    },
    {
        "domain": "MAINTENANCE",
        "name": "IOF_MRO",
        "s3_key": "maintenance/IOF_MRO.rdf",
        "url": "https://raw.githubusercontent.com/iofoundry/ontology/master/maintenance/Maintenance.rdf",
    },
    {
        "domain": "MAINTENANCE",
        "name": "DINEN62264",
        "s3_key": "maintenance/DINEN62264.owl",
        "url": "https://raw.githubusercontent.com/hsu-aut/IndustrialStandard-ODP-DINEN62264-2/v1.4.2/DINEN62264.owl",
    },
    {
        "domain": "MAINTENANCE",
        "name": "mro_extension",
        "s3_key": "maintenance/mro_extension.ttl",
        # Locally vendored 2026-06-17 — was https://raw.githubusercontent.com/edgy-solutions/doc-tools/main/setup/mro_extension.ttl
        # before TTL ownership moved from doc-tools to invincible-agent
        # (see commit 8768728 in doc-tools and below in invincible-agent).
        "path": "ontologies/mro_extension.ttl",
    },
    {
        "domain": "MAINTENANCE",
        "name": "maintenance_extension",
        "s3_key": "maintenance/maintenance_extension.ttl",
        "path": "ontologies/maintenance_extension.ttl",
    },

    # ----- LAYER 1b: MIL (B0 docs-phase TBox; Session-2 acceptance-test carrier) -----
    # 2026-06-16: domain CORRECTED from 'MIL' to 'MAINTENANCE'. The resolver
    # queries with semantic domain names; 'MIL' was a path-NAME derivation
    # (the s3 path's first segment is `mil/`) but mil_extension.ttl's
    # SEMANTIC domain is maintenance (mil:* classes are S1000D/40051 work-
    # package kinds: ProcedureDataModule, FaultIsolationDataModule, etc.).
    # The mismatch produced confidently-wrong routing for the B4-V1 fault-
    # isolation question (resolved to mro:WorkInstruction at 0.95 because
    # mil:* was invisible to the MAINTENANCE-domain resolver query). See
    # STATE_GATEWAY_V02.md "2026-06-16 explicit-per-file domain fix" for
    # the full trace; the standing guard
    # `test_no_path_derived_domains` keeps this from regressing silently.
    {
        "domain": "MAINTENANCE",
        "name": "mil_extension",
        "s3_key": "mil/mil_extension.ttl",
        "path": "ontologies/mil_extension.ttl",
    },

    # ----- LAYER 2: SUSTAINMENT -----
    {
        "domain": "SUSTAINMENT",
        "name": "IOF_Core_sustainment",
        "s3_key": "sustainment/IOF_Core.rdf",
        "url": "https://raw.githubusercontent.com/iofoundry/ontology/master/core/Core.rdf",
    },
    {
        "domain": "SUSTAINMENT",
        "name": "S3000L",
        "s3_key": "sustainment/S3000L.ttl",
        "url": "https://www.semanticstep.org/sites/default/files/2018-01/s3kl_0.ttl",
    },
    # PCN/PDN subject vocabulary. The class IRIs (pcn:ProductDiscontinuationNotice /
    # pcn:ProcessChangeNotification / pcn:Component) are EXACTLY the instance types
    # doc-tools' SustainmentPlugin writes, so declaring them here lights up /classes +
    # the SPO-interview operable-subjects menu over the parts doc-tools already extracts.
    # Classes + RDF data-properties ONLY — actionable disposition VERBS wake per-endpoint.
    {
        "domain": "SUSTAINMENT",
        "name": "pcn_extension",
        "s3_key": "sustainment/pcn_extension.ttl",
        "path": "ontologies/pcn_extension.ttl",
    },
    # PCN/PDN disposition rules — POLICY AS DATA (the condition->disposition decision table the
    # proposer consumes). Ingested here so it is versioned, reproducible, owner-ratifiable, and
    # covered by the drift-check like every other standards artifact. SEED = the agent's reading of
    # domain convention; every rule's prov:wasDerivedFrom is empty pending domain-owner ratification.
    {
        "domain": "SUSTAINMENT",
        "name": "pcn_disposition_rules",
        "s3_key": "sustainment/pcn_disposition_rules.ttl",
        "path": "ontologies/pcn_disposition_rules.ttl",
    },

    # M3.1 — canonical PRODUCT STRUCTURE (ADR-0035 data plane). S3000L-derived where the
    # standard covers the need (Breakdown/BreakdownElement for structure, ApplicabilityStatement
    # for effectivity — the standard's OWN names, found by reading it rather than inventing
    # Assembly/Component/Effectivity and silently forfeiting three citations). The approved-source
    # bridge is HOUSE CONVENTION, labelled as such and NOT carrying a derivedFrom, because S3000L
    # models manufacturer part numbers as identifier variants and that shape cannot express the
    # many-to-many, provenance-bearing, lifecycle-carrying relationship the disposition process
    # manipulates. Every citation is verified present in the live S3000L graph — a cited-but-
    # invented IRI is worse than an empty slot, because it looks like compliance and cannot be
    # traced. See docs/adr/ADR-0035 and setup/queries/product_structure_acceptance.sparql.
    {
        "domain": "SUSTAINMENT",
        "name": "product_structure_extension",
        "s3_key": "sustainment/product_structure_extension.ttl",
        "path": "ontologies/product_structure_extension.ttl",
    },
    # M3.1 — QUALIFICATION STATUS vocabulary (ADR-0035 §6). A SEED MENU, not an enum: statuses are
    # policy vocabulary, so the writer validates against THIS FILE and an unrecognized status is a
    # loud ingest-time refusal. A state nobody uses sits inert; a state that turns out to be needed
    # arrives as one more entry through this same path — which is why a wrong seed costs nothing
    # and why `qualifying` ships flagged in-file as the split most likely to be wrong.
    {
        "domain": "SUSTAINMENT",
        "name": "qualification_status_vocabulary",
        "s3_key": "sustainment/qualification_status_vocabulary.ttl",
        "path": "ontologies/qualification_status_vocabulary.ttl",
    },
    # ADR-0051 §1 — the MIL-STD-882 half of safety assessment, laid over S3000L's reliability
    # half. The ADR-0007 survey is recorded IN the file's header (found AND not-found, by IRI),
    # and its headline result is a citation rather than a mint: a hazard's CAUSE is
    # s3kl:FailureMode, so `safety:Cause` does not exist. Surveyed from SOURCE, because
    # engine-o's /classes requires rdfs:label and S3000L declares none on any of its 761
    # classes — see docs/plans/s3000l-is-primed-and-invisible.md.
    {
        "domain": "SUSTAINMENT",
        "name": "safety_extension",
        "s3_key": "sustainment/safety_extension.ttl",
        "path": "ontologies/safety_extension.ttl",
    },
    # ADR-0051 §2 — the severity x probability matrix and the risk-level -> acceptance-authority
    # ladder, as POLICY AS DATA on pcn_disposition_rules.ttl's exact precedent. SEED = the
    # agent's reading of MIL-STD-882 convention; every row's prov:wasDerivedFrom is empty
    # pending domain-owner ratification, and the I/E cell ships flagged in-file as the row most
    # likely to be wrong. In code the second customer is a fork of the drafting engine; as data
    # the second customer is an overlay file and a re-prime.
    {
        "domain": "SUSTAINMENT",
        "name": "safety_risk_matrix",
        "s3_key": "sustainment/safety_risk_matrix.ttl",
        "path": "ontologies/safety_risk_matrix.ttl",
    },

    # ----- LAYER 3: DATA_ENGINEERING (idp catalog / lineage) -----
    # The semantic domain is DATA_ENGINEERING, not IDP.
    # The resolver queries with semantic domain names (the architect's
    # Step-1 explicit_domain lesson, validated by a fresh-bootstrap
    # rehearsal that surfaced this exact bug shape — "domain matches
    # path, not what the resolver actually queries with" gives
    # silent UNKNOWN cascades). idp:* classes are the canonical
    # catalog/lineage vocabulary for data-engineering questions.
    #
    # PROV-O was REMOVED 2026-07-01 per
    # [[ontology-class-pool-prov-contamination]]. PROV-O is used as a
    # design-reference vocabulary throughout the system (our
    # AnswerArtifact writer produces produced_by / produced_for /
    # derived_from_artifact_id / valid_as_of shapes that mirror
    # prov:wasAttributedTo / prov:wasInformedBy / prov:wasDerivedFrom /
    # prov:generatedAtTime — same semantics, our own namespace so we
    # can extend without touching W3C), but its CLASSES are corpus-
    # noise when they enter the routable OntologyClass pool. Their
    # W3C-quality definitions vector-outcompete domain classes with
    # weaker definitions (a user asking "who authorized this?" would
    # route to prov:Bundle before AuthorizationDecision). The
    # meta-ontology filter in doc_tools/assets/ontology_assets.py
    # (_META_ONTOLOGY_IRI_PREFIXES) already drops every one of PROV-O's
    # URIs; ingesting the TTL just to filter it out was wasted work
    # AND caused sync_jena_ontologies_to_neo4j to fail with the
    # confusing "zero classes extracted" exception (SPARQL DID find
    # them; filter dropped them all; the zero-check couldn't tell
    # the difference). Removing at the seed source is the durable
    # fix; doc-tools' cc79098 handles accidental future meta-ontology
    # uploads gracefully.
    {
        "domain": "DATA_ENGINEERING",
        "name": "idp_extension",
        "s3_key": "idp/idp_extension.ttl",
        "path": "ontologies/idp_extension.ttl",
    },

    # ----- LAYER 3b: PORTFOLIO_PLANNING (Engine P's subject nouns) -----
    # The INPUT end of Contract D for all twelve planning verbs. The output end
    # (the mesh:Plan* response types) rides in mesh_system.ttl, which is exactly why
    # the output half landed and the input half did not: only one of the two was ever
    # authored. Measured 2026-08-22 — twelve registrations, twelve 422s naming these
    # five URIs, while the engine served /health normally throughout.
    #
    # DOMAIN IS PORTFOLIO_PLANNING, matching what Engine P registers its verbs under
    # (agent_fleet/planning_agent/main.py). The resolver queries by semantic domain
    # name, and a class whose domain does not match what the resolver asks for gives a
    # silent UNKNOWN cascade — the same shape the DATA_ENGINEERING note above records
    # from a fresh-bootstrap rehearsal.
    {
        "domain": "PORTFOLIO_PLANNING",
        "name": "portfolio_planning_extension",
        "s3_key": "planning/portfolio_planning_extension.ttl",
        "path": "ontologies/portfolio_planning_extension.ttl",
    },

    # ----- LAYER 3c: PROGRAM_FINANCE (Engine F's subject nouns AND its outputs) -----
    # BOTH ENDS OF CONTRACT D IN ONE FILE, deliberately. The planning entry above authored
    # only the INPUT end — the mesh:Plan* output types ride in mesh_system.ttl — and that
    # split is exactly why the input half went missing unnoticed: twelve registrations, twelve
    # 422s, engine healthy throughout. finance_extension.ttl carries its eight fin: subject
    # nouns and its six fin: response shapes together, so there is one file to seed and one
    # file to verify.
    #
    # DOMAIN IS PROGRAM_FINANCE, matching what Engine F registers its verbs under
    # (agent_fleet/finance_agent/main.py). Same warning as the planning entry: the resolver
    # queries by semantic domain name, and a class whose domain does not match what the
    # resolver asks for gives a silent UNKNOWN cascade.
    {
        "domain": "PROGRAM_FINANCE",
        "name": "finance_extension",
        "s3_key": "finance/finance_extension.ttl",
        "path": "ontologies/finance_extension.ttl",
    },

    # ----- LAYER 3d: PRODUCTION_COST (engine-cost's subject nouns AND its outputs) -----
    # Both ends of Contract D in one file, same reasoning as the finance entry above.
    #
    # DOMAIN IS PRODUCTION_COST and it is a NEW domain, not a reuse of PROGRAM_FINANCE.
    # The two are different questions about the same effort — finance measures the
    # authorization as earned value, this measures the manufacturing run as recurring unit
    # cost — and they carry different entitlements. Filing these classes under
    # PROGRAM_FINANCE would put them in that domain's vocabulary graph, sweep them with it
    # on every prime, and grant them to anyone holding the finance cell.
    #
    # THE DROP SET IS DERIVED FROM THIS FIELD. clear_ontology_graphs() computes
    # {f"http://internal/{e['domain']}"} over this manifest, so a new domain becomes an
    # eighth graph picked up automatically — no change to the clearer is needed, and none
    # should be made.
    #
    # Same warning as the two entries above: the resolver queries by semantic domain name,
    # and a class whose domain does not match what the resolver asks for gives a silent
    # UNKNOWN cascade. engine-cost registers its verbs under PRODUCTION_COST
    # (agent_fleet/cost_agent/main.py) and the two strings must not drift.
    {
        "domain": "PRODUCTION_COST",
        "name": "cost_extension",
        "s3_key": "cost/cost_extension.ttl",
        "path": "ontologies/cost_extension.ttl",
    },

    # ----- LAYER 4: MANUFACTURING (the manufacturing content-kind axis) -----
    # General mfg:WorkInstruction kind only — the routing-visible class the
    # ManufacturingPlugin's INSTANCE_OF stamping (ADR-0021) targets. Single
    # general kind by architect's ruling 2026-06-18: munitions / sensors /
    # electronics / mechanical-assemblies are *what is described* by a work
    # instruction, NOT separate kinds. Sub-kinds become warranted only when
    # a routing question demands disambiguating them (Wave-3 discipline) —
    # same content-hierarchy decision pattern the mil:* manuals follow.
    #
    # This entry closes Gap-1 durably (the substrate patch from the prior
    # overnight reverts on next canonical-pipeline run otherwise — see
    # STATE_GATEWAY_V02.md 2026-06-17 Step 1). The pre-canonical residue at
    # http://example.com/manufacturing# (MunitionsAssemblyStep et al., 7
    # classes) was the legacy direct-load shape; it is NOT what the new
    # canonical pipeline materializes. Residue stays orphaned (synced_from
    # is NULL on those rows so the substrate guard's filter already ignores
    # it) until a cleanup pass retires it.
    {
        "domain": "MANUFACTURING",
        "name": "mfg_extension",
        "s3_key": "manufacturing/mfg_extension.ttl",
        "path": "ontologies/mfg_extension.ttl",
    },

    # ----- LAYER 5: MESH (system ontology — request/response shapes) -----
    {
        "domain": "MESH",
        "name": "mesh_system",
        "s3_key": "mesh/mesh_system.ttl",
        "path": "ontologies/mesh_system.ttl",
    },

    # ----- LAYER 6: DOCS (the runbook corpus as DocPage instances, ADR-0037) -----
    # THE SIXTH DOMAIN, AND ITS OWN DOMAIN ON PURPOSE. The drop set is derived as
    # {f"http://internal/{e['domain']}"}, so a docs entry filed under an existing domain would
    # land in that domain's vocabulary graph and be swept with it. ADR-0037's resolved open
    # question rules this: internal/DOCS is manifest-class and IS prime-wiped, and that is what
    # makes it safe — the corpus is markdown-in-git, fully reproducible, and doc ingest appends
    # exactly as the TTLs do, so an exempted graph would accumulate duplicate triples per prime.
    # No change to clear_ontology_graphs() is needed: it derives its drop set from this list.
    #
    # THIS FILE DECLARES ZERO owl:Class AND THAT IS FINE — VERIFIED, NOT ASSUMED. It holds
    # DocPage INDIVIDUALS. doc-tools' sync_jena_ontologies_to_neo4j has an explicit third case
    # for a class-less ontology (its comment names pcn_disposition_rules.ttl): it probes the raw
    # graph, finds no class declaration, and skips the Neo4j write gracefully rather than raising
    # the "content drift" error. The Jena named-graph load — which is where the doc route reads —
    # still succeeds. Two manifest entries already rely on that path today
    # (pcn_disposition_rules.ttl, safety_risk_matrix.ttl), so this adds no new failure mode.
    #
    # GENERATED, NOT AUTHORED: scripts/generate_docs_corpus.py builds it from the frontmatter of
    # docs/runbooks/*.md, and tests/test_docs_corpus_drift.py fails if the committed file has
    # drifted from the pages. Editing this TTL by hand is a change that the next generate erases.
    # The engine's OUTPUT end of Contract D. Filed under DOCS beside the corpus rather than in a
    # domain of its own: they share `http://internal/DOCS`, both are manifest-class and fully
    # reproducible, and the domain then holds one class-bearing file and one class-less one —
    # the same shape SUSTAINMENT already has, which is the configuration the class-less path was
    # written against.
    {
        "domain": "DOCS",
        "name": "docs_extension",
        "s3_key": "docs/docs_extension.ttl",
        "path": "ontologies/docs_extension.ttl",
    },
    {
        "domain": "DOCS",
        "name": "docs_corpus",
        "s3_key": "docs/docs_corpus.ttl",
        "path": "ontologies/docs_corpus.ttl",
    },
    # TRAINING (2026-10-24, roll 207) — declares `training:Course`, the output of doc-tools'
    # `course` kind (ADR-0059). The class only; Slide/HAS_SLIDE/TEACHES wait for a kind that
    # outputs them.
    {
        "domain": "TRAINING",
        "name": "training_extension",
        "s3_key": "training/training_extension.ttl",
        "path": "ontologies/training_extension.ttl",
    },
]


# ============================================================================
# Helpers
# ============================================================================

def parse_env() -> None:
    """Load .env if present (without python-dotenv)."""
    if not os.path.exists(".env"):
        return
    with open(".env", "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip("'").strip('"')
            os.environ.setdefault(k, v)


def get_base_url(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _required_env(*names: str) -> str:
    """A credential, read from configuration with no default: the first of `names` that is set.

    An unset or blank credential refuses the step (non-zero exit) and names the variable(s); it
    never carries a value.
    """
    for name in names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    raise SystemExit(f"{' / '.join(names)} must be set: this credential has no default")


# ============================================================================
# Step 1: Neo4j constraints + indexes
# ============================================================================

def prime_neo4j() -> "list":
    """Prime the constraints and seed `safety_critical`; returns the seed's unmatched part numbers."""
    print("--- Priming Neo4j (constraints + indexes) ---")
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USERNAME", "neo4j")
    password = _required_env("NEO4J_PASSWORD")

    # Instance constraints — these are the labels the ingest pipeline writes
    # (per B0 §4: MERGE by DMC for documents, by id for parts/procedures).
    # OntologyClass + Resource uniqueness lives in init_neo4j_n10s (dagster),
    # NOT here — keep this script's responsibilities scoped to instance
    # graph constraints that survive across pipeline runs.
    commands = [
        "CREATE CONSTRAINT part_id_unique IF NOT EXISTS FOR (p:Part) REQUIRE p.id IS UNIQUE",
        "CREATE CONSTRAINT proc_id_unique IF NOT EXISTS FOR (p:Procedure) REQUIRE p.id IS UNIQUE",
        "CREATE CONSTRAINT step_id_unique IF NOT EXISTS FOR (s:ManufacturingStep) REQUIRE s.id IS UNIQUE",
        "CREATE CONSTRAINT figure_id_unique IF NOT EXISTS FOR (f:Figure) REQUIRE f.id IS UNIQUE",
        "CREATE CONSTRAINT dmc_uri_unique IF NOT EXISTS FOR (d:DataModule) REQUIRE d.dmc IS UNIQUE",
        "CREATE INDEX hazard_class_index IF NOT EXISTS FOR (h:Hazard) ON (h.class)",
        # OntologyClass.uri is created by init_neo4j_n10s for :Resource nodes;
        # we also enforce it on :OntologyClass directly because the
        # canonical pipeline MERGEs on uri.
        "CREATE CONSTRAINT ontology_class_uri_unique IF NOT EXISTS FOR (c:OntologyClass) REQUIRE c.uri IS UNIQUE",
    ]
    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
        with driver.session() as session:
            for cmd in commands:
                session.run(cmd)
                label = cmd.split("CONSTRAINT")[-1].split("IF NOT EXISTS")[0].strip().split()[0]
                print(f"  [OK] {label}")
            # safety_critical lives on the Component node and is set here by the bootstrap,
            # never hand-run. MATCH-only: a part with no node yet, or spelled differently,
            # matches 0 and is reported rather than created.
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import safety_critical_seed
            seeded = safety_critical_seed.seed(session)
            for pn, n in seeded["matched"].items():
                print(f"  [OK] safety_critical on {pn}: {n} node(s)" if n else
                      f"  [WARN] safety_critical on {pn}: matched 0 Component nodes")
            # A 0-match never fails setup (a fresh install has no Components yet) and is never
            # silent: the list goes to the :PrimeRun row, which version_census already reads.
            unmatched = list(seeded["unmatched"])
        driver.close()
        print("[SUCCESS] Neo4j primed.")
        return unmatched
    except Exception as e:
        print(f"  [ERROR] {e}")
        raise


# ============================================================================
# Step 2: Apache Jena dataset provisioning
# ============================================================================

def prime_jena() -> None:
    print("--- Priming Apache Jena (dataset auto-provisioning) ---")
    raw_host = os.environ.get("JENA_URL") or os.environ.get("JENA_SPARQL_ENDPOINT", "http://localhost:3030")
    host = get_base_url(raw_host)
    ds_name = os.environ.get("JENA_DS", "ds")
    user = os.environ.get("JENA_USERNAME", "admin")
    pw = _required_env("FUSEKI_PASSWORD", "JENA_PASSWORD")
    auth = (user, pw)

    print(f"Checking for dataset /{ds_name} at {host}...")
    try:
        check = requests.get(f"{host}/$/datasets/{ds_name}", auth=auth, proxies=proxy_int, verify=False)
        if check.status_code == 404:
            print(f"  [!] /{ds_name} not found; creating (TDB2 persistent)...")
            create_res = requests.post(
                f"{host}/$/datasets",
                data={"dbName": ds_name, "dbType": "tdb2"},
                auth=auth, proxies=proxy_int, verify=False,
            )
            if create_res.status_code in (200, 201):
                print(f"  [SUCCESS] /{ds_name} created.")
            else:
                raise Exception(f"create failed: {create_res.status_code} {create_res.text}")
        else:
            print(f"  [OK] /{ds_name} exists.")
    except Exception as e:
        print(f"  [ERROR] Jena unreachable or unauthorized: {e}")
        raise


# ============================================================================
# Step 3: Upload canonical TTLs to MinIO so the dagster pipeline can ingest
# ============================================================================

def record_prime_run(wiped: bool = False, safety_seed_unmatched: "list | None" = None,
                     domains_loaded: "list | None" = None,
                     domains_skipped: "list | None" = None) -> None:
    """Write this prime's own row: when it finished, what code ran it, what it seeded.

    Read by `scripts/version_census.py` to answer REGISTRATION RECENCY — an engine whose
    process predates the newest PrimeRun is running against an ontology it has not re-read.
    Before this existed the census could only report a sha and had to print `no-prime`, so its
    recency column was permanently unchecked and its exit code was permanently 3.

    NEVER FATAL. A prime that seeded correctly and failed to write its own receipt has still
    seeded correctly, and taking the hook down over the receipt would turn a bookkeeping fault
    into an outage. It prints loudly instead, because a silently absent record is exactly the
    condition that produced this function.
    """
    import datetime as _dt

    uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    user = os.getenv("NEO4J_USER") or os.getenv("NEO4J_USERNAME") or "neo4j"
    password = os.getenv("NEO4J_PASSWORD", "")
    sha = (os.getenv("IAGENT_GIT_SHA") or "").strip()
    # WHICH CODE (sha) AND WHICH DEPLOY (chart + revision) are different facts. Two primes can
    # run identical code from different releases with different values; the sha cannot tell
    # them apart, and the pair is what a later reader attributing a resolution shift wants.
    chart_version = (os.getenv("CHART_VERSION") or "").strip() or "unknown"
    helm_revision = (os.getenv("HELM_REVISION") or "").strip() or "unknown"
    now = _dt.datetime.now(_dt.timezone.utc)
    # `s3_key` is the identity the ingest consumes; `name` is for humans. Both are recorded
    # because a reader asking "what did this prime seed" wants the names, and a reader
    # diffing two primes wants the keys.
    ontologies = sorted({str(e.get("s3_key") or e.get("name") or e)
                         for e in CANONICAL_TTL_MANIFEST})

    cypher = """
    CREATE (p:PrimeRun {
        completed_at:       $completed_at,
        completed_at_epoch: $epoch,
        image_sha:          $sha,
        chart_version:      $chart_version,
        helm_revision:      $helm_revision,
        ontologies:         $ontologies,
        ontology_count:     $n,
        wiped:              $wiped,
        safety_seed_unmatched:       $unmatched,
        safety_seed_unmatched_count: $unmatched_n,
        domains_loaded:     $loaded,
        domains_skipped:    $skipped
    })
    RETURN p.completed_at AS at
    """
    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
        with driver.session() as session:
            session.run(
                cypher,
                completed_at=now.isoformat(),
                epoch=now.timestamp(),
                sha=sha or "unstamped",
                chart_version=chart_version,
                helm_revision=helm_revision,
                ontologies=ontologies,
                n=len(ontologies),
                wiped=wiped,
                # None (the seed did not run) stores nothing, so "unknown" is not read as "0".
                unmatched=safety_seed_unmatched,
                unmatched_n=(len(safety_seed_unmatched)
                             if safety_seed_unmatched is not None else None),
                loaded=sorted(domains_loaded or []),
                skipped=sorted(domains_skipped or []),
            ).consume()
        driver.close()
        print(f"  [PrimeRun] recorded {now.isoformat()} sha={sha[:12] or 'unstamped'} "
              f"chart={chart_version} rev={helm_revision} "
              f"ontologies={len(ontologies)} wiped={wiped}")
    except Exception as exc:  # noqa: BLE001
        print(f"  [PrimeRun] !! COULD NOT RECORD THIS PRIME: {exc}")
        print("  [PrimeRun] !! the substrate is primed; the census will report recency as "
              "UNCHECKED (exit 3) until a prime records successfully.")


def pages_not_named_by_the_corpus(gen, committed: str) -> "list[str]":
    """Pages whose content-addressed key appears in no committed DocPage row.

    THIS RUNS INSIDE THE PRIME CONTAINER, WHICH HAS NO GIT, and that is the whole reason it is
    not `gen.render()`.

    The prime used to re-render the corpus and compare. `render()` derives
    `mesh:source_committed_at` by shelling out to `git log`, correctly refusing to substitute an
    mtime or a wall clock — so in an image with no git it raised, and the 2026-09-18 03:51 roll
    died at hook weight 10 with every later hook (ontology-seed 15, engine-reregister 20) never
    CREATED. A build-time derivation was being invoked at run time.

    THE CHECK SPLITS BY WHERE ITS EVIDENCE LIVES:

      * CONTENT drift — page bytes versus the key the committed rows name — is decidable from the
        files alone. That is the hazard the prime names (a body uploaded to a key nothing points
        at, resolving to nothing the first time a reader asks), and it is decided HERE.
      * METADATA drift — the commit timestamps that order the corpus — needs git, and is decided
        in CI by `test_the_committed_corpus_matches_the_frontmatter`, which re-renders in full.

    Neither check is weaker for the split; the prime simply stopped asserting something it has no
    evidence for. A check that cannot run in its own environment is not a stricter check, it is
    an outage.
    """
    return [p.name for p in gen.pages() if gen.page_locator(p)[1] not in committed]


def upload_doc_pages() -> None:
    """Push each runbook's MARKDOWN to the corpus bucket at the key its DocPage row points at.

    THE ROW IS A POINTER, SO THE THING IT POINTS AT HAS TO BE THERE. `docs_corpus.ttl` gives every
    page a `mesh:source` key and a `mesh:body_sha`; the route resolves the page, reads the body
    from that key, and refuses if the sha does not match. None of that works if the bytes are only
    in a git checkout — the answer path runs inside the cluster, and a body read from a file baked
    into some service's image would be a second copy with no seal over it.

    CONTENT-ADDRESSED, WHICH IS WHY THIS IS SAFE TO RE-RUN AND SAFE TO LEAVE BEHIND. The key
    contains the sha of the bytes, so re-uploading identical content is a no-op onto the same key
    and changed content lands at a NEW key that a regenerated row points at. A stale object is not
    merely detectable, it is unreachable: nothing references it.

    ITS OWN BUCKET, NOT THE ONTOLOGY ONE. See the assertion below: relying on the ontology
    sensor to decline a markdown body made the interlock a side effect of someone else's guard.

    IT REFUSES ON DRIFT RATHER THAN UPLOADING PAST IT. If the committed TTL disagrees with the
    files on disk, uploading would put the bytes at keys no row names — every page would resolve to
    nothing, at answer time, in front of a reader. That is the failure this check exists to make
    loud, and it is exactly the state a prime run from a tree where someone edited a runbook and
    did not regenerate would be in.
    """
    print("--- Uploading doc pages to MinIO ---")
    if boto3 is None:
        raise RuntimeError("boto3 not installed; pip install boto3")

    # Imported BY PATH: `scripts/` is not a package, and the generator is the ONE place a key or a
    # sha is computed. A second implementation here would hash the same bytes a slightly different
    # way and upload to a key nothing points at.
    import importlib.util
    gen_path = SCRIPT_DIR.parent / "scripts" / "generate_docs_corpus.py"
    spec = importlib.util.spec_from_file_location("generate_docs_corpus", gen_path)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)

    committed = gen.OUT.read_text(encoding="utf-8") if gen.OUT.is_file() else ""
    drifted = pages_not_named_by_the_corpus(gen, committed)
    if drifted:
        raise RuntimeError(
            "REFUSED: docs_corpus.ttl has drifted from docs/runbooks/*.md — no committed DocPage "
            f"row names the key these pages hash to: {drifted}. Uploading now would put page "
            "bodies at keys no DocPage row names, and every doc answer would resolve to nothing "
            "at answer time. Run `python scripts/generate_docs_corpus.py` and commit.")

    endpoint = os.environ.get("S3_ENDPOINT_URL") or os.environ.get("MINIO_URL", "http://localhost:9000")
    access_key = _required_env("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY")
    secret_key = _required_env("AWS_SECRET_ACCESS_KEY", "MINIO_SECRET_KEY")

    # A SEPARATE BUCKET, AND THE ASSERTION BELOW IS THE POINT OF IT. RULED 2026-09-13.
    #
    # The first version put pages in the ontology bucket and relied on the ontology sensor
    # DECLINING them: that sensor launches an ingest for new objects and refuses one whose domain
    # is undeclared, so a markdown body never reached a TTL parser. That worked, and it was the
    # wrong construction — **a refusal is not a router.** The interlock was a side effect of
    # someone else's guard, held in place only by that guard having no default. The day it gains
    # one, a runbook becomes a parse error inside the prime, and the failure surfaces as an
    # ontology error about a file that is not an ontology.
    #
    # AND THE HAZARD WAS LIVE RATHER THAN THEORETICAL — verified at source 2026-09-13 in
    # `doc_tools/definitions.py:70`. `ontology_sensor` is an `S3SensorComponent` over
    # `ONTOLOGY_BUCKET` with **`prefix=""` and `filter_patterns=[]`**: it watches the WHOLE bucket
    # with no filtering, so every page body would have been picked up and handed to
    # `ingest_ontology_to_jena`. Only the undeclared-domain refusal stood between a runbook and a
    # TTL parser. (Source proves DEFINED and its configured bucket; whether it is RUNNING is a
    # runtime question — AGENTS.md's seventh instance records that a grep for `@sensor` once
    # concluded this very sensor did not exist, because it is factory-constructed rather than
    # decorated. Neither answer changes this decision: the separation is correct either way.)
    #
    # So the pages go somewhere the sensor does not watch, and the separation is ASSERTED rather
    # than assumed — a deployment that points both names at one bucket rebuilds the original
    # coupling silently, which is exactly the misconfiguration this refuses to boot past.
    bucket = os.environ.get("DOCS_BUCKET", "doc-pages")
    ontology_bucket = os.environ.get("ONTOLOGY_BUCKET", "ontologies")
    if bucket == ontology_bucket:
        raise RuntimeError(
            f"REFUSED: DOCS_BUCKET and ONTOLOGY_BUCKET are both {bucket!r}. Page bodies would land "
            f"in the bucket the ontology sensor watches, and a markdown file would be handed to a "
            f"TTL parser the moment that sensor's domain check gains a default. Point DOCS_BUCKET "
            f"at a bucket of its own.")

    s3 = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=_minio_compat_config(),
    )
    try:
        s3.head_bucket(Bucket=bucket)
    except Exception:
        print(f"  [!] Bucket {bucket} not found; creating...")
        s3.create_bucket(Bucket=bucket)

    n = 0
    for page in gen.pages():
        body_sha, key = gen.page_locator(page)
        s3.put_object(
            # THE SAME BYTES THE SHA WAS TAKEN OVER. `page.read_bytes()` here would store a
            # CRLF body under an LF-derived key on a Windows run — the object and its own
            # declared `body-sha256` disagreeing, which no consumer could detect.
            Bucket=bucket, Key=key, Body=gen.page_bytes(page),
            ContentType="text/markdown; charset=utf-8",
            Metadata={"body-sha256": body_sha, "source-path": f"docs/runbooks/{page.name}"},
        )
        print(f"  {page.name} -> s3://{bucket}/{key}")
        n += 1
    print(f"  [OK] {n} doc page(s) uploaded")


def upload_canonical_ttls() -> None:
    """Push every TTL in CANONICAL_TTL_MANIFEST to MinIO.

    The dagster `ingest_ontology_job` (which now selects both
    `ingest_ontology_to_jena` and `sync_jena_ontologies_to_neo4j` per
    doc-tools 5c185fb) consumes from this bucket. Triggering the job
    is a separate step (see `trigger_ingest_jobs` below) — uploading
    is idempotent and safe to re-run.

    THE UNATTENDED PATH HAS EXACTLY ONE DOMAIN SOURCE, AND IT IS THE
    METADATA THIS FUNCTION WRITES. doc-tools' `ontology_sensor` (an
    `S3SensorComponent` over this bucket, RUNNING in sandbox) picks up
    new objects on its own and launches the job with both ops — so no
    `--trigger-ingest` is needed. But the sensor builds run config
    containing ONLY `file_url` (dag-tools `sensor_component.py`), so
    `S3FileConfig.extra_metadata` is empty and
    `ontology_assets`' domain resolution falls through to priority 2:
    the object's `x-amz-meta-domain`. Set here; set nowhere else on
    that path.

    Consequence for anyone uploading BY HAND: `mc pipe` writes no user
    metadata, so a hand-piped TTL reaches a running sensor with no
    declared domain and the asset REFUSES ("Domain not declared for
    ontology ..."). That refusal is the design working — the path's
    first segment is deliberately NOT used to infer a domain, per the
    domain-fix era — but it only reads as correct if you knew the
    interlock. Use this function, or `mc cp --attr "domain=<DOMAIN>"`.

    `--trigger-ingest` is immune to the trap for a specific reason
    worth knowing rather than cargo-culting: it passes the domain
    explicitly in the GraphQL run config (priority 1), so it does not
    depend on the object metadata at all. That makes it the right
    fallback when a hand-uploaded object is already in the bucket
    without metadata, or when the sensor's cursor is misbehaving.
    """
    print("--- Uploading canonical TTLs to MinIO ---")
    if boto3 is None:
        raise RuntimeError("boto3 not installed; pip install boto3")

    endpoint = os.environ.get("S3_ENDPOINT_URL") or os.environ.get("MINIO_URL", "http://localhost:9000")
    access_key = _required_env("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY")
    secret_key = _required_env("AWS_SECRET_ACCESS_KEY", "MINIO_SECRET_KEY")
    bucket = os.environ.get("ONTOLOGY_BUCKET", "ontologies")

    s3 = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=_minio_compat_config(),
    )

    # Ensure the bucket exists.
    try:
        s3.head_bucket(Bucket=bucket)
    except Exception:
        print(f"  [!] Bucket {bucket} not found; creating...")
        s3.create_bucket(Bucket=bucket)

    for entry in CANONICAL_TTL_MANIFEST:
        name = entry["name"]
        domain = entry["domain"]
        s3_key = entry["s3_key"]
        # Two source shapes:
        #   path: <relative path under setup/> — locally vendored. Read
        #     from filesystem; resolved relative to SCRIPT_DIR so CWD
        #     doesn't matter. Used for the TTLs invincible-agent owns
        #     (custom extensions; vendored 2026-06-17 from doc-tools).
        #   url: <upstream URL> — fetch over network. Used for ontologies
        #     we don't own (IOF Core, IOF MRO, DINEN62264, S3000L, PROV-O).
        local_path = entry.get("path")
        url = entry.get("url")
        if local_path:
            full_path = SCRIPT_DIR / local_path
            source_label = f"path:{local_path}"
            print(f"  {name} (domain={domain}) ← {source_label}")
            try:
                data = full_path.read_bytes()
            except Exception as e:
                print(f"    [ERROR] read failed for {full_path}: {e}")
                raise
            source_metadata = f"local:{local_path}"
        elif url:
            source_label = url
            print(f"  {name} (domain={domain}) ← {source_label}")
            try:
                resp = requests.get(url, verify=False, timeout=30)
                resp.raise_for_status()
                data = resp.content
            except Exception as e:
                print(f"    [WARNING] fetch failed: {e}; skipping (re-run after upstream recovery)")
                continue
            source_metadata = url
        else:
            print(f"    [ERROR] entry {name} has neither 'path' nor 'url'; skipping")
            continue

        try:
            # Boto3 PREPENDS "x-amz-meta-" to every key in Metadata={...}
            # when constructing the actual S3 headers — so passing keys
            # that already contain "x-amz-meta-" produces double-prefixed
            # headers like "x-amz-meta-x-amz-meta-domain". The reader in
            # doc-tools' ontology_assets does head.get("Metadata").get("domain")
            # (boto3 strips the single prefix on read), so the
            # double-prefixed key is invisible to it and every ingest
            # raises "Domain not declared for ontology '<path>'" even
            # though the upload reported [OK]. Observed at work-cluster
            # ingest 2026-06-19.
            #
            # Pass the bare keys; boto3 adds the one prefix; reader finds them.
            metadata = {
                "domain": domain,
                "source-url": source_metadata,
                "canonical-name": name,
            }
            if graph_only(entry):
                metadata["vectorize"] = "false"
            s3.put_object(
                Bucket=bucket,
                Key=s3_key,
                Body=data,
                Metadata=metadata,
            )
            print(f"    [OK] → s3://{bucket}/{s3_key} ({len(data)} bytes)")
        except Exception as e:
            print(f"    [ERROR] upload: {e}")
            raise

    print("[SUCCESS] All canonical TTLs uploaded.")


def _compact_jena(host: str, ds_name: str, auth) -> None:
    """Compact the TDB2 dataset so DROP/DELETE actually RETURN disk.

    TDB2 reclaims space ONLY via compaction; DROP just marks data dead. Without
    this, a re-prime grows the store every run (clear-then-re-append) until the
    PVC fills and TDB2 wedges on msync ("No space left on device") — at which
    point even a DROP can't commit and the prime hangs at clear_ontology_graphs.
    deleteOld=true removes the pre-compaction copy (else Fuseki keeps BOTH
    generations, transiently DOUBLING on-disk size — the opposite of what a
    pressured PVC needs). Poll the async task so reclaim finishes before the
    re-ingest re-appends. Best-effort: a compaction failure is logged, not
    fatal — the prime's job is to populate; a missed compaction only defers
    reclaim to the next run. (First-fill of an ALREADY-full PVC still needs a
    manual volume reclaim/expand; this keeps it from re-filling thereafter.)"""
    # TIMEOUTS ARE LOAD-BEARING: compact is fired against a store that may be
    # under disk pressure — the very condition this exists to relieve. Without a
    # timeout the POST/poll could hang FOREVER on a wedged Fuseki, turning a
    # "best-effort, non-fatal" maintenance step into the prime's new hang. Kick
    # off (POST returns the task id quickly, it runs async) and poll bounded.
    try:
        r = requests.post(
            f"{host}/$/compact/{ds_name}", params={"deleteOld": "true"},
            auth=auth, proxies=proxy_int, verify=False, timeout=30,
        )
        r.raise_for_status()
        task_id = (r.json() or {}).get("taskId")
        print(f"  [compact] TDB2 compaction started (task {task_id}); waiting for reclaim…")
        for _ in range(90):  # ~3 min ceiling
            time.sleep(2)
            try:
                t = requests.get(
                    f"{host}/$/tasks/{task_id}", auth=auth, proxies=proxy_int,
                    verify=False, timeout=15,
                )
            except requests.RequestException as pe:
                print(f"  [warn] compaction poll failed ({pe}); reclaim continues in background.")
                return
            if t.status_code != 200:
                break
            if (t.json() or {}).get("finished"):
                print("  [compact] finished — dead space reclaimed.")
                return
        print("  [compact] still running past budget — reclaim will finish in the background.")
    except Exception as e:
        print(f"  [warn] TDB2 compaction skipped ({e}); disk reclaim deferred to next prime.")


def _jena_endpoint() -> "tuple[str, str, tuple]":
    """(host, dataset, auth) for Fuseki, resolved from the environment."""
    raw_host = os.environ.get("JENA_URL") or os.environ.get("JENA_SPARQL_ENDPOINT", "http://localhost:3030")
    host = get_base_url(raw_host)
    ds_name = os.environ.get("JENA_DS", "ds")
    user = os.environ.get("JENA_USERNAME", "admin")
    pw = _required_env("FUSEKI_PASSWORD", "JENA_PASSWORD")
    return host, ds_name, (user, pw)


def clear_ontology_graphs(domains: "set[str] | None" = None) -> None:
    """Append-idempotency guard: DROP the MANIFEST-listed domain graphs BEFORE the
    per-file ingests POST-append into them.

    `domains` limits the drop to that set (the domains `trigger_ingest_jobs` is about to
    reload). The granularity is the DOMAIN because doc-tools POST-appends every file of a
    domain into ONE graph: one file's triples cannot be removed or kept alone. None keeps the
    original behaviour for any other caller: every manifest domain.

    doc-tools ``ontology_assets.py`` now POSTs (merges) each TTL into its domain
    graph instead of PUT (replace) — because MANY files map to ONE domain and PUT
    collapsed them to the last file (found 2026-07-22: MAINTENANCE held only
    mil_extension, IOF core destroyed). POST accumulates them; but append-only would
    DOUBLE blank-node structures (owl:Restriction etc.) on every re-prime. Clearing
    the graphs once here makes a re-prime a clean rebuild — the reproducible,
    idempotent home for the reset (bootstrap-state-debt: no hand-run DROP).

    CRITICAL INVARIANT (2026-07-23): drop ONLY graphs the manifest can REPRODUCE — the
    per-domain vocabulary graphs ``http://internal/{DOMAIN}`` for each distinct domain
    in ``CANONICAL_TTL_MANIFEST``. Do NOT glob ``http://internal/*``. Runtime producers
    (e.g. doc-tools' PCN/PDN extraction) write NON-reproducible INSTANCE data into their
    own graphs (``http://internal/{DOMAIN}_INSTANCES``), and DROP-first is only safe for
    data the manifest can re-land — an earlier glob would have wiped real extracted parts
    on the very prime run meant to enable the pcn dogfood. Producers with different
    reproducibility must not share a graph, and the clearer enforces the split (not just
    convention). Consequence: a stale exact-name graph from the pre-domain-fix era is no
    longer auto-swept here — clear any such legacy graph manually, once.

    DEAD SPACE: pre-GRAPH-fix PCN/PDN instances (written before doc-tools scoped its INSERT
    DATA) still sit in Jena's DEFAULT graph — permanent, invisible orphans. Harmless, but they
    inflate a triple count someday. This clearer does NOT touch the default graph (dropping it
    wholesale is too broad to automate safely); run a one-time ``DROP DEFAULT`` by hand if a
    store audit shows it non-empty.
    """
    print("--- Clearing manifest ontology graphs (append-idempotency; instance graphs untouched) ---")
    host, ds_name, auth = _jena_endpoint()
    update_url = f"{host}/{ds_name}/update"
    # The reproducible set: one vocabulary graph per distinct manifest domain. Instance
    # graphs (…_INSTANCES) are deliberately absent from this set, so they are never dropped.
    manifest_graphs = sorted({f"http://internal/{e['domain']}" for e in CANONICAL_TTL_MANIFEST
                              if domains is None or e["domain"] in domains})
    try:
        for g in manifest_graphs:
            # DROP SILENT: a manifest graph may not exist yet on a fresh store.
            up = requests.post(
                update_url, data={"update": f"DROP SILENT GRAPH <{g}>"},
                auth=auth, proxies=proxy_int, verify=False,
            )
            up.raise_for_status()
            print(f"  [clear] DROP SILENT GRAPH <{g}>")
        # RECLAIM: DROP is a logical delete — return the freed space to disk so
        # the store doesn't grow monotonically across re-primes and fill the PVC.
        # Runs after the drop, before trigger_ingest_jobs re-appends.
        _compact_jena(host, ds_name, auth)
    except Exception as e:
        # Fail loud — a half-cleared store would silently under-populate the menu.
        print(f"  [ERROR] clear_ontology_graphs failed: {e}")
        raise


# ----------------------------------------------------------------------------
# Skip-unchanged ontology loading. The unit of reload is the DOMAIN: doc-tools POST-appends
# every file of a domain into one graph (`http://internal/{DOMAIN}`), dropped once per domain,
# so a domain is either left alone (no input changed) or dropped and fully reloaded.
# ----------------------------------------------------------------------------
_LOAD_RECORD_LABEL = "PrimeOntologyLoad"


def _ontology_bucket() -> str:
    return os.environ.get("ONTOLOGY_BUCKET", "ontologies")


def _ontology_file_url(entry: dict) -> str:
    return f"s3://{_ontology_bucket()}/{entry['s3_key']}"


def _neo4j_driver():
    """Neo4j driver resolved exactly as `record_prime_run` resolves it."""
    uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    user = os.getenv("NEO4J_USER") or os.getenv("NEO4J_USERNAME") or "neo4j"
    password = os.getenv("NEO4J_PASSWORD", "")
    return GraphDatabase.driver(uri, auth=(user, password))


def _read_loader_identity(graphql_url: str) -> "str | None":
    """The `versionKey` of the doc-tools code location, or None when it cannot be read.

    It is a gRPC server id: stable while the doc-tools pod lives, so a doc-tools restart
    changes it and reloads every domain (safe). It names no image. Any error, a non-200, a
    missing location or an empty key is None, which `decide_reloads` treats as "reload all".
    """
    query = ("{ workspaceOrError { __typename ... on Workspace { "
             "locationEntries { name versionKey } } } }")
    try:
        r = requests.post(graphql_url, json={"query": query}, timeout=15)
        if r.status_code != 200:
            return None
        entries = ((r.json().get("data") or {}).get("workspaceOrError") or {}).get("locationEntries") or []
        for e in entries:
            if e.get("name") == DAGSTER_INGEST_LOCATION:
                key = e.get("versionKey")
                return key if isinstance(key, str) and key else None
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARNING] loader identity unreadable: {type(exc).__name__}: {exc}")
    return None


def _read_object_etags(entries) -> "dict[str, str | None]":
    """ETag of every manifest object AS IT SITS IN THE BUCKET (what the ingest reads).

    Read after upload, from the bucket rather than from the fetched bytes, so a URL whose fetch
    failed and left the old object still reports what will actually be ingested. A missing
    object or a head error is None for that key.
    """
    out: "dict[str, str | None]" = {e["s3_key"]: None for e in entries}
    if boto3 is None:
        return out
    try:
        endpoint = os.environ.get("S3_ENDPOINT_URL") or os.environ.get("MINIO_URL", "http://localhost:9000")
        access_key = _required_env("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY")
        secret_key = _required_env("AWS_SECRET_ACCESS_KEY", "MINIO_SECRET_KEY")
        s3 = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=_minio_compat_config(),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARNING] cannot read object ETags: {type(exc).__name__}: {exc}")
        return out
    bucket = _ontology_bucket()
    for e in entries:
        try:
            etag = s3.head_object(Bucket=bucket, Key=e["s3_key"]).get("ETag")
            out[e["s3_key"]] = str(etag).strip('"') if etag else None
        except Exception:  # noqa: BLE001
            out[e["s3_key"]] = None
    return out


def domain_digest(loader: "str | None", rows) -> str:
    """sha256 over the loader and a domain's files (s3_key, etag, domain, file_url). Pure."""
    import hashlib
    import json as _json

    files = sorted(
        ([r["s3_key"], r["etag"], r["domain"], r["file_url"]] for r in rows),
        key=lambda f: _json.dumps(f),
    )
    blob = _json.dumps({"loader": loader, "files": files}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _read_load_records() -> "dict[str, dict]":
    """Every PrimeOntologyLoad record by domain. Any failure is {} (so: reload everything)."""
    try:
        driver = _neo4j_driver()
        try:
            with driver.session() as session:
                rows = session.run(f"MATCH (r:{_LOAD_RECORD_LABEL}) RETURN properties(r) AS p")
                return {p["domain"]: p for p in (row["p"] for row in rows) if p.get("domain")}
        finally:
            driver.close()
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARNING] could not read ontology load records ({type(exc).__name__}: {exc}); "
              f"every domain will reload.")
        return {}


def _delete_load_records(domains) -> None:
    """Delete the records of `domains`. Never raises: a record left behind is caught by the
    live-count check, and a failed delete only costs a reload."""
    try:
        driver = _neo4j_driver()
        try:
            with driver.session() as session:
                session.run(f"MATCH (r:{_LOAD_RECORD_LABEL}) WHERE r.domain IN $d DETACH DELETE r",
                            d=sorted(domains)).consume()
        finally:
            driver.close()
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARNING] could not delete ontology load records ({type(exc).__name__}: {exc}).")


def _write_load_record(domain: str, digest: str, loader: "str | None", files: "list[str]",
                       jena_triples: int, neo4j_classes: int) -> None:
    """MERGE one record. Never raises: a record not written is a reload next time."""
    import datetime as _dt

    cypher = f"""
    MERGE (r:{_LOAD_RECORD_LABEL} {{domain: $domain}})
    SET r.digest = $digest, r.loader = $loader, r.files = $files,
        r.jena_triples = $jena, r.neo4j_classes = $classes,
        r.recorded_at = $at, r.image_sha = $sha
    """
    try:
        driver = _neo4j_driver()
        try:
            with driver.session() as session:
                session.run(
                    cypher, domain=domain, digest=digest, loader=loader, files=files,
                    jena=int(jena_triples), classes=int(neo4j_classes),
                    at=_dt.datetime.now(_dt.timezone.utc).isoformat(),
                    sha=(os.getenv("IAGENT_GIT_SHA") or "").strip() or "unstamped",
                ).consume()
        finally:
            driver.close()
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARNING] could not record the load of {domain} ({type(exc).__name__}: {exc}); "
              f"it will reload next time.")


def _jena_triple_count(domain: str) -> "int | None":
    """Triples in the domain's graph, or None on any error."""
    try:
        host, ds_name, auth = _jena_endpoint()
        q = f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <http://internal/{domain}> {{ ?s ?p ?o }} }}"
        r = requests.post(
            f"{host}/{ds_name}/query", data={"query": q}, auth=auth, proxies=proxy_int,
            verify=False, timeout=60, headers={"Accept": "application/sparql-results+json"},
        )
        r.raise_for_status()
        return int(r.json()["results"]["bindings"][0]["n"]["value"])
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARNING] triple count for {domain} unreadable: {type(exc).__name__}: {exc}")
        return None


def _neo4j_class_count(domain: str) -> "int | None":
    """OntologyClass nodes of the domain, or None on any error."""
    try:
        driver = _neo4j_driver()
        try:
            with driver.session() as session:
                return int(session.run(
                    "MATCH (c:OntologyClass {domain: $d}) RETURN count(c) AS n", d=domain
                ).single()["n"])
        finally:
            driver.close()
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARNING] class count for {domain} unreadable: {type(exc).__name__}: {exc}")
        return None


def decide_reloads(domains, digests, loader, records, jena_counts, neo4j_counts, force,
                   files=None) -> "dict[str, str | None]":
    """Per domain: None to SKIP, or the reason to reload. Pure. First reason wins.

    `digests[d]` is None when a file of the domain has no ETag (its input is not attestable).
    `files` (optional, `{domain: ["<s3_key>=<etag>", ...]}`) only sharpens the "input changed"
    reason into the keys whose ETag moved; the decision does not depend on it.
    """
    out: "dict[str, str | None]" = {}
    for d in domains:
        rec = records.get(d)
        digest = digests.get(d)
        if force:
            out[d] = "forced: --wipe/--reload-ontologies"
        elif loader is None:
            out[d] = "loader identity unreadable"
        elif digest is None:
            out[d] = "an input is not attestable"
        elif not rec:
            out[d] = "no load record"
        elif rec.get("digest") != digest:
            if rec.get("loader") != loader:
                what = "loader"
            else:
                old = {f.rsplit("=", 1)[0]: f for f in (rec.get("files") or [])}
                new = {f.rsplit("=", 1)[0]: f for f in ((files or {}).get(d) or [])}
                what = ", ".join(sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))) or "inputs"
            out[d] = f"input changed: {what}"
        elif (jena_counts.get(d) is None or jena_counts[d] != rec.get("jena_triples")
              or jena_counts[d] == 0):
            out[d] = "graph is not what was recorded"
        elif neo4j_counts.get(d) is None or neo4j_counts[d] < (rec.get("neo4j_classes") or 0):
            out[d] = "classes are fewer than recorded"
        else:
            out[d] = None
    return out


def trigger_ingest_jobs(*, wait: bool = False, wait_timeout: int = 1800,
                        force: bool = False) -> "dict[str, list[str]]":
    """OPTIONAL: trigger dagster ingest_ontology_job for each TTL partition whose inputs changed.

    Without this, the TTLs are uploaded to MinIO but the canonical
    pipeline must be triggered manually (via the dagster sensor's
    auto-detection OR via the Dagster UI). This function is helpful
    for fresh-bootstrap rehearsals where you want the entire chain to
    run end-to-end in one script.

    UNCHANGED INPUT DOES NO WORK. Each manifest domain gets a digest of the doc-tools loader
    identity and the bucket ETag of each of its files, compared with the `PrimeOntologyLoad`
    record written after its last completed load, plus a live check that its Jena graph and
    Neo4j classes still match that record. A domain that matches is neither dropped nor
    reloaded. Anything else reloads: `force` (--wipe / --reload-ontologies), an unreadable
    loader, an input with no ETag, no record, a changed digest, a graph or class count that
    disagrees with the record.

    THE GRANULARITY IS THE DOMAIN, NOT THE FILE: doc-tools POST-appends every file of a domain
    into ONE graph, so one file's triples cannot be removed or kept alone. If any file of a
    domain changed, the whole domain is dropped and all its files are reloaded. `_INSTANCES`
    graphs are never touched.

    ORDER: the reload set's records are deleted FIRST, then its graphs dropped, then its runs
    launched. Records are written only when `wait` is true and the await returned normally, so
    a failed or interrupted reload leaves no record and the next prime reloads it.

    UNCHANGED HAZARD, NOT CAUSED OR FIXED HERE: doc-tools' `ontology_sensor` launches its own
    run when an object's ETag changes, and that run appends without a drop.

    Returns {"loaded": [...], "skipped": [...]} (sorted domains).

    Dagster GraphQL endpoint: defaults to http://localhost:3000/graphql;
    override with DAGSTER_URL.
    """
    print("--- Triggering dagster ingest_ontology_job per partition ---")
    # Backward-compat: DAGSTER_URL was the original env name; the helm
    # chart emits DAGSTER_HOST (matches the engineering convention used by
    # most fleet services). Read both, prefer DAGSTER_URL when explicitly
    # set so callers can override.
    dagster_url = (
        os.environ.get("DAGSTER_URL")
        or os.environ.get("DAGSTER_HOST")
        or "http://localhost:3000"
    )
    graphql = f"{dagster_url}/graphql"

    # ----- Decide which domains must reload (see the docstring) -----
    domains = sorted({e["domain"] for e in CANONICAL_TTL_MANIFEST})
    loader = _read_loader_identity(graphql)
    etags = _read_object_etags(CANONICAL_TTL_MANIFEST)
    digests: "dict[str, str | None]" = {}
    file_lists: "dict[str, list[str]]" = {}
    for d in domains:
        rows = [
            {"s3_key": e["s3_key"], "etag": etags.get(e["s3_key"]), "domain": d,
             "file_url": _ontology_file_url(e)}
            for e in CANONICAL_TTL_MANIFEST if e["domain"] == d
        ]
        file_lists[d] = sorted(f"{r['s3_key']}={r['etag']}" for r in rows)
        digests[d] = (None if any(r["etag"] is None for r in rows)
                      else domain_digest(loader, rows))
    records = _read_load_records()
    jena_counts = {d: _jena_triple_count(d) for d in domains}
    neo4j_counts = {d: _neo4j_class_count(d) for d in domains}
    decisions = decide_reloads(domains, digests, loader, records, jena_counts, neo4j_counts,
                               force, files=file_lists)
    reload_set = {d for d, why in decisions.items() if why is not None}
    for d in domains:
        print(f"  SKIP {d}" if decisions[d] is None else f"  LOAD {d}: {decisions[d]}")
    n_runs = sum(1 for e in CANONICAL_TTL_MANIFEST if e["domain"] in reload_set)
    print(f"domains: {len(reload_set)} load, {len(domains) - len(reload_set)} skip; "
          f"runs to launch: {n_runs}")
    summary = {"loaded": sorted(reload_set), "skipped": sorted(set(domains) - reload_set)}
    if not reload_set:
        return summary

    # Records go FIRST: a record that outlived its graph's drop would attest a load that is no
    # longer there. Then the drop (reload set only), then the launches.
    _delete_load_records(reload_set)
    clear_ontology_graphs(domains=reload_set)

    # ontology_files is a DynamicPartitionsDefinition. Partition keys must
    # be REGISTERED with Dagster (via addDynamicPartition) BEFORE they can
    # be used in a run. Normally the ontology_sensor in doc-tools'
    # definitions.py does this on the next tick after MinIO upload — but
    # --trigger-ingest runs synchronously RIGHT after the upload, faster
    # than the sensor's poll interval, so we call addDynamicPartition
    # ourselves. Idempotent: if the sensor has already registered the
    # partition the mutation succeeds with no-op.
    #
    # Dagster's GraphQL schema requires repositorySelector on this mutation
    # (1.5+; 1.13.7 in use at the work cluster). Omitting it returns HTTP
    # 400 with a validation error "Field 'addDynamicPartition' argument
    # 'repositorySelector' of type 'RepositorySelector!' is required" —
    # that's what was producing the per-partition WARNING lines (the runs
    # then launched anyway because launchPipelineExecution auto-registers
    # the partition on launch in this version). Adding the selector makes
    # the warning go away and gives us a real success/duplicate ack.
    add_partition_mutation_q = (
        "mutation AddPartition($repositorySelector: RepositorySelector!, "
        "$partitionsDefName: String!, $partitionKey: String!) { "
        "addDynamicPartition(repositorySelector: $repositorySelector, "
        "partitionsDefName: $partitionsDefName, partitionKey: $partitionKey) { "
        "__typename "
        "... on AddDynamicPartitionSuccess { partitionsDefName partitionKey } "
        "... on PythonError { message } "
        "... on DuplicateDynamicPartitionError { __typename } "
        "} }"
    )
    add_partition_repo_selector = {
        "repositoryLocationName": DAGSTER_INGEST_LOCATION,
        "repositoryName": "__repository__",
    }

    launched: list[tuple[str, str]] = []
    # Domains with a file whose launch did not succeed: their graph will be partial, so they
    # must never be recorded as loaded (a record would make every later prime skip them).
    unlaunched_domains: set[str] = set()
    for entry in CANONICAL_TTL_MANIFEST:
        domain = entry["domain"]
        if domain not in reload_set:
            continue
        s3_key = entry["s3_key"]
        partition_key = s3_key.replace("/", "__")
        file_url = _ontology_file_url(entry)
        extra_metadata = {"domain": domain}
        if graph_only(entry):
            extra_metadata["vectorize"] = "false"

        # Register the partition key first. Errors here are non-fatal —
        # the sensor may have beaten us to it, and DuplicateDynamicPartitionError
        # is exactly that case.
        try:
            ap_resp = requests.post(
                graphql,
                json={
                    "query": add_partition_mutation_q,
                    "variables": {
                        "repositorySelector": add_partition_repo_selector,
                        "partitionsDefName": "ontology_files",
                        "partitionKey": partition_key,
                    },
                },
                timeout=15,
            )
            if ap_resp.status_code == 200:
                ap_data = ap_resp.json().get("data", {}).get("addDynamicPartition", {})
                t = ap_data.get("__typename")
                if t == "AddDynamicPartitionSuccess":
                    pass  # registered cleanly
                elif t == "DuplicateDynamicPartitionError":
                    pass  # sensor beat us to it; fine
                else:
                    print(f"  [WARNING] {entry['name']} addDynamicPartition: {ap_data}")
            else:
                # Surface the GraphQL error body so the next mismatch
                # (schema changes in future Dagster bumps) is diagnosable
                # at first sight instead of opaque "HTTP 400".
                body_preview = ap_resp.text[:400].replace("\n", " ")
                print(
                    f"  [WARNING] {entry['name']} addDynamicPartition "
                    f"HTTP {ap_resp.status_code}: {body_preview}"
                )
        except Exception as e:
            print(f"  [WARNING] {entry['name']} addDynamicPartition: {type(e).__name__}: {e}")

        mutation = {
            "query": (
                "mutation Launch($executionParams: ExecutionParams!) { "
                "launchPipelineExecution(executionParams: $executionParams) { "
                "__typename ... on LaunchRunSuccess { run { runId } } "
                "... on PythonError { message } } }"
            ),
            "variables": {
                "executionParams": {
                    "selector": {
                        "repositoryLocationName": DAGSTER_INGEST_LOCATION,
                        "repositoryName": "__repository__",
                        "pipelineName": "ingest_ontology_job",
                        "assetSelection": [
                            {"path": ["ingest_ontology_to_jena"]},
                            {"path": ["sync_jena_ontologies_to_neo4j"]},
                        ],
                    },
                    "runConfigData": {
                        "ops": {
                            "ingest_ontology_to_jena": {
                                "config": {
                                    "file_url": file_url,
                                    "extra_metadata": dict(extra_metadata),
                                }
                            },
                            "sync_jena_ontologies_to_neo4j": {
                                "config": {
                                    "file_url": file_url,
                                    "extra_metadata": dict(extra_metadata),
                                }
                            },
                        }
                    },
                    "executionMetadata": {
                        "tags": [{"key": "dagster/partition", "value": partition_key}]
                    },
                }
            },
        }

        try:
            resp = requests.post(graphql, json=mutation, timeout=15)
            if resp.status_code != 200:
                print(f"  [WARNING] {entry['name']}: dagster HTTP {resp.status_code}")
                unlaunched_domains.add(domain)
                continue
            data = resp.json().get("data", {}).get("launchPipelineExecution", {})
            if data.get("__typename") == "LaunchRunSuccess":
                run_id = data.get("run", {}).get("runId")
                launched.append((entry["name"], run_id))
                print(f"  [LAUNCHED] {entry['name']} → run {run_id}")
            else:
                print(f"  [WARNING] {entry['name']}: {data}")
                unlaunched_domains.add(domain)
        except Exception as e:
            print(f"  [WARNING] {entry['name']}: {e}")
            unlaunched_domains.add(domain)

    if not wait:
        print(
            "[NOTE] Runs launched asynchronously. Monitor in the Dagster UI; "
            "poll the runOrError query for status. The full chain takes "
            "~30-60s per partition."
        )
        print("  [NOTE] no wait, so no load is known to have finished: nothing recorded.")
        return summary

    # WAIT FOR WHAT WE LAUNCHED.
    #
    # Without this, "Prime complete" means "twelve runs were enqueued", and the
    # helm hook chain -- prime(10) -> ontologySeed(15) -> reregister(20), which
    # the chart calls "a correctness invariant, not a tunable" -- sequences the
    # JOBS while the actual ingest escapes the ordering entirely. Engines then
    # re-register against classes that do not exist yet and Contract D refuses
    # the triples SILENTLY.
    #
    # The reregister job's sentinel was supposed to cover this, and cannot: with
    # wipe=false the sentinel class is still present from the PREVIOUS prime, so
    # `class exists` is satisfied by leftover state on the first poll and the
    # wait is a no-op. Observed 2026-08-21: reregister logged `[ready] sentinel
    # present` immediately and completed in 47s while the mesh ingest was still
    # QUEUED. Existence cannot prove freshness; only the run status can.
    _await_ingest_runs(launched, graphql, wait_timeout)

    # The await returned normally: every launched run succeeded. Record each reloaded domain
    # with the digest computed BEFORE the launch and the counts as they are now. A count that
    # cannot be read means no record, which means a reload next time.
    for d in sorted(reload_set):
        if d in unlaunched_domains:
            print(f"  [WARNING] {d}: a file was not launched; no record written, so it reloads next time.")
            continue
        j, c = _jena_triple_count(d), _neo4j_class_count(d)
        if digests[d] is None or j is None or c is None:
            print(f"  [WARNING] {d}: loaded but not attestable; no record written, so it reloads next time.")
            continue
        _write_load_record(d, digests[d], loader, file_lists[d], j, c)
    return summary



def _await_ingest_runs(
    launched: "list[tuple[str, str]]",
    graphql: str,
    wait_timeout: int,
) -> None:
    """Block until every launched ingest run reaches a terminal state.

    Raises SystemExit if any run failed or is still unfinished at the deadline.
    Extracted from ``trigger_ingest_jobs`` so the failure arms are testable
    without a cluster: the LOUD path is the whole point of this function, and a
    path that has never been exercised is not known to work.
    """
    print(f"--- Waiting for {len(launched)} ingest run(s) ---", flush=True)
    # A LAUNCHED RUN WITH NO ID WAS SILENTLY DROPPED FROM THE WAIT SET. `if rid` removed it
    # here, so the prime waited for fewer runs than it launched and still reported success —
    # the exact shape this function exists to prevent, one level up from the failure it
    # guards. It needs a malformed `LaunchRunSuccess` to happen, which is why it has not; but
    # the whole point of the wait is that a partial ingest must be LOUD, and a run nobody
    # waits for is indistinguishable from a run that finished.
    _idless = [name for name, rid in launched if not rid]
    if _idless:
        raise SystemExit(
            f"[ERROR] dagster reported LaunchRunSuccess with no runId for: {_idless}. "
            f"Those runs cannot be waited on, so completion cannot be established. "
            f"Refusing to report success — downstream reregistration would run against a "
            f"class graph of unknown state."
        )
    pending = {rid: name for name, rid in launched if rid}
    done, failed = {}, {}
    deadline = time.time() + wait_timeout
    while pending and time.time() < deadline:
        for rid in list(pending):
            try:
                q = ('{runOrError(runId:"%s"){__typename ... on Run{status}}}' % rid)
                r = requests.post(graphql, json={"query": q}, timeout=15)
                st = (r.json().get("data", {}).get("runOrError", {}) or {}).get("status")
            except Exception:
                continue  # transient; retry on the next sweep
            if st in ("SUCCESS", "FAILURE", "CANCELED"):
                name = pending.pop(rid)
                (done if st == "SUCCESS" else failed)[rid] = name
                print(f"  [{st}] {name}", flush=True)
        if pending:
            time.sleep(10)

    for rid, name in pending.items():
        print(f"  [TIMEOUT] {name} still running after {wait_timeout}s (run {rid})")

    print(f"--- Ingest: {len(done)} ok, {len(failed)} failed, {len(pending)} unfinished ---")
    if failed or pending:
        # Loud, not advisory. A downstream step that re-registers against a
        # half-ingested ontology produces confidently-wrong routing, which is
        # far more expensive to find than a failed upgrade.
        raise SystemExit(
            "[ERROR] ontology ingest did not complete cleanly; refusing to report "
            "success. Downstream reregistration would run against a partial class "
            "graph. Re-run prime after resolving the failures above."
        )

# ============================================================================
# Step 4: Guarded wipe
# ============================================================================

def wipe_databases(*, namespace: str, nuclear: bool = False) -> None:
    """DANGEROUS. Resets the substrate for the given namespace.

    TWO TIERS — the default preserves user/durability data so a routine
    wipe+reprime can NEVER break the environment; --nuclear blows it all
    away CONSISTENTLY.

      DEFAULT (routing-substrate). Clears only the reproducible ROUTING/
      ontology substrate — Neo4j `OntologyClass` nodes (and the verb +
      subClassOf edges that hang off them), every Weaviate collection,
      the Jena dataset, the MinIO TTLs. The ingest rebuilds all of it.
      PRESERVED, untouched: the answer-durability graph in Neo4j
      (`AnswerArtifact` / `Actor` / `Source` / `WatermarkSequence`) AND
      the derived Postgres projection stores (answer_artifact_projection,
      human_task_projection, projector_cursor). This is what a wipe+reprime
      SHOULD do. The blanket `MATCH (n) DETACH DELETE n` this replaced
      deleted `WatermarkSequence`, resetting the monotonic answer-watermark
      sequence to 1 while the projector's Postgres cursor stayed parked at
      its old high value — so every new answer landed BELOW the cursor and
      never projected to the UI (the stranded-cursor bug, work 2026-07-18).
      A routing wipe has no business touching answer history or the
      sequence, so it no longer does.

      NUCLEAR (--nuclear). Everything the default clears, PLUS the
      durability graph (blanket `DETACH DELETE`), a purge of Restate's
      durable invocation journal, AND a reset of the derived Postgres
      stores (truncate the projections, rewind the cursor to 0).
      The source and its projection reset TOGETHER, so a scorched-earth
      wipe still leaves a consistent empty state — never a stranded cursor,
      and never a workflow left suspended on a task that no longer exists.

    The guard (both tiers): --i-mean-it AND --namespace=<name> in the
    allowlist. --nuclear additionally requires --wipe. No typo can nuke the
    wrong cluster; no default wipe can silently eat answer history.
    """
    tier = "NUCLEAR" if nuclear else "routing-substrate"
    print(f"=== DANGER: {tier} wipe for namespace={namespace} ===")

    # Neo4j
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USERNAME", "neo4j")
    password = _required_env("NEO4J_PASSWORD")
    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
        with driver.session() as session:
            if nuclear:
                session.run("MATCH (n) DETACH DELETE n")
                print("[OK] Neo4j cleared (NUCLEAR — includes answer history "
                      "+ WatermarkSequence).")
            else:
                # Routing substrate only. `OntologyClass` is the sole routing
                # node label — the registrar / ingest MERGE it, and the verb
                # (r.iri) + subClassOf edges are relationships between
                # OntologyClass nodes, so DETACH removes them with it. The
                # answer-durability labels (AnswerArtifact / Actor / Source /
                # WatermarkSequence) are deliberately SPARED: deleting
                # WatermarkSequence resets the answer-watermark sequence and
                # strands the projector's Postgres cursor (see docstring).
                # If a NEW routing node label is ever introduced, add it here.
                session.run("MATCH (n:OntologyClass) DETACH DELETE n")
                print("[OK] Neo4j routing substrate cleared (OntologyClass + "
                      "its edges); answer-durability nodes preserved.")
        driver.close()
    except Exception as e:
        print(f"[ERROR] Neo4j wipe: {e}")

    # Weaviate — connect via the SAME split HTTP/gRPC form the chart
    # publishes (WEAVIATE_HTTP_HOST + WEAVIATE_GRPC_HOST) that the fleet's
    # create_weaviate_client() uses.
    #
    # PRE-FIX BUG (2026-07-18): this read WEAVIATE_URL — which the chart
    # NEVER sets, so it defaulted to http://localhost:8080 — and used
    # connect_to_local (single host). Against a split/external Weaviate
    # (work: weaviate.<ns>:80 HTTP + weaviate-grpc.<ns>:50051 gRPC) that
    # connection failed, the failure was caught NON-FATALLY, and the wipe
    # SKIPPED WEAVIATE ENTIRELY while Neo4j/Jena cleared. Result: stale
    # OntologyClass phantoms + a mis-configured Predicate collection
    # survived every "wipe", and the operator had no way to know (a quiet
    # [ERROR] line that read like the other non-fatal warnings).
    #
    # A wipe that silently skips a store is worse than one that errors, so
    # a failure here now RAISES: the operator explicitly passed
    # --wipe --i-mean-it, and a store that didn't clear must NOT be
    # mistaken for success.
    if weaviate is None:
        raise RuntimeError(
            "--wipe requested but the `weaviate` client isn't importable in "
            "this image — refusing to report a partial wipe as complete."
        )

    def _weaviate_host_port(env_val, default_port):
        clean = env_val.replace("http://", "").replace("https://", "").replace("grpc://", "")
        host, _, port = clean.partition(":")
        try:
            return host, int(port) if port else default_port
        except ValueError:
            return host, default_port

    http_h, http_p = _weaviate_host_port(
        os.environ.get("WEAVIATE_HTTP_HOST", "weaviate:8080"), 8080)
    grpc_h, grpc_p = _weaviate_host_port(
        os.environ.get("WEAVIATE_GRPC_HOST", "weaviate-grpc:50051"), 50051)
    try:
        client = weaviate.connect_to_custom(
            http_host=http_h, http_port=http_p, http_secure=False,
            grpc_host=grpc_h, grpc_port=grpc_p, grpc_secure=False,
        )
        try:
            cols = list(client.collections.list_all())
            for col_name in cols:
                client.collections.delete(col_name)
                print(f"  [OK] Weaviate collection {col_name} dropped.")
            print(f"[OK] Weaviate cleared ({len(cols)} collection(s)) "
                  f"at {http_h}:{http_p} / grpc {grpc_h}:{grpc_p}.")
        finally:
            client.close()
    except Exception as e:
        # FATAL — see the block comment above. A skipped Weaviate wipe is
        # exactly the failure that hid stale phantoms across many wipes.
        raise RuntimeError(
            f"Weaviate wipe FAILED at http {http_h}:{http_p} / grpc "
            f"{grpc_h}:{grpc_p}: {e}. The wipe is INCOMPLETE — Neo4j/Jena "
            f"may already be cleared but Weaviate is NOT. Fix connectivity "
            f"(WEAVIATE_HTTP_HOST / WEAVIATE_GRPC_HOST) and re-run; do not "
            f"treat this prime as a clean wipe."
        ) from e

    # Jena
    raw_host = os.environ.get("JENA_URL", "http://localhost:3030")
    host = get_base_url(raw_host)
    ds_name = os.environ.get("JENA_DS", "ds")
    user = os.environ.get("JENA_USERNAME", "admin")
    pw = _required_env("FUSEKI_PASSWORD", "JENA_PASSWORD")
    try:
        # timeout is load-bearing: a TDB2 left WEDGED by a prior disk-full
        # (msync failure corrupts the mmap/journal) blocks CLEAR ALL forever on
        # a stuck write lock — expanding the PVC gives space but not a healthy
        # store. Bound it so the wedge surfaces as a LOUD error the operator can
        # act on (recreate the TDB2), not an invisible hang. A hung CLEAR ALL
        # means the store needs recreating, not retrying.
        res = requests.post(
            f"{host}/{ds_name}/update",
            data={"update": "CLEAR ALL"},
            auth=(user, pw), verify=False, timeout=120,
        )
        if res.status_code in (200, 204):
            print(f"[OK] Jena /{ds_name} cleared.")
        else:
            print(f"[ERROR] Jena wipe: {res.status_code} {res.text}")
    except requests.Timeout:
        print(
            "[ERROR] Jena wipe: CLEAR ALL timed out after 120s — TDB2 is likely "
            "WEDGED from a prior disk-full (msync). Expanding the PVC does NOT "
            "heal it; RECREATE the store: scale the fuseki StatefulSet to 0, "
            "delete its PVC (or `rm -rf /fuseki-base/databases/*` in the pod), "
            "scale back up for a fresh TDB2, then re-run prime."
        )
    except Exception as e:
        print(f"[ERROR] Jena wipe: {e}")

    # MinIO ontologies bucket.
    #
    # Why this is in --wipe: the canonical TTL manifest's s3_key list can
    # change between releases (e.g. mro/IOF_Core.rdf was renamed to
    # maintenance/IOF_Core.rdf when the path-derived-domain fallback was
    # retired 2026-06-16). Without clearing, the bucket accumulates
    # orphan keys from PRIOR manifests — the dagster ontology_sensor
    # enumerates the whole bucket and tries to ingest those orphans
    # alongside the current canonical set. The orphans lack
    # x-amz-meta-domain (it's only written for current manifest entries)
    # so ingest_ontology_to_jena raises:
    #
    #   Exception: Domain not declared for ontology '<orphan path>'.
    #
    # Wiping here makes the bucket reproduce the manifest exactly. The
    # subsequent upload_canonical_ttls() repopulates it from scratch.
    endpoint = os.environ.get("S3_ENDPOINT_URL") or os.environ.get("MINIO_URL", "http://localhost:9000")
    access_key = _required_env("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY")
    secret_key = _required_env("AWS_SECRET_ACCESS_KEY", "MINIO_SECRET_KEY")
    bucket = os.environ.get("ONTOLOGY_BUCKET", "ontologies")
    try:
        import boto3
        from botocore.exceptions import ClientError
        s3 = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=_minio_compat_config(),
        )
        bucket_exists = True
        try:
            s3.head_bucket(Bucket=bucket)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in ("404", "NoSuchBucket", "NotFound"):
                print(f"[OK] MinIO bucket {bucket} doesn't exist; nothing to wipe.")
                # Don't return — the NUCLEAR Postgres reset below still needs
                # to run. A missing bucket is a no-op, not a reason to abort
                # the rest of the wipe.
                bucket_exists = False
            else:
                raise

        # Delete PER-OBJECT, not via batch DeleteObjects. Batch DeleteObjects
        # REQUIRES a Content-MD5 (or the new x-amz-checksum trailer) that
        # boto3 1.36+ and MinIO negotiate inconsistently across versions:
        # _minio_compat_config()'s request_checksum_calculation="when_required"
        # fixes it on SOME botocore builds, but the work image still 400'd with
        # `MissingContentMD5 — Missing required header ... Content-Md5`, which
        # silently SKIPPED the wipe (stale non-canonical objects survived).
        # Single-object delete_object carries no such requirement, so it is
        # version-proof. The ontologies bucket is tiny (~a dozen keys); the
        # extra round-trips are negligible against never-wiping.
        deleted = 0
        for page in ([] if not bucket_exists else s3.get_paginator("list_objects_v2").paginate(Bucket=bucket)):
            for obj in (page.get("Contents") or []):
                s3.delete_object(Bucket=bucket, Key=obj["Key"])
                deleted += 1
        if bucket_exists:
            print(f"[OK] MinIO bucket {bucket} cleared ({deleted} objects, per-object).")
    except Exception as e:
        print(f"[ERROR] MinIO wipe: {e}")

    # NUCLEAR only, and BEFORE the Postgres reset below: purge Restate's
    # durable invocation journal. ORDER IS LOAD-BEARING in this direction —
    # if Restate raises, the task store is still populated and the two remain
    # consistently stale (recoverable); the reverse order is precisely the
    # split-brain this exists to kill (task store emptied, workflows left
    # suspended on tasks that no longer exist, keys held forever).
    if nuclear:
        _reset_restate_journal()

    # NUCLEAR only, and DELIBERATELY LAST: reset the derived Postgres
    # projection stores after every substrate store has been cleared, so a
    # Postgres hiccup can't abort the Neo4j/Weaviate/Jena/MinIO wipes (an
    # earlier version ran this right after Neo4j and a missing-driver crash
    # left Neo4j empty while the rest stayed stale). A nuclear that skipped
    # this would delete WatermarkSequence (sequence → 1) yet leave the
    # Postgres cursor parked high — recreating the exact stranded-cursor bug
    # this whole change exists to kill. RAISES on failure. The default
    # (routing) tier never runs this — it preserves the projections outright.
    if nuclear:
        _reset_projection_postgres()


# Wall-clock ceiling for the nuclear Restate purge. `kill` is asynchronous, so the
# purge runs in passes; this bounds them. Named (not inlined) so a seal can shrink it
# and still exercise the give-up branch.
_RESTATE_PURGE_BUDGET_S = 180


def _reset_restate_journal() -> None:
    """NUCLEAR only. Purge Restate's durable invocations so the workflow engine
    resets TOGETHER with the task store its workflows are suspended on.

    Restate keeps its journal on its OWN PVC (`restate-data-<release>-restate-0`),
    which no other step of this wipe touches. A nuclear prime therefore used to
    truncate `human_task_projection` while leaving every `GroupedReview` workflow
    `suspended` — each parked forever on a promise only its (now-deleted) human
    task could resolve, and each still HOLDING its single-use workflow key. Two
    consequences, both SILENT, both reporting success:

      * `ctx.workflow_send` is fire-and-forget, so a send to a held key is
        swallowed — `start_review` returns STARTED and Dagster goes green while
        no review is ever created.
      * the ingress Idempotency-Key (`sha1(request_key|approver)`) is retained
        for `completion_retention` (24h), so a re-drive of the same artifact
        REPLAYS the cached response — no handler execution, no send, no review.

    Witnessed at work 2026-09-09: `human_task_projection` at 0 rows while
    sys_invocation still held 30 suspended GroupedReview workflows dating to
    2026-07-30, the oldest blocking a notice for six weeks. Recovery required
    purging BOTH kinds of key. Nothing in the review pipeline was broken.

    RAISES on failure and VERIFIES emptiness — a nuclear wipe that silently
    leaves invocations behind recreates exactly that stranding, so it must not
    report clean. SCOPE, stated honestly: this purges INVOCATIONS, which is what
    holds workflow keys and idempotency keys. Virtual-object K/V rows in Restate's
    `state` table are NOT cleared (no admin endpoint exposes them), and service
    registrations are deliberately left alone — the `restate-init` hook (weight 5)
    refreshes those on the next install.
    """
    admin = (os.environ.get("RESTATE_ADMIN_URL") or "").strip().rstrip("/")
    if not admin:
        raise RuntimeError(
            "--nuclear requested but RESTATE_ADMIN_URL is not set — refusing to "
            "report a nuclear wipe as complete while Restate keeps its journal. A "
            "workflow that outlives the task store holds its single-use key forever "
            "and silently no-ops every re-drive of that artifact. Wire "
            "RESTATE_ADMIN_URL into the prime Job (the chart's "
            "`invincible-agent.restateAdminUrl` helper)."
        )

    _sql_all = "SELECT id, status FROM sys_invocation"

    def _query(sql: str) -> list:
        # Accept: application/json — the admin /query endpoint otherwise answers
        # in Apache Arrow IPC, which this script has no reader for.
        r = requests.post(
            f"{admin}/query", json={"query": sql},
            headers={"accept": "application/json"},
            proxies=proxy_int, verify=False, timeout=60,
        )
        r.raise_for_status()
        return (r.json() or {}).get("rows") or []

    try:
        remaining = _query(_sql_all)
    except Exception as e:
        raise RuntimeError(
            f"NUCLEAR Restate reset FAILED: could not read sys_invocation via "
            f"{admin} ({e}). Refusing to report a partial nuclear wipe as clean — "
            f"the task store is still intact at this point, so fix connectivity "
            f"and re-run."
        )

    # KILL then PURGE, in passes. `purge` accepts only a COMPLETED invocation, and
    # `kill` is ASYNCHRONOUS — a killed invocation is not completed the instant the
    # PATCH returns. So each pass kills what is live and purges what has settled,
    # then re-reads; a purged invocation leaves the table, so nothing is retried
    # needlessly and the loop terminates when the journal is empty.
    deadline = time.time() + _RESTATE_PURGE_BUDGET_S
    killed = purged = 0
    while remaining and time.time() < deadline:
        for row in remaining:
            inv = str(row.get("id") or "").strip()
            if not inv:
                continue
            verb = "purge" if str(row.get("status") or "").lower() == "completed" else "kill"
            try:
                r = requests.patch(
                    f"{admin}/invocations/{inv}/{verb}",
                    proxies=proxy_int, verify=False, timeout=30,
                )
                if r.status_code < 400:
                    if verb == "purge":
                        purged += 1
                    else:
                        killed += 1
            except Exception as e:
                # Tolerated per-invocation: the emptiness check below is the seal,
                # not this counter. A transient failure gets another pass.
                print(f"  [warn] Restate {verb} {inv}: {e}")
        time.sleep(2)  # let kills settle to `completed` before re-reading
        remaining = _query(_sql_all)

    if remaining:
        stuck = ", ".join(
            f"{r.get('id')}({r.get('status')})" for r in remaining[:5]
        )
        raise RuntimeError(
            f"NUCLEAR Restate reset INCOMPLETE: {len(remaining)} invocation(s) "
            f"survived the purge budget — e.g. {stuck}. Refusing to report a clean "
            f"nuclear wipe: each survivor holds a single-use workflow key, and the "
            f"next re-drive of its artifact will return STARTED while creating "
            f"nothing. Clear them by hand (`restate invocations kill <svc>` then "
            f"`purge <svc>`) and re-run."
        )
    print(f"[OK] Restate journal cleared (NUCLEAR): killed {killed}, purged {purged}.")


def _reset_projection_postgres() -> None:
    """NUCLEAR only. Rewind the Electric-replicated projection stores so the
    derived Postgres resets TOGETHER with the Neo4j source.

    Truncates ``answer_artifact_projection`` + ``human_task_projection`` and
    rewinds ``projector_cursor.last_applied_watermark`` to 0. Without this, a
    nuclear Neo4j wipe (which deletes ``WatermarkSequence``, resetting the
    answer-watermark sequence to 1) leaves the projector cursor parked at its
    old high value; every new answer then lands below the cursor and never
    projects to the UI (the stranded-cursor bug, work 2026-07-18).

    RAISES on any failure — a nuclear wipe that silently skips the projection
    reset would recreate exactly that stranding, so it must NOT report clean.
    Tables that don't exist yet (fresh cluster, pre-migration) are skipped
    individually; that is not a failure.
    """
    dsn = os.environ.get("PROJECTOR_POSTGRES_DSN")
    if not dsn:
        raise RuntimeError(
            "--nuclear requested but PROJECTOR_POSTGRES_DSN is not set — "
            "refusing to report a nuclear wipe as complete while the derived "
            "projection store (answer_artifact_projection / projector_cursor) "
            "is left stranded. Wire PROJECTOR_POSTGRES_DSN into the prime Job "
            "(same DSN the projector Deployment uses)."
        )
    # psycopg2 (NOT psycopg v3): psycopg2-binary is a MAIN [project] dependency
    # so it is present in the slim prime image (uv sync --no-dev, no --extra);
    # psycopg v3 lives only in the agent-fleet extra and is ABSENT here. The
    # projector itself uses psycopg2 — match it. (A --nuclear run on an image
    # that imported psycopg v3 crashed with ModuleNotFoundError after Neo4j was
    # already cleared; work 2026-07-18.)
    try:
        import psycopg2
    except Exception as e:
        raise RuntimeError(
            f"--nuclear requested but psycopg2 isn't importable in this image "
            f"({e}) — cannot reset the projection store. Refusing to report a "
            f"partial nuclear wipe as clean. psycopg2-binary is a main "
            f"dependency; a prime image predating it is stale and must be rebuilt."
        )
    conn = None
    try:
        conn = psycopg2.connect(dsn, connect_timeout=10)
        with conn.cursor() as cur:
            def _exists(table: str) -> bool:
                cur.execute(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_name = %s",
                    (table,),
                )
                return cur.fetchone() is not None

            for tbl in ("answer_artifact_projection", "human_task_projection"):
                if _exists(tbl):
                    cur.execute(f"TRUNCATE {tbl}")
                    print(f"  [OK] {tbl} truncated.")
                else:
                    print(f"  [skip] {tbl} not present (fresh cluster).")
            if _exists("projector_cursor"):
                cur.execute(
                    "UPDATE projector_cursor "
                    "SET last_applied_watermark = 0, apply_count = 0"
                )
                print("  [OK] projector_cursor rewound to 0.")
            else:
                print("  [skip] projector_cursor not present (fresh cluster).")
        conn.commit()
        print("[OK] Projection Postgres reset (NUCLEAR).")
    except Exception as e:
        raise RuntimeError(
            f"NUCLEAR projection-store reset FAILED: {e}. The substrate stores "
            f"are cleared but the Postgres projections are NOT reset — the "
            f"projector cursor would strand new answers. Fix PROJECTOR_POSTGRES_DSN "
            f"connectivity and re-run; do not treat this as a clean nuclear wipe."
        )
    finally:
        if conn is not None:
            conn.close()


# ============================================================================
# Main
# ============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prime a deployable cluster from zero (Neo4j + Jena + MinIO + optional dagster trigger)"
    )
    parser.add_argument("--wipe", action="store_true",
                        help="Wipe Neo4j + Weaviate + Jena before priming. REQUIRES --i-mean-it AND --namespace.")
    parser.add_argument("--reload-ontologies", action="store_true",
                        help="Reload every ontology domain even if its inputs are unchanged.")
    parser.add_argument("--i-mean-it", action="store_true",
                        help="Second guard for --wipe.")
    parser.add_argument("--namespace", default=None,
                        help="Cluster namespace (sandbox/work/local). Third guard for --wipe.")
    parser.add_argument("--upload-only", action="store_true",
                        help="Just upload TTLs to MinIO; skip Neo4j constraints + Jena provisioning.")
    parser.add_argument("--skip-uploads", action="store_true",
                        help="Skip MinIO upload step (use when TTLs are already there).")
    parser.add_argument("--wait-for-ingest", action="store_true",
                        help="After launching ingest runs, BLOCK until each reaches a "
                             "terminal state and exit non-zero if any failed. Without "
                             "this, 'Prime complete' means only that runs were enqueued, "
                             "and the helm hook chain's documented ordering "
                             "(prime -> ontologySeed -> reregister) does not actually "
                             "hold for the ingest.")
    parser.add_argument("--ingest-timeout", type=int, default=None,
                        help="Seconds to wait with --wait-for-ingest. DEFAULT IS DERIVED from "
                             "the manifest this run will actually execute — see "
                             "derived_ingest_timeout(). Pass a value only to override it; a "
                             "literal here is a number that must be remembered, and the whole "
                             "point of the derivation is that adding an ontology moves the "
                             "bound BY CONSTRUCTION.")
    parser.add_argument("--trigger-ingest", action="store_true",
                        help="Trigger dagster ingest_ontology_job for each partition after upload. "
                             "Off by default — the dagster sensor will pick up uploaded files OR "
                             "you can fire jobs manually from the Dagster UI.")
    parser.add_argument("--nuclear", action="store_true",
                        help="Strongest form of --wipe. In addition to the routing "
                             "substrate, DELETES answer-durability nodes "
                             "(AnswerArtifact/Actor/Source/WatermarkSequence) AND resets "
                             "the Postgres projection stores (answer_artifact_projection / "
                             "human_task_projection truncated, projector_cursor rewound) AND "
                             "purges Restate's invocation journal (so no workflow is left "
                             "suspended on a task the wipe just deleted, holding its "
                             "single-use key). "
                             "Requires --wipe. WITHOUT --nuclear, --wipe preserves all of "
                             "that so the projector is never stranded and answer history "
                             "survives a routine reprime.")
    args = parser.parse_args()
    # THE DERIVED DEFAULT, resolved here so an explicit --ingest-timeout still wins.
    # None means 'nobody stated one', which is a different fact from 'somebody chose
    # this number' -- and only the first can be safely replaced by a derivation.
    if args.ingest_timeout is None:
        args.ingest_timeout = derived_ingest_timeout()
        print(f"[prime] ingest timeout DERIVED from the manifest: "
              f"{len(CANONICAL_TTL_MANIFEST)} entries -> {args.ingest_timeout}s")


    parse_env()

    # --nuclear is a modifier ON --wipe, never a standalone. Reject it early
    # so an operator can't think they nuked when they passed nothing.
    if args.nuclear and not args.wipe:
        print("ERROR: --nuclear requires --wipe (it is the strongest form of "
              "--wipe). Refusing to proceed.")
        sys.exit(2)

    # ----- Guarded wipe -----
    if args.wipe:
        # Allowlist of namespaces this script is allowed to wipe. The
        # default covers the common dev names; clusters with their own
        # naming convention (e.g. "app-cluster", "prod-east-1") publish
        # an override via the PRIME_NAMESPACE_ALLOWLIST env var, which
        # the helm chart's primeSubstrate.namespaceAllowlist value
        # populates. Comma-separated, whitespace tolerated.
        default_allow = "sandbox,work,local"
        env_allow = os.environ.get("PRIME_NAMESPACE_ALLOWLIST", default_allow)
        allowlist = {n.strip() for n in env_allow.split(",") if n.strip()}

        if not args.i_mean_it or not args.namespace:
            print(
                f"ERROR: --wipe requires BOTH --i-mean-it AND "
                f"--namespace=<one of: {sorted(allowlist)}>. "
                f"Refusing to proceed."
            )
            sys.exit(2)
        if args.namespace not in allowlist:
            print(
                f"ERROR: --namespace={args.namespace!r} is not in the allowlist "
                f"{sorted(allowlist)}. "
                f"Either set PRIME_NAMESPACE_ALLOWLIST env to include it "
                f"(comma-separated; helm chart: primeSubstrate.namespaceAllowlist), "
                f"or update setup/prime_databases.py if this is a new cluster you "
                f"want baked in."
            )
            sys.exit(2)
        if args.nuclear:
            print("=== NUCLEAR: answer-durability nodes + Postgres projections "
                  "WILL be destroyed, not just the routing substrate ===")
        wipe_databases(namespace=args.namespace, nuclear=args.nuclear)

    force = bool(args.wipe or args.reload_ontologies)

    # ----- Pre-flight -----
    print("=== Prime Pre-Flight ===")
    time.sleep(1)

    if args.upload_only:
        upload_canonical_ttls()
        upload_doc_pages()
        if args.trigger_ingest:
            trigger_ingest_jobs(wait=args.wait_for_ingest,
                                wait_timeout=args.ingest_timeout, force=force)
        return

    ingest_summary = None
    safety_seed_unmatched = prime_neo4j()
    prime_jena()

    if not args.skip_uploads:
        upload_canonical_ttls()
        upload_doc_pages()

    if args.trigger_ingest:
        ingest_summary = trigger_ingest_jobs(wait=args.wait_for_ingest,
                                             wait_timeout=args.ingest_timeout, force=force)

    # ── THE PRIME WRITES ITS OWN RECORD. RULED 2026-09-11 ──────────────────
    #
    # Nothing durable said when the substrate was last primed. The hook Job is deleted by its
    # hook-delete-policy and the Pod is reaped with it, so within the hour there is no evidence
    # a prime ever ran — and `version_census.py` could therefore report a fleet's SHA but never
    # its REGISTRATION RECENCY, which is the fact that actually matters. An engine running the
    # right code against an ontology it has not re-read is the engine-o defect: /resolve
    # answered from the maintenance ontology at 0.78, confidently, while the census called
    # every service current.
    #
    # THE RECORD IS WRITTEN BY THE ACT, NOT ABOUT IT — the same principle as reading the rolled
    # tag from `helm get values` rather than from a file someone maintains. A row a script
    # writes when it finishes is evidence; a row written by anything else is a claim.
    #
    # Survives `--wipe` on purpose: wipe clears the reproducible routing substrate
    # (OntologyClass and its edges, Weaviate collections, Jena graphs, MinIO TTLs) and
    # preserves durability data. A prime's own history belongs with the second group — erasing
    # the record of the last prime as part of priming would be self-defeating.
    record_prime_run(wiped=bool(getattr(args, "wipe", False)),
                     safety_seed_unmatched=safety_seed_unmatched,
                     domains_loaded=(ingest_summary or {}).get("loaded", []),
                     domains_skipped=(ingest_summary or {}).get("skipped", []))

    print("=== Prime complete ===")
    print(
        "Next steps:\n"
        "  - If you did NOT pass --trigger-ingest, fire ingest_ontology_job from the "
        "Dagster UI (or wait for the sensor to auto-detect uploads).\n"
        "  - After ingest, verify with: cypher MATCH (c:OntologyClass) WHERE c.domain "
        "IN ['MAINTENANCE','MIL','MESH','DATA_ENGINEERING','SUSTAINMENT','PORTFOLIO_PLANNING'] RETURN c.domain, count(c)\n"
        "  - Then deploy engines (Helm) and run the routing matrix to confirm "
        "deployability."
    )


if __name__ == "__main__":
    main()
