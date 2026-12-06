"""The two shared-shape output rows say what the providers actually emit.

`InstanceResolution` and `InstanceEnumeration` are declared once, in `policy/outputs`, for engines
that each build their own dicts. This module reads each provider's source with `ast` (it imports no
engine) and holds that every name a row declares is a key the provider really puts on a candidate
(resolution) or a member (enumeration), that every resolution provider carries the four candidate
keys, that every enumeration answer carries `outcome` and `members`, and that the files named
here really register `mesh:resolveInstance`. The Enumeration row declares no measure and never
names `count`, which describes the list. Each row has a mutation control: a fabricated name is
reported missing by the same `_missing` function the seals use. Safety builds members as
`{"instance_id": ..., **member}`, so for a dict that spreads, the helper also reads the
`{"identifier", "label"}` literals the spread comes from.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from agent_fleet.utils.output_rows import load_output_rows

ROOT = Path(__file__).resolve().parents[2]
RES_URI = "http://invincible-agent/mesh#InstanceResolution"
ENUM_URI = "http://invincible-agent/mesh#InstanceEnumeration"

# engine -> (file that builds the candidates, file that registers mesh:resolveInstance)
RESOLUTION_PROVIDERS = {
    "D": ("agent_fleet/datahub_wrapper/main.py", "agent_fleet/datahub_wrapper/main.py"),
    "E": ("agent_fleet/neo4j_expert/main.py", "agent_fleet/neo4j_expert/main.py"),
    "O": ("agent_fleet/ontology_service/instance_resolution.py",
          "agent_fleet/ontology_service/main.py"),
    "P": ("agent_fleet/planning_agent/main.py", "agent_fleet/planning_agent/main.py"),
    "cost": ("agent_fleet/cost_agent/instances.py", "agent_fleet/cost_agent/main.py"),
    "fin": ("agent_fleet/finance_agent/main.py", "agent_fleet/finance_agent/main.py"),
    "saf": ("agent_fleet/safety_agent/instances.py", "agent_fleet/safety_agent/main.py"),
}
ENUMERATION_PROVIDERS = {
    "P": "agent_fleet/planning_agent/main.py",
    "cost": "agent_fleet/cost_agent/instances.py",
    "fin": "agent_fleet/finance_agent/main.py",
    "saf": "agent_fleet/safety_agent/instances.py",
}
CANDIDATE_CORE = {"instance_id", "class_uri", "label", "score"}


def _tree(rel: str) -> ast.AST:
    return ast.parse((ROOT / rel).read_text(encoding="utf-8"))


def _dict_keysets(tree: ast.AST):
    """(string keys, has_spread) of every dict literal."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = {k.value for k in node.keys
                    if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            yield keys, any(k is None for k in node.keys)


def _candidate_keys(rel: str) -> set:
    tree = _tree(rel)
    out: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "InstanceCandidate":
            out |= {s.target.id for s in node.body
                    if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)}
    for keys, _ in _dict_keysets(tree):
        if {"instance_id", "score"} <= keys:
            out |= keys
    return out


def _member_keys(rel: str) -> set:
    tree = _tree(rel)
    out: set = set()
    spreads = False
    for keys, spread in _dict_keysets(tree):
        if "instance_id" in keys and "score" not in keys:
            if "label" in keys:
                out |= keys
            elif spread:
                out |= keys
                spreads = True
    if spreads:  # the spread's source: {"identifier", "label"} literals
        for keys, _ in _dict_keysets(tree):
            if {"identifier", "label"} <= keys and "instance_id" not in keys:
                out |= keys
    return out


def _answer_keys(rel: str) -> set:
    out: set = set()
    for keys, _ in _dict_keysets(_tree(rel)):
        if {"outcome", "members"} <= keys:
            out |= keys
    return out


def _row_names(row) -> set:
    return set(row.grain) | set(row.dimensions) | set(row.measures)


def _missing(row_names, provider_keys) -> set:
    return set(row_names) - set(provider_keys)


@pytest.fixture(scope="module")
def rows():
    return load_output_rows(ROOT / "policy" / "outputs")


def test_rows_load_under_their_uris(rows):
    assert RES_URI in rows and ENUM_URI in rows


@pytest.mark.parametrize("engine", list(RESOLUTION_PROVIDERS), ids=lambda e: f"engine-{e}")
def test_resolution_row_matches_provider(rows, engine):
    build, register = RESOLUTION_PROVIDERS[engine]
    keys = _candidate_keys(build)
    assert CANDIDATE_CORE <= keys, CANDIDATE_CORE - keys
    assert _missing(_row_names(rows[RES_URI]), keys) == set()
    assert "mesh:resolveInstance" in (ROOT / register).read_text(encoding="utf-8")


@pytest.mark.parametrize("engine", list(ENUMERATION_PROVIDERS), ids=lambda e: f"engine-{e}")
def test_enumeration_row_matches_provider(rows, engine):
    path = ENUMERATION_PROVIDERS[engine]
    assert _missing(_row_names(rows[ENUM_URI]), _member_keys(path)) == set()
    assert {"outcome", "members"} <= _answer_keys(path)


def test_enumeration_row_has_no_measures_and_no_count(rows):
    row = rows[ENUM_URI]
    assert not row.measures
    assert "count" not in _row_names(row)


def test_mutation_resolution_extra_name_is_reported():
    names = _row_names(load_output_rows(ROOT / "policy" / "outputs")[RES_URI]) | {"relevance"}
    assert any("relevance" in _missing(names, _candidate_keys(b))
               for b, _ in RESOLUTION_PROVIDERS.values())


def test_mutation_enumeration_extra_name_is_reported():
    names = _row_names(load_output_rows(ROOT / "policy" / "outputs")[ENUM_URI]) | {"count"}
    assert any("count" in _missing(names, _member_keys(p))
               for p in ENUMERATION_PROVIDERS.values())


def test_candidate_helper_is_not_vacuous():
    assert _candidate_keys("agent_fleet/utils/output_rows.py") == set()
