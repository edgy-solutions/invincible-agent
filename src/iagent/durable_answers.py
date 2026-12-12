"""The BFF's client for the durable answer path (IAGENT_ANSWER_PATH=durable).

It speaks the same four reads `_generate_dagster_stream_inner` makes of Dagster, in the same
return shapes, so the stream's body does not know which backend it polls. The reads all come
from ONE `snapshot` call per poll tick (cached for `snapshot_ttl_s`).
"""
from __future__ import annotations

import logging
import time
import uuid
from typing import Any, Callable

import httpx

logger = logging.getLogger(__name__)

# A POLL READ'S OWN TIMEOUT. The client's 30 s is for the calls that change something and for the
# fresh payload read, which carries the answer itself. A poll read only looks at the run, so one
# that hangs is given up on after this long. A failed read is remembered (`_snapshot`), so with
# every read failing a tick costs one of these, not 4 x 30 s, and the stall bound is seen passed
# within a tick of its time.
_SNAPSHOT_TIMEOUT_S = 5.0

# The clock of the remembered failure: one seam, so a test drives it with the stream's clock.
_clock = time.monotonic


class DurableAnswers:
    poll_interval_s = 0.25

    def __init__(self, ingress_url: str, *,
                 client_factory: Callable[[], httpx.AsyncClient] = lambda: httpx.AsyncClient(timeout=30.0),
                 snapshot_ttl_s: float = 0.2) -> None:
        self._ingress = ingress_url.rstrip("/")
        self._client_factory = client_factory
        self._ttl = snapshot_ttl_s
        # answer_id -> (stamp, snapshot). A snapshot of None is a FAILED read, remembered for the
        # same TTL as a good one so the other accesses of the tick do not each wait out a timeout.
        self._cache: dict[str, tuple[float, dict | None]] = {}

    async def reserve(self, answer_id: str) -> dict | None:
        """Take a place in the admission gate under `answer_id` (before the first model call).
        The decision dict, or None on any error."""
        try:
            async with self._client_factory() as client:
                # Restate's ingress refuses any body (400) to a handler that declares no input;
                # send none.
                resp = await client.post(
                    f"{self._ingress}/SupervisorAnswer/{answer_id}/reserve")
                resp.raise_for_status()
                body = resp.json()
            return body if isinstance(body, dict) and "decision" in body else None
        except Exception as exc:  # noqa: BLE001
            logger.warning("durable answer reserve failed for %s: %s", answer_id, exc)
            return None

    async def release(self, answer_id: str) -> bool:
        """Give back a reservation that was never launched. False on any error."""
        try:
            async with self._client_factory() as client:
                resp = await client.post(
                    f"{self._ingress}/SupervisorAnswer/{answer_id}/release")
                resp.raise_for_status()
                body = resp.json()
            return bool(isinstance(body, dict) and body.get("released"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("durable answer release failed for %s: %s", answer_id, exc)
            return False
        finally:
            self._cache.pop(answer_id, None)

    async def launch(self, op_config: dict, answer_id: str | None = None) -> str | None:
        answer_id = answer_id or str(uuid.uuid4())
        try:
            async with self._client_factory() as client:
                resp = await client.post(
                    f"{self._ingress}/SupervisorAnswer/{answer_id}/run/send", json=op_config)
                resp.raise_for_status()
            return answer_id
        except Exception as exc:  # noqa: BLE001 -- like _launch_supervisor_job: None on any error
            logger.error("Failed to launch the durable answer via Restate: %s", exc)
            return None

    async def _fetch(self, answer_id: str, timeout: float | None = None) -> dict | None:
        # `timeout` None keeps the client's own (httpx reads an explicit None as "no timeout").
        kw = {} if timeout is None else {"timeout": timeout}
        try:
            async with self._client_factory() as client:
                resp = await client.post(
                    f"{self._ingress}/SupervisorAnswer/{answer_id}/snapshot", **kw)
                resp.raise_for_status()
                snap = resp.json()
            return snap if isinstance(snap, dict) else None
        except Exception as exc:  # noqa: BLE001
            logger.warning("durable answer snapshot read failed for %s: %s", answer_id, exc)
            return None

    async def _snapshot(self, answer_id: str) -> dict | None:
        hit = self._cache.get(answer_id)
        now = _clock()
        if hit is not None and now - hit[0] < self._ttl:
            return hit[1]
        snap = await self._fetch(answer_id, timeout=_SNAPSHOT_TIMEOUT_S)
        # A good read is stamped when it began (as before); a failed one when it ENDED, so the
        # time it spent timing out is not subtracted from what it is remembered for.
        self._cache[answer_id] = (now if snap is not None else _clock(), snap)
        if len(self._cache) > 256:
            self._cache.pop(next(iter(self._cache)))
        return snap

    def last_read_failed(self, answer_id: str) -> bool:
        """Whether the last cached read of this answer failed (a later good read clears it)."""
        hit = self._cache.get(answer_id)
        return hit is not None and hit[1] is None

    async def get_run_status(self, answer_id: str) -> dict:
        snap = await self._snapshot(answer_id)
        if snap is None:
            return {}
        out = {"__typename": "Run", "status": snap.get("status")}
        if snap.get("status") == "BUSY":
            out["busy"] = snap.get("busy") or {}
        if snap.get("status") == "QUEUED" and isinstance(snap.get("queue"), dict):
            # The place, from THIS snapshot, so a caller deciding "waiting or admitted" reads one.
            out["queue"] = snap["queue"]
        return out

    async def get_run_events(self, answer_id: str) -> list:
        snap = await self._snapshot(answer_id)
        return [] if snap is None else list(snap.get("events") or [])

    async def get_step_stats(self, answer_id: str) -> list[dict]:
        snap = await self._snapshot(answer_id)
        if snap is None:
            return []
        return [{"stepKey": s.get("stepKey"), "status": s.get("status"), "endTime": s.get("endTime")}
                for s in snap.get("steps") or []]

    async def get_progress(self, answer_id: str) -> tuple | None:
        """What moves when the answer moves: its status, how many events it has logged, and each
        step's status. `None` on a failed read, which is no movement seen."""
        snap = await self._snapshot(answer_id)
        if snap is None:
            return None
        return (snap.get("status"), len(snap.get("events") or []),
                frozenset((s.get("stepKey"), s.get("status")) for s in snap.get("steps") or []))

    async def get_failure(self, answer_id: str) -> dict:
        """The failed step and the trace id the snapshot carries (ADR-0072 8.1). `{}` on a failed read."""
        snap = await self._snapshot(answer_id)
        if snap is None:
            return {}
        return {"failed_step": snap.get("failed_step") or None, "trace_id": snap.get("trace_id") or None}

    async def get_ui_payload_output(self, answer_id: str) -> dict:
        # Always a fresh read: the payload is the answer, never a cached tick's.
        snap = await self._fetch(answer_id)
        result = (snap or {}).get("result") or {}
        if result.get("payload") is None:
            return {"error": "Durable answer has no UI payload"}
        return {"payload": result["payload"], "referenced_uris": result.get("referenced_uris") or []}

    async def get_queue(self, answer_id: str) -> dict | None:
        """The admission queue place of a WAITING answer (from the cached snapshot), else None."""
        snap = await self._snapshot(answer_id)
        if snap is None or snap.get("status") != "QUEUED":
            return None
        q = snap.get("queue")
        return q if isinstance(q, dict) else None

    async def withdraw(self, answer_id: str) -> bool:
        """Take a still-waiting answer out of the queue (its stream closed). False on any error."""
        try:
            async with self._client_factory() as client:
                resp = await client.post(
                    f"{self._ingress}/SupervisorAnswer/{answer_id}/withdraw")
                resp.raise_for_status()
                body = resp.json()
            return bool(isinstance(body, dict) and body.get("withdrawn"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("durable answer withdraw failed for %s: %s", answer_id, exc)
            return False
        finally:
            self._cache.pop(answer_id, None)
