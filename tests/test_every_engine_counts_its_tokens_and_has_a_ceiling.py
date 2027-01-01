"""Every engine records its model calls with token counts, and refuses a prompt over its ceiling.

Architect, 2026-11-30: "Every engine records its model calls in Langfuse with token counts, as engine
O and A do. Perf found F, W, DA and C aren't measured. The prompt ceiling then covers every engine, F
first."

The census reads the source of every engine, so a new one that calls a model unmeasured is a red here.
Then each engine's own handler runs with its model doubled: a prompt over the ceiling reaches no model
and the answer names its cause, and the same run under the ceiling does reach it. One real BAML call
goes to a stub server on the loopback interface; no model runs anywhere in this file. Engine E's own
model loop is sealed by tests/test_engine_e_sends_a_bounded_prompt.py.

Run: uv run pytest tests/test_every_engine_counts_its_tokens_and_has_a_ceiling.py -q
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import json
import logging
import os
import re
import sys
import threading
import types
import warnings
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import restate
from fastapi import Response

from tests.conftest import stub_modules

_REPO = Path(__file__).resolve().parents[1]
_FLEET = _REPO / "agent_fleet"


# the census ------------------------------------------------------------------------------------------

#: engine module -> the letter its setting carries.
ENGINES = {
    "data_analyst/main.py": "DA", "neo4j_expert/service.py": "E", "ontology_service/main.py": "O",
    "presentation_agent/main.py": "F", "restate_analyst/main.py": "A", "swarms_scraper/main.py": "C",
    "weaviate_expert/service.py": "W",
}


def _tree(path):
    return ast.parse((_FLEET / path).read_text(encoding="utf-8"))


def _called(node):
    return ast.unparse(node.func) if isinstance(node, ast.Call) else ""


def _uses_baml(tree):
    return any(isinstance(n, ast.ImportFrom) and n.module == "baml_client"
               and any(a.name == "b" for a in n.names) for n in ast.walk(tree))


def _agent_models(tree):
    return [n for n in ast.walk(tree) if _called(n) == "get_smolagent_model"]


def _top_assigns(tree, name):
    return [ast.unparse(n.value) for n in tree.body if isinstance(n, ast.Assign)
            and [ast.unparse(t) for t in n.targets] == [name]]


def test_every_engine_that_calls_a_model_is_named_here():
    """Every form a model is reached by. One outside these engines is unmeasured until it is added."""
    reached = re.compile(
        r"\bbaml_client(?:\.async_client)? import b\b|\bget_smolagent_model\(|^\s*(?:from|import) swarms\b|"
        r"\blitellm\.a?completion\(|\b(?:LiteLLM|OpenAIServer)Model\(|\b(?:Async)?OpenAI\(|"
        r"\b(?:Async)?Anthropic\(|\bchat\.completions\.create\(", re.M)
    found = {p.relative_to(_FLEET).as_posix() for p in _FLEET.rglob("*.py")
             if ".venv" not in p.parts and "tests" not in p.parts
             and reached.search(p.read_text(encoding="utf-8", errors="replace"))}
    assert found - {"llm_utils.py"} == set(ENGINES)


@pytest.mark.parametrize("path,letter", ENGINES.items())
def test_the_engine_reads_its_own_ceiling_at_start_up(path, letter):
    assert _top_assigns(_tree(path), "PROMPT_CEILING_CHARS") == [f"ceiling_from_env('{letter}')"]


@pytest.mark.parametrize("path", [p for p in ENGINES if _uses_baml(_tree(p))])
def test_every_baml_client_is_recorded_and_bounded(path):
    """The wrap is the module's own `b`, above every call; only engine O keeps its text setting."""
    tree, letter = _tree(path), ENGINES[path]
    wraps = [(i, v) for i, n in enumerate(tree.body) if isinstance(n, ast.Assign)
             and ast.unparse(n.targets[0]) == "b" and (v := ast.unparse(n.value)).startswith("CeilingClient(")]
    assert len(wraps) == 1, wraps
    at, value = wraps[0]
    recorder = "GenerationRecordingClient(b)" if letter == "O" else \
        "GenerationRecordingClient(b, text_enabled=False)"
    assert value.startswith(f"CeilingClient({recorder}, PROMPT_CEILING_CHARS, '{letter}'")
    later = [ast.unparse(n.value) for n in tree.body[at + 1:]
             if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "b"]
    assert all(v.startswith("CoalescingClient(b") for v in later), later
    raw = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
           and n.module in ("baml_client", "baml_client.sync_client") and n not in tree.body
           and any(a.name == "b" for a in n.names)]
    assert raw == [], "a client imported inside a function is not the wrapped one"


@pytest.mark.parametrize("path", [p for p in ENGINES if _agent_models(_tree(p))])
def test_every_agents_model_is_recorded_and_its_prompts_are_checked(path):
    tree = _tree(path)
    runs = [n for n in ast.walk(tree) if _called(n).endswith(".agent_run")]
    assert runs and all({k.arg: ast.unparse(k.value) for k in n.keywords}.get("before_call")
                        == "ceiling.check" for n in runs)
    ceilings = [n for n in ast.walk(tree) if _called(n) == "PromptCeiling"]
    assert ceilings and all([ast.unparse(a) for a in n.args]
                            == ["PROMPT_CEILING_CHARS", repr(ENGINES[path])] for n in ceilings)
    models = _agent_models(tree)
    wrapped = [n for n in ast.walk(tree) if _called(n) == "record_agent_model"
               and _called(n.args[0]) == "get_smolagent_model"]
    if ENGINES[path] == "A":
        text = ast.unparse(tree)
        assert text.count("model = instrument_model_calls(model, name='analyst.model')") == len(models)
    else:
        assert len(wrapped) == len(models)


@pytest.mark.parametrize("bad", ["0", "-1", "12k", "1.5"])
@pytest.mark.parametrize("letter", sorted(ENGINES.values()))
def test_a_ceiling_that_is_no_size_stops_the_engine(letter, bad):
    from agent_fleet.utils.prompt_ceiling import ceiling_from_env
    setting = f"ENGINE_{letter}_PROMPT_CEILING_CHARS"
    with pytest.raises(ValueError, match=setting):
        ceiling_from_env(letter, {setting: bad})
    assert ceiling_from_env(letter, {}) == 120_000
    assert ceiling_from_env(letter, {setting: "7"}) == 7
    assert ceiling_from_env(letter, {"ENGINE_X_PROMPT_CEILING_CHARS": "7"}) == 120_000


# the BAML client -------------------------------------------------------------------------------------


class _Baml:
    """A BAML client double. `request.<Fn>` renders; `<Fn>` is a model call."""

    version = "v"

    def __init__(self, answer=None, rendered=None):
        self.sent, self.options, self.rendered_with = [], [], []
        self._answer, self._rendered = answer, rendered
        self.request = types.SimpleNamespace()

    def with_options(self, **_k):
        return self

    def __getattr__(self, name):
        if not name[:1].isupper():
            raise AttributeError(name)

        async def call(*args, baml_options=None, **kwargs):
            self.sent.append((name, args, kwargs))
            self.options.append(baml_options)
            if isinstance(self._answer, Exception):
                raise self._answer
            return self._answer

        async def render(*args, baml_options=None, **kwargs):
            self.rendered_with.append(baml_options)
            body = self._rendered or {"messages": [
                {"role": "user", "content": "".join(str(a) for a in (*args, *kwargs.values()))}]}
            return types.SimpleNamespace(body=types.SimpleNamespace(json=lambda: body))

        setattr(self.request, name, render)
        return call


def _pc():
    from agent_fleet.utils import prompt_ceiling
    return prompt_ceiling


@pytest.mark.parametrize("rendered,size", [
    (None, 10),
    ({"messages": [{"role": "system", "content": "a" * 6}, {"role": "user", "content": "b" * 4}]}, 10),
    ({"messages": [{"role": "user", "content": [{"type": "text", "text": "c" * 10}]}]}, 10),
    ({"prompt": "x"}, len('{"prompt": "x"}')),
    (["x" * 10], len('["xxxxxxxxxx"]')),
], ids=["args", "two-messages", "parts", "no-messages", "not-an-object"])
def test_a_call_at_the_ceiling_is_sent_and_one_over_is_not(rendered, size, capsys):
    pc = _pc()
    for ceiling, sends in ((size, True), (size - 1, False)):
        inner = _Baml("the answer", rendered)
        client = pc.CeilingClient(inner, ceiling, "F")
        if sends:
            assert asyncio.run(client.Draw("0123456789")) == "the answer"
        else:
            with pytest.raises(pc.PromptOverCeiling) as caught:
                asyncio.run(client.Draw("0123456789"))
            assert str(caught.value) == (
                f"The prompt for Draw is {size} characters, over the ceiling of {ceiling} "
                "(ENGINE_F_PROMPT_CEILING_CHARS), so it was not sent.")
        assert [s[0] for s in inner.sent] == (["Draw"] if sends else [])
        assert capsys.readouterr().out.splitlines() == [
            f"[Engine F PROMPT] call=Draw chars={size} ceiling={ceiling}"]


def test_the_call_keeps_its_options_and_its_render_takes_none_of_the_calls_own():
    inner, registry, builder, controller, collector = _Baml("a"), object(), object(), object(), object()
    options = {"client_registry": registry, "tb": builder, "abort_controller": controller,
               "collector": collector}
    kept = dict(options)
    asyncio.run(_pc().CeilingClient(inner, 100, "F").Draw("q", persona="p", baml_options=options))
    assert inner.sent == [("Draw", ("q",), {"persona": "p"})]
    assert inner.options == [kept] and options == kept
    assert inner.rendered_with == [{"client_registry": registry, "tb": builder}]


def test_what_is_no_call_passes_through():
    inner = _Baml()
    client = _pc().CeilingClient(inner, 1, "F")
    assert client.version == "v" and client.request is inner.request
    inner.VERSION = "V"
    assert client.VERSION == "V" and client.with_options == inner.with_options
    assert client.Draw.__name__ == "Draw"


def test_the_engine_chooses_what_is_raised():
    client = _pc().CeilingClient(_Baml(), 1, "W", refuse=lambda r: KeyError(r))
    with pytest.raises(KeyError, match="ENGINE_W_PROMPT_CEILING_CHARS"):
        asyncio.run(client.Draw("long"))


def test_an_error_of_the_call_is_its_own():
    with pytest.raises(OSError, match="down"):
        asyncio.run(_pc().CeilingClient(_Baml(OSError("down")), 100, "F").Draw("q"))


@pytest.fixture(scope="module")
def stub_server():
    seen: list = []

    class _H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"id": "c", "object": "chat.completion", "created": 1, "model": "m", "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "{}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1", seen
    server.shutdown()


def _baml_modules():
    return [n for n in sys.modules if n.split(".")[0] == "baml_client"]


@pytest.fixture(scope="module")
def real_b(stub_server):
    """The repo's own generated client, sent to the stub server by the registry the engines use."""
    pytest.importorskip("baml_py")
    from baml_py import ClientRegistry
    kept, mp = {n: sys.modules.pop(n) for n in _baml_modules()}, pytest.MonkeyPatch()
    for path in ("baml_shared", "baml_shared/baml_client"):
        mp.syspath_prepend(str(_REPO / path))
    try:
        b = importlib.import_module("baml_client").b
        registry = ClientRegistry()
        registry.add_llm_client("Stub", "openai-generic", {"base_url": stub_server[0], "model": "m"})
        registry.set_primary("Stub")
        yield b.with_options(client_registry=registry)
    finally:
        mp.undo()
        for name in _baml_modules():
            del sys.modules[name]
        sys.modules.update(kept)


def _sent_size(body):
    return sum(len(m["content"]) if isinstance(m["content"], str) else
               sum(len(p["text"]) for p in m["content"]) for m in body["messages"])


def test_what_is_measured_is_what_is_sent(real_b, stub_server, capsys):
    """A real call: the size logged in front of it is the size the server received, and one character
    less of ceiling sends nothing."""
    pc, (_, seen) = _pc(), stub_server
    seen.clear()

    def call(ceiling):
        """What the call ended with. The stub's reply is no metric, so a call that was sent may fail."""
        try:
            return asyncio.run(pc.CeilingClient(real_b, ceiling, "F").RenderAsMetric("Q" * 5_000, "P"))
        except Exception as exc:  # noqa: BLE001
            return exc

    assert not isinstance(call(1_000_000), pc.PromptOverCeiling)
    [size] = [int(x) for x in re.findall(r"chars=(\d+)", capsys.readouterr().out)]
    assert [_sent_size(s) for s in seen] == [size] and size > 5_000
    refused = call(size - 1)
    assert isinstance(refused, pc.PromptOverCeiling) and f"is {size} characters" in str(refused)
    assert len(seen) == 1
    assert not isinstance(call(size), pc.PromptOverCeiling) and len(seen) == 2


# the recorder ----------------------------------------------------------------------------------------


def _mg():
    from agent_fleet.utils import model_generations
    return model_generations


def _answered(**usage):
    return types.SimpleNamespace(usage=types.SimpleNamespace(**usage))


def test_a_completion_is_recorded_with_its_model_and_its_tokens_and_no_text():
    recs = []
    answer = _answered(prompt_tokens=11, completion_tokens=3)
    recorded = _mg().record_completions(lambda *a, **k: answer, "n", emit=recs.append)
    assert recorded(model="m", messages=[{"role": "user", "content": "SECRET"}]) is answer
    [rec] = recs
    assert rec["name"] == "n" and rec["model"] == "m" and rec["level"] == "DEFAULT"
    assert rec["usage"] == {"input_tokens": 11, "output_tokens": 3}
    assert rec["latency_ms"] >= 0 and "SECRET" not in json.dumps(rec)
    recorded(model="m", messages=[{"role": "user", "content": "OTHER"}])
    assert recs[1]["prompt_sha256"] != rec["prompt_sha256"]


def test_a_failed_completion_is_recorded_and_raised():
    recs = []

    def fails(*_a, **_k):
        raise OSError("SECRET")

    with pytest.raises(OSError, match="SECRET"):
        _mg().record_completions(fails, "n", emit=recs.append)(model="m", messages=[])
    assert recs[0]["level"] == "ERROR" and recs[0]["status_message"] == "OSError"
    assert "SECRET" not in json.dumps(recs)


@pytest.mark.parametrize("answer", [_answered(), types.SimpleNamespace(), "text",
                                    _answered(prompt_tokens=None, completion_tokens=None)])
def test_an_answer_without_counts_records_none(answer):
    recs = []
    _mg().record_completions(lambda **_k: answer, "n", emit=recs.append)(model="m", messages=[])
    assert recs[0]["usage"] == {}


def test_a_recorder_that_fails_breaks_no_completion():
    def bad(_rec):
        raise RuntimeError("no")

    assert _mg().record_completions(lambda **_k: "a", "n", emit=bad)(messages=[]) == "a"


def test_a_record_is_emitted_to_langfuse_by_default(monkeypatch):
    recs, mg = [], _mg()
    monkeypatch.setattr(mg, "langfuse_emit", recs.append)
    mg.record_completions(lambda **_k: "a", "n")(model="m", messages=[])
    assert [r["name"] for r in recs] == ["n"]


def test_an_agents_model_is_recorded_under_the_engines_name(monkeypatch):
    leaf, seen = types.ModuleType("telemetry"), []
    leaf.instrument_model_calls = lambda model, name: seen.append((model, name)) or "recorded"
    monkeypatch.setitem(sys.modules, "telemetry", leaf)
    assert _mg().record_agent_model("model", "weaviate_expert.model") == "recorded"
    assert seen == [("model", "weaviate_expert.model")]


def test_the_package_paths_leaf_is_found_too(monkeypatch):
    leaf = types.ModuleType("baml_shared.telemetry")
    leaf.instrument_model_calls = lambda model, name: (model, name)
    monkeypatch.setitem(sys.modules, "telemetry", None)
    monkeypatch.setitem(sys.modules, "baml_shared.telemetry", leaf)
    assert _mg().record_agent_model("model", "n") == ("model", "n")


def test_an_engine_without_the_leaf_keeps_its_model(monkeypatch):
    for name in ("telemetry", "baml_shared.telemetry"):
        monkeypatch.setitem(sys.modules, name, None)
    assert _mg().record_agent_model("model", "n") == "model"


# engine F --------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def f():
    mp = pytest.MonkeyPatch()
    for n in ("baml_client", "baml_client.types", "baml_client.type_builder"):
        mp.setitem(sys.modules, n, MagicMock())
    mp.delitem(sys.modules, "agent_fleet.presentation_agent.main", raising=False)
    mod = importlib.import_module("agent_fleet.presentation_agent.main")
    try:
        yield mod
    finally:
        mp.undo()


class _Drawn:
    def __init__(self, archetype):
        self.archetype = archetype

    def model_dump(self):
        return {"archetype": self.archetype, "title": "t", "components": [{"archetype": self.archetype}]}


_BODY = {"summary": "THE ANSWER", "structured_data": {"part": "P-1"}}
_REFUSED = {"refused": True, "outcome": "hazard_closed", "reason": "HAZ-1 is closed", "hazard_id": "HAZ-1"}
_CHART = {"data": [{"month": "a", "cost": 1}, {"month": "b", "cost": 2}], "summary": "THE ANSWER"}

#: what is asked for -> the selected archetype, the answer, and the function a card under the ceiling
#: calls.
_CARDS = {
    "topology": ("PROCESS_TOPOLOGY", _BODY, "RenderAsTopology"),
    "hazard": ("HAZARD_DECLARATION", _BODY, "RenderAsHazard"),
    "metric": ("ASSET_STATE_METRIC", _BODY, "RenderAsMetric"),
    "chart": ("CHART_WIDGET", _CHART, "RenderAsChart"),
    "no-renderer": ("NOTHING_DRAWS_THIS", _BODY, "DesignUI"),
    "no-output-uri": (None, _BODY, "DesignUI"),
}


def _draw(f, monkeypatch, card, ceiling, body=None, baml=None):
    archetype, given, _ = _CARDS[card]
    baml = baml or _Baml(_Drawn(archetype))
    monkeypatch.setattr(f, "b", f.CeilingClient(baml, ceiling, "F"))
    monkeypatch.setattr(f, "_select_presentation", lambda *a, **k: (
        {"archetype": archetype} if archetype else None, {"presentation_source": "SELECTED"}))
    response = Response()
    out = asyncio.run(f.render_ui(f.RenderRequest(
        raw_data=[{"persona": "P", "expert_response": body or given}], user_persona="P",
        output_uri=None if card == "no-output-uri" else "mesh:Thing"), response))
    return baml, out, response.headers["X-Presentation-Path"]


@pytest.mark.parametrize("card", _CARDS)
def test_a_card_over_the_ceiling_is_the_answer_as_text(f, monkeypatch, card, capsys):
    baml, out, path = _draw(f, monkeypatch, card, 5)
    assert baml.sent == [] and path == "prompt-over-ceiling"
    [drawn] = out["components"]
    text = drawn["markdown_content"]
    assert drawn["archetype"] == "KNOWLEDGE_DOCUMENT" and "THE ANSWER" in text
    cause = text.split("\n\n")[0]
    assert cause.startswith(
        f"This answer is shown as text because no card was drawn. The prompt for {_CARDS[card][2]} is ")
    assert cause.endswith("over the ceiling of 5 (ENGINE_F_PROMPT_CEILING_CHARS), so it was not sent.")
    # One refusal: the second prompt holds the same answer, so it is not tried.
    assert capsys.readouterr().out.count("[Engine F PROMPT]") == 1
    # The fenced data is decoded only where the fence is last.
    assert text.count("```json") == 1 and text.rstrip().endswith("```")
    assert json.loads(text.split("```json\n")[1].split("\n```")[0]) == (
        {"data": _CHART["data"]} if card == "chart" else _BODY["structured_data"])
    if card != "no-output-uri":
        assert "SELECTED" in json.dumps(out)


def test_a_docs_answer_over_the_ceiling_keeps_its_structure_beside_its_text(f, monkeypatch):
    body = {"summary": "THE ANSWER", "pages": [{"title": "p"}]}
    assert f._docs_explanation_passthrough(body), "control"
    _, out, _ = _draw(f, monkeypatch, "no-renderer", 5, body=body)
    [drawn] = out["components"]
    assert drawn["pages"] == body["pages"] and "```json" not in drawn["markdown_content"]


@pytest.mark.parametrize("key", ["summary", "summary_text"])
def test_the_rest_is_shown_though_the_summary_has_a_fence_of_its_own(f, monkeypatch, key):
    _, out, _ = _draw(f, monkeypatch, "chart", 5, body={
        "data": _CHART["data"], key: "```json\n{}\n```"})
    text = out["components"][0]["markdown_content"]
    assert json.loads(text.split("```json\n")[-1].split("\n```")[0]) == {"data": _CHART["data"]}


def test_structured_data_is_the_one_fence_where_an_answer_has_it(f, monkeypatch):
    """The card reads the last fence, so the rest after it would be drawn in its place."""
    _, out, _ = _draw(f, monkeypatch, "metric", 5, body=dict(_BODY, data=_CHART["data"]))
    text = out["components"][0]["markdown_content"]
    assert text.count("```json") == 1
    assert json.loads(text.split("```json\n")[1].split("\n```")[0]) == _BODY["structured_data"]


def test_an_answer_the_composer_shows_whole_is_not_shown_twice(f, monkeypatch):
    _, out, _ = _draw(f, monkeypatch, "chart", 5, body={"data": _CHART["data"]})
    assert out["components"][0]["markdown_content"].count("```json") == 1


def test_a_summary_with_nothing_beside_it_gets_no_fence(f, monkeypatch):
    _, out, _ = _draw(f, monkeypatch, "metric", 5, body={
        "summary": "THE ANSWER", "status": "SUCCESS", "structured_data": None, "data": []})
    assert out["components"][0]["markdown_content"].endswith("\n\nTHE ANSWER")


@pytest.mark.parametrize("card", _CARDS)
def test_control_the_same_card_under_it_is_drawn(f, monkeypatch, card):
    baml, out, path = _draw(f, monkeypatch, card, 1_000_000)
    assert [s[0] for s in baml.sent] == [_CARDS[card][2]]
    assert path != "prompt-over-ceiling" and "shown as text" not in json.dumps(out)


@pytest.mark.parametrize("card", ["metric", "no-renderer", "no-output-uri"])
def test_a_refused_answer_over_the_ceiling_keeps_its_refusal(f, monkeypatch, card):
    _, out, _ = _draw(f, monkeypatch, card, 5, body=dict(_REFUSED))
    [drawn] = out["components"]
    assert drawn[f.REFUSAL_FIELD] == f._refusal_envelope(_REFUSED)
    assert "over the ceiling" not in json.dumps(drawn[f.REFUSAL_FIELD])


def test_a_renderer_that_fails_otherwise_still_degrades_to_DesignUI(f, monkeypatch):
    class _Fails(_Baml):
        def __getattr__(self, name):
            call = super().__getattr__(name)
            if name != "RenderAsMetric":
                return call

            async def fails(*a, **k):
                await call(*a, **k)
                raise TimeoutError("slow")
            return fails

    baml, _, path = _draw(f, monkeypatch, "metric", 1_000_000, baml=_Fails(_Drawn("X")))
    assert [s[0] for s in baml.sent] == ["RenderAsMetric", "DesignUI"]
    assert path == f.PRESENTATION_PATH_FALLBACK_DESIGNUI


# the engines on Restate ------------------------------------------------------------------------------


class _Ctx:
    """`ctx.run` runs its step; a step named in `ends` ends with that error instead."""

    def __init__(self, ends=None):
        self.ends, self.ran, self.failed = ends or {}, [], []

    async def run(self, name, fn, **_k):
        self.ran.append(name)
        if name in self.ends:
            raise self.ends[name]
        try:
            out = fn()
            return await out if asyncio.iscoroutine(out) else out
        except Exception as exc:
            self.failed.append((name, type(exc), getattr(exc, "status_code", None)))
            raise

    def key(self):
        return "k"


def _model(turns):
    """A smolagents model double. A turn is a tool call `(name, args)` or an answer's text."""
    from smolagents.models import ChatMessage, ChatMessageToolCall, ChatMessageToolCallFunction, Model

    class _M(Model):
        def __init__(self):
            super().__init__(model_id="double")
            self.sent = 0

        def generate(self, messages, **_k):
            self.sent += 1
            turn = turns[min(self.sent, len(turns)) - 1]
            if isinstance(turn, Exception):
                raise turn
            if isinstance(turn, str):
                return ChatMessage(role="assistant", content=turn)
            name, args = turn
            return ChatMessage(role="assistant", content="", tool_calls=[ChatMessageToolCall(
                function=ChatMessageToolCallFunction(name=name, arguments=args),
                id=f"c{self.sent}", type="function")])

    return _M()


def _sizes(capsys):
    return [int(x) for x in re.findall(r"step=\d+ chars=(\d+)", capsys.readouterr().out)]


def _refusal(out, also=()):
    assert set(out) == {"refused", "outcome", "reason", *also}, out
    assert out["refused"] is True and out["outcome"] == "prompt_over_ceiling"
    return out["reason"]


DONE = ("final_answer", {"answer": "THE ANSWER"})
BIG = "B" * 60_000


def _import_service(name):
    pytest.importorskip("baml_py")
    stub = types.ModuleType("baml_client")
    stub.b = _Baml()
    with stub_modules({"baml_client": stub}):
        return importlib.import_module(f"agent_fleet.{name}.service")


class _Driven:
    """One engine's handler with everything but its own code and the model loop doubled."""

    def __init__(self, mod, monkeypatch, handler, request, baml=None):
        self.mod, self.mp, self.handler, self.request = mod, monkeypatch, handler, request
        self.baml, self.ctx, self.recorded = baml, None, []
        recorder = "record_agent_model" if hasattr(mod, "record_agent_model") else "instrument_model_calls"
        monkeypatch.setattr(mod, recorder, lambda model, name: self.recorded.append(name) or model)

    def __call__(self, model, ceiling=1_000_000, baml_ceiling=1_000_000, ends=None):
        mod, self.ctx = self.mod, _Ctx(ends)
        self.mp.setattr(mod, "PROMPT_CEILING_CHARS", ceiling)
        self.mp.setattr(mod, "get_smolagent_model", lambda *a, **k: model)
        if self.baml is not None:              # the engine's own `refuse`, over a double
            self.mp.setattr(mod, "b", mod.CeilingClient(
                self.baml, baml_ceiling, mod.b._engine, refuse=mod.b._refuse))
        return asyncio.run(getattr(mod, self.handler)(
            self.ctx, {**self.request, "run_deadline_epoch_s": 9e12}))


class _Dumps:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def model_dump(self, **_k):
        return dict(self.__dict__)


SEARCH = ("search_knowledge_base_local", {"semantic_query": "q"})


async def _mem0():
    return types.SimpleNamespace(search=lambda *a, **_k: {"results": [{"memory": "M" * 300}]},
                                 add=lambda *a, **_k: None)


@pytest.fixture
def w(monkeypatch):
    mod = _import_service("weaviate_expert")
    for name, value in {"ENABLE_AGENTIC_AUTH": False, "get_weaviate_client": lambda: object(),
                        "fetch_weaviate_schema": lambda *a: "S" * 500,
                        "retrieve_gated_chunks": lambda *a, **k: ([], 0, 0)}.items():
        monkeypatch.setattr(mod, name, value)
    return _Driven(mod, monkeypatch, "query_knowledge",
                   {"user_query": "q", "domain": "M", "user_email": "a@x"},
                   _Baml(_Dumps(answer="FORMATTED")))


@pytest.fixture
def a(monkeypatch):
    monkeypatch.syspath_prepend(str(_FLEET / "restate_analyst"))
    mod = pytest.importorskip("agent_fleet.restate_analyst.main")
    discovery = importlib.import_module("orchestrator.discovery")

    async def _no_tools(_uri):
        return []

    monkeypatch.setattr(discovery, "fetch_tools_by_uri", _no_tools)
    for name, value in {
        "get_mem0_memory": _mem0, "emit_boundary": lambda *a, **k: None,
        "_supplied_resolution": lambda _r: {"resolved_uri": "idp:X", "confidence_score": 1.0},
        "AgentTask": lambda **k: types.SimpleNamespace(
            task_description=k["task_description"], dataset_id=k["dataset_id"]),
        "AgentResponse": _Dumps,
    }.items():
        monkeypatch.setattr(mod, name, value)
    return _Driven(mod, monkeypatch, "analyze", {
        "user_query": "q", "domain": "M", "user_email": "a@x", "user_id": "u",
        "dynamic_schema_map": "S" * 500})


CODE_DONE = "Thought: done\n<code>\nfinal_answer('THE ANSWER')\n</code>"
CODE_ASK = "Thought: ask\n<code>\nprint(query_datahub_asset('urn:li:dataset:(p,n,e)', 'select 1'))\n</code>"
CODE_STEP = "Thought: step\n<code>\nx = 1\n</code>"


@pytest.fixture
def da(monkeypatch):
    mod = importlib.import_module("agent_fleet.data_analyst.main")

    class _Data:
        def __init__(self, *_a, **_k):
            pass

        def __getattr__(self, _name):
            def down(*_a, **_k):
                raise OSError("the data is not here")
            return down

    monkeypatch.setattr(mod, "CortexDataClient", _Data)
    # The run names a person, so its caller is the one service that may (the supervisor).
    monkeypatch.setattr(mod, "_verify_bearer", lambda _token: types.SimpleNamespace(
        authz_id="svc:supervisor", verified=True, reason="verified", raw={}))
    return _Driven(mod, monkeypatch, "analyze_data", {"user_query": "q", "user_id": "u"})


#: engine -> a model that answers at once, the step the loop runs in, and what else its refusal holds.
LOOPS = {"w": ([DONE], "run-smolagent", ()), "a": ([DONE], "run-smolagent", ()),
         "da": ([CODE_DONE], "run-agent", ("sources",))}


@pytest.mark.parametrize("name", LOOPS)
def test_a_first_prompt_over_the_ceiling_never_reaches_the_model(name, request):
    run, (turns, _, also) = request.getfixturevalue(name), LOOPS[name]
    model = _model(turns)
    reason = _refusal(run(model, ceiling=200), also)
    assert model.sent == 0 and "The prompt for step 1 is " in reason
    assert f"over the ceiling of 200 (ENGINE_{name.upper()}_PROMPT_CEILING_CHARS)" in reason
    assert "format-baml" not in run.ctx.ran and "save-memory" not in run.ctx.ran


@pytest.mark.parametrize("name", LOOPS)
def test_control_the_same_run_under_it_answers_and_its_model_is_recorded(name, request):
    run, (turns, _, _) = request.getfixturevalue(name), LOOPS[name]
    model = _model(turns)
    out = run(model)
    assert model.sent == 1 and not out.get("refused")
    assert run.recorded == [{"w": "weaviate_expert.model", "a": "analyst.model",
                             "da": "data_analyst.model"}[name]]


@pytest.mark.parametrize("name", LOOPS)
def test_a_prompt_that_grows_over_it_is_refused_at_that_step(name, request, capsys):
    run = request.getfixturevalue(name)
    turns = [CODE_STEP, CODE_DONE] if name == "da" else [("no_such_tool", {}), DONE]
    model = _model(turns)
    run(model)
    first, second = _sizes(capsys)
    assert model.sent == 2 and second > first
    model = _model(turns)
    reason = _refusal(run(model, ceiling=second - 1), LOOPS[name][2])
    assert model.sent == 1 and "The prompt for step 2 is " in reason


@pytest.mark.parametrize("name", LOOPS)
def test_a_refusal_at_the_loops_own_last_answer_is_one_too(name, request, capsys):
    """At its step limit smolagents asks once more and turns that call's failure into an answer."""
    run = request.getfixturevalue(name)
    step = f"Thought: {BIG}\n{CODE_STEP}" if name == "da" else BIG
    small = CODE_STEP if name == "da" else ("no_such_tool", {})
    limit = _steps(run, small, capsys)
    turns = [small] * (limit - 1) + [step, "THE LAST ANSWER"]
    run(_model(turns))
    sizes = _sizes(capsys)
    assert len(sizes) == limit + 1 and sizes[-1] > max(sizes[:-1])
    model = _model(turns)
    reason = _refusal(run(model, ceiling=sizes[-1] - 1), LOOPS[name][2])
    assert model.sent == limit and f"The prompt for step {limit + 1} is " in reason


def _steps(run, step, capsys):
    """The engine's own step limit: the calls a model that never answers gets, less the last one."""
    run(_model([step] * 60))
    return len(_sizes(capsys)) - 1


def test_engine_das_refusal_is_in_the_line_its_runs_are_counted_by(da, capsys):
    _refusal(da(_model([CODE_DONE]), ceiling=200), LOOPS["da"][2])
    [line] = [x for x in capsys.readouterr().out.splitlines() if x.startswith("DA_FUMBLE_METRIC")]
    assert " outcome=prompt_over_ceiling " in line


@pytest.mark.parametrize("name", ["w", "a"])
@pytest.mark.parametrize("status", [500, 503, 504])
def test_another_terminal_error_of_the_loop_is_not_read_as_a_refusal(name, status, request):
    run = request.getfixturevalue(name)
    with pytest.raises(restate.TerminalError, match="not this") as caught:
        run(_model([DONE]), ends={"run-smolagent": restate.TerminalError("not this", status_code=status)})
    assert caught.value.status_code == status


@pytest.mark.parametrize("name", ["w", "a"])
def test_a_refused_loop_is_terminal_in_its_step_and_a_replay_answers_the_same(name, request):
    """Restate journals it and retries nothing; a replay gets the same error and the same answer."""
    run = request.getfixturevalue(name)
    reason = _refusal(run(_model([DONE]), ceiling=200))
    [(step, kind, status)] = run.ctx.failed
    assert step == "run-smolagent" and issubclass(kind, restate.TerminalError) and status == 413
    model = _model([DONE])
    replayed = run(model, ends={"run-smolagent": restate.TerminalError(reason, status_code=413)})
    assert _refusal(replayed) == reason and model.sent == 0


@pytest.mark.parametrize("name", LOOPS)
def test_a_model_failure_that_is_no_refusal_is_still_a_failure(name, request):
    run = request.getfixturevalue(name)
    try:
        out = run(_model([OSError("the model host is down")]))
    except Exception as exc:  # noqa: BLE001 - A and W raise; DA answers
        assert "the model host is down" in str(exc)
        return
    assert out["status"] == "error" and "the model host is down" in json.dumps(out)


@pytest.mark.parametrize("name,parts", [("w", {"schema": 500, "past": 0}), ("a", {"schema": 500}),
                                        ("da", {"schema": 0, "past": 0})])
def test_the_recorded_sizes_name_the_parts_that_were_sent(name, parts, request, capsys):
    run = request.getfixturevalue(name)
    run(_model(LOOPS[name][0]))
    [line] = [ln for ln in capsys.readouterr().out.splitlines() if " PROMPT] step=" in ln]
    assert line.startswith(f"[Engine {name.upper()} PROMPT] step=1 ")
    for part, size in parts.items():
        assert f" {part}={size} " in line
    if name == "a":
        assert int(re.search(r" past=(\d+) ", line).group(1)) >= 300


def test_engine_as_refused_run_still_records_its_boundary(a):
    a(_model([DONE]), ceiling=200)
    assert "emit-analyst-boundary" in a.ctx.ran


# the formatting call ---------------------------------------------------------------------------------


def test_engine_ws_formatting_call_over_the_ceiling_is_a_refusal(w):
    reason = _refusal(w(_model([DONE]), baml_ceiling=5))
    assert w.baml.sent == [] and "The prompt for FormatKnowledgeResponse is " in reason
    assert "ENGINE_W_PROMPT_CEILING_CHARS" in reason and "format-baml" in w.ctx.ran
    assert w.ctx.failed == [("format-baml", restate.TerminalError, 413)]


def test_control_engine_ws_formatting_call_under_it_is_made(w):
    out = w(_model([DONE]))
    assert [s[0] for s in w.baml.sent] == ["FormatKnowledgeResponse"] and out["answer"] == "FORMATTED"
    assert set(w.baml.options[0]) == {"abort_controller"}


@pytest.mark.parametrize("status", [500, 504])
def test_another_terminal_error_of_engine_ws_formatting_is_not_a_refusal(w, status):
    with pytest.raises(restate.TerminalError, match="not this"):
        w(_model([DONE]), ends={"format-baml": restate.TerminalError("not this", status_code=status)})


def test_engine_ws_unread_authorizer_comes_before_its_refusal(w, capsys):
    """The 503 says the run could not be decided; a refusal of the prompt would hide it."""
    def unavailable(*_a, **_k):
        raise w.mod._AuthorizerUnavailable("no answer")

    w.mp.setattr(w.mod, "retrieve_gated_chunks", unavailable)
    with pytest.raises(restate.TerminalError) as caught:
        w(_model([SEARCH, DONE]))
    assert caught.value.status_code == 503
    first, second = _sizes(capsys)
    model = _model([SEARCH, DONE])
    with pytest.raises(restate.TerminalError) as caught:
        w(model, ceiling=second - 1)
    assert caught.value.status_code == 503 and model.sent == 1 and second > first


@pytest.fixture
def e(monkeypatch):
    mod = _import_service("neo4j_expert")

    class _Driver:
        def session(self, **_k):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def execute_read(self, fn):
            return fn(self)

        def run(self, *_a, **_k):
            return []

    for name, value in {"ENABLE_AGENTIC_AUTH": False, "get_weaviate_client": lambda: object(),
                        "get_mem0_memory": _mem0, "fetch_weaviate_schema": lambda *a: "",
                        "get_neo4j_driver": _Driver}.items():
        monkeypatch.setattr(mod, name, value)
    return _Driven(mod, monkeypatch, "query_graph", {"user_query": "q", "domain": "M", "user_email": "a@x"},
                   _Baml(_Dumps(answer="FORMATTED")))


def test_engine_es_formatting_call_over_the_ceiling_is_a_refusal(e):
    reason = _refusal(e(_model([DONE]), baml_ceiling=5))
    assert e.baml.sent == [] and "The prompt for FormatGraphResponse is " in reason
    assert "ENGINE_E_PROMPT_CEILING_CHARS" in reason
    assert e.ctx.failed == [("format-baml", restate.TerminalError, 413)]
    assert "save-memory" not in e.ctx.ran


def test_control_engine_es_formatting_call_under_it_is_made_and_keeps_its_collector(e):
    out = e(_model([DONE]))
    assert [s[0] for s in e.baml.sent] == ["FormatGraphResponse"] and out["answer"] == "FORMATTED"
    assert set(e.baml.options[0]) == {"abort_controller", "collector"}
    assert e.recorded == ["neo4j_expert.model"]


@pytest.mark.parametrize("status", [500, 504])
def test_another_terminal_error_of_engine_es_formatting_is_not_a_refusal(e, status):
    with pytest.raises(restate.TerminalError, match="not this"):
        e(_model([DONE]), ends={"format-baml": restate.TerminalError("not this", status_code=status)})


@pytest.mark.parametrize("path", ["neo4j_expert/service.py", "weaviate_expert/service.py",
                                  "restate_analyst/main.py"])
def test_a_refused_baml_call_is_terminal_on_restate(path):
    """A plain raise would be retried, and every retry would be refused the same way."""
    [wrap] = [n for n in ast.walk(_tree(path)) if _called(n) == "CeilingClient"]
    assert ast.unparse({k.arg: k.value for k in wrap.keywords}["refuse"]).replace("restate.", "") == (
        "lambda reason: TerminalError(reason, status_code=REFUSED_PROMPT)")
    assert _pc().REFUSED_PROMPT == 413


# engine DA's own answers -----------------------------------------------------------------------------


def test_engine_das_refusal_keeps_the_sources_it_read(da, capsys):
    turns = [CODE_ASK, CODE_DONE]
    da(_model(turns))
    _, second = _sizes(capsys)
    out = da(_model(turns), ceiling=second - 1)
    _refusal(out, ("sources",))
    assert "urn:li:dataset:(p,n,e)" in json.dumps(out["sources"])


def test_engine_das_access_denial_comes_before_its_refusal(da, capsys):
    """A denied reader is offered the request for access; the refusal of the prompt would hide it."""
    da.mp.setattr(da.mod, "_is_access_denied", lambda *_a: True)
    turns = [CODE_ASK, CODE_DONE]
    da(_model(turns))
    _, second = _sizes(capsys)
    model = _model(turns)
    out = da(model, ceiling=second - 1)
    assert out["status"] == "access_denied" and model.sent == 1
    assert "urn:li:dataset:(p,n,e)" in json.dumps(out)


# engine C --------------------------------------------------------------------------------------------


def _import_swarms(workspace):
    """Importing swarms gives the root logger a file in the working directory in place of its handlers,
    sets logger levels and warning filters, and loads `.env`. The suite gets back what it had."""
    root, cwd = logging.getLogger(), os.getcwd()
    handlers, filters, env = root.handlers, warnings.filters[:], dict(os.environ)
    levels = {g: (g.level, g.propagate) for g in [root, *root.manager.loggerDict.values()]
              if isinstance(g, logging.Logger)}
    os.chdir(workspace)
    try:
        pytest.importorskip("swarms")
    finally:
        os.chdir(cwd)
        for h in [h for h in root.handlers if h not in handlers]:
            h.close()
        root.handlers, warnings.filters[:] = handlers, filters
        for g, (level, propagate) in levels.items():
            g.setLevel(level)
            g.propagate = propagate
        os.environ.clear()
        os.environ.update(env)


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    """Engine C imported afresh over a doubled LiteLLM, so its own wrap is what runs."""
    main, mp, state = "agent_fleet.swarms_scraper.main", pytest.MonkeyPatch(), types.SimpleNamespace()
    workspace = tmp_path_factory.mktemp("swarms")
    mp.setenv("SWARMS_TELEMETRY_ON", "false")
    mp.setenv("WORKSPACE_DIR", str(workspace))
    mp.setenv("OPENAI_API_KEY", "unused")
    _import_swarms(workspace)
    import litellm
    for name in ("num_retries", "drop_params", "ssl_verify", "set_verbose"):
        mp.setattr(litellm, name, getattr(litellm, name))     # swarms sets these for the whole process
    wrapper = importlib.import_module("swarms.utils.litellm_wrapper")
    state.sent, state.recs = [], []

    def completion(*_a, **k):
        from litellm import ModelResponse
        state.sent.append(k)
        return ModelResponse(model="served", choices=[{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": "SCRAPED"}}],
            usage={"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14})

    mp.setattr(wrapper, "completion", completion)
    for name in ("agent_fleet.utils.model_generations", "utils.model_generations"):
        try:
            mp.setattr(importlib.import_module(name), "langfuse_emit", lambda rec: state.recs.append(rec))
        except ImportError:
            pass
    types_mod = types.ModuleType("baml_client.types")
    types_mod.AgentTask = object
    types_mod.AgentStatus = types.SimpleNamespace(SUCCESS="SUCCESS", FAILED="FAILED")
    types_mod.AgentResponse = _Dumps
    with stub_modules({"baml_client": types.ModuleType("baml_client"), "baml_client.types": types_mod}):
        kept = sys.modules.pop(main, None)
        state.mod = importlib.import_module(main)
    # With one agent, swarms 9.0.4's workflow refuses its own flow and calls no model, so the agent
    # itself is what runs here.
    mp.setattr(state.mod, "scrape_workflow", state.mod.scraper_agent)
    try:
        yield state
    finally:
        sys.modules.pop(main, None)
        if kept is not None:
            sys.modules[main] = kept
        mp.undo()


def _scrape(c, text="q"):
    c.sent.clear()
    c.recs.clear()
    # The agent remembers every run; each one here starts with what it was built with.
    c.mod.scraper_agent.short_memory = c.mod.scraper_agent.short_memory_init()
    out = asyncio.run(c.mod.scrape(types.SimpleNamespace(
        task_description=text, dataset_id="d", semantic_context=None)))
    return out if isinstance(out, dict) else out.model_dump()


def test_engine_cs_import_leaves_the_suites_logging_as_it_was(c):
    assert "swarms" in sys.modules, "control"
    files = [h.baseFilename for h in logging.getLogger().handlers if isinstance(h, logging.FileHandler)]
    assert not [f for f in files if f.endswith("error.txt")]
    assert logging.getLogger("urllib3").level != logging.CRITICAL


def test_engine_cs_model_calls_are_recorded_with_their_tokens(c, capsys):
    out = _scrape(c)
    assert out["status"] == "SUCCESS", out
    assert len(c.sent) == len(c.recs) >= 1
    for rec, sent in zip(c.recs, c.sent):
        assert rec["name"] == "swarms_scraper.model" and rec["model"] == sent["model"]
        assert rec["usage"] == {"input_tokens": 11, "output_tokens": 3}
    assert capsys.readouterr().out.count("[Engine C PROMPT] step=") == len(c.sent)


def test_engine_cs_prompt_over_the_ceiling_is_a_named_failure(c, monkeypatch):
    monkeypatch.setattr(c.mod, "PROMPT_CEILING_CHARS", 5_000)
    assert _scrape(c)["status"] == "SUCCESS", "control: the same run under it"
    out = _scrape(c, "word " * 2_000)
    assert out["status"] == "FAILED" and c.sent == [] and c.recs == []
    assert "over the ceiling of 5000 (ENGINE_C_PROMPT_CEILING_CHARS), so it was not sent." in json.dumps(out)


def test_engine_cs_run_after_a_refused_one_is_its_own(c, monkeypatch):
    with monkeypatch.context() as mp:
        mp.setattr(c.mod, "PROMPT_CEILING_CHARS", 5_000)
        assert _scrape(c, "word " * 2_000)["status"] == "FAILED"
    assert _scrape(c)["status"] == "SUCCESS" and c.sent
