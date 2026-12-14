"""A `svc:` user holds no group: the validator refuses membership, not just grantees.

THE GAP: `service_identity_recipients` refuses a `svc:` GRANTEE, but a grantee check never sees a
MEMBER. `svc:x` with `groups: [maintenance-tier-org]` would receive everything granted to that group
and validate clean. In the policy files, group membership comes only from users.yaml `groups:`, so
that is where it is refused.

Run: uv run --frozen pytest tests/test_a_service_identity_holds_no_group.py -v
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "policy" / "sync"))

import validate_policy  # noqa: E402
from validate_policy import SERVICE_SUBJECT_PREFIX, service_identity_groups  # noqa: E402

_POLICY = _REPO / "policy"
_VALIDATOR = _POLICY / "sync" / "validate_policy.py"


def test_A_SERVICE_USER_HOLDING_A_GROUP_IS_REFUSED():
    errs = service_identity_groups([{"id": "svc:x", "groups": ["some-group"]}])
    assert len(errs) == 1
    assert "svc:x" in errs[0]
    assert "users.yaml" in errs[0]
    assert "confused deputy" in errs[0]
    assert "SERVICE identity" in errs[0]


def test_THE_CONTROL_humans_and_empty_service_rows_are_NOT_refused():
    assert service_identity_groups([
        {"id": "alice@example.com", "groups": ["some-group"]},
        # A human id may begin with "svc" without the colon; only the `svc:` prefix marks a service.
        {"id": "svcdesk@example.com", "groups": ["some-group"]},
        {"id": "svc:a", "groups": []},
        {"id": "svc:b"},
        {"id": "svc:c", "groups": None},
    ]) == []


def test_A_STRING_VALUED_GROUPS_IS_REFUSED():
    assert len(service_identity_groups([{"id": "svc:x", "groups": "some-group"}])) == 1


def test_SURROUNDING_WHITESPACE_IN_THE_ID_DOES_NOT_HIDE_A_SERVICE():
    assert len(service_identity_groups([{"id": "  svc:x ", "groups": ["g"]}])) == 1


def test_NON_DICT_ENTRIES_ARE_SKIPPED():
    out = service_identity_groups([None, "svc:x", 3, ["svc:y"], {"id": "svc:z", "groups": ["g"]}])
    assert len(out) == 1 and "'svc:z'" in out[0]


def test_THE_SHIPPED_ROSTER_HAS_SERVICES_AND_NONE_HOLDS_A_GROUP():
    rows = yaml.safe_load((_POLICY / "users.yaml").read_text(encoding="utf-8"))["users"]
    svc = [r for r in rows if isinstance(r, dict) and str(r.get("id", "")).startswith(SERVICE_SUBJECT_PREFIX)]
    assert svc, "no svc: user in the roster, so the check has nothing to bite"
    assert service_identity_groups(rows) == []


def _copy(tmp_path: Path) -> Path:
    dst = tmp_path / "policy"
    shutil.copytree(_POLICY, dst, ignore=shutil.ignore_patterns("__pycache__"))
    return dst


def test_THE_WIRING_validate_REFUSES_A_SERVICE_IN_A_GROUP(tmp_path):
    clean = _copy(tmp_path / "clean")
    assert not [e for e in validate_policy.validate(clean, clean) if "SERVICE identity" in e and "holds group" in e], \
        "the unmodified copy already trips the check"

    bad = _copy(tmp_path / "bad")
    group = next(iter(yaml.safe_load((bad / "groups.yaml").read_text(encoding="utf-8"))["groups"]))
    users = bad / "users.yaml"
    lines = users.read_text(encoding="utf-8").split("\n")
    i = next(n for n, ln in enumerate(lines) if re.match(r"\s*- id: svc:", ln))
    sid = lines[i].split("id:", 1)[1].strip()
    j = next(n for n in range(i, i + 6) if lines[n].strip() == "groups: []")
    lines[j] = lines[j].replace("[]", f"[{group}]")
    users.write_text("\n".join(lines), encoding="utf-8", newline="")
    errs = validate_policy.validate(bad, bad)
    assert any(sid in e and "SERVICE identity" in e for e in errs), errs


def test_THE_CALL_IS_NOT_NESTED_INSIDE_THE_ROSTER_GUARD():
    for ln in _VALIDATOR.read_text(encoding="utf-8").splitlines():
        if "errors.extend(service_identity_groups(" in ln:
            assert len(ln) - len(ln.lstrip()) <= 4, "the call is nested; a broken roster would disable it"
            break
    else:
        raise AssertionError("validate() no longer calls service_identity_groups")
