"""A CDRL names the version of the module that computed a built-in's figures (ADR-0053 §5).

The served answer already carries `method_module` (`test_a_built_in_names_its_method_version.py`);
the file built from that answer now carries the same name and version, where it used to say
`builtin`. A figure that moved with a module bump is then told apart, in the file, from one that
moved with the data.

Run: uv run --no-sync pytest tests/finance/test_a_cdrl_names_its_method_version.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import openpyxl
import pytest

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.finance_agent import cdrl, export_profiles, measures, seed  # noqa: E402
from agent_fleet.finance_agent.measure_modules import index_series  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402

SAMPLE = REPO / "policy" / "overlays" / "sample" / "fin_export_profiles"
PROGRAM = seed.PROGRAM_ID
ALICE = "alice@example.com"
PROFILE = "cdrl_a001_ev_summary"
#: The profile's one built-in source. Its module is read from the module, never typed here.
BUILTIN = "fin_performance_indices"
MODULE = index_series.__name__.rsplit(".", 1)[-1]


@pytest.fixture
def profiles(monkeypatch):
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(REPO / "policy/overlays/sample/measure_verbs"))
    declared = engine._load_declared()
    monkeypatch.setattr(engine, "DECLARED", declared)
    monkeypatch.setitem(engine.VERB_TO_FN, "mesh:finToCompletePerformanceIndex", "fin_tcpi")
    monkeypatch.setenv("FIN_EXPORT_PROFILE_OVERLAY_DIRS", str(SAMPLE))
    p = {x.name: x for x in export_profiles.load_export_profiles(declared=declared)}
    monkeypatch.setattr(engine, "PROFILES", p)
    return p


def _build(profiles, out):
    return cdrl.build_cdrl(
        engine.STATE, profiles[PROFILE], program_id=PROGRAM, data_as_of="2026-09-30", generated_on="2026-10-28",
        out_dir=out, run_source=lambda fn, params: engine._cdrl_source(fn, params, caller=ALICE))


def _methods(path):
    wb = openpyxl.load_workbook(path)
    return {r[0].value: [c.value for c in r] for r in wb["Methods"].iter_rows(min_row=2)}


def _source(env, fn):
    return next(s for s in env["sources"] if s["fn"] == fn)


def _verb_name(fn):
    return engine.BY_FN[fn]["verb"].split(":", 1)[-1]


def test_the_profile_has_a_built_in_source_with_a_module():
    """The premise: without it every test below would read a declared row and pass vacuously."""
    assert BUILTIN not in engine.DECLARED
    assert measures.METHOD_MODULE[BUILTIN]["name"] == MODULE


def test_a_built_in_row_names_its_modules_version(profiles, tmp_path):
    path, env = _build(profiles, tmp_path)
    fn, measure_id, name, version, sha, module = _methods(path)[BUILTIN]
    assert (fn, measure_id, name, sha) == (BUILTIN, None, _verb_name(BUILTIN), None)
    assert version == index_series.VERSION != "builtin"
    assert module == MODULE
    assert _source(env, BUILTIN)["method"] == {
        "fn": BUILTIN, "name": _verb_name(BUILTIN), "version": index_series.VERSION, "module": MODULE}


def test_the_methods_sheet_says_whose_version_it_is(profiles, tmp_path):
    """`module` is a sixth column at the end, so no existing cell moves; a declared row leaves it empty."""
    path, _ = _build(profiles, tmp_path)
    wb = openpyxl.load_workbook(path)
    assert [c.value for c in wb["Methods"][1]] == ["fn", "measure_id", "name", "version", "module_sha256", "module"]
    rows = _methods(path)
    assert "fin_tcpi" in engine.DECLARED and rows["fin_tcpi"][5] is None
    assert rows[BUILTIN][5] == MODULE


def test_the_file_names_the_module_its_answer_names(profiles):
    envelope, method = engine._cdrl_source(BUILTIN, {"program_id": PROGRAM}, caller=ALICE)
    assert (method["module"], method["version"]) == (
        envelope["method_module"]["name"], envelope["method_module"]["version"])


def test_a_module_bump_moves_the_method_and_not_the_rows(profiles, tmp_path, monkeypatch):
    """The ADR's own case: the same data under a bumped module. The rows hash stays; the method
    row and the cells hash move, so the file says which of the two changed."""
    _, before = _build(profiles, tmp_path / "a")
    monkeypatch.setitem(measures.METHOD_MODULE, BUILTIN, {"name": MODULE, "version": "0.0.0-bumped"})
    path, after = _build(profiles, tmp_path / "b")
    assert _methods(path)[BUILTIN][3] == "0.0.0-bumped"
    assert _source(after, BUILTIN)["rows_sha256"] == _source(before, BUILTIN)["rows_sha256"]
    assert after["cells_sha256"] != before["cells_sha256"]


def test_an_answer_that_names_no_module_stays_builtin(profiles, monkeypatch):
    """Read from the answer, not the table: an answer that sends no `method_module` gets
    `builtin`, even for a verb the table holds."""
    real = engine._measure_envelope

    def without_module(fn, params, *, caller):
        return {k: v for k, v in real(fn, params, caller=caller).items() if k != "method_module"}

    monkeypatch.setattr(engine, "_measure_envelope", without_module)
    _, method = engine._cdrl_source(BUILTIN, {"program_id": PROGRAM}, caller=ALICE)
    assert method == {"fn": BUILTIN, "name": _verb_name(BUILTIN), "version": "builtin"}
