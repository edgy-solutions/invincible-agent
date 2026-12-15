"""A task's audience member holds the cell its case's label names (report-only check).

The live rule (`case_projection.task_label_failures`) withholds a task from a viewer whose cell
domains do not cover every label of the case, so a member of a task audience without that cell
is sent a task they are never shown. `policy/sync/audience_label_check.py` reports those
(audience, member, label) triples from the DECLARED policy; this file seals the report and its
baseline. The check is report-only: nothing here may change an exit code.

Run:  uv run python -m pytest tests/security/test_a_task_audience_member_holds_the_cases_cell.py -q
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
_SYNC = ROOT / "policy" / "sync"
if str(_SYNC) not in sys.path:
    sys.path.insert(0, str(_SYNC))

import audience_label_check as alc  # noqa: E402
import validate_policy as vp  # noqa: E402

_spec = importlib.util.spec_from_file_location("iagent_case_projection_alc", ROOT / "src" / "iagent" / "case_projection.py")
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)  # type: ignore[union-attr]

POLICY = ROOT / "policy"
BOB = "bob@example.com"
LIAISON = "33333333-3333-4333-8333-333333333333"
ATLANTIA = "11111111-1111-4111-8111-111111111111"

# The 14 failures measured on master when the check was written, FROZEN HERE as a literal so the
# seal does not take its number from the code under test. The baseline may only shrink: it must
# stay a subset of these. A row leaves when its member gains the cell; a row never joins.
ORIGINAL_14 = frozenset({
    ("maint_escalation:ORG", BOB, "MAINTENANCE"),
    ("maint_fault_approval:ORG", BOB, "MAINTENANCE"),
    ("maint_escalation:edge-01", BOB, "MAINTENANCE"),
    ("maint_escalation:edge-01", LIAISON, "MAINTENANCE"),
    ("maint_escalation:edge-02", BOB, "MAINTENANCE"),
    ("maint_escalation:edge-02", LIAISON, "MAINTENANCE"),
    ("maint_fault_approval:edge-01", BOB, "MAINTENANCE"),
    ("maint_fault_approval:edge-01", LIAISON, "MAINTENANCE"),
    ("maint_fault_approval:edge-02", BOB, "MAINTENANCE"),
    ("maint_fault_approval:edge-02", LIAISON, "MAINTENANCE"),
    ("maint_supervisor_approval:edge-01", BOB, "MAINTENANCE"),
    ("maint_supervisor_approval:edge-01", LIAISON, "MAINTENANCE"),
    ("maint_supervisor_approval:edge-02", BOB, "MAINTENANCE"),
    ("maint_supervisor_approval:edge-02", LIAISON, "MAINTENANCE"),
})

T_ESC = "maint_escalation:{trigger.owning_tier}"
T_FAULT = "maint_fault_approval:{trigger.owning_tier}"
T_SUP = "maint_supervisor_approval:{trigger.owning_tier}"
T_CONC = "risk_acceptance_concurrence_{level_slug}:SUSTAINMENT"
T_DIRECT = "risk_acceptance_{level_slug}:SUSTAINMENT"


def _real():
    return alc.audience_label_report(POLICY, POLICY, compare_baseline=True)


def _copy(tmp_path: Path) -> Path:
    dst = tmp_path / "policy"
    shutil.copytree(POLICY, dst, ignore=shutil.ignore_patterns("sync", "__pycache__"))
    return dst


def _edit(path: Path, fn) -> None:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(doc)
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8", newline="\n")


def _user(doc: dict, uid: str) -> dict:
    for u in doc["users"]:
        if u["id"] == uid:
            return u
    doc["users"].append({"id": uid, "display_name": uid, "groups": []})
    return doc["users"][-1]


def _pinned(tmp_path: Path) -> Path:
    """A copy whose three OpenDDIL-relevant memberships are set HERE, not read from the repo's
    users.yaml: a membership change approved later must not turn the tests that are not about the
    baseline red. Bob and liaison hold no MAINTENANCE cell; atlantia holds it."""
    pd = _copy(tmp_path)

    def pin(d):
        _user(d, BOB)["groups"] = ["maint-approvers-edge-01", "maint-supervisors-edge-01",
                                   "maint-approvers-edge-02", "maint-supervisors-edge-02",
                                   "maintenance-tier-org", "aviation-stewards", "safety-engineers",
                                   "manufacturing-stewards", "mcp-callers"]  # bob's default cell needs aviation-stewards
        _user(d, LIAISON)["groups"] = ["maint-approvers-edge-01", "maint-supervisors-edge-01",
                                       "maint-approvers-edge-02", "maint-supervisors-edge-02"]
        _user(d, LIAISON).pop("default", None)  # the repo's liaison now has a cell; this one pins the old cell-less one
        _user(d, ATLANTIA)["groups"] = ["openddil-maintainers", "maint-approvers-edge-01",
                                        "maint-approvers-edge-02"]

    _edit(pd / "users.yaml", pin)

    def pin_grant(d):
        # liaison was the only supervisor: the validator refuses a capability granted to an empty group
        d["capabilities"]["mesh:s1000dFaultWalk"]["grant_to_groups"].remove("openddil-supervisors")

    _edit(pd / "capability_grants.yaml", pin_grant)
    return pd


def _original_baseline(tmp_path: Path) -> Path:
    b = tmp_path / "original-14.yaml"
    rows = [{"audience": a, "member": m, "label": l} for a, m, l in sorted(ORIGINAL_14)]
    b.write_text(yaml.safe_dump({"failures": rows}), encoding="utf-8")
    return b


def _run(policy_dir: Path, **kw):
    return alc.audience_label_report(policy_dir, policy_dir, compare_baseline=kw.pop("compare_baseline", True), **kw)


def _main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["validate_policy.py", *argv])
    rc = vp.main()
    return rc, capsys.readouterr().out


# ------------------------------------------------------------------ the real policy


def test_the_baseline_names_every_failure_and_no_other():
    rep = _real()
    assert not rep.new, ("a member of a task audience lacks the cell the case's label names; "
                         f"fix the membership (do not add a baseline row): {sorted(rep.new)}")
    assert not rep.stale, (f"these baseline rows now pass; delete them from audience_label_baseline.yaml: "
                           f"{sorted(rep.stale)}")
    assert set(rep.failures) == set(rep.baseline)


def test_the_baseline_only_shrinks():
    base = alc.load_baseline()
    assert base <= ORIGINAL_14, f"rows not in the original 14: {sorted(base - ORIGINAL_14)}"
    assert len(ORIGINAL_14) == 14 and len({a for a, _, _ in ORIGINAL_14}) == 8


def test_the_baseline_is_empty_since_the_membership_change():
    # 2026-12-13: all fourteen were cleared by a membership change. ORIGINAL_14 stays as the ceiling.
    assert alc.load_baseline() == set()
    assert not _real().failures


def test_the_checked_audiences_are_counted_per_template():
    rep = _real()
    assert {t: len(a) for t, a in rep.checked.items()} == {T_ESC: 3, T_FAULT: 3, T_SUP: 2}


def test_a_member_without_the_maintenance_cell_fails_by_name(tmp_path):
    rep = _run(_pinned(tmp_path))
    assert rep.failed_labels("maint_fault_approval:edge-02", LIAISON) == ["MAINTENANCE"]
    assert rep.failed_labels("maint_fault_approval:edge-02", ATLANTIA) == []
    assert ATLANTIA in rep.members["maint_fault_approval:edge-02"], "control: atlantia IS a member"


def test_the_populations_not_checked_are_named():
    rep = _real()
    assert T_CONC in rep.labelless_templates and T_DIRECT in rep.labelless_templates
    assert any("risk_redraft:SUSTAINMENT" in v for v in rep.labelless_templates.values())
    assert "origin_confirmation:{trigger.suggested.owner_domain}" in rep.zero_match_templates
    assert "safety_finding_review" in rep.unreached_workflows


def test_the_check_agrees_with_the_live_rule_for_every_checked_pair():
    rep = _real()
    checked = [a for auds in rep.checked.values() for a in auds]
    assert checked
    for a in checked:
        for m in rep.members.get(a, []):
            live = cp.task_label_failures(rep.labels[a], rep.cells.get(m, []))
            assert rep.failed_labels(a, m) == sorted(live), (a, m)


# ------------------------------------------------------------------ one change on a copied tree


def test_giving_liaison_the_cell_retires_only_liaisons_rows(tmp_path):
    pd = _pinned(tmp_path)
    _edit(pd / "users.yaml", lambda d: _user(d, LIAISON)["groups"].append("openddil-maintainers"))
    rep = _run(pd, baseline=_original_baseline(tmp_path))
    assert {m for _, m, _ in rep.stale} == {LIAISON} and len(rep.stale) == 6
    assert not rep.new
    assert {m for _, m, _ in rep.failures} == {BOB}


def test_a_cell_less_member_added_to_an_audience_group_is_new_and_never_fails_the_command(tmp_path, monkeypatch, capsys):
    pd = _pinned(tmp_path)

    def add(d):
        d["users"].append({"id": "newcomer@example.com", "display_name": "Newcomer",
                           "groups": ["maint-approvers-edge-01"]})

    _edit(pd / "users.yaml", add)
    rep = _run(pd, baseline=_original_baseline(tmp_path))
    assert rep.new, "the new member should be reported"
    assert {m for _, m, _ in rep.new} == {"newcomer@example.com"}
    assert {a for a, _, _ in rep.new} >= {"maint_fault_approval:edge-01"}
    assert not rep.stale
    errors = vp.validate(pd, pd, [])
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(pd))
    assert rc == (2 if errors else 0)
    assert "newcomer@example.com" not in out


def test_a_changed_baseline_member_is_one_new_and_one_stale(tmp_path):
    pd = _pinned(tmp_path)
    rows = [{"audience": a, "member": m, "label": l} for a, m, l in sorted(ORIGINAL_14)]
    rows[0] = {**rows[0], "member": "someone-else@example.com"}
    b = tmp_path / "base.yaml"
    b.write_text(yaml.safe_dump({"failures": rows}), encoding="utf-8")
    rep = alc.audience_label_report(pd, pd, compare_baseline=True, baseline=b)
    assert len(rep.new) == 1 and len(rep.stale) == 1
    assert rep.new[0][1] != "someone-else@example.com" and rep.stale[0][1] == "someone-else@example.com"


def test_a_classification_on_a_safety_workflow_makes_its_audiences_checked(tmp_path):
    pd = _copy(tmp_path)
    for name in ("safety_acceptance_direct", "safety_concurrence", "safety_redraft"):
        _edit(pd / "workflows" / f"{name}.yaml", lambda d: d.__setitem__("classification", "SAFETY"))
    rep = _run(pd)
    conc = set(rep.checked.get(T_CONC, []))
    direct = set(rep.checked.get(T_DIRECT, []))
    assert conc and direct, "the safety audiences should now be checked"
    assert all(a.startswith("risk_acceptance_concurrence_") for a in conc), "the concurrence template owns its own keys"
    assert not any(a.startswith("risk_acceptance_concurrence_") for a in direct)
    assert not (conc & direct)
    assert T_CONC not in rep.labelless_templates


def test_a_label_differing_only_in_case_still_matches(tmp_path):
    pd = _pinned(tmp_path)
    kind = next((pd / "overlays").rglob("maintenance-fault-event.yaml"))
    _edit(kind, lambda d: d.__setitem__("domain", "maintenance"))
    rep = _run(pd, baseline=_original_baseline(tmp_path))
    assert {l for _, _, l in rep.failures} == {"maintenance"}, "control: the lower-case label is the one checked"
    assert {(a, m, l.upper()) for a, m, l in rep.failures} == ORIGINAL_14, \
        "a lower-case label must fail the same pairs, not more or fewer"


def test_a_baseline_beside_the_policy_directory_is_never_read(tmp_path):
    pd = _copy(tmp_path)
    for where in (pd, pd / "sync"):
        where.mkdir(exist_ok=True)
        (where / "audience_label_baseline.yaml").write_text("failures: []\n", encoding="utf-8")
    rep = _run(pd)
    assert len(rep.baseline) == len(alc.load_baseline()) and not rep.new


@pytest.mark.parametrize("text", ["", "failures: 3\n", "failures:\n  - {audience: a, member: m}\n",
                                  "failures:\n  - {audience: a, member: m, label: L}\n  - {audience: a, member: m, label: L}\n"])
def test_a_missing_malformed_or_duplicate_baseline_raises_by_name(tmp_path, text):
    p = tmp_path / "b.yaml"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(alc.BaselineError):
        alc.load_baseline(p)
    with pytest.raises(alc.BaselineError):
        alc.load_baseline(tmp_path / "absent.yaml")


# ------------------------------------------------------------------ the command, as the job runs it


def _compose_overlay_dir(tmp_path: Path) -> Path:
    """What topaz-seed-cronjob.yaml composes in overlay mode: data files and two enum files only."""
    work = tmp_path / "work" / "policy"
    work.mkdir(parents=True)
    for f in ("users.yaml", "groups.yaml", "asset_grants.yaml", "task_grants.yaml", "ontology_compartments.yaml",
              "capability_grants.yaml", "domain_consumption.yaml", "program_members.yaml",
              "recipient_readers.yaml", "personas.yaml", "domains.yaml"):
        shutil.copy(POLICY / f, work / f)
    return work


def test_the_command_on_the_repos_policy_exits_as_the_validator_alone_does(monkeypatch, capsys):
    want = 2 if vp.validate(POLICY, POLICY, []) else 0
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(POLICY))
    assert rc == want
    assert f"baseline {len(alc.load_baseline())}, new 0, stale 0" in out


def test_default_output_prints_no_member_id_and_the_flag_prints_them(tmp_path, monkeypatch, capsys):
    pd = _pinned(tmp_path)  # a failing policy that is not the repo's own: no baseline comparison
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(pd))
    body = out.split("REPORT", 1)[1]
    assert "failing" in body, "control: this policy has failures to hide"
    for who in (BOB, LIAISON):
        assert who not in body, "a member id reached the default output"
    rc2, out2 = _main(monkeypatch, capsys, "--policy-dir", str(pd), "--audience-members")
    assert rc2 == rc
    assert BOB in out2 and LIAISON in out2, "control: the flag prints the ids"
    rc3, out3 = _main(monkeypatch, capsys, "--policy-dir", str(POLICY))
    assert rc3 == rc
    for who in (BOB, LIAISON):
        assert who not in out3.split("REPORT", 1)[1]


def test_a_foreign_directory_gets_no_baseline_comparison(tmp_path, monkeypatch, capsys):
    pd = _copy(tmp_path)
    _edit(pd / "users.yaml", lambda d: _user(d, LIAISON)["groups"].append("openddil-maintainers"))
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(pd))
    assert "no baseline comparison: this policy directory is not this repository's own" in out
    assert "STALE" not in out and "NEW" not in out
    assert rc == (2 if vp.validate(pd, pd, []) else 0)


def test_the_overlay_composed_directory_says_the_check_did_not_run(tmp_path, monkeypatch, capsys):
    work = _compose_overlay_dir(tmp_path)
    want = 2 if vp.validate(work, work, []) else 0
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(work))
    assert rc == want
    assert f"REPORT the task-audience check did not run: no workflow definitions in {work}" in out
    assert "0 failing" not in out and "failures" not in out.lower().replace("check did not run", "")


def test_a_policy_the_validator_refuses_still_exits_2(tmp_path, monkeypatch, capsys):
    pd = _copy(tmp_path)
    _edit(pd / "task_grants.yaml", lambda d: next(iter(d["audiences"].values())).__setitem__("grant_to", ["nobody@example.invalid"]))
    assert vp.validate(pd, pd, []), "control: this policy is refused by the validator"
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(pd))
    assert rc == 2


def test_a_report_that_raises_is_printed_by_type_and_never_changes_the_exit_code(monkeypatch, capsys):
    want = 2 if vp.validate(POLICY, POLICY, []) else 0

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(alc, "audience_label_report", boom)
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(POLICY))
    assert rc == want
    assert "REPORT the task-audience check could not run: RuntimeError\n" in out
    assert "boom" not in out, "the exception message must not be printed"


CANARY = "CANARY-VALUE-7731"


def _malformed(tmp_path: Path) -> Path:
    """A policy whose users.yaml has a wrong-typed field carrying a recognisable value."""
    pd = _pinned(tmp_path)
    _edit(pd / "users.yaml", lambda d: _user(d, BOB).__setitem__("groups", CANARY))
    return pd


def test_a_malformed_users_file_leaks_no_value_to_a_report_line(tmp_path, monkeypatch, capsys):
    pd = _malformed(tmp_path)
    # control: the report, run on it, does raise, and the parser's own text carries the value
    with pytest.raises(Exception) as ei:
        _run(pd, compare_baseline=False)
    assert CANARY in str(ei.value), "control: the raw error text is what must not be printed"
    # the validator's own verdict stands, and the report does not run on a policy that fails it
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(pd))
    assert rc == (2 if vp.validate(pd, pd, []) else 0)
    lines = [l for l in out.splitlines() if l.startswith("REPORT")]
    assert lines == ["REPORT the task-audience check did not run: the policy did not validate"] or not vp.validate(pd, pd, [])
    assert not any(CANARY in l for l in lines)
    # and when the validator is (wrongly) satisfied and the report itself raises: the type only
    monkeypatch.setattr(vp, "validate", lambda *a, **k: [])
    rc, out = _main(monkeypatch, capsys, "--policy-dir", str(pd))
    assert rc == 0
    rl = [l for l in out.splitlines() if l.startswith("REPORT")]
    assert rl and rl[0].startswith("REPORT the task-audience check could not run: ")
    assert CANARY not in out.split("REPORT", 1)[1]


def test_a_baseline_error_names_a_row_index_and_no_member(tmp_path):
    b = tmp_path / "dup.yaml"
    row = {"audience": "a:ORG", "member": "someone-id-9914", "label": "L"}
    b.write_text(yaml.safe_dump({"failures": [row, row]}), encoding="utf-8")
    with pytest.raises(alc.BaselineError) as ei:
        alc.load_baseline(b)
    assert "someone-id-9914" not in str(ei.value) and "row 1" in str(ei.value)


def test_two_content_kinds_that_seed_one_trigger_both_label_it(tmp_path):
    pd = _pinned(tmp_path)
    kind = next((pd / "overlays").rglob("maintenance-fault-event.yaml"))
    (kind.parent / "second-kind.yaml").write_text(
        yaml.safe_dump({"kind": "second", "domain": "SECOND_DOMAIN", "seeds_workflow": "maintenance_fault"}),
        encoding="utf-8")
    rep = _run(pd)
    assert rep.labels["maint_fault_approval:edge-01"] == ["MAINTENANCE", "SECOND_DOMAIN"]
    # control: with one kind only, one label
    assert _run(_pinned(tmp_path / "again")).labels["maint_fault_approval:edge-01"] == ["MAINTENANCE"]


# ------------------------------------------------------------------ four rules of the walk, each on a pinned tree


def _classify(pd: Path, workflow: str, label: str) -> None:
    _edit(next((pd / "overlays").rglob(f"workflows/{workflow}.yaml")), lambda d: d.__setitem__("classification", label))


def test_a_member_named_directly_in_grant_to_is_checked(tmp_path):
    pd = _pinned(tmp_path)
    who, key = "direct@example.com", "maint_fault_approval:edge-01"
    _edit(pd / "users.yaml", lambda d: _user(d, who))  # in no group: only the grant below reaches this person
    base = _original_baseline(tmp_path)
    assert not _run(pd, baseline=base).new, "control: without the grant nothing is new"
    _edit(pd / "task_grants.yaml", lambda d: d["audiences"][key].setdefault("grant_to", []).append(who))
    rep = _run(pd, baseline=base)
    assert who in rep.members[key]
    assert rep.new == [(key, who, "MAINTENANCE")]


def test_a_workflows_own_classification_is_added_to_the_kinds_label(tmp_path):
    pd = _pinned(tmp_path)
    _classify(pd, "maint_fault_propose", "EXTRA")
    rep = _run(pd)
    key = "maint_fault_approval:edge-01"
    assert rep.labels[key] == ["EXTRA", "MAINTENANCE"]
    assert rep.failed_labels(key, ATLANTIA) == ["EXTRA"], "atlantia holds the kind's label and not the workflow's"
    assert rep.failed_labels(key, BOB) == ["EXTRA", "MAINTENANCE"]
    # a later step of the same case carries it too
    assert rep.labels["maint_supervisor_approval:edge-01"] == ["EXTRA", "MAINTENANCE"]


def test_a_later_workflows_classification_does_not_reach_an_earlier_step(tmp_path):
    pd = _pinned(tmp_path)
    _classify(pd, "maint_release", "LATER")
    earlier = [f"{k}:edge-01" for k in ("maint_fault_approval", "maint_supervisor_approval", "maint_escalation")]
    rep = _run(pd)
    assert {a: rep.labels[a] for a in earlier} == {a: ["MAINTENANCE"] for a in earlier}

    # control: the walk does read maint_release. Once something returns from it, its label arrives.
    _edit(next((pd / "overlays").rglob("decisions/maint_release_chaining.yaml")),
          lambda d: d["rows"].append({**d["rows"][0], "then": "maint_fault_propose"}))
    rep = _run(pd)
    assert {a: rep.labels[a] for a in earlier} == {a: ["LATER", "MAINTENANCE"] for a in earlier}


def test_an_audience_where_no_member_holds_the_cell_is_listed(tmp_path):
    """Nobody can see these tasks. Bob, who lacks the cell, is made the only member of three groups
    HERE, so the result does not depend on who the repo puts in them."""
    pd = _pinned(tmp_path)
    alone = ["maintenance-tier-org", "maint-supervisors-edge-01", "maint-supervisors-edge-02"]

    def only_bob(d):
        for u in d["users"]:
            u["groups"] = [g for g in (u.get("groups") or []) if g not in alone]
        _user(d, BOB)["groups"].extend(alone)

    _edit(pd / "users.yaml", only_bob)
    want = ["maint_escalation:ORG", "maint_fault_approval:ORG",
            "maint_supervisor_approval:edge-01", "maint_supervisor_approval:edge-02"]
    rep = _run(pd)
    assert sorted(rep.no_holder) == want
    assert "REPORT no member holds the cell: " + ", ".join(want) in rep.lines()
    assert any("4 audience(s) with no member holding the cell" in line for line in rep.lines())

    # control: one member who holds the cell takes that audience, and no other, off the list
    _edit(pd / "users.yaml", lambda d: _user(d, ATLANTIA)["groups"].append("maint-supervisors-edge-01"))
    assert sorted(_run(pd).no_holder) == [a for a in want if a != "maint_supervisor_approval:edge-01"]
