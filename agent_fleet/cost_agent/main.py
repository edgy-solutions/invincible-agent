"""engine-cost — per-lot production cost accounting over notional data.

A deterministic, typed, mesh-registered engine on the ADR-0045 template. Six verbs, both
Contract D ends declared in `setup/ontologies/cost_extension.ttl`, slots declared from the
first registration.

WHY THIS ENGINE EXISTS, and it gates two ADR chains:
  * ADR-0049 — affordability's THIRD SOURCE. Under mesh-mediated composition a composing
    verb calls sibling VERBS; without these there is nothing to call.
  * ADR-0047 — the computation its export package CARRIES. `pricing.py` is shipped
    byte-identical to a recipient, which is why that module imports nothing from this one.

THE DIRECTION OF IMPORT IS A CONSTRAINT, NOT A HABIT: pricing.py -> (nothing here).
entities/seed/measures may import pricing; pricing may never import them. If that arrow
ever inverts, the export stops being isolable and ADR-0047 §3's premise quietly becomes
false with no test failing.

DO NOT VERIFY REGISTRATION BY ASKING THIS ENGINE ABOUT ITSELF. `/health` reports this
process's in-process verb table and returns the full count when the mesh holds bare
endpoints, when the engine never re-registered, and when the reregister job was never
created — all three measured on Engine F. Ask the GRAPH, by name (runbook §9).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from decimal import Decimal
from typing import Any, Optional

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

try:  # flat in the image (/app), packaged in the repo — see §5 of the engine runbook
    import canvas
    import instances
    import measures
    import slots as slot_decls
    from entities import (
        COST, CostState, NotInModel, SourceUnavailable, Unentitled, VintageRequired,
    )
    from pricing import CompositionError
    from seed import build_state, check_consistency
    import seed
    from utils.subject_coverage import assert_subject_coverage as _assert_coverage
    from utils import answer_exports
    from utils.recipient_readers import can_read_recipient
    from utils.export_capability import can_export
except ImportError:
    from agent_fleet.cost_agent import canvas
    from agent_fleet.cost_agent import instances
    from agent_fleet.cost_agent import measures
    from agent_fleet.cost_agent import slots as slot_decls
    from agent_fleet.cost_agent.entities import (
        COST, CostState, NotInModel, SourceUnavailable, Unentitled, VintageRequired,
    )
    from agent_fleet.cost_agent.pricing import CompositionError
    from agent_fleet.cost_agent.seed import build_state, check_consistency
    from agent_fleet.cost_agent import seed
    from agent_fleet.utils.subject_coverage import assert_subject_coverage as _assert_coverage
    from agent_fleet.utils import answer_exports
    from agent_fleet.utils.recipient_readers import can_read_recipient
    from agent_fleet.utils.export_capability import can_export

# TRANSPORT AUTH (OBSERVE). One implementation, from the mesh membership package: validate
# whatever arrives, log the caller posture per request, REFUSE NOTHING until
# REQUIRE_TRANSPORT_AUTH flips. The announcement is the pre-positioned string the contract
# phase's fresh-deploy test asserts against — an engine that takes the dependency but loses
# the announcement has a real posture the gauge cannot read.
from iagent_mesh.transport_auth import announce as _announce_transport_auth
from iagent_mesh.transport_auth import current_caller as _current_caller
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth

log = logging.getLogger("engine-cost")

COMPONENT = "engine-cost"
DOMAIN = "PRODUCTION_COST"          # MUST match the prime manifest entry, or the resolver
                                    # asks for a domain the classes are not in and gets a
                                    # silent UNKNOWN cascade (setup/prime_databases.py).
PORT = int(os.getenv("PORT", "8097"))

#: The persona these verbs are owned by. Named once, read at every registration.
OWNER_PERSONA = "COST_ANALYST"
DOMAINS = [DOMAIN]

MESH = "http://invincible-agent/mesh#"

_announce_transport_auth(component=COMPONENT)


# -----------------------------------------------------------------------------
# Verb catalog - the registration source, read twice
# -----------------------------------------------------------------------------
#
# ONE TABLE, READ BY THE ROUTES AND BY THE REGISTRATION, so the mesh and the served surface
# cannot disagree about which verbs exist.
#
# THE DESCRIPTIONS ARE THE ROUTING SIGNAL and the ANTI-SYNONYMS ARE LOAD-BEARING: they keep
# a verb out of traffic that belongs to its neighbour. The sharpest pair here is
# `cost_lot_breakdown` against `cost_price_composition` - BOTH decompose the same total, one
# by accounting bucket and one by burden step, and a question aimed at either would
# otherwise reach both.
CATALOGUE: list[dict[str, Any]] = [
    {
        "fn": "cost_lot_breakdown",
        "verb": "mesh:costLotBreakdown",
        "capability": "cost-analysis",
        "synonyms": ["what did lot 4 cost", "cost breakdown for a lot",
                     "where did the money go on a lot", "lot cost by category"],
        "anti_synonyms": ["how did the price build up", "what is the overhead rate",
                          "is cost per unit falling", "which rates were assumed"],
    },
    {
        "fn": "cost_unit_price_trend",
        "verb": "mesh:costUnitPriceTrend",
        "capability": "cost-analysis",
        "synonyms": ["is cost per unit falling", "unit price across lots",
                     "are we getting cheaper", "unit cost trend"],
        "anti_synonyms": ["what did one lot cost", "how did the price build up",
                          "what is the labor split"],
    },
    {
        "fn": "cost_rate_comparison",
        "verb": "mesh:costRateComparison",
        "capability": "cost-analysis",
        "synonyms": ["applied versus estimated rates", "did the rates move",
                     "how do actual rates compare to the estimate"],
        "anti_synonyms": ["what is the rate table", "what did the lot cost",
                          "is unit price falling"],
    },
    {
        "fn": "cost_labor_composition",
        "verb": "mesh:costLaborComposition",
        "capability": "cost-analysis",
        "synonyms": ["labor split for a lot", "touch versus support hours",
                     "how much is program management", "what is the labor mix"],
        "anti_synonyms": ["what did the lot cost in total", "how did the price build up",
                          "what are the material costs"],
    },
    {
        "fn": "cost_price_composition",
        "verb": "mesh:costPriceComposition",
        "capability": "cost-analysis",
        "synonyms": ["how did the price build up", "show the burden stack",
                     "what is in the price", "base to price walk"],
        "anti_synonyms": ["what did the lot cost by category", "is unit price falling",
                          "what is the labor split"],
    },
    {
        "fn": "cost_category_breakdown",
        "verb": "mesh:costCategoryBreakdown",
        "capability": "cost-analysis",
        # ⚠ "how did the price build up" WAS HERE AND IT IS cost_price_composition's.
        # Measured on the live fleet 2026-09-12: with that phrase declared on both verbs,
        # `find_tool` returned costPriceComposition under subject ProductionLot and
        # costCategoryBreakdown under subject CostCategory — SO THE PHRASE DECIDED NOTHING
        # and whichever subject won chose the answer. A synonym claimed by two verbs cannot
        # discriminate, which is the one job a synonym has.
        #
        # It also contradicted the anti-synonym directly below: this verb declared "show the
        # burden stack" as a phrase to stay away from while claiming "how did the price build
        # up", and those are the same question in different words. The contradiction was
        # invisible because each list was read on its own.
        "synonyms": ["where did the money go", "which cost bucket grew",
                     "what proportion was material", "how does the cost split by category",
                     "what share of the total was each bucket"],
        # THE SHARPEST ANTI-SYNONYM PAIR IN THIS ENGINE. cost_lot_breakdown reports what each
        # bucket COST; this reports what SHARE each bucket IS and how that share MOVED. A
        # question aimed at either would otherwise reach both, because they decompose the
        # same total along the same axis.
        "anti_synonyms": ["what did lot 4 cost", "what were the labor hours",
                          "show the burden stack", "how did the price build up",
                          "which rates were applied"],
    },
    {
        "fn": "cost_supplier_concentration",
        "verb": "mesh:costSupplierConcentration",
        "capability": "cost-analysis",
        "synonyms": ["how concentrated is purchasing", "which suppliers are above the threshold",
                     "are we dependent on one supplier", "supplier concentration"],
        "anti_synonyms": ["what did material cost", "where did the money go by category",
                          "what is the labor split"],
    },
    {
        "fn": "cost_rate_assumptions",
        "verb": "mesh:costRateAssumptions",
        "capability": "cost-analysis",
        "synonyms": ["what rates are we using", "the rate table",
                     "what escalation was applied", "which assumptions produced this"],
        "anti_synonyms": ["did the rates move against the estimate", "what did the lot cost"],
    },
    {
        "fn": "package_export",
        "verb": "mesh:packageExport",
        "capability": "cost-analysis",
        "synonyms": ["export a validation package for a customer",
                     "produce the customer package", "release the cost figures to a customer",
                     "package the lots this customer may see"],
        # A DISCLOSURE IS NOT A REPORT. Every anti-synonym here is a question about figures
        # the asker may already see; this verb is about RELEASING a bounded set to an outside
        # party, and the two must not collide because one of them leaves the building.
        "anti_synonyms": ["what did lot 4 cost", "where did the money go",
                          "show me the price build-up", "which suppliers are concentrated"],
    },
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Boot checks, then register every verb with the mesh.

    FLAT FIRST. In the image, /app IS this directory, so `utils` is a sibling top-level
    module and `agent_fleet` does not exist at all. Engine P got this backwards once and
    paid a full roll: the import failed, the helper became None, and twelve registrations
    were skipped WHILE THE ENGINE REPORTED HEALTHY.
    """
    check_consistency(STATE)
    _assert_declarations_cover_verbs()
    # BOTH DIRECTIONS OF SUBJECT COVERAGE, and neither failure has a symptom at the engine.
    # "Can every verb's subject be FOUND?" — a gap appears only when a speaker omits the slot
    # and the elicitation offers free text. "Does every findable subject LEAD somewhere?" — a
    # name resolves, the router sets a subject, and the question dies one hop later with
    # nothing to blame. Engine F shipped `unsupported` for a class it ROUTED ON and found it
    # by running the engine rather than reading it; this raises at startup instead.
    _assert_coverage(
        component=COMPONENT,
        resolvable=instances._RESOLVABLE,
        verb_subjects=_all_subjects(),
        no_verb_by_design=instances._NO_VERB_BY_DESIGN,
        not_enumerable=instances._NOT_ENUMERABLE,
        resolvable_name="instances._RESOLVABLE",
    )
    log.info(
        "engine-cost boot OK: %d lots, %d rate sets, %d verbs",
        len(STATE.lots), len(STATE.rates), len(measures.VERBS),
    )

    register_engine_to_mesh = None
    engine_mint = None
    try:
        from utils.mesh_registration import engine_mint, register_engine_to_mesh
    except ImportError:
        try:
            from agent_fleet.utils.mesh_registration import engine_mint, register_engine_to_mesh
        except ImportError:  # pragma: no cover - local runs without the fleet extra
            register_engine_to_mesh = None

    if register_engine_to_mesh is None:
        # SAY SO. A registration that silently does not happen leaves an engine that passes
        # every probe and answers nothing - the failure mode with no symptom, and exactly
        # what ADR-0046 documented about Engine B.
        log.warning("[engine-cost] mesh registration helper unavailable - NO verbs registered")
        yield
        return

    # The SERVICE is iagent-engine-cost. The IMAGE is cost-agent. The two differ on purpose.
    base = os.getenv("ENGINE_COST_PUBLIC_URL", "http://iagent-engine-cost:8097").rstrip("/")

    # IDENTITY IS AN ARGUMENT, NEVER DERIVED FROM THE COMPONENT NAME. Both the client id and
    # the env var holding its secret are named HERE, at this call site. Engine P's provider
    # registration was first written with a neighbour's deployment name and minting failed
    # 401 SILENTLY while the verb registrations beside it succeeded.
    _mint = engine_mint(client_id="iagent-cost-agent",
                        secret_env="ENGINE_COST_CLIENT_SECRET")

    registered, failed = [], []
    for entry in CATALOGUE:
        fn_name = entry["fn"]
        try:
            register_engine_to_mesh(
                mint=_mint,
                # ONE NAME PER (VERB, SUBJECT). The registration NAME is the tool_urn, and
                # the registrar's compensate-on-rescope sweep DELETES rows matching
                # (tool_urn, verb_iri) whose input_uri differs - so registering a second
                # subject under one name silently replaces the first rather than adding.
                name="engine_cost_production_cost",
                description=_DESCRIPTIONS[fn_name],
                verb=entry["verb"],
                capability=entry["capability"],
                input_uri=measures.INPUT_URI[fn_name],
                output_uri=measures.OUTPUT_URI[fn_name],
                verb_synonyms=entry["synonyms"],
                verb_anti_synonyms=entry.get("anti_synonyms"),
                endpoint_url=f"{base}/measure/{fn_name}",
                owner_persona=OWNER_PERSONA,
                domains=DOMAINS,
                cost_class="fast",
                # DECLARED FROM DAY ONE - what makes `rate_vintage`'s refusal reachable by
                # the router at all, rather than a rule only this process knows.
                slots=slot_decls.slots_for(fn_name),
            )
            registered.append(entry["verb"])
        except Exception as exc:  # pragma: no cover
            # Best-effort, matching the fleet's posture: a failed registration means this
            # verb is not routable yet, NOT that the engine is down. But SAY WHICH.
            failed.append(entry["verb"])
            log.error("[engine-cost] registration failed for %s: %s", entry["verb"], exc)

    # ── THE INSTANCE PROVIDER ───────────────────────────────────────────────────────────
    # WITHOUT THESE TWO, THIS ENGINE MAKES NO CLAIM ON ITS OWN LOTS. Measured 2026-09-11:
    # four cost questions carrying "lot 4" and "lot 3" were preempted onto `fin:WBSElement`
    # at exactly 0.500 — engine-fin's scorer matching THE BARE DIGIT against `instance_id`,
    # a hit `banana 4` reproduces — and the post-preemption check correctly abstained. The
    # classifier had already resolved `cost:Supplier` at 0.92 and that answer was discarded,
    # because a phone-book hit OVERRIDES `resolved_uri` and cost had no competing claim.
    #
    # A SCOPE RULE NEEDS SOMETHING TO PREFER. That is what registering these supplies.
    for spec in (
        {
            "name": "engine_cost_production_cost_resolve_instance",
            "verb": "mesh:resolveInstance",
            "capability": "entity-resolution",
            "input_uri": MESH + "InstanceIdentifier",
            "output_uri": MESH + "InstanceResolution",
            "endpoint": "resolve_instance",
            "synonyms": ["which lot", "which supplier", "which rate table",
                         "resolve name", "look up by name"],
            "description": (
                "Resolves a spoken production-cost name — a production lot, supplier, "
                "program, cost category, rate table or disclosure recipient — to its "
                "identifier in the cost model, by exact match then contained phrase then "
                "token overlap. Returns candidates with class URI, label and score, highest "
                "first. An empty list is a first-class answer: the provider abstains below "
                "its floor rather than offering a least-bad match. A BARE NUMBER IS NOT A "
                "NAME here unless the caller supplies the class — this engine's lot "
                "identifiers are bare integers, and a provider that claimed every digit in "
                "the fleet is the defect this one was built in response to."
            ),
        },
        {
            "name": "engine_cost_production_cost_enumerate_instances",
            "verb": "mesh:enumerateInstances",
            "capability": "entity-resolution",
            "input_uri": MESH + "InstanceClass",
            "output_uri": MESH + "InstanceEnumeration",
            "endpoint": "enumerate_instances",
            "synonyms": ["which lots", "list suppliers", "what rate tables",
                         "show me the options", "enumerate"],
            "description": (
                "Lists the members of a production-cost class — lots, suppliers, cost "
                "categories, rate tables, disclosure recipients — so an elicitation can "
                "offer a menu for a slot the speaker never filled. Answers with one of "
                "three outcomes: members (the list, and a menu is legitimate), too_many "
                "(the class is real and larger than a menu, with its count), or unsupported "
                "(this provider does not hold that class). The refusal is a first-class "
                "answer: free text is permitted where a provider REPORTS unboundedness, "
                "never where nobody attempted enumeration."
            ),
        },
    ):
        try:
            # CONTRACT D: mesh:InstanceIdentifier, mesh:InstanceResolution, mesh:InstanceClass
            # and mesh:InstanceEnumeration must ALREADY EXIST as :OntologyClass nodes or this
            # is a PERMANENT 422 with no retry. All four are declared in
            # setup/ontologies/mesh_system.ttl and engine-fin already registers against them,
            # which is why this engine can register against them without a new declaration.
            register_engine_to_mesh(
                mint=_mint,
                name=spec["name"],
                description=spec["description"],
                verb=spec["verb"],
                capability=spec["capability"],
                input_uri=spec["input_uri"],
                output_uri=spec["output_uri"],
                verb_synonyms=spec["synonyms"],
                endpoint_url=f"{base}/{spec['endpoint']}",
                owner_persona=OWNER_PERSONA,
                domains=DOMAINS,
                cost_class="fast",
                provider="engine_cost_production_cost",
                timeout_s=5.0,
            )
            registered.append(spec["verb"])
        except Exception as exc:  # pragma: no cover
            failed.append(spec["verb"])
            log.error("[engine-cost] %s provider registration failed: %s", spec["verb"], exc)

    log.info("[engine-cost] registered %d verb(s): %s", len(registered), registered)
    if failed:
        log.error("[engine-cost] %d verb(s) NOT registered: %s", len(failed), failed)
    yield


app = FastAPI(
    lifespan=lifespan,
    **_docs_kwargs(),   # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth(COMPONENT))],
    title="engine-cost — production cost accounting",
    description=(
        "Per-lot cost accounting over notional data. Deterministic verbs, declared slots, "
        "and a pricing composition written to be exported byte-identical (ADR-0047)."
    ),
    version="0.1.0",
)

try:  # pragma: no cover - import path differs by runtime
    from utils.process_log import ProcessLog  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.process_log import ProcessLog
app.add_middleware(ProcessLog)  # last, so outermost

# Readiness waits for registration, with a deadline and a loud failure (see utils.mesh_registration).
try:  # pragma: no cover - import path differs by runtime
    from utils.mesh_registration import mount_readiness as _mount_readiness
except ImportError:  # pragma: no cover
    from agent_fleet.utils.mesh_registration import mount_readiness as _mount_readiness
_mount_readiness(app)

# ── /version ────────────────────────────────────────────────────────────────────────
# ONE IMPLEMENTATION, MOUNTED PER SERVICE. The import dance matches the other utils:
# engine images flatten `agent_fleet/utils` -> `/app/utils`, the bff image keeps the
# package path. Reports the sha BAKED INTO THE IMAGE, never one a chart injected.
try:  # pragma: no cover - import path differs by runtime
    from utils.version_endpoint import mount_version as _mount_version
except ImportError:  # pragma: no cover
    from agent_fleet.utils.version_endpoint import mount_version as _mount_version
_mount_version(app, COMPONENT)


#: Built once at import of the module's state, not at request time. `build_state` performs
#: no I/O and no clock read, so this is deterministic across replicas — two pods answer
#: identically, which a composing verb depends on.
STATE: CostState = build_state()


def _assert_declarations_cover_verbs() -> None:
    """Every servable verb must be declared and typed, and vice versa.

    DERIVED, NOT REMEMBERED. Engine F's `unsupported`-for-a-routed-class defect came from a
    set someone listed instead of computing; this asserts the three tables against each
    other at boot so a seventh verb cannot be added to one and forgotten in the others.
    """
    servable = set(measures.VERBS)
    outputs = set(measures.OUTPUT_URI)
    inputs = set(measures.INPUT_URI)
    declared = set(slot_decls.all_declarations())
    # THE CATALOGUE IS THE FIFTH TABLE, and it was the blind axis. This check compared four and
    # let the fifth drift: a verb present in VERBS and absent from CATALOGUE is servable by
    # direct call and INVISIBLE TO THE MESH — the engine boots, reports healthy, answers when
    # addressed by name, and is never routed to. That is the same shape as the reregister
    # hook's hand-kept directory map, which stopped at one engine and hid every later one.
    catalogued = {e["fn"] for e in CATALOGUE}
    described = set(_DESCRIPTIONS)
    if not (servable == outputs == inputs == declared == catalogued == described):
        raise RuntimeError(
            "verb tables disagree — servable=%s outputs=%s inputs=%s declared=%s "
            "catalogued=%s described=%s"
            % (sorted(servable), sorted(outputs), sorted(inputs), sorted(declared),
               sorted(catalogued), sorted(described))
        )


def _all_subjects() -> set[str]:
    """Every class this engine registers a verb ON — primary and also-askable alike.

    THE COVERAGE CHECK MUST USE THIS, NOT `INPUT_URI` DIRECTLY. Engine F's note applies
    unchanged: after `also_askable_of`, the primary subject is no longer the set of classes
    that route somewhere, and reading `input_uri` alone would make the check blind to a
    secondary subject nothing can resolve — exactly the silent gap it exists to catch.

    This engine declares no `also_askable_of` today. It is read anyway, so the first entry
    that adds one is covered by the commit that adds it rather than by someone remembering.
    """
    return (set(measures.INPUT_URI.values())
            | {s for e in CATALOGUE for s in e.get("also_askable_of", ())})


class MeasureRequest(BaseModel):
    """A dispatched verb call. `params` carries the declared slots, nothing else."""
    params: dict[str, Any] = {}


class ResolveRequest(BaseModel):
    """The mesh's resolveInstance request. THE FIELD IS `identifier`, NOT `text`.

    ⛔ ENGINE F SHIPPED THIS WRONG AND THE PROVIDER WAS UNCALLABLE. It registered as a
    `mesh:resolveInstance` provider and could not be called by one: Engine O's fan-out sends
    `{"identifier": ..., "query": ...}` (`ontology_service/main.py::_call_resolver`) and the
    model required `text`, so every real call was a **422** while the graph said the provider
    was registered, by name, at the right endpoint.

    REGISTERED IS NOT PARTICIPATING. A registration describes an edge and says nothing about
    the payload the consumer actually sends. Copied here field-for-field from the four
    providers that already work, rather than re-derived — the contract's whole value is that
    they agree.
    """
    identifier: str = ""
    query: str = ""
    class_uri: Optional[str] = None


class EnumerateRequest(BaseModel):
    class_uri: str
    #: ⚠ THIS WAS 8 — THE FLEET DEFAULT — AND IT PUT "9 exist" ON A CARD WITH NO MENU.
    #:
    #: Measured on the live fleet 2026-09-12, walking Q5: the lot ask rendered as free text
    #: saying "9 exist". That string is this engine's own `count`, and the members list beside
    #: it was EMPTY, because nine lots against a bound of eight answers `too_many`.
    #:
    #: I PREDICTED THIS IN THIS COMMENT AND SHIPPED IT ANYWAY, reasoning that the bound is the
    #: caller's declaration of what fits and that diverging from the neighbours was the worse
    #: error. Both halves were wrong. The caller OMITS the limit, so the provider's default is
    #: what applies — the "fleet default" was never a caller's judgement about what fits, it
    #: was a number each provider invented for itself. And a provider knows its own
    #: cardinality where the caller cannot.
    #:
    #: TWO OF SIX CLASSES REFUSED AT 8, which is what makes it a defect rather than a taste:
    #: ProductionLot (9) and RateTable (12). `too_many` is for a class that is GENUINELY
    #: larger than a menu; using it for nine turns a refusal designed to protect an ask into
    #: the reason the ask has nothing to show.
    #:
    #: 25 covers this engine's largest class with headroom and stays small enough to be a menu
    #: rather than a dump. If a class ever exceeds it, that is a real signal.
    #:
    #: THE DURABLE FIX IS NOT MINE: the disposition should SEND the limit it can render, and
    #: then this default stops mattering. Raised here because the card is broken today and a
    #: correct-by-contract refusal is no comfort to the person looking at it.
    limit: int = 25
    #: SLOT VALUES ALREADY KNOWN FOR THE ASK THIS ENUMERATION IS FOR. Engine-o has been sending
    #: this field all along — `ontology_service/main.py:2300` puts it in every provider request —
    #: and this engine was dropping it, which is the whole reason `rate_vintage` drew a class-wide
    #: menu: the contract existed upstream and the provider had not implemented its half.
    #:
    #: DEFAULTS TO EMPTY RATHER THAN None so `enumerate_class` never has to tell "no slots bound"
    #: from "this caller does not speak the field". Both mean class-wide here, and a class-wide
    #: answer reports no `scoped_by`, which engine-o reads as class-wide by design.
    bound_slots: dict[str, Any] = {}


@app.post("/resolve_instance")
def resolve_instance(req: ResolveRequest) -> dict[str, Any]:
    """Resolve a spoken production-cost name to an identifier in this model."""
    return {
        "output_uri": MESH + "InstanceResolution",
        "query": req.identifier,
        "candidates": instances.resolve(STATE, req.identifier, req.class_uri),
        "provider": "engine_cost_production_cost",
    }


@app.post("/enumerate_instances")
def enumerate_instances(req: EnumerateRequest) -> dict[str, Any]:
    """List the members of a cost class, or refuse in one of two named ways.

    `bound_slots` is FORWARDED, not interpreted here: which classes are scopeable and by which
    slots is a property of the model, and `instances._SCOPED_BY_SLOT` is where the model lives.
    A second copy of that judgement at the route would be the sample-shaped fix this engine has
    already been bitten by once (`_SLOT_OPTION_SOURCES` was keyed per-verb and covered one).
    """
    return instances.enumerate_class(STATE, req.class_uri, req.limit, req.bound_slots)


def _refusal(kind: str, message: str, **extra: Any) -> dict[str, Any]:
    """The three refusal states ADR-0049 Ruling 4 requires a composing verb to tell apart.

    `outcome` is the DISCRIMINANT and is always one of empty | unavailable | unentitled |
    not_in_model | vintage_required. A composing verb reads this field; it must never have
    to parse a message, and the three must never collapse into one shape.
    """
    return {"refused": True, "outcome": kind, "reason": message, **extra}


def _artifact_id(fn_name: str, params: dict[str, Any], out: dict[str, Any]) -> str:
    """Mint a CONTENT-ADDRESSED id for one measure's answer — never a pointer into a store.

    THE KEY A CONSUMER CITES. The costing review reads `artifact_id` off each envelope, and
    this engine wrote none, so every cost finding cited `artifact: null` — the defect engine-fin
    fixed for itself with the same form (`fin:<fn>:<sha256[:16]>`).

    Nothing is persisted. The same verb, the same ACCEPTED params and the same answer hash to
    the same id, so a citation is checkable by RE-RUNNING the measure, not by dereferencing
    something this engine kept. Minted only for an answer: a refusal is not an artifact, and an
    id on one would let a consumer cite a figure that was never produced.
    """
    digest = hashlib.sha256(
        json.dumps({"measure": fn_name, "params": params, "answer": out},
                   sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()[:16]
    return f"cost:{fn_name}:{digest}"


@app.post("/measure/{fn_name}")
async def measure(fn_name: str, req: MeasureRequest) -> dict[str, Any]:
    """Run one declared verb.

    ONE ENDPOINT PER VERB, matching the fleet idiom, because the registrar BAKES
    `endpoint_url` into the mesh per verb — a single body-dispatched route would give every
    verb the same URL and the mesh would have no way to reach one rather than another.
    """
    fn = measures.VERBS.get(fn_name)
    if fn is None:
        raise HTTPException(status_code=404, detail=f"{fn_name!r} is not a verb this engine serves")

    # RULED 2026-11-23 (architect): a cost export's dates are stamped by THIS engine's clock. A
    # caller's `as_of` is a request-shape fault -- a 422, not an ADR-0049 `outcome`, and never
    # the silent drop below. Checked before the mandatory slots; scoped to this verb. The BFF
    # sends none and refuses one too.
    if fn_name == "package_export" and "as_of" in req.params:
        raise HTTPException(status_code=422, detail={
            "error": "as_of_not_accepted", "field": "as_of",
            "reason": ("a cost export's dates are stamped by engine-cost's clock; "
                       "the caller cannot supply one.")})

    missing = [s for s in slot_decls.mandatory_slots(fn_name) if s not in req.params]
    if missing:
        # A MISSING MANDATORY SLOT IS AN ASK, NOT A PYTHON ERROR. Calling through with a
        # gap raises TypeError and shows a caller "missing 1 required keyword-only
        # argument" — a signature error rendered to a person who asked a question.
        #
        # AND AN ASK MUST CARRY ITS OPTIONS WHERE THE ENGINE KNOWS THEM. This branch fires
        # BEFORE the verb, so the verb's own richer refusals never run — `VintageRequired`
        # names both vintages and was unreachable through this route for as long as it has
        # existed. Measured on the wire, not inferred. A refusal that withholds the options
        # is a dead end wearing a refusal's clothes.
        options = {
            slot: opts for slot in missing
            if (opts := measures.options_for(STATE, fn_name, slot, req.params)) is not None
        }
        return _refusal(
            "slot_required",
            f"{fn_name} needs {', '.join(missing)}",
            missing=missing,
            declarations=slot_decls.slots_for(fn_name),
            # OMITTED ENTIRELY WHEN NOTHING IS COMPUTABLE, rather than sent as {}. An empty
            # map would read as "asked and there are none"; absence reads as "not asked",
            # which is the truth when the caller supplied nothing to compute from.
            **({"options": options} if options else {}),
        )

    # ⚠ AN UNDECLARED PARAM USED TO BE A 500. The branch above checks that mandatory slots are
    # PRESENT and nothing checked that supplied ones are DECLARED, so a param this verb does
    # not take reached `fn(**params)` and raised TypeError — the exact shape that branch's own
    # comment says it exists to prevent, arriving from the opposite direction.
    #
    # DROPPED RATHER THAN REFUSED, and the response says which. Once bound slots accumulate
    # across an interview's hops, a chain that answered `rate_vintage` for one verb will
    # legitimately carry it into a neighbour that has no such slot; refusing there would turn
    # a correct interview into a dead end. Silently dropping would be worse than either — the
    # answer would not reflect the question asked, with nothing to show for it.
    declared = {d["name"] for d in slot_decls.slots_for(fn_name)}
    accepted = {k: v for k, v in req.params.items() if k in declared}
    ignored = sorted(set(req.params) - declared)

    try:
        out = fn(STATE, **accepted)
        return {"refused": False, **out, "artifact_id": _artifact_id(fn_name, accepted, out),
                # The method's name and version, beside the figures it computed (ADR-0053 §5). A copy,
                # so nothing downstream can edit the table through the answer.
                **({"method_module": dict(measures.METHOD_MODULE[fn_name])}
                   if fn_name in measures.METHOD_MODULE else {}),
                **({"ignored_params": ignored} if ignored else {})}
    except VintageRequired as e:
        # THE SLOT TRAVELS WITH ITS MENU. `available` is a list of values for SOMETHING,
        # and a consumer that has to infer which slot from the verb name is re-deriving a
        # fact the producer holds. ELICITATION requires `slot` and this is it.
        return _refusal("vintage_required", str(e), slot="rate_vintage",
                        available=e.available)
    except NotInModel as e:
        # ONE REFUSAL KIND MUST NOT ARRIVE BOTH WITH AND WITHOUT ITS FIELD, and until now
        # `not_in_model` did: this branch carried no `available` while the CompositionError
        # branch below recomputed them. A consumer written against either one is wrong about
        # the other, and the honest reading of an absent list — "no menu could be computed" —
        # is indistinguishable from the careless one, "nobody bothered".
        #
        # `cortex-ui-60` found it by reading BOTH branches rather than the one the dispatch
        # named, and was right that ABSENT MUST NOT RENDER AS AN EMPTY MENU. Same
        # absent-versus-empty rule as `disposal`: [] means "this lot accepts nothing",
        # omitted means "not computable from what you supplied". `options_for` already keeps
        # those apart and returns None for the second.
        # THE SLOT IS THE RAISER'S WHEN IT NAMES ONE: a bad `as_of` tagged `rate_vintage`
        # would have elicitation ask the wrong question.
        _slot = e.slot or "rate_vintage"
        _avail = measures.options_for(STATE, fn_name, _slot, req.params)
        return _refusal(
            "not_in_model", str(e), slot=_slot,
            **({"available": _avail} if _avail is not None else {}),
            **({"refused_answers": e.refused}
               if isinstance(getattr(e, "refused", None), list) and e.refused else {}),
        )
    except Unentitled as e:
        if fn_name == "package_export":
            # RULED 2026-10-17: the export's refusal prose is constant -- refused for
            # entitlement, nothing more. The exception names the recipient, answer ids and
            # lots; that detail goes to the log, never to the response.
            log.warning("package_export refused for entitlement: %s", e)
            return _refusal("unentitled", canvas.ENTITLEMENT_REFUSAL)
        # Every other verb keeps its own message unchanged (not ruled).
        return _refusal("unentitled", str(e))
    except SourceUnavailable as e:
        return _refusal("unavailable", str(e))
    except CompositionError as e:
        # ⚠ A WELL-FORMED VALUE FOR THE WRONG LOT USED TO BE A 500, AND IT REACHED A USER.
        #
        # Measured on a live card 2026-09-12: the ask said "Which rate vintage?" with a free
        # text box, the answer `2021-02-01` was typed because that is what the PREVIOUS
        # question used, and lot 4 is FY2022. `rates_for` raised CompositionError, nothing
        # caught it, and the card rendered EMPTY. An unhandled exception is the one refusal
        # shape this engine promised never to produce — ADR-0049 Ruling 4 exists so a
        # composing verb can tell refusals apart, and a 500 tells it nothing at all.
        #
        # THE OPTIONS ARE RECOMPUTED FOR THE REFUSAL rather than echoed back, because the
        # caller's value was WRONG — repeating it is what produced the loop. `available` is
        # what this lot actually accepts, which for lot 4 is a single vintage. Same key as
        # VintageRequired above, so a consumer reads one field for "what may I say instead".
        available = measures.options_for(STATE, fn_name, "rate_vintage", req.params) or []
        return _refusal("not_in_model", str(e), slot="rate_vintage", available=available)


def _scope_of_artifact(filename: str) -> Optional[str]:
    """Which recipient's package this filename is. DERIVED FROM THE SAME MAP THAT NAMES IT.

    Parsing the scope back out of the string would be a second implementation of the naming
    rule, and the two would drift the first time a filename changed — with the authorization
    check reading the stale one, which is the direction that fails open.
    """
    return seed.scope_of_artifact(filename)


def _producible_artifact_names() -> set[str]:
    """Every filename `package_export` can itself produce. DERIVED, never sanitized.

    THIS IS THE TRAVERSAL DEFENCE AND IT IS STRUCTURAL. A route that takes a filename and
    cleans it is one missed encoding away from serving `/etc/passwd`; a route that will only
    serve names it computed itself cannot be talked into anything, because the attacker's
    input is compared against a closed set rather than transformed into a path.

    Derived from `RECIPIENT_SCOPES`, so a tenth recipient is servable by the commit that adds
    it and a name this engine cannot produce is not servable at all.
    """
    names = set()
    for scope in measures.RECIPIENT_SCOPES:
        names.update(seed.artifact_filenames(scope))
    return names


# ── THE PLAN ANSWERS EXPORT (policy/exports) ───────────────────────────────────────────────
#
# The BFF decides which answers a plan recipient takes (the profile's `kinds`) and sends the rows;
# this engine renders them with the profile's columns and writes the file where `package_export`
# writes its own (`measures._dist_dir(measures._repo_root())`). READERS are the `recipient_readers`
# rail under owner "plan": `can_read_recipient("plan", scope, caller)`. PRODUCING the file also
# needs `can_export:<profile name>` (ruled (b) 10-30; deny by default, the row is policy's). A
# transport error on either check is a 503, never a deny (an outage must not read as "no readers"
# or "not entitled"). The download (`/artifact/...`) stays reader-only: can_export gates production.

_PLAN_OWNER = "plan"
# This engine's OWN owner key on the `recipient_readers` rail (policy/recipient_readers.yaml): who may
# download a package for one of ITS recipient scopes (`measures.RECIPIENT_SCOPES`). Identity, not a
# case; the rows are the rail's.
_COST_OWNER = "cost"
_ANSWER_PROFILES: Optional[dict] = None


def _answer_profiles() -> dict:
    """The loaded profiles, once per process. A failed load is not cached (it retries)."""
    global _ANSWER_PROFILES
    if _ANSWER_PROFILES is None:
        _ANSWER_PROFILES = answer_exports.load_answer_export_profiles()
    return _ANSWER_PROFILES


def _plan_reader_or_refuse(scope: str, caller_id: Optional[str]) -> None:
    """Raises 403 (the compliant envelope, object-scoped family: no scope follows it) when the
    caller is not a reader of the plan recipient, and 503 when the rail could not be asked."""
    try:
        ok = bool(caller_id) and can_read_recipient(_PLAN_OWNER, scope, caller_id)
    except Exception as exc:  # noqa: BLE001 -- transport/HTTP failure of the check itself
        log.warning("recipient_readers check failed: %s", exc)
        raise HTTPException(status_code=503, detail={"reason": "recipient_readers_unavailable"}) from exc
    if not ok:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "recipient_not_readable",
                "refusal": {
                    "policy_id": "recipient_readers",
                    "missing_binding": "can_read_recipient(recipient_scope)",
                    "candidates": [],
                },
                "message": "You are not a reader of this recipient.",
            },
        )


def _plan_can_export_or_refuse(profile_name: str, caller_id: Optional[str]) -> None:
    """Raises 403 (`not_entitled_to_export`, same policy_id / missing_binding forms as the BFF's
    review-export door) when the caller lacks `can_export:<profile>`, and 503 when the rail could
    not be asked."""
    try:
        ok = bool(caller_id) and can_export(profile_name, caller_id)
    except Exception as exc:  # noqa: BLE001 -- transport/HTTP failure of the check itself
        log.warning("can_export check failed: %s", exc)
        raise HTTPException(status_code=503, detail={"reason": "can_export_unavailable"}) from exc
    if not ok:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "not_entitled_to_export",
                "refusal": {
                    "policy_id": f"capability_grants:can_export:{profile_name}",
                    "missing_binding": f"can_invoke can_export:{profile_name}",
                    "candidates": [],
                },
                "message": f"You are not entitled to export {profile_name} answers.",
            },
        )


class AnswersExportRequest(BaseModel):
    recipient_scope: str
    export_id: str
    user_email: str = ""
    rows: list[dict[str, Any]] = []


@app.get("/answers_export/profiles")
async def answers_export_profiles() -> dict[str, Any]:
    """The answer-export profile set THIS engine serves (seed plus overlays), in the profile
    file's own vocabulary, sorted by name. The cortex-bff reads it from here and holds no copy:
    the registry a consumer reads is the one the server serves. A set that does not load is 503
    `answer_profiles_unavailable` (not cached; the next ask retries)."""
    try:
        profiles = _answer_profiles()
    except answer_exports.AnswerExportError as exc:
        log.error("answer export profiles do not load: %s", exc)
        raise HTTPException(status_code=503, detail={"reason": "answer_profiles_unavailable"}) from exc
    return {"profiles": [answer_exports.profile_to_wire(profiles[n]) for n in sorted(profiles)]}


@app.post("/answers_export")
async def answers_export(req: AnswersExportRequest) -> dict[str, Any]:
    """Render the rows a plan recipient takes with its profile and write the file.

    Order: the recipient's profile (404 `no_profile_for_recipient`), then the caller as a reader of
    that scope (403, or 503 when the rail cannot be asked), then the caller's `can_export:<profile>`
    (403 `not_entitled_to_export`, or 503), then the filename, then the write. Nothing is written
    before all three pass.
    """
    profile = answer_exports.profile_for_recipient(_answer_profiles(), req.recipient_scope)
    if profile is None:
        raise HTTPException(status_code=404, detail={"reason": "no_profile_for_recipient"})
    _plan_reader_or_refuse(req.recipient_scope, (req.user_email or "").strip())
    _plan_can_export_or_refuse(profile.name, (req.user_email or "").strip())
    try:
        filename = answer_exports.artifact_filename(profile, req.recipient_scope, req.export_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"reason": "unsafe_name", "message": str(exc)})
    root = measures._repo_root()
    if root is None:
        raise HTTPException(status_code=503, detail={"reason": "artifact_directory_unavailable"})
    data = answer_exports.render(profile, req.rows)
    dest = measures._dist_dir(root) / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    written = dest.read_bytes()
    return {
        "status": "exists",
        "artifact_filename": filename,
        "artifact_uri": measures._artifact_uri(filename),
        "artifact_sha256": "sha256:" + hashlib.sha256(written).hexdigest(),
        "artifact_bytes": len(written),
        "recipient_scope": req.recipient_scope,
        "profile": profile.name,
    }


@app.get("/artifact/{filename}")
async def artifact(filename: str) -> Any:
    """Serve a produced export artifact. THE DOWNLOAD HALF OF A GOVERNED EMIT.

    ⚠ WHAT THIS ROUTE IS NOT: an entitlement check. `package_export` decides what a recipient
    may be shown and filters at production; by the time bytes are on disk the disclosure
    decision has already been made and recorded in an audit line. This route serves a file
    that decision produced. **It is therefore only as bounded as the artifacts on the disk**,
    which is why it will serve nothing it did not itself produce, and why the gating manifest
    classifies it as the most sensitive route in this engine.

    404 WHERE THE ARTIFACT DOES NOT EXIST, including in every deployed pod today: the builder
    and the pinned Pyodide runtime are not in the image, so nothing is ever written there.
    That is the honest answer and it is the same one a card should render as "not available
    from this deployment" rather than as a broken link.
    """
    try:
        plan_hit = answer_exports.match_artifact(_answer_profiles(), filename)
    except answer_exports.AnswerExportError as exc:  # a bad profile set must not take cost's own downloads down
        log.error("answer export profiles do not load: %s", exc)
        plan_hit = None
    if plan_hit is not None:
        profile, scope = plan_hit
        caller = _current_caller()
        _plan_reader_or_refuse(scope, getattr(caller, "authz_id", None) if caller else None)
        root = measures._repo_root()
        path = measures._dist_dir(root) / filename if root is not None else None
        if path is None or not path.is_file():
            raise HTTPException(status_code=404,
                                detail=f"{filename!r} has not been produced on this deployment")
        return FileResponse(path, media_type=answer_exports.MEDIA_TYPES[profile.format],
                            filename=filename)
    if filename not in _producible_artifact_names():
        raise HTTPException(
            status_code=404,
            detail=(f"{filename!r} is not an artifact this engine produces; producible names "
                    f"are derived from the recipient scopes it packages for"),
        )

    # ── AUTHORIZATION, ON THE CALLER, BEFORE ANY BYTES ──────────────────────────────────
    #
    # RULED 2026-09-14 and moved from "when the data stops being notional" to now: the route's
    # SHAPE is what ships to the first customer, and it ships with whatever check it has on
    # the day. Filtering once at production is correct for the BUILD and insufficient for the
    # DOWNLOAD — two recipients' packages sit in one directory.
    #
    # THIS ROUTE DOES NOT INHERIT THE OBSERVE POSTURE, and the distinction is deliberate.
    # Transport auth in OBSERVE decides whether an unverified TRANSPORT is refused; this is an
    # AUTHORIZATION decision about a disclosure. It fails closed while the fleet posture is
    # permissive, because "we are not enforcing transport yet" is not a reason to hand one
    # customer's package to another.
    #
    # KEYED ON `authz_id` ONLY — `CallerIdentity` says it is the sole field an authorization
    # decision may read, and `raw` exists for logging and nothing else.
    caller = _current_caller()
    authz_id = getattr(caller, "authz_id", None) if caller else None
    scope = _scope_of_artifact(filename)
    try:
        permitted = bool(authz_id) and bool(scope) and can_read_recipient(_COST_OWNER, scope, authz_id)
    except Exception as exc:  # noqa: BLE001 -- transport/HTTP failure of the check itself
        # An outage is not "no readers": a 503 at the door, never a 403 (the plan path's posture).
        log.warning("recipient_readers check failed: %s", exc)
        raise HTTPException(status_code=503, detail={"reason": "recipient_readers_unavailable"}) from exc
    if not permitted:
        # 403 NAMING THE PACKAGE, not a bare refusal: the caller is entitled to know WHICH
        # disclosure they were refused, and a 404 here would hide the package's existence from
        # someone who may legitimately hold another one. It does NOT name who may read it —
        # that is the recipient list, and leaking it is a disclosure of its own.
        raise HTTPException(
            status_code=403,
            detail=(f"caller {authz_id or 'unidentified'!r} is not entitled to the package "
                    f"for {scope!r}. This artifact is a customer disclosure and is served "
                    f"only to the recipient it was produced for."),
        )

    root = measures._repo_root()
    if root is None:
        raise HTTPException(
            status_code=404,
            detail=("this deployment holds no artifacts: the package builder and the pinned "
                    "runtime live in the repository checkout and are not in this image"),
        )
    path = measures._dist_dir(root) / filename
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"{filename!r} has not been produced on this deployment",
        )
    # NO starlette FALLBACK. The first draft had one, and the dependency seal refused it:
    # `starlette` is not in this engine's pyproject, "the image is built from that declaration,
    # so an import it omits fails only in the deployment." A DEFENSIVE FALLBACK THAT
    # INTRODUCES AN UNDECLARED IMPORT IS THE DEFECT IT IS DEFENDING AGAINST — and it bought
    # nothing: fastapi re-exports FileResponse and fastapi is declared.
    media = "text/html" if filename.endswith(".html") else "application/octet-stream"
    return FileResponse(path, media_type=media, filename=filename)


@app.get("/verbs")
async def verbs() -> dict[str, Any]:
    """The catalog: one table, read by the route and by the registration.

    Descriptions are the ROUTING SIGNAL and are written for the verb, never for a query.
    The not-clauses are load-bearing: they keep a verb out of traffic that belongs to its
    neighbour, which is the sibling-bleed rule applied to verbs rather than to classes.
    """
    return {
        "component": COMPONENT,
        "domain": DOMAIN,
        "verbs": [
            {
                "verb": name,
                "input_uri": measures.INPUT_URI[name],
                "output_uri": measures.OUTPUT_URI[name],
                "slots": slot_decls.slots_for(name),
                "description": _DESCRIPTIONS[name],
            }
            for name in sorted(measures.VERBS)
        ],
    }


_DESCRIPTIONS: dict[str, str] = {
    "cost_lot_breakdown":
        "What one numbered lot cost, split into labor, material, other direct charges, "
        "warranty and contracted effort, with hours where the bucket is worked rather than "
        "purchased. NOT a comparison across lots and NOT a price build-up.",
    "cost_unit_price_trend":
        "How cost per unit has moved from one lot to the next across the whole production "
        "run, so direction is readable. NOT a single lot's cost and NOT a rate table.",
    "cost_rate_comparison":
        "The rates actually applied to a lot set against the rates assumed when it was "
        "estimated, factor by factor. NOT the rate table itself and NOT a price.",
    "cost_labor_composition":
        "How a lot's worked effort divides between hands-on production, indirect support "
        "and engineering or management effort, with hours and applied rate for each. NOT "
        "total cost and NOT purchased content.",
    "cost_price_composition":
        "The ordered build-up from base cost to final price for one lot — fringe, overhead, "
        "G&A, cost of money and profit, each naming what it added. NOT a category "
        "breakdown, which divides the same total a different way.",
    "cost_category_breakdown":
        "How one lot's total divides proportionally across labor, material, other direct "
        "charges, warranty and contracted effort, and how each proportion moved against the "
        "preceding lot. NOT what each bucket cost in money — that is a different question "
        "with different assumptions behind it — and NOT the burden build-up.",
    "cost_supplier_concentration":
        "How a lot's purchased value is distributed across suppliers, naming those whose "
        "share exceeds a stated bound, with the bound reported alongside. NOT what material "
        "cost in total, and NOT a category split.",
    "cost_rate_assumptions":
        "The rate and escalation assumptions in force at a stated point in time, so any "
        "figure computed elsewhere can be reproduced. NOT what a lot cost.",
    "package_export":
        "Produce and record a validation package for a named outside party, containing only "
        "the quantities that party is entitled to see, carrying the pricing algorithm itself "
        "so the recipient can reproduce every figure, and leaving an audit line naming what "
        "was released to whom under which version. The subject is the RECIPIENT, not a lot: "
        "this answers what may be released to a party. NOT a report of figures to someone who "
        "may already see them, and NOT a cost, share, trend or rate question. Given a canvas "
        "of cost answers, the package carries exactly the lots and page sections those "
        "answers are about.",
}


# Telemetry census: /health reports spans the leaf lost. telemetry.py sits at /app in the
# fleet image; guarded so a missing shim never breaks startup (None = nothing emitted).
try:
    from telemetry import emit_misses
except Exception:  # pragma: no cover -- telemetry never load-bearing
    def emit_misses():  # type: ignore[misc]
        return None


@app.get("/health")
async def health() -> dict[str, Any]:
    """Liveness only.

    THE VERB COUNT BELOW IS NOT EVIDENCE OF REGISTRATION and the payload says so, because
    Engine P's `verbs: 14` was written into a prep doc as "the signature that matters most"
    and struck out the next day. It reads THIS PROCESS'S table. Registration lives in the
    graph; ask the graph, by name (runbook §9).
    """
    return {
        "status": "ok",
        "engine": COMPONENT,
        "domain": DOMAIN,
        "verbs": len(measures.VERBS),
        "lots": len(STATE.lots),
        "telemetry_misses": emit_misses(),
        "warning": (
            "`verbs` is this process's in-process table and is NOT evidence of mesh "
            "registration — verify by name in the graph (adding-an-engine.md §9)."
        ),
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=PORT)
