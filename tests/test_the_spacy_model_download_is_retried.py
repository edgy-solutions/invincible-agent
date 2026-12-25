"""The spaCy model download in an engine image is retried, and an image without the model is not built.

The step in `Dockerfile.agent` downloads `en_core_web_sm` from a public server while the image is
built. One 503 there used to fail the build. The step now tries five times, waits longer each time,
and still fails when no try succeeds: the cluster has no internet access, so an image built without
the model would break at its first request.

These tests take the step out of the Dockerfile and run it in `sh` with a stand-in for the image's
Python and for `sleep`. Nothing is downloaded and nothing waits.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

DOCKERFILES = Path(__file__).resolve().parents[1] / ".github" / "docker"
PYTHON = "/app/.venv/bin/python"
DOWNLOAD = "-m spacy download en_core_web_sm"
SH = shutil.which("sh")


def _steps(text: str) -> list[str]:
    """Each RUN instruction as the shell gets it: continuations joined, comments dropped."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    joined = "\n".join(lines).replace("\\\n", "")
    return [ln[len("RUN "):] for ln in joined.splitlines() if ln.startswith("RUN ")]


def _download_steps() -> list[tuple[str, str]]:
    return [(f.name, step) for f in sorted(DOCKERFILES.glob("Dockerfile*"))
            for step in _steps(f.read_text(encoding="utf-8")) if "spacy download" in step]


def test_one_step_in_one_dockerfile_downloads_the_model():
    """A second download, in any Dockerfile, would be one that these tests do not run."""
    found = _download_steps()
    assert [name for name, _ in found] == ["Dockerfile.agent"]
    assert found[0][1].count("spacy download") == 1


def _run(tmp_path: Path, fails: int, installed: bool = True):
    """Run the step. The stand-in Python fails the first `fails` downloads.

    Returns the exit code, what was printed, and the order of downloads and waits."""
    calls = tmp_path / "calls"
    calls.write_text("", encoding="utf-8")
    python = tmp_path / "python"
    python.write_text(
        "#!/bin/sh\n"
        f"if [ \"$1\" = -c ]; then exit {0 if installed else 1}; fi\n"
        f"[ \"$*\" = \"{DOWNLOAD}\" ] || exit 64\n"
        "echo download >> \"$CALLS\"\n"
        f"[ \"$(grep -c download \"$CALLS\")\" -gt {fails} ]\n", encoding="utf-8", newline="\n")
    sleep = tmp_path / "sleep"
    sleep.write_text("#!/bin/sh\necho \"$1\" >> \"$CALLS\"\n", encoding="utf-8", newline="\n")
    python.chmod(0o755)
    sleep.chmod(0o755)
    step = _download_steps()[0][1].replace(PYTHON, python.as_posix())
    env = {**os.environ, "CALLS": calls.as_posix(), "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    out = subprocess.run([SH, "-c", step], capture_output=True, text=True, env=env, timeout=60)
    return out.returncode, out.stdout, calls.read_text(encoding="utf-8").split()


needs_sh = pytest.mark.skipif(SH is None, reason="the step is a shell script, and there is no sh here")


@needs_sh
def test_a_download_that_works_is_not_repeated(tmp_path):
    code, _, calls = _run(tmp_path, fails=0)
    assert (code, calls) == (0, ["download"])


@needs_sh
@pytest.mark.parametrize("fails", [1, 2, 3, 4])
def test_a_failed_download_is_tried_again_after_a_longer_wait(tmp_path, fails):
    code, said, calls = _run(tmp_path, fails)
    waits = [int(c) for c in calls if c != "download"]
    assert code == 0, said
    assert calls.count("download") == fails + 1
    assert calls[0] == calls[-1] == "download" and len(waits) == fails, calls
    assert waits == sorted(set(waits)), waits
    assert said.count("download failed") == fails


@needs_sh
def test_the_build_fails_when_no_try_succeeds(tmp_path):
    code, said, calls = _run(tmp_path, fails=99)
    assert code != 0
    assert calls.count("download") == 5 and calls[-1] == "download", calls
    assert "could not be downloaded" in said


@needs_sh
def test_an_image_without_spacy_downloads_nothing(tmp_path):
    code, said, calls = _run(tmp_path, fails=99, installed=False)
    assert (code, calls) == (0, []), said
