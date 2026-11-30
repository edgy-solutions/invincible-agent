"""A control account the resolver offers is one the measure answers for (engine-fin).

`fin_performance_indices` takes `ca_id`, the one slot whose referent is a hierarchy class. The router
binds the candidate's `instance_id`, which for an asset's control account is its PATH, so the route
accepts that path and narrows to that account's rows: two accounts with one name under two parents
are never one figure. A path that names no account of the read is refused, whatever its last name.

Population: every asset control account `/enumerate_instances` offers, over both shipped contracts.
The expected figures are polars sums over the served frame, not the engine's state.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_a_control_account_path_narrows_the_measure.py
"""
from __future__ import annotations

import json

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, measure_verbs  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, ONE, _clean_env, token, world,
)
from tests.finance.test_a_flow_row_draws_to_its_declared_depth import b_frame  # noqa: E402

ACCOUNT = engine.FIN + "ControlAccount"
FN = "fin_performance_indices"


def measure(world, ca_id, program=ONE):
    world._bearer(ALICE)
    return world.client.post(f"/measure/{FN}", headers={"Authorization": f"Bearer {token(ALICE)}"}, json={
        "params": {"program_id": program, "ca_id": ca_id}, "user_email": ALICE})


def account_levels(contract):
    """The hierarchy's columns from the top down to the control account, read from the declaration."""
    levels = asset_inputs.hierarchy_levels(contract)
    at = [role for _, role in levels].index(asset_inputs.ROLE_CONTROL_ACCOUNT)
    return [column for column, _ in levels[:at + 1]]


def rows_at(frame, contract, path):
    for column, name in zip(account_levels(contract), path):
        frame = frame.filter(pl.col(column) == name)
    return frame


def path_of(frame, contract, name):
    """The one path the control account called `name` has in `frame`."""
    (path,) = frame.filter(pl.col("control_account") == name).select(
        account_levels(contract)).unique().iter_rows()
    return list(path)


def by_period(frame):
    return {r["period"]: (r["bcws"], r["bcwp"], r["acwp"]) for r in
            frame.group_by("period").agg(pl.col("bcws", "bcwp", "acwp").sum()).iter_rows(named=True)}


def figures(response):
    assert response.status_code == 200, response.text
    return {r["period"]: (r["bcws"], r["bcwp"], r["acwp"]) for r in response.json()["rows"]}


def serve(world, frame, tmp_path):
    """The asset served is `frame`, all of it in program ONE."""
    frame = frame.with_columns(pl.lit(ONE).alias(world.contract.scope))
    path = tmp_path / "accounts.parquet"
    frame.write_parquet(path)
    world.gate.frame = pl.scan_parquet(path)
    return frame


def renamed(names, to):
    return b_frame().with_columns(
        pl.when(pl.col("control_account").is_in(names)).then(pl.lit(to))
        .otherwise(pl.col("control_account")).alias("control_account"))


@pytest.fixture
def b_world(world):
    if world.contract.contract_id != "program_b":
        pytest.skip("the EV fixture's control account has no parent")
    return world


def test_ca_id_is_the_only_slot_of_a_hierarchy_class():
    """The census the route's narrowing rests on: a second such slot needs the same treatment."""
    classes = {engine.FIN + c for c in asset_inputs._ROLE_CLASS.values()}
    found = {(v["fn"], s["name"]) for v in engine.VERBS for s in engine.slots_for(v["fn"])
             if s.get("referent") in classes}
    found |= {(r.measure_id, s["name"]) for r in engine.DECLARED.values() for s in engine._declared_slots(r)
              if s.get("referent") in classes}
    assert found == {(FN, "ca_id")}


def test_every_control_account_offered_is_answered_with_its_own_rows(world):
    frame = world.frame.filter(pl.col(world.contract.scope) == ONE)
    offered = [m for m in world.enumerate(ACCOUNT, ALICE) if m.get("programs") == [ONE]]
    expected = {tuple(r) for r in frame.select(account_levels(world.contract)).unique().iter_rows()}
    assert {tuple(json.loads(m["instance_id"])) for m in offered} == expected and len(offered) > 1
    for m in offered:
        path = json.loads(m["instance_id"])
        response = measure(world, m["instance_id"])
        assert figures(response) == by_period(rows_at(frame, world.contract, path)), path
        assert {r["scope_label"] for r in response.json()["rows"]} == {f"{' / '.join(path)} ({path[-1]})"}


def test_one_name_under_two_parents_is_two_accounts_and_two_figures(b_world, tmp_path):
    # CA-01 and CA-20 differ in every period's amount, so one name's two accounts are told apart.
    frame = serve(b_world, renamed(["CA-01", "CA-20"], "CA-01"), tmp_path)
    got = b_world.resolve("CA-01", ACCOUNT, ALICE)
    assert len(got) == 2, got
    answers = []
    for c in got:
        path = json.loads(c["instance_id"])
        answers.append(figures(measure(b_world, c["instance_id"])))
        assert answers[-1] == by_period(rows_at(frame, b_world.contract, path)), path
    merged = by_period(frame.filter(pl.col("control_account") == "CA-01"))
    assert answers[0] != answers[1] and merged not in answers  # the control: the frame tells them apart


def test_a_path_that_names_no_account_is_refused_whatever_its_last_name(b_world, tmp_path):
    frame = serve(b_world, b_frame(), tmp_path)
    path = path_of(frame, b_world.contract, "CA-03")
    assert measure(b_world, json.dumps(path)).status_code == 200  # the control
    # One wrong name at each level in turn, and a path that is sound but goes on into a work package
    # the account really has: its length is all that is wrong with it.
    package = sorted(rows_at(frame, b_world.contract, path)["work_package"].unique().to_list())[0]
    wrong = [[*path[:i], "B-NONE", *path[i + 1:]] for i in range(len(path))]
    for bad in (*wrong, path[:-1], [path[-1]], [*path, package]):
        response = measure(b_world, json.dumps(bad))
        assert response.status_code == 422, (bad, response.text)
        assert response.json()["detail"] == {"not_in_model": f"unknown control account {' / '.join(bad)!r}"}


def test_a_bare_name_still_names_an_account(world):
    frame = world.frame.filter(pl.col(world.contract.scope) == ONE)
    name = sorted(frame["control_account"].unique().to_list())[0]
    assert figures(measure(world, name)) == by_period(frame.filter(pl.col("control_account") == name))


@pytest.mark.parametrize("by", ["no dataset", "a row that says source: seed"])
def test_a_path_never_reaches_the_seeds_accounts(world, monkeypatch, by):
    """Where the seed answers, its accounts have bare ids: a path ending in one of them is an unknown
    account, not that account. A row may say `source: seed` while the dataset is configured."""
    if by == "no dataset":
        monkeypatch.delenv("FIN_DATASET_URN")
    else:
        monkeypatch.setitem(engine.SOURCES, FN, measure_verbs.SourceRow(
            measure_id=FN, source=measure_verbs.SOURCE_SEED, source_reason="a test reason", ratified_by="a test"))
    seed_program = world.seed_program.program_id
    bare = next(c.ca_id for c in engine.STATE.control_accounts if c.program_id == seed_program)
    control = measure(world, bare, seed_program)
    assert control.status_code == 200, control.text
    assert (control.json().get("data_source") or {}).get("kind") == (None if by == "no dataset" else "seed")
    response = measure(world, json.dumps(["ANY", bare]), seed_program)
    assert response.status_code == 422 and "not_in_model" in response.json()["detail"], response.text


def test_every_check_runs_on_the_whole_read_not_the_account(b_world, tmp_path):
    """A fault in another account's rows is refused even when the question names a sound one."""
    frame = serve(b_world, b_frame(), tmp_path)
    path = path_of(frame, b_world.contract, "CA-03")
    assert measure(b_world, json.dumps(path)).status_code == 200  # the control
    serve(b_world, pl.concat([frame, frame.filter(pl.col("control_account") == "CA-01").head(1)]), tmp_path)
    response = measure(b_world, json.dumps(path))
    assert response.status_code == 502, response.text
    assert response.json()["detail"]["rule"] == "duplicate_key"


@pytest.mark.parametrize("name", ["CA-É1", "管理"])
def test_a_non_ascii_name_under_a_parent_is_its_path_unescaped_and_answered(b_world, tmp_path, name):
    frame = serve(b_world, renamed(["CA-01"], name), tmp_path)
    path = path_of(frame, b_world.contract, name)
    (candidate,) = b_world.resolve(name, ACCOUNT, ALICE)
    assert candidate["instance_id"] == json.dumps(path, ensure_ascii=False)
    assert name in candidate["instance_id"]
    assert figures(measure(b_world, candidate["instance_id"])) == by_period(
        rows_at(frame, b_world.contract, path))


@pytest.mark.parametrize("value", [
    None, "", "1.1", 7, "[", "[]", "[1]", '["a", ""]', '["a", 1]', '"a"', '{"a": 1}'])
def test_a_value_that_is_not_an_array_of_names_is_not_a_path(value):
    assert asset_inputs.member_path(value) is None


def test_a_path_is_read_back_as_it_was_written():
    path = ("B", "B-1", "É")
    assert asset_inputs.member_path(json.dumps(list(path), ensure_ascii=False)) == path
