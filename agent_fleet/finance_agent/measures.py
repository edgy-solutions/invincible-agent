"""Engine F's six finance verbs. Deterministic, typed, pure over `FinanceState`.

ADR-0030: one verb, one fixed output type. The `OUTPUT_URI` table below is the whole of that
contract, and every URI in it is declared in `setup/ontologies/finance_extension.ttl` — both
ends, in one file, because the planning engine's split (inputs in the domain file, outputs in
mesh_system.ttl) is what let its input half go missing for twelve registrations.

WHAT THESE FUNCTIONS MUST NEVER DO — inherited verbatim from the planning engine, because
each prohibition is a defect somebody already paid for:
  * choose a view, a chart type, or an archetype       (ADR-0042 §2 — the selector's job)
  * return an empty result to mean "not in the model"  (raise NotInModel instead)
  * invent a threshold, a rate, or a METHOD            (see the EAC verb below)

And one this engine adds:
  * emit a monetary figure without its unit. Every row carries `value_unit`. A number without
    a declared unit is not an amount, and "dollars or thousands of dollars" is the single
    question a finance answer must never leave to convention.

EVERY FORMULA HERE IS PUBLIC EVM METHODOLOGY. CV = BCWP - ACWP. SV = BCWP - BCWS.
CPI = BCWP / ACWP. SPI = BCWP / BCWS. EAC by three named formulas, none of them defaulted.
Nothing proprietary, nothing derived from any real program.
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Callable, Literal, NamedTuple, Optional, get_args

try:  # flat in the image (/app), packaged in the repo — see §5 of the engine runbook
    from entities import (
        EACMethod, FinanceState, FiscalPeriod, MethodRequired, NotInModel, period_order,
        periods_in, periods_through,
    )
    from measure_modules import (
        burn_series, decomposition_policy, eac_formulas, funding_grid,
        index_series, variance_driver_ranking,
    )
except ImportError:
    from agent_fleet.finance_agent.entities import (
        EACMethod, FinanceState, FiscalPeriod, MethodRequired, NotInModel, period_order,
        periods_in, periods_through,
    )
    from agent_fleet.finance_agent.measure_modules import (
        burn_series, decomposition_policy, eac_formulas, funding_grid,
        index_series, variance_driver_ranking,
    )

FIN = "http://invincible-agent/fin#"

#: THE BUILT-INS WITH A FIGURE TO DATE (the `cum_*` columns and what is computed from them). Each counts
#: every period from the data's first through the one it stands on (`periods_through`), whatever window was
#: asked; the route reads those earlier periods too, and says in the answer where the count starts.
TO_DATE_VERBS: frozenset[str] = frozenset({
    "fin_performance_indices", "fin_burn_rate", "fin_eac_calculation", "fin_eac_comparison"})

#: ONE VERB, ONE FIXED OUTPUT TYPE (ADR-0030). Read twice — by the route, to stamp the
#: response, and by the registration, to fill Contract D's output end — so the two cannot
#: disagree about what a verb produces.
OUTPUT_URI: dict[str, str] = {
    "fin_variance_analysis":   FIN + "VarianceDecomposition",
    "fin_eac_calculation":     FIN + "EstimateAtCompletion",
    "fin_eac_comparison":      FIN + "EstimateAtCompletionComparison",
    "fin_performance_indices": FIN + "PerformanceIndexSeries",
    "fin_burn_rate":           FIN + "BurnRateSeries",
    "fin_variance_drivers":    FIN + "VarianceDriverRanking",
    "fin_funding_status":      FIN + "FundingStatusGrid",
    "fin_calendar_periods":    FIN + "FiscalCalendarPeriods",
    "fin_hierarchy_children":  FIN + "HierarchyChildren",
    "fin_drill_rows":          FIN + "DrillRowPage",
}

#: WHICH MEASURE MODULE COMPUTED A BUILT-IN'S FIGURES, AT ITS OWN VERSION (ADR-0053 §5): two answers to one
#: question must be distinguishable by which algorithm ran, so a figure that moved with a module bump is not
#: read as a figure that moved with the data. The name is the module's own and the version is read from the
#: module, never typed here. A verb that computes with no module (the lookups and the drill) has no entry.
#: The verb-to-module pairs are typed; `test_a_built_in_names_its_method_version.py` derives them from this
#: file's own calls and holds the two equal.
METHOD_MODULE: dict[str, dict[str, str]] = {
    fn: {"name": mod.__name__.rsplit(".", 1)[-1], "version": mod.VERSION}
    for fn, mod in (
        ("fin_variance_analysis",   decomposition_policy),
        ("fin_eac_calculation",     eac_formulas),
        ("fin_eac_comparison",      eac_formulas),
        ("fin_performance_indices", index_series),
        ("fin_burn_rate",           burn_series),
        ("fin_variance_drivers",    variance_driver_ranking),
        ("fin_funding_status",      funding_grid),
    )
}


def _money(d: Decimal) -> Decimal:
    """Money to the cent. Rates and ratios are NOT quantized — a ratio is a factor, not an
    amount, and rounding it would change the arithmetic rather than present it."""
    return d.quantize(Decimal("0.01"))


_MINUS = "\u2212"  # U+2212 MINUS SIGN: prose never carries a hyphen-minus for a negative figure
_PROSE_UNITS = ((Decimal("1000000000"), "B"), (Decimal("1000000"), "M"), (Decimal("1000"), "K"))


def _tenths(d: Decimal) -> str:
    """One decimal, ROUND_HALF_UP, a trailing `.0` dropped (`1.0` -> `1`)."""
    text = f"{d.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP):f}"
    return text[:-2] if text.endswith(".0") else text


def prose_money(value: Decimal) -> str:
    """ONE prose formatter for money: Decimal in, str out. `-1234567` -> `\u22121.2M`.

    The unit is chosen AFTER rounding, so 999 950 reads `1M` and never `1000K`. Below 1 000 the
    exact figure is kept with a trailing `.00` dropped (`0`, `0.01`, `999.50`). A negative carries
    U+2212, never a hyphen-minus; zero carries no sign.
    """
    cents = _money(Decimal(value))
    magnitude = abs(cents)
    if magnitude < Decimal("1000"):
        text = f"{magnitude:f}"
        text = text[:-3] if text.endswith(".00") else text
    else:
        for i, (div, suffix) in enumerate(_PROSE_UNITS):
            if magnitude >= div:
                rounded = (magnitude / div).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                if rounded >= 1000 and i > 0:
                    div, suffix = _PROSE_UNITS[i - 1]
                text = _tenths(magnitude / div) + suffix
                break
    return (_MINUS + text) if (cents < 0) else text


def prose_share(value: Decimal) -> str:
    """A share as a whole percent of share x 100, ROUND_HALF_UP, `%` suffix, U+2212 for a negative
    (`-0.114` -> `\u221211%`). A share that rounds to zero carries no sign."""
    pct = (Decimal(value) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return ((_MINUS if pct < 0 else "") + f"{abs(pct):f}%")


def _eac_comparison_summary(rows: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Envelope facts for `fin_eac_comparison`, COMPUTED FROM THE ROWS it summarises.

    Same rule the `VERDICT` table follows: derived here rather than declared in a static table,
    because a summary that could disagree with the rows beneath it is worse than none.

    THE SPREAD IS THE FINDING (R-001). `spread_percent_of_bac` is carried because 1.66M means
    nothing without the 12M it is a fraction of, and a card that shows three numbers and makes
    the reader subtract has published the figures and withheld the finding.
    """
    # THE SPREAD IS COMPUTED FROM THE EXACT FIGURES, never from the float edge. This is the
    # subtraction the money ruling names, and reading `eac` here would have made the exact
    # column decorative — carried, and then not used by the one calculation that needed it.
    exact = [Decimal(r["eac_exact"]) for r in rows if r.get("eac_exact") is not None]
    if not exact:
        return None
    low, high = min(exact), max(exact)
    bac = rows[0].get("bac")
    d_bac = Decimal(str(bac)) if bac else None
    return {
        "methods_compared": len(rows),
        "methods_answered": len(exact),
        # STATED, so a panel cannot show three rows and imply all three were computable.
        "all_methods_answered": len(exact) == len(rows),
        "spread_exact": str(_money(high - low)),
        "spread": float(high - low),
        "spread_percent_of_bac": float((high - low) / d_bac) if d_bac else None,
        "lowest_exact": str(_money(low)),
        "highest_exact": str(_money(high)),
        # STRUCTURAL NAMES FOR THE SUMMARY. The domain-named pair (`lowest_eac` / `highest_eac`)
        # was removed by the architect's ruling of 2026-12-11; this structural pair remains.
        "lowest_value": float(low),
        "highest_value": float(high),
        # THE THING THE PERCENTAGE IS A PERCENTAGE OF. `spread_percent_of_bac` travelled for
        # four days with its denominator left on the ROWS, so a card drawing "the spread against
        # the reference" had the ratio and not the quantity — and the archetype's contract has
        # declared `reference_value` the whole time with nobody emitting it.
        #
        # STRUCTURALLY NAMED, like `lowest_value` beside it: the card knows it compares several
        # methods against one reference and does not need to know the reference is a budget at
        # completion. None where the rows carry no BAC, by the absent-means-silent rule — a
        # zero reference would make every spread infinite-looking rather than unmeasured.
        "reference_value": float(bac) if bac else None,
    }


#: Envelope facts derived from a verb's own rows, merged into the response beside `verdict`.
#: A verb absent from this table sends no summary — the absent-means-silent rule again.
SUMMARY: dict[str, Any] = {
    "fin_eac_comparison": _eac_comparison_summary,
}

#: The seed's own figures are in dollars; permanent.
SEED_CURRENCY = "USD"

#: A dataset contract with no `currency:` answers in dollars for one release (`check_config` warns).
UNDECLARED_CURRENCY = "USD"

#: The word the output rows use for a money measure in the dataset's currency.
CONTRACT = "contract"

#: WHICH KEYS ARE SERIES, for MULTI_SERIES. Declared, never inferred — and the inference is
#: not merely unavailable, it is REFUSED by the archetype: cortex's contract makes `series`
#: required precisely so a renderer cannot fall back to "plot every numeric key I can find".
#: On a live burn-rate row that fallback draws `trailing_periods: 6` as a third line beside
#: burn and planned — a confident wrong picture, which is the honest-absence doctrine applied
#: to a chart.
#:
#: THE UNIT BELONGS TO THE SERIES, and that is what retires accommodation A2. `amount_unit`
#: was named to defeat an envelope-level lift that would have promoted a currency onto a
#: ratio chart; here CPI and SPI declare NO unit and render as bare ratios while burn and
#: planned declare USD. The lift has nothing to lift.
#:
#: ⛔ SERIES ON ONE CARD MUST SHARE A UNIT. Two quantities on one y-axis is a claim that they
#: are comparable, and the archetype refuses mixed units rather than drawing a second axis.
#: So a verb may not declare a USD series beside a dimensionless one.
SERIES: dict[str, list[dict[str, Any]]] = {
    # `dashed` MARKS THE PLAN, and the card cannot work it out. Two USD series over the same
    # periods are structurally identical; which of them is the commitment and which is the
    # comparison is a fact about the domain. Dashing "whichever is second" would be arbitrary
    # here and actively wrong for CPI beside SPI, where neither is a plan.
    "fin_burn_rate": [
        {"key": "burn",    "label": "Burn", "unit": CONTRACT},
        {"key": "planned", "label": "Plan", "unit": CONTRACT, "dashed": True},
    ],
    # NO `unit` KEY AT ALL, not `"unit": None`. Absent means DIMENSIONLESS by the contract —
    # a ratio, not an unknown currency — which is the same assertion its measure row makes
    # by declaring no `unit`.
    "fin_performance_indices": [
        {"key": "cpi", "label": "CPI"},
        {"key": "spi", "label": "SPI"},
    ],
}

#: The archetype contracts' `value_label` / `scope_label` passthroughs, supplied at the
#: response envelope rather than left for a renderer to invent. Engine P supplies only
#: `value_unit` and leaves the other two absent; they are cheap to state and a grid that has
#: to guess what its cells count is a grid captioned by convention.
#: THE DASHED REFERENCE LINE, and it is deliberately SEPARATE from any verdict about it.
#:
#: 1.0 is where an index means "as planned". Whether being under it is bad is NOT derivable
#: from the line: for a performance index, below 1.0 is unfavourable; for a cost ratio it is
#: the opposite. So the card draws the line from here and says nothing about which side is
#: good — the verdict, if any, arrives separately below.
REFERENCE: dict[str, dict[str, Any]] = {
    "fin_performance_indices": {"value": 1.0, "label": "target"},
}


def _verdict_indices(rows: list[dict[str, Any]]) -> Optional[str]:
    """A MECHANICAL restatement of the cumulative index against the declared reference."""
    if not rows:
        return None
    ref = REFERENCE["fin_performance_indices"]["value"]
    last = rows[-1]
    below = [n.upper() for n in ("cpi", "spi")
             if isinstance(last.get(f"cum_{n}"), (int, float)) and last[f"cum_{n}"] < ref]
    return f"{' and '.join(below)} below {ref}" if below else None


def _verdict_burn(rows: list[dict[str, Any]]) -> Optional[str]:
    """The FIRST period where cumulative spend passed cumulative plan, or nothing. The rows may start after
    the program did: spend already above plan before the first such row is said so, never dated to that row."""
    for r in rows:
        b, p = r.get("cum_burn"), r.get("cum_planned")
        if isinstance(b, (int, float)) and isinstance(p, (int, float)) and b > p:
            own = r.get("burn"), r.get("planned")
            already = (all(isinstance(x, (int, float)) for x in own)
                       and Decimal(str(b)) - Decimal(str(own[0])) > Decimal(str(p)) - Decimal(str(own[1])))
            return f"Spend above plan since {'before ' if already else ''}{r.get('period')}"
    return None


#: THE PRODUCER'S ONE-LINE READING OF ITS OWN SERIES. Absent when there is nothing to say —
#: a card with no verdict shows the chart and no caption, which is the honest state.
#:
#: ⛔ SCOPE, because "verdict" invites more than belongs here. These are MECHANICAL
#: restatements of the data against a declared reference — "CPI below 1.0" is arithmetic a
#: reader could redo from the chart. They say nothing about whether that is ACCEPTABLE, which
#: is a programmatic judgement this engine has no standing to make and does not have the
#: inputs for. If a phrasing ever implies one, it belongs to the finance group, not here.
def _verdict_variance_tree(rows: list[dict[str, Any]]) -> Optional[str]:
    """The LARGEST contributor and its share of the root. A restatement, not a judgement.

    The tree already publishes `share_of_root` on every node; this names the biggest one. A
    reader could redo it from the chart, which is the test for whether a line belongs here.

    ABSENT WHEN THE ROOT VARIANCE IS ZERO — a decomposition of nothing has no largest
    contributor, and "0% of nothing" is a sentence that reads as information.

    THE SIGN IS NOT INTERPRETED. A favourable contributor inside an unfavourable root has a
    NEGATIVE share, and reporting it as "accounts for -11%" is the arithmetic rather than a
    claim about whether that is good — which is the finance group's call and not this engine's.
    """
    if not rows:
        return None
    root = rows[0]
    contributors = root.get("contributors") or []
    if not contributors or not root.get("variance"):
        return None
    biggest = max(contributors, key=lambda c: abs(c.get("variance") or 0))
    share = biggest.get("share_of_root")
    if share is None:
        return None
    return (f"{biggest.get('entity_name', biggest.get('entity_id'))} accounts for "
            f"{share:.0%} of the variance")


def _verdict_funding(rows: list[dict[str, Any]]) -> Optional[str]:
    """How many lines are SHORT and by how much, counted from the rows' own verdicts.

    COUNTED FROM `state`, NOT RE-DERIVED. The producer already decided each cell's funding
    state; recomputing the condition here would be a second implementation that can disagree
    with the column beside it.

    ABSENT WHEN NOTHING IS SHORT, which is the honest silence — a brief that says "0 lines
    short" has spent a line to say nothing, and a card with no caption reads correctly.
    """
    short = [r for r in rows if r.get("state") == "short"]
    if not short:
        return None
    total = sum(r.get("shortfall") or 0 for r in short)
    unit = short[0].get("value_unit") or ""
    return (f"{len(short)} of {len(rows)} funding lines short, "
            f"totalling {total:,.0f} {unit}".rstrip())


def _verdict_eac(rows: list[dict[str, Any]]) -> Optional[str]:
    """The forecast against the budget, by the declared VAC convention.

    ABOVE/BELOW IS A DIRECTION, NOT A JUDGEMENT. `vac` is BAC - EAC and its sign convention is
    declared, so naming which side of the budget the forecast lands on is arithmetic a reader
    could redo. Whether an overrun of this size is ACCEPTABLE is the finance group's call.

    ABSENT WHEN THE FORECAST LANDS ON THE BUDGET — a line saying "0 above budget" spends a
    sentence to say nothing.
    """
    if not rows:
        return None
    row = rows[0]
    vac, unit = row.get("vac"), row.get("value_unit") or ""
    if not vac:
        return None
    side = "below" if vac > 0 else "above"
    # `method_label` — renamed with the row it reads (ruling 5). THIS READ HAS A SILENT DEFAULT,
    # which is why it is called out rather than just edited: had the key been missed here, the
    # caption would have read "forecast: 1,234 USD above budget" instead of naming CPI, and
    # nothing would have gone red. A consumer with a fallback is the one a rename injures
    # quietly, so it is the one to find FIRST, not last.
    return (f"{row.get('method_label', 'forecast')}: {abs(vac):,.0f} {unit} {side} budget".replace(
        "  ", " "))


def _verdict_eac_spread(rows: list[dict[str, Any]]) -> Optional[str]:
    """How far apart the methods land. THE SPREAD IS THE FINDING (R-001).

    Computed from the rows' own exact column, not from the float edge — this is the
    subtraction the money ruling names, and reading `eac` here would make the exact column
    decorative.

    ABSENT WHEN FEWER THAN TWO METHODS ANSWERED, because a spread over one figure is zero by
    construction and reads as agreement rather than as absence.
    """
    exact = [Decimal(r["eac_exact"]) for r in rows if r.get("eac_exact") is not None]
    if len(exact) < 2:
        return None
    unit = rows[0].get("value_unit") or ""
    return (f"{len(exact)} methods span {float(max(exact) - min(exact)):,.0f} {unit}".rstrip())


def _verdict_drivers(rows: list[dict[str, Any]]) -> Optional[str]:
    """The top-ranked driver and its share. Same restatement as the tree's, one level down.

    THE ROWS ARRIVE RANKED, so this reads the first rather than re-sorting — a second ordering
    here could disagree with the one the card draws.
    """
    rows = [r for r in rows if r.get("node_kind") != "other"]
    if not rows:
        return None
    top = rows[0]
    share = top.get("share_of_total")
    if share is None:
        return None
    return (f"{top.get('entity_name', top.get('entity_id'))} accounts for "
            f"{share:.0%} of the variance")


VERDICT: dict[str, Any] = {
    "fin_performance_indices": _verdict_indices,
    "fin_burn_rate": _verdict_burn,
    # ADDED 2026-09-15 to retire `unsummarised`: without these the brief falls back to
    # "reported (see artifact)", which tells a reader the figure exists and not what it is.
    "fin_variance_analysis": _verdict_variance_tree,
    "fin_funding_status": _verdict_funding,
    # THE CENSUS, not the two that were reported. Five verbs fell back to
    # "reported (see artifact)", not two — the brief renders every one of them.
    "fin_eac_calculation": _verdict_eac,
    "fin_variance_drivers": _verdict_drivers,
    # BOUND 2026-09-15, AND THE REASON IT WAS ABSENT WAS NEVER A MISSING VERDICT. The verb was
    # bound to NO ARCHETYPE, so an envelope field it declared survived no passthrough and a
    # standing seal refused it — correctly, and it stayed refused rather than being worked
    # around.
    #
    # `COMPETING_MEASURES` turned out to exist at EVERY layer since 2026-09-11 — projector
    # passthrough, component, contract, glyph — with this verb named in its contract header as
    # its FIRST CONSUMER, and nothing had ever joined the two. The archetype was not missing.
    # The capability row was.
    "fin_eac_comparison":      _verdict_eac_spread,
}

#: Envelope fields a verb emits for ANOTHER reader that its card is ruled NOT to receive. The
#: architect's ruling of 2026-12-11 stopped `verdict` reaching the COMPETING_MEASURES card (its
#: contract never read it; its only draw was the generic disclosure of undeclared keys). The ENVELOPE
#: keeps it: every verb leads with a figure (`test_every_verb_says_what_it_found`), and
#: `iagent_mesh.verdict_of` reads it from any payload. The passthrough seal
#: subtracts these, and a second seal holds each entry to being emitted AND withheld, so a stale
#: entry fails rather than excusing a field nobody sends.
NOT_FOR_THE_CARD: dict[str, frozenset[str]] = {
    "fin_eac_comparison": frozenset({"verdict"}),
}

VALUE_LABEL: dict[str, str] = {
    "fin_variance_analysis":   "Variance",
    "fin_eac_calculation":     "Estimate at completion",
    "fin_performance_indices": "Performance index",
    "fin_burn_rate":           "Spend per period",
    "fin_variance_drivers":    "Contribution to variance",
    "fin_funding_status":      "Unobligated balance",
}


# ─────────────────────────────────────────────────────────────────────────────
# Restatement templates a BUILT-IN's row may declare over its own computed ranking (Q6)
# ─────────────────────────────────────────────────────────────────────────────
#
# THE RULING: "The engine never names a cause and never chooses the selection. It may write a
# sentence restating its own computed ranking, filled from the numbers. Each such sentence is a
# template a row declares. The narrative of why stays a person's."

_RANK_PLACEHOLDER = re.compile(r"^rank([1-9]|10)_(label|contribution|share)$")
_TOP_ALIASES = {"top_label": "rank1_label", "top_contribution": "rank1_contribution",
                "top_share": "rank1_share"}
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")

#: Words whose presence in a template's literal text is refused at load. A TRIPWIRE, NOT A PROOF:
#: a sentence can name a cause without any of them, and one of them can be innocent. It catches
#: the common phrasing so that the refusal names the ruling at the moment somebody writes it.
CAUSE_WORDS = ("because", "due to", "caused", "causes", "driven by", "owing to",
               "as a result of", "reason", "attributable to", "on account of")
_CAUSE_RE = re.compile(r"\b(" + "|".join(re.escape(w) for w in CAUSE_WORDS) + r")\b", re.IGNORECASE)
EXPLANATION_ID_RE = re.compile(r"^[a-z0-9_]+$")


def _rank(rows: list[dict[str, Any]], n: int) -> Optional[dict[str, Any]]:
    """The n-th SERVED row (1-based), or None. IT INDEXES THE SERVED ORDER: it never sorts,
    filters, maxes or picks, because the ranking is the engine's computed order and a second
    ordering here could disagree with the one the card draws."""
    rows = [r for r in rows if r.get("node_kind") != "other"]
    return rows[n - 1] if len(rows) >= n else None


def _drivers_placeholder(name: str, rows: list[dict[str, Any]]) -> Optional[tuple[str, str]]:
    """`(text, served)` for one `fin_variance_drivers` placeholder, or None where the answer
    serves no such field. `served` is the exact served string; `text` is what the sentence says.
    READS THE SERVED ROWS IN SERVED ORDER; NEVER SORTS, FILTERS, MAXES OR PICKS."""
    name = _TOP_ALIASES.get(name, name)
    if name in ("kind", "unit", "total"):
        first = _rank(rows, 1)
        key = {"kind": "property_label", "unit": "value_unit", "total": "variance_total_exact"}[name]
        value = None if first is None else first.get(key)
        if value is None:
            return None
        return (prose_money(Decimal(value)) if name == "total" else str(value)), str(value)
    hit = _RANK_PLACEHOLDER.match(name)
    row = _rank(rows, int(hit.group(1))) if hit else None
    if row is None:
        return None
    what = hit.group(2)
    key = {"label": "entity_name", "contribution": "contribution_exact",
           "share": "share_of_total_exact"}[what]
    value = row.get(key)
    if value is None:
        return None
    text = (str(value) if what == "label" else
            prose_money(Decimal(value)) if what == "contribution" else prose_share(Decimal(value)))
    return text, str(value)


class ExplanationVocabulary(NamedTuple):
    """The closed placeholder set of one built-in verb, and how each is read from its served rows."""
    names: frozenset[str]
    resolve: Callable[[str, list[dict[str, Any]]], Optional[tuple[str, str]]]


#: Built-in verb -> its vocabulary. A built-in with no entry cannot carry `explanations`.
EXPLANATION_VOCABULARY: dict[str, ExplanationVocabulary] = {
    "fin_variance_drivers": ExplanationVocabulary(
        frozenset({"kind", "unit", "total", *_TOP_ALIASES,
                   *(f"rank{n}_{w}" for n in range(1, 11)
                     for w in ("label", "contribution", "share"))}),
        _drivers_placeholder),
}


def check_explanation_template(verb: str, template: str) -> None:
    """Refuse a template at LOAD. ValueError naming the fault; the caller names the row and id.

    Refused: an empty template; an unbalanced or nested brace; a format spec or conversion inside
    a placeholder (`{total:.0f}`, `{x!r}`); a placeholder outside the verb's vocabulary; and a
    CAUSE word in the literal text. THE CAUSE CHECK IS A TRIPWIRE, NOT A PROOF.
    """
    vocab = EXPLANATION_VOCABULARY[verb].names
    if not isinstance(template, str) or not template.strip():
        raise ValueError("the template is empty")
    literal, i = [], 0
    while i < len(template):
        ch = template[i]
        if ch == "}":
            raise ValueError("unbalanced brace: a `}` with no `{`")
        if ch != "{":
            literal.append(ch)
            i += 1
            continue
        end = template.find("}", i + 1)
        if end == -1:
            raise ValueError("unbalanced brace: a `{` is never closed")
        inner = template[i + 1:end]
        if "{" in inner:
            raise ValueError("nested brace: a placeholder holds no other brace")
        if ":" in inner or "!" in inner:
            raise ValueError(f"placeholder {{{inner}}} carries a format spec or conversion; the "
                             f"formatting is the engine's, one formatter, not the row's")
        if inner not in vocab:
            raise ValueError(f"unknown placeholder {{{inner}}}; {verb} offers {sorted(vocab)}")
        literal.append(" ")
        i = end + 1
    hit = _CAUSE_RE.search("".join(literal))
    if hit:
        raise ValueError(f"the literal text says {hit.group(1).lower()!r}: \"the narrative of why "
                         f"stays a person's\" (the architect's ruling, Q6); a template restates "
                         f"the ranking and names no cause")


def explanations_for(verb: str, declared: tuple[tuple[str, str], ...],
                     rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """`(explanations, withheld)` for a built-in's declared templates over its served rows, each
    in declared order. A template with a placeholder the answer serves no field for (fewer ranked
    rows than N, no rows, no share) is WITHHELD with its reason, never partly filled.

    THE FILL NEVER SORTS, FILTERS, MAXES OR PICKS: it indexes the served order.
    """
    resolve = EXPLANATION_VOCABULARY[verb].resolve
    done: list[dict[str, Any]] = []
    withheld: list[dict[str, Any]] = []
    for ident, template in declared:
        texts: dict[str, str] = {}
        filled: dict[str, str] = {}
        missing: list[str] = []
        for name in dict.fromkeys(_PLACEHOLDER.findall(template)):
            got = resolve(name, rows)
            if got is None:
                missing.append(name)
                continue
            texts[name], filled[name] = got
        if missing:
            withheld.append({"id": ident, "reason": "the answer serves no field for "
                             + ", ".join("{" + n + "}" for n in missing)})
        else:
            done.append({"id": ident, "filled_from": filled,
                         "text": _PLACEHOLDER.sub(lambda m: texts[m.group(1)], template)})
    return done, withheld


# ─────────────────────────────────────────────────────────────────────────────
# Shared arithmetic — one implementation, so two verbs cannot disagree about CPI
# ─────────────────────────────────────────────────────────────────────────────

#: The money fields `fin_variance_drivers` computes. DERIVED FROM WHAT THE VERB SUBTRACTS,
#: not from everything that looks like an amount: `bac` arrives from the seed unchanged and is
#: passed through, so it is a value this verb REPORTS rather than one it PRODUCES, and the
#: money ruling scopes to producers and to consumers that subtract or compare.
_DRIVER_MONEY_FIELDS = ("contribution", "bcws", "bcwp", "acwp", "variance_total")

#: The money fields `fin_performance_indices` computes. The two VARIANCES are why this verb is
#: in scope at all -- they are subtractions -- and the six quantities are the operands they and
#: the four indices were taken over, carried so a consumer can check the response against
#: itself without a second implementation of the verb.
_INDEX_MONEY_FIELDS = ("bcws", "bcwp", "acwp", "cum_bcws", "cum_bcwp", "cum_acwp",
                       "cost_variance", "schedule_variance")

#: The ratio fields `fin_performance_indices` passes to `_emit_money` (read at its call below, so
#: the row-field table cannot name a ratio the call does not quantize).
_INDEX_RATIO_FIELDS = ("cpi", "spi", "cum_cpi", "cum_spi")

#: The literal keys `index_series.build` puts on a row beside the money and ratio fields.
_INDEX_LITERAL_FIELDS = ("period", "scope_label", "amount_unit")


def _emitted_fields(money: tuple[str, ...], ratio: tuple[str, ...],
                    literal: tuple[str, ...]) -> frozenset[str]:
    """The keys a row carries after `_emit_money`: every literal key, every money and ratio field,
    and the `<field>_exact` string `_emit_money` writes beside each of those two kinds."""
    return frozenset(literal) | frozenset(money) | frozenset(ratio) | frozenset(
        f"{k}_exact" for k in (*money, *ratio))


#: THE FIELDS A CDRL EXPORT PROFILE MAY NAME ON A BUILT-IN VERB, per verb. Derived statically from
#: the code that emits the row (the money tuple, the `ratio_fields` and the row's literal keys), so a
#: profile naming a field the verb never returns is refused at LOAD. A verb absent here cannot be a
#: CDRL source. `tests/finance/test_a_cdrl_is_an_export_profile.py` runs each verb on the seed state
#: and asserts its rows carry every declared field, so this table cannot drift from the code.
ROW_FIELDS: dict[str, frozenset[str]] = {
    "fin_performance_indices": _emitted_fields(
        _INDEX_MONEY_FIELDS, _INDEX_RATIO_FIELDS, _INDEX_LITERAL_FIELDS),
}

#: The money fields `fin_burn_rate` computes. `trailing_rate` IS money -- an amount per period,
#: not a ratio -- so it quantizes with the rest; `runway_periods` is a count of periods and is
#: handled as a ratio. The two sit beside each other and are different kinds, which is the
#: distinction this table exists to record rather than leave to a reader's inference.
_BURN_MONEY_FIELDS = ("burn", "planned", "variance_to_plan", "cum_burn", "cum_planned",
                      "budget_remaining", "trailing_rate")

#: The money fields `fin_eac_calculation` computes. `vac` and `etc` are the two SUBTRACTIONS
#: that put this verb in the money ruling's scope; `eac` is the forecast they are taken from,
#: and the four quantities are the operands all three were computed over -- carried so a
#: consumer can check the response against itself.
_EAC_MONEY_FIELDS = ("eac", "vac", "etc", "bac", "bcws", "bcwp", "acwp")

#: The money fields `fin_funding_status` computes. FIVE of them are subtractions -- shortfall,
#: gap, at_risk and the two balances -- and the rest are the operands they were taken over,
#: carried under BOTH vocabularies because the grid publishes each cell twice.
_FUNDING_MONEY_FIELDS = ("required", "committed", "secured", "shortfall", "gap", "at_risk",
                         "authorized", "obligated", "expended",
                         "unobligated_balance", "unexpended_balance")

#: The money fields `fin_variance_analysis` computes on EVERY node. `variance` and `residual`
#: are the two subtractions; the three quantities are the operands they were taken over.
_TREE_MONEY_FIELDS = ("variance", "residual", "bcws", "bcwp", "acwp")


def _emit_money_tree(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`_emit_money` over a NESTED result.

    THE FLAT HELPER REACHES ONLY THE ROOT, and a tree whose root carries floats while its
    contributors carry Decimals is the worst of both: it type-checks at the top, and a consumer
    summing the children against the parent gets a TypeError three levels down. The standing
    seal found exactly that when this pass first converted the quantities without an edge.
    """
    for node in nodes:
        _emit_money([node], money_fields=_TREE_MONEY_FIELDS,
                    ratio_fields=("share_of_root",))
        if node.get("contributors"):
            _emit_money_tree(node["contributors"])
    return nodes


def _emit_money(
    rows: list[dict[str, Any]],
    *,
    money_fields: tuple[str, ...],
    ratio_fields: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Convert the exact figures to the edge representation the cards read.

    EVERY MONEY FIELD CARRIES AN EXACT STRING BESIDE THE FLOAT, which is engine-cost's pattern
    and `fin_eac_comparison`'s, and it satisfies both halves of the money ruling: the
    producer's authoritative figure is Decimal, and a renderer that only displays takes the
    float at the edge. Anything that SUBTRACTS should read the `_exact` column.

    ⚠ THE FLOATS ARE QUANTIZED TO THE CENT AND THAT IS A DELIBERATE VALUE CHANGE. The inline
    form emitted a raw float subtraction, which could carry more precision than a cent. A row
    carrying more precision than the figure it is summarised against is the card disagreeing
    with its own caption — the defect the EAC pass found between its rows and its summary.

    THE RATIO IS NOT QUANTIZED. A share is a factor, not an amount; rounding it would change
    the arithmetic rather than present it. It is computed from the EXACT figures and not from
    the float edge — reading the edge would make the exact column decorative, carried and then
    unused by the one calculation that needed it.
    """
    for row in rows:
        for key in money_fields:
            value = row.get(key)
            if isinstance(value, Decimal):
                exact = _money(value)
                row[f"{key}_exact"] = str(exact)
                row[key] = float(exact)
        # RATIOS ARE NOT QUANTIZED, and they are carried exact for the same reason money is:
        # a consumer that compares two indices should read the authority, not the float edge.
        for key in ratio_fields:
            value = row.get(key)
            if isinstance(value, Decimal):
                row[f"{key}_exact"] = str(value)
                row[key] = float(value)
    return rows


def _totals_exact(
    state: FinanceState, wp_ids: set[str], window: Optional[list[FiscalPeriod]]
) -> tuple[Decimal, Decimal, Decimal]:
    """`_totals` in Decimal. THE SAME SUM, NOT A ROUNDED ONE.

    ADDED BESIDE `_totals` RATHER THAN REPLACING IT, deliberately. `_totals` has callers across
    five other verbs, and converting it would make this a change to verbs nobody is checking in
    this commit — the entanglement ADR-0053 §7 refuses one level up. When the remaining verbs
    take their own Decimal pass this becomes the only implementation and `_totals` goes.

    `Decimal(str(f))` RATHER THAN `Decimal(f)`, and the difference is the whole point: the
    former reads the decimal literal a human wrote, the latter reads the binary approximation
    of it. They agree only where the value is exactly representable — which for this seed is
    everywhere, measured at 162 of 162 money facts, and the seal beside this keeps it true. If
    that ever fails the fix is Decimal IN THE SEED, not more conversion here: exactness painted
    over drifted inputs looks compliant and is not.
    """
    facts = state.facts_for(wp_ids, window)
    return (
        sum((Decimal(str(f.bcws)) for f in facts), Decimal("0")),
        sum((Decimal(str(f.bcwp)) for f in facts), Decimal("0")),
        sum((Decimal(str(f.acwp)) for f in facts), Decimal("0")),
    )


def _totals(
    state: FinanceState, wp_ids: set[str], window: Optional[list[FiscalPeriod]]
) -> tuple[float, float, float]:
    """Cumulative (BCWS, BCWP, ACWP) over the given work packages and periods.

    CUMULATIVE IS COMPUTED, NEVER STORED. The seed holds period amounts only; every
    to-date figure in this engine is a sum over the declared period order. A stored cumulative field
    beside them would be a second writer for a fact that already has one.
    """
    facts = state.facts_for(wp_ids, window)
    return (
        sum(f.bcws for f in facts),
        sum(f.bcwp for f in facts),
        sum(f.acwp for f in facts),
    )


#: WHICH SIGN IS FAVOURABLE, PER VARIANCE KIND — the convention as DATA, so a verdict is
#: derived from it rather than from a sign test written out at each call site.
#:
#: ⛔ THIS TABLE IS THE THING TO MUTATE. `favourable` must follow the CONVENTION, not the sign:
#: flip an entry here and every verdict in the fleet flips with it; flip a sign somewhere else
#: and none of them do. That difference is what the seal in tests/finance/ asserts, and it is
#: the reason this is a dict rather than `variance > 0` written inline.
#:
#: Both kinds are True because both are BCWP-minus-something (see `_variance` below): work
#: claimed beyond what it cost, or beyond what was scheduled. A convention where an under-run
#: is unfavourable is a real one in some shops — it would be a `False` here, and nothing else
#: in the engine would change.
_FAVOURABLE_WHEN_POSITIVE: dict[str, bool] = {"cost": True, "schedule": True}


def _is_favourable(kind: str, variance: Optional[float]) -> Optional[bool]:
    """The producer's VERDICT on a variance. None means NEUTRAL, deliberately.

    A card must never infer this from the number: the same `+120000` is favourable under one
    convention and unfavourable under another, and the card knows neither. So the verdict
    travels with the datum, or the node renders gray.

    EXACTLY ZERO IS NEUTRAL rather than favourable. A package precisely on budget has not done
    well, it has done what was planned, and colouring it green would overstate it — the same
    honest-absence rule the rest of this engine follows.
    """
    if variance is None:
        return None
    if kind not in _FAVOURABLE_WHEN_POSITIVE:
        raise NotInModel(f"no favourability convention for a {kind!r} variance")
    if variance == 0:
        return None
    return (variance > 0) is _FAVOURABLE_WHEN_POSITIVE[kind]


def _variance(kind: str, bcws: float, bcwp: float, acwp: float) -> float:
    """CV or SV. Sign convention: NEGATIVE IS UNFAVOURABLE, which is the standard's.

    Stated here once because the two variances answer different questions with the same
    word: cost variance asks what the claimed work cost against its budget, schedule
    variance asks how much of the planned work was claimed at all. A single "variance"
    figure cannot say both, and this seed contains a package that is late and on cost
    beside one that is on schedule and badly over cost precisely so that is visible.
    """
    if kind == "cost":
        return bcwp - acwp
    if kind == "schedule":
        return bcwp - bcws
    raise NotInModel(f"cannot compute a {kind!r} variance; kinds are cost and schedule")


def _ratio(numerator: float, denominator: float) -> Optional[float]:
    """A performance index, or None where the denominator is zero.

    NONE, NOT 1.0 AND NOT 0.0. A period in which nothing was spent has no cost performance
    index — the ratio is undefined, not perfect and not catastrophic. Both of the tempting
    substitutes are assertions about performance that nobody made, and both would be
    charted as a real point on a trend line.
    """
    if denominator == 0:
        return None
    return numerator / denominator


def _require_program(state: FinanceState, program_id: str) -> Any:
    return state.program(program_id)


# ─────────────────────────────────────────────────────────────────────────────
# 1. fin_variance_analysis  ->  fin:VarianceDecomposition
# ─────────────────────────────────────────────────────────────────────────────
#
# ONE VERB, NOT A CHAIN (ADR-0045 Decision 3). The recursive playbook — decompose the
# variance, drill into the drivers, recurse until explained — is many steps and ONE
# QUESTION. The caller asks one thing; the recursion is this function's implementation, not
# the caller's problem, and exposing it as three chained verbs would make the caller
# responsible for a traversal policy they have no basis to choose.

def fin_variance_analysis(
    state: FinanceState,
    *,
    program_id: str,
    variance_kind: Literal["cost", "schedule"] = "cost",
    window: Optional[list[FiscalPeriod]] = None,
    materiality: float = 0.05,
    max_depth: int = 3,
) -> list[dict[str, Any]]:
    """Decompose a variance into the parts that produced it, recursing until explained.

    ⛔ THE SIGN CONVENTION, STATED HERE BECAUSE THE NEXT READER WILL ASSUME THE OPPOSITE:
    **NEGATIVE IS UNFAVOURABLE.** A cost variance is BCWP - ACWP, so a negative number means
    the work claimed cost more than it was budgeted — over budget. Every node carries
    `favourable` computed from `_FAVOURABLE_WHEN_POSITIVE`, never from the sign at the call
    site, so a shop with the opposite convention changes one table entry and every verdict in
    the fleet follows.

    AND THE TWO SIGNS ON A NODE CAN DISAGREE. A favourable child inside an unfavourable parent
    has a POSITIVE `variance` and a NEGATIVE `share_of_root`. On this seed, Systems Engineering
    is +120,000 inside a -1,130,000 root. A card colouring from either number alone would be
    right about half the tree, which is the whole reason the verdict is emitted rather than
    inferred.

    THE NESTING IS THE ANSWER. A variance stated without what produced it is a number
    nobody can act on, so the decomposition is the output type rather than a rendering
    choice — which is also why this returns a one-element list holding a TREE rather than a
    flat row set. The single element is the program; its `contributors` are the control
    accounts that matter; theirs are the work packages.

    WHEN THE RECURSION STOPS, and each reason is reported on the node in `stop_reason`
    rather than left for a reader to infer from an absent list:

      * `explained`     — the node's own variance is immaterial against the root's, so
                          drilling further would enumerate noise.
      * `leaf`          — a work package has nothing beneath it in this model.
      * `depth`         — `max_depth` reached. Reported, never silent: a truncated tree
                          that looks complete is the failure this field exists to prevent.

    `materiality` IS A FRACTION OF THE ROOT VARIANCE, not of the parent's. Against the
    parent, a $1,000 variance inside a $2,000 account is 50% and drills; against the root it
    is noise. The root is the question that was asked, so the root is the scale that matters.
    """
    program = _require_program(state, program_id)
    periods = periods_in(window)
    if not 0 < materiality < 1:
        raise NotInModel(
            f"materiality must be a fraction between 0 and 1, got {materiality!r}"
        )

    all_wps = {w.wp_id for w in state.work_packages
               if w.ca_id in {c.ca_id for c in state.accounts_of(program_id)}}
    # An answer names only the periods it read (ruled 2026-12-16): the count is of the periods in `periods` that
    # hold a fact, never of the calendar or of the window asked; counted as `_as_of` counts EAC's reported_periods.
    periods_read = len({f.period for f in state.facts_for(all_wps, periods)})
    # DECIMAL FROM HERE DOWN (ADR-0053 section 7 step 2). This verb produces
    # `variance` and `residual`, both subtractions. The ROOT is converted here and
    # every node below inherits it, so one boundary serves the whole tree.
    root_bcws, root_bcwp, root_acwp = _totals_exact(state, all_wps, periods)
    root_variance = _variance(variance_kind, root_bcws, root_bcwp, root_acwp)
    # THE FRACTION IS CONVERTED AT THE SAME BOUNDARY AS THE MONEY. `Decimal * float` raises,
    # so a Decimal root variance and a float materiality cannot meet -- found by this step-2
    # pass, not by reading the module, whose "type-agnostic" claim held for +, - and / between
    # LIKE types and not for a magnitude multiplied by a fraction.
    floor = decomposition_policy.materiality_floor(
        root_variance, Decimal(str(materiality)))

    def node(
        level: str, entity_id: str, entity_name: str, wp_ids: set[str],
        depth: int, extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        bcws, bcwp, acwp = _totals_exact(state, wp_ids, periods)
        variance = _variance(variance_kind, bcws, bcwp, acwp)
        rec: dict[str, Any] = {
            "level": level,
            "entity_id": entity_id,
            "entity_name": entity_name,
            "variance_kind": variance_kind,
            "variance": variance,
            # THE PRODUCER'S VERDICT, on the root and on every contributor. The card colours
            # from THIS and never from the sign — and note why that matters on this exact row:
            # a favourable contributor inside an unfavourable root carries a POSITIVE variance
            # and a NEGATIVE share_of_root, so the two signs on one node disagree. A card
            # choosing either would be right about half the tree. Measured on the seed:
            # Systems Engineering is +120,000 inside a -1,130,000 root.
            "favourable": _is_favourable(variance_kind, variance),
            "share_of_root": decomposition_policy.share_of_root(
                variance, root_variance),
            "bcws": bcws, "bcwp": bcwp, "acwp": acwp,
            "value_unit": program.value_unit,
            "period_count": periods_read,
        }
        if extra:
            # None is a field the state's source does not carry: absent, as the drivers drop it.
            rec.update({k: v for k, v in extra.items() if v is not None})

        children = _children_of(level, entity_id)
        # THE POLICY IS THE MODULE'S; the traversal stays here because it needs state.
        # SAY SO when a tree is truncated: a depth-limited tree and one that genuinely ended
        # look identical from the outside, and only one of them is a complete answer.
        reason = decomposition_policy.stop_reason(
            has_children=bool(children), variance=variance, floor=floor,
            depth=depth, max_depth=max_depth,
        )
        if reason != "decomposed":
            rec["stop_reason"] = reason
        else:
            kids = [
                node(child_level, cid, cname, cwps, depth + 1, cextra)
                for child_level, cid, cname, cwps, cextra in children
            ]
            # MATERIAL CHILDREN ONLY, and the immaterial remainder is REPORTED rather than
            # dropped. Contributors that do not sum to their parent's variance is the
            # arithmetic lie this engine is most likely to tell, so the residual is a row.
            material, residual = decomposition_policy.partition(
                kids, variance=variance, floor=floor)
            rec["contributors"] = material
            if abs(residual) > 0:
                rec["residual"] = residual
                dropped = decomposition_policy.immaterial_count(kids, material)
                rec["residual_note"] = (
                    f"{dropped} contributor(s) below the "
                    f"{materiality:.0%} materiality floor, netting "
                    f"{residual:,.0f} {program.value_unit}"
                )
            rec["stop_reason"] = "decomposed"
        return rec

    def _children_of(level: str, entity_id: str):
        if level == "program":
            return [
                ("control_account", c.ca_id, c.name,
                 {w.wp_id for w in state.packages_of(c.ca_id)},
                 {"wbs_id": c.wbs_id, "obs_id": c.obs_id, "bac": c.bac})
                for c in state.accounts_of(entity_id)
            ]
        if level == "control_account":
            return [
                ("work_package", w.wp_id, w.name, {w.wp_id},
                 # THE TECHNIQUE TRAVELS WITH THE PACKAGE, because it changes what the
                 # number means. A schedule variance on a level-of-effort package is
                 # structurally zero and analytically meaningless; a reader who cannot see
                 # the technique cannot know that.
                 {"technique": w.technique, "bac": w.bac})
                for w in state.packages_of(entity_id)
            ]
        return []

    return _emit_money_tree([node("program", program.program_id, program.name, all_wps, depth=0,
                                  extra={"bac": program.bac})])


# ─────────────────────────────────────────────────────────────────────────────
# 2. fin_eac_calculation  ->  fin:EstimateAtCompletion
# ─────────────────────────────────────────────────────────────────────────────
#
# METHOD IS MANDATORY AND HAS NO DEFAULT (ADR-0045). This is the engine's designed refusal
# and its demo beat, so it is worth being exact about where the refusal lives.
#
# `method: EACMethod` carries NO DEFAULT, which is what makes `slots_for` declare it
# `spoken-mandatory` with the three values read out of the `Literal`. The router therefore
# knows the slot is missing — the information gap this fleet's `NO_VERB_CLASSIFIED`
# symptom was hiding — and the route refuses BY NAME before the call is made, using the
# declaration itself to build the message so it cannot drift from the signature.
#
# The check below is the SECOND gate, not the first, and it is here because ADR-0045 says
# the behaviour "must be written into the verb, not left to the caller's discipline." A
# caller reaching this function directly gets the same refusal the router gives.

#: Read out of the `Literal`, never re-typed. A fourth formula added to `EACMethod` appears
#: in the refusal message, in the slot declaration and in the validation on the same edit.
EAC_METHODS: tuple[str, ...] = get_args(EACMethod)

#: The formula each method applies, stated in the response beside the number it produced.
#: A forecast that does not carry its method is not an estimate at completion, it is a
#: figure — and the whole argument for the mandatory slot is that the figure alone is
#: ambiguous by up to 13% of the budget on this very seed.
EAC_FORMULA: dict[str, str] = {
    "CPI": "EAC = BAC / CPI",
    "CPI_SPI": "EAC = ACWP + (BAC - BCWP) / (CPI x SPI)",
    "REMAINING_AT_BUDGET": "EAC = ACWP + (BAC - BCWP)",
}


def _periods_to_project(state: FinanceState, wp_ids: set[str],
                        window: Optional[list[FiscalPeriod]]) -> list[FiscalPeriod]:
    """What a forecast is projected from: everything through the window's last period. A forecast adds the
    work still to do to the money ALREADY SPENT, so leaving out the spending before the window understates
    both. A window with nothing reported in it is still summed alone, so it is refused as it always was."""
    asked = periods_in(window)
    return periods_through(window) if any(_totals_exact(state, wp_ids, asked)) else asked


def _as_of(state: FinanceState, wp_ids: set[str], summed: list[FiscalPeriod]) -> tuple[Optional[FiscalPeriod], int]:
    """`(the last period read, how many were read)`: what an estimate is "as of". Never a period asked and not
    read: asked through two periods past the last with facts (or asked nothing, over a calendar running past
    it), the estimate was projected from that last period with facts, so that is the period it names."""
    read = {f.period for f in state.facts_for(wp_ids, summed)}
    return next((p for p in reversed(summed) if p in read), None), len(read)


def fin_eac_calculation(
    state: FinanceState,
    *,
    program_id: str,
    method: EACMethod,
    window: Optional[list[FiscalPeriod]] = None,
) -> list[dict[str, Any]]:
    """Forecast total cost at completion by ONE NAMED METHOD. There is no default.

    The three formulas disagree materially on the same program — on this engine's own
    notional seed they span $13.13M, $14.15M and $14.79M against a $12.00M budget, a spread
    of $1.66M, about 14% of BAC. Choosing one silently is choosing an answer, and the answer
    is a number somebody repeats in a meeting.

    Which is why a bare "what's the EAC" is REFUSED, with the refusal naming the choice.
    """
    if method is None or method not in EAC_METHODS:
        # NAMES THE CHOICE, NOT THE FIELD. "missing required parameter: method" is a dead
        # end wearing a gate's clothes; a refusal that does not say what would fix it costs
        # the asker a round trip to find out.
        raise MethodRequired(EAC_METHODS)

    program = _require_program(state, program_id)
    wp_ids = {w.wp_id for w in state.work_packages
              if w.ca_id in {c.ca_id for c in state.accounts_of(program_id)}}
    # DECIMAL FROM HERE DOWN (ADR-0053 section 7 step 2). This verb PRODUCES `vac`
    # (BAC - EAC) and `etc` (EAC - ACWP) -- two subtractions, so the money ruling scopes
    # it by its own test. `_ratio` divides Decimals and returns one, so cpi, spi and
    # percent_complete come back exact too, and the module is type-agnostic so it needed
    # no change at all.
    summed = _periods_to_project(state, wp_ids, window)
    as_of, read = _as_of(state, wp_ids, summed)
    bcws, bcwp, acwp = _totals_exact(state, wp_ids, summed)
    bac = Decimal(str(program.bac))

    cpi = _ratio(bcwp, acwp)
    spi = _ratio(bcwp, bcws)

    # THIS VERB GATHERS AND REFUSES; THE MODULE COMPUTES (ADR-0053 §1, extracted 2026-09-15
    # behaviour-preserving). The three formulas are the unit a §2 registry row points at, and
    # §2a's transcription seal compares that row's clause against `eac_formulas.FORMULA`.
    eac: Optional[float] = eac_formulas.estimate_at_completion(
        method, bac=bac, bcwp=bcwp, acwp=acwp, cpi=cpi, spi=spi,
    )

    if eac is None:
        # UNDEFINED IS NOT ZERO. With no cost or schedule performance reported there is no
        # index to project forward, and every substitute figure would be an invention.
        raise NotInModel(
            f"cannot compute a {method} estimate at completion for {program_id}: no "
            f"performance has been reported in the requested periods, so there is no index "
            f"to project. A different method or a wider window may be answerable."
        )

    return _emit_money([{
        "program_id": program.program_id,
        "program_name": program.name,
        # THE METHOD AND ITS FORMULA RIDE ON THE ROW. Not metadata: they are the half of
        # the answer that makes the number interpretable, and a card that shows the figure
        # without them reproduces exactly the ambiguity the mandatory slot exists to refuse.
        #
        # `method_label`, NOT `method` — ruling 5, 2026-09-26. Do not rename it back. Across
        # the fleet `method` names an OBJECT: the method BLOCK whose shape is declared once in
        # `tests/_method_block_contract.py` for every engine that emits one. This row carried
        # the same key holding a STRING, so one key had two types depending on which producer
        # you read, and a consumer that reaches for `row.method` expecting the block gets a
        # string it can destructure into a plausible EMPTY block instead of an error. The
        # INPUT slot stays `method` (see `slots_for` above): the slot is the question, this is
        # the answer, and only the answer collided.
        "method_label": method,
        "formula": EAC_FORMULA[method],
        "eac": eac,
        # vac, etc and percent_complete follow from the forecast and are derived together, so
        # a change to one cannot silently disagree with its neighbours.
        **eac_formulas.derived(eac, bac=bac, acwp=acwp, bcwp=bcwp, ratio=_ratio),
        "bac": bac, "bcws": bcws, "bcwp": bcwp, "acwp": acwp,
        "cpi": cpi, "spi": spi,
        "as_of_period": as_of,
        "reported_periods": read,
        "value_unit": program.value_unit,
        "scope_label": program.name,
    }],
        money_fields=_EAC_MONEY_FIELDS,
        # THE INDICES AND THE PROGRESS FRACTION ARE RATIOS -- factors, not amounts -- so they
        # are carried exact but NOT quantized. Rounding percent_complete to the cent would be
        # putting a currency on a proportion.
        ratio_fields=("cpi", "spi", "percent_complete"),
    )


# ─────────────────────────────────────────────────────────────────────────────
# 2b. fin_eac_comparison  ->  fin:EstimateAtCompletionComparison   (FORECAST_MEASURE)
# ─────────────────────────────────────────────────────────────────────────────
#
# R-001's CONSEQUENCE LINE. The ruling says all three methods belong on one panel because
# "pinning hides the divergence that is the finding" — and it was UNSATISFIABLE from the day it
# was ruled, because `fin_eac_calculation` takes one `method` Literal and refuses anything else.
# One panel is one invocation is one method. A ruling with no verb that can satisfy it is a
# ruling the system cannot keep, and the finance panel has been labelling `method: CPI` on
# screen as a placeholder in the meantime.
#
# WHY THIS DOES NOT WEAKEN THE MANDATORY SLOT. R-001's own scope test is whether a reader shown
# the panel would want to know a choice was made. Asked for ONE forecast, that reader would —
# so `fin_eac_calculation` keeps refusing without a method. Asked for the COMPARISON, no choice
# is being made on their behalf, and there is nothing to disclose. The two verbs answer
# different questions and the slot is mandatory on exactly the one where a choice occurs.

def fin_eac_comparison(
    state: FinanceState,
    *,
    program_id: str,
    window: Optional[list[FiscalPeriod]] = None,
) -> list[dict[str, Any]]:
    """All three estimates at completion, side by side, with the spread stated.

    NO `method` SLOT, deliberately: this verb exists because choosing one is what R-001 refuses.

    THE SPREAD IS CARRIED, NOT LEFT TO THE READER. On this engine's notional seed the three
    methods span $13.13M / $14.15M / $14.79M against a $12.00M budget — about 14% of BAC. A
    panel that shows three numbers and makes the reader subtract has published the figures and
    withheld the finding.

    AN UNDEFINED METHOD KEEPS ITS ROW. `fin_eac_calculation` raises when an index is missing,
    which is right for a single answer. Here, dropping the row would silently turn a
    three-method comparison into a two-method one — and the divergence is the point, so a
    quietly shorter panel is the specific failure this verb exists to prevent. The row carries
    `eac: null` and the reason it could not be computed.
    """
    program = _require_program(state, program_id)
    wp_ids = {w.wp_id for w in state.work_packages
              if w.ca_id in {c.ca_id for c in state.accounts_of(program_id)}}
    summed = _periods_to_project(state, wp_ids, window)
    as_of, read = _as_of(state, wp_ids, summed)
    bcws, bcwp, acwp = _totals(state, wp_ids, summed)
    bac = program.bac
    cpi = _ratio(bcwp, acwp)
    spi = _ratio(bcwp, bcws)

    # DECIMAL, BECAUSE THIS VERB SUBTRACTS. The money ruling scopes exactness to producers and
    # to any consumer that SUBTRACTS OR COMPARES, and the spread below is a subtraction of two
    # figures near 10^7 — the worst place in the fleet for float drift, because the finding IS
    # the difference rather than either operand.
    #
    # MEASURED BEFORE RELIED ON: all 108 money facts in this seed are exactly representable —
    # `Decimal(v) == Decimal(str(v))` for every one — so converting at this boundary is lossless
    # and not exactness painted over inputs that already drifted. If the seed ever carries a
    # value that fails that check, this conversion becomes a lie and the seal below says so.
    _D = lambda x: Decimal(str(x))          # noqa: E731 - one-line boundary conversion
    d_bac, d_bcws, d_bcwp, d_acwp = _D(bac), _D(bcws), _D(bcwp), _D(acwp)
    d_cpi = (d_bcwp / d_acwp) if d_acwp else Decimal("0")
    d_spi = (d_bcwp / d_bcws) if d_bcws else Decimal("0")

    def compute(method: str) -> tuple[Optional[Decimal], Optional[str]]:
        """ONE IMPLEMENTATION OF THE FORMULAS, in `eac_formulas` (ADR-0053 §2, 2026-09-15).

        THIS VERB CARRIED ITS OWN COPY until now — three formulas reimplemented in Decimal,
        agreeing with `fin_eac_calculation`'s by luck rather than by construction, and NOT
        covered by §2a's transcription seal even though these are the three figures a customer
        sees side by side. A registry row would have made the module authoritative while this
        verb went on computing from something nobody transcribed.

        THE REASON STAYS HERE, AND THAT IS THE POINT OF THE SPLIT. This verb keeps an undefined
        method's ROW with a reason; `fin_eac_calculation` raises. The difference is deliberate —
        a comparison that dropped a method would show two forecasts where three were asked for —
        so the module reports WHICH INDEX is missing and this verb writes the sentence.
        """
        eac = eac_formulas.estimate_at_completion(
            method, bac=d_bac, bcwp=d_bcwp, acwp=d_acwp, cpi=d_cpi, spi=d_spi)
        if eac is not None:
            return eac, None
        missing = eac_formulas.missing_index(method, cpi=d_cpi, spi=d_spi)
        if method == "CPI":
            return None, "no cost performance reported, so there is no CPI to project"
        return None, f"no {missing} could be derived from the reported periods"

    rows: list[dict[str, Any]] = []
    for method in EAC_METHODS:
        eac, why = compute(method)
        rows.append({
            "program_id": program.program_id,
            "program_name": program.name,
            # ONE ROW PER METHOD, each carrying its own formula — the half of the answer that
            # makes the number interpretable, and the reason three rows read as three forecasts
            # rather than as one figure repeated.
            #
            # `method_label`, NOT `method` — ruling 5, 2026-09-26; the reason is written out at
            # `fin_eac_calculation`'s row above. Here the collision is worse, not better: the
            # loop variable IS named `method`, so the old key read as self-evidently right.
            "method_label": method,
            "formula": EAC_FORMULA[method],
            # THE EXACT FIGURE AND THE EDGE FIGURE, both, which is the cost engine's pattern:
            # the authoritative money is a quantized Decimal STRING and the float is what a
            # renderer that only displays may take. A card bound to `eac`/`value` keeps working;
            # anything that SUBTRACTS should read `eac_exact`.
            "eac_exact": None if eac is None else str(_money(eac)),
            # QUANTIZED, like the summary that reads it. Money displays to the cent, and a
            # row float carrying more precision than the summary derived from it is the
            # card disagreeing with its own caption.
            "eac": None if eac is None else float(_money(eac)),
            # THE STRUCTURAL NAME BESIDE THE DOMAIN ONE — Engine F's own rule, and the reason
            # cortex needed an alias: COMPETING_MEASURES is structurally named because three
            # inflation indices want this card and none of them has an "eac". Emitting both
            # means the card reads its own vocabulary and an analyst reading the payload still
            # sees theirs, which is the translation layer ADR-0045 refused at the ontology
            # layer for the same reason. `value` is the card's structural alias of `eac`,
            # carried on the wire only; the output row declares the figure once, as `eac`.
            "value": None if eac is None else float(_money(eac)),
            "vac_exact": None if eac is None else str(_money(d_bac - eac)),
            "etc_exact": None if eac is None else str(_money(eac - d_acwp)),
            "vac": None if eac is None else float(_money(d_bac - eac)),
            "etc": None if eac is None else float(_money(eac - d_acwp)),
            "unavailable_reason": why,
            "bac": bac, "bcws": bcws, "bcwp": bcwp, "acwp": acwp,
            "cpi": cpi, "spi": spi,
            "percent_complete": _ratio(bcwp, bac),
            "as_of_period": as_of,
            "reported_periods": read,
            "value_unit": program.value_unit,
            "scope_label": program.name,
        })

    answered = [r["eac"] for r in rows if r["eac"] is not None]
    # THIS PANEL CANNOT COME BACK EMPTY, and the reason is worth stating rather than guarding.
    # `REMAINING_AT_BUDGET` projects NO INDEX — it is ACWP + (BAC - BCWP), arithmetic over
    # figures that always exist — so it is answerable whenever the program is. The other two
    # divide by CPI or by CPI x SPI and can be undefined.
    #
    # I FIRST WROTE A REFUSAL FOR "every method undefined" AND IT WAS UNREACHABLE. A guard that
    # cannot fire is the declared-but-unwired shape, and it reads as a safeguard to anyone
    # maintaining this. The invariant is asserted instead, so if a future method makes it false
    # the assertion names it at the point it breaks.
    assert answered, (
        "no method produced a figure, which should be impossible while REMAINING_AT_BUDGET "
        "projects no index - a method list or a formula has changed"
    )

    # THE SPREAD IS AN ENVELOPE FACT AND LIVES THERE. It was copied onto every row, and
    # cortex-ui-60 refused that with the right reason: a per-row copy of an envelope fact is a
    # fact that can DISAGREE WITH ITSELF, and the card would then have to choose a row to
    # believe. One number, one place. See `_eac_comparison_summary` below.
    return rows
# ─────────────────────────────────────────────────────────────────────────────
# 3. fin_performance_indices  ->  fin:PerformanceIndexSeries        (PERIOD_SERIES)
# ─────────────────────────────────────────────────────────────────────────────

def fin_performance_indices(
    state: FinanceState,
    *,
    program_id: str,
    ca_id: Optional[str] = None,
    window: Optional[list[FiscalPeriod]] = None,
) -> list[dict[str, Any]]:
    """CPI and SPI per period, with the raw quantities each ratio came from.

    A SERIES, NOT A POINT. The direction of travel is the question — an index of 0.84 that
    was 0.95 last month is a different program from one that was 0.75 — and a single ratio
    cannot show it. Both the period index and the cumulative index are reported, because
    they answer different questions and are routinely confused: the period index says how
    this month went, the cumulative says where the program stands.

    `ca_id` narrows to one control account. Optional, because the program-level series is
    the question that is asked first and requiring the narrowing would make the common case
    the harder one.
    """
    program = _require_program(state, program_id)
    if ca_id is not None:
        account = state.control_account(ca_id)   # raises NotInModel by name
        if account.program_id != program_id:
            raise NotInModel(
                f"control account {ca_id!r} does not belong to program {program_id!r}"
            )
        wp_ids = {w.wp_id for w in state.packages_of(ca_id)}
        scope_label = f"{account.name} ({ca_id})"
    else:
        wp_ids = {w.wp_id for w in state.work_packages
                  if w.ca_id in {c.ca_id for c in state.accounts_of(program_id)}}
        scope_label = program.name

    # THIS VERB GATHERS; THE MODULE COMPUTES. ADR-0053 §1, extracted 2026-09-14
    # behaviour-preserving — the seam that makes the module's "no I/O" true rather than
    # aspirational, and the same one `variance_driver_ranking` uses.
    #
    # `_ratio` IS PASSED IN RATHER THAN IMPORTED THERE. It has eleven call sites here and is
    # this engine's vocabulary for "an index, or None where the denominator is zero". A copy
    # inside the module would duplicate a NAMED RULE and let the two drift; an import would
    # give a measure module a dependency on the engine it is meant to be liftable out of.
    # DECIMAL FROM HERE DOWN (ADR-0053 section 7 step 2). This verb PRODUCES `cost_variance`
    # and `schedule_variance` -- two subtractions -- so the money ruling scopes it by its own
    # test rather than by analogy, and the FINDING is the difference rather than either
    # operand. `_ratio` divides Decimals and returns a Decimal, so the four indices come back
    # exact as well.
    quantities = ((period, *_totals_exact(state, wp_ids, [period]))
                  for period in periods_through(window))
    shown = set(periods_in(window))   # built from the program's first period, then cut to what was asked
    return _emit_money(
        [r for r in index_series.build(
            quantities,
            ratio=_ratio,
            scope_label=scope_label,
            amount_unit=program.value_unit,
        ) if r["period"] in shown],
        money_fields=_INDEX_MONEY_FIELDS,
        # THE INDICES ARE RATIOS AND ARE NOT QUANTIZED -- a factor, not an amount. Carried
        # exact beside the float so a consumer COMPARING two indices reads the authority,
        # while the card takes the float at the edge.
        ratio_fields=_INDEX_RATIO_FIELDS,
    )


# ─────────────────────────────────────────────────────────────────────────────
# 4. fin_burn_rate  ->  fin:BurnRateSeries                          (PERIOD_SERIES)
# ─────────────────────────────────────────────────────────────────────────────

def fin_burn_rate(
    state: FinanceState,
    *,
    program_id: str,
    window: Optional[list[FiscalPeriod]] = None,
) -> list[dict[str, Any]]:
    """Money leaving per period against the money the plan phased for it.

    THIS COUNTS CASH LEAVING, NOT VALUE CLAIMED. `fin_performance_indices` asks whether the
    money bought what it was supposed to; this asks how fast it is going out and when it
    runs out at this rate. A program can look healthy here and be performing badly — which
    is the whole reason the two are separate verbs rather than two columns of one.

    THE RUNWAY IS COMPUTED FROM THE TRAILING RATE, and the window it averages is stated on
    the row. A runway figure whose basis is invisible is a prediction the reader cannot
    challenge.
    """
    program = _require_program(state, program_id)
    shown = set(periods_in(window))   # built from the program's first period, then cut to what was asked
    wp_ids = {w.wp_id for w in state.work_packages
              if w.ca_id in {c.ca_id for c in state.accounts_of(program_id)}}

    # THIS VERB GATHERS; THE MODULE COMPUTES (ADR-0053 §1, extracted 2026-09-14
    # behaviour-preserving). The smoothing window and the runway's denominator are the unit —
    # three of R-029's six survivors lived in exactly those two decisions.
    #
    # `_bcwp` IS DROPPED HERE RATHER THAN CARRIED. The module takes (period, planned, burn);
    # earned value plays no part in a burn series, and handing a measure a quantity it must
    # ignore is how an unused field later acquires a use nobody intended.
    # DECIMAL FROM HERE DOWN (ADR-0053 section 7 step 2). This verb PRODUCES variance_to_plan
    # (planned - burn) and budget_remaining (BAC - cumulative burn) -- two subtractions, so the
    # money ruling scopes it by its own test rather than by analogy.
    #
    # THE BAC IS CONVERTED TOO, and the reason is narrower than it first looks.
    #
    # ⚠ I FIRST WROTE THAT THIS REMOVES A MIXED-TYPE SUBTRACTION. It does not: `int - Decimal`
    # is exact and lossless, so with today's integer BAC the conversion is a NO-OP -- a
    # mutation removing it survives the whole suite, and that survivor is honest.
    #
    # WHAT IT ACTUALLY GUARDS is a FLOAT bac, which raises `TypeError: unsupported operand
    # type(s) for -: 'float' and 'decimal.Decimal'` the moment the seed carries one. That is a
    # real and cheap protection; it is simply not the one I claimed. The seal exercises the
    # float case, because a guard whose only evidence is an integer fixture is untested.
    quantities = ((period, bcws, acwp)
                  for period, (bcws, _bcwp, acwp)
                  in ((p, _totals_exact(state, wp_ids, [p])) for p in periods_through(window)))
    return _emit_money(
        [r for r in burn_series.build(
            quantities,
            budget_at_completion=Decimal(str(program.bac)),
            scope_label=program.name,
            value_unit=program.value_unit,
        ) if r["period"] in shown],
        money_fields=_BURN_MONEY_FIELDS,
        # RUNWAY IS A COUNT OF PERIODS, not an amount -- dimensionless, so it is NOT quantized.
        # Rounding a forecast horizon to the cent would be putting a currency on a duration.
        ratio_fields=("runway_periods",),
    )


# ─────────────────────────────────────────────────────────────────────────────
# 5. fin_variance_drivers  ->  fin:VarianceDriverRanking   (CONTRIBUTION_RANKING)
# ─────────────────────────────────────────────────────────────────────────────

def fin_variance_drivers(
    state: FinanceState,
    *,
    program_id: str,
    variance_kind: Literal["cost", "schedule"] = "cost",
    level: Literal["control_account", "work_package"] = "control_account",
    window: Optional[list[FiscalPeriod]] = None,
    top_n: int = 10,
) -> list[dict[str, Any]]:
    """The contributors to a variance, ranked by how much of it each accounts for.

    FAVOURABLE CONTRIBUTORS ARE RANKED TOO, and that is not a completeness gesture. Ranking
    only the unfavourable rows produces a list whose magnitudes sum to MORE than the
    variance they claim to explain, and a reader doing the obvious arithmetic finds the
    numbers do not add up. Ordering is by absolute contribution; the sign is on the row.

    THE TECHNIQUE IS REPORTED ON EVERY ROW, because it decides whether a row is worth
    chasing. A schedule variance on a level-of-effort package is structurally zero — value
    accrues with the passage of time regardless of physical progress — so such a row is
    flagged rather than silently ranked among things somebody could act on.
    """
    program = _require_program(state, program_id)
    periods = periods_in(window)
    if top_n < 1:
        raise NotInModel(f"top_n must be at least 1, got {top_n!r}")

    if level == "control_account":
        units = [
            (c.ca_id, c.name, {w.wp_id for w in state.packages_of(c.ca_id)},
             {"wbs_id": c.wbs_id, "obs_id": c.obs_id, "bac": c.bac, "technique": None})
            for c in state.accounts_of(program_id)
        ]
    elif level == "work_package":
        ca_ids = {c.ca_id for c in state.accounts_of(program_id)}
        units = [
            (w.wp_id, w.name, {w.wp_id},
             {"ca_id": w.ca_id, "bac": w.bac, "technique": w.technique})
            for w in state.work_packages if w.ca_id in ca_ids
        ]
    else:
        raise NotInModel(
            f"cannot rank drivers at level {level!r}; levels are control_account and "
            f"work_package"
        )

    # DECIMAL FROM HERE DOWN. `_variance` is a subtraction and is type-agnostic, so it returns
    # a Decimal when handed Decimals — no second implementation of the sign convention, which
    # is what made the convention drift-prone the first time.
    total = _variance(
        variance_kind,
        *_totals_exact(state, {wid for _, _, wps, _ in units for wid in wps}, periods),
    )

    scored: list[dict[str, Any]] = []
    for entity_id, name, wp_ids, extra in units:
        bcws, bcwp, acwp = _totals_exact(state, wp_ids, periods)
        contribution = _variance(variance_kind, bcws, bcwp, acwp)
        # THE ZERO DROP MOVED TO THE MODULE with the rest of the ordering rules — "a
        # contributor of nothing is not a driver" is a ranking decision, not a gathering one.
        # Rows are now built for zero contributors and dropped by `rank_drivers`: more work
        # for a handful of rows, and the rule lives with the three it belongs beside.
        technique = extra.get("technique")
        row: dict[str, Any] = {
            # INSTANCES_BY_PROPERTY's generic keys, so the archetype can draw this without
            # knowing what a control account is...
            "instance_id": entity_id,
            "instance_label": name,
            "property_label": (
                "Cost variance" if variance_kind == "cost" else "Schedule variance"
            ),
            "value": contribution,
            # ...and the finance names beside them, so an analyst reading the payload sees
            # their own vocabulary rather than a generic projection of it. Both, because
            # renaming the domain fields to fit a renderer is the translation layer ADR-0045
            # refused at the ontology layer for the same reason.
            "entity_id": entity_id,
            "entity_name": name,
            "variance_kind": variance_kind,
            "contribution": contribution,
            "share_of_total": variance_driver_ranking.share_of_total(contribution, total),
            # VIA THE CONVENTION, not `contribution > 0`. The inline sign test was correct and
            # unmaintainable: it agreed with `_variance`'s stated convention by coincidence of
            # both being written the same day, and nothing tied the two together. Now one
            # table decides, and mutating it moves this row and the tree's nodes together.
            "favourable": _is_favourable(variance_kind, contribution),
            "bcws": bcws, "bcwp": bcwp, "acwp": acwp,
            "value_unit": program.value_unit,
            "scope_label": program.name,
        }
        row.update({k: v for k, v in extra.items() if v is not None})
        if variance_kind == "schedule" and technique == "LEVEL_OF_EFFORT":
            row["note"] = (
                "LEVEL_OF_EFFORT: claimed value accrues with time regardless of physical "
                "progress, so a schedule variance here is structurally zero and carries no "
                "information about progress."
            )
        scored.append(row)

    # THE MEASURE. Drop non-contributors, order by absolute contribution, truncate, and
    # serve the withheld tail as one `other` row — ADR-0053 §1, extracted 2026-09-12
    # behaviour-preserving; the tail became one row in module 2.0.0.
    # This verb gathers; the module computes. That seam is what makes the module's "no I/O"
    # true rather than aspirational.
    #
    # THE MODULE NEEDED NO CHANGE FOR THE DECIMAL PASS: `abs()`, truthiness and `sum()` are
    # type-agnostic, so it ranks on whatever the caller hands it, and it is handed exact values.
    # Its 2.0.0 bump is the SHAPE of the tail (one `other` row), not a figure: the ranked rows'
    # figures are 1.0.0's.
    ranked = variance_driver_ranking.rank_drivers(scored, top_n=top_n)
    # THE RANKING SERVES ITS TOTAL (Q6). `total` above is the figure every `share_of_total` was
    # divided by; it was computed and not served, so a sentence restating the ranking had nothing
    # to quote it from. On every RANKED row, so none is read without it; the `other` row is not a
    # ranked row and does not carry it.
    for row in ranked:
        if row.get("node_kind") == "other":
            # The module builds the row's identity and sum; what the verb owns is filled here.
            row["share_of_total"] = variance_driver_ranking.share_of_total(
                row["contribution"], total)
            row["favourable"] = _is_favourable(variance_kind, row["contribution"])
            row["variance_kind"] = variance_kind
            row["value_unit"] = program.value_unit
            row["scope_label"] = program.name
        else:
            row["variance_total"] = total
    out = _emit_money(
        ranked,
        money_fields=_DRIVER_MONEY_FIELDS,
        ratio_fields=("share_of_total",),
    )
    # `_emit_money` is flat: the other row's members need their own pass, as the sink members do.
    for row in out:
        if row.get("node_kind") == "other":
            _emit_money(row["members"], money_fields=("contribution",))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 6. fin_funding_status  ->  fin:FundingStatusGrid              (SHORTFALL_GRID)
# ─────────────────────────────────────────────────────────────────────────────
#
# NO NEW ARCHETYPE (ADR-0045 Decision 3). SHORTFALL_GRID already asks "how far below what is
# owed" with three quantities per cell, and authorized / obligated / expended maps to
# required / committed / secured nearly field-for-field. Minting a fourth grid whose colour
# means the same thing is precisely what the grid-splitting ruling refused.
#
# WHY THE PLANNING VOCABULARY IS EMITTED TOO, and this is the practical half of "reuse it":
# the renderer colours on `state`, whose three values are the grid's own
# (short / pledged-not-firm / met). Emitting finance-specific state strings would leave the
# card falling through to no colour at all, and fixing that means editing a registry in
# another repository. So each cell carries BOTH vocabularies — the grid's names so the
# existing renderer works UNCHANGED, and the IPMDAR names so the payload speaks the
# analyst's words. That is the field-for-field mapping made literal rather than asserted.


def _funding_state(authorized: float, obligated: float, expended: float) -> str:
    """The grid's verdict on one cell, STATED BY THE PRODUCER because it cannot be inferred.

    THE MIDDLE STATE IS THE WHOLE REASON THIS IS A FUNCTION, exactly as it is on the
    planning side. A line fully obligated and barely expended is INVISIBLE to any comparison
    of authorized against obligated: the ceiling is fully committed, the balance is zero,
    and the risk — money committed that is not moving — is real. A renderer looking at two
    of the three quantities sees a covered row and colours it green.
    """
    if authorized - obligated > 0:
        # Unobligated balance remains. In an appropriation with a period of availability
        # this is the condition that expires, which is why it is the attention state.
        return "short"
    if expended >= authorized:
        return "met"
    return "pledged-not-firm"


def fin_funding_status(
    state: FinanceState,
    *,
    program_id: str,
    window: Optional[list[FiscalPeriod]] = None,
) -> list[dict[str, Any]]:
    """Authorized, obligated and expended per funding line per period.

    A LADDER, NOT A COMPARISON. Each quantity is a subset of the one above it, which is what
    distinguishes this from the planning engine's requirement-against-supply shape and why
    the third number cannot be dropped without changing what the grid can say.
    """
    _require_program(state, program_id)
    if "funding" in state.uncarried:
        # An empty grid would render as "no funding lines", a statement about lines the source
        # never described.
        raise NotInModel(f"the dataset carries no funding lines for program {program_id!r}")
    periods = set(periods_in(window))

    # THIS VERB GATHERS AND FILTERS; THE MODULE COMPUTES (ADR-0053 §1, extracted 2026-09-15
    # behaviour-preserving). The window filter stays HERE — which rows exist is a question
    # about state, and R-029 found a dropped filter answering a one-quarter question with the
    # programme's whole history.
    # DECIMAL AT THE BOUNDARY (ADR-0053 §7 step 2). This verb produces FIVE subtractions --
    # shortfall, gap, at_risk and the two balances -- so the money ruling scopes it several
    # times over. The module is type-agnostic and needed no change.
    #
    # THE VERDICT IS COMPUTED ON THE SAME EXACT VALUES the arithmetic uses, not on the floats
    # they came from: a funding state decided from one representation beside figures derived
    # from another is two answers to one question, and the disagreement would appear only at a
    # boundary.
    cells = ((line.line_id, line.name, line.period,
              Decimal(str(line.authorized)), Decimal(str(line.obligated)),
              Decimal(str(line.expended)))
             for line in state.funding
             if line.program_id == program_id and line.period in periods)
    return _emit_money(
        funding_grid.build(
            cells,
            verdict=_funding_state,
            order=period_order().__getitem__,
        ),
        money_fields=_FUNDING_MONEY_FIELDS,
    )


# ─────────────────────────────────────────────────────────────────────────────
# 8. fin_calendar_periods / fin_hierarchy_children  ->  INSTANCES_BY_PROPERTY lookups
# ─────────────────────────────────────────────────────────────────────────────
#
# TWO LOOKUPS, NO AMOUNTS (ruled 2026-11-25): the periods of the declared fiscal calendar, and the
# children of a named element of the declared hierarchy. Neither has a unit or a verdict, so
# neither declares a `unit` in its measure row, nor is in VERDICT or SUMMARY. They answer ONLY from the deployment's declared
# dataset, as the caller (`main._lookup_envelope`, `lookups`, `asset_inputs.read_*`); the seed
# carries neither a calendar nor a hierarchy declaration. These functions exist so the slots derive
# from a signature as every verb's do (ADR-0030: `slots_for` reads `getattr(measures, fn)`), and
# they refuse on the seed, which is what a call without a configured dataset reaches.

def fin_calendar_periods(state: FinanceState, *, program_id: str) -> list[dict[str, Any]]:
    """The periods of the declared fiscal calendar, with the data's status period marked."""
    raise NotInModel("this lookup reads the deployment's declared dataset; none is configured")


def fin_hierarchy_children(state: FinanceState, *, program_id: str, element: str,
                           depth: int = 1) -> list[dict[str, Any]]:
    """The children of `element`, down `depth` levels (default 1) and no further than the work
    package. No amount."""
    raise NotInModel("this lookup reads the deployment's declared dataset; none is configured")


# ────────────────────────────────────────────────────────────────────────────
# 9. fin_drill_rows  ->  a page of the dataset rows under one edge of a flow answer
# ────────────────────────────────────────────────────────────────────────────
#
# A LOOKUP OF ROWS, NO AMOUNT (`drill`, `main._drill_page`): the rows an edge's amount was computed
# from, read as the caller at the answer's as-of. It reads only the dataset a flow row declares and
# never the seed. This function exists so the slots derive from a signature as every verb's do
# (ADR-0030: `slots_for` reads `getattr(measures, fn)`); the route never calls it.

def fin_drill_rows(state: FinanceState, *, drill: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
    """One page of the rows under a flow edge. Served from the dataset only."""
    raise NotInModel("this lookup reads the dataset a flow row declares; none is configured")
