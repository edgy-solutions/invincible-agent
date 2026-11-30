"""A program declares its variance selection; the engine ranks candidates and never chooses.

WHY. "Which variances does the program review" was a choice the engine could have made (a fixed
top N at a fixed level). It is the program's: one declaration per program, in the
`fin_variance_selection` overlay kind (FIN_VARIANCE_SELECTION_OVERLAY_DIRS). The engine RANKS every
candidate (every element at the level, in every category the selection ranks, by absolute amount)
and lists them ALL; nothing is truncated and nothing is marked selected. A program with no
declaration is refused `selection_not_declared`, never given a default.

THE ORACLE reads the same YAML the engine reads and computes every figure independently in polars
and Decimal, from the frames built here. Program B (a four-level WBS, the 4-4-5 calendar) and the
synthetic EV sample run in ONE app, so a hard-coded level, count, calendar or program shows.

Arms: 1 both programs, one app (and A's body does not move when B is asked); 2 the standard, its
15 and its level; 3 count, named and threshold statements; 4 `meets`, on a bound and a cent under;
5 the three-valued table; 6 one name under two parents; 7 ties; 8 calendar order and `vac`;
9 loader refusals and replacement; 10 refusals at answer; 11 load refusals of the value form;
12 presentation; 13 the census of code constants.

Run: uv run --no-sync pytest tests/finance/test_a_program_declares_its_variance_selection.py -q
"""
from __future__ import annotations

import ast
import copy
import json
import os
import random
import re
from decimal import Context, Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest
import yaml

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import drill  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import variance_selection as vs  # noqa: E402
from agent_fleet.finance_agent.measure_modules import variance_candidates as vc  # noqa: E402
from tests.finance.test_a_flow_total_reads_one_period_or_through_it import (  # noqa: E402
    Gate, call_of, contracts_raw, declare, serve,
)
from tests.finance import test_an_amount_opens_to_the_rows_it_was_computed_from as opens  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env  # noqa: E402,F401
from tests.finance.test_variance_decomposition_over_the_ev_fixture import (  # noqa: E402
    ALLOWED, DENIED, PROGRAM, ROW_URN,
)

REPO = Path(__file__).resolve().parents[2]
SAMPLE_ROWS = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
SAMPLE_SEL = REPO / "policy" / "overlays" / "sample" / "fin_variance_selection"
B_DIR = REPO / "tests" / "fixtures" / "fin_program_b"
B_SEL = B_DIR / "fin_variance_selection"
FN_EV, FN_B = "fin_variance_candidates", "fin_b_variance_candidates"
PROG_B = "PRG-B"
URN_B = "urn:li:dataset:(urn:li:dataPlatform:s3,program_b,PROD)"
B_LABELS = [f"P{n}" for n in range(1, 13)]
EV_LABELS = [f"FY26-{n:02d}" for n in range(1, 13)]
CATS = ["cv_current", "cv_cumulative", "sv_current", "sv_cumulative", "vac"]
D0 = Decimal(0)
HERE = Path(__file__)


def _yaml(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


# -- the data ---------------------------------------------------------------------------------

def ev_frame():
    """Program NP-MERIDIAN: eight control accounts of two work packages, six periods. Amounts are
    multiples of 0.25 (every sum exact). `bac` is constant per work package, `eac_reported` moves
    every period. WP-011 stops after period 3; WP-021 has rows up to period 6 with an `eac_reported`
    that differs each period, so a latest-row-whatever-the-period read shows."""
    rng = random.Random(20261129)
    rows = []
    for ca in range(1, 9):
        for w in (1, 2):
            wp = f"WP-{ca:02d}{w}"
            bac = rng.randrange(100, 900) * 1000
            last = 3 if wp == "WP-011" else 6
            for p in range(1, last + 1):
                rows.append({
                    "program_id": PROGRAM, "program_name": "Meridian (synthetic)", "program_bac": 9_000_000,
                    "control_account": f"CA-{ca:02d}", "work_package": wp, "period": EV_LABELS[p - 1],
                    "bcws": rng.randrange(400, 4000) * 0.25, "bcwp": rng.randrange(400, 4000) * 0.25,
                    "acwp": rng.randrange(400, 4000) * 0.25,
                    "bac": bac, "eac_reported": bac + rng.randrange(-300, 300) * 10 + 7 * p})
    return pl.DataFrame(rows)


#: (control account, work package, parent path, {period: (planned, earned, actual)}). Engineered
#: so every rule has a witness; test_b_data_has_its_witnesses states each.
_X = ("B-1", "B-1.1", "B-1.1.1", "B-1.1.1.1")
_Y = ("B-2", "B-2.1", "B-2.1.1", "B-2.1.1.1")
_Z = ("B-2", "B-2.2", "B-2.2.1", "B-2.2.1.1")
B_SPEC = [
    ("CA-A", "WP-A", _X, {"P2": (1000, 1200, 1000), "P10": (200000, 250000, 200000),
                          "P11": (7000, 9000, 100), "P12": (1, 2, 3)}),
    ("CA-B", "WP-B", _X, {"P10": (100000, 100000, 149999.99)}),
    ("CA-C", "WP-C", _X, {"P10": (100000, 100000, 150000)}),
    ("CA-D", "WP-D", _X, {"P1": (10, 20, 30), "P10": (50000, 60000, 30000)}),
    ("CA-E", "WP-E", _X, {"P1": (10, 20, 30), "P10": (50000, 60000, 30000)}),
    ("CA-F", "WP-F", _X, {"P10": (1000000, 1030000, 1030000)}),
    ("CA-G", "WP-G", _Y, {"P10": (0, 40000, 40000)}),
    ("CA-H", "WP-H", _Y, {"P10": (0, 150000, 0)}),
    ("CA-DUP", "WP-DUP1", _X, {"P10": (1000, 1500, 900)}),
    ("CA-DUP", "WP-DUP2", _Y, {"P10": (2000, 2100, 2500)}),
    ("CA-I", "WP-I", _Z, {"P2": (100, 100, 100), "P10": (400, 400, 400)}),
]


def b_frame():
    rows = []
    for ca, wp, (w1, w2, w3, w4), by_period in B_SPEC:
        for period, (planned, earned, actual) in by_period.items():
            rows.append({"program_id": PROG_B, "program_name": "Program B (synthetic)", "program_bac": 5_000_000,
                         "wbs_1": w1, "wbs_2": w2, "wbs_3": w3, "wbs_4": w4, "control_account": ca,
                         "work_package": wp, "ipt_1": "IPT-A", "ipt_2": "IPT-A1", "period": period,
                         "bcws": float(planned), "bcwp": float(earned), "acwp": float(actual)})
    return pl.DataFrame(rows)


# -- the oracle: polars to cut, Decimal to add, the YAML read here ----------------------------

def figures(frame, program, labels, period, cols, vac=None):
    """{path: {cur, cum, vac}} by the rows of `program` at or before `period` by CALENDAR POSITION."""
    pos = {label: i for i, label in enumerate(labels)}
    at = pos[period]
    df = (frame.filter(pl.col("program_id") == program)
          .with_columns(pl.col("period").replace_strict(pos, return_dtype=pl.Int64).alias("_pos"))
          .filter(pl.col("_pos") <= at))
    out = {}
    for r in df.iter_rows(named=True):
        e = out.setdefault(tuple(r[c] for c in cols), {"cur": [D0] * 3, "cum": [D0] * 3, "wp": {}})
        v = [Decimal(str(r[k])) for k in ("bcws", "bcwp", "acwp")]
        for i in range(3):
            e["cum"][i] += v[i]
            if r["_pos"] == at:
                e["cur"][i] += v[i]
        if vac:
            prev = e["wp"].get(r["work_package"])
            if prev is None or r["_pos"] > prev[0]:
                e["wp"][r["work_package"]] = (r["_pos"], Decimal(str(r[vac[0]])), Decimal(str(r[vac[1]])))
    return out


def amounts(figs, with_vac):
    """{(path, category): (amount, base)}; planned/earned/actual are indices 0/1/2."""
    out = {}
    for path, e in figs.items():
        for tag, key in (("current", "cur"), ("cumulative", "cum")):
            p, ea, ac = e[key]
            out[(path, f"cv_{tag}")] = (ea - ac, ea)
            out[(path, f"sv_{tag}")] = (ea - p, p)
        if with_vac:
            b = sum((x[1] for x in e["wp"].values()), D0)
            est = sum((x[2] for x in e["wp"].values()), D0)
            out[(path, "vac")] = (b - est, b)
    return out


def ranked(amts, cats):
    """The non-zero candidates of `cats`, by absolute amount, ties by path then category order, with
    competition ranks (1, 2, 2, 4)."""
    rows = [(p, c, a, b) for (p, c), (a, b) in amts.items() if c in cats and a != 0]
    rows.sort(key=lambda r: (-abs(r[2]), r[0], cats.index(r[1])))
    out, rank, prev = [], 0, None
    for n, (p, c, a, b) in enumerate(rows, start=1):
        if abs(a) != prev:
            rank, prev = n, abs(a)
        out.append({"path": p, "cat": c, "amount": a, "base": b, "rank": rank})
    return out


def tri(a, b, rule):
    if rule == "either":
        return True if (a is True or b is True) else (None if None in (a, b) else False)
    return False if (a is False or b is False) else (None if None in (a, b) else True)


def meets(amount, base, bound):
    parts = []
    if "amount" in bound:
        parts.append(abs(amount) >= Decimal(bound["amount"]))
    if "percent" in bound:
        parts.append(None if base == 0 else abs(Fraction(amount) * 100 / Fraction(base)) >= Fraction(bound["percent"]))
    return parts[0] if len(parts) == 1 else tri(parts[0], parts[1], bound["rule"])


def path_of(row):
    return tuple(json.loads(row["identity"])[:-1])


def assert_rows(env, expected, bounds=None, named=None):
    """The engine's rows equal the oracle's, in order: path, category, rank, exact amount, percent."""
    got = env["rows"]
    assert [(path_of(r), r["category_id"]) for r in got] == [(e["path"], e["cat"]) for e in expected]
    assert [r["rank"] for r in got] == [e["rank"] for e in expected]
    for r, e in zip(got, expected):
        assert Decimal(r["amount_exact"]) == e["amount"].quantize(Decimal("0.01")), (r, e)
        assert r["favourable"] == (e["amount"] > 0)
        if e["base"] == 0:
            assert r["percent"] is None and r["percent_exact"] is None
        else:
            pct = Context(prec=60).divide(e["amount"] * 100, e["base"])
            q = Context(prec=60)
            assert q.quantize(Decimal(r["percent_exact"]), Decimal("1e-10")) == q.quantize(pct, Decimal("1e-10"))
            assert r["percent"] == float(pct.quantize(Decimal("0.01")))
        if bounds is not None:
            assert r["meets"] is meets(e["amount"], e["base"], bounds[e["cat"]]), (r, e)
        elif named is not None:
            assert r["meets"] is (e["path"] in named)
        else:
            assert "meets" not in r


# -- the world: both programs in ONE engine ---------------------------------------------------

def use_selection(monkeypatch, directory: Path, files: dict | None = None, *, include=()):
    """Point the engine at `directory` (created, holding `files`: {name: yaml text}), after any
    `include` directories."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in (files or {}).items():
        (directory / name).write_text(text, encoding="utf-8")
    monkeypatch.setenv(vs._ENV, os.pathsep.join(str(d) for d in (*include, directory)))


@pytest.fixture
def world(monkeypatch, tmp_path):
    rows = declare(monkeypatch, tmp_path,
                   {FN_EV: _yaml(SAMPLE_ROWS / f"{FN_EV}.yaml"),
                    FN_B: _yaml(B_DIR / "measure_verbs" / "fin_b_variance_candidates.yaml")},
                   contracts_raw())
    gate = serve(monkeypatch, rows, {ROW_URN: ev_frame(), URN_B: b_frame()})
    monkeypatch.setenv(vs._ENV, os.pathsep.join([str(SAMPLE_SEL), str(B_SEL)]))
    with TestClient(engine.app) as client:
        call = call_of(client)

        def ask(fn, program, period):
            return call(fn, program, period=period)
        yield SimpleNamespace(ask=ask, gate=gate, rows=rows, tmp=tmp_path)


def ev(world, period="FY26-05"):
    status, env = world.ask(FN_EV, PROGRAM, period)
    assert status == 200, env
    return env


def b(world, period="P10", fn=FN_B):
    status, env = world.ask(fn, PROG_B, period)
    assert status == 200, env
    return env


B_THRESHOLDS = _yaml(B_SEL / "program_b.yaml")["thresholds"]
EV_COLS = ("control_account",)
B_COLS = ("wbs_1", "wbs_2", "wbs_3", "wbs_4", "control_account")


# -- 1/2. both programs in one app; the standard ----------------------------------------------

def test_the_standard_lists_every_candidate_at_the_control_account_and_states_its_fifteen(world):
    env = ev(world)
    expected = ranked(amounts(figures(ev_frame(), PROGRAM, EV_LABELS, "FY26-05", EV_COLS, ("bac", "eac_reported")), True), CATS)
    assert len(expected) > 15, "the data holds more candidates than the standard's number"
    assert_rows(env, expected)
    assert len(env["rows"]) == len(expected) == env["selection"]["candidates"]
    sel = env["selection"]
    assert (sel["form"], sel["at_control_account"], sel["level"]) == ("standard", True, "control_account")
    assert sel["standard"] == {"count": 15, "level": "the control account"}
    assert sel["not_declared"] == [] and sel["not_carried"] == []
    assert "15" in env["verdict"] and "control account" in env["verdict"]


def test_a_program_declares_a_count_and_the_statement_changes_but_no_row(world, monkeypatch):
    standard = ev(world)
    use_selection(monkeypatch, world.tmp / "sel", {"x.yaml": "program_id: NP-MERIDIAN\nform: count\ncount: 3\n"})
    three = ev(world)
    assert three["rows"] == standard["rows"], "a count is a statement, never a cut"
    assert three["selection"]["form"] == "count" and three["selection"]["count"] == 3
    assert three["selection"]["candidates"] == standard["selection"]["candidates"]
    assert three["verdict"] != standard["verdict"] and three["title"] != standard["title"]
    assert "3" in three["verdict"] and "15" not in three["verdict"]


def test_programs_answers_do_not_move_when_the_other_is_asked(world):
    # the double numbers its tickets per read (tkt-0001...): the only thing that may differ
    body = lambda env: re.sub(r"tkt-\d+", "tkt-N", json.dumps(env, sort_keys=True))  # noqa: E731
    first = body(ev(world))
    b(world)
    ev_b = b(world, "P2")
    assert body(ev(world)) == first
    assert ev_b["selection"]["form"] == "threshold" and ev_b["selection"]["period"] == "P2"


def test_the_two_programs_do_not_share_a_level_a_calendar_or_a_selection(world):
    a, c = ev(world), b(world)
    assert (a["selection"]["form"], c["selection"]["form"]) == ("standard", "threshold")
    assert all(len(path_of(r)) == 1 for r in a["rows"]) and all(len(path_of(r)) == 5 for r in c["rows"])


# -- 3/4. the threshold statement and `meets` --------------------------------------------------

def test_b_data_has_its_witnesses():
    amts = amounts(figures(b_frame(), PROG_B, B_LABELS, "P10", B_COLS), False)
    cv = lambda ca: amts[((*_X, ca), "cv_current")][0]  # noqa: E731
    assert cv("CA-A") == Decimal("50000")                  # exactly ON the bound
    assert cv("CA-B") == Decimal("-49999.99")              # one cent under, negative
    assert cv("CA-C") == Decimal("-50000")                 # on the bound, negative
    assert cv("CA-D") == cv("CA-E") == Decimal("30000")    # a tie
    assert amts[((*_X, "CA-F"), "sv_current")][0] == Decimal("30000")        # amount over, percent under
    assert amts[((*_Y, "CA-G"), "sv_current")][1] == 0                        # a zero base
    assert ((*_X, "CA-DUP"), "cv_current") in amts and ((*_Y, "CA-DUP"), "cv_current") in amts


def test_a_threshold_row_ranks_every_candidate_and_marks_meets_from_the_declared_bounds(world):
    env = b(world)
    amts = amounts(figures(b_frame(), PROG_B, B_LABELS, "P10", B_COLS), False)
    cats = [c for c in CATS if c in B_THRESHOLDS]
    assert_rows(env, ranked(amts, cats), bounds=B_THRESHOLDS)
    by = {(path_of(r), r["category_id"]): r for r in env["rows"]}
    assert by[((*_X, "CA-A"), "cv_current")]["meets"] is True        # on the bound meets
    assert by[((*_X, "CA-B"), "cv_current")]["meets"] is False       # one cent under does not
    assert by[((*_X, "CA-C"), "cv_current")]["meets"] is True        # a negative meets by size
    assert by[((*_X, "CA-F"), "sv_current")]["meets"] is False       # both: amount yes, percent no
    assert by[((*_Y, "CA-G"), "sv_current")]["meets"] is None        # both: amount yes, percent unknown
    assert by[((*_Y, "CA-H"), "sv_cumulative")]["meets"] is True     # either: amount yes, percent unknown
    assert by[((*_Y, "CA-G"), "sv_cumulative")]["meets"] is None     # either: amount no, percent unknown
    assert any(r["meets"] is False for r in env["rows"]), "rows below a threshold are still listed"
    sel = env["selection"]
    assert sel["meets_count"] == sum(1 for r in env["rows"] if r["meets"] is True)
    assert sel["unknown_count"] == sum(1 for r in env["rows"] if r["meets"] is None)
    assert [c["id"] for c in sel["categories"]] == cats
    assert sel["categories"][2] == {"id": "sv_current", "label": "SV, current period", "amount": "25000",
                                    "percent": "5", "rule": "both"}


def test_named_marks_the_declared_paths_and_lists_the_rest(world, monkeypatch):
    names = [[*_X, "CA-A"], [*_Y, "CA-DUP"], ["B-9", "B-9.1", "B-9.1.1", "B-9.1.1.1", "CA-ABSENT"]]
    text = yaml.safe_dump({"program_id": PROG_B, "form": "named", "elements": names})
    use_selection(monkeypatch, world.tmp / "sel", {"b.yaml": text})
    env = b(world)
    amts = amounts(figures(b_frame(), PROG_B, B_LABELS, "P10", B_COLS), False)
    named = {tuple(n) for n in names}
    assert_rows(env, ranked(amts, CATS[:4]), named=named)
    got = env["rows"]
    assert {path_of(r) for r in got if r["meets"]} == {(*_X, "CA-A"), (*_Y, "CA-DUP")}
    assert len(got) > sum(1 for r in got if r["meets"]), "the rows not named are listed too"
    assert env["selection"]["named_absent"] == [names[2]]
    assert env["selection"]["elements"] == names
    assert "CA-ABSENT" in env["verdict"]
    assert all(path_of(r) in named for r in got if r["meets"])


# -- 5. the pure module: the three-valued table, ranks, ties ------------------------------------

def el(path, cur=(0, 0, 0), cum=None, vac=None):
    d = lambda t: dict(zip(("planned", "earned", "actual"), map(Decimal, map(str, t))))  # noqa: E731
    return {"path": tuple(path), "current": d(cur), "cumulative": d(cum or cur),
            "vac": None if vac is None else {"budget": Decimal(str(vac[0])), "estimate": Decimal(str(vac[1]))}}


def sel_of(form="standard", ids=("cv_current",), thresholds=None, named=(), carries_vac=True):
    table = {c.id: c for c in vs.CATEGORIES}
    return {"form": form, "categories": [{"id": i, "measure": table[i].measure, "range": table[i].range} for i in ids],
            "thresholds": thresholds or {}, "named": named, "carries_vac": carries_vac}


def run(elements, **kw):
    return vc.variance_candidates(elements=elements, selection=sel_of(**kw))


def test_ranks_are_competition_ranks_and_equal_amounts_share_one():
    out = run([el(["a"], (0, 500, 0)), el(["b"], (0, 300, 0)), el(["c"], (0, 300, 0)), el(["d"], (0, 100, 0))])
    assert [(r["path"], r["rank"]) for r in out["rows"]] == [(("a",), 1), (("b",), 2), (("c",), 2), (("d",), 4)]


def test_a_tie_across_the_fifteenth_place_is_listed_whole():
    elements = [el([f"e{n:02d}"], (0, 1000 - n * 10, 0)) for n in range(14)]
    elements += [el(["f1"], (0, 500, 0)), el(["f2"], (0, 500, 0)), el(["f3"], (0, 100, 0))]
    out = run(elements)
    assert len(out["rows"]) == 17
    assert [r["rank"] for r in out["rows"][14:]] == [15, 15, 17]


def test_no_candidate_is_dropped_for_any_count_of_them():
    out = run([el([f"e{n:03d}"], (0, n + 1, 0)) for n in range(40)])
    assert len(out["rows"]) == 40


def test_a_zero_amount_is_counted_not_listed_and_a_zero_base_has_no_percent():
    out = run([el(["z"], (0, 0, 0)), el(["n"], (0, 0, 50))])
    assert [r["path"] for r in out["rows"]] == [("n",)] and out["at_zero"] == 1
    assert out["rows"][0]["percent"] is None, "a zero base is no percent, never a zero"


T_BOUND = {"cv_current": {"amount": Decimal("100"), "percent": Decimal("10"), "rule": None}}


@pytest.mark.parametrize("rule", ["both", "either"])
def test_the_three_valued_table_all_combinations_are_reachable(rule):
    bound = {"cv_current": {**T_BOUND["cv_current"], "rule": rule}}
    # (amount meets?, percent meets?) -> the row: cv = earned - actual, percent of earned
    cases = {(True, True): (500, 400), (True, False): (5000, 4900), (True, None): (0, 100),
             (False, True): (100, 50), (False, False): (5000, 4950), (False, None): (0, 50)}
    got = {}
    for key, (earned, actual) in cases.items():
        out = run([el(["x"], (0, earned, actual))], form="threshold", thresholds=bound)
        got[key] = out["rows"][0]["meets"]
    want = {k: tri(k[0], k[1], rule) for k in cases}
    assert got == want
    assert set(got.values()) == {True, False, None}


def test_a_threshold_compares_at_or_above_by_absolute_size_either_sign():
    bound = {"cv_current": {"amount": Decimal("100"), "percent": None, "rule": None}}
    vals = {"100": True, "99.99": False, "-100": True, "-99.99": False, "100.01": True}
    for v, want in vals.items():
        actual = Decimal(v)
        out = run([el(["x"], (0, 0, -actual))], form="threshold", thresholds=bound)
        assert out["rows"][0]["meets"] is want, v


def test_a_percent_exactly_at_its_bound_meets_it():
    bound = {"cv_current": {"amount": None, "percent": Decimal("10"), "rule": None}}
    for actual, want in (("900", True), ("1100", True), ("900.01", False), ("1099.99", False), ("899.99", True)):
        out = run([el(["x"], (0, 1000, actual))], form="threshold", thresholds=bound)
        assert out["rows"][0]["meets"] is want, actual


def test_vac_is_not_carried_when_the_dataset_has_no_estimate_and_is_named_so():
    out = run([el(["x"], (0, 5, 1))], ids=("cv_current", "vac"), carries_vac=False)
    assert out["not_carried"] == ["vac"] and [r["category_id"] for r in out["rows"]] == ["cv_current"]
    again = run([el(["x"], (0, 5, 1), vac=(10, 4))], ids=("cv_current", "vac"))
    assert again["not_carried"] == [] and {r["category_id"] for r in again["rows"]} == {"cv_current", "vac"}


def test_a_missing_vac_is_not_a_zero_row():
    out = run([el(["x"], (0, 5, 1), vac=None)], ids=("vac",), carries_vac=True)
    assert out["rows"] == []


def test_the_categories_are_ranked_together_not_each_alone():
    out = run([el(["a"], (0, 100, 0), cum=(0, 900, 0))], ids=("cv_current", "cv_cumulative"))
    assert [(r["category_id"], r["rank"]) for r in out["rows"]] == [("cv_cumulative", 1), ("cv_current", 2)]


# -- 6. one name under two parents -------------------------------------------------------------

def test_two_control_accounts_with_one_name_under_two_parents_stay_two_elements(world):
    env = b(world)
    paths = [path_of(r) for r in env["rows"] if r["category_id"] == "cv_current" and path_of(r)[-1] == "CA-DUP"]
    assert sorted(paths) == [(*_X, "CA-DUP"), (*_Y, "CA-DUP")]
    one = [r for r in env["rows"] if path_of(r) == (*_X, "CA-DUP") and r["category_id"] == "cv_current"][0]
    assert Decimal(one["amount_exact"]) == Decimal("600.00")
    assert one["element"] == "CA-DUP" and one["under"] == " / ".join(_X)


def test_a_declared_level_above_the_control_account_sums_the_elements_under_it(world, monkeypatch):
    use_selection(monkeypatch, world.tmp / "sel", {"b.yaml": "program_id: PRG-B\nform: count\ncount: 4\nlevel: wbs_2\n"})
    env = b(world)
    expected = ranked(amounts(figures(b_frame(), PROG_B, B_LABELS, "P10", ("wbs_1", "wbs_2")), False), CATS[:4])
    assert_rows(env, expected)
    assert env["selection"]["level"] == "wbs_2" and env["selection"]["at_control_account"] is False
    assert all(len(path_of(r)) == 2 for r in env["rows"])
    assert "wbs_2" in env["title"] and "control account" not in env["title"]


# -- 7. the calendar and `vac` ------------------------------------------------------------------

@pytest.mark.parametrize("period", ["P1", "P2", "P10", "P11", "P12"])
def test_the_period_cut_is_by_calendar_position_never_string_order(world, period):
    status, env = world.ask(FN_B, PROG_B, period)
    if status != 200:
        assert status == 422 and "in period" in env["detail"]["not_in_model"]
        return
    amts = amounts(figures(b_frame(), PROG_B, B_LABELS, period, B_COLS), False)
    assert_rows(env, ranked(amts, [c for c in CATS if c in B_THRESHOLDS]), bounds=B_THRESHOLDS)


def test_p10_is_after_p2_p2_excludes_p10_and_p10_includes_p2(world):
    at_p2, at_p10 = b(world, "P2"), b(world, "P10")
    cum = lambda env: {path_of(r): Decimal(r["amount_exact"]) for r in env["rows"] if r["category_id"] == "cv_cumulative"}  # noqa: E731
    assert cum(at_p2)[(*_X, "CA-A")] == Decimal("200.00")                 # P1..P2 only
    assert cum(at_p10)[(*_X, "CA-A")] == Decimal("50200.00")              # P1..P10, not P11 or P12


@pytest.mark.parametrize("period", ["FY26-03", "FY26-05", "FY26-06"])
def test_vac_is_each_work_packages_latest_row_at_or_before_the_period(world, period):
    env = ev(world, period)
    expected = ranked(amounts(figures(ev_frame(), PROGRAM, EV_LABELS, period, EV_COLS, ("bac", "eac_reported")), True), CATS)
    assert_rows(env, expected)
    assert any(r["category_id"] == "vac" for r in env["rows"])


def test_vac_changes_with_the_period_it_is_asked_at(world):
    vac = lambda env: {path_of(r): r["amount_exact"] for r in env["rows"] if r["category_id"] == "vac"}  # noqa: E731
    assert vac(ev(world, "FY26-03")) != vac(ev(world, "FY26-06"))


def test_vac_is_not_carried_for_b_and_a_category_the_program_does_not_declare_is_listed(world, monkeypatch):
    env = b(world)
    assert env["selection"]["not_declared"] == ["vac"] and "vac" in env["verdict"]
    assert not any(r["category_id"] == "vac" for r in env["rows"])
    use_selection(monkeypatch, world.tmp / "sel", {"b.yaml": "program_id: PRG-B\nform: count\ncount: 2\n"})
    env = b(world)
    assert env["selection"]["not_carried"] == ["vac"] and env["selection"]["not_declared"] == []
    assert not any(r["category_id"] == "vac" for r in env["rows"])
    assert "Not carried" in env["verdict"]


# -- 8. loader --------------------------------------------------------------------------------

def _write(tmp, text, name="p.yaml"):
    d = tmp / "d"
    d.mkdir(exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")
    return d


_BAD = [
    ("- a\n- b\n", "must be a mapping"),
    ("program_id: P\nform: standard\nextra: 1\n", "unknown key"),
    ("form: standard\n", "missing required key `program_id`"),
    ("program_id: P\n", "missing required key `form`"),
    ("program_id: P\nform: top\n", "`form` must be one of"),
    ("program_id: ''\nform: standard\n", "non-empty string"),
    ("program_id: P\nform: standard\ncount: 3\n", "`count` is not allowed with form 'standard'"),
    ("program_id: P\nform: standard\nlevel: x\n", "`level` is not allowed with form 'standard'"),
    ("program_id: P\nform: count\n", "requires `count`"),
    ("program_id: P\nform: count\ncount: true\n", "integer of at least 1"),
    ("program_id: P\nform: count\ncount: 0\n", "integer of at least 1"),
    ("program_id: P\nform: count\ncount: 2.5\n", "integer of at least 1"),
    ("program_id: P\nform: count\ncount: 3\nelements: [[a]]\n", "`elements` is not allowed with form 'count'"),
    ("program_id: P\nform: count\ncount: 3\nlevel: ''\n", "`level` must be a non-empty"),
    ("program_id: P\nform: named\n", "requires `elements`"),
    ("program_id: P\nform: named\nelements: []\n", "requires `elements`"),
    ("program_id: P\nform: named\nelements: [[a], [a]]\n", "duplicates"),
    ("program_id: P\nform: named\nelements: [[a, '']]\n", "non-empty list of non-empty names"),
    ("program_id: P\nform: named\nelements: [a]\n", "non-empty list of non-empty names"),
    ("program_id: P\nform: threshold\n", "requires `thresholds`"),
    ("program_id: P\nform: threshold\nthresholds: {}\n", "requires `thresholds`"),
    ("program_id: P\nform: threshold\nthresholds: {cv: {amount: '1'}}\n", "unknown category"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {}}\n", "neither `amount` nor `percent`"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: 5}}\n", "decimal STRING"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: 5.5}}\n", "decimal STRING"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '0'}}\n", "above zero"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '-1'}}\n", "above zero"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: NaN}}\n", "above zero"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: 'NaN'}}\n", "above zero"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: 'x'}}\n", "not a decimal"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1', percent: '2'}}\n", "needs `rule`"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1', rule: both}}\n", "`rule` combines two"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1', percent: '2', rule: some}}\n", "`rule` must be one of"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1', unit: usd}}\n", "unknown key"),
    ("program_id: [\n", "not valid YAML"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1_000'}}\n", "decimal STRING"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: ' 5'}}\n", "decimal STRING"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '5 '}}\n", "decimal STRING"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1e30'}}\n", "more than 30 digits"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1e99999'}}\n", "more than 30 digits"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {percent: '1e-31'}}\n", "more than 30 digits"),
    ("program_id: P\nprogram_id: Q\nform: standard\n", "'program_id' is given twice"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1'}, vac: {amount: '2'}}\n", "'vac' is given twice"),
    ("program_id: P\nform: threshold\nthresholds: {vac: {amount: '1', amount: '2'}}\n", "'amount' is given twice"),
]


@pytest.mark.parametrize("text,message", _BAD, ids=[m + str(i) for i, (_, m) in enumerate(_BAD)])
def test_a_bad_declaration_is_refused_naming_its_file(tmp_path, text, message):
    d = _write(tmp_path, text, name="the_bad_one.yaml")
    with pytest.raises(vs.VarianceSelectionError, match=r"the_bad_one\.yaml") as info:
        vs.load_selections([d])
    assert message in str(info.value), str(info.value)


@pytest.mark.parametrize("text", [
    "program_id: P\nform: standard\n", "program_id: P\nform: count\ncount: 1\nlevel: wbs_2\n",
    "program_id: P\nform: named\nelements: [[a, b]]\n",
    "program_id: P\nform: threshold\nthresholds: {vac: {percent: '0.5'}}\n",
    f"program_id: P\nform: threshold\nthresholds: {{vac: {{amount: '{'9' * 30}', percent: '1e-30', rule: both}}}}\n",
    "program_id: P\nform: threshold\nthresholds: {vac: {amount: '1', percent: '2', rule: either}}\n"])
def test_the_controls_of_the_refusals_load(tmp_path, text):
    assert list(vs.load_selections([_write(tmp_path, text)])) == ["P"]


def test_a_file_that_is_not_utf8_is_refused_naming_it(tmp_path):
    d = _write(tmp_path, "", name="the_bad_one.yaml")
    (d / "the_bad_one.yaml").write_bytes(b"program_id: \xff\nform: standard\n")
    with pytest.raises(vs.VarianceSelectionError, match=r"the_bad_one\.yaml: not UTF-8"):
        vs.load_selections([d])


def test_a_directory_that_does_not_exist_is_empty_and_is_logged(tmp_path, caplog):
    here = _write(tmp_path, "program_id: P\nform: standard\n")
    with caplog.at_level("WARNING", logger=vs.log.name):
        assert list(vs.load_selections([here])) == ["P"] and not caplog.records, "control"
        assert list(vs.load_selections([tmp_path / "misspelt", here])) == ["P"]
    (line,) = [r.getMessage() for r in caplog.records]
    assert vs._ENV in line and "misspelt" in line


def test_one_program_twice_in_one_directory_is_refused_naming_both_files(tmp_path):
    d = _write(tmp_path, "program_id: P\nform: standard\n", name="one.yaml")
    (d / "two.yaml").write_text("program_id: P\nform: count\ncount: 2\n", encoding="utf-8")
    with pytest.raises(vs.VarianceSelectionError, match=r"one\.yaml.*two\.yaml|two\.yaml.*one\.yaml"):
        vs.load_selections([d])


def test_a_later_directory_replaces_a_program_whole_and_leaves_the_others(tmp_path):
    a, c = tmp_path / "a", tmp_path / "c"
    a.mkdir(), c.mkdir()
    (a / "p.yaml").write_text("program_id: P\nform: threshold\nlevel: wbs_2\nthresholds: {vac: {amount: '9'}}\n", encoding="utf-8")
    (a / "q.yaml").write_text("program_id: Q\nform: standard\n", encoding="utf-8")
    (c / "p.yaml").write_text("program_id: P\nform: count\ncount: 4\n", encoding="utf-8")
    got = vs.load_selections([a, c])
    assert (got["P"].form, got["P"].count, got["P"].thresholds, got["P"].level) == ("count", 4, (), None)
    assert got["Q"].form == "standard"


def test_nothing_declared_is_nothing_and_there_is_no_default(monkeypatch, tmp_path):
    monkeypatch.delenv(vs._ENV, raising=False)
    assert vs.declared_selections() == {} and vs.selection_for("NP-MERIDIAN") is None
    assert vs.selection_for(None) is None and vs.selection_for(["x"]) is None
    monkeypatch.setenv(vs._ENV, str(tmp_path / "empty"))
    assert vs.load_selections() == {}


def test_a_bad_file_stops_boot_naming_it(monkeypatch, tmp_path, world):
    d = _write(tmp_path, "program_id: P\nform: nope\n", name="boot_bad.yaml")
    monkeypatch.setenv(vs._ENV, str(d))
    with pytest.raises(vs.VarianceSelectionError, match=r"boot_bad\.yaml"):
        with TestClient(engine.app):
            pass


def test_the_shipped_declarations_load(monkeypatch):
    got = vs.load_selections([SAMPLE_SEL, B_SEL])
    assert (got[PROGRAM].form, got[PROG_B].form) == ("standard", "threshold")


# -- 9. refusals at answer ---------------------------------------------------------------------

def test_an_undeclared_program_is_refused_before_any_read_and_gets_no_default(world, monkeypatch):
    use_selection(monkeypatch, world.tmp / "only_b", {"b.yaml": (B_SEL / "program_b.yaml").read_text(encoding="utf-8")})
    status, env = world.ask(FN_EV, PROGRAM, "FY26-05")
    assert status == 422 and env["detail"]["error"] == "selection_not_declared", env
    assert PROGRAM in env["detail"]["message"]
    assert world.gate.asked == [], "refused before the asset was read"


@pytest.mark.parametrize("level,code", [("wbs_9", "selection_level_not_held"),
                                        ("work_package", "selection_level_not_held"),
                                        ("program_id", "selection_level_not_held")])
def test_a_level_the_row_does_not_hold_is_refused_before_the_read(world, monkeypatch, level, code):
    use_selection(monkeypatch, world.tmp / "sel", {"b.yaml": f"program_id: PRG-B\nform: count\ncount: 2\nlevel: {level}\n"})
    status, env = world.ask(FN_B, PROG_B, "P10")
    assert status == 422 and env["detail"]["error"] == code, env
    assert world.gate.asked == []


def test_a_level_above_the_control_account_is_held_and_the_control_is_served(world, monkeypatch):
    use_selection(monkeypatch, world.tmp / "sel", {"b.yaml": "program_id: PRG-B\nform: count\ncount: 2\nlevel: wbs_4\n"})
    assert b(world)["selection"]["level"] == "wbs_4"


def test_a_level_the_row_holds_below_the_control_account_is_refused_before_the_read(monkeypatch, tmp_path):
    rows = declare(monkeypatch, tmp_path, {FN_B: _b_row(_set(
        ["inputs", "dataset", "levels"], ["program_id", *B_COLS, "work_package"]))}, contracts_raw())
    gate = serve(monkeypatch, rows, {URN_B: b_frame()})
    text = "program_id: PRG-B\nform: count\ncount: 2\nlevel: "
    with TestClient(engine.app) as client:
        use_selection(monkeypatch, tmp_path / "ca", {"b.yaml": text + "control_account\n"})
        assert call_of(client)(FN_B, PROG_B, period="P10")[0] == 200 and gate.asked, "control: that row answers"
        gate.asked.clear()
        use_selection(monkeypatch, tmp_path / "wp", {"b.yaml": text + "work_package\n"})
        status, env = call_of(client)(FN_B, PROG_B, period="P10")
    assert status == 422 and env["detail"]["error"] == "selection_level_not_held", env
    assert gate.asked == []


def _doubled(df):
    return pl.concat([df, df.head(1)])


def _moved(df):
    return df.with_columns(pl.when(pl.int_range(pl.len()) == 0).then(pl.lit("CA-OTHER"))
                           .otherwise(pl.col("control_account")).alias("control_account"))


@pytest.mark.parametrize("spoil,rule", [(_doubled, "duplicate_key"), (_moved, "not_determined_by")])
def test_the_rows_read_are_held_to_the_contracts_key_and_dependencies(world, spoil, rule):
    b(world)                                                       # control: the same data answers
    world.gate.frames[URN_B] = spoil(b_frame())
    status, env = world.ask(FN_B, PROG_B, "P10")
    assert status not in (200, 422) and rule in json.dumps(env), env


def test_two_work_packages_of_one_name_under_different_accounts_each_add_their_vac(monkeypatch, tmp_path):
    """Program B's contract without its work package dependency, so one name may sit under two accounts."""
    rows = declare(monkeypatch, tmp_path, {FN_B: _b_row()},
                   contracts_raw(dependencies=[{"by": "program_id", "determines": ["program_name", "program_bac"]}]))
    row = rows[FN_B]
    one = b_frame().filter(pl.col("work_package") == "WP-A").head(1)

    def at(ca, period, budget, estimate):
        return one.with_columns(pl.lit(ca).alias("control_account"), pl.lit(period).alias("period"),
                                pl.lit(budget).alias("bcws"), pl.lit(estimate).alias("acwp"))
    df = pl.concat([at("CA-A", "P1", 100.0, 10.0), at("CA-B", "P2", 1000.0, 400.0)])
    (element,) = engine.asset_inputs.read_variance_rows(
        lambda urn: df.lazy(), URN_B, row.levels, "wbs_4", "work_package", "period",
        {**row.variances, "budget": "bcws", "estimate": "acwp"}, PROG_B, row.contract,
        period="P2", calendar_labels=tuple(B_LABELS))
    assert element["vac"] == {"budget": Decimal("1100"), "estimate": Decimal("410")}


def test_named_elements_of_the_wrong_length_are_refused_before_the_read(world, monkeypatch):
    use_selection(monkeypatch, world.tmp / "sel", {"b.yaml": "program_id: PRG-B\nform: named\nelements: [[CA-A]]\n"})
    status, env = world.ask(FN_B, PROG_B, "P10")
    assert status == 422 and env["detail"]["error"] == "selection_elements_not_paths", env
    assert world.gate.asked == []


def test_a_period_outside_the_calendar_is_refused_before_the_read(world):
    status, env = world.ask(FN_B, PROG_B, "P13")
    assert status == 422 and "not_in_model" in env["detail"], env
    assert world.gate.asked == []


def test_a_period_with_no_rows_is_refused_naming_it(world):
    status, env = world.ask(FN_B, PROG_B, "P5")
    assert status == 422 and env["detail"]["not_in_model"].endswith("in period P5"), env


def test_a_program_the_caller_cannot_see_gets_the_programs_own_refusal_declared_or_not(world, monkeypatch):
    for declared in (False, True):
        files = {"z.yaml": "program_id: PRG-Z\nform: standard\n"} if declared else {}
        use_selection(monkeypatch, world.tmp / f"z{declared}", files, include=(SAMPLE_SEL,))
        status, env = world.ask(FN_B, "PRG-Z", "P10")
        assert status == 403 and env["detail"]["error"] == "program_not_visible", (declared, env)
    assert world.gate.asked == []


def test_a_caller_the_asset_refuses_is_refused_by_the_asset_not_given_a_selection(world):
    world.gate.granted.clear()
    status, env = world.ask(FN_EV, PROGRAM, "FY26-05")
    assert status != 200 and "rows" not in env


# -- 10. load refusals of the value form --------------------------------------------------------

def _loads(monkeypatch, tmp_path, raw, fn=FN_B, **contract):
    return declare(monkeypatch, tmp_path, {fn: raw}, contracts_raw(**contract))


def _b_row(edit=None):
    raw = _yaml(B_DIR / "measure_verbs" / "fin_b_variance_candidates.yaml")
    if edit:
        edit(raw)
    return raw


def _set(path, value):
    def edit(raw):
        d = raw
        for k in path[:-1]:
            d = d[k]
        if value is _DELETE:
            del d[path[-1]]
        else:
            d[path[-1]] = value
    return edit


_DELETE = object()
_REFUSED = [
    (_set(["inputs", "params"], {"program_id": {"required": True}}), "lists exactly"),
    (_set(["inputs", "params"], {"program_id": {"required": True}, "period": {"required": True},
                                 "basis": {"required": True}}), "lists exactly"),
    (_set(["inputs", "other_threshold"], "0.1"), "ranks every candidate and collapses nothing"),
    (_set(["inputs", "dataset", "per_path"], "once"), "holds urn, banner"),
    (_set(["inputs", "dataset", "depth"], 2), "holds urn, banner"),
    (_set(["inputs", "dataset", "value", "variances"], {"planned": "bcws", "earned": "bcwp"}), "must name planned, earned and actual"),
    (_set(["inputs", "dataset", "value", "variances"], {"planned": "bcws", "earned": "bcwp", "actual": "acwp", "budget": "bcws"}), "together or neither"),
    (_set(["inputs", "dataset", "value", "variances"], {"planned": "bcws", "earned": "bcwp", "actual": "acwp", "extra": "bcws"}), "must name planned, earned and actual"),
    (_set(["inputs", "dataset", "value", "variances"], {"planned": "bcws", "earned": "bcws", "actual": "acwp"}), "distinct"),
    (_set(["inputs", "dataset", "value"], {"sum": "bcws"}), "must be exactly"),
    (_set(["inputs", "dataset", "levels"], ["program_id", "wbs_1", "wbs_2"]), "stop above the control account"),
    (_set(["inputs", "dataset", "levels"], ["program_id", "wbs_2", "wbs_1", "wbs_3", "wbs_4", "control_account"]), "not the scope then the hierarchy"),
    (_set(["inputs", "dataset", "levels"], ["program_id"]), "at least two"),
    (_set(["inputs", "dataset", "value", "variances", "planned"], "program_id"), "also one of the levels"),
    (_set(["render", "shape"], "MULTI_SERIES"), "a series row"),
]


def test_the_control_of_the_value_form_refusals_loads(monkeypatch, tmp_path):
    assert _loads(monkeypatch, tmp_path, _b_row())[FN_B].variances == {"planned": "bcws", "earned": "bcwp", "actual": "acwp"}


@pytest.mark.parametrize("edit,message", _REFUSED, ids=[m[:30] + str(i) for i, (_, m) in enumerate(_REFUSED)])
def test_a_variance_row_that_breaks_its_form_is_refused_at_load_naming_its_file(monkeypatch, tmp_path, edit, message):
    with pytest.raises(ValueError, match=rf"{FN_B}\.yaml") as info:
        _loads(monkeypatch, tmp_path, _b_row(edit))
    assert message in str(info.value), str(info.value)


def test_a_contract_that_does_not_fit_a_variance_read_is_refused(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match=rf"{FN_B}\.yaml.*declares no period column"):
        _loads(monkeypatch, tmp_path, _b_row(), period={"calendar": "program_b_445"})
    with pytest.raises(ValueError, match=rf"{FN_B}\.yaml.*declares grain"):
        _loads(monkeypatch, tmp_path, _b_row(), grain=["work_package", "period", "ipt_1"])
    with pytest.raises(ValueError, match=rf"{FN_B}\.yaml.*(declares no hierarchy|not the scope|hierarchy is a list)"):
        _loads(monkeypatch, tmp_path, _b_row(), hierarchy=[])


def test_a_variance_row_whose_flows_are_not_additive_over_period_is_refused(monkeypatch, tmp_path):
    contract = _yaml(B_DIR / "contracts" / "program_b.yaml")
    for col in contract["columns"]:
        if col["name"] == "bcwp":
            col["additive_over"] = ["work_package"]
    with pytest.raises(ValueError, match=rf"{FN_B}\.yaml.*do(es)? not declare them additive"):
        declare(monkeypatch, tmp_path, {FN_B: _b_row()}, {"ev_fixture": _yaml(REPO / "contracts" / "ev_fixture.yaml"),
                                                          "program_b": contract})


def test_the_shipped_rows_load_and_say_what_they_read(monkeypatch, tmp_path):
    rows = declare(monkeypatch, tmp_path, {FN_EV: _yaml(SAMPLE_ROWS / f"{FN_EV}.yaml")}, contracts_raw())
    assert rows[FN_EV].variances["budget"] and rows[FN_EV].archetype == "INSTANCES_BY_PROPERTY"


# -- 11. the verdict ---------------------------------------------------------------------------

_CHOSE = re.compile(r"\b(selected|chosen|chose|picked|recommend\w*|should|because|due to|caused|driven|reason)\b", re.I)


def test_the_verdict_never_says_a_row_was_chosen_or_why_a_variance_happened(world, monkeypatch):
    texts = [ev(world)["verdict"], ev(world)["title"]]
    for form, text in (("count", "program_id: PRG-B\nform: count\ncount: 3\n"),
                       ("named", "program_id: PRG-B\nform: named\nelements: [[B-1, B-1.1, B-1.1.1, B-1.1.1.1, CA-A]]\n"),
                       ("threshold", (B_SEL / "program_b.yaml").read_text(encoding="utf-8"))):
        use_selection(monkeypatch, world.tmp / form, {"b.yaml": text})
        env = b(world)
        texts += [env["verdict"], env["title"]]
        assert "left to the people responsible" in env["verdict"]
    for t in texts:
        assert not _CHOSE.search(t), t


@pytest.mark.parametrize("fn,text,declared", [
    (FN_EV, "form: standard", "the standard's 15 in total, at the control account"),
    (FN_EV, "form: count\ncount: 3", "3 in total, at the control account"),
    (FN_B, "form: count\ncount: 4\nlevel: wbs_2", "4 in total, at wbs_2"),
    (FN_B, "form: named\nelements: [[B-1, B-1.1, B-1.1.1, B-1.1.1.1, CA-A]]", "1 named element(s), at the control account"),
    (FN_B, "form: threshold\nthresholds: {cv_current: {amount: '50000'}}",
     "at or above the program's thresholds, at the control account"),
], ids=["standard", "count", "count-level", "named", "threshold"])
def test_the_title_says_all_are_listed_and_the_declaration_as_one(world, monkeypatch, fn, text, declared):
    program, ask = (PROGRAM, ev) if fn == FN_EV else (PROG_B, b)
    use_selection(monkeypatch, world.tmp / "sel", {"s.yaml": f"program_id: {program}\n{text}\n"})
    env = ask(world)
    sel, n = env["selection"], len(env["rows"])
    other = {sel.get("count"), 15, len(sel.get("elements", ())), sel.get("meets_count")}
    assert n == sel["candidates"] and n not in other, "no number of the declaration's is the number listed"
    head, _, tail = env["title"].partition("; declared: ")       # what is listed, then what is declared
    assert head == f"Variance candidates, {sel['period']}: all {n}, ranked" and tail == declared, env["title"]


def test_the_title_of_an_answer_with_no_candidate_says_none():
    sel = vs._parse(SAMPLE_SEL / "np_meridian.yaml")
    assert vs.title(sel, "P1", "control_account", True, 0) == (
        "Variance candidates, P1: none; declared: the standard's 15 in total, at the control account")


def test_the_envelope_is_the_declared_shape(world):
    env = ev(world)
    assert env["render"]["shape"] == "INSTANCES_BY_PROPERTY" and env["row_identity"] == {"key": "identity"}
    assert env["target"] == {"domain": "PROGRAM_FINANCE"} or "domain" in env["target"]
    assert env["absent_reason"] == {"percent": "the base is zero"}
    assert b(world)["absent_reason"] == {"percent": "the base is zero", "meets": "the base is zero"}
    assert {r["identity"] for r in env["rows"]} and len({r["identity"] for r in env["rows"]}) == len(env["rows"])
    assert [c["key"] for c in env["columns"]][:3] == ["rank", "element", "category"]
    assert all(c["key"] in env["rows"][0] for c in env["columns"])


def test_a_drill_value_naming_a_variance_row_is_refused_before_a_read(monkeypatch, tmp_path):
    """A variance row holds levels and a module hash, so a value can be forged for one. No amount of
    its answer was computed from the rows a path names: the page and the download both refuse it."""
    raw = {opens.FN_B: opens.b_row(), FN_B: _yaml(B_DIR / "measure_verbs" / f"{FN_B}.yaml")}
    gate = opens._world(monkeypatch, tmp_path, raw, {URN_B: opens.b_frame()})
    monkeypatch.setenv(vs._ENV, str(B_SEL))
    row = gate.declared[FN_B]
    assert row.levels and "period" in row.params
    with TestClient(engine.app) as client:
        own = opens._a_value(client)
        forged = drill.encode(**{**drill.decode(own), "measure": FN_B, "module_sha256": row.module_sha256,
                                 "params": {"program_id": PROG_B, "period": "P10"}, "path": [], "members": None})
        reads = len(gate.asked)
        status, body = opens._page(client, forged)
        assert status == 409 and body["detail"]["error"] == "drill_stale", body
        r = opens._download(client, forged, format="csv")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "drill_stale", r.text
        assert len(gate.asked) == reads, "refused before any read"
        assert opens._page(client, own)[0] == 200                      # the control: a flow's own opens
        assert opens._download(client, own, format="csv").status_code == 200
        assert len(gate.asked) == reads + 2


# -- 12. presentation --------------------------------------------------------------------------

from tests.planning.test_a_declared_render_selects_the_archetype import m as pm  # noqa: E402,F401
from tests.planning.test_planning_archetypes_are_projected import _fns  # noqa: E402


def test_the_projector_passes_the_selection_through(world):
    env = b(world)
    wrapped = [{"persona": "P", "expert_response": env}]
    got = _fns()["_project_planning_archetype"]("INSTANCES_BY_PROPERTY", wrapped, "P", None)
    assert got is not None and got["selection"] == env["selection"]
    assert got["rows"] == env["rows"] and got["title"] == env["title"] and got["columns"] == env["columns"]


@pytest.mark.asyncio
async def test_render_ui_draws_it_by_the_declared_shape_with_its_selection(world, pm, monkeypatch):
    import sys
    from fastapi import Response
    env = b(world)
    reg = sys.modules[pm._select_by_declared_shape.__module__]
    menu = {"frontend_id": "fe", "frontend_version": "1", "capabilities": [
        {"archetype": "INSTANCES_BY_PROPERTY", "subject_uri": "http://invincible-agent/mesh#SomeBuiltinClass"},
        {"archetype": "KNOWLEDGE_DOCUMENT", "subject_uri": "http://invincible-agent/mesh#CatalogListing"}]}
    monkeypatch.setattr(reg, "menu_for", lambda fid, *_a: menu)
    raw = [{"persona": "P", "route_status": "matched", "expert_response": env}]
    out = await pm.render_ui(pm.RenderRequest(raw_data=raw, output_uri=env["output_uri"], user_persona="P",
                                               frontend_id="fe"), Response())
    card = out["components"][0]
    assert card["archetype"] == "INSTANCES_BY_PROPERTY", card
    assert card["selection"] == env["selection"] and card["rows"] == env["rows"]


# -- 13. the census: no code constant names a program, a level, a threshold or the fifteen ------

_ENGINE = REPO / "agent_fleet" / "finance_agent"


def _constants(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [(n.value, n.lineno) for n in ast.walk(tree) if isinstance(n, ast.Constant)]


def test_no_code_constant_names_a_program_a_level_column_or_a_threshold_of_the_fixtures():
    forbidden = {PROG_B, "program_b", "program_b_445"}
    forbidden |= {c for c in _yaml(B_DIR / "contracts" / "program_b.yaml")["hierarchy"] if c.startswith("wbs_")}
    forbidden |= {str(v[k]) for v in B_THRESHOLDS.values() for k in ("amount", "percent") if k in v}
    sample = _yaml(SAMPLE_SEL / "np_meridian.yaml")
    sample_row = _yaml(SAMPLE_ROWS / f"{FN_EV}.yaml")
    forbidden |= {sample["program_id"], sample_row["inputs"]["dataset"]["value"]["variances"]["estimate"]}
    hits = []
    for f in sorted(_ENGINE.rglob("*.py")):
        if f.name == "seed.py":                     # the synthetic program's own seed data
            continue
        hits += [(f.name, ln, v) for v, ln in _constants(f) if isinstance(v, str) and v in forbidden]
    assert hits == [], hits


def test_the_new_code_names_no_column_of_any_dataset():
    cols = {c["name"] for c in _yaml(B_DIR / "contracts" / "program_b.yaml")["columns"]}
    cols |= {c["name"] for c in _yaml(REPO / "contracts" / "ev_fixture.yaml")["columns"]}
    cols -= {"program_id"}                    # the key of the declaration file itself, not a dataset column
    for f in (_ENGINE / "variance_selection.py", _ENGINE / "measure_modules" / "variance_candidates.py"):
        found = [(f.name, ln, v) for v, ln in _constants(f) if isinstance(v, str) and v in cols]
        assert found == [], found


def test_the_standards_fifteen_is_written_once_in_variance_selection():
    found = [(f.name, ln) for f in sorted(_ENGINE.rglob("*.py")) for v, ln in _constants(f)
             if isinstance(v, (int, float)) and not isinstance(v, bool) and v == 15]
    assert [n for n, _ in found] == ["variance_selection.py"] and len(found) == 1, found


@pytest.mark.parametrize("period", ["FY26-03", "FY26-05"])
def test_vac_is_the_latest_row_by_period_whatever_order_the_rows_arrive_in(monkeypatch, tmp_path, period):
    rows = declare(monkeypatch, tmp_path, {FN_EV: _yaml(SAMPLE_ROWS / f"{FN_EV}.yaml")}, contracts_raw())
    shuffled = ev_frame().sample(fraction=1.0, shuffle=True, seed=11)
    serve(monkeypatch, rows, {ROW_URN: shuffled})
    monkeypatch.setenv(vs._ENV, str(SAMPLE_SEL))
    with TestClient(engine.app) as client:
        status, env = call_of(client)(FN_EV, PROGRAM, period=period)
    assert status == 200, env
    expected = ranked(amounts(figures(ev_frame(), PROGRAM, EV_LABELS, period, EV_COLS, ("bac", "eac_reported")), True), CATS)
    assert_rows(env, expected)
