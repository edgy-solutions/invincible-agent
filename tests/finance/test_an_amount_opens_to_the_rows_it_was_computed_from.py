"""An amount opens to the rows it was computed from, through the REAL routes (phase 1: dataset flow answers).

Every edge and every sink member of a flow answer carries `row_count` and, when the read's receipt has
an as-of, an opaque `drill`. `fin_drill_rows` pages the rows the value names; `POST /drill_rows/download`
serves them as CSV. The population in every seal is the answer's own: each edge and member is read from
the answer, never typed. The oracle is built here: signed sums of the drilled rows, set against the amounts
the answer served.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_an_amount_opens_to_the_rows_it_was_computed_from.py
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
from decimal import Decimal

import pytest
import yaml

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, drill, measures  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance.test_a_flow_row_draws_to_its_declared_depth import (  # noqa: E402
    FN_ONCE, b_frame, b_once_frame, once_variant_of_the_wbs_row,
)
from tests.finance.test_a_flow_total_reads_one_period_or_through_it import (  # noqa: E402
    B_DIR, FN_B, PROG_B, SAMPLE_CAL, SAMPLE_ROWS, URN_B, Gate, b_row, contracts_raw, declare, ev_row, frame,
    FN_EV, _yaml,
)
from tests.finance.test_fin_inputs_resolver import (  # noqa: E402,F401
    AS_OF, MeshUnavailable, NotEntitled, _clean_env, frame_of, ticketed, token,
)
from tests.finance.test_variance_decomposition_over_the_ev_fixture import (  # noqa: E402
    ALLOWED, DENIED, PROGRAM, ROW_URN,
)

FN_PLAIN, FN_CV, FN_IPT = "fin_b_flow_wbs", "fin_b_flow_cv", "fin_b_flow_ipt"
STRANGER = "eve@example.com"
LATER = "2026-11-02T00:00:00Z"
SIGN = {"positive": 1, "negative": -1, "zero": 0}


# -- the world: a Gate whose receipt as-of the test can move ------------------------------------

class MovingGate(Gate):
    """`Gate`, with the receipt's `as_of` a thing the test sets (`None`: a receipt with none)."""

    def __init__(self, frames):
        super().__init__(frames)
        self.as_of = AS_OF

    def load(self):
        gate = self

        class Client:
            def __init__(self, **kw):
                self.who = kw["originator_email"]

            def get_dataframe_with_ticket(self, urn):
                gate.asked.append((self.who, urn))
                if urn not in gate.frames or self.who not in gate.granted:
                    raise NotEntitled("refused")
                return ticketed(gate.frames[urn].lazy(), urn, len(gate.asked), as_of=gate.as_of)
        return Client, NotEntitled, MeshUnavailable


def _world(monkeypatch, tmp_path, rows, frames):
    declared = declare(monkeypatch, tmp_path, rows, contracts_raw())
    gate = MovingGate(frames)
    monkeypatch.setattr(engine, "DECLARED", declared)
    for fn, row in declared.items():
        monkeypatch.setitem(engine.VERB_TO_FN, "mesh:" + row.verb, fn)
    monkeypatch.setattr(engine.asset_inputs, "_load_client", gate.load)
    monkeypatch.setattr(engine, "can_view_program",
                        lambda program, caller_id, **kw: program in {PROG_B, PROGRAM} and caller_id in {ALLOWED, DENIED})
    monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"PROGRAM_FINANCE"}))
    monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
    gate.declared = declared
    return gate


def _rows():
    return {FN_B: b_row(), FN_PLAIN: _yaml(B_DIR / "measure_verbs" / "fin_b_flow_wbs.yaml"),
            FN_CV: _yaml(B_DIR / "measure_verbs" / "fin_b_flow_cv.yaml"),
            FN_IPT: _yaml(B_DIR / "measure_verbs" / "fin_b_flow_ipt.yaml"),
            FN_EV: ev_row()}


@pytest.fixture
def gate(monkeypatch, tmp_path):
    return _world(monkeypatch, tmp_path, _rows(), {URN_B: b_frame(), ROW_URN: frame_of()})


@pytest.fixture
def client(gate):
    with TestClient(engine.app) as c:
        yield c


def _as(client, who=ALLOWED):
    def post(fn, params, user=who):
        r = client.post(f"/measure/{fn}", json={"params": params, "user_email": user},
                        headers={"Authorization": f"Bearer {token(user)}"})
        return r.status_code, r.json()
    return post


def _answer(client, fn, program=PROG_B, **params):
    status, env = _as(client)(fn, {"program_id": program, **params})
    assert status == 200, env
    return env


def _drills(env):
    """EVERY edge and sink member of the answer, as (label, kind, drill, row_count, signed amount)."""
    out = []
    for e in env["rows"]:
        out.append((e["target"], "edge", e.get("drill"), e["row_count"], SIGN[e["sign"]] * Decimal(e["value_exact"])))
        for m in e.get("members", ()):
            out.append((m["target"], "member", m.get("drill"), m["row_count"], SIGN[m["sign"]] * Decimal(m["value_exact"])))
    return out


def _page(client, value, offset=0, limit=7, user=ALLOWED):
    return _as(client)("fin_drill_rows", {"drill": value, "offset": offset, "limit": limit}, user=user)


def _walk(client, value, limit):
    """Every row under `value`, page after page, and the total the first page said."""
    rows, offset, total = [], 0, None
    while total is None or offset < total:
        status, page = _page(client, value, offset, limit)
        assert status == 200, page
        total = page["total_count"] if total is None else total
        assert page["total_count"] == total, "the total moved between pages"
        assert page["offset"] == offset and page["limit"] == limit
        rows.extend(page["rows"])
        offset += limit
    return rows, total


def _key(row):
    return json.dumps(row, sort_keys=True)


def _signed(rows, row_decl):
    """The signed Decimal sum of the row's value over the drilled rows: a `minus` row is a less b."""
    cols = row_decl.value_columns
    ex = lambda r, c: Decimal(r[f"{c}_exact"])  # noqa: E731
    if row_decl.value_op == "minus":
        return sum((ex(r, cols[0]) - ex(r, cols[1]) for r in rows), Decimal(0))
    return sum((ex(r, cols[0]) for r in rows), Decimal(0))


def _evidence(client, gate, fn, limit, **params):
    env = _answer(client, fn, **params)
    row_decl = gate.declared[fn]
    population = _drills(env)
    assert population and any(k == "member" for _, k, *_ in population), "the control: a sink with members is in the population"
    for target, kind, value, count, amount in population:
        assert isinstance(value, str) and value.startswith("fd1."), (target, kind)
        rows, total = _walk(client, value, limit)
        assert total == count == len(rows), (target, kind, total, count, len(rows))                       # (a)
        assert len({_key(r) for r in rows}) == len(rows), f"a row served twice under {target}"            # (b)
        big, _ = _walk(client, value, 500)
        assert sorted(map(_key, rows)) == sorted(map(_key, big)), f"the pages are not the one read under {target}"
        if row_decl.per_path != "once":
            assert _signed(rows, row_decl) == amount, (target, kind)                                      # (c)
    return env, population


# -- 1. evidence ---------------------------------------------------------------------------------

@pytest.mark.parametrize("params", [{"period": "P10", "basis": "period"}, {"period": "P3", "basis": "cumulative"}])
def test_every_edge_and_member_opens_to_rows_that_sum_to_its_amount_by_period(client, gate, params):
    _evidence(client, gate, FN_B, 7, **params)


def test_every_edge_and_member_opens_to_rows_that_sum_to_its_amount_plain_sum(client, gate):
    _evidence(client, gate, FN_PLAIN, 60)


def test_every_edge_and_member_of_a_minus_row_opens_to_a_less_b(monkeypatch, tmp_path):
    f = b_frame().with_columns((pl.col("acwp") * 2).alias("bcwp"))
    g = _world(monkeypatch, tmp_path, _rows(), {URN_B: f, ROW_URN: frame_of()})
    with TestClient(engine.app) as c:
        env, population = _evidence(c, g, FN_CV, 60)
    gate = g
    assert gate.declared[FN_CV].value_op == "minus"


def test_every_edge_and_member_of_a_sample_flow_row_opens_to_its_rows(client, gate):
    env, population = _evidence(client, gate, FN_EV, 7, program=PROGRAM, period="FY26-06", basis="cumulative")
    assert gate.declared[FN_EV].contract.scope == "program_id"


def test_the_levels_the_edges_name_are_the_levels_the_drill_filters(client, gate):
    """`target[i]` is the value of `levels[i + 1]`: every drilled row of an edge carries exactly the path's values."""
    env = _answer(client, FN_PLAIN)
    levels = gate.declared[FN_PLAIN].levels
    deep = [d for d in _drills(env) if len(d[0]) > 2 and d[1] == "edge" and d[0][-1] != "All other"]  # a sink edge names its members, not a path
    assert deep
    for target, _, value, _, _ in deep:
        rows, _ = _walk(client, value, 500)
        for r in rows:
            assert [str(r[c]) for c in levels[1:len(target)]] == target[1:], target


def test_a_per_path_once_row_counts_dataset_rows_and_pages_them_without_gaps(monkeypatch, tmp_path):
    rows = {**_rows(), FN_ONCE: once_variant_of_the_wbs_row()}
    g = _world(monkeypatch, tmp_path, rows, {URN_B: b_once_frame(b_frame()), ROW_URN: frame_of()})
    with TestClient(engine.app) as c:
        env, population = _evidence(c, g, FN_ONCE, 60)
        root = [d for d in population if d[0] == [env["rows"][0]["target"][0]]]
        (root_edge,) = [e for e in env["rows"] if e["source"] is None]
        assert root_edge["row_count"] == b_frame().height, "dataset rows, not groups"
        assert gate_declared(g, FN_ONCE).per_path == "once"
    assert root


def gate_declared(g, fn):
    return g.declared[fn]


# -- 2. the as-of --------------------------------------------------------------------------------

def test_a_reloaded_dataset_refuses_the_drill_and_serves_no_row(client, gate):
    env = _answer(client, FN_B, period="P10", basis="period")
    value = next(v for _, k, v, *_ in _drills(env) if k == "member")
    status, page = _page(client, value)
    assert status == 200 and page["rows"], "the control: the as-of unchanged serves rows"
    gate.as_of = LATER
    status, body = _page(client, value)
    assert status == 409 and body["detail"]["error"] == "as_of_moved", body
    assert "rows" not in json.dumps(body)
    assert body["detail"]["answer_as_of"] == AS_OF and body["detail"]["data_as_of"] == LATER
    r = client.post("/drill_rows/download", json={"params": {"drill": value}, "user_email": ALLOWED},
                    headers={"Authorization": f"Bearer {token(ALLOWED)}"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "as_of_moved"


def test_a_receipt_with_no_as_of_serves_no_drill_and_says_why(client, gate, caplog):
    gate.as_of = None
    with caplog.at_level(logging.INFO):
        env = _answer(client, FN_B, period="P10", basis="period")
    assert env["drill_unavailable"] == "as_of_unavailable"
    assert not any("drill" in e or any("drill" in m for m in e.get("members", ())) for e in env["rows"])
    assert all("row_count" in e for e in env["rows"]), "the count does not need an as-of"
    assert "fin.drill_unavailable measure=" + FN_B + " reason=as_of_unavailable" in caplog.text
    gate.as_of = AS_OF
    assert "drill_unavailable" not in _answer(client, FN_B, period="P10", basis="period")


def test_the_answer_declares_the_download_cap(client):
    env = _answer(client, FN_B, period="P10", basis="period")
    assert env["limits"] == {"max_rows": asset_inputs.drill_max_rows()}


# -- 3. the value is checked, not trusted --------------------------------------------------------

def _value_of(client, gate):
    env = _answer(client, FN_B, period="P10", basis="period")
    value = next(v for _, k, v, *_ in _drills(env) if k == "edge" and v)
    return value, drill.decode(value)


def _recode(doc):
    return drill._canonical(doc)


def test_a_value_the_engine_did_not_serve_is_refused_and_reads_nothing(client, gate):
    value, doc = _value_of(client, gate)
    longer = {**doc, "path": ["x"] * len(gate.declared[FN_B].levels)}
    bad = {"garbage": "fd1.not base64!!", "no prefix": value[4:], "extra key": _recode({**doc, "extra": 1}),
           "path too long": _recode(longer),
           "whitespace": "fd1." + __import__("base64").urlsafe_b64encode(
               json.dumps(doc, sort_keys=True).encode()).decode().rstrip("="),
           "a number as-of": _recode({**doc, "as_of": 20261101})}
    before = list(gate.asked)
    for name, v in bad.items():
        status, body = _page(client, v)
        assert (status, body["detail"]["error"]) == (400, "drill_invalid"), name
    assert gate.asked == before, "a refused value reads nothing"


def test_a_value_for_a_changed_measure_is_stale(client, gate):
    value, doc = _value_of(client, gate)
    status, body = _page(client, _recode({**doc, "module_sha256": "0" * 64}))
    assert (status, body["detail"]["error"]) == (409, "drill_stale"), body
    status, body = _page(client, _recode({**doc, "measure": "fin_no_such_row"}))
    assert (status, body["detail"]["error"]) == (409, "drill_stale")
    status, body = _page(client, _recode({**doc, "params": {**doc["params"], "version": "x"}}))
    assert (status, body["detail"]["error"]) == (409, "drill_stale"), "params must be exactly the row's"
    status, page = _page(client, value)
    assert status == 200, "the control: the served value is accepted"


# -- 4. the caller ---------------------------------------------------------------------------------

def test_a_caller_without_the_asset_grant_gets_the_measures_own_403(client, gate):
    value, _ = _value_of(client, gate)
    gate.granted = set()
    want = _as(client)(FN_B, {"program_id": PROG_B, "period": "P10", "basis": "period"})
    got = _page(client, value)
    assert want[0] == got[0] == 403 and got[1] == want[1], (got, want)
    assert got[1]["detail"]["status"] == "access_denied"
    gate.granted = {ALLOWED}
    assert _page(client, value)[0] == 200, "the control: a member with the grant"


def test_a_non_member_gets_what_the_measure_gives_a_non_member(client, gate):
    value, _ = _value_of(client, gate)
    gate.granted.add(STRANGER)
    want = _as(client)(FN_B, {"program_id": PROG_B, "period": "P10", "basis": "period"}, user=STRANGER)
    got = _page(client, value, user=STRANGER)
    assert want[0] == got[0] == 403 and got[1] == want[1], (got, want)
    assert got[1]["detail"]["error"] == "program_not_visible"
    assert _page(client, value)[0] == 200, "the control: a member"


# -- 5. the download -----------------------------------------------------------------------------

def _download(client, value, user=ALLOWED, **params):
    return client.post("/drill_rows/download", json={"params": {"drill": value, **params}, "user_email": user},
                       headers={"Authorization": f"Bearer {token(user)}"})


def test_the_download_is_the_drilled_rows_with_exact_money_and_names_its_file(client, gate):
    env = _answer(client, FN_B, period="P10", basis="period")
    value = next(v for _, k, v, *_ in _drills(env) if k == "member")
    rows, _ = _walk(client, value, 500)
    r = _download(client, value, format="csv")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv") and "utf-8" in r.headers["content-type"]
    assert r.headers["content-disposition"] == f'attachment; filename="{FN_B}-{PROG_B}-rows.csv"'
    table = list(csv.reader(io.StringIO(r.content.decode("utf-8"), newline="")))
    _, page = _page(client, value, 0, 500)
    assert table[0] == [c["name"] for c in page["columns"]]
    money = {c for c in table[0] if f"{c}_exact" in rows[0]}
    assert {"acwp", "bcwp", "bcws"} <= money
    assert len(table) - 1 == len(rows)
    for line, row in zip(table[1:], rows):
        for name, cell in zip(table[0], line):
            if name in money:
                assert cell == row[f"{name}_exact"], "money is its exact string"
            elif row[name] is not None and not isinstance(row[name], (list, float)):
                assert cell == str(row[name]), name


def test_a_cell_a_spreadsheet_would_read_as_a_formula_is_prefixed(monkeypatch, tmp_path):
    f = frame().with_columns(pl.lit("=cmd|' /C calc'!A0").alias("program_name"))
    g = _world(monkeypatch, tmp_path, _rows(), {URN_B: f, ROW_URN: frame_of()})
    with TestClient(engine.app) as c:
        env = _answer(c, FN_B, period="P10", basis="period")
        value = next(v for _, k, v, *_ in _drills(env) if k == "edge")
        r = _download(c, value)
    assert r.status_code == 200, r.text
    table = list(csv.reader(io.StringIO(r.content.decode("utf-8"), newline="")))
    col = table[0].index("program_name")
    assert {line[col] for line in table[1:]} == {"'=cmd|' /C calc'!A0"}
    assert g.asked


def test_a_negative_amount_is_no_formula(gate):
    contract = gate.declared[FN_B].contract
    df = frame().head(1).with_columns(pl.lit(-5.25).alias("acwp"))
    body = drill.csv_bytes(df, contract).decode("utf-8")
    header, line = list(csv.reader(io.StringIO(body, newline="")))
    assert line[header.index("acwp")] == "-5.25"


def test_a_download_over_the_cap_is_refused_naming_both_numbers_and_under_it_is_served(client, gate, monkeypatch):
    env = _answer(client, FN_B, period="P10", basis="period")
    (root,) = [d for d in _drills(env) if d[0] == [env["rows"][0]["target"][0]]]
    count = root[3]
    monkeypatch.setenv("FIN_DRILL_MAX_ROWS", str(count - 1))
    r = _download(client, root[2])
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "download_too_large" and detail["row_count"] == count and detail["max_rows"] == count - 1
    assert str(count) in detail["message"] and str(count - 1) in detail["message"]
    assert _page(client, root[2])[0] == 200, "a page is served whatever the total"
    monkeypatch.setenv("FIN_DRILL_MAX_ROWS", str(count))
    assert _download(client, root[2]).status_code == 200, "the control: the cap at the count"


def test_an_undeclared_format_is_refused(client, gate):
    env = _answer(client, FN_B, period="P10", basis="period")
    value = next(v for _, k, v, *_ in _drills(env))
    r = _download(client, value, format="xlsx")
    assert r.status_code == 400 and r.json()["detail"]["error"] == "format_not_declared"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("FIN_DATASET_URN", ROW_URN)
    monkeypatch.setenv("FIN_DATASET_BANNER", "SYNTHETIC TEST ASSET")
    monkeypatch.setenv("FIN_DATASET_CONTRACT", "ev_fixture")
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str((SAMPLE_ROWS.parents[3] / "contracts")))
    monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", str(SAMPLE_CAL))
    monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
    monkeypatch.setattr(asset_inputs, "_load_client", lambda: None)


def test_boot_holds_the_drill_cap_to_the_read_cap(configured, monkeypatch):
    asset_inputs.check_config()
    monkeypatch.setenv("FIN_ASSET_MAX_ROWS", "500")
    monkeypatch.setenv("FIN_DRILL_MAX_ROWS", "500")
    asset_inputs.check_config()                       # the control: equal is allowed
    for bad in ("501", "0", "-1", "ten"):
        monkeypatch.setenv("FIN_DRILL_MAX_ROWS", bad)
        with pytest.raises(RuntimeError, match="FIN_DRILL_MAX_ROWS"):
            asset_inputs.check_config()


def test_the_drill_cap_defaults_without_refusing_a_lowered_read_cap(monkeypatch):
    monkeypatch.delenv("FIN_DRILL_MAX_ROWS", raising=False)
    monkeypatch.delenv("FIN_ASSET_MAX_ROWS", raising=False)
    assert asset_inputs.drill_max_rows() == 10_000
    monkeypatch.setenv("FIN_ASSET_MAX_ROWS", "300")
    assert asset_inputs.drill_max_rows() == 300


# -- 6. no value is logged -----------------------------------------------------------------------

def test_no_row_path_or_member_value_reaches_a_log(client, gate, monkeypatch, caplog):
    values = {str(v) for col in frame().columns if col not in ("acwp", "bcwp", "bcws", "period")
              for v in frame()[col].unique().to_list()} - {PROG_B}
    with caplog.at_level(logging.DEBUG):
        env, population = _evidence(client, gate, FN_B, 7, period="P10", basis="period")
        value = population[0][2]
        _download(client, value)
        gate.as_of = LATER
        _page(client, value)
        _page(client, "fd1.garbage")
        gate.as_of = AS_OF
    text = caplog.text
    assert "fin.drill_refused" in text, "the control: the refusals did log"
    leaked = sorted(v for v in values if v in text)
    assert not leaked, f"a level value reached a log: {len(leaked)} of them"


# -- 7. the verb is registered the way #576's lookups are ------------------------------------------

def test_the_verb_is_registered_and_its_class_declared():
    verbs = [v for v in engine.VERBS if v["fn"] == drill.DRILL_FN]
    assert [v["verb"] for v in verbs] == ["mesh:finDrillRows"]
    assert verbs[0]["input_uri"] == engine.FIN + "Program"
    assert measures.OUTPUT_URI[drill.DRILL_FN] == engine.FIN + "DrillRowPage"
    calls = [c for c in engine._registration_calls() if c["fn"] == drill.DRILL_FN]
    assert calls and {c["verb"] for c in calls} == {"mesh:finDrillRows"}
    assert [s["name"] for s in calls[0]["slots"]][:1] == ["drill"] or "drill" in {s["name"] for s in calls[0]["slots"]}
    assert engine.VERB_TO_FN["mesh:finDrillRows"] == drill.DRILL_FN
    ttl = (SAMPLE_ROWS.parents[3] / "setup" / "ontologies" / "finance_extension.ttl").read_text(encoding="utf-8")
    block = ttl[ttl.index("fin:DrillRowPage a owl:Class"):].split("\n\n")[0]
    assert "rdfs:subClassOf mesh:Response" in block and "rdfs:comment" in block


def test_the_drill_value_is_a_handle_the_router_never_fills(client, gate):
    """The value is the engine's own, handed back: a question holds none, and a router that let a model
    write one would turn "which amount?" into `drill_invalid`."""
    from agent_fleet.utils.slot_declarations import SLOT_KINDS
    from iagent_pure import slot_acceptance

    (registered,) = [r for r in client.get("/verbs").json()["verbs"] if r["fn"] == drill.DRILL_FN]
    kinds = {s["name"]: (s["kind"], s["required"]) for s in registered["slots"]}
    assert kinds["drill"] == ("handle", True) and "handle" in SLOT_KINDS
    assert {n: k for n, k in kinds.items() if n != "drill"} == {
        "offset": ("spoken-optional", False), "limit": ("spoken-optional", False)}
    got = slot_acceptance.accept_slots({"drill": "fd1.made-up", "limit": 5}, registered["slots"])
    assert got.params == {"limit": 5}
    assert [(r.name, r.reason) for r in got.refusals] == [("drill", slot_acceptance.ROUTE_SUPPLIED)]
    before = list(gate.asked)
    status, body = _as(client)(drill.DRILL_FN, got.params)
    assert status == 422 and body["detail"]["needs_slots"] == ["drill"], body
    assert body["detail"]["question"] and gate.asked == before


def test_the_registration_names_the_measure_route():
    src = (SAMPLE_ROWS.parents[3] / "agent_fleet" / "finance_agent" / "main.py").read_text(encoding="utf-8")
    assert 'endpoint_url=f"{base}/measure/{_call[\'fn\']}"' in src, "every built-in registers at /measure/<fn>"
    assert os.path.exists(SAMPLE_ROWS.parents[3] / "policy" / "measure_verbs" / "fin_drill_rows.yaml")


# -- 8. the filter is linear in the members (gov's #590: it was quadratic: 45 s at 3,000) ----------

import base64  # noqa: E402
import dataclasses  # noqa: E402
import itertools  # noqa: E402
import time  # noqa: E402

BOUND = 5.0     # seconds, generous for a loaded machine; the OR-per-member loop took 45 s at 3,000 members


def _plain_oracle(df, levels, prefixes):
    """The plain-Python oracle: a row is in when its tuple of level texts starts with any prefix."""
    def key(row):
        return tuple("None" if row[c] is None else str(row[c]) for c in levels[1:])
    keep = [any(key(r)[:len(p)] == tuple(p) for p in prefixes) for r in df.iter_rows(named=True)]
    return df.filter(pl.Series(keep, dtype=pl.Boolean))


def _sink_frame(n):
    return pl.DataFrame({"root": ["R"] * n, "a": [f"A{i % 50}" for i in range(n)], "b": [f"B{i}" for i in range(n)],
                         "amount": [float(i) for i in range(n)], "tags": [[str(i)] for i in range(n)]})


def test_select_under_3000_members_is_exact_and_is_not_quadratic():
    df = _sink_frame(3200)
    members = [(f"A{i % 50}", f"B{i}") for i in range(3000)]
    t0 = time.perf_counter()
    got = drill.select(df, ["root", "a", "b"], [], members)
    took = time.perf_counter() - t0
    assert got.equals(df.head(3000)), "exactly the rows under the members, in the frame's order"
    assert took < BOUND, f"{took:.1f} s for 3,000 members"
    # the control: a shorter member list leaves the other rows out
    assert drill.select(df, ["root", "a", "b"], [], members[:10]).height == 10


def test_a_sink_of_3000_members_pages_through_the_route_in_bounded_time(monkeypatch, tmp_path):
    big = pl.concat([b_frame()] * 7)
    big = big.with_columns(pl.format("WP-{}", pl.int_range(pl.len())).alias("work_package"))
    assert big.height > 3000
    g = _world(monkeypatch, tmp_path, _rows(), {URN_B: big, ROW_URN: frame_of()})
    row = g.declared[FN_PLAIN]
    members = [[str(v) for v in r] for r in big.select(list(row.levels[1:])).iter_rows()][:3000]
    value = drill.encode(as_of=AS_OF, measure=FN_PLAIN, module_sha256=row.module_sha256,
                         params={"program_id": PROG_B}, path=(), members=members)
    with TestClient(engine.app) as c:
        t0 = time.perf_counter()
        status, page = _page(c, value, 0, 500)
        took = time.perf_counter() - t0
    assert status == 200, page
    assert page["total_count"] == 3000 and len(page["rows"]) == 500
    assert took < BOUND, f"{took:.1f} s for 3,000 members through the page route"


@pytest.mark.parametrize("name, path, members", [
    ("the empty path", [], None),
    ("one deep path", ["x"], None),
    ("a two-deep path", ["x", "1"], None),
    ("an empty list", [], []),
    ("duplicates", [], [("x",), ("x",), ("y", "2")]),
    ("nested: a member under a member", [], [("x",), ("x", "1"), ("x", "1", "p")]),
    ("mixed lengths", [], [("y", "2"), ("x",), ("z", "None", "q")]),
    ("a null level", [], [("None",), ("z", "None")]),
    ("under a path", ["x"], [("x", "1"), ("x", "2", "q")]),
    ("the root member", [], [()]),
    ("the root with others", [], [(), ("x",)]),
])
def test_select_equals_the_plain_oracle(name, path, members):
    rows = list(itertools.product(["x", "y", "z", None], ["1", "2", None], ["p", "q", None]))[::-1] * 2   # reversed, each twice
    df = pl.DataFrame({"root": ["R"] * len(rows), "a": [r[0] for r in rows], "b": [r[1] for r in rows],
                       "c": [r[2] for r in rows], "n": list(range(len(rows))), "l": [[i] for i in range(len(rows))]})
    levels = ["root", "a", "b", "c"]
    prefixes = [tuple(path)] if members is None else [tuple(m) for m in members]
    want = _plain_oracle(df, levels, prefixes)
    got = drill.select(df, levels, path, None if members is None else [list(m) for m in members])
    assert got.equals(want) and got.schema == df.schema and got.columns == df.columns, name
    assert got["n"].to_list() == sorted(set(got["n"].to_list())), "the frame's order, no row twice"
    assert (got.height == 0) == (members == []) and got.height <= df.height


def test_a_null_level_is_the_paths_None():
    df = pl.DataFrame({"root": ["R", "R", "R"], "a": ["x", None, "y"], "b": [None, "1", "2"]})
    levels = ["root", "a", "b"]
    assert drill.select(df, levels, ["None"], None)["a"].to_list() == [None]
    assert drill.select(df, levels, ["x", "None"], None).height == 1
    counts = drill.prefix_counts(df, levels)
    assert counts[("None",)] == 1 and counts[("x", "None")] == 1


# -- 9. forged input is a 4xx, never a 500 ----------------------------------------------------------

@pytest.fixture
def quiet(gate):
    with TestClient(engine.app, raise_server_exceptions=False) as c:
        yield c


def _download_of(client, value, **params):
    return client.post("/drill_rows/download", json={"params": {"drill": value, **params}, "user_email": ALLOWED},
                       headers={"Authorization": f"Bearer {token(ALLOWED)}"})


def _a_value(client, kind="member"):
    env = _answer(client, FN_B, period="P10", basis="period")
    return next(v for _, k, v, *_ in _drills(env) if k == kind)


@pytest.mark.parametrize("offset", [2 ** 63, 10 ** 30, 2 ** 64 - 1])
def test_an_offset_past_the_rows_is_an_empty_page_not_a_500(quiet, gate, offset):
    value = _a_value(quiet)
    status, first = _page(quiet, value, 0, 5)
    assert status == 200 and first["rows"], "the control: offset 0 serves rows"
    status, page = _page(quiet, value, offset, 5)
    assert status == 200, page
    assert page["rows"] == [] and page["total_count"] == first["total_count"] and page["offset"] == offset
    assert page["columns"] == first["columns"]


def test_an_offset_at_the_total_is_an_empty_page_and_one_below_is_one_row(quiet, gate):
    value = _a_value(quiet)
    _, first = _page(quiet, value, 0, 5)
    total = first["total_count"]
    status, page = _page(quiet, value, total, 5)
    assert status == 200 and page["rows"] == [] and page["total_count"] == total and page["columns"] == first["columns"]
    status, last = _page(quiet, value, total - 1, 5)
    assert status == 200 and len(last["rows"]) == 1, "the control: one row remains"


@pytest.mark.parametrize("fmt", [["csv"], {"a": 1}, 5, None, True, 1.5, [], {}])
def test_a_format_that_is_not_a_string_is_400_format_not_declared(quiet, gate, fmt):
    value = _a_value(quiet)
    before = list(gate.asked)
    r = _download_of(quiet, value, format=fmt)
    assert r.status_code == 400 and r.json()["detail"]["error"] == "format_not_declared", r.text
    assert gate.asked == before, "a refused format reads nothing"
    assert _download_of(quiet, value, format="csv").status_code == 200, "the control: csv"


def test_a_value_200000_levels_deep_is_drill_invalid_and_reads_nothing(quiet, gate):
    deep = "fd1." + base64.urlsafe_b64encode(("[" * 200_000 + "]" * 200_000).encode()).decode().rstrip("=")
    before = list(gate.asked)
    status, body = _page(quiet, deep)
    assert (status, body["detail"]["error"]) == (400, "drill_invalid"), body
    r = _download_of(quiet, deep)
    assert (r.status_code, r.json()["detail"]["error"]) == (400, "drill_invalid")
    assert gate.asked == before


def _raw_post(client, route, params):
    """The body with the standard encoder (a lone surrogate and NaN go out as the wire has them)."""
    return client.post(route, content=json.dumps({"params": params, "user_email": ALLOWED}).encode(),
                       headers={"Authorization": f"Bearer {token(ALLOWED)}", "content-type": "application/json"})


def test_every_other_odd_input_type_is_a_4xx_and_reads_nothing(quiet, gate):
    """The census of what the routes take: a drill of every JSON type, an offset or limit of every type,
    a huge int, NaN, a number of 4,000 digits, a lone surrogate, a non-ASCII value."""
    value = _a_value(quiet)
    before = list(gate.asked)
    shapes = [{"drill": None}, {"drill": 5}, {"drill": [value]}, {"drill": {"a": 1}}, {"drill": True}, {"drill": 1.5},
              {"drill": value, "offset": 1.5}, {"drill": value, "offset": "0"}, {"drill": value, "offset": None},
              {"drill": value, "offset": float("nan")}, {"drill": value, "offset": -1}, {"drill": value, "offset": [0]},
              {"drill": value, "offset": {}}, {"drill": value, "limit": 10 ** 30}, {"drill": value, "limit": 1.0},
              {"drill": value, "limit": float("nan")}, {"drill": value, "limit": None}, {"drill": value, "limit": True},
              {"drill": "fd1." + "A" * 5000}, {"drill": "fd1.\ud800"}, {"drill": "fd1." + "é" * 10}]
    for params in shapes:
        routes = [("/measure/fin_drill_rows", params)]
        if params["drill"] != value:
            routes.append(("/drill_rows/download", {"drill": params["drill"]}))
        for route, body in routes:
            r = _raw_post(quiet, route, body)
            assert 400 <= r.status_code < 500, (route, sorted(body), r.status_code)
    assert gate.asked == before
    r = _raw_post(quiet, "/measure/fin_drill_rows", {"drill": value, "offset": int("9" * 4000)})
    assert r.status_code == 200 and r.json()["rows"] == [], "a 4,000-digit offset is past the rows"


def test_a_5000_digit_number_in_a_drill_value_is_drill_invalid(quiet, gate):
    value, doc = _value_of(quiet, gate)
    body = base64.urlsafe_b64decode(value[4:] + "=" * (-len(value[4:]) % 4)).decode()
    forged = "fd1." + base64.urlsafe_b64encode(body.replace('"members":null', '"members":null,"n":' + "9" * 5000).encode()).decode().rstrip("=")
    assert forged != value
    before = list(gate.asked)
    status, out = _page(quiet, forged)
    assert (status, out["detail"]["error"]) == (400, "drill_invalid"), out
    assert gate.asked == before


@pytest.mark.parametrize("where", [
    {"path": ["\ud800"]}, {"path": ["a\udfffb"]}, {"path": [], "members": [["\ud800"]]},
    {"path": [], "members": [["a"], ["\udc00"]]}, {"as_of": "\ud800"}, {"measure": "\ud800"}],
    ids=["path", "inside-a-path", "members", "a-later-member", "as-of", "measure"])
def test_a_lone_surrogate_in_a_drill_value_is_drill_invalid_on_both_routes(quiet, gate, where):
    _, doc = _value_of(quiet, gate)
    forged = drill.encode(**{**doc, **where})
    pair = drill.encode(**{**doc, "path": ["\U0001f600"], "members": None})
    before = list(gate.asked)
    status, out = _page(quiet, forged)
    assert (status, out["detail"]["error"]) == (400, "drill_invalid"), out
    r = _download_of(quiet, forged)
    assert (r.status_code, r.json()["detail"]["error"]) == (400, "drill_invalid"), r.text
    assert gate.asked == before
    status, out = _page(quiet, pair)
    assert status == 200 and out["rows"] == [], "the control: a paired surrogate is text, and no row is under it"


# -- 10. the cell, the path, the order, the page limit ----------------------------------------------

def test_a_caller_with_no_cell_for_the_measure_is_refused_on_both_routes_before_any_read(client, gate, monkeypatch):
    value, _ = _value_of(client, gate)
    assert _page(client, value)[0] == 200 and _download(client, value).status_code == 200, "the control: with the cell"
    before = list(gate.asked)
    monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset())
    status, body = _page(client, value)
    assert (status, body["detail"]["error"]) == (403, "measure_not_in_cell"), body
    r = _download(client, value)
    assert (r.status_code, r.json()["detail"]["error"]) == (403, "measure_not_in_cell"), r.text
    assert gate.asked == before, "nothing was read"


def test_a_member_outside_the_path_is_drill_invalid_and_reads_nothing(client, gate):
    value, doc = _value_of(client, gate)
    before = list(gate.asked)
    for name, forged in {"outside the path": {**doc, "path": ["X"], "members": [["Y"]]},
                         "the root is not under a path": {**doc, "path": ["X"], "members": [[]]},
                         "a shorter member than the path": {**doc, "path": ["X", "Y"], "members": [["X"]]}}.items():
        status, body = _page(client, _recode(forged))
        assert (status, body["detail"]["error"]) == (400, "drill_invalid"), name
        assert _download(client, _recode(forged)).status_code == 400, name
    assert gate.asked == before
    status, page = _page(client, _recode({**doc, "path": ["X"], "members": [["X", "Y"]]}))
    assert status == 200 and page["rows"] == [], "the control: a member under the path is read (and finds none)"


def _everything(client, value):
    rows, _ = _walk(client, value, 500)
    return rows, _download(client, value).content


def test_the_rows_come_in_one_full_order_whatever_order_the_read_returns(client, gate):
    root = next(v for t, k, v, *_ in _drills(_answer(client, FN_B, period="P3", basis="cumulative")) if len(t) == 1)
    original = gate.frames[URN_B]
    base_rows, base_file = _everything(client, root)
    assert len(base_rows) == original.filter(pl.col("period").is_in(["P1", "P2", "P3"])).height
    for name, other in {"reversed": original.reverse(), "shuffled": original.sample(fraction=1.0, shuffle=True, seed=11)}.items():
        assert other.select("work_package", "period").rows() != original.select("work_package", "period").rows(), \
            f"the control: the {name} read differs from the original"
        gate.frames[URN_B] = other
        rows, file = _everything(client, root)
        assert rows == base_rows, f"{name}: the pages are not in the one order"
        assert file == base_file, f"{name}: the file is not in the one order"
    gate.frames[URN_B] = original
    # rows equal on the grain's first column are told apart: a work package has twelve periods
    keys = [(r["work_package"], r["period"]) for r in base_rows]
    assert any(a[0] == b[0] for a, b in zip(keys, keys[1:])) and keys == sorted(keys)


def test_the_page_limit_is_500(client, gate):
    value = _a_value(client)
    assert _page(client, value, 0, 500)[0] == 200
    for bad in (501, 0, -1, 10 ** 9):
        status, body = _page(client, value, 0, bad)
        assert (status, body["detail"]["error"]) == (400, "bad_page"), bad


# -- 11. the rest of gov's list, a line each ---------------------------------------------------------

def test_a_comparison_drills_only_its_two_versions_of_three_held(monkeypatch, tmp_path):
    """H15. A third version is held: the counts and the drilled rows hold the two compared only."""
    import tests.finance.test_the_version_is_a_declared_dimension as ver
    from tests.finance.test_a_flow_total_reads_one_period_or_through_it import FN_CMP, _compare_world
    _compare_world(monkeypatch, tmp_path)
    all_rows = ver.b_frame()
    assert set(all_rows["version"].unique().to_list()) == {"PMB", "EAC-CTR", "EAC-GOV"}, "the control: three versions are held"
    two = all_rows.filter(pl.col("version").is_in(["PMB", "EAC-GOV"]) & pl.col("period").is_in(["P1", "P2"]))
    assert two.height < all_rows.filter(pl.col("period").is_in(["P1", "P2"])).height
    with TestClient(engine.app) as c:
        env = _answer(c, FN_CMP, version_a="EAC-GOV", version_b="PMB", period="P2", basis="cumulative")
        population = _drills(env)
        (root,) = [d for d in population if len(d[0]) == 1]
        assert root[3] == two.height
        for _, _, value, count, _ in population:
            rows, total = _walk(c, value, 500)
            assert total == count == len(rows)
            assert {r["version"] for r in rows} <= {"PMB", "EAC-GOV"}


def test_a_drill_is_no_panel_of_a_package():
    """H4."""
    with pytest.raises(engine.HTTPException) as e:
        engine._measure_envelope(drill.DRILL_FN, {"drill": "fd1.x"}, caller=ALLOWED)
    assert e.value.status_code == 404


def test_a_value_for_a_series_row_or_a_row_that_is_not_a_dataset_is_stale(client, gate, monkeypatch):
    """H5, H6."""
    value, _ = _value_of(client, gate)
    row = gate.declared[FN_B]
    before = list(gate.asked)
    for name, changed in {"a series row": dataclasses.replace(row, archetype="MULTI_SERIES"),
                          "a state row": dataclasses.replace(row, kind="state"),
                          "a row with no levels": dataclasses.replace(row, levels=())}.items():
        monkeypatch.setitem(engine.DECLARED, FN_B, changed)
        status, body = _page(client, value)
        assert (status, body["detail"]["error"]) == (409, "drill_stale"), name
    assert gate.asked == before
    monkeypatch.setitem(engine.DECLARED, FN_B, row)
    assert _page(client, value)[0] == 200, "the control: the row as declared"


def test_a_spreadsheet_formula_leader_is_prefixed_in_every_form(gate):
    """H11, H12. Every leader, alone; a leader inside a cell and a plain cell are not touched."""
    contract = gate.declared[FN_B].contract
    cells = ["=1+1", "+1", "-1", "@SUM(A1)", "\t1", "\r1", "a=b", "ok", "x-y", ""]
    df = frame().head(len(cells)).with_columns(pl.Series("program_name", cells))
    table = list(csv.reader(io.StringIO(drill.csv_bytes(df, contract).decode("utf-8"), newline="")))
    col = table[0].index("program_name")
    assert [line[col] for line in table[1:]] == ["'" + c if c and c[0] in "=+-@\t\r" else c for c in cells]


def test_the_filename_holds_no_unsafe_character():
    """H13."""
    assert drill.filename('fin/../x y"', 'P<1>\r\nq') == "fin_.._x_y_-P_1___q-rows.csv"
    assert drill.filename("fin_ok.v-2", "PRG-B") == "fin_ok.v-2-PRG-B-rows.csv"


def test_the_file_ends_its_rows_with_crlf(gate):
    """H14."""
    body = drill.csv_bytes(frame().head(3), gate.declared[FN_B].contract)
    assert body.count(b"\r\n") == 4 and body.endswith(b"\r\n") and body.replace(b"\r\n", b"").count(b"\n") == 0


def test_a_param_the_route_does_not_know_is_refused_and_offset_true_is_no_integer(client, gate):
    """H17, H18, H19."""
    value = _a_value(client)
    before = list(gate.asked)
    status, body = _as(client)("fin_drill_rows", {"drill": value, "offset": True})
    assert (status, body["detail"]["error"]) == (400, "bad_page")
    status, body = _as(client)("fin_drill_rows", {"drill": value, "sort": "x"})
    assert status == 400 and "sort" in json.dumps(body)
    r = _download(client, value, sort="x")
    assert r.status_code == 400 and "sort" in r.text
    assert gate.asked == before
    assert _page(client, value)[0] == 200 and _download(client, value).status_code == 200, "the control"


def test_a_value_with_fewer_params_than_the_row_or_an_empty_as_of_is_refused_before_a_read(client, gate):
    """H20, H22."""
    value, doc = _value_of(client, gate)
    before = list(gate.asked)
    for dropped in ("period", "basis"):
        params = {k: v for k, v in doc["params"].items() if k != dropped}
        status, body = _page(client, _recode({**doc, "params": params}))
        assert (status, body["detail"]["error"]) == (409, "drill_stale"), dropped
    status, body = _page(client, _recode({**doc, "as_of": ""}))
    assert (status, body["detail"]["error"]) == (400, "drill_invalid")
    assert gate.asked == before


def test_the_page_names_the_period_it_read_and_a_periodless_row_names_none(client, gate):
    """H23."""
    _, page = _page(client, _a_value(client))
    assert asset_inputs.period_phrase("P10", "period") in page["data_provenance"]
    plain = next(v for _, k, v, *_ in _drills(_answer(client, FN_PLAIN)) if v)
    _, page = _page(client, plain)
    assert " Read: " not in page["data_provenance"], "the control: a row with no period names none"
