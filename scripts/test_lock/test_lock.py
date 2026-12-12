"""Tests for lock.py, on a scratch directory: they never touch the fleet's real lock.

    <any python 3.10+> -I test_lock.py
Run it under the real lock like any other suite (about 2 minutes). Nothing here kills a process
from outside: a holder or waiter that must die ends itself.
"""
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


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.d = Path(self._tmp.name)
        self.lock, self.log = self.d / "pytest.lock", self.d / "pytest.lock.log"
        self.procs = []

    def tearDown(self):
        for t in (self.d / "pytest.lock.queue").glob("*.json"):
            t.unlink(missing_ok=True)  # a waiter left behind by a failed test withdraws
        for p in self.procs:
            p.wait(timeout=60)
        self._tmp.cleanup()

    def argv(self, lane, code, expect="20s", what="a test", extra=()):
        return [str(TOOL), "--dir", str(self.d), "run", "--lane", f"repo/lane/{lane}", "--what", what,
                "--expect", expect, *extra, "--", PY, "-I", "-c", code]

    def start(self, lane, code, *, die=None, **kw):
        head = [PY, "-I", "-c", DIE, str(die)] if die else [PY, "-I"]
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
        self.assertFalse(self.lock.exists())
        self.assertEqual(list((self.d / "pytest.lock.queue").iterdir()), [])

    def test_the_lock_is_held_while_the_command_runs(self):
        rc, _ = self.end(self.start("a", f"import os; raise SystemExit(0 if os.path.isdir({str(self.lock)!r}) else 3)"))
        self.assertEqual(rc, 0)

    def test_the_release_line_comes_after_the_directory_is_gone(self):
        code = ("import runpy,sys\n"
                "ns=runpy.run_path(sys.argv[1])\n"
                "L=ns['Lock']; old=L.say; seen=[]\n"
                "def say(self,lane,verb,rest):\n"
                "    seen.append((verb,self.dir.exists())); old(self,lane,verb,rest)\n"
                "L.say=say; sys.argv=sys.argv[1:]; ns['main']()\n"
                "print('SEEN',seen)\n")
        out = subprocess.run([PY, "-I", "-c", code, *self.argv("a", "pass")], capture_output=True, text=True).stdout
        self.assertIn("SEEN [('waits', False), ('take', True), ('release', False)]", out)

    def test_a_command_that_cannot_start_lets_go(self):
        p = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "run", "--lane", "r/l", "--what", "x",
                            "--expect", "5s", "--", "no-such-program-here"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 127)
        self.assertFalse(self.lock.exists())

    def test_a_cmd_file_can_be_named_plainly(self):
        (self.d / "tool.cmd").write_text("@exit /b 6\n")
        p = subprocess.run([PY, "-I", str(TOOL), "--dir", str(self.d), "run", "--lane", "r/l", "--what", "x",
                            "--expect", "5s", "--", "tool"], capture_output=True,
                           env={**os.environ, "PATH": f"{self.d};{os.environ['PATH']}"})
        self.assertEqual(p.returncode, 6)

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
        for lane in "bcd":
            rest.append(self.start(lane, "pass"))
            self.until(self.saw(lane, "waits"))
        for p in [first, *rest]:
            self.assertEqual(self.end(p)[0], 0)
        self.assertEqual([a for a, _ in self.seq("take")], list("abcd"))
        self.assertEqual([x for x in self.seq("take", "release")],
                         [(a, v) for a in "abcd" for v in ("take", "release")])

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
        os.mkdir(self.lock)
        t = time.monotonic()
        rc, _ = self.end(self.start("b", "pass", extra=("--max-wait", "2s")))
        self.assertEqual(rc, 75)
        self.assertLess(time.monotonic() - t, 8)
        self.assertEqual(self.seq("take", "withdraws"), [("b", "withdraws")])
        self.assertTrue(self.lock.exists())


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
        self.assertTrue(self.lock.exists())  # control: the directory really was left
        self.assertEqual(self.end(self.start("b", "pass"))[0], 0)
        self.assertFalse(self.lock.exists())


class Older(Case):
    def test_an_older_forms_directory_is_waited_on_and_never_removed(self):
        os.mkdir(self.lock)
        b = self.start("b", "pass")
        self.until(self.saw("b", "waits"))
        time.sleep(2)
        self.assertTrue(self.lock.exists())
        self.assertEqual(self.seq("take"), [])
        os.rmdir(self.lock)
        t = time.monotonic()
        self.assertEqual(self.end(b)[0], 0)
        self.assertLess(time.monotonic() - t, 5)

    def test_a_stale_owner_record_does_not_license_removing_an_older_forms_directory(self):
        self.end(self.start("a", "import time; time.sleep(8)", die=3))
        shutil.rmtree(self.lock)   # someone clears the dead holder by hand (its `held` is in there)
        os.mkdir(self.lock)   # and an older form takes it
        b = self.start("b", "pass", extra=("--max-wait", "3s"))
        self.assertEqual(self.end(b)[0], 75)
        self.assertTrue(self.lock.exists())
        os.rmdir(self.lock)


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
        self.assertFalse(self.lock.exists())

    def test_a_ticket_someone_is_reading_does_not_keep_the_lock(self):
        os.mkdir(self.lock)
        b = self.start("b", "pass")
        self.until(self.saw("b", "waits"))
        self.hold_open(next((self.d / "pytest.lock.queue").glob("*.json")), 1.5)
        os.rmdir(self.lock)
        self.assertEqual(self.end(b)[0], 0)
        self.assertFalse(self.lock.exists())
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
        self.assertFalse(self.lock.exists())
        time.sleep(8)
        self.assertFalse(marker.exists())

    def test_a_run_past_its_estimate_but_under_the_stop_finishes_and_says_so(self):
        rc, _ = self.end(self.start("a", "import time; time.sleep(2.3)", expect="1s"))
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
        self.assertFalse(self.lock.exists())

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

    def test_a_vanished_directory_is_logged_once(self):  # d
        gone = (f"import os; d={str(self.lock)!r}; os.unlink(os.path.join(d,'held')); os.rmdir(d)")
        harness = ("import runpy,sys\n"
                   "ns=runpy.run_path(sys.argv[1])\n"
                   "L=ns['Lock']; old=L._try_take\n"
                   "def t(self,lane,ticket):\n"
                   "    r=old(self,lane,ticket)\n"
                   "    if r:\n"
                   "        ns['_CloseHandle'](self.held); self.held=None\n"
                   "    return r\n"
                   "L._try_take=t; sys.argv=sys.argv[1:]; ns['main']()\n")
        p = subprocess.run([PY, "-I", "-c", harness, *self.argv("a", gone)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 70, p.stdout + p.stderr)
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
        install = HERE / "install.py"
        home = self.d / "home"
        p = subprocess.run([PY, "-I", str(install), "--home", str(home)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertRegex(p.stdout, r"\b[0-9a-f]{12}\b")
        t = home / ".test-lock"
        self.assertTrue((t / "lock.py").is_file() and (t / "README.md").is_file() and (t / "state").is_dir())
        busy = self.d / "busy"
        (busy / ".test-lock" / "state" / "pytest.lock").mkdir(parents=True)
        p = subprocess.run([PY, "-I", str(install), "--home", str(busy)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertFalse((busy / ".test-lock" / "lock.py").exists())
        self.assertFalse((busy / ".test-lock" / "README.md").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
