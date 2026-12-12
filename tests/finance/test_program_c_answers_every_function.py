"""Program C: every function the engine registers answers a second, differently-shaped dataset (2026-12-02).

`tests/fixtures/fin_program_c/` is notional data in its own shape: its own column names (a `roles` map),
a 13-period calendar whose labels sort badly and whose quarters are unequal, two versions of its figures
(`scenario`), the budget in work-package form (`task_budget`, one value a task) and two columns nothing
reads. The engine is served over it through its own routes, with a reader double returning the CSV.

The roles tests serve one dataset under two sets of names, so each answer is compared with the same
engine's answer. Here every figure is held to an ORACLE: what this file computes from the CSV with `csv`
and `Decimal`, importing nothing from `agent_fleet`. No assertion compares program C's answer with
another engine answer; each is checked against the oracle or a literal this file states.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_program_c_answers_every_function.py
"""
from __future__ import annotations

import csv
import importlib.util
import json
import os
import shutil
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, drill, fiscal_calendar, lookups  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance.test_fin_inputs_resolver import (  # noqa: E402,F401
    MeshUnavailable, NotEntitled, _clean_env, ticketed, token)

REPO = Path(__file__).resolve().parents[2]
C_DIR = REPO / "tests" / "fixtures" / "fin_program_c"
SAMPLE_ROWS = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
URN = "urn:li:dataset:(urn:li:dataPlatform:s3,program_c,PROD)"
ALDER, BIRCH = "NC-ALDER", "NC-BIRCH"
ALICE, BOB, DAN = "alice@example.com", "bob@example.com", "dan@example.com"
MEMBER = {ALDER: ALICE, BIRCH: BOB}  # each project's one member; DAN is a member of neither
SCENARIOS = ("BASELINE", "FORECAST")
CENT = Decimal("0.01")


# -- the data, and the oracle's reading of it ------------------------------------------------------------

def _generator():
    spec = importlib.util.spec_from_file_location("make_program_c", C_DIR / "make_program_c.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def csv_rows() -> list[dict]:
    """The checked-in CSV as the oracle reads it: strings, the four amount columns as `Decimal`."""
    with (C_DIR / "program_c.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for column in ("pv_usd", "ev_usd", "ac_usd", "task_budget"):
            r[column] = Decimal(r[column])
    return rows


def frame_of_csv():
    """The reader double's frame: the same file, typed as the contract declares it."""
    strings = ["project", "project_title", "org_unit", "cost_account", "task_code", "acct_period", "scenario",
               "vendor", "note"]
    return pl.read_csv(C_DIR / "program_c.csv", schema_overrides={
        **{c: pl.Utf8 for c in strings}, **{c: pl.Float64 for c in ("pv_usd", "ev_usd", "ac_usd", "task_budget")}})


class Reader:
    """The mesh client double: one asset, a set of subjects granted on it, every read recorded."""

    def __init__(self, frame):
        self.frame = frame.lazy()
        self.granted = {ALICE, BOB}
        self.asked: list[tuple[str, str]] = []
        self.ticket: dict = {}  # what a test changes on every ticket

    def load(self):
        gate = self

        class Client:
            def __init__(self, **kw):
                self.who = kw["originator_email"]

            def get_dataframe_with_ticket(self, urn):
                gate.asked.append((self.who, urn))
                if urn != URN or self.who not in gate.granted:
                    raise NotEntitled("refused")
                return ticketed(gate.frame, urn, len(gate.asked), **gate.ticket)
        return Client, NotEntitled, MeshUnavailable



class _Who:
    def __init__(self, authz_id):
        self.authz_id, self.verified, self.reason, self.raw = authz_id, True, "verified", {}

    def require_authz_id(self):
        return self.authz_id


class World:
    def __init__(self, client, reader, bearer, tmp_path):
        self.client, self.reader, self._bearer, self.tmp_path = client, reader, bearer, tmp_path

    def call(self, fn, params, who):
        self._bearer(who)
        r = self.client.post(f"/measure/{fn}", headers={"Authorization": f"Bearer {token(who)}"},
                             json={"params": params, "user_email": who})
        return r.status_code, r.json()

    def ask(self, fn, project=ALDER, **params):
        """`fn` over `project`, asked by that project's one member."""
        return self.call(fn, {"program_id": project, **params}, MEMBER[project])

    def listing(self, route, body, who):
        self._bearer(who)
        r = self.client.post(route, json={**body, "user_email": who},
                             headers={"Authorization": f"Bearer {token(who)}"})
        assert r.status_code == 200, r.text
        return r.json()


def _members(program, who):
    return (program, who) in {(ALDER, ALICE), (BIRCH, BOB)} or program == engine.STATE.programs[0].program_id


@pytest.fixture
def cw(tmp_path, monkeypatch):
    """The engine served over program C: its contract, calendar, rows and variance selection, a reader
    double returning the CSV. Program C's own rows (`measure_verbs/`) include its TCPI and VAC state rows,
    the sample's with `version` listed."""
    reader = Reader(frame_of_csv())
    monkeypatch.setattr(engine.asset_inputs, "_load_client", reader.load)
    monkeypatch.setattr(engine, "can_view_program", lambda program, caller_id, **kw: _members(program, caller_id))
    monkeypatch.setenv("FIN_DATASET_URN", URN)
    monkeypatch.setenv("FIN_DATASET_BANNER", "NOTIONAL program C fixture, not a real program.")
    monkeypatch.setenv("FIN_DATASET_CONTRACT", "program_c")
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(C_DIR / "contracts"))
    monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
    # a deployment may declare several calendars: a contract names its own, and none is "the" calendar
    other = tmp_path / "other_calendar"
    other.mkdir()
    (other / "other_13p.yaml").write_text(
        (C_DIR / "fin_calendar" / "program_c_13p.yaml").read_text(encoding="utf-8").replace(
            "program_c_13p", "other_13p").replace("FY27", "FY28"), encoding="utf-8")
    monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", os.pathsep.join([str(C_DIR / "fin_calendar"), str(other)]))
    monkeypatch.setenv("FIN_VARIANCE_SELECTION_OVERLAY_DIRS", str(C_DIR / "fin_variance_selection"))
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(C_DIR / "measure_verbs"))
    fiscal_calendar._cache.clear()
    rows = engine._load_declared()
    monkeypatch.setattr(engine, "DECLARED", rows)
    builtins = (engine.measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in engine.VERBS])
    monkeypatch.setattr(engine, "SOURCES", {r.measure_id: r for r in engine.measure_verbs.load_measure_sources(
        builtins=builtins)})
    for r in rows.values():
        monkeypatch.setitem(engine.VERB_TO_FN, "mesh:" + r.verb, r.measure_id)
    assert asset_inputs.contract_problems(asset_inputs.dataset_contract()) == []

    def bearer(who):
        monkeypatch.setattr(engine, "_current_caller", lambda: _Who(who) if who else None)

    try:
        with TestClient(engine.app) as client:
            yield World(client, reader, bearer, tmp_path)
    finally:
        fiscal_calendar._cache.clear()


# -- the oracle: the CSV, `csv` and `Decimal`, nothing from the engine ------------------------------------

LABELS = [f"FY27-P{i}" for i in range(1, 14)]  # the calendar's periods, in calendar order
WIN10 = LABELS[:10]  # a window ending at FY27-P10
WINDOWS = {"whole": None, "to_P10": WIN10}
COLUMN_OF = {"org_unit": "org_unit", "control_account": "cost_account", "work_package": "task_code"}
PROJECTS = (ALDER, BIRCH)
METHODS = ("CPI", "CPI_SPI", "REMAINING_AT_BUDGET")


def cents(d: Decimal) -> Decimal:
    return d.quantize(CENT)


def of(rows, project, version, periods=None):
    """The rows of one project's one version, through `periods` (None: the whole calendar)."""
    return [r for r in rows if r["project"] == project and r["scenario"] == version
            and (periods is None or r["acct_period"] in periods)]


def total(rows, column):
    return sum((r[column] for r in rows), Decimal(0))


def bac_of(rows, project):
    """The budget at completion, work-package form: one `task_budget` per task, never one per row."""
    per_task = {}
    for r in rows:
        if r["project"] == project:
            assert per_task.setdefault(r["task_code"], r["task_budget"]) == r["task_budget"]
    return sum(per_task.values(), Decimal(0))


def figures(rows, project, version, periods=None):
    """The headline figures through `periods`: PV, EV, AC, BAC and what follows from them."""
    mine = of(rows, project, version, periods)
    pv, ev, ac, bac = (total(mine, "pv_usd"), total(mine, "ev_usd"), total(mine, "ac_usd"),
                       bac_of(rows, project))
    cpi, spi = ev / ac, ev / pv
    eac = {"CPI": bac / cpi, "CPI_SPI": ac + (bac - ev) / (cpi * spi), "REMAINING_AT_BUDGET": ac + (bac - ev)}
    return {"pv": pv, "ev": ev, "ac": ac, "bac": bac, "cv": ev - ac, "sv": ev - pv, "cpi": cpi, "spi": spi,
            "eac": {m: cents(v) for m, v in eac.items()},
            "vac": {m: cents(bac - cents(v)) for m, v in eac.items()}}


def by_period(rows, project, version, periods):
    out = []
    for label in periods:
        mine = of(rows, project, version, [label])
        out.append({"period": label, "pv": total(mine, "pv_usd"), "ev": total(mine, "ev_usd"),
                    "ac": total(mine, "ac_usd")})
    return out


def ranking(rows, project, version, level, kind, periods=None):
    """Every entity of `level` with its signed variance and its row count, largest absolute first (a tie
    would be a defect in the fixture: none exist, and the assert says so)."""
    mine = of(rows, project, version, periods)
    column = COLUMN_OF[level]
    out = {}
    for entity in sorted({r[column] for r in mine}):
        part = [r for r in mine if r[column] == entity]
        out[entity] = (total(part, "ev_usd") - total(part, "ac_usd") if kind == "cost"
                       else total(part, "ev_usd") - total(part, "pv_usd"), len(part))
    order = sorted(out, key=lambda e: (-abs(out[e][0]), e))
    assert len({abs(out[e][0]) for e in order}) == len(order), "control: no two entities tie"
    return [(e, out[e][0], out[e][1]) for e in order]


def flow_edges(rows, project, version):
    """The cost-variance flow of one project: the root, each org unit, each cost account, as the sum of
    earned less actual over the edge's rows. `{target path: (absolute value, sign, row count)}`."""
    mine = of(rows, project, version)
    out = {}
    for key in (lambda r: (project,), lambda r: (project, r["org_unit"]),
                lambda r: (project, r["org_unit"], r["cost_account"])):
        for path in sorted({key(r) for r in mine}):
            part = [r for r in mine if key(r) == path]
            net = total(part, "ev_usd") - total(part, "ac_usd")
            out[path] = (abs(net), "negative" if net < 0 else "positive", len(part))
    return out


def money(x) -> Decimal:
    return Decimal(str(x))


# -- the table: every function the engine registers, what it reads, and the test that holds it -----------

#: `roles`: reads the dataset through the contract's roles; `declared`: a row a deployment declares;
#: `seed`: reads the platform's seed model, not the dataset. `{fn: (tag, the test that holds its figures)}`.
FUNCTIONS = {
    "fin_variance_analysis": ("roles", "test_variance_analysis_answers_the_oracle"),
    "fin_eac_comparison": ("roles", "test_eac_comparison_answers_the_oracle"),
    "fin_eac_calculation": ("roles", "test_eac_calculation_answers_the_oracle"),
    "fin_performance_indices": ("roles", "test_performance_indices_answer_the_oracle"),
    "fin_burn_rate": ("roles", "test_burn_rate_answers_the_oracle"),
    "fin_variance_drivers": ("roles", "test_variance_drivers_rank_as_the_oracle_does"),
    "fin_funding_status": ("seed", "test_funding_status_reads_the_seed_and_not_the_dataset"),
    "fin_calendar_periods": ("roles", "test_the_calendar_lookup_lists_the_13_periods_in_order"),
    "fin_hierarchy_children": ("roles", "test_the_hierarchy_lookup_lists_the_csvs_members_once"),
    "fin_drill_rows": ("roles", "test_a_drill_opens_to_the_rows_the_edge_counts"),
    "resolve_instance": ("roles", "test_the_dimension_search_finds_a_cost_account_only_within_its_project"),
    "enumerate_instances": ("roles", "test_the_dimension_search_lists_only_its_projects_members"),
    "fin_c_flow_cv": ("declared", "test_the_flow_row_equals_the_oracles_edges"),
    "fin_tcpi": ("declared", "test_tcpi_answers_the_oracle"),
    "fin_vac_cpi": ("declared", "test_vac_answers_the_oracle"),
    "fin_c_candidates": ("declared", "test_a_variance_candidates_row_ranks_as_declared_in_each_version"),
}


def test_the_table_is_the_registered_set(cw):
    registered = {c["fn"] for c in engine._registration_calls()} | {"resolve_instance", "enumerate_instances"}
    assert set(FUNCTIONS) == registered
    assert {t for t, _ in FUNCTIONS.values()} == {"roles", "declared", "seed"}
    for fn, (_, test) in FUNCTIONS.items():
        assert callable(globals().get(test)), (fn, test)


# -- the fixture -----------------------------------------------------------------------------------------

def test_the_checked_in_csv_is_what_the_generator_writes():
    assert (C_DIR / "program_c.csv").read_bytes() == _generator().render()


def test_the_fixture_is_its_own_shape(cw):
    contract = asset_inputs.dataset_contract()
    assert asset_inputs.contract_problems(contract) == []
    assert contract.contract_id == "program_c" and contract.versions == tuple(SCENARIOS)
    rows = csv_rows()
    assert {r["project"] for r in rows} == set(PROJECTS) and len(rows) == 2 * 2 * 8 * 13


# -- the built-ins: every figure against the oracle -------------------------------------------------------

def _args(version, window):
    return {**({"version": version} if version else {}), **({"window": window} if window else {})}


GRID = [pytest.param(p, v, wk, id=f"{p}-{v}-{wk}") for p in PROJECTS for v in SCENARIOS for wk in WINDOWS]


def _through(window):
    return window if window else LABELS


@pytest.mark.parametrize("project,version,wk", GRID)
def test_variance_analysis_answers_the_oracle(cw, project, version, wk):
    window = WINDOWS[wk]
    rows = csv_rows()
    f = figures(rows, project, version, window)
    for kind, want in (("cost", f["cv"]), ("schedule", f["sv"])):
        status, body = cw.ask("fin_variance_analysis", project, variance_kind=kind, **_args(version, window))
        assert status == 200, body
        root = body["rows"][0]
        assert (root["level"], root["entity_id"], root["variance_kind"]) == ("program", project, kind)
        assert Decimal(root["variance_exact"]) == cents(want)
        assert Decimal(root["bcws_exact"]) == f["pv"] and Decimal(root["bcwp_exact"]) == f["ev"]
        assert Decimal(root["acwp_exact"]) == f["ac"] and money(root["bac"]) == f["bac"]
        assert root["period_count"] == len(_through(window)) and body["version"] == version


@pytest.mark.parametrize("project", PROJECTS)
def test_variance_analysis_defaults_to_the_baseline(cw, project):
    status, body = cw.ask("fin_variance_analysis", project)
    assert status == 200, body
    assert (body["version"], body["version_source"]) == ("BASELINE", "default")
    f = figures(csv_rows(), project, "BASELINE")
    assert Decimal(body["rows"][0]["variance_exact"]) == cents(f["cv"])
    assert Decimal(body["rows"][0]["bcwp_exact"]) == f["ev"]


@pytest.mark.parametrize("project,version,wk", GRID)
def test_eac_calculation_answers_the_oracle(cw, project, version, wk):
    window = WINDOWS[wk]
    f = figures(csv_rows(), project, version, window)
    for method in METHODS:
        status, body = cw.ask("fin_eac_calculation", project, method=method, **_args(version, window))
        assert status == 200, body
        (row,) = body["rows"]
        assert row["as_of_period"] == _through(window)[-1] and row["reported_periods"] == len(_through(window))
        assert Decimal(row["bac_exact"]) == f["bac"]
        assert (Decimal(row["bcws_exact"]), Decimal(row["bcwp_exact"]), Decimal(row["acwp_exact"])) == (
            f["pv"], f["ev"], f["ac"])
        assert Decimal(row["cpi_exact"]) == f["cpi"] and Decimal(row["spi_exact"]) == f["spi"]
        assert Decimal(row["eac_exact"]) == f["eac"][method], method
        assert Decimal(row["vac_exact"]) == f["vac"][method], method
        assert Decimal(row["etc_exact"]) == cents(f["eac"][method] - f["ac"]), method


@pytest.mark.parametrize("project,version,wk", GRID)
def test_eac_comparison_answers_the_oracle(cw, project, version, wk):
    window = WINDOWS[wk]
    f = figures(csv_rows(), project, version, window)
    status, body = cw.ask("fin_eac_comparison", project, **_args(version, window))
    assert status == 200, body
    assert [r["method_label"] for r in body["rows"]] == list(METHODS)
    for row in body["rows"]:
        assert Decimal(row["eac_exact"]) == f["eac"][row["method_label"]]
        assert Decimal(row["vac_exact"]) == f["vac"][row["method_label"]]
    assert Decimal(body["lowest_exact"]) == min(f["eac"].values())
    assert Decimal(body["highest_exact"]) == max(f["eac"].values())
    assert Decimal(body["spread_exact"]) == max(f["eac"].values()) - min(f["eac"].values())


@pytest.mark.parametrize("project,version,wk", GRID)
def test_performance_indices_answer_the_oracle(cw, project, version, wk):
    window = WINDOWS[wk]
    rows = csv_rows()
    status, body = cw.ask("fin_performance_indices", project, **_args(version, window))
    assert status == 200, body
    periods = by_period(rows, project, version, _through(window))
    assert [r["period"] for r in body["rows"]] == [p["period"] for p in periods]
    pv = ev = ac = Decimal(0)
    for got, want in zip(body["rows"], periods):
        pv, ev, ac = pv + want["pv"], ev + want["ev"], ac + want["ac"]
        assert (Decimal(got["bcws_exact"]), Decimal(got["bcwp_exact"]), Decimal(got["acwp_exact"])) == (
            want["pv"], want["ev"], want["ac"]), got["period"]
        assert (Decimal(got["cum_bcws_exact"]), Decimal(got["cum_bcwp_exact"]),
                Decimal(got["cum_acwp_exact"])) == (pv, ev, ac), got["period"]
        assert Decimal(got["cost_variance_exact"]) == cents(want["ev"] - want["ac"])
        assert Decimal(got["schedule_variance_exact"]) == cents(want["ev"] - want["pv"])
        assert Decimal(got["cpi_exact"]) == want["ev"] / want["ac"], got["period"]
        assert Decimal(got["spi_exact"]) == want["ev"] / want["pv"], got["period"]
        assert Decimal(got["cum_cpi_exact"]) == ev / ac and Decimal(got["cum_spi_exact"]) == ev / pv


@pytest.mark.parametrize("project,version,wk", GRID)
def test_burn_rate_answers_the_oracle(cw, project, version, wk):
    window = WINDOWS[wk]
    rows = csv_rows()
    bac = bac_of(rows, project)
    status, body = cw.ask("fin_burn_rate", project, **_args(version, window))
    assert status == 200, body
    periods = by_period(rows, project, version, _through(window))
    assert [r["period"] for r in body["rows"]] == [p["period"] for p in periods]
    spent = planned = Decimal(0)
    for got, want in zip(body["rows"], periods):
        spent, planned = spent + want["ac"], planned + want["pv"]
        assert Decimal(got["burn_exact"]) == want["ac"] and Decimal(got["planned_exact"]) == want["pv"]
        assert Decimal(got["variance_to_plan_exact"]) == want["pv"] - want["ac"]
        assert (Decimal(got["cum_burn_exact"]), Decimal(got["cum_planned_exact"])) == (spent, planned)
        assert Decimal(got["budget_remaining_exact"]) == bac - spent, got["period"]


def _ranked_and_tail(rows):
    """A ranking's ranked rows, and its remainder row or None. At most one, and it is last."""
    ranked = [r for r in rows if r.get("node_kind") != "other"]
    assert rows[:len(ranked)] == ranked and len(rows) - len(ranked) <= 1
    return ranked, (rows[-1] if len(rows) > len(ranked) else None)


@pytest.mark.parametrize("project,version,wk", GRID)
@pytest.mark.parametrize("level", ["control_account", "work_package"])
@pytest.mark.parametrize("kind", ["cost", "schedule"])
def test_variance_drivers_rank_as_the_oracle_does(cw, project, version, wk, level, kind):
    window = WINDOWS[wk]
    ranked = ranking(csv_rows(), project, version, level, kind, window)
    whole = sum((v for _, v, _ in ranked), Decimal(0))
    status, body = cw.ask("fin_variance_drivers", project, level=level, variance_kind=kind, top_n=5,
                          **_args(version, window))
    assert status == 200, body
    shown, tail = _ranked_and_tail(body["rows"])
    assert [r["entity_id"] for r in shown] == [e for e, _, _ in ranked][:5]
    assert [r["rank"] for r in shown] == list(range(1, len(shown) + 1))
    for got, (entity, value, count) in zip(shown, ranked):
        assert Decimal(got["value"]) == cents(value), entity
        assert money(got["contribution"]) == cents(value) and got["row_count"] == count
        assert got["share_of_total"] == pytest.approx(float(value / whole), abs=1e-9)
        assert money(got["variance_total"]) == cents(whole)
    # What the cut withheld is one remainder row: the entities after the fifth, their sum and their rows.
    rest = [r for r in ranked[5:] if r[1]]
    assert (tail is not None) == bool(rest)
    if tail is not None:
        assert [(m["entity_id"], money(m["contribution"]), m["row_count"]) for m in tail["members"]] == [
            (e, cents(v), n) for e, v, n in rest]
        assert money(tail["contribution"]) == cents(sum((v for _, v, _ in rest), Decimal(0)))
        assert tail["row_count"] == sum(n for _, _, n in rest)


# -- the declared rows and the state rows ----------------------------------------------------------------

@pytest.mark.parametrize("project", PROJECTS)
@pytest.mark.parametrize("version", SCENARIOS)
def test_the_flow_row_equals_the_oracles_edges(cw, project, version):
    status, body = cw.ask("fin_c_flow_cv", project, version=version)
    assert status == 200, body
    got = {tuple(r["target"]): (Decimal(r["value_exact"]), r["sign"], r["row_count"]) for r in body["rows"]}
    rows = csv_rows()
    want = flow_edges(rows, project, version)
    assert got == {p: (cents(v), s, n) for p, (v, s, n) in want.items()}
    assert len(body["rows"]) == len(want) == 1 + 2 + 4
    assert Decimal(body["walk"]["start"]["value_exact"]) == cents(total(of(rows, project, version), "ac_usd"))
    assert Decimal(body["walk"]["end"]["value_exact"]) == cents(total(of(rows, project, version), "ev_usd"))


def cumulative_state_series(rows, project, version, periods):
    """The oracle of the two forecast rows: for each period of `periods` with anything reported, the
    cumulative EV and AC through it, then `(BAC - EV) / (BAC - AC)` (None once `BAC - AC <= 0`) and
    `BAC - BAC * AC / EV` (None when `EV <= 0`), in `Decimal` at its default context, as the modules do."""
    bac, ev, ac, out = bac_of(rows, project), Decimal(0), Decimal(0), []
    for label in periods:
        mine = of(rows, project, version, [label])
        if (total(mine, "pv_usd"), total(mine, "ev_usd"), total(mine, "ac_usd")) == (0, 0, 0):
            continue
        ev, ac = ev + total(mine, "ev_usd"), ac + total(mine, "ac_usd")
        out.append({"period": label, "tcpi": (bac - ev) / (bac - ac) if bac - ac > 0 else None,
                    "vac": bac - bac * ac / ev if ev > 0 else None})
    return out


def _state_row_answers(cw, fn, key, project, version, wk):
    window = WINDOWS[wk]
    want = cumulative_state_series(csv_rows(), project, version, _through(window))
    status, body = cw.ask(fn, project, **_args(version, window))
    assert status == 200, body
    assert body["version"] == version and body["version_source"] == "spoken"
    assert f"version {version}" in body["data_provenance"]
    assert [r["period"] for r in body["rows"]] == [w["period"] for w in want]
    for got, w in zip(body["rows"], want):
        if w[key] is None:
            assert got[key] is None and "undefined" in got, got["period"]
        else:
            assert Decimal(got[f"{key}_exact"]) == w[key], got["period"]
    assert any(w[key] is not None for w in want), "control: the fixture defines the figure somewhere"


@pytest.mark.parametrize("project,version,wk", GRID)
def test_tcpi_answers_the_oracle(cw, project, version, wk):
    _state_row_answers(cw, "fin_tcpi", "tcpi", project, version, wk)


@pytest.mark.parametrize("project,version,wk", GRID)
def test_vac_answers_the_oracle(cw, project, version, wk):
    _state_row_answers(cw, "fin_vac_cpi", "vac", project, version, wk)


def test_the_samples_version_free_state_rows_are_refused_at_boot_over_program_c(cw, tmp_path, monkeypatch):
    """The sample's `fin_tcpi` and `fin_vac_cpi` list no `version`; put in the overlay dir beside the fixture's
    they replace program C's, and over its versioned contract the engine refuses to boot, naming each row."""
    sample = tmp_path / "sample_state_rows"
    sample.mkdir()
    for name in ("fin_tcpi.yaml", "fin_vac.yaml"):
        shutil.copyfile(SAMPLE_ROWS / name, sample / name)
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", os.pathsep.join([str(C_DIR / "measure_verbs"), str(sample)]))
    rows = engine._load_declared()
    assert all("version" not in rows[fn].params for fn in ("fin_tcpi", "fin_vac_cpi"))
    monkeypatch.setattr(engine, "DECLARED", rows)
    with pytest.raises(RuntimeError) as err:
        with TestClient(engine.app):
            pass
    message = str(err.value)
    for fn in ("fin_tcpi", "fin_vac_cpi"):
        assert fn in message
    assert message.count("lists no `version`") == 2 and "['BASELINE', 'FORECAST']" in message
    assert "fin_tcpi.yaml" in message


CANDIDATE_CATEGORIES = (("cv_current", "cv", "current"), ("cv_cumulative", "cv", "cumulative"),
                        ("sv_current", "sv", "current"), ("sv_cumulative", "sv", "cumulative"))
CANDIDATE_PERIOD = "FY27-P12"  # after the versions part (they agree through P9)


def candidates(rows, project, version, period):
    """The selection's candidates (program C's declares all four cost and schedule categories, at the control
    account): every non-zero (cost account, category) amount of ONE version through `period`, largest absolute
    first, ties by path then category order, equal amounts sharing a rank (1, 2, 2, 4).
    `[(identity, amount, rank)]`, the identity as the answer spells it: path and category."""
    mine = of(rows, project, version, LABELS[:LABELS.index(period) + 1])
    found = []
    for path in sorted({(r["org_unit"], r["cost_account"]) for r in mine}):
        part = [r for r in mine if (r["org_unit"], r["cost_account"]) == path]
        for n, (cat, kind, rng) in enumerate(CANDIDATE_CATEGORIES):
            use = part if rng == "cumulative" else [r for r in part if r["acct_period"] == period]
            amount = total(use, "ev_usd") - total(use, "ac_usd" if kind == "cv" else "pv_usd")
            if amount != 0:
                found.append((-abs(amount), path, n, [*path, cat], cents(amount)))
    found.sort(key=lambda f: f[:3])
    out, rank, prev = [], 0, None
    for n, (neg, _, _, identity, amount) in enumerate(found, start=1):
        if neg != prev:
            rank, prev = n, neg
        out.append((identity, amount, rank))
    return out


def _served_candidates(body):
    return [(json.loads(r["identity"]), cents(money(r["amount"])), r["rank"]) for r in body["rows"]]


def test_a_variance_candidates_row_ranks_as_declared_in_each_version(cw):
    """For each declared version, spoken (and the default one unspoken), the ranking the engine serves is what
    the CSV says for THAT version alone; the two versions' rankings differ, so the filter is not vacuous."""
    rows = csv_rows()
    want = {v: candidates(rows, ALDER, v, CANDIDATE_PERIOD) for v in SCENARIOS}
    assert want["BASELINE"] != want["FORECAST"] and len(want["BASELINE"]) > 4, "control: the versions differ"
    for version in SCENARIOS:
        status, body = cw.ask("fin_c_candidates", ALDER, period=CANDIDATE_PERIOD, version=version)
        assert status == 200, body
        assert _served_candidates(body) == want[version], version
        assert body["version"] == version and body["version_source"] == "spoken"
        assert f"Read: version {version}." in body["data_provenance"]
    status, default = cw.ask("fin_c_candidates", ALDER, period=CANDIDATE_PERIOD)
    assert status == 200, default
    assert _served_candidates(default) == want["BASELINE"]
    assert default["version"] == "BASELINE" and default["version_source"] == "default"


def test_a_candidates_address_names_its_version(cw):
    """Two versions give two addresses (the rows are never what tells them apart); a defaulted version and the
    same one spoken are one address. Read with no as-of, so no row carries a drill: a drill names its version,
    and would tell the two apart by itself."""
    cw.reader.ticket = {"as_of": None}
    ids = {}
    for version in SCENARIOS:
        status, body = cw.ask("fin_c_candidates", ALDER, period="FY27-P5", version=version)
        assert status == 200, body
        ids[version] = body
    # control: through P5 the two versions agree, so the rows are identical and only the version differs
    assert ids["BASELINE"]["rows"] == ids["FORECAST"]["rows"] != []
    assert ids["BASELINE"]["drill_unavailable"] == "as_of_unavailable"
    assert ids["BASELINE"]["artifact_id"] != ids["FORECAST"]["artifact_id"]
    status, default = cw.ask("fin_c_candidates", ALDER, period="FY27-P5")
    assert status == 200, default
    assert default["artifact_id"] == ids["BASELINE"]["artifact_id"]


def test_a_candidates_version_outside_the_two_is_refused_before_any_read(cw):
    for bad in ("ACTUAL", "baseline"):
        status, body = cw.ask("fin_c_candidates", ALDER, period=CANDIDATE_PERIOD, version=bad)
        assert status == 422 and "declared versions" in json.dumps(body), (bad, body)
    assert cw.reader.asked == []


def test_the_candidates_version_slot_is_optional_and_defaulted(cw):
    (slot,) = [s for c in engine._registration_calls() if c["fn"] == "fin_c_candidates"
               for s in c["slots"] if s["name"] == "version"]
    assert slot["values"] == list(SCENARIOS) and slot["required"] is False and slot["default"] == "BASELINE"


def _candidates_row(tmp_path, name, edit):
    """program C's candidates row, edited, alone in its own directory."""
    raw = yaml.safe_load((C_DIR / "measure_verbs" / "fin_c_candidates.yaml").read_text(encoding="utf-8"))
    edit(raw)
    dir_ = tmp_path / name
    dir_.mkdir()
    (dir_ / "fin_c_candidates.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return dir_


def _load(dir_):
    builtins = (engine.measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in engine.VERBS])
    return engine.measure_verbs.load_measure_verbs(overlay_dirs=[dir_], builtins=builtins)


def test_a_candidates_row_over_a_versioned_contract_names_its_version_or_is_refused(cw, tmp_path):
    def neither(raw):
        del raw["default_version"]
        del raw["inputs"]["params"]["version"]

    with pytest.raises(engine.measure_verbs.MeasureVerbError) as err:
        _load(_candidates_row(tmp_path, "neither", neither))
    message = str(err.value)
    assert "`version` in inputs.params" in message and "`default_version`" in message
    assert "program_c" in message and "['BASELINE', 'FORECAST']" in message

    def only_listed(raw):
        del raw["default_version"]
        raw["inputs"]["params"]["version"] = {"required": True}

    def only_default(raw):
        del raw["inputs"]["params"]["version"]

    listed = _load(_candidates_row(tmp_path, "listed", only_listed))
    defaulted = _load(_candidates_row(tmp_path, "defaulted", only_default))
    assert [sorted(r.params) for r in listed if r.measure_id == "fin_c_candidates"] == [["period", "program_id", "version"]]
    assert [r.default_version for r in defaulted if r.measure_id == "fin_c_candidates"] == ["BASELINE"]


def _one(rows):
    (row,) = [r for r in rows if r.measure_id == "fin_c_candidates"]
    return row


def test_a_candidates_row_that_requires_the_version_and_defaults_it_is_refused(cw, tmp_path):
    """The two contradict each other: served, the default would win and the row's `required: true` would be
    dropped unsaid. Controls: required alone, the default with `required: false`, and the default alone load."""
    def both(raw):
        assert raw["default_version"] == "BASELINE"
        raw["inputs"]["params"]["version"] = {"required": True}

    with pytest.raises(engine.measure_verbs.MeasureVerbError) as err:
        _load(_candidates_row(tmp_path, "both", both))
    assert "`version: {required: true}`" in str(err.value) and "`default_version: BASELINE`" in str(err.value)

    def required_alone(raw):
        del raw["default_version"]
        raw["inputs"]["params"]["version"] = {"required": True}

    def optional_with_default(raw):
        raw["inputs"]["params"]["version"] = {"required": False}

    def default_alone(raw):
        del raw["inputs"]["params"]["version"]

    for name, edit, required in (("required_alone", required_alone, True),
                                 ("optional_with_default", optional_with_default, False),
                                 ("default_alone", default_alone, False)):
        row = _one(_load(_candidates_row(tmp_path, name, edit)))
        assert engine._declared_param_required(row, "version") is required, name
        assert row.default_version == ("" if required else "BASELINE"), name


def test_a_candidates_row_that_only_defaults_the_version_answers_a_spoken_one(cw, tmp_path, monkeypatch):
    def default_alone(raw):
        del raw["inputs"]["params"]["version"]

    monkeypatch.setitem(engine.DECLARED, "fin_c_candidates",
                        _one(_load(_candidates_row(tmp_path, "default_alone", default_alone))))
    status, body = cw.ask("fin_c_candidates", ALDER, period=CANDIDATE_PERIOD, version="FORECAST")
    assert status == 200, body
    assert body["version"] == "FORECAST" and body["version_source"] == "spoken"
    assert _served_candidates(body) == candidates(csv_rows(), ALDER, "FORECAST", CANDIDATE_PERIOD)


def test_the_candidates_row_cap_counts_one_version(cw, monkeypatch):
    """The version is filtered before the cap: a program whose versions together exceed it, and singly do not,
    is answered in each. Control: one row fewer and the same version is refused as too large."""
    rows = csv_rows()
    per = {v: len(of(rows, ALDER, v)) for v in SCENARIOS}
    cap = max(per.values())
    assert sum(per.values()) > cap, "control: both versions together exceed the cap"
    monkeypatch.setenv(asset_inputs.MAX_ROWS_ENV, str(cap))
    for version in SCENARIOS:
        status, body = cw.ask("fin_c_candidates", ALDER, period=CANDIDATE_PERIOD, version=version)
        assert status == 200, (version, body)
        assert _served_candidates(body) == candidates(rows, ALDER, version, CANDIDATE_PERIOD), version
    monkeypatch.setenv(asset_inputs.MAX_ROWS_ENV, str(per["BASELINE"] - 1))
    status, body = cw.ask("fin_c_candidates", ALDER, period=CANDIDATE_PERIOD, version="BASELINE")
    assert status != 200 and str(per["BASELINE"] - 1) in json.dumps(body), body


def _contract_edited(tmp_path, monkeypatch, name, pairs):
    """Program C's contract with each `(old, new)` replaced once, alone in the contract directory."""
    text = (C_DIR / "contracts" / "program_c.yaml").read_text(encoding="utf-8")
    for old, new in pairs:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    dir_ = tmp_path / name
    dir_.mkdir()
    (dir_ / "program_c.yaml").write_text(text, encoding="utf-8")
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(dir_))


def test_a_candidates_row_over_a_nullable_version_column_is_refused(cw, tmp_path, monkeypatch):
    """A null version falls out of the version filter unseen, so the contract must refuse it."""
    _contract_edited(tmp_path, monkeypatch, "nullable_version", [
        ("{name: scenario, type: string, required: true, nullable: false}",
         "{name: scenario, type: string, required: true, nullable: true}")])
    with pytest.raises(engine.measure_verbs.MeasureVerbError,
                       match="declares its version column 'scenario' without nullable: false"):
        _load(_candidates_row(tmp_path, "row", lambda raw: None))


def test_a_candidates_row_that_names_a_version_over_a_contract_without_one_is_refused(cw, tmp_path, monkeypatch):
    """Each way of naming one is refused alone. Control: the row that names none loads over that contract."""
    _contract_edited(tmp_path, monkeypatch, "no_version", [
        ("grain: [task_code, acct_period, scenario]", "grain: [task_code, acct_period]"),
        ("version_dimension:\n  column: scenario\n  values: [BASELINE, FORECAST]\n", "")])

    def listed(raw):
        del raw["default_version"]

    def defaulted(raw):
        del raw["inputs"]["params"]["version"]

    def neither(raw):
        listed(raw)
        defaulted(raw)

    for name, edit in (("listed", listed), ("defaulted", defaulted)):
        with pytest.raises(engine.measure_verbs.MeasureVerbError, match="declares no version"):
            _load(_candidates_row(tmp_path, name, edit))
    row = _one(_load(_candidates_row(tmp_path, "neither", neither)))
    assert "version" not in row.params and row.default_version == ""


def test_a_candidates_row_may_not_compare_versions(cw, tmp_path):
    def compares(raw):
        del raw["default_version"]
        del raw["inputs"]["params"]["version"]
        raw["inputs"]["params"].update(version_a={"required": True}, version_b={"required": True})

    with pytest.raises(engine.measure_verbs.MeasureVerbError, match="comparing versions is the job of the compare"):
        _load(_candidates_row(tmp_path, "compares", compares))


def test_a_default_version_the_contract_does_not_declare_is_refused_at_boot(cw, tmp_path, monkeypatch):
    def undeclared(raw):
        raw["default_version"] = "ACTUAL"

    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(_candidates_row(tmp_path, "undeclared", undeclared)))
    monkeypatch.setattr(engine, "DECLARED", engine._load_declared())
    with pytest.raises(RuntimeError) as err:
        with TestClient(engine.app):
            pass
    assert "fin_c_candidates" in str(err.value) and "'ACTUAL'" in str(err.value)
    assert "['BASELINE', 'FORECAST']" in str(err.value)


def test_funding_status_reads_the_seed_and_not_the_dataset(cw):
    seed = engine.STATE.programs[0].program_id
    status, body = cw.call("fin_funding_status", {"program_id": seed}, ALICE)
    assert status == 200, body
    assert cw.reader.asked == []


# -- the lookups and the dimension search -----------------------------------------------------------------

def test_the_calendar_lookup_lists_the_13_periods_in_order(cw):
    status, body = cw.ask("fin_calendar_periods", ALDER)
    assert status == 200, body
    assert [p["label"] for p in body["periods"]] == LABELS and body["calendar_id"] == "program_c_13p"
    assert [p["quarter"] for p in body["periods"]] == (
        ["FY27-Q1"] * 4 + ["FY27-Q2"] * 3 + ["FY27-Q3"] * 3 + ["FY27-Q4"] * 3)


def _tree(rows, project):
    tree = {}
    for r in of(rows, project, "BASELINE"):
        tree.setdefault(r["org_unit"], {}).setdefault(r["cost_account"], set()).add(r["task_code"])
    return tree


@pytest.mark.parametrize("project", PROJECTS)
def test_the_hierarchy_lookup_lists_the_csvs_members_once(cw, project):
    tree = _tree(csv_rows(), project)
    status, body = cw.ask("fin_hierarchy_children", project, element=project, depth=3)
    assert status == 200, body
    got = {ou["name"]: {ca["name"]: {t["name"] for t in ca["children"]} for ca in ou["children"]}
           for ou in body["children"]}
    assert got == tree
    names = [ou["name"] for ou in body["children"]]
    assert names == sorted(tree) and len(names) == len(set(names))
    for ou in body["children"]:
        listed = [ca["name"] for ca in ou["children"]]
        assert listed == sorted(tree[ou["name"]]) and len(listed) == len(set(listed))
        for ca in ou["children"]:
            tasks = [t["name"] for t in ca["children"]]
            assert tasks == sorted(tree[ou["name"]][ca["name"]]) and len(tasks) == len(set(tasks))
    assert {r["role"] for r in body["rows"]} == {"wbs", "control_account", "work_package"}  # the contract's roles


DIMENSIONS = {"org_unit": "http://invincible-agent/fin#WBSElement",
              "cost_account": "http://invincible-agent/fin#ControlAccount",
              "task_code": "http://invincible-agent/fin#WorkPackage"}


def _search(cw, route, body, who):
    cw._bearer(who)
    r = cw.client.post(route, json={**body, "user_email": who}, headers={"Authorization": f"Bearer {token(who)}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_the_dimension_search_finds_a_cost_account_only_within_its_project(cw):
    cls = DIMENSIONS["cost_account"]
    for who, mine, theirs in ((ALICE, "ACCT-AL-2", "ACCT-BI-2"), (BOB, "ACCT-BI-2", "ACCT-AL-2")):
        found = _search(cw, "/resolve_instance", {"identifier": mine, "class_uri": cls}, who)["candidates"]
        assert [c["label"] for c in found] == [mine] and found[0]["score"] == 1.0
        assert found[0]["programs"] == [ALDER if who == ALICE else BIRCH]
        assert _search(cw, "/resolve_instance", {"identifier": theirs, "class_uri": cls}, who)["candidates"] == []


@pytest.mark.parametrize("project", PROJECTS)
def test_the_dimension_search_lists_only_its_projects_members(cw, project):
    rows = of(csv_rows(), project, "BASELINE")
    for column, cls in DIMENSIONS.items():
        listed = _search(cw, "/enumerate_instances", {"class_uri": cls, "limit": 10_000}, MEMBER[project])
        mine = [m["label"] for m in listed["members"] if "provenance" in m]  # the asset's, not the seed's
        assert sorted(mine) == sorted({r[column] for r in rows}) and len(mine) == len(set(mine)), column


# -- drills: the rows an edge counts ---------------------------------------------------------------------

def _opens(cw, value, who):
    status, page = cw.call(drill.DRILL_FN, {"drill": value, "offset": 0, "limit": 500}, who)
    assert status == 200, page
    return page


@pytest.mark.parametrize("version", SCENARIOS)
def test_a_drill_opens_to_the_rows_the_edge_counts(cw, version):
    rows = csv_rows()
    status, body = cw.ask("fin_variance_drivers", ALDER, level="work_package", top_n=3, version=version,
                          window=WIN10)
    assert status == 200, body
    shown, tail = _ranked_and_tail(body["rows"])
    assert len(shown) == 3 and len(tail["members"]) > 1, "control: the cut withheld more than one package"
    for row in [*shown, *tail["members"]]:
        page = _opens(cw, row["drill"], ALICE)
        mine = [r for r in of(rows, ALDER, version, WIN10) if r["task_code"] == row["entity_id"]]
        assert page["total_count"] == row["row_count"] == len(mine) == len(page["rows"]) == 10
    # The remainder opens to its members' rows, under the contract's own column names and in one version.
    page = _opens(cw, tail["drill"], ALICE)
    assert page["total_count"] == tail["row_count"] == len(page["rows"]) == 10 * len(tail["members"])
    status, flow = cw.ask("fin_c_flow_cv", ALDER, version=version)
    assert status == 200, flow
    want = flow_edges(rows, ALDER, version)
    for edge in flow["rows"]:
        page = _opens(cw, edge["drill"], ALICE)
        assert page["total_count"] == edge["row_count"] == want[tuple(edge["target"])][2]


@pytest.mark.parametrize("version", SCENARIOS)
def test_a_candidate_opens_to_its_own_versions_rows(cw, version):
    """The answer reads one version and the drill reads the same one: the rows are that version's, and their
    amounts sum to the candidate's. Both versions hold a row for every (cost account, period), so a drill
    that dropped the filter would open twice as many."""
    rows = csv_rows()
    status, body = cw.ask("fin_c_candidates", ALDER, period=CANDIDATE_PERIOD, version=version)
    assert status == 200, body
    through = LABELS[:LABELS.index(CANDIDATE_PERIOD) + 1]
    assert body["rows"]
    for row in body["rows"]:
        org, account, category = json.loads(row["identity"])
        (kind, rng), = [(k, r) for c, k, r in CANDIDATE_CATEGORIES if c == category]
        mine = [r for r in of(rows, ALDER, version, through if rng == "cumulative" else [CANDIDATE_PERIOD])
                if (r["org_unit"], r["cost_account"]) == (org, account)]
        page = _opens(cw, row["drill"], ALICE)
        assert page["total_count"] == row["row_count"] == len(mine) == len(page["rows"]) > 0
        assert {r["scenario"] for r in page["rows"]} == {version}
        assert f"Read: version {version}." in page["data_provenance"]
        less = "ac_usd" if kind == "cv" else "pv_usd"
        assert cents(sum((money(r["ev_usd"]) - money(r[less]) for r in page["rows"]), Decimal(0))) == cents(
            money(row["amount"]))


def test_a_candidates_drill_that_names_no_version_or_another_one_is_stale(cw):
    """A value is a claim about a read of ONE declared version: without one, or with one the contract does not
    declare, it is refused before any read. Control: the value as served opens."""
    status, body = cw.ask("fin_c_candidates", ALDER, period=CANDIDATE_PERIOD, version="FORECAST")
    assert status == 200, body
    value = body["rows"][0]["drill"]
    _opens(cw, value, ALICE)
    doc = drill.decode(value)
    assert doc["params"]["version"] == "FORECAST"
    cw.reader.asked.clear()
    for params in ({k: v for k, v in doc["params"].items() if k != "version"}, {**doc["params"], "version": "ACTUAL"}):
        forged = drill.encode(**{**doc, "params": params})
        status, got = cw.call(drill.DRILL_FN, {"drill": forged, "offset": 0, "limit": 5}, ALICE)
        assert status == 409, (params, got)
    assert cw.reader.asked == []


# -- the registration and the refusals -------------------------------------------------------------------

READERS = ["fin_eac_comparison", "fin_eac_calculation", "fin_performance_indices", "fin_burn_rate",
           "fin_variance_drivers", "fin_c_flow_cv"]


def test_the_window_slot_holds_the_calendar_in_order_and_the_version_slot_is_required(cw):
    calls = engine._registration_calls()
    windows = [(c["fn"], s) for c in calls for s in c["slots"] if s["name"] == "window"]
    assert {fn for fn, _ in windows} >= {"fin_variance_analysis", *READERS[:5], "fin_funding_status"}
    for fn, slot in windows:
        assert slot["values"][:len(LABELS)] == LABELS, fn
    versions = {c["fn"]: s for c in calls for s in c["slots"] if s["name"] == "version"}
    assert set(versions) == {"fin_variance_analysis", *READERS, "fin_tcpi", "fin_vac_cpi", "fin_c_candidates"}
    for fn, slot in versions.items():
        assert slot["values"] == list(SCENARIOS), fn
        if fn in ("fin_variance_analysis", "fin_c_candidates"):
            assert slot["required"] is False and slot["default"] == "BASELINE"
        else:
            assert slot["required"] is True and "default" not in slot, fn


@pytest.mark.parametrize("fn", ["fin_variance_analysis", *READERS[:5]])
def test_a_version_outside_the_two_is_refused(cw, fn):
    for bad in ("ACTUAL", "baseline"):
        status, body = cw.ask(fn, ALDER, version=bad, **({"method": "CPI"} if fn == "fin_eac_calculation" else {}))
        assert status == 422, (fn, bad, body)
        assert "declared versions" in json.dumps(body)


@pytest.mark.parametrize("fn", ["fin_variance_analysis", *READERS[:5]])
def test_a_period_outside_the_calendar_is_refused(cw, fn):
    status, body = cw.ask(fn, ALDER, version="BASELINE", window=["FY27-P14"],
                          **({"method": "CPI"} if fn == "fin_eac_calculation" else {}))
    assert status == 422, (fn, body)
    assert "FY27-P14" in json.dumps(body)


@pytest.mark.parametrize("fn", ["fin_variance_analysis", *READERS[:5], "fin_c_flow_cv"])
def test_a_non_member_project_is_refused_before_any_read(cw, fn):
    params = {"program_id": BIRCH, "version": "BASELINE", **({"method": "CPI"} if fn == "fin_eac_calculation" else {})}
    for who in (ALICE, DAN):  # a member of the other project, and a member of neither
        status, body = cw.call(fn, params, who)
        assert status == 403 and body["detail"]["error"] == "program_not_visible", (fn, who, body)
    assert cw.reader.asked == []
