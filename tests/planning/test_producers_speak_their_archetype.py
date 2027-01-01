"""Every bound producer must emit the AXIS KEYS its archetype requires.

THREE BLANK CARDS IN ONE MORNING, all the same defect and all invisible until deployed:

    plan Site Load     -> THRESHOLD_GRID  "cell is missing its subject or period"
    plan Maturity Grid -> MATRIX_GRID     "cell is missing its row or column"

The archetypes are GENERIC BY CONSTRUCTION: a threshold grid draws subject x period, a matrix
draws row x column, and neither may learn the words "site" or "capability". The producers were
emitting only domain names — `site_id`, `capability_id`, `load` — so to the component the
payload had no axes at all. Every component was RIGHT to refuse; nothing was broken except the
seam between them, and the seam had no test.

WHY THIS FAILURE MODE IS SO EXPENSIVE. It cannot be caught by any test on either side alone.
The producer's own tests pass — the rows are correct domain data. The component's own tests
pass — it refuses a payload with no axes, exactly as its contract says. Only the PAIR is wrong,
and the pair is only assembled in a browser, which is why all three were found by looking at
screenshots.

WHERE THE REQUIRED KEYS COME FROM. Read out of cortex-ui's contract files when the sibling repo
is checked out, so this cannot go stale against a contract that grows a field. When it is not,
the mirror below is used AND asserted equal to the parsed result whenever both are available —
a hand-copied list nobody checks is the second-source-of-truth problem this repo has been bitten
by before (the phantom service URL, the re-register list, the readiness probes: each was a
population someone remembered rather than enumerated).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from agent_fleet.planning_agent import measures
from agent_fleet.planning_agent.seed import build_seed

_CORTEX = Path(__file__).resolve().parents[3] / "cortex-ui" / "src" / "components" / "planning"
_CORTEX_SRC = _CORTEX.parents[1]

#: archetype -> (contract file, TS interface holding one cell/row)
_CONTRACTS = {
    "THRESHOLD_GRID": ("ThresholdGrid.contract.ts", "ThresholdCell"),
    "MATRIX_GRID": ("MatrixGrid.contract.ts", "MatrixCell"),
    "INTERVAL_TIMELINE": ("IntervalTimeline.contract.ts", "IntervalRow"),
    # Moved into an ADR-0055 package; names its own path like the three below.
    "SHORTFALL_GRID": (_CORTEX_SRC / "archetypes" / "shortfall-grid" / "contract.ts", "ShortfallCell"),
    "PERIOD_SERIES": ("PeriodSeries.contract.ts", "PeriodSeriesRow"),
    # ENGINE F (finance), ADR-0045. Added when the three were put into the projector
    # 2026-09-02 — this seal FAILED first and is the reason they have conformance cases at
    # all: it enumerates from the projector's own table, so adding a projected archetype
    # without a producer case is caught here rather than by a blank card in a demo.
    # These three moved into ADR-0055 packages (cortex 85bbf0f, then f0da7f9 for VARIANCE_TREE
    # and MULTI_SERIES), so each names its own path rather than repointing `_CORTEX`, which
    # every other entry here resolves against.
    "VARIANCE_TREE": (_CORTEX_SRC / "archetypes" / "variance-tree" / "contract.ts", "VarianceNode"),
    "CONTRIBUTION_RANKING": (_CORTEX_SRC / "archetypes" / "contribution-ranking" / "contract.ts",
                             "ContributionRow"),
    "FORECAST_MEASURE": ("ForecastMeasure.contract.ts", "ForecastRow"),
    "MULTI_SERIES": (_CORTEX_SRC / "archetypes" / "multi-series" / "contract.ts", "MultiSeriesRow"),
}

#: Projected archetypes with no producer case here, each with the reason. AN EXEMPTION IS A
#: CLAIM, and the coverage test below forces it to be written down rather than left as a gap
#: nobody can see.
_EXEMPT = {
    # STEP_LADDER — AMENDED 2026-09-11 RATHER THAN DELETED, and the difference is the point.
    # cortex's entry said to DELETE it when the conformance case landed. I deleted it, and this
    # seal went red: the instruction assumed the case would land HERE, and it landed in
    # tests/cost/test_cost_cards_conform.py — which is where cortex's own text said it belonged.
    # An instruction written for one outcome should not be followed into a different one.
    #
    # So the exemption stays, now stating the true reason: no PLANNING producer emits a
    # build-up, and the conformance for the only producer that does lives beside its engine.
    "STEP_LADDER": (
        "no PLANNING producer emits a build-up - engine-cost's cost_price_composition does, "
        "and its conformance case is in tests/cost/test_cost_cards_conform.py, which runs it "
        "against cortex's StepLadder contract"
    ),
    # COMPETING_MEASURES, 2026-09-11. Same shape: its only producer is engine-fin's
    # `fin_eac_comparison`, so conformance belongs beside that engine rather than here.
    "COMPETING_MEASURES": (
        "no PLANNING producer emits competing measures - engine-fin's fin_eac_comparison does, "
        "and its seals are in tests/finance/test_eac_comparison.py"
    ),
    # AMENDED 2026-09-05: no longer true of the fleet, and a stale exemption is a claim.
    # `cost_rate_comparison` binds to DELTA_SET and IS a measure over seed state. It is exempt
    # HERE because this module enumerates planning and finance producers; its conformance
    # lives beside its own engine, in tests/cost/test_cost_cards_conform.py, so that adding a
    # cost verb does not require editing a planning test.
    "DELTA_SET": (
        "no PLANNING producer emits it - it comes from a committed scenario diff. "
        "engine-cost's cost_rate_comparison does produce it; conformance for that binding is "
        "in tests/cost/test_cost_cards_conform.py"
    ),
    # CANVAS_SEED is a CONSUMER binding, not a component one, and the distinction is the
    # ruling that created the category: a binding declares either a component (something
    # DRAWN, with a row contract this test can conform against) or a consumer (something
    # ACTED ON), and the seal checks whichever was declared.
    #
    # Its payload is a list of ARTIFACT IDS — strings, not rows — so there is no row
    # interface to conform to and no producer measure that emits it: it is the answer to a
    # request for a whole board, produced by a BFF orchestration. Its shape is declared by
    # its receiver in cortex-ui/src/lib/canvasSeedFromAnswer.ts and pinned on this side by
    # the CANVAS_SEED arms in tests/planning/test_planning_archetypes_are_projected.py,
    # which is where a shape change would be caught.
    #
    # Writing a row contract for it would be classification-is-not-existence committed
    # deliberately: asserting a renderable row shape for an archetype that renders no rows.
    "CANVAS_SEED": (
        "a CONSUMER binding, not a component: its payload is artifact ids (strings), not "
        "rows, and no measure produces it — a BFF orchestration does. Shape is declared by "
        "the receiver (canvasSeedFromAnswer.ts) and pinned by the CANVAS_SEED arms in "
        "test_planning_archetypes_are_projected.py"
    ),
    # SOURCE_LEDGER, 2026-09-19 (lane 32). Runbook site 6, and it is exempt HERE for TWO
    # independent reasons rather than one — worth writing down, because either alone would be
    # repaired by a change that does not fix the other.
    #
    #   1. no PLANNING producer emits a ledger. Its two producers are engine-lg GRAPHS
    #      (fin_program_brief, cost_lot_costing_review), not measures, so the parametrised
    #      producer walk in this file cannot reach them: it enumerates
    #      agent_fleet.planning_agent.measures.
    #   2. `_CORTEX` in this file resolves to cortex-ui/src/components/PLANNING. The ledger's
    #      contract is in src/components/LEDGER, so `_parse_required` here would return None
    #      for it and the mirror would become the only source — a hand-copied list nobody
    #      checks, which is precisely what the cross-check above exists to prevent.
    #
    # ⛔ AND NOT REPAIRED BY REPOINTING `_CORTEX`. That name resolves a DIRECTORY used by
    # every other entry in _CONTRACTS; widening it to reach a second directory would change
    # what those entries parse. A name in this file has already been bound twice with exactly
    # that shape and silently disabled a scan 280 lines away (2026-09-19, lane 91).
    #
    # Conformance lives beside the engine that emits it, in
    # tests/graph_host/test_the_projector_carries_the_ledger.py, which reads the SAME cortex
    # contract file this one would have and asserts the mirror against it there.
    # INSTANCES_BY_PROPERTY, 2026-10-08 (Lane 1, roll #23). Exempt here for SOURCE_LEDGER's two
    # reasons: its producer is engine-o's notice_parts, not a planning measure, and its cortex
    # type lives in components/InstancesByProperty, which `_CORTEX` does not resolve.
    "INSTANCES_BY_PROPERTY": (
        "no PLANNING producer emits it - engine-o's notice_parts does, and its cortex type is "
        "in components/InstancesByProperty rather than components/planning. Conformance is in "
        "tests/test_notice_parts_renders_as_instances_by_property.py"
    ),
    "SOURCE_LEDGER": (
        "no PLANNING producer emits a ledger - engine-lg's fin_program_brief and "
        "cost_lot_costing_review do, and they are graphs rather than measures so this file's "
        "producer walk cannot reach them. Its cortex contract also lives in components/ledger "
        "rather than components/planning, which _CORTEX here does not resolve. Conformance is "
        "in tests/graph_host/test_the_projector_carries_the_ledger.py"
    ),
    # FLOW_DECOMPOSITION (Lane 1, 0.4.81). Its producer is engine-fin's dataset-kind measure
    # row, declared in an overlay, so this file's walk of built-in measures cannot reach it.
    # Cortex's contract declares the edge in a comment, not a row interface, so there is no
    # type here to parse.
    "FLOW_DECOMPOSITION": (
        "no PLANNING producer emits a flow table - engine-fin's dataset-kind measure row does, "
        "and cortex's contract names no edge row type. Conformance is beside the engine: "
        "tests/finance/test_variance_decomposition_over_the_ev_fixture.py (the edges against "
        "an independent computation) and tests/finance/test_the_flow_table_reaches_the_card.py "
        "(the served envelope through the projector)"
    ),
    # WATERFALL (Lane 1, 0.4.93). No engine declares the shape yet: fin's COMPUTED_SHAPES entry
    # will, from the same dataset-kind measure row as FLOW_DECOMPOSITION, which this file's walk
    # of built-in measures cannot reach.
    "WATERFALL": (
        "no PLANNING producer emits a waterfall - engine-fin's dataset-kind measure row will, "
        "once fin's COMPUTED_SHAPES entry declares the shape. Conformance is beside the engine: "
        "tests/finance/test_the_waterfall_reaches_the_card.py (a minus row's served envelope, "
        "rows plus walk, through the projector, and the passthrough against cortex's "
        "WATERFALL_ENVELOPE_FIELDS)"
    ),
}

#: THE MIRROR — used only when the sibling repo is absent, and cross-checked against the
#: parsed contract whenever it is present. Required (non-optional) fields only.
_MIRROR = {
    # ENGINE F (finance). REQUIRED (non-optional) fields only, per this table's rule — the
    # cross-check against the parsed contract is what keeps these honest when the sibling
    # repo is present.
    #
    # NOTE what is NOT here: `rank`. The producer emits it and CONTRIBUTION_RANKING's
    # contract does not declare it, because ORDER is the answer and the contract says
    # orderIsUpstream — a rank column is a convenience, not a required field. Listing it
    # would assert a contract cortex never made.
    "VARIANCE_TREE": {"level", "entity_id", "entity_name", "variance"},
    "CONTRIBUTION_RANKING": {"entity_id", "entity_name", "contribution"},
    # Ruling 5: the row key is `method_label` (fleet-wide `method` names the method BLOCK).
    # Producer half 7da1f286; cortex's reader half d7d6593, pinned at bd782c5, no fallback.
    "FORECAST_MEASURE": {"method_label", "formula", "eac"},
    # MULTI_SERIES declares only `period` structurally — the rest of the row is an index
    # signature, because WHICH keys carry numbers is declared per payload in `series`. The
    # real guard for this archetype is not a key list; it is
    # `test_every_declared_series_appears_in_every_row` below.
    "MULTI_SERIES": {"period"},
    "THRESHOLD_GRID": {"subject_id", "period", "value", "threshold", "over_threshold"},
    # `assessed_at`/`assessed_by`/`assessment_count` are OPTIONAL in the contract — the
    # producer supplies all three, but a cell may honestly have no provenance. Listing them
    # here was this file's own first draft, and the cross-check below caught it, which is the
    # positive control working before the test ever ran against a real defect.
    "MATRIX_GRID": {"row_id", "column_id", "level", "target_level", "gap"},
    "SHORTFALL_GRID": {"subject_id", "subject_name", "period", "required", "committed",
                       "secured", "shortfall", "state"},
    "PERIOD_SERIES": {"period", "capex", "expense", "total", "cap", "over_cap", "overage"},
    "INTERVAL_TIMELINE": {
        "group_kind", "group_id", "group_name", "group_weight",
        "initiative_id", "initiative_name", "phase_id", "phase_name", "phase_sequence",
        "project_id", "project_name", "planned_start", "planned_end",
        "actual_start", "actual_end", "risk_flag",
    },
}


def _parse_required(archetype: str) -> set[str] | None:
    """Required field names of the archetype's cell interface, or None if unavailable."""
    fname, iface = _CONTRACTS[archetype]
    path = fname if isinstance(fname, Path) else _CORTEX / fname
    if not path.is_file():
        return None
    src = path.read_text(encoding="utf-8")
    m = re.search(rf"export interface {iface} \{{(.*?)^\}}", src, re.S | re.M)
    if not m:
        return None
    body = re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)      # block comments
    body = re.sub(r"//[^\n]*", "", body)                          # line comments
    # `name: type;` is required; `name?: type;` is optional.
    return {g for g in re.findall(r"^\s*(\w+)\s*:", body, re.M)}


def _required(archetype: str) -> set[str]:
    parsed = _parse_required(archetype)
    if parsed is None:
        return _MIRROR[archetype]
    assert parsed == _MIRROR[archetype], (
        f"{archetype}: the mirror in this file has drifted from cortex-ui's contract.\n"
        f"  contract has, mirror lacks: {sorted(parsed - _MIRROR[archetype])}\n"
        f"  mirror has, contract lacks: {sorted(_MIRROR[archetype] - parsed)}\n"
        "Update _MIRROR — and check whether the PRODUCERS need the new field too."
    )
    return parsed


@pytest.fixture(scope="module")
def state():
    return build_seed()


def test_the_contracts_are_actually_being_read():
    """Positive control. If the sibling repo is absent this test says so out loud rather than
    letting the whole module quietly degrade to checking a hand-written list against itself."""
    if not _CORTEX.is_dir():
        pytest.skip(f"cortex-ui not checked out beside this repo ({_CORTEX}) — mirror in use")
    for archetype in _CONTRACTS:
        assert _parse_required(archetype), f"could not parse {archetype}'s cell interface"


@pytest.mark.parametrize(
    "archetype,rows_of",
    [
        ("THRESHOLD_GRID", lambda s: measures.plan_site_load(s)),
        ("MATRIX_GRID", lambda s: measures.plan_maturity_grid(s)),
        ("INTERVAL_TIMELINE", lambda s: measures.plan_schedule(s)),
        ("INTERVAL_TIMELINE", lambda s: measures.plan_capability_path(s, capability_id="C4")["rows"]),
        ("SHORTFALL_GRID", lambda s: measures.plan_funding_gap(s, group_by="org")),
        ("SHORTFALL_GRID", lambda s: measures.plan_funding_gap(s, group_by="initiative")),
        ("PERIOD_SERIES", lambda s: measures.plan_cost_curve(s)),
    ],
    ids=["site_load", "maturity_grid", "schedule", "capability_path",
         "funding_gap_by_org", "funding_gap_by_initiative", "cost_curve"],
)
def test_the_producer_emits_every_key_its_archetype_requires(state, archetype, rows_of):
    rows = rows_of(state)
    assert rows, "producer returned no rows — the check would be vacuous"
    required = _required(archetype)
    for row in rows:
        missing = required - set(row)
        assert not missing, (
            f"{archetype}: a row is missing {sorted(missing)}.\n"
            "The component will MOUNT and REFUSE — a blank card with a contract reason, not "
            "an error. Domain names are not axis keys."
        )


def test_every_projected_archetype_has_a_producer_case():
    """THE ENUMERATION, and it is the point of this file.

    The first draft of this test covered the three archetypes I had just debugged. SHORTFALL_GRID
    was projected, bound, and broken in exactly the same way, and the test passed — because the
    list was REMEMBERED rather than enumerated. That is the same defect as the re-register list,
    the phantom service URL and the readiness probes: a fix applied to the instances someone
    could recall, not to the population that shares the cause.

    So the population is read from the projector's own table. Add an archetype there and this
    fails until it has a producer case or a written exemption.
    """
    src = (Path(__file__).resolve().parents[2] / "agent_fleet" / "presentation_agent"
           / "main.py").read_text(encoding="utf-8")
    block = re.search(r"_PROJECTED_ARCHETYPES: Dict\[str, tuple\] = \{(.*?)^\}", src, re.S | re.M)
    assert block, "could not find _PROJECTED_ARCHETYPES — the projector's shape moved"
    projected = set(re.findall(r'^\s*"(\w+)":', block.group(1), re.M))
    assert len(projected) >= 5, f"parsed only {projected} — the regex is not reading the table"

    covered = set(_CONTRACTS) | set(_EXEMPT)
    uncovered = projected - covered
    assert not uncovered, (
        f"projected archetypes with no producer conformance case: {sorted(uncovered)}. "
        "Each one can mount and refuse with a blank card that no test on either side catches."
    )


# ── THE PRODUCER POPULATION WAS ALSO REMEMBERED ───────────────────────────────────────
#
# This file already fixed the ARCHETYPE population once: the coverage test above enumerates
# from the projector's own table because a remembered list of archetypes missed
# SHORTFALL_GRID. The PRODUCER population above is still remembered — one lambda per
# archetype, all seven of them Engine P's.
#
# So a SECOND producer binding to an EXISTING archetype is unguarded, and that is exactly
# what happened. Engine F bound fin:BurnRateSeries and fin:PerformanceIndexSeries to
# PERIOD_SERIES, emitted none of its seven required keys, and every seal in this repo stayed
# green: the archetype had a producer case (Engine P's), the binding was declared, the class
# was seeded, the renderer selected correctly — and the card mounted and refused.
#
# MEASURED 2026-09-02: both producers are missing SIX of the seven required keys. The
# archetype's row contract is capex/expense/total/cap/over_cap/overage — Engine P's cost
# curve — so this was never a payload gap. It was the wrong archetype, and the binding could
# not have been made to work by adding a field.
#
# Derived from PRESENTATION_CAPABILITIES so the seventh Engine F verb inherits the guard.

_FIN_WRONG_ARCHETYPE: dict = {
    # EMPTIED 2026-09-02, BY THE GUARD BELOW RATHER THAN BY MEMORY. Both entries named
    # (fin:BurnRateSeries, PERIOD_SERIES) and (fin:PerformanceIndexSeries, PERIOD_SERIES) as
    # unsatisfiable bindings. mesh:MultiSeries was minted, both were rebound, and
    # `test_every_named_wrong_binding_STILL_fails` went red with "is exempted but no longer
    # bound — delete the entry".
    #
    # THAT IS THE WHOLE POINT OF THAT TEST. A stale exemption is worse than no exemption: it
    # is a fixed defect still described as broken, silently suppressing a live check. The dict
    # stays because the next unsatisfiable binding needs somewhere to be written down WITH ITS
    # REASON, and empty is the honest state rather than a deleted mechanism.
}


#: Extra spoken-mandatory slots a fin verb needs beyond `program_id`. `method` is mandatory
#: with NO DEFAULT by ADR-0045 ruling — supplying one here is the test's job, not the engine's,
#: and the refusal it would otherwise raise is itself sealed in tests/finance/.
_FIN_EXTRA_KWARGS = {"fin_eac_calculation": {"method": "CPI"}}


def _call_fin(fn, state):
    """Invoke a fin producer with its mandatory slots filled."""
    from agent_fleet.finance_agent.seed import PROGRAM_ID
    return fn(state, program_id=PROGRAM_ID, **_FIN_EXTRA_KWARGS.get(fn.__name__, {}))


def _fin_producer_bindings():
    """(subject_uri, archetype, producer_fn) for every fin: binding, derived not listed."""
    from agent_fleet.presentation_agent.capabilities import PRESENTATION_CAPABILITIES
    from agent_fleet.finance_agent import measures as fin_measures
    by_output = {uri: fn for fn, uri in fin_measures.OUTPUT_URI.items()}
    out = []
    for cap in PRESENTATION_CAPABILITIES:
        subj = cap["subject_uri"]
        if not subj.startswith("fin:"):
            continue
        full = subj.replace("fin:", "http://invincible-agent/fin#", 1)
        fn_name = by_output.get(full) or by_output.get(subj)
        if fn_name:
            out.append((subj, cap["archetype"], getattr(fin_measures, fn_name)))
    return out


def test_every_FIN_producer_emits_its_archetype_keys_or_is_a_named_wrong_binding():
    """Every fin: binding, derived from the capability table rather than remembered.

    An entry in `_FIN_WRONG_ARCHETYPE` is a CLAIM that the binding is unsatisfiable, not a
    licence to skip it — the test below proves each exemption still fails, so a stale one
    cannot sit here pretending to be a known issue after it is fixed.
    """
    from agent_fleet.finance_agent.seed import build_seed
    st = build_seed()
    bindings = _fin_producer_bindings()
    assert len(bindings) >= 6, f"derived only {len(bindings)} fin bindings — the derivation is stale"

    failures = []
    for subj, archetype, fn in bindings:
        if (subj, archetype) in _FIN_WRONG_ARCHETYPE:
            continue
        if archetype not in _CONTRACTS and archetype not in _MIRROR:
            continue
        rows = _call_fin(fn, st)
        rows = rows["rows"] if isinstance(rows, dict) else rows
        assert rows, f"{subj}: producer returned no rows — the check would be vacuous"
        missing = _required(archetype) - set(rows[0])
        if missing:
            failures.append(f"{subj} -> {archetype} missing {sorted(missing)}")
    assert not failures, (
        "bound fin producers that will MOUNT AND REFUSE:\n  " + "\n  ".join(failures)
        + "\nAdd the keys, or record it in _FIN_WRONG_ARCHETYPE with why the binding cannot "
          "be satisfied at all."
    )


def test_every_named_wrong_binding_STILL_fails():
    """THE EXEMPTIONS ARE PROVEN, not asserted. A stale exemption is worse than none: it is a
    fixed defect still described as broken, and it silently suppresses a real check."""
    from agent_fleet.finance_agent.seed import build_seed
    st = build_seed()
    st_bindings = {(s, a): fn for s, a, fn in _fin_producer_bindings()}
    for key, reason in _FIN_WRONG_ARCHETYPE.items():
        assert key in st_bindings, f"{key} is exempted but no longer bound — delete the entry"
        assert len(reason) > 80, f"{key}: an exemption needs a reason, not a label"
        rows = _call_fin(st_bindings[key], st)
        rows = rows["rows"] if isinstance(rows, dict) else rows
        missing = _required(key[1]) - set(rows[0])
        assert missing, (
            f"{key} is listed as an unsatisfiable binding but its producer now emits every "
            f"required key. If the archetype was fixed or the binding changed, DELETE the "
            f"exemption — it is now suppressing a live check."
        )


# ── MULTI_SERIES: THE DECLARATION IS THE CONTRACT ─────────────────────────────────────
#
# A key-presence check cannot guard this archetype, because its row shape is an index
# signature: which keys carry numbers is declared per payload in `series`. So the two things
# worth asserting are the two the contract names as refusals — a declared series that appears
# in no row, and series that declare different units.


def _fin_series_declarations():
    """(fn_name, series_decl, rows) for every verb that declares series."""
    from agent_fleet.finance_agent import measures as fin_measures
    from agent_fleet.finance_agent.seed import build_seed
    st = build_seed()
    out = []
    for fn_name, decl in fin_measures.SERIES.items():
        fn = getattr(fin_measures, fn_name)
        rows = _call_fin(fn, st)
        out.append((fn_name, decl, rows["rows"] if isinstance(rows, dict) else rows))
    return out


def test_every_declared_series_appears_in_every_row():
    """`a declared series appears in no row` is a refusal reason. Declaring a key the rows do
    not carry produces a card that refuses — the failure this archetype exists to make loud."""
    for fn_name, decl, rows in _fin_series_declarations():
        assert rows, f"{fn_name}: no rows — the check would be vacuous"
        for spec in decl:
            key = spec["key"]
            missing = [i for i, r in enumerate(rows) if not isinstance(r.get(key), (int, float))]
            assert not missing, (
                f"{fn_name} declares series {key!r} but rows {missing[:3]} carry no number "
                f"under it — the card will refuse with 'a declared series appears in no row'"
            )


def test_series_on_one_card_share_a_unit():
    """⛔ ONE AXIS IS A CLAIM THAT TWO QUANTITIES ARE COMPARABLE.

    The archetype refuses mixed units rather than drawing a second axis, so a verb declaring a
    USD series beside a dimensionless one produces a card that will not draw. Absent `unit`
    means DIMENSIONLESS — a ratio, not an unknown currency — so absent and present must not be
    mixed either.
    """
    for fn_name, decl, _rows in _fin_series_declarations():
        units = {spec.get("unit") for spec in decl}
        assert len(units) == 1, (
            f"{fn_name} declares series with differing units {units} — they cannot share an "
            f"axis, and the card refuses rather than drawing dollars beside a ratio"
        )


def test_a_dimensionless_series_declares_NO_unit_key_rather_than_a_null_one():
    """`unit: None` and no `unit` at all are the same to Python and NOT the same on the wire.

    The contract reads absence as dimensionless; a JSON `"unit": null` is a different claim to
    a reader of the payload, and this is the same absent-means-silent rule VALUE_UNIT follows
    by omitting fin_performance_indices rather than mapping it to None.
    """
    from agent_fleet.finance_agent import measures as fin_measures
    for fn_name, decl in fin_measures.SERIES.items():
        for spec in decl:
            if "unit" in spec:
                assert spec["unit"], (
                    f"{fn_name}: series {spec['key']!r} carries an empty/None unit. Omit the "
                    f"key entirely to declare it dimensionless."
                )
