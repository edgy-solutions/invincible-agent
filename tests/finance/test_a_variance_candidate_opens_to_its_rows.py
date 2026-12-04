"""A variance candidate opens to its rows, through the REAL routes.

Each candidate of a variance-candidates answer carries `row_count` (the rows its amount was computed
from, in its category's range) and, when the receipt has an as-of string, an opaque `drill` that
`fin_drill_rows` opens to exactly those rows under the candidate's element. The envelope carries
`limits` and, without an as-of, `drill_unavailable`. Every count and every opened row set is held to
an ORACLE that reads the fixture CSV with `csv` and adds with `Decimal`, and imports nothing from
`agent_fleet`. The figures of the answer are held to goldens recorded from master BEFORE the change.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_a_variance_candidate_opens_to_its_rows.py
"""
from __future__ import annotations

import contextlib
import csv
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, drill  # noqa: E402
from agent_fleet.finance_agent import variance_selection as vs  # noqa: E402
from tests.finance.test_a_flow_total_reads_one_period_or_through_it import (  # noqa: E402
    B_DIR, PROG_B, URN_B, _yaml, contracts_raw,
)
from tests.finance.test_a_program_declares_its_variance_selection import (  # noqa: E402
    B_SEL, B_SPEC, FN_B, FN_EV, SAMPLE_ROWS, SAMPLE_SEL, b_frame, ev_frame,
)
from tests.finance.test_a_series_point_and_a_walk_total_open_to_their_rows import (  # noqa: E402
    _post, answer, engine, page, served_world, walk,
)
from tests.finance.test_an_amount_opens_to_the_rows_it_was_computed_from import LATER  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env  # noqa: E402,F401
from tests.finance.test_variance_decomposition_over_the_ev_fixture import ALLOWED, PROGRAM, ROW_URN  # noqa: E402

GOLDENS = Path(__file__).parent / "goldens" / "variance_candidates_before.json"
#: What the change adds to the envelope; the figures are everything else.
ADDED = ("row_count", "drill", "limits", "drill_unavailable")
B_LABELS = [f"P{n}" for n in range(1, 13)]
EV_LABELS = [f"FY26-{n:02d}" for n in range(1, 13)]
SELECTIONS = {
    "standard": "program_id: PRG-B\nform: standard\n",
    "wbs2": "program_id: PRG-B\nform: count\nlevel: wbs_2\ncount: 4\n",
}


# -- the worlds -------------------------------------------------------------------------------

def b_budget_frame():
    """Program B's fixture rows with the stocks a completion variance needs: `bac` constant within a work
    package, `eac_reported` moving every period, so the latest row of a work package is not its last
    string and not its first."""
    base = b_frame().to_dicts()
    wps = sorted({r["work_package"] for r in base})
    order = {label: i for i, label in enumerate(B_LABELS)}
    for r in base:
        k = wps.index(r["work_package"]) + 1
        r["bac"] = 100_000 * k
        r["eac_reported"] = 100_000 * k + 1_000 * order[r["period"]] * (-1) ** k + 7 * k
    return pl.DataFrame(base)


def b_budget_contract():
    raw = _yaml(B_DIR / "contracts" / "program_b.yaml")
    raw["columns"] = raw["columns"] + [
        {"name": "bac", "type": "integer", "unit": "USD", "required": False, "nullable": False,
         "constant_within": ["work_package"], "additive_over": ["work_package"]},
        {"name": "eac_reported", "type": "integer", "unit": "USD", "required": False, "nullable": False,
         "additive_over": ["work_package"]}]
    return raw


def b_row(budget):
    raw = _yaml(B_DIR / "measure_verbs" / "fin_b_variance_candidates.yaml")
    if budget:
        raw["inputs"]["dataset"]["value"]["variances"].update(budget="bac", estimate="eac_reported")
    return raw


def selection_dir(tmp, name):
    d = tmp / f"sel-{name}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "program_b.yaml").write_text(SELECTIONS[name], encoding="utf-8")
    return d


@contextlib.contextmanager
def world(monkeypatch, tmp, kind, selection=None):
    """kind: `ev` (the sample's row and selection), `b` (the fixture's: no budget, a threshold selection)
    or `bb` (program B read with a budget and an estimate, under a tmp selection)."""
    if kind == "ev":
        rows, contracts, frames, sel = ({FN_EV: _yaml(SAMPLE_ROWS / f"{FN_EV}.yaml")}, contracts_raw(),
                                        {ROW_URN: ev_frame()}, str(SAMPLE_SEL))
    elif kind == "b":
        rows, contracts, frames, sel = {FN_B: b_row(False)}, contracts_raw(), {URN_B: b_frame()}, str(B_SEL)
    else:
        contracts = contracts_raw()
        contracts["program_b"] = b_budget_contract()
        rows, frames, sel = {FN_B: b_row(True)}, {URN_B: b_budget_frame()}, str(selection_dir(tmp, selection))
    monkeypatch.setenv(vs._ENV, sel)
    (tmp / f"w-{kind}-{selection}").mkdir(parents=True, exist_ok=True)
    with served_world(monkeypatch, tmp / f"w-{kind}-{selection}", rows, contracts, frames) as w:
        w.fn, w.program = (FN_EV, PROGRAM) if kind == "ev" else (FN_B, PROG_B)
        yield w


#: (case id, kind, selection, period): every figure these answer is held to master's.
CASES = [
    ("ev-FY26-05", "ev", None, "FY26-05"), ("ev-FY26-03", "ev", None, "FY26-03"),
    ("b-P10", "b", None, "P10"), ("b-P2", "b", None, "P2"), ("b-P12", "b", None, "P12"),
    ("bb-standard-P10", "bb", "standard", "P10"), ("bb-standard-P2", "bb", "standard", "P2"),
    ("bb-standard-P11", "bb", "standard", "P11"), ("bb-wbs2-P10", "bb", "wbs2", "P10"),
    ("bb-wbs2-P12", "bb", "wbs2", "P12"),
]


#: `artifact_id` hashes the rows as served (`main._artifact_id`). As for every other shape that opens to
#: rows (a built-in, a walk, a series), it is minted AFTER `row_count` and `drill` are added, so it moves
#: with them. It is therefore not one of master's figures.
NOT_FIGURES = (*ADDED, "artifact_id")


def figures_of(env):
    return {k: v for k, v in env.items() if k not in NOT_FIGURES} | {
        "rows": [{k: v for k, v in r.items() if k not in ADDED} for r in env["rows"]]}


# -- the oracle: the fixture CSV, `csv` to read it, Decimal to add; nothing from agent_fleet -------

FRAMES = {"ev": ev_frame, "b": b_frame, "bb": b_budget_frame}
LABELS = {"ev": EV_LABELS, "b": B_LABELS, "bb": B_LABELS}
PROGRAMS = {"ev": PROGRAM, "b": PROG_B, "bb": PROG_B}
#: The columns a candidate's path names, by the level its selection reads at.
PATH_COLS = {"standard": ("wbs_1", "wbs_2", "wbs_3", "wbs_4", "control_account"), "wbs2": ("wbs_1", "wbs_2"),
             None: ("wbs_1", "wbs_2", "wbs_3", "wbs_4", "control_account")}
KEY = ("work_package", "period")
RANGE_OF = {"cv_current": "current", "sv_current": "current", "cv_cumulative": "cumulative",
            "sv_cumulative": "cumulative", "vac": "completion"}
#: amount = first column less second, summed over the category's rows.
AMOUNT_OF = {"cv_current": ("bcwp", "acwp"), "cv_cumulative": ("bcwp", "acwp"),
             "sv_current": ("bcwp", "bcws"), "sv_cumulative": ("bcwp", "bcws"), "vac": ("bac", "eac_reported")}
CENT = Decimal("0.01")


def csv_rows(kind, tmp):
    """The fixture as a CSV file, read back with `csv`: strings, as a person's spreadsheet holds them."""
    path = tmp / f"fixture-{kind}.csv"
    FRAMES[kind]().write_csv(path)
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def oracle_rows(rows, kind, category, period):
    """The rows a category's amount comes from: the program's, by CALENDAR POSITION (a label's place
    in the list, never its spelling); `current` the period's own, `cumulative` at or before it,
    `completion` each work package's latest at or before it."""
    labels = LABELS[kind]
    at = labels.index(period)
    upto = [r for r in rows if r["program_id"] == PROGRAMS[kind] and labels.index(r["period"]) <= at]
    which = RANGE_OF[category]
    if which == "cumulative":
        return upto
    if which == "current":
        return [r for r in upto if r["period"] == period]
    latest = {}
    for r in upto:
        latest[r["work_package"]] = max(latest.get(r["work_package"], -1), labels.index(r["period"]))
    return [r for r in upto if labels.index(r["period"]) == latest[r["work_package"]]]


def under(rows, cols, path):
    return [r for r in rows if tuple(r[c] for c in cols) == tuple(path)]


def oracle_amount(rows, category):
    plus, minus = AMOUNT_OF[category]
    return sum((Decimal(r[plus]) - Decimal(r[minus]) for r in rows), Decimal(0)).quantize(CENT)


def candidate_path(row):
    return tuple(json.loads(row["identity"])[:-1])


def keys(rows):
    return sorted(tuple(r[c] for c in KEY) for r in rows)


def cols_of(kind, selection):
    return ("control_account",) if kind == "ev" else PATH_COLS[selection]


def ask(w, period):
    return answer(w, w.fn, w.program, period=period)


# -- 1. the figures are master's ---------------------------------------------------------------------

@pytest.mark.parametrize("cid, kind, selection, period", CASES, ids=[c[0] for c in CASES])
def test_the_figures_and_order_are_those_master_served(monkeypatch, tmp_path, cid, kind, selection, period):
    golden = json.loads(GOLDENS.read_text(encoding="utf-8"))[cid]
    with world(monkeypatch, tmp_path, kind, selection) as w:
        env = ask(w, period)
    assert figures_of(env) == {k: v for k, v in golden.items() if k != "artifact_id"}
    assert set(env) - set(golden) == {"limits"}, "the answer adds `limits` and nothing else"
    assert env["limits"] == {"max_rows": asset_inputs.drill_max_rows()}
    assert all("row_count" in r and "drill" in r for r in env["rows"])


# -- 2. every candidate opens to the oracle's rows --------------------------------------------------

SWEEP = [c for c in CASES if c[0] != "b-P12" and c[0] != "ev-FY26-03"]


@pytest.mark.parametrize("cid, kind, selection, period", SWEEP, ids=[c[0] for c in SWEEP])
def test_every_candidate_counts_and_opens_exactly_its_oracle_rows(monkeypatch, tmp_path, cid, kind, selection, period):
    csv_data = csv_rows(kind, tmp_path)
    cols = cols_of(kind, selection)
    with world(monkeypatch, tmp_path, kind, selection) as w:
        env = ask(w, period)
        seen = set()
        for r in env["rows"]:
            category, path = r["category_id"], candidate_path(r)
            want = under(oracle_rows(csv_data, kind, category, period), cols, path)
            assert want, "the oracle holds no rows for a listed candidate"
            seen.add(RANGE_OF[category])
            assert r["row_count"] == len(want), (path, category)
            assert Decimal(r["amount_exact"]) == oracle_amount(want, category), (path, category)
            opened, total = walk(w, r["drill"])
            assert keys(opened) == keys(want), (path, category)
            assert total == r["row_count"] == len(opened)
    assert seen == ({"current", "cumulative"} if kind == "b" else {"current", "cumulative", "completion"})


# -- 3. periods by place, not by string -----------------------------------------------------------

def opened_rows(w, env):
    return {(candidate_path(r), r["category_id"]): walk(w, r["drill"])[0] for r in env["rows"]}


def test_p10_comes_after_p2_current_cumulative_and_completion_follow_the_calendar(monkeypatch, tmp_path):
    assert B_LABELS.index("P10") > B_LABELS.index("P2") and "P10" < "P2"      # the calendar, and the alphabet
    with world(monkeypatch, tmp_path, "bb", "standard") as w:
        at10 = opened_rows(w, ask(w, "P10"))
        at2 = opened_rows(w, ask(w, "P2"))
    # at P10 the cumulative range holds a P2 row, which a string cut `<= "P10"` would drop ...
    assert any(r["period"] == "P2" for (p, c), rows in at10.items() if c == "cv_cumulative" for r in rows)
    # ... the current range holds P10 alone ...
    assert all({r["period"] for r in rows} == {"P10"} for (p, c), rows in at10.items() if c == "cv_current")
    # ... and a work package of the completion range is its LATEST row: P10, not P2 (the string maximum)
    wp_a = [r for (p, c), rows in at10.items() if c == "vac" for r in rows if r["work_package"] == "WP-A"]
    assert [r["period"] for r in wp_a] == ["P10"]
    # at P2 nothing later by place is read, though "P10" sorts before "P2"
    assert all(r["period"] in ("P1", "P2") for rows in at2.values() for r in rows)
    assert any(r["period"] == "P2" for rows in at2.values() for r in rows)


# -- 4. no as-of: counted, never opened ---------------------------------------------------------------

def test_a_receipt_with_no_as_of_counts_its_rows_and_opens_none(monkeypatch, tmp_path):
    csv_data = csv_rows("bb", tmp_path)
    cols = cols_of("bb", "standard")
    with world(monkeypatch, tmp_path, "bb", "standard") as w:
        w.gate.as_of = None
        env = ask(w, "P10")
    assert env["drill_unavailable"] == "as_of_unavailable"
    assert env["rows"] and all("drill" not in r for r in env["rows"])
    for r in env["rows"]:
        want = under(oracle_rows(csv_data, "bb", r["category_id"], "P10"), cols, candidate_path(r))
        assert r["row_count"] == len(want)


def test_an_as_of_that_moved_makes_the_drill_stale(monkeypatch, tmp_path):
    with world(monkeypatch, tmp_path, "bb", "standard") as w:
        value = ask(w, "P10")["rows"][0]["drill"]
        w.gate.as_of = LATER
        status, body = page(w, value)
    assert status == 409, body


# -- 5. refusals, each before any read ---------------------------------------------------------------

def forged(value, params=None, **changes):
    """`value` with its params changed (None deletes a name) and/or other fields of its document replaced."""
    doc = drill.decode(value)
    for name, v in (params or {}).items():
        if v is None:
            doc["params"].pop(name)
        else:
            doc["params"][name] = v
    doc.update(changes)
    return drill.encode(**doc)


@pytest.fixture
def opened(monkeypatch, tmp_path):
    """A world over program B with a budget, its answer at P10, and a record of every selection lookup."""
    with world(monkeypatch, tmp_path, "bb", "standard") as w:
        w.env = ask(w, "P10")
        w.value = w.env["rows"][0]["drill"]
        w.looked = []
        real = vs.selection_for
        monkeypatch.setattr(vs, "selection_for", lambda program: w.looked.append(program) or real(program))
        w.gate.asked.clear()
        yield w


def refused(w, value, status):
    got, body = page(w, value)
    assert got == status, (got, body)
    assert w.gate.asked == [], "a refused drill read the asset"
    return body


def test_the_unforged_value_opens(opened):
    status, body = page(opened, opened.value)
    assert status == 200 and body["total_count"] == opened.env["rows"][0]["row_count"]


def test_a_changed_module_is_stale(opened):
    refused(opened, forged(opened.value, module_sha256="0" * 64), 409)


def test_a_param_added_or_missing_is_stale(opened):
    refused(opened, forged(opened.value, {"extra": "x"}), 409)
    refused(opened, forged(opened.value, {"period": None}), 409)
    refused(opened, forged(opened.value, {"category": None}), 409)


def test_an_unknown_category_members_or_an_empty_path_are_invalid(opened):
    refused(opened, forged(opened.value, {"category": "nope"}), 400)
    path = drill.decode(opened.value)["path"]
    refused(opened, forged(opened.value, members=[path]), 400)
    refused(opened, forged(opened.value, path=[]), 400)


def test_a_period_outside_the_calendar_is_refused_before_any_read(opened):
    refused(opened, forged(opened.value, {"period": "P99"}), 422)


def test_a_program_the_caller_cannot_see_is_refused_and_the_selection_is_not_consulted(opened):
    refused(opened, forged(opened.value, {"program_id": "PRG-NOBODY"}), 403)
    assert opened.looked == []


def test_a_selection_that_dropped_the_category_makes_the_drill_stale(monkeypatch, tmp_path, opened):
    cat = drill.decode(opened.value)["params"]["category"]
    other = "sv_cumulative" if cat != "sv_cumulative" else "cv_cumulative"
    d = tmp_path / "sel-dropped"
    d.mkdir()
    (d / "program_b.yaml").write_text(
        f'program_id: PRG-B\nform: threshold\nthresholds:\n  {other}: {{amount: "1"}}\n', encoding="utf-8")
    monkeypatch.setenv(vs._ENV, str(d))
    refused(opened, opened.value, 409)
    assert opened.looked == ["PRG-B"]


def test_a_selection_whose_level_changed_makes_the_drill_stale(monkeypatch, tmp_path, opened):
    monkeypatch.setenv(vs._ENV, str(selection_dir(tmp_path, "wbs2")))
    refused(opened, opened.value, 409)


def test_a_drill_served_at_a_higher_level_is_stale_under_the_standard(monkeypatch, tmp_path):
    with world(monkeypatch, tmp_path, "bb", "wbs2") as w:
        value = ask(w, "P10")["rows"][0]["drill"]
        monkeypatch.setenv(vs._ENV, str(selection_dir(tmp_path, "standard")))
        w.gate.asked.clear()
        status, body = page(w, value)
        assert status == 409, body
        assert w.gate.asked == []


def test_a_completion_drill_on_a_row_with_no_budget_is_stale(monkeypatch, tmp_path):
    with world(monkeypatch, tmp_path, "b", None) as w:
        value = ask(w, "P10")["rows"][0]["drill"]
        w.gate.asked.clear()
        status, body = page(w, forged(value, {"category": "vac"}))
        assert status == 409, body
        assert w.gate.asked == []


# -- 6. the cell, the budget guard, the page's scope, the empty element ---------------------------------

def test_a_caller_with_no_cell_is_refused_as_the_measure_refuses_and_nothing_is_read(monkeypatch, opened):
    """A drill value is encoded, not signed: the cell check is all that stands between an edited value and
    another cell's rows. It follows the program check and precedes the selection and the read."""
    row = next(r for r in opened.declared.values() if r.measure_id == opened.fn)
    assert row.cells, "the row declares cells, so the cell check is not the built-in's early return"
    with monkeypatch.context() as m:
        m.setattr(engine, "_held_domains", lambda caller: frozenset())
        status, body = _post(opened, ALLOWED, opened.fn, {"program_id": opened.program, "period": "P10"})
        assert status == 403 and body["detail"]["error"] == "measure_not_in_cell", body
        opened.gate.asked.clear()
        opened.looked.clear()
        assert page(opened, opened.value) == (status, body)
        assert opened.gate.asked == [], "a caller without the cell was read for"
        assert opened.looked == [], "the selection was consulted before the cell"
    status, body = page(opened, opened.value)
    assert status == 200 and body["total_count"] == opened.env["rows"][0]["row_count"]


def test_a_completion_drill_with_no_budget_is_refused_by_the_guard_not_the_selection(monkeypatch, tmp_path):
    """A selection that DECLARES `vac` over a row that carries no budget: the guard is the only refusal
    that can fire before the selection is consulted."""
    d = tmp_path / "sel-vac"
    d.mkdir()
    (d / "program_b.yaml").write_text(
        'program_id: PRG-B\nform: threshold\nthresholds:\n  cv_current: {amount: "1"}\n  vac: {amount: "1"}\n',
        encoding="utf-8")
    with world(monkeypatch, tmp_path, "b", None) as w:
        monkeypatch.setenv(vs._ENV, str(d))
        env = ask(w, "P10")
        assert {r["category_id"] for r in env["rows"]} <= {"cv_current"}, "the row carries no budget: vac is not listed"
        assert vs.selection_for(PROG_B).categories[-1].id == "vac", "the selection declares vac"
        value = env["rows"][0]["drill"]
        assert page(w, value)[0] == 200, "the control: the unforged value opens"
        w.gate.asked.clear()
        w.looked = []
        real = vs.selection_for
        monkeypatch.setattr(vs, "selection_for", lambda program: w.looked.append(program) or real(program))
        status, body = page(w, forged(value, {"category": "vac"}))
        assert (status, body["detail"]["error"]) == (409, "drill_stale"), body
        assert w.gate.asked == [] and w.looked == [], "the guard refuses before the selection and the read"


@pytest.mark.parametrize("category, phrase, other", [
    ("cv_current", "Read: period P10 alone.", "cumulative"),
    ("sv_cumulative", "Read: period P10, cumulative.", "alone"),
    ("vac", "Read: period P10, cumulative.", "alone"),
])
def test_the_drill_page_names_the_scope_of_its_range(opened, category, phrase, other):
    """`current` reads the period alone; `cumulative` and `completion` read through it. The words are
    held here literally, not by calling the engine."""
    row = next(r for r in opened.env["rows"] if r["category_id"] == category)
    status, body = page(opened, row["drill"])
    assert status == 200, body
    assert phrase in body["data_provenance"], body["data_provenance"]
    assert other not in body["data_provenance"].split("Read:")[1].split(".")[0]


def test_an_element_with_no_row_in_the_current_period_is_not_in_the_model(monkeypatch, tmp_path):
    """A served `current` candidate always has rows (a zero amount is not ranked), so the range is empty
    only when the asset's rows changed under the same as-of. Serve P10, then hold the asset without one
    element's P10 rows: the drill selects nothing. The refusal follows the read:
    the read was made and no row was served."""
    with world(monkeypatch, tmp_path, "bb", "standard") as w:
        env = ask(w, "P10")
        cand = next(r for r in env["rows"] if r["category_id"] == "cv_current")
        element = candidate_path(cand)[-1]
        base = w.gate.frames[URN_B]
        gap = base.filter(~((pl.col("control_account") == element) & (pl.col("period") == "P10")))
        assert gap.height < base.height
        assert page(w, cand["drill"])[0] == 200, "the control: before the rows moved it opens"
        w.gate.frames[URN_B] = gap
        w.gate.asked.clear()
        status, body = page(w, cand["drill"])
        assert status == 422 and PROG_B in body["detail"]["not_in_model"], body
        assert len(w.gate.asked) == 1, "the read was made"
        assert "rows" not in body["detail"] and "rows" not in body
