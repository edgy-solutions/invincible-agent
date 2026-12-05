"""Every parameter and every declared value carries the words a person sees (step 1, note 1.7).

A label is DECLARED, never made from a name: a row's own `label`, else the engine's `PARAM_LABELS`,
else the `rdfs:label` of the slot's referent class (`class_labels.json`, generated from the
ontology), else the registration is refused. A value's label is declared with the value: the code
enum's `VALUE_LABELS`, a version's `{value, label}` in the contract, a calendar period (its own
label). A copied slot never inherits `method`'s words.

Run: .venv/Scripts/python.exe -m pytest tests/finance/test_every_setting_carries_its_words.py -q
"""
from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import measure_verbs, slots  # noqa: E402
from agent_fleet.utils import dataset_contracts  # noqa: E402
from tests.finance.test_a_dataset_contract_loads import RAW as EV_RAW  # noqa: E402
from tests.finance.test_a_flow_total_reads_one_period_or_through_it import (  # noqa: E402
    FN_B as FLOW_FN, b_row as flow_row, contracts_raw as flow_contracts, declare,
)
from tests.finance.test_a_measure_is_an_overlay_row import _load, _refused, _write  # noqa: E402
from tests.finance.test_the_version_is_a_declared_dimension import (  # noqa: E402
    B_COMPARE, FN_B as COMPARE_FN, _b_raw, load as load_rows,
)

CLASS_LABELS_JSON = REPO / "agent_fleet" / "finance_agent" / "class_labels.json"
GENERATOR = REPO / "scripts" / "generate_fin_class_labels.py"
FIN = "http://invincible-agent/fin#"


def _derived_forms(name: str) -> set[str]:
    return {name, name.replace("_", " "), name.replace("_", " ").title(),
            name.replace("_", " ").capitalize(), name.title()}


# -- 1. no label, no class: refused at load ---------------------------------------------------------

def test_1_a_param_with_no_label_and_no_class_is_refused_at_load(monkeypatch):
    monkeypatch.delitem(slots.PARAM_LABELS, "top_n")
    with pytest.raises(ValueError) as ei:
        engine._registration_calls()
    msg = str(ei.value)
    assert "fin_variance_drivers" in msg and "top_n" in msg, msg
    assert "label" in msg and "PARAM_LABELS" in msg, "the refusal names the fix"


def test_1_control_every_slot_of_every_call_has_its_own_declared_words():
    calls = engine._registration_calls()
    assert calls
    for call in calls:
        for s in call["slots"]:
            label = s.get("label")
            assert isinstance(label, str) and label.strip(), (call["fn"], s["name"])
            assert slots.PARAM_LABELS.get(s["name"]) == label or (
                s.get("referent") and slots.CLASS_LABELS[s["referent"]] == label), (call["fn"], s["name"])
            if "_" in s["name"]:
                assert label not in _derived_forms(s["name"]), f"{s['name']!r} label looks made from the name"
    assert "Program id" not in {s["label"] for c in calls for s in c["slots"]}


def test_1_a_class_with_no_rdfs_label_is_refused_too(monkeypatch):
    monkeypatch.delitem(slots.CLASS_LABELS, FIN + "Program")
    with pytest.raises(ValueError, match=r"program_id"):
        engine._registration_calls()


# -- 2. a class param takes the class's rdfs:label --------------------------------------------------

def _by_name(fn: str) -> dict:
    return {s["name"]: s for s in slots.slots_for(fn)}


def test_2_a_class_param_takes_the_classs_rdfs_label_from_the_generated_file():
    on_disk = json.loads(CLASS_LABELS_JSON.read_text(encoding="utf-8"))
    assert _by_name("fin_eac_calculation")["program_id"]["label"] == on_disk[FIN + "Program"] == "Program"
    assert _by_name("fin_performance_indices")["ca_id"]["label"] == on_disk[FIN + "ControlAccount"]
    assert slots.CLASS_LABELS == on_disk


def test_2_control_a_label_the_row_declares_wins(tmp_path):
    d = _write(tmp_path, lambda r: r["inputs"]["params"].update(
        program_id={"required": True, "label": "Contract"}), name="good.yaml")
    (row,) = _load([d], tmp=tmp_path)
    assert row.param_labels == (("program_id", "Contract"),)
    by = {s["name"]: s["label"] for s in engine._declared_slots(row)}
    assert by["program_id"] == "Contract"
    assert by["window"] == "Periods", "a param with no declared label keeps the engine's"
    (tmp_path / "plain").mkdir()
    d2 = _write(tmp_path / "plain", lambda r: None, name="plain.yaml")
    (plain,) = _load([d2], tmp=tmp_path)
    assert {s["name"]: s["label"] for s in engine._declared_slots(plain)}["program_id"] == "Program"


def test_2_a_declared_label_beats_the_engines_own(tmp_path):
    """`window` HAS an engine label (`PARAM_LABELS`); a row's declared label must still win. Removing
    the declared-first rule for names in `PARAM_LABELS` turns this red; program_id above can't,
    because it has no `PARAM_LABELS` entry."""
    assert slots.PARAM_LABELS["window"] == "Periods", "the fixture this test rests on"
    d = _write(tmp_path, lambda r: r["inputs"]["params"].update(
        window={"required": False, "label": "Months"}), name="good.yaml")
    (row,) = _load([d], tmp=tmp_path)
    by = {s["name"]: s["label"] for s in engine._declared_slots(row)}
    assert by["window"] == "Months", "the row's declared label outranks PARAM_LABELS"
    assert by["program_id"] == "Program", "control: an undeclared param in the same row keeps its own"

@pytest.mark.parametrize("bad", ["", "   ", 3, None, ["Contract"]])
def test_2_a_declared_label_must_be_a_non_empty_string(tmp_path, bad):
    _refused(tmp_path, lambda r: r["inputs"]["params"].update(program_id={"required": True, "label": bad}),
             "inputs.params.program_id.label")


def test_2_a_param_declares_label_and_required_and_nothing_more(tmp_path):
    _refused(tmp_path, lambda r: r["inputs"]["params"].update(program_id={"required": True, "title": "x"}),
             "'title'", "`required`", "`label`")


# -- 3. a code enum value with no label is refused --------------------------------------------------

def test_3_a_code_enum_value_with_no_label_is_refused(monkeypatch):
    monkeypatch.setitem(slots.VALUE_LABELS, "method",
                        {k: v for k, v in slots.VALUE_LABELS["method"].items() if k != "CPI_SPI"})
    with pytest.raises(ValueError) as ei:
        engine._registration_calls()
    assert "method" in str(ei.value) and "CPI_SPI" in str(ei.value)


def test_3_control_methods_value_labels_cover_all_three_in_order():
    method = _by_name("fin_eac_calculation")["method"]
    assert method["values"] == ["CPI", "CPI_SPI", "REMAINING_AT_BUDGET"]
    assert list(method["value_labels"]) == method["values"]
    assert all(isinstance(v, str) and v.strip() for v in method["value_labels"].values())
    for fn, name in (("fin_variance_drivers", "level"), ("fin_variance_drivers", "variance_kind")):
        s = _by_name(fn)[name]
        assert list(s["value_labels"]) == s["values"]


# -- 4. a label_column not determined by its dimension is refused -----------------------------------

def _old_ev() -> dict:
    """EV_RAW in the OLD form: these tests pin the old reader (accepted for one release)."""
    raw = copy.deepcopy(EV_RAW)
    raw["scope"] = raw["scope"]["column"]
    raw["period"] = {k: v for k, v in raw["period"].items() if k not in ("label", "refers_to")}
    raw.pop("dimensions", None)
    return raw


def _with_dimension(*, determined: bool) -> dict:
    raw = _old_ev()
    raw["dimensions"] = {"control_account": {"class": "fin:ControlAccount", "label_column": "program_name"}}
    if determined:
        raw["dependencies"].append({"by": "control_account", "determines": ["program_name"]})
    return raw


def test_4_a_label_column_no_dependency_determines_is_refused():
    with pytest.raises(ValueError) as ei:
        dataset_contracts._parse(_with_dimension(determined=False))
    msg = str(ei.value)
    assert "control_account" in msg and "program_name" in msg
    assert "no dependency says control_account determines" in msg and "two labels" in msg


def test_4_control_the_same_contract_with_the_dependency_loads_with_its_label_column():
    c = dataset_contracts._parse(_with_dimension(determined=True))
    assert c.dimension_labels == (("control_account", "program_name"),)
    assert c.dimensions == (("control_account", "fin:ControlAccount"),), "(column, class) pairs, unchanged"


def test_4_a_label_column_must_be_declared_and_not_personal():
    raw = _with_dimension(determined=True)
    raw["dimensions"]["control_account"]["label_column"] = "nope"
    with pytest.raises(ValueError, match="not a declared column"):
        dataset_contracts._parse(raw)
    # No dependency may name program_name, or the earlier personal-dependency rule refuses first and
    # the guard under test never runs.
    raw = _with_dimension(determined=False)
    raw["dependencies"] = [{**d, "determines": [c for c in d["determines"] if c != "program_name"]}
                           for d in raw["dependencies"] if d["by"] != "program_name"]
    raw["dependencies"] = [d for d in raw["dependencies"] if d["determines"]]
    (col,) = [c for c in raw["columns"] if c["name"] == "program_name"]
    col["personal_data"] = True
    col["required"] = False
    with pytest.raises(ValueError, match="personal data; a label is shown to everyone"):
        dataset_contracts._parse(raw)


def test_4_a_plain_class_string_is_unchanged():
    raw = _old_ev()
    raw["dimensions"] = {"control_account": "fin:ControlAccount"}
    c = dataset_contracts._parse(raw)
    assert c.dimensions == (("control_account", "fin:ControlAccount"),) and c.dimension_labels == ()


# -- 5. version labels come from the contract -------------------------------------------------------

def _versioned(values) -> dict:
    raw = _b_raw()
    raw["version_dimension"]["values"] = values
    return raw


def test_5_a_version_carries_its_label_from_the_contract():
    c = dataset_contracts._parse(_versioned(["PMB", {"value": "EAC-GOV", "label": "Government estimate"}]))
    assert c.versions == ("PMB", "EAC-GOV")
    assert c.version_labels == ("PMB", "Government estimate")
    slot = engine._version_slot("fin_eac_calculation", c)
    assert slot["label"] == "Version"
    assert slot["values"] == ["PMB", "EAC-GOV"]
    assert slot["value_labels"] == {"PMB": "PMB", "EAC-GOV": "Government estimate"}


@pytest.mark.parametrize("item, fragment", [
    ({"value": "X"}, "exactly `value` and `label`"),
    ({"value": "X", "label": ""}, "label"),
    ({"value": "X", "label": "  "}, "label"),
    ({"value": "X", "label": "x", "colour": "red"}, "exactly `value` and `label`"),
    ({"value": 5, "label": "x"}, "number"),
    ({"value": True, "label": "x"}, "boolean"),
])
def test_5_a_malformed_version_mapping_is_refused(item, fragment):
    with pytest.raises(ValueError, match=fragment):
        dataset_contracts._parse(_versioned(["PMB", item]))


def test_5_a_repeated_value_is_refused_but_a_repeated_label_is_not():
    with pytest.raises(ValueError, match="repeats a value"):
        dataset_contracts._parse(_versioned(["PMB", {"value": "PMB", "label": "Again"}]))
    c = dataset_contracts._parse(_versioned([{"value": "PMB", "label": "Same"}, {"value": "CTR", "label": "Same"}]))
    assert c.version_labels == ("Same", "Same")


def test_5_control_a_bare_string_list_loads_as_before():
    values = _b_raw()["version_dimension"]["values"]
    assert all(isinstance(v, str) for v in values)
    c = dataset_contracts._parse(_b_raw())
    assert c.versions == tuple(values) and c.version_labels == tuple(values)
    assert engine._version_slot("fin_eac_calculation", c)["value_labels"] == {v: v for v in values}


# -- 6. the class-label file matches the ontology ---------------------------------------------------

def _generator():
    spec = importlib.util.spec_from_file_location("generate_fin_class_labels", GENERATOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_6_the_committed_class_labels_match_the_ontology():
    r = subprocess.run([sys.executable, str(GENERATOR), "--check"], capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 0, r.stderr
    assert _generator().check(CLASS_LABELS_JSON) is True


def test_6_control_a_changed_label_is_reported_as_a_difference(tmp_path):
    data = json.loads(CLASS_LABELS_JSON.read_text(encoding="utf-8"))
    data[FIN + "Program"] = "Contract"
    drifted = tmp_path / "class_labels.json"
    drifted.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    gen = _generator()
    assert gen.check(drifted) is False
    assert gen.check(tmp_path / "absent.json") is False
    before = drifted.read_bytes()
    gen.check(drifted)
    assert drifted.read_bytes() == before, "a check writes nothing"


# -- 7. a copied slot does not carry method's words -------------------------------------------------

METHOD_WORDS = "EAC method"
OWN = {"version": "Version", "version_a": "Version", "version_b": "Compared with",
       "period": "Period", "basis": "Basis"}


def _copied(rows) -> dict:
    out = {}
    for row in rows:
        for s in engine._declared_slots(row):
            out[(row.measure_id, s["name"])] = s
    return out


def test_7_a_copied_slot_has_its_own_label_and_value_labels(monkeypatch, tmp_path):
    (tmp_path / "flow").mkdir()
    (tmp_path / "cmp").mkdir()
    flow_rows = declare(monkeypatch, tmp_path / "flow", {FLOW_FN: flow_row()}, flow_contracts())
    compare_rows = load_rows(tmp_path / "cmp", monkeypatch, {COMPARE_FN: B_COMPARE},
                             contracts={"program_b_versions": _b_raw()})
    found = _copied([*flow_rows.values(), *compare_rows.values()])
    names = {n for _, n in found}
    assert {"version_a", "version_b", "period", "basis"} <= names, names
    for (fn, name), s in found.items():
        if name in OWN:
            assert s["label"] == OWN[name] != METHOD_WORDS, (fn, name, s["label"])
            assert s["values"], (fn, name)
            assert list(s["value_labels"]) == s["values"], (fn, name)
            assert s["value_labels"] != slots.VALUE_LABELS["method"], (fn, name)
    basis = next(s for (_, n), s in found.items() if n == "basis")
    assert basis["value_labels"] == slots.VALUE_LABELS["basis"]
    period = next(s for (_, n), s in found.items() if n == "period")
    assert period["value_labels"] == {v: v for v in period["values"]}


def test_7_control_methods_own_slot_still_says_eac_method():
    method = _by_name("fin_eac_calculation")["method"]
    assert method["label"] == METHOD_WORDS
    assert method["value_labels"] == slots.VALUE_LABELS["method"]


# -- 8. a declared value label survives the JSON trip to the settings record ------------------------
# The registry stores a verb's slots as JSON TEXT (a Neo4j property cannot hold a list of maps), and
# the gateway decodes that text before `settings_record` reads it. A JSON object's keys are text, so
# this is the join to seal: the finance slot's `value_labels` -> the declaration JSON ->
# `decode_declarations` -> the record's `value_label`. (Lane 1's own unit test covers a number value.)

from iagent_pure.slot_acceptance import decode_declarations, settings_record  # noqa: E402

GOV_WORDS = "Government estimate"


def _record(slot: dict, value: str) -> dict:
    text = json.dumps([slot])
    assert decode_declarations(text)[0]["value_labels"] == slot["value_labels"]
    return settings_record(text, {slot["name"]: value}, {slot["name"]: "picked"}, None, None)[slot["name"]]


def test_8_a_built_ins_version_label_survives_the_json_trip():
    c = dataset_contracts._parse(_versioned(["PMB", {"value": "EAC-GOV", "label": GOV_WORDS}]))
    rec = _record(engine._version_slot("fin_eac_calculation", c), "EAC-GOV")
    assert rec == {"value": "EAC-GOV", "source": "picked", "kind": "one",
                   "label": "Version", "value_label": GOV_WORDS}


def test_8_a_compare_rows_version_label_survives_the_json_trip(monkeypatch, tmp_path):
    raw = _b_raw()
    gov = raw["version_dimension"]["values"][-1]
    raw["version_dimension"]["values"][-1] = {"value": gov, "label": GOV_WORDS}
    rows = load_rows(tmp_path, monkeypatch, {COMPARE_FN: B_COMPARE}, contracts={"program_b_versions": raw})
    found = _copied(rows.values())
    rec = _record(found[(COMPARE_FN, "version_b")], gov)
    assert (rec["label"], rec["value_label"]) == ("Compared with", GOV_WORDS)


def test_8_control_a_bare_version_is_its_own_label_after_the_trip():
    c = dataset_contracts._parse(_versioned(["PMB", {"value": "EAC-GOV", "label": GOV_WORDS}]))
    rec = _record(engine._version_slot("fin_eac_calculation", c), "PMB")
    assert (rec["label"], rec["value_label"]) == ("Version", "PMB")
