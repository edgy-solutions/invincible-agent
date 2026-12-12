"""`group_by` and `filter` on a declared STATE row (slice 3 of proposal
`a-deployment-brings-its-own-algorithms-and-an-answer-is-interactive`), through the REAL engine route.

A state row reads the deployment's one contract (`FIN_DATASET_CONTRACT`) as `state_from_rows` does; an
opted-in row groups and filters the rows read, and the state is built per group. The rows are test-local:
a cost-index row (`bcwp`, `acwp`) and a TCPI-like row that also reads `program.bac`. The contracts are
`ev_fixture` plus two dimensions: `region` (constant within a work package) and `shift` (varies within a
package). Three variants: `prog` (no roles: the budget is a program's), `wp` (roles: the budget is one
value per work package), `extra` (roles, and `shift` is a grain key finer than the work package). The
expected figures are summed HERE by hand, with Decimal, and never through engine code.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_group_by_state_rows.py
"""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import grouping, measure_verbs, seed  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent.entities import fiscal_periods  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env, frame_of, token  # noqa: E402,F401
from tests.finance.test_variance_decomposition_over_the_ev_fixture import ROW_URN, Gate  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SAMPLES = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
CONTRACT = REPO / "contracts" / "ev_fixture.yaml"
PROGRAM = seed.PROGRAM_ID
ALLOWED = "alice@example.com"
CPI, CPI_PLAIN, TCPI = "fin_gb3_cpi", "fin_gb3_cpi_plain", "fin_gb3_tcpi"
MODULE = "gb3_cpi_mod"

MODULE_SOURCE = '''from decimal import Decimal
from typing import Optional

VERSION = "1.0.0"


def cpi(*, bcwp: Decimal, acwp: Decimal) -> Optional[Decimal]:
    if acwp <= 0:
        return None
    return bcwp / acwp
'''


# ── the contracts, the rows, the frame ───────────────────────────────────────────────────────

def _sub(text: str, old: str, new: str, count: int = 1) -> str:
    assert text.count(old) == count, old
    return text.replace(old, new)


def contract_text(variant: str, *, earned_additive: bool = True, not_additive: str = "") -> str:
    text = _sub(CONTRACT.read_text(encoding="utf-8"), "contract_id: ev_fixture", f"contract_id: gb3_{variant}")
    text = _sub(text, "columns:  # [format]\n", "columns:  # [format]\n"
                "  - {name: region, type: string, required: false, nullable: false}\n"
                f"  - {{name: shift, type: string, required: {str(variant == 'extra').lower()}, nullable: false}}\n")
    anchor = '{class: "http://invincible-agent/fin#WorkPackage"}}  # [ev_fixture]\n'
    text = _sub(text, anchor, anchor + '  region: {label: "Region", refers_to: attribute}\n'
                                       '  shift: {label: "Shift", refers_to: attribute}\n')
    if not earned_additive:
        not_additive = "bcwp"
    if not_additive:
        # the amount is additive over the period alone: collapsing the work packages is not meaningful
        text, n = re.subn(rf"(name: {not_additive}\b.*?additive_over: )\[[^\]]*\]", r"\g<1>[period]", text,
                          flags=re.S)
        assert n == 1
    if variant == "prog":
        return text
    text = _sub(text, "columns:  # [format]\n", "roles:\n  budget: bac\n  planned: bcws\n  earned: bcwp\n"
                "  actual: acwp\n  program_name: program_name\n\ncolumns:  # [format]\n")
    text = _sub(text, "{name: bac, type: integer, unit: USD, required: false,",
                "{name: bac, type: integer, unit: USD, required: true,")
    text = _sub(text, "{by: work_package, determines: [control_account]}",
                "{by: work_package, determines: [control_account, bac]}")
    if variant == "extra":
        text = _sub(text, "grain: [work_package, period]", "grain: [work_package, period, shift]")
        text = _sub(text, "additive_over: [work_package, period]}",
                    "additive_over: [work_package, period, shift]}", count=3)
    return text


def frame(variant: str = "prog"):
    """The seed's rows, with `region` (per control account), `shift` (alternating by period, so it varies
    within a work package) and `bac` (one value per work package). `extra`: every row twice, one per shift."""
    base = frame_of()
    accounts = sorted(base["control_account"].unique().to_list())
    wps = sorted(base["work_package"].unique().to_list())
    order = {p: i for i, p in enumerate(fiscal_periods())}
    f = base.with_columns(
        pl.col("control_account").replace_strict({c: ("east" if i % 2 == 0 else "west")
                                                  for i, c in enumerate(accounts)}).alias("region"),
        pl.col("period").replace_strict(order).mod(2).replace_strict({0: "day", 1: "night"}).alias("shift"),
        pl.col("work_package").replace_strict({w: 1_000_000 * (i + 1) for i, w in enumerate(wps)}).alias("bac"))
    if variant == "extra":
        return pl.concat([f.with_columns(pl.lit("day").alias("shift")),
                          f.with_columns(pl.lit("night").alias("shift"))])
    return f


def cpi_text(controls: str) -> str:
    text = (SAMPLES / "fin_tcpi.yaml").read_text(encoding="utf-8")
    for old, new in (("measure_id: fin_tcpi", f"measure_id: {CPI if controls else CPI_PLAIN}"),
                     ("verb: finToCompletePerformanceIndex", f"verb: gb3Cost{'A' if controls else 'B'}"),
                     ("name: To-complete performance index (BAC)", "name: Gb3 cost index"),
                     ("state: {bac: program.bac, bcwp: cumulative.bcwp, acwp: cumulative.acwp}",
                      "state: {bcwp: cumulative.bcwp, acwp: cumulative.acwp}"),
                     ("module: agent_fleet.finance_agent.measure_modules.tcpi", f"module: {MODULE}"),
                     ("function: tcpi_bac", "function: cpi"),
                     ("when: BAC <= cumulative ACWP (the budget is spent; no efficiency completes the work within it)",
                      "when: cumulative ACWP <= 0"),
                     ("reason: budget_spent", "reason: nothing_spent"),
                     ("  - to-complete performance index\n  - TCPI\n  - efficiency needed to finish on budget\n",
                      "  - gb3 cost index\n"),
                     ("  - cost performance index\n  - CPI\n  - estimate at completion\n", "  - gb3 other\n")):
        text = _sub(text, old, new)
    return _controls(text, controls)


def tcpi_text(controls: str) -> str:
    text = (SAMPLES / "fin_tcpi.yaml").read_text(encoding="utf-8")
    for old, new in (("measure_id: fin_tcpi", f"measure_id: {TCPI}"),
                     ("verb: finToCompletePerformanceIndex", "verb: gb3Tcpi"),
                     ("  - to-complete performance index\n  - TCPI\n  - efficiency needed to finish on budget\n",
                      "  - gb3 tcpi\n"),
                     ("  - cost performance index\n  - CPI\n  - estimate at completion\n", "  - gb3 other\n")):
        text = _sub(text, old, new)
    return _controls(text, controls)


def _controls(text: str, controls: str) -> str:
    if not controls:
        return text
    return _sub(text, "params: {program_id: {required: true}, window: {required: false}}",
                "params: {program_id: {required: true}, window: {required: false}, " + controls + "}")


OPT = "group_by: {dimensions: declared, max: 2}, filter: {dimensions: declared}"


@pytest.fixture
def build(tmp_path, monkeypatch):
    """`make(...)` installs the contract, the rows and the frame, and returns `post`."""
    stack = []

    def make(variant="prog", *, asset=True, earned_additive=True, not_additive="", controls=OPT):
        monkeypatch.syspath_prepend(str(tmp_path / "mods"))
        (tmp_path / "mods").mkdir(exist_ok=True)
        (tmp_path / "mods" / f"{MODULE}.py").write_text(MODULE_SOURCE, encoding="utf-8", newline="\n")
        cdir = tmp_path / "contracts"
        cdir.mkdir(exist_ok=True)
        (cdir / f"gb3_{variant}.yaml").write_text(contract_text(variant, earned_additive=earned_additive,
                                                                        not_additive=not_additive),
                                                  encoding="utf-8", newline="\n")
        monkeypatch.setenv("DATASET_CONTRACT_DIR", str(cdir))
        overlay = tmp_path / "overlay"
        overlay.mkdir(exist_ok=True)
        for name, text in (("cpi", cpi_text(controls)), ("plain", cpi_text("")), ("tcpi", tcpi_text(controls))):
            (overlay / f"{name}.yaml").write_text(text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(overlay))
        if asset:
            monkeypatch.setenv("FIN_DATASET_URN", ROW_URN)
            monkeypatch.setenv("FIN_DATASET_CONTRACT", f"gb3_{variant}")
            monkeypatch.setenv("FIN_DATASET_BANNER", "SYNTHETIC test asset, not a real program.")
            monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
        rows = engine._load_declared()
        monkeypatch.setattr(engine, "DECLARED", rows)
        for fn in (CPI, CPI_PLAIN, TCPI):
            monkeypatch.setitem(engine.VERB_TO_FN, "mesh:" + rows[fn].verb, fn)
        monkeypatch.setattr(engine, "can_view_program",
                            lambda program, caller_id, **kw: program == PROGRAM and caller_id == ALLOWED)
        monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"PROGRAM_FINANCE"}))
        path = tmp_path / "gb3.parquet"
        frame(variant).write_parquet(path)
        gate = Gate(pl.scan_parquet(path))
        monkeypatch.setattr(engine.asset_inputs, "_load_client", gate.load)
        client = TestClient(engine.app)
        client.__enter__()
        stack.append(client)

        def post(params=None, fn=CPI):
            r = client.post(f"/measure/{fn}", json={"params": {"program_id": PROGRAM, **(params or {})},
                                                    "user_email": ALLOWED},
                            headers={"Authorization": f"Bearer {token(ALLOWED)}"})
            return r.status_code, r.json()
        post.rows = rows
        return post

    yield make
    for c in stack:
        c.__exit__(None, None, None)


# ── the oracle: Decimal sums by hand, NOT the engine ─────────────────────────────────────────

def oracle(variant, *, where=None, bac=False):
    """{period: {bcwp, acwp, bac}} cumulative, over the frame's rows matching `where` ({column: values}).
    `bac`: the program's budget (`prog`), or the sum of one budget per work package of those rows (`wp`)."""
    rows = [r for r in frame(variant).iter_rows(named=True)
            if all(r[c] in v for c, v in (where or {}).items())]
    order = {p: i for i, p in enumerate(fiscal_periods())}
    per: dict[str, list[Decimal]] = {}
    for r in rows:
        acc = per.setdefault(r["period"], [Decimal(0)] * 3)
        for i, c in enumerate(("bcws", "bcwp", "acwp")):
            acc[i] += Decimal(str(r[c]))
    if bac and variant == "prog":
        budget = Decimal(str(rows[0]["program_bac"]))
    else:
        budget = sum((Decimal(b) for b in {r["work_package"]: r["bac"] for r in rows}.values()), Decimal(0))
    out, cum = {}, [Decimal(0)] * 3
    for p in sorted(per, key=order.__getitem__):
        if per[p] == [0, 0, 0]:
            continue
        cum = [a + b for a, b in zip(cum, per[p])]
        out[p] = {"bcwp": cum[1], "acwp": cum[2], "bac": budget}
    return out


def check(rows, expected, keys=("bcwp", "acwp")):
    assert [r["period"] for r in rows] == list(expected)
    for r in rows:
        for k in keys:
            assert Decimal(r["inputs"][k]) == expected[r["period"]][k], (r["period"], k)


def split(rows):
    out: dict[tuple, list] = {}
    for r in rows:
        out.setdefault(tuple(r["group"].items()), []).append(r)
    return out


def values(variant, column):
    return sorted(set(frame(variant)[column].to_list()))


def east(variant="prog"):
    return {"region": ["east"]}


# ── 1. load ──────────────────────────────────────────────────────────────────────────────────

def test_a_state_row_may_opt_in_and_a_seed_row_or_a_variance_row_may_not(build, tmp_path, monkeypatch):
    post = build()
    row = post.rows[CPI]
    assert (row.group_by_max, row.filterable) == (2, True) and post.rows[CPI_PLAIN].controls == ()
    for name in ("seed", "variance"):
        overlay = tmp_path / name
        overlay.mkdir()
        if name == "seed":
            text = cpi_text(OPT).replace("measure_id: fin_gb3_cpi", "measure_id: fin_gb3_seed_row").replace(
                "verb: gb3CostA", "verb: gb3SeedRow").replace(
                "policy:\n", "source: seed\nreason: a test reason\nratified_by: a test\npolicy:\n", 1)
            expected = "group_by/filter on a source: seed row"
        else:
            text = (SAMPLES / "fin_variance_candidates.yaml").read_text(encoding="utf-8").replace(
                "period: {required: true}}", "period: {required: true}, group_by: {dimensions: declared, max: 1}}")
            expected = "only a dataset series row or a state row"
        (overlay / "r.yaml").write_text(text, encoding="utf-8", newline="\n")
        monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(overlay))
        with pytest.raises(ValueError) as ei:
            engine._load_declared()
        assert expected in str(ei.value)
        if name == "seed":
            assert "fin_gb3_seed_row" in str(ei.value)


# ── 2-5. grouping and filtering over the program form ────────────────────────────────────────

def test_group_by_one_dimension_is_one_run_per_group(build):
    post = build()
    status, env = post({"group_by": ["region"]})
    assert status == 200
    parts = split(env["rows"])
    assert list(parts) == [(("region", "east"),), (("region", "west"),)]
    for key, rows in parts.items():
        check(rows, oracle("prog", where={"region": [key[0][1]]}))
        assert all(list(r)[:2] == ["period", "group"] for r in rows)
    assert env["controls"] == {"group_by": ["region"], "filter": []}
    assert [g["dimension"] for g in env["grain"]] == ["period", "region"]
    assert "verdict" not in env and "drill" not in env


def test_group_by_two_dimensions_sorts_groups_by_key_tuple(build):
    post = build()
    status, env = post({"group_by": ["shift", "region"]})
    assert status == 200
    parts = split(env["rows"])
    keys = list(parts)
    assert keys == sorted(keys) and len(keys) == 4
    for key in keys:
        g = dict(key)
        # a group of shift x region holds only that shift's periods
        check(parts[key], oracle("prog", where={"shift": [g["shift"]], "region": [g["region"]]}))
        assert [list(r["group"]) for r in parts[key]][0] == ["shift", "region"]


def test_filter_only_is_one_group_with_no_group_key(build):
    post = build()
    status, env = post({"filter": [{"dimension": "region", "in": ["east"]}]})
    assert status == 200
    assert all("group" not in r for r in env["rows"])
    check(env["rows"], oracle("prog", where=east()))
    assert env["controls"] == {"group_by": [], "filter": [{"dimension": "region", "in": ["east"]}]}
    assert "verdict" in env


def test_group_by_and_filter_together(build):
    post = build()
    status, env = post({"group_by": ["region"], "filter": [{"dimension": "shift", "in": ["day"]}]})
    assert status == 200
    parts = split(env["rows"])
    assert len(parts) == 2
    for key, rows in parts.items():
        check(rows, oracle("prog", where={"region": [key[0][1]], "shift": ["day"]}))


# ── 6-7. the plain request, and a row that opts in to nothing ────────────────────────────────

def test_a_plain_request_on_an_opted_in_row_answers_as_the_row_without_controls(build):
    post = build()
    s1, plain = post(fn=CPI_PLAIN)
    s2, opted = post()
    assert (s1, s2) == (200, 200)
    assert opted["rows"] == plain["rows"] and all("group" not in r for r in opted["rows"])
    assert opted["controls"] == {"group_by": [], "filter": []}
    assert [g["dimension"] for g in opted["grain"]] == ["period"]
    assert "verdict" in opted
    # the control: a row that opted in to nothing keeps today's wire
    assert "grain" not in plain and "controls" not in plain


def test_a_plain_request_on_an_opted_in_row_is_held_to_additivity_too(build):
    # the amounts are additive over `shift` (a grain key finer than the work package): the row answers
    post = build("extra")
    s1, plain = post(fn=CPI_PLAIN)
    s2, opted = post()
    assert (s1, s2) == (200, 200) and opted["rows"] == plain["rows"]
    check(opted["rows"], oracle("extra"))
    # bcwp not additive over the work packages: the plain row answers, the opted-in row's plain request
    # is refused
    post = build("prog", earned_additive=False)
    s1, plain = post(fn=CPI_PLAIN)
    assert s1 == 200
    status, body = post()
    assert status == 422
    assert body["detail"] == {"refused": "not_additive", "keyword": "earned", "column": "bcwp",
                              "over": "work_package"}


# ── 8. refusals ──────────────────────────────────────────────────────────────────────────────

def test_the_refusals_have_the_bodies_of_a_series_row(build, monkeypatch):
    post = build()
    status, body = post({"group_by": ["program_name"]})
    assert (status, body["detail"]) == (422, {"refused": "dimension_not_offered", "param": "group_by"})
    status, body = post({"filter": [{"dimension": "owner", "in": ["x"]}]})
    assert (status, body["detail"]) == (422, {"refused": "dimension_not_offered", "param": "filter"})
    status, body = post({"filter": [{"dimension": "region", "in": ["nowhere"]}]})
    assert (status, body["detail"]) == (422, {"refused": "value_not_offered", "param": "filter"})
    status, body = post({"group_by": ["region", "shift", "control_account"]})
    assert status == 422 and body["detail"]["refused"] == "bad_control"
    monkeypatch.setattr(grouping, "MAX_GROUPS", 2)
    status, body = post({"group_by": ["control_account"]})
    assert (status, body["detail"]) == (422, {"refused": "overlay_input_too_large"})
    # control: under the cap the same request answers
    monkeypatch.setattr(grouping, "MAX_GROUPS", 500)
    assert post({"group_by": ["control_account"]})[0] == 200


@pytest.mark.parametrize("keyword,column", [("planned", "bcws"), ("earned", "bcwp"), ("actual", "acwp")])
def test_an_amount_not_additive_over_what_the_grouping_collapses_is_refused(build, keyword, column):
    post = build("prog", not_additive=column)
    status, body = post({"group_by": ["region"]})
    assert status == 422
    assert body["detail"] == {"refused": "not_additive", "keyword": keyword, "column": column,
                              "over": "work_package"}
    # control: grouping by the key it would collapse collapses nothing
    status, env = post({"group_by": ["work_package"]})
    assert status == 200 and len(split(env["rows"])) == len(values("prog", "work_package"))


# ── 9. the budget ────────────────────────────────────────────────────────────────────────────

def test_a_program_budget_is_one_value_no_group_or_filter_splits(build):
    post = build("prog")
    for params, over in (({"group_by": ["region"]}, "region"),
                         ({"filter": [{"dimension": "shift", "in": ["day"]}]}, "shift"),
                         ({"group_by": ["shift"], "filter": [{"dimension": "region", "in": ["east"]}]}, "shift")):
        status, body = post(params, fn=TCPI)
        assert status == 422, params
        assert body["detail"] == {"refused": "not_additive", "keyword": "bac", "column": "program_bac",
                                  "over": over}
    # control: the plain request answers with the program's budget, and the row that reads none groups
    status, env = post(fn=TCPI)
    assert status == 200
    check(env["rows"], oracle("prog", bac=True), keys=("bac", "bcwp", "acwp"))
    assert post({"group_by": ["region"]}, fn=CPI)[0] == 200


def test_a_work_package_budget_is_summed_over_the_packages_of_a_group(build):
    post = build("wp")
    status, env = post({"group_by": ["region"]}, fn=TCPI)
    assert status == 200
    parts = split(env["rows"])
    assert len(parts) == 2
    for key, rows in parts.items():
        check(rows, oracle("wp", where={"region": [key[0][1]]}, bac=True), keys=("bac", "bcwp", "acwp"))
    # a filter on a dimension constant within a package keeps whole packages
    status, env = post({"filter": [{"dimension": "region", "in": ["east"]}]}, fn=TCPI)
    assert status == 200
    check(env["rows"], oracle("wp", where=east(), bac=True), keys=("bac", "bcwp", "acwp"))
    # the two groups' budgets add up to the program's
    total = oracle("wp", bac=True)
    last = max(total, key=list(fiscal_periods()).index)
    assert sum(Decimal(rows[-1]["inputs"]["bac"]) for rows in parts.values()) == total[last]["bac"]


def test_a_dimension_that_varies_within_a_work_package_refuses_the_budget(build):
    post = build("wp")
    for params, over in (({"group_by": ["shift"]}, "shift"),
                         ({"filter": [{"dimension": "shift", "in": ["day"]}]}, "shift"),
                         ({"group_by": ["region"], "filter": [{"dimension": "shift", "in": ["day"]}]}, "shift")):
        status, body = post(params, fn=TCPI)
        assert status == 422, params
        assert body["detail"] == {"refused": "not_additive", "keyword": "bac", "column": "bac", "over": over}
    # control: the row that reads no budget groups by it
    status, env = post({"group_by": ["shift"]}, fn=CPI)
    assert status == 200
    for key, rows in split(env["rows"]).items():
        check(rows, oracle("wp", where={"shift": [key[0][1]]}))


# ── 10-12 ────────────────────────────────────────────────────────────────────────────────────

def test_with_no_asset_there_is_no_dimension_to_offer(build):
    post = build(asset=False)
    status, body = post({"group_by": ["region"]})
    assert (status, body["detail"]) == (422, {"refused": "dimension_not_offered", "param": "group_by"})
    status, body = post({"filter": [{"dimension": "region", "in": ["east"]}]})
    assert (status, body["detail"]) == (422, {"refused": "dimension_not_offered", "param": "filter"})
    # control: the plain request answers from the seed, with no grain (there is no contract)
    status, env = post()
    assert status == 200 and env["rows"] and "grain" not in env
    assert env["controls"] == {"group_by": [], "filter": []}


def test_a_verdict_is_served_for_one_group_and_not_for_two(build):
    post = build()
    assert "verdict" in post({"group_by": ["region"], "filter": [{"dimension": "region", "in": ["east"]}]})[1]
    assert "verdict" not in post({"group_by": ["region"]})[1]


def test_a_filter_that_leaves_nothing_is_not_in_the_model(build):
    post = build()
    f = frame("prog")
    west_account = f.filter(pl.col("region") == "west")["control_account"][0]
    status, body = post({"filter": [{"dimension": "region", "in": ["east"]},
                                    {"dimension": "control_account", "in": [west_account]}]})
    assert (status, body["detail"]) == (422, {"not_in_model": "the filter leaves no rows of the program"})


def test_an_empty_window_names_the_window_and_an_empty_filter_names_the_filter(tmp_path):
    from agent_fleet.finance_agent import asset_inputs
    from agent_fleet.utils import dataset_contracts
    path = tmp_path / "gb3_prog.yaml"
    path.write_text(contract_text("prog"), encoding="utf-8", newline="\n")
    contract = dataset_contracts.load_contracts(path)["gb3_prog"]
    f = frame("prog")
    held = set(f["period"].to_list())
    empty = [p for p in fiscal_periods() if p not in held][:1]
    assert empty, "the fixture holds every fiscal period; no empty window to ask"
    east = [{"dimension": "region", "in": ["east"]}]

    def refused(periods, filters, group_by=()):
        with pytest.raises(asset_inputs.NotInModel) as info:
            asset_inputs.state_groups(f, PROGRAM, contract, periods=periods, group_by=list(group_by), filters=filters)
        return str(info.value)

    window = f"the asset holds no rows for program {PROGRAM!r} in this window"
    assert refused(empty, []) == window                       # an opted row's plain request
    assert refused(empty, [], ["region"]) == window           # a group_by with no filter
    assert refused(empty, east) == f"the rows the filter keeps hold none for program {PROGRAM!r} in this window"
    # control: the same requests over every period answer
    assert asset_inputs.state_groups(f, PROGRAM, contract, periods=None, group_by=[], filters=[])
    assert asset_inputs.state_groups(f, PROGRAM, contract, periods=None, group_by=["region"], filters=east)
