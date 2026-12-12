"""`register_engine_to_mesh` takes a `capability` (and, for `none`, a `capability_reason`).

Architect, 12-07: each action declares its capability where it is declared, and the loader refuses
an action with none. The helper is the first loader: it refuses a missing, empty or non-string id,
a `none` with no reason, and a reason on any other id. It refuses BEFORE it asks whether registration
is enabled (so a bad declaration is caught in every environment), logs the verb, returns the
not-registered result, and never raises. The values are declared FOR THE CAPABILITY FILE: they are
never emitted, so the live registration payload stays byte-identical.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from agent_fleet.utils import mesh_registration as mr  # noqa: E402

_REASON = "the general fallback; it serves no named capability"
_MARK = "zz-capability-marker"
_WHY = "zz-reason-marker"


def _kw(**over):
    base = dict(name="engine_a_test", description="test engine", verb="mesh:capProbe",
                input_uri="mesh:AgentTask", output_uri="mesh:AgentResponse",
                endpoint_url="http://engine-a:8081/analyze", capability="planning")
    base.update(over)
    return base


def _enabled(monkeypatch, on: bool):
    if on:
        monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
        monkeypatch.setenv("MESH_REGISTRAR_URL", "http://stub-registrar")
    else:
        monkeypatch.delenv("MESH_REGISTER_ON_STARTUP", raising=False)


def _capture(monkeypatch):
    sent: list = []

    class _Ok:
        registered = True

        def announcement(self, component):
            return f"registered {component}"

    def _send(url, manifest, **_k):
        sent.append(dict(manifest))
        return _Ok()

    monkeypatch.setattr(mr, "register_with_mesh", _send)
    return sent


_BAD = [
    pytest.param(dict(capability=""), id="empty"),
    pytest.param(dict(capability="   "), id="blank"),
    pytest.param(dict(capability=None), id="not-a-string"),
    pytest.param(dict(capability=7), id="a-number"),
    pytest.param(dict(capability="none"), id="none-without-reason"),
    pytest.param(dict(capability="none", capability_reason=""), id="none-empty-reason"),
    pytest.param(dict(capability="none", capability_reason="  "), id="none-blank-reason"),
    pytest.param(dict(capability="planning", capability_reason="why"), id="reason-on-an-id"),
]


@pytest.mark.parametrize("enabled", [False, True], ids=["disabled", "enabled"])
@pytest.mark.parametrize("over", _BAD)
def test_a_bad_declaration_is_refused_not_raised_and_sends_nothing(monkeypatch, caplog, enabled, over):
    _enabled(monkeypatch, enabled)
    sent = _capture(monkeypatch)
    with caplog.at_level("ERROR"):
        res = mr.register_engine_to_mesh(**_kw(**over))
    assert res.succeeded is False and res.verb == "mesh:capProbe" and res.reason
    assert sent == [], "a refused declaration must not register"
    assert any("mesh:capProbe" in r.getMessage() for r in caplog.records), "the log names the verb"


def test_capability_has_no_default():
    kw = _kw()
    del kw["capability"]
    with pytest.raises(TypeError):
        mr.register_engine_to_mesh(**kw)


def test_a_valid_declaration_registers_and_neither_value_is_emitted(monkeypatch):
    _enabled(monkeypatch, True)
    sent = _capture(monkeypatch)
    a = mr.register_engine_to_mesh(**_kw(capability=_MARK))
    b = mr.register_engine_to_mesh(**_kw(capability="none", capability_reason=_WHY))
    assert a.succeeded and b.succeeded and len(sent) == 2
    blob = json.dumps(sent, default=str)
    assert _MARK not in blob and _WHY not in blob and "capability" not in blob
    assert sent[0] == sent[1], "the payload does not depend on the declaration"


def test_the_datahub_emit_carries_neither_value(monkeypatch):
    sys.path.insert(0, str(_REPO / "tests"))
    from test_mesh_registration import _FakeEmitter, _FakeEmittedMcp, _FakeMlModelProps  # noqa: PLC0415

    _FakeEmitter.instances = []
    mods = {
        "datahub": types.ModuleType("datahub"),
        "datahub.emitter": types.ModuleType("datahub.emitter"),
        "datahub.metadata": types.ModuleType("datahub.metadata"),
        "datahub.emitter.mcp": types.ModuleType("datahub.emitter.mcp"),
        "datahub.emitter.rest_emitter": types.ModuleType("datahub.emitter.rest_emitter"),
        "datahub.metadata.schema_classes": types.ModuleType("datahub.metadata.schema_classes"),
    }
    mods["datahub.emitter.mcp"].MetadataChangeProposalWrapper = _FakeEmittedMcp
    mods["datahub.emitter.rest_emitter"].DatahubRestEmitter = _FakeEmitter
    mods["datahub.metadata.schema_classes"].MLModelPropertiesClass = _FakeMlModelProps
    for k, v in mods.items():
        monkeypatch.setitem(sys.modules, k, v)
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    monkeypatch.delenv("MESH_REGISTRAR_URL", raising=False)
    monkeypatch.setenv("DATAHUB_GMS_URL", "http://fake-gms:8080")
    res = mr.register_engine_to_mesh(**_kw(capability="none", capability_reason=_WHY))
    assert res.succeeded
    props = _FakeEmitter.instances[0].emitted[0].aspect.customProperties
    blob = json.dumps(props, default=str)
    assert _WHY not in blob and "capability" not in blob and '"none"' not in blob


def test_none_with_its_reason_registers(monkeypatch):
    _enabled(monkeypatch, True)
    sent = _capture(monkeypatch)
    assert mr.register_engine_to_mesh(**_kw(capability="none", capability_reason=_REASON)).succeeded
    assert len(sent) == 1
