"""A dataset contract maps engine-fin's standard roles to its own columns (`roles`, 2026-12-01).

The same rows under other names: each shipped contract's asset (the EV fixture's, Program B's six
levels) is served as it is, then with EVERY column renamed to a name that is none of the nine the
engine used to fix, under a contract that declares `roles`. Every answer the engine gives over the
asset is then held to what it gave before, removing only what is the read's own: its provenance, and
the drill values (a value names the mapping it was served under). A level's name is a column's name,
so a lookup that says `level: ca_no` is read back to the column it names, and nothing else.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_the_built_ins_read_the_roles.py
"""
from __future__ import annotations

import copy
import dataclasses
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, drill, lookups  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent.entities import NotInModel  # noqa: E402
from agent_fleet.utils import dataset_contracts  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, ONE, token, world,
)
from tests.finance.test_a_ranked_driver_opens_to_its_rows import served as ranked_world  # noqa: E402,F401
from tests.finance.test_fin_inputs_resolver import CDRL, cdrl_profiles, declared  # noqa: E402,F401

@pytest.fixture
def rw(ranked_world):
    """The two-program world with variance in its rows (the ranked-driver world)."""
    return ranked_world


NINE = {"program_id": "project_code", "program_name": "project_title", "program_bac": "project_budget",
        "control_account": "ca_no", "work_package": "charge_no", "period": "fiscal_month",
        "bcws": "budgeted_cost", "bcwp": "earned_cost", "acwp": "actual_cost"}
ROLES = {"budget": "project_budget", "planned": "budgeted_cost", "earned": "earned_cost",
         "actual": "actual_cost", "program_name": "project_title"}
# not the lookups (asked by name below), the drill read itself, or the one built-in the row keeps on the seed
BUILT_INS = sorted({v["fn"] for v in engine.VERBS} - set(lookups.LOOKUP_FNS) - {drill.DRILL_FN, "fin_funding_status"})
DECLARED_STATE = ("fin_tcpi", "fin_vac_cpi")
STRIP = {"drill", "data_provenance", "data_source", "artifact_id"}  # the id hashes the answer, drill values included


# -- the same contract under other names ----------------------------------------------------------------

def rename_map(raw: dict) -> dict:
    return {c["name"]: NINE.get(c["name"], f"{c['name']}_r") for c in raw["columns"]}


def renamed(raw: dict, ren: dict, contract_id: str, roles=ROLES) -> dict:
    """`raw` with every column renamed by `ren` (wherever the contract names one) and `roles` declared."""
    f = lambda c: ren.get(c, c)  # noqa: E731
    out = copy.deepcopy(raw)
    out["contract_id"] = contract_id
    out["grain"] = [f(c) for c in raw["grain"]]
    out["scope"] = ({**raw["scope"], "column": f(raw["scope"]["column"])} if isinstance(raw["scope"], dict)
                    else f(raw["scope"]))
    if raw.get("dimensions"):
        out["dimensions"] = {f(k): ({**v, "label_column": f(v["label_column"])} if "label_column" in v else dict(v))
                             for k, v in raw["dimensions"].items()}
    out["dependencies"] = [{"by": f(d["by"]), "determines": [f(c) for c in d["determines"]]}
                           for d in raw["dependencies"]]
    out["period"] = {**raw["period"], "column": f(raw["period"]["column"])}
    if "status_period" in raw:
        out["status_period"] = f(raw["status_period"])
    out["hierarchy"] = [f(c) for c in raw["hierarchy"]]
    out["columns"] = []
    for col in raw["columns"]:
        col = dict(col, name=f(col["name"]))
        for key in ("additive_over", "constant_within"):
            if key in col:
                col[key] = [f(c) for c in col[key]]
        out["columns"].append(col)
    out["rules"] = raw.get("rules", {})
    if roles is not None:
        out["roles"] = dict(roles)
    return out


def write_contract(directory: Path, raw: dict) -> dataset_contracts.DatasetContract:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{raw['contract_id']}.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return dataset_contracts.load_contract(raw["contract_id"], directory)


def raw_of(rw) -> dict:
    from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import B_DIR
    base = Path(__file__).resolve().parents[2]
    path = (base / "contracts" if rw.contract.contract_id == "ev_fixture" else B_DIR / "contracts")
    return yaml.safe_load((path / f"{rw.contract.contract_id}.yaml").read_text(encoding="utf-8"))


def serve_renamed(rw, monkeypatch, tmp_path, *, contract_id="renamed", frame=None, roles=ROLES):
    """Re-serve `rw`'s asset under the renamed contract; returns `(contract, inverse)`, the inverse
    mapping each new column name back to the old."""
    raw = raw_of(rw)
    ren = rename_map(raw)
    contract = write_contract(tmp_path / "renamed_contracts", renamed(raw, ren, contract_id, roles))
    assert asset_inputs.contract_problems(contract) == []
    served = (rw.frame if frame is None else frame)
    served = served.rename({c: ren[c] for c in served.columns})
    rw.orig_raw = raw
    if hasattr(rw.gate, "frames"):
        rw.gate.frames = {urn: served for urn in rw.gate.frames}
    else:
        rw.gate.frame = served.lazy()
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path / "renamed_contracts"))
    monkeypatch.setenv("FIN_DATASET_CONTRACT", contract_id)
    return contract, {v: k for k, v in ren.items()}, served


# -- what the engine answers ----------------------------------------------------------------------------

def ask(rw, fn, **extra):
    rw._bearer(ALICE)
    r = rw.client.post(f"/measure/{fn}", headers={"Authorization": f"Bearer {token(ALICE)}"},
                          json={"params": {"program_id": ONE, **extra}, "user_email": ALICE})
    return r.status_code, r.json()


def call(rw, fn, params):
    rw._bearer(ALICE)
    r = rw.client.post(f"/measure/{fn}", headers={"Authorization": f"Bearer {token(ALICE)}"},
                          json={"params": params, "user_email": ALICE})
    return r.status_code, r.json()


def top_element(rw):
    """A member of the hierarchy's top level, by the contract's own declaration."""
    return rw.frame.filter(pl.col(rw.contract.scope) == ONE)[rw.contract.hierarchy[0]][0]


def ensure_status(rw, status="FY26-03"):
    """The status period the data reports through, in rows that carry none (the shipped contract names one)."""
    col = rw.contract.status_column
    if not col or col in rw.frame.columns:
        return
    rw.frame = rw.frame.with_columns(pl.lit(status).alias(col))
    if hasattr(rw.gate, "frames"):
        rw.gate.frames = {urn: rw.frame for urn in rw.gate.frames}
    else:
        rw.gate.frame = rw.frame.lazy()


def gather(rw, cdrl_dir):
    """Every answer the engine gives over the asset, by name; `cdrl_dir` None: no declared measures here."""
    out = {}
    for fn in BUILT_INS:
        extra = {"method": "CPI"} if fn == "fin_eac_calculation" else {}
        out[fn] = ask(rw, fn, **extra)
    for fn in DECLARED_STATE if cdrl_dir is not None else ():
        out[fn] = ask(rw, fn)
    out["fin_calendar_periods"] = ask(rw, "fin_calendar_periods")
    out["fin_hierarchy_children"] = ask(rw, "fin_hierarchy_children", element=top_element(rw))
    for fn in ("fin_performance_indices", "fin_variance_drivers"):
        first, second = [p for p in sorted(rw.frame[rw.contract.period_column].unique())][:2]
        out[f"{fn} windowed"] = ask(rw, fn, window=[second, first])
    for column, cls in asset_inputs.dimension_columns(rw.contract):
        out[f"enumerate {cls}"] = rw.enumerate(cls, ALICE)
        value = rw.values(column, ONE)[0]
        out[f"resolve {cls}"] = rw.resolve(value, cls, ALICE)
    if cdrl_dir is None:
        return out
    r = rw.client.post("/cdrl_export", headers={"Authorization": f"Bearer {token(ALICE)}"},
                          json={"profile": "cdrl_a001_ev_summary_json", "program_id": ONE, "user_email": ALICE})
    assert r.status_code == 200, r.text
    out["cdrl"] = (r.status_code, json.loads((cdrl_dir / r.json()["artifact_filename"]).read_text(encoding="utf-8")))
    return out


def scrub(x, inverse=None):
    """`x` without the read's own fields; a string that is a renamed column read back to its old name."""
    inverse = inverse or {}
    if isinstance(x, dict):
        return {inverse.get(k, k): scrub(v, inverse) for k, v in x.items() if k not in STRIP}
    if isinstance(x, (list, tuple)):
        return [scrub(v, inverse) for v in x]
    if isinstance(x, str):
        return re.sub(r"tkt-\d+", "tkt", inverse.get(x, x))
    return x


def drills(x):
    """Every drill value an answer carries."""
    if isinstance(x, dict):
        return [x["drill"]] if isinstance(x.get("drill"), str) else [] + [d for v in x.values() for d in drills(v)]
    if isinstance(x, (list, tuple)):
        return [d for v in x for d in drills(v)]
    return []


# -- 1. the same rows under other names ----------------------------------------------------------------

def test_1_every_answer_is_the_same_under_other_column_names(rw, monkeypatch, tmp_path, request):
    # the sample overlay's declared measures and CDRL profile name the shipped EV contract; Program B has none
    cdrl_dir = None
    if rw.contract.contract_id == "ev_fixture":
        request.getfixturevalue("declared")
        cdrl_dir = request.getfixturevalue("cdrl_profiles")
    ensure_status(rw)
    before = gather(rw, cdrl_dir)
    assert all(status == 200 for status, _ in (v for v in before.values() if isinstance(v, tuple))), \
        {k: v[0] for k, v in before.items() if isinstance(v, tuple) and v[0] != 200}
    assert before["fin_performance_indices"][1]["rows"], "control: the answers are not empty"
    assert any(drills(before[fn][1]) for fn in ("fin_variance_drivers",)), "control: a built-in served drill values"
    contract, inverse, served = serve_renamed(rw, monkeypatch, tmp_path)
    assert not set(served.columns) & set(NINE), "control: no column is any of the nine"
    rw.contract, rw.frame = contract, served
    after = gather(rw, cdrl_dir)
    assert set(before) == set(after)
    for name in before:
        assert scrub(after[name], inverse) == scrub(before[name]), name
    # and the renamed contract is what answered: the old contract no longer fits the served rows
    assert asset_inputs.column_map(contract).planned == "budgeted_cost"


def test_1_a_drill_value_served_under_the_renamed_contract_opens_to_rows_with_the_renamed_columns(
        rw, monkeypatch, tmp_path):
    contract, inverse, served = serve_renamed(rw, monkeypatch, tmp_path)
    rw.contract, rw.frame = contract, served
    for level in ("control_account", "work_package"):
        status, env = ask(rw, "fin_variance_drivers", level=level)
        assert status == 200, env
        value = env["rows"][0]["drill"]
        assert drill.decode(value)["params"]["mapping"] == asset_inputs.mapping_fingerprint(contract)
        got, page = call(rw, drill.DRILL_FN, {"drill": value, "offset": 0, "limit": 5})
        assert got == 200, page
        rows = page["rows"]
        assert rows and page["total_count"] == env["rows"][0]["row_count"]
        column = asset_inputs.level_column(contract, level)
        assert set(rows[0]) >= {column, "budgeted_cost", "earned_cost", "actual_cost", "fiscal_month"}
        assert not set(rows[0]) & {"bcws", "bcwp", "acwp", "period", "control_account", "work_package"}
        assert {r[column] for r in rows} == {str(env["rows"][0]["entity_id"])}


# -- 2. Program B's depth under other names ------------------------------------------------------------

def test_2_program_bs_depth_renamed_answers_ranks_opens_and_walks(rw, monkeypatch, tmp_path):
    if rw.contract.contract_id != "program_b":
        pytest.skip("Program B's six levels")
    contract, inverse, served = serve_renamed(rw, monkeypatch, tmp_path)
    rw.contract, rw.frame = contract, served
    assert [r for _, r in asset_inputs.hierarchy_levels(contract)] == [
        "wbs", "wbs", "wbs", "wbs", "control_account", "work_package"]
    status, env = ask(rw, "fin_variance_drivers", level="work_package")
    assert status == 200 and env["rows"]
    got, page = call(rw, drill.DRILL_FN, {"drill": env["rows"][0]["drill"], "offset": 0, "limit": 3})
    assert got == 200 and page["rows"]
    # the lookup walks the depth: top level down to the work packages, by the renamed columns
    status, body = ask(rw, "fin_hierarchy_children", element=top_element(rw), depth=9)
    assert status == 200, body
    roles, node = [], body
    while node.get("children"):
        node = node["children"][0]
        roles.append(node["role"])
    assert roles[-1] == "work_package" and "control_account" in roles
    assert body["level"] == contract.hierarchy[0]


# -- 3. the work-package budget form -------------------------------------------------------------------

def _wp_contract(tmp_path, *, budget_by: str):
    """A small contract: program, hierarchy (ca, wp), period, one budget per `budget_by`."""
    deps = [{"by": "prj", "determines": ["title"] + (["bud"] if budget_by == "program" else [])},
            {"by": "wp", "determines": ["ca"] + (["bud"] if budget_by == "work_package" else [])}]
    col = lambda n, t="string", **k: {"name": n, "type": t, "required": True, "nullable": False, **k}  # noqa: E731
    over = {"additive_over": ["wp", "per"]}
    raw = {"contract_id": f"small_{budget_by}", "grain": ["wp", "per"], "scope": "prj", "dependencies": deps,
           "period": {"column": "per", "calendar": "us_federal_fy26"}, "hierarchy": ["ca", "wp"],
           "columns": [col("prj"), col("title"), col("ca"), col("wp"), col("per"), col("bud", "numeric"),
                       col("p", "numeric", **over), col("e", "numeric", **over), col("a", "numeric", **over)],
           "roles": {"budget": "bud", "planned": "p", "earned": "e", "actual": "a", "program_name": "title"}}
    return write_contract(tmp_path, raw)


def _small_rows(by_program: bool):
    """Three work packages (budgets 100, 200, 400); W1 reports in P1, P2; W2 in P2; W3 in P3."""
    cal = [p for p in __import__("agent_fleet.finance_agent.fiscal_calendar", fromlist=["x"])
           .calendar_for("us_federal_fy26").labels][:3]
    rows = []
    for wp, ca, bud, periods in (("W1", "C1", 100, cal[:2]), ("W2", "C1", 200, cal[1:2]), ("W3", "C2", 400, cal[2:])):
        for per in periods:
            rows.append({"prj": "PX", "title": "Px", "ca": ca, "wp": wp, "per": per,
                         "bud": 700 if by_program else bud, "p": 1.0, "e": 1.0, "a": 1.0})
    return pl.DataFrame(rows), cal


def test_3_the_work_package_form_sums_every_packages_budget_whatever_the_window(tmp_path):
    contract = _wp_contract(tmp_path, budget_by="work_package")
    assert asset_inputs.contract_problems(contract) == [] and asset_inputs.budget_form(contract) == "work_package"
    df, cal = _small_rows(by_program=False)
    whole = asset_inputs.state_from_rows(df, "PX", contract)
    assert whole.programs[0].bac == 700
    # the window leaves W2 and W3 with nothing in it; the budget still counts them
    one = asset_inputs.state_from_rows(df, "PX", contract, periods=[cal[0]])
    assert one.programs[0].bac == 700
    assert {f.wp_id for f in one.facts} == {"W1"} and one.frame.height == 1
    # a narrowed state's budget is its account's, before the window
    narrowed = asset_inputs.state_from_rows(df, "PX", contract, account=("C1",), periods=[cal[0]])
    assert narrowed.programs[0].bac == 300
    assert {f.wp_id for f in narrowed.facts} == {"W1"}
    other = asset_inputs.state_from_rows(df, "PX", contract, account=("C2",))
    assert other.programs[0].bac == 400
    # WorkPackage.bac stays None in both forms
    assert all(w.bac is None for w in whole.work_packages)
    with pytest.raises(NotInModel):
        asset_inputs.state_from_rows(df, "PX", contract, account=("C2",), periods=[cal[0]])


def test_3_control_the_program_form_reads_the_first_budget(tmp_path):
    contract = _wp_contract(tmp_path, budget_by="program")
    assert asset_inputs.contract_problems(contract) == [] and asset_inputs.budget_form(contract) == "program"
    df, cal = _small_rows(by_program=True)
    assert asset_inputs.state_from_rows(df, "PX", contract).programs[0].bac == 700
    assert asset_inputs.state_from_rows(df, "PX", contract, periods=[cal[0]]).programs[0].bac == 700
    assert asset_inputs.state_from_rows(df, "PX", contract, account=("C2",)).programs[0].bac == 700


def test_3_the_read_takes_every_period_in_the_work_package_form_only(tmp_path):
    def read(df):
        return lambda urn: df.lazy()

    for by, filtered in (("work_package", False), ("program", True)):
        contract = _wp_contract(tmp_path, budget_by=by)
        df, cal = _small_rows(by_program=(by == "program"))
        got = asset_inputs.read_rows(read(df), "urn", "PX", [cal[0]], contract)
        assert (got.height == 1) is filtered, by
        assert asset_inputs.window_rows(got, contract, [cal[0]]).height == 1
        assert asset_inputs.window_rows(got, contract, None) is got


def test_3_a_budget_on_neither_the_program_nor_the_work_package_is_refused(tmp_path):
    contract = _wp_contract(tmp_path, budget_by="work_package")
    loose = dataclasses.replace(contract, dependencies=tuple(
        (by, tuple(c for c in cols if c != "bud")) for by, cols in contract.dependencies))
    assert asset_inputs.budget_form(loose) is None
    assert any("determined by the scope 'prj' or by the work package 'wp'" in p
               for p in asset_inputs.contract_problems(loose))


# -- 4. a value served under one mapping opens only under it -------------------------------------------

def test_4_a_value_opens_under_its_mapping_and_is_stale_under_another(rw, monkeypatch, tmp_path):
    contract, inverse, served = serve_renamed(rw, monkeypatch, tmp_path)
    rw.contract, rw.frame = contract, served
    status, env = ask(rw, "fin_variance_drivers", level="control_account")
    assert status == 200, env
    value = env["rows"][0]["drill"]
    assert call(rw, drill.DRILL_FN, {"drill": value, "offset": 0, "limit": 3})[0] == 200
    # control: the same mapping under another contract id (and file) opens
    same = write_contract(tmp_path / "same", renamed(rw.orig_raw, rename_map(rw.orig_raw), "renamed_again"))
    assert asset_inputs.mapping_fingerprint(same) == asset_inputs.mapping_fingerprint(contract)
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path / "same"))
    monkeypatch.setenv("FIN_DATASET_CONTRACT", "renamed_again")
    assert call(rw, drill.DRILL_FN, {"drill": value, "offset": 0, "limit": 3})[0] == 200
    # the contract now maps the control account level to ANOTHER column holding the same names
    ca = contract.hierarchy[-2]
    alt = f"{ca}_alt"
    other_raw = renamed(rw.orig_raw, rename_map(rw.orig_raw), "remapped")
    other_raw["hierarchy"] = [alt if c == ca else c for c in other_raw["hierarchy"]]
    other_raw["dimensions"] = {(alt if k == ca else k): v for k, v in other_raw.get("dimensions", {}).items()} or None
    if other_raw["dimensions"] is None:
        del other_raw["dimensions"]
    other_raw["columns"] = other_raw["columns"] + [{"name": alt, "type": "string", "required": True,
                                                    "nullable": False}]
    for dep in other_raw["dependencies"]:
        if dep["by"] == contract.hierarchy[-1]:
            dep["determines"] = [alt if c == ca else c for c in dep["determines"]]
    remapped = write_contract(tmp_path / "remapped", other_raw)
    assert asset_inputs.contract_problems(remapped) == []
    assert asset_inputs.mapping_fingerprint(remapped) != asset_inputs.mapping_fingerprint(contract)
    rw.gate.frames = {urn: served.with_columns(pl.col(ca).alias(alt)) for urn in rw.gate.frames}
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path / "remapped"))
    monkeypatch.setenv("FIN_DATASET_CONTRACT", "remapped")
    asked = len(rw.gate.asked)
    got, body = call(rw, drill.DRILL_FN, {"drill": value, "offset": 0, "limit": 3})
    assert (got, body["detail"]["error"]) == (409, "drill_stale")
    assert len(rw.gate.asked) == asked, "refused before any read"


# -- 5. every refusal, with its control ----------------------------------------------------------------

@pytest.fixture
def raw_ev():
    base = Path(__file__).resolve().parents[2]
    raw = yaml.safe_load((base / "contracts" / "ev_fixture.yaml").read_text(encoding="utf-8"))
    out = renamed(raw, rename_map(raw), "refusals")
    out["columns"].append({"name": "spare", "type": "string", "required": True, "nullable": False})
    return out


def problems_of(raw, tmp_path):
    return asset_inputs.contract_problems(write_contract(tmp_path / "r", raw))


def column(raw, name):
    return next(c for c in raw["columns"] if c["name"] == name)


def test_5_the_unmutated_contract_is_the_control(raw_ev, tmp_path):
    assert problems_of(raw_ev, tmp_path) == []


def _drop_dep(raw, by, col):
    for d in raw["dependencies"]:
        if d["by"] == by:
            d["determines"] = [c for c in d["determines"] if c != col]


def _scope_none(raw):
    raw["scope"] = "none"
    raw.pop("status_period", None)
    raw["dependencies"] = []
    raw["hierarchy"] = None


REFUSALS = {
    "a word that is not a role": (lambda r: r["roles"].update(foo="spare"),
                                  "names 'foo', which is not a role; the roles are budget, planned, earned, actual, program_name"),
    "required role missing": (lambda r: r["roles"].pop("earned"),
                              "does not name the required role(s): earned"),
    "two required roles missing": (lambda r: [r["roles"].pop("earned"), r["roles"].pop("actual")],
                                   "does not name the required role(s): earned, actual"),
    "scope none": (_scope_none, "`scope: none`; a program is the scope"),
    "no period column": (lambda r: [r["dimensions"].update(fiscal_month={"label": "Month", "refers_to": "attribute"}),
                                      r["period"].pop("column")], "declares no `period.column`"),
    "no hierarchy": (lambda r: r.pop("hierarchy"), "declares no `hierarchy`"),
    "a budget typed string": (lambda r: column(r, "project_budget").update(type="string"),
                              "does not type column(s) as numbers: project_budget"),
    "an amount typed string": (lambda r: column(r, "earned_cost").update(type="string"),
                               "does not type column(s) as numbers: earned_cost"),
    "a program name typed numeric": (lambda r: column(r, "project_title").update(type="numeric"),
                                     "does not type column(s) as string: project_title"),
    "an amount not required": (lambda r: column(r, "actual_cost").update(required=False),
                               "does not require column(s) the read needs: actual_cost"),
    "an amount nullable": (lambda r: column(r, "budgeted_cost").update(nullable=True),
                           "does not declare column(s) nullable: false"),
    "an amount cumulative over the period only": (
        lambda r: column(r, "earned_cost").update(additive_over=["charge_no"]),
        "earned column 'earned_cost' is not declared `additive_over` 'charge_no' and 'fiscal_month'; "
        "a cumulative column would be summed twice"),
    "an amount with no additive_over": (
        lambda r: column(r, "actual_cost").pop("additive_over"), "actual column 'actual_cost' is not declared"),
    "an amount cumulative over the work package only": (
        lambda r: column(r, "budgeted_cost").update(additive_over=["fiscal_month"]),
        "planned column 'budgeted_cost' is not declared"),
    "a grain without the period": (lambda r: r.update(grain=["charge_no"]), "grain is not one row per"),
    "a grain with a column outside the hierarchy": (
        lambda r: [r.update(grain=["charge_no", "fiscal_month", "spare"]),
                   r["dimensions"].update(spare={"label": "Spare", "refers_to": "attribute"})],
        "is not declared `additive_over` the extra key 'spare'"),
    "a program name the scope does not determine": (lambda r: _drop_dep(r, "project_code", "project_title"),
                                                    "does not declare project_title determined by project_code"),
    "a budget determined by neither": (lambda r: _drop_dep(r, "project_code", "project_budget"),
                                       "does not declare the budget column 'project_budget' determined by"),
    "a column in two roles": (lambda r: r["roles"].update(program_name="project_code"),
                              "plays two roles, program and program_name"),
}


@pytest.mark.parametrize("what", sorted(REFUSALS))
def test_5_each_refusal_names_what_is_wrong(raw_ev, tmp_path, what):
    mutate, wanted = REFUSALS[what]
    assert problems_of(raw_ev, tmp_path / "control") == [], "control"
    mutate(raw_ev)
    problems = problems_of(raw_ev, tmp_path / "refused")
    assert any(wanted in p for p in problems), (what, problems)


@pytest.mark.parametrize("word, home", [
    ("program", "scope"), ("program_id", "scope"), ("scope", "scope"), ("period", "period.column"),
    ("control_account", "hierarchy"), ("work_package", "hierarchy"), ("wbs", "hierarchy")])
def test_5_a_word_with_another_home_is_refused_by_its_home(raw_ev, tmp_path, word, home):
    assert problems_of(raw_ev, tmp_path / "control") == [], "control"
    raw_ev["roles"][word] = "spare"
    assert any(f"names {word!r}; its column is declared by `{home}`" in p
               for p in problems_of(raw_ev, tmp_path / "refused"))
    assert not any("which is not a role" in p for p in problems_of(raw_ev, tmp_path / "refused"))


def test_5_a_control_account_the_work_package_does_not_determine_is_refused(raw_ev, tmp_path):
    contract = write_contract(tmp_path, raw_ev)
    assert asset_inputs.contract_problems(contract) == [], "control"
    loose = dataclasses.replace(contract, dependencies=tuple(
        (by, tuple(c for c in cols if c != "ca_no")) for by, cols in contract.dependencies))
    assert any("does not declare ca_no determined by charge_no" in p for p in asset_inputs.contract_problems(loose))


def test_5_a_key_with_an_extra_column_is_refused_under_roles_unless_declared_additive(raw_ev, tmp_path):
    # The version column is admitted to the grain (a built-in reads one version); any OTHER extra
    # grain column is an extra key, refused unless the amounts are declared additive over it.
    # The column here is not the version dimension.
    assert problems_of(raw_ev, tmp_path / "control") == [], "control"
    raw_ev["columns"].append({"name": "ver", "type": "string", "required": True, "nullable": False})
    raw_ev["grain"] = [*raw_ev["grain"], "ver"]
    raw_ev.setdefault("dimensions", {})["ver"] = {"label": "Ver", "refers_to": "attribute"}
    assert any("is not declared `additive_over` the extra key 'ver'" in p
               for p in problems_of(raw_ev, tmp_path / "refused"))


def test_5_the_generic_checks_hold_under_roles(raw_ev, tmp_path):
    assert problems_of(raw_ev, tmp_path / "control") == [], "control"
    raw_ev["dimensions"][next(iter(raw_ev["dimensions"]))]["refers_to"] = {"class": "https://example.org/NoSuchClass"}
    assert any("does not resolve" in p for p in problems_of(raw_ev, tmp_path / "refused"))


def test_5_a_contract_without_roles_keeps_its_nine_names_and_its_old_messages(tmp_path):
    base = Path(__file__).resolve().parents[2]
    raw = yaml.safe_load((base / "contracts" / "ev_fixture.yaml").read_text(encoding="utf-8"))
    contract = dataset_contracts.load_contract("ev_fixture", base / "contracts")
    assert contract.roles is None
    assert asset_inputs.column_map(contract) == asset_inputs.ColumnMap(
        "program_id", "program_name", "program_bac", "bcws", "bcwp", "acwp", "control_account",
        "work_package", "period")
    assert asset_inputs.state_columns(contract) == asset_inputs.COLUMNS
    assert asset_inputs.budget_form(contract) == "program"
    assert asset_inputs.contract_problems(contract) == []
    _drop_dep(raw, "program_id", "program_name")
    raw["contract_id"] = "legacy_loose"
    assert asset_inputs.contract_problems(write_contract(tmp_path, raw)) == [
        "contract 'legacy_loose' does not declare program_name determined by program_id"]


def test_5_the_fingerprint_is_sixteen_hex_and_follows_the_map(raw_ev, tmp_path):
    a = write_contract(tmp_path / "a", raw_ev)
    fp = asset_inputs.mapping_fingerprint(a)
    assert re.fullmatch(r"[0-9a-f]{16}", fp)
    raw_ev["contract_id"] = "refusals_b"
    assert asset_inputs.mapping_fingerprint(write_contract(tmp_path / "b", raw_ev)) == fp
    raw_ev["roles"]["planned"], raw_ev["roles"]["earned"] = raw_ev["roles"]["earned"], raw_ev["roles"]["planned"]
    assert asset_inputs.mapping_fingerprint(write_contract(tmp_path / "c", raw_ev)) != fp


# -- 6. a program's name is read from its column, or is its id ------------------------------------------
# Program C's contract maps `program_name` to `project_title`, a column that is no program's id; its CSV is
# the oracle, read with `csv` (nothing from the engine). The same rows are then served under a contract
# with no `program_name` role.

from tests.finance import test_program_c_answers_every_function as pc  # noqa: E402
from tests.finance.test_program_c_answers_every_function import cw  # noqa: E402,F401
from tests.finance.test_fin_inputs_resolver import _clean_env  # noqa: E402,F401

NAMED_ANSWERS = (("fin_eac_calculation", {"method": "CPI", "version": "BASELINE"}),
                 ("fin_eac_comparison", {"version": "BASELINE"}))


def _titles_by_project() -> dict:
    """Each project's title, from the CSV: one title a project, and none of them is a project's id."""
    titles: dict = {}
    for r in pc.csv_rows():
        titles.setdefault(r["project"], set()).add(r["project_title"])
    assert all(len(t) == 1 for t in titles.values()), titles
    return {p: next(iter(t)) for p, t in titles.items()}


def _names_of(body) -> set:
    return {r["program_name"] for r in body["rows"]}


@pytest.mark.parametrize("fn,extra", NAMED_ANSWERS, ids=[f for f, _ in NAMED_ANSWERS])
@pytest.mark.parametrize("project", pc.PROJECTS)
def test_6_a_programs_name_is_the_value_in_the_column_the_contract_maps(cw, fn, extra, project):
    titles = _titles_by_project()
    assert titles[project] != project, "control: the title is not the id"
    assert asset_inputs.column_map(asset_inputs.dataset_contract()).program_name == "project_title"
    status, body = cw.ask(fn, project, **extra)
    assert status == 200, body
    assert _names_of(body) == {titles[project]}


@pytest.mark.parametrize("fn,extra", NAMED_ANSWERS, ids=[f for f, _ in NAMED_ANSWERS])
@pytest.mark.parametrize("project", pc.PROJECTS)
def test_6_with_no_program_name_role_the_program_is_named_by_its_id(cw, monkeypatch, tmp_path, fn, extra, project):
    raw = yaml.safe_load((pc.C_DIR / "contracts" / "program_c.yaml").read_text(encoding="utf-8"))
    del raw["roles"]["program_name"]
    contract = write_contract(tmp_path / "no_name_contracts", raw)
    assert asset_inputs.contract_problems(contract) == []
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path / "no_name_contracts"))
    assert asset_inputs.column_map(asset_inputs.dataset_contract()).program_name is None
    status, body = cw.ask(fn, project, **extra)
    assert status == 200, body
    names = _names_of(body)
    assert names == {project} and all(names), names
    assert names != {_titles_by_project()[project]}, "control: the column was not read"


def test_6_the_state_read_names_the_mapped_program_name_column(cw):
    """A read names the column its contract maps `program_name` to. The contract check
    (`contract_problems`) already refuses a mapped column the contract does not require, so a deployment
    cannot show the omission through a request: the names a read selects are held directly."""
    contract = asset_inputs.dataset_contract()
    names = asset_inputs.state_columns(contract)
    assert asset_inputs.column_map(contract).program_name == "project_title"
    assert "project_title" in names
