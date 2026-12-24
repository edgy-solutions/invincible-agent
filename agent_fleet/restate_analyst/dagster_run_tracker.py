"""DagsterRunTracker — dedupes Dagster job launches per session_id.

Lives in its own module so the handler logic can be unit-tested without
importing the rest of ``agent_fleet.restate_analyst.main`` (which pulls in
heavy engine dependencies like smolagents and baml_client).

Background — the bug this fixes:

    The previous tracker only checked "did we record a run_id for this
    session_id?" and returned the cached id unconditionally. That meant
    every session could only ever run ONE Dagster job in its lifetime, AND
    a UI that re-fired the same submission could still launch duplicate
    runs when paired with the gateway's per-request UUID minting (see
    gateway.py:535).

    The fix: on every call, look up the cached run_id's CURRENT status from
    Dagster's GraphQL. Treat ``SUCCESS / FAILURE / CANCELED`` as terminal —
    clear the slot and launch a fresh run. Treat everything else (including
    "Dagster unreachable, status unknown") as still-active — return the
    cached id and dedupe.

The "unknown → dedupe" choice is deliberate: a transient Dagster outage
must not multiply runs. The next attempt that succeeds in reaching Dagster
will correctly observe the run's state and either continue to dedupe or
relaunch.
"""

from __future__ import annotations

import json
import logging

import httpx
from restate import ObjectContext, VirtualObject
try:  # pragma: no cover - import path differs by runtime
    from utils.restate_edge import failures_without_text  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.restate_edge import failures_without_text


logger = logging.getLogger(__name__)

_REASON_MAX = 300

# Dagster RunStatus values that mean "this run is over, allow a new one."
# Per Dagster GraphQL schema. CANCELING is excluded because the run is
# still being torn down at that point and we don't want a duplicate to
# race the cancel.
DAGSTER_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"SUCCESS", "FAILURE", "CANCELED"}
)


async def fetch_dagster_run_status(
    dagster_url: str, run_id: str
) -> str | None:
    """Return Dagster's RunStatus string for a run, or None on error.

    A ``None`` return means "unknown — keep dedupe behavior" so a transient
    Dagster outage cannot cause spurious relaunches.

    Special case: if Dagster reports ``RunNotFoundError`` (the run was
    purged or the id is stale), we map it to ``CANCELED`` so the caller
    treats it as terminal and launches a fresh run.
    """
    query = """
    query GetRunStatus($runId: ID!) {
      runOrError(runId: $runId) {
        __typename
        ... on Run { status }
      }
    }
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{dagster_url}/graphql",
                json={"query": query, "variables": {"runId": run_id}},
            )
            resp.raise_for_status()
            data = resp.json()
            ror = data.get("data", {}).get("runOrError", {})
            if ror.get("__typename") == "Run":
                return ror.get("status")
            if ror.get("__typename") == "RunNotFoundError":
                return "CANCELED"
            return None
    except Exception:
        return None


async def _launch_dagster_run(
    dagster_url: str, mutation: str, variables: dict
) -> str | None:
    """POST the launchRun mutation to Dagster, return runId on success."""
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{dagster_url}/graphql",
            json={"query": mutation, "variables": variables},
        )
        resp.raise_for_status()
        data = resp.json()
        run_data = (data.get("data") or {}).get("launchRun") or {}
        if run_data.get("__typename") == "LaunchRunSuccess":
            return run_data["run"]["runId"]
        _log_refused_launch(data, run_data, variables)
        return None


_MIN_REDACT = 4
_MAX_DEPTH = 64
_WITHHELD = "reason withheld (could not be redacted)"


def _string_leaves(node, out: list, depth: int = 0) -> None:
    if depth > _MAX_DEPTH:
        raise ValueError("run config nests too deep to redact")
    if isinstance(node, str):
        if len(node) >= _MIN_REDACT:
            out.append(node)
        if node[:1] in ("{", "["):  # a JSON string of its own: walk into it as well
            try:
                inner = json.loads(node)
            except ValueError:
                inner = None
            if isinstance(inner, (dict, list)):
                _string_leaves(inner, out, depth + 1)
    elif isinstance(node, dict):
        for v in node.values():
            _string_leaves(v, out, depth + 1)
    elif isinstance(node, (list, tuple)):
        for v in node:
            _string_leaves(v, out, depth + 1)


def _redact_run_config(text: str, variables) -> str:
    """Replace every string value of the run config (and its escaped forms) in ``text``.

    No run config at all: nothing to redact. One that cannot be read (bad JSON, nested past the
    cap) raises, so the caller withholds the reason.
    """
    raw = variables.get("runConfig") if isinstance(variables, dict) else None
    if raw is None:
        return text
    cfg = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    leaves: list = []
    _string_leaves(cfg, leaves)
    forms = set()
    for v in leaves:
        once = json.dumps(v)[1:-1]
        forms.update((v, once, repr(v)[1:-1],
                      json.dumps(json.dumps(v))[1:-1], json.dumps(once)[1:-1]))
    for f in sorted((f for f in forms if f), key=len, reverse=True):
        text = text.replace(f, "<redacted>")
    return text


def _log_refused_launch(data: dict, run_data: dict, variables=None) -> None:
    """One warning naming Dagster's reason. Never the variables, run config, mutation or URL.

    A config refusal logs only the error's kind, never its message or path (Dagster quotes the
    value). Any other reason has every run-config value removed, then is cut. Never raises: this
    runs inside a durable step, where an exception would retry the launch.
    """
    kind = run_data.get("__typename")
    try:
        if kind == "RunConfigValidationInvalid":
            first = ((run_data.get("errors") or [{}])[0] or {})
            parts = []
            if first.get("reason"):
                parts.append(str(first["reason"]))
            reason = " ".join(parts)
            reason = _redact_run_config(reason, variables)[:_REASON_MAX] if reason else None
        else:  # PythonError: message only, never its stack
            reason = run_data.get("message")
            if not run_data or not reason:
                gql = data.get("errors") or []
                if gql:
                    reason = (gql[0] or {}).get("message") if isinstance(gql[0], dict) else str(gql[0])
            reason = _redact_run_config(str(reason), variables)[:_REASON_MAX] if reason else None
    except Exception:
        reason = _WITHHELD
    logger.warning("Dagster refused launchRun: %s: %s", kind, reason or "no reason given")


run_tracker = VirtualObject("DagsterRunTracker", invocation_context_managers=[failures_without_text])


@run_tracker.handler()
async def get_or_launch_run(ctx: ObjectContext, payload: dict) -> str | None:
    dagster_url = payload.get("dagster_url")
    mutation = payload.get("mutation")
    variables = payload.get("variables")

    if not dagster_url or not mutation:
        return None

    # 1. If we already have a cached run for this session, consult Dagster
    # for its current status. Only relaunch if terminal.
    existing_run_id = await ctx.get("dagster_run_id")
    if existing_run_id:
        # ctx.run needs a callable that the SDK awaits — a lambda that
        # *returns* a coroutine object fails because the SDK tries to
        # JSON-serialize the coroutine itself. Inline async closure works.
        async def _check_status():
            return await fetch_dagster_run_status(dagster_url, existing_run_id)

        status = await ctx.run("fetch_status", _check_status)
        if status not in DAGSTER_TERMINAL_STATUSES:
            # Non-terminal OR unknown — dedupe.
            return existing_run_id
        ctx.clear("dagster_run_id")

    # 2. Launch a fresh run, durably journaled by ctx.run.
    async def _launch():
        return await _launch_dagster_run(dagster_url, mutation, variables)

    new_run_id = await ctx.run("launch_dagster", _launch)

    if new_run_id:
        ctx.set("dagster_run_id", new_run_id)

    return new_run_id
