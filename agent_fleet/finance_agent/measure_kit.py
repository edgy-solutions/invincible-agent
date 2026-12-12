"""The measure kit, DRAFT (proposal #666, section 4.1): what a deployment runs in its own CI before
it pins a commit.

    python -m agent_fleet.finance_agent.measure_kit check --rows <dir> --code <dir> --package <name>
                                                          [--commit <sha>] [--out <path>]

`--commit` defaults to `git -C <code> rev-parse HEAD`; `--out` to `<code>/measure-kit-report.json`.
Exit 0 when no step is `fail`, else 1.

The kit runs the ENGINE'S OWN start checks (`overlay_start.check_package`, `check_rows`,
`load_rows`, `check_loaded`: steps 3 to 6 of 8.2), so "passes the kit" and "loads in the engine" are
one check. It writes `measure-kit-report.json`, which the engine reads at start (step 2). Like the
engine, the kit imports and runs the overlay's code in its own process: its import check is a lint,
not a sandbox (see `overlay_start`'s TRUST).

Steps: `load`, `module_checks`, `cases`, `properties` (`deterministic` and `keeps_nothing` run; the
rest are `not_run`, "draft"), `mutants` (`not_run`, "draft"), `report`. Each is `pass`, `fail`,
`warn` or `not_run`. The cases file of a row is `<measure_id>.cases.json` at the top of the code
directory: `{"measure_id", "cases": [{"name", "inputs": {kwarg: value}, "expected": {output: value}}]}`,
the inputs being the keywords the engine passes the function (a state row: one per
`inputs.state` entry). A string is read as a Decimal; `null` is None.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

try:  # same three-shape idiom as main.py
    import measure_verbs
    import overlay_start
except ImportError:
    from agent_fleet.finance_agent import measure_verbs, overlay_start

KIT_VERSION = "0.1.0"
INTERFACE_VERSIONS = [1]
_NOT_RUN_DRAFT = ("additive_groups_sum", "filter_then_group", "no_undeclared_columns")


class _Fail(Exception):
    pass


def _number(value: Any) -> Any:
    """A case value as the function takes it: a string is a Decimal, a list or mapping is read through."""
    if isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation:
            return value
    if isinstance(value, list):
        return [_number(v) for v in value]
    if isinstance(value, dict):
        return {k: _number(v) for k, v in value.items()}
    return value


def _equal(got: Any, want: Any) -> bool:
    return got == _number(want)


def _step(result: str, detail: str = "") -> dict[str, str]:
    return {"result": result, "detail": detail}


# ── the property checks: pure over a callable and cases, so the kit's own control can use them ──

def check_deterministic(fn: Callable[..., Any], cases: list[dict[str, Any]]) -> tuple[str, str]:
    """Each case twice gives the same output. Inputs are not shuffled: whether a list's order is
    irrelevant is not decidable from a row, so the kit does not guess."""
    for c in cases:
        if fn(**_number(c["inputs"])) != fn(**_number(c["inputs"])):
            return "fail", f"case {c['name']} gave two outputs for one input"
    return "pass", f"{len(cases)} cases run twice; no shuffling (order-irrelevance is not decidable from the row)"


def check_keeps_nothing(fn: Callable[..., Any], cases: list[dict[str, Any]]) -> tuple[str, str]:
    """Two different inputs run interleaved A, B, A, B: each output follows its own input."""
    pair = next(((a, b) for i, a in enumerate(cases) for b in cases[i + 1:]
                 if a["inputs"] != b["inputs"] and a["expected"] != b["expected"]), None)
    if pair is None:
        return "warn", "fewer than two cases with different inputs and different outputs"
    a, b = pair
    for c in (a, b, a, b):
        got = fn(**_number(c["inputs"]))
        key = next(iter(c["expected"]))
        if not _equal(got, c["expected"][key]):
            return "fail", f"case {c['name']} did not follow its own input when run interleaved with {(b if c is a else a)['name']}"
    return "pass", f"cases {a['name']} and {b['name']} run interleaved twice"


# ── the steps ────────────────────────────────────────────────────────────────────────────────

def _read_cases(code: Path, measure_id: str) -> list[dict[str, Any]]:
    path = code / f"{measure_id}{overlay_start.CASES_SUFFIX}"
    if not path.is_file():
        raise _Fail("no cases file")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        cases = doc["cases"]
        if doc["measure_id"] != measure_id or not isinstance(cases, list):
            raise ValueError
        for c in cases:
            if not (isinstance(c["name"], str) and isinstance(c["inputs"], dict)
                    and isinstance(c["expected"], dict) and len(c["expected"]) == 1):
                raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise _Fail("cases file is not the form {measure_id, cases: [{name, inputs, expected}]}") from None
    if not cases:
        raise _Fail("no cases")
    return cases


def _module_checks(rows: list[Any], code: list[Any]) -> tuple[str, str]:
    by_id = {r.measure_id: r for r in rows}
    done = []
    for c in code:
        row = by_id[c.measure_id]
        mod = measure_verbs._LOADED[row.resolved_module]
        src = Path(mod.__file__).read_text(encoding="utf-8")
        if measure_verbs._impure_imports(src):
            return "fail", f"{c.measure_id}: module imports outside the allowed list"
        if str(getattr(mod, "VERSION", None)) != row.version:
            return "fail", f"{c.measure_id}: VERSION differs from the row"
        if not overlay_start.module_agrees(mod, c.interface):
            return "fail", f"{c.measure_id}: INTERFACE is missing or differs from the row"
        if not callable(getattr(mod, row.function, None)):
            return "fail", f"{c.measure_id}: function {row.function} is missing"
        done.append(c.measure_id)
    return "pass", f"{len(done)} modules: imports, VERSION, INTERFACE, function"


def _run_cases(row: Any, cases: list[dict[str, Any]]) -> tuple[str, str]:
    fn, key = row.resolve(), row.series_key
    for c in cases:
        if key not in c["expected"]:
            return "fail", f"case {c['name']} expects an output the row does not declare"
        try:
            got = fn(**_number(c["inputs"]))
        except (Exception, SystemExit) as exc:  # noqa: BLE001 -- the kit names the case and the type
            return "fail", f"case {c['name']} raised {type(exc).__name__}"
        if not _equal(got, c["expected"][key]):
            return "fail", f"case {c['name']} output differs from the expected value"
    return "pass", f"{len(cases)} cases"


def _property(check: Callable[..., tuple[str, str]], fn: Callable[..., Any],
              cases: list[dict[str, Any]]) -> tuple[str, str]:
    """A property check runs the function again, so a case it raises on fails the property too."""
    try:
        return check(fn, cases)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        return "fail", f"the function raised {type(exc).__name__}"


def run_check(rows_dir: Path, code_dir: Path, package: str, commit: str) -> dict[str, Any]:
    """Run every step; return the report document (not yet written)."""
    steps: dict[str, dict[str, str]] = {}
    cfg = overlay_start.OverlayConfig(code_dir, package, commit)
    loaded: list[Any] = []
    code: list[Any] = []
    not_run = _step("not_run", "an earlier step failed")
    try:
        overlay_start.check_package(cfg)
        code = overlay_start.check_rows(cfg, [rows_dir])
        loaded = overlay_start.load_rows(code, [rows_dir])
        overlay_start.check_loaded(code, loaded)
        steps["load"] = _step("pass", f"{len(loaded)} rows, {len(code)} of them code rows")
    except overlay_start.OverlayRefused as r:
        steps["load"] = _step("fail", f"{r.step} file={r.file} check={r.check}")
    if steps["load"]["result"] == "fail":
        for name in ("module_checks", "cases", "properties", "mutants"):
            steps[name] = dict(not_run)
    else:
        by_id = {r.measure_id: r for r in loaded}
        steps["module_checks"] = _step(*_module_checks(loaded, code))
        case_results: list[tuple[str, str]] = []
        det: list[tuple[str, str]] = []
        keep: list[tuple[str, str]] = []
        for c in code:
            row = by_id[c.measure_id]
            try:
                if row.kind != measure_verbs.KIND_STATE:
                    raise _Fail("the draft kit runs state rows only")
                cases = _read_cases(code_dir, c.measure_id)
            except _Fail as f:
                case_results.append(("fail", f"{c.measure_id}: {f}"))
                continue
            res = _run_cases(row, cases)
            case_results.append((res[0], f"{c.measure_id}: {res[1]}"))
            fn = row.resolve()
            det.append(_property(check_deterministic, fn, cases))
            keep.append(_property(check_keeps_nothing, fn, cases))
        steps["cases"] = _roll(case_results)
        steps["properties.deterministic"] = _roll(det)
        steps["properties.keeps_nothing"] = _roll(keep)
        for name in _NOT_RUN_DRAFT:
            steps[f"properties.{name}"] = _step("not_run", "draft")
        steps["properties"] = _roll([(steps[k]["result"], steps[k]["detail"]) for k in
                                     ("properties.deterministic", "properties.keeps_nothing")])
        steps["mutants"] = _step("not_run", "draft")
    steps["report"] = _step("pass", "written")
    modules, cases_h = overlay_start.delivered_hashes(cfg)
    return {"commit": commit, "kit_version": KIT_VERSION, "interface_versions": INTERFACE_VERSIONS,
            "modules": modules, "cases": cases_h, "steps": steps}


def _roll(results: list[tuple[str, str]]) -> dict[str, str]:
    """One step from several results: fail beats warn beats pass; no results, or none that ran, is not_run."""
    for want in ("fail", "warn"):
        hit = [d for r, d in results if r == want]
        if hit:
            return _step(want, "; ".join(hit))
    if all(r == "not_run" for r, _d in results):
        return _step("not_run", "; ".join(d for _r, d in results) or "no code rows")
    return _step("pass", "; ".join(d for _r, d in results))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="measure_kit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ck = sub.add_parser("check")
    ck.add_argument("--rows", required=True, type=Path)
    ck.add_argument("--code", required=True, type=Path)
    ck.add_argument("--package", required=True)
    ck.add_argument("--commit")
    ck.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    commit = args.commit
    if commit is None:
        try:
            commit = subprocess.run(["git", "-C", str(args.code), "rev-parse", "HEAD"], check=True,
                                    capture_output=True, text=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            print("measure_kit: no --commit and `git rev-parse HEAD` failed in the code directory", file=sys.stderr)
            return 1
    report = run_check(args.rows, args.code, args.package, commit)
    out = args.out or args.code / overlay_start.REPORT
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    for name, s in report["steps"].items():
        print(f"{s['result']:8} {name}  {s['detail']}")
    return 1 if any(s["result"] == "fail" for s in report["steps"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
