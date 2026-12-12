"""Engine F's presentation-capability table + canonical IRI lookup.

Extracted to a dep-free module so pure-unit tests can import the
table and the lookup without dragging FastAPI / BAML / uvicorn /
Dagster. The router file (``main.py``) imports from here.

Why the split: the lookup table and the canonicalizer are the
contract that
``tests/routing/test_capability_lookup_canonical.py``
pins against the recurring compact-vs-full IRI hazard. The contract
is pure (URIs in → dict out); putting it next to FastAPI in
``main.py`` made unit tests collect-error on transitive imports of
``uvicorn`` / ``baml_client``. Same shape Engine A applies for its
verb registry (separated from the FastAPI layer for the same
reason).

The capability table itself stays the single source — ``main.py``
re-exports the lookup wrappers under their original underscored
names so the lifespan / render_ui code does not change.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional


# Compact-prefix → full-IRI expansion. Mirrors the seed script's
# ``_MESH``/``_IDP`` discipline (canonical full-IRI form for subject /
# object URIs, compact-form for verbs). Any future namespace prefix
# added to the substrate must be mirrored here so the lookup stays
# canonicalization-safe.
_IRI_PREFIXES_FOR_LOOKUP: Dict[str, str] = {
    "mesh:": "http://invincible-agent/mesh#",
    "idp:": "http://invincible-agent/idp#",
    # fin: (Engine F finance, ADR-0045). REQUIRED, and its absence fails SILENTLY: an
    # unknown prefix passes through verbatim BY DESIGN, so `fin:BurnRateSeries` would never
    # match the full IRI a payload carries and the archetype lookup would simply miss — a
    # card falling through to KNOWLEDGE_DOCUMENT with "No content available", which is
    # indistinguishable from having no binding at all.
    "fin:": "http://invincible-agent/fin#",
    # cost: (engine-cost, ADR-0045 pattern). Same requirement as `fin:` above and the same
    # silent failure: without this line the seven cost rows below would register, report
    # accepted, and never match a payload — a card falling through to KNOWLEDGE_DOCUMENT with
    # "No content available", indistinguishable from having no binding at all.
    "cost:": "http://invincible-agent/cost#",
    # safety: (Engine S, ADR-0051). Same requirement and the same silent failure as the two
    # above — plus a trap that makes this row easy to get WRONG rather than merely easy to
    # forget, which is why the IRI is spelled out here beside its neighbours:
    #
    #   fin:    http://invincible-agent/fin#
    #   cost:   http://invincible-agent/cost#
    #   safety: http://internal/sustainment/safety#     <- DIFFERENT AUTHORITY AND PATH
    #
    # Safety is `internal/sustainment/...`, not `invincible-agent/...`, because it extends the
    # SUSTAINMENT plane the domain ontologies already occupy. Anyone adding this by pattern from
    # the two lines above writes the wrong IRI, and the failure is the quiet one: the row
    # registers, reports accepted, never matches a payload, and the card falls through to
    # KNOWLEDGE_DOCUMENT with "No content available" — indistinguishable from having no binding
    # at all, which is the state the safety walk spent an afternoon inside.
    "safety:": "http://internal/sustainment/safety#",
    # docs: (ADR-0037 docs corpus). THE WRITE TABLE HAS HAD THIS AND THIS TABLE HAS NOT, which
    # is the exact divergence the pair of seals in tests/planning/test_lookup_prefixes_are_derived
    # exists to catch — and it caught it. A producer expands `docs:X` to a full IRI on the way
    # out; a lookup arriving compact never expands here, so it cannot match what was stored.
    "docs:": "http://invincible-agent/docs#",
    # pcn: (SUSTAINMENT parts/change). ABSENT FROM ALL THREE TABLES until 2026-09-17, and used
    # on a live path the whole time: `pcn:Component` / `pcn:dispositionState` in the
    # parts-by-state dashboard (src/iagent/gateway.py). The sustainment ontologies load through
    # n10s, which stores FULL IRIs, so a compact `pcn:` reference could never have matched.
    #
    # It was invisible to the seal for a second reason: that file derived its population with a
    # regex matching `http://invincible-agent/` only, so every `internal/sustainment/` namespace
    # was dropped from the check without a word. `safety:` is in these tables because a person
    # put it here, never because anything verified it.
    "pcn:": "http://internal/sustainment/pcn#",
    # training_extension.ttl (2026-10-24): doc-tools' own namespace, NOT `internal/...`.
    "training:": "http://edgy-solutions.com/ontology/training#",
}


def canonical_iri_for_lookup(iri: str) -> str:
    """Expand a compact-form CURIE to its full IRI; passthrough on full.

    Empty input maps to empty string so dict-lookup keys stay stable
    on optional / missing URIs. Unknown prefixes pass through
    verbatim — we won't fabricate an expansion we don't know.
    """
    if not iri:
        return ""
    for prefix, expansion in _IRI_PREFIXES_FOR_LOOKUP.items():
        if iri.startswith(prefix):
            return expansion + iri[len(prefix):]
    return iri


def _with_selection_provenance(payload: Any, prov: Optional[Dict[str, Any]]) -> Any:
    """Carry the selector's verdict ON THE RESPONSE. Additive; the log line is untouched.

    RULED 2026-09-05. `selection_basis` distinguishes `"output_uri+payload"` from
    `"payload-only (output_uri matched no capability)"` — which is exactly LEGITIMATE SHAPE
    DIFFERENCE versus FELL THROUGH TO A PLAUSIBLE CARD. It existed only inside a `logger.info`,
    so nothing downstream could tell those apart.

    THE FAILURE THIS NAMES IS ALREADY ON THE RECORD: `mesh:PeriodCostSeries` matched no
    capability, a `[{period,total}]` series satisfied CHART_WIDGET, and a plausible bar chart
    drew — and selection_basis was the only field that said so. A card that is wrong AND
    plausible is the worst outcome this platform can produce, and the one field naming it was
    unreadable to every consumer.

    ⛔ ADDITIVE, NOT A SUBSTITUTION. The `logger.info` above stays exactly as it was: a log
    line is read by a person and a payload by a renderer, and one string cannot serve both.
    Nothing that greps the log has to change.

    ABSENCE IS SILENT. Paths that return BEFORE a selection ran — a declared non-answer, an
    absent output_uri — get no key at all rather than a null one, so a reader can distinguish
    "no selection happened" from "a selection happened and reported nothing".
    """
    if not prov or not isinstance(payload, dict):
        return payload
    carried = {k: v for k, v in prov.items() if v is not None}
    if not carried:
        return payload
    payload["presentation_provenance"] = carried
    return payload


def capability_slug(subject_uri: str) -> str:
    """Turn a capability subject URI into a URN-safe slug for registration names.

    Strips ANY compact prefix, not just ``mesh:``. The slug lands INSIDE a DataHub URN --
    ``urn:li:mlModel:(urn:li:dataPlatform:mesh,presentation_<archetype>_for_<slug>,PROD)``
    -- where a colon is a URN DELIMITER. A prefix left in place is not untidy, it puts a
    structural character inside a URN component.

    This read ``.replace("mesh:", "")`` while every capability was a ``mesh:`` one, so the
    literal was indistinguishable from a general rule until Engine F (ADR-0045) registered
    the first ``fin:`` subjects and all six names came out as
    ``presentation_period_series_for_fin:burnrateseries``.

    IT LIVES HERE, NOT IN main.py, AND THAT IS THE ACTUAL REPAIR. main.py imports
    baml_client, so it cannot be imported outside the container and nothing under tests/
    could reach this function to assert on it. A `mesh:`-only literal in an untestable
    module is a bug with nowhere to write its own regression test; beside the table it
    names, it is one line of import away from covered.

    ⛔ BOTH SPELLINGS, AND NEITHER PREDECESSOR HANDLED BOTH. The presentation agent sends the
    COMPACT form (``fin:BurnRateSeries``); the gateway receives whatever a frontend declares and
    can see the FULL IRI. The first version here stripped a compact prefix and turned a full IRI
    into ``//invincible-agent/fin#burnrateseries``; the gateway's own copy did ``rsplit("#")``,
    correct on a full IRI and a NO-OP on a compact one — which is exactly how a colon reached a
    URN component. Two implementations, each correct on the input its author happened to have
    and each silently wrong on the other's. Fragment first, then any compact prefix.
    """
    local = subject_uri.rsplit("#", 1)[-1] if "#" in subject_uri else subject_uri
    return re.sub(r"^[a-z][a-z0-9]*:", "", local).lower()

# Engine F's view of "which archetype should this output_uri render
# as." ADR-0017 §6 envisions this as an HTTP call to Engine O's
# /search_predicates; for the moment it's in-process so the
# additional network hop and the failure mode of Engine O being
# unreachable stay out of the render path. The triples ARE published
# to engine-o during lifespan startup (see main.py's lifespan),
# so the future swap is a one-function change.
#
# persona_fit and domain_fit are left empty in this initial table —
# the lookup ranks on subject+predicate match first. Persona-scoped
# competing triples (e.g. mesh:OwnershipFact → KNOWLEDGE_DOCUMENT for
# DATA_STEWARD vs → some-contact-card for OPS_OPERATOR) can be added
# as additional registrations without code changes here.
PRESENTATION_CAPABILITIES: list[Dict[str, Any]] = [
    # ── engine-lg's graph host (ADR-0046 slice 1) ──────────────────────────────────────────
    # THE SITE-4 ROW. Measured 2026-09-16: mesh#StatefulSupportResponse carried ZERO rendersAs
    # bindings against 3-5 on every fin sibling, so the NP-MERIDIAN brief fell through to the
    # payload-only Knowledge Document — the universal fallback, which is indistinguishable from
    # having no binding at all.
    #
    # THE ARCHETYPE IS NAMED STRUCTURALLY AND THAT WAS A RULING, not a preference. Everyone
    # called this BRIEF, including the ADR — but that named the WORK ITEM. The structure is N
    # declared sources, every one accounted for, each row a finding or a named absence with its
    # disposition, each linking its own evidence; none of that is specific to finance, and the
    # second consumer is the cost lot review. Per ContributionRanking's own rule: NOTHING HERE
    # KNOWS THE WORD.
    #
    # `expected_fields` is rows + summary and deliberately NOT `holes`: holes is a PROJECTION of
    # rows (filter on the hole dispositions), and a card reading both would hold one fact in two
    # places — the derived copy being the one that goes on passing after someone edits the
    # source. `summary` is in because this archetype REPLACES the Knowledge Document that
    # renders today, and a card reading only rows would silently lose the prose that already
    # works — a regression bought with a new archetype.
    {
        "subject_uri": "mesh:StatefulSupportResponse",
        "object_uri": "mesh:SourceLedger",
        "archetype": "SOURCE_LEDGER",
        "expected_fields": ["rows", "summary"],
        "description": "Renders mesh:StatefulSupportResponse as a SOURCE_LEDGER panel",
    },
    # ── THE SECOND LEDGER CONSUMER — cost_lot_costing_review (lane 32, 2026-09-19). ───────
    #
    # This is the row that makes the archetype's NAME true. SOURCE_LEDGER was named
    # structurally rather than `BRIEF` on the argument that it has two consumers on day one,
    # one of them a cost review — and until this row exists that argument is a claim about the
    # future rather than a fact about the fleet.
    #
    # VERIFIED AT THE PRODUCER, not inferred from the state declaration: `_fetch` in
    # graphs/cost_lot_costing_review.py returns `"rows": [_fetch_row(fn, label, payload)]` on
    # every view, and `review()` returns `summary`. Both declared fields are really emitted.
    # `_fetch_row` is the SAME SDK function the brief uses — one vocabulary, not a second copy,
    # which is what lets one archetype serve both.
    #
    # ⛔ THIS PRODUCER REACHES ONLY THREE OF THE FIVE DISPOSITIONS, and that is its ratified
    # `refusal: fail` clause rather than a gap. A refused inner call RAISES here, so no row is
    # ever returned for one and `unentitled`/`unavailable` are UNREACHABLE BY CONTRACT. A
    # hole-free ledger is the ORDINARY case for this subject. Nothing downstream may treat the
    # set of dispositions present as evidence about the answer — ADR-0055's third amendment,
    # which exists because this is the first archetype where a property true of one producing
    # context is false of another.
    #
    # ⚠ ONE-SIDED ON PURPOSE, AND THIS ROW IS NOT MERGEABLE AS IT STANDS. cortex-ui's
    # DERIVED_BINDINGS carries exactly one SOURCE_LEDGER row — `mesh:StatefulSupportResponse` —
    # and no row for this subject (read at cortex-ui `f75e5df`). So the fleet mirror seal is
    # CORRECTLY RED on this, and it is deliberately NOT excused into
    # `_MIRROR_GAPS_AT_RATIFICATION`: that register is for gaps that existed at ratification,
    # not a place to excuse one you are creating. It is held on lane/32 until cortex-60 lands
    # the matching row, and then both mirrors go green in the same step.
    #
    # A red seal is a TRUE statement about an incomplete system. A green seal over a card that
    # cannot draw is a FALSE statement about a complete one. (cortex-60's framing, kept because
    # it is the one that settles what to do here.)
    {
        "subject_uri": "cost:LotCostingReview",
        "object_uri": "mesh:SourceLedger",
        "archetype": "SOURCE_LEDGER",
        # The same pair as the brief, and that is the claim: one archetype, one contract, two
        # producers. A different field list here would mean two archetypes sharing a name.
        "expected_fields": ["rows", "summary"],
        "description": "Renders cost:LotCostingReview as a SOURCE_LEDGER panel",
    },
    # Engine A's six specific verbs (ADR-0017 §1).
    {
        "subject_uri": "mesh:OwnershipFact",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["asset_name", "owner_identity", "owner_team", "owner_since"],
        "description": "Renders mesh:OwnershipFact as a KNOWLEDGE_DOCUMENT panel",
    },
    {
        "subject_uri": "mesh:LineageTopology",
        "object_uri": "mesh:ProcessTopology",
        "archetype": "PROCESS_TOPOLOGY",
        "expected_fields": ["root_asset", "upstream_chain", "downstream_chain", "topology_depth"],
        "description": "Renders mesh:LineageTopology as a PROCESS_TOPOLOGY diagram",
    },
    {
        "subject_uri": "mesh:ImpactSet",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["root_asset", "impacted_assets", "impact_count"],
        "description": "Renders mesh:ImpactSet as a KNOWLEDGE_DOCUMENT table",
    },
    {
        "subject_uri": "mesh:SchemaDescription",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["asset_name", "columns"],
        "description": "Renders mesh:SchemaDescription as a KNOWLEDGE_DOCUMENT column table",
    },
    {
        "subject_uri": "mesh:FreshnessReport",
        "object_uri": "mesh:AssetStateMetric",
        "archetype": "ASSET_STATE_METRIC",
        "expected_fields": ["asset_name", "last_updated", "sla_status", "staleness_hours"],
        "description": "Renders mesh:FreshnessReport as an ASSET_STATE_METRIC widget",
    },
    {
        # PII-flavored default. Persona-scoped triples (compliance vs
        # general tag listing) are a follow-up.
        "subject_uri": "mesh:TagFilterResult",
        "object_uri": "mesh:HazardDeclaration",
        "archetype": "HAZARD_DECLARATION",
        "expected_fields": ["tag", "matched_assets", "secondary_condition"],
        "description": "Renders mesh:TagFilterResult as a HAZARD_DECLARATION (PII-flavored default)",
    },
    {
        "subject_uri": "mesh:AssetProfile",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["asset_name", "owner", "tags", "domain", "description", "last_updated"],
        "description": "Renders mesh:AssetProfile as a KNOWLEDGE_DOCUMENT profile card",
    },
    {
        # Catalog enumeration (mesh:enumerateCatalog verb). Renders as
        # KNOWLEDGE_DOCUMENT so the deterministic-document path composes
        # markdown from summary_text + a fenced JSON block of the
        # `tables` list — the right shape for a flat catalog listing.
        # WITHOUT this entry the router fell back to mesh:traceLineage
        # which forces output_uri=mesh:LineageTopology and routes to
        # PROCESS_TOPOLOGY (BPMN canvas). See ADR-0017 §1 and the run
        # 5fee663d post-mortem.
        "subject_uri": "mesh:CatalogListing",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["scope", "tables", "asset_count"],
        "description": "Renders mesh:CatalogListing as a KNOWLEDGE_DOCUMENT flat enumeration",
    },
    # Engine DA — DatasetAnalysisReport renders as a chart.
    {
        "subject_uri": "mesh:DatasetAnalysisReport",
        "object_uri": "mesh:ChartWidget",
        "archetype": "CHART_WIDGET",
        "expected_fields": ["dataset_id", "metrics", "viz_type"],
        "description": "Renders mesh:DatasetAnalysisReport as a CHART_WIDGET",
    },
    # Engine W — KnowledgeRetrievalResponse renders as a document.
    {
        "subject_uri": "mesh:KnowledgeRetrievalResponse",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["query", "documents", "scores"],
        "description": "Renders mesh:KnowledgeRetrievalResponse as a KNOWLEDGE_DOCUMENT",
    },
    # engine-docs (`mesh:explain`) — DocExplanation renders as a document.
    #
    # THE DEFECT (rev-157 census): this table had NO row for docs:DocExplanation, so the live
    # fleet fell through to __system_default__'s KNOWLEDGE_DOCUMENT path with no binding at
    # all -- the card drew "unrenderable" / "No content available". `docs:` is already in
    # `_IRI_PREFIXES_FOR_LOOKUP` above (ADR-0037), so this row only had to be ADDED, not the
    # prefix it depends on.
    #
    # engine-docs answers this verb with TWO shapes, and the composer
    # (`_render_document_deterministic` in main.py) handles both:
    #   HIT:     {"archetype": "KNOWLEDGE_DOCUMENT", "subject", "pages": [{...,"body"}, ...],
    #             "page_count"} -- markdown is each page's `body`, in order, joined.
    #   ABSTAIN: a FLAT {"archetype": "KNOWLEDGE_DOCUMENT", "page_iri": None, "subject",
    #             "abstained": True, "reason", "body": <short str>} -- no `pages` at all, so
    #             `expected_fields` below (the HIT shape) is what a healthy answer carries;
    #             the abstain is a legitimate, differently-shaped answer to the same subject.
    #
    # THIS IS THE __system_default__ MENU ONLY. cortex's own menu (frontend_id
    # cortex-ui-desktop) is a separate table on cortex's side, and the card CONTRACT
    # (component props, not this dict) is cortex's to define -- see the "TWO MENUS" note on
    # the Engine F block below for what "this table" does and does not cover.
    {
        "subject_uri": "docs:DocExplanation",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["subject", "pages", "page_count"],
        "description": "Renders docs:DocExplanation (engine-docs, mesh:explain) as a KNOWLEDGE_DOCUMENT",
    },

    # ── ENGINE F (FINANCE) — ADR-0045. Added 2026-09-01. ────────────────────────────────
    #
    # THERE ARE TWO MENUS AND THIS IS ONLY ONE OF THEM. Measured on the live substrate
    # 2026-09-01, rendersAs rows by frontend_id:
    #
    #     cortex-ui-desktop     23 rows   <- what the card selector reads for cortex
    #     __system_default__    10 rows   <- THIS TABLE, written by this agent's startup
    #
    # This one is the UNIVERSAL FALLBACK: what an unknown client gets. cortex's menu is
    # written by the browser POST to /register_frontend_capabilities, which the gateway
    # converts into real graph registrations. So these six rows are NECESSARY AND NOT
    # SUFFICIENT for a finance card in cortex, and adding them here while believing they
    # fixed cortex would have been a fix aimed one menu to the left.
    #
    # ⛔ AN EARLIER COMMENT HERE SAID THAT ENDPOINT `only LOGS`, citing its own docstring
    # ("Stage 2 will plumb this into the SPO predicate graph"). THE DOCSTRING IS STALE and
    # the claim was wrong. What actually happened: 23 of 29 rows landed and the six fin:
    # ones were refused by Contract D, because the subject was emitted COMPACT — `fin:` was
    # missing from the prefix map above and an unknown prefix passes through verbatim. The
    # response was still `200 OK, accepted: 29, rejected: []`, because `rejected` counts
    # ADMISSION refusals and the graph failures never reach the response body.
    #
    # So the surviving lesson is sharper than the one that was written here first:
    # ACCEPTANCE AND MATERIALISATION ARE DIFFERENT CLAIMS, and the field named `rejected`
    # reports only one of the two ways a capability can be refused.
    #
    # Until these rows existed, every finance answer routed correctly, produced its output,
    # and rendered as "Knowledge Document — No content available".
    {
        "subject_uri": "fin:BurnRateSeries",
        "object_uri": "mesh:MultiSeries",
        "archetype": "MULTI_SERIES",
        "expected_fields": ["rows", "series", "value_label", "scope_label", "data_provenance"],
        "description": "Renders fin:BurnRateSeries as a MULTI_SERIES — spend and the phased plan as two declared USD series over periods, with no cap",
    },
    # The declared dataset measures (#255). Every declared measure registers as ONE output class
    # (fin:DeclaredMeasureSeries, ruled 2026-11-02), so this row binds that class to the flow
    # card rather than naming a measure. If each finance row is later given its own subject
    # (the open menu-keying fork), this row is the one that changes.
    {
        "subject_uri": "fin:DeclaredMeasureSeries",
        "object_uri": "mesh:FlowDecomposition",
        "archetype": "FLOW_DECOMPOSITION",
        "expected_fields": ["rows", "value_label", "render", "verdict", "data_provenance"],
        "description": "Renders fin:DeclaredMeasureSeries as a FLOW_DECOMPOSITION — the edge table root edge first, with `render` carrying the unit and the other-label",
    },
    {
        "subject_uri": "fin:FundingStatusGrid",
        "object_uri": "mesh:ShortfallGrid",
        "archetype": "SHORTFALL_GRID",
        "expected_fields": ["subject_id", "subject_name", "period", "required",
                            "committed", "secured", "shortfall", "state", "data_provenance"],
        "description": "Renders fin:FundingStatusGrid as a SHORTFALL_GRID — authorized/obligated/expended per line per period",
    },
    {
        "subject_uri": "fin:PerformanceIndexSeries",
        "object_uri": "mesh:MultiSeries",
        "archetype": "MULTI_SERIES",
        "expected_fields": ["rows", "series", "value_label", "scope_label", "data_provenance"],
        "description": "Renders fin:PerformanceIndexSeries as a MULTI_SERIES — CPI and SPI as two DIMENSIONLESS declared series; neither declares a unit, which is the assertion, not an omission",
    },
    {
        "subject_uri": "fin:VarianceDecomposition",
        "object_uri": "mesh:VarianceTree",
        "archetype": "VARIANCE_TREE",
        "expected_fields": ["level", "entity_id", "entity_name", "variance",
                            "share_of_root", "stop_reason", "contributors", "data_provenance"],
        "description": "Renders fin:VarianceDecomposition as a VARIANCE_TREE — the only RECURSIVE payload here; `contributors` nests and `stop_reason` says why each branch ended",
    },
    {
        "subject_uri": "fin:VarianceDriverRanking",
        "object_uri": "mesh:ContributionRanking",
        "archetype": "CONTRIBUTION_RANKING",
        "expected_fields": ["rank", "entity_id", "entity_name", "contribution",
                            "share_of_total", "favourable", "value_unit", "data_provenance"],
        "description": "Renders fin:VarianceDriverRanking as a CONTRIBUTION_RANKING — ordered contributors whose signed magnitudes sum to the variance they explain",
    },
    # ── THE ROW THAT WAS MISSING FOR FOUR DAYS ───────────────────────────────────────────
    #
    # `COMPETING_MEASURES` went into the projector on 2026-09-11 with a component, a contract
    # and a glyph, and its contract header names estimate-at-completion by all three
    # earned-value formulas as ITS FIRST CONSUMER. No row ever claimed it, so the verb its
    # passthrough was written for rendered as nothing at all.
    #
    # NEITHER SIDE WAS WRONG AND NO PER-SIDE CHECK COULD SEE IT. The archetype was declared,
    # the verb was declared, and the relation between them was declared nowhere. Derived
    # rather than grepped, SIX archetypes in that table are claimed by no row; this closes
    # the one with a verb waiting, and `test_every_archetype_in_the_projector_is_CLAIMED`
    # now refuses the next.
    {
        "subject_uri": "fin:EstimateAtCompletionComparison",
        "object_uri": "mesh:CompetingMeasures",
        "archetype": "COMPETING_MEASURES",
        # `method_label` (ruling 5, 2026-09-26): the row key that names which EAC formula this
        # row is, renamed off `method` because fleet-wide `method` names the method BLOCK object.
        "expected_fields": ["method_label", "formula", "value", "unavailable_reason",
                            "spread", "spread_percent_of_bac", "lowest_value", "highest_value",
                            "reference_value", "methods_compared", "methods_answered",
                            "all_methods_answered", "value_unit", "data_provenance"],
        "description": "Renders fin:EstimateAtCompletionComparison as COMPETING_MEASURES — all three EAC formulas side by side with the SPREAD as the finding; R-001 rules that pinning one estimate hides the divergence, and an undefined method KEEPS ITS ROW with its reason so three rows are never mistaken for three answers",
    },
    {
        "subject_uri": "fin:EstimateAtCompletion",
        "object_uri": "mesh:ForecastMeasure",
        "archetype": "FORECAST_MEASURE",
        # `method_label` (ruling 5, 2026-09-26) — see the COMPETING_MEASURES row above. The
        # description below still says "the figure WITH its method", and that is still what the
        # card must show; only the key's spelling moved.
        "expected_fields": ["eac", "method_label", "formula", "vac", "etc", "bac",
                            "cpi", "spi", "value_unit", "data_provenance"],
        "description": "Renders fin:EstimateAtCompletion as a FORECAST_MEASURE — the figure WITH its method and formula; a forecast drawn without its method re-creates the ambiguity the mandatory-method refusal just made the asker resolve",
    },
    # ── engine-cost (ADR-0045 pattern) ────────────────────────────────────────────────────
    #
    # SEVEN ROWS, ONE HONEST REFUSAL. Until these existed every cost answer routed correctly,
    # produced its output, and rendered as "Knowledge Document - No content available" -
    # exactly where finance was before its rows landed.
    #
    # `cost_price_composition` IS DELIBERATELY ABSENT. Its payload is an ORDERED WALK: each
    # step names the basis it was struck on and carries a running total, and the order is not a
    # ranking but a SEQUENCE in which each step's basis is the previous step's result.
    # CONTRIBUTION_RANKING is the closest fit and fails on the two fields that carry the whole
    # claim - `basis` and `running_total` have no slot, and they are what proves overhead was
    # struck on labor-plus-fringe rather than on labor. Rendering it as a ranking would also
    # assert that Profit outranks Base cost, which is not a statement anyone made.
    # A STEP_LADDER archetype is the right answer and is a cortex change, outside this lane's
    # fence; until it exists the honest state is unbound rather than mis-bound.
    {
        "subject_uri": "cost:LotCostBreakdown",
        "object_uri": "mesh:ContributionRanking",
        "archetype": "CONTRIBUTION_RANKING",
        "expected_fields": ["rank", "entity_id", "entity_name", "contribution",
                            "share_of_total", "value_unit"],
        "description": "Renders cost:LotCostBreakdown as a CONTRIBUTION_RANKING - what each accounting bucket contributed to one lot's cost, largest first, carrying hours where the bucket is worked rather than purchased",
    },
    {
        "subject_uri": "cost:UnitPriceTrend",
        "object_uri": "mesh:MultiSeries",
        "archetype": "MULTI_SERIES",
        "expected_fields": ["rows", "series", "value_label", "scope_label"],
        "description": "Renders cost:UnitPriceTrend as a MULTI_SERIES - cost per unit at each successive lot, where the PERIOD is the lot rather than a date because a lot is when the money was spent",
    },
    {
        "subject_uri": "cost:LaborComposition",
        "object_uri": "mesh:ContributionRanking",
        "archetype": "CONTRIBUTION_RANKING",
        "expected_fields": ["rank", "entity_id", "entity_name", "contribution",
                            "share_of_total", "value_unit"],
        "description": "Renders cost:LaborComposition as a CONTRIBUTION_RANKING - touch, support and SEPM as shares of one lot's worked effort, each carrying its hours and applied rate",
    },
    {
        "subject_uri": "cost:RateAssumptions",
        "object_uri": "mesh:MultiSeries",
        "archetype": "MULTI_SERIES",
        "expected_fields": ["rows", "series", "value_label", "scope_label"],
        "description": "Renders cost:RateAssumptions as a MULTI_SERIES - the six burden factors over the vintages they were set at; the PERIOD is the vintage date, which is what a rate table is when read as data rather than as a spreadsheet",
    },
    {
        "subject_uri": "cost:RateComparison",
        "object_uri": "mesh:DeltaSet",
        "archetype": "DELTA_SET",
        "expected_fields": ["metric", "direction", "magnitude", "affected", "delta"],
        "description": "Renders cost:RateComparison as a DELTA_SET - applied against estimating, factor by factor. DELTA_SET's own contract opens 'it renders a COMPARISON, never a state', which is this verb exactly; each effect names the composition steps that factor feeds",
    },
    {
        "subject_uri": "cost:CategoryBreakdown",
        "object_uri": "mesh:ContributionRanking",
        "archetype": "CONTRIBUTION_RANKING",
        "expected_fields": ["rank", "entity_id", "entity_name", "contribution",
                            "share_of_total", "value_unit"],
        "description": "Renders cost:CategoryBreakdown as a CONTRIBUTION_RANKING - what SHARE each bucket is and how that share MOVED against the prior lot, which is a different question from what each bucket cost",
    },
    {
        "subject_uri": "cost:SupplierConcentration",
        "object_uri": "mesh:ContributionRanking",
        "archetype": "CONTRIBUTION_RANKING",
        "expected_fields": ["rank", "entity_id", "entity_name", "contribution",
                            "share_of_total", "above_threshold", "value_unit"],
        "description": "Renders cost:SupplierConcentration as a CONTRIBUTION_RANKING - purchased value by party, ordered, with the bound each row was judged against carried alongside it",
    },
    {
        # HELD UNBOUND FOR FIVE DAYS, deliberately, and this is what the wait was for.
        # `mesh:StepLadder` was declared in mesh_system.ttl before it existed in the graph, and
        # Contract D refuses on an undeclared object end — a row added then would have joined
        # the seven mesh:NamedHole failures and stopped the seals pointing at one lane's gap.
        # Verified by ASK against the deployed Fuseki before adding this: StepLadder resolves.
        #
        # Unbound beat mis-bound in the meantime: a mis-binding renders something plausible and
        # wrong, and the refusal was written down beside these rows rather than left as absence.
        "subject_uri": "cost:PriceComposition",
        "object_uri": "mesh:StepLadder",
        "archetype": "STEP_LADDER",
        "expected_fields": ["name", "rate", "basis", "amount", "running_total", "value_unit"],
        "description": "Renders cost:PriceComposition as a STEP_LADDER - the ordered walk from base cost to price, each step naming the figure it was struck on and the running total after it. `basis` is what makes the walk checkable: overhead is struck on labor-plus-fringe, not on the previous running total, and a reader verifying the arithmetic cannot recover that from the amounts",
    },
    # ── Engine S — SUSTAINMENT SAFETY (ADR-0051) ──────────────────────────────────────────
    #
    # THREE ROWS, WRITTEN AFTER A WALK SPENT AN AFTERNOON ON THEIR ABSENCE. The three output
    # classes were declared in `safety_extension.ttl`, Contract D accepted them, the verbs
    # registered and routed at 0.98 — and every card came back 0 bytes, because a class being
    # DECLARED and a class being DRAWABLE are different claims with different checks. The HUD
    # said so all along: `CARD CHOSEN (NOT DECLARED FOR THIS TYPE) · payload-only`.
    #
    # Contract D checks that a class EXISTS and never what KIND it is, so nothing upstream of
    # here could have caught it. That is the fifth mechanism of "registered is not
    # participating": registered, routable, and drawable by nothing.
    {
        "subject_uri": "safety:OrphanedHazardSet",
        "object_uri": "mesh:ContributionRanking",
        "archetype": "CONTRIBUTION_RANKING",
        "expected_fields": ["rank", "entity_id", "entity_name", "contribution",
                            "share_of_total", "value_label", "value_unit", "scope_label"],
        "description": "Renders safety:OrphanedHazardSet as a CONTRIBUTION_RANKING - live hazards with no owned, field-verified mitigation. ORDER AND MAGNITUDE ARE DIFFERENT QUANTITIES and the legend is what keeps that honest: rows are ranked severity-first then age, which is the verb's claim about what matters, while the BAR is days open, because a ranking draws a magnitude and severity is an ordinal with no length. The bars are therefore not monotonic with rank. `favourable` is deliberately absent - an unattended hazard has no favourable direction, so the card shows 'no direction stated' rather than colouring rows against a claim nobody made",
    },
    # ── THE TWO FRACAS OUTPUT CLASSES (ADR-0056 Phase 1), DECLARED 2026-10-08 ───────────────
    #
    # `safety:FailureRecordSet` and `safety:FailureTrend` were declared in the ontology and
    # produced by engine-safety with NO row here, so their success path drew as the universal
    # KNOWLEDGE_DOCUMENT treatment - the same registered-and-routable-and-drawable-by-nothing
    # gap the OrphanedHazardSet note above records. The producers shape their payloads to these
    # archetypes (`rows` + the envelope fields) in agent_fleet/safety_agent/measures.py.
    # FLIPPED 2026-10-21 (202) to match cortex-ui's DERIVED_BINDINGS (cortex 26bce42 packet section 4):
    # the CONTRIBUTION_RANKING projection kept no part, no count and no records, which is the
    # whole of what was asked ("part, count, records by date with source refs"). The flat
    # measure reply is fenced whole by the document path, so these fields arrive one level up.
    {
        "subject_uri": "safety:FailureRecordSet",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["part_number", "failure_count", "failures", "platforms",
                            "systems_of_record_cited"],
        "description": "Renders safety:FailureRecordSet as a KNOWLEDGE_DOCUMENT - the failures recorded for one safety-critical part across every program and system of record the caller may view: the part, the count, and each record by observed date with its connector:record_id citation. Cortex draws it with the record-set render keyed by output_uri; the ranking it replaced dropped all three",
    },
    {
        "subject_uri": "safety:FailureTrend",
        "object_uri": "mesh:MultiSeries",
        "archetype": "MULTI_SERIES",
        "expected_fields": ["rows", "series", "value_label", "scope_label"],
        "description": "Renders safety:FailureTrend as a MULTI_SERIES - failures recorded on one platform per calendar month (observed_on, no timezone), one declared series in the unit 'failures', empty months zero-filled so a gap reads as none rather than missing; the PERIOD is the month and each row carries the citations behind its count",
    },
    # ── THE TWO BELOW ARE KNOWLEDGE_DOCUMENT BY RULING, NOT BY FIT ────────────────────────
    #
    # Both are single-subject statements rather than rankings or series, and no declared
    # archetype carries a severity/probability pair with its citation. KNOWLEDGE_DOCUMENT is
    # the universal treatment - its renderer accepts any string and publishes an empty refusal
    # vocabulary - so these draw today with the disclosure strip.
    #
    # A SAFETY ARCHETYPE IS THE RIGHT ANSWER AND IS NOT THIS LANE'S TO MINT. The argument for
    # it is the MIL-STD-882E severity vocabulary: I-IV with Table III's probability letters is
    # a real shape no existing archetype expresses, and `mesh:HazardDeclaration` is NOT it -
    # its declared severity set is CRITICAL/WARNING/INFO, so binding to it would assert a
    # vocabulary the payload does not speak and produce the same blank card one layer along.
    # Unbound beats mis-bound; prose beats mis-bound too, and it beats blank.
    {
        "subject_uri": "safety:DeferralRiskCard",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["work_order_id", "is_critical", "checked_against",
                            "reopens_hazard", "severity", "probability"],
        "description": "Renders safety:DeferralRiskCard as a KNOWLEDGE_DOCUMENT - what deferring one work order costs, including the explicit not-critical statement and how many critical items it was checked against, because an empty answer and a completed check are different facts and prose can say so",
    },
    {
        "subject_uri": "safety:RiskAssessmentDraft",
        "object_uri": "mesh:KnowledgeDocument",
        "archetype": "KNOWLEDGE_DOCUMENT",
        "expected_fields": ["hazard_id", "severity", "probability", "risk_level",
                            "acceptance_audience", "citations"],
        "description": "Renders safety:RiskAssessmentDraft as a KNOWLEDGE_DOCUMENT - a DRAFTED severity and probability with the matrix cell that produced the level and the audience whose acceptance it would require. Prose is the honest treatment for a draft that is explicitly not a decision: no archetype should make it look like one",
    },
    # ── mesh:NoticePartSet (Lane 1, roll #23, 2026-10-08). Runbook site 4. ────────────────
    # "which parts does PCN26-184 affect" (engine-o, mesh:whichPartsDoesThisNoticeAffect). On rev
    # 181 nothing bound this subject, so the answer drew as a KNOWLEDGE_DOCUMENT of its own JSON.
    # Paired with cortex-ui's DERIVED_BINDINGS row of the same subject and object; the fleet
    # mirror seal holds the two together. `expected_fields` is what the projector requires
    # (`rows`) plus what the view cannot draw without (`title`, `columns`).
    {
        "subject_uri": "mesh:NoticePartSet",
        "object_uri": "mesh:InstancesByProperty",
        "archetype": "INSTANCES_BY_PROPERTY",
        "expected_fields": ["title", "columns", "rows", "row_identity", "target"],
        "description": "Renders mesh:NoticePartSet as an INSTANCES_BY_PROPERTY table - one row per part a sustainment notice affects, identified by the part's IRI and labelled by its P/N",
    },
    # mesh:WhereUsedSet (engine-o, mesh:whereIsThisPartUsed, ADR-0065 section 4).
    {
        "subject_uri": "mesh:WhereUsedSet",
        "object_uri": "mesh:InstancesByProperty",
        "archetype": "INSTANCES_BY_PROPERTY",
        "expected_fields": ["title", "columns", "rows", "row_identity", "target"],
        "description": "Renders mesh:WhereUsedSet as an INSTANCES_BY_PROPERTY table - one row per end item and program a part is used in, with its rolled-up quantity per end item and the configuration the row was answered from",
    },
    # engine-fin's two lookups (ruled 2026-11-25): no amounts, one table each.
    {
        "subject_uri": "fin:FiscalCalendarPeriods",
        "object_uri": "mesh:InstancesByProperty",
        "archetype": "INSTANCES_BY_PROPERTY",
        "expected_fields": ["title", "columns", "rows", "row_identity", "target"],
        "description": "Renders fin:FiscalCalendarPeriods as an INSTANCES_BY_PROPERTY table - one row per period of the declared fiscal calendar in calendar order, the status period marked",
    },
    {
        "subject_uri": "fin:HierarchyChildren",
        "object_uri": "mesh:InstancesByProperty",
        "archetype": "INSTANCES_BY_PROPERTY",
        "expected_fields": ["title", "columns", "rows", "row_identity", "target"],
        "description": "Renders fin:HierarchyChildren as an INSTANCES_BY_PROPERTY table - one row per descendant of a named element, with its level, role, parent and depth",
    },
]


# ── `lookup_capability` REMOVED 2026-08-20 (ADR-0017 amendment, the seam) ──────────────
# The render-time lookup lived here and answered "what archetype for this output_uri?" from
# a hand-maintained table. It is replaced by `capability_registry.select_presentation`,
# which answers a better question -- "what archetype can THIS CALLER render that THIS
# PAYLOAD satisfies?" -- against menus the frontends register from their own component
# contracts. Anonymous callers get the DERIVED UNION of those menus, so no path reads a
# hand-maintained table any more.
#
# THE FILE SURVIVES because it has two OTHER jobs, and the acceptance that said "delete
# capabilities.py" had not separated them:
#   * PRESENTATION_CAPABILITIES drives Engine F's OWN startup registration of
#     (output_shape)-[mesh:rendersAs]->(archetype) triples into the mesh graph. That is the
#     presentation-as-predicate registration this ADR is named for -- the BACKEND
#     advertising to the GRAPH -- and it is a different concern from a UI's render menu.
#     Deleting the file would have silently stopped it.
#   * canonical_iri_for_lookup is the compact-vs-full IRI folding, still consumed by
#     main.py.
