"""The guide for bringing a real finance dataset is loaded as written (2026-12-02).

`docs/contracts/bringing-a-real-finance-dataset.md` carries a complete invented program, "Notional Harbor Works":
its contract, its calendar, one measure row and its rows, each in a fenced block whose first line is
`# loads-as: <kind>`. This file takes those blocks out of the guide, lays them out as program C's fixture is laid
out (`tests/fixtures/fin_program_c/`), and serves the engine over them. It holds:

- the contract loads through the real reader with no contract problems, the calendar loads, and the rows pass the
  values checks;
- every function program C's file covers (`base.FUNCTIONS`) answers the sample, in each version and window, against
  program C's own oracle (its helpers, fed the sample's rows under its column keys);
- the rows are NOT unique on (work package, period, version): the extra key is in play;
- the figures in the guide's section 7 are PARSED from the guide, and each equals what the engine answers (they are not
  constants here: a figure changed in the guide, or in the engine, is a red);
- the guide's section 10 table: each quoted refusal is PARSED from the guide, and a described mutation of the sample
  produces a refusal containing it, through the engine (boot refusals through the lifespan, read refusals through
  the answer). Every ``span`` the guide quotes anywhere is one of those strings.
"""

from __future__ import annotations

import copy
import csv
import dataclasses
import io
import json
import os
import re
from collections.abc import Callable
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, drill, fiscal_calendar  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance import test_program_c_answers_every_function as base  # noqa: E402
from tests.finance.test_fin_inputs_resolver import (  # noqa: E402,F401
    MeshUnavailable, NotEntitled, _clean_env, ticketed, token)

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "docs" / "contracts" / "bringing-a-real-finance-dataset.md"
URN = "urn:li:dataset:(urn:li:dataPlatform:s3,notional_harbor,PROD)"
BANNER = "NOTIONAL harbor sample, not a real program."
PROGRAM, WHO = "NTL-HARBOR", "alice@example.com"
VERSIONS = ("REV-A", "REV-B")
LABELS = ["FY27-M01", "FY27-M02", "FY27-M03", "FY27-M04"]
WIN2 = LABELS[:2]
GRID = [pytest.param(v, w, id=f"{v}-{'whole' if w is None else 'to_M02'}") for v in VERSIONS for w in (None, WIN2)]
KINDS = ("dataset_contract", "calendar", "dataset_rows", "measure_verb", "overlay_values")
CENT = Decimal("0.01")

#: the guide's columns -> the keys program C's oracle reads
KEY = {"prog_code": "project", "dept": "org_unit", "cam_code": "cost_account", "charge_code": "task_code",
       "fiscal_period": "acct_period", "plan_rev": "scenario", "plan_amt": "pv_usd", "earn_amt": "ev_usd",
       "cost_amt": "ac_usd", "wp_budget": "task_budget"}
AMOUNTS = ("plan_amt", "earn_amt", "cost_amt", "wp_budget")
STRINGS = ("prog_code", "prog_label", "dept", "cam_code", "charge_code", "fiscal_period", "plan_rev", "cost_elem")
FLOW = "fin_notional_flow_cv"  # program C's `fin_c_flow_cv`, declared over the sample
CANDIDATES = "fin_notional_candidates"  # program C's `fin_c_candidates`, declared over the sample
RENAMED = {"fin_c_flow_cv": FLOW, "fin_c_candidates": CANDIDATES}


# -- the guide ---------------------------------------------------------------------------------------------

_FENCE = re.compile(r"```(yaml|csv)\n(.*?)```", re.S)
_TAG = re.compile(r"\A# loads-as: (\w+)\n")
_SPAN = re.compile(r"``(.+?)``", re.S)


def guide_text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def guide_blocks() -> dict[str, str]:
    """`{kind: body}` of the `# loads-as:` blocks (the tag line removed). A kind missing, or given twice, is a red."""
    found: dict[str, str] = {}
    for _lang, body in _FENCE.findall(guide_text()):
        tag = _TAG.match(body)
        if tag is None:
            continue
        assert tag.group(1) not in found, f"{tag.group(1)} is given twice"
        found[tag.group(1)] = body[tag.end():]
    missing = [k for k in KINDS if k not in found]
    assert not missing, f"the guide has no `# loads-as:` block of kind {missing}: an arm that checks nothing is a red"
    assert set(found) == set(KINDS), set(found) - set(KINDS)
    return found


def section(heading: str) -> str:
    text = guide_text()
    start = re.search(rf"^## {re.escape(heading)}", text, re.M)
    assert start, heading
    end = re.search(r"^## ", text[start.end():], re.M)
    return text[start.start(): start.end() + (end.start() if end else len(text))]


def refusal_quotes() -> list[str]:
    """The quoted refusals of section 10, in table order: the first double-backtick span of each row."""
    quotes = []
    for line in section("10. When it refuses").splitlines():
        if line.startswith("| ``"):
            quotes.append(_SPAN.search(line).group(1).strip())
    return quotes


def refusal_kinds() -> list[str]:
    """The `when` cell of each row of section 10's table, in table order: the cell after the quoted refusal."""
    kinds = []
    for line in section("10. When it refuses").splitlines():
        if line.startswith("| ``"):
            kinds.append(line[_SPAN.search(line).end():].split("|")[1].strip())
    return kinds


def figure_rows() -> list[tuple[str, str, str, str]]:
    """The rows of section 7's table of answers: `(ask, version, figure, answer)`."""
    rows = []
    for line in section("7. The worked sample").splitlines():
        m = re.match(r"^\| `(\w+)` \| (\S+) \| `([^`]+)` \| (.+?) \|$", line)
        if m:
            rows.append(m.groups())
    return rows


def prose_without_fences() -> str:
    return _FENCE.sub("", guide_text())


# -- the sample, as data that a mutation can change ---------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Sample:
    contract: str
    calendar: str
    rows: tuple          # of dict: the CSV's rows, strings (None for a null)
    default_row: str | None
    state_lists_version: bool = True
    flow_row: bool = True   # the declared dataset row beside the sample
    candidates: Callable[[dict], None] | None = lambda raw: None   # an edit of the candidates row; None: no row
    beside: tuple = ()      # an edit of the flow row for each further dataset row to declare beside it


def the_sample() -> Sample:
    b = guide_blocks()
    rows = tuple(csv.DictReader(io.StringIO(b["dataset_rows"])))
    return Sample(b["dataset_contract"], b["calendar"], rows, b["measure_verb"])


def sub(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, (text.count(old), old)
    return text.replace(old, new)


def edit_line(text: str, starts: str, old: str, new: str) -> str:
    lines = text.split("\n")
    hit = [i for i, line in enumerate(lines) if line.strip().startswith(starts)]
    assert len(hit) == 1, (starts, hit)
    assert old in lines[hit[0]], (old, lines[hit[0]])
    lines[hit[0]] = lines[hit[0]].replace(old, new)
    return "\n".join(lines)


def frame_of(rows) -> "pl.DataFrame":
    columns = list(rows[0])
    data = {c: [r[c] for r in rows] for c in columns}
    schema = {c: (pl.Float64 if c in AMOUNTS else pl.Utf8) for c in columns}
    for c in AMOUNTS:
        if c in data:
            data[c] = [None if v is None else float(v) for v in data[c]]
    return pl.DataFrame(data, schema=schema)


def oracle_rows(rows) -> list[dict]:
    """The rows as program C's oracle reads them: its keys, the four amounts as `Decimal`."""
    out = []
    for r in rows:
        o = {KEY.get(k, k): v for k, v in r.items()}
        for k in ("pv_usd", "ev_usd", "ac_usd", "task_budget"):
            o[k] = Decimal(o[k])
        out.append(o)
    return out


def write_layout(root: Path, s: Sample) -> Path:
    """Program C's layout: `contracts/`, `fin_calendar/`, `measure_verbs/` beside the rows."""
    for d in ("contracts", "fin_calendar", "measure_verbs"):
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / "contracts" / "notional_harbor.yaml").write_text(s.contract, encoding="utf-8")
    (root / "fin_calendar" / "notional_harbor_fy.yaml").write_text(s.calendar, encoding="utf-8")
    verbs = root / "measure_verbs"
    if s.default_row is not None:
        (verbs / "fin_variance_analysis.yaml").write_text(s.default_row, encoding="utf-8")
    for name in ("fin_tcpi.yaml", "fin_vac.yaml"):  # program C's: the sample's row with `version` listed
        raw = yaml.safe_load((base.C_DIR / "measure_verbs" / name).read_text(encoding="utf-8"))
        if not s.state_lists_version:
            del raw["inputs"]["params"]["version"]
        (verbs / name).write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    flow = yaml.safe_load((base.C_DIR / "measure_verbs" / "fin_c_flow_cv.yaml").read_text(encoding="utf-8"))
    flow.update(measure_id=FLOW, verb="finNotionalFlowCostVariance", name="Notional harbor cost variance flow",
                synonyms=["notional harbor cost variance flow"], anti_synonyms=["actual cost flow"])
    flow["description"] = ("Earned value less actual cost (earn_amt - cost_amt), split from the program down its "
                           "departments to their control accounts into a flow map. NOT a forecast.")
    flow["inputs"]["dataset"].update(urn=URN, banner=BANNER, contract="notional_harbor",
                                     levels=["prog_code", "dept", "cam_code"],
                                     value={"minus": ["earn_amt", "cost_amt"]})
    if s.flow_row:
        (verbs / f"{FLOW}.yaml").write_text(yaml.safe_dump(flow, sort_keys=False), encoding="utf-8")
    for change in s.beside:
        raw = copy.deepcopy(flow)
        change(raw)
        (verbs / f"{raw['measure_id']}.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    if s.candidates is not None:
        raw = yaml.safe_load((base.C_DIR / "measure_verbs" / "fin_c_candidates.yaml").read_text(encoding="utf-8"))
        raw.update(measure_id=CANDIDATES, verb="finNotionalCandidates", name="Notional harbor variance candidates",
                   synonyms=["notional harbor variance candidates"], default_version="REV-A")
        raw["inputs"]["dataset"].update(
            urn=URN, banner=BANNER, contract="notional_harbor", levels=["prog_code", "dept", "cam_code"],
            value={"variances": {"planned": "plan_amt", "earned": "earn_amt", "actual": "cost_amt"}})
        s.candidates(raw)
        (verbs / f"{CANDIDATES}.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    (root / "fin_variance_selection").mkdir(exist_ok=True)
    (root / "fin_variance_selection" / "notional_harbor.yaml").write_text(yaml.safe_dump(
        {"program_id": PROGRAM, "form": "threshold", "thresholds": {
            "cv_current": {"amount": "1000"}, "cv_cumulative": {"amount": "5000"},
            "sv_current": {"percent": "5"}, "sv_cumulative": {"percent": "5"}}}), encoding="utf-8")
    return root


class Reader:
    """The mesh client double: one asset, one granted subject, every read recorded."""

    def __init__(self, frame):
        self.frame, self.asked = frame.lazy(), []

    def load(self):
        gate = self

        class Client:
            def __init__(self, **kw):
                self.who = kw["originator_email"]

            def get_dataframe_with_ticket(self, urn):
                gate.asked.append((self.who, urn))
                if urn != URN or self.who != WHO:
                    raise NotEntitled("refused")
                return ticketed(gate.frame, urn, len(gate.asked))
        return Client, NotEntitled, MeshUnavailable


class World(base.World):
    def ask(self, fn, project=PROGRAM, **params):
        return self.call(fn, {"program_id": project, **params}, WHO)


@contextmanager
def serve(root: Path, s: Sample, mp):
    """What `base.cw` does, over the sample: the guide's contract, calendar and rows, one reader double."""
    write_layout(root, s)
    reader = Reader(frame_of(s.rows))
    mp.setattr(engine.asset_inputs, "_load_client", reader.load)
    mp.setattr(engine, "can_view_program",
               lambda program, caller_id, **kw: program == PROGRAM and caller_id == WHO
               or program == engine.STATE.programs[0].program_id)
    mp.setattr(engine, "entitled_domains", lambda user_id, **kw: frozenset({"PROGRAM_FINANCE"}))
    for k, v in (("FIN_DATASET_URN", URN), ("FIN_DATASET_BANNER", BANNER), ("FIN_DATASET_CONTRACT", "notional_harbor"),
                 ("DATASET_CONTRACT_DIR", str(root / "contracts")), ("CENTRAL_GATEWAY_URL", "http://gateway.test"),
                 ("FIN_CALENDAR_OVERLAY_DIRS", str(root / "fin_calendar")),
                 ("FIN_VARIANCE_SELECTION_OVERLAY_DIRS", str(root / "fin_variance_selection")),
                 ("MEASURE_VERB_OVERLAY_DIRS", str(root / "measure_verbs"))):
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
            yield World(client, reader, bearer, root)
    finally:
        fiscal_calendar._cache.clear()


@pytest.fixture
def nw(tmp_path, monkeypatch):
    with serve(tmp_path / "sample", the_sample(), monkeypatch) as w:
        yield w


def rows_of():
    return oracle_rows(the_sample().rows)


def _through(window):
    return window if window else LABELS


def _args(version, window):
    return {"version": version, **({"window": window} if window else {})}


# -- the guide's blocks load ------------------------------------------------------------------------------

def test_the_guide_has_every_kind_of_block_and_each_given_once():
    assert set(guide_blocks()) == set(KINDS)


def test_the_contract_loads_through_the_real_reader_with_no_problems(nw):
    contract = asset_inputs.dataset_contract()
    assert asset_inputs.contract_problems(contract) == []
    assert contract.contract_id == "notional_harbor" and contract.versions == VERSIONS
    assert asset_inputs.extra_keys(contract) == ("cost_elem",)
    assert asset_inputs.column_map(contract).work_package == "charge_code"


def test_the_calendar_loads_and_the_contract_names_it(nw):
    assert asset_inputs.dataset_calendar_labels() == tuple(LABELS)
    assert fiscal_calendar.calendar_for("notional_harbor_fy").calendar_id == "notional_harbor_fy"


def test_the_rows_pass_the_values_checks(nw):
    contract = asset_inputs.dataset_contract()
    frame = frame_of(the_sample().rows)
    asset_inputs.check_state_rows(frame, PROGRAM, contract)  # raises on any rule broken
    assert frame.height == len(the_sample().rows) == 48


def test_control_the_rows_are_not_unique_on_work_package_period_version():
    """The extra key is in play: two rows share (work package, period, version), and the grain is still unique."""
    rows = the_sample().rows
    short = [(r["charge_code"], r["fiscal_period"], r["plan_rev"]) for r in rows]
    full = [(*s, r["cost_elem"]) for s, r in zip(short, rows)]
    assert len(set(short)) < len(short) and len(set(full)) == len(full)
    assert {short.count(k) for k in short} == {2}
    assert {r["cost_elem"] for r in rows} == {"LABOR", "MATL"}


def test_the_table_is_the_registered_set(nw):
    registered = {c["fn"] for c in engine._registration_calls()} | {"resolve_instance", "enumerate_instances"}
    assert {RENAMED.get(fn, fn) for fn in base.FUNCTIONS} == registered
    for fn, (_, test) in base.FUNCTIONS.items():
        assert callable(TESTS.get(RENAMED.get(fn, fn))), (fn, test)


# -- every function answers the sample ---------------------------------------------------------------------

@pytest.mark.parametrize("version,window", GRID)
def test_variance_analysis_answers_the_oracle(nw, version, window):
    f = base.figures(rows_of(), PROGRAM, version, window)
    for kind, want in (("cost", f["cv"]), ("schedule", f["sv"])):
        status, body = nw.ask("fin_variance_analysis", variance_kind=kind, **_args(version, window))
        assert status == 200, body
        root = body["rows"][0]
        assert (root["level"], root["entity_id"], root["variance_kind"]) == ("program", PROGRAM, kind)
        assert Decimal(root["variance_exact"]) == base.cents(want)
        assert Decimal(root["bcws_exact"]) == f["pv"] and Decimal(root["bcwp_exact"]) == f["ev"]
        assert Decimal(root["acwp_exact"]) == f["ac"] and base.money(root["bac"]) == f["bac"] == 270000
        assert root["period_count"] == len(_through(window)) and body["version"] == version


def test_variance_analysis_defaults_to_the_declared_version(nw):
    status, body = nw.ask("fin_variance_analysis")
    assert status == 200, body
    assert (body["version"], body["version_source"]) == ("REV-A", "default")
    assert Decimal(body["rows"][0]["variance_exact"]) == base.cents(base.figures(rows_of(), PROGRAM, "REV-A")["cv"])


@pytest.mark.parametrize("version,window", GRID)
def test_eac_calculation_answers_the_oracle(nw, version, window):
    f = base.figures(rows_of(), PROGRAM, version, window)
    for method in base.METHODS:
        status, body = nw.ask("fin_eac_calculation", method=method, **_args(version, window))
        assert status == 200, body
        (row,) = body["rows"]
        assert row["as_of_period"] == _through(window)[-1] and row["reported_periods"] == len(_through(window))
        assert Decimal(row["bac_exact"]) == f["bac"]
        assert (Decimal(row["bcws_exact"]), Decimal(row["bcwp_exact"]), Decimal(row["acwp_exact"])) == (
            f["pv"], f["ev"], f["ac"])
        assert Decimal(row["eac_exact"]) == f["eac"][method] and Decimal(row["vac_exact"]) == f["vac"][method]


@pytest.mark.parametrize("version,window", GRID)
def test_eac_comparison_answers_the_oracle(nw, version, window):
    f = base.figures(rows_of(), PROGRAM, version, window)
    status, body = nw.ask("fin_eac_comparison", **_args(version, window))
    assert status == 200, body
    assert [r["method_label"] for r in body["rows"]] == list(base.METHODS)
    for row in body["rows"]:
        assert Decimal(row["eac_exact"]) == f["eac"][row["method_label"]]
        assert Decimal(row["vac_exact"]) == f["vac"][row["method_label"]]
    assert Decimal(body["lowest_exact"]) == min(f["eac"].values())
    assert Decimal(body["highest_exact"]) == max(f["eac"].values())


@pytest.mark.parametrize("version,window", GRID)
def test_performance_indices_answer_the_oracle(nw, version, window):
    status, body = nw.ask("fin_performance_indices", **_args(version, window))
    assert status == 200, body
    periods = base.by_period(rows_of(), PROGRAM, version, _through(window))
    assert [r["period"] for r in body["rows"]] == [p["period"] for p in periods]
    pv = ev = ac = Decimal(0)
    for got, want in zip(body["rows"], periods):
        pv, ev, ac = pv + want["pv"], ev + want["ev"], ac + want["ac"]
        assert (Decimal(got["bcws_exact"]), Decimal(got["bcwp_exact"]), Decimal(got["acwp_exact"])) == (
            want["pv"], want["ev"], want["ac"]), got["period"]
        assert Decimal(got["cost_variance_exact"]) == base.cents(want["ev"] - want["ac"])
        assert Decimal(got["cum_cpi_exact"]) == ev / ac and Decimal(got["cum_spi_exact"]) == ev / pv


@pytest.mark.parametrize("version,window", GRID)
def test_burn_rate_answers_the_oracle(nw, version, window):
    rows = rows_of()
    bac = base.bac_of(rows, PROGRAM)
    status, body = nw.ask("fin_burn_rate", **_args(version, window))
    assert status == 200, body
    periods = base.by_period(rows, PROGRAM, version, _through(window))
    spent = Decimal(0)
    for got, want in zip(body["rows"], periods):
        spent += want["ac"]
        assert Decimal(got["burn_exact"]) == want["ac"] and Decimal(got["planned_exact"]) == want["pv"]
        assert Decimal(got["budget_remaining_exact"]) == bac - spent, got["period"]
    assert len(body["rows"]) == len(periods)


@pytest.mark.parametrize("version,window", GRID)
@pytest.mark.parametrize("level", ["control_account", "work_package"])
@pytest.mark.parametrize("kind", ["cost", "schedule"])
def test_variance_drivers_rank_as_the_oracle_does(nw, version, window, level, kind):
    ranked = base.ranking(rows_of(), PROGRAM, version, level, kind, window)
    status, body = nw.ask("fin_variance_drivers", level=level, variance_kind=kind, top_n=5, **_args(version, window))
    assert status == 200, body
    assert [r["entity_id"] for r in body["rows"]] == [e for e, _, _ in ranked][:5]
    for got, (entity, value, count) in zip(body["rows"], ranked):
        assert Decimal(got["value"]) == base.cents(value) and got["row_count"] == count, entity


@pytest.mark.parametrize("version", VERSIONS)
def test_the_flow_row_equals_the_oracles_edges(nw, version):
    status, body = nw.ask(FLOW, version=version)
    assert status == 200, body
    rows = rows_of()
    want = base.flow_edges(rows, PROGRAM, version)
    got = {tuple(r["target"]): (Decimal(r["value_exact"]), r["sign"], r["row_count"]) for r in body["rows"]}
    assert got == {p: (base.cents(v), s, n) for p, (v, s, n) in want.items()}
    assert len(want) == 1 + 2 + 2


def test_the_candidates_row_ranks_as_the_oracle_does_in_each_version(nw, monkeypatch):
    """Sections 5 and 6: one version, spoken or defaulted, and the amounts summed over the extra key."""
    monkeypatch.setattr(base, "LABELS", LABELS)  # the oracle cuts by the calendar's periods
    want = {v: base.candidates(rows_of(), PROGRAM, v, LABELS[-1]) for v in VERSIONS}
    labor = [r for r in rows_of() if r["cost_elem"] == "LABOR"]
    assert want["REV-A"] != want["REV-B"] and len(want["REV-A"]) > 4, "control: the versions differ"
    assert base.candidates(labor, PROGRAM, "REV-A", LABELS[-1]) != want["REV-A"], "control: the extra key matters"
    for version in VERSIONS:
        status, body = nw.ask(CANDIDATES, period=LABELS[-1], version=version)
        assert status == 200, body
        assert base._served_candidates(body) == want[version], version
        assert (body["version"], body["version_source"]) == (version, "spoken")
        status, page = nw.call(drill.DRILL_FN, {"drill": body["rows"][0]["drill"], "offset": 0, "limit": 500}, WHO)
        assert status == 200, page
        assert {r["cost_elem"] for r in page["rows"]} == {"LABOR", "MATL"}
        assert {r["plan_rev"] for r in page["rows"]} == {version}
    status, body = nw.ask(CANDIDATES, period=LABELS[-1])
    assert status == 200, body
    assert base._served_candidates(body) == want["REV-A"]
    assert (body["version"], body["version_source"]) == ("REV-A", "default")


def _state_row(nw, fn, key, version, window, rows=None):
    want = base.cumulative_state_series(rows or rows_of(), PROGRAM, version, _through(window))
    status, body = nw.ask(fn, **_args(version, window))
    assert status == 200, body
    assert body["version"] == version and body["version_source"] == "spoken"
    assert [r["period"] for r in body["rows"]] == [w["period"] for w in want]
    for got, w in zip(body["rows"], want):
        assert Decimal(got[f"{key}_exact"]) == w[key], got["period"]
    assert any(w[key] is not None for w in want)


@pytest.mark.parametrize("version,window", GRID)
def test_tcpi_answers_the_oracle(nw, version, window):
    _state_row(nw, "fin_tcpi", "tcpi", version, window)


@pytest.mark.parametrize("version,window", GRID)
def test_vac_answers_the_oracle(nw, version, window):
    _state_row(nw, "fin_vac_cpi", "vac", version, window)


def test_funding_status_reads_the_seed_and_not_the_dataset(nw):
    seed = engine.STATE.programs[0].program_id
    status, body = nw.call("fin_funding_status", {"program_id": seed}, WHO)
    assert status == 200, body
    assert nw.reader.asked == []


def test_the_calendar_lookup_lists_the_periods_in_order(nw):
    status, body = nw.ask("fin_calendar_periods")
    assert status == 200, body
    assert [p["label"] for p in body["periods"]] == LABELS and body["calendar_id"] == "notional_harbor_fy"
    assert [p["quarter"] for p in body["periods"]] == ["FY27-Q1"] * 3 + ["FY27-Q2"]


def test_the_hierarchy_lookup_lists_the_rows_members_once(nw):
    tree = {}
    for r in rows_of():
        tree.setdefault(r["org_unit"], {}).setdefault(r["cost_account"], set()).add(r["task_code"])
    status, body = nw.ask("fin_hierarchy_children", element=PROGRAM, depth=3)
    assert status == 200, body
    got = {d["name"]: {c["name"]: {t["name"] for t in c["children"]} for c in d["children"]} for d in body["children"]}
    assert got == tree
    assert [d["name"] for d in body["children"]] == sorted(tree) == ["FITOUT-SHOP", "HULL-SHOP"]
    assert {r["role"] for r in body["rows"]} == {"wbs", "control_account", "work_package"}


def _search(nw, route, body):
    nw._bearer(WHO)
    r = nw.client.post(route, json={**body, "user_email": WHO}, headers={"Authorization": f"Bearer {token(WHO)}"})
    assert r.status_code == 200, r.text
    return r.json()


DIMENSIONS = {"dept": base.DIMENSIONS["org_unit"], "cam_code": base.DIMENSIONS["cost_account"],
              "charge_code": base.DIMENSIONS["task_code"]}


def test_the_dimension_search_finds_a_member_and_lists_the_rows_members(nw):
    found = _search(nw, "/resolve_instance", {"identifier": "CAM-HULL", "class_uri": DIMENSIONS["cam_code"]})
    assert [c["label"] for c in found["candidates"]] == ["CAM-HULL"] and found["candidates"][0]["programs"] == [PROGRAM]
    for column, cls in DIMENSIONS.items():
        listed = _search(nw, "/enumerate_instances", {"class_uri": cls, "limit": 10_000})
        mine = [m["label"] for m in listed["members"] if "provenance" in m]
        assert sorted(mine) == sorted({r[column] for r in the_sample().rows}), column


def test_a_drill_opens_to_the_finer_rows_whose_amounts_sum_to_the_edge(nw):
    """The extra key is the finer row: a work package of 4 periods opens to 8 rows, `LABOR` and `MATL`."""
    for version in VERSIONS:
        status, body = nw.ask("fin_variance_drivers", level="work_package", top_n=3, version=version)
        assert status == 200, body
        for row in body["rows"]:
            status, page = nw.call(drill.DRILL_FN, {"drill": row["drill"], "offset": 0, "limit": 500}, WHO)
            assert status == 200, page
            assert page["total_count"] == row["row_count"] == len(page["rows"]) == 8
            assert {r["cost_elem"] for r in page["rows"]} == {"LABOR", "MATL"}
            net = sum((Decimal(str(r["earn_amt"])) - Decimal(str(r["cost_amt"])) for r in page["rows"]), Decimal(0))
            assert net == Decimal(row["value"])


#: the test that holds each function (the keys of `base.FUNCTIONS`, the flow row renamed)
TESTS = {
    "fin_variance_analysis": test_variance_analysis_answers_the_oracle,
    "fin_eac_comparison": test_eac_comparison_answers_the_oracle,
    "fin_eac_calculation": test_eac_calculation_answers_the_oracle,
    "fin_performance_indices": test_performance_indices_answer_the_oracle,
    "fin_burn_rate": test_burn_rate_answers_the_oracle,
    "fin_variance_drivers": test_variance_drivers_rank_as_the_oracle_does,
    "fin_funding_status": test_funding_status_reads_the_seed_and_not_the_dataset,
    "fin_calendar_periods": test_the_calendar_lookup_lists_the_periods_in_order,
    "fin_hierarchy_children": test_the_hierarchy_lookup_lists_the_rows_members_once,
    "fin_drill_rows": test_a_drill_opens_to_the_finer_rows_whose_amounts_sum_to_the_edge,
    "resolve_instance": test_the_dimension_search_finds_a_member_and_lists_the_rows_members,
    "enumerate_instances": test_the_dimension_search_finds_a_member_and_lists_the_rows_members,
    FLOW: test_the_flow_row_equals_the_oracles_edges,
    CANDIDATES: test_the_candidates_row_ranks_as_the_oracle_does_in_each_version,
    "fin_tcpi": test_tcpi_answers_the_oracle,
    "fin_vac_cpi": test_vac_answers_the_oracle,
}


# -- the figures of section 7 ------------------------------------------------------------------------------

def _figure(nw, fn, version, figure) -> str:
    """What the engine answers for one row of section 7's table, as a string of the same form."""
    through = {"cost_variance_through_FY27-M02": ("cost", WIN2)}
    spoken = {} if version == "(none)" else {"version": version}
    if fn == "fin_variance_analysis":
        kind, window = ({"cost_variance": ("cost", None), "schedule_variance": ("schedule", None)}.get(figure)
                        or through[figure])
        status, body = nw.ask(fn, variance_kind=kind, **spoken, **({"window": window} if window else {}))
        assert status == 200, body
        if version == "(none)":
            assert (body["version"], body["version_source"]) == ("REV-A", "default")
        else:
            assert body["version"] == version
        return f"{Decimal(body['rows'][0]['variance_exact']):.2f}"
    if fn == "fin_eac_calculation":
        status, body = nw.ask(fn, method="CPI", **spoken)
        assert status == 200, body
        return f"{Decimal(body['rows'][0][{'eac_cpi': 'eac_exact', 'vac_cpi': 'vac_exact'}[figure]]):.2f}"
    assert (fn, figure) == ("fin_variance_drivers", "top_cost_driver"), (fn, figure)
    status, body = nw.ask(fn, level="work_package", variance_kind="cost", top_n=1, **spoken)
    assert status == 200, body
    return f"{body['rows'][0]['entity_id']} {Decimal(body['rows'][0]['value']):.2f}"


def test_the_guides_figures_are_what_the_engine_answers(nw):
    """Parsed from section 7, not held here: reword a figure there and this is red."""
    table = figure_rows()
    assert len(table) >= 3, "control: the table of answers was found"
    assert {v for _, v, _, _ in table} == {"REV-A", "REV-B", "(none)"}
    for fn, version, figure, answer in table:
        assert _figure(nw, fn, version, figure) == answer, (fn, version, figure)


def test_the_guides_figures_are_the_oracles_too(nw):
    """The same table against program C's oracle, so the engine and the guide cannot drift together."""
    rows = rows_of()
    for version in VERSIONS:
        f = base.figures(rows, PROGRAM, version)
        want = {"cost_variance": f["cv"], "schedule_variance": f["sv"], "eac_cpi": f["eac"]["CPI"],
                "vac_cpi": f["vac"]["CPI"]}
        top = base.ranking(rows, PROGRAM, version, "work_package", "cost")[0]
        for fn, v, figure, answer in figure_rows():
            if v != version:
                continue
            if figure in want:
                assert Decimal(answer) == base.cents(want[figure]), (version, figure)
            elif figure == "top_cost_driver":
                assert answer == f"{top[0]} {base.cents(top[1]):.2f}"
            else:
                assert Decimal(answer) == base.cents(base.figures(rows, PROGRAM, version, WIN2)["cv"])


def test_the_paragraph_under_the_figures_says_the_same_figures():
    """Section 7's `In words:` paragraph repeats REV-A's figures, so it is held to the oracle as the table is."""
    (words,) = [p for p in section("7. The worked sample").split("\n\n") if p.startswith("In words: ")]
    f = base.figures(rows_of(), PROGRAM, "REV-A")
    eac, vac = f["eac"]["CPI"], f["vac"]["CPI"]
    assert f["sv"] < 0 and f["cv"] < 0 and vac < 0, "control: behind plan, over cost, an overrun"
    said = [Decimal(n) for n in re.findall(r"(?<![\w-])\d{4,}(?:\.\d+)?", words)]
    assert said == [base.cents(x) for x in (-f["sv"], -f["cv"], eac, eac + vac, -vac)]
    assert f"`{base.ranking(rows_of(), PROGRAM, 'REV-A', 'work_package', 'cost')[0][0]}` is the work package" in words


# -- the refusals of section 10 ------------------------------------------------------------------------------

def _mutate_rows(s, edit):
    rows = [dict(r) for r in s.rows]
    edit(rows)
    return dataclasses.replace(s, rows=tuple(rows))


def _drop_column(rows):
    for r in rows:
        del r["earn_amt"]


def _vary_budget(rows):
    next(r for r in rows if r["charge_code"] == "WP-HULL-1" and r["plan_rev"] == "REV-A")["wp_budget"] = "125000"


def _period_outside(rows):
    next(r for r in rows if r["plan_rev"] == "REV-A")["fiscal_period"] = "FY27-M05"


def _null(rows):
    next(r for r in rows if r["plan_rev"] == "REV-A")["cost_amt"] = None


def _duplicate(rows):
    rows.append(dict(rows[0]))


def _names_no_version(raw):
    del raw["default_version"], raw["inputs"]["params"]["version"]


def _requires_and_defaults(raw):
    assert raw["default_version"] == "REV-A"
    raw["inputs"]["params"]["version"] = {"required": True}


def _names_budget_and_estimate(raw):
    raw["inputs"]["dataset"]["value"]["variances"].update(budget="wp_budget", estimate="est_amt")


#: The candidates row is beside the sample only in its own four mutations: a measure row is read before the
#: built-ins' contract check, so with it every contract fault would be told in the row's words.
#: One mutation per row of section 10's table, in table order:
#: `(name, boot or read, what is changed, the change, the question a read refusal answers)`.
MUTATIONS = [
    ("amount_not_additive_over_extra_key", "boot", "actual's `additive_over` loses the extra key",
     lambda s: dataclasses.replace(s, contract=edit_line(s.contract, "- {name: cost_amt", ", cost_elem]", "]")), None),
    ("extra_key_nullable", "boot", "the extra key is declared nullable",
     lambda s: dataclasses.replace(s, contract=edit_line(s.contract, "- {name: cost_elem", "nullable: false",
                                                         "nullable: true")), None),
    ("grain_without_period", "boot", "the grain loses the period",
     lambda s: dataclasses.replace(s, contract=sub(s.contract, "grain: [charge_code, fiscal_period, plan_rev, cost_elem]",
                                                   "grain: [charge_code, plan_rev, cost_elem]")), None),
    ("scope_missing", "boot", "the contract loses `scope`",
     lambda s: dataclasses.replace(s, contract=sub(s.contract, "\nscope: prog_code\n", "\n")), None),
    ("scope_none", "boot", "the contract says `scope: none`, and no dataset row names it",
     lambda s: dataclasses.replace(s, flow_row=False, contract=sub(s.contract, "\nscope: prog_code\n", "\nscope: none\n")), None),
    ("scope_none_under_a_dataset_row", "boot", "the contract says `scope: none`, and the flow row names it",
     lambda s: dataclasses.replace(s, contract=sub(s.contract, "\nscope: prog_code\n", "\nscope: none\n")), None),
    ("hierarchy_missing", "boot", "the contract loses `hierarchy`",
     lambda s: dataclasses.replace(s, contract=sub(s.contract, "\nhierarchy: [dept, cam_code, charge_code]\n", "\n")),
     None),
    ("role_missing", "boot", "`roles` loses `actual`",
     lambda s: dataclasses.replace(s, contract=sub(s.contract, "  actual: cost_amt\n", "")), None),
    ("role_names_the_period", "boot", "`roles` names the period",
     lambda s: dataclasses.replace(s, contract=sub(s.contract, "  actual: cost_amt\n",
                                                   "  actual: cost_amt\n  period: fiscal_period\n")), None),
    ("planned_not_additive_over_package_and_period", "boot", "planned is additive over the extra key only",
     lambda s: dataclasses.replace(s, contract=edit_line(s.contract, "- {name: plan_amt", "[charge_code, fiscal_period, cost_elem]",
                                                         "[cost_elem]")), None),
    ("budget_determined_by_neither", "boot", "the work package no longer determines the budget",
     lambda s: dataclasses.replace(s, contract=sub(s.contract, "determines: [dept, cam_code, wp_budget]",
                                                   "determines: [dept, cam_code]")), None),
    ("calendar_not_declared", "boot", "the contract names a calendar no file declares",
     lambda s: dataclasses.replace(s, contract=sub(s.contract, "calendar: notional_harbor_fy",
                                                   "calendar: notional_harbor_fiscal")), None),
    ("default_version_not_declared", "boot", "the default row names REV-C",
     lambda s: dataclasses.replace(s, default_row=sub(s.default_row, "default_version: REV-A",
                                                      "default_version: REV-C")), None),
    ("state_row_lists_no_version", "boot", "the TCPI and VAC rows list no `version`",
     lambda s: dataclasses.replace(s, state_lists_version=False), None),
    ("candidates_row_names_no_version", "boot", "the candidates row lists no `version` and declares no default",
     lambda s: dataclasses.replace(s, candidates=_names_no_version), None),
    ("candidates_row_requires_the_version_and_defaults_it", "boot", "the candidates row says both",
     lambda s: dataclasses.replace(s, candidates=_requires_and_defaults), None),
    ("candidates_row_amount_not_additive_over_extra_key", "boot", "actual loses the extra key, and the row sums it",
     lambda s: dataclasses.replace(s, flow_row=False, candidates=lambda raw: None, contract=edit_line(
         s.contract, "- {name: cost_amt", ", cost_elem]", "]")), None),
    ("candidates_row_names_budget_and_estimate", "boot", "the candidates row names a budget and an estimate",
     lambda s: dataclasses.replace(s, candidates=_names_budget_and_estimate, contract=s.contract.rstrip("\n")
                                   + "\n  - {name: est_amt, type: numeric, unit: USD, required: true, nullable: false}\n"),
     None),
    ("no_version_and_no_default", "read", "no default row, and no version spoken",
     lambda s: dataclasses.replace(s, default_row=None), ("fin_variance_analysis", {})),
    ("version_not_declared", "read", "the version spoken is REV-C",
     lambda s: s, ("fin_variance_analysis", {"version": "REV-C"})),
    ("budget_differs_within_a_package", "read", "one row of a package carries another budget",
     lambda s: _mutate_rows(s, _vary_budget), ("fin_variance_analysis", {"version": "REV-A"})),
    ("period_outside_the_calendar", "read", "one row's period is FY27-M05",
     lambda s: _mutate_rows(s, _period_outside), ("fin_variance_analysis", {"version": "REV-A"})),
    ("missing_column", "read", "the asset has no `earn_amt`",
     lambda s: _mutate_rows(s, _drop_column), ("fin_variance_analysis", {"version": "REV-A"})),
    ("null_value", "read", "one `cost_amt` is null",
     lambda s: _mutate_rows(s, _null), ("fin_variance_analysis", {"version": "REV-A"})),
    ("duplicate_grain", "read", "one row is given twice",
     lambda s: _mutate_rows(s, _duplicate), ("fin_variance_analysis", {"version": "REV-A"})),
]


def _refusal(tmp_path, mp, s, kind, ask) -> str:
    """The text of the refusal the mutated sample produces: the lifespan's error at boot, the answer at read."""
    if kind == "boot":
        with pytest.raises(Exception) as err:
            with serve(tmp_path / "mutated", s, mp):
                pass
        return str(err.value)
    with serve(tmp_path / "mutated", s, mp) as w:
        fn, params = ask
        status, body = w.ask(fn, **params)
    assert status in (422, 502), (status, body)
    return json.dumps(body, ensure_ascii=False)


def test_one_mutation_for_each_quoted_refusal():
    quotes = refusal_quotes()
    assert len(quotes) == len(MUTATIONS) >= 6, (len(quotes), len(MUTATIONS))
    assert len(set(quotes)) == len(quotes)


def test_section_ten_says_when_each_refusal_comes():
    """The `when` cell is the point at which the mutation beside it is refused: at boot, or at the read."""
    kinds = refusal_kinds()
    assert set(kinds) == {"boot", "read"}, "control: the table holds both"
    assert list(zip(refusal_quotes(), kinds)) == [(q, m[1]) for q, m in zip(refusal_quotes(), MUTATIONS)]


@pytest.mark.parametrize("index", range(len(MUTATIONS)), ids=[m[0] for m in MUTATIONS])
def test_a_mutation_of_the_sample_produces_the_quoted_refusal(tmp_path, monkeypatch, index):
    name, kind, _what, change, ask = MUTATIONS[index]
    quote = refusal_quotes()[index]
    s = dataclasses.replace(the_sample(), candidates=None)
    text = _refusal(tmp_path, monkeypatch, change(s), kind, ask)
    assert quote in text, (name, quote, text[:600])


def test_the_sample_itself_is_not_refused(nw):
    """Control for the mutations: unchanged, the sample answers, so each refusal above is the mutation's."""
    status, body = nw.ask("fin_variance_analysis", version="REV-A")
    assert status == 200, body


def _forecast_budget(rows):
    for r in rows:
        if r["charge_code"] == "WP-HULL-1" and r["plan_rev"] == "REV-B":
            r["wp_budget"] = "125000"


COMPARE, WALK = "fin_notional_flow_compare", "fin_notional_walk_cv"


def _compare_row(raw):
    raw.update(measure_id=COMPARE, verb="finNotionalFlowCompare", name="Notional harbor version difference",
               synonyms=["notional harbor version difference"], anti_synonyms=["notional harbor cost variance flow"],
               description="Planned value in version_a less planned value in version_b, split down the departments.")
    raw["inputs"]["params"] = {p: {"required": True} for p in ("program_id", "version_a", "version_b")}
    raw["inputs"]["dataset"]["value"] = {"compare": {"column": "plan_amt", "by": "plan_rev"}}
    del raw["render"]["walk_labels"]  # its ends are the two versions the caller names


def _walk_row(raw):
    raw.update(measure_id=WALK, verb="finNotionalWalkCostVariance", name="Notional harbor cost variance walk",
               synonyms=["notional harbor cost variance walk"], anti_synonyms=["notional harbor cost variance flow"])
    raw["render"].update(shape="WATERFALL", walk_labels={"start": "Actual cost", "end": "Earned value"})
    raw["menu"]["archetype"] = "mesh:Waterfall"


def _edges(body):
    return {tuple(r["target"]): (Decimal(r["value_exact"]), r["sign"]) for r in body["rows"]}


def _differences(rows):
    """The oracle of the compare row: each path's planned value in REV-A less its planned value in REV-B."""
    out = {}
    for r in rows:
        amount = Decimal(r["plan_amt"]) * (1 if r["plan_rev"] == "REV-A" else -1)
        for path in ((PROGRAM,), (PROGRAM, r["dept"]), (PROGRAM, r["dept"], r["cam_code"])):
            out[path] = out.get(path, 0) + amount
    return out


def _dataset_rows_answer(w, rows):
    """The flow, the walk and the compare row over `rows`, each against its oracle."""
    for version in VERSIONS:
        want = {p: (base.cents(v), s) for p, (v, s, _) in base.flow_edges(oracle_rows(rows), PROGRAM, version).items()}
        status, body = w.ask(FLOW, version=version)
        assert status == 200 and _edges(body) == want, (version, status, body)
        status, body = w.ask(WALK, version=version)
        assert status == 200 and _edges(body) == want, (version, status, body)
    status, body = w.ask(COMPARE, version_a="REV-A", version_b="REV-B")
    assert status == 200, body
    got = {p: v if s == "positive" else -v for p, (v, s) in _edges(body).items()}
    assert {p: v for p, v in got.items() if v} == {p: v for p, v in _differences(rows).items() if v}


def test_a_budget_that_differs_by_version_is_answered_by_every_kind_of_row(tmp_path, monkeypatch):
    """Section 6: the budget is held within each version, so each answer has its version's budget."""
    s = dataclasses.replace(_mutate_rows(the_sample(), _forecast_budget), beside=(_compare_row, _walk_row))
    with serve(tmp_path / "by_version", s, monkeypatch) as w:
        for version, budget in (("REV-A", 270000), ("REV-B", 275000)):
            status, body = w.ask("fin_eac_calculation", method="CPI", version=version)
            assert status == 200, body
            assert Decimal(body["rows"][0]["bac_exact"]) == budget, version
        _dataset_rows_answer(w, s.rows)


def test_a_budget_split_in_one_version_is_refused_by_a_dataset_row_that_asked_for_the_other(tmp_path, monkeypatch):
    """Section 6: two budgets in REV-A refuse every dataset row, whichever version it names. A built-in holds only
    the version it reads, so over REV-B it answers."""
    quote = "wp_budget is not determined by charge_code: one charge_code carries more than one wp_budget"
    assert quote in refusal_quotes()
    s = dataclasses.replace(_mutate_rows(the_sample(), _vary_budget), beside=(_compare_row, _walk_row))
    with serve(tmp_path / "split", s, monkeypatch) as w:
        for fn, args in ((FLOW, {"version": "REV-A"}), (FLOW, {"version": "REV-B"}), (WALK, {"version": "REV-B"}),
                         (COMPARE, {"version_a": "REV-A", "version_b": "REV-B"})):
            status, body = w.ask(fn, **args)
            assert status == 502 and quote in json.dumps(body), (fn, args, status, body)
        assert w.ask("fin_eac_calculation", method="CPI", version="REV-A")[0] == 502
        assert w.ask("fin_eac_calculation", method="CPI", version="REV-B")[0] == 200


def _moved_account(rows):
    """In REV-B alone, one work package sits under the other department's control account."""
    to = next(r for r in rows if r["dept"] == "FITOUT-SHOP")
    for r in rows:
        if r["charge_code"] == "WP-HULL-1" and r["plan_rev"] == "REV-B":
            r["dept"], r["cam_code"] = to["dept"], to["cam_code"]


def test_a_work_package_that_moves_between_versions_is_answered_and_listed_in_both_places(tmp_path, monkeypatch):
    """Section 6: the rows answer, the hierarchy lookup lists both places and refuses the element itself, and the
    dimension search still lists the members."""
    s = dataclasses.replace(_mutate_rows(the_sample(), _moved_account), beside=(_compare_row, _walk_row))
    places = {(r["dept"], r["cam_code"]) for r in s.rows if r["charge_code"] == "WP-HULL-1"}
    assert len(places) == 2, "control: the package moves"
    with serve(tmp_path / "moved", s, monkeypatch) as w:
        _dataset_rows_answer(w, s.rows)
        status, body = w.ask("fin_hierarchy_children", element=PROGRAM, depth=3)
        assert status == 200, body
        listed = {(d["name"], c["name"]) for d in body["children"] for c in d["children"]
                  if "WP-HULL-1" in {t["name"] for t in c["children"]}}
        assert listed == places
        status, body = w.ask("fin_hierarchy_children", element="WP-HULL-1")
        assert status == 422 and body["detail"]["error"] == "element_ambiguous", (status, body)
        found = _search(w, "/enumerate_instances", {"class_uri": DIMENSIONS["charge_code"], "limit": 10_000})
        mine = [m["label"] for m in found["members"] if "provenance" in m]
        assert set(mine) == {r["charge_code"] for r in s.rows} and mine.count("WP-HULL-1") == 2


def _split_account(rows):
    next(r for r in rows if r["charge_code"] == "WP-HULL-1" and r["plan_rev"] == "REV-B")["cam_code"] = "CAM-OTHER"


def test_a_work_package_in_two_accounts_of_one_version_is_refused_by_the_lookup_and_the_search(tmp_path, monkeypatch):
    with serve(tmp_path / "split", _mutate_rows(the_sample(), _split_account), monkeypatch) as w:
        status, body = w.ask("fin_hierarchy_children", element=PROGRAM, depth=3)
        assert status == 502 and "cam_code is not determined by charge_code" in json.dumps(body), (status, body)
        w._bearer(WHO)
        r = w.client.post("/enumerate_instances", json={"class_uri": DIMENSIONS["charge_code"], "limit": 10_000,
                                                        "user_email": WHO},
                          headers={"Authorization": f"Bearer {token(WHO)}"})
        assert not [m for m in r.json().get("members", []) if "provenance" in m], r.text


def test_the_state_rows_and_the_candidates_row_answer_in_each_version_when_the_budget_differs(tmp_path, monkeypatch):
    """Section 6: each reads one version, so a budget that differs by version refuses none of the three."""
    monkeypatch.setattr(base, "LABELS", LABELS)  # the oracle cuts by the calendar's periods
    s = _mutate_rows(the_sample(), _forecast_budget)
    # the oracle takes the budget from the rows it is given, so it is given one version's
    rows = {v: [r for r in oracle_rows(s.rows) if r["scenario"] == v] for v in VERSIONS}
    before, after = (base.cumulative_state_series(r, PROGRAM, "REV-B", LABELS)[-1] for r in (rows_of(), rows["REV-B"]))
    assert before["tcpi"] != after["tcpi"] and before["vac"] != after["vac"], "control: the budget moves both"
    with serve(tmp_path / "by_version", s, monkeypatch) as w:
        for version in VERSIONS:
            _state_row(w, "fin_tcpi", "tcpi", version, None, rows[version])
            _state_row(w, "fin_vac_cpi", "vac", version, None, rows[version])
            status, body = w.ask(CANDIDATES, period=LABELS[-1], version=version)
            assert status == 200, (version, body)
            assert base._served_candidates(body) == base.candidates(rows[version], PROGRAM, version, LABELS[-1]), version


def test_every_refusal_the_guide_quotes_is_one_of_section_ten():
    table = set(refusal_quotes())
    spans = {m.strip() for m in _SPAN.findall(prose_without_fences())}
    assert spans and spans <= table, spans - table


def test_the_guides_overlay_values_carry_every_default_row_and_the_added_ones():
    """Helm replaces a list whole, so the guide's block must hold the chart's default rows, plus what it adds.

    A row marked `when: <flag>` renders only while the block sets `policyOverlay.<flag>` true, so the contracts and
    calendar rows count only if they render.
    """
    shipped = yaml.safe_load((REPO / "helm" / "invincible-agent" / "values.yaml").read_text(encoding="utf-8"))
    defaults = shipped["policyOverlay"]["components"]
    guide = yaml.safe_load(guide_blocks()["overlay_values"])["policyOverlay"]
    assert guide["enabled"] is True and guide["ref"], "enabled and ref must be set in the block"
    for component in ("engine-fin", "cortex-bff"):
        assert defaults[component], f"the chart has no default rows for {component}"
        rows = guide["components"][component]
        for row in defaults[component]:
            assert row in rows, f"{component}: the chart's default row {row} is missing from the guide's block"
        renders = [r for r in rows if "when" not in r or guide.get(r["when"]) is True]
        assert any(r["dir"] == "contracts" and r["env"] == "DATASET_CONTRACT_DIR" for r in renders), (
            f"{component} has no contracts row that renders"
        )
        assert any(r["dir"] == "fin_calendar" and r["env"] == "FIN_CALENDAR_OVERLAY_DIRS" for r in renders), (
            f"{component} has no calendar row that renders"
        )
