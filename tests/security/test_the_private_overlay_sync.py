"""The private-overlay sync (policy/sync/overlay_sync.py) and what the overlay may grant.

One person's `users` row is kept outside the repository because its id is not published; what the
row may grant is declared in policy/users.yaml `private_overlay`. These tests never open a
connection: the subprocess is a stub script, and `topaz_sync.py` is never run. The id used here is
an obviously made-up one, never a real person's.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import importlib.util
import json
import shutil
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
_SYNC = ROOT / "policy" / "sync"
if str(_SYNC) not in sys.path:
    sys.path.insert(0, str(_SYNC))

import audience_label_check as alc  # noqa: E402
import overlay_sync as ov  # noqa: E402

POLICY = ROOT / "policy"
CANARY = "9d1c7e52-3b4a-4f60-8a1d-0c5e7f2b9a64"     # made up; in no policy file
LIAISON = "33333333-3333-4333-8333-333333333333"
DECLARED = yaml.safe_load((POLICY / "users.yaml").read_text(encoding="utf-8"))["private_overlay"]

EDGES = ("edge-01", "edge-02")


def _row(**over) -> dict:
    row = {"id": CANARY, "display_name": "Overlay tester", "groups": list(DECLARED["groups"]),
           "default": dict(DECLARED["default"])}
    row.update(over)
    return row


def _write(tmp_path: Path, doc, name="overlay.yaml", raw: str | None = None) -> Path:
    d = tmp_path / "private"
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_text(raw if raw is not None else yaml.safe_dump(doc), encoding="utf-8", newline="\n")
    return p


def _policy_copy(tmp_path: Path, *, rows: int | None = None, drop_block: bool = False) -> Path:
    dst = tmp_path / "pol" / "policy"
    shutil.copytree(POLICY, dst, ignore=shutil.ignore_patterns("sync", "__pycache__"))
    doc = yaml.safe_load((dst / "users.yaml").read_text(encoding="utf-8"))
    if drop_block:
        doc.pop("private_overlay")
    elif rows is not None:
        doc["private_overlay"]["rows"] = rows
    (dst / "users.yaml").write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8", newline="\n")
    return dst


@pytest.fixture
def scratch(tmp_path):
    """The overlay's own folder (where `_write` puts it). The tool's temporary tree is made BESIDE
    the overlay file, so afterwards this folder must hold nothing but the overlay file."""
    return tmp_path / "private"


def _left_behind(folder: Path) -> list[str]:
    """Anything the tool left beside the overlay: any `overlay-sync-*` folder under the test's tree,
    and any entry of the overlay's folder that is not the overlay file."""
    stray = [p.name for p in folder.parent.rglob("overlay-sync-*")]
    if folder.exists():
        stray += [p.name for p in folder.iterdir() if p.name not in ("overlay.yaml", "nope.yaml")]
    return stray


def _stub(tmp_path: Path, monkeypatch, *, code: int = 0, crash: bool = False, arrows: int = 0) -> Path:
    """A stand-in for topaz_sync.py: records its argv, prints the overlay id (to be masked)."""
    log = tmp_path / "stub-argv.json"
    body = textwrap.dedent(f'''
        import json, sys, yaml
        from pathlib import Path
        argv = sys.argv[1:]
        Path({str(log)!r}).write_text(json.dumps(argv), encoding="utf-8")
        pd = Path(argv[argv.index("--policy-dir") + 1])
        users = yaml.safe_load((pd / "users.yaml").read_text(encoding="utf-8"))["users"]
        for _ in range({arrows}):
            print("\u2192 done")
        print("stub saw", users[-1]["id"])
        print("last line")
        print("stub err", users[-1]["id"], file=sys.stderr)
        {"raise RuntimeError('stub crash ' + users[-1]['id'])" if crash else ""}
        sys.exit({code})
    ''')
    p = tmp_path / "stub_sync.py"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(ov, "TOPAZ_SYNC", p)
    return log


def _no_sync_process(monkeypatch) -> list:
    """Any process but `git` (the tree description) is recorded and refused: the sync must not start."""
    started: list = []
    real = ov.subprocess.Popen

    def guard(cmd, *a, **k):
        if cmd and cmd[0] == "git":
            return real(cmd, *a, **k)
        started.append(cmd)
        raise AssertionError("a subprocess other than git was started")

    monkeypatch.setattr(ov.subprocess, "Popen", guard)
    return started


def _main(capsys, *argv):
    rc = ov.main([str(a) for a in argv])
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def _tree_hash() -> dict[str, str]:
    return {str(p.relative_to(POLICY)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(POLICY.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}


# ------------------------------------------------------------------ the declaration


def test_the_policy_declares_one_row_and_what_it_may_grant():
    assert DECLARED == {"kind": "users", "rows": 1,
                        "groups": ["openddil-maintainers", "maint-approvers-edge-01", "maint-approvers-edge-02"],
                        "default": {"persona": "MECHANIC", "domains": ["MAINTENANCE"]}}


def test_the_declaring_users_file_still_validates_and_loads_as_users():
    from validate_policy import validate
    assert validate(POLICY, POLICY) == []


# ------------------------------------------------------------------ C1: every refusal, no value printed


def _case_missing(tmp_path):
    return tmp_path / "private" / "nope.yaml", None


def _case_not_yaml(tmp_path):
    return _write(tmp_path, None, raw=f"users: [ {{id: {CANARY}\n  - : :\n"), None


def _case_other_top_key(tmp_path):
    return _write(tmp_path, {"users": [_row()], "extra": 1}), None


def _case_two_rows(tmp_path):
    return _write(tmp_path, {"users": [_row(), _row(id="7a1b2c3d-0000-4000-8000-00000000aaaa")]}), None


def _case_extra_field(tmp_path):
    return _write(tmp_path, {"users": [_row(email=CANARY)]}), None


def _case_placeholder(tmp_path):
    return _write(tmp_path, {"users": [_row(id="<PUT-THE-ID-HERE>", display_name=CANARY)]}), None


def _case_not_lowercase(tmp_path):
    return _write(tmp_path, {"users": [_row(id=CANARY.upper())]}), None


def _case_not_a_uuid(tmp_path):
    return _write(tmp_path, {"users": [_row(id=CANARY[:-4])]}), None


def _case_id_in_tree(tmp_path):
    return _write(tmp_path, {"users": [_row(id=LIAISON)]}), None


def _case_duplicate(tmp_path):
    return _write(tmp_path, {"users": [_row(), _row()]}), _policy_copy(tmp_path, rows=2)


def _case_undeclared_group(tmp_path):
    return _write(tmp_path, {"users": [_row(groups=[*DECLARED["groups"], "aviation-stewards"])]}), None


def _case_missing_group(tmp_path):
    return _write(tmp_path, {"users": [_row(groups=DECLARED["groups"][:2])]}), None


def _case_default_differs(tmp_path):
    return _write(tmp_path, {"users": [_row(default={"persona": "DATA_STEWARD", "domains": ["AVIATION"]})]}), None


def _case_in_a_checkout(tmp_path):
    repo = tmp_path / "somerepo"
    (repo / ".git").mkdir(parents=True)
    p = repo / "overlay.yaml"
    p.write_text(yaml.safe_dump({"users": [_row()]}), encoding="utf-8")
    return p, None


def _case_id_as_a_row_field_name(tmp_path):
    return _write(tmp_path, {"users": [{CANARY: None}]}), None


def _case_id_as_a_second_top_level_key(tmp_path):
    return _write(tmp_path, {"users": [_row()], CANARY: 1}), None


def _case_id_under_a_misspelled_field(tmp_path):
    row = _row()
    row["ident"] = row.pop("id")
    return _write(tmp_path, {"users": [row]}), None


def _case_no_declaration(tmp_path):
    return _write(tmp_path, {"users": [_row()]}), _policy_copy(tmp_path, drop_block=True)


_REFUSALS = [_case_missing, _case_not_yaml, _case_other_top_key, _case_two_rows, _case_extra_field,
             _case_placeholder, _case_not_lowercase, _case_not_a_uuid, _case_id_in_tree,
             _case_duplicate, _case_undeclared_group, _case_missing_group, _case_default_differs,
             _case_in_a_checkout, _case_no_declaration, _case_id_as_a_row_field_name,
             _case_id_as_a_second_top_level_key, _case_id_under_a_misspelled_field]


@pytest.mark.parametrize("case", _REFUSALS, ids=lambda c: c.__name__[6:])
def test_each_refusal_exits_2_and_prints_no_id(case, tmp_path, capsys, scratch, monkeypatch):
    overlay, pol = case(tmp_path)
    called = _no_sync_process(monkeypatch)
    rc, out, err = _main(capsys, "--overlay", overlay, "--policy-dir", pol or POLICY, "--check-only")
    assert rc == 2, (out, err)
    assert "REFUSED" in err, err
    text = (out + err).lower()
    assert CANARY not in text and CANARY[:-4] not in text, "the overlay id reached the output"
    if case is _case_id_in_tree:
        assert LIAISON not in text, "a refusal must name the row and field, never a value"
    assert not called, "a refused overlay must start nothing"
    assert _left_behind(scratch) == []


def test_a_field_refusal_names_the_row_and_no_key(tmp_path, capsys):
    overlay = _write(tmp_path, {"users": [{CANARY: None}]})
    rc, out, err = _main(capsys, "--overlay", overlay, "--check-only")
    assert rc == 2 and "row 1: carries a field other than id, display_name, groups, default" in err
    assert CANARY not in (out + err).lower()


def test_the_id_is_registered_once_row_one_first_and_wherever_the_text_holds_it(tmp_path, capsys):
    other = "7a1b2c3d-0000-4000-8000-00000000aaaa"      # a second made-up id, only in a comment
    raw = f"# first seen here: {CANARY.upper()} and {other}\nusers:\n  - id: {CANARY}\n    groups: {DECLARED['groups']}\n" \
          f"    default: {{persona: MECHANIC, domains: [MAINTENANCE]}}\n"
    overlay = _write(tmp_path, None, raw=raw)
    ov._IDS.clear()
    ov.read_overlay(overlay, POLICY)
    assert [i.lower() for i in ov._IDS] == [CANARY, other], ov._IDS
    ov.emit(f"x {CANARY.upper()} y {CANARY} z {other}")
    assert capsys.readouterr().out == "x <overlay user 1> y <overlay user 1> z <overlay user 2>\n"


# ------------------------------------------------------------------ C2-C4: compose, validate, report


def test_a_good_overlay_composes_validates_and_reports_no_failure(tmp_path, capsys, scratch):
    overlay = _write(tmp_path, {"users": [_row()]})
    rc, out, err = _main(capsys, "--overlay", overlay, "--check-only")
    assert rc == 0, (out, err)
    assert "composed policy validates" in out and "overlay rows=1" in out and "mode: check-only" in out
    assert "policy tree:" in out
    assert "0 failing" in out
    assert CANARY not in (out + err).lower()
    assert _left_behind(scratch) == []


def test_with_the_overlay_the_person_acts_on_choice_and_escalation_at_both_edges_and_on_neither_supervisor_audience(tmp_path):
    ov._IDS[:] = [CANARY]
    composed = ov.compose(POLICY, [_row()], tmp_path)
    users = yaml.safe_load((composed / "users.yaml").read_text(encoding="utf-8"))
    assert "private_overlay" not in users, "the composed file must not declare an overlay"
    rep = alc.audience_label_report(composed, composed, compare_baseline=True)
    assert not rep.failures
    for edge in EDGES:
        for kind in ("maint_fault_approval", "maint_escalation"):
            key = f"{kind}:{edge}"
            assert CANARY in rep.members[key], key
            assert rep.failed_labels(key, CANARY) == [], key
        assert CANARY not in rep.members[f"maint_supervisor_approval:{edge}"]
    platform = yaml.safe_load((POLICY / "domains.yaml").read_text(encoding="utf-8"))["platform_domains"]
    assert set(rep.cells[CANARY]) - set(platform) == {"MAINTENANCE"}  # every entitled user holds the platform ones


def test_a_failure_only_the_overlay_brings_is_listed_as_new(tmp_path, capsys):
    """The composed tree is not the repo's own policy, so the check would not compare it with the
    baseline unless the tool asked. The person here is in the approver groups, but the copy's
    declaration gives them an AVIATION cell in place of the MAINTENANCE one. (Only dropping the
    group would not do: the validator refuses a default cell that no group grants.)"""
    def report(groups: list[str], default: dict, where: str) -> str:
        home = tmp_path / where
        home.mkdir()
        policy = _policy_copy(home)
        doc = yaml.safe_load((policy / "users.yaml").read_text(encoding="utf-8"))
        doc["private_overlay"].update(groups=groups, default=default)
        (policy / "users.yaml").write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8", newline="\n")
        overlay = _write(home, {"users": [_row(groups=groups, default=default)]})
        rc, out, err = _main(capsys, "--overlay", overlay, "--policy-dir", policy, "--check-only")
        assert rc == 0, (out, err)      # report-only: a new failure changes no exit code
        assert "no baseline comparison" not in out, out
        assert CANARY not in (out + err).lower()
        return out

    assert "REPORT NEW" not in report(list(DECLARED["groups"]), dict(DECLARED["default"]), "control")
    swapped = ["aviation-mechanics" if g == "openddil-maintainers" else g for g in DECLARED["groups"]]
    out = report(swapped, {"persona": "MECHANIC", "domains": ["AVIATION"]}, "faulty")
    for edge in EDGES:
        for kind in ("maint_fault_approval", "maint_escalation"):
            assert f"REPORT NEW {kind}:{edge}: 1 member(s) / cell MAINTENANCE" in out, out


def test_the_composed_file_is_the_repos_users_plus_the_rows(tmp_path):
    composed = ov.compose(POLICY, [_row()], tmp_path)
    before = yaml.safe_load((POLICY / "users.yaml").read_text(encoding="utf-8"))
    after = yaml.safe_load((composed / "users.yaml").read_text(encoding="utf-8"))
    assert after["users"][:-1] == before["users"] and [u["id"] for u in after["users"][-1:]] == [CANARY]
    assert after["retired_users"] == before["retired_users"]


# ------------------------------------------------------------------ C5/C6: mode, subprocess, masking


def test_check_only_starts_no_subprocess_and_opens_no_connection(tmp_path, capsys, scratch, monkeypatch):
    started = _no_sync_process(monkeypatch)
    rc, out, err = _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}), "--check-only")
    assert rc == 0 and not started, (out, err)


def test_the_default_is_a_dry_run_and_only_apply_writes(tmp_path, capsys, scratch, monkeypatch):
    log = _stub(tmp_path, monkeypatch)
    overlay = _write(tmp_path, {"users": [_row()]})
    rc, out, err = _main(capsys, "--overlay", overlay, "--topaz-url", "http://topaz.invalid")
    assert rc == 0 and "mode: dry-run" in out, (out, err)
    argv = json.loads(log.read_text(encoding="utf-8"))
    assert "--dry-run" in argv and "--topaz-url" in argv
    log.unlink()
    rc, out, err = _main(capsys, "--overlay", overlay, "--topaz-url", "http://topaz.invalid", "--apply")
    assert rc == 0 and "mode: APPLY" in out, (out, err)
    assert "--dry-run" not in json.loads(log.read_text(encoding="utf-8"))


def test_the_id_is_on_no_command_line_and_in_no_environment_variable(tmp_path, capsys, scratch, monkeypatch):
    log = _stub(tmp_path, monkeypatch)
    seen = {}
    real = ov.subprocess.Popen

    def spy(cmd, **kw):
        seen["cmd"], seen["env"] = list(cmd), kw.get("env")
        return real(cmd, **kw)

    monkeypatch.setattr(ov.subprocess, "Popen", spy)
    _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}))
    assert all(CANARY not in str(a).lower() for a in seen["cmd"])
    import os
    assert all(CANARY not in str(v).lower() for v in (seen["env"] or os.environ).values())
    assert CANARY not in log.read_text(encoding="utf-8").lower()


def test_the_composed_tree_the_sync_reads_is_under_the_overlays_folder(tmp_path, capsys, monkeypatch):
    log = _stub(tmp_path, monkeypatch)
    overlay = _write(tmp_path, {"users": [_row()]})
    rc, out, err = _main(capsys, "--overlay", overlay)
    assert rc == 0, (out, err)
    argv = json.loads(log.read_text(encoding="utf-8"))
    used = Path(argv[argv.index("--policy-dir") + 1]).resolve()
    assert overlay.resolve().parent in used.parents, "the composed tree left the overlay's folder"
    assert used.parent.name.startswith("overlay-sync-")
    assert _left_behind(overlay.parent) == []


def test_the_subprocess_output_is_masked_on_both_streams(tmp_path, capsys, scratch, monkeypatch):
    _stub(tmp_path, monkeypatch)
    rc, out, err = _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}))
    assert rc == 0
    assert "stub saw <overlay user 1>" in out and "stub err <overlay user 1>" in err
    assert CANARY not in (out + err).lower()


def test_a_crashing_subprocess_is_masked_and_its_exit_code_returned(tmp_path, capsys, scratch, monkeypatch):
    _stub(tmp_path, monkeypatch, crash=True)
    rc, out, err = _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}))
    assert rc != 0, "the stub's own crash must come back as its exit code"
    assert "stub crash <overlay user 1>" in err
    assert CANARY not in (out + err).lower()
    assert _left_behind(scratch) == []


@pytest.mark.parametrize("code", [0, 3, 4])
def test_the_syncs_exit_code_is_returned(code, tmp_path, capsys, scratch, monkeypatch):
    _stub(tmp_path, monkeypatch, code=code)
    rc, _out, _err = _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}))
    assert rc == code


def test_a_crash_in_the_tool_is_masked_exits_2_and_leaves_no_temp_tree(tmp_path, capsys, scratch, monkeypatch):
    def boom(_composed):
        raise RuntimeError(f"boom {CANARY}")
    monkeypatch.setattr(ov, "validate_and_report", boom)
    rc, out, err = _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}))
    assert rc == 2
    assert "boom <overlay user 1>" in err and CANARY not in (out + err).lower()
    assert _left_behind(scratch) == [], "the temporary tree survived a crash"


def test_the_temp_tree_is_gone_after_success(tmp_path, capsys, scratch, monkeypatch):
    _stub(tmp_path, monkeypatch)
    _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}))
    assert _left_behind(scratch) == []


def test_an_invalid_composed_policy_exits_2_before_any_sync(tmp_path, capsys, scratch, monkeypatch):
    called = _no_sync_process(monkeypatch)
    import validate_policy
    monkeypatch.setattr(validate_policy, "validate", lambda *a, **k: [f"users.yaml: bad row {CANARY}"])
    rc, out, err = _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}))
    assert rc == 2 and not called
    assert "bad row <overlay user 1>" in err and CANARY not in (out + err).lower()
    assert _left_behind(scratch) == []


def test_the_report_failing_to_run_never_changes_the_exit_code(tmp_path, capsys, scratch, monkeypatch):
    def boom(*a, **k):
        raise ValueError(CANARY)
    monkeypatch.setattr(alc, "audience_label_report", boom)
    rc, out, err = _main(capsys, "--overlay", _write(tmp_path, {"users": [_row()]}), "--check-only")
    assert rc == 0
    assert "did not run: ValueError" in out and CANARY not in (out + err).lower()


def test_the_repos_policy_files_are_byte_identical_afterwards(tmp_path, capsys, scratch, monkeypatch):
    before = _tree_hash()
    assert before, "control: the tree was read"
    _stub(tmp_path, monkeypatch)
    overlay = _write(tmp_path, {"users": [_row()]})
    _main(capsys, "--overlay", overlay, "--check-only")
    _main(capsys, "--overlay", overlay)
    _main(capsys, "--overlay", overlay, "--apply")
    assert _tree_hash() == before


def test_a_stream_that_cannot_encode_a_character_neither_hangs_nor_leaks(tmp_path):
    """On Windows a redirected stdout is cp1252. The tool runs as a real process with that encoding."""
    stub = tmp_path / "stub_sync.py"
    stub.write_text(textwrap.dedent(f'''
        import sys, yaml
        from pathlib import Path
        argv = sys.argv[1:]
        pd = Path(argv[argv.index("--policy-dir") + 1])
        uid = yaml.safe_load((pd / "users.yaml").read_text(encoding="utf-8"))["users"][-1]["id"]
        for _ in range(2000):
            print("\\u2192 done")
        print("saw", uid)
        print("the last line")
    '''), encoding="utf-8")
    overlay = _write(tmp_path, {"users": [_row()]})
    code = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import overlay_sync as ov; "
            "ov.TOPAZ_SYNC = Path(sys.argv[2]); sys.exit(ov.main(sys.argv[3:]))")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    r = subprocess.run([sys.executable, "-c", code, str(_SYNC), str(stub), "--overlay", str(overlay)],
                       capture_output=True, timeout=60, env=env, cwd=str(ROOT))
    out, err = r.stdout.decode("cp1252", errors="replace"), r.stderr.decode("cp1252", errors="replace")
    assert r.returncode == 0, (out[-400:], err[-400:])
    assert out.rstrip().endswith("the last line")
    assert "saw <overlay user 1>" in out and CANARY not in (out + err).lower()
    assert "\\u2192" in out, "the character should arrive escaped, not raise"


# ------------------------------------------------------------------ D: the note in topaz_sync.py


def _topaz_sync(monkeypatch):
    spec = importlib.util.spec_from_file_location("topaz_sync_under_test", _SYNC / "topaz_sync.py")
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, mod)
    spec.loader.exec_module(mod)
    return mod


class _Stop(Exception):
    pass


def _run_topaz_sync_to_the_connection(monkeypatch, capsys, policy_dir: Path):
    """Run topaz_sync.main as far as the connection, which is replaced by a stop: none is opened."""
    ts = _topaz_sync(monkeypatch)

    class NoConnection:
        def __init__(self, *a, **k):
            raise _Stop

    monkeypatch.setattr(ts, "TopazClient", NoConnection)
    monkeypatch.setattr(sys, "argv", ["topaz_sync.py", "--policy-dir", str(policy_dir), "--dry-run"])
    with pytest.raises(_Stop):
        ts.main()
    return capsys.readouterr()


def test_a_declaring_policy_prints_the_note_and_a_composed_one_does_not(tmp_path, monkeypatch, capsys):
    cap = _run_topaz_sync_to_the_connection(monkeypatch, capsys, POLICY)
    assert "private overlay of 1 users row(s)" in cap.err and "overlay_sync.py" in cap.err
    composed = ov.compose(POLICY, [_row()], tmp_path)
    cap = _run_topaz_sync_to_the_connection(monkeypatch, capsys, composed)
    assert "private overlay" not in cap.err


def test_the_note_counts_what_the_policy_declares(tmp_path, monkeypatch):
    ts = _topaz_sync(monkeypatch)
    assert ts.private_overlay_rows(POLICY) == 1
    assert ts.private_overlay_rows(_policy_copy(tmp_path, drop_block=True)) == 0
    assert ts.private_overlay_rows(tmp_path / "nowhere") == 0
