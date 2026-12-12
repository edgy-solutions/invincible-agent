"""Helpers that build a DELIVERED overlay copy in a tmp dir from `examples/measure_overlay/`.

Not a test file. Shared by `test_engine_f_refuses_an_overlay_at_start.py` and
`test_the_measure_kit_checks_an_overlay.py`.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from agent_fleet.finance_agent import measure_verbs, overlay_start

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "measure_overlay"
PIN = "0123456789abcdef0123456789abcdef01234567"
PACKAGE = "example_measures"
ROW_FILE = "fin_example_spend_pace.yaml"


@pytest.fixture
def isolated_imports():
    """A load puts the copy on `sys.path` and its package in `sys.modules`: put both back."""
    global _BASE
    _BASE = (list(sys.path), set(sys.modules), dict(measure_verbs._LOADED), sys.dont_write_bytecode)
    yield
    reset_imports()


_BASE: tuple = ()


def reset_imports() -> None:
    """Back to the state the test began in, so a control starts as the defect case did."""
    path, modules, loaded, no_bytecode = _BASE
    sys.dont_write_bytecode = no_bytecode
    sys.path[:] = path
    for name in set(sys.modules) - modules:
        del sys.modules[name]
    measure_verbs._LOADED.clear()
    measure_verbs._LOADED.update(loaded)


def write_marker(copy: Path, commit: str = PIN) -> None:
    (copy / overlay_start.MARKER).write_bytes(
        f"commit {commit}\ndigest {overlay_start.overlay_digest(copy)}\n".encode())


def write_report(cfg: overlay_start.OverlayConfig, *, steps=None, commit=None) -> None:
    modules, cases = overlay_start.delivered_hashes(cfg)
    doc = {"commit": commit or cfg.commit, "kit_version": "0.1.0", "interface_versions": [1],
           "modules": modules, "cases": cases,
           "steps": {n: {"result": "pass", "detail": ""} for n in overlay_start.REQUIRED_STEPS}
           if steps is None else steps}
    (cfg.copy_dir / overlay_start.REPORT).write_text(json.dumps(doc), encoding="utf-8")


def build(tmp_path: Path, *, package: str = PACKAGE, mutate_code=None, mutate_row=None,
          report: bool = True, marker: bool = True, after_report=None, after_sign=None):
    """`(cfg, rows_dir)`: the example copied to `tmp_path`, the package renamed to `package`,
    `mutate_code(copy)` / `mutate_row(rows_dir)` applied, then the report and marker written.
    `after_report(copy)` runs after the report and before the marker (the module changed after the
    kit ran); `after_sign(copy)` runs after both (a defect that must leave the marker stale)."""
    copy, rows = tmp_path / "copy", tmp_path / "rows"
    shutil.copytree(EXAMPLE / "code", copy, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(EXAMPLE / "rows", rows)
    if package != PACKAGE:
        (copy / PACKAGE).rename(copy / package)
        row = rows / ROW_FILE
        row.write_text(row.read_text(encoding="utf-8").replace(f"module: {PACKAGE}.", f"module: {package}."),
                       encoding="utf-8")
    if mutate_code:
        mutate_code(copy)
    if mutate_row:
        mutate_row(rows)
    cfg = overlay_start.OverlayConfig(copy, package, PIN)
    if report:
        write_report(cfg)
    if after_report:
        after_report(copy)
    if marker:
        write_marker(copy)
    if after_sign:
        after_sign(copy)
    return cfg, rows


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
