"""Put the test lock where every project on this machine runs it: ~/.test-lock/.

    <any python 3.10+> -I install.py [--home DIR] [--retire OLD_LOCK_PY]

Copies lock.py and README.md to <home>/.test-lock/, creates <home>/.test-lock/state/, and prints
the first 12 hex of the sha256 of the installed lock.py. Exit 1, copying nothing, while the lock
is held or anyone is in line at the target. --home is for tests; the default is the real home.

--retire OLD_LOCK_PY is the cutover, in one step. An older lock.py keeps its own base directory
(env IA_LOCK_DIR, else DEFAULT_DIR in that file, read with `ast`, never executed), so it and this
tool do not exclude each other. With --retire, install.py takes the old base's `pytest.lock` as a
guard (mkdir), refuses while that exists or while a live process is in line in the old queue
(an unreadable ticket counts as live) or at the new base, installs, replaces OLD_LOCK_PY with
forwarder.py atomically (the old file is kept as OLD_LOCK_PY.pre-forwarder, numbered if that
exists), and removes the guard always, on refusal and on error too. If the old base does not exist
there is no old holder: no guard, no queue check.
Standard library only; Windows and Linux.
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
FORWARDER = SRC / "forwarder.py"


def load_lock():
    spec = importlib.util.spec_from_file_location("test_lock_src", SRC / "lock.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def busy(base: Path) -> str:
    """Why the target is in use, or ''. The status logic of lock.py, pointed at the target."""
    if not base.exists():
        return ""
    m = load_lock()
    lock = m.Lock(base)
    if m.WINDOWS and lock.dir.exists():
        o = lock.holder()
        return f"held by {o['lane']} {o['ticket']}" if o else "held (an older form, or a dead holder)"
    # Linux: a bare flock is not refused; it uses the same lock file, so it and the tool exclude each other.
    o = lock.holder()
    if not m.WINDOWS and o:
        h = m.open_process(o["pid"], o["born"])
        m.close_process(h)
        if h is not None:
            return f"held by {o['lane']} {o['ticket']}"
    for name, t in lock.tickets():
        h = m.open_process(t["pid"], t["born"])
        m.close_process(h)
        if h is not None:
            return f"{t['lane']} is in line ({name})"
    return ""


def old_base(old: Path) -> Path | None:
    """The base the old lock.py uses, without running it: IA_LOCK_DIR, else DEFAULT_DIR."""
    env = os.environ.get("IA_LOCK_DIR")
    if env:
        return Path(env)
    try:
        tree = ast.parse(old.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "DEFAULT_DIR" for t in node.targets):
            try:
                v = ast.literal_eval(node.value)
            except ValueError:
                return None
            return Path(v) if isinstance(v, str) and v else None
    return None


def old_queue_live(queue: Path) -> str:
    """A live (or unreadable) ticket in the old queue, or ''."""
    m = load_lock()
    for p in sorted(queue.glob("*.json")):
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
            h = m.open_process(t["pid"], t["born"])
        except (OSError, ValueError, KeyError, TypeError):
            return f"{p.name} is unreadable"
        if h is not None:
            m.close_process(h)
            return f"{p.name} belongs to a live process"
    return ""


def install(target: Path, forwarder: bytes | None, old: Path | None) -> None:
    (target / "state").mkdir(parents=True, exist_ok=True)
    for name in ("lock.py", "README.md"):
        new = target / f"{name}.new"
        shutil.copyfile(SRC / name, new)
        os.replace(new, target / name)
    if old is not None:
        keep = Path(str(old) + ".pre-forwarder")
        n = 0
        while keep.exists():
            n += 1
            keep = Path(f"{old}.pre-forwarder.{n}")
        shutil.copyfile(old, keep)
        tmp = Path(str(old) + ".new")
        tmp.write_bytes(forwarder)
        os.replace(tmp, old)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="install.py")
    ap.add_argument("--home", default=str(Path.home()), help="for tests; default is the real home")
    ap.add_argument("--retire", metavar="OLD_LOCK_PY", help="swap the old lock.py for the forwarder, guarding its base")
    a = ap.parse_args(argv)
    target = Path(a.home) / ".test-lock"
    old = Path(a.retire) if a.retire else None
    guard = None
    made = False
    base = None
    try:
        if old is not None:
            if not old.is_file():
                print(f"install.py: not installed, {old} is not a file", file=sys.stderr)
                return 1
            if FORWARDER.is_file() and old.read_bytes() == FORWARDER.read_bytes():
                # ALREADY RETIRED. The guard a successful retire left behind is expected to be
                # there, so it is not read as "held": lock.py is installed and nothing is swapped.
                print(f"install.py: {old} is already the forwarder; installing lock.py only",
                      file=sys.stderr)
                old = None
        if old is not None:
            base = old_base(old)
            if base is None:
                print("install.py: not installed, the old base is unknown: IA_LOCK_DIR is unset and "
                      f"{old} has no literal DEFAULT_DIR", file=sys.stderr)
                return 1
            # A MISSING BASE IS MADE, so the guard is always taken: an old-form run that has not
            # yet made its base would otherwise make it after the swap and run unguarded.
            base.mkdir(parents=True, exist_ok=True)
            guard = base / "pytest.lock"
            try:
                os.mkdir(guard)
                made = True
            except FileExistsError:
                print(f"install.py: not installed, the old lock is held ({guard})", file=sys.stderr)
                return 1
            why = old_queue_live(base / "pytest.lock.queue")
            if why:
                print(f"install.py: not installed, the old queue is in use: {why}", file=sys.stderr)
                return 1
        why = busy(target / "state")
        if why:
            print(f"install.py: not installed, the lock is in use: {why}", file=sys.stderr)
            return 1
        install(target, FORWARDER.read_bytes() if old is not None else None, old)
        print("installed lock.py", hashlib.sha256((target / "lock.py").read_bytes()).hexdigest()[:12])
        if old is not None:
            # THE GUARD STAYS. An old-form run that started before the swap but joined the old
            # queue after the scan waits on it and times out (exit 75) instead of running
            # unexcluded on the old base once it is gone. The new lock never uses the old base.
            made = False
            print(f"retired {old}; old base {base} guard {guard} left in place")
        return 0
    finally:
        if made:
            os.rmdir(guard)


if __name__ == "__main__":
    sys.exit(main())
