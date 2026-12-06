"""A built-in reads ONE version of a dataset whose contract declares versions (2026-12-02).

The deployment contract may declare `version_dimension`. A built-in then reads the rows of exactly one
version: the one its caller spoke, else its row's `default_version`, else the answer is a 422 `needs_slots`
asking which, before anything is read. The answer says which version it read and how it came to it, the
registration offers a `version` slot whose values are the contract's own, a ranked row's drill opens only
its version's rows, and the lookups (which take no version) still list every member once. A deployment that
declares no versions is untouched.

Two variants of the same contract, each with a `version` string column (required, in the grain): the legacy
column names, and the `roles` form with every column renamed. `PMB` is today's rows; `EAC` is the same rows
with `actual` scaled by 1.25. The overlay rows that carry `default_version` live in a tmp overlay dir.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_a_built_in_reads_one_version.py
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, drill, grouping, lookups, measure_verbs, measures  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent.slots import slots_for  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, ONE, ROW_URN, token, world,
)
from tests.finance.test_a_ranked_driver_opens_to_its_rows import _with_variance  # noqa: E402
from tests.finance.test_the_built_ins_read_the_roles import (  # noqa: E402
    ask, call, rename_map, renamed, scrub, top_element, write_contract,
)

REPO = Path(__file__).resolve().parents[2]
EV = REPO / "contracts" / "ev_fixture.yaml"
SEED_ROWS = REPO / "policy" / "measure_verbs"
SAMPLE_ROWS = REPO / "policy" / "overlays" / "sample" / "measure_verbs"

VERSIONS = ["PMB", "EAC"]
FN_V, FN_E = "fin_variance_analysis", "fin_eac_calculation"
EXTRA = {FN_V: {}, FN_E: {"method": "CPI"}}
BOTH = (FN_V, FN_E)
VERSION_KEYS = ("version", "version_source")


# -- the contract and its rows ---------------------------------------------------------------------------

def contract_raw(variant, *, versions=True, extra_grain=None):
    """`(raw, ren)`: the EV fixture's contract with a `version` column in its grain (or without), under the
    legacy names or, as `roles`, with every column renamed; `ren` is the rename (empty for legacy)."""
    raw = yaml.safe_load(EV.read_text(encoding="utf-8"))
    cid = f"v_{variant}_{'versioned' if versions else 'plain'}{'_x' if extra_grain else ''}"
    if versions:
        raw["columns"].append({"name": "version", "type": "string", "required": True, "nullable": False})
        raw["grain"] = [*raw["grain"], "version"]
        raw["version_dimension"] = {"column": "version", "values": list(VERSIONS),
        "label": "Version", "refers_to": {"class": "http://invincible-agent/fin#Version"}}
    if extra_grain:
        raw["columns"].append({"name": extra_grain, "type": "string", "required": True, "nullable": False})
        raw["grain"] = [*raw["grain"], extra_grain]
        raw["dimensions"] = {**raw.get("dimensions", {}), extra_grain: {"label": extra_grain, "refers_to": "attribute"}}
    if variant == "legacy":
        raw["contract_id"] = cid
        return raw, {}
    ren = rename_map(raw)
    version = raw.get("version_dimension")
    raw = renamed(raw, ren, cid)
    if version:
        raw["version_dimension"] = {"column": ren[version["column"]], "values": version["values"],
            "label": "Version", "refers_to": {"class": "http://invincible-agent/fin#Version"}}
    return raw, ren


def versioned_frame(frame, only=None):
    """PMB: `frame` as it is. EAC: the same rows with `acwp` (actual) scaled by 1.25. `only` keeps one."""
    pmb = frame.with_columns(pl.lit("PMB").alias("version"))
    eac = frame.with_columns((pl.col("acwp") * 1.25).alias("acwp"), pl.lit("EAC").alias("version"))
    return {"PMB": pmb, "EAC": eac}[only] if only else pl.concat([pmb, eac])


def put(w, mp, tmp_path, variant, frame, *, versions=True, extra_grain=None):
    """Serve `frame` (legacy names) under the variant's contract; `w.contract`, `w.frame` follow."""
    raw, ren = contract_raw(variant, versions=versions, extra_grain=extra_grain)
    directory = tmp_path / f"contracts_{raw['contract_id']}"
    contract = write_contract(directory, raw)
    served = frame.rename({c: ren[c] for c in frame.columns}) if ren else frame
    w.gate.frame = served.lazy()
    w.gate.asked.clear()
    mp.setenv("DATASET_CONTRACT_DIR", str(directory))
    mp.setenv("FIN_DATASET_CONTRACT", raw["contract_id"])
    w.contract, w.frame = contract, served
    return contract


def overlay_with_defaults(mp, tmp_path, defaults):
    """A tmp overlay dir holding each built-in's seed row with its `default_version`; `engine.SOURCES` is
    what the engine would load with that overlay. Returns the dir."""
    d = tmp_path / "overlay_defaults"
    d.mkdir(exist_ok=True)
    for fn, default in defaults.items():
        text = (SEED_ROWS / f"{fn}.yaml").read_text(encoding="utf-8")
        (d / f"{fn}.yaml").write_text(f"{text.rstrip()}\ndefault_version: {default}\n", encoding="utf-8")
    mp.setenv("MEASURE_VERB_OVERLAY_DIRS", str(d))
    rows = measure_verbs.load_measure_sources(
        builtins=(measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in engine.VERBS]))
    mp.setattr(engine, "SOURCES", {r.measure_id: r for r in rows})
    return d


@pytest.fixture(params=["legacy", "roles"])
def vw(request, world, monkeypatch, tmp_path):
    """The two-program EV world, with variance in its rows, and the variant to serve it under."""
    if world.contract.contract_id != "ev_fixture":
        pytest.skip("the EV fixture's contract is what these tests extend")
    world.variant = request.param
    world.base = _with_variance(world.frame)
    world.mp, world.tmp = monkeypatch, tmp_path
    return world


def serve(w, *, versions=True, only=None, **kw):
    frame = versioned_frame(w.base, only) if versions else w.base
    return put(w, w.mp, w.tmp, w.variant, frame, versions=versions, **kw)


def plain(w, which):
    """The answer-shaped frame of ONE version, served as an unversioned dataset: what a built-in over
    that version must say."""
    return put(w, w.mp, w.tmp, w.variant, versioned_frame(w.base, which).drop("version"), versions=False)


def said(status_body):
    status, body = status_body
    assert status == 200, body
    return {k: v for k, v in scrub(body).items() if k not in VERSION_KEYS}


def ask_fn(w, fn, **extra):
    return ask(w, fn, **{**EXTRA[fn], **extra})


# -- 1. a spoken version reads that version's rows and no other --------------------------------------------

@pytest.mark.parametrize("fn", BOTH)
def test_1_a_spoken_version_answers_what_its_own_rows_alone_answer(vw, fn):
    serve(vw)
    spoken = {v: ask_fn(vw, fn, version=v) for v in VERSIONS}
    for v in VERSIONS:
        assert spoken[v][0] == 200, spoken[v]
        env = spoken[v][1]
        assert env["version"] == v and env["version_source"] == "spoken"
        assert f"version {v}" in env["data_provenance"]
    plain(vw, "EAC")
    only_eac = said(ask_fn(vw, fn))
    plain(vw, "PMB")
    only_pmb = said(ask_fn(vw, fn))
    assert said(spoken["EAC"]) == only_eac
    assert said(spoken["PMB"]) == only_pmb
    assert only_eac != only_pmb, "control: the two versions answer differently"


@pytest.mark.parametrize("fn", BOTH)
def test_1_the_answers_address_is_the_versions(vw, fn):
    serve(vw)
    ids = {v: ask_fn(vw, fn, version=v)[1]["artifact_id"] for v in VERSIONS}
    assert ids["PMB"] != ids["EAC"]


def identical_versions(w):
    """Serve two versions whose rows are the SAME rows: EAC is PMB with only its `version` column changed."""
    pmb = w.base.with_columns(pl.lit("PMB").alias("version"))
    eac = w.base.with_columns(pl.lit("EAC").alias("version"))
    return put(w, w.mp, w.tmp, w.variant, pl.concat([pmb, eac]))


@pytest.mark.parametrize("fn", BOTH)
def test_1_two_versions_with_identical_rows_are_two_answers_at_two_addresses(vw, fn):
    identical_versions(vw)
    got = {v: ask_fn(vw, fn, version=v) for v in VERSIONS}
    for v in VERSIONS:
        assert got[v][0] == 200 and got[v][1]["version"] == v, got[v]
    assert got["PMB"][1]["rows"], "control: the answer is not empty"
    assert got["PMB"][1]["rows"] == got["EAC"][1]["rows"], "control: the rows are the same rows"
    assert got["PMB"][1]["artifact_id"] != got["EAC"][1]["artifact_id"]


@pytest.mark.parametrize("fn", BOTH)
def test_1_a_defaulted_version_is_addressed_as_the_same_version_spoken(vw, fn):
    identical_versions(vw)
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "PMB", FN_E: "PMB"})
    status, defaulted = ask_fn(vw, fn)
    assert status == 200 and defaulted["version_source"] == "default", defaulted
    spoken = {v: ask_fn(vw, fn, version=v)[1] for v in VERSIONS}
    assert defaulted["artifact_id"] == spoken["PMB"]["artifact_id"]
    assert defaulted["artifact_id"] != spoken["EAC"]["artifact_id"]


# -- 2. no version, no default: asked, and nothing read -----------------------------------------------------

@pytest.mark.parametrize("fn", BOTH)
def test_2_no_version_and_no_default_asks_which_and_reads_nothing(vw, fn):
    serve(vw)
    vw.gate.asked.clear()
    status, body = ask_fn(vw, fn)
    assert status == 422, body
    detail = body["detail"]
    assert detail["needs_slots"] == ["version"]
    (slot,) = detail["slots"]
    assert slot["name"] == "version" and slot["values"] == VERSIONS and slot["required"] is True
    assert "version" in detail["question"].lower()
    assert vw.gate.asked == [], "nothing was read for a missing version"


def test_2_the_ask_has_the_shape_of_a_missing_method(vw):
    serve(vw)
    _, version_ask = ask(vw, FN_E, method="CPI")
    status, method_ask = ask(vw, FN_E, version="PMB")
    assert status == 422
    assert set(method_ask["detail"]) == set(version_ask["detail"]) == {"needs_slots", "question", "slots"}
    assert set(method_ask["detail"]["slots"][0]) >= {"name", "values", "required", "kind"}


# -- 3. a default fills an unspoken version, and a spoken one outranks it ----------------------------------

@pytest.mark.parametrize("fn", BOTH)
def test_3_a_rows_default_version_answers_when_none_is_spoken(vw, fn):
    serve(vw)
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "PMB", FN_E: "PMB"})
    status, env = ask_fn(vw, fn)
    assert status == 200, env
    assert env["version"] == "PMB" and env["version_source"] == "default"
    assert "version PMB" in env["data_provenance"]
    plain(vw, "PMB")
    assert said((status, env)) == said(ask_fn(vw, fn))


@pytest.mark.parametrize("fn", BOTH)
def test_3_a_spoken_version_outranks_the_default(vw, fn):
    serve(vw)
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "PMB", FN_E: "PMB"})
    status, env = ask_fn(vw, fn, version="EAC")
    assert status == 200, env
    assert env["version"] == "EAC" and env["version_source"] == "spoken"
    plain(vw, "EAC")
    assert said((status, env)) == said(ask_fn(vw, fn))


def test_3_a_row_without_a_default_still_asks_while_another_has_one(vw):
    serve(vw)
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "PMB"})
    assert ask_fn(vw, FN_V)[0] == 200
    status, body = ask_fn(vw, FN_E)
    assert status == 422 and body["detail"]["needs_slots"] == ["version"]


# -- 4. an unknown version, and a version over a dataset that declares none ---------------------------------

@pytest.mark.parametrize("fn", BOTH)
def test_4_an_unknown_version_is_refused_and_nothing_is_read(vw, fn):
    serve(vw)
    vw.gate.asked.clear()
    status, body = ask_fn(vw, fn, version="EAC-GOV")
    assert status == 422, body
    assert "version is not one of the declared versions" in str(body["detail"])
    assert "PMB" in str(body["detail"]) and "EAC" in str(body["detail"])
    assert vw.gate.asked == []


@pytest.mark.parametrize("fn", BOTH)
def test_4_a_version_over_a_dataset_that_declares_none_is_refused(vw, fn):
    serve(vw, versions=False)
    vw.gate.asked.clear()
    status, body = ask_fn(vw, fn, version="PMB")
    assert status == 422, body
    assert "declares no versions" in str(body["detail"])
    assert vw.gate.asked == []


@pytest.mark.parametrize("fn", BOTH)
def test_4_without_versions_the_envelope_is_what_it_was(vw, fn):
    serve(vw, versions=False)
    status, env = ask_fn(vw, fn)
    assert status == 200, env
    assert not set(VERSION_KEYS) & set(env)
    assert "Read:" not in env["data_provenance"] and env["data_provenance"].endswith(f"Source: {ROW_URN}")
    assert "version" not in env["artifact_id"]
    registered = [c for c in engine._registration_calls() if c["fn"] == fn]
    assert registered and all("version" not in [s["name"] for s in c["slots"]] for c in registered)


# -- 5. the row's key, at load and at boot ---------------------------------------------------------------

def _seed_row_text(fn, tail):
    return (SEED_ROWS / f"{fn}.yaml").read_text(encoding="utf-8").rstrip() + "\n" + tail + "\n"


def _load(tmp_path, name, text):
    d = tmp_path / "overlay_load"
    d.mkdir(exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")
    return measure_verbs.load_measure_sources(
        overlay_dirs=[d], builtins=(measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in engine.VERBS]))


@pytest.mark.parametrize("value", ["1.0", "2", "true", "2026-01-01", '""', "[PMB]"])
def test_5_a_default_version_that_is_not_a_string_is_refused_at_load(tmp_path, value):
    with pytest.raises(measure_verbs.MeasureVerbError) as e:
        _load(tmp_path, f"{FN_V}.yaml", _seed_row_text(FN_V, f"default_version: {value}"))
    assert "default_version" in str(e.value)


def test_5_a_quoted_default_version_loads_stripped(tmp_path):
    rows = _load(tmp_path, f"{FN_V}.yaml", _seed_row_text(FN_V, 'default_version: " PMB "'))
    assert {r.measure_id: r.default_version for r in rows}[FN_V] == "PMB"
    assert {r.measure_id: r.default_version for r in rows}[FN_E] == ""


def test_5_a_default_version_on_a_seed_row_is_refused():
    text = (SEED_ROWS / "fin_funding_status.yaml").read_text(encoding="utf-8")
    assert "source: seed" in text, "control: the funding row is a seed row"
    import tempfile
    with tempfile.TemporaryDirectory() as t, pytest.raises(measure_verbs.MeasureVerbError) as e:
        _load(Path(t), "fin_funding_status.yaml", text.rstrip() + "\ndefault_version: PMB\n")
    assert "default_version" in str(e.value) and "seed" in str(e.value)


def test_5_a_default_version_on_a_declared_row_is_refused(tmp_path):
    text = (SAMPLE_ROWS / "fin_tcpi.yaml").read_text(encoding="utf-8")
    with pytest.raises(measure_verbs.MeasureVerbError) as e:
        _load(tmp_path, "fin_tcpi.yaml", text.rstrip() + "\ndefault_version: PMB\n")
    assert "default_version" in str(e.value)
    # and the declared row loads without it: the refusal is the key's, not the file's
    d = tmp_path / "ok"
    d.mkdir()
    (d / "fin_tcpi.yaml").write_text(text, encoding="utf-8")
    assert measure_verbs.load_measure_verbs(overlay_dirs=[d])


def test_5_boot_refuses_a_default_outside_the_declared_versions(vw):
    serve(vw)
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "EAC-GOV"})
    with pytest.raises(RuntimeError) as e:
        engine._check_default_versions()
    text = str(e.value)
    assert FN_V in text and f"{FN_V}.yaml" in text and "EAC-GOV" in text and "PMB" in text and "EAC" in text
    with pytest.raises(RuntimeError):  # the engine's own boot is where it is refused
        with TestClient(engine.app):
            pass


def test_5_boot_refuses_a_default_on_a_deployment_that_declares_no_versions(vw):
    serve(vw, versions=False)
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "PMB"})
    with pytest.raises(RuntimeError) as e:
        engine._check_default_versions()
    assert FN_V in str(e.value) and "PMB" in str(e.value) and "no versions" in str(e.value)
    with pytest.raises(RuntimeError):
        with TestClient(engine.app):
            pass


def test_5_boot_accepts_a_declared_default_and_no_default(vw):
    serve(vw)
    engine._check_default_versions()
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "EAC"})
    engine._check_default_versions()
    with TestClient(engine.app):
        pass
    vw.mp.delenv("FIN_DATASET_URN")
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "NOT-A-VERSION"})
    engine._check_default_versions()  # no dataset: the rows are inert, nothing to check against


def test_5_a_bad_default_never_refuses_a_request(vw):
    """It is refused at boot only: a request over a served engine never reads the check."""
    serve(vw)
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "PMB"})
    assert ask_fn(vw, FN_V)[0] == 200


# -- 6. registration -------------------------------------------------------------------------------------

def _version_slots(calls, fns=BOTH):
    return {(c["fn"], c["verb"], c.get("input_uri")): [s for s in c["slots"] if s["name"] == "version"]
            for c in calls if c["fn"] in fns}


def test_6_with_versions_and_no_default_the_slot_is_mandatory_and_lists_the_versions(vw):
    serve(vw)
    calls = engine._registration_calls()
    found = _version_slots(calls)
    assert found and any("Program" in str(k) or k[2] is not None for k in found), "control: more than one registration"
    for key, slots in found.items():
        (slot,) = slots
        assert slot["required"] is True and slot["kind"] == "spoken-mandatory", key
        assert slot["values"] == VERSIONS and "default" not in slot, key
    (enum,) = [s for s in slots_for(FN_E) if s["name"] == "method"]
    own = ("name", "values", "description", "label", "value_labels")
    for slots in found.values():  # the shape of the method enum, its values and its words the contract's
        assert {k: v for k, v in slots[0].items() if k not in own} == {
            k: v for k, v in enum.items() if k not in own}
        assert slots[0]["label"] == "Version" != enum["label"]
        assert list(slots[0]["value_labels"]) == VERSIONS


def test_6_with_a_default_the_slot_is_optional_and_carries_it(vw):
    serve(vw)
    overlay_with_defaults(vw.mp, vw.tmp, {FN_V: "PMB"})
    found = _version_slots(engine._registration_calls())
    for (fn, _verb, _uri), slots in found.items():
        (slot,) = slots
        if fn == FN_V:
            assert slot["required"] is False and slot["kind"] == "spoken-optional", fn
            assert slot["default"] == "PMB" and slot["values"] == VERSIONS
        else:
            assert slot["required"] is True and "default" not in slot, fn


def test_6_only_what_reads_the_asset_takes_a_version(vw):
    serve(vw)
    calls = engine._registration_calls()
    for c in calls:
        has = "version" in [s["name"] for s in c["slots"]]
        expected = c["fn"] in BUILT_READERS
        assert has == expected, c["fn"]
    assert not set(lookups.LOOKUP_FNS) & BUILT_READERS and drill.DRILL_FN not in BUILT_READERS


BUILT_READERS = {"fin_variance_analysis", "fin_eac_comparison", "fin_eac_calculation", "fin_performance_indices",
                 "fin_burn_rate", "fin_variance_drivers"}


def test_6_without_versions_or_without_a_dataset_the_slots_are_what_they_were(vw):
    serve(vw, versions=False)
    plain_calls = engine._registration_calls()
    vw.mp.delenv("FIN_DATASET_URN")
    no_dataset = engine._registration_calls()
    for calls in (plain_calls, no_dataset):
        for c in calls:
            assert "version" not in [s["name"] for s in c["slots"]], c["fn"]
            assert [s["name"] for s in c["slots"]] == [s["name"] for s in slots_for(c["fn"])], c["fn"]


# -- 7. the drill ----------------------------------------------------------------------------------------

def _rows_of(frame, contract, entity, program=ONE, level="work_package"):
    m = asset_inputs.column_map(contract)
    col = asset_inputs.level_column(contract, level)
    return frame.filter((pl.col(m.program) == program) & (pl.col(col) == entity))


def test_7_a_ranked_rows_drill_opens_only_its_versions_rows_and_counts_as_the_edge_does(vw):
    contract = serve(vw)
    m = asset_inputs.column_map(contract)
    counts = {}
    for version in VERSIONS:
        status, env = ask(vw, "fin_variance_drivers", level="work_package", version=version)
        assert status == 200, env
        row = env["rows"][0]
        doc = drill.decode(row["drill"])
        assert doc["params"]["version"] == version
        status, page = call(vw, drill.DRILL_FN, {"drill": row["drill"], "offset": 0, "limit": 500})
        assert status == 200, page
        mine = _rows_of(vw.frame, contract, str(row["entity_id"]))
        mine = mine.filter(pl.col(contract.version_column) == version)
        other = [v for v in VERSIONS if v != version][0]
        assert page["total_count"] == row["row_count"] == mine.height > 0
        assert len(page["rows"]) == mine.height
        got = sum(float(r[m.actual]) for r in page["rows"])
        assert got == pytest.approx(float(mine[m.actual].sum()))
        rival = _rows_of(vw.frame, contract, str(row["entity_id"])).filter(pl.col(contract.version_column) == other)
        assert got != pytest.approx(float(rival[m.actual].sum())), "control: the other version's amounts differ"
        counts[version] = page["total_count"]
    assert counts["PMB"] == counts["EAC"]


def _forged(value, **changes):
    doc = drill.decode(value)
    params = {k: v for k, v in doc["params"].items() if changes.get(k, v) is not None}
    params.update({k: v for k, v in changes.items() if v is not None})
    return drill.encode(as_of=doc["as_of"], measure=doc["measure"], module_sha256=doc["module_sha256"],
                        params=params, path=doc["path"], members=doc["members"])


def _status(vw, value):
    return call(vw, drill.DRILL_FN, {"drill": value, "offset": 0, "limit": 5})[0]


def test_7_a_versioned_contract_refuses_a_value_that_names_no_version(vw):
    serve(vw)
    value = ask(vw, "fin_variance_drivers", level="work_package", version="PMB")[1]["rows"][0]["drill"]
    assert _status(vw, value) == 200, "control"
    vw.gate.asked.clear()
    assert _status(vw, _forged(value, version=None)) == 400  # the mapping agrees: malformed
    assert _status(vw, _forged(value, version=None, mapping="0" * 16)) == 409  # the mapping differs: stale
    assert _status(vw, _forged(value, version="EAC-GOV")) == 400  # a version the contract does not declare


def test_7_an_unversioned_contract_refuses_a_value_that_names_a_version(vw):
    serve(vw)
    value = ask(vw, "fin_variance_drivers", level="work_package", version="PMB")[1]["rows"][0]["drill"]
    contract = plain(vw, "PMB")
    assert drill.decode(value)["params"]["mapping"] == asset_inputs.mapping_fingerprint(contract)
    assert _status(vw, value) == 400
    assert _status(vw, _forged(value, mapping="0" * 16)) == 409


def test_7_an_unversioned_values_drill_is_what_it_was(vw):
    plain(vw, "PMB")
    value = ask(vw, "fin_variance_drivers", level="work_package")[1]["rows"][0]["drill"]
    assert "version" not in drill.decode(value)["params"]
    assert _status(vw, value) == 200


# -- 8. the lookups take no version and list every version's members once --------------------------------

def test_8_the_hierarchy_lookup_lists_each_member_once_over_the_versioned_asset(vw):
    serve(vw)
    status, body = ask(vw, "fin_hierarchy_children", element=top_element(vw))
    assert status == 200, body
    children = body["children"]
    ids = [c["element"] if "element" in c else str(c) for c in children]
    assert children and len(ids) == len(set(ids)), "each member once, no duplicate-row refusal"
    plain(vw, "PMB")
    status, one = ask(vw, "fin_hierarchy_children", element=top_element(vw))
    assert status == 200 and scrub(body) == scrub(one)


def test_8_the_dimension_search_lists_each_member_once_over_the_versioned_asset(vw):
    contract = serve(vw)
    dims = asset_inputs.dimension_columns(contract)
    assert dims, "control: the contract has dimensions to search"
    listed = {cls: vw.enumerate(cls, ALICE) for _col, cls in dims}
    resolved = {cls: vw.resolve(vw.values(col, ONE)[0], cls, ALICE) for col, cls in dims}
    for cls, members in listed.items():
        ids = [m["instance_id"] for m in members]
        assert ids and len(ids) == len(set(ids)), cls
    for cls, candidates in resolved.items():
        ids = [c["instance_id"] for c in candidates]
        assert ids and len(ids) == len(set(ids)), cls
    plain(vw, "PMB")  # the same members, from one version's rows alone
    for col, cls in dims:
        assert sorted(m["instance_id"] for m in vw.enumerate(cls, ALICE)) == sorted(
            m["instance_id"] for m in listed[cls]), cls
        assert sorted(c["instance_id"] for c in vw.resolve(vw.values(col, ONE)[0], cls, ALICE)) == sorted(
            c["instance_id"] for c in resolved[cls]), cls


# -- 9. the contract: the version is a grain column, and only that -----------------------------------------

@pytest.mark.parametrize("variant", ["legacy", "roles"])
def test_9_a_contract_declaring_versions_is_honourable(variant):
    raw, _ = contract_raw(variant)
    from agent_fleet.utils import dataset_contracts
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        contract = write_contract(Path(t), raw)
    assert contract.versions == tuple(VERSIONS)
    assert asset_inputs.contract_problems(contract) == []


@pytest.mark.parametrize("variant", ["legacy", "roles"])
def test_9_a_grain_with_another_extra_column_is_still_refused(variant, tmp_path):
    raw, _ = contract_raw(variant, extra_grain="region")
    contract = write_contract(tmp_path, raw)
    problems = asset_inputs.contract_problems(contract)
    assert problems, "the version column is admitted; any other extra grain column is not"
    assert any("region" in p or "grain" in p or "key" in p for p in problems), problems


@pytest.mark.parametrize("variant", ["legacy", "roles"])
@pytest.mark.parametrize("collides", ["work_package", "period", "control_account"])
def test_9_the_version_column_is_its_own_dimension(variant, collides, tmp_path):
    raw, ren = contract_raw(variant, versions=False)
    column = ren.get(collides, collides)
    if column not in raw["grain"]:
        raw["grain"] = [*raw["grain"], column]
    raw["version_dimension"] = {"column": column, "values": list(VERSIONS),
        "label": "Version", "refers_to": {"class": "http://invincible-agent/fin#Version"}}
    contract = write_contract(tmp_path, raw)
    problems = asset_inputs.contract_problems(contract)
    assert any("the version column is its own dimension" in p for p in problems), problems
    assert any(column in p for p in problems)


@pytest.mark.parametrize("variant", ["legacy", "roles"])
def test_9_additivity_is_not_asked_over_the_version(variant, tmp_path):
    """No amount column is additive over the version: that is what makes a built-in read one."""
    raw, _ = contract_raw(variant)
    contract = write_contract(tmp_path, raw)
    assert asset_inputs.contract_problems(contract) == []


# -- 10. nothing is read for a version that is not served ---------------------------------------------------

def test_10_the_reader_double_records_one_read_per_answered_question(vw):
    serve(vw)
    vw.gate.asked.clear()
    ask_fn(vw, FN_V, version="PMB")
    assert len(vw.gate.asked) == 1
    ask_fn(vw, FN_V)
    ask_fn(vw, FN_V, version="NOPE")
    assert len(vw.gate.asked) == 1, "a missing and an unknown version each read nothing"


def test_10_a_read_over_a_versioned_contract_with_no_version_is_a_programming_error(vw):
    contract = serve(vw)
    with pytest.raises(ValueError):
        asset_inputs.read_rows(lambda urn: (_ for _ in ()).throw(AssertionError("read")), ROW_URN, ONE, None,
                               contract)


def test_10_a_declared_state_measure_over_a_versioned_contract_is_refused_not_failed(vw):
    """The declared state-kind measures (fin_tcpi, fin_vac_cpi) take no version: they are refused 422."""
    serve(vw)
    status, body = ask(vw, "fin_tcpi")
    assert status in (404, 422), body
    assert status != 500


# -- 6. the version is not a dimension a built-in groups by (#702) -------------------------------------------

def test_6_the_performance_indices_do_not_offer_the_version_to_group_or_filter_by(vw):
    """The built-in reads ONE version (`_builtin_version`), so the version column is its own param, never a
    dimension: grouped by it, there would be one group and a verdict that seemed to compare versions."""
    contract = serve(vw)
    version = contract.version_column
    for control in ({"group_by": [version]}, {"filter": [{"dimension": version, "in": ["PMB"]}]}):
        status, body = ask(vw, "fin_performance_indices", version="PMB", **control)
        assert (status, body["detail"]) == (422, {"refused": "dimension_not_offered",
                                                  "param": next(iter(control))}), control
    # control: the work package, a grain column of the same contract, is offered and groups. The amounts are
    # not additive over the version, and need not be: the read holds one, so nothing is summed over it.
    package = next(c for c in contract.key if c not in (contract.scope, contract.period_column, version))
    status, body = ask(vw, "fin_performance_indices", version="PMB", group_by=[package])
    assert status == 200, body
    assert body["controls"]["group_by"] == [package] and all("group" in r for r in body["rows"])


def test_6_a_frame_that_holds_two_versions_is_still_refused_as_summing_over_the_version(vw):
    """The version is held only when the read holds one: a frame of both versions would sum them."""
    contract = serve(vw)
    version = contract.version_column
    package = next(c for c in contract.key if c not in (contract.scope, contract.period_column, version))
    mine = vw.frame.filter(pl.col(contract.scope) == ONE)
    with pytest.raises(grouping.Refused) as info:
        asset_inputs.state_groups(mine, ONE, contract, group_by=[package], filters=[])
    assert info.value.detail["refused"] == "not_additive" and info.value.detail["over"] == version
    # control: one version's rows of the same frame group
    assert asset_inputs.state_groups(mine.filter(pl.col(version) == "PMB"), ONE, contract,
                                     group_by=[package], filters=[])
