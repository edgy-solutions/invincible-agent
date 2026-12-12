"""A declared STATE row (TCPI and VAC in the sample) reads ONE version of a versioned dataset (2026-12-02).

A state row may list `version` in `inputs.params`. Over a dataset whose contract declares versions it is then
required: spoken, and checked against the contract's versions before anything is read (the resolver a built-in
uses, `_builtin_version`). The answer says which version it read, the registration offers a mandatory `version`
slot whose values are the contract's, an export that includes the row reads the package's one version, and boot
refuses a row that disagrees with its contract (a version-free row over a versioned contract, or a row listing
`version` over a contract that declares none). A state row takes no `default_version`: a version is spoken.

It builds on `test_a_built_in_reads_one_version.py`'s harness: the two-program EV world, a `version` column
(`PMB` is today's rows, `EAC` the same with `actual` scaled by 1.25), in the legacy names and under `roles`.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_a_forecast_measure_reads_one_version.py
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, export, export_profiles  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance.test_a_built_in_reads_one_version import (  # noqa: E402,F401
    FN_E, FN_V, VERSIONS, put, said, serve, vw, plain)
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, ONE, ROW_URN, token, world_ev)
from tests.finance.test_the_built_ins_read_the_roles import ask  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SAMPLE_ROWS = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
SAMPLE_PROFILES = REPO / "policy" / "overlays" / "sample" / "fin_export_profiles"
TCPI, VAC = "fin_tcpi", "fin_vac_cpi"
STATE_ROWS = (TCPI, VAC)
FILES = {TCPI: "fin_tcpi.yaml", VAC: "fin_vac.yaml"}
UNLISTED = "params: {program_id: {required: true}, window: {required: false}}"
LISTED = "params: {program_id: {required: true}, window: {required: false}, version: {required: true}}"


def install_rows(w, *, listed: bool, only=STATE_ROWS):
    """The sample's two state rows as an overlay: with `version` listed, or as the sample ships them.
    `engine.DECLARED` and the verb map follow, as the engine would load them."""
    d = w.tmp / f"state_rows_{'listed' if listed else 'unlisted'}"
    d.mkdir(exist_ok=True)
    for fn in only:
        text = (SAMPLE_ROWS / FILES[fn]).read_text(encoding="utf-8")
        assert UNLISTED in text, "control: the sample's row is as this test expects"
        (d / FILES[fn]).write_text(text.replace(UNLISTED, LISTED) if listed else text, encoding="utf-8")
    w.mp.setenv("MEASURE_VERB_OVERLAY_DIRS", str(d))
    rows = engine._load_declared()
    w.mp.setattr(engine, "DECLARED", rows)
    for r in rows.values():
        w.mp.setitem(engine.VERB_TO_FN, "mesh:" + r.verb, r.measure_id)
    return rows


def post(w, route, body):
    w._bearer(ALICE)
    r = w.client.post(route, headers={"Authorization": f"Bearer {token(ALICE)}"}, json={**body, "user_email": ALICE})
    return r.status_code, r.json()


# -- 1. a spoken version reads that version's rows and no other ---------------------------------------------

@pytest.mark.parametrize("fn", STATE_ROWS)
def test_1_a_state_row_with_a_version_answers_what_that_versions_rows_alone_answer(vw, fn):
    serve(vw)
    install_rows(vw, listed=True)
    spoken = {v: ask(vw, fn, version=v) for v in VERSIONS}
    for v in VERSIONS:
        status, env = spoken[v]
        assert status == 200, env
        assert env["version"] == v and env["version_source"] == "spoken"
        assert f"version {v}" in env["data_provenance"]
    install_rows(vw, listed=False)  # the same row, over a dataset holding one version's rows and declaring none
    plain(vw, "EAC")
    only_eac = said(ask(vw, fn))
    plain(vw, "PMB")
    only_pmb = said(ask(vw, fn))
    assert said(spoken["EAC"]) == only_eac
    assert said(spoken["PMB"]) == only_pmb
    assert only_eac != only_pmb, "control: the two versions answer differently"


@pytest.mark.parametrize("fn", STATE_ROWS)
def test_1_the_answers_address_is_the_versions(vw, fn):
    serve(vw)
    install_rows(vw, listed=True)
    ids = {v: ask(vw, fn, version=v)[1]["artifact_id"] for v in VERSIONS}
    assert ids["PMB"] != ids["EAC"]


@pytest.mark.parametrize("fn", STATE_ROWS)
def test_1_two_versions_with_identical_rows_are_two_answers_at_two_addresses(vw, fn):
    pmb = vw.base.with_columns(pl.lit("PMB").alias("version"))
    eac = vw.base.with_columns(pl.lit("EAC").alias("version"))  # PMB's rows, only the version column changed
    put(vw, vw.mp, vw.tmp, vw.variant, pl.concat([pmb, eac]))
    install_rows(vw, listed=True)
    got = {v: ask(vw, fn, version=v) for v in VERSIONS}
    for v in VERSIONS:
        assert got[v][0] == 200 and got[v][1]["version"] == v, got[v]
    assert got["PMB"][1]["series"], "control: the answer is not empty"
    assert got["PMB"][1]["series"] == got["EAC"][1]["series"], "control: the figures are the same figures"
    assert got["PMB"][1]["artifact_id"] != got["EAC"][1]["artifact_id"]


@pytest.mark.parametrize("fn", STATE_ROWS)
def test_1_a_window_and_a_version_are_both_honoured(vw, fn):
    serve(vw)
    install_rows(vw, listed=True)
    whole = ask(vw, fn, version="EAC")[1]
    first = whole["rows"][0]["period"]
    status, windowed = ask(vw, fn, version="EAC", window=[first])
    assert status == 200, windowed
    assert [r["period"] for r in windowed["rows"]] == [first] and windowed["version"] == "EAC"


# -- 2. no version, and an unknown one: refused, and nothing is read -----------------------------------------

@pytest.mark.parametrize("fn", STATE_ROWS)
def test_2_no_version_asks_which_and_reads_nothing(vw, fn):
    serve(vw)
    install_rows(vw, listed=True)
    vw.gate.asked.clear()
    status, body = ask(vw, fn)
    assert status == 422, body
    detail = body["detail"]
    assert detail["needs_slots"] == ["version"]
    assert all(v in detail["question"] for v in VERSIONS), detail["question"]
    assert vw.gate.asked == [], "nothing was read for a missing version"


@pytest.mark.parametrize("fn", STATE_ROWS)
def test_2_an_unknown_version_is_refused_and_nothing_is_read(vw, fn):
    serve(vw)
    install_rows(vw, listed=True)
    vw.gate.asked.clear()
    for bad in ("EAC-GOV", "pmb"):
        status, body = ask(vw, fn, version=bad)
        assert status == 422, body
        assert "version is not one of the declared versions" in str(body["detail"])
        assert "PMB" in str(body["detail"]) and "EAC" in str(body["detail"])
    assert vw.gate.asked == []
    status, _ = ask(vw, fn, version="EAC")  # control: a declared one reads, once
    assert status == 200 and len(vw.gate.asked) == 1


# -- 3. a version the row does not list, and a version the contract does not declare -------------------------

@pytest.mark.parametrize("fn", STATE_ROWS)
def test_3_a_version_spoken_to_a_row_that_does_not_list_it_is_a_bad_param(vw, fn):
    """As before this change: the row's params are what it admits. (Boot refuses such a row over a versioned
    contract; a served engine whose rows changed under it still refuses the param, and reads nothing.)"""
    serve(vw)
    install_rows(vw, listed=False)
    vw.gate.asked.clear()
    status, body = ask(vw, fn, version="EAC")
    assert status == 400 and "bad params" in body["detail"], body
    assert vw.gate.asked == []
    serve(vw, versions=False)  # and over an unversioned dataset, which is the row's home
    status, body = ask(vw, fn, version="EAC")
    assert status == 400 and "bad params" in body["detail"], body
    assert ask(vw, fn)[0] == 200


@pytest.mark.parametrize("fn", STATE_ROWS)
def test_3_a_version_to_a_row_listing_it_over_an_unversioned_dataset_is_refused(vw, fn):
    serve(vw, versions=False)
    install_rows(vw, listed=True)
    vw.gate.asked.clear()
    status, body = ask(vw, fn, version="PMB")
    assert status == 422 and "declares no versions" in str(body["detail"]), body
    assert vw.gate.asked == []


# -- 4. boot -----------------------------------------------------------------------------------------------

def test_4_boot_refuses_a_version_free_state_row_over_a_versioned_contract(vw):
    serve(vw)
    install_rows(vw, listed=False)
    with pytest.raises(RuntimeError) as e:
        engine._check_state_row_versions()
    text = str(e.value)
    for fn in STATE_ROWS:
        assert fn in text and FILES[fn] in text
    assert "lists no `version`" in text and "PMB" in text and "EAC" in text
    with pytest.raises(RuntimeError):  # the engine's own boot is where it is refused
        with TestClient(engine.app):
            pass


def test_4_boot_refuses_a_state_row_listing_version_over_a_contract_that_declares_none(vw):
    serve(vw, versions=False)
    install_rows(vw, listed=True, only=(TCPI,))
    with pytest.raises(RuntimeError) as e:
        engine._check_state_row_versions()
    text = str(e.value)
    assert TCPI in text and FILES[TCPI] in text and "lists `version`" in text and "no versions" in text
    with pytest.raises(RuntimeError):
        with TestClient(engine.app):
            pass


def test_4_boot_accepts_the_agreeing_pairs_and_checks_nothing_without_a_dataset(vw):
    serve(vw)
    install_rows(vw, listed=True)
    engine._check_state_row_versions()
    with TestClient(engine.app):
        pass
    serve(vw, versions=False)
    install_rows(vw, listed=False)
    engine._check_state_row_versions()
    with TestClient(engine.app):
        pass
    serve(vw)
    install_rows(vw, listed=False)
    vw.mp.delenv("FIN_DATASET_URN")
    engine._check_state_row_versions()  # no dataset: the rows are inert and there is no contract to check


def test_4_a_state_row_that_reads_the_seed_is_not_checked(vw):
    """`source: seed` reads the platform's seed, which has no versions: such a row lists none and boots."""
    serve(vw)
    rows = install_rows(vw, listed=False)
    seeded = {fn: row.__class__(**{**row.__dict__, "source": "seed"}) for fn, row in rows.items()}
    engine._check_state_row_versions(seeded)


def test_4_a_state_row_takes_no_default_version(vw, tmp_path):
    from agent_fleet.finance_agent import measure_verbs
    d = tmp_path / "with_default"
    d.mkdir()
    text = (SAMPLE_ROWS / FILES[TCPI]).read_text(encoding="utf-8").replace(UNLISTED, LISTED)
    (d / FILES[TCPI]).write_text(f"{text.rstrip()}\ndefault_version: PMB\n", encoding="utf-8")
    with pytest.raises(measure_verbs.MeasureVerbError, match="default_version"):
        measure_verbs.load_measure_verbs(overlay_dirs=[d])


# -- 5. registration ---------------------------------------------------------------------------------------

def _state_calls(calls):
    return [c for c in calls if c["fn"] in STATE_ROWS]


def test_5_a_state_row_listing_version_registers_a_mandatory_slot_of_the_contracts_versions(vw):
    serve(vw)
    install_rows(vw, listed=True)
    calls = _state_calls(engine._registration_calls())
    assert {c["fn"] for c in calls} == set(STATE_ROWS)
    built_in = {s["name"]: s for c in engine._registration_calls() if c["fn"] == FN_E for s in c["slots"]}["version"]
    for c in calls:
        (slot,) = [s for s in c["slots"] if s["name"] == "version"]
        assert slot["values"] == VERSIONS and slot["required"] is True and slot["kind"] == "spoken-mandatory"
        assert "default" not in slot
        assert slot == built_in, "the shape of a built-in's mandatory version slot"  # same enum, same values


def test_5_without_versions_or_a_dataset_the_state_rows_register_no_version_slot(vw):
    serve(vw, versions=False)
    install_rows(vw, listed=False)
    for calls in (_state_calls(engine._registration_calls()),):
        assert calls and all("version" not in [s["name"] for s in c["slots"]] for c in calls)
    serve(vw)
    install_rows(vw, listed=True)
    vw.mp.delenv("FIN_DATASET_URN")
    assert all("version" not in [s["name"] for s in c["slots"]] for c in _state_calls(engine._registration_calls()))


# -- 6. exports ---------------------------------------------------------------------------------------------

def _scope():
    return next(iter(export.RECIPIENT_SCOPES))


def _panel(i, fn, **params):
    verb = next((v["verb"] for v in engine.VERBS if v["fn"] == fn), None) or "mesh:" + engine.DECLARED[fn].verb
    return {"panel": i, "verb": verb, "params": {"program_id": _scope().split(".", 1)[1], **params}}


def _package(w, *panels):
    return post(w, "/package_export", {
        "recipient_scope": _scope(),
        "canvas": {"template_id": "t", "template_hash": "h", "panels": [_panel(i, *p[:1], **p[1]) for i, p in enumerate(panels)]}})


@pytest.fixture
def ew(vw, monkeypatch):
    """The versioned world with listed state rows, a cell for them, and the package's read recorded: the
    package route stops (418) at its one-version state read, which is as far as this file needs it to go."""
    serve(vw)
    install_rows(vw, listed=True)
    monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"PROGRAM_FINANCE"}))
    vw.read_versions = []

    def stop(reads, program_id, fns, receipts, version=None):
        vw.read_versions.append(version)
        raise HTTPException(status_code=418, detail="stopped after the version was fixed")

    monkeypatch.setattr(engine, "_export_program_state", stop)
    return vw


def test_6_a_package_of_state_panels_of_two_versions_is_refused(ew):
    status, body = _package(ew, (TCPI, {"version": "PMB"}), (VAC, {"version": "EAC"}))
    assert status == 422 and body["detail"]["error"] == "one_version_per_package", body
    assert "PMB" in body["detail"]["message"] and "EAC" in body["detail"]["message"]
    assert ew.read_versions == []


def test_6_a_state_panel_and_a_built_in_panel_of_two_versions_are_refused(ew):
    status, body = _package(ew, (FN_V, {"version": "PMB"}), (TCPI, {"version": "EAC"}))
    assert status == 422 and body["detail"]["error"] == "one_version_per_package", body
    assert ew.read_versions == []


def test_6_state_and_built_in_panels_of_one_version_read_that_version(ew):
    status, body = _package(ew, (FN_V, {"version": "EAC"}), (TCPI, {"version": "EAC"}), (VAC, {"version": "EAC"}))
    assert status == 418, body  # past the one-version check, into the package's read
    assert ew.read_versions == ["EAC"]
    ew.read_versions.clear()
    status, body = _package(ew, (VAC, {"version": "PMB"}))  # a state panel alone fixes the package's version
    assert status == 418 and ew.read_versions == ["PMB"]


def test_6_a_package_state_panel_with_no_version_is_refused_as_a_missing_slot(ew):
    status, body = _package(ew, (TCPI, {}))
    assert status == 422 and body["detail"]["needs_slots"] == ["version"], body
    assert ew.read_versions == []


def test_6_a_package_state_panel_with_an_unknown_version_is_refused(ew):
    status, body = _package(ew, (TCPI, {"version": "EAC-GOV"}))
    assert status == 422 and "declared versions" in str(body["detail"]), body
    assert ew.read_versions == []


def test_6_a_cdrl_state_source_with_no_spoken_version_is_refused_as_a_missing_slot(ew, monkeypatch, tmp_path):
    """A CDRL source is asked with the program alone: a state row has no default, so no version is spoken."""
    import yaml
    raw = yaml.safe_load((SAMPLE_PROFILES / "cdrl_a001_ev_summary_json.yaml").read_text(encoding="utf-8"))
    raw["name"] = "cdrl_tcpi_only"
    raw["sources"] = [{"fn": TCPI}]
    raw["table"]["columns"] = [c for c in raw["table"]["columns"] if c["from"] in ("period", "fin_tcpi.tcpi")]
    d = tmp_path / "profiles"
    d.mkdir()
    (d / "cdrl_tcpi_only.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    profiles = {p.name: p for p in export_profiles.load_export_profiles(overlay_dirs=[d], declared=engine.DECLARED)}
    assert "cdrl_tcpi_only" in profiles
    monkeypatch.setattr(engine, "PROFILES", profiles)
    monkeypatch.setattr(engine, "_cdrl_may_export", lambda profile, caller: True)
    status, body = post(ew, "/cdrl_export", {"profile": "cdrl_tcpi_only", "program_id": ONE})
    assert status == 422 and body["detail"]["needs_slots"] == ["version"], body
    assert ew.read_versions == []


def test_6_the_export_resolver_counts_a_state_panels_version(ew):
    assert engine._export_version([(TCPI, {"program_id": ONE, "version": "EAC"})]) == ["EAC"]
    assert engine._export_version([(FN_V, {"program_id": ONE, "version": "PMB"}),
                                   (VAC, {"program_id": ONE, "version": "PMB"})]) == ["PMB"]
    assert engine._export_version([(TCPI, {"program_id": ONE, "version": "EAC"}),
                                   (VAC, {"program_id": ONE, "version": "PMB"})]) == ["EAC", "PMB"]
    with pytest.raises(HTTPException) as e:
        engine._export_version([(TCPI, {"program_id": ONE})])
    assert e.value.status_code == 422 and e.value.detail["needs_slots"] == ["version"]


# -- 7. the guard in `_asset_state` stays, and no route reaches it with a listed version --------------------

def test_7_the_guard_stays_for_a_caller_that_reaches_it_without_a_version(vw):
    serve(vw)
    with pytest.raises(HTTPException) as e:
        engine._asset_state(ROW_URN, {"program_id": ONE}, [], None)
    assert e.value.status_code == 422 and e.value.detail["error"] == "version_required"
    assert vw.gate.asked == []


def test_7_no_route_reaches_the_guard_with_a_listed_version(ew):
    seen = []
    for fn in STATE_ROWS:
        for extra in ({}, {"version": "PMB"}, {"version": "EAC"}, {"version": "NOPE"}, {"version": "EAC", "window": ["x"]}):
            seen.append(ask(ew, fn, **extra))
    seen.append(_package(ew, (TCPI, {}))[:2])
    seen.append(_package(ew, (TCPI, {"version": "EAC"}))[:2])
    assert {s for s, _ in seen} >= {200, 422}
    assert all("version_required" not in json.dumps(b) for _, b in seen)
    assert asset_inputs.dataset_contract().versions == tuple(VERSIONS)
