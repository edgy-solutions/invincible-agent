"""Engine F caches a caller's held domains for 30 seconds, as engine O does.

WHY: every filled pick walked the caller's grants in the directory (one call for the groups plus one
per group). `_held_domains` now answers from a TTL cache keyed by the caller, so a withdrawn grant
takes effect within `ENGINE_F_GRANT_TTL_S` (default 30). A failed walk is not cached; an empty holding
is; a service and an empty caller never reach the cache.

The clock is injected, nothing sleeps. Each arm has its control: the same call after the TTL walks again.

Run: uv run --no-sync pytest tests/finance/test_engine_f_caches_a_persons_groups_for_30_seconds.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.finance_agent import main as engine  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Walk:
    """A fake `entitled_domains`: counts walks, answers from `held`, can be told to fail."""

    def __init__(self, held=None):
        self.held = held or {}
        self.calls = []
        self.fail = False

    def __call__(self, caller, **kw):
        self.calls.append(caller)
        if self.fail:
            raise httpx.ConnectError("directory down")
        return self.held.get(caller, [])


@pytest.fixture
def rig(monkeypatch):
    clock, walk = Clock(), Walk({"alice@example.com": ["program_finance"], "bob@example.com": ["other"]})
    monkeypatch.delenv("ENGINE_F_GRANT_TTL_S", raising=False)
    monkeypatch.setattr(engine, "_GRANT_CACHE", engine._GrantCache(clock=clock))
    monkeypatch.setattr(engine, "entitled_domains", walk)
    return clock, walk


def test_a_second_call_inside_30_seconds_makes_no_second_walk(rig):
    clock, walk = rig
    assert engine._held_domains("alice@example.com") == {"PROGRAM_FINANCE"}
    clock.now += 29
    assert engine._held_domains("alice@example.com") == {"PROGRAM_FINANCE"}
    assert len(walk.calls) == 1
    # control: at 30 s the entry has expired and the walk repeats
    clock.now += 1
    engine._held_domains("alice@example.com")
    assert len(walk.calls) == 2


def test_a_failure_is_not_cached(rig):
    _, walk = rig
    walk.fail = True
    with pytest.raises(httpx.HTTPError):
        engine._held_domains("alice@example.com")
    walk.fail = False
    assert engine._held_domains("alice@example.com") == {"PROGRAM_FINANCE"}
    assert len(walk.calls) == 2
    # control: the success IS cached
    engine._held_domains("alice@example.com")
    assert len(walk.calls) == 2



def test_an_outage_inside_30_seconds_is_answered_from_the_cache_and_at_30_seconds_is_raised(rig):
    """A grant read in the last 30 s stands through a directory outage: the same window in which a
    withdrawn grant still stands. From 30 s the outage reaches the caller, as it did before the cache."""
    clock, walk = rig
    assert engine._held_domains("alice@example.com") == {"PROGRAM_FINANCE"}
    walk.fail = True
    clock.now += 29
    assert engine._held_domains("alice@example.com") == {"PROGRAM_FINANCE"}
    assert len(walk.calls) == 1
    # control: at 30 s the entry has expired, the walk is made, and the outage is raised
    clock.now += 1
    with pytest.raises(httpx.HTTPError):
        engine._held_domains("alice@example.com")
    assert len(walk.calls) == 2

def test_a_ttl_of_zero_walks_every_time(rig, monkeypatch):
    clock, walk = rig
    monkeypatch.setenv("ENGINE_F_GRANT_TTL_S", "0")
    monkeypatch.setattr(engine, "_GRANT_CACHE", engine._GrantCache(clock=clock))
    engine._held_domains("alice@example.com")
    engine._held_domains("alice@example.com")
    assert len(walk.calls) == 2
    # control: the default walks once
    monkeypatch.delenv("ENGINE_F_GRANT_TTL_S")
    monkeypatch.setattr(engine, "_GRANT_CACHE", engine._GrantCache(clock=clock))
    walk.calls.clear()
    engine._held_domains("alice@example.com")
    engine._held_domains("alice@example.com")
    assert len(walk.calls) == 1


def test_an_unparsable_ttl_falls_back_to_the_default(monkeypatch):
    monkeypatch.delenv("ENGINE_F_GRANT_TTL_S", raising=False)
    default = engine._GrantCache().ttl_s
    monkeypatch.setenv("ENGINE_F_GRANT_TTL_S", "soon")
    assert engine._GrantCache().ttl_s == default


def test_an_empty_holding_is_cached(rig):
    _, walk = rig
    assert engine._held_domains("nobody@example.com") == frozenset()
    assert engine._held_domains("nobody@example.com") == frozenset()
    assert len(walk.calls) == 1


def test_the_default_ttl_is_30(monkeypatch):
    monkeypatch.delenv("ENGINE_F_GRANT_TTL_S", raising=False)
    assert engine._GrantCache().ttl_s == 30.0


@pytest.mark.parametrize("caller", ["svc:engine-x", "", "   "])
def test_a_service_and_an_empty_caller_make_no_walk_and_store_nothing(rig, caller):
    _, walk = rig
    assert engine._held_domains(caller) == frozenset()
    assert walk.calls == []
    assert engine._GRANT_CACHE._rows == {}
    # control: a person does walk and is stored
    engine._held_domains("alice@example.com")
    assert len(walk.calls) == 1 and list(engine._GRANT_CACHE._rows) == ["alice@example.com"]


def test_two_callers_are_cached_separately(rig):
    _, walk = rig
    assert engine._held_domains("alice@example.com") == {"PROGRAM_FINANCE"}
    assert engine._held_domains("bob@example.com") == {"OTHER"}
    assert engine._held_domains("alice@example.com") == {"PROGRAM_FINANCE"}
    assert walk.calls == ["alice@example.com", "bob@example.com"]
    # the key is the stripped caller
    assert engine._held_domains("  alice@example.com ") == {"PROGRAM_FINANCE"}
    assert len(walk.calls) == 2
