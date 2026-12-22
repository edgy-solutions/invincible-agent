"""The shape of the `route_decision` event, published as the OpenAPI component `RouteDecision`.

`gateway._project_route_decision` builds this payload as a plain dict and stays the single
producer. These models describe that dict for consumers that generate types from
docs/api/cortex-bff.openapi.json. They are never used to build the event, so they cannot
change what is emitted; tests/test_route_decision_is_a_named_component.py checks that every
projection validates against them and round-trips byte for byte. Pure: imports no gateway.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class RouteDecisionAbout(BaseModel):
    """The subject the question was grounded to, and how far the instance lookup got."""

    model_config = ConfigDict(extra="forbid")

    label: str
    uri: str
    confidence: float
    instance_resolved: bool
    instance_identifier: str
    instance_label: str
    extracted_identifier: str | None
    instance_match: str | None
    instance_detail: str | None


class RouteDecisionAction(BaseModel):
    """The verb chosen for the subject, with the classifier's confidence and candidate count."""

    model_config = ConfigDict(extra="forbid")

    label: str
    iri: str
    confidence: float
    classify_called: bool
    candidate_count: int
    owner_persona: str | None


class RouteDecisionHandledBy(BaseModel):
    """The engine or handler that took the question. On a fallback this is the generalist."""

    model_config = ConfigDict(extra="forbid")

    engine_name: str
    provider: str
    endpoint_url: str | None


class RouteDecisionActing(BaseModel):
    """The caller persona and domains the decision was computed under."""

    model_config = ConfigDict(extra="forbid")

    persona: str | None
    domains: list[str]


def _drop_default(schema: dict[str, Any]) -> None:
    schema.pop("default", None)


class RouteDecision(BaseModel):
    """One routing decision, as the `route_decision` stream event carries it.

    The event travels over the stream, not a route response, so no route references this
    component. `fallback_reason` is present only when `fallback` is true.
    """

    model_config = ConfigDict(extra="forbid")

    about: RouteDecisionAbout
    action: RouteDecisionAction
    handled_by: RouteDecisionHandledBy
    route_status: Literal["matched", "no_match", "infra_error", ""] = Field(
        description=(
            "The supervisor writes exactly matched, no_match or infra_error "
            "(the _ROUTING_* constants in defs/dynamic_supervisor.py, set by _classify_route; "
            "matched also comes from direct_dispatch.py). An empty string means the record "
            "carried no route_status."
        ),
    )
    reason_code: str | None
    fallback: bool
    acting: RouteDecisionActing
    fallback_reason: str = Field(
        default=None,  # type: ignore[assignment]
        json_schema_extra=_drop_default,
        description=(
            "Present only when fallback is true, and then never empty. The supervisor's "
            "structured reason: subject_unknown, instance_not_found, no_compatible_verbs, "
            "domain_scope_excluded, no_verb_classified or infra_error. For records without "
            "one, the projector derives no_subject, no_compatible_verbs, no_predicate_matched "
            "or infra_error. Absent when fallback is false."
        ),
    )
    candidates: list[Any] = Field(
        description="The resolver's candidate pool, winner and losers, carried as the supervisor recorded it.",
    )
    excluded: list[Any] = Field(
        description="Rows the eligibility gates removed, carried as recorded (every row whose disposal is not 'flagged').",
    )
    flags: list[dict[str, Any]] = Field(
        description="Rows the eligibility gates kept but flagged (disposal == 'flagged'), carried as recorded.",
    )


def component_schemas() -> dict[str, dict[str, Any]]:
    """RouteDecision and its nested models, keyed by component name."""
    schema = RouteDecision.model_json_schema(ref_template="#/components/schemas/{model}")
    out = dict(schema.pop("$defs", {}))
    out["RouteDecision"] = schema
    return out
