"""The pre-push hook is mode 100755 in the index, or git does not run it on Linux.

git runs a hook only if the file is executable. On Windows, `core.filemode` is false and Git for
Windows runs a hook regardless of the mode bit, so a hook committed as 100644 works on every
Windows lane and is silently skipped on a Linux checkout: the trailer check (R-058) never runs
there, and nothing says so. Reported 2026-12-22 by the Linux lanes; the fix is the index mode,
which every checkout takes from the commit, not from the file system it was written on.

The other `.githooks/` file, `lanes`, is data the hook reads, and stays 100644.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]


def _index_mode(rel: str) -> str:
    out = subprocess.run(
        ["git", "ls-files", "-s", "--", rel],
        cwd=str(_REPO), capture_output=True, encoding="utf-8", check=True, timeout=60,
    ).stdout.split()
    assert out, f"{rel} is not tracked"
    return out[0]


def test_THE_PRE_PUSH_HOOK_IS_EXECUTABLE_IN_THE_INDEX():
    mode = _index_mode(".githooks/pre-push")
    assert mode == "100755", (
        f".githooks/pre-push is {mode} in the index; git skips a non-executable hook on Linux. "
        "Fix: git update-index --chmod=+x .githooks/pre-push"
    )


def test_THE_REGISTRY_IS_DATA_NOT_A_HOOK():
    # The control: the same reader on a file that must NOT be executable.
    assert _index_mode(".githooks/lanes") == "100644"
