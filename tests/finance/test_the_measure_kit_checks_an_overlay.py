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


def _kit(tmp_path, *, mutate_cases=None, drop_cases=False, mutate_code=None):
    reset_imports()  # one kit run per process, as on the command line
    copy, rows = tmp_path / "code", tmp_path / "rows"
    shutil.copytree(EXAMPLE / "code", copy, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(EXAMPLE / "rows", rows)
    if drop_cases:
        (copy / CASES).unlink()
    if mutate_code:
        mutate_code(copy)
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


@pytest.mark.parametrize("declared", ["INTERFACE = 2\n", "", "INTERFACE = True\n"])
def test_a_module_that_does_not_declare_its_rows_interface_fails_the_kit(declared, tmp_path):
    """In the run the engine's own check (`check_loaded`) refuses first, at `load`, so the kit's own comparison is
    never reached there. That is why `_module_checks` is called directly, over rows loaded without that check."""
    def mutate(copy):
        edit(copy / PACKAGE / "spend_pace.py", "INTERFACE = 1\n", declared)

    def module_checks(root):
        reset_imports()
        cfg, rows = build(root, mutate_code=None if root.name == "ok" else mutate)
        overlay_start.check_package(cfg)
        code = overlay_start.check_rows(cfg, [rows])
        return measure_kit._module_checks(overlay_start.load_rows(code, [rows]), code)

    rc, report, _ = _kit(tmp_path / "run", mutate_code=mutate)
    assert rc == 1 and report["steps"]["load"]["result"] == "fail"
    assert "overlay_interface_unsupported" in report["steps"]["load"]["detail"]
    assert module_checks(tmp_path / "bad") == (
        "fail", "fin_example_spend_pace: INTERFACE is missing or differs from the row")
    assert module_checks(tmp_path / "ok")[0] == "pass"  # the control


@pytest.mark.parametrize("defect,detail", [
    (lambda rows, copy: (rows / "z.yaml").write_text("a: [1\nb: }", encoding="utf-8"), "file=z.yaml check=ParserError"),
    (lambda rows, copy: edit(copy / PACKAGE / "spend_pace.py", "INTERFACE = 1\n", "INTERFACE = 1\nraise SystemExit(0)\n"),
     "check=SystemExit"),
])
def test_input_the_engine_would_refuse_still_leaves_a_report(defect, detail, tmp_path):
    """The kit calls the engine's checks itself, so what they refuse is a failed `load` and not a traceback."""
    copy, rows, out = tmp_path / "code", tmp_path / "rows", tmp_path / "r.json"
    shutil.copytree(EXAMPLE / "code", copy, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(EXAMPLE / "rows", rows)
    defect(rows, copy)
    rc = measure_kit.main(["check", "--rows", str(rows), "--code", str(copy), "--package", PACKAGE,
                           "--commit", PIN, "--out", str(out)])
    load = json.loads(out.read_text(encoding="utf-8"))["steps"]["load"]
    assert rc == 1 and load["result"] == "fail" and detail in load["detail"], load


def test_a_function_that_raises_on_a_case_fails_the_run_and_leaves_a_report(tmp_path):
    rc, report, _ = _kit(tmp_path / "input", mutate_cases=lambda d: d["cases"][0]["inputs"].update(not_an_input="1"))
    steps = report["steps"]
    assert rc == 1 and steps["cases"] == {
        "result": "fail", "detail": "fin_example_spend_pace: case a quarter spent raised TypeError"}
    for name in ("properties.deterministic", "properties.keeps_nothing", "properties"):
        assert steps[name]["result"] == "fail" and "the function raised TypeError" in steps[name]["detail"], name

    def exits(copy):  # in the function, so the module loads
        path = copy / PACKAGE / "spend_pace.py"
        path.write_text(path.read_text(encoding="utf-8") + "\n\ndef spend_pace(*, bac, acwp):\n    raise SystemExit(0)\n",
                        encoding="utf-8")

    rc, report, _ = _kit(tmp_path / "exit", mutate_code=exits)
    assert rc == 1 and "raised SystemExit" in report["steps"]["cases"]["detail"]
    assert report["steps"]["properties"]["result"] == "fail"


def test_a_person_stopping_the_kit_is_not_a_failed_case(tmp_path):
    def stopped(**_):
        raise KeyboardInterrupt

    row = type("Row", (), {"series_key": "x", "resolve": lambda self: stopped})()
    cases = [{"name": "one", "inputs": {}, "expected": {"x": "1"}}]
    with pytest.raises(KeyboardInterrupt):
        measure_kit._run_cases(row, cases)
    with pytest.raises(KeyboardInterrupt):
        measure_kit._property(measure_kit.check_deterministic, stopped, cases)


def test_properties_that_never_ran_are_not_reported_as_passed(tmp_path):
    rc, report, _ = _kit(tmp_path / "bad", drop_cases=True)
    assert rc == 1 and report["steps"]["properties"]["result"] == "not_run"
    rc, report, _ = _kit(tmp_path / "ok")  # the control
    assert rc == 0 and report["steps"]["properties"]["result"] == "pass"


def test_a_cases_file_nested_too_deep_is_a_failed_case(tmp_path):
    (tmp_path / CASES).write_text("[" * 200_000, encoding="utf-8")
    with pytest.raises(measure_kit._Fail, match="cases file is not the form"):
        measure_kit._read_cases(tmp_path, "fin_example_spend_pace")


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
