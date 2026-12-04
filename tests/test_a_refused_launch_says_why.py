"""A refused Dagster launch: the BFF says so, not "Expecting value".

Restate sends the tracker's None back as an EMPTY 200 body. The BFF used to call
resp.json() on it and log a JSON decode error that pointed at the BFF.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import httpx
import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT / "src", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import iagent.gateway as gw  # noqa: E402

_RealAsyncClient = httpx.AsyncClient


def _install(monkeypatch, content: bytes, seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, content=content, request=request)

    monkeypatch.setattr(
        gw.httpx, "AsyncClient",
        lambda *a, **k: _RealAsyncClient(transport=httpx.MockTransport(handler)),
    )


async def _call():
    return await gw._launch_supervisor_job("q", "thread-1")


@pytest.mark.asyncio
async def test_empty_body_says_the_launch_was_refused(monkeypatch, caplog):
    seen: list = []
    _install(monkeypatch, b"", seen)
    caplog.set_level(logging.INFO)
    assert await _call() is None
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "Dagster refused the launch" in text
    assert "no run id" in text
    assert "Expecting value" not in text
    assert "... on Error" in seen[0]["mutation"]


@pytest.mark.asyncio
async def test_json_body_still_returns_the_run_id(monkeypatch, caplog):
    seen: list = []
    _install(monkeypatch, b'"run-123"', seen)
    caplog.set_level(logging.INFO)
    assert await _call() == "run-123"
    assert "Dagster refused" not in " ".join(r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_validation_fragment_selects_reason_never_message_or_path(monkeypatch):
    seen: list = []
    _install(monkeypatch, b"", seen)
    await _call()
    mutation = seen[0]["mutation"]
    frag = mutation.split("... on RunConfigValidationInvalid", 1)[1].split("... on PythonError", 1)[0]
    import re
    sel = re.search(r"errors\s*\{([^}]*)\}", frag).group(1).split()
    assert "reason" in sel and "path" not in sel
    assert "message" not in sel
