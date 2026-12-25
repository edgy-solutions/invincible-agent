"""WHEN A SCHEMA READ FAILS, ENGINE O'S LOG LINE SAYS SO AND NOTHING MORE.

A driver's exception text carries the store's address, and can carry the statement. saf's ruling of
2026-12-24: these lines print what was read and the outcome only, never `read.detail`.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/routing/test_an_engine_o_log_line_carries_no_store_text.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_predicate_hybrid_search import ontology_main  # noqa: E402,F401

#: Shaped like the driver's own message for a store it cannot reach. The name is reserved, not real.
ADDRESS = "graph.invalid:7687"
MESSAGE = f"Couldn't connect to {ADDRESS} (resolved to ('192.0.2.7:7687',))"


class _DeadDriver:
    """Fails at the first thing a read asks of it."""

    def session(self, *_, **__):
        raise RuntimeError(MESSAGE)

    def execute_query(self, *_, **__):
        raise RuntimeError(MESSAGE)


async def _served(mod):
    assert await mod._served_class_uris(["MAINTENANCE"]) == frozenset()


async def _chains(mod):
    assert await mod._read_class_chains(["urn:x#A"], caller="ana@x") == ({}, "unavailable")


#: (the read, the words its line opens with)
READS = [
    pytest.param(_served, "served-class lookup did not answer", id="served"),
    pytest.param(_chains, "class-chain lookup did not answer", id="chains"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("read, says", READS)
async def test_the_line_names_the_read_and_the_outcome_only(
        ontology_main, monkeypatch, capsys, read, says):  # noqa: F811
    monkeypatch.setattr(ontology_main, "_NEO4J_DRIVER", _DeadDriver())
    monkeypatch.setattr(ontology_main, "_SERVED_CACHE", {})
    await read(ontology_main)
    printed = capsys.readouterr()
    said = printed.out + printed.err
    assert f"{says} (failed)" in said, f"the outage was not logged: {said!r}"
    for text in (ADDRESS, "192.0.2.7", "Couldn't connect", "RuntimeError"):
        assert text not in said, f"the log line carries the store's own text: {said!r}"


def test_control_the_reads_detail_does_carry_the_address(ontology_main, monkeypatch):  # noqa: F811
    """Without this, the absence above could mean only that the double never said the address."""
    monkeypatch.setattr(ontology_main, "_NEO4J_DRIVER", _DeadDriver())
    read = ontology_main._schema_graph().ancestors_batch(
        ontology_main._SCHEMA_READER, ["urn:x#A"], max_hops=2)
    assert read.outcome == "failed"
    assert ADDRESS in read.detail
