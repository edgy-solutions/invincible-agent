"""The fleet's one test lock: waits in line, takes, runs, stops at 3x the estimate, releases.

Owner: invincible-agent/lane/01. The source is `scripts/test_lock/` in invincible-agent; the
installed copy, which every project on this machine runs, is `~/.test-lock/lock.py` (put there by
`scripts/test_lock/install.py`). Its state lives under `~/.test-lock/state` unless TEST_LOCK_DIR
names another base. Standard library only; Windows and Linux, one file, the same commands. Every
lane of every project uses it for every test run: pytest, vitest and dag-tools suites, single
files included.

    <any python 3.10+> -I lock.py run --lane invincible-agent/lane/01 --what "text" --expect 4m -- CMD [ARGS...]
    <any python 3.10+> -I lock.py status
    <any python 3.10+> -I lock.py withdraw TICKET

`run` exits with CMD's own code. Its own codes: 2 bad usage (also: a system that is neither
Windows nor Linux), 70 the lock could not be let go, 75 not run (withdrawn, or --max-wait passed),
124 stopped at 3x the estimate, 127 the command could not start.

THE LOG has one line format, lane first, and `what` is always last:
    <UTC> <lane> waits     <ticket> expect=240s stop=720s ahead=2 what="..."
    <UTC> <lane> take      <ticket> expect=240s stop=720s waited=31s pid=P exe=python.exe ppid=Q what="..."
    <UTC> <lane> release   <ticket> rc=0 ran=200s pid=P exe=python.exe ppid=Q what="..."
    <UTC> <lane> release   <ticket> rc=gone pid=P exe=python.exe ppid=Q holder_pid=D why="..."
    <UTC> <lane> withdraws <ticket> why="..."
    <UTC> <lane> vanished  <ticket> holder_pid=D seen_by=P what="..."
pid/exe/ppid name the process that took or removed the lock. `vanished` is the alarm: the lock's
mark (Windows: the directory `pytest.lock`; Linux: the lock file) went while its holder still
ran, and nothing here removed it.

HOW IT WAITS. Nobody reads the log to wake. A run leaves a ticket file and waits on the PROCESSES
of the tickets ahead of it, on the holder's process, and on change notifications for the two
directories (Windows) or a half-second poll (Linux). A lane that dies in line, or is stopped, is
out of the line at once.

HOW IT EXCLUDES. A KERNEL LOCK held for the life of the run: Windows a byte-range lock on
`pytest.lock.kernel`, Linux `flock` on `linux.lock`. The system frees it when the holder's process
dies, and nothing can take it from a live holder. The tickets only decide the order. Exclusion
holds only between users of the SAME base directory: an older holder on its own base does not
exclude this tool, which is why `install.py --retire` guards the old base and swaps the old file
for the forwarder in one step.
  Windows also keeps the directory `pytest.lock` with `held` in it, open without delete sharing,
for the whole hold: an older lock.py already running, and a hand-made `mkdir`, are still excluded,
and `rmdir` / `rm -rf` of a live holder's directory fail. A directory this tool did not make is
never removed.
  Linux has no directory: the mark is the lock file itself, and its inode is in the owner record.

A DEAD HOLDER is cleared only by a process that holds the kernel lock, so a record cannot go
stale. It is cleared and logged only if it describes the mark that is there now.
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
from pathlib import Path

WINDOWS = os.name == "nt"


def default_base() -> Path:
    env = os.environ.get("TEST_LOCK_DIR")
    return Path(env) if env else Path.home() / ".test-lock" / "state"


STOP_FACTOR = 3
LANE = re.compile(r"^[a-z0-9][\w.-]*(/[A-Za-z0-9][\w.-]*)+$")
# A `what` that reads like a log event woke a waiter on 2026-11-29.
EVENT = re.compile(r"(?i)\b(lane\S*|fin|saf|gov|perf|cortex)['\"]?\s+(waits|take|release|withdraws)\b"
                   r"|\b(release|take|waits|withdraws)\s+lane")

# -- the platform layer: both blocks define the same names ---------------------------------------
# open_process(pid, born): truthy while that very process runs; None when gone; -1 when it can't
#   be told. close_process(h) closes a Windows handle (nothing on Linux); takes None and -1.
# me(), parent_pid(pid), kernel_path(base), kernel_try(path) -> fd | None, append(path, data),
#   Short(base) (a context manager: the short mutex), Wake(dirs): arm / wait / close.
#   kernel_free(fd) and who() are below, the same on both.
if WINDOWS:
    import msvcrt
    from ctypes import wintypes as W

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
    _NextChange = _sig("FindNextChangeNotification", W.BOOL, W.HANDLE)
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

    class _Basic(C.Structure):
        _fields_ = [("a", C.c_int64), ("b", C.c_int64), ("LimitFlags", W.DWORD), ("c", C.c_size_t),
                    ("d", C.c_size_t), ("e", W.DWORD), ("f", C.c_size_t), ("g", W.DWORD),
                    ("h", W.DWORD)]

    class _Extended(C.Structure):
        _fields_ = [("Basic", _Basic), ("io", C.c_uint64 * 6), ("m", C.c_size_t * 4)]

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

    def _born(handle) -> int:
        t = [W.FILETIME() for _ in range(4)]
        if not _GetProcessTimes(handle, *[C.byref(x) for x in t]):
            raise C.WinError(C.get_last_error())
        return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime

    def open_process(pid: int, born: int):
        h = _OpenProcess(SYNC_QUERY, False, pid)
        if not h:
            return None if C.get_last_error() == 87 else -1
        if _born(h) != born or _WaitOne(h, 0) == 0:
            _CloseHandle(h)
            return None
        return h

    def close_process(h) -> None:
        if h not in (None, -1):
            _CloseHandle(h)

    def me() -> dict:
        h = _OpenProcess(SYNC_QUERY, False, os.getpid())
        try:
            return {"pid": os.getpid(), "born": _born(h)}
        finally:
            _CloseHandle(h)

    def kernel_path(base: Path) -> Path:
        return base / "pytest.lock.kernel"

    def kernel_try(path) -> int | None:
        """An fd holding the lock, or None at once. The CRT opens without delete sharing, so the
        file cannot be deleted while it is held."""
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_BINARY | os.O_NOINHERIT)
        except PermissionError:
            return None
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            os.close(fd)
            return None
        return fd

    def append(path, data: bytes) -> None:
        h = _CreateFile(str(path), 0x4, 0x7, None, 4, 0x80, None)  # append, share all, open-always
        if h == INVALID:
            raise C.WinError(C.get_last_error())
        n = W.DWORD()
        ok = _WriteFile(h, data, len(data), C.byref(n), None)
        _CloseHandle(h)
        if not ok or n.value != len(data):
            raise OSError("the lock log could not be written")

    class Short:
        """The short mutex: held for a few file operations only. Windows gives it on when a
        process dies inside."""

        def __init__(self, base: Path):
            name = hashlib.sha256(str(base.resolve()).lower().encode()).hexdigest()[:16]
            self.h = _CreateMutex(None, False, f"Local\\test-lock-{name}")
            if not self.h:
                raise C.WinError(C.get_last_error())

        def __enter__(self):
            if _WaitOne(self.h, 30000) not in (0, 0x80):
                raise OSError("the lock tool's short mutex was not free within 30 s")

        def __exit__(self, *exc):
            _ReleaseMutex(self.h)

    class Wake:
        """Waits for a change in one of `dirs`, or the end of one of the processes."""

        def __init__(self, dirs):
            self.notes = []
            try:
                for d in dirs:
                    n = _FirstChange(str(d), False, NAMES)
                    if n == INVALID:
                        raise C.WinError(C.get_last_error())
                    self.notes.append(n)
            except BaseException:
                self.close()
                raise

        def arm(self) -> None:
            """Re-arm BEFORE looking, so a change during the look still wakes us."""
            for n in self.notes:
                while _WaitOne(n, 0) == 0:
                    _NextChange(n)

        def wait(self, processes, seconds: float) -> None:
            allh = (self.notes + list(processes))[:64]
            arr = (W.HANDLE * len(allh))(*allh)
            if _WaitMany(len(allh), arr, False, int(min(seconds * 1000, 2**31))) == 0xFFFFFFFF:
                raise C.WinError(C.get_last_error())

        def close(self) -> None:
            for n in self.notes:
                _CloseChange(n)
            self.notes = []

else:
    import fcntl
    import signal

    PR_SET_PDEATHSIG, PR_SET_CHILD_SUBREAPER = 1, 36

    def parent_pid(pid: int) -> str:
        return str(os.getppid())

    def stat_fields(pid) -> list[str]:
        """The fields of /proc/<pid>/stat after the name, from field 3. The name is raw bytes, any
        bytes: a strict read raises on one that is not UTF-8. Parsed after the LAST ')'."""
        s = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        return s[s.rindex(")") + 2:].split()

    def _stat(pid: int):
        """(state, starttime); None if unreadable."""
        try:
            f = stat_fields(pid)
        except OSError:
            return None
        return f[0], f[19]  # fields 3 and 22

    def _boot() -> str:
        return Path("/proc/sys/kernel/random/boot_id").read_text()[:8]

    def open_process(pid: int, born: str):
        st = _stat(pid)
        if st is None:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return None
            except OSError:
                pass
            return -1
        return None if st[0] in "ZX" or f"{_boot()}:{st[1]}" != born else True

    def close_process(h) -> None:
        pass

    def me() -> dict:
        return {"pid": os.getpid(), "born": f"{_boot()}:{_stat(os.getpid())[1]}"}

    def kernel_path(base: Path) -> Path:
        # Lanes now run everything under `flock -w 14400 -E 75 ~/.test-lock/linux.lock <cmd>`.
        # Locking that same file makes the two forms exclude each other, so lanes can move to
        # this tool one at a time.
        if base.name == "state" and base.parent.name == ".test-lock":
            return base.parent / "linux.lock"
        return base / "linux.lock"

    def kernel_try(path) -> int | None:
        """An fd holding the lock, or None at once."""
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        try:
            a, b = os.fstat(fd), os.stat(path)
        except FileNotFoundError:  # removed between open and lock
            os.close(fd)
            return None
        if (a.st_ino, a.st_dev) != (b.st_ino, b.st_dev):  # replaced between open and lock
            os.close(fd)
            return None
        return fd

    def append(path, data: bytes) -> None:
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
        try:
            n = os.write(fd, data)
        finally:
            os.close(fd)
        if n != len(data):
            raise OSError("the lock log could not be written")

    class Short:
        """The short mutex: flock on pytest.lock.short, tried every 0.02 s for up to 30 s."""

        def __init__(self, base: Path):
            self.fd = os.open(base / "pytest.lock.short", os.O_RDWR | os.O_CREAT, 0o600)

        def __enter__(self):
            end = time.monotonic() + 30
            while True:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    if time.monotonic() >= end:
                        raise OSError("the lock tool's short mutex was not free within 30 s")
                    time.sleep(0.02)

        def __exit__(self, *exc):
            fcntl.flock(self.fd, fcntl.LOCK_UN)

    class Wake:
        def __init__(self, dirs):
            pass

        def arm(self) -> None:
            pass

        def wait(self, processes, seconds: float) -> None:
            time.sleep(min(seconds, 0.5))

        def close(self) -> None:
            pass

    def prctl(option: int, arg: int) -> None:
        if C.CDLL(None, use_errno=True).prctl(option, arg, 0, 0, 0) != 0:
            raise OSError(C.get_errno(), "prctl failed")

    def descendants(pid: int) -> list[int]:
        """Live (not zombie) descendants of pid, by one scan of /proc/*/stat."""
        kids: dict[int, list[int]] = {}
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    st = stat_fields(name)
                except (OSError, ValueError):
                    continue
                if st[0] not in "ZX":
                    kids.setdefault(int(st[1]), []).append(int(name))
        out, todo = [], [pid]
        while todo:
            for c in kids.get(todo.pop(), []):
                out.append(c)
                todo.append(c)
        return out

    def end_tree(pid: int) -> None:
        """SIGKILL every descendant of pid and reap what is ours, until two scans in a row find
        none (or 30 s)."""
        quiet, end = 0, time.monotonic() + 30
        while quiet < 2 and time.monotonic() < end:
            found = descendants(pid)
            for d in found:
                try:
                    os.kill(d, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            while True:
                try:
                    if os.waitpid(-1, os.WNOHANG)[0] == 0:
                        break
                except ChildProcessError:
                    break
            quiet = 0 if found else quiet + 1
            time.sleep(0.01)

    def _gate_stop(signum, frame) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        end_tree(os.getpid())
        os._exit(124)

def kernel_free(fd: int) -> None:
    os.close(fd)


def who() -> str:
    """The fields that name the process doing a take or a release."""
    exe = os.path.basename(sys.executable) or "?"
    return f"pid={os.getpid()} exe={exe} ppid={parent_pid(os.getpid())}"


def utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def alive(o: dict):
    """open_process for an owner record; None when it names no process."""
    try:
        return open_process(o["pid"], o["born"])
    except (KeyError, TypeError):
        return None


def steady(fn):
    """fn(), tried again while Windows refuses it because someone has the file open for a moment
    (a reader blocks an unlink or a replace; a file being deleted blocks a read)."""
    for _ in range(100):
        try:
            return fn()
        except PermissionError:
            time.sleep(0.02)
    return fn()


class _No(Exception):
    """A take that is refused: someone else holds the lock, or the record says so."""


class Lock:
    """Two things must each fail before two holders are possible: the kernel lock, and the owner
    record naming a live process. A taker holds the kernel lock before it reads the record, and
    refuses while the record names a process that runs."""

    def __init__(self, base: Path):
        self.base = base
        self.dir = base / "pytest.lock"
        self.kernel = kernel_path(base)
        self.mark = self.dir if WINDOWS else self.kernel  # what says "this record is the lock now"
        self.log = base / "pytest.lock.log"
        self.owner = base / "pytest.lock.owner"
        self.queue = base / "pytest.lock.queue"
        self.queue.mkdir(parents=True, exist_ok=True)
        self.held = None  # Windows: the handle on pytest.lock\held, open for the whole hold
        self.fd = None  # the kernel lock, open for the whole hold
        self.said_vanished: set[str] = set()
        self._short = Short(base)

    def note(self, lane: str, verb: str, rest: str) -> str:
        """One line, appended to the log in one atomic write."""
        line = f"{utc()} {lane} {verb} {rest}\n"
        append(self.log, line.encode("utf-8"))
        return line

    def say(self, lane: str, verb: str, rest: str) -> None:
        print(self.note(lane, verb, rest), end="", flush=True)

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
    def short(self):
        """Held for a few file operations only, so reading the owner and acting on it is one step."""
        return self._short

    def mark_id(self) -> int | None:
        try:
            return steady(lambda: os.stat(self.mark)).st_ino
        except FileNotFoundError:
            return None

    def holder(self) -> dict | None:
        """The owner record, only if it describes the mark that is there now."""
        try:
            o = json.loads(steady(lambda: self.owner.read_text(encoding="utf-8")))
            if o.get("released"):
                return None
            return o if self.mark_id() == o["dir_id"] else None
        except (FileNotFoundError, ValueError, KeyError):
            return None

    def raw_owner(self) -> dict | None:
        try:
            return json.loads(steady(lambda: self.owner.read_text(encoding="utf-8")))
        except (FileNotFoundError, ValueError):
            return None

    def in_use(self) -> bool:
        with self.short():
            if WINDOWS and self.dir.exists():
                return True
            fd = kernel_try(self.kernel)
            if fd is None:
                return True
            kernel_free(fd)
            return False

    def try_take(self, lane: str, ticket: str) -> bool:
        with self.short():
            return self._try_take(lane, ticket)

    def _try_take(self, lane: str, ticket: str) -> bool:
        fd = kernel_try(self.kernel)
        if fd is None:
            return False
        made = tmp = None
        try:
            o = self.raw_owner()
            if o and not o.get("released") and o.get("ticket") != ticket:
                h = alive(o)
                close_process(h)
                if h not in (None, -1):  # an older lock.py still running, or the mark was removed
                    raise _No
                if self.holder():  # its holder is dead
                    if not self._let_go(o["ticket"]):
                        raise _No
                    self.say(o["lane"], "release",
                             f'{o["ticket"]} rc=gone {who()} holder_pid={o["pid"]} '
                             'why="its process is gone"')
            if WINDOWS:
                if self.dir.exists():
                    # With `held`: this tool's, and no live run has it (we hold the kernel lock).
                    # Without: an older form's or hand-made, never removed.
                    if not (self.dir / "held").exists():
                        raise _No
                    try:
                        steady((self.dir / "held").unlink)
                        steady(lambda: os.rmdir(self.dir))
                    except OSError:
                        raise _No
                # Made whole and renamed in, so a death leaves no directory that reads as an older form's.
                tmp = self.base / f"pytest.lock.{ticket}.tmp"
                os.mkdir(tmp)
                (tmp / "held").write_bytes(b"")
                try:
                    os.rename(tmp, self.dir)
                except (FileExistsError, PermissionError):
                    raise _No
                made = True
                self._hold()
            rec = {**me(), "lane": lane, "ticket": ticket, "taken": utc(),
                   "dir_id": os.stat(self.dir).st_ino if WINDOWS else os.fstat(fd).st_ino}
            tmp2 = self.base / f"pytest.lock.owner.{ticket}.tmp"
            tmp2.write_text(json.dumps(rec), encoding="utf-8")
            steady(lambda: os.replace(tmp2, self.owner))
        except BaseException as e:
            with contextlib.suppress(OSError):
                if made:
                    self._drop_held()
                    os.rmdir(self.dir)
                if tmp:
                    shutil.rmtree(tmp, ignore_errors=True)
            kernel_free(fd)
            if isinstance(e, _No):
                return False
            raise
        self.fd = fd
        return True

    def _hold(self) -> None:
        """Keep pytest.lock/held open, read/write sharing but NOT delete sharing, until we let go
        or die: nobody can delete `held`, so nobody can remove the directory."""
        h = _CreateFile(str(self.dir / "held"), 0xC0000000, 0x3, None, 3, 0x80, None)
        if h == INVALID or h is None:
            raise C.WinError(C.get_last_error())
        self.held = h

    def _drop_held(self) -> None:
        """Close the handle if open, then delete `held` if it is there."""
        if self.held is not None:
            _CloseHandle(self.held)
            self.held = None
        steady(lambda: (self.dir / "held").unlink(missing_ok=True))

    def let_go(self, ticket: str, lane: str, rest: str) -> bool:
        """The mark goes first, then the record is marked released, then the kernel lock is
        freed, then the release line is logged, all inside the short mutex: a waiter that wakes on
        the directory change gets the mutex only after the kernel lock is free, and its `take`
        line never comes before our `release`, which would read as two holders. A line that cannot
        be written keeps neither lock and does not change the run's exit code."""
        line = lost = None
        with self.short():
            if not self._let_go(ticket):
                return False
            try:
                line = self.note(lane, "release", f"{ticket} {rest}")
            except OSError as e:
                lost = e
        # Printed outside: a reader that has stopped reading blocks only us.
        if lost:
            print(f"lock.py: {ticket} let go, but its release could not be logged: {lost}", file=sys.stderr, flush=True)
        else:
            print(line, end="", flush=True)
        return True

    def _let_go(self, ticket: str) -> bool:
        o = self.holder()
        if not o or o["ticket"] != ticket:
            return False
        if WINDOWS:
            try:
                self._drop_held()
                steady(lambda: os.rmdir(self.dir))
            except OSError:
                return False
        # The owner record stays, marked released: it names a mark id that no longer exists, so
        # it says nothing. Removing it here could remove the next taker's.
        try:
            tmp = self.base / f"pytest.lock.owner.{ticket}.rel.tmp"
            tmp.write_text(json.dumps({**o, "released": True}), encoding="utf-8")
            steady(lambda: os.replace(tmp, self.owner))
        except OSError:
            pass
        if self.fd is not None:
            kernel_free(self.fd)
            self.fd = None
        return True

    def vanished(self, o: dict) -> None:
        """The alarm: the mark of a live holder is gone and this tool did not remove it.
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
        what = ("the lock directory is gone while its holder runs" if WINDOWS else
                "the lock file was removed or replaced while its holder runs")
        self.say(o["lane"], "vanished", f'{t} holder_pid={o["pid"]} seen_by={os.getpid()} what="{what}"')

    def check_vanished(self) -> None:
        """Called in wait_and_take: the owner record names a live holder, and the mark is gone."""
        with self.short():
            o = self.raw_owner()
            if not o or o.get("released"):
                return
            h = alive(o)
            close_process(h)
            if h is None or self.mark_id() == o.get("dir_id"):
                return
        self.vanished(o)

    def wait_and_take(self, lane: str, ticket: str, deadline: float) -> str:
        """'' when taken, else why not."""
        wake = Wake([self.base, self.queue])
        try:
            while True:
                wake.arm()
                if not (self.queue / f"{ticket}.json").exists():
                    return "withdrawn by request"
                self.check_vanished()
                ahead = self.ahead(ticket)
                procs = [h for _, _, h in ahead if h != -1]
                try:
                    if not ahead and self.try_take(lane, ticket):
                        return ""
                    o = self.holder()
                    h = alive(o) if o else None
                    live = h not in (None, -1)
                    if live:
                        procs.append(h)
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return "--max-wait passed"
                    if not live and not ahead:
                        # Nothing to wait on: the system may free a dead process's lock a moment
                        # after it ends, and a bare flock holder gives no signal.
                        left = min(left, 1)
                    wake.wait(procs, left)
                finally:
                    for h in procs:
                        close_process(h)
        finally:
            wake.close()


def seconds(text: str) -> int:
    m = re.fullmatch(r"(\d+)(s|m)", text)
    if not m or int(m[1]) == 0:
        raise argparse.ArgumentTypeError("give a whole number of s or m, above 0: 90s or 4m")
    return int(m[1]) * (60 if m[2] == "m" else 1)


def _gate() -> int:
    """The child: waits until it is inside the job (Linux: until its signal, its subreaper and its
    death signal are set), then runs the command."""
    if not WINDOWS:
        signal.signal(signal.SIGTERM, _gate_stop)
        prctl(PR_SET_CHILD_SUBREAPER, 1)
        prctl(PR_SET_PDEATHSIG, int(signal.SIGTERM))
    if sys.stdin.read(1) != "g":
        return 75
    try:
        # which: so that npx and vitest, which are .cmd files, can be named plainly
        cmd = [shutil.which(sys.argv[2]) or sys.argv[2], *sys.argv[3:]]
        if WINDOWS:
            return subprocess.call(cmd, stdin=subprocess.DEVNULL)
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
    except OSError as e:
        print(f"the command could not start: {e}", flush=True)
        return 127
    rc = p.wait()
    end_tree(os.getpid())
    return rc if rc >= 0 else 128 - rc


def execute(cmd: list[str], stop: int, fd: int | None = None) -> tuple[int, bool]:
    """(rc, stopped). The whole process tree ends with us, or at `stop`. `fd`, Linux: the kernel
    lock, which the gate keeps until it has ended the tree, even if we die."""
    exe = getattr(sys, "_base_executable", None) or sys.executable  # never the venv launcher
    gate = [exe, "-I", os.path.abspath(__file__), "_gate", *cmd]
    if not WINDOWS:
        prctl(PR_SET_CHILD_SUBREAPER, 1)
        p = subprocess.Popen(gate, stdin=subprocess.PIPE, text=True, start_new_session=True,
                             pass_fds=(fd,))
        stopped = False
        try:
            p.stdin.write("g")
            p.stdin.close()
            try:
                rc = p.wait(stop)
            except subprocess.TimeoutExpired:
                stopped, rc = True, 124
                p.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(40)
        finally:
            end_tree(os.getpid())
            p.wait()
        return rc, stopped
    job = _CreateJob(None, None)
    info = _Extended()
    info.Basic.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    if not job or not _SetJob(job, 9, C.byref(info), C.sizeof(info)):
        raise C.WinError(C.get_last_error())
    p = subprocess.Popen(gate, stdin=subprocess.PIPE, text=True)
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
        n = len([1 for name, _ in lock.tickets() if name < ticket]) + (1 if lock.in_use() else 0)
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
        rc, stopped = execute(a.cmd, stop, lock.fd)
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
        # Ctrl-C between the take and the line above must not keep the lock.
        o = lock.holder()
        mine = bool(o and o["ticket"] == ticket)
        if taken or mine:
            if not lock.let_go(ticket, a.lane, f'{ended} {who()} what="{what}"'):
                raw = lock.raw_owner()
                if raw and raw["ticket"] == ticket and lock.mark_id() != raw.get("dir_id"):
                    lock.vanished(raw)
                print(f"LOCK NOT LET GO: {lock.mark} is not the lock this run took, or is not "
                      "empty. Report this to the lock's owner, invincible-agent/lane/01; do not delete it.",
                      file=sys.stderr)
                lock.say(a.lane, "release", f'{ticket} {ended} NOT-LET-GO {who()} what="{what}"')
                os._exit(70)
        else:
            lock.say(a.lane, "withdraws", f'{ticket} why="{why}"')


def status(lock: Lock) -> int:
    o = lock.holder()
    if o:
        h = alive(o)
        close_process(h)
        print("HELD by", o["lane"], o["ticket"], "" if h else "(its process is gone)")
    elif lock.in_use():
        print("HELD by an older form (no owner record)" if WINDOWS else
              "HELD without an owner record (a bare flock on linux.lock?)")
    else:
        print("FREE")
    for name, t in lock.tickets():
        if o and name == o["ticket"]:
            continue
        h = open_process(t["pid"], t["born"])
        close_process(h)
        print("  in line:", name, t["lane"], t["what"], "" if h else "(its process is gone)")
    return 0


def main() -> int:
    if not (WINDOWS or sys.platform.startswith("linux")):
        print("lock.py runs on Windows and Linux only", file=sys.stderr)
        return 2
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
