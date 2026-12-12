"""Forwards to the installed test lock, ~/.test-lock/lock.py, with the same arguments and exit code."""
import subprocess
import sys
from pathlib import Path

TARGET = Path.home() / ".test-lock" / "lock.py"

if not TARGET.is_file():
    print("lock.py: the test lock is not installed (~/.test-lock/lock.py is missing); "
          "run scripts/test_lock/install.py from invincible-agent. Not run.", file=sys.stderr)
    sys.exit(75)
sys.exit(subprocess.call([sys.executable, "-I", str(TARGET), *sys.argv[1:]]))
