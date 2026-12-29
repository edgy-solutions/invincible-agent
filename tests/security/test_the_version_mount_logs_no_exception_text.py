"""An engine whose `/version` could not be mounted starts all the same, and the line that says so holds
a reason, the exception's type and the sha8 of its message, not the message (saf's ruling of 2026-12-24).

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_the_version_mount_logs_no_exception_text.py -q
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_fleet.utils.failure_text import sha8
from agent_fleet.utils.version_endpoint import mount_version

TEXT = "cannot reach db-7.plant.internal as svc_probe"


class MountError(Exception):
    """A type of its own, to check that the type is kept."""


class _Refuses:
    @property
    def routes(self):
        raise MountError(TEXT)


def test_the_line_names_the_failure_without_its_message(capsys):
    app = _Refuses()
    assert mount_version(app, "engine-x") is app, "a failed mount must not stop the engine"
    out = "".join(capsys.readouterr())
    assert out == f"[engine-x] /version not mounted (reason=error type=MountError sha8={sha8(TEXT)})\n"
    assert "plant.internal" not in out and "svc_probe" not in out


def test_the_control_a_mount_that_works_answers_and_says_nothing(capsys):
    app = mount_version(FastAPI(), "engine-x")
    assert TestClient(app).get("/version").json()["component"] == "engine-x"
    assert "".join(capsys.readouterr()) == ""
