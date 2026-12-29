"""
Engine C — Swarms.ai Heavy Compute Scraper Microservice

A stateless, highly concurrent FastAPI server that runs a Swarms.ai
SequentialWorkflow for data extraction and scraping tasks.

This service is a pure compute node. Do NOT import Restate, LangGraph,
Dagster, or database checkpointers here. It must be completely isolated.

Run: uvicorn agent_fleet.swarms_scraper.main:app --host 0.0.0.0 --port 8083
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel
from swarms import Agent, SequentialWorkflow

# ---------------------------------------------------------------------------
# Add baml_shared to the Python path for the generated BAML types.
# In CNB containers, baml_client is copied locally — this is only for dev.
# ---------------------------------------------------------------------------
try:
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    _BAML_CLIENT_PATH = _REPO_ROOT / "baml_shared" / "baml_client"
    if str(_BAML_CLIENT_PATH) not in sys.path:
        sys.path.insert(0, str(_BAML_CLIENT_PATH))
    _BAML_SHARED_PATH = _REPO_ROOT / "baml_shared"
    if str(_BAML_SHARED_PATH) not in sys.path:
        sys.path.insert(0, str(_BAML_SHARED_PATH))
except IndexError:
    pass  # Running in CNB container — baml_client is already in /workspace/

try:
    from telemetry import safe_observe, emit_misses
except ImportError:
    def emit_misses():  # None = no telemetry leaf here, so nothing emitted, nothing missed
        return None
    def safe_observe(**kwargs):
        def decorator(func):
            return func
        return decorator

# Before the generated client: BAML prints every prompt and reply to the service log unless this runs first.
try:
    from utils import model_library_log  # noqa: F401
except ImportError:
    from agent_fleet.utils import model_library_log  # noqa: F401

from baml_client.types import AgentResponse, AgentStatus, AgentTask  # noqa: E402

# ---------------------------------------------------------------------------
# Every model call Swarms makes goes through this one `completion`: its prompt is measured first, and
# the call is recorded in Langfuse.
# ---------------------------------------------------------------------------
import swarms.utils.litellm_wrapper as _litellm_wrapper  # noqa: E402

try:  # pragma: no cover - import path differs by runtime
    from utils.prompt_ceiling import PromptCeiling, PromptOverCeiling, ceiling_from_env
    from utils.model_generations import record_completions
except ImportError:  # pragma: no cover
    from agent_fleet.utils.prompt_ceiling import PromptCeiling, PromptOverCeiling, ceiling_from_env
    from agent_fleet.utils.model_generations import record_completions

#: Read once, so a bad value stops the engine here rather than a run later.
PROMPT_CEILING_CHARS = ceiling_from_env("C")
#: One run's ceiling. `scrape` holds the event loop for its whole run, so one run has it at a time.
_run_ceiling = PromptCeiling(PROMPT_CEILING_CHARS, "C")


def _measured_first(completion):
    def measured(*args, **kwargs):
        _run_ceiling.check(kwargs.get("messages"), None)
        return completion(*args, **kwargs)

    return measured


_litellm_wrapper.completion = _measured_first(
    record_completions(_litellm_wrapper.completion, "swarms_scraper.model"))

# ---------------------------------------------------------------------------
# Swarms Agent configuration
# ---------------------------------------------------------------------------
SCRAPER_MODEL = os.environ.get("SWARMS_MODEL", "gpt-4o-mini")

scraper_agent = Agent(
    agent_name="DataExtractor",
    system_prompt=(
        "You are a highly capable data extraction and scraping specialist. "
        "Given a task description and dataset identifier, extract the "
        "requested data and return a structured summary with key metrics. "
        "Be concise and precise."
    ),
    model_name=SCRAPER_MODEL,
    max_loops=1,
    verbose=False,
)

# Build a SequentialWorkflow with the single extraction agent.
# Additional agents (e.g. a cleaner, validator) can be appended later.
scrape_workflow = SequentialWorkflow(
    name="ScrapeWorkflow",
    agents=[scraper_agent],
)

# ---------------------------------------------------------------------------
# FastAPI application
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
_announce_transport_auth(component="engine-c")
app = FastAPI(
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("engine-c"))],
    title="Engine C — Swarms Scraper",
    description=(
        "Stateless, highly concurrent compute node powered by Swarms.ai "
        "SequentialWorkflow for data extraction and scraping. "
        "Completely isolated — no Restate, LangGraph, or checkpointers."
    ),
    version="0.1.0",
)

try:  # pragma: no cover - import path differs by runtime
    from utils.process_log import ProcessLog  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.process_log import ProcessLog
app.add_middleware(ProcessLog)  # last, so outermost

# ── /version ────────────────────────────────────────────────────────────────────────
# ONE IMPLEMENTATION, MOUNTED PER SERVICE. The import dance matches the other utils:
# engine images flatten `agent_fleet/utils` -> `/app/utils`, the bff image keeps the
# package path. Reports the sha BAKED INTO THE IMAGE, never one a chart injected.
try:  # pragma: no cover - import path differs by runtime
    from utils.version_endpoint import mount_version as _mount_version
except ImportError:  # pragma: no cover
    from agent_fleet.utils.version_endpoint import mount_version as _mount_version
_mount_version(app, "engine-c")



# ---------------------------------------------------------------------------
# Request model
# ---------------------------------------------------------------------------
class ScrapeRequest(BaseModel):
    """Incoming request to the /scrape endpoint."""
    task_description: str
    dataset_id: str
    semantic_context: dict | None = None


@safe_observe(name="swarms_extraction_execution")
def execute_swarms_workflow(prompt: str):
    global _run_ceiling
    _run_ceiling = PromptCeiling(PROMPT_CEILING_CHARS, "C")
    try:
        return scrape_workflow.run(prompt)
    finally:
        # Swarms retries a refused call and answers without it, so the refusal is read here.
        if _run_ceiling.refusal:
            raise PromptOverCeiling(_run_ceiling.refusal)

# ---------------------------------------------------------------------------
# POST /scrape
# ---------------------------------------------------------------------------
@app.post("/scrape")
async def scrape(request: ScrapeRequest) -> dict:
    """Run the Swarms.ai extraction workflow and return an AgentResponse.

    The task description and dataset ID are formatted into a prompt and
    passed through the SequentialWorkflow.
    """
    prompt = (
        f"Extract data for the following task.\n\n"
        f"Task: {request.task_description}\n"
        f"Dataset ID: {request.dataset_id}\n"
    )

    # Append semantic context if provided
    if request.semantic_context:
        resolved_uri = request.semantic_context.get("resolved_uri", "")
        prompt += (
            f"\nSemantic Context:\n"
            f"  Resolved URI: {resolved_uri}\n"
        )

    prompt += "\nReturn a concise summary and any numeric metrics you extract."

    try:
        result = execute_swarms_workflow(prompt)

        return AgentResponse(
            status=AgentStatus.SUCCESS,
            summary=str(result),
            extracted_metrics={},
        ).model_dump()

    except Exception as exc:
        return AgentResponse(
            status=AgentStatus.FAILED,
            summary=f"Swarm workflow failed: {exc}",
            extracted_metrics={},
        ).model_dump()


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------
@app.get("/health")
async def health() -> dict:
    """Simple liveness probe."""
    return {
        "status": "ok",
        "engine": "swarms_scraper",
        "agents": [scraper_agent.agent_name],
        "telemetry_misses": emit_misses(),
    }


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8083)
