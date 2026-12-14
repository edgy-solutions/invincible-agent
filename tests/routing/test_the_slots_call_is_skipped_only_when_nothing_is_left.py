"""The slots model call is skipped only when it can add nothing (order of 2026-12-13, item 6).

Two halves:

* THE REPLAY. `tests/fixtures/recorded_slot_calls/calls.jsonl` holds every distinct slots call of
  five recorded runs of the 563-question baseline (2026-11-17, 1806 calls, 503 distinct): the
  question, the names the intent and subject steps heard, the thing the subject step settled, and
  what the model returned. A call the rule skips must have returned nothing the skip does not
  give, and no phrase the resolver then refused (that phrase is a line of the answer's account).
  `declarations.json` is each verb's declarations as the engines derive them today, frozen so the
  replay reads no engine; a verb with no entry there (canvas verbs) is never skipped here.
* THE CASES. One question per guard, each with a slot the model is needed for. Each must go to
  the model. They are the test that a needed slot is never skipped, written so that loosening any
  one guard fails at least one of them.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_fleet.ontology_service.nothing_left import Settled, nothing_left

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "recorded_slot_calls"
CALLS = [json.loads(line) for line in (FIX / "calls.jsonl").read_text(encoding="utf-8").splitlines()
         if line.strip()]
DECLARATIONS = json.loads((FIX / "declarations.json").read_text(encoding="utf-8"))


def _settled(row) -> Settled | None:
    s = row["settled"]
    return None if s is None else Settled(id=s["id"], label=s["label"], class_uri=s["class"])


def _verdict(row):
    return nothing_left(row["question"], row["verb"], DECLARATIONS[row["verb"]],
                        row["heard"], _settled(row))


def _same_thing(value, row) -> bool:
    s = row["settled"]
    if s is None:
        return False
    v = str(value).strip().casefold()
    return v in {s["id"].casefold(), s["label"].casefold()} or any(
        v == str(h).strip().casefold() for h in row["heard"])


REPLAYED = [r for r in CALLS if r["verb"] in DECLARATIONS]


def test_the_fixture_is_what_the_docstring_says():
    assert len(CALLS) == 503
    assert sum(r["seen"] for r in CALLS) == 1806
    assert len(REPLAYED) == 448


def test_no_recorded_call_the_rule_skips_returned_anything_the_skip_does_not_give():
    lost = []
    for row in REPLAYED:
        v = _verdict(row)
        if not v.skip:
            continue
        if row["model_refused"]:
            lost.append((row["question"], "refused", row["model_refused"]))
        for slot, value in row["model_slots"].items():
            if slot in v.slots and _same_thing(value, row):
                continue
            lost.append((row["question"], slot, value))
    assert lost == []


def test_a_skip_gives_nothing_the_model_did_not():
    """The other direction: the skip never fills a slot the model left empty."""
    added = []
    for row in REPLAYED:
        v = _verdict(row)
        for slot in v.slots if v.skip else ():
            if slot not in row["model_slots"]:
                added.append((row["question"], slot))
    assert added == []


def test_the_rule_skips_some_recorded_calls():
    """A rule that never skips passes the replay. These are the counts at the rule as written;
    a change that lowers them is a choice to state, not a drift to absorb."""
    skipped = [r for r in REPLAYED if _verdict(r).skip]
    assert len(skipped) == 20
    assert sum(r["seen"] for r in skipped) == 85
    filled = [r for r in skipped if _verdict(r).slots]
    assert len(filled) == 14


# ── the cases: a slot is needed, so the model is asked ─────────────────────────────────────

LOT = "http://invincible-agent/cost#ProductionLot"
PROGRAM = "http://invincible-agent/fin#Program"
LOT_6 = Settled(id="6", label="Lot 6", class_uri=LOT)
MERIDIAN = Settled(id="NP-MERIDIAN", label="Notional Program Meridian", class_uri=PROGRAM)

ONE_LOT = [{"name": "lot", "kind": "spoken-mandatory", "type": "integer", "required": True,
            "referent": LOT}]
LOT_AND_CATEGORY = ONE_LOT + [{"name": "category", "kind": "spoken-optional", "type": "string",
                               "values": ["labor", "material", "other_direct"]}]
ONE_PROGRAM_AND_PERIOD = [
    {"name": "program", "kind": "spoken-mandatory", "type": "string", "required": True,
     "referent": PROGRAM},
    {"name": "period", "kind": "spoken-optional", "type": "string"}]
TWO_REFERENTS = ONE_LOT + [{"name": "prior_lot", "kind": "spoken-optional", "type": "integer",
                            "referent": LOT}]

NEEDED = [
    # (why the model is needed, question, verb, declarations, heard, settled)
    ("a declared value", "show the labor composition for lot 6 material",
     "mesh:costLaborComposition", LOT_AND_CATEGORY, ["lot 6"], LOT_6),
    ("a declared value that is also a word of the verb", "show the labor composition for lot 6",
     "mesh:costLaborComposition", LOT_AND_CATEGORY, ["lot 6"], LOT_6),
    ("a period word", "what is the burn rate on NP-MERIDIAN last quarter",
     "mesh:finBurnRate", ONE_PROGRAM_AND_PERIOD, ["NP-MERIDIAN"], MERIDIAN),
    ("a period word that is in the verb's name", "failure trend for this platform by month",
     "mesh:failureTrendForThisPlatformByMonth", ONE_PROGRAM_AND_PERIOD, [], None),
    ("a negation, even one in the verb's name", "find the parts not inspected",
     "mesh:findPartsNotInspected", ONE_LOT, [], None),
    ("a number that is not the settled thing", "show the labor composition for lot 6 against 5",
     "mesh:costLaborComposition", ONE_LOT, ["lot 6"], LOT_6),
    ("a word with a digit is never the verb's", "show the cost lot5 review",
     "mesh:costLot5Review", ONE_LOT, [], None),
    ("a word the verb does not own", "how concentrated is purchasing on lot 4",
     "mesh:costSupplierConcentration", ONE_LOT, ["lot 4"],
     Settled(id="4", label="Lot 4", class_uri=LOT)),
    ("a second name heard", "compare lot 6 with lot 5",
     "mesh:costLaborComposition", ONE_LOT, ["lot 6", "lot 5"], LOT_6),
    ("a second name whose words are all accounted for", "what is the burn rate on Meridian",
     "mesh:finBurnRate", ONE_PROGRAM_AND_PERIOD, ["NP-MERIDIAN", "Meridian"], MERIDIAN),
    ("a name heard and not settled", "show the load on Site A",
     "mesh:planSiteLoad", ONE_LOT, ["Site A"], None),
    ("two slots could take the settled thing", "show the labor composition for lot 6",
     "mesh:costLaborComposition", TWO_REFERENTS, ["lot 6"], LOT_6),
    ("the settled thing is not of the slot's class", "what is the burn rate on lot 6",
     "mesh:finBurnRate", ONE_PROGRAM_AND_PERIOD, ["lot 6"], LOT_6),
    ("the one slot narrows", "show the labor composition for lot 6",
     "mesh:costLaborComposition", [dict(ONE_LOT[0], narrowed_by=["program"])], ["lot 6"], LOT_6),
    ("the one slot is a list", "show the labor composition for lot 6",
     "mesh:costLaborComposition", [dict(ONE_LOT[0], type="list[integer]")], ["lot 6"], LOT_6),
]


@pytest.mark.parametrize("why,question,verb,decls,heard,settled", NEEDED,
                         ids=[n[0] for n in NEEDED])
def test_a_needed_slot_is_never_skipped(why, question, verb, decls, heard, settled):
    assert nothing_left(question, verb, decls, heard, settled).skip is False


SKIPPED = [
    ("the settled lot fills the one lot slot", "show the labor composition for lot 6",
     "mesh:costLaborComposition", ONE_LOT, ["lot 6"], LOT_6, {"lot": "lot 6"}),
    ("its id and label are one thing", "what is the burn rate on NP-MERIDIAN",
     "mesh:finBurnRate", ONE_PROGRAM_AND_PERIOD,
     ["NP-MERIDIAN", "Notional Program Meridian"], MERIDIAN, {"program": "NP-MERIDIAN"}),
    ("a descendant class fills its parent's slot", "what is the burn rate on NP-MERIDIAN",
     "mesh:finBurnRate", ONE_PROGRAM_AND_PERIOD, ["NP-MERIDIAN"],
     Settled(id="NP-MERIDIAN", label="", class_uri="http://x/fin#SubProgram",
             class_chain=("http://x/fin#SubProgram", PROGRAM)), {"program": "NP-MERIDIAN"}),
    ("nothing named, nothing left", "show me the breakdown",
     "mesh:costCategoryBreakdown", ONE_LOT, [], None, {}),
]


@pytest.mark.parametrize("why,question,verb,decls,heard,settled,slots", SKIPPED,
                         ids=[s[0] for s in SKIPPED])
def test_the_skip_gives_what_the_model_would(why, question, verb, decls, heard, settled, slots):
    v = nothing_left(question, verb, decls, heard, settled)
    assert v.skip is True, v
    assert dict(v.slots) == slots


def test_the_filler_list_is_stated_and_takes_no_guarded_word():
    """A word added to FILLER stops sending its questions to the model, so the list is held
    exactly: widening it is a choice to state here, with the replay rerun."""
    from agent_fleet.ontology_service import nothing_left as rule
    assert rule.FILLER == frozenset("""
        a an the of on for in at to by with from and or is are was were be what which who how
        show me give list tell get find display see view i we you my our please can could would
        do does did it its this that these those about into as""".split())
    assert not rule.FILLER & (rule.PERIOD | rule.NEGATION)


def test_a_verb_with_no_spoken_slot_is_left_to_the_route():
    v = nothing_left("show me the breakdown", "mesh:x",
                     [{"name": "state", "kind": "handle"}], [], None)
    assert v.skip is False and v.why == "no spoken slot"
