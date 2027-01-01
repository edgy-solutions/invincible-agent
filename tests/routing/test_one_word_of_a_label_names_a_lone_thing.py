"""One whole word of a label names a thing when exactly one visible thing carries it.

RULED 2026-12-03 (the architect, via Chris): "A whole word from a label matches when it picks out
exactly one visible thing, so "alpha" should match a lone "Production Lot Alpha". Write the
follow-up's tests: matches when unique, asks when two, never matches what the person can't see."

UNIQUENESS IS A PROPERTY OF THE SET, so it is asserted on `decide` (which sees every candidate the
providers returned for this person) and on `_resolve_instance` (which scopes them first), never on
`passes_candidate_specificity`, which sees one candidate and keeps every refusal it has.
"""
from __future__ import annotations

import asyncio

import pytest

from agent_fleet.ontology_service.instance_resolution import InstanceCandidate, decide

_LOT = "http://invincible-agent/cost#ProductionLot"
_PROGRAM = "http://invincible-agent/cost#Program"


def _c(iid, label, *, cls=_LOT, score=0.75, provider="prov"):
    return InstanceCandidate(instance_id=iid, class_uri=cls, label=label, score=score,
                             provider=provider)


_ALPHA = _c("PL-A", "Production Lot Alpha")
_BETA = _c("PL-B", "Production Lot Beta")
_ALPHA_SPARES = _c("PL-AS", "Production Lot Alpha Spares")


def _decide(cands, ident):
    return decide(cands, identifier=ident, class_chains=None)


def _resolved_to(d):
    return d.provenance.get("instance_id") if d.provenance["instance_resolved"] else None


def _offered(d):
    return sorted(c["instance_id"] for c in d.provenance.get("instance_top_candidates") or [])


# --- 1. matches when unique ---------------------------------------------------------------

@pytest.mark.parametrize("ident", ["alpha", "Alpha", " ALPHA "])
def test_a_word_one_thing_carries_names_it(ident):
    d = _decide([_ALPHA], ident)
    assert _resolved_to(d) == "PL-A"
    assert d.subject_uri == _LOT


def test_things_without_the_word_do_not_make_it_ambiguous():
    # The neighbour has the HIGHER score: the word decides, not the score.
    d = _decide([_c("PL-B", "Production Lot Beta", score=0.9), _ALPHA], "alpha")
    assert _resolved_to(d) == "PL-A"


def test_the_same_thing_seen_twice_is_one_thing():
    # The fan-out asks more than one term, so one instance can arrive twice.
    d = _decide([_ALPHA, _c("PL-A", "Production Lot Alpha", score=0.8)], "alpha")
    assert _resolved_to(d) == "PL-A"


def test_a_match_on_one_word_is_not_called_exact():
    # A later rule may act on `exact` without asking the model; one word is weaker evidence.
    d = _decide([_c("PL-A", "Production Lot Alpha", score=0.95)], "alpha")
    assert _resolved_to(d) == "PL-A"
    assert d.provenance["instance_match"] != "exact"


# --- 2. asks when two ---------------------------------------------------------------------

@pytest.mark.parametrize("second", [0.75, 0.72, 0.9])
def test_two_things_with_the_word_ask_whatever_their_scores(second):
    d = _decide([_ALPHA, _c("PL-AS", "Production Lot Alpha Spares", score=second)], "alpha")
    assert _resolved_to(d) is None
    assert _offered(d) == ["PL-A", "PL-AS"]


def test_a_second_thing_below_the_score_floor_still_counts():
    # "Exactly one visible thing" is about what the person can see, not about what scored well.
    d = _decide([_ALPHA, _c("PL-AS", "Production Lot Alpha Spares", score=0.55)], "alpha")
    assert _resolved_to(d) is None
    assert _offered(d) == ["PL-A", "PL-AS"]


def test_two_things_of_two_classes_ask():
    d = _decide([_ALPHA, _c("PG-A", "Program Alpha One", cls=_PROGRAM)], "alpha")
    assert _resolved_to(d) is None
    assert _offered(d) == ["PG-A", "PL-A"]


def test_a_whole_name_still_wins_over_one_word_of_another():
    # Unchanged by the ruling: a thing CALLED Alpha is named by "alpha"; nothing is asked.
    d = _decide([_c("A", "Alpha", score=1.0), _ALPHA], "alpha")
    assert _resolved_to(d) == "A"


# --- 3. what is not a whole word of a label ------------------------------------------------

@pytest.mark.parametrize("ident", ["alph", "alphas", "pha"])
def test_part_of_a_word_names_nothing(ident):
    assert _resolved_to(_decide([_ALPHA], ident)) is None


@pytest.mark.parametrize("ident", ["lot", "production", "production lot"])
def test_the_kind_word_names_nothing_even_when_the_thing_is_alone(ident):
    # "lot" says what kind of thing, not which one.
    assert _resolved_to(_decide([_ALPHA], ident)) is None


@pytest.mark.parametrize("ident", ["cage", "publog"])
def test_a_segment_of_a_catalog_id_is_not_a_word_of_a_label(ident):
    # The three defects the gate was built for. `p_cage` is ONE word: only whitespace splits a
    # label into words, or the separator rule would bring `cage` -> `p_cage` back.
    table = _c("urn:li:dataset:(x,publog-lake/publog/p_cage,PROD)", "p_cage",
               cls="http://invincible-agent/data#Table", score=0.85)
    assert _resolved_to(_decide([table], ident)) is None


def test_a_longer_phrase_does_not_match_one_word_it_shares():
    # RULED 2026-11-26, not superseded: "Fleet Readiness does not match a candidate named
    # Readiness." The new rule is for a person who gives LESS than the label, not more.
    readiness = _c("urn:x:readiness", "Readiness", cls="http://invincible-agent/x#Metric",
                   score=0.9)
    crew = _c("urn:x:crew", "Crew Readiness", cls="http://invincible-agent/x#Metric", score=0.9)
    assert _resolved_to(_decide([readiness], "Fleet Readiness")) is None
    assert _resolved_to(_decide([crew], "Fleet Readiness")) is None


# --- 4. never matches what the person can't see --------------------------------------------
# Through the real `_resolve_instance`. The double answers as a provider does: it returns only
# what THIS caller may see, and records who it was asked for.

class _Outcome:
    def __init__(self, provider, candidates):
        self.provider, self.candidates = provider, candidates
        self.status, self.endpoint_url, self.elapsed_s = "ok", "http://stub", 0.01


_SEES = {"both@example.org": [_ALPHA, _ALPHA_SPARES], "one@example.org": [_ALPHA],
         "none@example.org": []}


def _resolve(monkeypatch, person, *, providers=None):
    try:
        from agent_fleet.ontology_service import main
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"ontology_service not importable here ({type(exc).__name__}: {exc})")
    providers = providers or {"prov": (["D"], _SEES)}
    asked_for = []
    monkeypatch.setattr(main, "_held_domains_of", lambda u: frozenset(), raising=False)
    monkeypatch.setattr(main, "_discover_instance_resolvers", lambda *a, **k: main.MeshResult.answered(
        [{"provider": p, "endpoint_url": "http://p", "timeout_s": None, "domains": doms}
         for p, (doms, _) in providers.items()]))

    async def _call(resolver, term, query, **caller):
        asked_for.append(caller.get("user_email"))
        return _Outcome(resolver["provider"], list(providers[resolver["provider"]][1][person]))

    async def _no_chains(uris, *, caller):
        return {}, "unavailable"

    monkeypatch.setattr(main, "_call_resolver", _call)
    monkeypatch.setattr(main, "_read_class_chains", _no_chains)
    subject, prov = asyncio.run(main._resolve_instance(
        "alpha", "cost of alpha", ["D"], user_email=person, entitled_domains=["D"]))
    assert asked_for and set(asked_for) == {person}
    return subject, prov


def test_the_person_who_sees_one_is_answered_and_the_one_who_sees_two_is_asked(monkeypatch):
    subject, prov = _resolve(monkeypatch, "one@example.org")
    assert (subject, prov["instance_resolved"], prov.get("instance_id")) == (_LOT, True, "PL-A")
    # Nothing about the thing they cannot see reaches the record, not even as a count.
    assert "PL-AS" not in repr(prov) and "Spares" not in repr(prov)
    _, prov = _resolve(monkeypatch, "both@example.org")
    assert prov["instance_resolved"] is False
    assert sorted(c["instance_id"] for c in prov["instance_top_candidates"]) == ["PL-A", "PL-AS"]


def test_the_person_who_sees_none_gets_nothing(monkeypatch):
    subject, prov = _resolve(monkeypatch, "none@example.org")
    assert subject is None and prov["instance_resolved"] is False
    assert "PL-A" not in repr(prov)


def test_a_lone_thing_outside_the_asked_domains_is_not_matched(monkeypatch):
    other = {"one@example.org": [_ALPHA]}
    subject, prov = _resolve(monkeypatch, "one@example.org", providers={"prov": (["OTHER"], other)})
    assert subject is None and prov["instance_resolved"] is False
    assert "PL-A" not in repr(prov)
    assert not prov.get("instance_resolves_out_of_domain")  # the directory names no held domain


def test_a_thing_outside_the_asked_domains_does_not_make_the_visible_one_ambiguous(monkeypatch):
    here, there = {"one@example.org": [_ALPHA]}, {"one@example.org": [_ALPHA_SPARES]}
    subject, prov = _resolve(monkeypatch, "one@example.org",
                             providers={"prov": (["D"], here), "far": (["OTHER"], there)})
    assert subject == _LOT and prov.get("instance_id") == "PL-A"
    assert "PL-AS" not in repr(prov)


# --- 5. an abbreviation of a kind word is not a name ---------------------------------------
# RULED 2026-12-03: "CA 1.1" stays refused. An abbreviation of a kind word matches only when that
# kind's declaration lists it as an alias; nothing ships knowing "CA".

_CA = "http://invincible-agent/cost#ControlAccount"
_CA_11 = _c("CA-11", "Control Account 1.1", cls=_CA, score=0.9)


@pytest.mark.parametrize("ident", ["CA 1.1", "CA", "ca"])
def test_an_abbreviation_of_the_kind_word_stays_refused_against_a_lone_thing(ident):
    d = _decide([_CA_11], ident)
    assert _resolved_to(d) is None
    assert d.provenance["instance_match"] == "not_specific"


def test_the_kind_word_spelled_out_with_its_number_is_still_a_name():
    # The contrast that makes the refusal above about the abbreviation and nothing else.
    assert _resolved_to(_decide([_CA_11], "control account 1.1")) == "CA-11"


# --- 6. through /fill_slots: a unique_word outcome binds, two hits ask ------------------------

import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from iagent_pure.slot_disposition import ASK, ROUTE, ask_card, decide_disposition  # noqa: E402

_DECL = [{"name": "lot", "type": "string", "required": True, "kind": "spoken-mandatory",
          "referent": _LOT}]


def _fill(monkeypatch, visible, *, decl=None):
    try:
        from agent_fleet.ontology_service import main
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"ontology_service not importable here ({type(exc).__name__}: {exc})")
    person = "one@example.org"
    monkeypatch.setattr(main, "_current_caller",
                        lambda: SimpleNamespace(authz_id=person, verified=True))
    monkeypatch.setattr(main, "_held_domains_of", lambda u: frozenset({"D"}), raising=False)
    monkeypatch.setattr(main, "_discover_instance_resolvers", lambda *a, **k: main.MeshResult.answered(
        [{"provider": "prov", "endpoint_url": "http://p", "timeout_s": None, "domains": ["D"]}]))

    async def _call(resolver, term, query, **caller):
        return _Outcome("prov", list(visible))

    async def _no_chains(uris, *, caller):
        return {}, "unavailable"

    monkeypatch.setattr(main, "_call_resolver", _call)
    monkeypatch.setattr(main, "_read_class_chains", _no_chains)
    filled = SimpleNamespace(slots_json=json.dumps({"lot": "alpha"}), confidence=0.9, reasoning="stub")

    async def _fake(**kw):
        return filled

    monkeypatch.setattr(main.b, "FillVerbSlots", _fake)
    req = main.FillSlotsRequest(
        query="cost of alpha", verb_iri="mesh:x", declarations=json.dumps(decl or _DECL),
        acting_domains=["D"], subject_uri="", user_email=person)
    return asyncio.run(main.fill_slots(req))


def test_fill_slots_binds_a_lone_word_and_records_unique_word_not_exact(monkeypatch):
    r = _fill(monkeypatch, [_ALPHA])
    res = r.resolution["lot"]
    assert r.slots.get("lot") and res["instance_id"] == "PL-A", (r.slots, r.refused, res)
    assert res["outcome"] == "unique_word"
    # A bound slot is not asked about: the disposition routes.
    assert decide_disposition(accepted=r.slots, declared=_DECL, resolution=r.resolution).action == ROUTE


def test_fill_slots_does_not_bind_two_words_in_one_class_and_offers_both(monkeypatch):
    r = _fill(monkeypatch, [_ALPHA, _ALPHA_SPARES])
    res = r.resolution["lot"]
    assert "lot" not in r.slots and res["instance_id"] is None
    assert res["outcome"] == "ambiguous_in_class"
    assert {c["instance_id"] for c in res["candidates"]} == {"PL-A", "PL-AS"}
    # PINS TODAY'S BEHAVIOUR, NOT A RULING: `ambiguous_in_class` is not in ASK_WITH_CANDIDATES, so
    # the ask is built by the option ladder, not from these candidates (true of the 2026-10-15
    # tie too). It must still be an ask, and the card must still build (no ValueError).
    d = decide_disposition(accepted=r.slots, declared=_DECL, resolution=r.resolution)
    assert d.action == ASK and d.reason == "ambiguous_in_class"
    assert ask_card(d, verb_iri="mesh:x", sub_query="q", accepted=r.slots)["free_text_reason"]


def test_fill_slots_two_words_of_two_classes_decide_does_not_bind_but_the_referent_may(monkeypatch):
    # Candidates are deliberately unscoped on this path (menu source), so the Program hit counts
    # and `decide` returns `mixed`: the word step binds nothing. The slot's referent is
    # ProductionLot, and the existing referent pass (main.py, "a cross-class tie the scorers
    # could not break") then binds the one candidate of that class, leaving `outcome` as `mixed`.
    # That is today's behaviour for any cross-class tie, pinned here, not a ruling of this change.
    other = _c("PG-A", "Program Alpha One", cls=_PROGRAM)
    r = _fill(monkeypatch, [_ALPHA, other])
    res = r.resolution["lot"]
    assert res["outcome"] == "mixed"
    assert {c["instance_id"] for c in res["candidates"]} == {"PG-A", "PL-A"}
    assert r.slots.get("lot") == "PL-A"


# --- 7. a number names a thing only through the per-candidate gate -------------------------

_KIT = _c("PN-1", "Seal kit for PN-8802", cls="http://invincible-agent/x#Part")
_LOT9 = _c("PL-9", "Production Lot 9")


def test_a_number_cited_in_another_things_label_is_not_a_name():
    d = _decide([_KIT], "PN-8802")
    assert _resolved_to(d) is None
    assert d.provenance["instance_match"] == "not_specific"


def test_a_number_that_is_one_word_of_a_lone_label_is_not_unique_word():
    assert _decide([_LOT9], "9").provenance["instance_match"] != "unique_word"


@pytest.mark.parametrize("cands,ident", [([_KIT], "PN-8802"), ([_LOT9], "9")])
def test_the_number_outcome_is_the_one_before_the_word_step(monkeypatch, cands, ident):
    # Same assertion with the word step disabled: the outcome is the pre-change one.
    from agent_fleet.ontology_service import instance_resolution as ir
    now = _decide(cands, ident).provenance["instance_match"]
    monkeypatch.setattr(ir, "_one_word_decision", lambda *a, **k: None)
    assert _decide(cands, ident).provenance["instance_match"] == now


def test_the_digit_line_removes_only_numbers():
    assert _resolved_to(_decide([_KIT], "kit")) == "PN-1"


def test_a_lone_word_of_the_wrong_kind_is_wrong_class_not_unique_word(monkeypatch):
    # unique_word is not exempt from the slot's type check.
    r = _fill(monkeypatch, [_c("PG-A", "Program Alpha One", cls=_PROGRAM)])
    assert "lot" not in r.slots
    assert r.resolution["lot"]["outcome"] == "wrong_class"


# --- 7. punctuation and the whitespace guard (#674 review) ----------------------------------

_Q3 = _c("PL-Q3", "Q3 Revenue")
_RF = _c("PL-RC", "Revenue, Q3")


def test_a_comma_after_the_word_is_still_the_word_so_two_carriers_ask():
    d = _decide([_Q3, _RF], "revenue")
    assert d.provenance["instance_match"] == "ambiguous_in_class"
    assert _offered(d) == ["PL-Q3", "PL-RC"]


def test_a_plural_is_a_different_word_so_the_lone_carrier_binds():
    d = _decide([_Q3, _c("PL-RP", "Revenues Plan")], "revenue")
    assert d.provenance["instance_match"] == "unique_word" and _resolved_to(d) == "PL-Q3"


@pytest.mark.parametrize("ident", ["'s", "...", "—", "q3,", "lot,", "production,"])
def test_a_trimmed_to_nothing_digit_or_kind_identifier_never_binds_unique_word(ident):
    cands = [_c("PL-Q", "Q3 Revenue"), _c("PL-L", "Lot Q3 Plan"), _c("PL-S", "A 's Plan")]
    d = _decide(cands, ident)
    assert d.provenance.get("instance_match") != "unique_word"
    assert not d.provenance["instance_resolved"] or d.provenance["instance_match"] != "unique_word"


def test_a_multi_word_identifier_never_takes_the_one_word_step():
    # The whitespace guard: "sales pipeline" against a label whose word is "sales-pipeline".
    cands = [_c("PL-SP", "Sales-Pipeline Review")]
    d = _decide(cands, "sales pipeline")
    assert d.provenance.get("instance_match") != "unique_word"


def test_a_unique_word_bind_carries_the_declared_confidence():
    from agent_fleet.ontology_service.instance_resolution import UNIQUE_WORD_CONFIDENCE
    assert UNIQUE_WORD_CONFIDENCE == 0.8
    d = _decide([_ALPHA], "alpha")
    assert d.provenance["instance_match"] == "unique_word" and d.confidence == 0.8


def test_the_same_instance_returned_twice_counts_once_two_ids_ask():
    twice = [_ALPHA, _c("PL-A", "Production Lot Alpha", provider="other")]
    d = _decide(twice, "alpha")
    assert d.provenance["instance_match"] == "unique_word" and _resolved_to(d) == "PL-A"
    two = [_ALPHA, _c("PL-A2", "Production Lot Alpha Two")]
    assert _decide(two, "alpha").provenance["instance_match"] == "ambiguous_in_class"
