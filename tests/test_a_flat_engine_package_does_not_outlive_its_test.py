"""Seal: an engine's flat PACKAGE (`utils`) and its dotted children (`utils.output_rows`) must not
outlive the test that imported them (plugin `tests/flat_engine_modules.py`).

#723 in miniature. File A stages a tmp `utils` package with an `output_rows` submodule, imports it,
and only THEN calls `monkeypatch.delitem` on both: monkeypatch records whatever is there at the
call, so teardown re-installs the tmp modules. File B, sorted after it, asserts neither is in
`sys.modules`. Both run in a subprocess with the repo's conftest out of the way, once WITH the plugin
(must pass) and once WITHOUT (the control: must fail, B on the assertion), so the seal is shown able
to fire.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_A = '''
import sys

def test_a_stages_a_tmp_utils_and_deletes_after_the_import(tmp_path, monkeypatch):
    pkg = tmp_path / "utils"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("TMP = True", encoding="utf-8")
    (pkg / "output_rows.py").write_text("TMP = True", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    for n in [n for n in sys.modules if n == "utils" or n.startswith("utils.")]:
        monkeypatch.delitem(sys.modules, n)
    import utils.output_rows  # noqa: F401
    monkeypatch.delitem(sys.modules, "utils.output_rows")  # AFTER the import: records the tmp module
    monkeypatch.delitem(sys.modules, "utils")
'''

_B = '''
import sys

def test_b_no_tmp_utils_survives():
    for n in ("utils", "utils.output_rows"):
        m = sys.modules.get(n)
        assert not getattr(m, "TMP", False), f"{n} is the tmp module a previous test staged: {m!r}"
'''


def _run(tmp_path, *plugin):
    a = tmp_path / "test_a_stage.py"
    b = tmp_path / "test_b_consume.py"
    a.write_text(_A, encoding="utf-8")
    b.write_text(_B, encoding="utf-8")
    # Own ini and rootdir, as in the module seal: collection must not walk the temp directory.
    ini = tmp_path / "pytest.ini"
    ini.write_text("[pytest]\n", encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly",
         "-p", "no:random_order", "-c", str(ini), "--rootdir", str(tmp_path), *plugin, str(a), str(b)],
        cwd=ROOT, capture_output=True, text=True,
    )


def test_THE_PLUGIN_KEEPS_A_FLAT_PACKAGE_FROM_OUTLIVING_ITS_TEST(tmp_path):
    r = _run(tmp_path, "-p", "tests.flat_engine_modules")
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-500:]


def test_CONTROL_WITHOUT_THE_PLUGIN_THE_SAME_FILES_FAIL_ON_THE_ASSERTION(tmp_path):
    r = _run(tmp_path)
    assert r.returncode != 0, "control did not fail: the seal cannot fire\n" + r.stdout[-1500:]
    assert "test_b_consume.py::test_b_no_tmp_utils_survives" in r.stdout and "FAILED" in r.stdout, r.stdout[-1500:]
    assert "is the tmp module" in r.stdout, r.stdout[-1500:]


def test_THE_DERIVED_ROOTS_INCLUDE_PACKAGES():
    from tests.flat_engine_modules import FLAT_NAMES, _guarded

    assert {"utils", "measure_modules", "graphs", "orchestrator"} <= FLAT_NAMES
    assert _guarded("utils.output_rows") and _guarded("utils")
    assert not _guarded("utilsx") and not _guarded("json.decoder")
