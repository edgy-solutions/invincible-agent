"""Tests for ``agent_fleet.utils.mesh_registration``: the switch, and the one writer.

Registration is off unless ``MESH_REGISTER_ON_STARTUP`` says so. When it is on, the
mesh-registrar is the only writer. With no ``MESH_REGISTRAR_URL`` the result is the named
"unregistered" failure, for an engine and for a presentation alike, and nothing is sent to
DataHub: the direct emit that used to run there is deleted (the architect via Chris,
2026-12-18).
"""

from __future__ import annotations

import ast
import sys
import types
from pathlib import Path

import pytest


# Make agent_fleet importable from the iagent repo root.
_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from agent_fleet.utils import mesh_registration  # noqa: E402

_SRC = (_REPO / "agent_fleet" / "utils" / "mesh_registration.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# A DataHub emitter that records being built. Nothing may build it.
# ---------------------------------------------------------------------------
class _FakeEmitter:
    instances: list = []

    def __init__(self, gms_server=None, token=None, **kwargs):
        _FakeEmitter.instances.append(self)

    def emit(self, mcp):
        raise AssertionError("a registration wrote to DataHub directly")


@pytest.fixture
def datahub_is_importable(monkeypatch):
    """A working ``datahub`` package and a configured GMS: everything the deleted direct
    emit needed in order to run."""
    _FakeEmitter.instances = []
    mods = {name: types.ModuleType(name) for name in (
        "datahub", "datahub.emitter", "datahub.metadata", "datahub.emitter.mcp",
        "datahub.emitter.rest_emitter", "datahub.metadata.schema_classes",
    )}
    mods["datahub.emitter.mcp"].MetadataChangeProposalWrapper = lambda **k: k
    mods["datahub.emitter.rest_emitter"].DatahubRestEmitter = _FakeEmitter
    mods["datahub.metadata.schema_classes"].MLModelPropertiesClass = lambda **k: k
    for name, mod in mods.items():
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setenv("DATAHUB_GMS_URL", "http://fake-gms:8080")
    monkeypatch.setenv("DATAHUB_TOKEN", "fake-token")


# ---------------------------------------------------------------------------
# A minimal valid argument set every test starts from
# ---------------------------------------------------------------------------
def _call_kwargs(**overrides):
    base = dict(
        name="engine_a_test",
        description="test engine",
        verb="mesh:analyzeWithCodeAgent",
        capability="none",
        capability_reason="the general fallback; it serves no named capability",
        input_uri="mesh:AgentTask",
        output_uri="mesh:AgentResponse",
        endpoint_url="http://engine-a:8081/analyze",
    )
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Skip-by-default behavior
# ---------------------------------------------------------------------------
def test_skips_when_register_env_unset(monkeypatch, caplog):
    monkeypatch.delenv("MESH_REGISTER_ON_STARTUP", raising=False)

    with caplog.at_level("INFO", logger="mesh_registration"):
        mesh_registration.register_engine_to_mesh(**_call_kwargs())

    assert any(
        "Skipping mesh registration" in r.getMessage() for r in caplog.records
    )


@pytest.mark.parametrize("val", ["false", "FALSE", "0", "no", "off", "anything"])
def test_only_explicit_truthy_values_enable_registration(monkeypatch, val, caplog):
    """Only ``true|1|yes|on`` (case-insensitive) actually enable. Anything
    else — including unrecognized strings — is treated as opt-out."""
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", val)
    monkeypatch.setenv("MESH_REGISTRAR_URL", "http://stub-registrar")

    with caplog.at_level("INFO", logger="mesh_registration"):
        mesh_registration.register_engine_to_mesh(**_call_kwargs())

    assert any(
        "Skipping mesh registration" in r.getMessage() for r in caplog.records
    )


# ---------------------------------------------------------------------------
# No registrar configured: the named "unregistered" failure, and no other writer
# ---------------------------------------------------------------------------
def _presentation_kwargs():
    return {
        "name": "a_test_presentation",
        "description": "test presentation",
        "subject_uri": "mesh:AgentResponse",
        "object_uri": "mesh:Table",
        "archetype": "table",
    }


_REGISTRATIONS = [
    pytest.param(
        lambda: mesh_registration.register_engine_to_mesh(**_call_kwargs()),
        "mesh:analyzeWithCodeAgent", "engine_a_test", id="engine",
    ),
    pytest.param(
        lambda: mesh_registration.register_presentation_to_mesh(**_presentation_kwargs()),
        "mesh:rendersAs", "a_test_presentation", id="presentation",
    ),
]


@pytest.mark.parametrize("register, verb, component", _REGISTRATIONS)
def test_no_registrar_is_the_named_unregistered_failure(
    datahub_is_importable, monkeypatch, caplog, register, verb, component
):
    """Registration on, no MESH_REGISTRAR_URL, and DataHub fully reachable: the result is
    the failure, it names its cause, the log line is the SDK's own UNREGISTERED
    announcement, and no DataHub emitter is built."""
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    monkeypatch.delenv("MESH_REGISTRAR_URL", raising=False)
    # Start from an empty readiness record, so an entry found afterwards is this call's.
    monkeypatch.setitem(mesh_registration._REG_STATE, "components", {})

    with caplog.at_level("ERROR", logger="mesh_registration"):
        result = register()

    # NOT A COMPONENT. Nothing was written anywhere, so the readiness record must hold no
    # entry for it: an entry of "registered" would report the process ready on no write.
    assert component not in mesh_registration.registration_status()["components"], (
        mesh_registration.registration_status()
    )

    assert isinstance(result, mesh_registration.RegistrationResult)
    assert result.succeeded is False and not result
    assert result.verb == verb
    assert result.reason == f"unregistered ({mesh_registration.NO_REGISTRAR_REASON})"
    assert "MESH_REGISTRAR_URL" in result.reason
    assert _FakeEmitter.instances == [], "a registration built a DataHub emitter"
    lines = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert any("UNREGISTERED" in m and component in m and "MESH_REGISTRAR_URL" in m for m in lines), lines


@pytest.mark.parametrize("register, verb, component", _REGISTRATIONS)
def test_an_empty_registrar_url_is_no_registrar(datahub_is_importable, monkeypatch, register, verb, component):
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    monkeypatch.setenv("MESH_REGISTRAR_URL", "")
    result = register()
    assert result is not None and result.succeeded is False
    assert _FakeEmitter.instances == []


def test_with_a_registrar_the_same_engine_call_registers(datahub_is_importable, monkeypatch):
    """THE CONTROL. The arm above fails for want of a registrar and for nothing else: give
    the same call a registrar that accepts and it succeeds, still without DataHub."""
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    monkeypatch.setenv("MESH_REGISTRAR_URL", "http://stub-registrar")
    sent: list = []

    class _Ok:
        registered = True

        def announcement(self, component):
            return f"registered {component}"

    def _send(url, manifest, **_k):
        sent.append((url, dict(manifest)))
        return _Ok()

    monkeypatch.setattr(mesh_registration, "register_with_mesh", _send)
    result = mesh_registration.register_engine_to_mesh(**_call_kwargs())
    assert result.succeeded is True
    assert len(sent) == 1 and sent[0][0].startswith("http://stub-registrar")
    assert _FakeEmitter.instances == []


def test_the_module_cannot_reach_datahub_at_all():
    """The structural half. The behaviour arms cover two entry points; this reads the
    source, so a third writer added later is caught as well: the module imports nothing
    from ``datahub`` and never reads the GMS address or its token."""
    tree = ast.parse(_SRC)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert not [m for m in imported if m.split(".")[0] == "datahub"], imported
    read = {
        n.value for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
        and n.value in ("DATAHUB_GMS_URL", "DATAHUB_TOKEN")
    }
    assert read == set(), f"the module reads {sorted(read)}"
