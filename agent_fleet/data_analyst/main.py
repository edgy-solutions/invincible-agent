import asyncio
import json
import os
from contextlib import asynccontextmanager

import duckdb
import polars as pl
import restate

#: Ceiling on SOURCE-TABLE size, counted in CELLS (rows x columns) rather than
#: rows, because the memory a load costs is a property of the TABLE's shape and
#: not of the question asked. A row-only cap leaves the next WIDER table finding
#: the same cliff — the same reason raising the container's memory limit only
#: moves it. 40M cells is roughly a 2M-row x 20-column table, comfortably under
#: the 2Gi container limit with room for the query's own working set.
#:
#: Tunable per deployment, but note that raising it is a MITIGATION: it buys
#: headroom and moves the cliff. The removal is aggregating at the source.
_MAX_SOURCE_CELLS = int(os.getenv("DA_MAX_SOURCE_CELLS", "40000000"))

#: Ceiling on the RETURNED RESULT, counted in BYTES of serialised JSON.
#:
#: A DIFFERENT UNIT ON PURPOSE. The gate above counts CELLS because its
#: constraint is RAM, and memory is a property of a table's width x length.
#: This result never has to fit in RAM — it is serialised, printed, and becomes
#: the CodeAgent's OBSERVATION, i.e. part of the next model prompt. Its binding
#: constraint is the CONTEXT WINDOW, measured in tokens and approximated by
#: bytes. Those two ceilings DO NOT CONVERT INTO EACH OTHER, and passing one
#: says nothing about the other:
#:
#:     SELECT company, ARRAY_AGG(DISTINCT cage_code) ... GROUP BY company
#:
#: over a 500k-row x 2-col source (1M cells, PASSES) returns 200 rows x 2 cols
#: — 400 CELLS, which passes any cell gate by five orders of magnitude — and
#: serialises to 4.0 MB, about a million tokens. Measured, not argued:
#: `test_the_cell_gates_BOTH_pass_while_the_payload_is_megabytes`. The row
#: COUNT collapses under the GROUP BY; the DATA VOLUME does not. Bounding this
#: side in cells would be the RAM mistake relocated one stage downstream.
#:
#: THE DEFAULT'S DERIVATION: at roughly 4 bytes/token, 256 kB is ~64k tokens —
#: about half a 128k-token window, leaving the other half for the system
#: prompt, the task, prior steps and the model's own output. Tunable, but note
#: that raising it is the same MITIGATION the source gate warns about: it buys
#: headroom and moves the cliff. The removal is aggregating at the source.
_MAX_RESULT_BYTES = int(os.getenv("DA_MAX_RESULT_BYTES", "256000"))

#: Ceiling on the AGENT STEP, counted in SECONDS of wall clock.
#:
#: The third unit on the same path. `agent.run` had no bound at all: a publog
#: question that OOMed at 2Gi stopped OOMing at 16Gi and instead ran 12+
#: minutes, returning an EMPTY card while the run was still going. Raising the
#: memory limit did not fix the question — it converted a fast, loud failure
#: into a slow, silent one. A bound here makes the slow case fail as a RESULT
#: ("I could not analyse that in time") before any infrastructure aborts it,
#: which is the same side of the line the `except` in `run_agent` already
#: argues for.
#:
#: 300s is comfortably above a normal multi-step run (tens of seconds to a
#: couple of minutes on a slow Ollama backend) and well under the 12 minutes
#: observed. NOTE THE INTERACTION with Restate's own inactivity default: if the
#: framework aborts and retries a long `ctx.run` first, this timeout never
#: fires. That is why the retry question is filed to be MEASURED rather than
#: assumed — see docs/proposals/bounding-the-answer-not-just-the-source.md §4.
_AGENT_TIMEOUT_S = float(os.getenv("DA_AGENT_TIMEOUT_S", "300"))
from fastapi import FastAPI, Request
from restate import Context, Service
from smolagents import CodeAgent, tool

# Engine self-registration for the predicate-graph routing layer
# (iagent ADR-0004 Step D.1). Opt-in via MESH_REGISTER_ON_STARTUP.
try:
    from utils.mesh_registration import engine_mint, register_engine_to_mesh
except ImportError:
    from agent_fleet.utils.mesh_registration import engine_mint, register_engine_to_mesh
# RETIRED (2026-08-07): the `require_topaz_auth_decorator` import stood here, imported and
# never applied — this module was the ONLY consumer, and the handler note below already
# recorded that the decorator had been removed from it. An import with no call site is the
# "importable-but-unapplied" species the endpoint-gating manifest names: it reads as coverage
# to grep and to a reviewer, and gates nothing.
#
# It is not merely unapplied but UNSOUND, which is why it is deleted rather than wired up:
# `core/authz.py` decoded the bearer with `verify_signature=False`, deferring to "the API
# Gateway/BFF" — security assumed at a boundary this process does not control. Flipping
# ENABLE_AGENTIC_AUTH would have made it accept any FORGED token carrying a `sub` and then ask
# Topaz about that unauthenticated identity, turning the flag into a false sense of enforcement.
#
# Inbound verification now lives in ONE implementation: iagent_mesh.transport_auth, applied as
# an app-level FastAPI dependency (see this module's FastAPI construction), which validates
# credential CONTENT against Keycloak's JWKS instead of trusting a perimeter.
# Shared smolagents model factory — honors SMOLAGENTS_PROVIDER/SMOLAGENTS_MODEL/OLLAMA_BASE_URL.
# Avoids the hardcoded gpt-4o-mini that this engine had before.
try:
    from agent_fleet.llm_utils import get_smolagent_model
except ImportError:
    from llm_utils import get_smolagent_model

# Telemetry (ADR-0038): join Engine D's work to the caller's trace via observed_trace
# (the X-Trace-Id seed goes through trace_id_for: a 32-hex id is used verbatim, anything else
# is hashed). telemetry.py is at /app in the fleet image; guarded so
# the engine runs identically when the shim/leaf is absent (no-op).
try:
    # `observed_trace` is retained for reference/compat; D's handler now uses the REPLAY-SAFE
    # boundary trio instead (mint ids inside ctx.run -> non-recording ambient parent -> emit from
    # its own ctx.run). See the PLACEMENT MARKER in baml_shared/telemetry.py, which named D as the
    # known future adopter of exactly this shape.
    from telemetry import (  # type: ignore[no-redef]
        observed_trace, MAPPING, build_trace_values,
        mint_boundary_ids, boundary_parent, emit_boundary, emit_misses,
    )
except Exception:  # pragma: no cover — telemetry never load-bearing
    from contextlib import contextmanager as _cm

    @_cm
    def observed_trace(*_a, **_k):  # type: ignore[misc]
        yield

    def build_trace_values(**_k):  # type: ignore[misc]
        return {}

    MAPPING = None

    def emit_misses():  # type: ignore[misc]  # None = no leaf, nothing emitted, nothing missed
        return None

    # Fail-soft fallbacks with the SAME shapes the real primitives return, so the handler's
    # control flow is identical whether telemetry is present or absent. `mint_boundary_ids` must
    # still yield a dict (it is journaled), and `boundary_parent` must still yield a timing dict.
    def mint_boundary_ids(*_a, **_k):  # type: ignore[misc]
        return {"trace_id": None, "span_id": None}

    @_cm
    def boundary_parent(_ids, *, mapping=None, values=None):  # type: ignore[misc]
        yield {"started_at": None, "ended_at": None}

    def emit_boundary(*_a, **_k):  # type: ignore[misc]
        return None

try:
    from dag_tools.cortex_data.client import CortexDataClient
except ImportError:
    # Fallback for some container layouts
    try:
        from cortex_data.client import CortexDataClient
    except ImportError:
        # Fallback for package-based install
        try:
            import dag_tools.cortex_data.client as cortex_client
            CortexDataClient = cortex_client.CortexDataClient
        except ImportError:
            raise

# Engine DA's lifespan registers it as a predicate in the mesh routing graph.
# Engine DA generates and executes SQL via smolagents over DataHub assets;
# returns a structured dataset analysis report.
@asynccontextmanager
async def lifespan(app: FastAPI):
    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-data-analyst", secret_env="CORTEX_CLIENT_SECRET"),
        name="engine_da_data_analyst",
        description=(
            "Data analysis engine. Executes SQL or Polars expressions over "
            "the actual ROWS of a SPECIFIC dataset whose URN is already "
            "known. Reads via CortexDataClient with Topaz row/column "
            "policies enforced. REQUIRES the caller to supply a URN — does "
            "NOT discover or search the catalog. For catalog Q&A "
            "(ownership, lineage, freshness, schema) use the metadata "
            "analysis engine instead. See ADR-0014."
        ),
        verb="mesh:analyzeDataset",
        capability="data-analysis",
        input_uri="http://invincible-agent/idp#Dataset",
        output_uri="http://invincible-agent/mesh#DatasetAnalysisReport",
        verb_synonyms=[
            "execute SQL on", "run SQL against urn",
            "aggregate rows", "sum revenue from",
            "top customers by", "filter rows where",
            "calculate from data", "row-level analytics",
            "compute over dataset",
        ],
        endpoint_url=os.getenv(
            "ENGINE_DA_PUBLIC_URL",
            "http://iagent-data-analyst:8089/analyze_data",
        ),
        owner_persona="DATA_STEWARD",
        # Per ADR-0009: DA is no longer a special case routed by an
        # `if domain == "DATA_ENGINEERING"` switch — it's a normal
        # domain citizen that registers the domains it serves.
        domains=["DATA_ENGINEERING"],
        cost_class="slow",
    )
    yield


# Initialize FastAPI
from fastapi import Depends
# TRANSPORT AUTH (OBSERVE). One implementation, from the mesh membership package: validate
# whatever arrives, log the caller posture per request, REFUSE NOTHING until
# REQUIRE_TRANSPORT_AUTH flips. The announcement is the pre-positioned string the contract
# phase's fresh-deploy test asserts against — an engine that takes the dependency but loses
# the announcement has a real posture the gauge cannot read.
from iagent_mesh.transport_auth import announce as _announce_transport_auth
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth
from iagent_mesh.transport_auth import verify_bearer as _verify_bearer
_announce_transport_auth(component="engine-da")
app = FastAPI(
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("engine-da"))], lifespan=lifespan)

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
_mount_version(app, "engine-da")


# Define the Restate Service
try:  # pragma: no cover - import path differs by runtime
    from utils.restate_run_limit import (
        RunGivenUp, RunSettings, add_cancel_handler, begin_run, run_engine)
except ImportError:  # pragma: no cover
    from agent_fleet.utils.restate_run_limit import (
        RunGivenUp, RunSettings, add_cancel_handler, begin_run, run_engine)

try:  # pragma: no cover - import path differs by runtime
    from utils.prompt_ceiling import OUTCOME as PROMPT_OVER_CEILING, PromptCeiling, PromptOverCeiling, ceiling_from_env, refusal_body
    from utils.model_generations import record_agent_model
except ImportError:  # pragma: no cover
    from agent_fleet.utils.prompt_ceiling import OUTCOME as PROMPT_OVER_CEILING, PromptCeiling, PromptOverCeiling, ceiling_from_env, refusal_body
    from agent_fleet.utils.model_generations import record_agent_model

#: Read once, so a bad value stops the engine here rather than a run later.
PROMPT_CEILING_CHARS = ceiling_from_env("DA")
# The supervisor waits 1800 s for a specialist.
RUN_SETTINGS = RunSettings.from_env(default_limit_s=1800)
data_analyst_service = Service("DataAnalystService", **RUN_SETTINGS.service_options())
add_cancel_handler(data_analyst_service)

# ---------------------------------------------------------------------------
# REPLAY-SEAL SCAFFOLDING (env-gated, default 0 = no-op; never fires in normal operation)
# ---------------------------------------------------------------------------
# Same shape as ``dispatch_driver``'s ``PCN_SEAL_PAUSE_AFTER_*``: durable-execution behaviour is
# only observable across a REPLAY, and a replay has to be manufactured on purpose or the seal will
# never run.
#
# WHY A DELIBERATE FAILURE AND NOT A POD KILL — measured, not assumed (2026-08-05). The obvious
# manufacture is to delete the pod mid-handler. Restate does retry (witnessed: a handler killed at
# t=5s returned 200 after 30.6s total), but the FIRST attempt's evidence dies with it: the OTel
# batch exporter had not flushed, so the killed execution's boundary span never reached Langfuse
# and the trace showed ONE span for TWO executions. **The instrument shared a fate with the thing
# being killed** — it undercounts in exactly the scenario it exists to measure.
#
# Failing after the work instead keeps the process alive, so every counter (stdout, the exporter,
# the journal) survives and reports honestly. It is also deterministic: no timing race against a
# variable-length LLM round-trip.
#
# The failure is a PLAIN exception, deliberately NOT a TerminalError — Restate must RETRY it, which
# is the whole point. The budget is per-process, so attempt 1 fails and attempt 2 completes; a
# fresh pod resets it, which bounds the blast radius to one extra execution per pod.
_SEAL_FAIL_AFTER_WORK = int(os.getenv("DA_SEAL_FAIL_AFTER_WORK", "0") or 0)
_seal_failures_used = 0

# THE ENGINE-DA OUTCOME VOCABULARY (2026-08-15) lives in a dep-free sibling so the rule can be
# unit-pinned without the FastAPI / Restate / smolagents import chain — same split, and the
# same reason, as the presentation agent's `chart_normalizer`. Flatten-aware import: the engine
# image runs with this directory on sys.path, the test suite imports from the repo root.
try:
    from outcome import (  # type: ignore[no-redef]
        OUTCOME_ANSWERED, OUTCOME_ERROR, OUTCOME_UNGROUNDED,
        classify_outcome as _classify_outcome_pure,
        build_envelope as _build_envelope,
    )
except ImportError:
    from agent_fleet.data_analyst.outcome import (
        OUTCOME_ANSWERED, OUTCOME_ERROR, OUTCOME_UNGROUNDED,
        classify_outcome as _classify_outcome_pure,
        build_envelope as _build_envelope,
    )

# Whom a run reads as (`acting_person.py`, dep-free for the same reason).
try:
    import acting_person as _acting  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.data_analyst import acting_person as _acting


@app.get("/health")
async def health():
    return {"status": "ok", "telemetry_misses": emit_misses()}


def _is_access_denied(exc: Exception) -> bool:
    """True iff `exc` is a data-plane ACCESS DENIAL (central-gateway can_read
    403) — as opposed to an empty result, a URN-not-found, a data-plane
    outage, or a code fumble. Keyed on the gate's SPECIFIC 403 so the UI
    surfaces 'request access' ONLY for real authorization denials, never for
    fumbles/empties (a fumble isn't fixed by requesting access)."""
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "status_code", None) == 403:
        return True
    s = str(exc).lower()
    return "403" in s and ("forbidden" in s or "not authorized" in s or "/authorize" in s)


def _access_denied_response(assets: list, subject: str, sources: list) -> dict:
    """The STRUCTURED access-denied engine response (Bug 2). Distinct
    `status` so the pipeline/UI can offer the HITL request-access flow
    (/access_requests) rather than rendering an empty chart that hides the
    denial. Carries the denied asset + the subject the request is filed for."""
    asset = assets[0] if assets else ""
    msg = (
        "Access denied: you are not authorized to read this dataset"
        + (f" ({asset})" if asset else "")
        + ". You can request access."
    )
    return {
        "status": "access_denied",
        "denied_assets": assets,
        "subject": subject or "",
        "message": msg,
        # `data` too, so the existing pipeline (which reads engine_response
        # data) degrades gracefully to the denial text even before the
        # access_denied signal is projected to the UI (Bug 2B/2C).
        "data": msg,
        "sources": sources,
    }


@data_analyst_service.handler()
async def analyze_data(ctx: Context, request: dict) -> dict:
    ctx = begin_run(ctx, request, RUN_SETTINGS)
    # NB: require_topaz_auth_decorator was removed from this handler. It
    # was written for FastAPI (looks for a Request in args/kwargs) and
    # its `*args, **kwargs` wrapper signature blinds Restate's inspect-
    # based handler-arg detection — Restate then calls `func(ctx)` and
    # the handler errors with "missing required positional argument:
    # request". The central-gateway already enforces authz on the data
    # path; engine-side authz can be re-added once the decorator is
    # rewritten to be Restate-compatible.
    user_jwt = None
    # Translates user intent into SQL queries, executes them securely via DuckDB/Polars,
    # and formats the output into UI widgets.
    # Supervisor sends `user_query`; legacy/direct callers send `query`.
    user_query = request.get("user_query") or request.get("query") or "Analyze the data"
    dynamic_schema_map = request.get("dynamic_schema_map", "")
    # The end user's Keycloak sub. The data client carries it through to
    # central-gateway so user-level deny lists / row-level filters apply
    # even though we're using a service-account JWT for the actual call.
    #
    # Both names, and the one on the trace, come from `acting_person`, never straight from the
    # body: it accepts a named person only from that person's own verified token or from the
    # verified supervisor. The verdict is a step of the run, so a retry after the token's expiry
    # reads as the same person.
    async def who_asks() -> dict:
        caller = await asyncio.to_thread(_verify_bearer, _acting.bearer_of(request.get("user_jwt")))
        verdict = _acting.acting_person(caller, request)
        if not verdict["accepted"]:
            print(f"DA_CALLER accepted=False error={verdict['error']} why={verdict['why']}", flush=True)
        return verdict

    _asks = await ctx.run("who-asks", who_asks)
    if not _asks["accepted"]:
        return _acting.answer(_asks)
    originator_sub = _asks["sub"]
    # The end user's authz_id / entitlement key (email in sandbox). The
    # supervisor already sends this as `user_email` (= current_user.authz_id
    # post-consolidation); DA previously DROPPED it. It's the key the
    # email-keyed central-gateway can_read gate needs — threaded to the
    # CortexDataClient below as originator_email → X-Originator-Email.
    originator_email = _asks["email"]

    # Tier-3 fix (2026-06-16): the supervisor now threads the resolved
    # instance URN through to this handler so DA queries the SAME URN
    # that /resolve produced rather than fabricating one from training
    # data or schema-map context.
    #
    # The fabrication bug this closes: previously the supervisor's
    # dispatch payload OMITTED the URN, DA's handler had no field to
    # extract it from, and the prompt told the agent to "call
    # search_datahub" — a tool not in DA's roster. The agent fell back
    # to inventing a URN from training-data plausibility, then queried
    # it, then returned "not found" for a fabricated identifier that
    # never had a chance of matching.
    #
    # The new contract: the supervisor passes the real URN as
    # `resolved_instance_id`. DA presents it explicitly to the agent
    # and instructs query_datahub_asset to use exactly that URN. When
    # no URN was resolved upstream (provenance.instance_resolved=false
    # or /resolve unreachable), DA tells the agent to return honest
    # not-found — NOT to invent one.
    resolved_instance_id = request.get("resolved_instance_id", "")

    # Engine DA's prompt deliberately does NOT inject hardcoded URN hints.
    # Earlier versions had a `sandbox_urn_hints` block enumerating 6 specific
    # URNs (postgres / clickhouse / s3 sales_customers variants) so the
    # smolagent had something to point query_datahub_asset at without
    # hallucinating. That hint set was added during overnight backend-
    # coverage testing — see ADR-0014 for why it has to leave.
    #
    # Once Engine DA was reachable through the predicate router, the
    # hardcoded hints became a context poison: the supervisor routed
    # catalog-Q&A queries to Engine DA on the `mesh:analyzeDataset`
    # verb, and the agent answered "list datasets owned by alice@..."
    # with the hardcoded fixture URNs (which weren't in DataHub at all,
    # and weren't owned by alice). The agent had no way to know the
    # hint block was sandbox scaffolding rather than ground truth.
    #
    # New contract (Tier-3 fix, 2026-06-16): present the resolved URN
    # to the agent and instruct it to use that exact URN, OR — when no
    # URN was resolved upstream — instruct it to return honest
    # not-found. The agent has no path that requires inventing a URN
    # because it has no tool to discover-or-invent identifiers (the
    # search_datahub tool was deliberately not added; see ADR-0014 and
    # the deploy checklist §4 Tier-3 entry).
    if resolved_instance_id:
        asset_discovery_block = (
            f"### Resolved DataHub URN\n"
            f"The DataHub URN for this query has been resolved upstream:\n"
            f"    {resolved_instance_id}\n"
            f"\n"
            f"Call `query_datahub_asset` with this EXACT URN. Do NOT modify, "
            f"substitute, abbreviate, or invent any URN. If this URN is "
            f"unreachable or returns no data, return an honest message "
            f"explaining that — do not try a different URN.\n"
        )
    else:
        asset_discovery_block = (
            f"### No DataHub URN resolved\n"
            f"No DataHub URN was resolved upstream for this query. The "
            f"catalog either does not contain this asset, or the query "
            f"was too ambiguous to ground to a single asset. Return an "
            f"honest message explaining that you cannot ground this "
            f"query to a specific dataset. Do NOT invent or guess a URN. "
            f"Do NOT call `query_datahub_asset` with a fabricated "
            f"identifier.\n"
        )

    augmented_prompt = (
        f"{user_query}\n\n"
        f"### DataHub schema map\n{dynamic_schema_map or '(empty)'}\n\n"
        f"{asset_discovery_block}"
    )

    # Phase 3 source attribution (Engine DA, 2026-06-24). Same closure
    # pattern Engines A / W / E ship. Engine DA's tool surface is a
    # single tool (query_datahub_asset) and the URN is literally a
    # tool argument, so the source-emit is simpler than A's
    # multi-asset matched_assets case — one Source per successful
    # query, dedup by URN.
    sources_collected: list[dict] = []
    sources_seen_uris: set[str] = set()
    # ANSWERED-vs-COULD-NOT-GROUND, tracked SEPARATELY from `sources_collected` because that
    # list records ATTEMPTS, not successes — `_record_query_attempt` fires BEFORE the fetch on
    # purpose, so the SourcesTrail can show "we tried this" when the data plane is unreachable.
    # A non-empty `sources` therefore does NOT mean data came back, and using it as the
    # corroboration signal would call a failed read an answer. Appended only where a query
    # provably returned.
    query_successes: list[dict] = []

    def _label_from_dataset_urn(urn: str) -> str:
        """Pull the friendly dataset name out of a DataHub dataset URN.
        Same convention as the restate_analyst/urn_utils helper
        (the second-to-last comma-separated segment for the
        `urn:li:dataset:(platform,name,env)` shape). Falls back to the
        raw URN when the shape doesn't match.
        """
        if not urn or not urn.startswith("urn:li:dataset:"):
            return urn or ""
        body = urn[len("urn:li:dataset:"):]
        if body.startswith("(") and body.endswith(")"):
            parts = [p.strip() for p in body[1:-1].split(",")]
            if len(parts) >= 2:
                return parts[-2]
        return urn

    def _record_query_attempt(urn: str, sql_query: str) -> None:
        """Record that the agent ATTEMPTED to query this URN. Called
        before the data fetch so the SourcesTrail surfaces what was
        attempted even when CortexDataClient can't reach the
        underlying data (sandbox data plane unavailable, ACL denial,
        URN-but-no-data) — the user sees "we tried this", not silent
        absence.
        """
        if not urn or urn in sources_seen_uris:
            return
        sources_seen_uris.add(urn)
        snippet = sql_query or ""
        if len(snippet) > 240:
            snippet = snippet[:240].rstrip() + "…"
        sources_collected.append({
            "type": "dataset",
            "label": _label_from_dataset_urn(urn),
            "uri": urn,
            "snippet": snippet,
            "relevance": None,
            "open_url": None,
        })

    def _annotate_query_success(urn: str, row_count: int | None) -> None:
        """Update an existing Source record's snippet with the row
        count after a successful query. No-op if the URN was never
        recorded as an attempt (defensive — shouldn't happen with
        the current call order, but keeps the helper idempotent).
        """
        if not urn or row_count is None:
            return
        # The one place a query is KNOWN to have executed and returned. row_count==0 counts:
        # "the query ran and the table had no matching rows" is an ANSWER, and a different
        # thing from "we never got to run a query" — collapsing them is the distinction this
        # whole repair exists to make.
        query_successes.append({"uri": urn, "row_count": row_count})
        for s in sources_collected:
            if s.get("uri") == urn:
                snippet = s.get("snippet") or ""
                if "row(s) returned" not in snippet:
                    s["snippet"] = (
                        f"{snippet}\n— {row_count} row(s) returned"
                        if snippet else f"{row_count} row(s) returned"
                    )
                return

    # Bug 2: structured access-denial capture. The tool appends the denied
    # URN here on a gate 403; the handler surfaces it as status="access_denied"
    # (distinct from success/error/empty) so the UI can offer request-access.
    access_denials: list = []

    @tool
    def query_datahub_asset(urn: str, sql_query: str) -> str:
        """
        Fetches a dataset from DataHub and executes a SQL query on it.

        Args:
            urn: The DataHub URN of the dataset.
            sql_query: The SQL query to execute against the dataset. The table name in the query should be 'dataset'.
        """
        # Phase 3 source attribution: record the attempt UP FRONT so
        # the SourcesTrail surfaces what we tried to query even when
        # the data fetch below fails (data plane unreachable, ACL
        # deny, URN-registered-but-no-data). After a successful
        # query the source's snippet is annotated with the row count.
        _record_query_attempt(urn, sql_query=sql_query)

        broker_url = os.getenv("CENTRAL_GATEWAY_URL", "http://localhost:8000")
        client = CortexDataClient(
            broker_url=broker_url,
            jwt_token=user_jwt,
            originator_sub=originator_sub,
            # The end user's authz_id / entitlement key (email in sandbox).
            # The central-gateway's can_read topaz check is email-keyed, so
            # it MUST see the ORIGINATING USER's email — not the M2M service
            # token's (empty) email. Without this the DA-read gate denied
            # everyone (broken-closed: allow-path never worked). Threaded
            # via X-Originator-Email. See originator_email below.
            originator_email=originator_email,
        )

        try:
            lazy_df = client.get_dataframe(urn)
        except Exception as e:
            # Distinguish a data-plane ACCESS DENIAL (gate 403) from every
            # other failure. Record it STRUCTURALLY so the handler surfaces
            # `status="access_denied"` (→ UI request-access flow), and tell
            # the agent NOT to retry (an authz deny won't yield to retries).
            if _is_access_denied(e):
                if urn not in access_denials:
                    access_denials.append(urn)
                raise PermissionError(
                    f"ACCESS_DENIED reading {urn}: you are not authorized. "
                    f"This is an authorization denial, not a data error — do "
                    f"NOT retry; report that access is denied."
                ) from e
            raise
        # ── SIZE GATE, BEFORE ANY MATERIALISATION ────────────────────────────
        #
        # `get_dataframe` returns a LAZY frame (pl.scan_parquet), and the line
        # that used to be here — `dataset = lazy_df.collect()` — threw that
        # laziness away ONE LINE after acquiring it, materialising the ENTIRE
        # source table before the GROUP BY that would shrink it ever ran. On a
        # wide publog table that exceeds the 2Gi container limit and the kernel
        # kills the pod: exit 137, CrashLoopBackOff.
        #
        # THE FAILURE WAS SILENT FROM THE UI, which is why it outranks its size:
        # routing succeeded with high confidence, the card rendered its title,
        # and the body was empty with "No citations yet" — death that reads like
        # patience. An honest refusal is strictly better than a confident blank.
        #
        # THE GATE COUNTS CELLS, NOT ROWS. Memory is a property of the SOURCE
        # TABLE (width x length), not of the question, so a row-only cap leaves
        # the next wider table finding the same cliff — the same reason raising
        # the memory limit only MOVES the cliff. Both numbers are cheap here:
        # row count comes from parquet metadata via a pushed-down `pl.len()`,
        # and the schema is metadata too.
        try:
            n_rows = int(lazy_df.select(pl.len()).collect().item())
            n_cols = len(lazy_df.collect_schema().names())
        except Exception as exc:  # noqa: BLE001
            # A precheck that cannot run must not become a silent bypass, but it
            # must also not fail a query that would have worked. Proceed, and say
            # the guard is not covering this call.
            # This module reports with print(); matching the local idiom rather
            # than introducing a second channel for one warning. Loud on purpose:
            # a precheck that cannot run must not become a SILENT bypass.
            print(
                f"DA_SIZE_PRECHECK_FAILED urn={urn} "
                f"error={type(exc).__name__}: {exc} — proceeding UNGATED; an "
                f"oversized table can still OOM this container.",
                flush=True,
            )
            n_rows = n_cols = None

        if n_rows is not None:
            cells = n_rows * max(n_cols or 1, 1)
            if cells > _MAX_SOURCE_CELLS:
                _annotate_query_success(urn, row_count=0)
                raise ValueError(
                    f"SOURCE_TOO_LARGE reading {urn}: the table is "
                    f"{n_rows:,} rows x {n_cols:,} columns ({cells:,} cells), "
                    f"over this engine's limit of {_MAX_SOURCE_CELLS:,}. It "
                    f"cannot be loaded into memory here. Do NOT retry the same "
                    f"query — narrow it first: select fewer columns, filter "
                    f"rows, or aggregate at the source."
                )

        # The LAZY frame is registered, not a collected one. DuckDB can consume a
        # polars LazyFrame directly (verified duckdb 1.5.5 / polars 1.43), which
        # lets it push work down where it can. NOTE this is opportunistic, NOT the
        # protection: whether DuckDB streams or collects internally is its
        # business, so the SIZE GATE above is what actually bounds memory. Do not
        # remove the gate on the theory that laziness is sufficient.
        #
        # DuckDB sees `dataset` because it picks up registered Python
        # variables from the calling frame at query() time. The previous
        # code relied on this but the scope wasn't right — the agent ran
        # SQL in a different frame than this tool. Register explicitly
        # on a dedicated connection so the query sees the table.
        con = duckdb.connect()
        con.register("dataset", lazy_df)
        try:
            result_df = con.execute(sql_query).pl()
        finally:
            con.close()
        try:
            row_count = result_df.height if result_df is not None else None
        except Exception:
            row_count = None
        _annotate_query_success(urn, row_count=row_count)

        # ── RESULT GATE, ON THE WAY INTO THE PROMPT ──────────────────────────
        #
        # Serialised ONCE and measured, never serialised twice: `write_json` is
        # the cost, so paying it in the gate and again in the return would
        # double the very thing being bounded.
        #
        # The annotation above stays: the source WAS read and the row count IS
        # honest. What is refused is handing the payload to the model.
        #
        # REFUSE, DO NOT TRUNCATE. A truncated aggregate is not a partial
        # answer, it is a FALSE one — "the distinct cage codes per company" cut
        # off at 256 kB is not "some of the codes", it is a list the reader will
        # believe is complete. Silently changing an answer's meaning is what
        # this codebase refuses everywhere else (a never-assessed cell is
        # ABSENT, never level 0). The refusal carries the result's own numbers
        # so the agent can self-correct into a bounded question, exactly as the
        # source gate's does. If truncation is ever wanted it must be OPT-IN per
        # call, with the marker riding IN the payload so no reader can mistake
        # it for the whole.
        # CHEAP PRE-CHECK FIRST, so the GUARD DOES NOT PAY FOR WHAT IT REFUSES.
        #
        # Measured on the real sandbox p_cage (4.16M rows): `write_json` costs
        # 5.5s and builds a 251 MB Python string, while `estimated_size()` costs
        # 45ms and reads frame metadata. Serialising first means a 2Gi container
        # allocates the entire oversized payload in order to discover that it is
        # oversized — the guard's own cost reinstating the OOM it exists to
        # prevent, which is the same species of defect as a bypass.
        #
        # THIS IS NOT AN ESTIMATE OF THE JSON SIZE, and must not be read as one.
        # It is its own sufficient condition: a frame whose PACKED IN-MEMORY
        # bytes already exceed the prompt budget does not belong in a prompt,
        # whatever it encodes to. The ratio is deliberately NOT relied on,
        # because it is not stable — measured 1.34x and 1.46x on the two real
        # p_cage shapes, 1.24x on a small-int frame and 3.13x on a large-int
        # one. A gate resting on a multiplier that moves 2.5x across ordinary
        # shapes would be guessing.
        #
        # WHICH IS WHY THE EXACT CHECK BELOW STAYS. This pre-check is
        # CONSERVATIVE by construction and lets borderline results through:
        # measured, a fixture packing to 202,000 bytes serialises to 323,701 —
        # under the pre-check and over the limit. Deleting the exact check on
        # the theory that this one subsumes it would reopen the gate for
        # precisely the near-threshold results that are hardest to reason about.
        est_bytes = result_df.estimated_size()
        if est_bytes > _MAX_RESULT_BYTES:
            raise ValueError(
                f"RESULT_TOO_LARGE from {urn}: the answer is "
                f"{result_df.height:,} rows x {result_df.width:,} columns and "
                f"occupies {est_bytes:,} bytes in memory before encoding, over "
                f"this engine's limit of {_MAX_RESULT_BYTES:,}. It cannot be "
                f"returned as an observation. Do NOT retry the same query — "
                f"narrow it first: count or sample instead of listing "
                f"(COUNT(DISTINCT x) rather than ARRAY_AGG(DISTINCT x)), "
                f"aggregate on a column with FEWER DISTINCT VALUES, select "
                f"fewer columns, or filter rows."
            )

        payload = result_df.write_json()
        n_bytes = len(payload.encode("utf-8"))
        if n_bytes > _MAX_RESULT_BYTES:
            raise ValueError(
                f"RESULT_TOO_LARGE from {urn}: the answer is "
                f"{result_df.height:,} rows x {result_df.width:,} columns but "
                f"serialises to {n_bytes:,} bytes, over this engine's limit of "
                f"{_MAX_RESULT_BYTES:,}. The row count is small; the DATA "
                f"VOLUME is not — list-valued or long text columns carry the "
                f"size the row count hides. It cannot be returned as an "
                f"observation. Do NOT retry the same query — narrow it first: "
                f"count or sample instead of listing (COUNT(DISTINCT x) rather "
                f"than ARRAY_AGG(DISTINCT x)), select fewer columns, or filter "
                f"rows."
            )
        return payload

    model = record_agent_model(get_smolagent_model(), "data_analyst.model")
    # A/B TOGGLE (DA_STRUCTURED_OUTPUTS, default OFF, DA-only, reversible):
    # smolagents 1.24 native structured generation. Moves the agent's action
    # CODE into a JSON field so gpt-oss isn't juggling markdown-envelope +
    # Python-syntax + logic simultaneously (the "structure tax" behind the
    # CodeAgent <code>-envelope fumble). This is a MODEL-PATH change — gated so
    # it flips back with zero blast radius. The open question the live A/B
    # settles: does gpt-oss HONOR json-schema constraining through our
    # litellm->ollama chain? An INERT flag (provider silently ignores it) shows
    # up as NO change in the fumble rate, not an error. If inert, BAML is the
    # fallback for this same class-2 (CodeAgent-by-necessity) slot.
    _use_structured = os.getenv("DA_STRUCTURED_OUTPUTS", "").strip().lower() in (
        "1", "true", "yes", "on"
    )
    agent = CodeAgent(
        tools=[query_datahub_asset],
        model=model,
        additional_authorized_imports=["duckdb", "polars", "json"],
        use_structured_outputs_internally=_use_structured,
    )
    print(f"DA_AGENT_CONFIG use_structured_outputs_internally={_use_structured}",
          flush=True)
    
    def _classify_outcome() -> tuple[str, str]:
        """Bind the pure classifier to this invocation's facts. Rule lives in `outcome.py`."""
        return _classify_outcome_pure(resolved_instance_id, query_successes)

    def _emit_fumble_metric(outcome: str) -> None:
        # A/B FUMBLE METRIC: count smolagents step ERRORS (parse/exec failures
        # — the <code>-envelope fumble) from the agent's memory. The fumble
        # usually RECOVERS (retries), so a successful run still carries the
        # fumble count in its step errors — this is the rate we A/B on
        # (flag-on vs a FRESHLY-measured flag-off baseline, over MANY runs
        # because it's stochastic). One clean grep-able line per run.
        try:
            _steps = getattr(getattr(agent, "memory", None), "steps", []) or []
            _errs = sum(1 for s in _steps if getattr(s, "error", None))
            print(
                f"DA_FUMBLE_METRIC structured={_use_structured} outcome={outcome} "
                f"steps={len(_steps)} step_errors={_errs}",
                flush=True,
            )
        except Exception as _me:  # never let instrumentation break the handler
            print(f"DA_FUMBLE_METRIC compute_failed structured={_use_structured} "
                  f"outcome={outcome} err={_me}", flush=True)

    # ------------------------------------------------------------------
    # DURABLE EXECUTION (2026-08-05). The agent work is now a JOURNALED STEP, so a Restate replay
    # returns the memoized result instead of re-running the whole LLM loop. Measured before this
    # landed: one manufactured replay produced TWO complete agent executions (DA_FUMBLE_METRIC x2,
    # boundary span x2) for ONE invocation — the waste was real, which is exactly why D's span count
    # looked honest.
    #
    # WRAPPING IS SAFE HERE, and that is a property of D's EFFECTS, not of this shape. D's only
    # in-loop external effect is `query_datahub_asset` -> CortexDataClient.get_dataframe, a pure
    # READ. Re-running it after a partial failure costs a duplicate query and nothing else. (The
    # same coarse wrap around Engine A's loop would NOT be safe — A's loop can POST a Superset
    # dataset+chart, and per-tool wrapping is ruled out because the tool order is LLM-chosen. That
    # is filed separately: docs/plans/agent-loop-effect-idempotency-engine-a.md.)
    #
    # THE TRAP THIS RETURNS A DICT TO AVOID. `sources_collected`, `access_denials` and the fumble
    # metric are all produced as SIDE EFFECTS inside the agent loop and read AFTER it. A ctx.run
    # returns its memoized value and does NOT re-execute the body, so on replay those closures would
    # still hold their INITIAL values — the response would carry the right answer with an empty
    # provenance trail, and an empty `access_denials` would turn a genuine 403 into a success. That
    # is a correctness regression introduced BY the durability fix, so the step RETURNS its outputs
    # rather than mutating them through the closure.
    async def run_agent() -> dict:
        ceiling = PromptCeiling(PROMPT_CEILING_CHARS, "DA")
        try:
            # agent.run() is synchronous and blocks for the LLM round-trips
            # (often 30s+ on slow Ollama backends). Hypercorn is single-event-loop,
            # so running it inline starves the readiness probe and any concurrent
            # invocations. Offload to a worker thread so the event loop stays
            # responsive.
            #
            # AND BOUNDED IN WALL CLOCK. Unbounded, this step ran 12+ minutes on
            # one publog question and the card came back empty while it was
            # still going — a slow silent failure is worse than a fast loud one.
            #
            # HONEST LIMIT OF THIS BOUND: `wait_for` cancels the AWAIT, not the
            # thread. Python cannot kill a running thread, so `ctx.agent_run`
            # stops it from inside instead: the agent makes no further model call.
            # LiteLLM's call in flight is cut off; another client's ends when it
            # returns, or at the run's own deadline (utils/restate_run_limit.py).
            result = await asyncio.wait_for(
                ctx.agent_run(agent, augmented_prompt, before_call=ceiling.check),
                timeout=_AGENT_TIMEOUT_S,
            )
            if ceiling.refusal:  # at its last step smolagents turns the refusal into an answer
                raise PromptOverCeiling(ceiling.refusal)
            # STEP 4 — the metric follows the SAME distinction as the envelope. It previously
            # logged `outcome=ok` for a run that grounded nothing, identically to one that
            # returned rows, so the metric inherited the envelope's blindness and could not be
            # used to measure the defect. Classified HERE, inside the step, because
            # `query_successes` only exists in-loop and the closure would be stale on replay.
            _outcome, _reason = _classify_outcome()
            _emit_fumble_metric(_outcome if not _reason else f"{_outcome}:{_reason}")
            return {"ok": True, "result": result,
                    "sources": list(sources_collected), "denials": list(access_denials),
                    # RETURNED, not read through the closure — the trap documented above. On a
                    # replay `ctx.run` returns the memoized dict without re-executing the body,
                    # so a closure read here would classify from an empty list and call every
                    # replayed answer ungrounded.
                    "query_successes": list(query_successes),
                    "outcome": _outcome, "reason": _reason}
        except (asyncio.TimeoutError, TimeoutError) as e:
            # BEFORE the broad arm on purpose: since 3.11 `asyncio.TimeoutError`
            # IS the builtin `TimeoutError`, which subclasses OSError and would
            # be swallowed below as an indistinguishable `agent_raised`. A
            # timeout is a DIFFERENT outcome from a crash and has a different
            # remedy (narrow the question / raise the bound), so it gets its own
            # reason and its own metric value rather than being averaged into
            # the fumble rate.
            _emit_fumble_metric("timeout")
            return {"ok": False,
                    "error": f"I could not analyse that in time: the analysis "
                             f"exceeded this engine's limit of "
                             f"{_AGENT_TIMEOUT_S:g}s and was stopped. Try a "
                             f"narrower question — fewer columns, a filter, or "
                             f"an aggregate at the source. ({type(e).__name__})",
                    "sources": list(sources_collected), "denials": list(access_denials),
                    "query_successes": list(query_successes),
                    "outcome": OUTCOME_ERROR, "reason": "agent_timeout"}
        except Exception as e:  # noqa: BLE001
            if ceiling.refusal:
                _emit_fumble_metric(PROMPT_OVER_CEILING)
                return {"ok": False, "error": ceiling.refusal,
                        "sources": list(sources_collected), "denials": list(access_denials),
                        "query_successes": list(query_successes),
                        "outcome": OUTCOME_ERROR, "reason": PROMPT_OVER_CEILING}
            # Count the fumble even on a TOTAL failure (agent.run raised) — the
            # memory still holds the errored steps; a run that never recovered is
            # the worst fumble and must not be invisible to the A/B.
            _emit_fumble_metric("raised")
            # Caught INSIDE the step and returned as data, never re-raised: an agent failure is a
            # RESULT of this engine ("I could not analyse that"), not an infrastructure fault, and
            # re-raising would make Restate retry the whole LLM loop for a deterministic failure —
            # burning the run again to reach the same answer.
            return {"ok": False, "error": str(e),
                    "sources": list(sources_collected), "denials": list(access_denials),
                    "query_successes": list(query_successes),
                    "outcome": OUTCOME_ERROR, "reason": "agent_raised"}

    # BOUNDARY, not leaf — per the PLACEMENT MARKER in baml_shared/telemetry.py. This span PARENTS
    # the agent's generations, so it uses the three primitives: ids journaled inside ctx.run (stable
    # across replays), a NON-RECORDING ambient parent (re-entering it on a replay exports nothing,
    # so the replay-double cannot occur by construction), and the boundary observation emitted from
    # its own ctx.run. `observed_trace` would have minted a fresh recording span on every replay —
    # the exact hazard the marker warns whoever adds durability here will inherit.
    _boundary_ids = await ctx.run(
        "mint-analyst-boundary-ids",
        lambda: mint_boundary_ids(request.get("trace_id")),
    )
    _boundary_values = build_trace_values(
        trace_id=request.get("trace_id"),
        engine="data_analyst",
        authz_id=originator_sub or originator_email,
        domain=request.get("domain"),
    )
    with boundary_parent(_boundary_ids, mapping=MAPPING, values=_boundary_values) as _boundary_timing:
        _work = await ctx.run("run-agent", run_agent)
    await ctx.run(
        "emit-analyst-boundary",
        lambda: emit_boundary(MAPPING, _boundary_values, ids=_boundary_ids,
                              name="data analyst", timing=_boundary_timing),
    )

    # Re-hydrate from the STEP'S RETURN VALUE, so a replay sees exactly what the original execution
    # produced instead of the empty closures it would otherwise inherit.
    sources_collected = _work.get("sources") or []
    access_denials = _work.get("denials") or []
    if not _work.get("ok"):
        # A gate access-denial surfaces STRUCTURALLY even if the agent's
        # error path fired — check it before the generic error so the UI
        # offers request-access, not a generic "something went wrong".
        if access_denials:
            return _access_denied_response(access_denials, originator_email, sources_collected)
        if _work.get("reason") == PROMPT_OVER_CEILING:
            return {**refusal_body(_work.get("error", "")), "sources": sources_collected}
        # Even on error, return any sources we did manage to capture —
        # the agent may have queried successfully before something else
        # blew up downstream (e.g. SQL syntax issue on a follow-up call).
        return {"status": "error", "message": _work.get("error", ""), "sources": sources_collected}
    agent_result = _work.get("result")

    # REPLAY-SEAL INJECTION POINT (env-gated, default no-op). Placed AFTER the work and OUTSIDE the
    # try/except above ON PURPOSE: inside it, the broad `except Exception` would swallow this and
    # return an error dict, and Restate would never see a failure to retry. Here it propagates, the
    # invocation is retried, and the handler re-enters from the top — which is the replay this seal
    # exists to observe.
    global _seal_failures_used
    if _seal_failures_used < _SEAL_FAIL_AFTER_WORK:
        _seal_failures_used += 1
        raise RuntimeError(
            f"DA_SEAL: deliberate post-work failure #{_seal_failures_used} to manufacture a "
            f"Restate replay (DA_SEAL_FAIL_AFTER_WORK={_SEAL_FAIL_AFTER_WORK}). "
            f"The agent work above ALREADY RAN — count it."
        )

    # Phase 3 source attribution: attach the accumulated sources at
    # the top of the response. The supervisor's
    # _log_subtask_sources_asset reads engine_response["sources"];
    # gateway projects into the typed `sources` SSE event; cortex-ui
    # SourcesTrail renders. Same field-name contract Engines A/W/E
    # ship.

    # If the data access was DENIED (gate 403), surface it STRUCTURALLY
    # regardless of the agent's prose ("I'm unable to access…") — the UI
    # needs the typed access_denied signal to offer request-access, not an
    # empty chart that hides the denial.
    if access_denials:
        return _access_denied_response(access_denials, originator_email, sources_collected)

    # STEP 1 — ANSWERED and COULD-NOT-GROUND are now different envelopes.
    #
    # Witnessed 2026-08-15 01:16: this returned `status: "success"` with an apology as its
    # `data`. The presentation agent matched CHART_WIDGET on `output_uri`, got no rows
    # (correctly — there are none in an apology), and fell back. Every component behaved
    # correctly; the envelope had one field for two outcomes.
    #
    # Re-hydrated from the STEP'S RETURN VALUE for the same reason `sources` and `denials` are.
    # No branch here ON PURPOSE — the shape is decided by `build_envelope` in the dep-free
    # sibling, where a unit test can execute it. A branch at this point is only reachable with
    # the whole Restate/FastAPI/smolagents stack running, so it ends up "sealed" by a
    # source-string assertion, and one of those was measured NOT to go red when the branch was
    # replaced with `if False:`. The handler supplies facts; the rule lives where it is testable.
    return _build_envelope(
        _work.get("outcome") or OUTCOME_ANSWERED,
        _work.get("reason") or "",
        agent_result,
        sources_collected,
        _work.get("query_successes") or [],
    )

# Mount Restate service to FastAPI
app.mount("/restate", restate.app(services=[data_analyst_service]))


# ---------------------------------------------------------------------------
# POST /analyze_data — proxy route for the supervisor
# ---------------------------------------------------------------------------
# Mirrors Engine A's /analyze proxy (restate_analyst/main.py:1500). The
# verb registry advertises this engine's endpoint as
# http://iagent-data-analyst:8089/analyze_data, but the FastAPI app
# only mounted Restate at /restate — there was no plain HTTP route
# accepting the supervisor's dispatch payload, so every analyzeDataset
# route returned 404 and the pipeline failed. Caught 2026-06-24 when
# the supervisor /resolve timeout bump unblocked routing to this
# engine for the first time.
@app.post("/analyze_data")
async def analyze_data_proxy(request: Request):
    """Forward the supervisor's POST to the Restate ingress so the
    durable handler runs and the response is returned to Dagster.
    """
    import uuid as _uuid
    from fastapi.responses import JSONResponse
    try:
        payload = await request.json()
        auth_header = request.headers.get("Authorization")
        if auth_header:
            payload["user_jwt"] = auth_header
        trace_id = request.headers.get("X-Trace-Id") or str(_uuid.uuid4())
        payload["trace_id"] = trace_id
        restate_ingress = os.getenv("RESTATE_INGRESS_URL", "http://iagent-restate:8080")
        resp = await run_engine(request, RUN_SETTINGS, ingress=restate_ingress,
                                service="DataAnalystService", handler="analyze_data",
                                payload=payload)
        answer = resp.json() if resp.text else {}
        return JSONResponse(
            status_code=_acting.http_status(answer, resp.status_code),
            content=answer,
        )
    except RunGivenUp as exc:
        return JSONResponse(
            content={"status": "error", "message": str(exc), "sources": []},
            status_code=exc.status,
        )
    except Exception as exc:
        print(f"DEBUG: Restate proxy call failed for DataAnalystService: {exc}")
        return JSONResponse(
            content={
                "status": "error",
                "message": f"Restate proxy call failed: {exc}",
                "sources": [],
            },
            status_code=502,
        )


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8089"))
    uvicorn.run(app, host="0.0.0.0", port=port)
