"""Keep an engine's flat sibling modules and packages from outliving the test that imported them.

Several engines under `agent_fleet/` share bare module names (`seed`, `entities`, `measures`, ...).
Each engine module imports its siblings flat first and falls back to the package
(`try: import seed / except ImportError: from agent_fleet.cost_agent import seed`). In one
process, whichever engine's bare `seed` is in `sys.modules` first is bound by every engine imported
after it, so a test that stages one engine flat leaves a stranger's module for the next. This
plugin snapshots every flat root around each test and puts back any entry that changed: absent
stays absent, a replaced entry returns to the old object, a removed one is re-inserted. A root is
derived from the tree: a top-level `*.py` stem of `agent_fleet/*/`, a directory directly under
`agent_fleet/` that holds an `__init__.py` (`utils`, ...), or a package directory directly under
`agent_fleet/*/` (`measure_modules`, `graphs`, `orchestrator`, ...). The snapshot covers each root
AND its dotted children (`utils.output_rows`): a flat PACKAGE leaks the same way, and
`monkeypatch.delitem` made after an import records the tmp module as the value to restore, so the
tmp `utils` outlived its test (#723). It is test-side only because production runs each engine as its own
flat process, where only one engine's modules exist.

A fixture whose scope is wider than a function (module, class, package, session) is set up
during the first test of its scope and torn down during the last, so the per-test guard would see
its changes as that test's and undo them: a module fixture that deletes `utils*` for its module
would hold for one test only, and its teardown's restoration would be reversed again. So the guard
keeps its `before` snapshot where the hooks can reach it and folds into it what such a fixture's
setup, and its finalizers, changed. A FUNCTION-scoped fixture's changes are never folded in: they
belong to the test, and undoing them is the point (#723, where monkeypatch teardown re-installs a
tmp module). `pytest_fixture_post_finalizer` fires after a fixture's finalizers have run, so the
snapshot for finalization is taken by a finalizer registered at the end of setup, which pytest
runs first.

Those changes live for the fixture's scope, no longer. For every guarded name a wider fixture's
setup touched (added, replaced or removed), the guard remembers the value it had (or its absence)
BEFORE the setup, and when that fixture is finalized it puts that value back into the baseline. So
a module fixture that sets `sys.modules["utils"]` and never cleans up holds for its module, and the
guard undoes it at the end of the module's last test; changes its finalizers make to other names
are folded in as before.

Around each TEST, not each collected module: several test modules import an engine flat at
module scope (`import main` with `agent_fleet/restate_analyst` on `sys.path`) and rely on that
binding staying cached. Popping it after collection makes the next `import main` search a
`sys.path` that other modules have extended, and it finds another engine's `main.py`.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]

_FLEET = _ROOT / "agent_fleet"

FLAT_NAMES = frozenset(
    {p.stem for p in _FLEET.glob("*/*.py") if p.stem != "__init__" and "." not in p.stem}
    | {p.parent.name for p in _FLEET.glob("*/__init__.py")}
    | {p.parent.name for p in _FLEET.glob("*/*/__init__.py")}
)


def _guarded(name: str) -> bool:
    root, _, _ = name.partition(".")
    return root in FLAT_NAMES

_ABSENT = object()

# The current test's `before` snapshot; None outside a test's protocol.
_BEFORE: dict | None = None

# fixturedef -> snapshot taken just before its finalizers run.
_PRE_FINISH: dict = {}

# fixturedef -> {name: value before its setup, or _ABSENT} for each guarded name its setup touched.
_TOUCHED: dict = {}


def _snapshot() -> dict:
    return {n: m for n, m in list(sys.modules.items()) if _guarded(n)}


def _absorb(pre: dict, post: dict, skip=frozenset()) -> None:
    """Make what happened between two snapshots part of the current test's baseline."""
    pre = {n: m for n, m in pre.items() if n not in skip}
    post = {n: m for n, m in post.items() if n not in skip}
    for n in [n for n in pre if n not in post]:
        _BEFORE.pop(n, None)
    for n, m in post.items():
        if pre.get(n, _ABSENT) is not m:
            _BEFORE[n] = m


@contextlib.contextmanager
def _guard():
    global _BEFORE
    before = _snapshot()
    _BEFORE = before
    try:
        yield
    finally:
        _BEFORE = None
        for n in [n for n in list(sys.modules) if _guarded(n) and n not in before]:
            sys.modules.pop(n, None)
        for n, old in before.items():
            if sys.modules.get(n, _ABSENT) is not old:
                sys.modules[n] = old


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    with _guard():
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    if _BEFORE is None or fixturedef.scope == "function":
        yield
        return
    pre = _snapshot()
    try:
        yield
    finally:
        if _BEFORE is not None:
            post = _snapshot()
            _absorb(pre, post)
            _TOUCHED[fixturedef] = {
                n: pre.get(n, _ABSENT)
                for n in set(pre) | set(post)
                if pre.get(n, _ABSENT) is not post.get(n, _ABSENT)
            }
            # Added after the fixture's own teardown, so it runs before it (finalizers pop last-first).
            fixturedef.addfinalizer(lambda: _PRE_FINISH.__setitem__(fixturedef, _snapshot()))


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_post_finalizer(fixturedef, request):
    yield
    pre = _PRE_FINISH.pop(fixturedef, None)
    touched = _TOUCHED.pop(fixturedef, {})
    if pre is None or _BEFORE is None or fixturedef.scope == "function":
        return
    _absorb(pre, _snapshot(), skip=touched)
    for n, old in touched.items():
        if old is _ABSENT:
            _BEFORE.pop(n, None)
        else:
            _BEFORE[n] = old
