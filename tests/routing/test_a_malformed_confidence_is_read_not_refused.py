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

import ast
import asyncio
import hashlib
import json
import logging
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
        "fit_percent",
        {"query": "q", "subject_uri": "s", "subject_reasoning": "", "domain": "COST"}, "Predicate",
        [f'"resolved_verb_iri": "{VERB}"', '"fit_percent": %s', '"reasoning": "x, y"']),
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


#: Read: what the architect ruled readable on 2026-12-04, "'0. nine' is 0.9, and a stray space is not
#: unreadable". `0. five` reads as 0.5 and is NOT marked: the mark says it was not read, not its value.
READ = [("0. nine", 0.9), ("0.nine", 0.9), ('"0. nine"', 0.9), ("0. Four", 0.4), ("0. 9", 0.9),
        ("0 . 9 5", 0.95), ("zero point nine", 0.9), ("point nine", 0.9), ('"0,9"', 0.9), ("0. five", 0.5)]
#: Unread: nothing in them is a number in [0, 1].
UNREAD = ["high", "nine", "", "null"]
#: ClassifyPredicate's `fit_percent` is a whole number in 0..100 (2026-12-22): words and digit words are
#: read; ANY decimal, `high`, nothing, `null` and `101` are marked at 50. (`0. nine` moved here as unread.)
READ_FIT = [("nine zero", 90), ("ninety", 90), ("forty-five", 45), ("one hundred", 100), ("four 5", 45)]
UNREAD_FIT = ["high", "", "null", "0. nine", "0.9", "101"]
_FLOAT_CALLS = [c for c in CALLS if c != "ClassifyPredicate"]
_READ_CASES = [(c, w, r) for c in _FLOAT_CALLS for w, r in READ] + [("ClassifyPredicate", w, r) for w, r in READ_FIT]
_UNREAD_CASES = [(c, w, rc.UNREADABLE) for c in _FLOAT_CALLS for w in UNREAD] + [
    ("ClassifyPredicate", w, rc.FIT_UNREADABLE) for w in UNREAD_FIT]
#: What every reader line of each kind says, whatever its reason: a fit's lines name their own
#: reason (test_confidence_is_a_whole_number pins those), and a confidence's lines do not.
_UNREAD_LINE, _READ_LINE = "and the reply is marked", "; read as"


def _lines(caplog, text):
    return [r for r in caplog.records if text in r.getMessage()]


@pytest.mark.parametrize("call, written, read", _READ_CASES + _UNREAD_CASES)
def test_a_confidence_that_is_not_a_number_is_read(ask, server, call, written, read):
    score, _ = ask(call, written)
    assert score == pytest.approx(read)
    assert server.asked == 1, "the model is asked once: the reply is read again, not asked for again"


@pytest.mark.parametrize("call, written", [(c, w) for c, w, _ in _UNREAD_CASES])
def test_only_a_confidence_that_truly_cannot_be_read_is_marked_and_logged(ask, caplog, call, written):
    with caplog.at_level(logging.WARNING):
        _, out = ask(call, written)
    assert rc.confidence_unread(out) is True
    assert len(_lines(caplog, _UNREAD_LINE)) == 1 and _lines(caplog, _READ_LINE) == []
    assert rc.MARK in _lines(caplog, _UNREAD_LINE)[0].getMessage()


@pytest.mark.parametrize("call, written, read", _READ_CASES)
def test_control_a_confidence_that_was_read_carries_no_mark(ask, caplog, call, written, read):
    with caplog.at_level(logging.WARNING):
        _, out = ask(call, written)
    assert rc.confidence_unread(out) is False
    assert len(_lines(caplog, _READ_LINE)) == 1 and _lines(caplog, _UNREAD_LINE) == []


@pytest.mark.parametrize("said, value", [
    ("0. nine", 0.9), ("0 . 9 5", 0.95), ("Zero Point Nine Five", 0.95), ("point nine", 0.9),
    ("0,9", 0.9), (".9", 0.9), ("0.9 5", 0.95), ("zero", 0.0), ("one", 1.0),
    ("1. five", None), ("-0.5", None), ("nine", None), ("nineteen", None), ("nan", None), ("inf", None),
    ("high", None), ("", None), ("9/10", None), ("0,9,5", None),
])
def test_the_reading_and_its_bounds(said, value):
    """A value read must be a confidence: outside [0, 1] it was not read."""
    assert rc.read(said) == (None if value is None else pytest.approx(value))


@pytest.mark.parametrize("reply, unread", [
    ('"confidence": high', True), ('"confidence": 1. five', True),
    ('"confidence": 0. nine', False), ('"confidence": "0,9"', False),
])
def test_the_rewrite_says_whether_it_read(reply, unread):
    assert rc.rewrite(reply)[1] is unread


def test_resolves_provenance_carries_the_mark_beside_recall_override():
    marked = rc._mark(NS(confidence_score=0.5))
    given = {"recall_override": False}
    assert eo._with_unread_mark(given, marked) == {"recall_override": False, rc.MARK: True}
    assert given == {"recall_override": False}, "the guard's own dict is not changed"
    assert eo._with_unread_mark(None, marked) == {rc.MARK: True}
    # the control: a confidence that was read leaves the provenance as it was
    read = NS(confidence_score=0.9)
    assert eo._with_unread_mark(given, read) is given and eo._with_unread_mark(None, read) is None


def _confidence_calls() -> set[str]:
    """Model calls whose reply type has a confidence, from the BAML sources (not the generated client)."""
    src = "\n".join(p.read_text(encoding="utf-8") for p in (_ROOT / "baml_shared" / "baml_src").glob("*.baml")
                    if p.name != "clients.baml")
    typed = {m.group(1) for m in re.finditer(r"(?ms)^class (\w+) \{(.*?)^\}", src)
             if re.search(r"(?m)^\s+(confidence(_score)? float|fit_percent int)", m.group(2))}
    return {f for f, t in re.findall(r"(?m)^function (\w+)\([^)]*\) -> (\w+)", src) if t in typed}


def _unmarked(source: str) -> list[str]:
    """Each place engine O's `source` builds a reply from a model reply with a confidence and drops
    the mark. A reply model must also declare the field: an undeclared keyword is silently dropped."""
    wanted, missing = _confidence_calls(), []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue
        for node in ast.walk(fn):
            call = isinstance(node, ast.Assign) and isinstance(node.value, ast.Await) and node.value.value
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and getattr(call.func.value, "id", "") == "b" and call.func.attr in wanted):
                continue
            var = node.targets[0].id
            uses = lambda n: any(isinstance(x, ast.Name) and x.id == var for x in ast.walk(n))  # noqa: E731
            marks = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                     and getattr(n.func, "id", "") in ("_confidence_unread", "_with_unread_mark") and uses(n)]
            if not marks:
                missing.append(f"{fn.name}: {var} is never asked for its mark")
            for reply in ast.walk(fn):
                if not (isinstance(reply, ast.Call) and getattr(reply.func, "id", "").endswith("Response")
                        and reply.lineno > node.lineno and uses(reply)):
                    continue
                kw = {k.arg: k.value for k in reply.keywords}
                prov = kw.get("provenance")
                if not ("confidence_unread" in kw or getattr(getattr(prov, "func", None), "id", "") == "_with_unread_mark"):
                    missing.append(f"{fn.name}:{reply.lineno} {reply.func.id} drops the mark")
                elif "confidence_unread" in kw and rc.MARK not in getattr(eo, reply.func.id).model_fields:
                    missing.append(f"{reply.func.id} does not declare {rc.MARK}")
    return missing


_MAIN = _ROOT / "agent_fleet" / "ontology_service" / "main.py"


def test_every_engine_o_reply_built_from_a_model_confidence_carries_its_mark():
    assert {"ExtractIntent", "ClassifyDomainIntent", "ClassifyPredicate", "FillVerbSlots"} <= _confidence_calls()
    assert _unmarked(_MAIN.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("cut", [
    "provenance=_with_unread_mark(_prov, result),",
    "        confidence_unread=_confidence_unread(intent),\n",
    "        if _confidence_unread(decision):\n            res[_CONFIDENCE_UNREAD] = True\n",
])
def test_control_the_census_sees_a_dropped_mark(cut):
    source = _MAIN.read_text(encoding="utf-8")
    assert source.count(cut) >= 1
    swap = "provenance=_prov," if cut.startswith("provenance") else ""
    assert _unmarked(source.replace(cut, swap, 1)) != []


@pytest.mark.parametrize("call", list(CALLS))
def test_guard_without_the_wrapper_the_same_replies_fail(ask, call):
    """What makes this file discriminate. If the parser learns to read these, the fix can go."""
    assert ask(call, "0. nine", client=_bare())[0] == 0.0
    with pytest.raises(Exception, match="(?i)parse|missing|coerc"):
        ask(call, "high", client=_bare())


def test_the_choice_and_the_reason_are_the_replys_own(ask):
    _, out = ask("ClassifyPredicate", "nine zero")
    assert (str(getattr(out.resolved_verb_iri, "value", out.resolved_verb_iri)), out.reasoning) == (VERB, "x, y")


@pytest.mark.parametrize("call, written", [
    (c, w) for c in _FLOAT_CALLS for w in ["0.9", "0.0", "0", "0.12", ".4", "0.9.", "9/10", '"0.7"']
] + [("ClassifyPredicate", w) for w in ["90", "0", "100", '"90"']])
def test_a_number_is_never_touched(ask, call, written):
    """A real 0.0 is the model saying no. `9/10` is not a float and the parser reads it, so it stands."""
    assert ask(call, written)[0] == ask(call, written, client=_bare())[0]
    assert rc.confidence_unread(ask(call, written)[1]) is False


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
    """Each call on engine O's client is recorded once, with the reply as the model wrote it. This
    wrapper sits inside the recorder. Until #622 that order was load-bearing: a recorder handed a
    caller's collector recorded nothing, so this wrapper outside it would have hidden every call.
    #622's recorder keeps a caller's collector beside its own, so either order records the call
    once (the control below)."""
    records = []
    monkeypatch.setattr(_recorder(eo.b), "_emit", records.append)
    ask(call, written)
    assert [r["name"] for r in records] == [call]
    assert records[0]["reply_sha256"] == hashlib.sha256(server.said.encode()).hexdigest()


@pytest.mark.parametrize("readable_inside, recorded", [(True, 1), (False, 1)], ids=["inside", "outside"])
def test_control_either_order_records_the_call_once(ask, readable_inside, recorded):
    """The same parts in either order record the call once. Before #622 the swapped order recorded
    nothing (this arm expected 0, and passed, at 2ffd97d5); #622's recorder keeps the collector
    this wrapper hands down beside its own. If a recorder ever drops a caller's collector again,
    the outside arm goes back to 0 and this fails."""
    records, inner = [], _bare()
    rec = type(_recorder(eo.b))
    if readable_inside:
        client = rec(rc.ReadableConfidenceClient(inner), emit=records.append)
    else:
        client = rc.ReadableConfidenceClient(rec(inner, emit=records.append))
    assert ask("ClassifyPredicate", "nine zero", client=client)[0] == 90
    assert len(records) == recorded
