"""A menu build that could not read the dataset contract is not held for ever.

`load_askable_builtins` leaves a money verb with no unit when `declared_unit` raises `AssetUnavailable`.
The menu cache must not keep that build until a restart: it re-reads after `BUILTINS_REREAD_SECONDS`
(at most once per interval), and a build where every unit was readable is cached as before.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_the_menu_rereads_an_unreadable_contract.py
"""
from __future__ import annotations

import logging

import pytest

pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs as _asset_inputs, measure_verbs  # noqa: E402
from src.iagent import menu_blocks  # noqa: E402


class Reader:
    """A fake contract reader: counts calls; readable or not as set."""

    def __init__(self, readable: bool):
        self.readable, self.calls = readable, 0

    def __call__(self, fn, row):
        self.calls += 1
        if not self.readable:
            raise _asset_inputs.AssetUnavailable("fake: contract cannot be read")
        return "EUR"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def rig(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(menu_blocks, "_monotonic", clock)
    menu_blocks.clear_cache()

    def install(readable):
        reader = Reader(readable)
        monkeypatch.setattr(measure_verbs, "declared_unit", reader)
        return reader

    yield install, clock
    menu_blocks.clear_cache()


def _units():
    return [e.get("unit") for e in menu_blocks._builtin_measures()]


def test_a_menu_built_unreadable_shows_the_unit_once_the_contract_is_readable(rig, caplog):
    install, clock = rig
    reader = install(False)
    assert not any(_units())
    reader.readable = True
    clock.now += menu_blocks.BUILTINS_REREAD_SECONDS - 1
    assert not any(_units())                       # inside the interval: still the held build
    clock.now += 2
    with caplog.at_level(logging.INFO, logger=menu_blocks.logger.name):
        units = _units()
    assert "EUR" in units
    assert sum("now show their units" in r.getMessage() for r in caplog.records) == 1
    calls = reader.calls
    clock.now += 10 * menu_blocks.BUILTINS_REREAD_SECONDS
    _units()
    assert reader.calls == calls                   # fully read: cached for good


def test_a_menu_built_readable_is_cached(rig):
    install, clock = rig
    reader = install(True)
    assert "EUR" in _units()
    calls = reader.calls
    assert calls
    for _ in range(3):
        clock.now += 10 * menu_blocks.BUILTINS_REREAD_SECONDS
        assert "EUR" in _units()
    assert reader.calls == calls


def test_a_permanently_unreadable_contract_is_re_read_at_most_once_per_interval(rig):
    install, clock = rig
    reader = install(False)
    _units()
    per_build = reader.calls
    assert per_build
    for _ in range(5):
        clock.now += 5
        _units()
    assert reader.calls == per_build               # within the interval: no re-read
    clock.now += menu_blocks.BUILTINS_REREAD_SECONDS
    for _ in range(5):
        _units()
    assert reader.calls == 2 * per_build           # one re-read after it, not one per request
