"""No two actions offered together claim the same phrasing (the architect, 2026-12-16).

"Shared claimed phrasing between co-offered actions becomes a hard static CI rule; write it as a
check that fails the build, test it on the current palette, and list the pairs it flags."

WHAT IS CO-OFFERED IS DERIVED, NEVER LISTED. `scripts/offered_palette.py` reads every registration
in the tree (the same population `iagent_pure.registration_sites` reads) and the ontology, and
`iagent_pure.offered_together` applies `/find_compatible_verbs`'s three legs and its domain filter.
Over the palette on 2026-12-16 the derivation reproduced the action qualifier's stage-1 map,
which was read from the stores, exactly: 76 actions, 573 co-offered pairs, none extra and none
missing.

THE CURRENT PALETTE FAILS THE RULE ON FIVE PAIRS, AND THEY ARE LISTED BY NAME. Their fixes are
declaration changes, which come after the take, so `_KNOWN` names each pair with the exact
phrasings it shares today. It is guarded both ways: a pair that stops sharing a phrasing, or stops
being co-offered, reds as stale, and so does a listed phrasing it no longer shares. A NEW shared
phrasing reds, even on a listed pair. The list only shrinks.

THE LIST IS DATED (the architect, 2026-12-16: "a dated known list, expires 2027-03-14, so only new
pairs fail"). It is known through `_KNOWN_THROUGH` (UTC), the same reading as an "expires" date in
`tests/known_reds.txt`. From the next day it exempts nothing, and every pair still on it reds the
rule itself. A list nobody fixes cannot become permanent by being forgotten.

NOTHING IS DROPPED. A registration the reader could not evaluate reds, and so does a verb that
`registration_sites` knows and the palette does not hold. Either would otherwise be an action
that passes by being absent.

Nine pairs share a phrasing and are NOT flagged, because no cell offers both (for example
analyzeWithCodeAgent, which is offered only where the other side is not). The rule is about
the choice set, not the vocabulary.

Run: uv run --frozen --extra agent-fleet pytest tests/routing/test_co_offered_actions_share_no_phrasing.py -q
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO / "src") not in sys.path:
    sys.path.insert(0, str(_REPO / "src"))

from iagent_pure.offered_together import Declaration, normalise, palette  # noqa: E402
from iagent_pure.registration_sites import registered_verbs  # noqa: E402

#: The pairs the current palette flags, each with exactly the phrasings it shares. The fixes are
#: declaration changes after the take; each lands by deleting its line here.
_KNOWN: "dict[tuple[str, str], frozenset[str]]" = {
    ("describeAsset", "explain"): frozenset({"what is"}),
    ("explain", "queryKnowledgeGraph"): frozenset({"how do i"}),
    ("explain", "retrieveKnowledge"): frozenset({"what is"}),
    ("finEacCalculation", "finVarianceAtCompletion"): frozenset({"vac", "variance at completion"}),
    ("planDiff", "planSessionChanges"): frozenset({"what changed"}),
}
#: The last day (UTC) `_KNOWN` exempts anything. The architect's date; moving it is a ruling.
_KNOWN_THROUGH = date(2027, 3, 14)


def _known_on(day: date) -> "dict[tuple[str, str], frozenset[str]]":
    """What the list exempts on `day`: all of it through `_KNOWN_THROUGH`, nothing after."""
    return _KNOWN if day <= _KNOWN_THROUGH else {}


def _today() -> date:
    return datetime.now(timezone.utc).date()


@pytest.fixture(scope="module")
def derived(tmp_path_factory) -> dict:
    pytest.importorskip("rdflib", reason="the agent-fleet extra carries rdflib")
    out = tmp_path_factory.mktemp("palette") / "palette.json"
    # A child process: the reader imports every registering engine and sets the sandbox's overlay
    # variables, and neither may leak into the rest of the session.
    proc = subprocess.run(
        [sys.executable, "-I", str(_REPO / "scripts" / "offered_palette.py"), "--repo", str(_REPO),
         "--out", str(out)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
        stdin=subprocess.DEVNULL, cwd=_REPO)
    assert proc.returncode == 0, f"the palette reader failed:\n{proc.stderr[-4000:]}"
    return json.loads(out.read_text(encoding="utf-8"))


def _pairs(mapping: dict) -> "dict[tuple[str, str], object]":
    return {tuple(k.split("~")): v for k, v in mapping.items()}


# ── the rule, on the palette in this tree ───────────────────────────────────────────────────────

def test_co_offered_actions_share_no_phrasing(derived):
    shared = {p: frozenset(w) for p, w in _pairs(derived["shared"]).items()}
    known = _known_on(_today())
    new = {p: sorted(w - known.get(p, frozenset())) for p, w in shared.items()}
    new = {p: w for p, w in new.items() if w}
    expired = "" if known or not _KNOWN else (
        f"The known list expired after {_KNOWN_THROUGH} and exempts nothing now. ")
    assert not new, (
        f"{expired}co-offered actions claim the same phrasing, so the choice step is offered two "
        "actions that both say they own these words. Give each pair a phrasing only one of them "
        "claims:\n"
        + "\n".join(f"  {a} ~ {b}: {w}  (e.g. {derived['co_offered'][f'{a}~{b}'][:2]})"
                    for (a, b), w in sorted(new.items())))


def test_no_known_pair_is_stale(derived):
    shared = {p: frozenset(w) for p, w in _pairs(derived["shared"]).items()}
    stale = {p: sorted(w - shared.get(p, frozenset())) for p, w in _KNOWN.items()}
    stale = {p: w for p, w in stale.items() if w}
    assert not stale, f"no longer shared by these co-offered pairs; delete them from _KNOWN: {stale}"


def test_every_known_name_is_an_offered_action(derived):
    offered = {d["verb"] for d in derived["declarations"] if d["offered"]}
    unknown = sorted({v for p in _KNOWN for v in p} - offered)
    assert not unknown, f"_KNOWN names actions nothing offers (a typo exempts nothing): {unknown}"


# ── nothing is read by omission ─────────────────────────────────────────────────────────────────

def test_every_registration_is_read(derived):
    assert not derived["unread"], (
        "registrations the palette reader could not evaluate; each is an action this rule never "
        "sees:\n" + "\n".join(f"  {u['site']} [{u['mode']}]: {u['why']}" for u in derived["unread"]))


def test_the_palette_holds_every_registered_verb(derived):
    scanned = {v.split(":", 1)[-1].split("#")[-1] for v in registered_verbs(_REPO).verbs}
    held = {d["verb"] for d in derived["declarations"]}
    missing = sorted(scanned - held)
    assert not missing, f"registration_sites knows these verbs and the palette does not: {missing}"


def test_the_rule_reads_a_real_palette(derived):
    # An empty map passes the rule trivially. The floor is far below today's (573 pairs, one
    # universal referent), so it trips on a broken reader, not on a smaller palette.
    assert len(derived["co_offered"]) >= 100
    assert derived["universal"], "no class is marked universalReferent; the third leg reads nothing"


# ── controls: the derivation on declarations whose answer is known ──────────────────────────────

_M = "http://x/#"
_PARENTS = {f"{_M}C{i}": [f"{_M}C{i + 1}"] for i in range(7)}   # C0 ⊂ C1 ⊂ … ⊂ C7


def _d(verb, cls, *, domains=(), referents=(), phrasings=("shared words",), offered=True):
    return Declaration(verb=verb, input_uri=f"{_M}{cls}", domains=tuple(domains),
                       referents=tuple(f"{_M}{r}" for r in referents),
                       phrasings=frozenset(phrasings), offered=offered)


def _shared(*decls, universal=()):
    return palette(decls, _PARENTS, [f"{_M}{u}" for u in universal]).shared


def test_control_the_known_list_holds_through_its_last_day():
    assert _known_on(_KNOWN_THROUGH) == _KNOWN and _known_on(date(2026, 12, 16)) == _KNOWN


def test_control_the_known_list_exempts_nothing_the_day_after():
    from datetime import timedelta
    assert _known_on(_KNOWN_THROUGH + timedelta(days=1)) == {}


def test_control_a_shared_phrasing_in_one_cell_is_flagged():
    assert _shared(_d("a", "C0", domains=["D"]), _d("b", "C0", domains=["D"])) == {
        ("a", "b"): frozenset({"shared words"})}


def test_control_case_and_spacing_do_not_hide_a_shared_phrasing():
    assert normalise("  What   IS ") == "what is"
    assert _shared(_d("a", "C0", domains=["D"], phrasings=["What  is"]),
                   _d("b", "C0", domains=["D"], phrasings=["what is"]))


def test_control_different_domains_are_not_co_offered():
    assert not _shared(_d("a", "C0", domains=["D"]), _d("b", "C0", domains=["E"]))


def test_control_an_agnostic_declaration_is_offered_in_every_domain():
    assert _shared(_d("a", "C0", domains=[]), _d("b", "C0", domains=["E"]))


def test_control_an_ancestor_input_is_offered_up_to_five_hops():
    assert _shared(_d("a", "C0", domains=["D"]), _d("b", "C5", domains=["D"]))


def test_control_beyond_five_hops_nothing_is_offered():
    assert not _shared(_d("a", "C0", domains=["D"]), _d("b", "C6", domains=["D"]))


def test_control_a_required_referent_offers_on_its_class():
    assert _shared(_d("a", "C0", domains=["D"]), _d("b", "Z", domains=["D"], referents=["C2"]))


def test_control_a_universal_referent_offers_everywhere():
    assert _shared(_d("a", "C0", domains=["D"]), _d("b", "Z", domains=["D"], referents=["U"]),
                   universal=["U"])
    assert not _shared(_d("a", "C0", domains=["D"]), _d("b", "Z", domains=["D"], referents=["Q"]))


def test_control_a_declaration_not_offered_is_co_offered_with_nothing():
    assert not _shared(_d("a", "C0", domains=["D"]), _d("b", "C0", domains=["D"], offered=False))
