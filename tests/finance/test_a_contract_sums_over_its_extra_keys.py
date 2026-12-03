"""A contract may declare extra keys its amounts are additive over; the built-ins sum over them (2026-12-02).

The architect's ruling (Q2): "A contract may declare extra keys the amounts are additive over. The built-ins
sum over them. Amounts not declared additive over a key are refused as today, never summed silently."

The data is program C (`tests/fixtures/fin_program_c/`) SPLIT: a copy, built in `tmp_path`, whose CSV holds
two rows where C holds one, on a new key column `cost_element` (`labor`, `material`). Each amount is split
into two parts that sum exactly to the original; every other column is copied. The contract adds
`cost_element` to its key, as a required non-null string, and to each amount's `additive_over`.

The claim: every function `test_program_c_answers_every_function.py` covers answers the split copy as it
answers C itself, in every amount, ranking, label and percent. The payloads are compared with the keys
`ASIDE` set aside (they name the finer rows, on purpose: see there). The drill opens to the finer rows.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
from contextlib import contextmanager
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, drill, fiscal_calendar  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.utils import dataset_contracts as contracts  # noqa: E402
from tests.finance import test_program_c_answers_every_function as base  # noqa: E402

C_DIR = base.C_DIR
URN, ALDER, BIRCH, ALICE, BOB = base.URN, base.ALDER, base.BIRCH, base.ALICE, base.BOB
KEY = "cost_element"
PARTS = ("labor", "material")
AMOUNTS = ("pv_usd", "ev_usd", "ac_usd")
ROLE_OF = {"pv_usd": "planned", "ev_usd": "earned", "ac_usd": "actual"}
CENT = Decimal("0.01")

#: Set aside when a payload over the split copy is compared with the payload over C. Each names the FINER
#: rows, or an identity derived from them, and so differs by design:
#:   row_count          the count of rows an amount opened to (twice C's: the finer rows)
#:   drill              the opaque drill value (it carries the row identity and the as-of read it counts)
#:   artifact_id        content-addressed over the rows of the answer, which carry the two above
ASIDE = frozenset({"row_count", "drill", "artifact_id"})


# -- the split copy --------------------------------------------------------------------------------------

def _fmt(d: Decimal) -> str:
    return format(d.quantize(CENT), "f")


def split_rows(rows: list[dict]) -> list[dict]:
    """Every row of `rows` as two, `labor` and `material`: each amount's first part is the amount x 3/5 to
    the amount's own places (half up), the second is the rest, so the two sum to the original exactly."""
    out = []
    for r in rows:
        first = {c: (Decimal(r[c]) * 3 / 5).quantize(CENT, rounding=ROUND_HALF_UP) for c in AMOUNTS}
        for name in PARTS:
            part = dict(r)
            part[KEY] = name
            for c in AMOUNTS:
                whole = Decimal(r[c])
                part[c] = _fmt(first[c] if name == PARTS[0] else whole - first[c])
            out.append(part)
    return out


def write_split(dest: Path, *, budget_bump: tuple[str, str] | None = None) -> Path:
    """A copy of program C's fixture folder at `dest` whose CSV is split and whose contract declares the key.
    `budget_bump=(task, element)` adds 1 to that task's budget on that element's rows only: a package whose
    budget differs between its two rows."""
    shutil.copytree(C_DIR, dest, ignore=shutil.ignore_patterns("__pycache__", "make_program_c.py"))
    with (C_DIR / "program_c.csv").open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        head = list(reader.fieldnames)
        rows = list(reader)
    out = split_rows(rows)
    if budget_bump:
        task, element = budget_bump
        for r in out:
            if r["task_code"] == task and r[KEY] == element:
                r["task_budget"] = _fmt(Decimal(r["task_budget"]) + 1)
    at = head.index("scenario") + 1
    head = head[:at] + [KEY] + head[at:]
    with (dest / "program_c.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=head, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    path = dest / "contracts" / "program_c.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    path.write_text(yaml.safe_dump(declare_key(raw), sort_keys=False), encoding="utf-8")
    return dest


def declare_key(raw: dict, *, skip_amount: str | None = None, nullable: bool = False) -> dict:
    """The contract `raw` with `cost_element` in its key, a required string column, and in each amount's
    `additive_over` (but `skip_amount`'s)."""
    raw = json.loads(json.dumps(raw))
    raw["grain"] = [*raw["grain"], KEY]
    for col in raw["columns"]:
        if col["name"] in AMOUNTS and col["name"] != skip_amount:
            col["additive_over"] = [*col["additive_over"], KEY]
    raw["columns"].append({"name": KEY, "type": "string", "required": True, "nullable": nullable})
    return raw


def frame_of(dest: Path):
    strings = ["project", "project_title", "org_unit", "cost_account", "task_code", "acct_period", "scenario",
               "vendor", "note", KEY]
    over = {**{c: pl.Utf8 for c in strings}, **{c: pl.Float64 for c in (*AMOUNTS, "task_budget")}}
    cols = pl.read_csv(dest / "program_c.csv", n_rows=0).columns
    return pl.read_csv(dest / "program_c.csv", schema_overrides={c: t for c, t in over.items() if c in cols})


# -- the engine, served over one folder --------------------------------------------------------------------

@contextmanager
def serve(dest: Path, mp, scratch: Path):
    """What `test_program_c_answers_every_function.cw` does, over the folder `dest`."""
    reader = base.Reader(frame_of(dest))
    mp.setattr(engine.asset_inputs, "_load_client", reader.load)
    mp.setattr(engine, "can_view_program", lambda program, caller_id, **kw: base._members(program, caller_id))
    mp.setattr(engine, "entitled_domains", lambda user_id, **kw: frozenset({"PROGRAM_FINANCE"}))
    for k, v in (("FIN_DATASET_URN", URN), ("FIN_DATASET_BANNER", "NOTIONAL program C fixture, not a real program."),
                 ("FIN_DATASET_CONTRACT", "program_c"), ("DATASET_CONTRACT_DIR", str(dest / "contracts")),
                 ("CENTRAL_GATEWAY_URL", "http://gateway.test"),
                 ("FIN_CALENDAR_OVERLAY_DIRS", str(dest / "fin_calendar")),
                 ("FIN_VARIANCE_SELECTION_OVERLAY_DIRS", str(dest / "fin_variance_selection")),
                 ("MEASURE_VERB_OVERLAY_DIRS", str(dest / "measure_verbs"))):
        mp.setenv(k, v)
    fiscal_calendar._cache.clear()
    rows = engine._load_declared()
    mp.setattr(engine, "DECLARED", rows)
    builtins = (engine.measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in engine.VERBS])
    mp.setattr(engine, "SOURCES", {r.measure_id: r for r in engine.measure_verbs.load_measure_sources(
        builtins=builtins)})
    for r in rows.values():
        mp.setitem(engine.VERB_TO_FN, "mesh:" + r.verb, r.measure_id)

    def bearer(who):
        mp.setattr(engine, "_current_caller", lambda: base._Who(who) if who else None)

    try:
        with TestClient(engine.app) as client:
            yield base.World(client, reader, bearer, scratch)
    finally:
        fiscal_calendar._cache.clear()


def _search(w, route, body, who):
    w._bearer(who)
    r = w.client.post(route, json={**body, "user_email": who},
                      headers={"Authorization": f"Bearer {base.token(who)}"})
    return r.status_code, r.json()


def collect(w) -> dict:
    """Every function program C's test covers, asked over its grid: `{(fn, args): (status, body)}`."""
    out = {}

    def put(fn, project, **params):
        key = (fn, project, json.dumps(params, sort_keys=True))
        out[key] = w.ask(fn, project, **params)

    for project in base.PROJECTS:
        put("fin_variance_analysis", project)  # the default version
        put("fin_calendar_periods", project)
        put("fin_hierarchy_children", project, element=project, depth=3)
        for version in base.SCENARIOS:
            put("fin_c_flow_cv", project, version=version)
            for wk, window in base.WINDOWS.items():
                args = base._args(version, window)
                for kind in ("cost", "schedule"):
                    put("fin_variance_analysis", project, variance_kind=kind, **args)
                    for level in ("control_account", "work_package"):
                        put("fin_variance_drivers", project, level=level, variance_kind=kind, top_n=5, **args)
                for method in base.METHODS:
                    put("fin_eac_calculation", project, method=method, **args)
                for fn in ("fin_eac_comparison", "fin_performance_indices", "fin_burn_rate", "fin_tcpi",
                           "fin_vac_cpi"):
                    put(fn, project, **args)
    for version in base.SCENARIOS:  # Alder alone declares a variance selection
        put("fin_c_candidates", ALDER, version=version, period=base.CANDIDATE_PERIOD)
    for version in base.SCENARIOS:  # a ranked work package opens to its rows: what it opens to, summed
        status, body = w.ask("fin_variance_drivers", ALDER, level="work_package", top_n=3, version=version,
                             window=base.WIN10)
        assert status == 200, body
        shown, tail = base._ranked_and_tail(body["rows"])
        opened = []
        # the ranked packages, then each one the cut withheld, then the remainder row itself
        for name, row in [(r["entity_id"], r) for r in [*shown, *tail["members"]]] + [("other", tail)]:
            status, page = w.call(drill.DRILL_FN, {"drill": row["drill"], "offset": 0, "limit": 500}, ALICE)
            assert status == 200, page
            net = sum((Decimal(str(r["ev_usd"])) - Decimal(str(r["ac_usd"])) for r in page["rows"]), Decimal(0))
            opened.append({"entity_id": name, "net": str(net), "row_count": page["total_count"]})
        out[("fin_drill_rows", ALDER, version)] = (200, {"opened": opened})
    seed = engine.STATE.programs[0].program_id
    out[("fin_funding_status", seed, "{}")] = w.call("fin_funding_status", {"program_id": seed}, base.ALICE)
    for cls in base.DIMENSIONS.values():
        for who, mine in ((base.ALICE, "ACCT-AL-2"), (base.BOB, "ACCT-BI-2")):
            out[("resolve_instance", who, cls)] = _search(
                w, "/resolve_instance", {"identifier": mine, "class_uri": cls}, who)
            out[("enumerate_instances", who, cls)] = _search(
                w, "/enumerate_instances", {"class_uri": cls, "limit": 10_000}, who)
    return out


@pytest.fixture(scope="module")
def worlds(tmp_path_factory):
    """program C's answers, and the split copy's, each asked once."""
    root = tmp_path_factory.mktemp("xkeys")
    split = write_split(root / "split")
    result = {}
    with pytest.MonkeyPatch.context() as mp:
        for name, dest in (("c", C_DIR), ("split", split)):
            with serve(dest, mp, root) as w:
                result[name] = collect(w)
    result["dir"] = split
    return result


def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in ASIDE}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


# -- the split copy ----------------------------------------------------------------------------------------

def test_the_split_has_twice_the_rows_and_no_key_below_the_old_grain_is_unique(tmp_path):
    split = write_split(tmp_path / "split")
    c = pl.read_csv(C_DIR / "program_c.csv")
    s = pl.read_csv(split / "program_c.csv")
    old = ["task_code", "acct_period", "scenario"]
    assert s.height == 2 * c.height > 0
    assert s.select(old).is_duplicated().all(), "control: no (task, period, version) is unique in the split"
    assert not s.select([*old, KEY]).is_duplicated().any()
    for col in AMOUNTS:  # each amount's two parts sum exactly to the original
        got = {(r["task_code"], r["acct_period"], r["scenario"], r["project"]): Decimal(0)
               for r in s.iter_rows(named=True)}
        for r in s.iter_rows(named=True):
            got[(r["task_code"], r["acct_period"], r["scenario"], r["project"])] += Decimal(str(r[col]))
        want = {(r["task_code"], r["acct_period"], r["scenario"], r["project"]): Decimal(str(r[col]))
                for r in c.iter_rows(named=True)}
        assert got == want, col


def test_the_split_contract_loads_with_no_problem(tmp_path):
    split = write_split(tmp_path / "split")
    contract = contracts.load_contracts(split / "contracts" / "program_c.yaml")["program_c"]
    assert asset_inputs.contract_problems(contract) == []
    assert asset_inputs.extra_keys(contract) == (KEY,)
    assert contract.key[-1] == KEY


# -- every function answers the split copy as it answers C --------------------------------------------------

def test_every_function_the_base_file_covers_was_asked(worlds):
    asked = {k[0] for k in worlds["c"]}
    assert asked == set(base.FUNCTIONS)
    assert set(worlds["c"]) == set(worlds["split"])
    versions = {json.loads(k[2]).get("version") for k in worlds["c"] if k[0] == "fin_eac_calculation"}
    assert versions == set(base.SCENARIOS)


@pytest.mark.parametrize("fn", sorted(base.FUNCTIONS))
def test_the_split_copy_answers_as_c_does(worlds, fn):
    keys = [k for k in worlds["c"] if k[0] == fn]
    assert keys
    for key in keys:
        c_status, c_body = worlds["c"][key]
        s_status, s_body = worlds["split"][key]
        assert c_status == 200 and s_status == 200, (key, c_body, s_body)
        assert strip(s_body) == strip(c_body), key


def test_the_amounts_are_not_a_vacuous_comparison(worlds):
    """The aside set removes only the finer-row keys: an amount stays, and the counts really differ."""
    key = next(k for k in worlds["c"] if k[0] == "fin_variance_drivers")
    c, s = worlds["c"][key][1], worlds["split"][key][1]
    assert c["rows"] and all("value" in r and "contribution" in r for r in s["rows"])
    assert [r["row_count"] for r in s["rows"]] == [2 * r["row_count"] for r in c["rows"]]
    assert all(k not in ASIDE for k in ("value", "contribution", "variance_exact", "entity_id"))


# -- the drill over the split copy ---------------------------------------------------------------------------

def _opens(w, value, who):
    status, page = w.call(drill.DRILL_FN, {"drill": value, "offset": 0, "limit": 500}, who)
    assert status == 200, page
    return page


def _net(page, kind="cost"):
    """The opened rows' earned less actual (or less planned), from the rows' own amounts."""
    column = "ac_usd" if kind == "cost" else "pv_usd"
    return sum((Decimal(str(r["ev_usd"])) - Decimal(str(r[column])) for r in page["rows"]), Decimal(0))


@pytest.mark.parametrize("version", base.SCENARIOS)
def test_a_drill_opens_to_the_finer_rows_whose_amounts_sum_to_the_amount(tmp_path, monkeypatch, version):
    split = write_split(tmp_path / "split")
    c_rows = base.csv_rows()
    with serve(split, monkeypatch, tmp_path) as w:
        # the built-in drill: a ranked work package opens to its rows
        status, body = w.ask("fin_variance_drivers", ALDER, level="work_package", top_n=3, version=version,
                             window=base.WIN10)
        assert status == 200, body
        shown, tail = base._ranked_and_tail(body["rows"])
        assert len(shown) == 3 and len(tail["members"]) > 1, "control: the cut withheld more than one package"
        for row in [*shown, *tail["members"]]:
            page = _opens(w, row["drill"], ALICE)
            mine = [r for r in base.of(c_rows, ALDER, version, base.WIN10) if r["task_code"] == row["entity_id"]]
            assert len(mine) == 10
            assert page["total_count"] == row["row_count"] == len(page["rows"]) == 2 * len(mine) == 20
            assert {r[KEY] for r in page["rows"]} == set(PARTS)
            assert _net(page) == base.money(row["contribution"])
        # what the cut withheld is one remainder row: it opens to its members' finer rows, which sum to it
        page = _opens(w, tail["drill"], ALICE)
        assert page["total_count"] == tail["row_count"] == len(page["rows"]) == 20 * len(tail["members"])
        assert {r[KEY] for r in page["rows"]} == set(PARTS)
        assert _net(page) == base.money(tail["contribution"])
        # the declared flow row's edges
        status, flow = w.ask("fin_c_flow_cv", ALDER, version=version)
        assert status == 200, flow
        want = base.flow_edges(c_rows, ALDER, version)
        for edge in flow["rows"]:
            page = _opens(w, edge["drill"], ALICE)
            assert page["total_count"] == edge["row_count"] == len(page["rows"]) == 2 * want[tuple(edge["target"])][2]
            assert abs(_net(page)) == Decimal(edge["value_exact"])


# -- refusals at boot ------------------------------------------------------------------------------------------

def _load(tmp_path, raw):
    path = tmp_path / "program_c.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return contracts.load_contracts(path)["program_c"]


def _c_raw():
    return yaml.safe_load((C_DIR / "contracts" / "program_c.yaml").read_text(encoding="utf-8"))


def test_control_the_declared_contract_loads(tmp_path):
    assert asset_inputs.contract_problems(_load(tmp_path, declare_key(_c_raw()))) == []
    assert asset_inputs.contract_problems(_load(tmp_path, _c_raw())) == []  # and C itself, as before


@pytest.mark.parametrize("amount", AMOUNTS)
def test_an_amount_not_additive_over_the_key_refuses_the_contract(tmp_path, amount):
    problems = asset_inputs.contract_problems(_load(tmp_path, declare_key(_c_raw(), skip_amount=amount)))
    named = [p for p in problems if f"{ROLE_OF[amount]} column {amount!r}" in p]
    assert len(named) == 1 and f"extra key {KEY!r}" in named[0] and "additive_over" in named[0], problems
    assert len(problems) == 1, "no other amount is named"


def test_a_nullable_extra_key_refuses_the_contract(tmp_path):
    problems = asset_inputs.contract_problems(_load(tmp_path, declare_key(_c_raw(), nullable=True)))
    assert any("nullable: false" in p and KEY in p for p in problems), problems


def test_a_program_name_in_the_key_refuses_the_contract(tmp_path):
    """Every other rule holds here: the program's name is required, a string, never null, and in each amount's
    `additive_over`. Only the rule that an extra key is its own column refuses it."""
    raw = _c_raw()
    name = raw["roles"]["program_name"]
    raw["grain"] = [*raw["grain"], name]
    for col in raw["columns"]:
        if col["name"] in AMOUNTS:
            col["additive_over"] = [*col["additive_over"], name]
    problems = asset_inputs.contract_problems(_load(tmp_path, raw))
    assert len(problems) == 1 and f"extra key {name!r} is also a role's column (program_name)" in problems[0], problems


def test_an_extra_key_that_is_not_a_string_or_not_required_refuses_the_contract(tmp_path):
    raw = declare_key(_c_raw())
    raw["columns"][-1]["type"] = "integer"
    assert any("string" in p and KEY in p for p in asset_inputs.contract_problems(_load(tmp_path, raw)))
    raw = declare_key(_c_raw())
    raw["columns"][-1]["required"] = False  # the shared reader refuses a grain column that is not required
    with pytest.raises(ValueError, match="must be required columns.*cost_element"):
        _load(tmp_path, raw)


def test_the_engine_refuses_to_boot_over_an_undeclared_sum(tmp_path, monkeypatch):
    split = write_split(tmp_path / "split")
    # the candidates row refuses at its own load (below), before the boot check this test is about
    (split / "measure_verbs" / "fin_c_candidates.yaml").unlink()
    path = split / "contracts" / "program_c.yaml"
    path.write_text(yaml.safe_dump(declare_key(_c_raw(), skip_amount="ac_usd"), sort_keys=False), encoding="utf-8")
    with pytest.raises(RuntimeError) as err:
        with serve(split, monkeypatch, tmp_path):
            pass
    assert "ac_usd" in str(err.value) or "cannot be read" in str(err.value)


# -- the budget ------------------------------------------------------------------------------------------------

def test_a_budget_that_differs_between_two_rows_of_a_package_is_refused_never_summed(tmp_path, monkeypatch):
    split = write_split(tmp_path / "split", budget_bump=("TSK-AL-05", "material"))
    with serve(split, monkeypatch, tmp_path) as w:
        for fn, extra in (("fin_eac_calculation", {"method": "CPI"}), ("fin_variance_analysis", {}),
                          ("fin_burn_rate", {})):
            status, body = w.ask(fn, ALDER, version="BASELINE", **extra)
            assert status == 502, (fn, status, body)
            assert "not_determined_by" in json.dumps(body), body
        status, body = w.ask("fin_variance_analysis", BIRCH, version="BASELINE")
        assert status == 200, "control: another program, whose budgets agree, answers"


def test_the_budget_is_one_value_a_package_in_the_split_copy(worlds):
    """The budget is not summed over the extra key: BAC over the split copy is C's, not twice it."""
    key = next(k for k in worlds["c"] if k[0] == "fin_eac_calculation" and k[1] == ALDER)
    c, s = worlds["c"][key][1]["rows"][0], worlds["split"][key][1]["rows"][0]
    assert Decimal(s["bac_exact"]) == Decimal(c["bac_exact"]) > 0


# -- the state the measures read ---------------------------------------------------------------------------------

def _state(dest: Path, monkeypatch, project=ALDER, version="BASELINE"):
    monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", str(dest / "fin_calendar"))
    fiscal_calendar._cache.clear()
    contract = contracts.load_contracts(dest / "contracts" / "program_c.yaml")["program_c"]
    df = frame_of(dest).filter((pl.col("project") == project) & (pl.col("scenario") == version))
    try:
        return df, asset_inputs.state_from_rows(df, project, contract)
    finally:
        fiscal_calendar._cache.clear()


def test_the_measures_see_one_fact_per_package_and_period_and_the_drill_keeps_the_finer_rows(tmp_path, monkeypatch):
    """The sum happens BEFORE any measure sees the rows. A measure that adds facts would hide a missing sum
    (its total is the same), so the state itself is held: one fact per (work package, period), each exactly
    C's figure, and `frame` (what a drill opens) still the finer rows."""
    split = write_split(tmp_path / "split")
    c_df, c_state = _state(C_DIR, monkeypatch)
    s_df, s_state = _state(split, monkeypatch)
    key = lambda f: (f.wp_id, f.period)  # noqa: E731
    assert len({key(f) for f in s_state.facts}) == len(s_state.facts) == len(c_state.facts) > 0
    assert {key(f): (f.bcws, f.bcwp, f.acwp) for f in s_state.facts} == {
        key(f): (f.bcws, f.bcwp, f.acwp) for f in c_state.facts}
    assert s_state.programs[0].bac == c_state.programs[0].bac  # the budget is not summed over the key
    assert s_state.frame.height == 2 * c_state.frame.height == s_df.height  # the drill's rows: the finer ones


# -- a variance-candidates row over the split copy -----------------------------------------------------------------

@pytest.mark.parametrize("version", base.SCENARIOS)
def test_a_candidate_opens_to_the_finer_rows_whose_amounts_sum_to_it(tmp_path, monkeypatch, version):
    split = write_split(tmp_path / "split")
    want = base.candidates(base.csv_rows(), ALDER, version, base.CANDIDATE_PERIOD)
    with serve(split, monkeypatch, tmp_path) as w:
        status, body = w.ask("fin_c_candidates", ALDER, version=version, period=base.CANDIDATE_PERIOD)
        assert status == 200, body
        assert base._served_candidates(body) == want and len(want) > 4  # the CSV's own figures, not C's answer
        for row in body["rows"]:
            category = json.loads(row["identity"])[-1]
            page = _opens(w, row["drill"], ALICE)
            assert page["total_count"] == row["row_count"] == len(page["rows"]) > 0
            assert {r[KEY] for r in page["rows"]} == set(PARTS)
            net = _net(page, "cost" if category.startswith("cv") else "schedule")
            assert base.cents(net) == base.cents(base.money(row["amount"]))


def _candidates_load(tmp_path, monkeypatch, raw, variances=None):
    """The loader over program C's candidates row alone, the contract `raw` under it."""
    (tmp_path / "contracts").mkdir()
    (tmp_path / "rows").mkdir()
    (tmp_path / "contracts" / "program_c.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    row = yaml.safe_load((C_DIR / "measure_verbs" / "fin_c_candidates.yaml").read_text(encoding="utf-8"))
    row["inputs"]["dataset"]["value"]["variances"].update(variances or {})
    (tmp_path / "rows" / "fin_c_candidates.yaml").write_text(yaml.safe_dump(row), encoding="utf-8")
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path / "contracts"))
    monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", str(C_DIR / "fin_calendar"))
    fiscal_calendar._cache.clear()
    builtins = (engine.measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in engine.VERBS])
    try:
        return engine.measure_verbs.load_measure_verbs(overlay_dirs=[tmp_path / "rows"], builtins=builtins)
    finally:
        fiscal_calendar._cache.clear()


def test_control_the_candidates_row_loads_over_the_declared_key(tmp_path, monkeypatch):
    rows = _candidates_load(tmp_path, monkeypatch, declare_key(_c_raw()))
    assert "fin_c_candidates" in {r.measure_id for r in rows}


@pytest.mark.parametrize("amount", AMOUNTS)
def test_a_candidates_amount_not_additive_over_the_key_is_refused_at_load(tmp_path, monkeypatch, amount):
    with pytest.raises(engine.measure_verbs.MeasureVerbError) as err:
        _candidates_load(tmp_path, monkeypatch, declare_key(_c_raw(), skip_amount=amount))
    assert f"[{amount!r}] are summed over the extra key {KEY!r}" in str(err.value)


def _with_estimate(raw):
    raw["columns"].append({"name": "task_estimate", "type": "numeric", "unit": "USD", "required": True,
                           "nullable": False, "additive_over": ["task_code"]})
    return raw


def test_a_candidates_row_with_a_budget_is_refused_over_an_extra_key_and_loads_without_one(tmp_path, monkeypatch):
    """The completion figure takes each package's latest rows: over a finer key a budget would count once a row."""
    both = {"budget": "task_budget", "estimate": "task_estimate"}
    (tmp_path / "plain").mkdir()
    (tmp_path / "split").mkdir()
    rows = _candidates_load(tmp_path / "plain", monkeypatch, _with_estimate(_c_raw()), both)
    assert "fin_c_candidates" in {r.measure_id for r in rows}, "control: the same row, no extra key"
    with pytest.raises(engine.measure_verbs.MeasureVerbError) as err:
        _candidates_load(tmp_path / "split", monkeypatch, _with_estimate(declare_key(_c_raw())), both)
    assert "does not read a budget and an estimate over an extra key" in str(err.value) and KEY in str(err.value)


def test_a_grain_finer_without_roles_is_still_refused_for_a_candidates_row(tmp_path, monkeypatch):
    raw = declare_key(_c_raw())
    del raw["roles"]
    with pytest.raises(engine.measure_verbs.MeasureVerbError, match="declares grain"):
        _candidates_load(tmp_path, monkeypatch, raw)
