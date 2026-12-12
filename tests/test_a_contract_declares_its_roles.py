"""A contract may declare `roles`: a role word -> the declared column that plays it.

The shared reader holds the SHAPE only (which words exist is the reading engine's). Each refusal
is a mutation of the shipped `ev_fixture.yaml`; the passing control differs only in the offending part.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_fleet.utils import dataset_contracts

EV = Path(__file__).resolve().parents[1] / "contracts" / "ev_fixture.yaml"
GOOD = {"budget": "program_bac", "planned": "bcws", "earned": "bcwp", "actual": "acwp"}


def _load(roles, tmp_path, *, personal=None):
    raw = yaml.safe_load(EV.read_text(encoding="utf-8"))
    if roles is not None:
        raw["roles"] = roles
    if personal:
        col = next(c for c in raw["columns"] if c["name"] == personal)
        col.update(personal_data=True, required=False)  # the reader refuses a required personal column
    path = tmp_path / f"{raw['contract_id']}.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return dataset_contracts.load_contract(raw["contract_id"], tmp_path)


def test_no_roles_key_reads_as_none(tmp_path):
    assert _load(None, tmp_path).roles is None


def test_roles_are_read_in_declared_order(tmp_path):
    assert _load(dict(GOOD), tmp_path).roles == tuple(GOOD.items())


@pytest.mark.parametrize("bad", [[], {}, "budget", ["budget"]])
def test_roles_that_is_not_a_non_empty_mapping_is_refused(bad, tmp_path):
    with pytest.raises(ValueError, match="roles is a non-empty mapping"):
        _load(bad, tmp_path)


def test_a_blank_or_non_string_key_is_refused_and_a_word_is_the_control(tmp_path):
    with pytest.raises(ValueError, match="roles key"):
        _load({"": "bcws"}, tmp_path)
    with pytest.raises(ValueError, match="roles key"):
        _load({3: "bcws"}, tmp_path)
    assert _load({"planned": "bcws"}, tmp_path).roles == (("planned", "bcws"),)


def test_a_blank_or_non_string_value_is_refused(tmp_path):
    with pytest.raises(ValueError, match="'planned' names a column that is not a non-empty string"):
        _load({"planned": ""}, tmp_path)
    with pytest.raises(ValueError, match="'planned' names a column that is not a non-empty string"):
        _load({"planned": 4}, tmp_path)


def test_an_undeclared_column_is_refused_and_a_declared_one_is_the_control(tmp_path):
    with pytest.raises(ValueError, match="'planned' names column 'nope', which is not a declared column"):
        _load({"planned": "nope"}, tmp_path)
    _load({"planned": "bcws"}, tmp_path)


def test_a_personal_column_is_refused_and_the_same_column_not_personal_is_the_control(tmp_path):
    with pytest.raises(ValueError, match="'planned' names column 'bcws', which is personal data"):
        _load({"planned": "bcws"}, tmp_path, personal="bcws")
    _load({"planned": "bcws"}, tmp_path)


def test_one_column_under_two_roles_is_refused_naming_both(tmp_path):
    with pytest.raises(ValueError, match=r"'planned' and 'earned' both name column 'bcws'"):
        _load({"planned": "bcws", "earned": "bcws"}, tmp_path)
    _load({"planned": "bcws", "earned": "bcwp"}, tmp_path)
