"""A FALLBACK MUST NOT LOG SUCCESS — the direct-emit path is an audit record, not a
registration.

MEASURED 2026-09-08 on engine-f, immediately after the fleet re-registered. Two
presentations were rejected by the gateway under Contract D for missing object classes, and
each rejection was followed — three lines later, same presentation — by:

    ⚠️  presentation ..._for_categorybreakdown FELL BACK to direct DataHub emit
        reason class: gateway-rejected-REFUSED ... The fallback writes an AUDIT RECORD ONLY:
        no rendersAs row reaches Weaviate, so this presentation stays undiscoverable ...
    ✅ Registered presentation urn:...categorybreakdown as (cost:CategoryBreakdown -> ...)

The second line is only ever reached on the fallback path: the gateway-accepted case returns
earlier with its own "registered VIA GATEWAY" message. So the ✅ was unconditionally false,
and it contradicted a warning the same function had just emitted.

WHY THE WORD MATTERS MORE THAN THE LEVEL. A person scanning for green ticks reads it as done.
Worse, this is the natural signal a readiness probe would be built on — and the readiness work
was next on the list. A probe keyed to this line would have reported ready for an engine whose
presentations reach nobody, which is the same latent shape as the seven engines that served
UNREGISTERED for four hours behind passing probes.

Same family as `classify_called` reporting `false` for a classifier that ran, and as the
projector reading four properties nothing wrote: a field or a message that states an outcome
it never checked.

THE FALLBACK ITSELF IS NOW DELETED (the architect via Chris, 2026-12-18): a presentation
the gateway does not accept is not emitted anywhere else, and one registered with no gateway
configured gets the named "unregistered" failure. What this file keeps sealing is the
sentence above: only the gateway's acceptance may say "registered".

Run: uv run --frozen pytest tests/test_a_fallback_does_not_report_success.py -v
"""
from __future__ import annotations

import ast
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_MOD = _REPO / "agent_fleet" / "utils" / "mesh_registration.py"
_SRC = _MOD.read_text(encoding="utf-8")


def _fn(name: str) -> ast.FunctionDef:
    fn = next(
        (n for n in ast.walk(ast.parse(_SRC))
         if isinstance(n, ast.FunctionDef) and n.name == name),
        None,
    )
    assert fn is not None, f"{name} not found"
    return fn


def _log_calls(fn: ast.AST) -> list[tuple[str, str]]:
    """(level, first-format-arg) for every logger.<level>(...) in the function."""
    out = []
    for n in ast.walk(fn):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if not (isinstance(f, ast.Attribute) and getattr(f.value, "id", "") == "logger"):
            continue
        if not n.args:
            continue
        first = n.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            out.append((f.attr, first.value))
        elif isinstance(first, ast.JoinedStr):
            out.append((f.attr, ast.unparse(first)))
    return out


_SUCCESS_MARKERS = ("✅", "Registered ", "registered VIA")


def test_there_is_no_direct_emit_left_to_claim_anything():
    """THE DEFECT, closed at its root. The false tick sat on a direct emit to DataHub. The
    function now imports nothing from `datahub` and builds no emitter, so there is no second
    path on which a success line could be reached."""
    fn = _fn("register_presentation_to_mesh")
    imported = [
        (n.module or "") if isinstance(n, ast.ImportFrom) else ",".join(a.name for a in n.names)
        for n in ast.walk(fn) if isinstance(n, (ast.Import, ast.ImportFrom))
    ]
    assert not [m for m in imported if "datahub" in m], imported
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    assert "DatahubRestEmitter" not in names


def test_it_still_says_what_DID_happen():
    """THE POSITIVE CONTROL. A refusal that printed nothing would satisfy the assertion
    above: the function must still state that the presentation was not registered."""
    fn = _fn("register_presentation_to_mesh")
    msgs = [m for _, m in _log_calls(fn)]
    assert any("NOT registered" in m for m in msgs), (
        "a refused presentation no longer states that it is not registered"
    )


def test_the_reason_class_reaches_the_line_that_reports_the_outcome():
    """The three reason classes have OPPOSITE repairs and one symptom (rendersAs stays 0), so
    the line stating the outcome must name which one it was."""
    fn = _fn("register_presentation_to_mesh")
    for lvl, msg in _log_calls(fn):
        if "NOT registered" in msg:
            assert "reason class" in msg, msg
            return
    raise AssertionError("no outcome line found to check")


def test_no_registrar_returns_the_named_failure_not_a_success():
    """The `no-registrar-url` path once reached the emit with no explanation at all. It now
    ends in `_no_registrar`, whose result is a failure by construction."""
    fn = _fn("register_presentation_to_mesh")
    last = fn.body[-1]
    assert isinstance(last, ast.Return) and isinstance(last.value, ast.Call), ast.dump(last)[:120]
    assert getattr(last.value.func, "id", "") == "_no_registrar"
    helper = _fn("_no_registrar")
    for lvl, msg in _log_calls(helper):
        assert not any(m in msg for m in _SUCCESS_MARKERS), msg
    built = [
        n for n in ast.walk(helper)
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "RegistrationResult"
    ]
    assert built and all(
        isinstance(c.args[1], ast.Constant) and c.args[1].value is False for c in built
    ), "the no-registrar result is not a literal failure"


def test_the_GATEWAY_path_still_reports_success_and_is_the_only_one_that_does():
    """THE OTHER HALF, and the reason this is not just 'remove the tick'. A real registration
    happened when the gateway accepted, and that must still say so — otherwise the fix trades
    a false success for a false failure."""
    fn = _fn("register_presentation_to_mesh")
    successes = [
        (lvl, msg) for lvl, msg in _log_calls(fn)
        if any(m in msg for m in _SUCCESS_MARKERS)
    ]
    assert successes, "no success line survives — a real registration now reports nothing"
    for lvl, msg in successes:
        assert "GATEWAY" in msg or "gateway" in msg, (
            f"a success line that is not the gateway path: logger.{lvl}({msg[:70]!r})"
        )


def test_the_warning_about_a_refusal_still_names_all_three_reason_classes():
    """Non-vacuity for the module's own documentation of the repairs — they are what make the
    reason class worth carrying, and a fix that quietly dropped them would pass everything
    above."""
    for cls in ("gateway-rejected-STALE-IMAGE", "gateway-rejected-REFUSED",
                "gateway-unreachable"):
        assert cls in _SRC, f"the {cls} repair note is gone"
