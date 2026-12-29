"""
Engine B — LangGraph Support Microservice

A FastAPI server that exposes a LangGraph StateGraph with durable
conversational memory backed by AsyncPostgresSaver (PostgreSQL).

The graph has two nodes:
  1. triage  — classifies the incoming task
  2. respond — generates the agent response

This service is an entirely isolated K8s pod. Do NOT import Restate,
Dagster, or any Engine A dependencies here.

Run: uvicorn agent_fleet.langgraph_support.main:app --host 0.0.0.0 --port 8082
"""

from __future__ import annotations

import os
import sys
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Annotated

from fastapi import FastAPI, HTTPException
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from langchain_core.messages import SystemMessage, HumanMessage
from pydantic import BaseModel
from typing_extensions import TypedDict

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
    from telemetry import get_langgraph_callbacks, emit_misses
except ImportError:
    def emit_misses():  # None = no telemetry leaf here, so nothing emitted, nothing missed
        return None
    def get_langgraph_callbacks():
        return []

# Before the generated client: BAML prints every prompt and reply to the service log unless this runs first.
try:
    from utils import model_library_log  # noqa: F401
except ImportError:
    from agent_fleet.utils import model_library_log  # noqa: F401

from baml_client.types import AgentResponse, AgentStatus, AgentTask  # noqa: E402

# ---------------------------------------------------------------------------
# PostgreSQL connection string for the checkpointer.
# In production this comes from a Kubernetes Secret / env var.
# ---------------------------------------------------------------------------
# No default: the DSN carries the database password. The lifespan refuses to start without it.
POSTGRES_URI = os.environ.get("LANGGRAPH_POSTGRES_URI", "")

# ---------------------------------------------------------------------------
# LangGraph State
# ---------------------------------------------------------------------------


class SupportState(TypedDict):
    """State that flows through the support graph."""
    task_description: str
    dataset_id: str
    triage_category: str
    response_summary: str
    extracted_metrics: dict[str, float]
    messages: Annotated[list[Any], add_messages]


# ---------------------------------------------------------------------------
# Graph Nodes
# ---------------------------------------------------------------------------


def triage(state: SupportState) -> dict[str, Any]:
    """Classify the incoming support task into a triage category.

    In production this would call an LLM or a rules engine. For now it
    applies a simple keyword heuristic as a placeholder.
    """
    description = state["task_description"].lower()

    if any(kw in description for kw in ("urgent", "critical", "down", "outage")):
        category = "critical"
    elif any(kw in description for kw in ("question", "how", "help", "what")):
        category = "inquiry"
    else:
        category = "general"

    return {"triage_category": category}


def respond(state: SupportState) -> dict[str, Any]:
    """Generate a support response based on the triage category.

    In production this would invoke an LLM chain. For now it returns a
    templated summary so the wiring is testable end-to-end.
    """
    category = state["triage_category"]
    dataset_id = state["dataset_id"]

    summary = (
        f"[{category.upper()}] Support response for dataset '{dataset_id}': "
        f"Task has been triaged as '{category}' and processed. "
        f"Original request: {state['task_description']}"
    )

    return {
        "response_summary": summary,
        "extracted_metrics": {
            "triage_confidence": 1.0,
            "is_critical": float(category == "critical"),
        },
    }


# ---------------------------------------------------------------------------
# Build the StateGraph
# ---------------------------------------------------------------------------


def _build_graph() -> StateGraph:
    """Construct the two-node support graph: triage → respond → END."""
    builder = StateGraph(SupportState)
    builder.add_node("triage", triage)
    builder.add_node("respond", respond)

    builder.set_entry_point("triage")
    builder.add_edge("triage", "respond")
    builder.add_edge("respond", END)

    return builder


# ---------------------------------------------------------------------------
# Global compiled graph — set during lifespan with the checkpointer.
# ---------------------------------------------------------------------------
_compiled_graph = None
_checkpointer = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: connect the AsyncPostgresSaver and compile the graph."""
    global _compiled_graph, _checkpointer

    if not POSTGRES_URI.strip():
        raise RuntimeError("LANGGRAPH_POSTGRES_URI must be set: the checkpoint database's DSN has no default")

    async with AsyncPostgresSaver.from_conn_string(POSTGRES_URI) as saver:
        _checkpointer = saver
        builder = _build_graph()
        _compiled_graph = builder.compile(checkpointer=_checkpointer)

        print("[langgraph-support] Graph compiled with AsyncPostgresSaver checkpointer")
        yield

        # Cleanup happens automatically via context manager
        _compiled_graph = None
        _checkpointer = None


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
_announce_transport_auth(component="engine-b")
app = FastAPI(
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("engine-b"))],
    title="Engine B — LangGraph Support",
    description=(
        "Stateful support agent powered by LangGraph with PostgreSQL-backed "
        "conversational memory. Entirely isolated from Engine A / Restate."
    ),
    version="0.1.0",
    lifespan=lifespan,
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
_mount_version(app, "engine-b")



# ---------------------------------------------------------------------------
# Request model
# ---------------------------------------------------------------------------
class SupportRequest(BaseModel):
    """Incoming request to the /support endpoint."""
    thread_id: str
    user_id: str = "default_testing_user"
    user_query: str = ""
    dagster_context: list | None = None
    task_description: str = ""
    dataset_id: str = ""
    semantic_context: dict | None = None


# ---------------------------------------------------------------------------
# POST /support
# ---------------------------------------------------------------------------
@app.post("/support")
async def support(request: SupportRequest) -> dict:
    """Invoke the LangGraph support graph with conversational memory.

    The ``thread_id`` is used as the checkpoint key so the graph remembers
    prior interactions within the same conversation thread.
    """
    if _compiled_graph is None:
        raise HTTPException(status_code=503, detail="Graph not compiled yet.")

    # Build initial state from the AgentTask fields
    initial_state: SupportState = {
        "task_description": request.task_description or request.user_query,
        "dataset_id": request.dataset_id or "default",
        "triage_category": "",
        "response_summary": "",
        "extracted_metrics": {},
        "messages": [],
    }

    if request.dagster_context:
        initial_state["messages"].append(
            SystemMessage(content=f"Dagster Context:\n{json.dumps(request.dagster_context)}")
        )
    if request.user_query:
        initial_state["messages"].append(
            HumanMessage(content=request.user_query)
        )

    # Invoke with thread config for checkpointer memory
    config = {
        "configurable": {
            "thread_id": request.thread_id,
            "user_id": request.user_id
        },
        "callbacks": get_langgraph_callbacks()
    }

    try:
        final_state = await _compiled_graph.ainvoke(initial_state, config=config)
    except Exception as exc:
        return AgentResponse(
            status=AgentStatus.FAILED,
            summary=f"Graph execution failed: {exc}",
            extracted_metrics={},
        ).model_dump()

    # Build and validate the AgentResponse
    response = AgentResponse(
        status=AgentStatus.SUCCESS,
        summary=final_state["response_summary"],
        extracted_metrics=final_state.get("extracted_metrics", {}),
    )
    return response.model_dump()


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------
@app.get("/health")
async def health() -> dict:
    """Simple liveness probe."""
    return {
        "status": "ok",
        "engine": "langgraph_support",
        "graph_compiled": _compiled_graph is not None,
        "telemetry_misses": emit_misses(),
    }


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8082)
