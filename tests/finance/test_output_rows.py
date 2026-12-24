"""Output rows: what each output class declares, and the loader every lane shares.

`policy/outputs/<class>.yaml` is one row per output class (grain, dimensions, period, measures), in the
dataset contract's new-form terms. These seals hold (1) that the shipped rows load, (2) that each loader
rule refuses and names its entry, (3) that every finance verb's output has a row, (4) that every measure
key of a built-in row is a numeric field the verb emits, (5) that every class a row names is declared in
the ontologies, (6) that `check_builtin_rows` agrees with the measure rows' `unit` and `SERIES`, and (7) that a measure
row's `additive_over` is held and refused as specified. Every arm that refuses has a control that accepts.
"""
from __future__ import annotations

import dataclasses
import shutil
from decimal import Decimal
from pathlib import Path
from typing import get_args

import pytest
import yaml

from agent_fleet.finance_agent import measure_verbs, measures
from agent_fleet.finance_agent import output_rows_check as check
from agent_fleet.finance_agent.entities import EACMethod
from agent_fleet.finance_agent.seed import PROGRAM_ID, build_seed
from agent_fleet.utils import output_rows as orows
from tests.finance.test_a_dataset_series_row_draws_from_the_asset import (
    CUM, EAC, load as load_one, mutated)

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "policy" / "outputs"
FIN = measures.FIN
ONTOLOGIES = REPO / "setup" / "ontologies"


# ── a valid row, as text, and the edits that break it ─────────────────────────────────────────────────

VALID = """\
output: "http://invincible-agent/fin#Thing"
grain: [thing_id, period]
dimensions:
  thing_id: {label: "Thing", refers_to: {class: "http://invincible-agent/fin#Program"}}
period: {label: "Period", refers_to: {class: "http://invincible-agent/fin#FiscalPeriod"}, calendar: dataset}
measures:
  amount: {label: "Amount", unit: "USD", additive_over: [thing_id]}
  ratio: {label: "Ratio"}
"""


def _write(directory: Path, text: str, name: str = "Thing.yaml") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(text, encoding="utf-8")
    return directory


def _row(**change):
    raw = yaml.safe_load(VALID)
    raw.update(change)
    return yaml.safe_dump(raw, sort_keys=False)


def test_the_control_a_valid_row_loads(tmp_path):
    rows = orows.load_output_rows(_write(tmp_path, VALID))
    row = rows["http://invincible-agent/fin#Thing"]
    assert row.grain == ("thing_id", "period")
    assert row.period.calendar == "dataset"
    assert row.measures["amount"].additive_over == ("thing_id",)
    assert row.measures["amount"].unit == "USD" and row.measures["ratio"].unit is None
    assert row.measures["ratio"].additive_over == ()


# ── 1. every shipped row loads ───────────────────────────────────────────────────────────────────────

def test_every_shipped_row_loads_and_the_finance_ones_are_eleven():
    rows = orows.load_output_rows(SHIPPED)
    assert sum(1 for uri in rows if uri.startswith(FIN)) == 11, sorted(rows)
    assert {Path(f).stem for f in (p.name for p in SHIPPED.glob("*.yaml"))} == {u.split("#")[1] for u in rows}


def test_two_measures_with_one_label_are_refused_naming_the_file_the_label_and_both_keys(tmp_path):
    twin = VALID.replace('  ratio: {label: "Ratio"}', '  ratio: {label: "Amount"}')
    assert twin != VALID
    with pytest.raises(ValueError) as caught:
        orows.load_output_rows(_write(tmp_path / "twin", twin))
    message = str(caught.value)
    for word in ("Thing.yaml", "'Amount'", "'amount'", "'ratio'"):
        assert word in message, (word, message)
    # the control: the same row with distinct labels loads
    assert orows.load_output_rows(_write(tmp_path / "distinct", VALID))


def test_no_shipped_row_has_two_measures_with_one_label():
    rows = orows.load_output_rows(SHIPPED)
    assert rows
    for uri, row in rows.items():
        if not isinstance(row.measures, dict):
            continue  # `per_row` rows declare no measure labels
        labels = [m.label for m in row.measures.values()]
        assert len(labels) == len(set(labels)), (uri, sorted(row.measures))


def test_the_directory_finder_reads_the_environment_at_call_time(tmp_path, monkeypatch):
    monkeypatch.delenv("OUTPUT_ROWS_DIR", raising=False)
    assert orows.output_rows_dir() == SHIPPED
    monkeypatch.setenv("OUTPUT_ROWS_DIR", str(tmp_path))
    assert orows.output_rows_dir() == tmp_path
    monkeypatch.setenv("OUTPUT_ROWS_DIR", str(tmp_path / "absent"))
    with pytest.raises(ValueError, match="OUTPUT_ROWS_DIR"):
        orows.output_rows_dir()


# ── 2. each loader rule refuses, naming the file, the key and the entry ──────────────────────────────

def _sub(old: str, new: str) -> str:
    assert VALID.count(old) == 1, old
    return VALID.replace(old, new)


def _without(key: str) -> str:
    raw = yaml.safe_load(VALID)
    del raw[key]
    return yaml.safe_dump(raw, sort_keys=False)


D = "http://invincible-agent/fin#Program"
REFUSALS = [
    # rule 1: top-level keys and the URI
    ("unknown_key", VALID + "extra: 1\n", ["extra", "unknown top-level key"]),
    ("missing_key", _without("measures"), ["measures", "missing top-level key"]),
    ("output_not_uri", _sub('"http://invincible-agent/fin#Thing"', '"fin:Thing"'), ["output", "fin:Thing", "absolute"]),
    # a URI followed by more text is not a URI: the whole value must match, not a prefix of it
    ("output_trailing_text", _sub('"http://invincible-agent/fin#Thing"', '"http://invincible-agent/fin#Thing more"'),
     ["output", "fin#Thing more", "whitespace"]),
    # rule 2: refers_to
    ("refers_to_absent", _sub('thing_id: {label: "Thing", refers_to: {class: "%s"}}' % D, 'thing_id: {label: "Thing"}'),
     ["dimensions", "thing_id", "refers_to"]),
    ("refers_to_curie", _sub(f'refers_to: {{class: "{D}"}}', 'refers_to: {class: "fin:Program"}'),
     ["dimensions", "thing_id", "fin:Program"]),
    ("refers_to_unknown_word", _sub(f'refers_to: {{class: "{D}"}}', "refers_to: anything"),
     ["dimensions", "thing_id", "anything"]),
    ("period_refers_to_absent",
     _sub('period: {label: "Period", refers_to: {class: "http://invincible-agent/fin#FiscalPeriod"}, calendar: dataset}',
          'period: {label: "Period", calendar: dataset}'), ["period", "refers_to"]),
    # rule 3: a dimension holds label and refers_to and nothing else
    ("dimension_extra", _sub('{label: "Thing", refers_to', '{label: "Thing", unit: "USD", refers_to'),
     ["dimensions", "thing_id", "unit"]),
    ("dimension_empty_label", _sub('{label: "Thing"', '{label: " "'), ["dimensions", "thing_id", "label"]),
    # rule 4: the period
    ("period_extra", _sub("calendar: dataset}", "calendar: dataset, unit: x}"), ["period", "unit"]),
    ("calendar_empty", _sub("calendar: dataset}", 'calendar: ""}'), ["period", "calendar"]),
    ("calendar_uppercase", _sub("calendar: dataset}", "calendar: Fiscal}"), ["period", "calendar", "Fiscal"]),
    ("calendar_space", _sub("calendar: dataset}", 'calendar: "fiscal 26"}'), ["period", "calendar", "fiscal 26"]),
    ("period_missing_calendar", _sub(", calendar: dataset}", "}"), ["period", "calendar"]),
    # rule 5: the grain
    ("grain_undeclared", _sub("[thing_id, period]", "[thing_id, other, period]"), ["grain", "other"]),
    ("grain_period_when_none", None, ["grain", "period", "none"]),
    ("dataset_with_dimensions", _sub("grain: [thing_id, period]", "grain: dataset"), ["grain", "dataset", "thing_id"]),
    ("one_record_with_period", None, ["period", "grain: []"]),
    ("one_record_per_row", None, ["measures", "per_row", "grain: []"]),
    # rule 6: measures
    ("measure_extra", _sub('{label: "Ratio"}', '{label: "Ratio", note: x}'), ["measures", "ratio", "note"]),
    ("measure_empty_unit", _sub('unit: "USD"', 'unit: ""'), ["measures", "amount", "unit"]),
    ("measure_unit_not_string", _sub('unit: "USD"', "unit: [USD]"), ["measures", "amount", "unit"]),
    ("measure_empty_label", _sub('{label: "Ratio"}', '{label: ""}'), ["measures", "ratio", "label"]),
    ("additive_not_in_grain", _sub("additive_over: [thing_id]", "additive_over: [other]"),
     ["measures", "amount", "other", "grain"]),
    ("additive_on_dataset_grain", None, ["measures", "amount", "dataset"]),
    # additive_over is a list of names: a mapping, a number, or a list holding a non-name is refused, naming the file
    ("additive_a_mapping", _sub("additive_over: [thing_id]", "additive_over: {}"),
     ["measures", "amount", "additive_over {}", "not a list of names"]),
    ("additive_a_number", _sub("additive_over: [thing_id]", "additive_over: 5"),
     ["measures", "amount", "additive_over 5", "not a list of names"]),
    ("additive_a_non_name", _sub("additive_over: [thing_id]", "additive_over: [1]"),
     ["measures", "amount", "additive_over [1]", "not a list of names"]),
    ("measures_missing_key", _without("measures"), ["measures"]),
]


def _dataset_additive() -> str:
    return ('output: "http://invincible-agent/fin#Thing"\ngrain: dataset\ndimensions: {}\nperiod: none\n'
            'measures:\n  amount: {label: "Amount", unit: "USD", additive_over: [x]}\n')


def _one_record_per_row() -> str:
    return ('output: "http://invincible-agent/fin#Thing"\ngrain: []\ndimensions: {}\nperiod: none\n'
            'measures: per_row\n')


def _period_none_in_grain() -> str:
    return ('output: "http://invincible-agent/fin#Thing"\ngrain: [period]\ndimensions: {}\nperiod: none\n'
            'measures: {}\n')


def _one_record_dated() -> str:
    return _sub("grain: [thing_id, period]", "grain: []").replace(
        'thing_id: {label: "Thing", refers_to: {class: "%s"}}' % D, "").replace(
        "dimensions:\n", "dimensions: {}\n").replace(", additive_over: [thing_id]", "")


def _text(name: str, text):
    if text is not None:
        return text
    return {"additive_on_dataset_grain": _dataset_additive, "one_record_per_row": _one_record_per_row,
            "grain_period_when_none": _period_none_in_grain, "one_record_with_period": _one_record_dated}[name]()


@pytest.mark.parametrize("name,text,words", REFUSALS, ids=[r[0] for r in REFUSALS])
def test_each_loader_rule_refuses_and_names_the_entry(name, text, words, tmp_path):
    with pytest.raises(ValueError) as caught:
        orows.load_output_rows(_write(tmp_path, _text(name, text)))
    message = str(caught.value)
    assert "Thing.yaml" in message, message
    for word in words:
        assert word in message, (word, message)
    # the control: the same loader, the valid row
    assert orows.load_output_rows(_write(tmp_path / "ok", VALID))


def test_the_legal_edges_load(tmp_path):
    """The rules' accepting side: `value` as a refers_to, a literal calendar id, `grain: []` with no
    period and no per-row measures, `measures: {}` on any grain, `period: none`, `grain: dataset`."""
    cases = {
        "value": _sub(f'refers_to: {{class: "{D}"}}', "refers_to: value"),
        "literal_calendar": _sub("calendar: dataset}", "calendar: fiscal_26}"),
        "record": 'output: "http://invincible-agent/fin#Thing"\ngrain: []\ndimensions: {}\nperiod: none\nmeasures: {}\n',
        "dataset": 'output: "http://invincible-agent/fin#Thing"\ngrain: dataset\ndimensions: {}\nperiod: none\nmeasures: {}\n',
        "empty_measures": _sub('measures:\n  amount: {label: "Amount", unit: "USD", additive_over: [thing_id]}\n'
                               '  ratio: {label: "Ratio"}\n', "measures: {}\n"),
    }
    for name, text in cases.items():
        rows = orows.load_output_rows(_write(tmp_path / name, text))
        assert len(rows) == 1, name
    assert orows.load_output_rows(_write(tmp_path / "value", cases["value"]))[
        "http://invincible-agent/fin#Thing"].dimensions["thing_id"].refers_to == ("value", "")


def test_rule_7_two_files_for_one_output_are_refused_and_a_file_is_named_for_its_class(tmp_path):
    _write(tmp_path, VALID)
    _write(tmp_path, VALID, "Copy.yaml")
    with pytest.raises(ValueError, match=r"Thing\.yaml.*already declared by Copy\.yaml"):
        orows.load_output_rows(tmp_path)
    with pytest.raises(ValueError, match=r"Other\.yaml.*must be named.*Thing\.yaml"):
        orows.load_output_rows(_write(tmp_path / "misnamed", VALID, "Other.yaml"))
    assert orows.load_output_rows(_write(tmp_path / "ok", VALID, "Thing.yaml"))


# ── 3. every finance verb's output has a row ──────────────────────────────────────────────────────────

def _fin_outputs() -> set[str]:
    return set(measures.OUTPUT_URI.values()) | {FIN + measure_verbs.DECLARED_OUTPUT_CLASS}


def test_every_fin_verbs_output_has_a_row():
    rows = orows.load_output_rows(SHIPPED)
    assert _fin_outputs() - set(rows) == set()
    assert len(_fin_outputs()) == 11


@pytest.mark.parametrize("uri", sorted(_fin_outputs()))
def test_removing_a_row_file_fails_naming_its_class(uri, tmp_path):
    copy = tmp_path / "outputs"
    shutil.copytree(SHIPPED, copy)
    (copy / f"{uri.split('#')[1]}.yaml").unlink()
    missing = _fin_outputs() - set(orows.load_output_rows(copy))
    assert missing == {uri}, missing


# ── 3b. engine-fin refuses to start on rows that disagree with its built-ins ───────────────────────────
# Through the lifespan, so both the call and the raise are held: a direct call to the check would not
# notice the lifespan dropping it.

def _boot(directory: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from agent_fleet.finance_agent import main as engine
    monkeypatch.delenv("FIN_DATASET_URN", raising=False)
    monkeypatch.delenv("MESH_REGISTER_ON_STARTUP", raising=False)
    monkeypatch.setenv("OUTPUT_ROWS_DIR", str(directory))
    with TestClient(engine.app):
        pass


def _remove_burn_rate(copy: Path) -> None:
    (copy / "BurnRateSeries.yaml").unlink()


def _burn_in_euros(copy: Path) -> None:
    path = copy / "BurnRateSeries.yaml"
    text = path.read_text(encoding="utf-8")
    old = 'burn: {label: "Burn", unit: contract'
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, 'burn: {label: "Burn", unit: "EUR"'), encoding="utf-8")


@pytest.mark.parametrize("edit,words", [
    (_remove_burn_rate, ["fin_burn_rate", "BurnRateSeries", "has no output row"]),
    (_burn_in_euros, ["fin_burn_rate", "'burn'", "'EUR'"]),
], ids=["a_row_removed", "a_series_unit_changed"])
def test_engine_fin_refuses_to_start_on_rows_that_disagree_naming_the_verb(edit, words, tmp_path, monkeypatch):
    copy = tmp_path / "outputs"
    shutil.copytree(SHIPPED, copy)
    # the control: the same start, on an unchanged copy of the shipped rows, boots
    _boot(copy, monkeypatch)
    edit(copy)
    with pytest.raises(RuntimeError) as caught:
        _boot(copy, monkeypatch)
    message = str(caught.value)
    assert "the output rows disagree with the built-in verbs" in message, message
    for word in words:
        assert word in message, (word, message)


# ── 4. every measure key of a built-in row is a numeric field the verb emits ─────────────────────────

STATE = build_seed()
PROGRAM = PROGRAM_ID


def _numeric(value) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _keys(rows) -> set[str]:
    out: set[str] = set()
    for r in rows:
        out |= {k for k, v in r.items() if _numeric(v)}
        out |= _keys(r.get("contributors") or [])   # the decomposition nests its nodes
    return out


def _emitted() -> dict[str, set[str]]:
    def call(fn, **kw):
        rows = getattr(measures, fn)(STATE, program_id=PROGRAM, **kw)
        assert rows, f"{fn} {kw} emitted nothing; the seal would pass vacuously"
        return rows
    return {
        "fin_variance_analysis": (_keys(call("fin_variance_analysis")) | _keys(call("fin_variance_analysis", materiality=0.9))
                                  | _keys(call("fin_variance_analysis", variance_kind="schedule", materiality=0.9))),
        "fin_eac_calculation": set().union(*(_keys(call("fin_eac_calculation", method=m)) for m in get_args(EACMethod))),
        "fin_eac_comparison": _keys(call("fin_eac_comparison")),
        "fin_performance_indices": _keys(call("fin_performance_indices")),
        "fin_burn_rate": _keys(call("fin_burn_rate")),
        "fin_variance_drivers": (_keys(call("fin_variance_drivers")) | _keys(call("fin_variance_drivers", level="work_package"))),
        "fin_funding_status": _keys(call("fin_funding_status")),
    }


EMITTED = _emitted()


def unemitted(row, keys: set[str]) -> list[str]:
    """The measure keys of `row` that the verb does not emit as a number."""
    return sorted(set(row.measures) - keys) if isinstance(row.measures, dict) else []


@pytest.mark.parametrize("verb", sorted(EMITTED))
def test_every_measure_key_of_a_built_in_row_is_an_emitted_number(verb):
    row = orows.load_output_rows(SHIPPED)[measures.OUTPUT_URI[verb]]
    assert row.measures, verb
    assert unemitted(row, EMITTED[verb]) == [], verb


def test_a_fabricated_measure_key_is_reported():
    rows = orows.load_output_rows(SHIPPED)
    row = rows[measures.OUTPUT_URI["fin_burn_rate"]]
    fake = dataclasses.replace(row, measures={**row.measures, "invented": orows.Measure("Invented", "USD")})
    assert unemitted(fake, EMITTED["fin_burn_rate"]) == ["invented"]
    assert unemitted(row, EMITTED["fin_burn_rate"]) == []


# ── 5. every class URI in every row is declared in the ontologies ────────────────────────────────────

def _declared_classes() -> set[str]:
    rdflib = pytest.importorskip("rdflib")
    from rdflib.namespace import OWL, RDF

    g = rdflib.Graph()
    for ttl in sorted(ONTOLOGIES.glob("*.ttl")):
        g.parse(str(ttl), format="turtle")
    return {str(s) for s in g.subjects(RDF.type, OWL.Class)}


def _classes_of(row) -> set[str]:
    refs = [d.refers_to for d in row.dimensions.values()] + ([row.period.refers_to] if row.period else [])
    return {uri for kind, uri in refs if kind == "class"}


def test_every_class_a_row_names_is_declared():
    declared = _declared_classes()
    named = set().union(*(_classes_of(r) for r in orows.load_output_rows(SHIPPED).values()))
    assert named, "no row names a class; the seal would pass vacuously"
    assert named - declared == set()


def test_a_made_up_class_is_reported():
    declared = _declared_classes()
    row = orows.load_output_rows(SHIPPED)[FIN + "EstimateAtCompletion"]
    made_up = dataclasses.replace(row, dimensions={"program_id": orows.Dimension("Program", ("class", FIN + "NoSuchClass"))})
    assert _classes_of(made_up) - declared == {FIN + "NoSuchClass"}
    assert _classes_of(row) - declared == set()


# ── 6. check_builtin_rows ────────────────────────────────────────────────────────────────────────────

def _sources():
    """The built-ins' measure rows (`unit` is declared there): what the check reads beside the output rows."""
    return {r.measure_id: r for r in measure_verbs.load_measure_sources()}


def _alter(rows, verb, edit):
    uri = measures.OUTPUT_URI[verb]
    out = dict(rows)
    out[uri] = edit(rows[uri])
    return out


def _measure(row, key, **change):
    return dataclasses.replace(row, measures={**row.measures, key: dataclasses.replace(row.measures[key], **change)})


def test_check_builtin_rows_is_empty_on_the_shipped_rows():
    assert check.check_builtin_rows(orows.load_output_rows(SHIPPED), _sources()) == []


CHECKS = [
    ("a_no_row", lambda rows: {u: r for u, r in rows.items() if u != measures.OUTPUT_URI["fin_hierarchy_children"]},
     "fin_hierarchy_children: output " + FIN + "HierarchyChildren has no output row"),
    ("b_series_not_a_measure", lambda rows: _alter(rows, "fin_burn_rate", lambda r: dataclasses.replace(
        r, measures={k: v for k, v in r.measures.items() if k != "planned"})),
     "series 'planned' is not a measure"),
    ("b_series_unit_differs", lambda rows: _alter(rows, "fin_burn_rate", lambda r: _measure(r, "planned", unit=None)),
     "series 'planned' has unit 'contract' and the row of " + FIN + "BurnRateSeries says None"),
    ("c_primary_unit_differs", lambda rows: _alter(rows, "fin_eac_calculation", lambda r: _measure(r, "eac", unit=None)),
     "primary measure 'eac' has unit None"),
    ("c_primary_absent", lambda rows: _alter(rows, "fin_funding_status", lambda r: dataclasses.replace(
        r, measures={k: v for k, v in r.measures.items() if k != "authorized"})),
     "primary measure 'authorized' is not a measure"),
    ("d_series_has_a_unit", lambda rows: _alter(rows, "fin_performance_indices", lambda r: _measure(r, "cpi", unit="USD")),
     "series 'cpi' is dimensionless in SERIES"),
    ("e_foreign_unit", lambda rows: _alter(rows, "fin_burn_rate", lambda r: dataclasses.replace(
        r, measures={**r.measures, "extra": orows.Measure("Extra", "EUR")})),
     "measure 'extra' has unit 'EUR'"),
]


@pytest.mark.parametrize("name,edit,expected", CHECKS, ids=[c[0] for c in CHECKS])
def test_check_builtin_rows_reports_each_of_a_to_e(name, edit, expected):
    rows = orows.load_output_rows(SHIPPED)
    assert check.check_builtin_rows(rows, _sources()) == [], "the control: the shipped rows agree"
    problems = check.check_builtin_rows(edit(rows), _sources())
    assert any(expected in p for p in problems), (expected, problems)


def test_periods_is_a_legal_unit_on_a_row_of_a_money_verb():
    rows = orows.load_output_rows(SHIPPED)
    assert rows[measures.OUTPUT_URI["fin_burn_rate"]].measures["runway_periods"].unit == "periods"
    assert check.check_builtin_rows(rows, _sources()) == []


def test_every_primary_measure_is_a_declared_measure_of_its_verbs_row():
    rows = orows.load_output_rows(SHIPPED)
    for verb, key in check.PRIMARY_MEASURE.items():
        assert key in rows[measures.OUTPUT_URI[verb]].measures, (verb, key)
    # the comparison names the figure as the row does, not by the card's wire alias
    assert check.PRIMARY_MEASURE["fin_eac_comparison"] == "eac"


def test_the_primary_table_names_every_verb_whose_row_declares_a_unit_and_no_other():
    assert set(check.PRIMARY_MEASURE) == {fn for fn, r in _sources().items() if r.unit} == set(check.MONEY_VERBS)


# ── 7. a measure row's additive_over ─────────────────────────────────────────────────────────────────

def _eac(over=None, **series):
    def edit(raw):
        s = raw["render"]["series"][0]
        s.update(series)
        if over is not None:
            s["additive_over"] = over
    return mutated(EAC, edit)


def test_additive_over_period_loads_and_is_held(tmp_path):
    (row,) = load_one(_eac(["period"]), tmp_path)
    assert row.series[0]["additive_over"] == ["period"]


def test_the_control_a_series_with_no_additive_over_loads_with_none(tmp_path):
    (row,) = load_one(_eac(), tmp_path)
    assert row.series[0].get("additive_over", []) == []


@pytest.mark.parametrize("raw,words", [
    (lambda: _eac(["program"]), ["fin_eac_trend", "'eac'", "additive_over", "program"]),
    (lambda: _eac("period"), ["fin_eac_trend", "'eac'", "additive_over"]),
    (lambda: mutated(CUM, lambda r: r["render"]["series"][0].update(additive_over=["period"])),
     ["fin_ev_cumulative", "'pv'", "cumulative"]),
    (lambda: _eac(["period"], unit=None), ["fin_eac_trend", "'eac'", "no unit"]),
], ids=["unknown_entry", "not_a_list", "cumulative", "unitless"])
def test_additive_over_is_refused_where_it_cannot_hold(raw, words, tmp_path):
    body = raw()
    if body["render"]["series"][0].get("unit") is None:
        del body["render"]["series"][0]["unit"]
    with pytest.raises(measure_verbs.MeasureVerbError) as caught:
        load_one(body, tmp_path)
    for word in words:
        assert word in str(caught.value), (word, str(caught.value))
