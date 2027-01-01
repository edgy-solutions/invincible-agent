"""Engine E sends its model the part of the graph a question needs, under a stated ceiling.

Architect, 2026-11-29: "It sends the whole graph schema on every step. Send only what the question's
subject and domain need, with a stated ceiling on prompt size. A prompt over the ceiling is refused
with a named cause, never sent." perf measured about 110,600 tokens a step.

The agent loop is the real smolagents one and the model is a double. The graph is read through the
fleet's own `Neo4jGraph`, over a double that answers only the reads it can parse, so a read that names
no domain returns the other domain's part. The texts expected here are the ones engine E's own
statements gave before it read through the SDK.
What the bound saves on the live graph is not measured here.

Run: uv run pytest tests/test_engine_e_sends_a_bounded_prompt.py -q
"""
from __future__ import annotations

import ast
import asyncio
import re
import threading
import types
from pathlib import Path

import pytest
import restate
from iagent_mesh.interfaces import Initiator

from tests.conftest import stub_modules

try:
    from agent_fleet.neo4j_expert import graph_schema as gs
    from agent_fleet.utils import prompt_ceiling as pc
    from agent_fleet.utils.mesh_graph import Neo4jGraph
except ImportError:                 # the unfixed tree: every seal below fails rather than collecting
    gs = pc = None

_REPO = Path(__file__).resolve().parents[1]
_SERVICE = "agent_fleet/neo4j_expert/service.py"


# a graph ---------------------------------------------------------------------------------------------

#: uri -> labels. M is the question's domain; COST is another one.
NODES = {
    "proc-1": ["Resource", "M", "Procedure"], "part-1": ["Resource", "M", "Part"],
    "tool-1": ["Resource", "M", "Tool"], "far-1": ["Resource", "M", "Vendor"],
    "site-1": ["Resource", "M", "Site"],
    "bad-1": ["Resource", "M", "Bad`Label"], "bad-2": ["Resource", "M", "Two Words"],
    "cost-1": ["Resource", "COST", "Ledger"], "cost-2": ["Resource", "COST", "Procedure"],
}
EDGES = [
    ("proc-1", "REQUIRES", "part-1"), ("proc-1", "REQUIRES", "tool-1"), ("proc-1", "NEXT", "proc-1"),
    ("tool-1", "FITS", "part-1"), ("part-1", "SOLD_BY", "far-1"), ("far-1", "BASED_AT", "site-1"),
    ("proc-1", "BAD REL", "part-1"), ("bad-1", "REQUIRES", "part-1"),
    ("proc-1", "COSTS", "cost-1"), ("cost-2", "POSTED_TO", "cost-1"),
    ("cost-1", "CHARGED_TO", "part-1"),
]
_NODE = r"\((\w):((?:`\w+`:?)+)\)"
_COLUMNS = r" RETURN DISTINCT labels\(a\) AS source, type\(r\) AS verb, labels\(b\) AS target"


class Graph:
    def __init__(self, nodes=NODES, edges=EDGES):
        self.nodes, self.edges, self.asked = nodes, edges, []

    def __call__(self, cypher, params):
        self.asked.append((cypher, params))
        assert not any(u in cypher for u in self.nodes), f"a value is in the query text: {cypher}"
        m = re.fullmatch(r"MATCH \(n:((?:`\w+`:?)+)( \{uri: \$uri\})?\) RETURN (?:DISTINCT )?labels\(n\) AS labels",
                         cypher)
        if m:
            return [{"labels": ls} for u, ls in self.nodes.items()
                    if set(m[1].strip("`").split("`:`")) <= set(ls) and (not m[2] or u == params["uri"])]
        m = re.fullmatch(rf"MATCH {_NODE}-\[r\]->{_NODE}{_COLUMNS}", cypher)
        assert m, f"a read the graph does not know: {cypher}"
        a, b = (set(g.strip("`").split("`:`")) for g in (m[2], m[4]))
        return [{"source": self.nodes[x], "verb": r, "target": self.nodes[y]}
                for x, r, y in self.edges if a <= set(self.nodes[x]) and b <= set(self.nodes[y])]


class _Driver:
    """The graph behind the engine's own driver: each session runs the engine's transaction."""

    def __init__(self, answer):
        self.answer, self.timeouts, self.reads = answer, [], []

    def session(self, **_k):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def begin_transaction(self, timeout=None):
        self.timeouts.append(timeout)
        return self

    def execute_read(self, fn):
        self.timeouts.append(getattr(fn, "timeout", None))
        return fn(self)

    def run(self, cypher, parameters=None, **params):
        self.reads.append(cypher)
        return self.answer(cypher, {**(parameters or {}), **params})


WHO = Initiator(subject="a@x", kind="person")


def _ask(graph):
    """What a schema read takes first: the fleet's reader over this graph, and the person."""
    return Neo4jGraph(driver=_Driver(graph)), WHO


AROUND_PROCEDURE = """\
The part of the graph around Procedure. For any other label, call get_graph_schema(label).
Labels: Part, Procedure, Tool
Procedure -[NEXT]-> Procedure
Procedure -[REQUIRES]-> Part, Tool
Tool -[FITS]-> Part"""

THE_DOMAIN = """\
Labels: Part, Procedure, Site, Tool, Vendor
Part -[SOLD_BY]-> Vendor
Procedure -[NEXT]-> Procedure
Procedure -[REQUIRES]-> Part, Tool
Tool -[FITS]-> Part
Vendor -[BASED_AT]-> Site"""


@pytest.mark.parametrize("subject", [
    {"instance_id": "proc-1"},
    {"class_uri": "http://x/ontology#Procedure"},
    {"class_uri": "http://x/ontology/procedure"},
    {"class_uri": "mil:PROCEDURE"},
    {"instance_id": "proc-1", "class_uri": "http://x#Vendor"},       # the instance is the nearer one
    {"instance_id": "gone", "class_uri": "http://x#Procedure"},
    {"instance_id": " ", "class_uri": "http://x#Procedure"},
    {"instance_id": 7, "class_uri": "http://x#Procedure"},
    {"instance_id": "cost-2", "class_uri": "http://x#Procedure"},    # an instance of another domain
], ids=repr)
def test_a_question_with_a_subject_gets_the_part_around_it(subject):
    assert gs.for_question(*_ask(Graph()), "M", **subject) == AROUND_PROCEDURE


def test_what_points_at_the_subject_is_around_it_too():
    assert gs.for_question(*_ask(Graph()), "M", "part-1").split("\n")[1:] == [
        "Labels: Part, Procedure, Tool, Vendor", "Part -[SOLD_BY]-> Vendor", "Procedure -[NEXT]-> Procedure",
        "Procedure -[REQUIRES]-> Part, Tool", "Tool -[FITS]-> Part"]


@pytest.mark.parametrize("subject", [
    {}, {"instance_id": ""}, {"instance_id": "gone"}, {"class_uri": "http://x#Ledger"},
    {"instance_id": "cost-2"},                               # its label is the domain's, the node is not
    {"instance_id": "bad-1"}, {"class_uri": ""}, {"class_uri": "http://x#Nothing"}], ids=repr)
def test_a_question_with_none_gets_its_domain(subject):
    assert gs.for_question(*_ask(Graph()), "M", **subject) == THE_DOMAIN


def test_the_rest_of_the_graph_does_not_grow_the_text():
    more = {f"n{i}": ["Resource", "OTHER", f"Type{i}"] for i in range(500)}
    edges = [(f"n{i}", f"REL{i}", f"n{i + 1}") for i in range(499)] + [("proc-1", "LEAVES", "n1")]
    big = Graph({**NODES, **more}, EDGES + edges)
    assert gs.for_question(*_ask(big), "M") == THE_DOMAIN
    assert gs.for_question(*_ask(big), "M", "proc-1") == AROUND_PROCEDURE


def test_a_node_that_has_only_the_domain_adds_nothing():
    assert gs.for_question(
        *_ask(Graph({"node-a": ["Resource", "M"]}, [("node-a", "R", "node-a")])), "M", "node-a") == "Labels: "


@pytest.mark.parametrize("domain", ["", "M`) DETACH DELETE (n", "a b", "M:X", None, "1M"])
def test_a_domain_that_is_no_label_is_not_read(domain):
    graph = Graph()
    with pytest.raises(ValueError):
        gs.for_question(*_ask(graph), domain, "proc-1", "http://x#Procedure")
    assert graph.asked == []


@pytest.mark.parametrize("label", ["", "X`) DETACH DELETE (n", "a b", None])
def test_a_label_that_is_no_label_is_not_read(label):
    graph = Graph()
    with pytest.raises(ValueError):
        gs.read_one_hop(*_ask(graph), "M", label)
    with pytest.raises(ValueError):
        gs.read_one_hop(*_ask(graph), label, "Procedure")
    assert graph.asked == []


@pytest.mark.parametrize("label,text", [
    ("Vendor", "Labels: Part, Site, Vendor\nPart -[SOLD_BY]-> Vendor\nVendor -[BASED_AT]-> Site"),
    ("Procedure", "Labels: Part, Procedure, Tool\nProcedure -[NEXT]-> Procedure\n"
                  "Procedure -[REQUIRES]-> Part, Tool"),
    ("Ledger", "Labels: Ledger"),                       # another domain's label: nothing is read of it
])
def test_one_label_is_answered_with_one_hop_of_it(label, text):
    assert gs.compact(gs.read_one_hop(*_ask(Graph()), "M", label)) == text


def test_a_hop_of_one_label_is_not_one_of_its_nodes_other_labels():
    graph = Graph({"two-1": ["Resource", "M", "A", "B"], "one-1": ["Resource", "M", "C"]},
                  [("two-1", "R", "one-1"), ("one-1", "S", "two-1")])
    assert gs.compact(gs.read_one_hop(*_ask(graph), "M", "A")) == "Labels: A, C\nA -[R]-> C\nC -[S]-> A"


# the ceiling -------------------------------------------------------------------------------------------


def test_the_ceiling_is_stated():
    assert pc.ceiling_from_env("E", {}) == pc.DEFAULT_CEILING_CHARS == 120_000
    assert pc.ceiling_from_env("E", {pc.ceiling_setting("E"): ""}) == 120_000
    assert pc.ceiling_from_env("E", {"ENGINE_E_PROMPT_CEILING_CHARS": "80000"}) == 80_000


@pytest.mark.parametrize("bad", ["0", "-1", "1.5", "12k", "none", " 5", "١٢", "²"])
def test_a_ceiling_that_is_no_size_is_refused(bad):
    with pytest.raises(ValueError, match="ENGINE_E_PROMPT_CEILING_CHARS"):
        pc.ceiling_from_env("E", {pc.ceiling_setting("E"): bad})


def test_the_engine_reads_it_at_start_up():
    top = [ast.unparse(n) for n in ast.parse((_REPO / _SERVICE).read_text(encoding="utf-8")).body]
    assert "PROMPT_CEILING_CHARS = ceiling_from_env('E')" in top


def test_past_answers_take_a_tenth_of_it_and_are_never_cut():
    a, b, c = "a" * 60, "b" * 60, "c" * 10
    assert pc.past_answers_within([a, b, c], 1000) == [a]       # rank order: c is not moved up
    assert pc.past_answers_within([a, c], 700) == [a, c]
    assert pc.past_answers_within([a, c], 699) == [a]
    assert pc.past_answers_within([b, c], 599) == []
    assert pc.past_answers_within([], 1000) == []


def _msg(role, content, calls=None):
    return types.SimpleNamespace(role=types.SimpleNamespace(value=role), content=content, tool_calls=calls)


def _text(role, text, **k):
    return _msg(role, [{"type": "text", "text": text}], **k)


@pytest.mark.parametrize("over", [False, True])
@pytest.mark.parametrize("messages", [
    [_text("system", "x" * 100)],
    [_text("system", "x" * 40), _text("user", "y" * 60)],
    [_msg("user", "x" * 100)],
    [{"role": "user", "content": "x" * 100}],
    [_text("system", "x" * 90), _text("assistant", "", calls=["y" * 6])],      # str(list) adds 4
    [_msg("user", [{"type": "text", "text": "x" * 60}, {"type": "text", "text": "x" * 40}]), _msg("user", None)],
], ids=["system", "two", "str", "dict", "calls", "parts"])
def test_a_prompt_at_the_ceiling_is_sent_and_one_over_is_not(messages, over):
    ceiling = pc.PromptCeiling(99 if over else 100, "E")
    if not over:
        ceiling.check(messages, None)
        assert ceiling.refusal is None
        return
    with pytest.raises(pc.PromptOverCeiling) as caught:
        ceiling.check(messages, [])
    assert str(caught.value) == ceiling.refusal
    assert "step 1 is 100 characters, over the ceiling of 99 (ENGINE_E_PROMPT_CEILING_CHARS)" in ceiling.refusal
    assert "so it was not sent" in ceiling.refusal


def test_the_descriptions_of_the_tools_count():
    from smolagents import tool

    @tool
    def look(q: str) -> str:
        """Looks.

        Args:
            q: what to look for
        """
        return q

    pc.PromptCeiling(60, "E").check([_text("user", "x" * 50)], None)
    ceiling = pc.PromptCeiling(60, "E")
    with pytest.raises(pc.PromptOverCeiling, match="the descriptions of the tools"):
        ceiling.check([_text("user", "x" * 50)], [look])


@pytest.mark.parametrize("sizes,part", [
    ({"schema": 900}, "the graph schema: 900"), ({"past": 900}, "past answers: 900"),
    ({"result": 900}, "tool results: 900"), ({"rest": 900}, "the rest"),
], ids=lambda x: str(x))
def test_the_refusal_names_its_largest_part(sizes, part):
    schema, past = "s" * sizes.get("schema", 10), "p" * sizes.get("past", 10)
    ceiling = pc.PromptCeiling(500, "E", schema=schema, past=past)
    with pytest.raises(pc.PromptOverCeiling, match=re.escape(f"Its largest part is {part}")):
        ceiling.check([_text("system", schema + past + "r" * sizes.get("rest", 10)),
                       _text("tool-response", "t" * sizes.get("result", 10))], None)


def test_a_run_refused_once_makes_no_later_call_and_keeps_its_cause():
    ceiling = pc.PromptCeiling(50, "E")
    ceiling.check([_text("user", "x")], None)
    with pytest.raises(pc.PromptOverCeiling):
        ceiling.check([_text("user", "x" * 51)], None)
    first = ceiling.refusal
    with pytest.raises(pc.PromptOverCeiling):
        ceiling.check([_text("user", "x")], None)
    assert ceiling.refusal == first and "step 2" in first


def test_each_call_records_its_size_and_nothing_else(capsys):
    ceiling = pc.PromptCeiling(1000, "E", schema="SECRET-schema", past="SECRET")
    ceiling.check([_text("system", "SECRET-schema SECRET"), _text("tool-response", "SECRET!")], None)
    assert capsys.readouterr().out.strip() == (
        "[Engine E PROMPT] step=1 chars=27 ceiling=1000 schema=13 past=6 results=7 tools=0")


# the run ---------------------------------------------------------------------------------------------


class _Past(BaseException):
    """The run reached the step after the model loop."""


class _Ctx:
    def __init__(self, stop_at="format-baml"):
        self.stop_at, self.ran, self.values = stop_at, [], {}

    async def run(self, name, fn, **_k):
        if name == self.stop_at:
            raise _Past
        self.ran.append(name)
        out = fn()
        if asyncio.iscoroutine(out):
            out = await out
        self.values[name] = out
        return out

    def key(self):
        return "k"


def _model(turns):
    """A model double: one tool call a turn, recording every prompt it was sent."""
    from smolagents.models import ChatMessage, ChatMessageToolCall, ChatMessageToolCallFunction, Model

    class _M(Model):
        def __init__(self):
            super().__init__(model_id="double")
            self.sent = []

        def generate(self, messages, tools_to_call_from=None, **_k):
            self.sent.append("\n".join(str(m.content) for m in messages))
            name, args = turns[min(len(self.sent), len(turns)) - 1]
            return ChatMessage(role="assistant", content="", tool_calls=[ChatMessageToolCall(
                function=ChatMessageToolCallFunction(name=name, arguments=args),
                id=f"c{len(self.sent)}", type="function")])

    return _M()


ANSWER = ("final_answer", {"answer": "THE ANSWER"})
FETCH = ("fetch_content", {"uris": ["u-1"]})


def _engine():
    pytest.importorskip("baml_py")
    stub = types.ModuleType("baml_client")
    stub.b = types.SimpleNamespace(with_options=lambda **_k: None)
    with stub_modules({"baml_client": stub}):
        import agent_fleet.neo4j_expert.service as e
    return e


@pytest.fixture
def engine(monkeypatch):
    """`run(model, ...)` drives engine E's own handler with the real smolagents loop."""
    e, graph = _engine(), Graph()
    content = {"text": "CONTENT"}

    def answer(cypher, params):
        if "properties(n)" in cypher:
            return [{"props": content}]
        return graph(cypher, params)

    async def _mem0():
        return types.SimpleNamespace(search=lambda **_k: {"results": state.memories})

    state = types.SimpleNamespace(e=e, graph=graph, content=content, driver=_Driver(answer), memories=[],
                                  calib=[], ctx=None)
    for name, value in {
        "ENABLE_AGENTIC_AUTH": False, "get_weaviate_client": lambda: object(), "get_mem0_memory": _mem0,
        "fetch_weaviate_schema": lambda *a: "", "get_neo4j_driver": lambda: state.driver,
        "emit_boundary": lambda *a, **k: None,
    }.items():
        monkeypatch.setattr(e, name, value)

    def run(model, ceiling=1_000_000, stop_at="format-baml", **request):
        monkeypatch.setattr(e, "PROMPT_CEILING_CHARS", ceiling, raising=False)
        monkeypatch.setattr(e, "get_smolagent_model", lambda *a, **k: model)
        state.ctx = _Ctx(stop_at)
        return asyncio.run(e.query_graph(state.ctx, {
            "user_query": "q", "domain": "M", "user_email": "a@x", "run_deadline_epoch_s": 9e12, **request}))

    state.run = run
    return state


def test_the_prompt_carries_the_part_around_the_subject_and_no_more(engine):
    model = _model([ANSWER])
    with pytest.raises(_Past):
        engine.run(model, resolved_instance_id="proc-1", resolved_subject_uri="http://x#Vendor")
    assert engine.ctx.values["fetch-schema"] == AROUND_PROCEDURE
    assert AROUND_PROCEDURE.replace("\n", "\\n") in model.sent[0] or AROUND_PROCEDURE in model.sent[0]
    assert "Ledger" not in model.sent[0] and "BASED_AT" not in model.sent[0]


def test_the_subjects_class_is_used_when_there_is_no_instance(engine):
    with pytest.raises(_Past):
        engine.run(_model([ANSWER]), resolved_subject_uri="http://x#Procedure")
    assert engine.ctx.values["fetch-schema"] == AROUND_PROCEDURE


def test_a_question_without_a_subject_gets_the_domain_it_was_asked_in(engine):
    with pytest.raises(_Past):
        engine.run(_model([ANSWER]), domain="m")
    assert engine.ctx.values["fetch-schema"] == THE_DOMAIN


def test_the_schema_read_is_bounded_and_keeps_the_event_loop_free(engine, monkeypatch):
    with pytest.raises(_Past):
        engine.run(_model([ANSWER]))
    assert engine.driver.timeouts and set(engine.driver.timeouts) == {30.0}

    e, free = engine.e, []

    def slow(*_a):
        free.append(threading.current_thread() is not threading.main_thread())
        return ""

    monkeypatch.setattr(e, "fetch_dynamic_schema_from_neo4j", slow)
    with pytest.raises(_Past):
        engine.run(_model([ANSWER]))
    assert free == [True]


def test_a_schema_that_could_not_be_read_is_not_sent_as_one(engine, capsys):
    def down(*_a):
        raise RuntimeError("SECRET-HOST refused the connection")

    engine.driver.answer = down
    model = _model([ANSWER])
    with pytest.raises(_Past):
        engine.run(model)
    assert engine.ctx.values["fetch-schema"] == ""
    assert "SECRET-HOST" not in model.sent[0]
    assert "Call get_graph_schema(label) for the labels you need." in model.sent[0]


def test_the_recorded_sizes_are_those_of_the_parts_that_were_sent(engine, capsys):
    engine.memories = [{"memory": "AN OLD ANSWER"}]
    with pytest.raises(_Past):
        engine.run(_model([ANSWER]), resolved_instance_id="proc-1", user_id="u")
    line = capsys.readouterr().out
    assert f" schema={len(AROUND_PROCEDURE)} " in line
    assert f" past={len('- AN OLD ANSWER')} " in line


def test_the_agent_can_ask_for_one_other_label(engine):
    model = _model([("get_graph_schema", {"label": "Vendor"}), ANSWER])
    with pytest.raises(_Past):
        engine.run(model, resolved_instance_id="proc-1")
    assert "Vendor -[BASED_AT]-> Site" in model.sent[1] and "Vendor -[BASED_AT]-> Site" not in model.sent[0]


def test_the_agent_cannot_put_text_into_that_read(engine):
    model = _model([("get_graph_schema", {"label": "X`) DETACH DELETE (n"}), ANSWER])
    with pytest.raises(_Past):
        engine.run(model, resolved_instance_id="proc-1")
    assert "Invalid label" in model.sent[1]
    assert not any("DELETE" in c for c in engine.driver.reads)


NO_PERSON = ["", "  ", None, 7, "svc:engine-a", "SVC:engine-a", " pipeline:nightly"]
LOOK = ("get_graph_schema", {"label": "Vendor"})


@pytest.mark.parametrize("named", NO_PERSON, ids=repr)
def test_a_request_that_names_no_person_reads_no_schema(named):
    with pytest.raises(gs.CallerRequired):
        gs.person(named)


def test_what_is_no_person_is_what_engine_o_says_it_is():
    from agent_fleet.ontology_service.caller_binding import NON_PERSON_PREFIXES
    assert gs._NOT_A_PERSON == NON_PERSON_PREFIXES


@pytest.mark.parametrize("named", ["", "  ", "svc:engine-a"])
def test_a_run_for_no_person_keeps_the_line_for_a_schema_that_was_not_read(engine, caplog, named):
    model = _model([LOOK, ANSWER])
    with pytest.raises(_Past):
        engine.run(model, resolved_instance_id="proc-1", user_email=named)
    assert engine.ctx.values["fetch-schema"] == "" and engine.driver.reads == []
    assert ("It could not be read for this question. Call get_graph_schema(label) for the labels you need."
            in model.sent[0])
    assert "get_graph_schema error: CallerRequired" in model.sent[1]
    assert [r.getMessage() for r in caplog.records if "schema" in r.getMessage()] == [
        "the graph schema was not read: the request names no person"]


def test_every_schema_read_is_made_as_the_person_the_request_names(engine, monkeypatch):
    asked = []

    class _Seen(Neo4jGraph):
        def shape(self, initiator, **k):
            asked.append(("shape", initiator, k))
            return super().shape(initiator, **k)

        def labels_of(self, initiator, **k):
            asked.append(("labels_of", initiator, k))
            return super().labels_of(initiator, **k)

    monkeypatch.setattr(engine.e, "Neo4jGraph", _Seen)
    with pytest.raises(_Past):
        engine.run(_model([LOOK, ANSWER]), resolved_instance_id="proc-1", user_email="ana@x")
    ana = Initiator(subject="ana@x", kind="person")
    assert asked == [("shape", ana, {"within": "M"}), ("labels_of", ana, {"within": "M", "uri": "proc-1"}),
                     ("shape", ana, {"within": "M", "touching": "Vendor"})]


def test_a_look_at_one_label_that_fails_gives_the_kind_only(engine):
    model = _model([LOOK, ANSWER])
    known = engine.driver.answer

    def answer(cypher, params):
        if "Vendor" in cypher:
            raise RuntimeError("SECRET-HOST refused the connection")
        return known(cypher, params)

    engine.driver.answer = answer
    with pytest.raises(_Past):
        engine.run(model, resolved_instance_id="proc-1")
    assert "get_graph_schema error: SchemaNotRead" in model.sent[1] and "SECRET" not in model.sent[1]


def test_a_stopped_run_looks_at_no_label(engine, monkeypatch):
    from agent_fleet.utils import restate_run_limit as rl

    def stopped(self):
        raise RuntimeError("the run was stopped")

    monkeypatch.setattr(rl.LimitedContext, "check", stopped)
    with pytest.raises(BaseException):
        engine.run(_model([LOOK, ANSWER]), resolved_instance_id="proc-1")
    assert not any("Vendor" in c for c in engine.driver.reads)


def test_engine_e_writes_no_schema_statement_of_its_own():
    text = (_REPO / "agent_fleet/neo4j_expert/graph_schema.py").read_text(encoding="utf-8")
    assert "MATCH" not in text and "RETURN" not in text


def test_no_tool_returns_the_whole_graph(engine):
    from agent_fleet.neo4j_expert import tools
    assert not hasattr(tools, "get_graph_schema")
    text = (_REPO / _SERVICE).read_text(encoding="utf-8")
    assert "apoc.meta" not in text and "db.schema" not in text


def _refusal(out):
    assert set(out) == {"refused", "outcome", "reason"}
    assert out["refused"] is True and out["outcome"] == "prompt_over_ceiling"
    return out["reason"]


def test_a_first_prompt_over_the_ceiling_never_reaches_the_model(engine):
    model = _model([ANSWER])
    reason = _refusal(engine.run(model, ceiling=200))
    assert model.sent == [] and "step 1 is" in reason
    assert "format-baml" not in engine.ctx.ran and "save-memory" not in engine.ctx.ran


def test_a_prompt_that_grows_over_it_is_refused_at_that_step(engine):
    model = _model([FETCH, ANSWER])
    engine.content["text"] = "C" * 400_000
    reason = _refusal(engine.run(model, ceiling=300_000))
    assert len(model.sent) == 1
    assert "step 2 is" in reason and "Its largest part is tool results" in reason


def test_control_the_same_run_under_the_ceiling_answers(engine):
    model = _model([FETCH, ANSWER])
    engine.content["text"] = "C" * 400_000
    with pytest.raises(_Past):
        engine.run(model, ceiling=600_000)
    assert len(model.sent) == 2
    assert engine.ctx.values["run-smolagent"][0] == "THE ANSWER"


def test_a_refusal_at_the_loops_own_last_answer_is_one_too(engine, capsys):
    """At its step limit smolagents asks the model once more, and turns that call's failure into an
    answer. The refusal must not come back as one."""
    steps = 20
    model = _model([FETCH])
    with pytest.raises(_Past):
        engine.run(model)
    sizes = [int(x) for x in re.findall(r"chars=(\d+)", capsys.readouterr().out)]
    assert len(sizes) == len(model.sent) == steps + 1
    # A result at the last step that only the extra call carries.
    last = _model([FETCH])
    grow = last.generate

    def generate(*a, **k):
        if len(last.sent) == steps - 1:
            engine.content["text"] = "C" * 200_000
        return grow(*a, **k)

    last.generate = generate
    reason = _refusal(engine.run(last, ceiling=max(sizes) + 100_000))
    assert len(last.sent) == steps and f"step {steps + 1} is" in reason


def test_a_refused_run_still_records_its_boundary_and_its_calibration(engine, capsys):
    engine.run(_model([ANSWER]), ceiling=200)
    assert "emit-engine-e-boundary" in engine.ctx.ran
    assert "[Engine E CALIB] {" in capsys.readouterr().out


def test_a_refused_run_is_terminal_in_its_step_and_an_answer_outside_it(engine):
    """The step ends with a TerminalError, so Restate journals it and retries nothing; a replay gets
    the same error from the journal and the handler gives the same answer."""
    class _Replay(_Ctx):
        async def run(self, name, fn, **k):
            if name == "run-smolagent":
                with pytest.raises(restate.TerminalError) as caught:
                    await fn()
                assert caught.value.status_code == 413
                raise restate.TerminalError(caught.value.message, status_code=caught.value.status_code)
            return await super().run(name, fn, **k)

    e = engine.e
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(e, "PROMPT_CEILING_CHARS", 200, raising=False)
        mp.setattr(e, "get_smolagent_model", lambda *a, **k: _model([ANSWER]))
        out = asyncio.run(e.query_graph(_Replay(), {
            "user_query": "q", "domain": "M", "user_email": "a@x", "run_deadline_epoch_s": 9e12}))
    assert "step 1 is" in _refusal(out)


@pytest.mark.parametrize("status", [500, 504, 409])
def test_another_terminal_error_is_not_read_as_a_refusal(engine, status):
    class _Fails(_Ctx):
        async def run(self, name, fn, **k):
            if name == "run-smolagent":
                raise restate.TerminalError("not this", status_code=status)
            return await super().run(name, fn, **k)

    with pytest.raises(restate.TerminalError, match="not this"):
        asyncio.run(engine.e.query_graph(_Fails(), {
            "user_query": "q", "domain": "M", "user_email": "a@x", "run_deadline_epoch_s": 9e12}))


def test_a_model_failure_that_is_no_refusal_is_still_a_failure(engine):
    model = _model([ANSWER])

    def broken(*_a, **_k):
        raise RuntimeError("the model host is down")

    model.generate = broken
    with pytest.raises(Exception, match="the model host is down"):
        engine.run(model)


def test_the_refusal_is_the_form_the_card_draws():
    tree = ast.parse((_REPO / "agent_fleet/presentation_agent/main.py").read_text(encoding="utf-8"))
    required = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.AnnAssign)
                    and ast.unparse(n.target) == "REFUSAL_ENVELOPE_REQUIRED")
    assert set(required) == {"refused", "outcome", "reason"}


def test_past_answers_are_within_their_share_of_the_prompt(engine):
    engine.memories = [{"memory": "FIRST " + "x" * 5_000}, {"memory": "SECOND " + "x" * 9_000}]
    model = _model([ANSWER])
    with pytest.raises(_Past):
        engine.run(model, ceiling=100_000, user_id="u")
    assert "### Relevant Past Experience" in model.sent[0]
    assert "FIRST" in model.sent[0] and "SECOND" not in model.sent[0]


def test_past_answers_that_do_not_fit_leave_no_heading(engine):
    engine.memories = [{"memory": "FIRST " + "x" * 15_000}]
    model = _model([ANSWER])
    with pytest.raises(_Past):
        engine.run(model, ceiling=100_000, user_id="u")
    assert "FIRST" not in model.sent[0] and "### Relevant Past Experience" not in model.sent[0]


# the work inside a tool --------------------------------------------------------------------------------


def test_a_stopped_run_reads_no_grant_and_no_content(engine, monkeypatch):
    """One tool call can ask for 500 grants. A run stopped meanwhile asks for none of the rest."""
    from agent_fleet.utils import restate_run_limit as rl
    e, asked = engine.e, []
    monkeypatch.setattr(e, "ENABLE_AGENTIC_AUTH", True)

    def can_read(_caller, uri):
        asked.append(uri)
        if len(asked) == 2:
            stop()
        return True

    monkeypatch.setattr(e, "_can_read_document", can_read)
    held = []
    original = rl.LimitedContext.agent_run
    stop = lambda: held[0]._abort_models()                                   # noqa: E731

    async def agent_run(self, *a, **k):
        held.append(self)
        return await original(self, *a, **k)

    monkeypatch.setattr(rl.LimitedContext, "agent_run", agent_run)
    model = _model([("fetch_content", {"uris": [f"u-{i}" for i in range(9)]}), ANSWER])
    with pytest.raises(BaseException):
        engine.run(model)
    assert asked == ["u-0", "u-1"]
    assert sum("properties(n)" in c for c in engine.driver.reads) == 1


def test_control_a_running_one_reads_them_all(engine, monkeypatch):
    asked = []
    monkeypatch.setattr(engine.e, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(engine.e, "_can_read_document", lambda _c, uri: not asked.append(uri))
    with pytest.raises(_Past):
        engine.run(_model([("fetch_content", {"uris": [f"u-{i}" for i in range(9)]}), ANSWER]))
    assert len(asked) == 9 and sum("properties(n)" in c for c in engine.driver.reads) == 9
