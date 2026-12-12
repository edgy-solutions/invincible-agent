<#
.SYNOPSIS
  Mirror every container image the cortex/iagent (invincible-agent +
  cortex-ui + datahub) stack references from its upstream registry
  (ghcr.io / Docker Hub / Quay / Redpanda registry) into a single
  Artifactory (or any other) registry under one base path.

  Release-pinned (-Release) and hash-aware: each image is checked against the destination first. If
  the destination tag already points at the source's desired digest, the
  image is logged as UNCHANGED and no bytes are transferred. Saves
  bandwidth and gives a clear "what changed since last run" report at
  the end (UPDATE / NEW / UNCHANGED counts).

  Mirrors two image groups, controlled by `-IncludeExternal`:

    1. iagent-owned (always mirrored)
       ghcr.io/edgy-solutions/invincible-agent/* — the 15 engine fleet
         images, dagster runtimes, cortex-bff
       ghcr.io/edgy-solutions/cortex-ui/* — the React frontend
       ghcr.io/edgy-solutions/dag-tools/* — the central-gateway

    2. external dependencies (only with -IncludeExternal)
       DataHub stack (acryldata/datahub-*), OpenSearch, Redpanda,
       Keycloak, Restate, Neo4j, Weaviate, Postgres, Fuseki, Topaz,
       MinIO, Tika, ClickHouse, utilities. These change rarely — once
       seeded into Artifactory you typically don't need to re-mirror
       on a regular cadence.

.DESCRIPTION
  Release-only: -Release is mandatory and every iagent image is copied by
  its release digest and tagged with the chart version; :latest is never
  copied or written.

  Two copy engines, selectable with -Method:

    buildx  (DEFAULT) -- uses 'docker buildx imagetools', which ships
            with Docker Desktop. No extra tool to install or get
            approved.
    crane             -- uses 'crane' (github.com/google/go-containerregistry).
            Slightly simpler internally, but requires installing crane.

  WHY this is not just 'docker pull / tag / push':
  Every invincible-agent + cortex-ui GHA workflow uses
  docker/build-push-action, which adds a provenance attestation as an
  extra manifest entry with platform unknown/unknown. Docker Desktop
  with the containerd image store keeps that full OCI index locally
  even after 'docker pull --platform', and a subsequent 'docker push'
  sends the index, which Artifactory rejects:
    image with reference X was found but does not provide any platform

  Both engines here avoid that:
    buildx -- inspects the source index, resolves the single
              <Platform> child manifest by digest, and copies ONLY that
              child. The attestation entry is never referenced.
    crane  -- streams blobs registry-to-registry and honours --platform
              to copy exactly one architecture.

  Auth: both engines reuse Docker's credential store
  (~/.docker/config.json), so the standard logins set up credentials:
    docker login ghcr.io
    docker login docker.io   # for acryldata/* and a few others
    docker login quay.io     # for keycloak
    docker login artifactory.mycorp.com

  Destination naming: registry host stripped, rest of the path
  preserved under -RepoBase:
    ghcr.io/edgy-solutions/invincible-agent/cortex-bff@sha256:<release digest>
      -> <RepoBase>/edgy-solutions/invincible-agent/cortex-bff:<Release>
    docker.io/acryldata/datahub-gms:v1.6.0
      -> <RepoBase>/acryldata/datahub-gms:v1.6.0
    postgres:16  (= docker.io/library/postgres:16)
      -> <RepoBase>/library/postgres:16

.PARAMETER RepoBase
  Destination registry + path prefix. Examples:
    artifactory.mycorp.com/docker-cortex
    registry.example.com
  Trailing slashes get trimmed.

.PARAMETER Method
  Copy engine: 'buildx' (default, no install) or 'crane'.

.PARAMETER Platform
  Architecture to copy. Default linux/amd64 (the typical enterprise
  destination). The invincible-agent + cortex-ui CI publishes
  linux/amd64 + linux/arm64 multi-arch images so either platform works
  as a source. Most third-party images (DataHub, Keycloak, Redpanda)
  are amd64-only — selecting linux/arm64 will fail at the upstream
  resolve step for those.

.PARAMETER IncludeExternal
  Also mirror the external dependencies (DataHub stack, OpenSearch,
  Redpanda, Keycloak, Restate, Neo4j, Weaviate, Postgres, Fuseki,
  Topaz, MinIO, Tika, ClickHouse, utilities). Omit to mirror only the
  iagent-owned images (the things that change every CI build).

.PARAMETER Release
  MANDATORY. Mirror one chart release's images BY DIGEST, e.g.
  -Release 0.4.80. The script never copies or writes a :latest tag. The artifact of record is that release's
  values-release-<version>.yaml (downloaded from the GitHub release over HTTPS,
  no login needed,
  unless -ReleaseValues names a local copy). For every image in it:
    - the source is <repository>@<release digest>, never a tag, so a
      newer :latest build cannot slip in;
    - the destination tag is :<version> (the chart version);
    - after the copy the destination digest is read back and must equal
      the <Platform> child of the release digest.
  A release image with no row below is mirrored to its path minus the
  registry host, and named in the output. An iagent row the release does
  not carry (doc-tools today) is REFUSED: the script names every such row
  and exits 1 before any copy, unless -SkipUnpinned drops them with a
  warning. External rows (-IncludeExternal) mirror by their pinned tag;
  a tag of latest on one is refused.

  Writes values-artifactory-digests-<version>.yaml: global.imageDigests
  keyed <RepoBase>/<destination repository> with the CHILD digests.
  The release file's own rows cannot be used at work: they are keyed by
  ghcr.io/docker.io, and they are OCI index digests, which Artifactory
  rejects (see "WHY" above), so the digest Artifactory holds is the
  child's. Pass it after your Artifactory overlay, then check the render:
    helm template ... -f scripts/values-render-placeholders.yaml -f values-artifactory.yaml -f values-artifactory-digests-<version>.yaml |
      python scripts/seal_image_digests.py
  A key that misses (the overlay renders a different registry/repository
  split than the destination path) shows up there as an image on a tag.

.PARAMETER ReleaseValues
  A local values-release-<version>.yaml to use with -Release instead of
  downloading it. Its "Chart version" line must name -Release.

.PARAMETER DigestsOut
  Where -Release writes the digest map. Default
  values-artifactory-digests-<version>.yaml in the current directory
  (.dry-run.yaml with -DryRun: nothing was copied or read back).

.PARAMETER SkipUnpinned
  Drop iagent rows the release has no digest for (warning, no copy)
  instead of refusing the run.

.PARAMETER PlanOnly
  Build and check the plan, print one JSON line per planned image
  ({"src":...,"dst":...,"release":true|false}) and exit 0 before any
  docker/crane call. With -ReleaseValues there is no network call at all.

.PARAMETER DryRun
  Print the commands without executing.

.EXAMPLE
  # Mirror chart 0.4.80's images by digest and write the work digest map
  .\mirror-to-artifactory.ps1 -RepoBase artifactory.mycorp.com/docker-cortex -Release 0.4.80

.EXAMPLE
  # Mirror only iagent-owned images (by release digest), skipping rows the release lacks
  .\mirror-to-artifactory.ps1 -RepoBase artifactory.mycorp.com/docker-cortex -Release 0.4.80 -SkipUnpinned

.EXAMPLE
  # First-time seed of a fresh Artifactory: include the external deps too
  .\mirror-to-artifactory.ps1 -RepoBase artifactory.mycorp.com/docker-cortex -Release 0.4.80 -IncludeExternal

.EXAMPLE
  # Test the inventory + naming without transferring bytes
  .\mirror-to-artifactory.ps1 -RepoBase artifactory.mycorp.com/docker-cortex -Release 0.4.80 -IncludeExternal -DryRun
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [string]$RepoBase,

    [ValidateSet('buildx','crane')]
    [string]$Method = 'buildx',

    [string]$Platform = 'linux/amd64',

    [switch]$IncludeExternal,

    [Parameter(Mandatory=$true)]
    [string]$Release,

    [string]$ReleaseValues = '',

    [string]$DigestsOut = '',

    [switch]$SkipUnpinned,

    [switch]$PlanOnly,

    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$RepoBase = $RepoBase.TrimEnd('/')

# -----------------------------------------------------------------------
# Prereq check for the selected engine.
# -----------------------------------------------------------------------
if ($PlanOnly) {
    # no engine needed: the plan is printed before any copy
} elseif ($Method -eq 'crane') {
    if (-not (Get-Command crane -ErrorAction SilentlyContinue)) {
        Write-Host "ERROR: -Method crane selected but 'crane' is not on PATH." -ForegroundColor Red
        Write-Host "Install crane, or use the default -Method buildx (no install)." -ForegroundColor Yellow
        exit 1
    }
} else {
    & docker buildx version *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: 'docker buildx' is not available." -ForegroundColor Red
        Write-Host "buildx ships with Docker Desktop; update Docker Desktop if missing." -ForegroundColor Yellow
        exit 1
    }
}

# -----------------------------------------------------------------------
# Image inventory — iagent-owned (always mirrored).
#
# Rows carry NO tag: src is a bare repo, dst a bare path. iagent images come
# only from a release's digests (-Release), are tagged with the chart version,
# and a row the release lacks is refused (-SkipUnpinned drops it). This script
# never copies or writes :latest.
# -----------------------------------------------------------------------
$IagentImages = @(
    # Engine fleet (16) + cortex-bff + 2 dagster runtimes — built by
    # invincible-agent's build-containers.yml matrix.
    @{ src='ghcr.io/edgy-solutions/invincible-agent/cortex-bff';            dst='edgy-solutions/invincible-agent/cortex-bff' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/dagster-server';        dst='edgy-solutions/invincible-agent/dagster-server' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/dagster-control-plane'; dst='edgy-solutions/invincible-agent/dagster-control-plane' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/ontology-service';      dst='edgy-solutions/invincible-agent/ontology-service' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/restate-analyst';       dst='edgy-solutions/invincible-agent/restate-analyst' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/langgraph-support';     dst='edgy-solutions/invincible-agent/langgraph-support' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/swarms-scraper';        dst='edgy-solutions/invincible-agent/swarms-scraper' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/datahub-wrapper';       dst='edgy-solutions/invincible-agent/datahub-wrapper' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/neo4j-expert';          dst='edgy-solutions/invincible-agent/neo4j-expert' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/presentation-agent';    dst='edgy-solutions/invincible-agent/presentation-agent' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/weaviate-expert';       dst='edgy-solutions/invincible-agent/weaviate-expert' },
    @{ src='ghcr.io/edgy-solutions/invincible-agent/data-analyst';          dst='edgy-solutions/invincible-agent/data-analyst' },
    # engine-p (planning). DEFAULT-OFF in the chart (enginePlanning.enabled=false), so a
    # cluster that turns it on needs the image mirrored FIRST — an air-gapped work cluster
    # cannot fall back to ghcr. Note the image is `planning-agent` while the SERVICE is
    # `iagent-engine-p`; those differ for this engine and only for this engine, which is
    # exactly why it was missed here.
    @{ src='ghcr.io/edgy-solutions/invincible-agent/planning-agent';        dst='edgy-solutions/invincible-agent/planning-agent' },

    # engine-fin (finance, ADR-0045). SAME SHAPE AS engine-p ABOVE, AND MISSED FOR THE SAME
    # REASON — the comment above already records it and the list was still not updated when
    # the next engine landed. A lesson written beside a list does not maintain the list.
    #
    # DEFAULT-OFF in the chart (engineFinance.enabled=false; only values-sandbox.yaml turns
    # it on), so a work cluster on the default renders no pod and this image is not needed
    # TODAY. Mirrored anyway, because default-off is a DEFAULT and not a guarantee: the day
    # an overlay sets it true, an air-gapped cluster cannot fall back to ghcr and the symptom
    # is ImagePullBackOff on a pod unrelated to whatever is being chased.
    #
    # NAME SPLIT AGAIN: the image is `finance-agent`, the SERVICE is `iagent-engine-fin`, and
    # the values key is `engineFinance`. Grepping any one of them finds part of the wiring.
    #
    # tests/test_mirror_covers_the_build_matrix.py now derives the required set from
    # build-containers.yml, so a THIRD omission fails CI instead of a work deploy.
    @{ src='ghcr.io/edgy-solutions/invincible-agent/finance-agent';         dst='edgy-solutions/invincible-agent/finance-agent' },
    # engine-cost — production cost accounting. DEFAULT-OFF in the chart
    # (engineCost.enabled=false; only values-sandbox.yaml turns it on), mirrored anyway for
    # the reason the finance entry above states: default-off is a DEFAULT, not a guarantee.
    #
    # THE SAME NAME SPLIT: the image is `cost-agent`, the SERVICE is `iagent-engine-cost`,
    # the values key is `engineCost`. Grepping any one finds part of the wiring.
    #
    # FOURTH OMISSION OF THIS EXACT ENTRY, and the first one a seal caught before a deploy:
    # test_mirror_covers_the_build_matrix.py went red naming `cost-agent`. The runbook's §10
    # row and appendix item 17c both told the lane to do this and it was skipped anyway —
    # which is the row's own point, that a lesson written beside a list does not maintain
    # the list. What maintained it was the derived check.
    @{ src='ghcr.io/edgy-solutions/invincible-agent/cost-agent';            dst='edgy-solutions/invincible-agent/cost-agent' },
    # engine-safety — sustainment safety assessment (ADR-0051). DEFAULT-OFF in the chart and
    # mirrored anyway, for the reason the two entries above both state: default-off is a DEFAULT,
    # not a guarantee, and the moment someone flips engineSafety.enabled on a work cluster an
    # unmirrored image is an ImagePullBackOff.
    #
    # SIXTH OMISSION OF THIS SITE, AND THE SECOND CAUGHT BY THE DERIVED CHECK RATHER THAN A
    # DEPLOY. I had the runbook open, the eight-site list in front of me, and did the other seven
    # — then `test_every_image_ci_builds_can_be_mirrored_to_artifactory` went red naming
    # `safety-agent`. That is the comment four entries up proving itself again from the other
    # side: a lesson written beside a list does not maintain the list, and this time the lesson
    # was being read by the person who skipped the entry.
    @{ src='ghcr.io/edgy-solutions/invincible-agent/safety-agent';          dst='edgy-solutions/invincible-agent/safety-agent' },
    # engine-docs (ADR-0037). Added in the SAME commit as the build-containers entry, on
    # purpose: the seal that catches this one is
    # test_every_image_ci_builds_can_be_mirrored_to_artifactory, which can only go red AFTER
    # the build entry exists — so doing the build half alone creates the window the five
    # omissions above all happened in.
    @{ src='ghcr.io/edgy-solutions/invincible-agent/docs-agent';            dst='edgy-solutions/invincible-agent/docs-agent' },
    # FIFTH OMISSION OF THIS EXACT ENTRY (graph-host, engine-lg), and the comment four lines
    # up already drew the conclusion: A LESSON WRITTEN BESIDE A LIST DOES NOT MAINTAIN THE
    # LIST.
    #
    # THIS ROW IS NOT AS TEMPORARY AS IT FIRST CLAIMED — corrected 2026-09-10. It said the
    # list was about to be DERIVED from the CI build matrix and that this entry would
    # disappear with it. The derivation is OPEN, NOT IN FLIGHT, so the promise was false and
    # told the next reader to expect a change that is not coming.
    #
    # "OPEN, NOT IN FLIGHT" IS LANE 1'S WORDING AND IT MATTERS. My own first correction said
    # "considered and DECLINED", which reads as rejected on merit. It was not: the derivation
    # is still the right answer and is simply not being worked. Those are different
    # instructions to whoever picks this up.
    #
    # AND THE SHAPE IT SHOULD TAKE, which is the part worth keeping (Lane 1's, and my earlier
    # rewrite of this block DROPPED it): a derived list PLUS an explicit _NOT_MIRRORED,
    # because an EXCLUSION list fails LOUDLY — a missing image is noticed — where an
    # INCLUSION list fails silently, which is how this one failed five times.
    #
    # WHY NOT NOW (Lane 1's decision; reasoning reached this lane as a RELAY via
    # invincible-agent-5f and then from Lane 1 directly, not read from a document — recorded
    # here because it existed only in messages between sessions): this is a PowerShell DEPLOY
    # script that pushes images to the work cluster and cannot be executed or verified from
    # the dev machine. The seal already catches a missing row BEFORE a deploy — demonstrated,
    # that is how the fourth omission was caught — so an unverified rewrite of the push path
    # buys nothing the seal was not already buying, against real risk.
    #
    # SO WHAT MAINTAINS THIS LIST IS test_mirror_covers_the_build_matrix.py, and that is an
    # answer rather than a gap: the hand-kept list stays, and a DERIVED FLOOR above it fails
    # when it drifts. Add the row when you add an engine; the seal is what makes forgetting
    # fail instead of shipping.
    #
    # AND THE CORRECTION IS ITSELF THE ROW'S LESSON ONE LEVEL UP: a decision recorded in a
    # conversation does not correct a comment. 5f found this by reading the file rather than
    # the thread.
    @{ src='ghcr.io/edgy-solutions/invincible-agent/graph-host';            dst='edgy-solutions/invincible-agent/graph-host' },
    # Gateway v0.2 — sole writer of Predicate edges into Neo4j + Weaviate
    # per ADR-0006 §Addendum. The chart's meshRegistrar.enabled=true
    # (work overlay) requires this image.
    @{ src='ghcr.io/edgy-solutions/invincible-agent/mesh-registrar';        dst='edgy-solutions/invincible-agent/mesh-registrar' },

    # doc-tools — Dagster code location for canonical TTL ingest +
    # document parsing pipelines. Deployed by the doc-tools helm chart
    # in the same namespace as iagent. Single image, all of doc_tools/.
    @{ src='ghcr.io/edgy-solutions/doc-tools';                              dst='edgy-solutions/doc-tools' },

    # pub-tools — first canonical Dagster user-deployment in the mesh
    # (sidecar-registry pattern, 2026-06-24). Same image runs as BOTH
    # ``iagent-pub-tools`` (Dagster code-location, ``dagster api grpc -m
    # pub_tools.definitions``) AND ``iagent-pub-tools-broker`` (the
    # dag-tools domain-broker FastAPI, ``hypercorn
    # dag_tools.domain_broker.main:app``) per templates/user-deployments.yaml.
    # Required when ``userDeployments.pub-tools.enabled=true`` in
    # iagent helm values. Future user-deployments (other Dagster repos
    # following the same pattern) will each need their own entry here.
    @{ src='ghcr.io/edgy-solutions/pub-tools';                              dst='edgy-solutions/pub-tools' },

    # cortex-ui (multi-arch as of cortex-ui commit 6312f31)
    @{ src='ghcr.io/edgy-solutions/cortex-ui/frontend';                     dst='edgy-solutions/cortex-ui/frontend' },

    # dag-tools — central gateway / aitool registration sensor
    @{ src='ghcr.io/edgy-solutions/dag-tools/central-gateway';              dst='edgy-solutions/dag-tools/central-gateway' },

    # dag-tools/user-deployment — generic / source-singleton Dagster
    # user-deployment (2026-06-26). Same image runs as TWO pods:
    # code-location (``dagster api grpc -m dag_tools.user_deployment.definitions``)
    # + broker (``hypercorn dag_tools.domain_broker.main:app``).
    # Required when ``userDeployments.dag-tools.enabled=true`` in iagent
    # helm values. Hosts demo content (when DAG_TOOLS_DEMO_MODE=true) OR
    # source-singleton surfaces (when off; future code). The
    # mesh_demo_customers asset originally lived in pub-tools; relocated
    # here so pub-tools stays a customer-domain pipeline example.
    @{ src='ghcr.io/edgy-solutions/dag-tools/user-deployment';              dst='edgy-solutions/dag-tools/user-deployment' }
)

# -----------------------------------------------------------------------
# Image inventory — external dependencies (only with -IncludeExternal).
#
# These are pinned to the exact tags currently running in the sandbox
# (or required by the helm charts). When you bump a chart version,
# update the corresponding entry here AND in values-artifactory.yaml.
# -----------------------------------------------------------------------
$ExternalImages = @(
    # DataHub stack (acryl-datahub chart, sandbox runs v1.6.0)
    @{ src='docker.io/acryldata/datahub-frontend-react:v1.6.0';        dst='acryldata/datahub-frontend-react:v1.6.0' },
    @{ src='docker.io/acryldata/datahub-gms:v1.6.0';                   dst='acryldata/datahub-gms:v1.6.0' },
    @{ src='docker.io/acryldata/datahub-mae-consumer:v1.6.0';          dst='acryldata/datahub-mae-consumer:v1.6.0' },
    @{ src='docker.io/acryldata/datahub-mce-consumer:v1.6.0';          dst='acryldata/datahub-mce-consumer:v1.6.0' },
    @{ src='docker.io/acryldata/datahub-upgrade:v1.6.0';               dst='acryldata/datahub-upgrade:v1.6.0' },
    @{ src='docker.io/acryldata/datahub-elasticsearch-setup:v1.6.0';   dst='acryldata/datahub-elasticsearch-setup:v1.6.0' },
    @{ src='docker.io/acryldata/datahub-kafka-setup:v1.2.0.1';         dst='acryldata/datahub-kafka-setup:v1.2.0.1' },
    @{ src='docker.io/acryldata/datahub-postgres-setup:v1.6.0';        dst='acryldata/datahub-postgres-setup:v1.6.0' },
    @{ src='docker.io/acryldata/datahub-system-update:v1.6.0';         dst='acryldata/datahub-system-update:v1.6.0' },

    # Backing search / streaming for DataHub. OpenSearch downgraded to
    # 2.18.0 because 3.x is incompatible with DataHub v1.6 (sandbox
    # session 2026-06-02 confirmed).
    @{ src='opensearchproject/opensearch:2.18.0';                      dst='opensearchproject/opensearch:2.18.0' },
    @{ src='docker.redpanda.com/redpandadata/redpanda:v24.3.1';        dst='redpandadata/redpanda:v24.3.1' },
    @{ src='clickhouse/clickhouse-server:24.8';                        dst='clickhouse/clickhouse-server:24.8' },

    # Identity, durable execution, ontology graph, vector store,
    # ontology triple store, FGA authorization.
    # ------------------------------------------------------------------
    # All tags below are pinned to the EXACT versions running in our
    # sandbox cluster at the time of validation (2026-06-19). Floating
    # tags like :latest or :main-stable are intentionally avoided so
    # the work cluster gets a byte-identical environment to what was
    # tested. To roll a new version: bump here, redeploy sandbox
    # against that tag, validate, then redeploy work.
    # ------------------------------------------------------------------
    @{ src='quay.io/keycloak/keycloak:26.6.4';                         dst='keycloak/keycloak:26.6.4' },
    @{ src='docker.io/restatedev/restate:1.6.2';                       dst='restatedev/restate:1.6.2' },
    @{ src='neo4j:5.26.0';                                             dst='library/neo4j:5.26.0' },
    @{ src='semitechnologies/weaviate:1.27.0';                         dst='semitechnologies/weaviate:1.27.0' },
    @{ src='secoresearch/fuseki:5.5.0';                                dst='secoresearch/fuseki:5.5.0' },
    @{ src='ghcr.io/aserto-dev/topaz:0.33.13';                         dst='aserto-dev/topaz:0.33.13' },

    # ------------------------------------------------------------------
    # Hop 3 — Electric SQL streaming substrate for cortex-ui's
    # artifact projection. The chart's `electric.enabled=true` brings
    # up `iagent-electric` (this image) + `iagent-projector` (which
    # reuses the cortex-bff image, see $IagentImages above — the
    # projector entrypoint runs cortex-bff's projector subcommand
    # against the dedicated `iagent-postgresql` Postgres with
    # `wal_level=logical` for the logical-replication slot Electric
    # streams). The Postgres image itself is the standard
    # `postgres:16` already in the list below — Electric requires
    # logical replication which is a runtime config flag, not a
    # custom image.
    # ------------------------------------------------------------------
    @{ src='electricsql/electric:1.0.13';                              dst='electricsql/electric:1.0.13' },

    # LLM gateway. Optional in the iagent helm chart (litellm.enabled,
    # default false). When turned on, fronts Ollama / vLLM / OpenAI /
    # OpenRouter behind a single OpenAI-compatible /v1 endpoint so the
    # fleet's smolagents / BAML / embed.py / mem0 paths all talk one
    # protocol. Pinned to v1.89.2 — the version validated end-to-end in
    # sandbox (matrix 23/23 + mem0 round-trip + cortex-bff). The chart
    # default litellm.image.tag should be updated alongside this pin.
    @{ src='ghcr.io/berriai/litellm:v1.89.2';                          dst='berriai/litellm:v1.89.2' },

    # Persistent state (deployed by the iagent chart as third-party
    # sidecars to engines that need them — clickhouse for analytics,
    # minio for object store, redis for cache).
    @{ src='postgres:16';                                              dst='library/postgres:16' },
    # postgres:15-alpine — the throwaway psql CLIENT (utilImages.postgresClient:
    # db-init wait-for-db/apply-schema + electric postgres-client). The LIVE sandbox
    # runs 15-alpine for this; kept distinct from the SERVER so work == sandbox.
    @{ src='postgres:15-alpine';                                       dst='library/postgres:15-alpine' },
    # bitnami/postgresql:17.5.0-debian-12-r2 — the bundled Postgres SERVER at work
    # (postgresql.imageStyle=bitnami). Distinct flavor from the official client above:
    # POSTGRESQL_* env, /bitnami/postgresql data dir, wal_level via env. Validated on
    # sandbox before pinning (major-version + flavor = regression-gate boundary).
    # SOURCE = bitnamiLEGACY: after Bitnami's 2025-08 Docker Hub migration, the free
    # Debian tags moved to docker.io/bitnamilegacy/* (read-only archive; bitnami/* now
    # carries only Secure Images / :latest). This exact -r2 tag exists ONLY at
    # bitnamilegacy now. Dest keeps the bitnami/ path so the chart's
    # repository=bitnami/postgresql resolves in Artifactory. Once mirrored it's frozen
    # (airgapped work is insulated from bitnamilegacy later disappearing). DEPRECATION
    # RISK: bitnamilegacy gets no security updates — plan a move to Bitnami Secure
    # Images (subscription) or the official library/postgres (chart supports both).
    @{ src='docker.io/bitnamilegacy/postgresql:17.5.0-debian-12-r2';   dst='bitnami/postgresql:17.5.0-debian-12-r2' },
    @{ src='redis:7-alpine';                                           dst='library/redis:7-alpine' },
    @{ src='minio/minio:RELEASE.2025-09-07T16-13-09Z';                 dst='minio/minio:RELEASE.2025-09-07T16-13-09Z' },
    # minio/mc — MinIO client, used by the helm chart's pre-install/pre-
    # upgrade hook (minio-bucket-init-job.yaml) to `mc mb` any buckets
    # declared in `minioBucketInit.buckets`. Version-align with the
    # server release above so client and server speak the same
    # protocol version.
    @{ src='minio/mc:RELEASE.2025-08-13T08-35-41Z';                    dst='minio/mc:RELEASE.2025-08-13T08-35-41Z' },

    # Utility / sidecar. python is the runtime image for the
    # domain-broker pod (config-driven, not a custom CI image).
    # curl + busybox used by init containers (wait-for-services, etc.).
    @{ src='curlimages/curl:8.11.0';                                   dst='curlimages/curl:8.11.0' },
    @{ src='busybox:1.37.0';                                           dst='library/busybox:1.37.0' },
    @{ src='python:3.12-slim';                                         dst='library/python:3.12-slim' },

    # alpine/git — the topaz-seed CronJob's clone initContainer
    # (topazSeed.policySource.type=git, chart >= 0.3.11): pulls the
    # private policy repo's HEAD each schedule tick. Pin matches the
    # chart default topazSeed.policySource.git.image. Only exercised
    # when git-mode policy seeding is enabled; the work overlay must
    # point topazSeed.policySource.git.image at this mirrored path
    # (<RepoBase>/alpine/git:v2.45.2) or the seed pod ImagePullBackOffs
    # before it ever clones.
    @{ src='alpine/git:v2.45.2';                                       dst='alpine/git:v2.45.2' }
)

$Images = $IagentImages
if ($IncludeExternal) {
    $Images = $Images + $ExternalImages
}

# -----------------------------------------------------------------------
# Strip the @digest or :tag suffix from an image reference, leaving the
# repository.
# -----------------------------------------------------------------------
function Get-RepoOnly {
    param([string]$Ref)
    return (($Ref -replace '@.*$', '') -replace ':[^:/]+$', '')
}

# The tag of a reference, or '' if it has none (bare repo or @digest).
function Get-TagOf {
    param([string]$Ref)
    if ($Ref -match '@') { return '' }
    if ($Ref -match ':([^:/]+)$') { return $Matches[1] }
    return ''
}

# True when a reference pins nothing: no tag and no digest (a registry reads
# that as the moving default tag), or the moving tag spelled out.
function Test-Floating {
    param([string]$Ref)
    if ($Ref -match '@sha256:[0-9a-f]{64}$') { return $false }
    return (Get-TagOf $Ref) -in @('', 'latest')
}

# -----------------------------------------------------------------------
# The repository as the release file keys it: registry host included,
# Docker Hub's implicit docker.io/ and library/ written out.
# -----------------------------------------------------------------------
function Get-CanonicalRepo {
    param([string]$Ref)
    $repo  = Get-RepoOnly $Ref
    $first = $repo.Split('/')[0]
    if ($repo.Contains('/') -and ($first -match '[.:]' -or $first -eq 'localhost')) { return $repo }
    if ($repo.Contains('/')) { return "docker.io/$repo" }
    return "docker.io/library/$repo"
}

# -----------------------------------------------------------------------
# -Release: replace each row the release carries with a by-digest row.
# -----------------------------------------------------------------------
$ReleaseMap = [ordered]@{}
if ($Release) {
    if (-not $ReleaseValues) {
        $relDir = Join-Path ([IO.Path]::GetTempPath()) "ia-release-$Release"
        New-Item -ItemType Directory -Force $relDir | Out-Null
        $ReleaseValues = Join-Path $relDir "values-release-$Release.yaml"
        $relUrl = "https://github.com/edgy-solutions/invincible-agent/releases/download/invincible-agent-$Release/values-release-$Release.yaml"
        # Windows PowerShell 5.1 may not offer TLS 1.2 by default; GitHub requires it.
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        try {
            Invoke-WebRequest -Uri $relUrl -OutFile $ReleaseValues -UseBasicParsing
        } catch {
            Write-Host "ERROR: could not download $relUrl ($($_.Exception.Message))." -ForegroundColor Red
            Write-Host "Does release invincible-agent-$Release exist? Or download the file another way and pass -ReleaseValues." -ForegroundColor Yellow
            exit 1
        }
    }
    $relText = Get-Content -Raw -Encoding UTF8 $ReleaseValues
    if ($relText -notmatch "Chart version $([regex]::Escape($Release)),") {
        Write-Host "ERROR: $ReleaseValues is not chart $Release's release file (no 'Chart version $Release,' line)." -ForegroundColor Red
        exit 1
    }
    $relDigests = [ordered]@{}
    foreach ($m in [regex]::Matches($relText, '(?m)^\s+"([^"]+)":\s*"(sha256:[0-9a-f]{64})"\s*$')) {
        $relDigests[$m.Groups[1].Value] = $m.Groups[2].Value
    }
    if ($relDigests.Count -eq 0) {
        Write-Host "ERROR: no global.imageDigests rows in $ReleaseValues." -ForegroundColor Red
        exit 1
    }

    $byDigest = @()
    $byTag    = @()
    $unpinned = @()
    $taken    = @{}
    foreach ($group in @(@{ rows = $IagentImages; on = $true; iagent = $true }, @{ rows = $ExternalImages; on = [bool]$IncludeExternal; iagent = $false })) {
        foreach ($img in $group.rows) {
            $repo = Get-CanonicalRepo $img.src
            if ($relDigests.Contains($repo) -and -not $taken[$repo]) {
                $taken[$repo] = $true
                $dstRepo = Get-RepoOnly $img.dst
                if ($group.iagent) {
                    $dstTag = $Release
                } else {
                    $dstTag = $img.dst.Substring($dstRepo.Length + 1)
                }
                $byDigest += @{ src = "$repo@$($relDigests[$repo])"; dst = "${dstRepo}:$dstTag"; release = $true }
            } elseif ($group.iagent) {
                $unpinned += $repo
            } elseif ($group.on) {
                $byTag += $img
            }
        }
    }
    if ($unpinned.Count -gt 0) {
        if ($SkipUnpinned) {
            foreach ($u in $unpinned) {
                Write-Host "WARNING: $u has no digest in release $Release; skipped (-SkipUnpinned), nothing copied for it" -ForegroundColor Yellow
            }
        } else {
            foreach ($u in $unpinned) {
                Write-Host "ERROR: $u has no digest in release $Release; refusing to copy it by tag" -ForegroundColor Red
            }
            Write-Host "Nothing was copied. Remove the row, or pass -SkipUnpinned to drop it." -ForegroundColor Yellow
            exit 1
        }
    }
    if ($IncludeExternal) {
        foreach ($img in $ExternalImages) {
            if ((Test-Floating $img.src) -or (Test-Floating $img.dst)) {
                Write-Host "ERROR: external row $($img.src) -> $($img.dst) has no tag or digest, or uses the latest tag; pin it" -ForegroundColor Red
                exit 1
            }
        }
    }
    foreach ($repo in $relDigests.Keys) {
        if ($taken[$repo]) { continue }
        $dstRepo = $repo.Substring($repo.IndexOf('/') + 1)
        Write-Host "NOTE: $repo is in release $Release but has no row in this script; mirroring it to ${dstRepo}:$Release" -ForegroundColor Yellow
        $byDigest += @{ src = "$repo@$($relDigests[$repo])"; dst = "${dstRepo}:$Release"; release = $true }
    }
    Write-Host "Release ${Release}: $($byDigest.Count) images by digest from $ReleaseValues, $($byTag.Count) more by tag" -ForegroundColor Cyan
    $Images = $byDigest + $byTag
}

# Final guard: no planned image may be written to, or read from, :latest,
# and a reference with neither a tag nor a digest is the same thing unsaid.
$latestHits = @()
foreach ($img in $Images) {
    if (Test-Floating $img.dst) { $latestHits += "dst $($img.dst)" }
    if (Test-Floating $img.src) { $latestHits += "src $($img.src)" }
}
if ($latestHits.Count -gt 0) {
    foreach ($h in $latestHits) { Write-Host "ERROR: planned image uses latest, or has no tag or digest: $h" -ForegroundColor Red }
    Write-Host "Nothing was copied." -ForegroundColor Yellow
    exit 1
}

if ($PlanOnly) {
    foreach ($img in $Images) {
        $isRel = [bool]$img.release
        $o = [ordered]@{ src = $img.src; dst = $img.dst; release = $isRel }
        Write-Output (ConvertTo-Json -InputObject $o -Compress)
    }
    exit 0
}

# -----------------------------------------------------------------------
# Resolve a reference to the digest we WANT the destination to point at.
# For multi-arch sources, this is the platform-specific child digest (the
# same value Copy-WithBuildx uses as the source-by-digest ref).
# For single-arch sources, it's the manifest's own digest.
# Returns $null on failure — caller treats null as "destination absent /
# can't verify, just mirror" (the NEW path).
# -----------------------------------------------------------------------
function Resolve-DesiredDigest {
    param([string]$Ref, [string]$Platform)

    # Relax $ErrorActionPreference inside this function. The script-wide
    # 'Stop' policy turns the stderr `2>$null` redirection below into a
    # terminating error on PowerShell 5.1: when a native exe like
    # `docker buildx imagetools inspect` writes to stderr (e.g. "image not
    # found" on a never-mirrored destination tag), PS wraps each stderr line
    # in a NativeCommandError ErrorRecord. With Stop, that ErrorRecord
    # terminates BEFORE we get to the `if ($LASTEXITCODE -ne 0)` null-
    # return below; the outer try/catch in the main loop then treats the
    # SOURCE image as FAILED instead of recognizing the destination is
    # simply absent (NEW path), and a first-time mirror of a fresh
    # destination tag never happens. Restoring 'Continue' locally lets the
    # exit-code check do its job.
    $ErrorActionPreference = 'Continue'

    if ($Method -eq 'crane') {
        $out = & crane digest --platform $Platform $Ref 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return $out.Trim() }
        return $null
    }

    # buildx path
    $plat  = $Platform -split '/'
    $os    = $plat[0]
    $arch  = $plat[1]

    $rawLines = & docker buildx imagetools inspect $Ref --raw 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    $manifest = ($rawLines -join "`n") | ConvertFrom-Json

    if ($manifest.manifests) {
        $child = $manifest.manifests | Where-Object {
            $_.platform.os -eq $os -and $_.platform.architecture -eq $arch
        } | Select-Object -First 1
        if (-not $child) { return $null }
        return $child.digest
    }

    $top = & docker buildx imagetools inspect $Ref --format '{{.Manifest.Digest}}' 2>$null
    if ($LASTEXITCODE -eq 0 -and $top) {
        return $top.Trim()
    }
    return $null
}

# -----------------------------------------------------------------------
# buildx engine: inspect the source, resolve the <Platform> child by
# digest, copy ONLY that child via 'imagetools create'. Drops the
# provenance attestation (it is a different, unreferenced child).
# -----------------------------------------------------------------------
function Copy-WithBuildx {
    param([string]$Src, [string]$Dst, [string]$Platform, [string]$SrcDigest)

    if ($SrcDigest) {
        $srcByDigest = (Get-RepoOnly $Src) + '@' + $SrcDigest
        if ($DryRun) {
            Write-Host "[dry-run] docker buildx imagetools create --tag $Dst $srcByDigest" -ForegroundColor Yellow
        } else {
            & docker buildx imagetools create --tag $Dst $srcByDigest
            if ($LASTEXITCODE -ne 0) { throw "buildx create failed for $Dst" }
        }
        return
    }

    if ($DryRun) {
        Write-Host "[dry-run] docker buildx imagetools create --tag $Dst $Src" -ForegroundColor Yellow
    } else {
        & docker buildx imagetools create --tag $Dst $Src
        if ($LASTEXITCODE -ne 0) { throw "buildx create failed for $Dst" }
    }
}

# -----------------------------------------------------------------------
# crane engine: one-shot registry-to-registry copy with --platform.
# -----------------------------------------------------------------------
function Copy-WithCrane {
    param([string]$Src, [string]$Dst, [string]$Platform)
    if ($DryRun) {
        Write-Host "[dry-run] crane copy --platform $Platform $Src $Dst" -ForegroundColor Yellow
    } else {
        & crane copy --platform $Platform $Src $Dst
        if ($LASTEXITCODE -ne 0) { throw "crane copy failed for $Dst" }
    }
}

Write-Host "Mirroring $($Images.Count) images to $RepoBase" -ForegroundColor Cyan
Write-Host "Method: $Method   Platform: $Platform   IncludeExternal: $IncludeExternal" -ForegroundColor Cyan
Write-Host ""

$failed     = @()
$mirrored   = @()
$unchanged  = @()

foreach ($img in $Images) {
    $src = $img.src
    $dst = "$RepoBase/$($img.dst)"

    Write-Host "==> $src" -ForegroundColor Green
    Write-Host "    -> $dst"

    try {
        $srcDigest = Resolve-DesiredDigest -Ref $src -Platform $Platform
        if (-not $srcDigest) {
            throw "could not resolve source digest for $src (image missing / not logged in?)"
        }
        $dstDigest = Resolve-DesiredDigest -Ref $dst -Platform $Platform

        if ($dstDigest -eq $srcDigest) {
            Write-Host "    UNCHANGED: destination already at $srcDigest" -ForegroundColor DarkGray
            $unchanged += $src
            if ($img.release) { $ReleaseMap["$RepoBase/$(Get-RepoOnly $img.dst)"] = $srcDigest }
            Write-Host ""
            continue
        }

        if ($dstDigest) {
            Write-Host "    UPDATE  src=$srcDigest" -ForegroundColor Yellow
            Write-Host "            dst=$dstDigest (will be replaced)" -ForegroundColor Yellow
        } else {
            Write-Host "    NEW     src=$srcDigest (destination tag absent)" -ForegroundColor Yellow
        }

        if ($Method -eq 'crane') {
            Copy-WithCrane  -Src $src -Dst $dst -Platform $Platform
        } else {
            Copy-WithBuildx -Src $src -Dst $dst -Platform $Platform -SrcDigest $srcDigest
        }
        if ($img.release) {
            if (-not $DryRun) {
                $gotDigest = Resolve-DesiredDigest -Ref $dst -Platform $Platform
                if ($gotDigest -ne $srcDigest) {
                    throw "read-back: $dst is at '$gotDigest', expected $srcDigest"
                }
                Write-Host "    READ BACK: $dst = $srcDigest" -ForegroundColor DarkGray
            }
            $ReleaseMap["$RepoBase/$(Get-RepoOnly $img.dst)"] = $srcDigest
        }
        $mirrored += $src
    } catch {
        Write-Host "    FAILED: $_" -ForegroundColor Red
        $failed += $src
    }
    Write-Host ""
}

Write-Host ""
Write-Host "Summary:" -ForegroundColor Cyan
Write-Host ("  unchanged : {0,3}" -f $unchanged.Count) -ForegroundColor DarkGray
Write-Host ("  mirrored  : {0,3}" -f $mirrored.Count)  -ForegroundColor Green
$failColor = if ($failed.Count -gt 0) { 'Red' } else { 'DarkGray' }
Write-Host ("  failed    : {0,3}" -f $failed.Count)    -ForegroundColor $failColor
Write-Host ""

if ($mirrored.Count -gt 0) {
    Write-Host "Newly mirrored / updated images:" -ForegroundColor Green
    $mirrored | ForEach-Object { Write-Host "  + $_" -ForegroundColor Green }
    Write-Host ""
}

if ($failed.Count -gt 0) {
    Write-Host "Failed images:" -ForegroundColor Red
    $failed | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    if ($Release) { Write-Host "No digest map written: a failed image would leave a key without its image." -ForegroundColor Red }
    exit 1
}

if ($Release) {
    if (-not $DigestsOut) {
        $DigestsOut = if ($DryRun) { "values-artifactory-digests-$Release.dry-run.yaml" } else { "values-artifactory-digests-$Release.yaml" }
    }
    $lines = @(
        "# values-artifactory-digests-$Release.yaml -- written by scripts/mirror-to-artifactory.ps1 -Release $Release.",
        "# Each digest is the $Platform child of the digest values-release-$Release.yaml records, as $RepoBase holds it.",
        $(if ($DryRun) { "# DRY RUN: nothing was copied or read back." } else { "# Every row was read back from $RepoBase after the copy." }),
        "global:",
        "  imageDigests:"
    )
    foreach ($key in ($ReleaseMap.Keys | Sort-Object)) { $lines += "    `"$key`": `"$($ReleaseMap[$key])`"" }
    $outPath = if ([IO.Path]::IsPathRooted($DigestsOut)) { $DigestsOut } else { Join-Path (Get-Location) $DigestsOut }
    [IO.File]::WriteAllLines($outPath, $lines)
    Write-Host "Wrote $outPath ($($ReleaseMap.Count) digests). Pass it after your Artifactory overlay, then pipe the" -ForegroundColor Cyan
    Write-Host "render through scripts/seal_image_digests.py: any image it lists is a key that missed." -ForegroundColor Cyan
    Write-Host ""
}

if ($mirrored.Count -eq 0) {
    Write-Host "All images already up to date at $RepoBase -- no bytes transferred." -ForegroundColor Cyan
} else {
    Write-Host "Mirror complete: $($mirrored.Count) updated, $($unchanged.Count) skipped." -ForegroundColor Cyan
}
Write-Host ""
Write-Host "Next step: substitute the source registries in your" -ForegroundColor White
Write-Host "values-artifactory.yaml overlay with ${RepoBase}, then helm upgrade." -ForegroundColor White
Write-Host ""
Write-Host "Re-run periodically with the default flags (no -IncludeExternal) to" -ForegroundColor White
Write-Host "pick up new CI builds of the iagent / cortex-ui images. Re-run with" -ForegroundColor White
Write-Host "-IncludeExternal when bumping chart versions for datahub, opensearch," -ForegroundColor White
Write-Host "redpanda, keycloak, etc." -ForegroundColor White
# Failures exit 1 above. Without this the script's status is whatever the
# last native command left in $LASTEXITCODE (e.g. the absent-destination
# lookup of a NEW image), so a clean run could report failure.
exit 0
