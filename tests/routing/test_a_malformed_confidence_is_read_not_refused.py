"""A model's confidence that is not a number never turns a good choice into a failed answer.

Chris, 2026-12-03, through the architect: "A malformed confidence must not turn into a failed
answer; fix it if it does." Perf found `0. nine` in 9 of 1,334 saved replies, two of them on prompts
nobody had changed. The parser reads it as 0.0, so the right verb was refused as low confidence. With
no digits at all (`high`, nothing) it raises, which engine O reports as a 502.

The replies here come from a stub HTTP server on the loopback interface, through engine O's own
client `eo.b` and the real parser. No model runs. The shape of `0. nine` is the saved replies'.

Run:  uv run python -m pytest tests/routing/test_a_malformed_confidence_is_read_not_refused.py -q
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

baml_py = pytest.importorskip("baml_py")

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT, _ROOT / "agent_fleet" / "ontology_service"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.ontology_service import main as eo  # noqa: E402
from agent_fleet.ontology_service import readable_confidence as rc  # noqa: E402

VERB = "http://x/verb#whatFailed"
CALLS = {
    "ExtractIntent": (
        "confidence", {"user_query": "q"}, None,
        ['"mode": "ONE_SHOT"', '"entity_refs": ["lot 4"]', '"confidence": %s', '"reasoning": "x, y"']),
    "ClassifyDomainIntent": (
        "confidence_score", {"query": "q", "domain": "COST"}, "OntologyClass",
        [f'"resolved_uri": "{VERB}"', '"confidence_score": %s', '"reasoning": "x, y"',
         '"instance_identifier": "lot 4"']),
    "ClassifyPredicate": (
        "confidence_score",
        {"query": "q", "subject_uri": "s", "subject_reasoning": "", "domain": "COST"}, "Predicate",
        [f'"resolved_verb_iri": "{VERB}"', '"confidence_score": %s', '"reasoning": "x, y"']),
    "FillVerbSlots": (
        "confidence", {"question": "q", "verb": VERB, "slot_spec": "[]", "today": "unknown"}, None,
        ['"slots_json": "{}"', '"confidence": %s', '"reasoning": "x, y"']),
}


@pytest.fixture(scope="module")
def server():
    """An OpenAI-shaped stub. `said` is the reply text; `asked` counts the requests."""
    state = NS(said="", asked=0, port=0)

    class _H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            state.asked += 1
            body = json.dumps({
                "id": "c1", "object": "chat.completion", "created": 1, "model": "stub",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": state.said}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), _H)
    state.port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield state
    finally:
        srv.shutdown()


@pytest.fixture()
def ask(server):
    def go(call, written, *, client=None, broken=False):
        field, kwargs, enum, lines = CALLS[call]
        server.said = "{\n  " + ",\n  ".join(lines).replace("%s", written) + "\n}"
        if broken:  # the choice itself is missing, so nothing readable in the confidence can help
            server.said = '{\n  "confidence_score": %s\n}' % written
        server.asked = 0
        registry = baml_py.ClientRegistry()
        registry.add_llm_client("Stub", "openai-generic", {
            "base_url": f"http://127.0.0.1:{server.port}/v1", "model": "stub"})
        registry.set_primary("Stub")
        opts = {"client_registry": registry}
        if enum:
            opts["tb"] = eo.TypeBuilder()
            getattr(opts["tb"], enum).add_value(VERB)
        out = asyncio.run(getattr(client or eo.b, call)(**kwargs, baml_options=opts))
        return getattr(out, field), out
    return go


def _bare():
    """Engine O's client without this wrapper: what every call did before. By name, because engine O
    imports its own modules bare, so its class is not this file's `rc` one."""
    client = eo.b
    while type(client).__name__ != "ReadableConfidenceClient":
        client = client._inner
    return client._inner


@pytest.mark.parametrize("call", list(CALLS))
@pytest.mark.parametrize("written, read", [
    ("0. nine", 0.9), ("0.nine", 0.9), ('"0. nine"', 0.9), ("0. Four", 0.4), ("0. 9", 0.9),
    ("high", rc.UNREADABLE), ("nine", rc.UNREADABLE), ("", rc.UNREADABLE), ("null", rc.UNREADABLE),
])
def test_a_confidence_that_is_not_a_number_is_read(ask, server, call, written, read):
    score, _ = ask(call, written)
    assert score == pytest.approx(read)
    assert server.asked == 1, "the model is asked once: the reply is read again, not asked for again"


@pytest.mark.parametrize("call", list(CALLS))
def test_guard_without_the_wrapper_the_same_replies_fail(ask, call):
    """What makes this file discriminate. If the parser learns to read these, the fix can go."""
    assert ask(call, "0. nine", client=_bare())[0] == 0.0
    with pytest.raises(Exception, match="(?i)parse|missing|coerc"):
        ask(call, "high", client=_bare())


def test_the_choice_and_the_reason_are_the_replys_own(ask):
    _, out = ask("ClassifyPredicate", "0. nine")
    assert (str(getattr(out.resolved_verb_iri, "value", out.resolved_verb_iri)), out.reasoning) == (VERB, "x, y")


@pytest.mark.parametrize("call", list(CALLS))
@pytest.mark.parametrize("written", ["0.9", "0.0", "0", "0.12", ".4", "0.9.", "9/10", '"0.7"'])
def test_a_number_is_never_touched(ask, call, written):
    """A real 0.0 is the model saying no. `9/10` is not a float and the parser reads it, so it stands."""
    assert ask(call, written)[0] == ask(call, written, client=_bare())[0]


def test_a_reply_broken_in_another_way_still_fails_as_it_did(ask):
    for client in (None, _bare()):
        with pytest.raises(Exception) as hit:
            ask("ClassifyPredicate", "high", client=client, broken=True)
        assert type(hit.value).__name__ == "BamlValidationError"


def test_the_callers_own_collector_still_gets_the_call():
    """The generation recorder hands its collector down. This wrapper reads that one and adds none."""
    mine, seen = baml_py.Collector(), []

    async def fn(**kw):
        seen.append(kw["baml_options"]["collector"])
        return NS(confidence=0.9)
    client = rc.ReadableConfidenceClient(NS(Fn=fn), collector_factory=lambda: pytest.fail("a second one"))
    asyncio.run(client.Fn(baml_options={"collector": mine}))
    assert seen == [mine]


@pytest.mark.parametrize("reply, out", [
    ('"confidence": low\nthen\n"confidence": 0.8', None),        # the last one is the reply's
    ('"confidence": 0.8\nthen\n"confidence": 0. six', '"confidence": 0.8\nthen\n"confidence": 0.6'),
    ('"confidence": nan', f'"confidence": {rc.UNREADABLE}'),
    ('"confidence": 0%', None), ('"confidence": 0.', None),       # a zero written as one is a zero
    ('{"reasoning": "no field"}', None), ("", None),
])
def test_only_the_last_confidence_field_is_rewritten(reply, out):
    assert rc.readable(reply) == out


def test_unreadable_passes_the_verb_floor_and_is_not_strong():
    """The two numbers it must sit between, read from their owners: the supervisor's floor for a
    verb, and the cap the recall guard puts on a weak subject."""
    from agent_fleet.ontology_service.recall_guard import _RECALL_OVERRIDE_CEIL
    src = (_ROOT / "src" / "iagent" / "defs" / "dynamic_supervisor.py").read_text(encoding="utf-8")
    floor = re.findall(r'"PREDICATE_FALLBACK_SCORE_THRESHOLD", "([0-9.]+)"', src)
    assert len(floor) == 1
    assert float(floor[0]) < rc.UNREADABLE <= _RECALL_OVERRIDE_CEIL


def _recorder(client):
    """The generation recorder inside `client`, found by name (engine O imports it bare too)."""
    while type(client).__name__ != "GenerationRecordingClient":
        client = client._inner
    return client


@pytest.mark.parametrize("call", list(CALLS))
@pytest.mark.parametrize("written", ["0.9", "0. nine"])
def test_each_call_is_recorded_once_as_the_model_made_it(ask, server, monkeypatch, call, written):
    """The order on engine O's client. This wrapper sits inside the recorder: if the two swapped, it
    would hand its own collector down, the recorder would take that for a caller's and record
    nothing, and every test above would still pass."""
    records = []
    monkeypatch.setattr(_recorder(eo.b), "_emit", records.append)
    ask(call, written)
    assert [r["name"] for r in records] == [call]
    assert records[0]["reply_sha256"] == hashlib.sha256(server.said.encode()).hexdigest()


@pytest.mark.parametrize("readable_inside, recorded", [(True, 1), (False, 0)], ids=["inside", "outside"])
def test_control_the_swapped_order_records_nothing(ask, readable_inside, recorded):
    """What makes the test above discriminate: the same parts in the other order record nothing."""
    records, inner = [], _bare()
    rec = type(_recorder(eo.b))
    if readable_inside:
        client = rec(rc.ReadableConfidenceClient(inner), emit=records.append)
    else:
        client = rc.ReadableConfidenceClient(rec(inner, emit=records.append))
    assert ask("ClassifyPredicate", "0. nine", client=client)[0] == pytest.approx(0.9)
    assert len(records) == recorded
