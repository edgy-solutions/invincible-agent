"""A series point and a walk's two totals open to the rows they were computed from, through the REAL routes.

`walk.start` and `walk.end` carry `row_count` and, when the receipt has an as-of, an opaque `drill`; a point of
a series that declares `evidence` (`period`, `through` or `program`) does too, in `row.evidence[<series key>]`.
`fin_drill_rows` pages the rows the value names and `POST /drill_rows/download` serves them as CSV. The
population in every seal is the answer's own, read from the answer; the oracle is a polars filter of the frame
the gate served and a Decimal sum, never the engine's.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_a_series_point_and_a_walk_total_open_to_their_rows.py
"""
from __future__ import annotations

import contextlib
import copy
import csv
import dataclasses
import io
import json
import logging
from collections import Counter
from decimal import Decimal
from types import SimpleNamespace

import pytest
import yaml

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, drill, measure_verbs, seed  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance.test_a_dataset_series_row_draws_from_the_asset import (  # noqa: E402
    CUM, EAC, EAC_REPORTED, ROWS as SAMPLE_ROWS, STATUS, load as load_one, mutated, raw_of,
)
from tests.finance.test_a_flow_row_draws_to_its_declared_depth import b_frame  # noqa: E402
from tests.finance.test_a_flow_total_reads_one_period_or_through_it import (  # noqa: E402
    B_DIR, PROG_B, SAMPLE_CAL, URN_B, _yaml, contracts_raw, declare,
)
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import ONE, world  # noqa: E402,F401
from tests.finance.test_a_ranked_driver_opens_to_its_rows import FN as FN_RANKED  # noqa: E402
from tests.finance.test_a_ranked_driver_opens_to_its_rows import answer as ranked_answer  # noqa: E402
from tests.finance.test_a_ranked_driver_opens_to_its_rows import ask, grid  # noqa: E402
from tests.finance.test_a_ranked_driver_opens_to_its_rows import served as ranked_world  # noqa: E402,F401
from tests.finance.test_an_amount_opens_to_the_rows_it_was_computed_from import (  # noqa: E402
    AS_OF, LATER, STRANGER, MovingGate,
)
from tests.finance.test_fin_inputs_resolver import _clean_env, frame_of, token  # noqa: E402,F401
from tests.finance.test_the_version_is_a_declared_dimension import (  # noqa: E402
    B_COMPARE, CTR, EV_COMPARE, GOV, PMB, URN_EV, _b_raw, _ev_versioned_raw, ev_frames,
)
from tests.finance.test_the_version_is_a_declared_dimension import URN_B as URN_V  # noqa: E402
from tests.finance.test_the_version_is_a_declared_dimension import b_frame as v_frame  # noqa: E402
from tests.finance.test_the_walk_has_a_start_and_an_end import b_cv_frame  # noqa: E402
from tests.finance.test_variance_decomposition_eac_row import frame as eac_frame  # noqa: E402
from tests.finance.test_variance_decomposition_over_the_ev_fixture import (  # noqa: E402
    ALLOWED, DENIED, PROGRAM, ROW_URN,
)

FN_CV, FN_COST, FN_EACV = "fin_b_flow_cv", "fin_flow_cost_variance", "fin_flow_eac_variance"
FN_CMP, FN_CMP_V, FN_EV_CMP = "fin_flow_b_compare", "fin_flow_b_compare_by_period", "fin_flow_ev_compare"
FN_BS, FN_BMIX, FN_BNONE = "fin_b_series", "fin_b_series_mixed", "fin_b_series_plain"
B_CALENDAR = [f"P{i}" for i in range(1, 13)]
SIGN = {"positive": 1, "negative": -1, "zero": 0}
MONEY_OF = {"pv": "bcws", "ev": "bcwp", "ac": "acwp", "eac": "eac_reported", "bac": "program_bac"}


# -- the worlds -----------------------------------------------------------------------------------------

@contextlib.contextmanager
def served_world(monkeypatch, tmp_path, rows, contracts, frames):
    """The engine over `rows` and `contracts`, its asset served by a gate whose as-of the test moves."""
    declared = declare(monkeypatch, tmp_path, rows, contracts)
    gate = MovingGate(frames)
    monkeypatch.setattr(engine, "DECLARED", declared)
    for fn, row in declared.items():
        monkeypatch.setitem(engine.VERB_TO_FN, "mesh:" + row.verb, fn)
    monkeypatch.setattr(engine.asset_inputs, "_load_client", gate.load)
    monkeypatch.setattr(engine, "can_view_program",
                        lambda program, caller_id, **kw: program in {PROG_B, PROGRAM} and caller_id in {ALLOWED, DENIED})
    monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"PROGRAM_FINANCE"}))
    monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
    with TestClient(engine.app) as client:
        yield SimpleNamespace(gate=gate, declared=declared, client=client, frames=frames)


def _post(w, who, fn, params):
    r = w.client.post(f"/measure/{fn}", json={"params": params, "user_email": who},
                      headers={"Authorization": f"Bearer {token(who)}"})
    return r.status_code, r.json()


def answer(w, fn, program, who=ALLOWED, **params):
    status, env = _post(w, who, fn, {"program_id": program, **params})
    assert status == 200, env
    return env


def page(w, value, offset=0, limit=7, who=ALLOWED):
    return _post(w, who, drill.DRILL_FN, {"drill": value, "offset": offset, "limit": limit})


def download(w, value, who=ALLOWED):
    return w.client.post("/drill_rows/download", json={"params": {"drill": value}, "user_email": who},
                         headers={"Authorization": f"Bearer {token(who)}"})


def walk(w, value, limit=500):
    """Every row under `value`, page after page, and the total every page said."""
    rows, offset, total = [], 0, None
    while total is None or offset < total:
        status, got = page(w, value, offset, limit)
        assert status == 200, got
        total = got["total_count"] if total is None else total
        assert got["total_count"] == total, "the total moved between pages"
        rows.extend(got["rows"])
        offset += limit
    return rows, total


def exact(rows, column):
    return sum((_money(r, column) for r in rows), Decimal(0))


def _money(row, column):
    """A row's exact money; a column the contract does not mark money carries its own (integer) value."""
    return Decimal(row[f"{column}_exact"]) if f"{column}_exact" in row else Decimal(str(row[column]))


def idents(rows, columns):
    """The multiset of `rows` (dicts) by `columns`: what makes a row this row."""
    return Counter(tuple(r[c] for c in columns) for r in rows)


def string_columns(frame, rows):
    return [c for c, t in frame.schema.items() if t == pl.String and rows and c in rows[0]]


FY = tuple(f"FY26-{i:02d}" for i in range(1, 7))


def frame_012():
    """The sample's six-period frame with `eac_reported` and `status_period` (the sample test's, over its own labels)."""
    eac = pl.DataFrame([{"work_package": wp, "period": FY[i], "eac_reported": v}
                        for wp, vs in EAC_REPORTED.items() for i, v in enumerate(vs)])
    return (frame_of().join(eac, on=["work_package", "period"], how="left", validate="1:1")
            .with_columns(pl.lit(STATUS).alias("status_period")))


def _with_variance(frame):
    i = pl.int_range(pl.len())
    return frame.with_columns((pl.col("bcws") + 0.25 * (i % 3 + 1)).alias("bcwp"),
                              (pl.col("bcws") + 0.5 + 0.25 * (i % 5)).alias("acwp"))


def _series_row(fn, **evidence):
    """Program B's copy of the sample's running-sum row: its series, each with the evidence given
    (`{key: word}`; a key not given declares none)."""
    raw = _yaml(SAMPLE_ROWS / "fin_ev_cumulative.yaml")
    raw["measure_id"], raw["verb"], raw["name"] = fn, "x" + fn.replace("_", ""), fn
    for k in ("synonyms", "anti_synonyms", "menu"):
        raw.pop(k, None)
    ds = raw["inputs"]["dataset"]
    ds.update(urn=URN_B, contract="program_b", banner="SYNTHETIC test fixture.")
    ds.pop("status")
    ds["per_program"] = {"bac": "program_bac"}
    for s in raw["render"]["series"]:
        s.pop("evidence", None)
        if s["key"] in evidence:
            s["evidence"] = evidence[s["key"]]
    return raw


def _series_rows():
    return {CUM: _yaml(SAMPLE_ROWS / f"{CUM}.yaml"), EAC: _yaml(SAMPLE_ROWS / f"{EAC}.yaml"),
            FN_BS: _series_row(FN_BS, pv="through", ev="through", ac="through", bac="program"),
            FN_BMIX: _series_row(FN_BMIX, ev="through", bac="program"),
            FN_BNONE: _series_row(FN_BNONE)}


def _versions_raw():
    raw = _b_raw()
    (amount,) = [c for c in raw["columns"] if c["name"] == "amount"]
    amount["additive_over"] = ["control_account", "period"]          # the guard needs it (as the period test's world)
    return raw


def _by_period():
    row = copy.deepcopy(B_COMPARE)
    row["measure_id"], row["verb"], row["name"] = FN_CMP_V, "xfinflowbcomparebyperiod", FN_CMP_V
    row["inputs"]["params"] = {p: {"required": True} for p in
                               ["program_id", "version_a", "version_b", "period", "basis"]}
    return row


@pytest.fixture
def aw(monkeypatch, tmp_path):
    """Series rows over the EV fixture (calendar FY26-01...) and over Program B (4-4-5: P10 sorts before P2),
    and Program B's compare rows over its three versions: one world, so a test may use all of it."""
    rows = {**_series_rows(), FN_CMP: B_COMPARE, FN_CMP_V: _by_period()}
    with served_world(monkeypatch, tmp_path, rows, {**contracts_raw(), "program_b_versions": _versions_raw()},
               {ROW_URN: frame_012(), URN_B: _with_variance(b_frame()), URN_V: v_frame()}) as w:
        yield w


@pytest.fixture
def vw(aw):
    return aw


@pytest.fixture
def sw(aw):
    return aw


@pytest.fixture
def ew(monkeypatch, tmp_path):
    """The EV fixture over two versions, with its compare row."""
    with served_world(monkeypatch, tmp_path, {FN_EV_CMP: EV_COMPARE}, {**contracts_raw(), "ev_fixture": _ev_versioned_raw()},
               {URN_EV: ev_frames()}) as w:
        yield w


SERIES_WORLDS = [(CUM, PROGRAM, ROW_URN), (EAC, PROGRAM, ROW_URN), (FN_BS, PROG_B, URN_B)]


def points(env):
    """EVERY (period, key, evidence) of the answer, as (period, key, row_count, drill)."""
    return [(r["period"], k, e["row_count"], e.get("drill")) for r in env["rows"] for k, e in r.get("evidence", {}).items()]


def calendar_of(fn):
    return B_CALENDAR if fn.startswith("fin_b_") else list(FY)


def words_of(w, fn):
    return {s["key"]: s["evidence"] for s in w.declared[fn].series if "evidence" in s}


def oracle_rows(frame, w, fn, program, period, key):
    """The rows a point is computed from, by the row's declaration, filtered out of the served frame."""
    row = w.declared[fn]
    mine = frame.filter(pl.col(row.scope_column) == program)
    word = words_of(w, fn)[key]
    labels = calendar_of(fn)
    if word == "program":
        return mine
    if word == "period":
        return mine.filter(pl.col(row.period_column) == period)
    return mine.filter(pl.col(row.period_column).is_in(labels[:labels.index(period) + 1]))


# -- 1. every walk end, every basis, opens to exactly its rows -------------------------------------------------

def check_ends(w, fn, program, urn, *, versions=None, window=None, **params):
    """Read each end of the answer's walk and set it against the frame the gate served."""
    env = answer(w, fn, program, **({"version_a": versions[0], "version_b": versions[1]} if versions else {}), **params)
    row = w.declared[fn]
    frame = w.frames[urn].filter(pl.col(row.contract.scope) == program)
    if window is not None:
        frame = frame.filter(pl.col(row.period_column if hasattr(row, "period_column") and row.period_column else "period").is_in(window))
    assert set(env["walk"]) == {"start", "end"}
    got, total_rows = {}, {}
    for name, end in env["walk"].items():
        value = end["drill"]
        assert isinstance(value, str) and value.startswith("fd1."), name
        rows, total = walk(w, value)
        got[name] = rows
        assert total == end["row_count"] == len(rows), (fn, name, total, end["row_count"], len(rows))
        if versions is None:
            oracle = frame
        else:
            oracle = frame.filter(pl.col(row.contract.version_column) == versions[1 if name == "start" else 0])
        cols = string_columns(frame, rows)
        assert idents(rows, cols) == idents(oracle.to_dicts(), cols), (fn, name)
        assert len(rows) == oracle.height
        if row.per_path != "once":
            value_col = (row.value_columns[1] if name == "start" else row.value_columns[0]) if row.value_op == "minus" \
                else row.value_columns[0]
            assert exact(rows, value_col) == Decimal(end["walk_exact"] if "walk_exact" in end else end["value_exact"]), (fn, name)
    # the control: the two ends' rows, and the level-1 edges' rows
    edge_rows = []
    for e in env["rows"]:
        if e["level"] == 1:
            part, _ = walk(w, e["drill"])
            edge_rows.extend(part)
    cols = string_columns(frame, got["end"])
    union = idents(got["start"] + got["end"], cols)
    if versions is None:
        assert idents(got["start"], cols) == idents(got["end"], cols) == idents(edge_rows, cols)
        assert env["walk"]["start"]["drill"] == env["walk"]["end"]["drill"], "a minus row's two ends are the one root"
    else:
        assert not set(idents(got["start"], cols)) & set(idents(got["end"], cols)), "the two ends share a row"
        ver = cols.index(w.declared[fn].contract.version_column)
        held = idents([r for r in edge_rows if r[w.declared[fn].contract.version_column] in versions], cols)
        assert union == held, "the ends together are not the root's rows of those two versions"
        assert {k[ver] for k in idents(got["start"], cols)} == {versions[1]}
        assert {k[ver] for k in idents(got["end"], cols)} == {versions[0]}
    return env


@pytest.fixture(params=["b_cv", "sample_cost", "sample_eac"])
def mw(request, monkeypatch, tmp_path):
    """A minus row of each kind: Program B's, the sample's, and the sample's `per_path: once` one."""
    if request.param == "b_cv":
        rows, frames, prog, urn = {FN_CV: _yaml(B_DIR / "measure_verbs" / "fin_b_flow_cv.yaml")}, \
            {URN_B: b_cv_frame()}, PROG_B, URN_B
        fn = FN_CV
    elif request.param == "sample_cost":
        rows, frames, prog, urn = {FN_COST: _yaml(SAMPLE_ROWS / "fin_flow_cost_variance.yaml")}, \
            {ROW_URN: frame_of()}, PROGRAM, ROW_URN
        fn = FN_COST
    else:
        rows, frames, prog, urn = {FN_EACV: _yaml(SAMPLE_ROWS / "fin_flow_eac_variance.yaml")}, \
            {ROW_URN: eac_frame()}, PROGRAM, ROW_URN
        fn = FN_EACV
    with served_world(monkeypatch, tmp_path, rows, contracts_raw(), frames) as w:
        w.fn, w.program, w.urn = fn, prog, urn
        yield w


def test_1_both_ends_of_a_minus_row_open_to_the_roots_rows(mw):
    env = check_ends(mw, mw.fn, mw.program, mw.urn)
    assert mw.declared[mw.fn].value_op == "minus"
    assert env["walk"]["start"]["row_count"] == env["walk"]["end"]["row_count"] > 1
    assert env["walk"]["start"]["label"] != env["walk"]["end"]["label"]


COMPARES = [(FN_CMP, PROG_B, URN_V, (GOV, PMB), {}, None),
            (FN_CMP, PROG_B, URN_V, (CTR, PMB), {}, None),
            (FN_CMP, PROG_B, URN_V, (PMB, GOV), {}, None),
            (FN_CMP_V, PROG_B, URN_V, (GOV, PMB), {"period": "P2", "basis": "period"}, ["P2"]),
            (FN_CMP_V, PROG_B, URN_V, (GOV, PMB), {"period": "P2", "basis": "cumulative"}, ["P1", "P2"]),
            (FN_CMP_V, PROG_B, URN_V, (CTR, GOV), {"period": "P1", "basis": "period"}, ["P1"]),
            (FN_EV_CMP, PROGRAM, URN_EV, (GOV, PMB), {}, None)]


@pytest.mark.parametrize("fn, program, urn, versions, params, window", COMPARES,
                         ids=[f"{c[0]}-{c[3][0]}-{c[3][1]}-{c[4].get('basis', 'all')}" for c in COMPARES])
def test_1_each_end_of_a_compare_row_opens_to_its_versions_rows(request, fn, program, urn, versions, params, window):
    vw = request.getfixturevalue("ew" if fn == FN_EV_CMP else "aw")
    env = check_ends(vw, fn, program, urn, versions=versions, window=window, **params)
    start, end = env["walk"]["start"], env["walk"]["end"]
    assert start["label"] == versions[1] and end["label"] == versions[0]
    assert start["row_count"] > 0 and end["row_count"] > 0
    assert drill.decode(start["drill"])["params"]["walk_end"] == "start"
    assert drill.decode(end["drill"])["params"]["walk_end"] == "end"


# -- 2. every series point that declares evidence opens to exactly its rows ------------------------------------

@pytest.mark.parametrize("fn, program, urn", SERIES_WORLDS)
def test_2_every_point_opens_to_the_rows_the_declaration_names_and_reproduces_the_point(sw, fn, program, urn):
    env = answer(sw, fn, program)
    frame = sw.frames[urn]
    population = points(env)
    assert population and {k for _, k, *_ in population} == set(words_of(sw, fn)), "every declared series is in the answer"
    assert {r["period"] for r in env["rows"]} == set(calendar_of(fn)) or fn == EAC
    seen_words = set()
    for period, key, count, value in population:
        assert isinstance(value, str) and value.startswith("fd1."), (period, key)
        rows, total = walk(sw, value)
        oracle = oracle_rows(frame, sw, fn, program, period, key)
        assert total == count == len(rows) == oracle.height, (period, key, total, count, len(rows), oracle.height)
        assert idents(rows, ["work_package", "period"]) == idents(oracle.to_dicts(), ["work_package", "period"]), (period, key)
        row_ = next(r for r in env["rows"] if r["period"] == period)
        point = row_.get(f"{key}_exact", str(row_[key]))
        column = MONEY_OF[key]
        if words_of(sw, fn)[key] == "program":
            assert {_money(r, column) for r in rows} == {Decimal(point)}, (period, key)
        else:
            assert exact(rows, column) == Decimal(point), (period, key)
        seen_words.add(words_of(sw, fn)[key])
    assert seen_words == set(words_of(sw, fn).values())


def test_2_the_calendars_order_and_the_labels_order_differ_and_through_follows_the_calendar(sw):
    assert sorted(B_CALENDAR) != B_CALENDAR and sorted(B_CALENDAR).index("P10") < sorted(B_CALENDAR).index("P2")
    env = answer(sw, FN_BS, PROG_B)
    by_period = {r["period"]: r for r in env["rows"]}
    assert set(by_period) == set(B_CALENDAR)
    p2 = by_period["P2"]["evidence"]["pv"]
    p10 = by_period["P10"]["evidence"]["pv"]
    rows2, _ = walk(sw, p2["drill"])
    rows10, _ = walk(sw, p10["drill"])
    assert {r["period"] for r in rows2} == {"P1", "P2"}
    assert {r["period"] for r in rows10} == set(B_CALENDAR[:10]) and len(rows10) > len(rows2)
    assert "P10" not in {r["period"] for r in rows2} and "P3" in {r["period"] for r in rows10}


# -- 3. the declaration is true, by perturbation ------------------------------------------------------------------

def _bump(frame, index, columns, by=1000.0):
    i = pl.int_range(pl.len())
    return frame.with_columns([pl.when(i == index).then(pl.col(c) + pl.lit(by).cast(frame.schema[c])).otherwise(pl.col(c)).alias(c)
                              for c in columns])


def _exact_of(env):
    return {(r["period"], k): r.get(f"{k}_exact", str(r[k])) for r in env["rows"] for k in MONEY_OF if k in r}


@pytest.mark.parametrize("fn, program, urn", SERIES_WORLDS)
def test_3_a_change_inside_the_drilled_set_moves_the_point_and_a_change_outside_does_not(sw, fn, program, urn):
    words = words_of(sw, fn)
    base_frame = sw.frames[urn]
    columns = [c for c in {"pv": "bcws", "ev": "bcwp", "ac": "acwp", "eac": "eac_reported"}.items() if c[0] in words]
    env = answer(sw, fn, program)
    before = _exact_of(env)
    drilled = {}
    for period, key, _count, value in points(env):
        rows, _ = walk(sw, value)
        drilled[(period, key)] = {(r["work_package"], r["period"]) for r in rows}
    labels = [r["period"] for r in env["rows"]]
    inside = outside = 0
    for q in labels:
        mine = base_frame.with_row_index("n").filter((pl.col("program_id") == program) & (pl.col("period") == q))
        victim = mine.row(0, named=True)
        for key, column in columns:
            sw.gate.frames[urn] = _bump(base_frame, victim["n"] if False else base_frame.with_row_index("n").filter(
                (pl.col("work_package") == victim["work_package"]) & (pl.col("period") == q))["n"][0], [column])
            moved = _exact_of(answer(sw, fn, program))
            for (period, k), now in moved.items():
                if (period, k) not in before or k not in words:
                    continue
                changed = now != before[(period, k)]
                if words[k] == "program":
                    assert not changed, (q, key, period, k)
                    continue
                belongs = (victim["work_package"], q) in drilled[(period, k)]
                if k == key:
                    assert changed == belongs, (q, key, period, k, belongs)
                    inside += belongs
                    outside += not belongs
                else:
                    assert not changed, "a column no one read moved the point"
        sw.gate.frames[urn] = base_frame
    assert inside and outside, "the control: some change landed inside and some outside"


@pytest.mark.parametrize("fn, program, urn", [(CUM, PROGRAM, ROW_URN), (FN_BS, PROG_B, URN_B)])
def test_3_a_program_constant_moves_only_when_every_row_of_it_does(sw, fn, program, urn):
    base = sw.frames[urn]
    before = _exact_of(answer(sw, fn, program))
    sw.gate.frames[urn] = base.with_columns((pl.col("program_bac") + 1000.0).alias("program_bac"))
    after = _exact_of(answer(sw, fn, program))
    sw.gate.frames[urn] = base
    assert all(after[(p, "bac")] != before[(p, "bac")] for p, k in before if k == "bac")
    assert all(after[x] == before[x] for x in before if x[1] != "bac")


# -- 4. the three absences, each with its control -------------------------------------------------------------------

def test_4_a_series_with_no_evidence_has_no_count_no_drill_and_the_answer_is_what_it_was(sw):
    control = answer(sw, FN_BS, PROG_B)
    mixed = answer(sw, FN_BMIX, PROG_B)
    plain = answer(sw, FN_BNONE, PROG_B)
    assert "limits" in control and all("evidence" in r for r in control["rows"])            # the control
    assert set(mixed["rows"][0]["evidence"]) == {"ev", "bac"}, "only the series that declare it"
    assert not any(k in plain for k in ("limits", "drill_unavailable"))
    assert all("evidence" not in r for r in plain["rows"])
    assert all("evidence" not in s for s in plain["render"]["series"])
    assert not any("evidence" in r for r in plain["rows"])
    assert plain["rows"] == [{k: v for k, v in r.items() if k != "evidence"} for r in control["rows"]],         "the same points, the same exact money, whether or not the evidence is declared"


def test_4_a_series_with_no_evidence_serves_the_same_rows_whatever_the_gates_as_of(sw):
    a = answer(sw, FN_BNONE, PROG_B)
    sw.gate.as_of = None
    b = answer(sw, FN_BNONE, PROG_B)
    assert a["rows"] == b["rows"] and not any(k in b for k in ("limits", "drill_unavailable")),         "an answer that declares no evidence says nothing about the as-of"


def test_4_a_state_row_and_a_flow_row_refuse_evidence_naming_the_file(tmp_path):
    tcpi = raw_of("fin_tcpi")
    tcpi["render"]["series"][0]["evidence"] = "period"
    with pytest.raises(measure_verbs.MeasureVerbError, match=r"row\.yaml.*only a dataset series row's points open"):
        load_one(tcpi, tmp_path)
    flow = raw_of("fin_flow_cost_variance")
    flow["render"]["series"] = [{"key": "k", "label": "k", "unit": "USD", "evidence": "period"}]
    with pytest.raises(measure_verbs.MeasureVerbError, match=r"row\.yaml.*only a dataset series row's points open"):
        load_one(flow, tmp_path)
    ok = raw_of("fin_tcpi")
    assert load_one(ok, tmp_path), "the control: the same state row loads without it"


WRITTEN = [(CUM, k) for k in ("period", "inputs", "evidence", "ev_exact")] + [
    ("fin_tcpi", k) for k in ("period", "scope_label", "inputs", "undefined")]


@pytest.mark.parametrize("fn, key", WRITTEN)
def test_4_a_series_key_the_engine_writes_on_a_row_is_refused_naming_the_file_and_the_key(fn, key, tmp_path):
    def loaded(new):
        raw = raw_of(fn)
        at = next(i for i, s in enumerate(raw["render"]["series"]) if s["key"] != "ev")
        raw["render"]["series"][at]["key"] = new
        try:
            load_one(raw, tmp_path)
        except measure_verbs.MeasureVerbError as exc:
            return str(exc)
        return "loaded"
    said = loaded(key)
    assert "row.yaml" in said and f"key '{key}' is a field the engine writes on every row" in said
    assert "the engine writes" not in loaded("xx_" + key), "the control: the same row, a name nothing writes"


@pytest.mark.parametrize("key", [k for fn, k in WRITTEN if fn == CUM])
def test_4_a_written_name_is_refused_on_the_last_series_as_on_the_first(key, tmp_path):
    """gov's N8 on #610: the refusal reads every series, not only the first."""
    raw = raw_of(CUM)
    assert len(raw["render"]["series"]) > 1
    raw["render"]["series"][-1]["key"] = key
    with pytest.raises(measure_verbs.MeasureVerbError, match=r"row\.yaml.*is a field the engine writes on every row") as e:
        load_one(raw, tmp_path)
    assert f"key '{key}'" in str(e.value)


def test_4_the_fields_the_engine_writes_are_the_ones_the_refusal_holds(sw, monkeypatch):
    """Every field of every served row that is neither a declared key nor its `_exact` is one the loader refuses,
    and every one it refuses is served: the list neither misses a field nor outlives one."""
    seen = {measure_verbs.KIND_DATASET: set(), measure_verbs.KIND_STATE: set()}
    for fn, program, _ in SERIES_WORLDS:
        for r in answer(sw, fn, program)["rows"]:
            keys = {s["key"] for s in sw.declared[fn].series}
            assert {k + measure_verbs._EXACT_SUFFIX for k in keys} <= set(r), "each key has its exact string"
            seen[measure_verbs.KIND_DATASET] |= set(r) - keys - {k + measure_verbs._EXACT_SUFFIX for k in keys}
    monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", str(SAMPLE_CAL))      # one calendar, so it is the one in force
    for env in ("MEASURE_VERB_OVERLAY_DIRS", "DATASET_CONTRACT_DIR"):     # and the sample's rows alone, on its contracts
        monkeypatch.delenv(env)
    state = [r for r in measure_verbs.load_measure_verbs(SAMPLE_ROWS) if r.kind == measure_verbs.KIND_STATE]
    real = seed.build_seed()
    nothing_earned = dataclasses.replace(real, facts=[dataclasses.replace(f, bcwp=0.0) for f in real.facts])
    assert state
    for row in state:
        for world_state in (real, nothing_earned):
            for r in measure_verbs.run_declared(world_state, row, program_id=PROGRAM):
                assert row.series_key in r
                seen[measure_verbs.KIND_STATE] |= set(r) - {row.series_key, row.series_key + "_exact"}
    assert seen == measure_verbs._SERIES_ROW_FIELDS


def test_4_with_no_as_of_a_walk_and_a_series_count_and_drill_nothing(sw, vw, caplog):
    for w, fn, program, params in ((vw, FN_CMP, PROG_B, {"version_a": GOV, "version_b": PMB}), (sw, FN_BS, PROG_B, {})):
        has = answer(w, fn, program, **params)                                                       # the control
        assert "drill_unavailable" not in has
        w.gate.as_of = None
        with caplog.at_level(logging.INFO):
            env = answer(w, fn, program, **params)
        assert env["limits"] == {"max_rows": asset_inputs.drill_max_rows()}
        assert env["drill_unavailable"] == "as_of_unavailable"
        assert f"fin.drill_unavailable measure={fn} reason=as_of_unavailable" in caplog.text
        if "walk" in env:
            assert all(isinstance(e["row_count"], int) and e["row_count"] > 0 and "drill" not in e for e in env["walk"].values())
            assert all("drill" in e for e in has["walk"].values())
        else:
            counted = [e for r in env["rows"] for e in r["evidence"].values()]
            assert counted and all(isinstance(e["row_count"], int) and "drill" not in e for e in counted)
            assert all("drill" in e for r in has["rows"] for e in r["evidence"].values())
        w.gate.as_of = ""
        assert "drill_unavailable" in answer(w, fn, program, **params), "an empty as-of is no as-of"
        w.gate.as_of = AS_OF


@pytest.mark.parametrize("edit, match", [
    (lambda r: r.update(evidence="all"), r"not one of \['period', 'through', 'program'\]"),
    (lambda r: r.update(evidence=3), r"not one of"),
])
def test_4_a_word_outside_the_three_is_refused_naming_the_file(edit, match, tmp_path):
    raw = mutated(CUM, lambda r: edit(r["render"]["series"][3]))
    with pytest.raises(measure_verbs.MeasureVerbError, match=r"row\.yaml.*" + match):
        load_one(raw, tmp_path)


def test_4_through_needs_a_running_series_and_a_running_series_says_through(tmp_path):
    with pytest.raises(measure_verbs.MeasureVerbError, match=r"row\.yaml.*'through'.*cumulative: true"):
        load_one(mutated(EAC, lambda r: r["render"]["series"][0].update(evidence="through")), tmp_path)
    for word in ("period", "program"):
        with pytest.raises(measure_verbs.MeasureVerbError, match=r"row\.yaml.*cumulative: true.*'through'"):
            load_one(mutated(CUM, lambda r: r["render"]["series"][0].update(evidence=word)), tmp_path)
    assert load_one(raw_of(CUM), tmp_path), "the control: the sample row, as declared"


# -- 5. refusals, on the page and the download ------------------------------------------------------------------------

def _tamper(value, **change):
    doc = json.loads(json.dumps(drill.decode(value)))
    for k, v in change.items():
        if k == "params":
            for a, b in v.items():
                doc["params"].pop(a, None) if b is None else doc["params"].__setitem__(a, b)
        else:
            doc[k] = v
    return drill._canonical(doc)


def both(w, value, who=ALLOWED):
    """(status, body) of the page and of the download, which must be one answer."""
    status, body = page(w, value, who=who)
    dl = download(w, value, who=who)
    assert dl.status_code == status, (status, dl.status_code, dl.text[:200])
    return status, body


def refused_before_the_read(w, table, status, code):
    for what, value in table.items():
        before = len(w.gate.asked)
        got, body = both(w, value)
        assert got == status and body["detail"]["error"] == code, (what, got, body)
        assert len(w.gate.asked) == before, f"{what}: the gate was asked"


def test_5_a_walk_value_that_is_not_the_one_served_is_refused_before_any_read(vw):
    env = answer(vw, FN_CMP, PROG_B, version_a=GOV, version_b=PMB)
    end, start = env["walk"]["end"]["drill"], env["walk"]["start"]["drill"]
    edge = next(e for e in env["rows"] if e["level"] == 1)
    member = next((m for e in env["rows"] for m in e.get("members", ())), None)
    assert both(vw, end)[0] == 200 and both(vw, start)[0] == 200                                    # the control
    root = drill.decode(edge["drill"])
    invalid = {
        "any other word": _tamper(end, params={"walk_end": "middle"}),
        "an upper-case word": _tamper(end, params={"walk_end": "END"}),
        "an empty word": _tamper(end, params={"walk_end": ""}),
        "a number": _tamper(end, params={"walk_end": 1}),
        "a path under an end": _tamper(end, path=root["path"]),
        "members under an end": _tamper(end, members=[["x"]]),
    }
    stale = {
        "a changed module": _tamper(end, module_sha256="0" * 64),
        "a param the row does not take": _tamper(end, params={"top_n": "3"}),
        "a missing version": _tamper(end, params={"version_a": None}),
    }
    refused_before_the_read(vw, invalid, 400, "drill_invalid")
    refused_before_the_read(vw, stale, 409, "drill_stale")
    assert member is None or both(vw, member["drill"])[0] == 200


def test_5_walk_end_is_taken_by_no_row_that_does_not_take_two_versions(mw):
    env = answer(mw, mw.fn, mw.program)
    value = env["walk"]["end"]["drill"]
    assert both(mw, value)[0] == 200                                                                # the control
    for word in ("start", "end", "middle"):
        before = len(mw.gate.asked)
        got, body = both(mw, _tamper(value, params={"walk_end": word}))
        assert (got, body["detail"]["error"]) == (409, "drill_stale"), word
        assert len(mw.gate.asked) == before


def test_5_a_walk_end_of_one_row_is_stale_on_a_row_with_other_params(vw):
    end = answer(vw, FN_CMP, PROG_B, version_a=GOV, version_b=PMB)["walk"]["end"]["drill"]
    before = len(vw.gate.asked)
    got, body = both(vw, _tamper(end, measure=FN_CMP_V))
    assert (got, body["detail"]["error"]) == (409, "drill_stale") and len(vw.gate.asked) == before


def test_5_a_series_value_that_is_not_the_one_served_is_refused_before_any_read(sw):
    env = answer(sw, FN_BS, PROG_B)
    value = env["rows"][2]["evidence"]["pv"]["drill"]
    ev_only = answer(sw, FN_BMIX, PROG_B)["rows"][2]["evidence"]["ev"]["drill"]
    assert both(sw, value)[0] == 200 and both(sw, ev_only)[0] == 200                                # the controls
    stale = {
        "a changed evidence word": _tamper(value, params={"evidence": "period"}),
        "an unknown word": _tamper(value, params={"evidence": "all"}),
        "a series that declares none": _tamper(ev_only, params={"series": "pv"}),
        "a series the row does not have": _tamper(value, params={"series": "nope"}),
        "a changed module": _tamper(value, module_sha256="0" * 64),
        "an extra param": _tamper(value, params={"top_n": "3"}),
        "a missing param": _tamper(value, params={"series": None}),
        "a flow's params": _tamper(value, params={"period": None, "series": None, "evidence": None, "basis": "period"}),
        "a row that is not this one": _tamper(value, measure=FN_BNONE),
    }
    invalid = {
        "a path": _tamper(value, path=["x"]),
        "an empty path list that is members": _tamper(value, members=[]),
        "members": _tamper(value, members=[["P1"]]),
    }
    refused_before_the_read(sw, stale, 409, "drill_stale")
    refused_before_the_read(sw, invalid, 400, "drill_invalid")
    for what, bad in (("a label not in the calendar", "P13"), ("a label of another calendar", "FY26-01"), ("empty", "")):
        before = len(sw.gate.asked)
        got, body = both(sw, _tamper(value, params={"period": bad}))
        assert got == 422 and "not_in_model" in body["detail"], what
        assert len(sw.gate.asked) == before, what


def test_5_a_period_the_asset_holds_no_rows_for_is_refused_after_the_read(sw):
    """A label of the row's own calendar, so the value reaches the read and the read is what finds nothing:
    `period` past the last one held, and `through` before the first one held."""
    later = engine._row_calendar_labels(sw.declared[EAC])[len(FY)]
    sw.frames[URN_B] = sw.frames[URN_B].filter(pl.col("period") != B_CALENDAR[0])
    for word, fn, program, key, label, urn in (
            ("period", EAC, PROGRAM, "eac", later, ROW_URN),
            ("through", FN_BS, PROG_B, "pv", B_CALENDAR[0], URN_B)):
        value = answer(sw, fn, program)["rows"][0]["evidence"][key]["drill"]
        row, frame = sw.declared[fn], sw.frames[urn]
        assert words_of(sw, fn)[key] == word and label in engine._row_calendar_labels(row)
        held = set(frame.filter(pl.col(row.scope_column) == program)[row.period_column])
        assert held and label not in held, "the fixture: a label of the calendar, and no row of the program's"
        assert both(sw, value)[0] == 200, "the control: the value as it was served opens"
        before = len(sw.gate.asked)
        got, body = both(sw, _tamper(value, params={"period": label}))
        assert got == 422, (word, body)
        assert body["detail"] == {"not_in_model": (
            f"the asset holds no rows for program {program!r} in the point's period")}, word
        assert len(sw.gate.asked) == before + 2, f"{word}: the page and the download each read once"


def test_5_a_declaration_that_changed_since_the_answer_makes_the_value_stale(sw, monkeypatch):
    env = answer(sw, FN_BS, PROG_B)
    value = env["rows"][0]["evidence"]["pv"]["drill"]
    row = sw.declared[FN_BS]
    pv = next(s for s in row.series if s["key"] == "pv")
    assert both(sw, value)[0] == 200
    with monkeypatch.context() as m:
        m.setitem(pv, "evidence", "period")
        before = len(sw.gate.asked)
        got, body = both(sw, value)
        assert (got, body["detail"]["error"]) == (409, "drill_stale") and len(sw.gate.asked) == before
    with monkeypatch.context() as m:
        m.delitem(pv, "evidence")
        before = len(sw.gate.asked)
        got, body = both(sw, value)
        assert (got, body["detail"]["error"]) == (409, "drill_stale") and len(sw.gate.asked) == before
    assert both(sw, value)[0] == 200


@pytest.mark.parametrize("which", ["walk", "series"])
def test_5_the_caller_is_the_measures_own_caller(which, vw, sw, monkeypatch):
    w, fn, program, params, value = (
        (vw, FN_CMP, PROG_B, {"version_a": GOV, "version_b": PMB}, None) if which == "walk" else (sw, FN_BS, PROG_B, {}, None))
    env = answer(w, fn, program, **params)
    value = env["walk"]["end"]["drill"] if which == "walk" else env["rows"][3]["evidence"]["ac"]["drill"]
    # no grant on the asset: the measure's own 403, and the drill's, which had to read to know
    status, body = _post(w, DENIED, fn, {"program_id": program, **params})
    assert status == 403 and body["detail"]["status"] == "access_denied"
    assert both(w, value, who=DENIED) == (status, body)
    # not a member of the program: refused before any read
    status, body = _post(w, STRANGER, fn, {"program_id": program, **params})
    assert status == 403 and body["detail"]["error"] == "program_not_visible"
    before = len(w.gate.asked)
    assert both(w, value, who=STRANGER) == (status, body)
    assert len(w.gate.asked) == before, "a non-member was read for"
    # no cell: the measure's own refusal, before any read
    with monkeypatch.context() as m:
        m.setattr(engine, "_held_domains", lambda caller: frozenset())
        status, body = _post(w, ALLOWED, fn, {"program_id": program, **params})
        assert status == 403, body
        before = len(w.gate.asked)
        assert both(w, value) == (status, body)
        assert len(w.gate.asked) == before, "a caller without the cell was read for"
    # the grant lifted: the control
    assert both(w, value)[0] == 200


@pytest.mark.parametrize("which", ["walk", "series"])
def test_5_a_moved_as_of_serves_no_row(which, vw, sw):
    w, fn, params = (vw, FN_CMP, {"version_a": GOV, "version_b": PMB}) if which == "walk" else (sw, FN_BS, {})
    env = answer(w, fn, PROG_B, **params)
    value = env["walk"]["start"]["drill"] if which == "walk" else env["rows"][0]["evidence"]["bac"]["drill"]
    assert both(w, value)[0] == 200
    w.gate.as_of = LATER
    status, body = both(w, value)
    assert status == 409 and body["detail"]["error"] == "as_of_moved" and "rows" not in body["detail"]
    assert body["detail"]["answer_as_of"] == AS_OF and body["detail"]["data_as_of"] == LATER


# -- 6. three held versions: an end never holds the third ---------------------------------------------------------------

@pytest.mark.parametrize("a, b", [(GOV, PMB), (PMB, GOV), (CTR, PMB), (GOV, CTR), (PMB, CTR)])
def test_6_an_end_never_holds_the_third_version(vw, a, b):
    third = ({PMB, CTR, GOV} - {a, b}).pop()
    assert {r for r in v_frame()["version"].to_list()} == {PMB, CTR, GOV}, "the control: all three are held"
    env = answer(vw, FN_CMP, PROG_B, version_a=a, version_b=b)
    for name, version in (("end", a), ("start", b)):
        rows, total = walk(vw, env["walk"][name]["drill"])
        held = {r["version"] for r in rows}
        assert held == {version} and third not in held, (name, held)
        assert total == v_frame().filter(pl.col("version") == version).height


# -- 7. a page past the end, and the download's exact money ---------------------------------------------------------------

@pytest.mark.parametrize("which", ["walk", "series"])
def test_7_a_page_past_the_end_is_empty_and_the_download_is_the_rows_with_exact_money(which, vw, sw, monkeypatch):
    if which == "walk":
        w, fn = vw, FN_CMP_V
        env = answer(w, fn, PROG_B, version_a=GOV, version_b=PMB, period="P2", basis="cumulative")
        value, money = env["walk"]["end"]["drill"], ["amount"]
        row = env["walk"]["end"]
    else:
        w, fn = sw, FN_BS
        env = answer(w, fn, PROG_B)
        row = env["rows"][5]["evidence"]["pv"]
        value, money = row["drill"], ["bcws", "bcwp", "acwp", "program_bac"]
    rows, total = walk(w, value, 500)
    assert total == row["row_count"] == len(rows) >= 2
    for offset in (total, total + 7, total + 10_000):
        status, got = page(w, value, offset)
        assert status == 200 and got["rows"] == [] and got["total_count"] == total and got["offset"] == offset
    status, last = page(w, value, total - 1, 7)
    assert status == 200 and len(last["rows"]) == 1
    small, _ = walk(w, value, 3)
    assert small == rows, "the pages are not the one read"
    r = download(w, value)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    got = list(csv.reader(io.StringIO(r.content.decode("utf-8"))))
    header, body = got[0], got[1:]
    assert len(body) == total
    for csv_row, served in zip(body, rows):
        for column in money:
            assert csv_row[header.index(column)] == served[f"{column}_exact"], column
    monkeypatch.setenv("FIN_DRILL_MAX_ROWS", str(total - 1))
    over = download(w, value)
    assert over.status_code == 422 and over.json()["detail"]["error"] == "download_too_large"
    assert page(w, value)[0] == 200, "a page is served whatever the total"
    monkeypatch.setenv("FIN_DRILL_MAX_ROWS", str(total))
    assert download(w, value).status_code == 200, "the control: the cap at the count"


def test_7_a_series_page_names_what_it_read(sw):
    env = answer(sw, FN_BS, PROG_B)
    by = {r["period"]: r for r in env["rows"]}
    reads = {"pv": "cumulative", "bac": None}
    for key, basis in reads.items():
        status, got = page(sw, by["P10"]["evidence"][key]["drill"])
        assert status == 200
        phrase = asset_inputs.period_phrase("P10", "cumulative")
        assert (phrase in got["data_provenance"]) == (basis == "cumulative"), (key, got["data_provenance"])
        if basis is None:
            assert "P10" not in got["data_provenance"], "a program read names no period"
    eac = answer(sw, EAC, PROGRAM)
    status, got = page(sw, eac["rows"][2]["evidence"]["eac"]["drill"])
    assert asset_inputs.period_phrase(eac["rows"][2]["period"], "period") in got["data_provenance"]


# -- 8. nothing row-valued in a log ------------------------------------------------------------------------------------------

def test_8_no_row_value_reaches_a_log(sw, vw, caplog):
    values = set()
    for w, urn in ((sw, URN_B), (vw, URN_V)):
        frame = w.frames[urn]
        for c, t in frame.schema.items():
            if t == pl.String and c not in ("period", "version", "program_id"):
                values |= {v for v in frame[c].unique().to_list() if v and len(v) >= 4}
    assert len(values) > 20
    with caplog.at_level(logging.DEBUG):
        env = answer(sw, FN_BS, PROG_B)
        value = env["rows"][3]["evidence"]["ev"]["drill"]
        assert both(sw, value)[0] == 200
        assert both(sw, _tamper(value, params={"evidence": "period"}))[0] == 409
        assert both(sw, _tamper(value, path=["x"]))[0] == 400
        sw.gate.as_of = None
        answer(sw, FN_BS, PROG_B)
        sw.gate.as_of = AS_OF
        cmp_env = answer(vw, FN_CMP, PROG_B, version_a=GOV, version_b=PMB)
        end = cmp_env["walk"]["end"]["drill"]
        assert both(vw, end)[0] == 200
        assert both(vw, _tamper(end, params={"walk_end": "middle"}))[0] == 400
        vw.gate.as_of = LATER
        assert both(vw, end)[0] == 409
        vw.gate.as_of = AS_OF
    assert "fin.drill_refused" in caplog.text, "the control: the refusals did log"
    leaked = sorted(v for v in values if v in caplog.text)
    assert not leaked, f"a row value reached a log: {len(leaked)} of them"


# -- 9. one read, and the values already served keep their bytes -------------------------------------------------------------------

def test_9_the_counts_come_from_the_one_read_the_points_came_from(sw, vw):
    before = len(sw.gate.asked)
    env = answer(sw, FN_BS, PROG_B)
    assert len(sw.gate.asked) == before + 1, "the answer read the asset more than once"
    before = len(sw.gate.asked)
    assert page(sw, env["rows"][0]["evidence"]["pv"]["drill"])[0] == 200
    assert len(sw.gate.asked) == before + 1, "the drill read the asset more than once"
    before = len(vw.gate.asked)
    env = answer(vw, FN_CMP, PROG_B, version_a=GOV, version_b=PMB)
    assert len(vw.gate.asked) == before + 1, "a walk's counts were a second read"
    before = len(vw.gate.asked)
    assert page(vw, env["walk"]["end"]["drill"])[0] == 200
    assert len(vw.gate.asked) == before + 1


def test_9_the_envelope_declares_the_cap_where_a_series_declares_evidence(sw):
    env = answer(sw, FN_BS, PROG_B)
    assert env["limits"] == {"max_rows": asset_inputs.drill_max_rows()}
    assert env["render"]["series"] == [{k: v for k, v in s.items()} for s in env["render"]["series"]]
    assert {s["key"]: s["evidence"] for s in env["render"]["series"] if "evidence" in s} == words_of(sw, FN_BS)


def test_9_an_edge_and_a_member_keep_the_exact_value_they_were_served_with(vw):
    seen = 0
    for fn, ps in ((FN_CMP, {"version_a": GOV, "version_b": PMB}),
                   (FN_CMP_V, {"version_a": GOV, "version_b": PMB, "period": "P10", "basis": "cumulative"})):
        row = vw.declared[fn]
        env = answer(vw, fn, PROG_B, **ps)
        hand = {"program_id": PROG_B, **{k: str(v) for k, v in ps.items()}}
        for e in env["rows"]:
            for item in (e, *e.get("members", ())):
                doc = drill.decode(item["drill"])
                assert item["drill"] == drill.encode(as_of=AS_OF, measure=fn, module_sha256=row.module_sha256,
                                                     params=hand, path=doc["path"], members=doc["members"]), item["target"]
                assert doc["params"] == hand and "walk_end" not in doc["params"]
                seen += 1
    assert seen > 20


def test_9_a_ranked_row_keeps_the_exact_value_it_was_served_with(ranked_world):
    seen = 0
    for level, kind, window, top_n in list(grid(ranked_world))[:8]:
        env = ask(ranked_world, level, kind, window, top_n)
        for r in env["rows"]:
            hand = {"program_id": ONE, "level": level,
                    "mapping": asset_inputs.mapping_fingerprint(asset_inputs.dataset_contract())}
            if window is not None:
                hand["window"] = json.dumps(sorted(window, key=ranked_world.periods.index), separators=(",", ":"))
            def minted(path, members):
                return drill.encode(as_of=AS_OF, measure=FN_RANKED, module_sha256=drill.BUILTIN_MODULE_SHA256[FN_RANKED],
                                    params=hand, path=path, members=members)
            if r["node_kind"] == "other":
                # the remainder row has no entity: its value is its members' (empty path), each member a ranked row's
                assert r["drill"] == minted((), [(str(m["entity_id"]),) for m in r["members"]])
                assert all(m["drill"] == minted((str(m["entity_id"]),), None) for m in r["members"])
                seen += 1
                continue
            assert r["drill"] == minted((str(r["entity_id"]),), None)
            seen += 1
    assert seen > 10


# -- presentation: the card is handed the answer's `walk` and `rows` whole ------------------------------------------------------

@pytest.mark.parametrize("arch", ["FLOW_DECOMPOSITION", "WATERFALL", "MULTI_SERIES"])
def test_the_projector_carries_walk_and_rows_whole(arch, vw, sw):
    from tests.planning.test_planning_archetypes_are_projected import _fns
    ns = _fns()
    key, carried = ns["_PROJECTED_ARCHETYPES"][arch]
    if arch == "MULTI_SERIES":
        env = answer(sw, FN_BS, PROG_B)
        assert key == "rows"
    else:
        env = answer(vw, FN_CMP, PROG_B, version_a=GOV, version_b=PMB)
        assert "walk" in carried, f"{arch} no longer carries the walk"
    expert = {"summary": "s", "structured_data": env["rows"], **{k: v for k, v in env.items() if k in carried}}
    got = ns["_project_planning_archetype"](arch, [{"persona": "PROGRAM_FINANCE_ANALYST", "expert_response": expert}],
                                            "PROGRAM_FINANCE_ANALYST", None)
    assert got is not None
    assert got[key] == env["rows"], f"{arch} changed the rows"
    if arch != "MULTI_SERIES":
        assert got["walk"] == env["walk"], f"{arch} changed the walk"
        assert all("drill" in e and "row_count" in e for e in got["walk"].values())
    else:
        assert all("evidence" in r for r in got["rows"])
