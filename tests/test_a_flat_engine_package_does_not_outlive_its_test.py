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


# --- Fixtures wider than a function ---------------------------------------------------------------
# A module-scoped fixture is set up during the first test of its module and torn down during the last.
# The per-test guard must count what those two steps change as the baseline of that test, not undo it.


def _run_files(tmp_path, files, *plugin):
    paths = []
    for name, text in files.items():
        f = tmp_path / name
        f.write_text(text, encoding="utf-8")
        paths.append(str(f))
    ini = tmp_path / "pytest.ini"
    ini.write_text("[pytest]\n", encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly",
         "-p", "no:random_order", "-c", str(ini), "--rootdir", str(tmp_path), *plugin, *paths],
        cwd=ROOT, capture_output=True, text=True,
    )


_SETUP_A = '''
import sys
import types

import pytest


@pytest.fixture(scope="module", autouse=True)
def _staged_utils():
    with pytest.MonkeyPatch.context() as mp:
        m = types.ModuleType("utils")
        m.__path__ = []
        m.TMP = True
        mp.setitem(sys.modules, "utils", m)
        yield


def test_first_sees_the_staged_utils():
    assert sys.modules["utils"].TMP


def test_second_still_sees_the_staged_utils():
    assert sys.modules["utils"].TMP
'''

_SETUP_B = '''
import sys


def test_b_no_tmp_utils_survives():
    assert not getattr(sys.modules.get("utils"), "TMP", False)
'''


def test_PIN_SETUP_A_MODULE_FIXTURES_STAGING_SURVIVES_THE_MODULES_FIRST_TEST(tmp_path):
    r = _run_files(tmp_path, {"test_a_setup.py": _SETUP_A, "test_b_after.py": _SETUP_B},
                   "-p", "tests.flat_engine_modules")
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-500:]
    assert "3 passed" in r.stdout, r.stdout[-500:]


_TEARDOWN_A = '''
import sys
import types

_m = types.ModuleType("utils")
_m.__path__ = []
_m.TOKEN = "__TOKEN__"
sys.modules["utils"] = _m  # collection time, outside any test's protocol


def test_a_runs():
    pass
'''

_TEARDOWN_B = '''
import sys

import pytest


@pytest.fixture(scope="module", autouse=True)
def _no_flat_utils():
    with pytest.MonkeyPatch.context() as mp:
        for n in [n for n in sys.modules if n == "utils" or n.startswith("utils.")]:
            mp.delitem(sys.modules, n)
        yield


def test_first_sees_no_utils():
    assert "utils" not in sys.modules


def test_second_sees_no_utils():
    assert "utils" not in sys.modules
'''

_TEARDOWN_C = '''
import sys


def test_c_utils_was_restored_by_the_fixtures_teardown():
    assert getattr(sys.modules.get("utils"), "TOKEN", None) == "__TOKEN__"
'''


def test_PIN_TEARDOWN_A_MODULE_FIXTURES_RESTORATION_IS_NOT_UNDONE_BY_THE_GUARD(tmp_path):
    token = "tok-" + tmp_path.name
    files = {
        "test_a_collect.py": _TEARDOWN_A.replace("__TOKEN__", token),
        "test_b_delete.py": _TEARDOWN_B,
        "test_c_restored.py": _TEARDOWN_C.replace("__TOKEN__", token),
    }
    r = _run_files(tmp_path, files, "-p", "tests.flat_engine_modules")
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-500:]
    assert "4 passed" in r.stdout, r.stdout[-500:]


_UNCLEANED_A = '''
import sys
import types

import pytest


@pytest.fixture(scope="module", autouse=True)
def _staged_utils_never_cleaned_up():
    m = types.ModuleType("utils")
    m.__path__ = []
    m.TMP = True
    sys.modules["utils"] = m  # no cleanup: only the guard can end it
    yield


def test_first_sees_the_staged_utils():
    assert sys.modules["utils"].TMP


def test_second_still_sees_the_staged_utils():
    assert sys.modules["utils"].TMP
'''


def test_PIN_UNCLEANED_A_MODULE_FIXTURES_STAGING_ENDS_WITH_ITS_MODULE(tmp_path):
    r = _run_files(tmp_path, {"test_a_uncleaned.py": _UNCLEANED_A, "test_b_after.py": _SETUP_B},
                   "-p", "tests.flat_engine_modules")
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-500:]
    assert "3 passed" in r.stdout, r.stdout[-500:]


# --- Pins for the fold's edges --------------------------------------------------------------------
# Each file A installs an "orig" fake `utils` at import (collection time); file B, sorted after it,
# must find orig back. The fixtures below never clean up: only the guard can.

_ORIG_A_HEAD = '''
import sys
import types

import pytest

_orig = types.ModuleType("utils")
_orig.__path__ = []
_orig.ORIG = True
sys.modules["utils"] = _orig  # collection time, outside any test's protocol
'''

_ORIG_B = '''
import sys


def test_b_sees_orig_utils():
    assert getattr(sys.modules.get("utils"), "ORIG", False), sys.modules.get("utils")
'''

_REMOVED_A = _ORIG_A_HEAD + '''

@pytest.fixture(scope="module", autouse=True)
def _delete_utils_no_restore():
    del sys.modules["utils"]
    yield


def test_first_sees_no_utils():
    assert "utils" not in sys.modules


def test_second_sees_no_utils():
    assert "utils" not in sys.modules
'''

_REPLACED_A = _ORIG_A_HEAD + '''

@pytest.fixture(scope="module", autouse=True)
def _replace_utils_no_restore():
    r = types.ModuleType("utils")
    r.__path__ = []
    r.REPLACEMENT = True
    sys.modules["utils"] = r
    yield


def test_first_sees_the_replacement():
    assert sys.modules["utils"].REPLACEMENT


def test_second_sees_the_replacement():
    assert sys.modules["utils"].REPLACEMENT
'''

_FUNCTION_A = _ORIG_A_HEAD + '''

@pytest.fixture
def _fake_utils_no_cleanup():
    f = types.ModuleType("utils")
    f.__path__ = []
    f.FAKE = True
    sys.modules["utils"] = f


def test_first_uses_the_fixture(_fake_utils_no_cleanup):
    assert sys.modules["utils"].FAKE


def test_second_does_not():
    assert not getattr(sys.modules.get("utils"), "FAKE", False)
'''

_FINALIZER_A = '''
import sys
import types

import pytest


@pytest.fixture(scope="module", autouse=True)
def _changes_graphs_only_in_teardown():
    yield
    g = types.ModuleType("graphs")
    g.__path__ = []
    g.FAKE = True
    sys.modules["graphs"] = g  # no cleanup


def test_a_runs():
    pass
'''

_FINALIZER_B = '''
import sys


def test_b_no_fake_graphs():
    assert not getattr(sys.modules.get("graphs"), "FAKE", False)
'''


def _pin(tmp_path, a, b, passed):
    r = _run_files(tmp_path, {"test_a_pin.py": a, "test_b_after.py": b}, "-p", "tests.flat_engine_modules")
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-500:]
    assert f"{passed} passed" in r.stdout, r.stdout[-500:]


def test_PIN_REMOVED_A_MODULE_FIXTURES_DELETION_ENDS_WITH_ITS_MODULE(tmp_path):
    _pin(tmp_path, _REMOVED_A, _ORIG_B, 3)


def test_PIN_REPLACED_A_MODULE_FIXTURES_REPLACEMENT_ENDS_WITH_ITS_MODULE(tmp_path):
    _pin(tmp_path, _REPLACED_A, _ORIG_B, 3)


def test_PIN_FUNCTION_FIXTURE_A_FUNCTION_FIXTURES_CHANGE_ENDS_WITH_ITS_TEST(tmp_path):
    _pin(tmp_path, _FUNCTION_A, _ORIG_B, 3)


def test_PIN_FINALIZER_ONLY_A_CHANGE_MADE_IN_TEARDOWN_IS_UNDONE_WITH_THE_TEST(tmp_path):
    from tests.flat_engine_modules import FLAT_NAMES

    assert "graphs" in FLAT_NAMES
    _pin(tmp_path, _FINALIZER_A, _FINALIZER_B, 2)


_FINALIZER_REMOVES_A = _ORIG_A_HEAD + '''

@pytest.fixture(scope="module", autouse=True)
def _deletes_utils_only_in_teardown():
    yield
    sys.modules.pop("utils", None)  # no restore


def test_first_sees_orig():
    assert sys.modules["utils"].ORIG


def test_second_sees_orig():
    assert sys.modules["utils"].ORIG
'''


def test_PIN_FINALIZER_REMOVES_A_DELETION_MADE_IN_TEARDOWN_IS_UNDONE_WITH_THE_TEST(tmp_path):
    _pin(tmp_path, _FINALIZER_REMOVES_A, _ORIG_B, 3)


_TEST_REPLACES_A = _ORIG_A_HEAD + '''

def test_first_replaces_utils_with_no_restore():
    r = types.ModuleType("utils")
    r.__path__ = []
    r.REPLACEMENT = True
    sys.modules["utils"] = r  # plain assignment, no monkeypatch


def test_second_sees_orig():
    assert sys.modules["utils"].ORIG
'''


def test_PIN_TEST_REPLACES_A_ROOT_IS_PUT_BACK_FOR_THE_NEXT_TEST(tmp_path):
    _pin(tmp_path, _TEST_REPLACES_A, _ORIG_B, 3)
