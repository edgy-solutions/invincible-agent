"""An S1000D data module's steps, warnings, tools and contents, through engine E's gated walk.

The store double holds `tests/fixtures/s1000d_mrad/mrad.ttl` (what doc-tools' parser wrote for six
sample modules) in the shape its import gives a triple: a node keyed on `uri`, a type as a label, a
literal as a property, everything else as an edge, all under local names. It answers the reader's own
statements, taking the edges and the fields out of the Cypher, so a wrong name changes what these
tests see. It is not Neo4j and there is no network here: a time measured below is not a Neo4j time.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/docs/test_the_data_module_reader.py -q
"""
from __future__ import annotations

import ast
import dataclasses
import json
import re
from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib")

from agent_fleet.utils import markup_sources as ms  # noqa: E402
from agent_fleet.utils import module_graph as mg  # noqa: E402
from tests.test_engine_e_manual_walks import engine, mw  # noqa: E402, F401  (`engine` is a fixture)

ROOT = Path(__file__).resolve().parents[2]
MIL = "http://edgy-solutions.com/ontology/mil#"
REMOVE = f"{MIL}dmc-ODMRAD-A-34-10-01-00A-520A-A"
INSTALL = f"{MIL}dmc-ODMRAD-A-34-10-01-00A-720A-A"
ISOLATE = f"{MIL}dmc-ODMRAD-A-34-10-01-00A-421A-A"
ASPECTS = ("steps", "warnings", "tools", "contents")


def _local(iri):
    return re.split(r"[#/]", str(iri))[-1]


def _import(path):
    nodes, edges = {}, []
    for s, p, o in rdflib.Graph().parse(path):
        node = nodes.setdefault(str(s), {"uri": str(s), "labels": {"Resource"}})
        if p == rdflib.RDF.type:
            node["labels"].add(_local(o))
        elif isinstance(o, rdflib.Literal):
            node[_local(p)] = o.toPython() if o.datatype == rdflib.XSD.integer else str(o)
        else:
            nodes.setdefault(str(o), {"uri": str(o), "labels": {"Resource"}})
            edges.append((str(s), _local(p), str(o)))
    return nodes, edges


class ModuleStore:
    def __init__(self):
        self.nodes, self.edges = _import(ROOT / "tests" / "fixtures" / "s1000d_mrad" / "mrad.ttl")
        self.asked = []

    def to(self, start, edge):
        return [o for s, t, o in self.edges if (s, t) == (start, edge)]

    def into(self, end, edge):
        return len([1 for _s, t, o in self.edges if (t, o) == (edge, end)])

    def __call__(self, cypher, params):
        self.asked.append(cypher)
        if ".id = $id" in cypher:  # `piece_graph.py`'s statement: an imported node has no `id`
            assert not [n for n in self.nodes.values() if "id" in n]
            return []
        assert set(params) == {"id"} and ".uri = $id" in cypher
        root = self.nodes.get(params["id"])
        if root is None or not set(re.match(r"MATCH \(a((?::\w+)+)\)", cypher)[1][1:].split(":")) <= root["labels"]:
            return []
        edges = re.findall(r"-\[:(\w+)(?:\*0\.\.)?\]->\((?:head|cell|b)\)", cypher.split("RETURN")[0])
        if not edges:
            return [self._row(cypher, "a", root["uri"])]
        if len(edges) == 1:
            return [self._row(cypher, "b", b) | {"owners": self.into(b, edges[0])}
                    for b in self.to(root["uri"], edges[0])]
        at, rest, first = edges
        rows = []
        for head in self.to(root["uri"], at):
            ways = [(head, 0, ())]
            while ways:
                cell, depth, walked = ways.pop()
                for b in self.to(cell, first) or [None]:
                    rows.append(self._row(cypher, "b", b) | {
                        "head": head, "depth": depth, "cell": cell,
                        "lists": self.into(head, at), "owners": self.into(b, first)})
                ways += [(n, depth + 1, (*walked, (cell, n))) for n in self.to(cell, rest)
                         if (cell, n) not in walked]
        return rows[::-1]  # the store promises no order

    def _row(self, cypher, name, uri):
        node = self.nodes.get(uri, {})
        fields = re.findall(rf"\b{name}\.(\w+) AS \1", cypher)
        return {"labels": sorted(node["labels"]) if node else None, **{f: node.get(f) for f in fields}}


@pytest.fixture
def manual(engine):  # noqa: F811
    engine.store = ModuleStore()
    engine.topaz.may = {REMOVE, INSTALL, ISOLATE}
    return engine


def of(store, module, edge):
    return next(iter(store.to(module, edge)))


def step_of(module, n):
    return of(ModuleStore(), module, "hasProcedureSteps").replace("proclist-", "step-")[:-1] + str(n)


def kinds(reply):
    return [p["kind"] for p in reply.json()["pieces"]]


# ── what is served ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("module, count", [(REMOVE, 4), (INSTALL, 5)])
def test_the_steps_come_in_the_stored_order_each_with_the_warning(manual, module, count):
    r = manual.ask("steps", module).json()
    warning = of(manual.store, module, "hasWarningNode")
    assert [v["id"] for v in r["steps"]] == [step_of(module, n) for n in range(1, count + 1)]
    assert all(v["warnings"] == [warning] and v["tools"] == [] for v in r["steps"])
    shown = {p["id"]: p for p in r["pieces"]}
    for step in r["steps"]:
        assert shown[step["id"]]["text"] == manual.store.nodes[step["id"]]["hasStepText"]
    assert shown[warning]["text"] == "Disconnect power before removal."
    assert shown[warning]["warning_type"] == "warning"


def test_the_tools_are_the_procedures_and_never_a_steps(manual):
    r = manual.ask("tools", REMOVE).json()
    tools = [p for p in r["pieces"] if p["kind"] == "tool_mention"]
    assert [t["text"] for t in tools] == ["ODM-SE-0001"] and tools[0]["title"]
    assert len(r["steps"]) == 4 and all(v["tools"] == [] and v["warnings"] for v in r["steps"])
    assert any("whole procedure" in n for n in r["notes"])


def test_the_warnings_and_the_contents(manual):
    assert kinds(manual.ask("warnings", REMOVE)) == ["warning"]
    r = manual.ask("contents", REMOVE)
    assert kinds(r) == ["procedure", "warning", "step", "step", "step", "step", "tool_mention"]
    assert r.json()["pieces"][0]["id"] == REMOVE and all(v["warnings"] for v in r.json()["steps"])


def test_a_module_with_no_procedure_says_what_is_not_listed(manual):
    """A fault-isolation module has steps, on an edge no ruling covers. The answer must not hide that."""
    assert manual.store.to(ISOLATE, "hasIsolationStep")
    r = manual.ask("steps", ISOLATE)
    assert r.status_code == 200 and r.json()["steps"] == []
    assert "Fault-isolation steps are not listed." in r.json()["notes"]
    assert "isostep" not in manual.ask("contents", ISOLATE).text


def test_a_step_with_no_text_is_served_without_one(manual):
    del manual.store.nodes[step_of(REMOVE, 2)]["hasStepText"]
    r = manual.ask("steps", REMOVE).json()
    assert len(r["steps"]) == 4 and {p["id"]: p["text"] for p in r["pieces"]}[step_of(REMOVE, 2)] == ""


def test_two_procedures_in_one_module_keep_their_order(manual):
    """The second list's number is in its id; the store gives the lists in no order."""
    second = of(manual.store, REMOVE, "hasProcedureSteps")[:-3] + "10-1"
    step = second.replace("proclist-", "step-")
    manual.store.nodes[second] = {"uri": second, "labels": {"Resource"}}
    manual.store.nodes[step] = {"uri": step, "labels": {"ProceduralStep"}, "label": "step 10.1"}
    manual.store.edges[:0] = [(REMOVE, "hasProcedureSteps", second), (second, "first", step),
                              (second, "rest", mg.LIST_END)]
    assert [v["id"] for v in manual.ask("steps", REMOVE).json()["steps"]][-2:] == [step_of(REMOVE, 4), step]


# ── saf's rulings, 2026-12-28 ──────────────────────────────────────────────────────────────────

def test_every_piece_is_asked_about_as_its_module(manual):
    for aspect in ASPECTS:
        manual.topaz.asked.clear()
        r = manual.ask(aspect, REMOVE)
        assert {p["source"] for p in r.json()["pieces"]} == {REMOVE}
        assert [a["object_id"] for a in manual.topaz.asked] == [REMOVE]


def test_a_module_she_may_not_read_is_refused_like_one_that_is_not_there(manual):
    manual.topaz.may = {INSTALL}
    for aspect in ASPECTS:
        replies = []
        for module in (REMOVE, f"{MIL}dmc-NOWHERE"):
            manual.store.asked.clear()
            manual.topaz.asked.clear()
            r = manual.ask(aspect, module)
            replies.append((r.status_code, r.content, len(manual.store.asked), len(manual.topaz.asked)))
        assert replies[0] == replies[1] == (404, b'{"detail":"%s"}' % mw.REFUSED.encode(), 1, 1)


@pytest.mark.parametrize("aspect, modules", [("meaning", (REMOVE,)), ("difference", (REMOVE, INSTALL))])
def test_a_module_is_not_a_definition(manual, aspect, modules):
    r = manual.ask(aspect, *modules)
    assert (r.status_code, r.json()) == (404, {"detail": mw.REFUSED})


@pytest.mark.parametrize("entry", ["step", "warning", "tool", "list cell"])
def test_no_walk_starts_from_a_piece_of_a_module(manual, entry):
    """It would be reached without its module's id, so there would be nothing to ask about."""
    piece = {"step": step_of(REMOVE, 1), "warning": of(manual.store, REMOVE, "hasWarningNode"),
             "tool": of(manual.store, REMOVE, "requiresTool"),
             "list cell": of(manual.store, REMOVE, "hasProcedureSteps")}[entry]
    manual.topaz.may.add(piece)
    assert {manual.ask(aspect, piece).status_code for aspect in ASPECTS} == {404}


SIGNS = [{"found_by": "model"}, {"review_required": True}, {"review_status": "unreviewed"},
         {"review_status": "proposed"}, {"review_status": "approved"}, {"review_status": "rejected"},
         {"found_by": "model", "review_required": False}, {"found_by": "someone"}]


@pytest.mark.parametrize("sign", SIGNS, ids=str)
def test_a_stored_sign_wins_over_the_declaration(manual, sign):
    """`approved` too: the ledger may have rejected it since, and no ledger is read here yet."""
    warning, step = of(manual.store, REMOVE, "hasWarningNode"), step_of(REMOVE, 2)
    tool = of(manual.store, REMOVE, "requiresTool")
    for piece in (step, warning, tool):
        manual.store.nodes[piece].update(sign)
    for aspect in ASPECTS:
        r = manual.ask(aspect, REMOVE)
        assert r.status_code == 200 and not [p for p in (step, warning, tool) if p in r.text]
        assert r.json()["notice"]["warning_withheld"] is (sign != {"review_status": "rejected"})
    manual.store.nodes[REMOVE].update(sign)
    assert manual.ask("contents", REMOVE).status_code == 404


def test_the_declaration_is_the_list_saf_ruled():
    assert [(s.root_label, s.root_prefix, set(s.edges)) for s in ms.MARKUP_SOURCES] == [
        ("DataModule", f"{MIL}dmc-", {"hasProcedureSteps", "hasWarningNode", "requiresTool"})]
    assert ms.markup_source(REMOVE) and not ms.markup_source(f"{MIL}dmc-")


@pytest.mark.parametrize("edge, gone", [
    ("hasProcedureSteps", "step"), ("hasWarningNode", "warning"), ("requiresTool", "tool_mention")])
def test_an_edge_that_is_not_declared_gives_no_mark(manual, monkeypatch, edge, gone):
    source = ms.MARKUP_SOURCES[0]
    monkeypatch.setattr(ms, "MARKUP_SOURCES",
                        (dataclasses.replace(source, edges=source.edges - {edge}),))
    shown = kinds(manual.ask("contents", REMOVE))
    assert gone not in shown and "procedure" in shown


def test_a_module_that_is_not_declared_is_not_served(manual):
    """A MIL-STD-40051 work package has the same label and the same edges."""
    package = f"{MIL}wpn-m0004"
    manual.store.nodes[package] = {**manual.store.nodes[REMOVE], "uri": package}
    manual.store.edges += [(package, t, o) for s, t, o in manual.store.edges if s == REMOVE]
    manual.topaz.may.add(package)
    module = mg.DataModuleGraph(read=manual.store, initiator=_ANN)
    assert module.get(package) is None and module.out(package, "contains_step") == []


def test_the_answer_never_calls_a_piece_reviewed(manual):
    modules = [u for u, n in manual.store.nodes.items() if "DataModule" in n["labels"]]
    manual.topaz.may = set(modules)
    assert len(modules) >= 6
    for module in modules:
        for aspect in ASPECTS:
            r = manual.ask(aspect, module)
            assert r.status_code == 200 and r.json()["notes"][0] == mw._FROM_MARKUP
            assert not re.search(r"review|approv|check", r.text, re.I)


# ── the number of warnings ─────────────────────────────────────────────────────────────────────

def _warned(s, more=0, count=None):
    """REMOVE with `more` warnings beside its own, and the number it says it has."""
    own = of(s, REMOVE, "hasWarningNode")
    for n in range(2, 2 + more):
        s.nodes[own[:-1] + str(n)] = {**s.nodes[own], "uri": own[:-1] + str(n), "hasWarningText": f"Warning {n}."}
        s.edges.append((REMOVE, "hasWarningNode", own[:-1] + str(n)))
    if count is not None:
        s.nodes[REMOVE]["hasWarningCount"] = count


def _unwarned(s):
    s.edges.remove((REMOVE, "hasWarningNode", of(s, REMOVE, "hasWarningNode")))
    del s.nodes[REMOVE]["hasWarning"]


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("more", [0, 2])
def test_with_no_number_the_warnings_are_served_and_one_line_says_so(manual, aspect, more):
    _warned(manual.store, more)
    r = manual.ask(aspect, REMOVE)
    assert r.status_code == 200 and kinds(r).count("warning") == 1 + more
    assert r.json()["notes"] == [*mw.MODULE_NOTES[aspect], mw.WARNINGS_UNCHECKED]
    assert r.json()["answer"]["summary"].count(mw.WARNINGS_UNCHECKED) == 1


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("more", [0, 2])
def test_with_the_right_number_the_line_is_gone_and_nothing_is_claimed(manual, aspect, more):
    _warned(manual.store, more, count=1 + more)
    r = manual.ask(aspect, REMOVE)
    assert r.status_code == 200 and kinds(r).count("warning") == 1 + more
    assert r.json()["notes"] == mw.MODULE_NOTES[aspect]


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("count", [0, 2, 4, -3, True, "3", 3.0, [3]], ids=repr)
def test_another_number_refuses_the_module_whole(manual, aspect, count):
    _warned(manual.store, 2, count=count)
    r = manual.ask(aspect, REMOVE)
    assert (r.status_code, r.json()) == (503, {"detail": mw.STORE_OUT})


@pytest.mark.parametrize("aspect", ASPECTS)
def test_none_found_is_the_same_none_with_a_nought_and_unconfirmed_without(manual, aspect):
    _unwarned(manual.store)
    assert mw.WARNINGS_UNCHECKED in manual.ask(aspect, REMOVE).json()["notes"]
    manual.store.nodes[REMOVE]["hasWarningCount"] = 0
    r = manual.ask(aspect, REMOVE)
    assert r.status_code == 200 and mw.WARNINGS_UNCHECKED not in r.json()["notes"]
    manual.store.nodes[REMOVE]["hasWarningCount"] = 1
    assert manual.ask(aspect, REMOVE).status_code == 503


# ── a store that cannot be trusted ─────────────────────────────────────────────────────────────

def _cell(n):
    return of(ModuleStore(), REMOVE, "hasProcedureSteps")[:-1] + str(n)


def _cut(s):
    s.edges.remove((_cell(4), "rest", mg.LIST_END))


def _gap(s):
    s.edges.remove((_cell(2), "first", step_of(REMOVE, 2)))


def _fork(s):
    s.edges.append((_cell(2), "rest", mg.LIST_END))


def _loop(s):
    s.edges.remove((_cell(4), "rest", mg.LIST_END))
    s.edges.append((_cell(4), "rest", _cell(1)))


def _twice(s):
    s.edges.append((_cell(3), "first", step_of(REMOVE, 1)))


def _shared_list(s):
    s.edges.append((INSTALL, "hasProcedureSteps", _cell(1)))


def _shared_step(s):
    s.edges.append((of(s, INSTALL, "hasProcedureSteps"), "first", step_of(REMOVE, 1)))


def _other_kind(s):
    s.nodes[step_of(REMOVE, 1)]["labels"] = {"Resource", "IsolationStep"}


def _lost_warning(s):
    s.edges.remove((REMOVE, "hasWarningNode", of(s, REMOVE, "hasWarningNode")))


def _empty_warning(s):
    del s.nodes[of(s, REMOVE, "hasWarningNode")]["hasWarningText"]


def _shared_warning(s):
    s.edges.append((INSTALL, "hasWarningNode", of(s, REMOVE, "hasWarningNode")))


def _shared_tool(s):
    s.edges.append((INSTALL, "requiresTool", of(s, REMOVE, "requiresTool")))


def _unknown_status(s):
    s.nodes[step_of(REMOVE, 3)]["review_status"] = "fine"


@pytest.mark.parametrize("aspect, harm", [
    ("steps", _cut), ("steps", _gap), ("steps", _fork), ("steps", _loop), ("steps", _twice),
    ("steps", _shared_list), ("steps", _shared_step), ("steps", _other_kind), ("steps", _unknown_status),
    ("steps", _lost_warning), ("steps", _empty_warning), ("warnings", _lost_warning),
    ("warnings", _empty_warning), ("warnings", _shared_warning), ("tools", _shared_tool),
], ids=lambda v: getattr(v, "__name__", v))
def test_a_module_that_cannot_be_read_whole_is_not_shown_in_part(manual, capfd, aspect, harm):
    assert manual.ask(aspect, REMOVE).status_code == 200
    harm(manual.store)
    r = manual.ask(aspect, REMOVE)
    assert (r.status_code, r.json()) == (503, {"detail": mw.STORE_OUT})
    assert "ODMRAD" not in "".join(capfd.readouterr())


# ── what it costs ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("aspect, reads", [("steps", 3), ("warnings", 3), ("tools", 4), ("contents", 4)])
def test_one_walk_is_timed_and_reads_each_part_once(manual, capfd, aspect, reads):
    """The time is this process's over the stored fixture. The counts are what a real store is asked.

    A store adds its own time per read, so the counts are the part that holds there. The cap is loose:
    it catches a walk that has become slow in itself, not a slow machine.
    """
    manual.ask(aspect, INSTALL)
    capfd.readouterr()
    assert manual.ask(aspect, INSTALL).status_code == 200
    line = next(x for x in capfd.readouterr().out.splitlines() if x.startswith("[Engine E WALK] "))
    said = json.loads(line.split("] ", 1)[1])
    assert (said["outcome"], said["store_reads"], said["authorizer_questions"]) == ("served", reads, 1)
    assert 0 <= said["store_ms"] <= said["elapsed_ms"] < 1000


# ── who reads and who writes ───────────────────────────────────────────────────────────────────

_ANN = mw.Initiator(subject="user:ann", kind="person")


def test_the_statements_only_read_and_take_the_id_as_a_parameter():
    for text in (mg.MODULE, mg.STEPS, mg.WARNINGS, mg.TOOLS):
        assert "a.uri = $id" in text and "http" not in text
        assert not re.search(r"\b(CREATE|MERGE|SET|DELETE|REMOVE|CALL|LIMIT)\b", text)


def test_it_reads_for_a_person_only():
    with pytest.raises(Exception):  # noqa: B017 — the SDK's own refusal, whatever it is called
        mg.DataModuleGraph(read=ModuleStore(), initiator=mw.Initiator(subject="engine-e", kind="service"))


def test_only_engine_es_gated_walk_builds_it():
    users = {}
    for top in ("agent_fleet", "src"):
        for path in (ROOT / top).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "module_graph" in text or "DataModuleGraph" in text:
                users[path.relative_to(ROOT).as_posix()] = text
    assert set(users) == {"agent_fleet/neo4j_expert/manual_walks.py", "agent_fleet/utils/module_graph.py"}
    assert "Neo4jPieceGraph" not in users["agent_fleet/utils/module_graph.py"]


#: A statement that writes one of the nodes or edges the declaration covers, or loads triples whole.
_WRITES = re.compile(
    r"\b(?:MERGE|CREATE)\b(?!\s+(?:CONSTRAINT|INDEX))[^;]{0,300}?:(?:DataModule|ProceduralStep|Warning|hasProcedureSteps"
    r"|hasWarningNode|requiresTool)\b"
    r"|\bSET\s+\w+:(?:DataModule|ProceduralStep|Warning)\b"
    r"|n10s\.(?:rdf|onto)\.(?:import|stream)|semantics\.importRDF", re.S)


def _writers(files):
    return [name for name, text in files if _WRITES.search(text)]


def test_nothing_in_this_repo_writes_what_the_declaration_covers():
    """The declaration rests on one writer, which is in doc-tools. A second one here would break it.

    This repo only. Nothing here can see a writer in another one.
    """
    files = []
    for top in ("agent_fleet", "src", "setup", "scripts", "sql", "helm"):
        for path in (ROOT / top).rglob("*"):
            if path.suffix in {".py", ".cypher", ".cql", ".sh", ".sql", ".yaml", ".yml", ".tpl"} \
                    and not {".venv", "__pycache__", "node_modules"} & set(path.parts):
                text = path.read_text(encoding="utf-8", errors="replace")
                files.append((path.relative_to(ROOT).as_posix(), _code(path, text)))
    assert len(files) > 200
    assert _writers(files) == []


def _code(path, text):
    """A Python file's strings, without its comments, so a remark about the import is not one."""
    if path.suffix != ".py":
        return text
    return "\n;\n".join(n.value for n in ast.walk(ast.parse(text))
                        if isinstance(n, ast.Constant) and isinstance(n.value, str))


@pytest.mark.parametrize("text", [
    "MERGE (s:ProceduralStep {uri: $u})", "CREATE (m:Resource:DataModule {uri: $u})",
    "MATCH (m), (w)\nMERGE (m)-[:hasWarningNode]->(w)", "MATCH (n) SET n:Warning",
    "CALL n10s.rdf.import.inline($ttl, 'Turtle')",
])
def test_the_writer_seal_sees_a_writer(text):
    assert _writers([("x", text)]) == ["x"]
