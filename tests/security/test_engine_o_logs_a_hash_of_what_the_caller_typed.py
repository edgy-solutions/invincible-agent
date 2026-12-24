"""ENGINE O'S OWN LOG LINES KEEP A HASH OF WHAT THE CALLER TYPED, NEVER THE WORDS (saf, 2026-12-24).

Who asked about what belongs in the decision rows, under their own retention, not in a log. The
question, the name being looked up, its sub-terms, the names the planner took from the question and
a slot's spoken value each appear as `sha8`: one hash joins the lines of one lookup, and an operator
who has the words can compute it. Providers, classes, domains, scores and what the CATALOGUE calls
a matched row stay in clear: none of them is what the caller typed.

The seal reads every log call in engine O; the tests below it drive the lines that can be driven
without a store. No reply changes: `refused` and `refusals` still repeat the caller's value to them.

KNOWN LIMITS. The seal knows typed text by the names engine O gives it (`TYPED`); text copied into a
variable of another name is not seen. A slot NAME the model invented is printed, as before. BAML, the library
that makes the model calls, prints whole prompts and replies to the same log, the question included,
unless `BAML_LOG` is `off` or `error`. Nothing in this repository sets it.
"""
from __future__ import annotations

import ast
import asyncio
import json
import types
from pathlib import Path

import pytest
from fastapi import HTTPException

from agent_fleet.ontology_service import main as eo
from agent_fleet.utils.failure_text import sha8
from iagent_mesh.results import MeshResult

ENGINE = Path(__file__).resolve().parents[2] / "agent_fleet" / "ontology_service"
#: What engine O calls the caller's words: variables, fields and keys alike.
TYPED = {"query", "identifier", "_name", "_lookup_terms", "entity_ref", "entity_refs", "spoken",
         "spoken_value", "slots_json", "refused", "sub_query", "_written"}
#: What may be made of them for a log.
HIDES = {"sha8", "len", "type", "bool"}
LEVELS = {"debug", "info", "warning", "error", "exception", "critical", "log"}


def _says(node: ast.AST, typed: set[str]) -> bool:
    """Whether `node`, printed, repeats one of `typed`."""
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in HIDES:
        return False
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
        typed = set(typed)
        for gen in node.generators:
            if _says(gen.iter, typed):
                typed |= {n.id for n in ast.walk(gen.target) if isinstance(n, ast.Name)}
        made = [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
        return any(_says(part, typed) for part in made)
    if isinstance(node, ast.IfExp):
        return _says(node.body, typed) or _says(node.orelse, typed)
    if isinstance(node, ast.Name):
        return node.id in typed
    if isinstance(node, ast.Attribute) and node.attr in typed:
        return True
    if isinstance(node, ast.Subscript) and getattr(node.slice, "value", None) in typed:
        return True
    return any(_says(child, typed) for child in ast.iter_child_nodes(node))


def _is_log(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id == "print"
    return (isinstance(f, ast.Attribute) and f.attr in LEVELS
            and "log" in ast.unparse(f.value).lower())


def typed_lines(source: str) -> list[int]:
    return [n.lineno for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call) and _is_log(n)
            and any(_says(a, TYPED) for a in [*n.args, *(k.value for k in n.keywords)])]


@pytest.mark.parametrize("module", sorted(p.name for p in ENGINE.glob("*.py")))
def test_no_log_line_repeats_what_the_caller_typed(module):
    assert typed_lines((ENGINE / module).read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("line", [
    'print(f"for {identifier!r}")', 'print("for", request.query)', 'logging.info("%s", identifier)',
    '_slots_logger.warning("%s", (filled.slots_json or "")[:200])', 'print(f"{_lookup_terms}")',
    'print(f"{[t.lower() for t in _lookup_terms]}")', 'logger.info("; ".join(refused))',
    'logging.error("%s", [r["spoken"] for r in refusals])', 'print(sha8(identifier), identifier)',
    'logging.getLogger("x").info("%s", request.query)', 'print(f"{identifier if a else b}")',
])
def test_control_a_line_that_repeats_it_is_seen(line):
    assert typed_lines(line) == [1]


@pytest.mark.parametrize("line", [
    'print(f"for {sha8(identifier)}")', 'print([sha8(t) for t in _lookup_terms])',
    'logging.info("%d", len(request.query))', 'print(provider, "yes" if identifier else "no")',
    'logging.info("; ".join(f"{r[\'name\']} {sha8(str(r[\'spoken\']))}" for r in refusals))',
])
def test_control_a_line_that_hides_it_is_not(line):
    assert typed_lines(line) == []


# ── the lines themselves ────────────────────────────────────────────────────

NAME = "Zephyrine 4471"
ENGINE_X = {"provider": "engine_x", "endpoint_url": "http://engine-x.invalid/resolve_instance"}


@pytest.fixture
def log(caplog, capsys):
    """All engine O has said, by print or by logger, checked for the caller's words."""
    caplog.set_level("DEBUG")

    def _said() -> str:
        text = capsys.readouterr().out + caplog.text
        assert "Zephyrine" not in text and "4471" not in text, text
        return text
    return _said


@pytest.mark.parametrize("raised, says", [(HTTPException(status_code=403), "HTTP 403"),
                                          (KeyError(NAME), "KeyError")])
def test_a_lookup_that_engine_o_refused_itself(monkeypatch, log, raised, says):
    asked = []

    async def refuses(request):
        asked.append((request.identifier, request.query))
        raise raised
    monkeypatch.setattr(eo, "resolve_instance", refuses)
    out = asyncio.run(eo._call_resolver({"provider": eo._SELF_RESOLVE_PROVIDER}, NAME, NAME))
    assert out.status == "error"
    assert asked == [(NAME, NAME)], "the lookup itself is given the words"
    said = log()
    assert f"sha8={sha8(NAME)}: {says}" in said


def test_a_fan_out_and_a_withheld_number(monkeypatch, log):
    asked = []

    async def none(resolver, term, *_, **__):
        asked.append(term)
        return eo._ResolverOutcome(status="ok", candidates=[], provider=resolver["provider"],
                                   endpoint_url="", elapsed_s=0.0)
    monkeypatch.setattr(eo, "_call_resolver", none)
    monkeypatch.setattr(eo, "_discover_instance_resolvers", lambda *a, **k: MeshResult.answered([ENGINE_X]))
    asyncio.run(eo._resolve_instance(NAME, NAME, ["SUSTAINMENT"]))
    said = log()
    assert NAME in asked, "the provider is still asked for the words themselves"
    assert f"fan-out for identifier sha8={sha8(NAME)}: terms_sha8=[" in said
    assert all(f"'{sha8(term)}'" in said for term in asked)
    assert f"withholding bare numeric sub-term sha8={sha8('4471')} from identifier sha8={sha8(NAME)}" in said


def test_a_reply_that_is_reused(monkeypatch, log):
    async def none(resolver, *_, **__):
        return eo._ResolverOutcome(status="ok", candidates=[], provider=resolver["provider"],
                                   endpoint_url="", elapsed_s=0.0)
    monkeypatch.setenv("IAGENT_ROUTING_LOOKUP_REUSE_S", "5")
    monkeypatch.setattr(eo, "_call_resolver", none)
    monkeypatch.setattr(eo, "_asker_key", lambda *_: "the same asker")
    for _ in range(2):
        asyncio.run(eo._call_or_reuse_resolver(ENGINE_X, NAME, NAME, user_email="ana@x"))
    assert f"'engine_x': reply reused for identifier sha8={sha8(NAME)}" in log()


def test_a_docs_question_that_binds_no_page(monkeypatch, log):
    async def nothing(_query):
        return {"score": 0.1, "coverage": 0.0, "runner_up": 0.0}
    monkeypatch.setattr(eo, "_acts_in_docs", lambda _domains: True)
    monkeypatch.setattr(eo, "_match_docs_subject", nothing)
    assert asyncio.run(eo._resolve_docs_subject(eo.ResolveRequest(query=NAME, domains=["DOCS"]))) is None
    assert f"bound nothing for question sha8={sha8(NAME)} (score=0.1" in log()


SLOTS = [{"name": "part", "kind": "spoken-mandatory", "type": "str", "referent": "urn:x#Part"},
         {"name": "group", "kind": "spoken-optional", "type": "str", "values": ["a", "b"]},
         {"name": "window", "kind": "spoken-optional", "type": "list[str]"}]


@pytest.fixture
def fill(monkeypatch):
    def _fill(reply: str, resolved=(None, {"instance_match": "empty"})):
        async def model(**_):
            return types.SimpleNamespace(slots_json=reply, confidence=0.9, reasoning="r")

        async def bound(request, **_):
            return request, None

        async def resolve(*_, **__):
            return resolved

        async def chains(cands, **_):
            return cands
        monkeypatch.setattr(eo, "_bound", bound)
        monkeypatch.setattr(eo.b, "FillVerbSlots", model)
        monkeypatch.setattr(eo, "_resolve_instance", resolve)
        monkeypatch.setattr(eo, "_attach_class_chains", chains)
        return asyncio.run(eo.fill_slots(eo.FillSlotsRequest(
            query="q", verb_iri="mesh:v", declarations=json.dumps(SLOTS), user_email="ana@x")))
    return _fill


def test_a_slot_reply_that_cannot_be_parsed(fill, log):
    reply = f"{{ {NAME}"
    fill(reply)
    assert f"unparseable slots_json, length={len(reply)} sha8={sha8(reply)}" in log()


def test_values_that_are_refused(fill, log):
    got = fill(json.dumps({"group": NAME, "window": NAME, "invented": NAME}))
    said, h = log(), sha8(NAME)
    for name, why in (("group", "not_on_list"), ("window", "bare_string_for_list"), ("invented", "undeclared")):
        assert f"{name} ({why}) sha8={h}" in said
    # The reply is as it was: it repeats the value, except for a name the verb does not declare.
    assert [NAME in r for r in got.refused] == [True, True, False]
    assert [r["spoken"] for r in got.refusals] == [NAME] * 3


def test_a_value_that_resolves_to_nothing(fill, log):
    got = fill(json.dumps({"part": NAME}))
    assert f"mesh:v.part could not resolve the value sha8={sha8(NAME)} (" in log()
    assert got.resolution["part"]["spoken"] == NAME


def test_a_value_that_resolves_to_the_wrong_kind(fill, log):
    fill(json.dumps({"part": NAME}), ("urn:x#Tool", {
        "instance_resolved": True, "instance_match": "exact", "instance_id": "urn:i#7",
        "instance_class_uri": "urn:x#Tool", "instance_label": "seven", "instance_score": 1.0}))
    assert f"resolved the value sha8={sha8(NAME)} to urn:i#7, which is a urn:x#Tool" in log()
