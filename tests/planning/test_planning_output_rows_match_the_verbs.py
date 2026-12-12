"""Every output class a planning verb registers has an output row, and the rows say what the verbs emit.

The population is `measures.OUTPUT_URI`, never a typed list. Section 1 holds the rows to the classes
the verbs register; section 2 calls each verb on the seed and reads its row against what came back.
A record is the verb's result when that is a list, its `rows` list when it is a dict that has one,
and otherwise the one flat dict (a `grain: []` output). Mirrors
`tests/safety/test_safety_output_rows_match_the_verbs.py`.
"""
from __future__ import annotations

import dataclasses
import re
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from agent_fleet.planning_agent import measures
from agent_fleet.planning_agent.entities import FISCAL_PERIODS, Dependency, Interval
from agent_fleet.planning_agent.seed import build_seed
from agent_fleet.planning_agent.state import MoveProject, PlanStore, SetCommitment, SetCost
from agent_fleet.utils import output_rows as orows

SHIPPED = Path(__file__).resolve().parents[2] / "policy" / "outputs"
ROOT = Path(__file__).resolve().parents[2]
_SKIP_DIRS = {"planning_agent", "baml_client", ".venv", "__pycache__"}


def _verb_outputs() -> set[str]:
    return set(measures.OUTPUT_URI.values())


def _mesh_rows(directory: Path) -> set[str]:
    return {u for u in orows.load_output_rows(directory) if u.startswith(measures.MESH)}


def _producers_text() -> str:
    """The text of every non-planning .py under agent_fleet/ and src/."""
    parts = []
    for top in ("agent_fleet", "src"):
        for path in (ROOT / top).rglob("*.py"):
            if _SKIP_DIRS & set(path.relative_to(ROOT).parts):
                continue
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def _has_producer(uri: str, text: str) -> bool:
    """The full URI, or `mesh#<Name>`, or the quoted `"<Name>"` (engines that build the URI from the
    namespace and the name, e.g. InstanceEnumeration)."""
    name = uri.split("#", 1)[1]
    return uri in text or f"mesh#{name}" in text or f'"{name}"' in text


def _orphans(directory: Path) -> list[str]:
    text = _producers_text()
    return sorted(u for u in _mesh_rows(directory) - _verb_outputs() if not _has_producer(u, text))


def test_every_planning_verb_output_has_a_row():
    assert _verb_outputs(), "no planning verb names an output class; the seal would pass vacuously"
    assert _verb_outputs() <= _mesh_rows(SHIPPED)


def test_every_other_mesh_row_has_a_producer_outside_the_planning_engine():
    assert _mesh_rows(SHIPPED) - _verb_outputs(), "no non-planning mesh# row; the search would pass vacuously"
    assert _orphans(SHIPPED) == []


def test_a_row_for_a_class_no_verb_emits_and_no_engine_produces_is_an_orphan(tmp_path):
    copy = tmp_path / "outputs"
    shutil.copytree(SHIPPED, copy)
    text = (SHIPPED / "ChangeLog.yaml").read_text(encoding="utf-8").replace("#ChangeLog", "#NoSuchThingSet")
    (copy / "NoSuchThingSet.yaml").write_text(text, encoding="utf-8")
    assert _orphans(copy) == [measures.MESH + "NoSuchThingSet"]


def test_a_planning_row_whose_verb_stops_emitting_the_class_is_an_orphan(monkeypatch):
    dropped = dict(measures.OUTPUT_URI)
    gone = dropped.pop("plan_coverage_gap")
    monkeypatch.setattr(measures, "OUTPUT_URI", dropped)
    assert _orphans(SHIPPED) == [gone]


@pytest.mark.parametrize("uri", sorted(_verb_outputs()))
def test_removing_a_planning_row_file_leaves_exactly_that_class_without_a_row(uri, tmp_path):
    copy = tmp_path / "outputs"
    shutil.copytree(SHIPPED, copy)
    (copy / f"{uri.split('#')[1]}.yaml").unlink()
    assert _verb_outputs() - _mesh_rows(copy) == {uri}


# -- Section 2: the rows say what the verbs EMIT ---------------------------------------------

M = 1_000_000.0
_FISCAL = re.compile(r"FY\d{2}-Q[1-4]")


def _numeric(v) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


@pytest.fixture(scope="module")
def results() -> dict:
    """Each verb's result on the seed, by fn. The scenario forks SC1 (P5 slid left: breaks D4, and a
    cost cut), because the seed's baseline has no dependency violation to emit."""
    store = PlanStore(build_seed())
    store.fork("SC1", "slide P5 left")
    store.append_op("SC1", MoveProject("P5", Interval("2026-07-01", "2026-09-30")))
    store.append_op("SC1", SetCost("P3", "capex", "FY26-Q3", 1.20 * M))
    base, sc_state, sc = store.resolve("baseline"), store.resolve("SC1"), store.scenario("SC1")
    return {
        "plan_cost_curve": measures.plan_cost_curve(base),
        "plan_funding_gap": measures.plan_funding_gap(base),
        "plan_site_load": measures.plan_site_load(base),
        # SC1's one violated dependency, plus one whose successor is not in the plan: the verb emits
        # that as `unresolvable: True` with no `shortfall_days`.
        "plan_dependency_violations": measures.plan_dependency_violations(dataclasses.replace(
            sc_state, dependencies=list(sc_state.dependencies)
            + [Dependency("DX", "project", "P1", "project", "NOPE", "FS", 0)])),
        "plan_dependency_neighborhood": measures.plan_dependency_neighborhood(
            base, project_id="P5", direction="upstream"),
        "plan_maturity_grid": measures.plan_maturity_grid(base),
        "plan_capability_path": measures.plan_capability_path(base, capability_id="C4"),
        "plan_process_evolution": measures.plan_process_evolution(base, process_id="BP1"),
        "plan_tech_footprint": measures.plan_tech_footprint(base, tech_id="T1"),
        "plan_schedule": measures.plan_schedule(base, group_by="capability"),
        "plan_coverage_gap": measures.plan_coverage_gap(base),
        "plan_session_changes": measures.plan_session_changes(
            base, ops=list(sc.ops), scenario_name=sc.name),
        "plan_diff": measures.plan_diff(sc_state, baseline_state=base),
        "plan_commit_scenario": measures.plan_commit_scenario(
            scenario_id="SC1", scenario_name=sc.name, rationale="Accepted the Q3 slip.",
            actor="alice@example.com", ops=list(sc.ops), baseline_version=2),
    }


def _records(result) -> list:
    if isinstance(result, list):
        return result
    if isinstance(result.get("rows"), list):
        return result["rows"]
    return [result]


def _one_record(result) -> bool:
    return isinstance(result, dict) and not isinstance(result.get("rows"), list)


_PAIRS = sorted((uri, fn) for fn, uri in measures.OUTPUT_URI.items())


def _row(uri):
    return orows.load_output_rows(SHIPPED)[uri]


def test_every_planning_verb_is_asked_of_the_seed(results):
    assert set(results) == set(measures.OUTPUT_URI)


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_every_measure_key_is_a_number_in_every_record_the_verb_emits(uri, fn, results):
    records = _records(results[fn])
    assert records, f"{fn} emitted no record on the seed; the seal would pass vacuously"
    marker = _UNRESOLVABLE.get(fn)
    for key in _row(uri).measures:
        # Numeric wherever the key is present; absent only on a record the verb marks unresolvable.
        bad = [r for r in records if (key in r and not _numeric(r[key]))
               or (key not in r and not (marker and r.get(marker[0]) == marker[1]))]
        assert not bad, f"{fn} emits records where `{key}` is not a number: {bad[:1]}"


# The field and value the verb itself sets on a record it could not evaluate (`measures.py`,
# `plan_dependency_violations`: `"unresolvable": True`; every evaluated record says `False`).
_UNRESOLVABLE = {"plan_dependency_violations": ("unresolvable", True)}


def test_the_violations_fixture_has_a_resolvable_and_an_unresolvable_record(results):
    records = results["plan_dependency_violations"]
    assert [r for r in records if r["unresolvable"] is False and "shortfall_days" in r]
    unresolvable = [r for r in records if r["unresolvable"] is True]
    assert unresolvable and all("shortfall_days" not in r for r in unresolvable)


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_some_emitted_record_carries_every_declared_measure(uri, fn, results):
    records = _records(results[fn])
    for key in _row(uri).measures:
        assert any(_numeric(r.get(key)) for r in records), f"no {fn} record carries `{key}`"


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_every_grain_name_is_a_field_of_every_record_the_verb_emits(uri, fn, results):
    records = _records(results[fn])
    assert records, fn
    grain = _row(uri).grain
    if not grain:
        assert len(records) == 1 and _one_record(results[fn]), f"{fn} is a list, its row says one record"
        return
    for name in grain:
        bad = [r for r in records if name not in r]
        assert not bad, f"{fn} emits records without the grain field `{name}`: {sorted(bad[0])}"


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_a_listed_output_row_has_no_grain_the_verb_does_not_list(uri, fn, results):
    if _row(uri).grain:
        assert not _one_record(results[fn]), f"{fn} is one flat record, its row declares a grain"


# A unit the verb states is `VALUE_UNIT`; days are not stated by any verb and are named by the key
# (`_days_between` computes `shortfall_days`).
_UNIT_BY_KEY = {"shortfall_days": "days"}


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_every_measure_unit_is_the_unit_the_verb_states(uri, fn, results):
    for key, spec in _row(uri).measures.items():
        stated = measures.VALUE_UNIT.get(fn) or _UNIT_BY_KEY.get(key)
        assert spec.unit == stated, f"{uri} `{key}`: row says {spec.unit!r}, verb says {stated!r}"
    if fn in measures.VALUE_UNIT:
        stated_in_rows = {r.get("value_unit") for r in _records(results[fn]) if "value_unit" in r}
        assert stated_in_rows <= {measures.VALUE_UNIT[fn]}


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_a_dated_row_gets_fiscal_quarter_periods_of_the_fiscal_calendar(uri, fn, results):
    period = _row(uri).period
    if period is None:
        return
    assert period.calendar == "us_federal_fiscal_quarter", "a new calendar needs its own format check"
    records = _records(results[fn])
    assert records, fn
    bad = [r.get("period") for r in records
           if not _FISCAL.fullmatch(str(r.get("period"))) or r["period"] not in FISCAL_PERIODS]
    assert not bad, f"{fn} emits periods that are not fiscal quarters: {bad}"


def test_the_funding_gap_adds_up_over_its_group_and_its_period_with_no_rollup():
    gap = _row(measures.MESH + "FundingGapSet").measures["gap"]
    assert set(gap.additive_over) == {"subject_id", "period"}


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_a_declared_grain_identifies_one_record(uri, fn, results):
    records = _records(results[fn])
    grain = _row(uri).grain
    if not grain:
        assert len(records) == 1
        return
    keys = [tuple(r[g] for g in grain) for r in records]
    assert len(keys) == len(set(keys)), f"{fn}: {len(set(keys))} distinct {list(grain)} in {len(keys)} records"


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_a_row_declares_a_period_exactly_when_its_records_carry_one(uri, fn, results):
    records = _records(results[fn])
    carries = [("period" in r) for r in records]
    if _row(uri).period is None:
        assert not any(carries), f"{fn} emits `period` and its row declares `period: none`"
    else:
        assert all(carries), f"{fn} emits records without `period` and its row declares a period"


# What each measure may be summed over, from what the code computes (not from the shipped row).
_ADDITIVE = {
    ("PeriodCostSeries", "capex"): (["period"], "requirement amounts of one kind; each lands in one period"),
    ("PeriodCostSeries", "expense"): (["period"], "requirement amounts of one kind; each lands in one period"),
    ("PeriodCostSeries", "total"): (["period"], "capex + expense, both additive over period"),
    ("FundingGapSet", "required"): (["subject_id", "period"], "requirement amounts, split evenly across co-funders, so column totals hold"),
    ("FundingGapSet", "committed"): (["subject_id", "period"], "commitment amounts, each owned by one org/initiative and one period"),
    ("FundingGapSet", "secured"): (["subject_id", "period"], "the committed/approved subset of commitment amounts"),
    ("FundingGapSet", "shortfall"): ([], "floored at zero per record; a set's figure is the floor of its summed components, never a sum of floors (architect, 12-06)"),
    ("FundingGapSet", "at_risk"): ([], "floored at zero per record; a set's figure is the floor of its summed components, never a sum of floors (architect, 12-06)"),
    ("FundingGapSet", "gap"): (["subject_id", "period"], "required - committed, linear in additive components (fin's term; no rolls_up)"),
    ("LoadThresholdGrid", "load"): ([], "a concurrent weight judged against each site's own threshold; summing across sites has no threshold, across periods double-counts a long window"),
    ("LoadThresholdGrid", "threshold"): ([], "a per-site governance constant"),
    ("ConstraintViolationSet", "shortfall_days"): ([], "days one dependency is short; chained dependencies overlap, so the days do not add"),
    ("MaturityMatrix", "level"): ([], "a position on a scale"),
    ("MaturityMatrix", "target_level"): ([], "a position on a scale"),
    ("MaturityMatrix", "gap"): ([], "target_level - level, positions on a scale"),
    ("ContributionSequence", "group_weight"): ([], "the code never sums contribution weights"),
}
_ADDITIVE = {k: (list(v[0]), v[1]) for k, v in _ADDITIVE.items()}


def test_every_measure_adds_up_over_exactly_what_the_code_allows():
    declared = {(uri.split("#")[1], key): list(m.additive_over)
                for uri, row in orows.load_output_rows(SHIPPED).items() if uri in _verb_outputs()
                for key, m in (row.measures.items() if isinstance(row.measures, dict) else [])}
    assert declared == {k: v[0] for k, v in _ADDITIVE.items()}
    for uri, row in orows.load_output_rows(SHIPPED).items():
        if uri in _verb_outputs() and isinstance(row.measures, dict):
            for key, m in row.measures.items():
                assert set(m.additive_over) <= set(row.grain), (uri, key)


# The class each dimension refers to, from the verbs' input classes in `main.VERBS`
# (`plan_site_load` is asked of an idp#Site, `plan_maturity_grid` of an idp#Capability). Every
# other planning dimension is `attribute`: neither the code nor the ontology states its class.
def _class_of_dimensions() -> dict[str, str]:
    from agent_fleet.planning_agent import main as planning_main
    by_fn = {v["fn"]: v["input_uri"] for v in planning_main.VERBS}
    return {"site_id": by_fn["plan_site_load"], "capability_id": by_fn["plan_maturity_grid"]}


def test_a_dimension_refers_to_the_class_the_code_states_and_all_others_are_attributes():
    expected = _class_of_dimensions()
    assert expected["site_id"].endswith("#Site") and expected["capability_id"].endswith("#Capability")
    seen = {}
    for uri, row in orows.load_output_rows(SHIPPED).items():
        if uri not in _verb_outputs():
            continue
        for name, dim in row.dimensions.items():
            kind, target = dim.refers_to
            if kind == "class":
                assert expected.get(name) == target, f"{uri} `{name}` refers to {target}"
                seen[name] = target
            else:
                assert kind == "attribute" and name not in expected, f"{uri} `{name}` must refer to {expected.get(name)}"
    assert seen == expected


@pytest.mark.parametrize("group_by", ("org", "initiative"))
def test_shortfall_and_at_risk_are_floored_per_record_and_add_up_over_nothing(results, group_by):
    """The architect, 12-06: a funding shortfall is not summable across groups or periods; it rolls up
    from its summed components and is then clamped. The row declares that roll-up for both, as
    `engine_formula: true` (the grammar has no `max`: the clamp of the summed components, never a sum
    of per-record clamps), and so declares no `additive_over`, which
    loads as (). No runtime path reads an output row's `additive_over` (the boot check compares units),
    so this test and the `_ADDITIVE` table are what hold it."""
    row = _row(measures.MESH + "FundingGapSet")
    assert row.measures["shortfall"].additive_over == () and row.measures["at_risk"].additive_over == ()
    # A surplus group and a deficit group: O1 is over-committed in FY26-Q3 on a fork; others fall short.
    store = PlanStore(build_seed())
    store.fork("SC2", "over-commit O1")
    store.append_op("SC2", SetCommitment("P1", "O1", "FY26-Q3", "capex", 50 * M))
    recs = measures.plan_funding_gap(store.resolve("SC2"), group_by=group_by)
    assert recs and all(r["group_by"] == group_by for r in recs)
    assert any(r["gap"] < 0 for r in recs) and any(r["gap"] > 0 for r in recs), "fixture needs both"
    assert any(r["required"] - r["secured"] < 0 for r in recs) and any(r["required"] - r["secured"] > 0 for r in recs), \
        "fixture needs at_risk floored in both directions"
    for r in recs:
        assert r["shortfall"] == max(0.0, r["required"] - r["committed"])
        assert r["at_risk"] == max(0.0, r["required"] - r["secured"])
    floored_sum = sum(r["shortfall"] for r in recs)
    floor_of_sum = max(0.0, sum(r["required"] for r in recs) - sum(r["committed"] for r in recs))
    assert floored_sum != pytest.approx(floor_of_sum), "the fixture cannot tell the two readings apart"
