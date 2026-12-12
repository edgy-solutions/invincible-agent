"""Put the test lock where every project on this machine runs it: ~/.test-lock/.

    <any python 3.10+> -I install.py [--home DIR]

Copies lock.py and README.md to <home>/.test-lock/, creates <home>/.test-lock/state/, and prints
the first 12 hex of the sha256 of the installed lock.py. Exit 1, copying nothing, while the lock
is held or anyone is in line at the target. --home is for tests; the default is the real home.
Standard library only; Windows.
"""
import argparse
import hashlib
import importlib.util
import shutil
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent


def busy(base: Path) -> str:
    """Why the target is in use, or ''. The status logic of lock.py, pointed at the target."""
    if not base.exists():
        return ""
    spec = importlib.util.spec_from_file_location("test_lock_src", SRC / "lock.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    lock = m.Lock(base)
    if lock.dir.exists():
        o = lock.holder()
        return f"held by {o['lane']} {o['ticket']}" if o else "held (an older form, or a dead holder)"
    for name, t in lock.tickets():
        h = m.open_process(t["pid"], t["born"])
        if h is not None:
            if h != -1:
                m._CloseHandle(h)
            return f"{t['lane']} is in line ({name})"
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(prog="install.py")
    ap.add_argument("--home", default=str(Path.home()), help="for tests; default is the real home")
    a = ap.parse_args()
    target = Path(a.home) / ".test-lock"
    why = busy(target / "state")
    if why:
        print(f"install.py: not installed, the lock is in use: {why}", file=sys.stderr)
        return 1
    (target / "state").mkdir(parents=True, exist_ok=True)
    for name in ("lock.py", "README.md"):
        shutil.copyfile(SRC / name, target / name)
    print("installed lock.py", hashlib.sha256((target / "lock.py").read_bytes()).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    sys.exit(main())
