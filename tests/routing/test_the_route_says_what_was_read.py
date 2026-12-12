"""THE ROUTE DECISION SAYS WHAT THE ROUTER READ AS A NAME, AND HOW THE MATCH ENDED.

Engine O's /resolve answers `provenance.instance_identifier`, `instance_match` and sometimes
`instance_detail`. The supervisor used to drop all three in `_resolve_subject`, so the route
decision could not say why a name was not matched. These tests walk a real /resolve response
body through the real `_resolve_subject`, the real routing-asset emitter and the real
`_project_route_decision`, with no hand-built metadata between the steps.

`about.instance_identifier` is the RESOLVED id and its meaning does not change.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from iagent import gateway as gw  # noqa: E402
from iagent.defs import dynamic_supervisor as ds  # noqa: E402

_SUBJ = "http://invincible-agent/idp#Table"
_VERB = "http://invincible-agent/idp#describe"


class _Log:
    def info(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def error(self, *a, **k): pass


class _Ctx:
    def __init__(self):
        self.log = _Log()
        self.events = []

    def log_event(self, ev):
        self.events.append(ev)


class _Resp:
    def __init__(self, body):
        self._b = body

    def raise_for_status(self):
        pass

    def json(self):
        return self._b


def _resolve(body):
    with patch.object(ds.requests, "post", return_value=_Resp(body)):
        return ds._resolve_subject(_Ctx(), "who owns the thing", "DATA_ENGINEERING")


def _flat_entries(ctx):
    """The run's transport, offline: the emitted materialization's MetadataValues as the
    gateway's entry shape (typed per value)."""
    mat = next(e for e in ctx.events
               if list(e.asset_key.path) == ["subtask_routing_decision"])
    key = {"TextMetadataValue": ("text", str), "IntMetadataValue": ("intValue", int),
           "FloatMetadataValue": ("floatValue", float), "BoolMetadataValue": ("boolValue", bool)}
    out = []
    for label, mv in mat.metadata.items():
        k, cast = key[type(mv).__name__]
        out.append({"label": label, k: cast(mv.value)})
    return {"metadataEntries": out}


def _project(read, *, status, subject_uri, verb_iri, instance_id="", predicate=None,
             fallback_reason=""):
    """`read` is `_resolve_subject`'s own last element, fed into the telemetry the way the
    supervisor feeds it, and emitted by the real asset emitter."""
    tel = {
        "subject_uri": subject_uri, "subject_confidence": 0.9,
        "subject_instance_id": instance_id,
        "subject_extracted_identifier": read["identifier"],
        "subject_instance_match": read["match"],
        "subject_instance_detail": read["detail"],
        "verb_iri": verb_iri, "verb_confidence": 0.9, "classify_called": True,
        "compatible_verb_iris": [], "subject_candidates": [],
        "fallback_reason": fallback_reason, "reason_code": "classified_match",
        "eligibility_excluded": [],
    }
    ctx = _Ctx()
    ds._log_subtask_route_assets(ctx, telemetry=tel, predicate=predicate, status=status,
                                 sub_query="q")
    return gw._project_route_decision(_flat_entries(ctx))


def test_not_specific_survives_from_a_resolve_body_to_the_projection():
    body = {"resolved_uri": "UNKNOWN", "confidence_score": 0.0, "reasoning": "r",
            "provenance": {"instance_resolved": False, "instance_identifier": "the thing",
                           "instance_match": "not_specific"}}
    read = _resolve(body)[-1]
    assert read == {"identifier": "the thing", "match": "not_specific", "detail": ""}
    r = _project(read, status="no_match", subject_uri="UNKNOWN", verb_iri="UNKNOWN",
                 fallback_reason="instance_not_found")
    assert r["fallback"] is True
    assert r["about"]["extracted_identifier"] == "the thing"
    assert r["about"]["instance_match"] == "not_specific"
    assert r["about"]["instance_detail"] is None


def test_the_matched_arm_keeps_the_resolved_id_apart_from_the_text_read():
    body = {"resolved_uri": _SUBJ, "confidence_score": 0.9, "reasoning": "r",
            "provenance": {"instance_resolved": True, "instance_id": "urn:li:dataset:9",
                           "instance_identifier": "rev summary", "instance_match": "fuzzy"}}
    res = _resolve(body)
    r = _project(res[-1], status="matched", subject_uri=_SUBJ, verb_iri=_VERB,
                 instance_id=res[3], predicate={"endpoint": "http://engine-d.example.svc/x"})
    assert r["fallback"] is False
    assert r["about"]["instance_identifier"] == "urn:li:dataset:9"
    assert r["about"]["extracted_identifier"] == "rev summary"
    assert r["about"]["instance_match"] == "fuzzy"


def test_instance_detail_is_passed_as_engine_o_gave_it():
    body = {"resolved_uri": "UNKNOWN", "provenance": {
        "instance_match": "session_expired",
        "instance_detail": "the person's session has expired; sign in again"}}
    read = _resolve(body)[-1]
    assert read["detail"] == "the person's session has expired; sign in again"


def test_a_registry_failures_own_text_never_reaches_the_card():
    """The telemetry keeps what discovery said; `about` carries one fixed sentence."""
    said = "ServiceUnavailable: cannot reach a-host-name"
    read = _resolve({"resolved_uri": "UNKNOWN", "provenance": {
        "instance_match": "registry_unavailable", "instance_detail": said}})[-1]
    assert read["detail"] == said
    r = _project(read, status="no_match", subject_uri="UNKNOWN", verb_iri="UNKNOWN")
    assert r["about"]["instance_match"] == "registry_unavailable"
    assert r["about"]["instance_detail"] == gw._REGISTRY_UNAVAILABLE_DETAIL
    assert said not in str(r)
    # control: any other ending keeps the detail it was given
    other = _resolve({"resolved_uri": "UNKNOWN", "provenance": {
        "instance_match": "session_expired", "instance_detail": "sign in again"}})[-1]
    r = _project(other, status="no_match", subject_uri="UNKNOWN", verb_iri="UNKNOWN")
    assert r["about"]["instance_detail"] == "sign in again"


def test_absent_provenance_is_empty_strings_and_projects_as_null():
    read = _resolve({"resolved_uri": _SUBJ, "provenance": {}})[-1]
    assert read == {"identifier": "", "match": "", "detail": ""}
    r = _project(read, status="matched", subject_uri=_SUBJ, verb_iri=_VERB,
                 predicate={"endpoint": "http://engine-d.example.svc/x"})
    assert [r["about"][k] for k in
            ("extracted_identifier", "instance_match", "instance_detail")] == [None] * 3


def test_empty_is_what_the_resolver_said_and_stays_distinct_from_absent():
    read = _resolve({"resolved_uri": "UNKNOWN",
                     "provenance": {"instance_match": "empty"}})[-1]
    r = _project(read, status="no_match", subject_uri="UNKNOWN", verb_iri="UNKNOWN")
    assert r["about"]["instance_match"] == "empty"


def test_the_unreachable_path_reads_nothing():
    with patch.object(ds.requests, "post", side_effect=RuntimeError("down")):
        res = ds._resolve_subject(_Ctx(), "q", "D")
    assert res[-1] == {"identifier": "", "match": "", "detail": ""}


def test_the_read_never_enters_a_condition_in_the_supervisor():
    """Provenance is display and measurement only: `instance_read` and the three telemetry
    keys are written, never read in an `if`/`while`/ternary test."""
    import ast
    tree = ast.parse(Path(ds.__file__).read_text(encoding="utf-8"))
    names = {"instance_read", "subject_extracted_identifier", "subject_instance_match",
             "subject_instance_detail"}
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.If, ast.While, ast.IfExp)):
            for m in ast.walk(n.test):
                if (isinstance(m, ast.Name) and m.id in names) or (
                        isinstance(m, ast.Constant) and m.value in names):
                    bad.append(n.lineno)
    assert not bad, f"provenance enters a condition at lines {bad}"


# ── THE CLASSIFIER'S OWN RETURNS. The tests above feed the telemetry by hand; these drive the
# real `_classify_route` down each return that follows a /resolve, so a return that drops or
# swaps a value fails here. Each arm proves it was the arm reached.
_VERB_ROW = {"verb_iri": _VERB, "required_args": [], "domains": ["DATA_ENGINEERING"],
             "endpoint_url": "http://engine-d.example.svc/x", "owner_persona": "DATA_ENGINEERING"}


def _classify(monkeypatch, *, resolved_uri, verbs, classify_fails=False, classified=_VERB):
    def post(url, json=None, **kw):
        if url.endswith("/resolve"):
            return _Resp({"resolved_uri": resolved_uri, "confidence_score": 0.9, "reasoning": "r",
                          "provenance": {"instance_resolved": False,
                                         "instance_identifier": "the thing",
                                         "instance_match": "mixed",
                                         "instance_detail": "why it ended so"}})
        assert url.endswith("/classify_predicate"), url
        if classify_fails:
            raise RuntimeError("classifier down")
        # The keys `_classify_route` reads from /classify_predicate.
        return _Resp({"resolved_verb_iri": classified, "confidence_score": 0.9,
                      "reasoning": "r", "predicate": None,
                      "candidate_verb_iris": [_VERB], "classify_called": True})

    monkeypatch.setattr(ds.requests, "post", post)
    monkeypatch.setattr(ds, "_caller_token_for", lambda *_a, **_k: "")
    monkeypatch.setattr(ds, "_find_compatible_verbs", lambda *_a, **_k: (list(verbs), None))
    return ds._classify_route(_Ctx(), "who owns the thing", [], "DATA_ENGINEERING")


@pytest.mark.parametrize("arm,kw,reached", [
    ("unknown_subject", dict(resolved_uri="UNKNOWN", verbs=[]),
     lambda t: t["fallback_reason"] == "subject_unknown"),
    ("no_compatible_verbs", dict(resolved_uri=_SUBJ, verbs=[]),
     lambda t: t["fallback_reason"] == "no_compatible_verbs"),
    ("classifier_down", dict(resolved_uri=_SUBJ, verbs=[_VERB_ROW], classify_fails=True),
     lambda t: t["fallback_reason"] == "infra_error" and t["error"] == "classifier down"),
    ("classified", dict(resolved_uri=_SUBJ, verbs=[_VERB_ROW]),
     lambda t: t["verb_iri"] == _VERB and "error" not in t),
    ("classified_unknown", dict(resolved_uri=_SUBJ, verbs=[_VERB_ROW], classified="UNKNOWN"),
     lambda t: t["verb_iri"] == "UNKNOWN" and t["classify_called"] is True),
], ids=lambda v: v if isinstance(v, str) else "")
def test_every_return_after_a_resolve_carries_what_was_read(monkeypatch, arm, kw, reached):
    _status, _predicate, tel = _classify(monkeypatch, **kw)
    assert reached(tel), (arm, tel.get("fallback_reason"), tel.get("verb_iri"))
    assert (tel["subject_extracted_identifier"], tel["subject_instance_match"],
            tel["subject_instance_detail"]) == ("the thing", "mixed", "why it ended so"), arm
