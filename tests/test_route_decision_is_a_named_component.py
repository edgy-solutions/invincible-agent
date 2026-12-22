"""`route_decision` is a named OpenAPI component, and the component describes exactly what is emitted.

Cortex generates its types from docs/api/cortex-bff.openapi.json. The event travels over the stream, so
no route references the component; these tests are what keeps the model and the projector together.
Hermetic: builds materializations, calls the pure projector. No cluster.
"""
from __future__ import annotations

import json
import sys
import typing
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from iagent.gateway import _project_route_decision  # noqa: E402
from iagent.route_decision_model import RouteDecision, component_schemas  # noqa: E402


def _mat(**fields) -> dict:
    entries = []
    for label, value in fields.items():
        if isinstance(value, bool):
            entries.append({"label": label, "boolValue": value})
        elif isinstance(value, float):
            entries.append({"label": label, "floatValue": value})
        elif isinstance(value, int):
            entries.append({"label": label, "intValue": value})
        else:
            entries.append({"label": label, "text": str(value)})
    return {"metadataEntries": entries}


_TABLE = "http://invincible-agent/idp#Table"
_VERB = "http://invincible-agent/idp#describeTable"
_POOL = json.dumps([{"uri": _TABLE, "label": "Table", "score": 0.81}])
_EXCLUDED = json.dumps([
    {"verb": "a", "reason": "arity"},
    {"verb": "b", "reason": "needs_instance", "disposal": "flagged"},
])
_FLAGGED_ONLY = json.dumps([{"verb": "b", "reason": "needs_instance", "disposal": "flagged"}])

_CASES = {
    "specialist_match": dict(
        route_status="matched", subject_uri=_TABLE, verb_iri=_VERB, subject_confidence=0.9,
        verb_confidence=0.8, handler_endpoint="http://engine-w:8080/run", handler_provider="engine_w",
        classify_called=True, candidate_count=3, owner_persona="analyst", reason_code="ok",
    ),
    "handler_named_from_endpoint": dict(
        route_status="matched", subject_uri=_TABLE, verb_iri=_VERB,
        handler_endpoint="http://iagent-cortex-bff:8000/seed",
    ),
    "fallback_structured": dict(
        route_status="no_match", subject_uri="UNKNOWN", verb_iri="UNKNOWN",
        fallback_reason="instance_not_found",
    ),
    "fallback_derived": dict(
        route_status="no_match", subject_uri=_TABLE, verb_iri="UNKNOWN",
    ),
    "infra_error": dict(route_status="infra_error", subject_uri="UNKNOWN", verb_iri="UNKNOWN"),
    "candidates_and_exclusions": dict(
        route_status="no_match", subject_uri=_TABLE, verb_iri="UNKNOWN", subject_candidates=_POOL,
        eligibility_excluded=_EXCLUDED, fallback_reason="no_compatible_verbs",
    ),
    "matched_with_flags_only": dict(
        route_status="matched", subject_uri=_TABLE, verb_iri=_VERB,
        handler_endpoint="http://engine-w:8080/run", subject_candidates=_POOL,
        eligibility_excluded=_FLAGGED_ONLY,
    ),
    "registry_unavailable": dict(
        route_status="no_match", subject_uri=_TABLE, verb_iri="UNKNOWN",
        subject_instance_match="registry_unavailable", subject_extracted_identifier="Customer 360",
    ),
    "acting": dict(
        route_status="matched", subject_uri=_TABLE, verb_iri=_VERB,
        handler_endpoint="http://engine-w:8080/run", acting_persona="finance",
        acting_domains="finance,hr",
    ),
    "no_route_status": dict(subject_uri="UNKNOWN", verb_iri="UNKNOWN"),
}


@pytest.mark.parametrize("name", sorted(_CASES))
def test_component_describes_exactly_what_is_emitted(name):
    p = _project_route_decision(_mat(**_CASES[name]))
    assert p is not None
    model = RouteDecision.model_validate(p)  # extra=forbid: a new key in the projector fails here
    again = json.dumps(model.model_dump(mode="json", exclude_unset=True))
    assert again == json.dumps(p)


def test_fallback_reason_is_present_only_on_a_fallback():
    matched = _project_route_decision(_mat(**_CASES["specialist_match"]))
    assert matched["fallback"] is False and "fallback_reason" not in matched
    for name in ("fallback_structured", "fallback_derived", "infra_error"):
        p = _project_route_decision(_mat(**_CASES[name]))
        assert p["fallback"] is True
        assert isinstance(p["fallback_reason"], str) and p["fallback_reason"]


def _supervisor_statuses() -> set[str]:
    from iagent.defs import dynamic_supervisor as ds

    # Derived, not named: a new _ROUTING_ status the supervisor can write must reach the Literal.
    return {v for k, v in vars(ds).items() if k.startswith("_ROUTING_") and isinstance(v, str)}


def test_every_route_status_the_supervisor_writes_is_in_the_literal():
    literal = typing.get_args(RouteDecision.model_fields["route_status"].annotation)
    statuses = _supervisor_statuses()
    assert {"matched", "no_match", "infra_error"} <= statuses
    assert set(literal) == statuses | {""}


def _openapi_over(monkeypatch, existing: dict) -> dict:
    from iagent import gateway

    base = {"openapi": "3.1.0", "paths": {}, "components": {"schemas": dict(existing)}}
    monkeypatch.setattr(gateway, "_default_openapi", lambda: json.loads(json.dumps(base)))
    monkeypatch.setattr(gateway.app, "openapi_schema", None)
    return gateway.app.openapi()


def test_a_same_name_component_with_a_different_schema_is_refused(monkeypatch):
    with pytest.raises(RuntimeError, match="RouteDecision"):
        _openapi_over(monkeypatch, {"RouteDecision": {"type": "object", "properties": {}}})


def test_a_same_name_component_with_the_same_schema_is_kept(monkeypatch):
    same = component_schemas()["RouteDecision"]
    doc = _openapi_over(monkeypatch, {"RouteDecision": same})
    assert doc["components"]["schemas"]["RouteDecision"] == same
    for name in component_schemas():
        assert name in doc["components"]["schemas"], name


def _committed() -> dict:
    return json.loads((_ROOT / "docs" / "api" / "cortex-bff.openapi.json").read_text(encoding="utf-8"))


def test_committed_openapi_carries_the_component_and_no_route_references_it():
    doc = _committed()
    schemas = doc["components"]["schemas"]
    for name, schema in component_schemas().items():
        assert schemas.get(name) == schema, name
    assert "#/components/schemas/RouteDecision" not in json.dumps(doc["paths"])
    assert "default" not in schemas["RouteDecision"]["properties"]["fallback_reason"]
    assert "fallback_reason" not in schemas["RouteDecision"]["required"]
