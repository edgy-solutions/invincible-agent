"""Each mutant of lock.py must turn the named test red. Run under the real lock, like a suite.

    <any python 3.10+> -I mutants.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = (HERE / "lock.py").read_text(encoding="utf-8")
ISRC = (HERE / "install.py").read_text(encoding="utf-8")
M = [
    ("a later ticket may pass", "            if name >= ticket:\n", "            if True:\n", "Line.test_first_come_first_served"),
    ("a dead waiter stays in line", "            if h is None:\n                try:\n", "            if False:\n                try:\n", "Line.test_a_waiter_that_dies_is_out_of_the_line_at_once"),
    ("a dead holder is not cleared", "        if self.let_go(o[\"ticket\"]):\n            self.say", "        if False:\n            self.say", "Dead.test_a_dead_holder_with_nobody_waiting_is_taken_over_by_the_next"),
    ("the directory id is not compared", ".st_ino == o[\"dir_id\"] else None", ".st_ino else None", "Older.test_a_stale_owner_record_does_not_license_removing_an_older_forms_directory"),
    ("mkdir does not exclude", "            os.mkdir(self.dir)\n        except (FileExistsError", "            os.makedirs(self.dir, exist_ok=True)\n        except (FileExistsError", "Older.test_an_older_forms_directory_is_waited_on_and_never_removed"),
    ("no stop", "rc = p.wait(timeout=stop)", "rc = p.wait()", "Stop.test_the_whole_tree_is_stopped_at_three_times_the_estimate"),
    # Removing _EndJob alone survives, rightly: the job also ends when lock.py exits, just after.
    ("nothing ends the job", "        _EndJob(job, 124)\n", "        _SetJob(job, 9, C.byref(_Extended()), C.sizeof(_Extended()))\n", "Stop.test_nothing_a_run_left_behind_outlives_its_hold"),
    ("a dead holder's run is not ended", "info.Basic.LimitFlags = 0x2000", "info.Basic.LimitFlags = 0x0", "Dead.test_a_dead_holders_run_ends_with_it_and_its_lock_is_taken_over"),
    ("the stop is 10x", "STOP_FACTOR = 3", "STOP_FACTOR = 10", "Stop.test_the_whole_tree_is_stopped_at_three_times_the_estimate"),
    ("the code is lost", "    return rc, stopped\n", "    return 0, stopped\n", "Plain.test_it_runs_passes_the_code_through_and_lets_go"),
    ("withdraw is not seen", "                    return \"withdrawn by request\"", "                    pass", "Line.test_a_withdrawn_ticket_never_runs"),
    ("an event in --what is let in", "if not what or EVENT.search(what):", "if not what:", "Plain.test_refusals_leave_nothing"),
    ("the line before the directory", "            if lock.let_go(ticket):\n                lock.say(a.lane, \"release\", f'{ticket} {ended} {who()} what=\"{what}\"')", "            lock.say(a.lane, \"release\", f'{ticket} {ended} {who()} what=\"{what}\"')\n            if lock.let_go(ticket):\n                pass", "Plain.test_the_release_line_comes_after_the_directory_is_gone"),
    ("no retry on a busy file", "    for _ in range(100):\n", "    for _ in range(0):\n", "Busy"),
    ("a .cmd is not found", "shutil.which(sys.argv[2]) or ", "", "Plain.test_a_cmd_file_can_be_named_plainly"),
    ("held is opened with delete sharing", "0xC0000000, 0x3,", "0xC0000000, 0x7,", "Fix.test_a_live_holders_directory_cannot_be_removed"),
    ("take and release drop pid=", "return f\"pid={os.getpid()} exe=", "return f\"exe=", "Fix.test_take_and_release_carry_pid_exe_ppid_and_what_stays_last"),
    ("the vanished line is skipped", "        t = o[\"ticket\"]\n        if t in self.said_vanished:\n            return\n", "        t = o[\"ticket\"]\n        return\n", "Fix.test_a_vanished_directory_is_logged_once"),
    ("the default base is repo-relative", "Path.home() / \".test-lock\" / \"state\"", "Path(__file__).resolve().parent / \"state\"", "Fix.test_the_default_base_is_machine_wide"),
    ("max-wait is 12 s too long", "start + a.max_wait)", "start + a.max_wait + 12)", "Line.test_max_wait_withdraws"),
]
# Mutants of install.py: (name, old, new, test).
I = [
    ("the old base is not guarded", "os.mkdir(guard)", "guard.mkdir(exist_ok=True)", "Retire.test_retire_refuses_while_the_old_lock_is_held"),
    ("the old queue is not checked", "why = old_queue_live(base / \"pytest.lock.queue\")", "why = \"\"", "Retire.test_retire_refuses_while_the_old_queue_has_a_live_ticket"),
    ("the guard is not removed", "        if made:\n            os.rmdir(guard)", "        if False:\n            os.rmdir(guard)", "Retire.test_the_guard_is_removed_when_the_install_raises"),
    ("IA_LOCK_DIR is ignored", "env = os.environ.get(\"IA_LOCK_DIR\")", "env = None", "Retire.test_retire_honours_ia_lock_dir_over_default_dir"),
    ("the guard is released before the swap", "        install(target, FORWARDER", "        if made:\n            os.rmdir(guard)\n            made = False\n        install(target, FORWARDER", "Retire.test_the_guard_is_held_at_the_moment_of_the_swap"),
    ("the new base's line is not checked", "why = busy(target / \"state\")", "why = \"\"", "Retire.test_install_refuses_while_someone_is_in_line_at_the_new_base"),
    ("a retire skips the new base's line", "why = busy(target / \"state\")", "why = busy(target / \"state\") if old is None else \"\"", "Retire.test_retire_refuses_a_busy_new_base_and_leaves_the_old_file"),
    ("the guard goes after a successful retire", "            made = False\n            print(f\"retired", "            print(f\"retired", "Retire.test_the_guard_remains_after_a_successful_retire"),
    ("an already-retired file is guarded again", "                old = None\n        if old is not None:", "                pass\n        if old is not None:", "Retire.test_retire_again_installs_lock_py_only"),
    ("a missing old base is not made", "            base.mkdir(parents=True, exist_ok=True)\n", "", "Retire.test_retire_makes_a_missing_old_base_and_guards_it"),
]


def main() -> int:
    bad = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        tool, itool = Path(d) / "lock.py", Path(d) / "install.py"
        for f in ("forwarder.py", "README.md"):
            shutil.copyfile(HERE / f, Path(d) / f)
        runs = [("control: unchanged", "", "", "", SRC)] + [(*m, SRC) for m in M] + [(*m, ISRC) for m in I]
        for name, a, b, test, src in runs:
            if a and (src.count(a) != 1 or a == b):  # a mutant that did not apply is a failure
                bad += 1
                print(f"BAD failed to apply (found {src.count(a)}x, changes text: {a != b}) {name}", flush=True)
                continue
            mutated = src.replace(a, b) if a else src
            tool.write_text(mutated if src is SRC else SRC, encoding="utf-8")
            itool.write_text(mutated if src is ISRC else ISRC, encoding="utf-8")
            compile(mutated, "mutant.py", "exec")
            names = [test] if test else sorted({m[3] for m in M + I})
            p = subprocess.run([sys.executable, "-I", str(HERE / "test_lock.py"), *names], capture_output=True,
                               text=True, env={**os.environ, "TEST_LOCK_TOOL": str(tool), "TEST_INSTALL_TOOL": str(itool)}, timeout=300)
            ran = re.search(r"Ran (\d+) test", p.stderr)
            red = bool(re.search(r"^FAILED \(", p.stderr, re.M))
            ok = bool(ran) and int(ran[1]) > 0 and red == bool(test)
            bad += not ok
            print(f"{'ok ' if ok else 'BAD'} {'red  ' if red else 'green'} ran={ran[1] if ran else '-'} {name}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
