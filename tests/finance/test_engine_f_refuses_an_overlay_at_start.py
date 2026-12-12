"""Engine F refuses an overlay that carries code, at start, before it serves anyone.

Proposal #666 sections 8.2, 8.4 and 8.7; `agent_fleet/finance_agent/overlay_start.py`. Each case
builds a delivered copy in `tmp_path` from `examples/measure_overlay/`, with one defect or none.
The control of every defect is the same copy without it, which loads and logs the success line.

Run: uv run --no-sync pytest tests/finance/test_engine_f_refuses_an_overlay_at_start.py -q
"""
from __future__ import annotations

import ast
import importlib
import json
import logging
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import measure_verbs, measures, overlay_start  # noqa: E402
from tests.finance.overlay_copy import (  # noqa: E402
    PACKAGE, PIN, ROW_FILE, build, edit, isolated_imports, reset_imports, write_marker, write_report)

pytestmark = pytest.mark.usefixtures("isolated_imports")

BUILTINS = (measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in engine.VERBS])
MID = "fin_example_spend_pace"


def _start(cfg, rows, caplog):
    caplog.clear()
    with caplog.at_level(logging.INFO):
        return overlay_start.start(cfg, rows_dirs=[rows], builtins=BUILTINS)


def _refusal(cfg, rows, caplog):
    with pytest.raises(SystemExit) as ei:
        _start(cfg, rows, caplog)
    assert ei.value.code == overlay_start.OVERLAY_REFUSED_EXIT == 78
    lines = [r.getMessage() for r in caplog.records if "overlay_refused" in r.getMessage()]
    assert len(lines) == 1, lines
    return lines[0]


def _loaded_line(caplog):
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("overlay loaded ")]
    assert len(lines) == 1, lines
    return lines[0]


def _control(tmp_path, caplog):
    """The same copy with no defect: it loads, one row, and says so."""
    reset_imports()
    cfg, rows = build(tmp_path / "control")
    loaded = _start(cfg, rows, caplog)
    assert [r.measure_id for r in loaded] == [MID]
    line = _loaded_line(caplog)
    assert f"commit={PIN} " in line and f"package={PACKAGE} rows=1 interface=1" in line
    assert not [r for r in caplog.records if "overlay_refused" in r.getMessage()]


# ── each start check fires (8.2's table), each against its control ───────────────────────────

def _defects():
    def bad_digest(copy):  # changed after the marker was written
        with (copy / PACKAGE / "spend_pace.py").open("a", encoding="utf-8") as f:
            f.write("# changed after delivery\n")

    def stale_report(copy):  # changed after the kit's report, which holds the OLD hash
        with (copy / PACKAGE / "spend_pace.py").open("a", encoding="utf-8") as f:
            f.write("# changed after the kit ran\n")

    def shadow(copy):
        (copy / "json.py").write_text("X = 1\n", encoding="utf-8")

    return {
        "overlay_not_delivered": dict(marker=False),
        "overlay_commit_mismatch": dict(after_sign=lambda copy: write_marker(copy, "f" * 40)),
        "overlay_digest_mismatch": dict(after_sign=bad_digest),
        "overlay_kit_report_mismatch": dict(after_report=stale_report),
        "overlay_package_shadows": dict(mutate_code=shadow),
        "overlay_module_outside_package": dict(mutate_row=lambda rows: edit(
            rows / ROW_FILE, f"module: {PACKAGE}.spend_pace", "module: other_measures.spend_pace")),
        "overlay_interface_unsupported": dict(mutate_row=lambda rows: edit(
            rows / ROW_FILE, "interface: 1", "interface: 2")),
        "overlay_row_invalid": dict(mutate_row=lambda rows: edit(
            rows / ROW_FILE, 'version: "1.0.0"', 'version: "9.9.9"')),
    }


def test_the_defect_table_names_every_step():
    assert set(_defects()) == set(overlay_start.STEPS) and len(overlay_start.STEPS) == 8


@pytest.mark.parametrize("step", sorted(_defects()))
def test_each_start_check_fires(step, tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", **_defects()[step])
    line = _refusal(cfg, rows, caplog)
    assert f"overlay_refused step={step} " in line, line
    _control(tmp_path, caplog)


#: What a module may declare that is not its row's `interface: 1`; the empty one declares nothing at all.
BAD_INTERFACES = ["INTERFACE = 2\n", "", "INTERFACE = True\n", 'INTERFACE = "1"\n']


@pytest.mark.parametrize("declared", BAD_INTERFACES)
def test_a_module_that_does_not_declare_its_rows_interface_is_refused(declared, tmp_path, caplog):
    """The row is right, so step 5's row half passes; only the loaded module can be refused here."""
    cfg, rows = build(tmp_path / "bad", mutate_code=lambda copy: edit(
        copy / PACKAGE / "spend_pace.py", "INTERFACE = 1\n", declared))
    line = _refusal(cfg, rows, caplog)
    assert (f"overlay_refused step=overlay_interface_unsupported file={ROW_FILE} "
            'check="module INTERFACE is missing or differs from the row\'s"') in line, line
    _control(tmp_path, caplog)


@pytest.mark.parametrize("declared", ["interface: true", "interface: 1.0", 'interface: "1"', "# it declares none"])
def test_a_row_whose_interface_is_not_the_integer_1_is_refused_before_its_module_loads(declared, tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", mutate_row=lambda rows: edit(rows / ROW_FILE, "interface: 1", declared))
    line = _refusal(cfg, rows, caplog)
    assert 'step=overlay_interface_unsupported ' in line and 'check="computation.interface missing or' in line, line
    assert f"{PACKAGE}.spend_pace" not in sys.modules
    _control(tmp_path, caplog)


def test_a_row_and_module_that_agree_on_an_interface_the_engine_lacks_are_refused(tmp_path, caplog):
    """Nothing disagrees, so only the set of interfaces this engine supports can refuse it."""
    cfg, rows = build(tmp_path / "bad",
                      mutate_row=lambda rows: edit(rows / ROW_FILE, "interface: 1", "interface: 2"),
                      mutate_code=lambda copy: edit(copy / PACKAGE / "spend_pace.py", "INTERFACE = 1\n", "INTERFACE = 2\n"))
    line = _refusal(cfg, rows, caplog)
    assert 'step=overlay_interface_unsupported ' in line and 'outside the supported set [1]' in line, line
    assert f"{PACKAGE}.spend_pace" not in sys.modules
    _control(tmp_path, caplog)


@pytest.mark.parametrize("module,check", [
    (PACKAGE, f"module {PACKAGE} is outside package {PACKAGE}"),                      # the package itself
    (f"{PACKAGE}.absent", f"module {PACKAGE}.absent does not resolve to a file inside the copy"),
])
def test_a_module_that_is_not_a_file_inside_the_package_is_refused_by_step_4(module, check, tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", mutate_row=lambda rows: edit(
        rows / ROW_FILE, f"module: {PACKAGE}.spend_pace", f"module: {module}"))
    line = _refusal(cfg, rows, caplog)
    assert f'step=overlay_module_outside_package file={ROW_FILE} check="{check}"' in line, line
    _control(tmp_path, caplog)


def test_a_stale_report_is_named_before_a_shadowing_file(tmp_path, caplog):
    """Both defects at once: step 2 is the one named, and the copy never reaches `sys.path`."""
    defects = _defects()
    cfg, rows = build(tmp_path / "bad", **defects["overlay_kit_report_mismatch"], **defects["overlay_package_shadows"])
    assert "step=overlay_kit_report_mismatch " in _refusal(cfg, rows, caplog)
    assert str(cfg.copy_dir) not in sys.path
    _control(tmp_path, caplog)


def _module_ends(text):
    def mutate(copy):
        with (copy / PACKAGE / "spend_pace.py").open("a", encoding="utf-8") as f:
            f.write(text)
    return dict(mutate_code=mutate)


def _interface_is(body):
    return dict(mutate_code=lambda copy: edit(
        copy / PACKAGE / "spend_pace.py", "INTERFACE = 1\n", f"def __getattr__(name):\n    {body}\n"))


NOT_A_ROW = "row is not a mapping with a measure_id"


@pytest.mark.parametrize("text,checks", [
    ("a: [1\nb: }", {"ParserError"}),
    (b"measure_id: \xff\n", {"UnicodeDecodeError"}),
    (None, {"PermissionError", "IsADirectoryError"}),  # a directory: Windows says the first, Linux the second
    ("", {NOT_A_ROW}),
    ("- a\n", {NOT_A_ROW}),
    ("only-a-string\n", {NOT_A_ROW}),
    ("measure_id: [a]\n", {NOT_A_ROW}),
    ("measure_id: 5\n", {NOT_A_ROW}),
    ("verb: x\n", {NOT_A_ROW}),
], ids=["not-yaml", "not-utf-8", "a-directory", "empty", "a-list", "a-string", "id-a-list", "id-a-number", "no-id"])
def test_a_row_file_that_cannot_be_read_as_a_row_is_named_in_the_refusal(text, checks, tmp_path, caplog):
    def add(rows):
        path = rows / "z.yaml"
        if text is None:
            path.mkdir()
        else:
            path.write_bytes(text if isinstance(text, bytes) else text.encode())

    cfg, rows = build(tmp_path / "bad", mutate_row=add)
    line = _refusal(cfg, rows, caplog)
    assert "overlay_refused step=overlay_row_invalid file=z.yaml " in line, line
    assert line.split('check="')[1].split('"')[0] in checks, line
    _control(tmp_path, caplog)


#: Input no check tests for by name: each raises something else inside a check. `(step, exception, defect)`.
UNFORESEEN = {
    "two files with one id": ("overlay_row_invalid", "MeasureVerbError", dict(
        mutate_row=lambda rows: shutil.copy(rows / ROW_FILE, rows / "z.yaml"))),
    "a module that exits as a success": ("overlay_row_invalid", "SystemExit", _module_ends("\nraise SystemExit(0)\n")),
    "an INTERFACE that raises": ("overlay_interface_unsupported", "KeyError", _interface_is("raise KeyError(name)")),
    "an INTERFACE that exits": ("overlay_interface_unsupported", "SystemExit", _interface_is("raise SystemExit(0)")),
    "a report nested too deep": ("overlay_kit_report_mismatch", "RecursionError", dict(
        after_report=lambda copy: (copy / overlay_start.REPORT).write_text("[" * 200_000, encoding="utf-8"))),
}


@pytest.mark.parametrize("name", sorted(UNFORESEEN))
def test_input_no_check_foresaw_is_a_refusal_and_not_a_crash(name, tmp_path, caplog):
    step, exception, defect = UNFORESEEN[name]
    cfg, rows = build(tmp_path / "bad", **defect)
    line = _refusal(cfg, rows, caplog)
    assert f"overlay_refused step={step} " in line and f'check="{exception}"' in line, line
    _control(tmp_path, caplog)


@pytest.mark.parametrize("defect", [_module_ends("\nraise KeyboardInterrupt\n"), _interface_is("raise KeyboardInterrupt")],
                         ids=["in-the-loader", "in-a-check"])
def test_a_person_stopping_the_start_is_not_a_refused_overlay(defect, tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", **defect)
    with pytest.raises(KeyboardInterrupt):
        _start(cfg, rows, caplog)
    assert "overlay_refused" not in caplog.text


@pytest.mark.parametrize("called,step", [("overlay_digest", "overlay_not_delivered"),
                                         ("_image_finds", "overlay_package_shadows")])
def test_a_file_the_start_cannot_read_is_a_refusal_and_its_message_is_not_logged(
        called, step, tmp_path, caplog, monkeypatch):
    """Steps 1 and 3 read only the copy's files, so what they can meet is a read that fails."""
    def unreadable(*_a):
        raise PermissionError("a-path-that-stays-out")

    cfg, rows = build(tmp_path / "bad")
    with monkeypatch.context() as m:
        m.setattr(overlay_start, called, unreadable)
        line = _refusal(cfg, rows, caplog)
    assert f"overlay_refused step={step} " in line and 'check="PermissionError"' in line, line
    assert "a-path-that-stays-out" not in caplog.text
    _control(tmp_path, caplog)


def test_an_incomplete_configuration_is_not_delivered(tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad")
    for broken in (type(cfg)(cfg.copy_dir, "", PIN), type(cfg)(cfg.copy_dir, PACKAGE, "")):
        assert "step=overlay_not_delivered " in _refusal(broken, rows, caplog)
    assert "step=overlay_commit_mismatch " in _refusal(
        type(cfg)(cfg.copy_dir, PACKAGE, "ABC"), rows, caplog)
    _control(tmp_path, caplog)


def test_a_failed_step_in_the_report_refuses_and_a_not_run_one_does_not(tmp_path, caplog):
    def steps(result):
        out = {n: {"result": "pass", "detail": ""} for n in overlay_start.REQUIRED_STEPS}
        out["mutants"] = {"result": result, "detail": ""}
        return out

    cfg, rows = build(tmp_path / "bad", report=False)
    write_report(cfg, steps=steps("fail"))
    write_marker(cfg.copy_dir)
    assert "step=overlay_kit_report_mismatch " in _refusal(cfg, rows, caplog)
    write_report(cfg, steps=steps("not_run"))
    write_marker(cfg.copy_dir)
    assert _start(cfg, rows, caplog)  # the control: not_run does not refuse


def test_the_three_required_steps_must_be_pass_or_warn_and_no_step_may_be_unknown(tmp_path, caplog):
    def good():
        return {n: {"result": "pass", "detail": ""} for n in overlay_start.REQUIRED_STEPS}

    def refused(steps, name):
        cfg, rows = build(tmp_path / name, report=False)
        write_report(cfg, steps=steps)
        write_marker(cfg.copy_dir)
        line = _refusal(cfg, rows, caplog)
        assert "step=overlay_kit_report_mismatch " in line
        reset_imports()

    refused({}, "empty")
    for req in overlay_start.REQUIRED_STEPS:
        missing = good()
        del missing[req]
        refused(missing, f"missing-{req}")
        not_run = good()
        not_run[req] = {"result": "not_run", "detail": ""}
        refused(not_run, f"not-run-{req}")
        bare = good()
        bare[req] = "not_run"
        refused(bare, f"bare-{req}")
    unknown = good()
    unknown["mutants"] = {"result": "skipped", "detail": ""}
    refused(unknown, "unknown")
    # the control: the required three as warn, mutants not_run
    cfg, rows = build(tmp_path / "ok", report=False)
    ok = {n: {"result": "warn", "detail": ""} for n in overlay_start.REQUIRED_STEPS}
    ok["mutants"] = {"result": "not_run", "detail": ""}
    write_report(cfg, steps=ok)
    write_marker(cfg.copy_dir)
    assert _start(cfg, rows, caplog)


def test_a_row_naming_an_image_module_is_not_a_code_row(tmp_path):
    image_module = "agent_fleet.finance_agent.measure_modules.vac"
    assert (Path(measure_verbs.__file__).parent / "measure_modules" / "vac.py").is_file()

    def with_module(module):
        cfg, rows = build(tmp_path / module.replace(".", "_"))
        row = rows / ROW_FILE
        text = row.read_text(encoding="utf-8")
        old = [ln for ln in text.splitlines() if ln.strip().startswith("module:")]
        assert len(old) == 1, old
        row.write_text(text.replace(old[0], old[0].split("module:")[0] + f"module: {module}"), encoding="utf-8")
        return cfg, rows

    # (i) under the packaged spelling; (ii) a top-level name the image can import, not the pinned package
    for module in (image_module, "statistics.mean"):
        cfg, rows = with_module(module)
        assert overlay_start.check_rows(cfg, [rows]) == [], module
    cfg, rows = with_module("other_measures.x")
    with pytest.raises(overlay_start.OverlayRefused) as ei:
        overlay_start.check_rows(cfg, [rows])
    assert ei.value.step == "overlay_module_outside_package"


def test_a_report_for_another_commit_refuses(tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", report=False)
    write_report(cfg, commit="e" * 40)
    write_marker(cfg.copy_dir)
    assert "step=overlay_kit_report_mismatch " in _refusal(cfg, rows, caplog)


def test_a_cases_file_the_report_does_not_hold_refuses(tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", report=False)
    write_report(cfg)
    (cfg.copy_dir / "extra.cases.json").write_text("{}", encoding="utf-8")
    write_marker(cfg.copy_dir)
    assert "step=overlay_kit_report_mismatch " in _refusal(cfg, rows, caplog)


def test_unset_means_today_nothing_runs_and_nothing_is_logged(caplog, monkeypatch):
    for k in (overlay_start.ENV_CODE_DIR, overlay_start.ENV_PACKAGE, overlay_start.ENV_COMMIT):
        monkeypatch.delenv(k, raising=False)
    assert overlay_start.config_from_env() is None
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        assert overlay_start.start() is None
        assert engine._load_declared() == {}
    assert not [r for r in caplog.records if "overlay" in r.getMessage()]


# ── the refusal stops the start ──────────────────────────────────────────────────────────────

def test_a_refusal_stops_the_engine_start_and_a_valid_overlay_starts(tmp_path, monkeypatch, caplog):
    cfg, rows = build(tmp_path / "good")
    env = {overlay_start.ENV_CODE_DIR: str(cfg.copy_dir), overlay_start.ENV_PACKAGE: PACKAGE,
           overlay_start.ENV_COMMIT: PIN, "MEASURE_VERB_OVERLAY_DIRS": str(rows)}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with caplog.at_level(logging.INFO):
        assert list(engine._load_declared()) == [MID]  # the control: it starts, with the measure
    bad_cfg, bad_rows = build(tmp_path / "bad", mutate_code=lambda c: (c / "json.py").write_text("X=1\n"))
    monkeypatch.setenv(overlay_start.ENV_CODE_DIR, str(bad_cfg.copy_dir))
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(bad_rows))
    caplog.clear()
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as ei:
        engine._load_declared()
    assert ei.value.code == 78
    assert len([r for r in caplog.records if "overlay_refused" in r.getMessage()]) == 1


def test_the_start_refuses_from_the_first_failing_check_in_order(tmp_path, caplog):
    # a digest defect AND a shadowing file: step 1 speaks, not step 3
    def both(copy):
        (copy / "json.py").write_text("X = 1\n", encoding="utf-8")
    cfg, rows = build(tmp_path / "bad", after_sign=both)
    assert "step=overlay_digest_mismatch " in _refusal(cfg, rows, caplog)


# ── the line holds no content ────────────────────────────────────────────────────────────────

def test_a_refusal_line_holds_no_exception_message_and_no_row_value(tmp_path, caplog, monkeypatch):
    def raises_at_import(copy):
        edit(copy / PACKAGE / "spend_pace.py", 'VERSION = "1.0.0"',
             'VERSION = "1.0.0"\nraise ValueError("SECRETVALUE-123")')

    cfg, rows = build(tmp_path / "bad", mutate_code=raises_at_import, mutate_row=lambda r: edit(
        r / ROW_FILE, "Spend pace (example)", "ROWVALUE-456"))
    # the control for the sentinel: the loader's own message DOES carry the module's text
    monkeypatch.syspath_prepend(str(cfg.copy_dir))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)  # the direct import must not touch the copy
    with pytest.raises(Exception) as ei:
        measure_verbs.load_measure_verbs(overlay_dirs=[rows], builtins=BUILTINS)
    assert "SECRETVALUE-123" in str(ei.value)
    reset_imports()
    line = _refusal(cfg, rows, caplog)
    assert "step=overlay_row_invalid" in line
    assert "SECRETVALUE-123" not in caplog.text and "ROWVALUE-456" not in caplog.text
    assert f"file={ROW_FILE}" in line


def test_a_row_value_in_the_loaders_message_stays_out_of_the_line(tmp_path, caplog, monkeypatch):
    cfg, rows = build(tmp_path / "bad", mutate_row=lambda r: edit(
        r / ROW_FILE, 'version: "1.0.0"', 'version: "ROWVALUE-456"'))
    monkeypatch.syspath_prepend(str(cfg.copy_dir))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)  # the direct import must not touch the copy
    with pytest.raises(Exception) as ei:
        measure_verbs.load_measure_verbs(overlay_dirs=[rows], builtins=BUILTINS)
    assert "ROWVALUE-456" in str(ei.value)  # the control: the loader's message carries the value
    reset_imports()
    line = _refusal(cfg, rows, caplog)
    assert "ROWVALUE-456" not in caplog.text
    assert 'check="MeasureVerbError"' in line and f"file={ROW_FILE}" in line


# ── the shell recipe and the python digest agree ─────────────────────────────────────────────

def _bash():
    for cand in ("C:/Program Files/Git/bin/bash.exe", "C:/Program Files/Git/usr/bin/bash.exe"):
        if Path(cand).is_file():
            return cand
    return shutil.which("bash")


def test_the_python_digest_is_the_shell_recipe(tmp_path):
    bash = _bash()
    if not bash:
        pytest.skip("no bash on this machine")
    cfg, _rows = build(tmp_path)
    sub = cfg.copy_dir / PACKAGE / "sub"
    sub.mkdir()
    (sub / "__init__.py").write_text("", encoding="utf-8")
    (sub / "deep.py").write_text("Z = 3\n", encoding="utf-8")
    recipe = ('cd "$COPY" && find . -type f ! -path ./overlay-delivery.txt | sed \'s|^\\./||\' '
              '| LC_ALL=C sort | while IFS= read -r f; do sha256sum "$f"; done | sha256sum | cut -c1-64')
    assert recipe in overlay_start.__doc__
    import os
    # Git-for-Windows' sha256sum defaults to binary mode and prints " *name"; GNU on Linux prints
    # "  name". The recipe is the Linux one; here the same bytes are asked for in text mode.
    run_recipe = recipe.replace('sha256sum "$f"', 'sha256sum --text "$f"')
    env = dict(os.environ, COPY=str(cfg.copy_dir).replace("\\", "/"), MSYS_NO_PATHCONV="1")
    done = subprocess.run([bash, "-c", run_recipe], env=env, capture_output=True, text=True)
    out = done.stdout.strip()
    if done.returncode != 0 or len(out) != 64:
        pytest.skip(f"the shell recipe did not run here (rc={done.returncode}, sha256sum missing?)")
    assert out == overlay_start.overlay_digest(cfg.copy_dir)
    # the control: a changed byte changes both
    (sub / "deep.py").write_text("Z = 4\n", encoding="utf-8")
    again = subprocess.run([bash, "-c", run_recipe], env=env, capture_output=True, text=True).stdout.strip()
    assert again != out and again == overlay_start.overlay_digest(cfg.copy_dir)


def test_a_path_outside_the_allowed_characters_is_refused(tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", after_sign=lambda c: (c / PACKAGE / "a b.py").write_text("", encoding="utf-8"))
    assert 'step=overlay_digest_mismatch' in _refusal(cfg, rows, caplog)
    assert 'check="path outside the allowed characters"' in caplog.text
    _control(tmp_path, caplog)


# ── the package name and the top level ───────────────────────────────────────────────────────

def test_a_package_that_shadows_the_image_is_refused_and_an_unused_name_loads(tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", package="decimal")
    assert "step=overlay_package_shadows " in _refusal(cfg, rows, caplog)
    cfg, rows = build(tmp_path / "ok", package="unused_overlay_name")
    assert [r.measure_id for r in _start(cfg, rows, caplog)] == [MID]


def test_a_top_level_json_py_is_refused_and_the_same_file_inside_the_package_loads(tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad", mutate_code=lambda c: (c / "json.py").write_text("X = 1\n"))
    assert "step=overlay_package_shadows " in _refusal(cfg, rows, caplog)
    cfg, rows = build(tmp_path / "ok", mutate_code=lambda c: (c / PACKAGE / "json.py").write_text("X = 1\n"))
    assert [r.measure_id for r in _start(cfg, rows, caplog)] == [MID]
    assert importlib.import_module("json").__name__ == "json" and not hasattr(sys.modules["json"], "X")


def test_the_copy_is_appended_last_and_once(tmp_path, caplog):
    cfg, rows = build(tmp_path)
    before = list(sys.path)
    _start(cfg, rows, caplog)
    _start(cfg, rows, caplog)
    assert sys.path == [*before, str(cfg.copy_dir)]


def test_a_symbolic_link_in_the_copy_is_refused(tmp_path, caplog):
    cfg, rows = build(tmp_path / "bad")
    link = cfg.copy_dir / PACKAGE / "link.py"
    try:
        link.symlink_to(cfg.copy_dir / PACKAGE / "spend_pace.py")
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks on this machine")
    assert "step=overlay_digest_mismatch " in _refusal(cfg, rows, caplog)
    assert 'check="symbolic link in the copy"' in caplog.text


# ── nothing imports after start ──────────────────────────────────────────────────────────────

def test_nothing_is_imported_after_start(tmp_path, caplog, monkeypatch):
    cfg, rows = build(tmp_path)
    calls: list[str] = []
    real = importlib.import_module
    monkeypatch.setattr(importlib, "import_module", lambda name, *a, **k: (calls.append(name), real(name, *a, **k))[1])
    loaded = _start(cfg, rows, caplog)
    assert PACKAGE + ".spend_pace" in calls  # the control: the START imports the module
    assert not list(cfg.copy_dir.rglob("__pycache__"))  # and leaves the copy as delivered
    assert overlay_start.overlay_digest(cfg.copy_dir) == overlay_start.check_delivery(cfg)
    calls.clear()
    keys = set(sys.modules)
    row = loaded[0]
    fn = row.resolve()
    assert fn(bac=Decimal("100"), acwp=Decimal("25")) == Decimal("0.25")
    assert row.module_attr("INTERFACE") == 1 and row.module_attr("VERSION") == "1.0.0"
    assert calls == [] and set(sys.modules) == keys


def test_a_row_whose_module_is_not_in_the_start_table_raises_and_does_not_import(tmp_path, caplog, monkeypatch):
    cfg, rows = build(tmp_path)
    row = _start(cfg, rows, caplog)[0]
    calls: list[str] = []
    monkeypatch.setattr(importlib, "import_module", lambda name, *a, **k: calls.append(name))
    monkeypatch.delitem(measure_verbs._LOADED, row.resolved_module)
    with pytest.raises(measure_verbs.ModuleNotLoaded):
        row.resolve()
    assert calls == [] and issubclass(measure_verbs.ModuleNotLoaded, LookupError)


# ── an id that is not a measure id never reaches a lookup ────────────────────────────────────

class _Recording(dict):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.touched: list[str] = []

    def get(self, key, default=None):
        self.touched.append(key)
        return super().get(key, default)

    def __contains__(self, key):
        self.touched.append(key)
        return super().__contains__(key)

    def __getitem__(self, key):
        self.touched.append(key)
        return super().__getitem__(key)


@pytest.fixture
def served(tmp_path, caplog, monkeypatch):
    cfg, rows = build(tmp_path)
    table = _Recording({r.measure_id: r for r in _start(cfg, rows, caplog)})
    monkeypatch.setattr(engine, "DECLARED", table)
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    return table


def _req():
    return engine.MeasureRequest(params={"program_id": "PRG-1"}, user_email="alice@example.com")


@pytest.mark.parametrize("bad", ["fin.x", "a/b", "a\\b", "fin_example_spend_pace.py"])
def test_a_dotted_or_path_like_id_is_refused_before_any_lookup(bad, served):
    with pytest.raises(HTTPException) as ei:
        engine.run_measure(bad, _req())
    assert ei.value.status_code == 404 and ei.value.detail == f"unknown measure {bad!r}"
    assert served.touched == []
    with pytest.raises(HTTPException) as ei2:
        engine._measure_envelope(bad, {"program_id": "PRG-1"}, caller="alice@example.com")
    assert ei2.value.status_code == 404 and served.touched == []


def test_the_same_refusal_for_an_id_outside_the_start_set_after_a_lookup(served):
    with pytest.raises(HTTPException) as ei:
        engine.run_measure("fin_nonesuch", _req())
    assert ei.value.status_code == 404 and ei.value.detail == "unknown measure 'fin_nonesuch'"
    assert served.touched  # the control: a plain id IS looked up


def test_a_plain_declared_id_passes_the_guard_and_reaches_the_lookup(served):
    with TestClient(engine.app) as client:
        r = client.post(f"/measure/{MID}", json={"params": {"program_id": "PRG-1"},
                                                 "user_email": "alice@example.com"})
    # the control for the guard: the plain id is looked up and gets the engine's own answer (the
    # sandbox program is not in the model, so 422), not the guard's 404 "unknown measure"
    assert r.status_code == 422 and "unknown measure" not in r.text, r.text
    assert MID in served.touched


def test_a_drill_value_naming_a_dotted_measure_is_stale_before_any_lookup(served, monkeypatch):
    monkeypatch.setattr(engine.drill, "decode", lambda value: {"measure": "fin.x"})
    with pytest.raises(HTTPException) as ei:
        engine._drill_read("v", "alice@example.com")
    assert ei.value.status_code == engine._drill_stale().status_code and served.touched == []
    monkeypatch.setattr(engine.drill, "decode", lambda value: {"measure": "fin_nonesuch"})
    with pytest.raises(HTTPException) as ei2:
        engine._drill_read("v", "alice@example.com")
    assert ei2.value.status_code == ei.value.status_code and ei2.value.detail == ei.value.detail
    assert served.touched  # the control


# ── the seal: import_module is called only where it is today ─────────────────────────────────

#: (relative file, enclosing function qualname) of every call to `import_module` / `__import__`
#: under `agent_fleet/finance_agent/`. Each is a LOAD-time call: `_build` imports a row's module
#: once, at start, and fills the start table; `MethodRow.resolve` imports a METHOD row's module
#: (method rows are the platform's own, a packaged `agent_fleet` module, and are resolved from the
#: registry at load). A new site goes here only with a reason that it runs at load.
IMPORT_SITES = {
    ("measure_verbs.py", "_build"),
    ("method_registry.py", "MethodRow.resolve"),
}


def _import_sites(root: Path) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(root).as_posix()

        def walk(node, scope):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    walk(child, [*scope, child.name])
                    continue
                if isinstance(child, ast.Call):
                    f = child.func
                    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                    if name in ("import_module", "__import__"):
                        found.add((rel, ".".join(scope) or "<module>"))
                walk(child, scope)

        walk(tree, [])
    return found


def test_import_module_is_called_only_where_it_is_today():
    assert _import_sites(REPO / "agent_fleet" / "finance_agent") == IMPORT_SITES


def test_the_seal_sees_a_new_site(tmp_path):  # the control: the scan fires on one
    (tmp_path / "x.py").write_text(
        "import importlib\nclass A:\n    def m(self):\n        return importlib.import_module('a')\n"
        "def f():\n    return __import__('b')\n", encoding="utf-8")
    assert _import_sites(tmp_path) == {("x.py", "A.m"), ("x.py", "f")}


# ── no text from the kit report reaches the refusal line ─────────────────────────────────────

MARK = 'x"q-REPORTVALUE-7f3a'


def test_no_report_value_reaches_the_refused_line(tmp_path):
    def good():
        return {n: {"result": "pass", "detail": ""} for n in overlay_start.REQUIRED_STEPS}

    def refused_line(name, steps, mutate=None):
        cfg, _rows = build(tmp_path / name, report=False)
        write_report(cfg, steps=steps)
        if mutate:
            p = cfg.copy_dir / overlay_start.REPORT
            doc = json.loads(p.read_text(encoding="utf-8"))
            mutate(doc)
            p.write_text(json.dumps(doc), encoding="utf-8")
        with pytest.raises(overlay_start.OverlayRefused) as ei:
            overlay_start.check_report(cfg)
        assert ei.value.step == "overlay_kit_report_mismatch"
        line = overlay_start.refusal_line(ei.value)
        assert "REPORTVALUE" not in line, line
        assert line.count('"') == 2, line
        return line

    # the control: the same report as (a) with the result "pass" gets past step 2
    cfg, _rows = build(tmp_path / "control", report=False)
    write_report(cfg, steps=good())
    overlay_start.check_report(cfg)

    a = good()
    a["load"] = {"result": MARK, "detail": ""}
    refused_line("a", a)
    b1 = good()
    b1[MARK] = {"result": "fail", "detail": ""}
    refused_line("b1", b1)
    b2 = good()
    b2[MARK] = {"result": MARK, "detail": ""}
    refused_line("b2", b2)
    for kind in ("modules", "cases"):
        refused_line(f"c-{kind}", good(), lambda doc, kind=kind: doc[kind].update({MARK: MARK}))
