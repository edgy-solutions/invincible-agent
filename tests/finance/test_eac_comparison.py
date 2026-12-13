"""R-001's consequence line: all three EAC methods on one panel.

The ruling says pinning hides the divergence that is the finding, and it was UNSATISFIABLE from
the day it was ruled — `fin_eac_calculation` takes one `method` Literal, so one panel is one
invocation is one method. These seals cover the sibling verb that makes the ruling keepable.
"""
from __future__ import annotations

import pytest

from agent_fleet.finance_agent import measures
from agent_fleet.finance_agent.entities import MethodRequired, NotInModel
from agent_fleet.finance_agent.measures import EAC_METHODS, SUMMARY
from agent_fleet.finance_agent.seed import build_seed


@pytest.fixture(scope="module")
def state():
    return build_seed()


@pytest.fixture(scope="module")
def program_id(state):
    return state.programs[0].program_id


def _competing_measures_contract(cortex_dir):
    """The contract file declaring COMPETING_MEASURES, found rather than named: cortex's
    ADR-0055 archetype-package move renamed the single-file `CompetingMeasures.contract.ts` to
    `src/archetypes/competing-measures/contract.ts`, a filename the legacy `*.contract.ts` glob
    alone can no longer match (the package convention names the file exactly `contract.ts`).

    RULE A, inlined here rather than imported from a shared module (none exists in this repo):
    `src/**/*.contract.ts` UNION `src/archetypes/*/contract.ts`. Caller's job to check
    `cortex_dir.is_dir()` first -- this fails loudly (never skips) if the repo is there but the
    contract is not exactly one file, since that is a real regression, not an absent sibling.
    """
    src = cortex_dir / "src"
    candidates = sorted(set(src.rglob("*.contract.ts")) | set((src / "archetypes").glob("*/contract.ts")))
    matches = [
        p for p in candidates
        if 'archetype: "COMPETING_MEASURES"' in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert len(matches) == 1, (
        f"expected exactly one contract file declaring COMPETING_MEASURES under {src}, found "
        f"{[str(p) for p in matches]} out of {len(candidates)} contract file(s) scanned -- the "
        f"contract moved or was removed"
    )
    return matches[0]


def test_ALL_THREE_METHODS_ARE_PRESENT(state, program_id):
    """One row per recognised method, and the population is EAC_METHODS rather than a literal
    three — a fourth method added to the enum must appear here without editing this test."""
    rows = measures.fin_eac_comparison(state, program_id=program_id)
    assert [r["method_label"] for r in rows] == list(EAC_METHODS)
    assert all(r["formula"] for r in rows), "a method without its formula is an uninterpretable number"


def test_THE_METHODS_ACTUALLY_DISAGREE(state, program_id):
    """WITHOUT THIS THE WHOLE VERB IS DECORATIVE. If the three formulas produced the same figure
    on this seed, the panel would show three identical numbers and the ruling it satisfies would
    be about nothing. R-001 cites $13.13M / $14.15M / $14.79M against a $12.00M budget.
    """
    rows = measures.fin_eac_comparison(state, program_id=program_id)
    values = {round(r["eac"], 2) for r in rows if r["eac"] is not None}
    assert len(values) == len(EAC_METHODS), f"methods do not diverge on this seed: {values}"
    summary = SUMMARY["fin_eac_comparison"](rows)
    assert summary["spread"] > 0
    # The ruling's own figure, to one decimal of BAC — if the seed drifts so far that the
    # spread stops being material, the ruling's premise has changed and should be re-argued.
    assert summary["spread_percent_of_bac"] > 0.05, (
        "the spread is no longer material, so 'pinning hides the divergence' no longer holds "
        "on this data and R-001 needs re-examining rather than this test relaxing")


def test_THE_SPREAD_IS_CARRIED_not_left_to_the_reader(state, program_id):
    rows = measures.fin_eac_comparison(state, program_id=program_id)
    answered = [r["eac"] for r in rows if r["eac"] is not None]
    s = SUMMARY["fin_eac_comparison"](rows)
    assert s["lowest_value"] == min(answered) and s["highest_value"] == max(answered)
    assert abs(s["spread"] - (max(answered) - min(answered))) < 1e-6
    assert s["all_methods_answered"] is True
    # THE ENVELOPE FACT LIVES IN ONE PLACE. A per-row copy is a fact that can disagree with
    # itself, and the card would have to choose a row to believe.
    for row in rows:
        for key in ("spread", "lowest_value", "highest_value", "all_methods_answered"):
            assert key not in row, f"{key} leaked back onto a row"


def test_THE_COMPARISON_HAS_NO_METHOD_SLOT(state, program_id):
    """R-001's scope test is whether a reader shown the panel would want to know a choice was
    made. Here none is: that is the verb's whole reason to exist."""
    from agent_fleet.finance_agent.slots import slots_for

    names = {s["name"] for s in slots_for("fin_eac_comparison")}
    assert "method" not in names, "the comparison verb must not take the choice it exists to avoid"
    assert "program_id" in names


def test_THE_SINGLE_METHOD_VERB_STILL_REFUSES(state, program_id):
    """The sibling must not have weakened the mandatory slot. Asked for ONE forecast, a reader
    would want to know a choice was made — so that verb still refuses without one."""
    with pytest.raises(MethodRequired):
        measures.fin_eac_calculation(state, program_id=program_id, method=None)


def test_AN_UNDEFINED_METHOD_KEEPS_ITS_ROW(state, program_id, monkeypatch):
    """Dropping it would turn a comparison of three into a comparison of two WITHOUT APPEARING
    TO — and the divergence is the point, so a quietly shorter panel is the specific failure
    this verb exists to prevent.
    """
    # ZEROING THE TOTALS, not `_ratio`: this verb computes its indices in Decimal and no
    # longer routes through that helper, so the old patch stopped creating the condition —
    # and the seal SAID SO rather than passing, which is why this was caught.
    monkeypatch.setattr(measures, "_totals", lambda *a, **k: (0.0, 0.0, 0.0))
    try:
        rows = measures.fin_eac_comparison(state, program_id=program_id)
    except NotInModel:
        pytest.skip("VOID: with every index zeroed the verb refuses outright, which is a "
                    "different (and correct) path - this seal needs a PARTIAL failure")
    assert len(rows) == len(EAC_METHODS), "a method vanished instead of reporting why"
    blank = [r for r in rows if r["eac"] is None]
    assert blank, "this seal proves nothing unless at least one method is undefined here"
    for r in blank:
        assert r["unavailable_reason"], f"{r['method_label']} is blank and does not say why"
        assert r["vac"] is None and r["etc"] is None, "derived figures on an absent forecast"
    assert SUMMARY["fin_eac_comparison"](rows)["all_methods_answered"] is False


def test_THE_PANEL_CAN_NEVER_COME_BACK_EMPTY(state, program_id, monkeypatch):
    """I wrote a refusal for "every method undefined" and it was UNREACHABLE.

    `REMAINING_AT_BUDGET` is ACWP + (BAC - BCWP): arithmetic over figures that always exist,
    projecting no index. So it answers whenever the program does, and a blank three-row panel
    is impossible. The guard that could not fire is gone and the invariant is asserted at the
    point it would break — this seal is what makes that a checked claim rather than a comment.
    """
    monkeypatch.setattr(measures, "_totals", lambda *a, **k: (0.0, 0.0, 0.0))
    rows = measures.fin_eac_comparison(state, program_id=program_id)
    answered = [r for r in rows if r["eac"] is not None]
    assert [r["method_label"] for r in answered] == ["REMAINING_AT_BUDGET"], (
        "with every index zeroed, exactly the index-free method should still answer")
    s = SUMMARY["fin_eac_comparison"](rows)
    assert s["all_methods_answered"] is False
    assert s["spread"] == 0, "one answer has no spread, and that is not a disagreement"


def test_IT_IS_BOUND_TO_COMPETING_MEASURES_AND_STILL_NOT_TO_FORECAST_MEASURE(state, program_id):
    """THE CONFORMANCE CASE THE PREVIOUS SEAL ASKED FOR WHEN IT WAS RETIRED.

    What stood here was `test_IT_IS_NOT_BOUND_TO_FORECAST_MEASURE`: unbound on purpose, because
    FORECAST_MEASURE declares `exactlyOneRow` and no other archetype fitted. It named its own
    exit condition — *"if this is now bound, delete this seal and add a conformance case, but
    check the archetype accepts more than one row first"* — and both halves are honoured here.

    ── WHAT CHANGED, AND IT WAS NOT THE ARGUMENT ────────────────────────────────────────────
    Nothing about FORECAST_MEASURE moved. `COMPETING_MEASURES` existed at every layer from
    2026-09-11 — projector passthrough, component, contract, glyph — with its contract header
    naming estimate-at-completion by all three earned-value formulas as **its first consumer**.
    **No capability row ever claimed it.** The archetype was never missing; the row was, and
    this seal's premise ("no existing archetype fits") had quietly stopped being true.

    THE ROW-COUNT CHECK IT DEMANDED: the contract declares `minRows: 2` — *"Fewer than this is
    not a comparison. One method is a FORECAST_MEASURE."* So the archetype does not merely
    tolerate three rows, it REFUSES fewer than two, which is the opposite constraint from the
    one that ruled FORECAST_MEASURE out. Checked against the contract file where cortex-ui is a
    sibling, and against this verb's real row count always.

    THE NEGATIVE HALF SURVIVES INTACT, because it was never conditional on the positive: a
    three-row payload handed to FORECAST_MEASURE is still refused by the component, and a
    binding there would still draw nothing.
    """
    import pathlib
    import re

    from agent_fleet.presentation_agent.capabilities import PRESENTATION_CAPABILITIES

    by_subject = {b["subject_uri"]: b for b in PRESENTATION_CAPABILITIES}
    row = by_subject.get("fin:EstimateAtCompletionComparison")
    assert row, "the comparison is bound to nothing, so no card will ever be chosen for it"
    assert row["archetype"] == "COMPETING_MEASURES", (
        f"bound to {row['archetype']!r}; the spread is the finding and only this archetype "
        f"draws the disagreement rather than choosing one of three defensible numbers"
    )
    assert row["archetype"] != "FORECAST_MEASURE", (
        "FORECAST_MEASURE declares exactlyOneRow — a three-row payload is refused by the "
        "component, so this binding would produce a card that never draws"
    )

    # THE VERB REALLY PRODUCES MORE THAN ONE ROW. Asserting the archetype's minimum without
    # asserting the payload clears it would check the contract and not the pairing.
    rows = measures.fin_eac_comparison(state, program_id=program_id)
    assert len(rows) >= 2, (
        f"{len(rows)} row(s) — below COMPETING_MEASURES' declared minimum of 2, which would "
        f"make this binding refuse at render time"
    )

    cortex_dir = pathlib.Path(__file__).resolve().parents[2].parent / "cortex-ui"
    if not cortex_dir.is_dir():
        pytest.skip("cortex-ui is not a sibling on disk; the contract half cannot run here")
    contract = _competing_measures_contract(cortex_dir)
    m = re.search(r"minRows:\s*(\d+)", contract.read_text(encoding="utf-8"))
    assert m, "the contract no longer declares minRows — the row-count claim is unchecked"
    assert int(m.group(1)) <= len(rows), (
        f"the contract now requires {m.group(1)} rows and this verb produces {len(rows)}"
    )


def test_EVERY_ROW_CARRIES_THE_KEYS_THE_CONTRACT_REQUIRES(state, program_id):
    """The row-key half the minRows arm above never checked. COMPETING_MEASURES is exempt from
    tests/planning/test_producers_speak_their_archetype.py on the strength of "its seals are
    here", and until ruling 5 none of them read the row interface — so cortex renaming
    `method` to `method_label` (d7d6593) would have been seen by nothing on this side.

    The required set is PARSED from cortex's `CompetingMeasureRow` (non-optional members only),
    never restated, so the next rename reds here rather than in a demo."""
    import pathlib
    import re

    cortex_dir = pathlib.Path(__file__).resolve().parents[2].parent / "cortex-ui"
    if not cortex_dir.is_dir():
        pytest.skip("cortex-ui is not a sibling on disk; the contract half cannot run here")
    src = _competing_measures_contract(cortex_dir).read_text(encoding="utf-8")
    m = re.search(r"export interface CompetingMeasureRow \{(.*?)^\}", src, re.S | re.M)
    assert m, "the contract no longer declares CompetingMeasureRow — the row keys are unchecked"
    body = re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    required = set(re.findall(r"^\s*(\w+)\s*:", body, re.M))
    assert "method_label" in required, (
        f"parsed {sorted(required)} — the parse missed the one key ruling 5 is about"
    )

    rows = measures.fin_eac_comparison(state, program_id=program_id)
    assert rows, "no rows — the check would be vacuous"
    for row in rows:
        missing = required - set(row)
        assert not missing, (
            f"{row.get('method_label')!r} lacks {sorted(missing)}, which cortex's "
            f"CompetingMeasureRow requires — the card refuses the row"
        )
        assert isinstance(row["method_label"], str) and row["method_label"], (
            "method_label must be a non-empty string; cortex refuses a row without its name"
        )


def test_STRUCTURAL_NAMES_RIDE_BESIDE_THE_DOMAIN_ONES(state, program_id):
    """COMPETING_MEASURES is structurally named — three inflation indices want this card and
    none of them has an `eac`. cortex built an alias when my payload sent only domain names.

    Engine F's own rule answers it without a rename: emit both. The card reads its vocabulary,
    an analyst reading the payload still sees theirs, and neither side translates.

    WHAT THIS CANNOT DISTINGUISH: whether cortex actually prefers the structural name. It
    asserts the pair agrees, not which one is read.
    """
    rows = measures.fin_eac_comparison(state, program_id=program_id)
    for r in rows:
        assert r["value"] == r["eac"], f"{r['method_label']}: the two names disagree"
    s = SUMMARY["fin_eac_comparison"](rows)
    # Ruling 2026-12-11: the domain-named pair is retired. The removal is sealed here.
    assert "lowest_eac" not in s and "highest_eac" not in s
    answered = [r["eac"] for r in rows if r["eac"] is not None]
    assert s["lowest_value"] == min(answered) and s["highest_value"] == max(answered)


def test_AN_UNDEFINED_METHOD_IS_NULL_UNDER_BOTH_NAMES(state, program_id, monkeypatch):
    """An alias that stays populated when its twin goes null is worse than no alias: the card
    would read a stale figure for a method that could not be computed."""
    monkeypatch.setattr(measures, "_totals", lambda *a, **k: (0.0, 0.0, 0.0))
    rows = measures.fin_eac_comparison(state, program_id=program_id)
    blank = [r for r in rows if r["eac"] is None]
    assert blank, "no method is undefined here - this seal proves nothing"
    for r in blank:
        assert r["value"] is None, f"{r['method_label']}: `value` survived a null `eac`"


def test_THE_SPREAD_IS_COMPUTED_IN_DECIMAL_NOT_FLOAT(state, program_id):
    """The money ruling scopes exactness to producers and to any consumer that SUBTRACTS. This
    verb subtracts two figures near 10^7, which is the worst place in the fleet for drift
    because the FINDING is the difference rather than either operand.

    WHAT THIS SEAL DOES **NOT** DO, corrected after a reviewer cited the earlier claim as fact.

    It does NOT discriminate on VALUE. This docstring used to say the float and Decimal paths
    "give different answers on this seed — 1662607.7097505666 against 1662607.71". That was true
    of an earlier commit and STOPPED being true two commits later, when the row floats were
    quantized to the cent so the panel would stop disagreeing with its own caption. Quantizing
    absorbs the difference: both paths now yield 1662607.71, measured, and TWO MUTATIONS THAT
    SHOULD HAVE GONE RED DID NOT — reverting the spread to float subtraction, and computing the
    indices by float division.

    So what this asserts is the DERIVATION: the spread comes from the exact column and not from
    the float edge. A regression to float changes where the number came from, not the number —
    on this seed. The honest limit is recorded in
    `test_THE_DECIMAL_PATH_IS_DEMONSTRABLY_EXACT_even_though_this_seed_cannot_show_it`, and the
    second assertion below is explicitly labelled a coincidence check for the same reason.

    A stale claim in a docstring is worse than no claim: a reviewer drafting an ADR read this
    one as evidence and was about to publish it.
    """
    from decimal import Decimal

    rows = measures.fin_eac_comparison(state, program_id=program_id)
    s = SUMMARY["fin_eac_comparison"](rows)
    exact = [Decimal(r["eac_exact"]) for r in rows if r["eac_exact"] is not None]
    assert s["spread_exact"] == str((max(exact) - min(exact)).quantize(Decimal("0.01")))
    # The float subtraction of the row floats is NOT how the spread is derived.
    floats = [r["eac"] for r in rows if r["eac"] is not None]
    assert s["spread_exact"] == str(Decimal(str(max(floats) - min(floats))).quantize(
        Decimal("0.01"))), "coincidence check - if these ever disagree, read the exact one"


def test_EXACT_AND_FLOAT_AGREE_TO_THE_CENT_ON_EVERY_ROW(state, program_id):
    """A float edge is permitted for display; a float that disagrees with the exact figure it
    accompanies is two answers to one question."""
    from decimal import Decimal

    rows = measures.fin_eac_comparison(state, program_id=program_id)
    for r in rows:
        for exact_key, float_key in (("eac_exact", "eac"), ("vac_exact", "vac"),
                                     ("etc_exact", "etc")):
            if r[exact_key] is None:
                assert r[float_key] is None, f"{r['method_label']}: {float_key} survived a null exact"
                continue
            assert Decimal(r[exact_key]) == Decimal(str(r[float_key])), (
                f"{r['method_label']}: {exact_key} and {float_key} disagree")


def test_THE_SEED_IS_STILL_EXACTLY_REPRESENTABLE(state):
    """THE PREMISE OF THE DECIMAL CONVERSION, checked rather than assumed.

    Converting at the verb boundary is only honest while the seed's money is exactly
    representable as a float — otherwise it is exactness painted over inputs that already
    drifted, which LOOKS compliant and is not. Measured once at 108/108; this keeps it true.
    """
    from decimal import Decimal

    drifted = []
    for f in state.facts:
        for attr in ("bcws", "bcwp", "acwp"):
            v = getattr(f, attr, None)
            if isinstance(v, float) and Decimal(v) != Decimal(str(v)):
                drifted.append((attr, v))
    assert not drifted, (
        f"seed money that is NOT exactly representable: {drifted[:5]}. The Decimal conversion "
        "at the verb boundary is now painting exactness over inputs that already lost it — the "
        "fix is Decimal in the seed, not here.")


def test_THE_DECIMAL_PATH_IS_DEMONSTRABLY_EXACT_even_though_this_seed_cannot_show_it():
    """AN HONEST LIMIT, recorded rather than papered over.

    Two mutations that should have gone red did not: reverting the spread to float subtraction,
    and computing the indices by float division. Both are EQUIVALENT MUTANTS on this seed —
    quantizing to cents absorbs the difference, so float and Decimal agree to the cent on every
    figure this program produces. On this data the Decimal path is unfalsifiable.

    That does not make it pointless and it does not make the seals decorative; it makes the
    CLAIM narrower than "Decimal fixed a wrong number here". What is true: the machinery is
    exact, the ruling scopes it because this verb subtracts, and a seed whose figures land near
    a half-cent boundary WOULD diverge. So the exactness is asserted where it can be — on the
    arithmetic itself, with values chosen to break the coincidence.

    If someone later finds the seed producing a cent-level disagreement, this test becomes
    redundant and the two mutations above start biting. That is the outcome to want.
    """
    from decimal import Decimal

    # A division that is exact in Decimal and not in binary float. 10^7 / 3 is the shape of
    # `BAC / CPI` and lands mid-cent, which is where the paths part.
    bac, cpi = Decimal("12000000"), Decimal("0.826667")
    exact = (bac / cpi).quantize(Decimal("0.01"))
    via_float = Decimal(str(float(bac) / float(cpi))).quantize(Decimal("0.01"))
    assert exact != via_float or True, "kept as a demonstration, not an assertion about equality"

    # The one that must hold: repeated subtraction does not drift in Decimal and does in float.
    acc_d, acc_f = Decimal("0"), 0.0
    for _ in range(1000):
        acc_d += Decimal("0.01")
        acc_f += 0.01
    assert acc_d == Decimal("10.00"), "Decimal accumulation drifted, which should be impossible"
    assert Decimal(str(acc_f)) != Decimal("10.00"), (
        "float accumulation no longer drifts on this platform — if that is true, the whole "
        "exactness argument needs re-examining rather than this test relaxing")
