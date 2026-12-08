"""The measure kit (DRAFT, proposal #666 section 4.1) checks an overlay the way the engine loads it.

`agent_fleet/finance_agent/measure_kit.py`, run on `examples/measure_overlay/`. Each refusal has its
control: the example, which passes. The kit's own control for `keeps_nothing` is a memoized function.

Run: uv run --no-sync pytest tests/finance/test_the_measure_kit_checks_an_overlay.py -q
"""
from __future__ import annotations

import functools
import json
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.finance_agent import main as engine  # noqa: E402,F401  (the loader reads its verbs)
from agent_fleet.finance_agent import measure_kit, overlay_start  # noqa: E402
from tests.finance.overlay_copy import (  # noqa: E402
    EXAMPLE, PACKAGE, PIN, build, edit, isolated_imports, reset_imports, write_marker)

pytestmark = pytest.mark.usefixtures("isolated_imports")

CASES = "fin_example_spend_pace.cases.json"


def _kit(tmp_path, *, mutate_cases=None, drop_cases=False):
    reset_imports()  # one kit run per process, as on the command line
    copy, rows = tmp_path / "code", tmp_path / "rows"
    shutil.copytree(EXAMPLE / "code", copy, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(EXAMPLE / "rows", rows)
    if drop_cases:
        (copy / CASES).unlink()
    if mutate_cases:
        doc = json.loads((copy / CASES).read_text(encoding="utf-8"))
        mutate_cases(doc)
        (copy / CASES).write_text(json.dumps(doc), encoding="utf-8")
    out = tmp_path / "report.json"
    rc = measure_kit.main(["check", "--rows", str(rows), "--code", str(copy), "--package", PACKAGE,
                           "--commit", PIN, "--out", str(out)])
    return rc, json.loads(out.read_text(encoding="utf-8")), copy


def test_the_example_passes(tmp_path):
    rc, report, copy = _kit(tmp_path)
    assert rc == 0
    ran = {k: v for k, v in report["steps"].items() if v["result"] != "not_run"}
    assert set(ran) == {"load", "module_checks", "cases", "properties", "properties.deterministic",
                        "properties.keeps_nothing", "report"}
    assert all(v["result"] == "pass" for v in ran.values()), ran
    for name in ("properties.additive_groups_sum", "properties.filter_then_group",
                 "properties.no_undeclared_columns", "mutants"):
        assert report["steps"][name] == {"result": "not_run", "detail": "draft"}


def test_the_report_is_the_shape_the_engine_reads_and_the_engine_accepts_it(tmp_path):
    rc, report, copy = _kit(tmp_path)
    assert report["commit"] == PIN and report["kit_version"] == "0.1.0" and report["interface_versions"] == [1]
    assert set(report["modules"]) == {f"{PACKAGE}/__init__.py", f"{PACKAGE}/spend_pace.py"}
    assert set(report["cases"]) == {CASES}
    (copy / overlay_start.REPORT).write_text(json.dumps(report), encoding="utf-8")
    write_marker(copy)
    cfg = overlay_start.OverlayConfig(copy, PACKAGE, PIN)
    overlay_start.check_delivery(cfg)
    overlay_start.check_report(cfg)  # engine step 2 accepts what the kit wrote
    # the control: the same report refuses once a module byte changes
    edit(copy / PACKAGE / "spend_pace.py", "VERSION", "# x\nVERSION")
    with pytest.raises(overlay_start.OverlayRefused) as ei:
        overlay_start.check_report(cfg)
    assert ei.value.step == "overlay_kit_report_mismatch"


def test_a_wrong_expected_value_fails_the_cases_and_names_the_case(tmp_path):
    rc, report, _ = _kit(tmp_path, mutate_cases=lambda d: d["cases"][0]["expected"].update(spend_pace="0.26"))
    assert rc == 1 and report["steps"]["cases"]["result"] == "fail"
    assert "a quarter spent" in report["steps"]["cases"]["detail"]


def test_a_row_with_no_cases_file_or_no_cases_fails(tmp_path):
    rc, report, _ = _kit(tmp_path / "a", drop_cases=True)
    assert rc == 1 and report["steps"]["cases"]["result"] == "fail"
    assert "fin_example_spend_pace: no cases file" in report["steps"]["cases"]["detail"]
    rc, report, _ = _kit(tmp_path / "b", mutate_cases=lambda d: d.update(cases=[]))
    assert rc == 1 and "no cases" in report["steps"]["cases"]["detail"]
    rc, _r, _ = _kit(tmp_path / "c")  # the control: the unmutated example passes
    assert rc == 0


def test_a_load_failure_fails_the_run_through_the_engines_own_check(tmp_path):
    copy, rows = tmp_path / "code", tmp_path / "rows"
    shutil.copytree(EXAMPLE / "code", copy, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(EXAMPLE / "rows", rows)
    (copy / "json.py").write_text("X = 1\n", encoding="utf-8")
    out = tmp_path / "r.json"
    rc = measure_kit.main(["check", "--rows", str(rows), "--code", str(copy), "--package", PACKAGE,
                           "--commit", PIN, "--out", str(out)])
    report = json.loads(out.read_text(encoding="utf-8"))
    assert rc == 1 and report["steps"]["load"]["result"] == "fail"
    assert "overlay_package_shadows" in report["steps"]["load"]["detail"]
    assert report["steps"]["cases"]["result"] == "not_run"
    # and the engine refuses that report at step 2 (it records a failed step)
    cfg = overlay_start.OverlayConfig(copy, PACKAGE, PIN)
    (copy / "json.py").unlink()
    (copy / overlay_start.REPORT).write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(overlay_start.OverlayRefused) as ei:
        overlay_start.check_report(cfg)
    assert ei.value.step == "overlay_kit_report_mismatch"


# ── the property the kit trusts nobody for: keeping nothing between calls ────────────────────

def _cases():
    return [{"name": "A", "inputs": {"rows": ["1", "2"], "scale": "1"}, "expected": {"total": "3"}},
            {"name": "B", "inputs": {"rows": ["10", "20"], "scale": "1"}, "expected": {"total": "30"}}]


def _total(*, rows, scale):
    return sum(rows) * scale


def test_a_function_that_keeps_nothing_passes_keeps_nothing():  # the control
    assert measure_kit.check_keeps_nothing(_total, _cases())[0] == "pass"


def test_the_kits_memoized_control_fails_keeps_nothing_and_the_example_passes_it(tmp_path):
    @functools.lru_cache(maxsize=None)
    def _memo(scale):  # memo keyed on the non-list parameter only
        return {}

    def memoized(*, rows, scale):
        cache = _memo(scale)
        if "v" not in cache:
            cache["v"] = sum(rows) * scale
        return cache["v"]

    result, detail = measure_kit.check_keeps_nothing(memoized, _cases())
    assert result == "fail" and "B" in detail
    rc, report, _ = _kit(tmp_path)
    assert report["steps"]["properties.keeps_nothing"]["result"] == "pass"


def test_deterministic_fires_on_a_function_that_differs_between_calls():
    counter = iter(range(100))
    assert measure_kit.check_deterministic(lambda **k: next(counter), _cases())[0] == "fail"
    assert measure_kit.check_deterministic(_total, _cases())[0] == "pass"  # the control


def test_no_commit_and_no_git_is_a_failed_run(tmp_path, capsys):
    rows, copy = tmp_path / "rows", tmp_path / "code"
    shutil.copytree(EXAMPLE / "rows", rows)
    shutil.copytree(EXAMPLE / "code", copy, ignore=shutil.ignore_patterns("__pycache__"))
    rc = measure_kit.main(["check", "--rows", str(rows), "--code", str(copy), "--package", PACKAGE])
    assert rc == 1 and "rev-parse" in capsys.readouterr().err
