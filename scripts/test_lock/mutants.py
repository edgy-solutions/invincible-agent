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
# (platform, name, old, new, test). platform: "both", "windows" or "linux"; only this system's run.
# Left out, because no test can see it: the kernel lock freed before the record is marked; and, on
# Linux, shutil.which removed (starting a command searches PATH there anyway).
M = [
    ("both", "a later ticket may pass", "            if name >= ticket:\n", "            if True:\n", "Line.test_first_come_first_served"),
    ("both", "a dead waiter stays in line", "            if h is None:\n                try:\n", "            if False:\n                try:\n", "Line.test_a_waiter_that_dies_is_out_of_the_line_at_once"),
    ("both", "a dead holder is not cleared", "                if self.holder():  # its holder is dead\n", "                if False:\n", "Dead.test_a_dead_holders_run_ends_with_it_and_its_lock_is_taken_over"),
    ("windows", "the directory id is not compared", "return o if self.mark_id() == o[\"dir_id\"] else None", "return o if self.mark_id() else None", "Older.test_a_stale_owner_record_does_not_license_removing_an_older_forms_directory"),
    ("linux", "the lock file id is not compared", "return o if self.mark_id() == o[\"dir_id\"] else None", "return o if self.mark_id() else None", "Kernel.test_K1_a_mark_removed_under_a_live_holder_does_not_let_the_next_in"),
    ("windows", "an empty directory is taken over", "                    if not (self.dir / \"held\").exists():\n                        raise _No\n                    try:\n                        steady((self.dir / \"held\").unlink)\n", "                    try:\n                        steady(lambda: (self.dir / \"held\").unlink(missing_ok=True))\n", "Kernel.test_K3_a_directory_with_held_is_taken_over_and_an_empty_one_is_not"),
    ("windows", "kernel_try does not lock", "            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)\n", "            pass\n", "Kernel.test_K8_a_second_process_at_kernel_try_gets_none_until_the_first_frees_or_dies"),
    ("linux", "kernel_try does not lock", "            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n", "            pass\n", "Kernel.test_K8_a_second_process_at_kernel_try_gets_none_until_the_first_frees_or_dies"),
    ("both", "the live owner record is not consulted", "                if h not in (None, -1):  # an older lock.py still running, or the mark was removed\n", "                if False:\n", "Kernel.test_K2_an_owner_record_naming_a_live_process_excludes_without_the_kernel_lock"),
    ("linux", "the lock file inode is not compared", "        if (a.st_ino, a.st_dev) != (b.st_ino, b.st_dev):  # replaced between open and lock\n", "        if False:\n", "Kernel.test_K9_a_lock_file_replaced_between_open_and_lock_is_not_a_lock"),
    ("windows", "no stop", "rc = p.wait(timeout=stop)", "rc = p.wait()", "Stop.test_the_whole_tree_is_stopped_at_three_times_the_estimate"),
    ("linux", "no stop", "rc = p.wait(stop)", "rc = p.wait()", "Stop.test_the_whole_tree_is_stopped_at_three_times_the_estimate"),
    # Removing _EndJob alone survives, rightly: the job also ends when lock.py exits, just after.
    ("windows", "nothing ends the job", "        _EndJob(job, 124)\n", "        _SetJob(job, 9, C.byref(_Extended()), C.sizeof(_Extended()))\n", "Stop.test_nothing_a_run_left_behind_outlives_its_hold"),
    ("linux", "end_tree does nothing", "        quiet, end = 0, time.monotonic() + 30\n", "        return\n        quiet, end = 0, time.monotonic() + 30\n", "Stop.test_nothing_a_run_left_behind_outlives_its_hold"),
    ("windows", "a dead holder's run is not ended", "info.Basic.LimitFlags = 0x2000", "info.Basic.LimitFlags = 0x0", "Dead.test_a_dead_holders_run_ends_with_it_and_its_lock_is_taken_over"),
    ("linux", "the gate has no death signal", "        prctl(PR_SET_PDEATHSIG, int(signal.SIGTERM))\n", "        pass\n", "Dead.test_a_dead_holders_run_ends_with_it_and_its_lock_is_taken_over"),
    ("linux", "the gate is no subreaper", "        prctl(PR_SET_CHILD_SUBREAPER, 1)\n        prctl(PR_SET_PDEATHSIG", "        pass\n        prctl(PR_SET_PDEATHSIG", "Kernel.test_K6_a_double_forked_grandchild_does_not_outlive_the_run"),
    ("linux", "the gate gets no lock fd", "pass_fds=(fd,))", "pass_fds=())", "Kernel.test_K7_the_command_does_not_hold_the_lock_fd_but_its_gate_does"),
    ("linux", "a name that is not UTF-8 hides a process", "                    st = stat_fields(name)\n", "                    Path(f\"/proc/{name}/stat\").read_text(encoding=\"utf-8\")\n                    st = stat_fields(name)\n", "Kernel.test_K10_a_process_whose_name_is_not_utf8_does_not_outlive_the_run"),
    ("linux", "a name that is not UTF-8 raises", "            f = stat_fields(pid)\n", "            f = stat_fields(pid)\n            Path(f\"/proc/{pid}/stat\").read_text(encoding=\"utf-8\")\n", "Kernel.test_K11_a_ticket_whose_pid_now_has_a_name_that_is_not_utf8_stops_nobody"),
    ("both", "in_use does not ask the kernel lock", "            if fd is None:\n                return True\n            kernel_free(fd)\n            return False", "            if fd is not None:\n                kernel_free(fd)\n            return False", "Kernel.test_K12_a_kernel_lock_with_no_record_and_no_mark_is_refused_and_shown"),
    ("both", "a take goes on without the kernel lock", "        if fd is None:\n            return False\n        made = tmp = None", "        if fd is None:\n            fd = os.open(os.devnull, os.O_RDWR)\n        made = tmp = None", "Kernel.test_K12_a_kernel_lock_with_no_record_and_no_mark_is_refused_and_shown"),
    ("both", "an unreadable process refuses for ever", "                if h not in (None, -1):  # an older", "                if h is not None:  # an older", "Kernel.test_K13_a_record_whose_process_cannot_be_read_does_not_refuse_for_ever"),
    ("linux", "a released record still names a holder", "            if o.get(\"released\"):\n                return None\n            return o if", "            return o if", "Plain.test_it_runs_passes_the_code_through_and_lets_go"),
    ("windows", "a failed take leaves its directory", "                if made:\n                    self._drop_held()\n", "                if False:\n                    self._drop_held()\n", "Kernel.test_K14_a_take_that_fails_part_way_leaves_nothing_held"),
    ("both", "a failed take keeps the kernel lock", "            kernel_free(fd)\n            if isinstance(e, _No):\n", "            if isinstance(e, _No):\n", "Kernel.test_K14_a_take_that_fails_part_way_leaves_nothing_held"),
    ("both", "the kernel lock is freed at the take", "        self.fd = fd\n        return True", "        kernel_free(fd)\n        return True", "Kernel.test_K15_the_kernel_lock_is_held_for_the_whole_run"),
    ("both", "a take skips the short mutex", "        with self.short():\n            return self._try_take(lane, ticket)", "        return self._try_take(lane, ticket)", "Kernel.test_K16_a_take_waits_for_the_short_mutex"),
    ("both", "the stop is 10x", "STOP_FACTOR = 3", "STOP_FACTOR = 10", "Stop.test_the_whole_tree_is_stopped_at_three_times_the_estimate"),
    ("both", "the code is lost", "        rc, stopped = execute(a.cmd, stop, lock.fd)\n", "        rc, stopped = execute(a.cmd, stop, lock.fd)\n        rc = 0\n", "Plain.test_it_runs_passes_the_code_through_and_lets_go"),
    ("both", "withdraw is not seen", "                    return \"withdrawn by request\"", "                    pass", "Line.test_a_withdrawn_ticket_never_runs"),
    ("both", "an event in --what is let in", "if not what or EVENT.search(what):", "if not what:", "Plain.test_refusals_leave_nothing"),
    ("both", "the line before the mark", "            if not self._let_go(ticket):\n                return False\n            try:\n                line = self.note(lane, \"release\", f\"{ticket} {rest}\")\n            except OSError as e:\n                lost = e\n", "            try:\n                line = self.note(lane, \"release\", f\"{ticket} {rest}\")\n            except OSError as e:\n                lost = e\n            if not self._let_go(ticket):\n                return False\n", "Plain.test_the_release_line_comes_after_the_directory_is_gone"),
    ("both", "the release line outside the mutex", "            try:\n                line = self.note(lane, \"release\", f\"{ticket} {rest}\")\n            except OSError as e:\n                lost = e\n", "        try:\n            line = self.note(lane, \"release\", f\"{ticket} {rest}\")\n        except OSError as e:\n            lost = e\n", "Line.test_the_next_take_line_never_comes_before_the_release_line"),
    ("both", "a lost release line raises", "            except OSError as e:\n                lost = e\n", "            except KeyError as e:\n                lost = e\n", "Line.test_a_release_that_cannot_be_logged_still_lets_go_and_keeps_the_exit_code"),
    ("windows", "no retry on a busy file", "    for _ in range(100):\n", "    for _ in range(0):\n", "Busy"),
    ("windows", "a .cmd is not found", "shutil.which(sys.argv[2]) or ", "", "Plain.test_a_cmd_file_can_be_named_plainly"),
    ("windows", "held is opened with delete sharing", "0xC0000000, 0x3,", "0xC0000000, 0x7,", "Fix.test_a_live_holders_directory_cannot_be_removed"),
    ("both", "take and release drop pid=", "return f\"pid={os.getpid()} exe=", "return f\"exe=", "Fix.test_take_and_release_carry_pid_exe_ppid_and_what_stays_last"),
    ("both", "the vanished line is skipped", "        t = o[\"ticket\"]\n        if t in self.said_vanished:\n            return\n", "        t = o[\"ticket\"]\n        return\n", "Kernel.test_K1_a_mark_removed_under_a_live_holder_does_not_let_the_next_in"),
    ("both", "the default base is repo-relative", "Path.home() / \".test-lock\" / \"state\"", "Path(__file__).resolve().parent / \"state\"", "Fix.test_the_default_base_is_machine_wide"),
    ("both", "max-wait is 12 s too long", "start + a.max_wait)", "start + a.max_wait + 12)", "Line.test_max_wait_withdraws"),
]
# Mutants of install.py: (platform, name, old, new, test).
I = [
    ("both", "the old base is not guarded", "os.mkdir(guard)", "guard.mkdir(exist_ok=True)", "Retire.test_retire_refuses_while_the_old_lock_is_held"),
    ("both", "the old queue is not checked", "why = old_queue_live(base / \"pytest.lock.queue\")", "why = \"\"", "Retire.test_retire_refuses_while_the_old_queue_has_a_live_ticket"),
    ("both", "the guard is not removed", "        if made:\n            os.rmdir(guard)", "        if False:\n            os.rmdir(guard)", "Retire.test_the_guard_is_removed_when_the_install_raises"),
    ("both", "IA_LOCK_DIR is ignored", "env = os.environ.get(\"IA_LOCK_DIR\")", "env = None", "Retire.test_retire_honours_ia_lock_dir_over_default_dir"),
    ("both", "the guard is released before the swap", "        install(target, FORWARDER", "        if made:\n            os.rmdir(guard)\n            made = False\n        install(target, FORWARDER", "Retire.test_the_guard_is_held_at_the_moment_of_the_swap"),
    ("both", "the new base's line is not checked", "why = busy(target / \"state\")", "why = \"\"", "Retire.test_install_refuses_while_someone_is_in_line_at_the_new_base"),
    ("both", "a retire skips the new base's line", "why = busy(target / \"state\")", "why = busy(target / \"state\") if old is None else \"\"", "Retire.test_retire_refuses_a_busy_new_base_and_leaves_the_old_file"),
    ("both", "the guard goes after a successful retire", "            made = False\n            print(f\"retired", "            print(f\"retired", "Retire.test_the_guard_remains_after_a_successful_retire"),
    ("both", "an already-retired file is guarded again", "                old = None\n        if old is not None:", "                pass\n        if old is not None:", "Retire.test_retire_again_installs_lock_py_only"),
    ("both", "a missing old base is not made", "            base.mkdir(parents=True, exist_ok=True)\n", "", "Retire.test_retire_makes_a_missing_old_base_and_guards_it"),
    ("linux", "a live holder does not refuse an install", "        if h is not None:\n            return f\"held by", "        if False:\n            return f\"held by", "Fix.test_install_copies_and_refuses_while_held"),
]


def main() -> int:
    bad = 0
    here = "windows" if os.name == "nt" else "linux"
    mine = [m[1:] for m in M if m[0] in ("both", here)]
    imine = [m[1:] for m in I if m[0] in ("both", here)]
    print(f"{len(M) + len(I) - len(mine) - len(imine)} mutants left out: not for this system ({here})", flush=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        tool, itool = Path(d) / "lock.py", Path(d) / "install.py"
        for f in ("forwarder.py", "README.md"):
            shutil.copyfile(HERE / f, Path(d) / f)
        runs = [("control: unchanged", "", "", "", SRC)] + [(*m, SRC) for m in mine] + [(*m, ISRC) for m in imine]
        for name, a, b, test, src in runs:
            if a and (src.count(a) != 1 or a == b):  # a mutant that did not apply is a failure
                bad += 1
                print(f"BAD failed to apply (found {src.count(a)}x, changes text: {a != b}) {name}", flush=True)
                continue
            mutated = src.replace(a, b) if a else src
            tool.write_text(mutated if src is SRC else SRC, encoding="utf-8")
            itool.write_text(mutated if src is ISRC else ISRC, encoding="utf-8")
            compile(mutated, "mutant.py", "exec")
            names = [test] if test else sorted({m[3] for m in mine + imine})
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
