"""Seal scripts/suite_advisory.py by running it as a subprocess on small files."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "suite_advisory.py"


def _run(tmp_path, reds, known, code=1, today=None):
    log = tmp_path / "log.txt"
    log.write_text("".join(f"{r}\n" for r in reds), encoding="utf-8")
    kf = tmp_path / "known.txt"
    kf.write_text(known, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(_SCRIPT), str(log), str(kf), "--exit", str(code),
         *(["--today", today] if today else [])],
        capture_output=True, text=True,
    )


def _section(out, head):
    return out.split(head, 1)[1].split("###", 1)[0]


def test_exact_match_is_known(tmp_path):
    p = _run(tmp_path, ["FAILED tests/x.py::test_a - boom"], "tests/x.py::test_a  # g: c (o)\n")
    assert p.returncode == 0
    assert "`tests/x.py::test_a` - g: c (o)" in _section(p.stdout, "### Known reds")
    assert "none" in _section(p.stdout, "### New reds")


def test_parametrized_matches_bare_entry(tmp_path):
    p = _run(tmp_path, ["FAILED tests/x.py::test_a[1-2] - e"], "tests/x.py::test_a  # g: c (o)\n")
    assert "none" in _section(p.stdout, "### New reds")
    assert "test_a[1-2]" in _section(p.stdout, "### Known reds")


def test_file_level_entry_matches_node(tmp_path):
    p = _run(tmp_path, ["FAILED tests/x.py::test_a"], "tests/x.py  # g: c (o)\n")
    assert "none" in _section(p.stdout, "### New reds")


def test_new_red_warning_names_file(tmp_path):
    p = _run(tmp_path, ["FAILED tests/y.py::test_b - e"], "")
    assert "`tests/y.py::test_b`" in _section(p.stdout, "### New reds")
    assert "::warning file=tests/y.py,title=new red::tests/y.py::test_b" in p.stderr


def test_entry_without_red_is_listed(tmp_path):
    p = _run(tmp_path, [], "tests/x.py::test_a  # g: c (o)\n")
    assert "`tests/x.py::test_a`" in _section(p.stdout, "### Known entries not red")
    assert "::notice title=known red not seen::tests/x.py::test_a" in p.stderr


def test_incomplete_run_line_is_first(tmp_path):
    p = _run(tmp_path, [], "", code=2)
    assert p.stdout.startswith("**The suite did not run to completion (pytest exit 2)")
    assert "::warning" in p.stderr


def test_uncommented_entry_exits_2(tmp_path):
    p = _run(tmp_path, [], "tests/x.py::test_a\n")
    assert p.returncode == 2
    assert p.stderr


def test_control_bare_prefix_does_not_match(tmp_path):
    p = _run(tmp_path, ["FAILED tests/x.py::test_ab - e"], "tests/x.py::test_a  # g: c (o)\n")
    assert "`tests/x.py::test_ab`" in _section(p.stdout, "### New reds")


def test_a_parametrized_id_with_spaces_is_one_whole_red(tmp_path):
    # Two cases sharing a first word are two reds, each printed whole (not cut at the first space).
    p = _run(tmp_path, ["FAILED tests/x.py::test_a[how is it used] - e",
                        "FAILED tests/x.py::test_a[how many] - e"], "")
    new = _section(p.stdout, "### New reds")
    assert "`tests/x.py::test_a[how is it used]`" in new
    assert "`tests/x.py::test_a[how many]`" in new


def test_exit_zero_with_new_reds(tmp_path):
    p = _run(tmp_path, ["ERROR tests/z.py"], "")
    assert p.returncode == 0
    assert "`tests/z.py`" in _section(p.stdout, "### New reds")


def _module():
    spec = importlib.util.spec_from_file_location("suite_advisory_under_test", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cited_fix_reads_only_a_fixed_by_citation():
    cited_fix = _module().cited_fix
    assert cited_fix("fixed by PR 434, delete there") == 434
    assert cited_fix("fixed by #434") == 434
    assert cited_fix("Fixed By pr 12") == 12
    assert cited_fix("see PR 434") is None
    assert cited_fix("") is None


def test_merged_prs_counts_merge_commits_and_squash_subjects_only():
    subjects = ["Merge pull request #434 from org/branch", "Some change (#99)",
                "Revert part of #77 work", "Merge branch 'master' into x"]
    assert _module().merged_prs(subjects) == {434, 99}


_STALE_KNOWN = ("tests/a.py::test_a  # g: broken; fixed by PR 434, delete there (o)\n"
                "tests/b.py::test_b  # g: broken; fixed by PR 444 (o)\n")


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@example.invalid"],
                 ["commit", "-q", "--allow-empty", "-m", "Merge pull request #434 from org/branch"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    return repo


def _main(tmp_path, monkeypatch, capsys, extra):
    repo = _repo(tmp_path)
    log = tmp_path / "log.txt"
    log.write_text("", encoding="utf-8")
    kf = tmp_path / "known.txt"
    kf.write_text(_STALE_KNOWN, encoding="utf-8")
    monkeypatch.chdir(repo)
    rc = _module().main([str(log), str(kf), "--exit", "0", *extra])
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def test_a_known_line_citing_a_merged_pr_is_reported_stale(tmp_path, monkeypatch, capsys):
    rc, out, err = _main(tmp_path, monkeypatch, capsys, ["--merged-ref", "HEAD"])
    assert rc == 0
    sect = _section(out, "### Known entries whose cited fix is merged")
    assert "`tests/a.py::test_a` - PR 434" in sect
    assert "test_b" not in sect
    warns = [ln for ln in err.splitlines() if "title=stale known red" in ln]
    assert len(warns) == 1 and "tests/a.py::test_a" in warns[0]


def test_control_without_merged_ref_the_citation_check_is_off(tmp_path, monkeypatch, capsys):
    rc, out, err = _main(tmp_path, monkeypatch, capsys, [])
    assert rc == 0
    assert "not checked (no --merged-ref)" in out
    assert "stale known red" not in err


def test_an_unreadable_merged_ref_exits_2(tmp_path, monkeypatch, capsys):
    rc, out, err = _main(tmp_path, monkeypatch, capsys, ["--merged-ref", "no-such-ref"])
    assert rc == 2
    assert err.startswith("suite_advisory:")


_RED_A = "FAILED tests/x.py::test_a - boom"
_EXPIRING = "tests/x.py::test_a  # A: x; expires 2026-12-22 (o)\n"
_EXPIRY_HEAD = "### Known entries past their expiry"


def test_an_entry_is_known_through_its_expiry_date(tmp_path):
    p = _run(tmp_path, [_RED_A], _EXPIRING, today="2026-12-22")
    assert p.returncode == 0
    assert "`tests/x.py::test_a`" in _section(p.stdout, "### Known reds")
    assert "none" in _section(p.stdout, "### New reds")
    assert "none" in _section(p.stdout, _EXPIRY_HEAD)
    assert "title=expired known red" not in p.stderr


def test_an_expired_entry_is_new_again_the_next_day(tmp_path):
    p = _run(tmp_path, [_RED_A], _EXPIRING, today="2026-12-23")
    assert p.returncode == 0
    assert "`tests/x.py::test_a`" in _section(p.stdout, "### New reds")
    assert "none" in _section(p.stdout, "### Known reds")
    assert "::warning file=tests/x.py,title=new red::tests/x.py::test_a" in p.stderr
    assert "::warning title=expired known red::tests/x.py::test_a expired 2026-12-22" in p.stderr
    assert "`tests/x.py::test_a` - expired 2026-12-22" in p.stdout.split(_EXPIRY_HEAD, 1)[1]


def test_an_expired_entry_with_no_red_is_listed_as_expired_not_stale(tmp_path):
    p = _run(tmp_path, [], _EXPIRING, today="2026-12-23")
    assert "`tests/x.py::test_a` - expired 2026-12-22" in p.stdout.split(_EXPIRY_HEAD, 1)[1]
    assert "none" in _section(p.stdout, "### Known entries not red")
    assert "title=known red not seen" not in p.stderr


@pytest.mark.parametrize("spelling", [
    "expires 2026-13-40",      # ISO-shaped, not a real date
    "expires 2026/12/22",      # slash date
    "expires 2026-1-5",        # unpadded
    "expires on 2026-12-22",   # a word between
    "Expires soon",            # capitalised, no date
    "expires 2026-12-22; expires 2026-12-29",  # two expiries
    "expires 2026-12-223",     # a digit runs on past the date
    "expires 2026-12-22-01",   # a hyphen runs on past the date
])
def test_a_malformed_expiry_exits_2(tmp_path, spelling):
    p = _run(tmp_path, [], f"tests/x.py::test_a  # A: x; {spelling} (o)\n", today="2026-12-23")
    assert p.returncode == 2
    assert "line 1" in p.stderr


def test_a_capitalised_expires_is_read_as_an_expiry(tmp_path):
    p = _run(tmp_path, [_RED_A], "tests/x.py::test_a  # A: x; Expires 2026-12-22 (o)\n", today="2026-12-23")
    assert p.returncode == 0
    assert "`tests/x.py::test_a`" in _section(p.stdout, "### New reds")
    assert "`tests/x.py::test_a` - expired 2026-12-22" in p.stdout.split(_EXPIRY_HEAD, 1)[1]


def test_without_today_the_expiry_is_read_against_the_real_date(tmp_path):
    # CI never passes --today, so the default must be the real UTC date, not a fixed one.
    red_b = "FAILED tests/x.py::test_b - boom"
    known = ("tests/x.py::test_a  # A: x; expires 2000-01-01 (o)\n"
             "tests/x.py::test_b  # A: x; expires 2999-01-01 (o)\n")
    p = _run(tmp_path, [_RED_A, red_b], known)
    assert p.returncode == 0
    assert "`tests/x.py::test_a`" in _section(p.stdout, "### New reds")
    assert "`tests/x.py::test_b`" in _section(p.stdout, "### Known reds")
    expired = _section(p.stdout, _EXPIRY_HEAD)
    assert "`tests/x.py::test_a` - expired 2000-01-01" in expired
    assert "test_b" not in expired


def test_control_an_entry_without_expiry_never_expires(tmp_path):
    p = _run(tmp_path, [_RED_A], "tests/x.py::test_a  # A: x (o)\n", today="2099-01-01")
    assert "`tests/x.py::test_a`" in _section(p.stdout, "### Known reds")
    assert "none" in _section(p.stdout, "### New reds")
    assert "none" in _section(p.stdout, _EXPIRY_HEAD)


# THE NETWORK-POLICY EXCEPTION TESTS ARE NEVER KNOWN REDS. They exist to red when an exception in
# values-sandbox.yaml outlives its date; a known_reds.txt entry would turn that red into a quiet
# line in the advisory, which is the failure they guard against. #825 recorded three of them as
# known reds until #823 renewed or retired the exceptions; this seal keeps them from coming back.
# The names are typed once, here, and test_the_guarded_names_are_the_modules_own_tests reds on a
# rename, so a renamed test cannot slip out from under the seal.
_NETPOL_TESTS = (
    ("tests/test_networkpolicy_admits_the_allowlist_by_component.py",
     "test_THE_EXCEPTION_GRANT_EXPIRES_WITH_THE_EXCEPTION"),
    ("tests/test_networkpolicy_direct_callers_join.py",
     "test_EVERY_ENTRY_HAS_VIA_AND_AN_UNEXPIRED_EXPIRES"),
    ("tests/test_substrate_allowlist_exceptions_expire.py",
     "test_THE_EXCEPTION_HAS_NOT_OUTLIVED_ITS_BACKSTOP"),
)
NAMES = tuple(name for _, name in _NETPOL_TESTS)


def network_policy_known_reds(known):
    """Entries that would hide a network-policy exception test: any entry naming one, and any entry
    the advisory's own matcher applies to one (a file- or class-level prefix, or a parametrized id)."""
    m = _module()
    ids = [f"{path}::{name}" for path, name in _NETPOL_TESTS]
    return [e for e in known
            if any(n in e for n in NAMES)
            or any(m.matches(i, e) or e.startswith(i + "[") for i in ids)]


def test_the_guarded_names_are_the_modules_own_tests():
    import ast
    root = _SCRIPT.parent.parent
    for path, name in _NETPOL_TESTS:
        tree = ast.parse((root / path).read_text(encoding="utf-8"))
        defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        assert name in defined, f"{name} is no longer defined in {path}; update _NETPOL_TESTS"


@pytest.mark.parametrize("list_name", ["known_reds.txt", "known_reds_windows.txt"])
def test_no_network_policy_exception_test_is_a_known_red(list_name):
    """Both lists: CI reads the first, and a run on Windows reads the two joined."""
    known = _module().parse_known((_SCRIPT.parent.parent / "tests" / list_name).read_text(encoding="utf-8"))
    assert known, f"tests/{list_name} parsed to nothing; the seal below would pass on an empty read"
    assert network_policy_known_reds(known) == []


def test_control_a_network_policy_known_red_is_found(tmp_path):
    entry = ("tests/test_substrate_allowlist_exceptions_expire.py::"
             "test_THE_EXCEPTION_HAS_NOT_OUTLIVED_ITS_BACKSTOP[presentation-agent]")
    kf = tmp_path / "known.txt"
    kf.write_text(f"{entry}  # D: an exception past its backstop; expires 2026-12-22 (lane 01)\n"
                  "tests/x.py::test_a  # A: x (o)\n", encoding="utf-8")
    assert network_policy_known_reds(_module().parse_known(kf.read_text(encoding="utf-8"))) == [entry]


def test_control_a_file_level_entry_is_found(tmp_path):
    kf = tmp_path / "known.txt"
    kf.write_text("tests/test_networkpolicy_direct_callers_join.py  # D: whole file (o)\n", encoding="utf-8")
    assert network_policy_known_reds(_module().parse_known(kf.read_text(encoding="utf-8"))) == [
        "tests/test_networkpolicy_direct_callers_join.py"]
