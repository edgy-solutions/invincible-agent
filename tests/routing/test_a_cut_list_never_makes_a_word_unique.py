"""A list a provider cut short never makes a one-word match unique: the person is asked.

RULED 2026-12-03 (Chris): "Where a list was cut short, a one-word match is not treated as unique
and the person is asked." A provider that returns its best ten of twelve has shown the person one
carrier of "alpha"; the other two were never seen, so "exactly one visible thing" is not known.

The fact is the provider's `truncated` (true = cut, or may have been; absent = not cut). Three
providers cut and say so: planning (ten), neo4j (the fuzzy LIMIT), datahub (a full search page).
Only the ONE-WORD step reads it: a whole name binds on a cut list exactly as before.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from types import SimpleNamespace

import httpx
import pytest

from agent_fleet.ontology_service.instance_resolution import InstanceCandidate, decide

_LOT = "http://invincible-agent/cost#ProductionLot"
_PROGRAM = "http://invincible-agent/cost#Program"


def _c(iid, label, *, cls=_LOT, score=0.75, provider="prov"):
    return InstanceCandidate(instance_id=iid, class_uri=cls, label=label, score=score,
                             provider=provider)


_ALPHA = _c("PL-A", "Production Lot Alpha")
_ALPHA_SPARES = _c("PL-AS", "Production Lot Alpha Spares")
_OTHER = _c("PG-A", "Program Alpha One", cls=_PROGRAM)


def _decide(cands, ident="alpha", **kw):
    return decide(cands, identifier=ident, class_chains=None, **kw)


def _offered(d):
    return sorted(c["instance_id"] for c in d.provenance.get("instance_top_candidates") or [])


# --- 1. the pure table ---------------------------------------------------------------------

def test_one_hit_on_a_cut_list_asks_and_does_not_bind():
    d = _decide([_ALPHA], list_truncated=True)
    p = d.provenance
    assert p["instance_resolved"] is False and p["instance_match"] == "ambiguous_in_class"
    assert d.subject_uri == _LOT and d.confidence == 0.0
    assert p["instance_n"] == 1 and _offered(d) == ["PL-A"]
    assert p["instance_list_truncated"] is True
    assert "instance_id" not in p


def test_the_same_input_not_cut_binds_unique_word():
    for d in (_decide([_ALPHA]), _decide([_ALPHA], list_truncated=False)):
        assert d.provenance["instance_match"] == "unique_word"
        assert d.provenance["instance_id"] == "PL-A"
        assert "instance_list_truncated" not in d.provenance


def test_not_cut_is_byte_identical_to_the_call_without_the_argument():
    for cands in ([_ALPHA], [_ALPHA, _ALPHA_SPARES], [_ALPHA, _OTHER]):
        assert _decide(cands, list_truncated=False) == _decide(cands)


def test_several_in_one_class_and_mixed_asks_carry_the_flag_only_when_cut():
    same, mixed = [_ALPHA, _ALPHA_SPARES], [_ALPHA, _OTHER]
    for cands, kind in ((same, "ambiguous_in_class"), (mixed, "mixed")):
        cut = _decide(cands, list_truncated=True).provenance
        assert cut["instance_match"] == kind and cut["instance_list_truncated"] is True
        whole = _decide(cands).provenance
        assert whole["instance_match"] == kind and "instance_list_truncated" not in whole


def test_a_whole_name_on_a_cut_list_binds_as_before():
    cands = [_c("A", "Alpha", score=1.0), _ALPHA]
    d = _decide(cands, list_truncated=True)
    assert d.provenance["instance_resolved"] is True and d.provenance["instance_id"] == "A"
    assert "instance_list_truncated" not in d.provenance
    assert d == _decide(cands)


# --- 2. `_resolve_instance` through the provider's HTTP answer -----------------------------

URL_D, URL_FAR = "http://prov-d.invalid/resolve_instance", "http://prov-far.invalid/resolve_instance"
ROW_D = {"provider": "prov", "endpoint_url": URL_D, "timeout_s": 2.0, "domains": ["D"]}
ROW_FAR = {"provider": "far", "endpoint_url": URL_FAR, "timeout_s": 2.0, "domains": ["OTHER"]}


def _row(cand):
    return {"instance_id": cand.instance_id, "class_uri": cand.class_uri, "label": cand.label,
            "score": cand.score}


def _eo(monkeypatch):
    try:
        from agent_fleet.ontology_service import main
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"ontology_service not importable here ({type(exc).__name__}: {exc})")
    monkeypatch.setattr(main, "_held_domains_of", lambda u: frozenset(), raising=False)
    monkeypatch.setattr(main, "_relay_authorization", lambda: ("anonymous", {}))

    async def _no_chains(uris, *, caller):
        return {}, "unavailable"

    monkeypatch.setattr(main, "_read_class_chains", _no_chains)
    return main


REAL_ASYNC_CLIENT = httpx.AsyncClient


class _HttpxProxy:
    def __init__(self, handler):
        def factory(*a, timeout=None, **kw):
            return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), timeout=timeout)
        self.AsyncClient = factory

    def __getattr__(self, name):
        return getattr(httpx, name)


def _resolve_http(monkeypatch, answers, rows=(ROW_D,)):
    """answers: {url: json body}. Returns (subject, provenance)."""
    main = _eo(monkeypatch)
    monkeypatch.setattr(main, "httpx", _HttpxProxy(
        lambda request: httpx.Response(200, json=answers[str(request.url)])))
    monkeypatch.setattr(main, "_discover_instance_resolvers",
                        lambda *a, **k: main.MeshResult.answered(list(rows)))
    return asyncio.run(main._resolve_instance(
        "alpha", "cost of alpha", ["D"], user_email="one@example.org", entitled_domains=["D"]))


def _outcome_row(prov, provider="prov"):
    return next(o for o in prov["instance_provider_outcomes"] if o["provider"] == provider)


def test_a_provider_that_says_truncated_true_makes_the_one_word_an_ask(monkeypatch):
    subject, prov = _resolve_http(
        monkeypatch, {URL_D: {"candidates": [_row(_ALPHA)], "truncated": True}})
    assert subject == _LOT and prov["instance_resolved"] is False
    assert prov["instance_match"] == "ambiguous_in_class" and prov["instance_n"] == 1
    assert prov["instance_list_truncated"] is True
    assert [c["instance_id"] for c in prov["instance_top_candidates"]] == ["PL-A"]
    assert _outcome_row(prov)["truncated"] is True


@pytest.mark.parametrize("body", [
    {"candidates": [_row(_ALPHA)]},
    {"candidates": [_row(_ALPHA)], "truncated": False},
    {"candidates": [_row(_ALPHA)], "truncated": None},
])
def test_an_absent_or_false_field_is_not_cut(monkeypatch, body):
    subject, prov = _resolve_http(monkeypatch, {URL_D: body})
    assert subject == _LOT and prov["instance_match"] == "unique_word"
    assert prov["instance_id"] == "PL-A"
    assert "instance_list_truncated" not in prov and "truncated" not in _outcome_row(prov)


@pytest.mark.parametrize("value", ["true", "True", 1, "yes", [True]])
def test_only_the_boolean_true_counts_a_string_or_number_is_not_true(monkeypatch, value):
    subject, prov = _resolve_http(
        monkeypatch, {URL_D: {"candidates": [_row(_ALPHA)], "truncated": value}})
    assert prov["instance_match"] == "unique_word" and prov["instance_id"] == "PL-A"
    assert "truncated" not in _outcome_row(prov)


def test_only_a_demoted_provider_cut_leaves_the_in_domain_unique_word_bound(monkeypatch):
    subject, prov = _resolve_http(
        monkeypatch,
        {URL_D: {"candidates": [_row(_ALPHA)]},
         URL_FAR: {"candidates": [_row(_ALPHA_SPARES)], "truncated": True}},
        rows=(ROW_D, ROW_FAR))
    assert subject == _LOT and prov["instance_match"] == "unique_word"
    assert prov["instance_id"] == "PL-A" and "instance_list_truncated" not in prov
    assert _outcome_row(prov, "far")["truncated"] is True
    assert "truncated" not in _outcome_row(prov, "prov")


def test_a_demoted_cut_reaches_the_shadow_decision_only(monkeypatch):
    # Nothing in the asked domain; the demoted provider alone knows one carrier, on a cut list.
    # The shadow decision runs with the flag, so it does not call the lone carrier unique.
    seen = {}
    main = _eo(monkeypatch)
    real = main._ir_decide

    def spy(cands, **kw):
        seen.setdefault("calls", []).append((len(cands), kw.get("list_truncated")))
        return real(cands, **kw)

    monkeypatch.setattr(main, "_ir_decide", spy)
    _resolve_http(
        monkeypatch,
        {URL_D: {"candidates": []},
         URL_FAR: {"candidates": [_row(_ALPHA_SPARES)], "truncated": True}},
        rows=(ROW_D, ROW_FAR))
    assert seen["calls"] == [(0, False), (1, True)]


def test_in_process_provider_truncated_true_is_read_and_a_string_is_not(monkeypatch):
    main = _eo(monkeypatch)
    row = {"provider": main._SELF_RESOLVE_PROVIDER, "endpoint_url": "http://self.invalid",
           "timeout_s": 2.0, "domains": []}
    for value, want in ((True, True), ("true", False), (None, False), (False, False)):
        async def _answer(request, _v=value):
            return {"candidates": [_row(_ALPHA)], "truncated": _v}

        monkeypatch.setattr(main, "resolve_instance", _answer)
        out = asyncio.run(main._call_resolver(row, "alpha", "q", user_email="u", entitled_domains=[]))
        assert out.status == "ok" and out.truncated is want, value
        monkeypatch.setattr(main, "_discover_instance_resolvers",
                            lambda *a, **k: main.MeshResult.answered([row]))
        subject, prov = asyncio.run(main._resolve_instance(
            "alpha", "q", [], user_email="u", entitled_domains=[]))
        assert (prov["instance_match"] == "ambiguous_in_class") is want, value


def test_the_http_outcome_carries_the_field(monkeypatch):
    main = _eo(monkeypatch)
    monkeypatch.setattr(main, "httpx", _HttpxProxy(
        lambda request: httpx.Response(200, json={"candidates": [], "truncated": True})))
    out = asyncio.run(main._call_resolver(ROW_D, "alpha", "q", user_email="u", entitled_domains=[]))
    assert out.truncated is True
    assert main._ResolverOutcome(status="ok", candidates=[], provider="p", endpoint_url="u",
                                 elapsed_s=0.0).truncated is False


# --- 3. /fill_slots: the referent pass binds nothing on a cut list --------------------------

from iagent_pure.slot_disposition import ASK, decide_disposition  # noqa: E402

_DECL = [{"name": "lot", "type": "string", "required": True, "kind": "spoken-mandatory",
          "referent": _LOT}]


class _Out:
    def __init__(self, candidates, truncated):
        self.provider, self.candidates, self.truncated = "prov", candidates, truncated
        self.status, self.endpoint_url, self.elapsed_s = "ok", "http://stub", 0.01


def _fill(monkeypatch, visible, *, truncated, term="alpha"):
    main = _eo(monkeypatch)
    person = "one@example.org"
    monkeypatch.setattr(main, "_current_caller",
                        lambda: SimpleNamespace(authz_id=person, verified=True))
    monkeypatch.setattr(main, "_held_domains_of", lambda u: frozenset({"D"}), raising=False)
    monkeypatch.setattr(main, "_discover_instance_resolvers", lambda *a, **k: main.MeshResult.answered(
        [{"provider": "prov", "endpoint_url": "http://p", "timeout_s": None, "domains": ["D"]}]))

    async def _call(resolver, term, query, **caller):
        return _Out(list(visible), truncated)

    monkeypatch.setattr(main, "_call_resolver", _call)
    filled = SimpleNamespace(slots_json=json.dumps({"lot": term}), confidence=0.9, reasoning="stub")

    async def _fake(**kw):
        return filled

    monkeypatch.setattr(main.b, "FillVerbSlots", _fake)
    req = main.FillSlotsRequest(
        query="cost of alpha", verb_iri="mesh:x", declarations=json.dumps(_DECL),
        acting_domains=["D"], subject_uri="", user_email=person)
    return asyncio.run(main.fill_slots(req))


def test_fill_slots_one_candidate_of_the_referent_on_a_cut_list_is_not_bound(monkeypatch):
    r = _fill(monkeypatch, [_ALPHA], truncated=True)
    res = r.resolution["lot"]
    assert "lot" not in r.slots and res["instance_id"] is None
    assert res["outcome"] == "ambiguous_in_class" and res["list_truncated"] is True
    assert [c["instance_id"] for c in res["candidates"]] == ["PL-A"]
    assert r.refused
    d = decide_disposition(accepted=r.slots, declared=_DECL, resolution=r.resolution)
    assert d.action == ASK and d.reason == "ambiguous_in_class"


def test_fill_slots_a_cut_mixed_list_is_not_bound_by_the_referent_either(monkeypatch):
    # Not cut, this binds PL-A from the referent (test_one_word_of_a_label_names_a_lone_thing).
    r = _fill(monkeypatch, [_ALPHA, _OTHER], truncated=True)
    res = r.resolution["lot"]
    assert "lot" not in r.slots and res["instance_id"] is None
    assert res["outcome"] == "mixed" and res["list_truncated"] is True
    assert {c["instance_id"] for c in res["candidates"]} == {"PG-A", "PL-A"}


def test_fill_slots_not_cut_is_unchanged_and_carries_no_flag(monkeypatch):
    r = _fill(monkeypatch, [_ALPHA], truncated=False)
    res = r.resolution["lot"]
    assert r.slots.get("lot") and res["instance_id"] == "PL-A" and res["outcome"] == "unique_word"
    assert "list_truncated" not in res


# --- 4. the three providers that cut -------------------------------------------------------

def test_planning_reports_a_cut_over_ten_and_returns_the_same_ten(monkeypatch):
    from fastapi.testclient import TestClient
    from agent_fleet.planning_agent import main as engine

    def _store(n):
        sites = [SimpleNamespace(site_id=f"S{i:02d}", name=f"Alpha {i:02d}") for i in range(n)]
        state = SimpleNamespace(sites=sites)
        return SimpleNamespace(resolve=lambda _name: state)

    with TestClient(engine.app) as client:
        got = {}
        for n in (9, 10, 11, 14):
            monkeypatch.setattr(engine, "STORE", _store(n))
            body = client.post("/resolve_instance", json={"identifier": "alpha", "query": ""}).json()
            got[n] = body
    assert [got[n]["truncated"] for n in (9, 10, 11, 14)] == [False, False, True, True]
    assert [len(got[n]["candidates"]) for n in (9, 10, 11, 14)] == [9, 10, 10, 10]
    assert [c["instance_id"] for c in got[14]["candidates"]] == [f"S{i:02d}" for i in range(10)]


def _neo(monkeypatch, records):
    try:
        from agent_fleet.neo4j_expert import main as e
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"neo4j_expert not importable here ({type(exc).__name__}: {exc})")
    asked = {}

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def run(self, cypher, **params):
            asked.update(params)
            return list(records)

    fake = types.ModuleType("tools")
    fake.get_neo4j_driver = lambda: SimpleNamespace(session=lambda: _Session())
    monkeypatch.setitem(sys.modules, "tools", fake)
    out = asyncio.run(e.resolve_instance(e.ResolveInstanceRequest(identifier="alpha", query="")))
    return e, asked, out


def _fuzzy(i):
    return {"labels": ["Instance"], "props": {"iri": f"urn:eq:{i:02d}", "name": f"Alpha {i:02d}"},
            "score": 0.8, "match_kind": "fuzzy"}


_EXACT = {"labels": ["Instance"], "props": {"iri": "urn:eq:exact", "name": "Alpha"},
          "score": 1.0, "match_kind": "exact"}


def test_neo4j_asks_for_one_more_than_the_limit_and_reports_the_cut(monkeypatch):
    from agent_fleet.neo4j_expert import main as e0
    limit = e0._RESOLVE_INSTANCE_LIMIT
    results = {}
    for n in (limit - 1, limit, limit + 1):
        e, asked, out = _neo(monkeypatch, [_EXACT] + [_fuzzy(i) for i in range(n)])
        assert asked["limit"] == limit + 1
        results[n] = out
    assert [results[n].truncated for n in (limit - 1, limit, limit + 1)] == [False, False, True]
    # The extra fuzzy record is dropped: what comes back is what came back before the change.
    assert len(results[limit + 1].candidates) == limit + 1  # the exact hit + `limit` fuzzy
    ids = [c.instance_id for c in results[limit + 1].candidates]
    assert ids[0] == "urn:eq:exact" and f"urn:eq:{limit:02d}" not in ids
    assert ids[1:] == [f"urn:eq:{i:02d}" for i in range(limit)]


def test_neo4j_an_exact_hit_never_counts_toward_the_cut(monkeypatch):
    from agent_fleet.neo4j_expert import main as e0
    limit = e0._RESOLVE_INSTANCE_LIMIT
    _, _, out = _neo(monkeypatch, [_EXACT, _EXACT] + [_fuzzy(i) for i in range(limit)])
    assert out.truncated is False


def _datahub(monkeypatch, per_search):
    try:
        from agent_fleet.datahub_wrapper import main as d
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"datahub_wrapper not importable here ({type(exc).__name__}: {exc})")
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        results = [{"entity": {"urn": f"urn:li:dashboard:{i}", "type": "DASHBOARD",
                               "info": {"name": f"Alpha {i}"}}} for i in range(per_search)]
        return httpx.Response(200, json={"data": {"searchAcrossEntities": {"searchResults": results}}})

    monkeypatch.setattr(d, "httpx", _HttpxProxy(handler))
    out = asyncio.run(d.resolve_instance(d.ResolveInstanceRequest(identifier="alpha", query="")))
    return d, seen, out


def test_datahub_a_full_search_page_is_a_cut_one_short_of_it_is_not(monkeypatch):
    from agent_fleet.datahub_wrapper import main as d0
    page = d0._RESOLVE_INSTANCE_SEARCH_COUNT
    assert page == 10
    outs = {}
    for n in (page - 1, page, page + 1):
        d, seen, out = _datahub(monkeypatch, n)
        assert {s["variables"]["input"]["count"] for s in seen} == {page}
        outs[n] = out
    assert [outs[n].truncated for n in (page - 1, page, page + 1)] == [False, True, True]
    # Candidates are what they were: every result that cleared the floor, none dropped.
    assert [len(outs[n].candidates) for n in (page - 1, page, page + 1)] == [page - 1, page, page + 1]


def test_the_truncated_field_defaults_to_false_on_both_response_models():
    from agent_fleet.datahub_wrapper import main as d
    from agent_fleet.neo4j_expert import main as e
    assert d.ResolveInstanceResponse(candidates=[]).truncated is False
    assert e.ResolveInstanceResponse(candidates=[]).truncated is False


# --- the catalog marks its list cut when its floor drops a carrier of the word (#674) ----------

def _catalog_decide(monkeypatch, ident, names):
    """The catalog's own resolve_instance over a stubbed DataHub search, then the ontology
    service's decide on exactly what it returned (its candidates and its `truncated`)."""
    try:
        from agent_fleet.datahub_wrapper import main as d
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"datahub_wrapper not importable here ({type(exc).__name__}: {exc})")

    def handler(request):
        results = [{"entity": {"urn": f"urn:li:dataset:{i}", "type": "DATASET",
                               "properties": {"name": n}}} for i, n in enumerate(names)]
        return httpx.Response(200, json={"data": {"searchAcrossEntities": {"searchResults": results}}})

    monkeypatch.setattr(d, "httpx", _HttpxProxy(handler))
    out = asyncio.run(d.resolve_instance(d.ResolveInstanceRequest(identifier=ident, query="")))
    cands = [InstanceCandidate(instance_id=c.instance_id, class_uri=c.class_uri, label=c.label,
                               score=c.score, provider="datahub") for c in out.candidates]
    return out, decide(cands, identifier=ident, class_chains=None, list_truncated=out.truncated)


def test_catalog_floor_drop_of_a_carrier_marks_the_list_cut_and_the_word_asks(monkeypatch):
    out, dec = _catalog_decide(monkeypatch, "revenue", ["Q3 Revenue", "Revenue Forecast"])
    assert [c.label for c in out.candidates] == ["Q3 Revenue"]
    assert out.truncated is True
    assert dec.provenance["instance_resolved"] is False
    assert dec.provenance["instance_match"] != "unique_word"
    assert dec.provenance["instance_list_truncated"] is True


def test_catalog_control_both_carriers_returned_is_not_cut_and_asks_ambiguous(monkeypatch):
    out, dec = _catalog_decide(monkeypatch, "revenue", ["Q3 Revenue", "Net Revenue"])
    assert len(out.candidates) == 2 and out.truncated is False
    assert dec.provenance["instance_match"] == "ambiguous_in_class"
    assert "instance_list_truncated" not in dec.provenance


def test_catalog_a_descriptor_word_with_two_dropped_carriers_asks(monkeypatch):
    out, dec = _catalog_decide(monkeypatch, "pipeline", ["Sales Pipeline", "Hiring Pipeline"])
    assert out.truncated is True
    assert dec.provenance["instance_resolved"] is False
    assert dec.provenance["instance_match"] != "unique_word"


def test_catalog_control_an_unrelated_dropped_hit_leaves_the_list_whole(monkeypatch):
    out, dec = _catalog_decide(monkeypatch, "revenue", ["Q3 Revenue", "Reserve Ledger"])
    assert [c.label for c in out.candidates] == ["Q3 Revenue"]
    assert out.truncated is False
    assert dec.provenance["instance_match"] == "unique_word"
    assert dec.provenance["instance_label"] == "Q3 Revenue"


def test_carries_whole_word():
    from agent_fleet.datahub_wrapper.instance_match import carries_whole_word as f
    assert f("revenue", "Revenue Forecast") is True
    assert f("revenue", "Revenue") is False  # a one-word label has no words
    assert f("REVENUE", "q3 revenue") is True
    assert f("  revenue ", "Q3 Revenue") is True
    assert f("pipeline", "Sales-Pipeline Review") is False
    assert f("sales-pipeline", "Sales-Pipeline Review") is True
    assert f("sales pipeline", "Sales Pipeline") is False
    assert f("sales pipeline", "anything") is False
    assert f("", "Revenue Forecast") is False
    assert f("revenue", "Revenues") is False


def test_catalog_a_kept_exact_label_is_not_demoted_by_a_dropped_carrier(monkeypatch):
    out, dec = _catalog_decide(monkeypatch, "revenue", ["Revenue", "Revenue Forecast"])
    assert [c.label for c in out.candidates] == ["Revenue"]
    assert out.truncated is True
    assert dec.provenance["instance_resolved"] is True
    assert dec.provenance["instance_id"] == "urn:li:dataset:0"
    assert dec.provenance["instance_match"] != "unique_word"


def test_fill_slots_binds_the_exact_label_when_the_list_is_marked_cut(monkeypatch):
    exact = _c("PL-R", "Revenue", score=1.0)
    r = _fill(monkeypatch, [exact], truncated=True, term="revenue")
    res = r.resolution["lot"]
    assert r.slots.get("lot") and res["instance_id"] == "PL-R"
    assert res["outcome"] != "ambiguous_in_class"


_AGREEMENT_PAIRS = [
    ("revenue", "Revenue-Forecast"), ("revenue", "Revenue, Q3"), ("revenue", "Revenue_Forecast Plan"),
    ("revenue", "Q3 Revenue"), ("revenue", "Revenue Forecast"), ("revenue", "Revenue"),
    ("revenue", "REVENUE forecast"), ("Revenue", "Q3 revenue"), ("Revenue", "Revenue"),
    ("pipeline", "Sales-Pipeline Review"), ("sales-pipeline", "Sales-Pipeline Review"),
    ("sales_pipeline", "Sales-Pipeline Review"), ("sales pipeline", "Sales Pipeline Review"),
    ("", "Revenue Forecast"), ("revenue", ""),
    ("revenue", "Revenue:"), ("revenue", "(Revenue) Plan"), ("revenue", "Revenue's Plan"),
    ("revenue", "Q3 Revenue."), ("revenue", "Q3 Revenue\u2019s Plan"), ("revenue,", "Q3 Revenue"),
    ("'s", "Q3 's Plan"), ("...", "Q3 ... Plan"), ("q3.1", "Plan q3.1"), ("revenue", "Revenues Plan"),
]


def test_carries_whole_word_agrees_with_the_rules_word_test():
    from agent_fleet.datahub_wrapper.instance_match import carries_whole_word
    from agent_fleet.ontology_service.instance_resolution import _label_words, _word_form
    differ = []
    for ident, label in _AGREEMENT_PAIRS:
        stripped = ident.strip()
        rule = bool(stripped) and not any(ch.isspace() for ch in stripped) \
            and bool(_word_form(ident)) and _word_form(ident) in _label_words(label)
        mine = carries_whole_word(ident, label)
        if rule:
            assert mine, (ident, label)
        if rule != mine:
            differ.append((ident, label, rule, mine))
    assert differ == [], differ
