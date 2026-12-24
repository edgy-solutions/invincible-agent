"""WHEN A SCHEMA READ FAILS, ENGINE O'S LOG LINE SAYS SO AND NOTHING MORE.

A driver's exception text carries the store's address, and can carry the statement. saf's ruling of
2026-12-24: these lines print what was read and the outcome only, never `read.detail`.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/routing/test_an_engine_o_log_line_carries_no_store_text.py -q
"""
from __future__ import annotations

import ast
import inspect
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_TESTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_TESTS), str(_TESTS.parent)]
from test_predicate_hybrid_search import ontology_main  # noqa: E402,F401
from tests.routing import test_a_compatible_verb_is_not_crowded_out_of_recall as _crowd  # noqa: E402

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


async def _labels(mod):
    assert await mod._read_class_labels(["urn:x#A"]) == {}


#: (the read, the words its line opens with)
READS = [
    pytest.param(_labels, "input-declared label read did not answer", id="labels"),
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


@pytest.mark.asyncio
async def test_the_ancestor_chains_line_on_classify_predicate(ontology_main, monkeypatch, capsys):  # noqa: F811
    verb, subject = "urn:x#verb", "urn:x#A"

    class _B:
        async def ClassifyPredicate(self, **_):
            return SimpleNamespace(resolved_verb_iri=verb, confidence_score=0.9, reasoning="stub")
    monkeypatch.setattr(ontology_main, "_WEAVIATE_CLIENT",
                        _crowd._Client([_crowd._row(verb, subject, [], 0.9)]))
    monkeypatch.setattr(ontology_main, "embed_query", lambda text, *a, **k: [0.0])
    monkeypatch.setattr(ontology_main, "b", _B())
    monkeypatch.setattr(ontology_main, "TypeBuilder", _crowd._Enum)
    monkeypatch.setattr(ontology_main, "_NEO4J_DRIVER", _DeadDriver())
    await ontology_main.classify_predicate(ontology_main.ClassifyPredicateRequest(
        query="q", subject_uri=subject, entitled_domains=["MAINTENANCE"], domain="MAINTENANCE",
        compatible_verb_iris=[verb]))
    said = "".join(capsys.readouterr())
    assert f"subClassOf chain UNAVAILABLE for {subject!r} (failed)" in said, said
    for text in (ADDRESS, "192.0.2.7", "Couldn't connect", "RuntimeError"):
        assert text not in said, f"the log line carries the store's own text: {said!r}"


#: The startup probe's line. It is an older item with its own ruling (2026-12-16) and its own PR.
STILL_PRINTS = ["probe.detail"]


def _printed_details(source: str) -> list[str]:
    return [ast.unparse(n) for call in ast.walk(ast.parse(source))
            if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "print"
            for n in ast.walk(call) if isinstance(n, ast.Attribute) and n.attr == "detail"]


def test_no_other_print_in_engine_o_carries_a_detail(ontology_main):  # noqa: F811
    assert _printed_details(inspect.getsource(ontology_main)) == STILL_PRINTS


def test_control_the_reader_of_prints_sees_a_detail():
    assert _printed_details('print(f"x ({read.detail})")\nprint(read.outcome)') == ["read.detail"]
