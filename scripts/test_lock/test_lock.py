"""Tests for lock.py, on a scratch directory: they never touch the fleet's real lock.

    <any python 3.10+> -I test_lock.py
Run it under the real lock like any other suite (about 2 minutes). Nothing here kills a process
from outside: a holder or waiter that must die ends itself. Windows and Linux; the Linux side
runs only in CI (the `test lock` workflow), and only "Windows only" tests may skip there.
"""
import importlib.util
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

WINDOWS = os.name == "nt"
if not WINDOWS:
    import fcntl
windows_only = unittest.skipUnless(WINDOWS, "Windows only")
linux_only = unittest.skipIf(WINDOWS, "Linux only")

HERE = Path(__file__).resolve().parent
TOOL = Path(os.environ.get("TEST_LOCK_TOOL", HERE / "lock.py"))
PY = sys.executable
LINE = re.compile(
    r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ (?P<lane>\S+/\S+) "
    r"(?:(?P<verb>waits|take) (?P<t>\d{20}-\d+) expect=\d+s stop=\d+s (?:ahead|waited)=\d+s?"
    r"(?: pid=\d+ exe=\S+ ppid=(?:\d+|\?))? what=\"[^\"]+\""
    r"|(?P<verb4>vanished) (?P<t4>\d{20}-\d+) holder_pid=\d+ seen_by=\d+ what=\"[^\"]+\""
    r"|(?P<verb2>release) (?P<t2>\d{20}-\d+) rc=\S+ .*(?:what|why)=\"[^\"]+\""
    r"|(?P<verb3>withdraws) (?P<t3>\d{20}-\d+) why=\"[^\"]+\")$")

# Runs lock.py in this process and ends this process by itself, `secs` after start.
DIE = ("import os,runpy,sys,threading\n"
       "secs=float(sys.argv[1]); sys.argv=sys.argv[2:]\n"
       "t=threading.Timer(secs, lambda: os._exit(9)); t.daemon=True; t.start()\n"
       "runpy.run_path(sys.argv[0], run_name='__main__')\n")

# Runs lock.py in this process and, once the lock is taken, lets go of the `held` handle (Windows):
# the command can then remove the directory under its own holder, as happened on 12-08 to 12-11.
DROP = ("import runpy,sys\n"
        "ns=runpy.run_path(sys.argv[1])\n"
        "L=ns['Lock']; old=L._try_take\n"
        "def t(self,lane,ticket):\n"
        "    r=old(self,lane,ticket)\n"
        "    if r:\n"
        "        ns['close_process'](self.held); self.held=None\n"
        "    return r\n"
        "L._try_take=t; sys.argv=sys.argv[1:]; ns['main']()\n")


# Runs lock.py in this process and cannot log its release, as with a full disk.
FULL = ("import runpy,sys\n"
        "ns=runpy.run_path(sys.argv[1])\n"
        "L=ns['Lock']; old=L.note\n"
        "def note(self,lane,verb,rest):\n"
        "    if verb=='release': raise OSError('no space')\n"
        "    return old(self,lane,verb,rest)\n"
        "L.note=note; sys.argv=sys.argv[1:]; sys.exit(ns['main']())\n")

# Runs lock.py in this process and takes 2 s to log its release, as on a busy machine.
SLOW = ("import runpy,sys,time\n"
        "ns=runpy.run_path(sys.argv[1])\n"
        "L=ns['Lock']; old=L.note\n"
        "def note(self,lane,verb,rest):\n"
        "    if verb=='release': time.sleep(2)\n"
        "    return old(self,lane,verb,rest)\n"
        "L.note=note; sys.argv=sys.argv[1:]; sys.exit(ns['main']())\n")


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.d = Path(self._tmp.name)
        self.lock, self.log = self.d / "pytest.lock", self.d / "pytest.lock.log"
        self.kernel = self.d / ("pytest.lock.kernel" if WINDOWS else "linux.lock")
        self.procs = []
        self._out = None

    def hold_outside(self):
        """Somebody outside this tool holds it: Windows an older form's directory, Linux a bare flock."""
        if WINDOWS:
            os.mkdir(self.lock)
        else:
            self._out = os.open(self.d / "linux.lock", os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(self._out, fcntl.LOCK_EX)

    def release_outside(self):
        if WINDOWS:
            os.rmdir(self.lock)
        elif self._out is not None:
            os.close(self._out)
            self._out = None

    def status(self):
        return subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "status"],
                              capture_output=True, text=True).stdout

    def assertFree(self):
        self.assertTrue(self.status().startswith("FREE"), self.status())
        if WINDOWS:
            self.assertFalse(self.lock.exists())

    def tearDown(self):
        if self._out is not None:
            os.close(self._out)
        for t in (self.d / "pytest.lock.queue").glob("*.json"):
            t.unlink(missing_ok=True)  # a waiter left behind by a failed test withdraws
        for p in self.procs:
            p.wait(timeout=60)
        self._tmp.cleanup()

    def argv(self, lane, code, expect="20s", what="a test", extra=()):
        return [str(TOOL), "--dir", str(self.d), "run", "--lane", f"repo/lane/{lane}", "--what", what,
                "--expect", expect, *extra, "--", PY, "-I", "-c", code]

    def start(self, lane, code, *, die=None, drop=False, slow=False, full=False, **kw):
        head = ([PY, "-I", "-c", DIE, str(die)] if die else [PY, "-I", "-c", DROP] if drop else
                [PY, "-I", "-c", SLOW] if slow else [PY, "-I", "-c", FULL] if full else [PY, "-I"])
        p = subprocess.Popen(head + self.argv(lane, code, **kw), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        return p

    def events(self):
        out = []
        for line in self.log.read_text().splitlines() if self.log.exists() else []:
            m = LINE.match(line)
            self.assertTrue(m, f"not the one format: {line}")
            out.append((m["lane"].rpartition("/")[2], m["verb"] or m["verb2"] or m["verb3"] or m["verb4"], line))
        return out

    def seq(self, *verbs):
        return [(a, v) for a, v, _ in self.events() if v in verbs]

    def until(self, fn, secs=20):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if fn():
                return
            time.sleep(0.05)
        self.fail("did not happen in time; log:\n" + (self.log.read_text() if self.log.exists() else ""))

    def saw(self, lane, verb):
        return lambda: (lane, verb) in self.seq(verb)

    def end(self, p):
        out, _ = p.communicate(timeout=60)
        return p.returncode, out


class Plain(Case):
    def test_it_runs_passes_the_code_through_and_lets_go(self):
        rc, _ = self.end(self.start("a", "raise SystemExit(7)"))
        self.assertEqual(rc, 7)
        self.assertEqual(self.seq("waits", "take", "release", "withdraws"),
                         [("a", "waits"), ("a", "take"), ("a", "release")])
        self.assertIn("rc=7 ", self.events()[-1][2])
        self.assertFree()
        self.assertEqual(list((self.d / "pytest.lock.queue").iterdir()), [])

    def test_the_lock_is_held_while_the_command_runs(self):
        code = (f"import subprocess,sys\n"
                f"p=subprocess.run([sys.executable,'-I',{str(TOOL)!r},'--dir',{str(self.d)!r},'status'],"
                "capture_output=True,text=True)\n"
                "sys.exit(0 if p.stdout.startswith('HELD by repo/lane/a') else 3)")
        rc, out = self.end(self.start("a", code))
        self.assertEqual(rc, 0, out)

    def test_the_release_line_comes_after_the_directory_is_gone(self):
        code = ("import runpy,sys\n"
                "ns=runpy.run_path(sys.argv[1])\n"
                "L=ns['Lock']; old=L.note; seen=[]\n"
                "def note(self,lane,verb,rest):\n"
                "    seen.append((verb,self.dir.exists() if ns['WINDOWS'] else bool(self.holder()))); return old(self,lane,verb,rest)\n"
                "L.note=note; sys.argv=sys.argv[1:]; ns['main']()\n"
                "print('SEEN',seen)\n")
        out = subprocess.run([PY, "-I", "-c", code, *self.argv("a", "pass")], capture_output=True, text=True).stdout
        self.assertIn("SEEN [('waits', False), ('take', True), ('release', False)]", out)

    def test_a_command_that_cannot_start_lets_go(self):
        p = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "run", "--lane", "r/l", "--what", "x",
                            "--expect", "5s", "--", "no-such-program-here"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 127)
        self.assertFree()

    def named_plainly(self):
        p = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "run", "--lane", "r/l", "--what", "x",
                            "--expect", "5s", "--", "tool"], capture_output=True,
                           env={**os.environ, "PATH": f"{self.d}{os.pathsep}{os.environ['PATH']}"})
        self.assertEqual(p.returncode, 6)

    @windows_only
    def test_a_cmd_file_can_be_named_plainly(self):
        (self.d / "tool.cmd").write_text("@exit /b 6\n")
        self.named_plainly()

    @linux_only
    def test_a_script_can_be_named_plainly(self):
        (self.d / "tool").write_text("#!/bin/sh\nexit 6\n")
        os.chmod(self.d / "tool", 0o755)
        self.named_plainly()

    def test_refusals_leave_nothing(self):
        for a in (["--lane", "lane01"], ["--what", ""], ["--what", "behind invincible-agent/lane/saf release"],
                  ["--what", "behind RELEASE lane01"], ["--expect", "0m"], ["--expect", "5"]):
            base = {"--lane": "r/lane/a", "--what": "x", "--expect": "5s", a[0]: a[1]}
            p = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "run",
                                *[x for kv in base.items() for x in kv], "--", PY, "-c", "pass"],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 2, a)
        self.assertFalse(self.log.exists())
        for missing in ("--lane", "--what", "--expect"):
            base = {"--lane": "r/lane/a", "--what": "x", "--expect": "5s"}
            del base[missing]
            p = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "run",
                                *[x for kv in base.items() for x in kv], "--", PY, "-c", "pass"], capture_output=True)
            self.assertEqual(p.returncode, 2, missing)
        self.assertFalse(self.log.exists())

    def test_an_older_release_pattern_still_matches_and_a_waits_line_never_does(self):
        self.end(self.start("a", "pass", what="several files; one run"))
        lines = {v: line for _, v, line in self.events()}
        self.assertIn("repo/lane/a release", lines["release"])
        self.assertNotIn("release", lines["waits"])


class Line(Case):
    def test_first_come_first_served(self):
        first = self.start("a", "import time; time.sleep(4)")
        self.until(self.saw("a", "take"))
        rest = []
        for lane in "bcdefgh":
            rest.append(self.start(lane, "pass"))
            self.until(self.saw(lane, "waits"))
        for p in [first, *rest]:
            self.assertEqual(self.end(p)[0], 0)
        self.assertEqual([a for a, _ in self.seq("take")], list("abcdefgh"))
        self.assertEqual([x for x in self.seq("take", "release")],
                         [(a, v) for a in "abcdefgh" for v in ("take", "release")])

    def test_the_next_take_line_never_comes_before_the_release_line(self):
        a = self.start("a", "import time; time.sleep(3)", slow=True)
        self.until(self.saw("a", "take"))
        b = self.start("b", "pass")
        self.assertEqual([self.end(a)[0], self.end(b)[0]], [0, 0])
        self.assertEqual(self.seq("take", "release"), [(x, v) for x in "ab" for v in ("take", "release")])

    def test_a_release_that_cannot_be_logged_still_lets_go_and_keeps_the_exit_code(self):
        a = self.start("a", "import sys,time; time.sleep(3); sys.exit(5)", full=True)
        self.until(self.saw("a", "take"))
        b = self.start("b", "pass")
        rc, out = self.end(a)
        self.assertEqual(rc, 5, out)
        self.assertIn("could not be logged: no space", out)
        self.assertEqual(self.end(b)[0], 0)
        self.assertEqual(self.seq("take", "release"), [("a", "take"), ("b", "take"), ("b", "release")])
        self.assertFree()

    def test_eight_at_once_never_overlap(self):
        guard = str(self.d / "guard")
        code = (f"import os,time\nfd=os.open({guard!r}, os.O_CREAT|os.O_EXCL)\ntime.sleep(0.2)\n"
                f"os.close(fd)\nos.unlink({guard!r})")
        ps = [self.start(f"n{i}", code) for i in range(8)]
        self.assertEqual([self.end(p)[0] for p in ps], [0] * 8)
        v = [x for _, x in self.seq("take", "release")]
        self.assertEqual(v, ["take", "release"] * 8)

    def test_a_waiter_that_dies_is_out_of_the_line_at_once(self):
        a = self.start("a", "import time; time.sleep(6)")
        self.until(self.saw("a", "take"))
        b = self.start("b", "pass", die=3)
        self.until(self.saw("b", "waits"))
        c = self.start("c", "pass")
        self.until(self.saw("c", "waits"))
        self.end(a)
        self.assertEqual(self.end(b)[0], 9)
        self.assertEqual(self.end(c)[0], 0)
        self.assertIn(("b", "withdraws"), self.seq("withdraws"))
        self.assertEqual([x for x, _ in self.seq("take")], ["a", "c"])

    def test_a_withdrawn_ticket_never_runs(self):
        marker = self.d / "ran"
        a = self.start("a", "import time; time.sleep(4)")
        self.until(self.saw("a", "take"))
        b = self.start("b", f"open({str(marker)!r},'w')")
        self.until(self.saw("b", "waits"))
        ticket = [line.split()[3] for x, v, line in self.events() if (x, v) == ("b", "waits")][0]
        w = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "withdraw", ticket])
        self.assertEqual(w.returncode, 0)
        t = time.monotonic()
        self.assertEqual(self.end(b)[0], 75)
        self.assertLess(time.monotonic() - t, 2)
        self.end(a)
        self.assertFalse(marker.exists())
        bad = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "withdraw", ticket], capture_output=True)
        self.assertEqual(bad.returncode, 2)

    def test_max_wait_withdraws(self):
        self.hold_outside()
        t = time.monotonic()
        rc, _ = self.end(self.start("b", "pass", extra=("--max-wait", "2s")))
        self.assertEqual(rc, 75)
        self.assertLess(time.monotonic() - t, 8)
        self.assertEqual(self.seq("take", "withdraws"), [("b", "withdraws")])
        self.assertTrue(self.status().startswith("HELD"))


class Dead(Case):
    def test_a_dead_holders_run_ends_with_it_and_its_lock_is_taken_over(self):
        marker = self.d / "outlived"
        a = self.start("a", f"import time; time.sleep(8); open({str(marker)!r},'w')", die=3)
        self.until(self.saw("a", "take"))
        b = self.start("b", "pass")
        self.until(self.saw("b", "waits"))
        self.assertEqual(self.end(a)[0], 9)
        t = time.monotonic()
        self.assertEqual(self.end(b)[0], 0)
        self.assertLess(time.monotonic() - t, 5)
        self.assertEqual(self.seq("take", "release"),
                         [("a", "take"), ("a", "release"), ("b", "take"), ("b", "release")])
        self.assertIn("rc=gone", [x for x in self.events() if x[1] == "release"][0][2])
        time.sleep(7)
        self.assertFalse(marker.exists())

    def test_a_dead_holder_with_nobody_waiting_is_taken_over_by_the_next(self):
        self.end(self.start("a", "import time; time.sleep(8)", die=3))
        self.assertTrue(self.status().startswith("HELD"))  # control: the lock really was left
        self.assertEqual(self.end(self.start("b", "pass"))[0], 0)
        self.assertFree()


class Older(Case):
    def test_an_older_forms_directory_is_waited_on_and_never_removed(self):
        self.hold_outside()
        b = self.start("b", "pass")
        self.until(self.saw("b", "waits"))
        time.sleep(2)
        self.assertTrue(self.status().startswith("HELD"))
        self.assertEqual(self.seq("take"), [])
        self.release_outside()
        t = time.monotonic()
        self.assertEqual(self.end(b)[0], 0)
        self.assertLess(time.monotonic() - t, 5)

    def test_a_stale_owner_record_does_not_license_removing_an_older_forms_directory(self):
        self.end(self.start("a", "import time; time.sleep(8)", die=3))
        if WINDOWS:
            shutil.rmtree(self.lock)   # someone clears the dead holder by hand (its `held` is in there)
        else:
            (self.d / "linux.lock").unlink()   # someone removes the lock file
        self.hold_outside()   # and an older form (a bare flock) takes it
        b = self.start("b", "pass", extra=("--max-wait", "3s"))
        self.assertEqual(self.end(b)[0], 75)
        self.assertTrue(self.status().startswith("HELD"))
        self.release_outside()


class Busy(Case):
    """A reader on Windows blocks an unlink and a replace for as long as it holds the file."""

    def hold_open(self, path, secs):
        f = open(path)
        threading.Timer(secs, f.close).start()

    def test_an_owner_record_someone_is_reading_does_not_strand_the_lock(self):
        self.end(self.start("a", "pass"))  # leaves an owner record behind
        self.hold_open(self.d / "pytest.lock.owner", 1.5)
        self.assertEqual(self.end(self.start("b", "pass"))[0], 0)
        self.assertEqual([x for x, _ in self.seq("take")], ["a", "b"])
        self.assertFree()

    def test_a_ticket_someone_is_reading_does_not_keep_the_lock(self):
        self.hold_outside()
        b = self.start("b", "pass")
        self.until(self.saw("b", "waits"))
        self.hold_open(next((self.d / "pytest.lock.queue").glob("*.json")), 1.5)
        self.release_outside()
        self.assertEqual(self.end(b)[0], 0)
        self.assertFree()
        self.assertEqual(list((self.d / "pytest.lock.queue").iterdir()), [])


class Stop(Case):
    def test_the_whole_tree_is_stopped_at_three_times_the_estimate(self):
        marker = self.d / "outlived"
        child = f"import time; time.sleep(9); open({str(marker)!r},'w')"
        code = f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-I','-c',{child!r}]); time.sleep(30)"
        t = time.monotonic()
        rc, _ = self.end(self.start("a", code, expect="1s"))
        took = time.monotonic() - t
        self.assertEqual(rc, 124)
        self.assertTrue(3 <= took < 8, took)
        self.assertIn("STOPPED-AT-3X", self.events()[-1][2])
        self.assertFree()
        time.sleep(8)
        self.assertFalse(marker.exists())

    def test_a_run_past_its_estimate_but_under_the_stop_finishes_and_says_so(self):
        rc, _ = self.end(self.start("a", "import time; time.sleep(3.2)", expect="2s"))
        self.assertEqual(rc, 0)
        self.assertIn("OVER-ESTIMATE", self.events()[-1][2])

    def test_nothing_a_run_left_behind_outlives_its_hold(self):
        marker = self.d / "outlived"
        child = f"import time; time.sleep(5); open({str(marker)!r},'w')"
        code = f"import subprocess,sys; subprocess.Popen([sys.executable,'-I','-c',{child!r}])"
        self.assertEqual(self.end(self.start("a", code))[0], 0)
        time.sleep(7)
        self.assertFalse(marker.exists())


class Fix(Case):
    """The live holder's directory cannot be removed; every take and release names its process."""

    @windows_only
    def test_a_live_holders_directory_cannot_be_removed(self):  # a
        a = self.start("a", "import time; time.sleep(4)")
        self.until(self.saw("a", "take"))
        self.assertTrue(self.lock.is_dir())
        with self.assertRaises(OSError):
            os.rmdir(self.lock)
        with self.assertRaises(OSError):
            shutil.rmtree(self.lock)
        self.assertTrue(self.lock.is_dir())
        rc, out = self.end(a)
        self.assertEqual(rc, 0)
        self.assertNotIn("NOT-LET-GO", out)
        self.assertNotIn("vanished", out)
        self.assertFree()

    def test_a_dead_holders_takeover_logs_who_removed_it(self):  # b
        a = self.start("a", "import time; time.sleep(8)", die=3)
        self.until(self.saw("a", "take"))
        b = self.start("b", "pass")
        self.until(self.saw("b", "waits"))
        self.end(a)
        self.assertEqual(self.end(b)[0], 0)
        lines = [line for _, v, line in self.events() if v in ("release", "take")]
        gone = [i for i, line in enumerate(lines) if "rc=gone" in line]
        self.assertEqual(len(gone), 1)
        self.assertRegex(lines[gone[0]], r"rc=gone pid=\d+ exe=\S+ ppid=\S+ holder_pid=\d+ ")
        self.assertIn(" take ", lines[gone[0] + 1])
        self.assertIn("/lane/b ", lines[gone[0] + 1])

    def test_take_and_release_carry_pid_exe_ppid_and_what_stays_last(self):  # c
        self.end(self.start("a", "pass"))
        done = [line for _, v, line in self.events() if v in ("take", "release")]
        self.assertEqual(len(done), 2)
        for line in done:
            self.assertRegex(line, r"(?<![\w])pid=\d+ exe=\S+ ppid=\d+ what=\"[^\"]+\"$")
            self.assertEqual(line.count("what="), 1)

    @windows_only
    def test_a_vanished_directory_is_logged_once(self):  # d
        gone = (f"import os; d={str(self.lock)!r}; os.unlink(os.path.join(d,'held')); os.rmdir(d)")
        rc, out = self.end(self.start("a", gone, drop=True))
        self.assertEqual(rc, 70, out)
        v = [line for _, verb, line in self.events() if verb == "vanished"]
        self.assertEqual(len(v), 1, v)
        self.assertRegex(v[0], r"/lane/a vanished \d{20}-\d+ holder_pid=\d+ seen_by=\d+ what=")

    def test_max_wait_behind_a_holder_says_who_and_to_report(self):  # e
        a = self.start("a", "import time; time.sleep(5)")
        self.until(self.saw("a", "take"))
        rc, out = self.end(self.start("b", "pass", extra=("--max-wait", "1s")))
        self.assertEqual(rc, 75)
        self.assertIn("held by repo/lane/a ", out)
        self.assertIn("Report this; do not remove the lock", out)
        self.assertEqual(self.end(a)[0], 0)

    def test_the_default_base_is_machine_wide(self):  # f
        ns = runpy.run_path(str(TOOL))
        old = os.environ.pop("TEST_LOCK_DIR", None)
        try:
            got = ns["default_base"]()
            os.environ["TEST_LOCK_DIR"] = str(self.d)
            named = ns["default_base"]()
        finally:
            os.environ.pop("TEST_LOCK_DIR", None)
            if old is not None:
                os.environ["TEST_LOCK_DIR"] = old
        self.assertEqual(got, Path.home() / ".test-lock" / "state")
        self.assertEqual(named, self.d)

    def test_install_copies_and_refuses_while_held(self):  # g
        install = INSTALL
        home = self.d / "home"
        p = subprocess.run([PY, "-I", str(install), "--home", str(home)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertRegex(p.stdout, r"\b[0-9a-f]{12}\b")
        t = home / ".test-lock"
        self.assertTrue((t / "lock.py").is_file() and (t / "README.md").is_file() and (t / "state").is_dir())
        busy = self.d / "busy"
        state = busy / ".test-lock" / "state"
        if WINDOWS:
            (state / "pytest.lock").mkdir(parents=True)
        else:  # a live holder, by its owner record
            state.mkdir(parents=True)
            kern = busy / ".test-lock" / "linux.lock"
            kern.write_text("")
            me = runpy.run_path(str(TOOL))["me"]()
            (state / "pytest.lock.owner").write_text(json.dumps(
                {**me, "lane": "x/lane/y", "ticket": "00000000000000000001-1", "dir_id": kern.stat().st_ino,
                 "taken": "x"}), encoding="utf-8")
        p = subprocess.run([PY, "-I", str(install), "--home", str(busy)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertFalse((busy / ".test-lock" / "lock.py").exists())
        self.assertFalse((busy / ".test-lock" / "README.md").exists())

    @linux_only
    def test_install_is_not_refused_by_a_bare_flock(self):
        home = self.d / "home"
        (home / ".test-lock").mkdir(parents=True)
        fd = os.open(home / ".test-lock" / "linux.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            p = subprocess.run([PY, "-I", str(INSTALL), "--home", str(home)], capture_output=True, text=True)
        finally:
            os.close(fd)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertFalse((home / ".test-lock" / "lock.py.new").exists())

OTHER = ("import runpy,sys,os\n"  # holds the kernel lock on argv[2] until told
         "ns=runpy.run_path(sys.argv[1]); fd=ns['kernel_try'](sys.argv[2])\n"
         "print('none' if fd is None else 'got', flush=True)\n"
         "sys.stdin.readline()\n"
         "if sys.argv[3]=='die': os._exit(3)\n"
         "if fd is not None: ns['kernel_free'](fd)\n"
         "print('freed', flush=True)\n"
         "sys.stdin.readline()\n")
ORPHAN = ("import os,time\n"  # a grandchild that double-forks and calls setsid; its pid goes to PIDF
          "if os.fork()==0:\n"
          "    os.setsid()\n"
          "    if os.fork()==0:\n"
          "        n=os.open(os.devnull,os.O_RDWR); [os.dup2(n,i) for i in (0,1,2)]\n"
          "        open(PIDF,'w').write(str(os.getpid())); time.sleep(40); os._exit(0)\n"
          "    os._exit(0)\n"
          "while not (os.path.exists(PIDF) and open(PIDF).read()): time.sleep(0.02)\n")
# A process whose name is not UTF-8 (PR_SET_NAME is 15); its pid goes to PIDF once the name is set.
BADNAME = ("import ctypes,os,time\n"
           "ctypes.CDLL(None).prctl(15, bytes([0x61, 0xc3, 0x28]), 0, 0, 0)\n"
           "open(PIDF + '.new','w').write(str(os.getpid())); os.rename(PIDF + '.new', PIDF)\n"
           "time.sleep(SECS)\n")


class Kernel(Case):
    """The kernel lock: nothing outside the tool, and nothing the tool does, frees it under a live holder."""

    def try_kernel(self, path=None):
        ns = runpy.run_path(str(TOOL))
        fd = ns["kernel_try"](path or self.kernel)
        if fd is not None:
            ns["kernel_free"](fd)
        return fd is not None

    def test_K1_a_mark_removed_under_a_live_holder_does_not_let_the_next_in(self):
        guard = str(self.d / "guard")
        gone = (f"os.unlink(os.path.join({str(self.lock)!r},'held')); os.rmdir({str(self.lock)!r})"
                if WINDOWS else f"os.unlink({str(self.kernel)!r})")
        a = self.start("a", f"import os,time\nfd=os.open({guard!r},os.O_CREAT|os.O_EXCL)\n{gone}\ntime.sleep(3)\n"
                            f"os.close(fd)\nos.unlink({guard!r})", drop=True)
        self.until(self.saw("a", "take"))
        b = self.start("b", f"import os\nfd=os.open({guard!r},os.O_CREAT|os.O_EXCL)\nos.close(fd)\nos.unlink({guard!r})")
        self.until(self.saw("b", "waits"))
        rc, out = self.end(a)
        self.assertEqual(rc, 70, out)
        self.assertEqual(self.end(b)[0], 0)  # b's guard open would fail if a still held it
        self.assertEqual([x for x, _ in self.seq("take")], ["a", "b"])
        v = [line for _, verb, line in self.events() if verb == "vanished"]
        self.assertEqual(len(v), 1, v)
        self.assertFalse([line for _, _, line in self.events() if "rc=gone" in line])
        self.assertFree()

    def test_K2_an_owner_record_naming_a_live_process_excludes_without_the_kernel_lock(self):
        live = subprocess.Popen([PY, "-I", "-c", "import runpy,json,sys,time\n"
                                 "print(json.dumps(runpy.run_path(sys.argv[1])['me']()),flush=True)\ntime.sleep(8)",
                                 str(TOOL)], stdout=subprocess.PIPE, text=True)
        self.procs.append(live)
        rec = {**json.loads(live.stdout.readline()), "lane": "repo/lane/x", "ticket": "00000000000000000001-1",
               "dir_id": 1, "taken": "x"}
        (self.d / "pytest.lock.owner").write_text(json.dumps(rec), encoding="utf-8")
        rc, _ = self.end(self.start("b", "pass", extra=("--max-wait", "2s")))
        self.assertEqual(rc, 75)
        self.assertEqual(self.seq("take"), [])
        self.assertEqual(json.loads((self.d / "pytest.lock.owner").read_text())["ticket"], rec["ticket"])

    @windows_only
    def test_K3_a_directory_with_held_is_taken_over_and_an_empty_one_is_not(self):
        os.mkdir(self.lock)
        (self.lock / "held").write_bytes(b"")
        self.assertEqual(self.end(self.start("a", "pass"))[0], 0)
        self.assertEqual(self.seq("take"), [("a", "take")])
        self.assertFree()
        os.mkdir(self.lock)
        self.assertEqual(self.end(self.start("b", "pass", extra=("--max-wait", "2s")))[0], 75)
        self.assertTrue(self.lock.is_dir())
        os.rmdir(self.lock)

    def test_K4_the_kernel_lock_is_free_after_every_end(self):
        for code, want, expect in (("pass", 0, "20s"), ("raise SystemExit(7)", 7, "20s"),
                                   ("import time; time.sleep(30)", 124, "1s")):
            self.assertEqual(self.end(self.start("a", code, expect=expect))[0], want)
            self.assertTrue(self.try_kernel(), want)
        p = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "run", "--lane", "r/l", "--what", "x",
                            "--expect", "5s", "--", "no-such-program-here"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 127)
        self.assertTrue(self.try_kernel(), 127)

    def test_K12_a_kernel_lock_with_no_record_and_no_mark_is_refused_and_shown(self):
        p = subprocess.Popen([PY, "-I", "-c", OTHER, str(TOOL), str(self.kernel), "free"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
        self.procs.append(p)
        lock, ticket = runpy.run_path(str(TOOL))["Lock"](self.d), "00000000000000000001-1"
        try:
            self.assertEqual(p.stdout.readline().strip(), "got")
            self.assertFalse(lock.try_take("repo/lane/x", ticket))
            self.assertTrue(self.status().startswith("HELD"), self.status())
            p.stdin.write("go\n")
            p.stdin.flush()
            self.assertEqual(p.stdout.readline().strip(), "freed")
            self.assertFree()
            self.assertTrue(lock.try_take("repo/lane/x", ticket))
            self.assertTrue(lock.let_go(ticket, "repo/lane/x", 'rc=0 what="x"'))
        finally:
            p.stdin.close()

    def test_K13_a_record_whose_process_cannot_be_read_does_not_refuse_for_ever(self):
        Lock, ticket = runpy.run_path(str(TOOL))["Lock"], "00000000000000000002-1"
        Lock._try_take.__globals__["alive"] = lambda o: -1
        (self.d / "pytest.lock.owner").write_text(json.dumps(
            {"pid": 1, "born": "x", "lane": "repo/lane/old", "ticket": "00000000000000000001-1", "dir_id": 1,
             "taken": "x"}), encoding="utf-8")
        lock = Lock(self.d)
        self.assertTrue(lock.try_take("repo/lane/x", ticket))
        self.assertTrue(lock.let_go(ticket, "repo/lane/x", 'rc=0 what="x"'))

    def test_K14_a_take_that_fails_part_way_leaves_nothing_held(self):
        lock, ticket = runpy.run_path(str(TOOL))["Lock"](self.d), "00000000000000000001-1"
        real = os.replace

        def full(*a, **kw):
            raise OSError("no space")

        os.replace = full
        try:
            with self.assertRaisesRegex(OSError, "no space"):
                lock.try_take("repo/lane/x", ticket)
        finally:
            os.replace = real
        self.assertFree()  # Windows: the directory is gone too
        self.assertTrue(lock.try_take("repo/lane/x", ticket))  # control
        self.assertTrue(lock.let_go(ticket, "repo/lane/x", 'rc=0 what="x"'))

    def test_K15_the_kernel_lock_is_held_for_the_whole_run(self):
        go = self.d / "go"
        a = self.start("a", f"import os,time\nwhile not os.path.exists({str(go)!r}): time.sleep(0.05)")
        try:
            self.until(self.saw("a", "take"))
            self.assertFalse(self.try_kernel())
            time.sleep(1)
            self.assertFalse(self.try_kernel())
        finally:
            go.write_text("")
        self.assertEqual(self.end(a)[0], 0)
        self.assertTrue(self.try_kernel())

    def test_K16_a_take_waits_for_the_short_mutex(self):
        Lock, ticket = runpy.run_path(str(TOOL))["Lock"], "00000000000000000001-1"
        other, lock, got = Lock(self.d), Lock(self.d), []
        taker = threading.Thread(target=lambda: got.append(lock.try_take("repo/lane/x", ticket)), daemon=True)
        with other.short():  # as a release holds it, from its mark until its line is logged
            taker.start()
            taker.join(1.5)
            self.assertEqual(got, [])
        taker.join(20)
        self.assertEqual(got, [True])  # control: nothing else was in its way
        self.assertTrue(lock.let_go(ticket, "repo/lane/x", 'rc=0 what="x"'))
        self.assertFree()

    def test_K8_a_second_process_at_kernel_try_gets_none_until_the_first_frees_or_dies(self):
        for mode in ("free", "die"):
            path = self.d / f"k8-{mode}"
            p = subprocess.Popen([PY, "-I", "-c", OTHER, str(TOOL), str(path), mode], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True)
            self.procs.append(p)
            self.assertEqual(p.stdout.readline().strip(), "got")
            self.assertFalse(self.try_kernel(path), mode)
            p.stdin.write("go\n")
            p.stdin.flush()
            if mode == "free":
                self.assertEqual(p.stdout.readline().strip(), "freed")
                self.assertTrue(self.try_kernel(path))
                p.stdin.close()
            else:
                p.wait(timeout=30)
                self.until(lambda: self.try_kernel(path), 10)

    @linux_only
    def test_K9_a_lock_file_replaced_between_open_and_lock_is_not_a_lock(self):
        kernel_try = runpy.run_path(str(TOOL))["kernel_try"]
        path, real = self.d / "k9", os.open

        def swap(p, *a, **kw):
            fd = real(p, *a, **kw)
            os.unlink(p)
            open(p, "w").close()
            return fd

        os.open = swap
        try:
            self.assertIsNone(kernel_try(path))
        finally:
            os.open = real
        self.assertTrue(self.try_kernel(path))  # control

    @linux_only
    def test_K5_the_interim_flock_form_and_this_tool_exclude_each_other(self):
        flock = shutil.which("flock")
        self.assertIsNotNone(flock, "flock(1) is missing: this test needs it")
        kern, guard = str(self.d / "linux.lock"), str(self.d / "guard")
        hold = f"import os,time\nfd=os.open({guard!r},os.O_CREAT|os.O_EXCL)\ntime.sleep(3)\nos.close(fd)\nos.unlink({guard!r})"
        quick = f"import os\nfd=os.open({guard!r},os.O_CREAT|os.O_EXCL)\nos.close(fd)\nos.unlink({guard!r})"
        f = subprocess.Popen([flock, "-w", "20", "-E", "75", kern, PY, "-I", "-c", hold])
        self.procs.append(f)
        self.until(lambda: os.path.exists(guard))
        self.assertEqual(self.end(self.start("a", quick))[0], 0)  # waited for the flock form
        self.assertEqual(f.wait(timeout=30), 0)
        a = self.start("b", hold)
        self.until(self.saw("b", "take"))
        f = subprocess.Popen([flock, "-w", "20", "-E", "75", kern, PY, "-I", "-c", quick])
        self.procs.append(f)
        self.assertEqual(f.wait(timeout=30), 0)  # waited for this tool
        self.assertEqual(self.end(a)[0], 0)

    @linux_only
    def test_K6_a_double_forked_grandchild_does_not_outlive_the_run(self):
        def gone(pidf):
            return not os.path.exists(f"/proc/{int(pidf.read_text())}")

        def orphan(pidf, tail):
            return ORPHAN.replace("PIDF", repr(str(pidf))) + tail

        p1 = self.d / "gc1"
        self.assertEqual(self.end(self.start("a", orphan(p1, "")))[0], 0)
        self.assertTrue(gone(p1), "after a normal run")
        p2 = self.d / "gc2"
        self.assertEqual(self.end(self.start("a", orphan(p2, "time.sleep(30)"), expect="1s"))[0], 124)
        self.assertTrue(gone(p2), "after a stop at 3x")
        p3 = self.d / "gc3"
        a = self.start("c", orphan(p3, "time.sleep(20)"), die=6)
        self.until(lambda: p3.exists() and p3.read_text(), 30)
        b = self.start("d", f"import os,sys\nsys.exit(3 if os.path.exists('/proc/{p3.read_text()}') else 0)")
        self.assertEqual(self.end(a)[0], 9)
        t = time.monotonic()
        self.assertEqual(self.end(b)[0], 0)  # its command found the grandchild gone
        self.assertLess(time.monotonic() - t, 8)

    def bad_name(self, pidf, secs):
        return BADNAME.replace("PIDF", repr(str(pidf))).replace("SECS", str(secs))

    def assertBadName(self, raw):
        with self.assertRaises(UnicodeDecodeError):  # control: the kernel hands the name over raw
            raw.decode("utf-8")

    @linux_only
    def test_K10_a_process_whose_name_is_not_utf8_does_not_outlive_the_run(self):
        pidf, seen = self.d / "bad", self.d / "seen"
        code = ("import os,subprocess,sys,time\n"
                f"subprocess.Popen([sys.executable,'-I','-c',{self.bad_name(pidf, 40)!r}],\n"
                "    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                f"while not os.path.exists({str(pidf)!r}): time.sleep(0.02)\n"
                f"pid=open({str(pidf)!r}).read()\n"
                f"open({str(seen)!r},'wb').write(open('/proc/'+pid+'/stat','rb').read())\n")
        rc, out = self.end(self.start("a", code))
        self.assertEqual(rc, 0, out)
        self.assertBadName(seen.read_bytes())
        self.assertFalse(os.path.exists(f"/proc/{pidf.read_text()}"))

    @linux_only
    def test_K11_a_ticket_whose_pid_now_has_a_name_that_is_not_utf8_stops_nobody(self):
        pidf, queue = self.d / "bad", self.d / "pytest.lock.queue"
        p = subprocess.Popen([PY, "-I", "-c", self.bad_name(pidf, 15)])
        self.procs.append(p)
        self.until(pidf.exists)
        self.assertBadName(Path(f"/proc/{p.pid}/stat").read_bytes())
        queue.mkdir(exist_ok=True)
        name = f"{1:020d}-{p.pid}"  # first in line, left by an earlier process with this pid
        (queue / f"{name}.json").write_text(json.dumps(
            {"pid": p.pid, "born": "gone:1", "lane": "repo/lane/old", "what": "old", "ticket": name}))
        r = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "status"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rc, out = self.end(self.start("a", "pass", extra=("--max-wait", "8s")))
        self.assertEqual(rc, 0, out)
        self.assertIsNone(p.poll())  # it held that pid throughout

    @linux_only
    def test_K7_the_command_does_not_hold_the_lock_fd_but_its_gate_does(self):
        code = ("import os,sys\n"
                "def hits(d):\n"
                "    n = 0\n"
                "    for f in os.listdir(d):\n"
                "        try: n += os.readlink(d + '/' + f).endswith('linux.lock')\n"
                "        except OSError: pass\n"
                "    return n\n"
                "if hits('/proc/self/fd'): sys.exit(3)\n"
                "if not hits('/proc/%d/fd' % os.getppid()): sys.exit(4)\n")
        rc, out = self.end(self.start("a", code))
        self.assertEqual(rc, 0, out)


INSTALL = Path(os.environ.get("TEST_INSTALL_TOOL", HERE / "install.py"))


class Retire(Case):
    def setUp(self):
        super().setUp()
        self.home = self.d / "home"
        self.oldbase = self.d / "oldbase"
        self.oldbase.mkdir()
        self.old = self.d / "old_lock.py"
        self.old.write_text(f'import os\nDEFAULT_DIR = (r"{self.oldbase}")\n', encoding="utf-8")
        self.before = self.old.read_bytes()

    def install(self, *args, env=None):
        e = {k: v for k, v in os.environ.items() if k != "IA_LOCK_DIR"}
        e.update(env or {})
        return subprocess.run([PY, "-I", str(INSTALL), "--home", str(self.home), *args],
                              capture_output=True, text=True, env=e)

    def live_ticket(self, queue):
        me = runpy.run_path(str(TOOL))["me"]()
        queue.mkdir(parents=True, exist_ok=True)
        (queue / "00000000000000000001-1.json").write_text(
            json.dumps({"lane": "x/lane/y", "pid": me["pid"], "born": me["born"]}), encoding="utf-8")

    def assertUntouched(self):
        self.assertEqual(self.old.read_bytes(), self.before)
        self.assertFalse((self.home / ".test-lock" / "lock.py").exists())
        self.assertFalse(Path(str(self.old) + ".pre-forwarder").exists())

    def test_install_refuses_while_someone_is_in_line_at_the_new_base(self):  # I2
        self.live_ticket(self.home / ".test-lock" / "state" / "pytest.lock.queue")
        p = self.install()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("in line", p.stderr)
        self.assertFalse((self.home / ".test-lock" / "lock.py").exists())

    def test_retire_swaps_the_old_file_for_the_forwarder(self):
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("retired", p.stdout)
        self.assertEqual(self.old.read_bytes(), (HERE / "forwarder.py").read_bytes())
        self.assertEqual(Path(str(self.old) + ".pre-forwarder").read_bytes(), self.before)
        self.assertTrue((self.oldbase / "pytest.lock").is_dir())  # the guard stays
        self.assertTrue((self.home / ".test-lock" / "lock.py").is_file())
        self.assertTrue((self.home / ".test-lock" / "state").is_dir())
        self.assertFalse(Path(str(self.old) + ".new").exists())

    def test_the_guard_remains_after_a_successful_retire(self):
        # gov's window: an old-form run that joins the old queue after the scan waits on the
        # guard and times out, instead of running on the old base once the guard is gone.
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue((self.oldbase / "pytest.lock").is_dir())
        self.assertIn("left in place", p.stdout)

    def test_retire_refuses_a_busy_new_base_and_leaves_the_old_file(self):  # R10
        self.live_ticket(self.home / ".test-lock" / "state" / "pytest.lock.queue")
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("in line", p.stderr)
        self.assertFalse((self.oldbase / "pytest.lock").exists())  # a refusal removes its guard
        self.assertUntouched()

    def test_retire_again_installs_lock_py_only(self):
        self.assertEqual(self.install("--retire", str(self.old)).returncode, 0)
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("already the forwarder", p.stderr)
        self.assertEqual(self.old.read_bytes(), (HERE / "forwarder.py").read_bytes())
        self.assertEqual(Path(str(self.old) + ".pre-forwarder").read_bytes(), self.before)
        self.assertFalse(Path(str(self.old) + ".pre-forwarder.1").exists())
        self.assertTrue((self.oldbase / "pytest.lock").is_dir())

    def test_retire_makes_a_missing_old_base_and_guards_it(self):
        self.oldbase.rmdir()
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue((self.oldbase / "pytest.lock").is_dir())

    def test_retire_keeps_an_existing_pre_forwarder_copy(self):
        keep = Path(str(self.old) + ".pre-forwarder")
        keep.write_text("earlier", encoding="utf-8")
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(keep.read_text(encoding="utf-8"), "earlier")
        self.assertEqual(Path(str(self.old) + ".pre-forwarder.1").read_bytes(), self.before)

    def test_retire_refuses_while_the_old_lock_is_held(self):
        (self.oldbase / "pytest.lock").mkdir()
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("held", p.stderr)
        self.assertTrue((self.oldbase / "pytest.lock").is_dir())  # not ours to remove
        self.assertUntouched()

    def test_retire_refuses_while_the_old_queue_has_a_live_ticket(self):
        self.live_ticket(self.oldbase / "pytest.lock.queue")
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("old queue", p.stderr)
        self.assertFalse((self.oldbase / "pytest.lock").exists())  # the guard is gone again
        self.assertUntouched()

    def test_retire_refuses_an_unreadable_old_ticket(self):
        q = self.oldbase / "pytest.lock.queue"
        q.mkdir()
        (q / "1-1.json").write_text("{not json", encoding="utf-8")
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertFalse((self.oldbase / "pytest.lock").exists())
        self.assertUntouched()

    def test_retire_honours_ia_lock_dir_over_default_dir(self):
        other = self.d / "other"
        (other / "pytest.lock").mkdir(parents=True)
        p = self.install("--retire", str(self.old), env={"IA_LOCK_DIR": str(other)})
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertTrue((other / "pytest.lock").is_dir())
        self.assertUntouched()

    def test_retire_without_a_known_base_changes_nothing(self):
        self.old.write_text("import os\n", encoding="utf-8")
        self.before = self.old.read_bytes()
        p = self.install("--retire", str(self.old))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("DEFAULT_DIR", p.stderr)
        self.assertUntouched()

    def test_the_guard_is_removed_when_the_install_raises(self):
        spec = importlib.util.spec_from_file_location("install_under_test", INSTALL)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        m.FORWARDER = self.d / "no-such-forwarder.py"
        old_env = os.environ.pop("IA_LOCK_DIR", None)
        try:
            with self.assertRaises(FileNotFoundError):
                m.main(["--home", str(self.home), "--retire", str(self.old)])
        finally:
            if old_env is not None:
                os.environ["IA_LOCK_DIR"] = old_env
        self.assertFalse((self.oldbase / "pytest.lock").exists())
        self.assertEqual(self.old.read_bytes(), self.before)

    def test_the_guard_is_held_at_the_moment_of_the_swap(self):
        spec = importlib.util.spec_from_file_location("install_under_test2", INSTALL)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        seen = []
        real = m.os.replace

        def spy(a, b):
            if os.path.abspath(str(b)) == os.path.abspath(str(self.old)):  # the swap of the old file
                seen.append((self.oldbase / "pytest.lock").is_dir())
            return real(a, b)

        old_env = os.environ.pop("IA_LOCK_DIR", None)
        m.os.replace = spy
        try:
            self.assertEqual(m.main(["--home", str(self.home), "--retire", str(self.old)]), 0)
        finally:
            m.os.replace = real
            if old_env is not None:
                os.environ["IA_LOCK_DIR"] = old_env
        self.assertEqual(seen, [True])
        self.assertTrue((self.oldbase / "pytest.lock").is_dir())  # and it stays after


class Forwarder(Case):
    def run_fwd(self, *args):
        e = {**os.environ, "USERPROFILE": str(self.d), "HOME": str(self.d)}
        return subprocess.run([PY, "-I", str(HERE / "forwarder.py"), *args], capture_output=True, text=True, env=e)

    def test_not_installed_exits_75_and_runs_nothing(self):
        p = self.run_fwd("run", "--", "x")
        self.assertEqual(p.returncode, 75, p.stdout + p.stderr)
        self.assertIn("not installed", p.stderr)
        self.assertEqual(p.stdout, "")

    def test_installed_passes_arguments_and_exit_code_through(self):
        t = self.d / ".test-lock"
        t.mkdir()
        (t / "lock.py").write_text("import sys\nprint(sys.argv[1:])\nsys.exit(7)\n", encoding="utf-8")
        p = self.run_fwd("a", "--b", "c d")
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("['a', '--b', 'c d']", p.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
