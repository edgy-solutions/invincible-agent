"""ONE engine build answers synthetic program B and the sample: the depth, the calendar, the organization and
the variance selection are each a row's or a contract's declaration, never the engine's.

B and the sample answer through one engine build, and a mutation that fixes the depth, the calendar or the
variance selection in code turns it red. Every flow row in both programs' directories (read from the directories,
so a row added there is in the world), a by-period copy of the sample's and a copy of B's without `depth` are
loaded TOGETHER, with both contracts and both calendars, through the engine's real loader, into one process
behind one `TestClient`. Every expected edge table is computed HERE, with polars and the stated
collapse rule, from the same frame, using the levels, the depth, the value and the threshold READ FROM THE ROW'S
YAML; never from the engine's module and never from a literal edge list.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_one_engine_build_answers_two_programs.py
"""
from __future__ import annotations

import ast
import copy
import itertools
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import main as engine, seed  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env, frame_of  # noqa: E402,F401
from tests.finance.test_a_flow_row_draws_to_its_declared_depth import b_frame  # noqa: E402
from tests.finance.test_a_flow_total_reads_one_period_or_through_it import (  # noqa: E402
    B_DIR, FN_B, FN_EV, PROG_B, REPO, SAMPLE_CAL, SAMPLE_ROWS, URN_B, _yaml, call_of, contracts_raw,
    declare, ev_row, serve,
)
from tests.finance.test_variance_decomposition_over_the_ev_fixture import PROGRAM, ROW_URN  # noqa: E402

FN_WBS, FN_IPT, FN_CV = "fin_b_flow_wbs", "fin_b_flow_ipt", "fin_b_flow_cv"
FN_WBS_CA = "fin_b_flow_wbs_ca"
FN_ACWP, FN_SCV, FN_EAC = "fin_flow_acwp", "fin_flow_cost_variance", "fin_flow_eac_variance"
FN_NODEPTH, FN_THIRD = "fin_b_flow_wbs_nodepth", "fin_b_flow_cv_third"
ENGINE_DIR = REPO / "agent_fleet" / "finance_agent"
B_LABELS = [p["label"] for p in _yaml(B_DIR / "fin_calendar" / "program_b_445.yaml")["periods"]]
S_LABELS = [p["label"] for p in _yaml(SAMPLE_CAL / "us_federal_fy26.yaml")["periods"]]
#: what is PER CALL by design: the id of the ticket the broker issues for THIS read (the read's ordinal in
#: the world: the same question is `tkt-0001` asked alone and `tkt-0003` third in a sequence). It is cited in
#: `data_provenance` (the sentence) and in `sources[].snippet`. Nothing else may differ.
PER_CALL = re.compile(r"tkt-\d{4}")
_WORLDS = itertools.count()


# -- the world: both programs, both contracts, both calendars, ONE engine ----------------------------------------

def world_frame():
    """B's frame, with two things this seal needs of it: its two light WBS-2 branches under B-1 are
    about a tenth of B-1 (between 0.05 and 0.15, so the two thresholds in the tree tell apart on them), and
    `bcwp` is a different figure from `acwp` (a nonzero cost variance, both signs). Every amount has at most
    two decimals, so every sum is exact."""
    f = b_frame()
    light = pl.col("wbs_2").is_in(["B-1.2", "B-1.3"])
    f = f.with_columns(pl.when(light).then(pl.col("acwp") * 4).otherwise(pl.col("acwp")).alias("acwp"))
    f = f.with_columns((pl.col("acwp") * 1.1).round(2).alias("bcwp"))
    return f.with_columns(pl.when(pl.col("wbs_2") == "B-2.2").then(pl.col("acwp") * 0.9)
                          .otherwise(pl.col("bcwp")).round(2).alias("bcwp"))


#: eac less bac of each of the sample's work packages. By control account, as shares of the 1,000,000 they sum
#: to without their signs: 0.01 and 0.03 (two below the row's 0.05, so they collapse), EXACTLY 0.05, 0.08
#: (between 0.05 and 0.1) and 0.83. One work package of a drawn account has none.
EAC_LESS_BAC = {
    "WP-1101": 4_000, "WP-1102": 6_000, "WP-2101": -10_000, "WP-2102": -20_000, "WP-3101": -400_000,
    "WP-3102": -430_000, "WP-4101": 50_000, "WP-5101": -80_000, "WP-5102": 0,
}


def sample_frame():
    """The sample's frame with the two completion columns its EAC row reads, one figure per work package."""
    bac = {w.wp_id: int(w.bac) for w in seed.build_seed().work_packages}
    assert set(bac) == set(EAC_LESS_BAC)
    wp = pl.col("work_package")
    return frame_of().with_columns(
        wp.replace_strict(bac, return_dtype=pl.Int64).alias("bac"),
        wp.replace_strict({w: v + EAC_LESS_BAC[w] for w, v in bac.items()}, return_dtype=pl.Int64).alias("eac"))


def flow_rows_in(directory):
    """{measure_id: raw dict} of every FLOW_DECOMPOSITION row a directory holds over one of the two
    assets this world serves. The sample's version rows read a third asset, under a contract of their own
    (`test_every_flow_function_has_a_sample.py`)."""
    raws = [_yaml(p) for p in sorted(Path(directory).glob("*.yaml"))]
    return {r["measure_id"]: r for r in raws
            if r["render"]["shape"] == "FLOW_DECOMPOSITION" and r["inputs"]["dataset"]["urn"] in PROGRAM_OF}


def base_rows():
    """Every flow row of both programs' directories, as raw dicts, plus a test-local copy of the sample's ACWP
    row that reads a period and a test-local copy of B's WBS row WITHOUT `depth`."""
    nodepth = _yaml(B_DIR / "measure_verbs" / f"{FN_WBS}.yaml")
    nodepth["measure_id"], nodepth["verb"] = FN_NODEPTH, "finBFlowWbsActualCostNoDepth"
    nodepth["synonyms"] = ["program b wbs flow to the work package"]
    del nodepth["inputs"]["dataset"]["depth"]
    return {**flow_rows_in(B_DIR / "measure_verbs"), **flow_rows_in(SAMPLE_ROWS), FN_NODEPTH: nodepth,
            FN_EV: ev_row()}


def build(monkeypatch, tmp_path, rows=None):
    """A FRESH world: its own overlay, contracts and gate, loaded through `engine._load_declared`."""
    d = tmp_path / f"world{next(_WORLDS)}"
    d.mkdir()
    declared = declare(monkeypatch, d, base_rows() if rows is None else rows, contracts_raw())
    gate = serve(monkeypatch, declared, {URN_B: world_frame(), ROW_URN: sample_frame()})
    gate.declared = declared
    return gate


@pytest.fixture
def world(monkeypatch, tmp_path):
    return build(monkeypatch, tmp_path)


@pytest.fixture
def post(world):
    with TestClient(engine.app) as c:
        yield call_of(c)


PROGRAM_OF = {URN_B: PROG_B, ROW_URN: PROGRAM}


def program_of(raw):
    return PROGRAM_OF[raw["inputs"]["dataset"]["urn"]]


def ask(post, fn, raw, **params):
    return post(fn, program=program_of(raw), **params)


# -- the oracle: polars and the stated collapse rule, from the ROW'S YAML, not the engine -------------------------

def oracle(frame, raw, *, threshold=None, periods=None):
    """The expected edge table of `raw`'s row over `frame`: its levels, depth and value are the YAML's; its
    threshold is the YAML's unless `threshold` is given (the control); `periods` keeps those rows only."""
    ds = raw["inputs"]["dataset"]
    levels, value, depth = ds["levels"], ds["value"], ds.get("depth")
    threshold = Decimal(raw["inputs"]["other_threshold"]) if threshold is None else Decimal(threshold)
    program = program_of(raw)
    f = frame.filter(pl.col(levels[0]) == program)
    if periods is not None:
        f = f.filter(pl.col("period").is_in(list(periods)))
    cols = levels[1:][:depth] if depth else levels[1:]
    if ds.get("per_path") == "once":
        f = f.select(*levels, *(value["minus"] if isinstance(value, dict) else [value])).unique()
        assert f.select(levels).is_unique().all(), "a path carries one amount"
    if isinstance(value, dict):
        plus, less = value["minus"]
        amounts = [Decimal(str(a)) - Decimal(str(b)) for a, b in zip(f[plus], f[less])]
    else:
        amounts = [Decimal(str(a)) for a in f[value]]
    rows = list(zip(zip(*[f[c] for c in cols]), amounts))

    def split(parent, kids):
        total = sum((abs(v) for v in kids.values()), Decimal(0))
        small = [k for k, v in kids.items() if v != 0 and abs(v) / total < threshold]
        out, kept = [], []
        for k, v in kids.items():
            if len(small) > 1 and k in small:
                continue
            out.append((parent + [k], v))
            kept.append(k)
        if len(small) > 1:
            out.append((parent + ["All other"], sum((kids[k] for k in small), Decimal(0))))
        return out, kept

    edges = [(None, [program], sum(amounts, Decimal(0)))]
    frontier = [[program]]
    for d in range(len(cols)):
        following = []
        for parent in frontier:
            kids: dict = {}
            for path, v in rows:
                if list(path[:d]) == parent[1:]:
                    kids[path[d]] = kids.get(path[d], Decimal(0)) + v
            if not kids:
                continue
            out, kept = split(parent, kids)
            edges += [(parent, t, v) for t, v in out]
            following += [parent + [k] for k in kept]
        frontier = following
    table = [(s, t, abs(v), "positive" if v > 0 else "negative" if v < 0 else "zero", len(t) - 1)
             for s, t, v in edges]
    return ordered(table)


def ordered(table):
    return sorted(table, key=lambda e: (e[4], e[0] or [], -e[2], e[1]))


def served(env):
    return ordered([(e["source"], e["target"], Decimal(e["value_exact"]), e["sign"], e["level"])
                    for e in env["rows"]])


def deepest(table):
    return max(e[4] for e in table)


def declared_depth(raw):
    ds = raw["inputs"]["dataset"]
    return ds.get("depth") or len(ds["levels"]) - 1


def frame_for(world, raw):
    return world.frames[raw["inputs"]["dataset"]["urn"]]


def root_total(table):
    (root,) = [e for e in table if e[0] is None]
    return root[2] * {"positive": 1, "negative": -1, "zero": 0}[root[3]]


def sample_period():
    """A period the sample's asset holds rows for, in the middle of the sample's own calendar."""
    held = set(frame_of()["period"])
    held_in_order = [p for p in S_LABELS if p in held]
    assert len(held_in_order) >= 3, "the sample's frame holds rows in at least three of its calendar's periods"
    return held_in_order[len(held_in_order) // 2], held_in_order


# -- 1. both programs answer, in one build, and equal the oracle ---------------------------------------------------

def whole():
    """The rows that read no period."""
    return sorted(fn for fn, raw in base_rows().items() if "period" not in raw["inputs"]["params"])


#: (the row, its extra params): the by-period rows read a period and a basis, the rest read none
def cases():
    mid, _ = sample_period()
    through = {PROG_B: B_LABELS[9], PROGRAM: mid}
    raws = base_rows()
    return [(fn, {}) for fn in whole()] + [
        (fn, {"period": through[program_of(raws[fn])], "basis": basis})
        for fn in sorted(set(raws) - set(whole())) for basis in ("cumulative", "period")]


def test_the_world_is_every_flow_row_in_both_directories(world):
    """By file name, so a directory read as empty or a row lost at the load is seen."""
    ids = {p.stem for d in (B_DIR / "measure_verbs", SAMPLE_ROWS) for p in d.glob("*.yaml")
           if "shape: FLOW_DECOMPOSITION" in (text := p.read_text(encoding="utf-8"))
           and (URN_B in text or ROW_URN in text)}
    assert ids >= {FN_WBS, FN_WBS_CA, FN_B, FN_IPT, FN_CV, FN_ACWP, FN_SCV, FN_EAC}
    assert set(world.declared) == ids | {FN_NODEPTH, FN_EV} == {fn for fn, _ in cases()}
    depths = {raw["inputs"]["dataset"].get("depth") for raw in base_rows().values()} - {None}
    assert min(depths) == 2 < max(depths), "two declared depths, so a cap at the smaller is seen"


def periods_of(raw, params):
    """The periods a read of `params` takes, by POSITION in the row's own calendar."""
    if not params:
        return None
    labels = B_LABELS if program_of(raw) == PROG_B else S_LABELS
    at = labels.index(params["period"])
    return labels[: at + 1] if params["basis"] == "cumulative" else [labels[at]]


@pytest.mark.parametrize("fn,params", cases(), ids=lambda v: v if isinstance(v, str) else json.dumps(v))
def test_every_row_of_both_programs_answers_and_equals_the_oracle(world, post, fn, params):
    raw = world_raw(world, fn)
    status, env = ask(post, fn, raw, **params)
    assert status == 200, env
    want = oracle(frame_for(world, raw), raw, periods=periods_of(raw, params))
    assert served(env) == want
    assert len(want) > 1, "the oracle draws more than the root"


def world_raw(world, fn):
    return base_rows()[fn]


# -- 2. the depth is the row's -------------------------------------------------------------------------------------

@pytest.mark.parametrize("fn", whole())
def test_the_deepest_edge_is_the_rows_depth_else_its_whole_declared_path(world, post, fn):
    raw = world_raw(world, fn)
    status, env = ask(post, fn, raw)
    assert status == 200, env
    want_depth = declared_depth(raw)
    table = oracle(frame_for(world, raw), raw)
    assert deepest(table) == want_depth, "the control: the frame reaches the declared depth (no collapse hides it)"
    assert deepest(served(env)) == want_depth


def test_a_b_row_without_depth_draws_its_whole_declared_path_and_the_controls_differ(world, post):
    nodepth, with_depth = world_raw(world, FN_NODEPTH), world_raw(world, FN_WBS)
    assert "depth" not in nodepth["inputs"]["dataset"] and with_depth["inputs"]["dataset"]["depth"] == 2
    status, env = ask(post, FN_NODEPTH, nodepth)
    assert status == 200, env
    assert deepest(served(env)) == len(nodepth["inputs"]["dataset"]["levels"]) - 1 == 6
    sample = world_raw(world, FN_ACWP)
    assert declared_depth(sample) == 2 and declared_depth(nodepth) != declared_depth(sample)

    def above_the_control_account(raw):
        return raw["inputs"]["dataset"]["levels"].index("control_account") - 1

    assert above_the_control_account(nodepth) > above_the_control_account(sample) == 0
    assert above_the_control_account(nodepth) == 4


# -- 3. the organization -------------------------------------------------------------------------------------------

def test_the_ipt_row_draws_both_org_levels_and_no_sample_row_holds_an_ipt_column(world, post):
    ipt, wbs = world_raw(world, FN_IPT), world_raw(world, FN_WBS)
    levels = ipt["inputs"]["dataset"]["levels"]
    org = [c for c in levels if c not in wbs["inputs"]["dataset"]["levels"]]
    assert len(org) == 2, org
    status, env = ask(post, FN_IPT, ipt)
    assert status == 200, env
    table = served(env)
    assert table == oracle(frame_for(world, ipt), ipt)
    frame = frame_for(world, ipt)
    for depth, column in enumerate(org, start=1):
        drawn = {e[1][-1] for e in table if e[4] == depth and e[1][-1] != "All other"}
        assert drawn and drawn <= set(frame[column]), (depth, column)
    for fn in (FN_ACWP, FN_SCV, FN_EV):
        assert not set(org) & set(world_raw(world, fn)["inputs"]["dataset"]["levels"]), fn
    assert set(org) & set(world.declared[FN_IPT].levels) == set(org)


# -- 4. the calendar is the contract's -----------------------------------------------------------------------------

def test_b_cumulative_through_p10_is_p1_to_p10_by_position_and_not_the_string_cut(world, post):
    raw = world_raw(world, FN_B)
    through = B_LABELS[9]
    by_position = B_LABELS[:10]
    by_string = [p for p in B_LABELS if p <= through]
    assert set(by_string) != set(by_position), "the control: a string cut gives a different set"
    frame = frame_for(world, raw)
    assert (root_total(oracle(frame, raw, periods=by_string))
            != root_total(oracle(frame, raw, periods=by_position))), "and a different total"
    status, env = ask(post, FN_B, raw, period=through, basis="cumulative")
    assert status == 200, env
    assert served(env) == oracle(frame, raw, periods=by_position)
    assert served(env) != oracle(frame, raw, periods=by_string)


def test_the_samples_by_period_row_reads_the_sample_calendars_own_labels(world, post):
    raw = world_raw(world, FN_EV)
    mid, held = sample_period()
    assert not set(B_LABELS) & set(S_LABELS), "the control: the two calendars share no label"
    frame = frame_for(world, raw)
    for basis in ("period", "cumulative"):
        status, env = ask(post, FN_EV, raw, period=mid, basis=basis)
        assert status == 200, env
        assert served(env) == oracle(frame, raw, periods=periods_of(raw, {"period": mid, "basis": basis}))
    assert (root_total(oracle(frame, raw, periods=periods_of(raw, {"period": mid, "basis": "period"})))
            != root_total(oracle(frame, raw, periods=periods_of(raw, {"period": mid, "basis": "cumulative"}))))


def test_a_label_of_the_other_calendar_is_422_before_any_read(world, post):
    mid, _ = sample_period()
    for fn, label in ((FN_EV, B_LABELS[0]), (FN_B, mid)):
        raw = world_raw(world, fn)
        asked = len(world.asked)
        status, env = ask(post, fn, raw, period=label, basis="cumulative")
        assert status == 422, (fn, env)
        assert env["detail"]["not_in_model"].startswith("period is not a period of the row's calendar")
        assert len(world.asked) == asked, "the asset was never read"


# -- 5. the selection is the row's ---------------------------------------------------------------------------------

def test_each_programs_collapse_is_the_oracle_at_that_rows_declared_threshold(world, post):
    b, s = world_raw(world, FN_CV), world_raw(world, FN_SCV)
    tb, ts = Decimal(b["inputs"]["other_threshold"]), Decimal(s["inputs"]["other_threshold"])
    assert tb != ts, "the control: the two programs declare different thresholds today"
    for fn, raw, other in ((FN_CV, b, ts), (FN_SCV, s, tb)):
        frame = frame_for(world, raw)
        status, env = ask(post, fn, raw)
        assert status == 200, env
        assert served(env) == oracle(frame, raw)
        assert oracle(frame, raw, threshold=other) != oracle(frame, raw), (
            fn, "the control: the other program's threshold draws a different table on this frame")
        assert served(env) != oracle(frame, raw, threshold=other)


def test_a_share_at_the_threshold_is_drawn_and_so_is_one_between_it_and_a_tenth(world, post):
    raw = world_raw(world, FN_EAC)
    frame, t = frame_for(world, raw), Decimal(raw["inputs"]["other_threshold"])
    accounts = {e[1][-1]: e[2] for e in oracle(frame, raw, threshold="0") if e[4] == 1}
    shares = {a: v / sum(accounts.values()) for a, v in accounts.items()}
    assert sum(x < t for x in shares.values()) == 2 and sum(x == t for x in shares.values()) == 1
    assert sum(t < x < Decimal("0.1") for x in shares.values()) == 1, "the control: the frame holds each share"
    status, env = ask(post, FN_EAC, raw)
    assert status == 200, env
    drawn = {e[1][-1] for e in served(env) if e[4] == 1}
    assert drawn == {a for a, x in shares.items() if x >= t} | {"All other"}


def test_a_third_threshold_on_a_b_copy_changes_bs_answer_and_leaves_the_samples_byte_identical(monkeypatch, tmp_path):
    third_row = copy.deepcopy(base_rows()[FN_CV])
    third_row["measure_id"], third_row["verb"] = FN_THIRD, "finBFlowCostVarianceThird"
    third_row["synonyms"] = ["program b cost variance flow at a third threshold"]
    base_cv = base_rows()[FN_CV]
    frame = world_frame()
    known = {Decimal(base_cv["inputs"]["other_threshold"]), Decimal(base_rows()[FN_SCV]["inputs"]["other_threshold"])}
    third = next(t for t in (Decimal(x) for x in ("0.5", "0.4", "0.3", "0.9", "0.01"))
                 if t not in known and oracle(frame, base_cv, threshold=t) != oracle(frame, base_cv))
    third_row["inputs"]["other_threshold"] = str(third)

    def body_of(rows, fn, raw):
        world = build(monkeypatch, tmp_path, rows)
        with TestClient(engine.app) as c:
            status, env = call_of(c)(fn, program=program_of(raw))
        assert status == 200, env
        return env

    plain = base_rows()
    with_third = {**base_rows(), FN_THIRD: third_row}
    sample_before = body_of(plain, FN_SCV, plain[FN_SCV])
    sample_after = body_of(with_third, FN_SCV, plain[FN_SCV])
    assert json.dumps(sample_before, sort_keys=True) == json.dumps(sample_after, sort_keys=True)
    b_before = body_of(plain, FN_CV, base_cv)
    b_third = body_of(with_third, FN_THIRD, third_row)
    assert served(b_third) == oracle(frame, third_row)
    assert served(b_third) != served(b_before)


# -- 6. no state crosses -------------------------------------------------------------------------------------------

def leaves(value, path=()):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from leaves(v, path + (k,))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from leaves(v, path + (i,))
    else:
        yield path, value


def differing(a, b):
    la, lb = dict(leaves(a)), dict(leaves(b))
    return sorted((p for p in set(la) | set(lb) if la.get(p, "<absent>") != lb.get(p, "<absent>")), key=str)


def test_b_sample_b_sample_through_one_client_equals_each_question_asked_alone(monkeypatch, tmp_path):
    mid, _ = sample_period()
    through = B_LABELS[9]
    seq = [(FN_WBS, {}), (FN_ACWP, {}), (FN_WBS, {}), (FN_ACWP, {}),
           (FN_B, {"period": through, "basis": "cumulative"}), (FN_EV, {"period": mid, "basis": "cumulative"}),
           (FN_CV, {}), (FN_SCV, {}), (FN_IPT, {})]
    raws = base_rows()
    alone = []
    for fn, params in seq:
        build(monkeypatch, tmp_path)
        with TestClient(engine.app) as c:
            status, env = call_of(c)(fn, program=program_of(raws[fn]), **params)
        assert status == 200, env
        alone.append(env)
    build(monkeypatch, tmp_path)
    together = []
    with TestClient(engine.app) as c:
        call = call_of(c)
        for fn, params in seq:
            status, env = call(fn, program=program_of(raws[fn]), **params)
            assert status == 200, env
            together.append(env)
    differed = 0
    for (fn, params), a, t in zip(seq, alone, together):
        paths = differing(a, t)
        assert {p[0] for p in paths} <= {"data_provenance", "sources"}, (fn, params, paths[:5])
        differed += bool(paths)
        unticketed = [json.dumps(x, sort_keys=True) for x in (a, t)]
        assert PER_CALL.sub("tkt-N", unticketed[0]) == PER_CALL.sub("tkt-N", unticketed[1]), (fn, params)
        assert served(a) == served(t)
    assert differed, "the per-call field is real: a sequence does change the ticket's id"


# -- 7. no program is named in the engine --------------------------------------------------------------------------

def string_constants(root):
    """(file, line, value) of every string constant in every .py under `root` that is NOT a docstring.
    Comments are not in the tree. Parsed with `ast`, never matched with a regex."""
    for py in sorted(Path(root).rglob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                first = node.body[0] if node.body else None
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                        and isinstance(first.value.value, str):
                    docstrings.add(id(first.value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                yield py, node.lineno, node.value


def only_b_names():
    """What names program B and no sample row, derived from the fixture files: its program id, its dataset
    urn, the level columns only its contract declares, and the calendar labels only its calendar has."""
    ev_contract = _yaml(REPO / "contracts" / "ev_fixture.yaml")
    b_contract = _yaml(B_DIR / "contracts" / "program_b.yaml")
    ev_columns = {c["name"] for c in ev_contract["columns"]}
    b_levels = set(b_contract["hierarchy"])
    for fn in (FN_WBS, FN_IPT, FN_CV):
        b_levels |= set(_yaml(B_DIR / "measure_verbs" / f"{fn}.yaml")["inputs"]["dataset"]["levels"])
    b_levels -= ev_columns
    urns = {_yaml(B_DIR / "measure_verbs" / f"{fn}.yaml")["inputs"]["dataset"]["urn"] for fn in (FN_WBS, FN_IPT)}
    assert len(urns) == 1
    return {"program id": {PROG_B}, "dataset urn": urns, "level column": b_levels,
            "calendar label": set(B_LABELS) - set(S_LABELS)}


def named_in(root):
    names = only_b_names()
    wanted = {value: kind for kind, values in names.items() for value in values}
    return sorted((f"{py.relative_to(root).as_posix()}:{line}", wanted[v])
                  for py, line, v in string_constants(root) if v in wanted)


def test_no_engine_file_holds_a_string_constant_naming_program_b():
    names = only_b_names()
    assert names["program id"] == {"PRG-B"} and len(names["level column"]) >= 5 and len(names["calendar label"]) == 12
    assert {"wbs_1", "ipt_1"} <= names["level column"] and "P1" in names["calendar label"]
    assert named_in(ENGINE_DIR) == []


def test_the_scan_sees_a_whole_constant_and_ignores_a_docstring_and_a_comment(tmp_path):
    (tmp_path / "bad.py").write_text('X = "ipt_1"\n', encoding="utf-8")
    (tmp_path / "doc.py").write_text('"""ipt_1 PRG-B"""\n\n\ndef f():\n    """P1"""  # wbs_1\n    return 1\n',
                                     encoding="utf-8")
    (tmp_path / "part.py").write_text('Y = "ipt_1_and_more"\nZ = f"{1}wbs_1"\n', encoding="utf-8")
    assert named_in(tmp_path) == [("bad.py:1", "level column"), ("part.py:2", "level column")], (
        "a whole constant is seen, an f-string's literal piece included; a longer string that contains one is not")
