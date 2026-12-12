"""A ranked driver opens to its rows, through the REAL routes (the drill, phase 2: `fin_variance_drivers`).

Over the dataset, every ranked row of the answer carries `row_count` and an opaque `drill` value, the
answer carries `limits.max_rows`, and `fin_drill_rows` / `POST /drill_rows/download` accept the value.
The population is the answer's own, read from it and never typed: every ranked row, over BOTH shipped
contracts' worlds, both levels, both variance kinds, no window and a two-period window, `top_n` small
(the tail withheld) and large. The oracle is built here: exact sums of the drilled rows, and polars filters
of the served frame.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_a_ranked_driver_opens_to_its_rows.py
"""
from __future__ import annotations

import csv
import hashlib
import inspect
import io
import json
import logging
from decimal import Decimal
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, drill, measure_verbs, measures  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent.entities import fiscal_periods  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, BOB, ONE, ROW_URN, _clean_env, token, world,
)
from tests.finance.test_a_flow_row_draws_to_its_declared_depth import b_frame  # noqa: E402
from tests.finance.test_an_amount_opens_to_the_rows_it_was_computed_from import (  # noqa: E402
    AS_OF, LATER, MovingGate,
)
from tests.finance.test_fin_inputs_resolver import _BUILT_IN_PARAMS  # noqa: E402
from tests.finance.test_the_built_ins_read_the_contracts_calendar import CALS, declare  # noqa: E402

FN = "fin_variance_drivers"
LEVELS = ("control_account", "work_package")
KINDS = ("cost", "schedule")
MONEY = ("bcws", "bcwp", "acwp")


# -- the world: the served frame has variance in it, and the gate's as-of is the test's --------------

def _with_variance(frame):
    """`bcwp` and `acwp` move off `bcws` by amounts that differ by row, so rows have variances."""
    i = pl.int_range(pl.len())
    return frame.with_columns(
        (pl.col("bcws") + 0.25 * (i % 3 + 1)).alias("bcwp"),
        (pl.col("bcws") + 0.5 + 0.25 * (i % 5)).alias("acwp"))


@pytest.fixture
def served(world, monkeypatch):
    """The `world` with its asset served by a gate whose receipt as-of the test can move."""
    frame = _with_variance(world.frame)
    gate = MovingGate({ROW_URN: frame})
    gate.granted = set(world.gate.granted)
    monkeypatch.setattr(engine.asset_inputs, "_load_client", gate.load)
    world.gate, world.frame = gate, frame
    world.one = frame.filter(pl.col(world.contract.scope) == ONE)
    present = set(world.one["period"].to_list())
    world.periods = [p for p in fiscal_periods() if p in present]
    assert len(world.periods) >= 5
    return world


def serve(world, frame):
    world.gate.frames[ROW_URN] = frame
    world.one = frame.filter(pl.col(world.contract.scope) == ONE)


def call(world, who, fn, params):
    world._bearer(who)
    r = world.client.post(f"/measure/{fn}", json={"params": params, "user_email": who},
                          headers={"Authorization": f"Bearer {token(who)}"})
    return r.status_code, r.json()


def download(world, who, value, **params):
    world._bearer(who)
    return world.client.post("/drill_rows/download", json={"params": {"drill": value, **params}, "user_email": who},
                             headers={"Authorization": f"Bearer {token(who)}"})


def answer(world, who=ALICE, program=ONE, **params):
    status, env = call(world, who, FN, {"program_id": program, **params})
    assert status == 200, env
    return env


def page(world, value, offset=0, limit=7, who=ALICE):
    return call(world, who, drill.DRILL_FN, {"drill": value, "offset": offset, "limit": limit})


def walk(world, value, limit=7):
    """Every row under `value`, page after page, and the total every page said."""
    rows, offset, total = [], 0, None
    while total is None or offset < total:
        status, got = page(world, value, offset, limit)
        assert status == 200, got
        total = got["total_count"] if total is None else total
        assert got["total_count"] == total, "the total moved between pages"
        rows.extend(got["rows"])
        offset += limit
    return rows, total


def key(row):
    return json.dumps(row, sort_keys=True)


def exact(rows, column):
    return sum((Decimal(r[f"{column}_exact"]) for r in rows), Decimal(0))


def grid(world):
    """Every combination the answer is asked at, with its window's periods (None: none was given)."""
    two = [world.periods[3], world.periods[1]]           # given out of order, on purpose
    for level in LEVELS:
        for kind in KINDS:
            for window in (None, two):
                for top_n in (2, 1000):
                    yield level, kind, window, top_n


def ask(world, level, kind, window, top_n):
    params = {"level": level, "variance_kind": kind, "top_n": top_n}
    if window is not None:
        params["window"] = window
    return answer(world, **params)


# -- 1. every ranked row opens to the rows its amount was computed from ---------------------------------

def test_1_every_ranked_row_opens_to_rows_that_sum_to_its_amounts(served):
    seen = outside = truncated = 0
    for level, kind, window, top_n in grid(served):
        env = ask(served, level, kind, window, top_n)
        assert env["limits"] == {"max_rows": asset_inputs.drill_max_rows()}
        assert env["rows"], (level, kind, window, top_n)
        truncated += any(r.get("node_kind") == "other" for r in env["rows"])
        in_window = served.one if window is None else served.one.filter(pl.col("period").is_in(window))
        # the remainder row has no entity of its own: it is opened and held to its oracle in
        # test_the_ranking_serves_its_remainder_as_one_row.py
        for row in (r for r in env["rows"] if r["node_kind"] == "item"):
            seen += 1
            value = row["drill"]
            assert isinstance(value, str) and value.startswith("fd1."), (level, kind, row["entity_id"])
            rows, total = walk(served, value, 7)
            assert total == row["row_count"] == len(rows), (level, kind, row["entity_id"])
            assert len({key(r) for r in rows}) == len(rows), "a row served twice"
            for column in MONEY:
                assert exact(rows, column) == Decimal(row[f"{column}_exact"]), (level, kind, row["entity_id"], column)
            sums = {"cost": exact(rows, "bcwp") - exact(rows, "acwp"),
                    "schedule": exact(rows, "bcwp") - exact(rows, "bcws")}
            assert sums[kind] == Decimal(row["contribution_exact"]), (level, kind, row["entity_id"])
            oracle = in_window.filter(pl.col(level) == row["entity_id"])        # the frame, not the engine
            assert total == oracle.height and {r["work_package"] for r in rows} == set(oracle["work_package"].to_list())
            if window is not None:
                assert {r["period"] for r in rows} <= set(window), "a row outside the window was drilled"
            elif {r["period"] for r in rows} - {served.periods[1], served.periods[3]}:
                outside += 1
    assert seen > 30 and truncated, (seen, truncated)
    assert outside, "the control: with no window, rows outside the two-period window are drilled"


def test_1_a_page_cites_the_read_it_was_served_from(served):
    value = answer(served)["rows"][0]["drill"]
    status, got = page(served, value)
    assert status == 200 and got["data_source"] == {"kind": "asset", "urn": ROW_URN}
    assert f"Source: {ROW_URN}" in got["data_provenance"] and AS_OF in got["data_provenance"]


def test_1_a_built_in_that_does_not_open_carries_no_limits(served):
    quiet = 0
    for fn in sorted(set(measures.OUTPUT_URI) - {drill.DRILL_FN, FN}):
        status, env = call(served, ALICE, fn, {"program_id": ONE, **_BUILT_IN_PARAMS.get(fn, {})})
        if status == 200 and env["data_source"]["kind"] == "asset":
            quiet += 1
            assert "limits" not in env, fn
    assert quiet and "limits" in answer(served), "the control: built-ins answered from the asset, and the one that opens has it"


# -- 2. the seed is as it was ------------------------------------------------------------------------

def _seed_row():
    return measure_verbs.SourceRow(measure_id=FN, source=measure_verbs.SOURCE_SEED, source_reason="a test reason",
                                   ratified_by="a test")


def _plain(env):
    return json.dumps(env, sort_keys=True)


def test_2_with_no_dataset_the_answer_has_none_of_the_three_keys(served, monkeypatch):
    seed = served.seed_program.program_id
    monkeypatch.delenv("FIN_DATASET_URN")
    env = answer(served, program=seed)
    assert "limits" not in env and all("row_count" not in r and "drill" not in r for r in env["rows"])
    assert env["rows"] or served.contract.contract_id == "program_b", "the seed ranks rows (Program B's calendar has none of its periods)"
    monkeypatch.setattr(drill, "annotate_builtin", lambda *a, **k: None)
    assert _plain(answer(served, program=seed)) == _plain(env)


def test_2_a_seed_row_answers_from_the_seed_with_none_of_the_three_keys(served, monkeypatch):
    seed = served.seed_program.program_id
    monkeypatch.setitem(engine.SOURCES, FN, _seed_row())
    env = answer(served, program=seed)
    assert env["data_source"]["kind"] == "seed"
    assert "limits" not in env and all("row_count" not in r and "drill" not in r for r in env["rows"])
    assert env["rows"] or served.contract.contract_id == "program_b", "the seed ranks rows (Program B's calendar has none of its periods)"
    monkeypatch.setattr(drill, "annotate_builtin", lambda *a, **k: None)
    assert _plain(answer(served, program=seed)) == _plain(env)


# -- 3. a receipt with no as-of -------------------------------------------------------------------------

def test_3_a_receipt_with_no_as_of_counts_and_drills_nothing(served, caplog):
    served.gate.as_of = None
    with caplog.at_level(logging.INFO):
        env = answer(served, level="work_package")
    assert env["rows"] and all(isinstance(r["row_count"], int) and r["row_count"] > 0 for r in env["rows"])
    assert all("drill" not in r for r in env["rows"])
    assert env["limits"] == {"max_rows": asset_inputs.drill_max_rows()}
    assert f"fin.drill_unavailable measure={FN} reason=as_of_unavailable" in caplog.text
    served.gate.as_of = ""
    assert all("drill" not in r for r in answer(served)["rows"]), "an empty as-of is no as-of"


# -- 4. the data moved ------------------------------------------------------------------------------------

def test_4_a_moved_as_of_serves_no_row(served):
    value = answer(served)["rows"][0]["drill"]
    assert page(served, value)[0] == 200                                    # the control
    served.gate.as_of = LATER
    status, body = page(served, value)
    assert status == 409 and body["detail"]["error"] == "as_of_moved" and "rows" not in body["detail"]
    assert body["detail"]["answer_as_of"] == AS_OF and body["detail"]["data_as_of"] == LATER
    assert download(served, ALICE, value).status_code == 409


# -- 5. a value that is not the one served is refused before any read ----------------------------------------

def _doc(value):
    return drill.decode(value)


def _tamper(doc, **change):
    out = json.loads(json.dumps(doc))
    for k, v in change.items():
        if k == "params":
            out["params"] = {**out["params"], **{a: b for a, b in v.items() if b is not None}}
            for a, b in v.items():
                if b is None:
                    out["params"].pop(a)
        else:
            out[k] = v
    return drill._canonical(out)


def test_5_a_value_the_engine_did_not_serve_is_refused_before_any_read(served, monkeypatch):
    windowed = answer(served, window=[served.periods[1], served.periods[3]])["rows"][0]["drill"]
    plain = answer(served)["rows"][0]["drill"]
    win = _doc(windowed)["params"]["window"]
    a, b = served.periods[1], served.periods[3]
    for value in (plain, windowed):
        assert page(served, value)[0] == 200 and download(served, ALICE, value).status_code == 200  # the control
    invalid = {
        "an unknown level": _tamper(_doc(plain), params={"level": "wbs_2"}),
        "a level that is not a column": _tamper(_doc(plain), params={"level": "no_such_column"}),
        "a two-element path": _tamper(_doc(plain), path=[_doc(plain)["path"][0], "x"]),
        "an empty path": _tamper(_doc(plain), path=[]),
        "members set": _tamper(_doc(plain), members=[_doc(plain)["path"]]),
        "an empty members list": _tamper(_doc(plain), members=[]),
        "a window with spaces": _tamper(_doc(windowed), params={"window": json.dumps([a, b])}),
        "a window out of order": _tamper(_doc(windowed), params={"window": json.dumps([b, a], separators=(",", ":"))}),
        "a window with a repeat": _tamper(_doc(windowed), params={"window": json.dumps([a, a], separators=(",", ":"))}),
        "an empty window list": _tamper(_doc(windowed), params={"window": "[]"}),
        "a window that is not a list": _tamper(_doc(windowed), params={"window": json.dumps(a)}),
        "a window of non-strings": _tamper(_doc(windowed), params={"window": "[1]"}),
        "a window that is not JSON": _tamper(_doc(windowed), params={"window": "["}),
        "a window nested past the parser's depth": _tamper(_doc(windowed), params={"window": "[" * 5000 + "]" * 5000}),
    }
    stale = {
        "an extra param": _tamper(_doc(plain), params={"top_n": "3"}),
        "a missing level": _tamper(_doc(plain), params={"level": None}),
        "a changed module sha": _tamper(_doc(plain), module_sha256="0" * 64),
    }
    assert win == json.dumps([a, b], separators=(",", ":"))
    gate = served.gate
    for table, code, status in ((invalid, "drill_invalid", 400), (stale, "drill_stale", 409)):
        for what, value in table.items():
            before = len(gate.asked)
            got, body = page(served, value)
            assert (got, body["detail"]["error"]) == (status, code), what
            dl = download(served, ALICE, value)
            assert (dl.status_code, dl.json()["detail"]["error"]) == (status, code), what
            assert len(gate.asked) == before, f"{what}: the gate was asked"
    # what the engine now holds differs from what the value claims
    before = len(gate.asked)
    with monkeypatch.context() as m:
        m.setitem(engine.SOURCES, FN, _seed_row())
        assert (page(served, plain)[0], page(served, plain)[1]["detail"]["error"]) == (409, "drill_stale")
        assert download(served, ALICE, plain).status_code == 409
    with monkeypatch.context() as m:
        m.delenv("FIN_DATASET_URN")
        assert (page(served, plain)[0], page(served, plain)[1]["detail"]["error"]) == (409, "drill_stale")
        assert download(served, ALICE, plain).status_code == 409
    assert len(gate.asked) == before, "the gate was asked"
    assert page(served, plain)[0] == 200                                     # the control, restored


def test_5_a_window_naming_an_unknown_period_is_the_measures_own_422(served):
    windowed = answer(served, window=[served.periods[1], served.periods[3]])["rows"][0]["drill"]
    value = _tamper(_doc(windowed), params={"window": json.dumps(["NO-SUCH-PERIOD"], separators=(",", ":"))})
    status, body = call(served, ALICE, FN, {"program_id": ONE, "window": ["NO-SUCH-PERIOD"]})
    got = page(served, value)
    assert status == 422 and got[0] == 422
    assert got[1]["detail"]["not_in_model"] == body["detail"]["not_in_model"], "the old key and words stay"


# -- 6. the caller is the measure's own caller ---------------------------------------------------------------

def test_6_a_caller_without_the_asset_grant_is_refused_as_the_measure_refuses(served):
    value = answer(served)["rows"][0]["drill"]
    served.gate.granted.discard(ALICE)
    status, body = call(served, ALICE, FN, {"program_id": ONE})
    assert status == 403 and body["detail"]["status"] == "access_denied"
    assert page(served, value) == (status, body)
    dl = download(served, ALICE, value)
    assert (dl.status_code, dl.json()) == (status, body)


def test_6_a_non_member_of_the_program_is_refused_as_the_measure_refuses(served):
    value = answer(served)["rows"][0]["drill"]
    status, body = call(served, BOB, FN, {"program_id": ONE})
    assert status == 403 and body["detail"]["error"] == "program_not_visible"
    assert page(served, value, who=BOB) == (status, body)
    dl = download(served, BOB, value)
    assert (dl.status_code, dl.json()) == (status, body)


def test_6_a_caller_without_the_cell_gets_the_measures_own_status_and_body(served, monkeypatch):
    """A built-in declares no cell, so the measure answers a member whatever domains they hold, and
    the drill answers the same."""
    value = answer(served)["rows"][0]["drill"]
    monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset())
    status, body = call(served, ALICE, FN, {"program_id": ONE})
    assert status == 200
    got = page(served, value)
    assert got[0] == status and got[1]["total_count"] > 0


# -- 7. the download ---------------------------------------------------------------------------------

def test_7_the_download_is_the_drilled_rows_with_exact_money(served, monkeypatch):
    row = answer(served, level="work_package")["rows"][0]
    rows, total = walk(served, row["drill"], 500)
    r = download(served, ALICE, row["drill"])
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert FN in r.headers["content-disposition"]
    got = list(csv.reader(io.StringIO(r.content.decode("utf-8"))))
    header, body = got[0], got[1:]
    assert len(body) == total == len(rows) == row["row_count"]
    for csv_row, served_row in zip(body, rows):
        for column in MONEY:
            assert csv_row[header.index(column)] == served_row[f"{column}_exact"]
    count = row["row_count"]
    assert count >= 2
    monkeypatch.setenv("FIN_DRILL_MAX_ROWS", str(count - 1))
    r = download(served, ALICE, row["drill"])
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "download_too_large" and detail["row_count"] == count and detail["max_rows"] == count - 1
    assert str(count) in detail["message"] and str(count - 1) in detail["message"]
    assert page(served, row["drill"])[0] == 200, "a page is served whatever the total"
    monkeypatch.setenv("FIN_DRILL_MAX_ROWS", str(count))
    assert download(served, ALICE, row["drill"]).status_code == 200, "the control: the cap at the count"


# -- 8. one name under two parents ---------------------------------------------------------------------------

@pytest.mark.parametrize("world", ["program_b"], indirect=True)
def test_8_one_control_account_name_under_two_parents_opens_to_both_accounts_rows(served):
    frame = served.frame.with_columns(
        pl.when(pl.col("control_account").is_in(["CA-01", "CA-20"])).then(pl.lit("CA-01"))
        .otherwise(pl.col("control_account")).alias("control_account"))
    serve(served, frame)
    env = answer(served, variance_kind="cost", top_n=1000)
    (row,) = [r for r in env["rows"] if r["entity_id"] == "CA-01"]
    both = served.one.filter(pl.col("control_account") == "CA-01")
    assert both.select(["wbs_1", "wbs_2", "wbs_3", "wbs_4"]).unique().height == 2, "the control: two parents"
    rows, total = walk(served, row["drill"], 7)
    assert total == row["row_count"] == len(rows) == both.height
    assert {(r["wbs_1"], r["wbs_2"], r["wbs_3"], r["wbs_4"]) for r in rows} == set(
        both.select(["wbs_1", "wbs_2", "wbs_3", "wbs_4"]).unique().iter_rows())
    for column in MONEY:
        assert exact(rows, column) == Decimal(row[f"{column}_exact"])
    assert exact(rows, "bcwp") - exact(rows, "acwp") == Decimal(row["contribution_exact"])


# -- 9. no value reaches a log ------------------------------------------------------------------------------

def test_9_no_row_value_path_or_entity_id_reaches_a_log(served, caplog):
    frame = served.one
    columns = [c for c, _ in asset_inputs.dimension_columns(served.contract)] + ["control_account", "work_package"]
    values = {str(v) for c in columns for v in frame[c].unique().to_list() if v is not None and len(str(v)) >= 4}
    values -= {ONE}
    assert values
    with caplog.at_level(logging.DEBUG):
        env = answer(served, level="work_package", window=[served.periods[1], served.periods[3]])
        value = env["rows"][0]["drill"]
        assert page(served, value)[0] == 200 and download(served, ALICE, value).status_code == 200
        served.gate.as_of = LATER
        assert page(served, value)[0] == 409
        served.gate.as_of = AS_OF
        assert page(served, _tamper(_doc(value), path=[]))[0] == 400
        assert page(served, _tamper(_doc(value), module_sha256="0" * 64))[0] == 409
    assert "fin.drill_refused" in caplog.text, "the control: the refusals did log"
    leaked = sorted(v for v in values if v in caplog.text)
    assert not leaked, f"a level value reached a log: {len(leaked)} of them"


# -- 10. the census -----------------------------------------------------------------------------------------

def test_10_every_level_of_an_opening_builtin_is_a_column_and_its_key_a_row_key(served):
    assert set(drill.BUILTIN_OPENS) == {FN}
    for fn, opens in drill.BUILTIN_OPENS.items():
        assert fn in measures.OUTPUT_URI
        hint = inspect.signature(getattr(measures, fn)).parameters[opens.level_param]
        assert set(drill.BUILTIN_LEVELS[fn]) == set(LEVELS) and hint.default in LEVELS
        assert all(level in asset_inputs.COLUMNS for level in drill.BUILTIN_LEVELS[fn])
        assert drill.BUILTIN_MODULE_SHA256[fn] == hashlib.sha256(Path(opens.module.__file__).read_bytes()).hexdigest()
        for level in drill.BUILTIN_LEVELS[fn]:
            assert all(opens.key in r for r in answer(served, level=level)["rows"] if r["node_kind"] == "item")


# -- 11. the window's order is not the value's ----------------------------------------------------------------

def test_11_the_same_two_periods_in_either_order_give_the_same_drill(served):
    a, b = served.periods[1], served.periods[3]
    first = answer(served, window=[a, b])["rows"]
    second = answer(served, window=[b, a])["rows"]
    assert [r["drill"] for r in first] == [r["drill"] for r in second] and first
    assert _doc(first[0]["drill"])["params"]["window"] == json.dumps([a, b], separators=(",", ":"))
    assert answer(served, window=a)["rows"][0]["drill"] == answer(served, window=[a])["rows"][0]["drill"]
    assert first[0]["drill"] != answer(served)["rows"][0]["drill"], "the control: a window is in the value"


# -- 12. a duplicate key at one as-of -----------------------------------------------------------------------------

def test_12_a_duplicate_key_is_refused_by_the_drill_as_the_measure_refuses_it(served):
    value = answer(served)["rows"][0]["drill"]
    assert page(served, value)[0] == 200                                     # the control
    serve(served, pl.concat([served.frame, served.one.head(1)]))
    status, body = call(served, ALICE, FN, {"program_id": ONE})
    assert status == 502 and body["detail"]["rule"] == "duplicate_key", body
    got = page(served, value)
    assert got == (status, body)
    dl = download(served, ALICE, value)
    assert (dl.status_code, dl.json()) == (status, body)


# -- 13. the calendar is the contract's, and a page past the rows is empty ---------------------------------

@pytest.mark.parametrize("other_first", [False, True])
def test_13_with_several_calendars_declared_a_row_opens_to_the_rows_it_opened_to_with_one(
        served, monkeypatch, other_first):
    """#604: a contract names its calendar. The answer and the drill read the rows in it, so a second
    declared calendar changes neither, with and without a window."""
    two = [served.periods[3], served.periods[1]]
    asked = [("work_package", "cost", w, 1000) for w in (None, two)]
    alone = [[(r, walk(served, r["drill"], 500)) for r in ask(served, *a)["rows"]] for a in asked]
    assert all(got and all(n for _, (_, n) in got) for got in alone), "the control: every answer opens to rows"
    (other,) = set(CALS) - {served.contract.calendar}
    ids = [served.contract.calendar, other]
    declare(monkeypatch, *(reversed(ids) if other_first else ids))
    for a, want in zip(asked, alone):
        assert [(r, walk(served, r["drill"], 500)) for r in ask(served, *a)["rows"]] == want


@pytest.mark.parametrize("offset", [2 ** 63, 10 ** 30])
def test_13_an_offset_past_a_rows_rows_is_an_empty_page(served, offset):
    row = answer(served)["rows"][0]
    status, got = page(served, row["drill"], offset, 5)
    assert status == 200 and got["rows"] == [] and got["total_count"] == row["row_count"], got
    assert page(served, row["drill"], 0, 5)[1]["rows"], "the control: offset 0 serves rows"


@pytest.mark.parametrize("level", LEVELS)
def test_14_the_restatements_are_the_ones_served_without_the_drill(served, monkeypatch, level):
    """The shipped row declares a restatement (Q6). Over the dataset one answer carries it beside
    `limits` and the drills, and opening the rows changes no word of it."""
    assert engine.SOURCES[FN].explanations, "the control: the shipped row declares a restatement"
    env = answer(served, level=level, top_n=1000)
    assert env["limits"]["max_rows"] and env["explanations"], env
    assert env["rows"] and all(r["row_count"] and r["drill"] for r in env["rows"])
    monkeypatch.setattr(drill, "annotate_builtin", lambda *a, **k: None)
    bare = answer(served, level=level, top_n=1000)
    assert all("drill" not in r for r in bare["rows"]), "the control: nothing opens here"
    assert bare["explanations"] == env["explanations"]
    assert "explanations_withheld" not in env and "explanations_withheld" not in bare
