"""The dataset contract is in ONE form (proposal section 18.3), and the old form is accepted for one release.

A row declares what each dimension refers to: `scope: {column, refers_to}`, `dimensions: {col: {label,
refers_to}}`, `period` and `version_dimension` each with `label` and `refers_to`. `refers_to` is
`{class: <URI>}` or `attribute`. The old form (a column-name scope, a CURIE dimension, a period with
no `refers_to`) still loads, once-warned, and parses as it did. Every contract here is YAML text built in
the test; the shipped files are only read, never edited. Each refusal has its control: the same
contract with the one difference removed loads.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_contract_new_form.py
"""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from agent_fleet.finance_agent import asset_inputs, grouping
from agent_fleet.utils import dataset_contracts

ROOT = Path(__file__).resolve().parents[2]
FIN = "http://invincible-agent/fin#"
BAD = FIN + "Nonesuch"

COLUMNS = """\
columns:
  - {name: program_id, type: string, required: true, nullable: false}
  - {name: program_name, type: string, required: true, nullable: false}
  - {name: control_account, type: string, required: true, nullable: false}
  - {name: work_package, type: string, required: true, nullable: false}
  - {name: wp_title, type: string, required: false, nullable: false}
  - {name: wp_owner, type: string, required: false, personal_data: true}
  - {name: site, type: string, required: true, nullable: false}
  - {name: region, type: string, required: false, nullable: false}
  - {name: period, type: string, required: true, nullable: false}
  - {name: plan_rev, type: string, required: true, nullable: false}
  - {name: bcws, type: numeric, required: true, nullable: false}
"""
COMMON = """\
dependencies:
  - {by: program_id, determines: [program_name]}
  - {by: work_package, determines: [control_account, wp_title]}
hierarchy: [control_account, work_package]
"""

PIECES_NEW = {
    "scope": f'scope: {{column: program_id, refers_to: {{class: "{FIN}Program"}}}}\n',
    "control_account": f'  control_account: {{label: "Control account", refers_to: {{class: "{FIN}ControlAccount"}}}}\n',
    "work_package": (f'  work_package: {{label: "Work package", refers_to: {{class: "{FIN}WorkPackage"}}, '
                     'label_column: wp_title}\n'),
    "site": '  site: {label: "Site", refers_to: attribute}\n',
    "region": '  region: {label: "Region", refers_to: attribute}\n',
    "period": f'period: {{column: period, label: "Period", refers_to: {{class: "{FIN}FiscalPeriod"}}}}\n',
    "version": (f'version_dimension: {{column: plan_rev, label: "Plan version", '
                f'refers_to: {{class: "{FIN}Version"}}, values: [A, B]}}\n'),
}


def new_text(cid="nf", **over: str | None) -> str:
    """The valid new-form contract; `over` replaces a piece's text (None drops it)."""
    p = {**PIECES_NEW, **over}
    dims = "".join(p[k] or "" for k in ("control_account", "work_package", "region", "site"))
    return (f"contract_id: {cid}\ngrain: [work_package, site, period, plan_rev]\n" + (p["scope"] or "")
            + COMMON + (p["period"] or "") + (p["version"] or "") + "dimensions:\n" + dims + COLUMNS)


OLD_TEXT = f"""\
contract_id: of
grain: [work_package, site, period, plan_rev]
scope: program_id
{COMMON}period: {{column: period, calendar: cal}}
version_dimension: {{column: plan_rev, values: [A, B]}}
dimensions: {{region: "fin:Region", work_package: {{class: "fin:WorkPackage", label_column: wp_title}}}}
""" + COLUMNS


def load(tmp_path, text, cid="nf"):
    path = tmp_path / f"{cid}.yaml"
    path.write_text(text, encoding="utf-8")
    return dataset_contracts.load_contracts(path)[cid]


# 1. The new form loads.

def test_the_new_form_loads_and_the_old_form_is_the_control(tmp_path):
    c = load(tmp_path, new_text())
    assert c.form == "new" and c.scope == "program_id"
    assert c.scope_refers_to == ("class", FIN + "Program")
    assert (c.period_column, c.period_label, c.period_refers_to) == ("period", "Period", ("class", FIN + "FiscalPeriod"))
    assert (c.version_column, c.version_label, c.version_refers_to) == (
        "plan_rev", "Plan version", ("class", FIN + "Version"))
    assert c.versions == ("A", "B")
    assert c.dimension_decls == (
        ("control_account", "Control account", ("class", FIN + "ControlAccount")),
        ("work_package", "Work package", ("class", FIN + "WorkPackage")),
        ("region", "Region", ("attribute", "")),
        ("site", "Site", ("attribute", "")))
    # `dimensions` holds the class entries only, as full URIs; `attribute` entries are not class members.
    assert c.dimensions == (("control_account", FIN + "ControlAccount"), ("work_package", FIN + "WorkPackage"))
    assert c.dimension_labels == (("work_package", "wp_title"),)
    # control: the old form loads, as master read it
    o = load(tmp_path, OLD_TEXT, "of")
    assert o.form == "old" and o.scope == "program_id" and o.calendar == "cal"
    assert o.dimensions == (("region", "fin:Region"), ("work_package", "fin:WorkPackage"))
    assert o.dimension_labels == (("work_package", "wp_title"),)
    assert o.dimension_decls == () and o.scope_refers_to is None
    assert o.period_label is None and o.period_refers_to is None
    assert o.version_label is None and o.version_refers_to is None and o.versions == ("A", "B")


SN_COLUMN = "  - {name: a, type: string, required: true, nullable: false}\n"


def test_scope_none_with_no_new_form_piece_is_the_old_form_and_is_warned(tmp_path, caplog):
    # Under `scope: none` every grain key is an extra grain key, and the new form declares each one in
    # `dimensions`. This contract declares none, so it is in the old form: it loads, with one warning.
    text = "contract_id: sn\ngrain: [a]\nscope: none\ncolumns:\n" + SN_COLUMN
    with caplog.at_level(logging.WARNING, logger=dataset_contracts.log.name):
        c = load(tmp_path, text, "sn")
    assert c.form == "old" and c.scope is None
    assert len(caplog.records) == 1 and "sn" in caplog.records[0].getMessage()


def test_a_scoped_contract_of_the_same_shape_is_warned_too(tmp_path, caplog):
    # control: the warning is the old form's, not the scope's
    text = "contract_id: sc\ngrain: [a]\nscope: a\ncolumns:\n" + SN_COLUMN
    with caplog.at_level(logging.WARNING, logger=dataset_contracts.log.name):
        c = load(tmp_path, text, "sc")
    assert c.form == "old" and c.scope == "a" and len(caplog.records) == 1


def test_scope_none_declaring_each_grain_key_is_the_new_form_and_is_not_warned(tmp_path, caplog):
    # control: the same contract with its grain key declared in `dimensions` reads as new, passes the
    # strict parse, and is not warned
    text = ('contract_id: sd\ngrain: [a]\nscope: none\ndimensions:\n  a: {label: "A", refers_to: attribute}\n'
            "columns:\n" + SN_COLUMN)
    with caplog.at_level(logging.WARNING, logger=dataset_contracts.log.name):
        c = load(tmp_path, text, "sd")
    assert c.form == "new" and c.scope is None and not caplog.records
    assert c.dimension_decls == (("a", "A", ("attribute", "")),)


def test_scope_none_with_a_grain_key_undeclared_is_refused_by_the_strict_parse(tmp_path):
    # rule 4 holds for a `scope: none` contract in the new form: no exemption
    text = ('contract_id: su\ngrain: [a, b]\nscope: none\ndimensions:\n  a: {label: "A", refers_to: attribute}\n'
            "columns:\n" + SN_COLUMN + "  - {name: b, type: string, required: true, nullable: false}\n")
    with pytest.raises(ValueError, match=r"no entry for column\(s\) \['b'\];"):
        load(tmp_path, text, "su")


def _scopeless(tmp_path, cid, dims, scope="scope: none\n", grain="[a]", extra=""):
    text = (f"contract_id: {cid}\ngrain: {grain}\n{scope}dimensions:\n{dims}columns:\n" + SN_COLUMN + extra)
    return [p for p in asset_inputs.contract_problems(load(tmp_path, text, cid))
            if p.startswith("dimension_without_scope")]


def test_an_attribute_only_dimension_under_scope_none_is_refused_dimension_without_scope(tmp_path):
    # `dimensions` (class members only) is empty here; `dimension_decls` is not, and is what is refused
    got = _scopeless(tmp_path, "aa", '  a: {label: "A", refers_to: attribute}\n')
    assert len(got) == 1 and "dimensions" in got[0], got
    # control: a class dimension under `scope: none` is refused the same way
    got = _scopeless(tmp_path, "ac", f'  a: {{label: "A", refers_to: {{class: "{FIN}WorkPackage"}}}}\n')
    assert len(got) == 1 and "dimensions" in got[0], got
    # control: the attribute-only contract under a scope raises no such problem
    assert _scopeless(tmp_path, "as", '  a: {label: "A", refers_to: attribute}\n',
                      scope=f'scope: {{column: p, refers_to: {{class: "{FIN}Program"}}}}\n', grain="[p, a]",
                      extra="  - {name: p, type: string, required: true, nullable: false}\n") == []


# 2. Each new-form refusal, rules 1 to 5, naming the column.

REFUSALS = {
    # rule 1: refers_to
    "dimension_refers_to_absent": ({"region": '  region: {label: "Region"}\n'}, "region"),
    "dimension_curie": ({"region": '  region: {label: "Region", refers_to: {class: "fin:Region"}}\n'}, "region"),
    "dimension_word_value": ({"region": '  region: {label: "Region", refers_to: value}\n'}, "region"),
    "dimension_unknown_word": ({"region": '  region: {label: "Region", refers_to: sometimes}\n'}, "region"),
    "dimension_class_extra_key": ({"region": f'  region: {{label: "Region", refers_to: {{class: "{FIN}X", more: 1}}}}\n'},
                                  "region"),
    "dimension_uri_whitespace": ({"region": '  region: {label: "Region", refers_to: {class: "http://a/b c"}}\n'}, "region"),
    "dimension_uri_not_http": ({"region": '  region: {label: "Region", refers_to: {class: "ftp://a/b"}}\n'}, "region"),
    "scope_curie": ({"scope": 'scope: {column: program_id, refers_to: {class: "fin:Program"}}\n'}, "program_id"),
    "scope_refers_to_absent": ({"scope": "scope: {column: program_id}\n"}, "program_id"),
    "period_refers_to_absent": ({"period": 'period: {column: period, label: "Period"}\n'}, "period"),
    "period_curie": ({"period": 'period: {column: period, label: "Period", refers_to: {class: "fin:FiscalPeriod"}}\n'},
                     "period"),
    "version_refers_to_absent": ({"version": 'version_dimension: {column: plan_rev, label: "V", values: [A]}\n'}, "plan_rev"),
    "version_word_value": ({"version": 'version_dimension: {column: plan_rev, label: "V", refers_to: value, values: [A]}\n'},
                           "plan_rev"),
    # rule 2: label
    "dimension_label_absent": ({"region": "  region: {refers_to: attribute}\n"}, "region"),
    "dimension_label_blank": ({"region": '  region: {label: "  ", refers_to: attribute}\n'}, "region"),
    "period_label_absent": ({"period": f'period: {{column: period, refers_to: {{class: "{FIN}FiscalPeriod"}}}}\n'}, "period"),
    "version_label_blank": ({"version": f'version_dimension: {{column: plan_rev, label: " ", '
                                        f'refers_to: {{class: "{FIN}Version"}}, values: [A]}}\n'}, "plan_rev"),
    # rule 3: a dimensions entry's keys and its label_column
    "dimension_extra_key": ({"region": '  region: {label: "Region", refers_to: attribute, colour: red}\n'}, "region"),
    "label_column_undeclared": ({"region": '  region: {label: "Region", refers_to: attribute, label_column: nope}\n'},
                                "region"),
    "label_column_personal": ({"region": '  region: {label: "Region", refers_to: attribute, label_column: wp_owner}\n'},
                              "region"),
    "label_column_not_determined": ({"region": '  region: {label: "Region", refers_to: attribute, label_column: wp_title}\n'},
                                    "region"),
    # rule 4: every hierarchy level and every extra key has an entry
    "extra_key_without_entry": ({"site": None}, "site"),
    "hierarchy_level_without_entry": ({"control_account": None}, "control_account"),
    # rule 5: the scope mapping
    "scope_extra_key": ({"scope": f'scope: {{column: program_id, label: "P", refers_to: {{class: "{FIN}Program"}}}}\n'},
                        "program_id"),
    "scope_column_undeclared": ({"scope": f'scope: {{column: programme, refers_to: {{class: "{FIN}Program"}}}}\n'},
                                "programme"),
    # rule 6: the existing checks still apply
    "dimension_column_undeclared": ({"region": '  nowhere: {label: "N", refers_to: attribute}\n'}, "nowhere"),
    "dimension_column_personal": ({"region": '  wp_owner: {label: "O", refers_to: attribute}\n'}, "wp_owner"),
}


@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_a_new_form_refusal_names_the_column(tmp_path, name):
    over, column = REFUSALS[name]
    assert load(tmp_path, new_text()).form == "new", "CONTROL FAILED: the valid contract does not load"
    with pytest.raises(ValueError) as e:
        load(tmp_path, new_text(**over))
    assert column in str(e.value), str(e.value)
    assert "mixes" not in str(e.value), "a new-form refusal, not a mix of the forms"


# 3. Mixing the forms.

MIXED = {
    "scope": ({"scope": "scope: program_id\n"}, "scope 'program_id'"),
    "dimension_curie": ({"region": '  region: "fin:Region"\n'}, "dimensions column 'region'"),
    "dimension_class_label_column": ({"region": '  region: {class: "fin:Region", label_column: wp_title}\n'},
                                     "dimensions column 'region'"),
    "period": ({"period": "period: {column: period}\n"}, "period column 'period'"),
    "version": ({"version": "version_dimension: {column: plan_rev, values: [A]}\n"},
                "version_dimension column 'plan_rev'"),
}


@pytest.mark.parametrize("name", sorted(MIXED))
def test_mixing_the_forms_is_refused_naming_the_piece(tmp_path, name):
    over, piece = MIXED[name]
    assert load(tmp_path, new_text()).form == "new", "CONTROL FAILED: the piece in the new form does not load"
    with pytest.raises(ValueError) as e:
        load(tmp_path, new_text(**over))
    assert "mixes" in str(e.value) and piece in str(e.value), str(e.value)


# 4. The old form warns once per contract.

def _warnings(caplog):
    return [r for r in caplog.records if r.levelno == logging.WARNING and "old form" in r.getMessage()]


def test_the_old_form_warns_once_per_contract_and_the_new_form_does_not(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger=dataset_contracts.log.name):
        load(tmp_path, new_text())
        assert _warnings(caplog) == [], "CONTROL FAILED: a new-form contract warned"
        load(tmp_path, OLD_TEXT, "of")
    (w,) = _warnings(caplog)
    msg = w.getMessage()
    assert "'of'" in msg and "one release" in msg and "proposal section 18.3" in msg and "new form" in msg
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=dataset_contracts.log.name):
        (tmp_path / "of.yaml").write_text(OLD_TEXT, encoding="utf-8")
        dataset_contracts.load_contract("of", tmp_path)
    assert len(_warnings(caplog)) == 1


def test_a_file_of_two_old_contracts_warns_once_for_each(tmp_path, caplog):
    (tmp_path / "of.yaml").write_text(OLD_TEXT.replace("contract_id: of", "contract_id: of.one") + "---\n"
                                      + OLD_TEXT.replace("contract_id: of", "contract_id: of.two"), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger=dataset_contracts.log.name):
        got = dataset_contracts.load_contracts(tmp_path / "of.yaml")
    assert sorted(got) == ["of.one", "of.two"]
    assert sorted(r.getMessage().split("'")[1] for r in _warnings(caplog)) == ["of.one", "of.two"]


# 5. Every old-form fixture loads as the old form. 6. Both shipped contracts are the new form.

def test_every_old_form_fixture_loads_as_old():
    files = sorted((ROOT / "tests" / "fixtures").glob("**/contracts/*.yaml"))
    assert files, "no fixture contracts found: the glob is wrong"
    for path in files:
        got = dataset_contracts.load_contracts(path)
        assert got and all(c.form == "old" for c in got.values()), path.name


def test_the_shipped_contracts_are_the_new_form(caplog):
    files = sorted((ROOT / "contracts").glob("*.yaml"))
    assert {f.stem for f in files} >= {"ev_fixture", "ev_versions"}
    with caplog.at_level(logging.WARNING, logger=dataset_contracts.log.name):
        for path in files:
            got = dataset_contracts.load_contracts(path)
            assert got and all(c.form == "new" for c in got.values()), path.name
    assert _warnings(caplog) == []


# 7. engine-fin refuses an unresolvable class.

@pytest.fixture
def resolvable(monkeypatch):
    monkeypatch.setattr(asset_inputs, "_resolvable", frozenset(
        FIN + n for n in ("Program", "ControlAccount", "WorkPackage", "FiscalPeriod", "Version")))


UNRESOLVABLE = {
    "scope": ({"scope": f'scope: {{column: program_id, refers_to: {{class: "{BAD}"}}}}\n'}, "program_id"),
    "period": ({"period": f'period: {{column: period, label: "Period", refers_to: {{class: "{BAD}"}}}}\n'}, "period"),
    "version": ({"version": f'version_dimension: {{column: plan_rev, label: "V", refers_to: {{class: "{BAD}"}}, '
                            'values: [A]}\n'}, "plan_rev"),
    "dimension": ({"region": f'  region: {{label: "Region", refers_to: {{class: "{BAD}"}}}}\n'}, "region"),
}


@pytest.mark.parametrize("name", sorted(UNRESOLVABLE))
def test_engine_fin_refuses_a_class_it_does_not_resolve(tmp_path, resolvable, name):
    over, column = UNRESOLVABLE[name]
    assert asset_inputs._generic_problems(load(tmp_path, new_text())) == [], "CONTROL FAILED"
    problems = asset_inputs._generic_problems(load(tmp_path, new_text(**over)))
    assert any(BAD in p and column in p for p in problems), problems


# 8. A hierarchy level declared `attribute` is refused.

LEVEL = {
    "work_package": f'  work_package: {{label: "Work package", refers_to: attribute, label_column: wp_title}}\n',
    "control_account": '  control_account: {label: "Control account", refers_to: attribute}\n',
}


@pytest.mark.parametrize("level", sorted(LEVEL))
def test_a_hierarchy_level_declared_attribute_is_refused(tmp_path, level):
    assert asset_inputs.dimension_columns(load(tmp_path, new_text()))[:2] == (
        ("control_account", FIN + "ControlAccount"), ("work_package", FIN + "WorkPackage"))
    with pytest.raises(ValueError, match=level):
        asset_inputs.dimension_columns(load(tmp_path, new_text(**{level: LEVEL[level]})))


# 9. `declared_dimensions` offers an `attribute` dimension in the new form.

def test_declared_dimensions_offers_an_attribute_dimension(tmp_path):
    new = grouping.declared_dimensions(load(tmp_path, new_text()), row_params=())
    assert "region" in new and "site" in new, new
    # control: the old form for an equivalent contract is what it was
    old = grouping.declared_dimensions(load(tmp_path, OLD_TEXT, "of"), row_params=())
    assert old == ("control_account", "work_package", "region", "site", "plan_rev"), old
    assert new == old
