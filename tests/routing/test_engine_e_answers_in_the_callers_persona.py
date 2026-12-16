"""Engine E's knowledge-graph verb has no owner persona, so it answers in the caller's.

MEASURED on 0.4.102 (perf's B2): a mechanic asked engine E a maintenance question, and the answer
came back headed "for Auditor". The dispatch puts a verb's `owner_persona` ahead of the caller's
(gateway.py, the supervisor, spo_step_executor.py), and engine E registered
`mesh:queryKnowledgeGraph` as AUDITOR, a persona that is in no cell and that nobody can act as.
Nothing gates on this field for this verb: no filter compares it, entitlement reads the caller's
cell, and the docs-page grants derived from owner cells cover only the verbs the corpus explains,
which this one is not.

The rule sealed here: every `mesh:queryKnowledgeGraph` registration in engine E's source, and the
two sandbox seed rows for the same verb, carry no owner persona. The registrations are READ from
the source with `ast`, never imported. scripts/recreate_verb_edges.py acts when it is imported.

Controls: the same reader finds the three registrations, so it cannot pass vacuously by finding
none, and it reads a non-empty persona off a resolveInstance registration, which keeps one,
because a lookup's persona is never an answer's voice.
"""
from __future__ import annotations

import ast
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_ENGINE_E = _REPO / "agent_fleet" / "neo4j_expert" / "main.py"
_SEEDS = (_REPO / "scripts" / "seed_sandbox_predicates.py", _REPO / "scripts" / "recreate_verb_edges.py")
_VERB = "mesh:queryKnowledgeGraph"


def _registrations(path: Path) -> list[tuple[str, object]]:
    """(verb, owner_persona) for each register_engine_to_mesh(...) call. An absent keyword reads
    as None, the same as `owner_persona=None`."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "register_engine_to_mesh"):
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        verb = ast.literal_eval(kw["verb"])
        persona = ast.literal_eval(kw["owner_persona"]) if "owner_persona" in kw else None
        out.append((verb, persona))
    return out


def _dict_rows(path: Path) -> list[dict]:
    """Every dict literal in the file, keeping its constant keys and values."""
    return [{k.value: v.value for k, v in zip(node.keys, node.values)
             if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)}
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Dict)]


def _seed_rows(path: Path) -> list[dict]:
    """The dict literals naming the verb under "verb_iri" or "iri"."""
    return [r for r in _dict_rows(path) if _VERB in (r.get("verb_iri"), r.get("iri"))]


def test_engine_e_registers_the_graph_verb_with_no_owner_persona():
    found = [p for v, p in _registrations(_ENGINE_E) if v == _VERB]
    assert len(found) == 3, f"expected engine E's three {_VERB} registrations, read {len(found)}"
    assert all(not p for p in found), f"{_VERB} registered with owner_persona {found}"


def test_the_sandbox_seeds_match_the_registration():
    for path in _SEEDS:
        rows = _seed_rows(path)
        assert len(rows) == 1, f"{path.name}: expected one {_VERB} row, read {len(rows)}"
        assert "owner_persona" in rows[0], f"{path.name}: the row has no owner_persona key"
        assert not rows[0]["owner_persona"], f"{path.name}: owner_persona {rows[0]['owner_persona']!r}"


def test_control_the_reader_finds_a_lookups_persona():
    lookups = [p for v, p in _registrations(_ENGINE_E) if v == "mesh:resolveInstance"]
    assert lookups and all(isinstance(p, str) and p for p in lookups), lookups


def test_control_the_seed_reader_finds_a_persona_where_one_is_set():
    other = [r for r in _dict_rows(_SEEDS[0]) if r.get("owner_persona")]
    assert other, "the seed reader read no owner_persona at all"

