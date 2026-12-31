"""THE GENERALIST FALLBACK HEARS WHY THE ROUTER SENT IT, IN THE ROUTER'S OWN WORDS.

Every early exit of the router -- `subject_unknown`, `instance_not_found`,
`no_compatible_verbs`, `domain_scope_excluded` -- reached Engine A as the one ADR-0008 category
`no_predicate_matched`. The router knew which of the four it was, and Engine O had usually
said why in a sentence. Neither travelled, so the fallback could only answer as if nothing
was known about the question.

Fault i, part a, ruled 2026-12-28: "the router's real reason and Engine O's message travel to
the fallback unchanged. No other change." So this file seals three things:

1. the router's reason and Engine O's sentence arrive in the payload BYTE FOR BYTE, for each
   of the four reasons, and are absent (never "") when the router set none;
2. `fallback_reason` is still the ADR-0008 category, so Engine A's preamble and the
   `predicate_fallback_total` counter read what they read before;
3. Engine A reads the same two keys the supervisor sends, and uses them for nothing but a log
   line -- the prompt does not change until part b is ruled in.

Run: uv run --frozen pytest tests/routing/test_the_fallback_hears_the_routers_reason.py -v
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SRC = _REPO / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

_ANALYST = _REPO / "agent_fleet" / "restate_analyst" / "main.py"

_KEYS = ("router_reason", "router_message")


@pytest.fixture()
def fallback(monkeypatch):
    """Call the real `_call_engine_a_fallback` with the HTTP hop captured: the POSTed payload
    is the artifact under test, not the source that builds it."""
    sup = pytest.importorskip("iagent.defs.dynamic_supervisor")
    sent: dict = {}
    logged: list = []

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"final_answer": "ok", "output_uri": "http://x#AgentResponse"}

    def _post(url, json=None, headers=None, timeout=None):  # noqa: A002
        sent.update(url=url, body=json)
        return _Resp()

    monkeypatch.setattr(sup.requests, "post", _post)
    monkeypatch.setattr(sup, "_redeem_caller_token", lambda ctx, who, leg="call": "redeemed-token")

    class _Ctx:
        run_id = "run-1"

        class log:
            @staticmethod
            def info(*a, **k):
                logged.append(a)

            @staticmethod
            def warning(*a, **k):
                return None

    class _Cfg:
        user_persona = "MAINTAINER"
        entitled_domains = ["MAINTENANCE"]
        user_email = "alice@example.com"
        user_id = "alice"
        trace_id = ""
        session_id = ""

    def _go(telemetry, fallback_reason="no_predicate_matched", score=None, rejected=None):
        sent.clear()
        logged.clear()
        out = sup._call_engine_a_fallback(
            _Ctx(), sub_query="what is wrong with the widget", config=_Cfg(),
            fallback_reason=fallback_reason, fallback_score=score,
            rejected_predicate=rejected, telemetry=telemetry,
        )
        return sent["body"], out, list(logged)

    return _go


# Engine O's sentences, written the way the router stores them. The odd characters are the
# point: an em dash, quotes, a trailing space and a newline survive only if nothing between
# the router and the payload touches the string.
_FOUR = [
    ("subject_unknown",
     "No class in the ontology matched “widget” closely enough to route.  "),
    ("instance_not_found",
     "You named 'PN-4471-B' — no provider knows an item by that identifier.\n"),
    ("no_compatible_verbs",
     "I found Widget, and nothing here answers about a Widget."),
    ("domain_scope_excluded",
     "Widget is answered only in a domain your access does not include."),
]


@pytest.mark.parametrize("reason,message", _FOUR, ids=[r for r, _ in _FOUR])
def test_the_routers_reason_and_engine_os_sentence_travel_verbatim(fallback, reason, message):
    """THE FIX. The four early exits each carry their own reason and sentence to Engine A,
    unmapped and untrimmed."""
    body, _, _ = fallback({
        "subject_uri": "UNKNOWN",
        "fallback_reason": reason,
        "reason_code": reason,
        "subject_reasoning": message,
    })
    assert body.get("router_reason") == reason, (
        f"the router's reason did not reach the fallback as written: {body.get('router_reason')!r}"
    )
    assert body.get("router_message") == message, (
        "Engine O's sentence was changed on the way to the fallback: "
        f"{body.get('router_message')!r} != {message!r}"
    )


@pytest.mark.parametrize("reason,message", _FOUR, ids=[r for r, _ in _FOUR])
def test_the_ADR_0008_category_is_unchanged(fallback, reason, message):
    """NO OTHER CHANGE. The category Engine A's preamble keys on, the counter line, and the
    value the record reads back all stay `no_predicate_matched` whatever the router's reason
    was. Part a adds; it replaces nothing."""
    body, out, logged = fallback({
        "subject_uri": "UNKNOWN",
        "fallback_reason": reason,
        "subject_reasoning": message,
    })
    assert body["fallback_reason"] == "no_predicate_matched"
    assert out["fallback_reason"] == "no_predicate_matched"
    assert "router_reason" not in out and "router_message" not in out, (
        "the record gained a field -- part a carries the reason to Engine A only"
    )
    counter = [a for a in logged if a and str(a[0]).startswith("predicate_fallback_total")]
    assert counter and counter[0][1] == "no_predicate_matched", (
        f"the ADR-0008 counter no longer reads the category: {counter!r}"
    )


def test_the_low_confidence_path_carries_no_router_reason(fallback):
    """CONTROL. On a matched-but-unsure route the router set no fallback reason (its
    telemetry holds None), so none travels -- an empty key would claim the router gave one."""
    body, _, _ = fallback(
        {"subject_uri": "http://x#Widget", "fallback_reason": None,
         "subject_reasoning": "Widget at 0.91"},
        fallback_reason="low_confidence", score=0.41,
        rejected={"verb_iri": "mesh:diagnoseFault"},
    )
    assert "router_reason" not in body
    assert body.get("router_message") == "Widget at 0.91"
    assert body["fallback_reason"] == "low_confidence"


def test_no_telemetry_sends_neither_key(fallback):
    """A caller that never routed has nothing to say; nothing is invented for it."""
    body, _, _ = fallback(None)
    for key in _KEYS:
        assert key not in body, f"{key} was invented with no telemetry: {body.get(key)!r}"


# ── Engine A: reads the same keys, and only logs them ───────────────────────

def _analyst_tree() -> ast.Module:
    return ast.parse(_ANALYST.read_text(encoding="utf-8"))


def test_engine_a_reads_the_keys_the_supervisor_sends():
    """A key spelled one way at the sender and another at the reader is silent by
    construction. The reader's spelling is taken from the analyst's own `request.get` calls."""
    read = {
        node.args[0].value
        for node in ast.walk(_analyst_tree())
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "request"
        and node.args and isinstance(node.args[0], ast.Constant)
    }
    for key in _KEYS:
        assert key in read, f"Engine A never reads {key!r}; it reads {sorted(read)!r}"


def test_engine_a_uses_them_for_nothing_but_a_log_line():
    """PART A CHANGES NO PROMPT. Every read of the two values in the analyst is an argument
    of a `logger.*` call. When part b lets the reason shape the reply, this arm is the one it
    deletes, in the PR that does it."""
    tree = _analyst_tree()
    in_log: set[int] = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "logger"):
            for arg in ast.walk(node):
                if isinstance(arg, ast.Name):
                    in_log.add(id(arg))
    loads = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Name) and n.id in _KEYS and isinstance(n.ctx, ast.Load)
    ]
    assert loads, "the control: the values are read somewhere, or this arm proves nothing"
    stray = [n.lineno for n in loads if id(n) not in in_log]
    assert not stray, f"the router's reason reaches more than a log line at lines {stray}"


def _hears_the_router_call() -> ast.Call:
    calls = [
        node for node in ast.walk(_analyst_tree())
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "logger"
        and node.args and isinstance(node.args[0], ast.Constant)
        and "hears the router" in str(node.args[0].value)
    ]
    assert len(calls) == 1, f"expected Engine A's one 'hears the router' line, found {len(calls)}"
    return calls[0]


def test_engine_a_logs_the_routers_message_as_a_hash_only():
    """rev-c at 9a9611fc: the router's message repeats what the caller typed, so Engine A's log
    line carries its sha8 and length, never its words (as Engine O's log does). The arm drives
    the line taken from Engine A's own source, with Engine A's own names bound."""
    from agent_fleet.utils.failure_text import sha8

    typed = "You named 'PN-4471-B', which matches no part this mesh knows."
    call = _hears_the_router_call()
    names = {
        "fallback_reason": "no_match",
        "router_reason": "instance_not_found",
        "router_message": typed,
        "_sha8": sha8,
    }
    args = [
        eval(compile(ast.Expression(arg), str(_ANALYST), "eval"), {"__builtins__": __builtins__}, names)
        for arg in call.args
    ]
    line = args[0] % tuple(args[1:])
    assert "router_reason=instance_not_found" in line, line
    assert f"sha8={sha8(typed)}" in line and f"len={len(typed)}" in line, line
    for word in ("PN-4471-B", "You named", "matches no part"):
        assert word not in line, f"the caller's words reach Engine A's log: {line!r}"
