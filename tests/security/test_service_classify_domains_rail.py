"""The `policy/service_classify_domains.yaml` rail and its validator.

A row says in which domains a service may classify a legacy table when no person is behind the run. It
grants domains and nothing else, so an unknown key, a compartment's name and a person are each refused.
What engine O does with the file is held by
tests/security/test_a_legacy_table_is_offered_only_visible_classes.py.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_SYNC = _REPO / "policy" / "sync"
if str(_SYNC) not in sys.path:
    sys.path.insert(0, str(_SYNC))

import validate_policy as vp  # noqa: E402

NAME = "service_classify_domains.yaml"
_RAIL = _REPO / "policy" / NAME
_SEED = yaml.safe_load(_RAIL.read_text(encoding="utf-8"))
_USERS = [{"id": "svc:a"}, {"id": "svc:b"}, {"id": "alice"}]
_DOMAINS = {"D1", "D2"}


def _row(**over):
    return {"service": "svc:a", "domains": ["D1"], "granted_by": "seed", "ratified_by": "owner",
            "reason": "because", **over}


def _errors(*rows):
    return vp.service_classify_domains_errors({"service_classify_domains": list(rows)}, _USERS, _DOMAINS)


def test_the_valid_baseline_and_an_empty_list_are_clean():
    assert _errors(_row(), _row(service="svc:b", domains=["D1", "D2"])) == [] and _errors() == []


@pytest.mark.parametrize("raw, fragment", [
    ([], "exactly one key"),
    ({}, "exactly one key"),
    ({"service_classify_domains": [], "extra": 1}, "unknown key(s): extra"),
    ({"service_classify_domains": None}, "must be a list"),
    ({"service_classify_domains": ["svc:a"]}, "row 0: must be a mapping"),
])
def test_a_malformed_file_is_refused(raw, fragment):
    (error,) = vp.service_classify_domains_errors(raw, _USERS, _DOMAINS)
    assert error.startswith(f"{NAME}: ") and fragment in error


@pytest.mark.parametrize("over, fragment", [
    ({"compartments": ["RESTRICTED_PROGRAMS"]}, "unknown key 'compartments'"),
    ({"grant_to_groups": ["g"]}, "unknown key 'grant_to_groups'"),
    ({"routes": ["search_predicates"]}, "unknown key 'routes'"),
    ({"service": None}, "`service` must be a non-empty string"),
    ({"service": " "}, "`service` must be a non-empty string"),
    ({"service": "alice"}, "a person's domains come from groups.yaml"),
    ({"service": "pipeline:nightly"}, "must be a `svc:` identity"),
    ({"service": "svc:nobody"}, "not a seeded identity"),
    ({"domains": None}, "`domains` must be a non-empty list"),
    ({"domains": []}, "`domains` must be a non-empty list"),
    ({"domains": "D1"}, "`domains` must be a non-empty list"),
    ({"domains": ["RESTRICTED_PROGRAMS"]}, "unknown domain 'RESTRICTED_PROGRAMS'"),
    ({"domains": ["*"]}, "unknown domain '*'"),
    ({"domains": ["d1"]}, "unknown domain 'd1'"),
    ({"domains": [["D1"]]}, "unknown domain ['D1']"),
    ({"domains": ["D1", "D1"]}, "listed more than once"),
    ({"granted_by": " "}, "`granted_by` must be a non-empty string"),
    ({"reason": None}, "`reason` must be a non-empty string"),
    ({"ratified_by": None}, "`ratified_by` must be a non-empty string"),
    ({"ratified_by": "alice"}, "names a seat"),
])
def test_a_bad_row_is_refused(over, fragment):
    (error,) = _errors(_row(**over))
    assert error.startswith(f"{NAME}: ") and fragment in error


def test_a_service_named_twice_is_refused():
    (error,) = _errors(_row(), _row(domains=["D2"]))
    assert "more than one row names this service" in error


# the shipped file, through `validate()` ----------------------------------------------------------------------


def _copy(tmp_path):
    pol = tmp_path / "policy"
    shutil.copytree(_REPO / "policy", pol, ignore=shutil.ignore_patterns("__pycache__"))
    return pol


def _rail_errors(pol):
    return [e for e in vp.validate(pol, pol) if e.startswith(NAME)]


def test_validate_reads_the_rail_with_the_real_users_and_domains(tmp_path):
    pol = _copy(tmp_path)
    assert _SEED["service_classify_domains"] and _rail_errors(pol) == []            # control
    for over, fragment in (({"domains": ["RESTRICTED_PROGRAMS"]}, "unknown domain"),
                           ({"service": "svc:nobody"}, "not a seeded identity")):
        broken = {"service_classify_domains": [{**_SEED["service_classify_domains"][0], **over}]}
        (pol / NAME).write_text(yaml.safe_dump(broken), encoding="utf-8")
        (error,) = _rail_errors(pol)
        assert fragment in error


def test_an_absent_file_is_valid_and_not_required(tmp_path):
    pol = _copy(tmp_path)
    (pol / NAME).unlink()
    assert _rail_errors(pol) == [] and NAME not in vp.DATA_FILES


def test_the_validators_row_fields_are_the_ones_engine_o_reads():
    from agent_fleet.ontology_service import caller_binding
    assert set(vp._SCD_ROW_FIELDS) == caller_binding._SERVICE_DOMAIN_KEYS


def test_engine_o_reads_the_shipped_file(monkeypatch):
    from agent_fleet.ontology_service import caller_binding
    monkeypatch.setenv("ENGINE_O_SERVICE_DOMAINS_FILE", str(_RAIL))
    for row in _SEED["service_classify_domains"]:
        assert caller_binding.read_service_domains(row["service"]) == frozenset(row["domains"])
    assert caller_binding.read_service_domains("svc:nobody") == frozenset()


def test_the_chart_copy_is_byte_equal_to_the_policy_file():
    copy = _REPO / "helm" / "invincible-agent" / "files" / "policy" / NAME
    assert copy.read_bytes() == _RAIL.read_bytes()


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not on PATH: the render is not checked")
@pytest.mark.parametrize("missing", [None, NAME, "gateway_delegates.yaml"], ids=["both there", "domains", "delegates"])
def test_the_render_fails_without_either_file(tmp_path, missing):
    chart = tmp_path / "chart"
    shutil.copytree(_REPO / "helm" / "invincible-agent", chart)
    if missing:
        (chart / "files" / "policy" / missing).unlink()
    ran = subprocess.run(["helm", "template", "iagent", str(chart), "-f", str(chart / "values-sandbox.yaml"),
                          "--show-only", "templates/engine-o-delegates-configmap.yaml"],
                         capture_output=True, text=True, timeout=120)
    if missing:
        assert ran.returncode != 0 and f"{missing} is missing or empty" in ran.stderr
    else:
        assert ran.returncode == 0, ran.stderr
        assert {NAME, "gateway_delegates.yaml"} <= set(yaml.safe_load(ran.stdout)["data"])
