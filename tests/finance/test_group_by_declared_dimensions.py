"""`group_by` and `filter` on a dataset row drawn as MULTI_SERIES, over the declared dimensions of its
contract, through the REAL engine route (slice 1 of proposal
`a-deployment-brings-its-own-algorithms-and-an-answer-is-interactive`, sections 3.2 to 3.4).

The rows are the sample series row (policy/overlays/sample/measure_verbs/fin_ev_cumulative.yaml) read
under a test-local contract, `ev_group`: the EV fixture's contract plus a `region` dimension, a
personal_data column and a plain column. One row opts in (`fin_ev_grouped`) and one does not
(`fin_ev_cumulative`). The expected figures are computed HERE, with polars, from the frame, and never
through the module. Nothing says a cluster behaves this way.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_group_by_declared_dimensions.py
"""
from __future__ import annotations

import json
import re
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, drill, grouping, measure_verbs, seed  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent.entities import fiscal_periods  # noqa: E402
from tests.finance.test_a_dataset_series_row_draws_from_the_asset import frame_012  # noqa: E402
from tests.finance.test_fin_inputs_resolver import (  # noqa: E402,F401
    AS_OF, _clean_env, token,
)
from tests.finance.test_variance_decomposition_over_the_ev_fixture import Gate  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SAMPLES = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
CONTRACT = REPO / "contracts" / "ev_fixture.yaml"
PLAIN, GROUPED = "fin_ev_cumulative", "fin_ev_grouped"
PROGRAM = seed.PROGRAM_ID
OTHER = "P-OTHER"
ALLOWED = "alice@example.com"
KEYS = ("pv", "ev", "ac")
COLUMN = {"pv": "bcws", "ev": "bcwp", "ac": "acwp"}


# ── the test contract, the rows and the frame ─────────────────────────────────────────────────

def _sub(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, old
    return text.replace(old, new)


def contract_text() -> str:
    text = _sub(CONTRACT.read_text(encoding="utf-8"), "contract_id: ev_fixture", "contract_id: ev_group")
    text = _sub(text, "columns:  # [format]\n", "columns:  # [format]\n"
                "  - {name: region, type: string, required: false, nullable: false}\n"
                "  - {name: owner_email, type: string, required: false, personal_data: true}\n"
                "  - {name: notes, type: string, required: false, nullable: false}\n")
    # The shipped contract is in the new form, so `region` is a new-form entry. `fin#Region` is not a class
    # engine-fin resolves, so it is an attribute.
    anchor = '{class: "http://invincible-agent/fin#WorkPackage"}}  # [ev_fixture]\n'
    return _sub(text, anchor, anchor + '  region: {label: "Region", refers_to: attribute}\n')


def not_additive_over_work_packages(text: str) -> str:
    """bcwp is additive over the period alone: collapsing the work packages is not meaningful."""
    out, n = re.subn(r"(name: bcwp.*?additive_over: )\[[^\]]*\]", r"\1[period]", text, flags=re.S)
    assert n == 1
    return out


def row_text(*, grouped: bool, group_by_max: int, filterable: bool) -> str:
    text = _sub((SAMPLES / "fin_ev_cumulative.yaml").read_text(encoding="utf-8"),
                "contract: ev_fixture", "contract: ev_group")
    if not grouped:
        return text
    declared = ["program_id: {required: true}"]
    if group_by_max:
        declared.append(f"group_by: {{dimensions: declared, max: {group_by_max}}}")
    if filterable:
        declared.append("filter: {dimensions: declared}")
    text = _sub(text, "params: {program_id: {required: true}}", "params: {" + ", ".join(declared) + "}")
    text = _sub(text, "measure_id: fin_ev_cumulative", f"measure_id: {GROUPED}")
    return _sub(text, "verb: finEarnedValueCumulative", "verb: finEarnedValueGrouped")


def frame_ext(*, with_other: bool = False):
    """frame_012 with the three new columns; `region` follows the control account. With `with_other`,
    a second program's rows too, whose `region` values and amounts are its own."""
    base = frame_012()
    accounts = sorted(base["control_account"].unique().to_list())
    region = {ca: ("east" if i % 2 == 0 else "west") for i, ca in enumerate(accounts)}
    f = base.with_columns(
        pl.col("control_account").replace_strict(region).alias("region"),
        pl.lit("o@example.com").alias("owner_email"), pl.lit("n").alias("notes"))
    if not with_other:
        return f
    other = f.with_columns(
        pl.lit(OTHER).alias("program_id"), pl.lit("Other").alias("program_name"),
        (pl.col("bcws") * 3).alias("bcws"), pl.lit("north-only").alias("region"))
    return pl.concat([f, other])


@pytest.fixture
def build(tmp_path, monkeypatch):
    """`make(...)` installs the contract, the rows and the frame, and returns `post`. Each call
    replaces the last: use the newest `post`."""
    stack = ExitStack()

    def make(*, contract=lambda t: t, frame=None, group_by_max=2, filterable=True):
        cdir = tmp_path / "contracts"
        cdir.mkdir(exist_ok=True)
        (cdir / "ev_fixture.yaml").write_bytes(CONTRACT.read_bytes())
        (cdir / "ev_group.yaml").write_text(contract(contract_text()), encoding="utf-8", newline="\n")
        monkeypatch.setenv("DATASET_CONTRACT_DIR", str(cdir))
        overlay = tmp_path / "overlay"
        overlay.mkdir(exist_ok=True)
        (overlay / "plain.yaml").write_text(row_text(grouped=False, group_by_max=0, filterable=False),
                                            encoding="utf-8", newline="\n")
        (overlay / "grouped.yaml").write_text(
            row_text(grouped=True, group_by_max=group_by_max, filterable=filterable),
            encoding="utf-8", newline="\n")
        monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(overlay))
        rows = engine._load_declared()
        monkeypatch.setattr(engine, "DECLARED", rows)
        for fn in (PLAIN, GROUPED):
            monkeypatch.setitem(engine.VERB_TO_FN, "mesh:" + rows[fn].verb, fn)
        monkeypatch.setattr(engine, "can_view_program",
                            lambda program, caller_id, **kw: program == PROGRAM and caller_id == ALLOWED)
        monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"PROGRAM_FINANCE"}))
        path = tmp_path / "ev_group.parquet"
        (frame_ext() if frame is None else frame).write_parquet(path)
        gate = Gate(pl.scan_parquet(path))
        monkeypatch.setattr(engine.asset_inputs, "_load_client", gate.load)
        monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
        client = stack.enter_context(TestClient(engine.app))

        def post(params=None, fn=GROUPED, route="measure"):
            scoped = {} if fn == drill.DRILL_FN else {"program_id": PROGRAM}   # a drill's scope is its token's
            r = client.post(f"/{route}/{fn}", json={"params": {**scoped, **(params or {})},
                                                    "user_email": ALLOWED},
                            headers={"Authorization": f"Bearer {token(ALLOWED)}"})
            return r.status_code, r.json(), r.content
        post.rows = rows
        post.gate = gate
        return post

    yield make
    stack.close()


# ── the oracle: polars, NOT the module ────────────────────────────────────────────────────────

def running(frame, *, by=None, where=None):
    """{period: {key: Decimal running sum}} of the frame's PROGRAM rows (optionally one group's), in
    calendar order."""
    f = frame.filter(pl.col("program_id") == PROGRAM)
    for col, val in (where or {}).items():
        f = f.filter(pl.col(col) == val)
    sums = (f.group_by("period").agg([pl.col(c).sum() for c in COLUMN.values()]))
    order = {p: i for i, p in enumerate(fiscal_periods())}
    out, acc = {}, {k: Decimal(0) for k in KEYS}
    for r in sorted(sums.iter_rows(named=True), key=lambda r: order[r["period"]]):
        acc = {k: acc[k] + Decimal(str(r[COLUMN[k]])) for k in KEYS}
        out[r["period"]] = dict(acc)
    return out


def exact(rows, key):
    return [Decimal(r[f"{key}_exact"]) for r in rows]


def by_group(rows, dim):
    out = {}
    for r in rows:
        out.setdefault(r["group"][dim], []).append(r)
    return out


# ── 1 ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_row_that_declares_nothing_refuses_group_by_as_an_unknown_param(build):
    post = build()
    status, body, _ = post({"group_by": ["control_account"]}, fn=PLAIN)
    assert status == 400 and "group_by" in body["detail"] and "bad params" in body["detail"]
    status, body, _ = post({"filter": [{"dimension": "region", "in": ["east"]}]}, fn=PLAIN)
    assert status == 400 and "filter" in body["detail"]
    # control: the same row without the control answers, in today's shape
    status, env, _ = post(fn=PLAIN)
    assert status == 200 and "controls" not in env and env["calendar_id"] == post.rows[PLAIN].calendar_id
    assert all("group" not in r for r in env["rows"])
    # and a row that declares only `filter` refuses `group_by` the same way
    post = build(group_by_max=0)
    status, body, _ = post({"group_by": ["control_account"]})
    assert status == 400 and "group_by" in body["detail"]
    status, _env, _ = post({"filter": [{"dimension": "region", "in": ["east"]}]})
    assert status == 200


# ── 2 ─────────────────────────────────────────────────────────────────────────────────────────

def _load(tmp_path, monkeypatch, name, text):
    cdir = tmp_path / "contracts"
    cdir.mkdir(exist_ok=True)
    (cdir / "ev_fixture.yaml").write_bytes(CONTRACT.read_bytes())
    (cdir / "ev_group.yaml").write_text(contract_text(), encoding="utf-8", newline="\n")
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(cdir))
    overlay = tmp_path / name
    overlay.mkdir()
    (overlay / "row.yaml").write_text(text, encoding="utf-8", newline="\n")
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(overlay))
    return engine._load_declared()


def test_load_refuses_a_bad_declaration_and_a_row_that_is_not_a_series_row(tmp_path, monkeypatch):
    good = row_text(grouped=True, group_by_max=3, filterable=True)
    assert GROUPED in _load(tmp_path, monkeypatch, "good", good)             # the control
    declared = "params: {program_id: {required: true}, group_by: {dimensions: declared, max: 3}, " \
               "filter: {dimensions: declared}}"
    assert declared in good
    bad = {
        "dimensions other": _sub(good, "group_by: {dimensions: declared, max: 3}",
                                 "group_by: {dimensions: any, max: 3}"),
        "filter dimensions other": _sub(good, "filter: {dimensions: declared}", "filter: {dimensions: all}"),
        "max 0": _sub(good, "max: 3", "max: 0"),
        "max 4": _sub(good, "max: 3", "max: 4"),
        "max missing": _sub(good, ", max: 3}", "}"),
        "extra key": _sub(good, "filter: {dimensions: declared}", "filter: {dimensions: declared, max: 2}"),
        "required": _sub(good, "filter: {dimensions: declared}",
                         "filter: {dimensions: declared, required: true}"),
    }
    for label, text in bad.items():
        with pytest.raises(measure_verbs.MeasureVerbError) as e:
            _load(tmp_path, monkeypatch, label.replace(" ", "_"), text)
        assert GROUPED in str(e.value) and ("group_by" in str(e.value) or "filter" in str(e.value)), label
    # a flow row (not a series row) declaring either is refused
    flow = (SAMPLES / "fin_flow_acwp.yaml").read_text(encoding="utf-8")
    assert "params: {program_id: {required: true}}" in flow
    with pytest.raises(measure_verbs.MeasureVerbError) as e:
        _load(tmp_path, monkeypatch, "flow", _sub(
            flow, "params: {program_id: {required: true}}",
            "params: {program_id: {required: true}, group_by: {dimensions: declared, max: 1}}"))
    assert "only a dataset series row" in str(e.value)
    assert _load(tmp_path, monkeypatch, "flow_ok", flow)                      # the flow row loads without


# ── 3 ─────────────────────────────────────────────────────────────────────────────────────────

def test_grouped_by_control_account_sums_per_group_and_the_groups_add_up_to_the_ungrouped_answer(build):
    post = build()
    frame = frame_ext()
    status, env, _ = post({"group_by": ["control_account"]})
    assert status == 200, env
    groups = by_group(env["rows"], "control_account")
    accounts = sorted(frame["control_account"].unique().to_list())
    assert list(groups) == accounts and len(accounts) > 1
    for ca, rows in groups.items():
        want = running(frame, where={"control_account": ca})
        assert [r["period"] for r in rows] == list(want), ca
        for key in KEYS:
            assert exact(rows, key) == [v[key] for v in want.values()], (ca, key)
    assert all(r["group"].keys() == {"control_account"} for r in env["rows"])
    assert "verdict" not in env                                 # one last-period line would speak for one group
    assert env["controls"] == {"group_by": ["control_account"], "filter": []}
    assert env["calendar_id"] == post.rows[GROUPED].calendar_id != ""
    # control: the ungrouped run is today's shape and is the sum of the groups, period by period
    status, whole, _ = post()
    assert status == 200 and all("group" not in r for r in whole["rows"]) and "verdict" in whole
    assert whole["controls"] == {"group_by": [], "filter": []}
    assert whole["artifact_id"] != env["artifact_id"]
    for key in KEYS:
        added = [sum(exact(rows, key)[i] for rows in groups.values()) for i in range(len(whole["rows"]))]
        assert added == exact(whole["rows"], key), key
    # and a pre-existing row's answer is the opted-in row's ungrouped answer, byte for byte in its figures
    _s, plain, _ = post(fn=PLAIN)
    assert [{k: v for k, v in r.items() if k != "evidence"} for r in plain["rows"]] == \
        [{k: v for k, v in r.items() if k != "evidence"} for r in whole["rows"]]


def test_a_filter_alone_is_one_group_with_the_verdict_and_its_own_artifact_id(build):
    post = build()
    frame = frame_ext()
    f = [{"dimension": "region", "in": ["east"]}]
    status, env, _ = post({"filter": f})
    assert status == 200, env
    want = running(frame.filter(pl.col("region") == "east"))
    assert exact(env["rows"], "pv") == [v["pv"] for v in want.values()]
    assert "group" not in env["rows"][0] and "verdict" in env
    assert env["controls"] == {"group_by": [], "filter": f}
    _s, whole, _ = post()
    assert env["artifact_id"] != whole["artifact_id"] and exact(whole["rows"], "pv") != exact(env["rows"], "pv")
    # AND across dimensions: a second filter narrows further
    status, two, _ = post({"filter": [*f, {"dimension": "control_account",
                                             "in": [sorted(frame.filter(pl.col("region") == "east")
                                                           ["control_account"].unique())[0]]}]})
    assert status == 200 and exact(two["rows"], "pv") != exact(env["rows"], "pv")


# ── 4 ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_scope_is_applied_before_any_grouping(build):
    # The other program shares the regions here, so a sum across programs differs from this one's.
    f = frame_ext()
    mixed = pl.concat([f, f.with_columns(pl.lit(OTHER).alias("program_id"), pl.lit("Other").alias("program_name"),
                                         (pl.col("bcws") * 3).alias("bcws"))])
    post = build(frame=mixed)
    status, env, _ = post({"group_by": ["region"]})
    assert status == 200, env
    assert set(by_group(env["rows"], "region")) == {"east", "west"}            # never the other program's
    alone = running(frame_ext(), where={"region": "east"})
    across = running(mixed.with_columns(pl.lit(PROGRAM).alias("program_id")), where={"region": "east"})
    got = exact(by_group(env["rows"], "region")["east"], "pv")
    assert got == [v["pv"] for v in alone.values()] != [v["pv"] for v in across.values()]
    # control: the same program alone answers the same
    post = build(frame=frame_ext())
    status, only, _ = post({"group_by": ["region"]})
    assert status == 200
    strip = lambda e: [{k: v for k, v in r.items() if k != "evidence"} for r in e["rows"]]  # noqa: E731
    assert strip(only) == strip(env)


# ── 5 ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_filter_value_the_person_cannot_read_is_refused_as_one_that_does_not_exist(build):
    post = build(frame=frame_ext(with_other=True))
    elsewhere = post({"filter": [{"dimension": "region", "in": ["north-only"]}]})   # only the other program holds it
    nowhere = post({"filter": [{"dimension": "region", "in": ["zz-nowhere"]}]})
    assert elsewhere[0] == nowhere[0] == 422
    assert elsewhere[1]["detail"] == {"refused": "value_not_offered", "param": "filter"}
    assert elsewhere[2] == nowhere[2], "the same body, byte for byte"
    assert b"north-only" not in elsewhere[2] and b"zz-nowhere" not in nowhere[2]
    # one bad value among good ones refuses too
    assert post({"filter": [{"dimension": "region", "in": ["east", "zz-nowhere"]}]})[2] == nowhere[2]
    # control: a value in the person's read answers
    status, env, _ = post({"filter": [{"dimension": "region", "in": ["east"]}]})
    assert status == 200 and env["rows"]


# ── 6 ─────────────────────────────────────────────────────────────────────────────────────────

def test_every_cause_of_dimension_not_offered_is_one_body(build):
    post = build()
    causes = ["notes", "owner_email", "program_id", "period", "no_such_column"]   # undeclared, personal, scope, period, unknown
    group = [post({"group_by": [c]}) for c in causes]
    filt = [post({"filter": [{"dimension": c, "in": ["x"]}]}) for c in causes]
    for got in (group, filt):
        assert all(s == 422 for s, _b, _r in got), [b for _s, b, _r in got]
        assert len({raw for _s, _b, raw in got}) == 1, "one payload for all causes"
    assert group[0][1]["detail"] == {"refused": "dimension_not_offered", "param": "group_by"}
    assert filt[0][1]["detail"] == {"refused": "dimension_not_offered", "param": "filter"}
    for raw in (group[0][2], filt[0][2]):
        assert not any(c.encode() in raw.replace(b"dimension_not_offered", b"") for c in causes
                       if c not in ("period",)), raw
    # control: a declared dimension answers (a hierarchy level, and the contract's dimension)
    assert post({"group_by": ["control_account"]})[0] == 200
    assert post({"group_by": ["region"]})[0] == 200
    assert post({"filter": [{"dimension": "work_package", "in": ["WP-1101"]}]})[0] == 200


# ── 7 ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_grouping_that_collapses_a_grain_column_a_measure_is_not_additive_over_is_refused(build):
    post = build(contract=not_additive_over_work_packages)
    status, body, _ = post({"group_by": ["control_account"]})
    assert status == 422
    assert body["detail"] == {"refused": "not_additive", "keyword": "bcwp", "column": "bcwp",
                              "over": "work_package"}
    # an empty group_by collapses the work packages as well
    status, body, _ = post()
    assert status == 422 and body["detail"]["refused"] == "not_additive"
    # control: grouping by work_package collapses nothing, and answers
    status, env, _ = post({"group_by": ["work_package"]})
    assert status == 200 and env["rows"]
    # control: a row that did not opt in is not held to the rule (nothing existing changes)
    assert post(fn=PLAIN)[0] == 200
    # control: with every column additive over the work packages, the same grouping answers
    post = build()
    assert post({"group_by": ["control_account"]})[0] == 200 and post()[0] == 200


# ── 8 ─────────────────────────────────────────────────────────────────────────────────────────

def _many_work_packages(n: int):
    base = frame_ext().filter(pl.col("period") == fiscal_periods()[0]).head(1)
    return pl.concat([base.with_columns(pl.lit(f"WP-{i:04d}").alias("work_package")) for i in range(n)])


def test_more_than_500_groups_are_refused_and_500_answer(build, monkeypatch):
    splits = []
    real = grouping.groups

    def spy(frame, group_by):
        splits.append(len(group_by))
        return real(frame, group_by)
    monkeypatch.setattr(engine.grouping, "groups", spy)
    post = build(frame=_many_work_packages(501))
    status, body, _ = post({"group_by": ["work_package"]})
    assert status == 422 and body["detail"] == {"refused": "overlay_input_too_large"}
    assert splits == [], "the cap refuses on the count of keys, before any frame is split"
    assert grouping.MAX_GROUPS == 500
    post = build(frame=_many_work_packages(500))
    status, env, _ = post({"group_by": ["work_package"]})
    assert status == 200 and len(by_group(env["rows"], "work_package")) == 500
    assert splits == [1], "control: the spy sees the split that answers"


def test_a_null_and_the_text_None_are_one_group_value(build):
    """A group value and a filter value are text, and a null reads as "None" (the drill's word for
    it). So a null and the text "None" fall in one group, and a filter on "None" matches both."""
    f = frame_ext()
    accounts = sorted(f["control_account"].unique().to_list())
    f = f.with_columns(pl.when(pl.col("control_account") == accounts[0]).then(pl.lit(None, dtype=pl.String))
                       .when(pl.col("control_account") == accounts[1]).then(pl.lit("None"))
                       .otherwise(pl.col("region")).alias("region"))
    nullable = lambda t: _sub(t, "{name: region, type: string, required: false, nullable: false}",  # noqa: E731
                              "{name: region, type: string, required: false}")
    post = build(contract=nullable, frame=f)
    both = running(f.with_columns(pl.col("region").fill_null("None")), where={"region": "None"})
    text_only = running(f, where={"region": "None"})
    assert [v["pv"] for v in both.values()] != [v["pv"] for v in text_only.values()]   # the oracle can tell
    status, env, _ = post({"group_by": ["region"]})
    assert status == 200, env
    groups = by_group(env["rows"], "region")
    assert "None" in groups and None not in groups
    assert exact(groups["None"], "pv") == [v["pv"] for v in both.values()]
    status, env, _ = post({"filter": [{"dimension": "region", "in": ["None"]}]})
    assert status == 200, env
    assert exact(env["rows"], "pv") == [v["pv"] for v in both.values()]


# ── 9 ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_grouped_point_opens_to_its_group_rows_with_every_grouped_and_filtered_dimension(build):
    post = build()
    frame = frame_ext()
    f = [{"dimension": "region", "in": ["east"]}]
    status, env, _ = post({"group_by": ["control_account"], "filter": f})
    assert status == 200, env
    east_accounts = sorted(frame.filter(pl.col("region") == "east")["control_account"].unique().to_list())
    assert list(by_group(env["rows"], "control_account")) == east_accounts
    row = env["rows"][3]
    point = row["evidence"]["pv"]
    status, page, _ = post({"drill": point["drill"], "offset": 0, "limit": 500}, fn=drill.DRILL_FN)
    assert status == 200, page
    names = {c["name"] for c in page["columns"]}
    assert {"control_account", "region"} <= names
    assert page["total_count"] == point["row_count"] > 0
    assert {r["control_account"] for r in page["rows"]} == {row["group"]["control_account"]}
    assert {r["region"] for r in page["rows"]} == {"east"}
    # through: the rows up to and including the point's period, of this group alone
    want = frame.filter((pl.col("control_account") == row["group"]["control_account"])
                        & pl.col("period").is_in(list(fiscal_periods()[:4])))
    assert point["row_count"] == want.height
    # control: an ungrouped point's drill is unchanged: every row of the program through its period
    status, whole, _ = post()
    point = whole["rows"][3]["evidence"]["pv"]
    status, page, _ = post({"drill": point["drill"], "offset": 0, "limit": 500}, fn=drill.DRILL_FN)
    assert status == 200 and page["total_count"] == point["row_count"] == \
        frame.filter(pl.col("period").is_in(list(fiscal_periods()[:4]))).height
    assert len({r["control_account"] for r in page["rows"]}) > 1
    assert "group" not in drill.decode(point["drill"])["params"]
    # a token naming a dimension the row does not offer is not one this engine served
    doc = drill.decode(env["rows"][3]["evidence"]["pv"]["drill"])
    forged = drill.encode(as_of=doc["as_of"], measure=doc["measure"], module_sha256=doc["module_sha256"],
                          params={**doc["params"], "group": json.dumps({"owner_email": "o@example.com"})},
                          path=(), members=None)
    status, _body, _ = post({"drill": forged, "offset": 0, "limit": 500}, fn=drill.DRILL_FN)
    assert status == 400


def test_a_filtered_point_with_no_group_by_opens_to_the_filtered_rows_alone(build):
    """A filter-only point: its drill is the rows the filter kept, not every row of the program. The
    filtered dimension is not the grouped one, so no group match can stand in for the filter."""
    post = build()
    frame = frame_ext()
    status, env, _ = post({"filter": [{"dimension": "region", "in": ["east"]}]})
    assert status == 200, env
    point = env["rows"][3]["evidence"]["pv"]
    status, page, _ = post({"drill": point["drill"], "offset": 0, "limit": 500}, fn=drill.DRILL_FN)
    assert status == 200, page
    through = pl.col("period").is_in(list(fiscal_periods()[:4]))
    want = frame.filter(through & (pl.col("region") == "east"))
    assert page["total_count"] == point["row_count"] == want.height > 0
    assert {r["region"] for r in page["rows"]} == {"east"}
    # control: the same periods hold rows of another region, which the drill must leave out
    assert frame.filter(through).height > want.height


def test_a_group_on_a_row_that_declares_no_group_by_is_not_one_this_engine_served(build):
    post = build(group_by_max=0)
    status, env, _ = post({"filter": [{"dimension": "region", "in": ["east"]}]})
    assert status == 200, env
    doc = drill.decode(env["rows"][3]["evidence"]["pv"]["drill"])

    def opened(params):
        token = drill.encode(as_of=doc["as_of"], measure=doc["measure"], module_sha256=doc["module_sha256"],
                             params=params, path=(), members=None)
        status, body, _ = post({"drill": token, "offset": 0, "limit": 500}, fn=drill.DRILL_FN)
        return status, body

    # control: the token as served, re-encoded the same way, opens
    assert opened(doc["params"])[0] == 200
    # a group of an offered dimension, on a row that declares no group_by
    status, body = opened({**doc["params"], "group": json.dumps({"region": "east"})})
    assert status == 400 and body["detail"]["error"] == "drill_invalid", body


def test_a_filter_on_a_row_that_declares_no_filter_is_not_one_this_engine_served(build):
    """from_token checks a filter's shape and dimensions, not whether the row declares `filter`: the
    drill's own check is the only one that refuses it."""
    post = build(filterable=False)
    status, env, _ = post({"group_by": ["control_account"]})
    assert status == 200, env
    doc = drill.decode(env["rows"][3]["evidence"]["pv"]["drill"])
    assert "group" in doc["params"] and "filter" not in doc["params"]

    def opened(params):
        token = drill.encode(as_of=doc["as_of"], measure=doc["measure"], module_sha256=doc["module_sha256"],
                             params=params, path=(), members=None)
        status, body, _ = post({"drill": token, "offset": 0, "limit": 500}, fn=drill.DRILL_FN)
        return status, body

    # control: the token as served, re-encoded the same way, opens
    assert opened(doc["params"])[0] == 200
    # a filter of an offered dimension, on a row that declares no filter
    status, body = opened({**doc["params"], "filter": json.dumps([{"dimension": "region", "in": ["east"]}])})
    assert status == 400 and body["detail"]["error"] == "drill_invalid", body


# ── 10 ────────────────────────────────────────────────────────────────────────────────────────

def test_the_frame_passed_on_holds_declared_columns_only(build, monkeypatch):
    seen = []
    real = asset_inputs.reduce_series_frame

    def spy(df, **kw):
        seen.append(set(df.columns))
        return real(df, **kw)
    monkeypatch.setattr(engine.asset_inputs, "reduce_series_frame", spy)
    post = build(frame=frame_ext().with_columns(pl.lit("secret").alias("not_in_the_contract")))
    status, env, _ = post({"group_by": ["region"]})
    assert status == 200, env
    assert seen and all("not_in_the_contract" not in cols for cols in seen)
    assert all("owner_email" not in cols for cols in seen), "a personal_data column is withheld"
    assert all({"region", "control_account", "bcws"} <= cols for cols in seen)
    # control: the asset does carry the column the read left out, and the answer needs none of it
    assert "not_in_the_contract" in post.gate.frame.collect_schema().names()


# ── 11 ────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("params,param", [
    ({"group_by": ["control_account", "control_account"]}, "group_by"),                 # duplicate
    ({"group_by": ["control_account", "region", "work_package"]}, "group_by"),         # over the row's max (2)
    ({"group_by": "control_account"}, "group_by"),                                      # not a list
    ({"group_by": [3]}, "group_by"),                                                    # not a string
    ({"filter": [{"dimension": "region", "in": []}]}, "filter"),                        # empty `in`
    ({"filter": [{"dimension": "region", "in": ["east"]}, {"dimension": "region", "in": ["west"]}]}, "filter"),
    ({"filter": {"dimension": "region", "in": ["east"]}}, "filter"),                    # not a list
    ({"filter": [{"dimension": "region", "in": [1]}]}, "filter"),                       # not strings
    ({"filter": [{"dimension": "region", "in": ["east"], "extra": 1}]}, "filter"),      # extra key
])
def test_a_control_of_the_wrong_shape_is_a_bad_control_that_echoes_nothing(build, params, param):
    post = build()
    status, body, raw = post(params)
    assert status == 422 and body["detail"] == {"refused": "bad_control", "param": param}
    assert b"east" not in raw and b"control_account" not in raw
    # control: a valid pair answers
    status, _env, _ = post({"group_by": ["control_account", "region"],
                            "filter": [{"dimension": "region", "in": ["east"]}]})
    assert status == 200


def test_the_declared_dimensions_are_the_hierarchy_the_dimensions_and_the_extra_keys_in_order():
    from agent_fleet.utils import dataset_contracts as dc
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / "ev_group.yaml").write_text(contract_text(), encoding="utf-8", newline="\n")
        c = dc.load_contract("ev_group", Path(t))
    assert grouping.declared_dimensions(c, row_params=()) == ("control_account", "work_package", "region")
    assert "owner_email" not in grouping.declared_dimensions(c, row_params=())    # personal
    assert "period" not in grouping.declared_dimensions(c, row_params=())


def test_a_personal_column_is_never_offered_even_from_a_contract_the_loader_did_not_check():
    """The loader refuses a personal_data column among the dimensions, so this is the second guard:
    a contract built in code that names one is still never offered it."""
    from dataclasses import replace
    from agent_fleet.utils import dataset_contracts as dc
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / "ev_group.yaml").write_text(contract_text(), encoding="utf-8", newline="\n")
        c = dc.load_contract("ev_group", Path(t))
        # control: the loader is the first guard, and refuses the same declaration
        (Path(t) / "ev_bad.yaml").write_text(
            contract_text().replace("contract_id: ev_group", "contract_id: ev_bad")
            .replace('  region: {label: "Region", refers_to: attribute}\n',
                     '  region: {label: "Region", refers_to: attribute}\n'
                     '  owner_email: {label: "Owner", refers_to: attribute}\n'),
            encoding="utf-8", newline="\n")
        with pytest.raises(ValueError, match="is personal data"):
            dc.load_contract("ev_bad", Path(t))
    built = replace(c, dimensions=(*c.dimensions, ("owner_email", "fin:Owner")),
                    dimension_decls=(*c.dimension_decls, ("owner_email", "Owner", ("attribute", ""))))
    assert "owner_email" in built.personal
    assert grouping.declared_dimensions(built, row_params=()) == ("control_account", "work_package", "region")
    # control: the same column, not marked personal, would be offered
    plain = replace(built, personal=frozenset(built.personal - {"owner_email"}))
    assert "owner_email" in grouping.declared_dimensions(plain, row_params=())
