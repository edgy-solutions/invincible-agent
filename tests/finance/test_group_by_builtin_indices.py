"""`group_by` and `filter` on the BUILT-IN `fin_performance_indices` (slice 4 of proposal
`a-deployment-brings-its-own-algorithms-and-an-answer-is-interactive`; design note section 3.2), through the
REAL engine route. The built-in's row (`policy/measure_verbs/fin_performance_indices.yaml`) opts in; a request
naming neither control is answered as it always was, so the export profiles do not move.

Fixtures are slice 3's (`test_group_by_state_rows.py`): the `gb3_prog` contract (region, shift) and its frame.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_group_by_builtin_indices.py
"""
from __future__ import annotations

import dataclasses
import json

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, measure_verbs, measures  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env, frame_of, token  # noqa: E402,F401
from tests.finance.test_group_by_state_rows import (  # noqa: E402,F401
    ALLOWED, PROGRAM, REPO, build, check, contract_text, frame, oracle, split)

FN = "fin_performance_indices"
SHIPPED = engine.SOURCES[FN]


def _row(**kw):
    return dataclasses.replace(engine.SOURCES[FN], **kw)


@pytest.fixture
def served(build, monkeypatch):
    """`make(variant, opted=True, **kw)` -> post(params, fn=FN) over the built-in, its row opted in (as shipped)
    or not (the control). The state-row fixtures of slice 3 sit beside it, unused."""
    def make(variant="prog", *, opted=True, **kw):
        post = build(variant, **kw)
        monkeypatch.setitem(engine.SOURCES, FN, SHIPPED if opted else _row(group_by_max=0, filterable=False, condition_indices=()))
        assert opted == (engine.SOURCES[FN].controls == ("group_by", "filter", "every_period"))  # the shipped row opts in
        return post
    return make


def cum_cpi(variant="prog", where=None):
    """The built-in's own function, run on that group's rows alone."""
    import tempfile, pathlib
    from agent_fleet.utils import dataset_contracts
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d) / f"gb3_{variant}.yaml"
        p.write_text(contract_text(variant), encoding="utf-8", newline="\n")
        contract = dataset_contracts.load_contracts(p)[f"gb3_{variant}"]
    f = frame(variant)
    for c, v in (where or {}).items():
        f = f.filter(pl.col(c).is_in(v))
    state = asset_inputs.state_from_rows(f, PROGRAM, contract)
    return [r["cum_cpi"] for r in measures.fin_performance_indices(state, program_id=PROGRAM)]


def test_1_a_plain_request_is_the_answer_it_always_was(served):
    s1, plain = served(opted=False)({}, fn=FN)
    s2, opted = served()({}, fn=FN)
    assert (s1, s2) == (200, 200)
    assert opted["rows"] == plain["rows"] and opted["artifact_id"] == plain["artifact_id"]
    assert opted.get("verdict") == plain.get("verdict") and opted.get("explanations") == plain.get("explanations")
    assert all("group" not in r for r in opted["rows"])
    assert opted["controls"] == {"group_by": [], "filter": []}
    assert [g["dimension"] for g in opted["grain"]] == ["period"]
    assert "controls" not in plain and "grain" not in plain  # the control: a row that opts in to nothing


def test_2_group_by_is_one_run_per_group(served):
    post = served()
    status, env = post({"group_by": ["region"]}, fn=FN)
    assert status == 200
    parts = split(env["rows"])
    assert list(parts) == [(("region", "east"),), (("region", "west"),)]
    for key, rows in parts.items():
        assert all(list(r)[:2] == ["period", "group"] for r in rows)
        assert [r["cum_cpi"] for r in rows] == cum_cpi(where={"region": [key[0][1]]})
    assert env["controls"] == {"group_by": ["region"], "filter": []}
    assert [g["dimension"] for g in env["grain"]] == ["period", "region"]
    assert not {"verdict", "explanations", "explanations_withheld"} & set(env)  # each would describe one group
    # the same request is not the plain request's artifact
    assert env["artifact_id"] != post({}, fn=FN)[1]["artifact_id"]
    # one group (a filter keeping one member): the verdict is back
    status, one = post({"group_by": ["region"], "filter": [{"dimension": "region", "in": ["east"]}]}, fn=FN)
    assert status == 200 and "verdict" in one and len(split(one["rows"])) == 1


def test_2_a_summary_and_explanations_describe_one_group_only(served, monkeypatch):
    """The shipped row declares no explanations and SUMMARY has no entry for this function, so the gates are
    provoked with stand-ins: over several groups neither is given (each would describe one group), over
    one group both are."""
    monkeypatch.setitem(measures.SUMMARY, FN, lambda rows: {"summary_probe": len(rows)})
    monkeypatch.setattr(engine, "_explanations_of",
                        lambda fn, rows: ([{"id": "probe", "text": "t"}], [{"id": "held", "missing": ["x"]}]))
    post = served()
    probes = {"summary_probe", "explanations", "explanations_withheld"}
    status, many = post({"group_by": ["region"]}, fn=FN)
    assert status == 200 and len(split(many["rows"])) == 2 and not probes & set(many)
    status, one = post({"group_by": ["region"], "filter": [{"dimension": "region", "in": ["east"]}]}, fn=FN)
    assert status == 200 and len(split(one["rows"])) == 1 and probes <= set(one)


def test_3_filter_keeps_the_members_asked_and_refuses_an_unknown_one(served):
    post = served()
    status, env = post({"filter": [{"dimension": "region", "in": ["east"]}]}, fn=FN)
    assert status == 200 and all("group" not in r for r in env["rows"])
    assert [r["cum_cpi"] for r in env["rows"]] == cum_cpi(where={"region": ["east"]})
    assert env["controls"] == {"group_by": [], "filter": [{"dimension": "region", "in": ["east"]}]}
    status, body = post({"filter": [{"dimension": "region", "in": ["nowhere"]}]}, fn=FN)
    assert (status, body["detail"]) == (422, {"refused": "value_not_offered", "param": "filter"})


def test_4_an_undeclared_dimension_and_too_many_are_refused(served):
    post = served()
    status, body = post({"group_by": ["program_name"]}, fn=FN)
    assert (status, body["detail"]) == (422, {"refused": "dimension_not_offered", "param": "group_by"})
    status, body = post({"group_by": ["region", "shift", "control_account"]}, fn=FN)
    assert status == 422 and body["detail"]["refused"] == "bad_control"
    assert post({"group_by": ["region", "shift"]}, fn=FN)[0] == 200  # control: max is 2


def test_5_not_additive_is_refused_when_grouped_but_the_plain_request_answers(served):
    post = served("prog", earned_additive=False)
    status, body = post({"group_by": ["region"]}, fn=FN)
    assert status == 422
    assert body["detail"] == {"refused": "not_additive", "keyword": "earned", "column": "bcwp",
                              "over": "work_package"}
    # the built-in is not held to additivity on a plain request: it has shipped answers
    assert post({}, fn=FN)[0] == 200


def test_6_with_no_asset_there_is_no_dimension_to_offer(served):
    post = served(asset=False)
    status, body = post({"group_by": ["region"]}, fn=FN)
    assert (status, body["detail"]) == (422, {"refused": "dimension_not_offered", "param": "group_by"})
    status, env = post({}, fn=FN)
    assert status == 200 and env["controls"] == {"group_by": [], "filter": []} and "grain" not in env


def test_7_a_built_in_that_does_not_opt_in_still_refuses_a_control_as_bad_params(served):
    post = served()
    assert engine.SOURCES["fin_burn_rate"].controls == ()
    status, body = post({"group_by": ["region"]}, fn="fin_burn_rate")
    assert status == 400 and "bad params for fin_burn_rate" in body["detail"]
    status, body = served(opted=False)({"group_by": ["region"]}, fn=FN)
    assert status == 400 and "bad params for fin_performance_indices" in body["detail"]


def _load(tmp_path, monkeypatch, text, name="r.yaml"):
    overlay = tmp_path / "ov"
    overlay.mkdir(exist_ok=True)
    (overlay / name).write_text(text, encoding="utf-8", newline="\n")
    fns = list(measures.OUTPUT_URI)
    return measure_verbs.load_measure_sources(
        overlay_dirs=[overlay], builtins=(fns, [v["verb"].split(":", 1)[-1] for v in engine.VERBS]))


OPT = "inputs:\n  params:\n    group_by: {dimensions: declared, max: 2}\n    filter: {dimensions: declared}\n"


def test_8_the_loader_admits_only_the_groupable_built_in_with_only_the_controls(tmp_path, monkeypatch):
    shipped = {r.measure_id: r for r in measure_verbs.load_measure_sources(
        builtins=(list(measures.OUTPUT_URI), [v["verb"].split(":", 1)[-1] for v in engine.VERBS]))}
    assert (shipped[FN].group_by_max, shipped[FN].filterable) == (2, True)
    assert shipped["fin_burn_rate"].controls == ()
    with pytest.raises(ValueError) as ei:
        _load(tmp_path, monkeypatch, "measure_id: fin_burn_rate\nsource: asset\n" + OPT)
    assert f"measure_id 'fin_burn_rate': group_by/filter on a built-in: only {sorted(measure_verbs.GROUPABLE_BUILTINS)}" \
        in str(ei.value)
    with pytest.raises(ValueError) as ei:
        _load(tmp_path, monkeypatch, f"measure_id: {FN}\nsource: asset\ninputs:\n  params:\n    program_id: {{required: true}}\n")
    assert "program_id" in str(ei.value)
    with pytest.raises(ValueError) as ei:
        _load(tmp_path, monkeypatch, f"measure_id: {FN}\nsource: asset\ninputs:\n  state: {{}}\n  params: {{}}\n")
    assert "state" in str(ei.value)
    with pytest.raises(ValueError) as ei:
        _load(tmp_path, monkeypatch, f"measure_id: {FN}\nsource: seed\nreason: r\nratified_by: o\n" + OPT)
    assert measure_verbs._seed_controls_refusal(FN) in str(ei.value)
    with pytest.raises(ValueError) as ei:
        _load(tmp_path, monkeypatch, f"measure_id: {FN}\nsource: asset\ninputs:\n  params:\n"
                                     "    group_by: {dimensions: declared, max: 9}\n")
    assert "max" in str(ei.value)
    rows = _load(tmp_path, monkeypatch, f"measure_id: {FN}\nsource: asset\n" + OPT.replace("max: 2", "max: 3"))
    assert [r.group_by_max for r in rows if r.measure_id == FN] == [3]


def test_9_ca_id_narrows_first_then_groups(served):
    post = served()
    from agent_fleet.utils import dataset_contracts
    import pathlib, tempfile
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d) / "gb3_prog.yaml"
        p.write_text(contract_text("prog"), encoding="utf-8", newline="\n")
        contract = dataset_contracts.load_contracts(p)["gb3_prog"]
    levels = asset_inputs.hierarchy_levels(contract)
    cols = [c for c, _ in levels]
    depth = [role for _, role in levels].index(asset_inputs.ROLE_CONTROL_ACCOUNT) + 1
    f = frame("prog")
    first = f.row(0, named=True)
    path = [first[c] for c in cols[:depth]]
    region = first["region"]
    status, env = post({"ca_id": json.dumps(path), "group_by": ["shift"]}, fn=FN)
    assert status == 200
    held = f.filter(pl.col("control_account") == first["control_account"])
    assert {r["group"]["shift"] for r in env["rows"]} == set(held["shift"].to_list())
    for key, rows in split(env["rows"]).items():
        assert [r["cum_cpi"] for r in rows] == cum_cpi(where={"control_account": [first["control_account"]],
                                                              "shift": [key[0][1]]})
    # control: the account's region is the only one a region grouping then sees
    status, env = post({"ca_id": json.dumps(path), "group_by": ["region"]}, fn=FN)
    assert status == 200 and {r["group"]["region"] for r in env["rows"]} == {region}


def test_10_a_package_panel_names_no_control_and_takes_the_unchanged_path(served, monkeypatch):
    # `package_export`, `cdrl_export` and `/measure` all call `_measure_envelope(fn, dict(params), caller=...)`;
    # a panel's params name no control, so the rows are the row-not-opted-in's, byte for byte. (The call
    # needs a request's bearer, so it is made through `/measure` with the panel's params.)
    before = served(opted=False)({}, fn=FN)[1]
    after = served(opted=True)({}, fn=FN)[1]
    assert after["rows"] == before["rows"] and after["artifact_id"] == before["artifact_id"]
    assert after.get("verdict") == before.get("verdict")
