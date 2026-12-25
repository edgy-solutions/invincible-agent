"""Engine E's model cannot send the graph a query of its own (ADR-0025, the query DSL).

`execute_cypher` ran any Cypher it was given, past every gate. The DSL replaced it, but it stayed in
the engine, one entry in `tools=[...]` away from the model. It is gone, and this holds that.

Run: uv run pytest tests/security/test_engine_e_takes_no_cypher_from_its_model.py -q
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

_ENGINE = Path(__file__).resolve().parents[2] / "agent_fleet" / "neo4j_expert"

#: The tools reviewed for the DSL. A new one is added here on purpose, after a gate review.
REVIEWED = {"find_nodes", "traverse", "fetch_content", "count_accessible", "get_graph_schema",
            "search_manual_text"}


def _functions(tree: ast.AST) -> list:
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _is_tool(fn) -> bool:
    return any(ast.unparse(d).split("(")[0].split(".")[-1] == "tool" for d in fn.decorator_list)


def _tools(tree: ast.AST) -> set[str]:
    """Every function made a tool, and everything handed to an agent as one."""
    handed = {ast.unparse(item) for call in ast.walk(tree) if isinstance(call, ast.Call)
              for kw in call.keywords if kw.arg == "tools"
              for item in (kw.value.elts if isinstance(kw.value, ast.List) else [kw.value])}
    return handed | {fn.name for fn in _functions(tree) if _is_tool(fn)}


def _sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(_ENGINE.glob("*.py"))}


def _unreviewed(sources: dict[str, str]) -> set[str]:
    return {name for text in sources.values() for name in _tools(ast.parse(text))} - REVIEWED


def test_every_tool_of_the_engine_is_a_reviewed_one():
    sources = _sources()
    assert _tools(ast.parse(sources["service.py"])) == REVIEWED
    assert _unreviewed(sources) == set()


@pytest.mark.parametrize("planted", [
    "@tool\ndef execute_cypher(query: str) -> str: ...\n",
    "@smolagents.tool\ndef run(query): ...\n",
    "CodeAgent(tools=[find_nodes, _run_read], model=m)\n",
    "CodeAgent(tools=EVERYTHING, model=m)\n",
], ids=["the-old-tool", "another-spelling", "handed-over-undecorated", "a-list-made-elsewhere"])
def test_the_check_goes_red_on_a_planted_tool(planted):
    assert _unreviewed({"planted.py": planted})
