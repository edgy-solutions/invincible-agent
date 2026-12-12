"""The fleet's one test lock: waits in line, takes, runs, stops at 3x the estimate, releases.

Owner: invincible-agent/lane/01. The source is `scripts/test_lock/` in invincible-agent; the
installed copy, which every project on this machine runs, is `~/.test-lock/lock.py` (put there by
`scripts/test_lock/install.py`). Its state lives under `~/.test-lock/state` unless TEST_LOCK_DIR
names another base. Standard library only; Windows. Every lane of every project uses it for every
test run: pytest, vitest and dag-tools suites, single files included.

    <any python 3.10+> -I lock.py run --lane invincible-agent/lane/01 --what "text" --expect 4m -- CMD [ARGS...]
    <any python 3.10+> -I lock.py status
    <any python 3.10+> -I lock.py withdraw TICKET

`run` exits with CMD's own code. Its own codes: 2 bad usage, 70 the lock could not be let go,
75 not run (withdrawn, or --max-wait passed), 124 stopped at 3x the estimate.

THE LOG has one line format, lane first, and `what` is always last:
    <UTC> <lane> waits     <ticket> expect=240s stop=720s ahead=2 what="..."
    <UTC> <lane> take      <ticket> expect=240s stop=720s waited=31s pid=P exe=python.exe ppid=Q what="..."
    <UTC> <lane> release   <ticket> rc=0 ran=200s pid=P exe=python.exe ppid=Q what="..."
    <UTC> <lane> release   <ticket> rc=gone pid=P exe=python.exe ppid=Q holder_pid=D why="..."
    <UTC> <lane> withdraws <ticket> why="..."
    <UTC> <lane> vanished  <ticket> holder_pid=D seen_by=P what="..."
pid/exe/ppid name the process that took or removed the lock. `vanished` is the alarm: the lock
directory went while its holder still ran, and nothing here removed it.

HOW IT WAITS. Nobody reads the log to wake. A run leaves a ticket file and waits on the PROCESSES
of the tickets ahead of it, on the holder's process, and on change notifications for the two
directories. A lane that dies in line, or is stopped, is out of the line at once.

HOW IT EXCLUDES. `mkdir pytest.lock` in the base directory. Exclusion holds only between users of
the SAME base directory: an older holder on its own base does not exclude this tool, which is why
`install.py --retire` guards the old base and swaps the old file for the forwarder in one step.
The tickets only decide the order. The holder also keeps `pytest.lock/held`
open, without delete sharing, for the whole hold: while it runs, `rmdir` and `rm -rf` of the
directory fail ("not empty"). A hand-made `mkdir; run; rmdir` can no longer remove a live holder's
directory. When the holder's process dies, Windows closes the handle and the directory is
removable again.

A DEAD HOLDER. The lock directory of a holder whose process is gone is taken over, and logged,
but only if this tool made that very directory (its NTFS file id is in pytest.lock.owner). A
directory made by an older form is never removed.

Not covered: an older-form waiter has no ticket, so this tool does not see its place in line. And
a process that dies between its mkdir and its owner record, a few milliseconds, leaves a directory
that reads as an older form's: tell lane 01, who clears it by hand after looking.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes as C
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from ctypes import wintypes as W
from pathlib import Path



def default_base() -> Path:
    env = os.environ.get("TEST_LOCK_DIR")
    return Path(env) if env else Path.home() / ".test-lock" / "state"


STOP_FACTOR = 3
LANE = re.compile(r"^[a-z0-9][\w.-]*(/[A-Za-z0-9][\w.-]*)+$")
# A `what` that reads like a log event woke a waiter on 2026-11-29.
EVENT = re.compile(r"(?i)\b(lane\S*|fin|saf|gov|perf|cortex)['\"]?\s+(waits|take|release|withdraws)\b"
                   r"|\b(release|take|waits|withdraws)\s+lane")

k = C.WinDLL("kernel32", use_last_error=True)


def _sig(name, res, *args):
    f = getattr(k, name)
    f.restype, f.argtypes = res, list(args)
    return f


_OpenProcess = _sig("OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
_CloseHandle = _sig("CloseHandle", W.BOOL, W.HANDLE)
_GetProcessTimes = _sig("GetProcessTimes", W.BOOL, W.HANDLE, *([C.POINTER(W.FILETIME)] * 4))
_WaitOne = _sig("WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)
_WaitMany = _sig("WaitForMultipleObjects", W.DWORD, W.DWORD, C.POINTER(W.HANDLE), W.BOOL, W.DWORD)
_FirstChange = _sig("FindFirstChangeNotificationW", W.HANDLE, W.LPCWSTR, W.BOOL, W.DWORD)
_CloseChange = _sig("FindCloseChangeNotification", W.BOOL, W.HANDLE)
_CreateFile = _sig("CreateFileW", W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD,
                   W.DWORD, W.HANDLE)
_WriteFile = _sig("WriteFile", W.BOOL, W.HANDLE, C.c_char_p, W.DWORD, C.POINTER(W.DWORD),
                  C.c_void_p)
_CreateMutex = _sig("CreateMutexW", W.HANDLE, C.c_void_p, W.BOOL, W.LPCWSTR)
_ReleaseMutex = _sig("ReleaseMutex", W.BOOL, W.HANDLE)
_CreateJob = _sig("CreateJobObjectW", W.HANDLE, C.c_void_p, W.LPCWSTR)
_SetJob = _sig("SetInformationJobObject", W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD)
_AssignJob = _sig("AssignProcessToJobObject", W.BOOL, W.HANDLE, W.HANDLE)
_EndJob = _sig("TerminateJobObject", W.BOOL, W.HANDLE, W.UINT)
_Snapshot = _sig("CreateToolhelp32Snapshot", W.HANDLE, W.DWORD, W.DWORD)

INVALID = C.c_void_p(-1).value
NAMES = 0x1 | 0x2  # file names | directory names
SYNC_QUERY = 0x00100000 | 0x1000


class _ProcEntry(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", C.c_size_t), ("th32ModuleID", W.DWORD),
                ("cntThreads", W.DWORD), ("th32ParentProcessID", W.DWORD),
                ("pcPriClassBase", C.c_long), ("dwFlags", W.DWORD), ("szExeFile", W.WCHAR * 260)]


def parent_pid(pid: int) -> str:
    """The parent's pid by Toolhelp32 snapshot; '?' when it can't be read."""
    try:
        snap = _Snapshot(0x2, 0)
        if snap in (None, INVALID):
            return "?"
        try:
            e = _ProcEntry()
            e.dwSize = C.sizeof(e)
            first = k.Process32FirstW
            first.restype, first.argtypes = W.BOOL, [W.HANDLE, C.POINTER(_ProcEntry)]
            nxt = k.Process32NextW
            nxt.restype, nxt.argtypes = W.BOOL, [W.HANDLE, C.POINTER(_ProcEntry)]
            ok = first(snap, C.byref(e))
            while ok:
                if e.th32ProcessID == pid:
                    return str(e.th32ParentProcessID)
                ok = nxt(snap, C.byref(e))
        finally:
            _CloseHandle(snap)
    except Exception:
        pass
    return "?"


def who() -> str:
    """The fields that name the process doing a take or a release."""
    exe = os.path.basename(sys.executable) or "?"
    return f"pid={os.getpid()} exe={exe} ppid={parent_pid(os.getpid())}"


def utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Basic(C.Structure):
    _fields_ = [("a", C.c_int64), ("b", C.c_int64), ("LimitFlags", W.DWORD), ("c", C.c_size_t),
                ("d", C.c_size_t), ("e", W.DWORD), ("f", C.c_size_t), ("g", W.DWORD),
                ("h", W.DWORD)]


class _Extended(C.Structure):
    _fields_ = [("Basic", _Basic), ("io", C.c_uint64 * 6), ("m", C.c_size_t * 4)]


def born(handle) -> int:
    t = [W.FILETIME() for _ in range(4)]
    if not _GetProcessTimes(handle, *[C.byref(x) for x in t]):
        raise C.WinError(C.get_last_error())
    return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime


def open_process(pid: int, created: int):
    """A handle while that very process runs; None when it is gone; -1 when it can't be read."""
    h = _OpenProcess(SYNC_QUERY, False, pid)
    if not h:
        return None if C.get_last_error() == 87 else -1
    if born(h) != created or _WaitOne(h, 0) == 0:
        _CloseHandle(h)
        return None
    return h


def me() -> dict:
    h = _OpenProcess(SYNC_QUERY, False, os.getpid())
    try:
        return {"pid": os.getpid(), "born": born(h)}
    finally:
        _CloseHandle(h)


def steady(fn):
    """fn(), tried again while Windows refuses it because someone has the file open for a moment
    (a reader blocks an unlink or a replace; a file being deleted blocks a read)."""
    for _ in range(100):
        try:
            return fn()
        except PermissionError:
            time.sleep(0.02)
    return fn()


class Lock:
    def __init__(self, base: Path):
        self.base = base
        self.dir = base / "pytest.lock"
        self.log = base / "pytest.lock.log"
        self.owner = base / "pytest.lock.owner"
        self.queue = base / "pytest.lock.queue"
        self.queue.mkdir(parents=True, exist_ok=True)
        self.held = None  # the handle on pytest.lock\held, open for the whole hold
        self.said_vanished: set[str] = set()
        name = hashlib.sha256(str(base.resolve()).lower().encode()).hexdigest()[:16]
        self.mutex = _CreateMutex(None, False, f"Local\\test-lock-{name}")
        if not self.mutex:
            raise C.WinError(C.get_last_error())

    def say(self, lane: str, verb: str, rest: str) -> None:
        """One line, appended in one atomic write."""
        line = f"{utc()} {lane} {verb} {rest}\n"
        data = line.encode("utf-8")
        h = _CreateFile(str(self.log), 0x4, 0x7, None, 4, 0x80, None)  # append, share all, open-always
        if h == INVALID:
            raise C.WinError(C.get_last_error())
        n = W.DWORD()
        ok = _WriteFile(h, data, len(data), C.byref(n), None)
        _CloseHandle(h)
        if not ok or n.value != len(data):
            raise OSError("the lock log could not be written")
        print(line, end="", flush=True)

    # -- the line ------------------------------------------------------------------------------
    def enter(self, lane: str, what: str) -> str:
        me_ = me()
        ticket = f"{time.time_ns():020d}-{me_['pid']}"
        tmp = self.base / f"pytest.lock.{ticket}.tmp"
        tmp.write_text(json.dumps({**me_, "lane": lane, "what": what}), encoding="utf-8")
        tmp.rename(self.queue / f"{ticket}.json")
        return ticket

    def leave(self, ticket: str) -> None:
        steady(lambda: (self.queue / f"{ticket}.json").unlink(missing_ok=True))

    def tickets(self) -> list[tuple[str, dict]]:
        out = []
        for p in sorted(self.queue.glob("*.json")):
            try:
                out.append((p.stem, json.loads(steady(lambda p=p: p.read_text(encoding="utf-8")))))
            except FileNotFoundError:
                pass
        return out

    def ahead(self, ticket: str) -> list[tuple[str, dict, int]]:
        """Live tickets ahead, with handles. A ticket whose process is gone is withdrawn."""
        out = []
        for name, t in self.tickets():
            if name >= ticket:
                continue
            h = open_process(t["pid"], t["born"])
            if h is None:
                try:
                    steady((self.queue / f"{name}.json").unlink)
                except FileNotFoundError:
                    continue
                self.say(t["lane"], "withdraws", f'{name} why="its process is gone"')
            else:
                out.append((name, t, h))
        return out

    # -- the lock ------------------------------------------------------------------------------
    @contextlib.contextmanager
    def short(self):
        """Held for a few file operations only, so reading the owner and acting on it is one step.
        Windows gives it on when a process dies inside."""
        if _WaitOne(self.mutex, 30000) not in (0, 0x80):
            raise OSError("the lock tool's short mutex was not free within 30 s")
        try:
            yield
        finally:
            _ReleaseMutex(self.mutex)

    def holder(self) -> dict | None:
        """The owner record, only if it describes the directory that is there now."""
        try:
            o = json.loads(steady(lambda: self.owner.read_text(encoding="utf-8")))
            if o.get("released"):
                return None
            return o if steady(lambda: os.stat(self.dir)).st_ino == o["dir_id"] else None
        except (FileNotFoundError, ValueError, KeyError):
            return None

    def try_take(self, lane: str, ticket: str) -> bool:
        with self.short():
            return self._try_take(lane, ticket)

    def _try_take(self, lane: str, ticket: str) -> bool:
        try:
            os.mkdir(self.dir)
        except (FileExistsError, PermissionError):  # PermissionError: the old one is being deleted
            return False
        try:
            rec = {**me(), "lane": lane, "ticket": ticket, "dir_id": os.stat(self.dir).st_ino,
                   "taken": utc()}
            tmp = self.base / f"pytest.lock.owner.{ticket}.tmp"
            tmp.write_text(json.dumps(rec), encoding="utf-8")
            steady(lambda: os.replace(tmp, self.owner))
            self._hold()
        except BaseException:
            # this call made it: never leave a directory nobody owns
            self._drop_held()
            os.rmdir(self.dir)
            raise
        return True

    def _hold(self) -> None:
        """Keep pytest.lock/held open, read/write sharing but NOT delete sharing, until we let go
        or die: nobody can delete `held`, so nobody can remove the directory."""
        h = _CreateFile(str(self.dir / "held"), 0xC0000000, 0x3, None, 2, 0x80, None)
        if h == INVALID or h is None:
            raise C.WinError(C.get_last_error())
        self.held = h

    def _drop_held(self) -> None:
        """Close the handle if open, then delete `held` if it is there."""
        if self.held is not None:
            _CloseHandle(self.held)
            self.held = None
        steady(lambda: (self.dir / "held").unlink(missing_ok=True))

    def let_go(self, ticket: str) -> bool:
        """The directory goes first, so a waiter that wakes on the log line finds it gone."""
        with self.short():
            return self._let_go(ticket)

    def _let_go(self, ticket: str) -> bool:
        o = self.holder()
        if not o or o["ticket"] != ticket:
            return False
        try:
            self._drop_held()
            steady(lambda: os.rmdir(self.dir))
        except OSError:
            return False
        # The owner record stays, marked released: it names a directory id that no longer
        # exists, so it says nothing. Removing it here could remove the next taker's.
        try:
            tmp = self.base / f"pytest.lock.owner.{ticket}.rel.tmp"
            tmp.write_text(json.dumps({**o, "released": True}), encoding="utf-8")
            steady(lambda: os.replace(tmp, self.owner))
        except OSError:
            pass
        return True

    def raw_owner(self) -> dict | None:
        try:
            return json.loads(steady(lambda: self.owner.read_text(encoding="utf-8")))
        except (FileNotFoundError, ValueError):
            return None

    def vanished(self, o: dict) -> None:
        """The alarm: the directory of a live holder is gone and this tool did not remove it.
        Once per ticket."""
        t = o["ticket"]
        if t in self.said_vanished:
            return
        self.said_vanished.add(t)
        try:
            tail = self.log.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
        except FileNotFoundError:
            tail = []
        if any(f" vanished {t} " in line for line in tail):
            return
        self.say(o["lane"], "vanished",
                 f'{t} holder_pid={o["pid"]} seen_by={os.getpid()} '
                 'what="the lock directory is gone while its holder runs"')

    def check_vanished(self) -> None:
        """Called in wait_and_take: the owner record names a live holder, and pytest.lock is gone."""
        with self.short():
            if self.dir.exists():
                return
            try:
                o = json.loads(steady(lambda: self.owner.read_text(encoding="utf-8")))
                if o.get("released"):
                    return
                h = open_process(o["pid"], o["born"])
            except (FileNotFoundError, ValueError, KeyError):
                return
            if h is None:
                return
            if h != -1:
                _CloseHandle(h)
        self.vanished(o)

    def clear_dead_holder(self) -> None:
        o = self.holder()
        if not o:
            return
        h = open_process(o["pid"], o["born"])
        if h is not None:
            if h != -1:
                _CloseHandle(h)
            return
        if self.let_go(o["ticket"]):
            self.say(o["lane"], "release",
                     f'{o["ticket"]} rc=gone {who()} holder_pid={o["pid"]} why="its process is gone"')

    def wait_and_take(self, lane: str, ticket: str, deadline: float) -> str:
        """'' when taken, else why not."""
        notes = []
        for d in (self.base, self.queue):
            n = _FirstChange(str(d), False, NAMES)
            if n == INVALID:
                raise C.WinError(C.get_last_error())
            notes.append(n)
        nxt = _sig("FindNextChangeNotification", W.BOOL, W.HANDLE)
        try:
            while True:
                # Re-arm BEFORE looking, so a change during the look still wakes us.
                for n in notes:
                    while _WaitOne(n, 0) == 0:
                        nxt(n)
                if not (self.queue / f"{ticket}.json").exists():
                    return "withdrawn by request"
                self.clear_dead_holder()
                self.check_vanished()
                ahead = self.ahead(ticket)
                handles = [h for _, _, h in ahead if h != -1]
                try:
                    if not ahead and self.try_take(lane, ticket):
                        return ""
                    o = self.holder()
                    if o:
                        h = open_process(o["pid"], o["born"])
                        if h not in (None, -1):
                            handles.append(h)
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return "--max-wait passed"
                    if o and h is None:  # it ended during the look; look again shortly
                        left = min(left, 1)
                    allh = (notes + handles)[:64]
                    arr = (W.HANDLE * len(allh))(*allh)
                    r = _WaitMany(len(allh), arr, False, int(min(left * 1000, 2**31)))
                    if r == 0xFFFFFFFF:
                        raise C.WinError(C.get_last_error())
                finally:
                    for h in handles:
                        _CloseHandle(h)
        finally:
            for n in notes:
                _CloseChange(n)


def seconds(text: str) -> int:
    m = re.fullmatch(r"(\d+)(s|m)", text)
    if not m or int(m[1]) == 0:
        raise argparse.ArgumentTypeError("give a whole number of s or m, above 0: 90s or 4m")
    return int(m[1]) * (60 if m[2] == "m" else 1)


def _gate() -> int:
    """The child: waits until it is inside the job, then runs the command."""
    if sys.stdin.read(1) != "g":
        return 75
    try:
        # which: so that npx and vitest, which are .cmd files, can be named plainly
        cmd = [shutil.which(sys.argv[2]) or sys.argv[2], *sys.argv[3:]]
        return subprocess.call(cmd, stdin=subprocess.DEVNULL)
    except OSError as e:
        print(f"the command could not start: {e}", flush=True)
        return 127


def execute(cmd: list[str], stop: int) -> tuple[int, bool]:
    """(rc, stopped). The whole process tree is in one job: it ends with us, or at `stop`."""
    job = _CreateJob(None, None)
    info = _Extended()
    info.Basic.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    if not job or not _SetJob(job, 9, C.byref(info), C.sizeof(info)):
        raise C.WinError(C.get_last_error())
    exe = getattr(sys, "_base_executable", None) or sys.executable  # never the venv launcher
    p = subprocess.Popen([exe, "-I", os.path.abspath(__file__), "_gate", *cmd],
                         stdin=subprocess.PIPE, text=True)
    if not _AssignJob(job, int(p._handle)):
        err = C.get_last_error()
        p.stdin.close()
        p.wait()
        raise C.WinError(err)
    stopped = False
    try:
        p.stdin.write("g")
        p.stdin.close()
        try:
            rc = p.wait(timeout=stop)
        except subprocess.TimeoutExpired:
            stopped, rc = True, 124
    finally:
        # Also after a normal end: nothing the run started outlives its hold of the lock.
        _EndJob(job, 124)
        p.wait()
        _CloseHandle(job)
    return rc, stopped


def run(lock: Lock, a) -> int:
    what = " ".join(a.what.split()).replace('"', "'")
    if not LANE.match(a.lane):
        print("--lane is <repo>/<branch>, e.g. invincible-agent/lane/01", file=sys.stderr)
        return 2
    if not what or EVENT.search(what):
        print("--what is empty, or reads like a log event (a lane name beside a verb); reword it",
              file=sys.stderr)
        return 2
    stop = a.expect * STOP_FACTOR
    bounds = f"expect={a.expect}s stop={stop}s"
    start = time.monotonic()
    ticket = lock.enter(a.lane, what)
    taken = False
    rc, why = 75, "interrupted"
    try:
        n = len([1 for name, _ in lock.tickets() if name < ticket]) + (1 if lock.dir.exists() else 0)
        lock.say(a.lane, "waits", f'{ticket} {bounds} ahead={n} what="{what}"')
        why = "an error in the tool"
        why = lock.wait_and_take(a.lane, ticket, start + a.max_wait)
        if why:
            if why == "--max-wait passed":
                o = lock.holder()
                by = f'{o["lane"]} {o["ticket"]} since {o.get("taken", "?")}' if o else \
                    "an older form (no owner record) since ?"
                print(f"lock.py: waited {int((time.monotonic() - start) // 60)}m for the test lock "
                      f"without getting it; held by {by}. Not run. Report this; do not remove the lock.",
                      file=sys.stderr, flush=True)
            return 75
        taken = True
        lock.leave(ticket)
        lock.say(a.lane, "take",
                 f'{ticket} {bounds} waited={int(time.monotonic() - start)}s {who()} what="{what}"')
        began = time.monotonic()
        rc, stopped = execute(a.cmd, stop)
        took = int(time.monotonic() - began)
        note = " STOPPED-AT-3X" if stopped else (" OVER-ESTIMATE" if took > a.expect else "")
        ended = f'rc={rc} ran={took}s{note}'
        return rc
    except KeyboardInterrupt:
        ended, why = "rc=interrupted", "interrupted"
        return 75
    except BaseException:
        ended = "rc=tool-error"
        raise
    finally:
        lock.leave(ticket)
        # Ctrl-C between the mkdir and the line above must not keep the lock.
        o = lock.holder()
        mine = bool(o and o["ticket"] == ticket)
        if taken or mine:
            if lock.let_go(ticket):
                lock.say(a.lane, "release", f'{ticket} {ended} {who()} what="{what}"')
            else:
                raw = lock.raw_owner()
                if not lock.dir.exists() and raw and raw["ticket"] == ticket:
                    lock.vanished(raw)
                print(f"LOCK NOT LET GO: {lock.dir} is not the directory this run took, or is "
                      "not empty. Report this to the lock's owner, invincible-agent/lane/01; do not delete it.", file=sys.stderr)
                lock.say(a.lane, "release", f'{ticket} {ended} NOT-LET-GO {who()} what="{what}"')
                os._exit(70)
        else:
            lock.say(a.lane, "withdraws", f'{ticket} why="{why}"')


def status(lock: Lock) -> int:
    o = lock.holder()
    if o:
        h = open_process(o["pid"], o["born"])
        print("HELD by", o["lane"], o["ticket"], "" if h else "(its process is gone)")
    elif lock.dir.exists():
        print("HELD by an older form (no owner record)")
    else:
        print("FREE")
    for name, t in lock.tickets():
        if o and name == o["ticket"]:
            continue
        h = open_process(t["pid"], t["born"])
        print("  in line:", name, t["lane"], t["what"], "" if h else "(its process is gone)")
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "_gate":
        return _gate()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="lock.py")
    ap.add_argument("--dir", default=str(default_base()),
                    help="for this tool's own tests only")
    sub = ap.add_subparsers(dest="do", required=True)
    r = sub.add_parser("run")
    r.add_argument("--lane", required=True)
    r.add_argument("--what", required=True)
    r.add_argument("--expect", required=True, type=seconds, help="90s or 4m; the run is stopped at 3x it")
    r.add_argument("--max-wait", type=seconds, default=4 * 3600, help="default 240m")
    r.add_argument("cmd", nargs=argparse.REMAINDER)
    sub.add_parser("status")
    w = sub.add_parser("withdraw")
    w.add_argument("ticket")
    a = ap.parse_args()
    lock = Lock(Path(a.dir))
    if a.do == "status":
        return status(lock)
    if a.do == "withdraw":
        if not re.fullmatch(r"\d{20}-\d+", a.ticket) or not (lock.queue / f"{a.ticket}.json").exists():
            print("no such ticket in line", file=sys.stderr)
            return 2
        lock.leave(a.ticket)  # its waiter wakes, logs `withdraws` and exits 75
        return 0
    if a.cmd[:1] == ["--"]:
        a.cmd = a.cmd[1:]
    if not a.cmd:
        ap.error("give the command after --")
    return run(lock, a)


if __name__ == "__main__":
    sys.exit(main())
