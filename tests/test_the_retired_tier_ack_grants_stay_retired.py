"""The acknowledgement-step (`maint_tier_ack`) audiences, groups and memberships stay retired.

Ruling 2026-10-28: the supervisor's approval is the release. Commit 595574c21 (2026-10-29) removed
the last `tier_ack` step from every policy workflow definition, so no step has had an audience
`maint_tier_ack:*` since. The grants (`policy/task_grants.yaml`), the groups
(`maint-tier-ack-edge-01/02` in `policy/groups.yaml`) and their memberships
(`policy/users.yaml`) were unused, and were retired on 2026-12-10.

Reinstating a tier-ack audience, grant, group or membership needs a NEW ruling recorded in
`docs/rulings/README.md`. This test is here to force that conversation: it fails the moment any
definition step, grant row, group or member names a tier ack again.

Run:  uv run python -m pytest tests/test_the_retired_tier_ack_grants_stay_retired.py -q
"""
from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from tests.routing.test_the_supervisor_approval_is_the_release import _OLD_MAINT_RELEASE

REPO = Path(__file__).resolve().parents[1]
_AUD = "maint_tier_ack"
_GRP = "maint-tier-ack"
_MSG = ("maint_tier_ack was retired (ruling 2026-10-28, commit 595574c21); bringing it back "
        "needs a ruling in docs/rulings/README.md")


def _load(p: Path):
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def _definitions(root: Path) -> list[Path]:
    pol = root / "policy"
    return sorted({*pol.glob("workflows/**/*.yaml"), *pol.glob("overlays/*/workflows/**/*.yaml")})


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _step_findings(path: Path, doc) -> list[str]:
    out = []
    for d in _walk(doc):
        if "kind" not in d:
            continue                      # only steps (every step names a kind)
        sid = d.get("id")
        if sid == "tier_ack" or d.get("signal") == "tier_ack":
            out.append(f"{path.name}: step {sid!r} is a tier_ack signal step")
        for k, v in d.items():
            if isinstance(v, str) and v.startswith(_AUD):
                out.append(f"{path.name}: step {sid!r} key {k!r} names audience {v!r}")
    return out


def tier_ack_uses(root: Path) -> list[str]:
    out: list[str] = []
    for p in _definitions(root):
        out += _step_findings(p, _load(p))
    grants = (_load(root / "policy" / "task_grants.yaml").get("audiences") or {})
    out += [f"task_grants.yaml: audience {k!r}" for k in grants if str(k).startswith(_AUD)]
    groups = (_load(root / "policy" / "groups.yaml").get("groups") or {})
    out += [f"groups.yaml: group {k!r}" for k in groups if str(k).startswith(_GRP)]
    users = _load(root / "policy" / "users.yaml").get("users") or []
    for rec in users:
        name = (rec or {}).get("id")
        for g in (rec or {}).get("groups") or []:
            if str(g).startswith(_GRP):
                out.append(f"users.yaml: {name!r} is a member of {g!r}")
    return out


def _copy(tmp: Path) -> Path:
    shutil.copytree(REPO / "policy", tmp / "policy")
    return tmp


def test_no_definition_grant_group_or_member_names_a_tier_ack():
    assert tier_ack_uses(REPO) == [], _MSG


def test_the_scanner_read_the_real_population():
    names = {p.stem for p in _definitions(REPO)}
    assert len(names) >= 10, names
    assert {"maint_release", "maint_fault_propose"} <= names
    assert len((_load(REPO / "policy" / "task_grants.yaml").get("audiences") or {})) >= 10
    assert (_load(REPO / "policy" / "groups.yaml").get("groups") or {})
    assert len(_load(REPO / "policy" / "users.yaml").get("users") or []) >= 5


def test_the_guard_flags_the_definition_it_retired(tmp_path):
    root = _copy(tmp_path)
    assert tier_ack_uses(root) == []                       # control: the copy starts clean
    (root / "policy/overlays/openddil-lab/workflows/maint_release.yaml").write_text(
        _OLD_MAINT_RELEASE, encoding="utf-8")
    found = tier_ack_uses(root)
    assert any("maint_release.yaml" in f and "tier_ack" in f for f in found), found
    assert any("maint_tier_ack:{trigger.owning_tier}" in f for f in found), found


def test_the_guard_flags_a_tier_ack_grant_row(tmp_path):
    root = _copy(tmp_path)
    with (root / "policy/task_grants.yaml").open("a", encoding="utf-8") as fh:
        fh.write("\n  maint_tier_ack:ORG:\n    granted_by: seed\n    reason: x\n"
                 "    grant_to_groups:\n      - maintenance-tier-org\n")
    assert any("task_grants.yaml" in f for f in tier_ack_uses(root))


def test_the_guard_flags_a_tier_ack_group(tmp_path):
    root = _copy(tmp_path)
    with (root / "policy/groups.yaml").open("a", encoding="utf-8") as fh:
        fh.write("\n  maint-tier-ack-edge-01: {}\n")
    assert any("groups.yaml" in f for f in tier_ack_uses(root))


def test_the_guard_flags_a_tier_ack_membership(tmp_path):
    root = _copy(tmp_path)
    p = root / "policy/users.yaml"
    doc = _load(p)
    first = doc["users"][0]
    first.setdefault("groups", []).append("maint-tier-ack-edge-01")
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert any("users.yaml" in f for f in tier_ack_uses(root))


# A tier_ack step is the retired step whatever audience it names: the step check, not the audience
# check, must be what flags these two. Each control names a live, non-tier-ack audience.
_LIVE_AUD = "maint_fault_approval:{trigger.owning_tier}"


def _control_definition(root: Path, step: str) -> list[str]:
    (root / "policy/workflows/zz_tier_ack_control.yaml").write_text(
        "id: zz_tier_ack_control\nsteps:\n" + step, encoding="utf-8")
    return [f for f in tier_ack_uses(root) if f.startswith("zz_tier_ack_control.yaml")]


def test_the_guard_flags_a_step_awaiting_the_tier_ack_signal(tmp_path):
    found = _control_definition(_copy(tmp_path), (
        "  - kind: signal_await\n    id: wait_for_release\n    signal: tier_ack\n"
        f"    audience: \"{_LIVE_AUD}\"\n"))
    assert found == ["zz_tier_ack_control.yaml: step 'wait_for_release' is a tier_ack signal step"], found


def test_the_guard_flags_a_step_whose_id_is_tier_ack(tmp_path):
    found = _control_definition(_copy(tmp_path), (
        "  - kind: signal_await\n    id: tier_ack\n    signal: released\n"
        f"    audience: \"{_LIVE_AUD}\"\n"))
    assert found == ["zz_tier_ack_control.yaml: step 'tier_ack' is a tier_ack signal step"], found


def test_control_a_live_signal_step_is_not_flagged(tmp_path):
    found = _control_definition(_copy(tmp_path), (
        "  - kind: signal_await\n    id: wait_for_release\n    signal: released\n"
        f"    audience: \"{_LIVE_AUD}\"\n"))
    assert found == [], found
