"""PRESENTATIONS GO THROUGH THE GATEWAY — and through nothing else.

Per ADR-0006 §Addendum the mesh-registrar is SOLE WRITER of predicate edges into Neo4j +
Weaviate. A presentation that goes through it lands a rendersAs row. There used to be a
fallback: a presentation the gateway did not accept was emitted straight to DataHub, which
landed an AUDIT RECORD and nothing else -- the DataHub->Weaviate materialiser was retired
2026-06-13, so those emissions reached nothing. A silent fallback of that kind rebuilds
this arc's founding failure exactly:

    gateway refuses -> engine emits direct -> log says registered -> rendersAs
    stays 0 -> three components report success while nothing is written.

That fallback is deleted (the architect via Chris, 2026-12-18). A refusal is recorded and,
where time can cure it, retried; with no MESH_REGISTRAR_URL the result is the named
"unregistered" failure.

WHAT THIS SEALS:
  * the gateway is the writer, and the module holds no second one;
  * the three refusal CLASSES are discriminated, because they have OPPOSITE
    repairs behind ONE symptom (rendersAs stays 0):
      - STALE-IMAGE  -> ship the registrar image
      - REFUSED      -> fix the registration
      - unreachable  -> network/credential
  * the IRI convention is inherited: predicate COMPACT, subject/object FULL.

Run: uv run --frozen --with pytest pytest tests/test_presentation_gateway_dispatch.py -v
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_SRC = _REPO / "agent_fleet" / "utils" / "mesh_registration.py"
_MOD_NAME = "mesh_registration__gateway_dispatch_test"


def _mod():
    cached = sys.modules.get(_MOD_NAME)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_MOD_NAME, _SRC)
    m = importlib.util.module_from_spec(spec)
    sys.modules[_MOD_NAME] = m
    try:
        spec.loader.exec_module(m)
    except Exception as exc:  # noqa: BLE001
        sys.modules.pop(_MOD_NAME, None)
        pytest.skip(f"mesh_registration not importable: {type(exc).__name__}: {exc}")
    return m


_MESH = "http://invincible-agent/mesh#"


# ── the refusal classifier: three futures, one symptom ──────────────────────

def test_a_STALE_IMAGE_422_is_named_as_such():
    """An old registrar ignores the presentation fields and refuses because the
    VERB-shaped fields it still requires are absent. That is a deploy problem,
    and direct emit cannot fix it -- saying so is the point."""
    m = _mod()
    cls, detail = m._classify_gateway_refusal(
        422, "verb_iri: field required; endpoint_url: field required"
    )
    assert cls == "gateway-rejected-STALE-IMAGE"
    assert "ship the registrar image" in detail


def test_a_REFUSED_422_is_named_differently():
    """A CURRENT gateway refusing is a registration problem. Same status code,
    opposite repair -- which is exactly why the class exists."""
    m = _mod()
    cls, detail = m._classify_gateway_refusal(
        422, "Contract D: output_uri not found as :OntologyClass"
    )
    assert cls == "gateway-rejected-REFUSED"
    assert "fix the registration" in detail


def test_the_two_422_classes_are_NOT_the_same():
    """THE DISCRIMINATING PAIR. If one 422 answered for both, the log would send
    an operator to ship an image when the manifest is malformed, or to debug a
    manifest when the image is simply old."""
    m = _mod()
    stale, _ = m._classify_gateway_refusal(422, "input_uri: field required")
    refused, _ = m._classify_gateway_refusal(422, "Contract D violation")
    assert stale != refused


@pytest.mark.parametrize("status", [None, 500, 502, 503])
def test_non_422_failures_are_unreachable(status):
    """Transport and credential failures are their own class, repaired at the network or
    the mint, so they must not be conflated with a refusal. There is no direct emit to fall
    back on, and the detail no longer offers one."""
    m = _mod()
    cls, detail = m._classify_gateway_refusal(status, "connection refused")
    assert cls == "gateway-unreachable"
    assert "REPAIR: network or mint" in detail
    assert "stopgap" not in detail


# ── the dispatch: gateway first, and success writes ONCE ───────────────────

def _stub_transport(monkeypatch, m, *, registered, status_code=None, reason=""):
    """Install a fake iagent_mesh transport and capture the manifest sent."""
    import types

    captured = {}

    class _Result:
        def __init__(self):
            self.registered = registered
            self.status_code = status_code
            self.reason = reason

    def _register_with_mesh(url, manifest, component=None, mint=None, timeout=None):
        captured["url"] = url
        captured["manifest"] = manifest
        captured["mint"] = mint
        return _Result()

    fake = types.ModuleType("iagent_mesh.registration_transport")
    fake.register_with_mesh = _register_with_mesh
    pkg = types.ModuleType("iagent_mesh")
    monkeypatch.setitem(sys.modules, "iagent_mesh", pkg)
    monkeypatch.setitem(sys.modules, "iagent_mesh.registration_transport", fake)
    return captured


def test_a_successful_gateway_registration_returns_True(monkeypatch):
    m = _mod()
    cap = _stub_transport(monkeypatch, m, registered=True)
    out = m._emit_presentation_to_registrar(
        registrar_url="http://iagent-mesh-registrar:8080",
        name="presentation_knowledge_document_for_ownershipfact",
        description="renders ownership facts",
        subject_uri="mesh:OwnershipFact",
        object_uri="mesh:KnowledgeDocument",
        archetype="KNOWLEDGE_DOCUMENT",
        expected_fields=["owner"],
        persona_fit=["AUDITOR"],
        domain_fit=["DATA_ENGINEERING"],
        version="0.1.0",
    )
    assert out is True
    assert cap["manifest"]["tool_kind"] == "Presentation"


def test_the_manifest_inherits_the_PER_POSITION_iri_convention(monkeypatch):
    """Predicate COMPACT, subject/object FULL — matching all 24 existing rows.

    Compact inputs are expanded at the ends and the predicate is left alone;
    expanding it would make presentations the only row type with a full verb_iri.
    """
    m = _mod()
    cap = _stub_transport(monkeypatch, m, registered=True)
    m._emit_presentation_to_registrar(
        registrar_url="http://r:8080",
        name="p", description="d",
        subject_uri="mesh:OwnershipFact",       # compact in
        object_uri="mesh:KnowledgeDocument",    # compact in
        archetype="KNOWLEDGE_DOCUMENT",
        expected_fields=[], persona_fit=[], domain_fit=[], version="0.1.0",
    )
    man = cap["manifest"]
    assert man["subject_uri"] == f"{_MESH}OwnershipFact", "subject must go out FULL"
    assert man["object_uri"] == f"{_MESH}KnowledgeDocument", "object must go out FULL"
    assert man["predicate_iri"] == "mesh:rendersAs", "predicate must stay COMPACT"


def test_a_refusal_returns_its_CLASS_not_a_bare_false(monkeypatch):
    """A bare False would collapse three repairs into one silent fallback."""
    m = _mod()
    _stub_transport(monkeypatch, m, registered=False, status_code=422,
                    reason="verb_iri: field required")
    out = m._emit_presentation_to_registrar(
        registrar_url="http://r:8080",
        name="p", description="d",
        subject_uri=f"{_MESH}OwnershipFact",
        object_uri=f"{_MESH}KnowledgeDocument",
        archetype="KNOWLEDGE_DOCUMENT",
        expected_fields=[], persona_fit=[], domain_fit=[], version="0.1.0",
    )
    assert out is not True
    assert out[0] == "gateway-rejected-STALE-IMAGE"


def test_a_REFUSED_presentation_ends_there_and_never_blames_a_missing_registrar(monkeypatch):
    """A registrar IS set and a current gateway refuses the manifest. The call ends at the
    refusal: it returns None, records the component failed, starts no retry, and never
    reaches the no-registrar ending, whose line ("MESH_REGISTRAR_URL is not set") names the
    opposite repair from the reason class logged just above it."""
    import logging

    m = _mod()
    _stub_transport(monkeypatch, m, registered=False, status_code=422,
                    reason="Contract D: output_uri not found as :OntologyClass")
    # The fake transport gets the result type the no-registrar ending imports, so a call
    # that wrongly falls through to that ending RUNS it, and is caught by the assertions
    # below on what it returns and logs, never by a missing name in this test's own fake.
    class _Announced:
        def __init__(self, registered, reason=""):
            self.registered, self.reason = registered, reason

        def announcement(self, component):
            return f"mesh registration: UNREGISTERED ({self.reason}) for {component}"

    monkeypatch.setattr(
        sys.modules["iagent_mesh.registration_transport"], "RegistrationResult", _Announced,
        raising=False,
    )
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    monkeypatch.setenv("MESH_REGISTRAR_URL", "http://r:8080")
    for key, empty in (("components", {}), ("status", m._REG_PENDING), ("last_error", None)):
        monkeypatch.setitem(m._REG_STATE, key, empty)
    retries = []
    monkeypatch.setattr(m, "_start_retry", lambda name, attempt: retries.append(name))

    lines = []

    class _Capture(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = _Capture(level=logging.DEBUG)
    m.logger.addHandler(handler)
    try:
        out = m.register_presentation_to_mesh(
            name="p_refused", description="d",
            subject_uri=f"{_MESH}OwnershipFact",
            object_uri=f"{_MESH}KnowledgeDocument",
            archetype="KNOWLEDGE_DOCUMENT",
        )
    finally:
        m.logger.removeHandler(handler)

    assert out is None, f"a refused presentation returned {out!r}"
    # THE CONTROL: the refusal was reached and reported, so the absence below is not the
    # absence of every line.
    assert any("gateway-rejected-REFUSED" in line and "p_refused" in line for line in lines), lines
    assert not any(m.NO_REGISTRAR_REASON in line for line in lines), lines
    assert not any("UNREGISTERED" in line for line in lines), lines
    assert m.registration_status()["components"]["p_refused"] == m._REG_FAILED
    assert retries == [], "a refusal no wait can cure was retried"


def test_a_transport_exception_does_not_escape(monkeypatch):
    """Registration failure must never crash the engine (ADR-0006): serving
    continues, the verb simply does not route."""
    import types

    m = _mod()

    def _boom(*a, **k):
        raise OSError("connection refused")

    fake = types.ModuleType("iagent_mesh.registration_transport")
    fake.register_with_mesh = _boom
    monkeypatch.setitem(sys.modules, "iagent_mesh", types.ModuleType("iagent_mesh"))
    monkeypatch.setitem(sys.modules, "iagent_mesh.registration_transport", fake)

    out = m._emit_presentation_to_registrar(
        registrar_url="http://r:8080",
        name="p", description="d",
        subject_uri=f"{_MESH}OwnershipFact",
        object_uri=f"{_MESH}KnowledgeDocument",
        archetype="KNOWLEDGE_DOCUMENT",
        expected_fields=[], persona_fit=[], domain_fit=[], version="0.1.0",
    )
    assert out[0] == "gateway-unreachable"


# ── the fallback is retired, and stays retired ─────────────────────────────

def test_the_fallback_is_GONE_and_its_trigger_with_it():
    """The fallback carried a RETIREMENT TRIGGER so that it could not become permanent.
    It was retired by ruling, so the trigger went with it. What must not happen is the
    trigger text going while the emit stays, or the emit coming back: the module names
    no DataHub emitter and reads no GMS address."""
    src = _SRC.read_text(encoding="utf-8")
    assert "RETIREMENT TRIGGER" not in src
    assert "import DatahubRestEmitter" not in src
    assert 'getenv("DATAHUB_GMS_URL")' not in src and 'getenv("DATAHUB_TOKEN")' not in src
    assert "_no_registrar(_PREDICATE_RENDERS_AS, name)" in src, (
        "the no-registrar exit of a presentation is no longer the named failure"
    )


def test_this_module_uses_a_UVICORN_SAFE_logger():
    """THE META-DEFECT'S SEAL. A bare getLogger here propagates to a root that
    uvicorn replaces at startup, so every record this module emits is DROPPED —
    including the three-way fallback classification whose entire purpose is
    telling an operator which repair they need.

    Two engines each hand-rolled this fix on their own named logger and neither
    reached this shared module, which is the one that does the announcing."""
    src = _SRC.read_text(encoding="utf-8")
    assert "ensure_stdout_logger" in src, (
        "mesh_registration went back to a bare getLogger — its records will be "
        "dropped under uvicorn and the fallback classification goes inaudible"
    )
    assert 'logging.getLogger("mesh_registration")' not in src


def test_a_contract_d_refusal_NAMING_a_verb_field_is_still_REFUSED():
    """THE FALSE-POSITIVE ARM, from a bug this suite caught in its own subject.

    'output_uri not found as :OntologyClass' MENTIONS a stale-image field name
    while being the opposite diagnosis. Matching the name alone classified it as
    a stale image and would have sent an operator to ship a perfectly current
    registrar. The signature is the field being reported REQUIRED/MISSING, not
    the field being named.
    """
    m = _mod()
    cls, _ = m._classify_gateway_refusal(
        422, "Contract D: output_uri not found as :OntologyClass in Neo4j"
    )
    assert cls == "gateway-rejected-REFUSED", (
        "a Contract D refusal that happens to name a verb field was misread as a "
        "stale image — the two repairs are opposite"
    )


def test_a_genuine_stale_image_message_still_classifies_as_STALE():
    """The positive control for the tightened signature: pydantic's actual
    'field required' shape must still be recognised."""
    m = _mod()
    for reason in (
        "verb_iri: field required",
        "endpoint_url\n  Field required [type=missing]",
        "input_uri: value is missing",
    ):
        cls, _ = m._classify_gateway_refusal(422, reason)
        assert cls == "gateway-rejected-STALE-IMAGE", f"missed stale signature: {reason!r}"


# ── THE BFF CONVERSION: identity is the CALLER'S, never the carrier's ──────

def test_a_declared_frontend_id_overrides_the_system_sentinel(monkeypatch):
    """THE PROVIDER-IS-NOT-A-FRONTEND DEFECT, prevented one hop up.

    cortex-bff carries a UI's registration; the stamp that lands must be the
    UI's declared identity, not the bff's. Defaulting it to anything the carrier
    knows about itself would put "cortex-bff" in the field the way "engine-f"
    was, and every UI behind that bff would share one menu.
    """
    m = _mod()
    cap = _stub_transport(monkeypatch, m, registered=True)
    m._emit_presentation_to_registrar(
        registrar_url="http://r:8080", name="p", description="d",
        subject_uri=f"{_MESH}OwnershipFact", object_uri=f"{_MESH}KnowledgeDocument",
        archetype="KNOWLEDGE_DOCUMENT", expected_fields=[], persona_fit=[],
        domain_fit=[], version="0.1.0", frontend_id="cortex-ui-desktop",
    )
    assert cap["manifest"]["frontend_id"] == "cortex-ui-desktop"


def test_no_declared_identity_falls_back_to_the_SYSTEM_SENTINEL(monkeypatch):
    """Engine F advertises the universal fallback and has no frontend identity —
    it must stamp the sentinel, not invent a surface name."""
    m = _mod()
    cap = _stub_transport(monkeypatch, m, registered=True)
    monkeypatch.delenv("MESH_FRONTEND_ID", raising=False)
    m._emit_presentation_to_registrar(
        registrar_url="http://r:8080", name="p", description="d",
        subject_uri=f"{_MESH}OwnershipFact", object_uri=f"{_MESH}KnowledgeDocument",
        archetype="KNOWLEDGE_DOCUMENT", expected_fields=[], persona_fit=[],
        domain_fit=[], version="0.1.0",
    )
    assert cap["manifest"]["frontend_id"] == m.SYSTEM_DEFAULT_FRONTEND_ID


def test_undeclared_recomputes_never_reaches_the_wire(monkeypatch):
    """TRI-STATE END TO END. None must not become False on the manifest, or it
    asserts 'not a live view' about a component that never said."""
    m = _mod()
    cap = _stub_transport(monkeypatch, m, registered=True)
    m._emit_presentation_to_registrar(
        registrar_url="http://r:8080", name="p", description="d",
        subject_uri=f"{_MESH}OwnershipFact", object_uri=f"{_MESH}KnowledgeDocument",
        archetype="KNOWLEDGE_DOCUMENT", expected_fields=[], persona_fit=[],
        domain_fit=[], version="0.1.0",
    )
    assert "recomputes" not in cap["manifest"]


def test_a_declared_live_view_DOES_reach_the_wire(monkeypatch):
    """The positive control: Ruling 9 needs the declaration to survive transport."""
    m = _mod()
    cap = _stub_transport(monkeypatch, m, registered=True)
    m._emit_presentation_to_registrar(
        registrar_url="http://r:8080", name="p", description="d",
        subject_uri=f"{_MESH}AssetProfile", object_uri=f"{_MESH}AssetStateMetric",
        archetype="ASSET_STATE_METRIC", expected_fields=[], persona_fit=[],
        domain_fit=[], version="0.1.0", frontend_id="cortex-ui-desktop",
        recomputes=True,
    )
    assert cap["manifest"]["recomputes"] is True


@pytest.fixture(scope="module", autouse=True)
def _put_the_loaded_module_back():
    """PUT sys.modules BACK. This file registers a module it loaded by path under a private
    name; left behind it is a name every later file can resolve to this file's copy. The prior
    state -- present OR absent -- is recorded before the first test and restored after the last."""
    saved = {n: (n in sys.modules, sys.modules.get(n)) for n in (_MOD_NAME,)}
    yield
    for n, (had, prior) in saved.items():
        if had:
            sys.modules[n] = prior
        else:
            sys.modules.pop(n, None)
