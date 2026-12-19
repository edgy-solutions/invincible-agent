"""Engine F — the finance engine. Six deterministic verbs over program financial data.

ADR-0045 is the whole design and it is Accepted; nothing here relitigates it.

WHY THIS IS A SEPARATE ENGINE AND NOT SIX VERBS IN ENGINE P (ADR-0045 Decision 1, from
ADR-0035's two planes): finance analysis is governed READING. An EAC is computed from actuals
that already exist; it does not author a scenario, it cannot be dragged, and committing it
means nothing. Engine P's whole surface — fork, append_op, commit, the in-memory PlanStore —
is machinery for state that a room CREATES. None of it applies, and there is no coherent
answer to what "committing" a variance analysis would mean.

WHAT THIS SERVICE DELIBERATELY DOES NOT DO — Engine P's list, and it holds unchanged:
  * choose an archetype, a view, or a chart type — `select_presentation` does that, from the
    PAYLOAD, against the CALLER'S menu (ADR-0042 §2). Responses carry `output_uri` and rows.
  * call an LLM. This engine computes; it never speaks.
  * hold a standing credential or a connection string of its own (ADR-0045 Decision 5).

── THE COMPONENT IS `engine-fin`, NOT `engine-f` ──────────────────────────────────────────
ADR-0045 names this engine "Engine F" in prose. The component name `engine-f` was ALREADY
TAKEN by the presentation agent (`PRESENTATION_AGENT_SVC_URL`, `NOTES.txt`'s "Engine F (UX
Proxy)", `tests/test_engine_names.py`, the reregister list). Reusing it would have pointed
the fleet's presentation URL at a finance engine and taken `/render_ui` down everywhere, with
the first symptom three layers away. Prose names and component names are different registries
— see §0 of `docs/runbooks/adding-an-engine.md`.
"""
from __future__ import annotations

import collections
import copy
import hashlib
import inspect
import json
import logging
import os
import sys
from contextlib import asynccontextmanager, contextmanager, nullcontext
import threading
import time
from datetime import datetime, timezone
from decimal import Context, Decimal
from typing import Any, Callable, Iterable, NamedTuple, Optional

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator

try:  # flat in the image (/app), packaged in the repo — see §5 of the engine runbook
    import asset_inputs
    import cdrl
    import export
    import drill
    import export_dates
    import export_profiles
    import grouping
    import instance_overlays
    import lookups
    import measure_verbs
    import overlay_start
    import measures
    import output_rows_check
    import period_phrases
    import state_codec
    import variance_selection
    from entities import (
        MethodRequired, NotInModel, SourceUnavailable, Unentitled, fiscal_periods, periods_in, periods_through,
    )
    from seed import build_seed, check_consistency, notional_banner
    from slots import (
        VALUE_LABELS, VALUE_PHRASES, check_labelled, copy_slot, missing_mandatory, refusal_for,
        resolve_label, slots_for, with_live_vocabularies,
    )
except ImportError:
    from agent_fleet.finance_agent import asset_inputs
    from agent_fleet.finance_agent import cdrl
    from agent_fleet.finance_agent import export
    from agent_fleet.finance_agent import drill
    from agent_fleet.finance_agent import export_dates
    from agent_fleet.finance_agent import export_profiles
    from agent_fleet.finance_agent import grouping
    from agent_fleet.finance_agent import instance_overlays
    from agent_fleet.finance_agent import lookups
    from agent_fleet.finance_agent import measure_verbs
    from agent_fleet.finance_agent import measures
    from agent_fleet.finance_agent import output_rows_check
    from agent_fleet.finance_agent import overlay_start
    from agent_fleet.finance_agent import period_phrases
    from agent_fleet.finance_agent import state_codec
    from agent_fleet.finance_agent import variance_selection
    from agent_fleet.finance_agent.entities import (
        MethodRequired, NotInModel, SourceUnavailable, Unentitled, fiscal_periods, periods_in, periods_through,
    )
    from agent_fleet.finance_agent.seed import build_seed, check_consistency, notional_banner
    from agent_fleet.finance_agent.slots import (
        VALUE_LABELS, VALUE_PHRASES, check_labelled, copy_slot, missing_mandatory, refusal_for,
        resolve_label, slots_for, with_live_vocabularies,
    )

try:  # same three-shape idiom; `utils` is a sibling top-level module in the flattened image
    from utils.subject_coverage import dead_end_classes as _dead_end
    from utils.subject_coverage import unroutable_classes as _unroutable
    from utils.program_membership import can_view_program, directory_configured
    from utils.entitled_domains import entitled_domains
    from utils.recipient_readers import can_read_recipient
    from utils.export_capability import can_export
    from utils import output_rows as _output_rows
except ImportError:
    from agent_fleet.utils.subject_coverage import dead_end_classes as _dead_end
    from agent_fleet.utils.subject_coverage import unroutable_classes as _unroutable
    from agent_fleet.utils.program_membership import can_view_program, directory_configured
    from agent_fleet.utils.entitled_domains import entitled_domains
    from agent_fleet.utils.recipient_readers import can_read_recipient
    from agent_fleet.utils.export_capability import can_export
    from agent_fleet.utils import output_rows as _output_rows

log = logging.getLogger(__name__)

# The reason lines (`fin.resolve_empty`, `fin.enumerate_empty`) go through their own logger, so the
# engine can make THEM visible at INFO without touching root or `log`.
_reason_log = logging.getLogger(f"{__name__}.reasons")
_REASON_MARK = "_fin_reason_handler"


def _emits_info(lg: logging.Logger) -> bool:
    """Would an INFO record on `lg` reach a handler? Both the effective level and a handler on
    the propagation chain must allow it (otherwise it falls to `logging.lastResort`, WARNING)."""
    if lg.getEffectiveLevel() > logging.INFO:
        return False
    cur: Optional[logging.Logger] = lg
    while cur:
        if cur.handlers:
            return True
        cur = cur.parent if cur.propagate else None
    return False


def _ensure_reasons_visible() -> bool:
    """Make the reason lines visible at INFO IF AND ONLY IF they would otherwise vanish.

    Additive and deferential, as `iagent_mesh.transport_auth.ensure_gauge_visible` is: if the
    records already emit, do nothing; if only the level filters them, lower the level on
    `_reason_log` alone; only with no handler anywhere on the chain attach one stdout handler
    to `_reason_log`, never to root. Idempotent. `FIN_REASON_LOG_AUTOCONFIG=0` disables it.
    Returns True if this call changed anything.
    """
    if os.getenv("FIN_REASON_LOG_AUTOCONFIG", "1").lower() in ("0", "false", "no"):
        return False
    if _emits_info(_reason_log):
        return False
    changed = False
    if _reason_log.getEffectiveLevel() > logging.INFO:
        _reason_log.setLevel(logging.INFO)
        changed = True
    if _emits_info(_reason_log):
        return changed
    if not any(getattr(h, _REASON_MARK, False) for h in _reason_log.handlers):
        h = logging.StreamHandler(sys.stdout)
        h.setLevel(logging.INFO)
        h.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        setattr(h, _REASON_MARK, True)
        _reason_log.addHandler(h)
        changed = True
    return changed


_ensure_reasons_visible()

# This engine's OWN owner key on the `recipient_readers` rail (policy/recipient_readers.yaml): who may
# download a package for one of ITS recipient scopes (`export.RECIPIENT_SCOPES`). Identity, not a
# case; the rows are the rail's.
_FIN_OWNER = "finance"

FIN = asset_inputs.FIN  # stated once, where a contract's `fin:` CURIE expands
MESH = "http://invincible-agent/mesh#"

#: THE SEMANTIC DOMAIN, STATED ONCE. It appears on every registration below AND on this
#: engine's entry in `setup/prime_databases.py`'s ONTOLOGIES list, and the two MUST agree:
#: the resolver queries by semantic domain name, so a class whose domain does not match what
#: the resolver asks for produces a SILENT UNKNOWN CASCADE — no error anywhere, just an
#: answer that never arrives. Hoisted to a constant because a fact repeated at three call
#: sites is a fact that can disagree with itself, and `tests/finance/` compares this name
#: against the prime manifest rather than against a literal typed twice.
DOMAINS = ["PROGRAM_FINANCE"]

#: The persona these verbs are owned by. Same reasoning: named once, read three times.
OWNER_PERSONA = "PROGRAM_FINANCE_ANALYST"

#: The notional model. Read-only for the life of the process — no verb here mutates it, which
#: is ADR-0045 Decision 1 expressed in the one place it cannot be argued with.
STATE = build_seed()


def _answer_unit(fn: str, rows: list[dict[str, Any]], source: Optional[dict[str, Any]]) -> Optional[str]:
    """The unit a money verb's answer is in: the one its rows carry. No rows: the unit of the answer's
    `data_source` (`measure_verbs.unit_of_source`, the rule the menu reads through `declared_unit`).
    None for a verb whose measure row declares no `unit` (a ratio). Rows of two units cannot come from one
    state: raise, never pick."""
    row = SOURCES.get(fn)
    if not measure_verbs.row_unit(row):
        return None
    units = {u for r in rows if (u := r.get("value_unit")) is not None}
    if len(units) > 1:
        raise RuntimeError(f"{fn} answered in more than one unit: {sorted(units)}")
    if units:
        return next(iter(units))
    return measure_verbs.unit_of_source(row, None if source is None else source["kind"])


def _series_in(series: list[dict[str, Any]], unit: Optional[str]) -> list[dict[str, Any]]:
    """A copy of a verb's declared series with each entry that declares a unit declaring `unit` (the
    declaration says "contract", the word the rows use; the answer never does); an entry with none
    stays without one. The declaration itself is never touched."""
    out = copy.deepcopy(series)
    if unit is not None:
        for entry in out:
            if "unit" in entry:
                entry["unit"] = unit
    return out


def _artifact_id(fn: str, params: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    """Mint a CONTENT-ADDRESSED id for one measure's answer — never a pointer into a store.

    Nothing is persisted here. The same verb, the same params and the same rows always hash to
    the same id, so a citation built from it is checkable by RE-RUNNING the measure rather than
    by dereferencing something this engine kept. Callers (the brief, a card) must never describe
    it as a stored artifact — there is no store behind it.
    """
    digest = hashlib.sha256(
        json.dumps({"measure": fn, "params": params, "rows": rows},
                   sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()[:16]
    return f"fin:{fn}:{digest}"


# ─────────────────────────────────────────────────────────────────────────────
# packageExport (item 3) — where this deployment can build one, and from where it is served
# ─────────────────────────────────────────────────────────────────────────────
#
# SAME SHAPE AS ENGINE-COST'S (`cost_agent/measures.py` lines 33-134), carried over rather
# than reinvented: `_repo_root` is a MARKER walk, never arithmetic on `__file__`'s parents — the
# `parents[2]` defect that 500'd every deployed cost pod is exactly what a marker walk cannot
# reproduce, because it asks "is what I need here" at every level rather than counting levels
# and trusting the count.

import pathlib  # noqa: E402
import sys as _sys  # noqa: E402

_BUILDER_REL = pathlib.Path("scripts") / "build_fin_package.py"
_RUNTIME_DIR = ".pyodide-cache"


def _can_build_a_package_here(root: pathlib.Path) -> bool:
    """Both halves this engine's builder needs, on THIS candidate root."""
    return (root / _BUILDER_REL).is_file() and (root / _RUNTIME_DIR).is_dir()


def _repo_root() -> Optional[pathlib.Path]:
    """The checkout holding this engine's packager and the pinned runtime, or None.

    NONE IS A FIRST-CLASS ANSWER — "I am not in a checkout" is a true statement about a
    flattened image, and the input to a NAMED refusal rather than an untyped crash.
    """
    here = pathlib.Path(__file__).resolve()
    for candidate in here.parents:
        if _can_build_a_package_here(candidate):
            return candidate
    return None


def _dist_dir(root: pathlib.Path) -> pathlib.Path:
    """THE ONE PLACE the artifact directory is named, so a test can redirect every
    writer and reader by monkeypatching this function alone."""
    return root / "dist"


#: WHERE A CDRL IS WRITTEN WHEN THERE IS NO CHECKOUT -- the deployed pod. The finance image ships
#: neither the package builder nor the Pyodide runtime, so `_repo_root()` is None there; an xlsx
#: needs neither. `/app/agent_workspace` is the image's own workspace (`SWARMS_WORKSPACE`,
#: `Dockerfile.agent`: created and chowned to `appuser` before `USER appuser`), and the chart sets no
#: securityContext / readOnlyRootFilesystem and mounts no volume on engine pods, so the container
#: filesystem under /app is writable.
_CDRL_FALLBACK_DIR = pathlib.Path("/app/agent_workspace/fin_cdrl")
_CDRL_DIR_ENV = "FIN_CDRL_ARTIFACT_DIR"

#: What `/cdrl_export` wrote, by file name: `{filename: {"profile", "program_id"}}`, beside the files
#: in `_cdrl_out_dir()`. The leading dot keeps it out of the set `cdrl.artifact_filename` can name.
_CDRL_ORIGINS = ".fin-cdrl-origins.json"
_CDRL_ORIGINS_LOCK = threading.Lock()


def _cdrl_out_dir() -> pathlib.Path:
    """THE ONE PLACE a CDRL artifact's directory is named, for BOTH `/cdrl_export` (writer) and
    `/artifact` (reader): the env override, else the checkout's `dist/` (dev and tests), else the
    pod-writable fallback. A package is unchanged: it still needs `_repo_root()`."""
    override = os.getenv(_CDRL_DIR_ENV)
    if override:
        return pathlib.Path(override)
    root = _repo_root()
    if root is not None:
        return _dist_dir(root)
    return _CDRL_FALLBACK_DIR


def _in_a_checkout(root: pathlib.Path) -> bool:
    """Whether `root` is a real git checkout, as distinct from "can build a package here" —
    the deployed pod can satisfy `_can_build_a_package_here` and still have no `.git` and no
    `git` executable on PATH (measured for cost; the same two facts hold for this image)."""
    return (root / ".git").exists()


def _baked_algorithm_sha() -> Optional[str]:
    """The commit the shipped modules come from, WITHOUT requiring `git` — the image's own
    `IAGENT_GIT_SHA`, baked at build time. None when neither a checkout nor a baked sha is
    available, so a caller refuses by name rather than receiving a package with a guessed
    `algorithm_sha`."""
    baked = (os.getenv("IAGENT_GIT_SHA") or "").strip()
    return baked if baked and baked != "unknown" else None


#: Same env var the registration above reads for `base` — never a second name, which is the
#: ENGINE_P_URL mistake this module's own registration comment already warns about.
_PUBLIC_BASE_ENV = "ENGINE_FIN_PUBLIC_URL"
_DEFAULT_BASE = "http://iagent-engine-fin:8096"


def _artifact_uri(filename: str) -> str:
    """The fetchable URI for a produced artifact. A PATH IS NOT A URI — the caller cannot
    open a filesystem path, and handing one over leaks this deployment's layout."""
    base = (os.getenv(_PUBLIC_BASE_ENV) or _DEFAULT_BASE).rstrip("/")
    return f"{base}/artifact/{filename}"


# ─────────────────────────────────────────────────────────────────────────────
# Verb catalogue — the registration source, read twice
# ─────────────────────────────────────────────────────────────────────────────
#
# ONE TABLE, READ BY THE ROUTES AND BY THE REGISTRATION, so the mesh and the served surface
# cannot disagree about which verbs exist. Engine P's idiom, kept.
#
# THE DESCRIPTIONS ARE THE ROUTING SIGNAL, and they are written the way the ontology's
# definitions are: for the VERB, never for a query, and without naming a sibling verb in a
# way that competes for its traffic. Each says what it OWNS and what it is NOT — the
# not-clauses are load-bearing, because the six finance verbs are far closer to each other
# than the twelve planning verbs are, and "variance", "spend" and "money" appear in the
# natural phrasing of at least four of them.

VERBS: list[dict[str, Any]] = [
    {
        "fn": "fin_variance_analysis",
        "verb": "mesh:finVarianceAnalysis",
        "capability": "program-finance",
        "input_uri": FIN + "Program",
        "desc": (
            "A cost or schedule variance decomposed into the parts that produced it, drilled "
            "recursively until each part is explained, with the contributors that fall below "
            "the materiality floor reported as a residual rather than dropped. Answers WHY a "
            "variance exists and where it was incurred. NOT a ranked list of contributors on "
            "its own - that is finVarianceDrivers, which is flat and ordered where this is "
            "nested and explanatory. NOT a forecast of the finish - that is "
            "finEacCalculation. OWNS the phrasings: why are we over, what is driving the "
            "variance, break down the overrun, explain the number, where did it go wrong."
        ),
        "synonyms": ["variance analysis", "why are we over budget", "break down the variance",
                     "what is driving the overrun", "explain the cost variance",
                     "root cause of the variance"],
        "anti_synonyms": ["what will it cost at the end", "estimate at completion",
                          "how much money is left", "when do we run out"],
    },
    {
        "fn": "fin_eac_comparison",
        "verb": "mesh:finEacComparison",
        "capability": "program-finance",
        "input_uri": FIN + "Program",
        "desc": (
            "All three recognised estimate-at-completion methods computed on one program at "
            "once, each with its own formula, and the spread between them stated as a figure. "
            "Answers ONLY a question that ASKS FOR THE COMPARISON: which forecast should I "
            "believe, how much do the methods disagree, show all of them. NOT a bare request "
            "for the EAC or the estimate at completion that names no method - that belongs to "
            "finEacCalculation, whose refusal naming the three methods IS the answer to it; "
            "answering it here would hand over a comparison nobody asked for. NOT a single "
            "forecast under a named method either - that is also finEacCalculation. OWNS the "
            "phrasings: compare the EAC methods, how much do the forecasts differ, show all "
            "three estimates, which method should we use, what is the spread."
        ),
        "synonyms": ["compare the eac methods", "how much do the forecasts differ",
                     "show all three estimates at completion", "what is the eac spread",
                     "which eac method should we use"],
        "anti_synonyms": ["what is the eac", "forecast the finish using CPI",
                          "why are we over budget", "what is the burn rate"],
    },
    {
        "fn": "fin_eac_calculation",
        "verb": "mesh:finEacCalculation",
        "capability": "program-finance",
        "input_uri": FIN + "Program",
        "desc": (
            "The forecast total cost at the finish by ONE NAMED FORMULA, stated together with "
            "the formula and the inputs it consumed, plus the variance at completion and the "
            "estimate to complete. THE METHOD IS MANDATORY AND HAS NO DEFAULT: the formulas "
            "disagree materially on the same program, so a bare request is refused with the "
            "choice named - and that refusal is this verb's answer, so a question asking for "
            "the EAC or the estimate at completion WITHOUT naming a method still belongs HERE, "
            "never to finEacComparison, which answers only a question that asks to compare "
            "the methods. Answers what the finish will cost. NOT what has been spent so far "
            "or how fast - that is finBurnRate. NOT why the current variance exists - that is "
            "finVarianceAnalysis. OWNS the phrasings: estimate at completion, EAC, what will "
            "this cost when it is done, forecast at completion, where will we land."
        ),
        "synonyms": ["EAC", "estimate at completion", "forecast at completion",
                     "what will it cost when done", "where will we land",
                     "variance at completion", "VAC"],
        "anti_synonyms": ["how fast are we spending", "burn rate", "how much is authorized",
                          "why are we over"],
    },
    {
        "fn": "fin_performance_indices",
        "verb": "mesh:finPerformanceIndices",
        "capability": "program-finance",
        "input_uri": FIN + "PerformanceMeasurementBaseline",
        # ALSO ASKABLE OF THE PROGRAM. The subject above is what this verb MEASURES and
        # stays the primary; this is what a person NAMES. Measured 2026-09-02: every
        # question phrased about the program grounded to fin:Program, where
        # `compatible_count=2`, so this verb was never a candidate and the classifier
        # correctly returned no_match. The modelling was right and the question was
        # unanswerable, which is the pair that makes this a coverage gap rather than a
        # threshold one.
        # ALSO ASKABLE OF A CONTROL ACCOUNT (ruled 2026-12-14): a question about a program's
        # control accounts grounds to fin:ControlAccount, where this verb was not offered. It
        # reports the program's indices, or one named account's; a threshold or a combined index
        # over chosen accounts is not something it applies.
        "also_askable_of": [FIN + "Program", FIN + "ControlAccount"],
        "desc": (
            "Cost and schedule performance indices reported period by period, both per-period "
            "and cumulative, with the budgeted, claimed and actual quantities each ratio was "
            "computed from. Answers how efficiently the work is converting money and time "
            "into claimed value, and which way that is trending. These are DIMENSIONLESS "
            "RATIOS, never amounts. NOT the money going out per period - that is finBurnRate, "
            "which counts cash rather than efficiency. OWNS the phrasings: CPI, SPI, "
            "performance index, how efficiently are we working, are we getting better or "
            "worse, is it improving."
        ),
        "synonyms": ["CPI", "SPI", "performance indices", "cost performance index",
                     "schedule performance index", "are we improving", "efficiency trend"],
        "anti_synonyms": ["how much have we spent", "how much is left", "what will it cost",
                          "which account is worst"],
    },
    {
        "fn": "fin_burn_rate",
        "verb": "mesh:finBurnRate",
        "capability": "program-finance",
        "input_uri": FIN + "PerformanceMeasurementBaseline",
        # ALSO ASKABLE OF THE PROGRAM. The subject above is what this verb MEASURES and
        # stays the primary; this is what a person NAMES. Measured 2026-09-02: every
        # question phrased about the program grounded to fin:Program, where
        # `compatible_count=2`, so this verb was never a candidate and the classifier
        # correctly returned no_match. The modelling was right and the question was
        # unanswerable, which is the pair that makes this a coverage gap rather than a
        # threshold one.
        "also_askable_of": [FIN + "Program"],
        "desc": (
            "Money leaving per period beside the money the plan phased for that period, with "
            "the cumulative position, the budget remaining, and the runway in periods implied "
            "by the trailing rate. Counts CASH LEAVING, not value claimed, which is why it "
            "can look healthy while performance is poor. Answers how fast money is going out "
            "and when it runs out at this rate. NOT how efficiently the money is converting "
            "into progress - that is finPerformanceIndices. NOT how much was appropriated - "
            "that is finFundingStatus. OWNS the phrasings: burn rate, how fast are we "
            "spending, when do we run out, spend per month, runway."
        ),
        "synonyms": ["burn rate", "how fast are we spending", "when do we run out",
                     "spend per month", "runway", "cash out the door"],
        "anti_synonyms": ["CPI", "how much is authorized", "why are we over",
                          "estimate at completion"],
    },
    {
        "fn": "fin_variance_drivers",
        "verb": "mesh:finVarianceDrivers",
        "capability": "program-finance",
        "input_uri": FIN + "ControlAccount",
        # ALSO ASKABLE OF THE PROGRAM. The subject above is what this verb MEASURES and
        # stays the primary; this is what a person NAMES. Measured 2026-09-02: every
        # question phrased about the program grounded to fin:Program, where
        # `compatible_count=2`, so this verb was never a candidate and the classifier
        # correctly returned no_match. The modelling was right and the question was
        # unanswerable, which is the pair that makes this a coverage gap rather than a
        # threshold one.
        "also_askable_of": [FIN + "Program"],
        "desc": (
            "The control accounts or work packages contributing to a variance, ranked by how "
            "much of it each accounts for, each with its signed magnitude, its share of the "
            "total, and the earned value technique that decides whether the row is worth "
            "chasing. FAVOURABLE CONTRIBUTORS ARE RANKED TOO, so the magnitudes sum to the "
            "variance they explain. Answers WHO or WHAT is responsible, ordered. NOT the "
            "nested explanation of how the variance decomposes - that is "
            "finVarianceAnalysis. OWNS the phrasings: which account is worst, who is driving "
            "it, biggest contributors, worst offenders, rank the drivers."
        ),
        "synonyms": ["variance drivers", "which control account is worst",
                     "biggest contributors", "worst offenders", "who is driving it",
                     "rank the drivers", "top contributors"],
        "anti_synonyms": ["what will it cost at the end", "how fast are we spending",
                          "how much is obligated"],
    },
    {
        "fn": "fin_funding_status",
        "verb": "mesh:finFundingStatus",
        "capability": "program-finance",
        "input_uri": FIN + "FundingLine",
        # ALSO ASKABLE OF THE PROGRAM. The subject above is what this verb MEASURES and
        # stays the primary; this is what a person NAMES. Measured 2026-09-02: every
        # question phrased about the program grounded to fin:Program, where
        # `compatible_count=2`, so this verb was never a candidate and the classifier
        # correctly returned no_match. The modelling was right and the question was
        # unanswerable, which is the pair that makes this a coverage gap rather than a
        # threshold one.
        "also_askable_of": [FIN + "Program"],
        "desc": (
            "Authorized, obligated and expended amounts per funding line per period, with the "
            "unobligated and unexpended balances and a stated verdict on each cell. The three "
            "quantities are a LADDER, each a subset of the one above. Answers how much money "
            "is available, how much has been placed under obligation, how much has actually "
            "been paid out, and where a balance is at risk of going unused. NOT what the work "
            "is forecast to cost - that is finEacCalculation. NOT the rate at which cash is "
            "leaving - that is finBurnRate. OWNS the phrasings: funding status, how much is "
            "authorized, unobligated balance, obligation rate, is the money committed, "
            "expiring funds."
        ),
        "synonyms": ["funding status", "how much is authorized", "unobligated balance",
                     "obligated versus expended", "is the money committed",
                     "expiring funds", "appropriation status"],
        "anti_synonyms": ["what will it cost", "why are we over", "CPI",
                          "which account is worst"],
    },
    {
        "fn": "fin_calendar_periods",
        "verb": "mesh:finCalendarPeriods",
        "capability": "program-finance",
        "input_uri": FIN + "Program",
        "also_askable_of": [],
        "desc": (
            "The periods of the program's declared fiscal calendar, in the calendar's own order, "
            "each with its start and end dates, fiscal year, quarter and half, and the status "
            "period the data is reported through marked. A LOOKUP: no amount and no verdict. "
            "NOT what anything cost in a period - that is finVarianceAnalysis. NOT the structure "
            "of the work - that is finHierarchyChildren. OWNS the phrasings: fiscal calendar, "
            "reporting periods, which period, what period are we in, status period, period "
            "list, quarter of a period."
        ),
        "synonyms": ["fiscal calendar", "reporting periods", "which period", "what period are we in",
                     "status period", "period list", "what quarter is this period"],
        "anti_synonyms": ["what is under this account", "children of", "WBS breakdown",
                          "what did it cost", "cost variance", "EAC"],
    },
    {
        "fn": "fin_hierarchy_children",
        "verb": "mesh:finHierarchyChildren",
        "capability": "program-finance",
        "input_uri": FIN + "Program",
        "also_askable_of": [],
        "desc": (
            "The children of a named element of the program's declared breakdown, down one level "
            "or to a stated depth and no further than the work package: the WBS levels, the "
            "control accounts and the work packages. A LOOKUP: no amount and no verdict. NOT the "
            "periods of the calendar - that is finCalendarPeriods. NOT what an account cost or "
            "who is driving a variance - that is finVarianceDrivers. OWNS the phrasings: what "
            "is under, children of, WBS breakdown, which control accounts are under, work "
            "packages of, the structure below."
        ),
        "synonyms": ["what is under", "children of", "WBS breakdown",
                     "which control accounts are under", "work packages of", "the structure below"],
        "anti_synonyms": ["which period", "fiscal calendar", "status period",
                          "what did it cost", "cost variance", "EAC"],
    },
    {
        "fn": "fin_drill_rows",
        "verb": "mesh:finDrillRows",
        "capability": "program-finance",
        "input_uri": FIN + "Program",
        "also_askable_of": [],
        "desc": (
            "One page of the dataset rows a flow amount was computed from, opened from the amount: "
            "the rows under one edge of a flow answer, or under the members of its 'All other' "
            "sink, read at the answer's as-of. Takes the `drill` value the answer served on that "
            "edge, with an offset and a limit. A LOOKUP of rows: no amount and no verdict. NOT a "
            "new question about cost - that is finVarianceAnalysis. OWNS the phrasings: show the "
            "rows behind this, drill into this amount, the underlying rows, next page of rows."
        ),
        "synonyms": ["show the rows behind this", "drill into this amount", "the underlying rows",
                     "next page of rows", "what makes up this amount"],
        "anti_synonyms": ["what did it cost", "cost variance", "EAC", "fiscal calendar",
                          "children of"],
    },
]

#: Verbs by function name, so the routes and the catalogue cannot drift.
BY_FN = {v["fn"]: v for v in VERBS}


def _load_declared() -> dict[str, "measure_verbs.MeasureVerbRow"]:
    """The measures a deployment DECLARED as overlay rows (proposal: a measure is an overlay row).

    Read from `MEASURE_VERB_OVERLAY_DIRS` at call time; none declared is the default and an
    empty dict. A malformed row set RAISES, so the engine does not boot half a catalogue.
    """
    builtins = (measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in VERBS])
    cfg = overlay_start.config_from_env()
    if cfg is not None:
        # An overlay that carries code: the start checks run first, and a refusal exits the process
        # (`overlay_start.OVERLAY_REFUSED_EXIT`) so the pod never becomes Ready.
        return {r.measure_id: r for r in overlay_start.start(cfg, builtins=builtins)}
    return {r.measure_id: r for r in measure_verbs.load_measure_verbs(builtins=builtins)}


#: measure_id -> row. Loaded ONCE, here, like every other compose loader. The routes read this
#: name at call time, so a test that replaces it replaces what the engine serves.
DECLARED: dict[str, "measure_verbs.MeasureVerbRow"] = _load_declared()

#: measure_id -> the source-only row naming a BUILT-IN (`measure_verbs.SourceRow`). Same composition
#: as `DECLARED`; the seed layer ships `fin_funding_status: seed`.
SOURCES: dict[str, "measure_verbs.SourceRow"] = {r.measure_id: r for r in measure_verbs.load_measure_sources(
    builtins=(measures.OUTPUT_URI, [v["verb"].split(":", 1)[-1] for v in VERBS]),
)}


def _seed_row(fn: str):
    """The row declaring that `fn` reads the seed under `FIN_DATASET_URN`, or None: the source is
    declared per ROW, and a row saying nothing reads the asset (ruled 2026-11-09). Code reads the row."""
    row = DECLARED.get(fn) or SOURCES.get(fn)
    return row if row is not None and row.source == measure_verbs.SOURCE_SEED else None


def _builtin_row(fn: str):
    """The row naming the BUILT-IN `fn`, whatever its source, or None. A built-in's row opts in to
    `group_by` / `filter` (`measure_verbs.GROUPABLE_BUILTINS`); `_seed_row` is the same lookup narrowed
    to the seed."""
    return None if fn in DECLARED else SOURCES.get(fn)


def _reads_a_version(fn: str) -> bool:
    """Whether `fn` is a BUILT-IN measure that reads the deployment dataset's rows (`_asset_state`): the
    ones that take a `version` when the contract declares versions. Not a declared row, not a lookup
    (which reads every version's members), not the drill read, and not a built-in whose row says
    `source: seed` (the seed has no versions)."""
    return (asset_inputs.dataset_urn() is not None and fn in measures.OUTPUT_URI and fn not in DECLARED
            and fn not in lookups.LOOKUP_FNS and fn != drill.DRILL_FN and _seed_row(fn) is None)


def _state_row_reads_a_version(fn: str) -> bool:
    """Whether `fn` is a DECLARED STATE row that lists `version` and reads the deployment dataset (not a
    `source: seed` row): it reads one version, spoken (a state row takes no default), exactly as a built-in
    does (`_builtin_version`)."""
    row = DECLARED.get(fn)
    return (row is not None and row.kind == measure_verbs.KIND_STATE and "version" in row.params
            and asset_inputs.dataset_urn() is not None and _seed_row(fn) is None)


def _version_value_labels(contract: Any) -> dict[str, str]:
    """`{version: label}` from the contract, in declared order; a contract with no declared labels
    (a bare string is its own label) gives each version as its own."""
    labels = getattr(contract, "version_labels", None) or contract.versions
    return dict(zip(contract.versions, labels))


def _version_slot(fn: str, contract: Any) -> dict[str, Any]:
    """The `version` slot a built-in registers over a dataset that declares versions: the shape of
    `fin_eac_calculation`'s `method` enum, `values` the contract's versions in declared order. Spoken
    and mandatory unless the built-in's row (or a variance-candidates row, `DECLARED`) declares a
    `default_version`, then optional and defaulted.
    The refusal for an unspoken version names THIS record, so the ask lists the versions."""
    (enum,) = [s for s in slots_for("fin_eac_calculation") if s["name"] == "method"]
    default = (SOURCES[fn].default_version if fn in SOURCES
               else DECLARED[fn].default_version if fn in DECLARED else "")
    slot = copy_slot(enum, "version", contract.versions, _version_value_labels(contract))
    if default:
        return {**slot, "required": False, "kind": "spoken-optional", "default": default}
    return {**slot, "required": True, "kind": "spoken-mandatory"}


def _builtin_version(fn: str, params: dict[str, Any], contract: Any) -> tuple[Optional[str], Optional[str]]:
    """`(version, how)` a built-in answer reads: ONE version of a dataset that declares versions, else
    `(None, None)`. `how` is "spoken" or "default" (the row's `default_version`). The one resolver every
    path that reaches `_asset_state` uses. A `version` over a dataset that declares none, an unspoken one
    with no default (422 `needs_slots`, as a missing `method`), and one the contract does not declare are
    each refused 422 here, before any read."""
    spoken = params.get("version")
    if not contract.versions:
        if spoken is not None:
            raise HTTPException(status_code=422, detail={
                "not_in_model": f"contract {contract.contract_id!r} declares no versions; {fn} takes no version"})
        return None, None
    how = "spoken"
    if spoken is None:
        slot = _version_slot(fn, contract)
        if slot["required"]:
            raise HTTPException(status_code=422, detail={
                "needs_slots": ["version"], "question": refusal_for(fn, [slot]), "slots": [slot]})
        spoken, how = slot["default"], "default"
    if spoken not in contract.versions:
        raise HTTPException(status_code=422, detail={
            "not_in_model": f"version is not one of the declared versions {list(contract.versions)}"})
    return spoken, how


def _export_version(fns_params: Iterable[tuple[str, dict[str, Any]]]) -> list[str]:
    """The distinct versions (first seen first) the built-in sources of an export read, each resolved as
    its own answer resolves it (`_builtin_version`); empty over a dataset that declares none."""
    found: list[str] = []
    contract = None
    for fn, params in fns_params:
        if not (_reads_a_version(fn) or _state_row_reads_a_version(fn)):
            continue
        if contract is None:
            urn = asset_inputs.dataset_urn()
            with _asset_read_errors(urn):
                contract = asset_inputs.dataset_contract()
        version, _how = _builtin_version(fn, params, contract)
        if version is not None and version not in found:
            found.append(version)
    return found


def _check_default_versions(sources: Optional[dict[str, Any]] = None,
                            declared: Optional[dict[str, Any]] = None) -> None:
    """Boot: a built-in's row `default_version` is one of the deployment contract's declared versions, and
    a contract that declares none carries no default; so is a variance-candidates row's, against ITS contract. Raises RuntimeError naming each row (its
    `measure_id` and file), its default and the declared versions. Nothing is checked with no dataset
    configured: the rows are then inert and no contract is in hand. Never refuses at request time."""
    files = measure_verbs.source_files()
    problems = []

    def held(fn: str, row: Any, contract: Any) -> None:
        if not row.default_version or (contract.versions and row.default_version in contract.versions):
            return
        problems.append(
            f"{fn} ({files.get(fn, 'its row')}) declares default_version {row.default_version!r}, but contract "
            f"{contract.contract_id!r} declares " + (f"the versions {list(contract.versions)}"
                                                      if contract.versions else "no versions"))

    # A variance-candidates row reads its OWN contract, held whether or not the deployment sets a dataset.
    for fn, row in sorted((DECLARED if declared is None else declared).items()):
        if row.default_version and row.contract is not None:
            held(fn, row, row.contract)
    if asset_inputs.dataset_urn() is not None:
        contract = asset_inputs.dataset_contract()
        for fn, row in sorted((SOURCES if sources is None else sources).items()):
            held(fn, row, contract)
    if problems:
        raise RuntimeError("a row's default_version is not one the dataset contract declares: "
                           + "; ".join(problems))


def _check_output_rows() -> None:
    """Boot: the built-ins' measure rows (`SOURCES`: which verbs declare a `unit`) and `SERIES` agree with the
    output rows (`output_rows_check`). A missing row, a row that does not load, or any disagreement raises,
    naming it. Never at request time."""
    problems = output_rows_check.check_builtin_rows(_output_rows.load_output_rows(), SOURCES)
    if problems:
        raise RuntimeError("the output rows disagree with the built-in verbs: " + "; ".join(problems))


def _check_state_row_versions(declared: Optional[dict[str, Any]] = None) -> None:
    """Boot: a declared STATE row that reads the deployment dataset lists `version` exactly when the
    contract declares versions (it then reads one). Over a versioned contract a row listing none, and
    over an unversioned one a row listing it, is refused, naming the row's `measure_id`, its file and the
    declared versions. A `source: seed` row reads no asset and is not checked; nothing is checked with no
    dataset configured. Never refuses at request time."""
    if asset_inputs.dataset_urn() is None:
        return
    contract = asset_inputs.dataset_contract()
    files = measure_verbs.source_files()
    said = (f"the versions {list(contract.versions)}" if contract.versions else "no versions")
    problems = []
    for fn, row in sorted((DECLARED if declared is None else declared).items()):
        if row.kind != measure_verbs.KIND_STATE or row.source == measure_verbs.SOURCE_SEED:
            continue
        lists = "version" in row.params
        if bool(contract.versions) == lists:
            continue
        problems.append(
            f"{fn} ({files.get(fn, 'its row')}) " + ("lists no `version`" if contract.versions
                                                     else "lists `version`") + f", but contract "
            f"{contract.contract_id!r} declares {said}")
    if problems:
        raise RuntimeError("a declared state row and the dataset contract disagree about versions: "
                           + "; ".join(problems))


def _measure_source(fn: str, params: dict[str, Any], receipts: list[dict[str, Any]],
                    version: Optional[str] = None, *, controls: Optional[dict[str, Any]] = None
                    ) -> tuple[Any, Optional[dict[str, str]]]:
    """`(state, data_source)` one state-kind measure computes over. Flag unset: the seed and no
    source, byte-identical to before the flag. Set: the asset as the caller, unless the measure's
    row declares `source: seed`, which answers from the seed and says so, with the row's reason.
    Never a fallback from the asset to the seed: a refused or failed read is an error.

    An asset read appends its ticket's receipt to `receipts`, the caller's own list for THIS
    answer, so the answer cites the read it computed over (`_source_provenance`). The receipt is
    not in `data_source`, whose members the wire seal pins. `version` is the one version a built-in
    reads over a dataset that declares versions (`_builtin_version`).

    `controls` (`group_by`, `filters`, `reads_budget`, from `_declared_envelope`) is the grouping of an
    opted-in declared state row: the asset read then returns `[(group, state)]` instead of one state.
    A `source: seed` row never carries them (refused at load), and an unset flag never reaches them
    (the dimensions are refused before the read)."""
    kind = measure_verbs.answer_source(DECLARED.get(fn) or SOURCES.get(fn))  # the rule the menu reads
    if kind is None:
        return STATE, None
    if kind == measure_verbs.SOURCE_SEED:
        seed = _seed_row(fn)
        return STATE, {"kind": "seed", "reason": seed.source_reason, "ratified_by": seed.ratified_by}
    urn = asset_inputs.dataset_urn()
    return (_asset_state(urn, params, receipts, version, to_date=_reads_to_date(fn), **(controls or {})),
            {"kind": "asset", "urn": urn})


def _reads_to_date(fn: str) -> bool:
    """Whether the measure holds a figure to date: a built-in by `measures.TO_DATE_VERBS`, a declared row by
    the quantities it names. Its reads then start at the data's first period, whatever window was asked."""
    row = DECLARED.get(fn)
    return measure_verbs.reads_to_date(row) if row is not None else fn in measures.TO_DATE_VERBS


def _state_params(params: dict[str, Any], source: Optional[dict[str, str]]) -> dict[str, Any]:
    """`params` as the state an ASSET read built knows them: `_asset_state` narrowed it to the one
    account at the path `ca_id` names, and the state calls that account by its own name. The seed's
    accounts have bare ids, so a path is refused there as any unknown account is."""
    path = asset_inputs.member_path(params.get("ca_id")) if source and source["kind"] == "asset" else None
    return params if path is None else {**params, "ca_id": path[-1]}


def _source_provenance(source: Optional[dict[str, str]], receipts: list[dict[str, Any]],
                       version: Optional[str] = None) -> str:
    if source and source["kind"] == "asset":
        return asset_inputs.provenance(source["urn"], _the_receipt(receipts, source["urn"]), version)
    return notional_banner()


def _load_profiles() -> dict[str, "export_profiles.ExportProfile"]:
    """The CDRL export profiles a deployment declared (proposal: a CDRL is an export profile).

    Read from `FIN_EXPORT_PROFILE_OVERLAY_DIRS`; none declared is the default and an empty dict. A
    malformed set RAISES (naming the file and the reason), so the engine does not boot with half a
    catalogue of deliverables. A profile may source from a declared measure, so this reads
    `DECLARED`.
    """
    return {p.name: p for p in export_profiles.load_export_profiles(declared=DECLARED)}


#: name -> profile. Loaded ONCE, here, like every other compose loader. The routes read this name
#: at call time, so a test that replaces it replaces what the engine serves.
PROFILES: dict[str, "export_profiles.ExportProfile"] = _load_profiles()


def _declared_input_uri() -> str:
    """The subject a declared measure registers on: the one `fin_performance_indices` uses, so a
    declared PERIOD_SERIES is asked of what that series is asked of, never a hand-typed URI."""
    return BY_FN["fin_performance_indices"]["input_uri"]


def _declared_slots(row: "measure_verbs.MeasureVerbRow") -> list[dict[str, Any]]:
    """`program_id` / `window` slots EQUAL to `fin_performance_indices`'s, filtered to the row's
    params. Derived, never hand-written: a slot typed here is a second declaration of a fact
    the signature already makes.

    A dataset row that lists a version param (`version`, `version_a`, `version_b`) gets one more
    slot each, with the shape of `fin_eac_calculation`'s `method`, an existing required enum: its
    `values` are the row's contract's declared versions, in declared order. The list is the
    contract's, never read from the data.

    A flow row that lists `period` and `basis` gets the same shape for each: `period`'s `values`
    are the labels of the ROW'S calendar in calendar order (never `fiscal_periods()`, which is the
    default calendar), `basis`'s are `period` and `cumulative`."""
    slots = [s for s in slots_for("fin_performance_indices") if s["name"] in row.params]
    if row.contract is not None and row.contract.versions:
        (enum,) = [s for s in slots_for("fin_eac_calculation") if s["name"] == "method"]
        slots += [copy_slot(enum, n, row.contract.versions, _version_value_labels(row.contract))
                  for n in measure_verbs._VERSION_PARAMS if n in row.params]
    if row.kind == measure_verbs.KIND_STATE and "version" in row.params and asset_inputs.dataset_urn() is not None:
        # A STATE row that lists `version` reads the DEPLOYMENT dataset: its slot is the built-in's
        # (`_version_slot`), the contract's versions in declared order, mandatory (a state row takes no default).
        deployment = asset_inputs.dataset_contract()
        if deployment.versions:
            slots.append(_version_slot(row.measure_id, deployment))
    if any(n in row.params for n in measure_verbs._PERIOD_PARAMS):
        (enum,) = [s for s in slots_for("fin_eac_calculation") if s["name"] == "method"]
        values = {"period": list(_row_calendar_labels(row) or ()),
                  "basis": list(asset_inputs.PERIOD_BASES)}
        # the calendar's label IS the value; basis's are the engine's declared words
        value_labels = {n: ({v: v for v in values[n]} if n == measure_verbs._PERIOD_PARAMS[0]
                            else VALUE_LABELS[n]) for n in measure_verbs._PERIOD_PARAMS}
        slots += [copy_slot(enum, n, values[n], value_labels[n])
                  for n in measure_verbs._PERIOD_PARAMS if n in row.params]
    # Whether a slot is asked for is the row's, not the copied built-in's: the registration and
    # the route read the same rule (`_declared_param_required`), so the ask never omits a param
    # the engine then refuses for, nor demands one the row waived.
    # A label the row declares for a param is resolved by `resolve_label`, whose first step makes it
    # win over the engine's and the class's; every other slot keeps the label it was built with,
    # copies included.
    declared = dict(row.param_labels)
    return [{**s, **({"label": resolve_label(s["name"], s.get("referent"), declared[s["name"]])}
                     if s["name"] in declared else {}), "required": req,
             "kind": "spoken-mandatory" if req else "spoken-optional",
             **({"default": row.default_version} if s["name"] == "version" and row.default_version else {})}
            for s in slots for req in (_declared_param_required(row, s["name"]),)]


def by_subject_name(subject_uri: str) -> str:
    """The registration name of a verb's ADDITIONAL subject: one name per subject, never one name
    for all. The registrar sweeps a (name, verb) pair's rows whose subject differs, so one verb
    registered from two extra subjects under one name keeps only the last. The program keeps the
    name it has always registered under (a renamed registration leaves its old edge standing);
    any other subject is named after its class."""
    if subject_uri == FIN + "Program":
        return "engine_fin_finance_by_subject"
    return "engine_fin_finance_by_" + subject_uri.rsplit("#", 1)[-1].lower()


#: THE COMPARE ACTION (step 5a): one registration for the declared rows that serve a `(figures,
#: aspect)` cell. Its `fn` is served by `_compare_envelope`; its slots are derived from the
#: `slots.fin_compare` signature, so the two closed sets come out of the `Literal`s in `measures`.
COMPARE_FN = measure_verbs.COMPARE_FN
COMPARE_VERB = measure_verbs.COMPARE_VERB
COMPARE_DESCRIPTION = measure_verbs.COMPARE_DESCRIPTION
COMPARE_SYNONYMS = list(measure_verbs.COMPARE_SYNONYMS)


def _cell_rows() -> list["measure_verbs.MeasureVerbRow"]:
    """The declared rows that serve one cell of the compare action, in `measure_id` order."""
    return [r for _, r in sorted(DECLARED.items()) if r.is_cell]


def _compare_slots() -> list[dict[str, Any]]:
    """The compare action's slots: derived from the signature, each enum slot carrying the phrases
    that decide its values (`value_phrases`), plus the versions row's `version_a` / `version_b`,
    spoken-optional here (the cell's own row asks for them at serve time)."""
    out = []
    for s in slots_for(COMPARE_FN):
        decided = VALUE_PHRASES.get(s["name"])
        if decided:
            s = {**s, "value_phrases": {v: list(decided[v]) for v in s["values"] if v in decided}}
        out.append(s)
    versions = next((r for r in _cell_rows() if r.figures == "versions"), None)
    if versions is not None:
        out += [{**s, "required": False, "kind": "spoken-optional"}
                for s in _declared_slots(versions) if s["name"] in ("version_a", "version_b")]
    return out


def _compare_call() -> dict[str, Any]:
    cells = _cell_rows()
    caps = {(r.capability, r.capability_reason) for r in cells}
    if len(caps) != 1:
        raise ValueError(f"the rows serving the compare action declare different capabilities: {sorted(map(str, caps))}")
    ((capability, capability_reason),) = caps
    return dict(
        name="engine_fin_finance",
        description=COMPARE_DESCRIPTION,
        verb=COMPARE_VERB,
        capability=capability,
        capability_reason=capability_reason,
        input_uri=_declared_input_uri(),
        output_uri=measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS,
        verb_synonyms=list(COMPARE_SYNONYMS),
        verb_anti_synonyms=None,
        fn=COMPARE_FN,
        domains=sorted({c for r in cells for c in r.cells}),
        offered=any(r.offered for r in cells),
        slots=_compare_slots(),
    )


def _registration_calls() -> list[dict[str, Any]]:
    """The keyword arguments of every `register_engine_to_mesh` call this engine makes for its
    verbs (built-in then declared), minus the `mint`. One list, read by the lifespan and by the
    seal that pins what is registered -- the loop that registered and the test that checked it
    were two copies of one fact. Each carries the measure's `fn` rather than a URL: the lifespan
    builds `endpoint_url` from it, so the verb is in the path where the registration is made."""
    # With a dataset the built-ins answer from it, so the window slot is its contract's calendar;
    # else the seed's own periods.
    periods = (list(asset_inputs.dataset_calendar_labels()) if asset_inputs.dataset_urn() is not None
               else []) or [p for p in fiscal_periods() if any(f.period == p for f in STATE.facts)]
    plan = [
        (v, v["input_uri"], "engine_fin_finance") for v in VERBS
    ] + [
        (v, subj, by_subject_name(subj))
        for v in VERBS for subj in v.get("also_askable_of", ())
    ]
    contract = asset_inputs.dataset_contract() if asset_inputs.dataset_urn() is not None else None
    versioned = contract is not None and bool(contract.versions)

    def built_in_slots(fn: str) -> list[dict[str, Any]]:
        slots = with_live_vocabularies(slots_for(fn), periods=periods, calendar=_vocab_calendar())
        return slots + [_version_slot(fn, contract)] if versioned and _reads_a_version(fn) else slots

    calls: list[dict[str, Any]] = [
        dict(
            name=reg_name,
            description=v["desc"],
            verb=v["verb"],
            capability=v["capability"],
            input_uri=subject_uri,
            output_uri=measures.OUTPUT_URI[v["fn"]],
            verb_synonyms=v["synonyms"],
            verb_anti_synonyms=v.get("anti_synonyms"),
            fn=v["fn"],
            slots=built_in_slots(v["fn"]),
            domains=DOMAINS,
            offered=True,
        )
        for v, subject_uri, reg_name in plan
    ]
    for r in DECLARED.values():
        if r.is_cell:  # a cell of the compare action registers nothing of its own
            continue
        calls.append(dict(
            name="engine_fin_finance",
            description=r.description or r.name,
            verb="mesh:" + r.verb,
            capability=r.capability,  # the row's own, else the engine's (measure_verbs.ENGINE_CAPABILITY)
            capability_reason=r.capability_reason,
            input_uri=_declared_input_uri(),
            output_uri=measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS,
            verb_synonyms=list(r.synonyms),
            verb_anti_synonyms=list(r.anti_synonyms) or None,
            fn=r.measure_id,
            # THE ROW'S CELLS, not the engine's: `policy.cells` is the field that excludes. A
            # built-in keeps DOMAINS; a declared verb registers under exactly what its row says
            # (a cell outside this engine's own is not refused: the field exists to exclude).
            domains=list(r.cells),
            offered=r.offered,
            slots=with_live_vocabularies(_declared_slots(r), periods=periods, phrases=False),
        ))
    if _cell_rows():
        calls.append(_compare_call())
    # Every slot of every call carries its words, or the lifespan refuses to boot.
    for c in calls:
        check_labelled(f"{c['fn']} ({c['verb']})", c["slots"])
    return calls


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Register every verb as its own predicate edge, then the two provider verbs.

    ONE CALL PER VERB, per the mesh's existing idiom — `register_engine_to_mesh` takes a
    single verb, and eight calls is the honest shape rather than a bulk endpoint invented
    for this engine. Registration is opt-in via MESH_REGISTER_ON_STARTUP, so a local run or
    a unit test does not need the mesh to exist.
    """
    asset_inputs.check_config()  # FIN_DATASET_URN set but not honourable: fail here, not on a request
    _check_default_versions()  # a built-in row's default_version is a version the contract declares
    _check_output_rows()  # the built-ins' units and series agree with policy/outputs
    _check_state_row_versions()  # a declared state row lists `version` exactly when the contract declares versions
    variance_selection.declared_selections()  # a bad declared selection stops boot, naming its file
    if not (_phrases := period_phrases.settings()).declared:
        # NOT A BOOT FAILURE, AND NEVER SILENT: exact periods still answer, and each answer says a phrase was not read.
        log.error("fin.period_phrases_unread: no period phrase can be applied until this is fixed and the engine "
                  "restarted: %s", _phrases.problem)
    problems = check_consistency(STATE)
    if problems:
        # FAIL LOUD AT BOOT. A seed with dangling references or a broken funding ladder
        # produces measures that are QUIETLY WRONG rather than absent, which is the failure
        # mode with no symptom. Engine P's rule, and the reason is identical.
        raise RuntimeError("finance seed is inconsistent: " + "; ".join(problems[:5]))

    dead_ends = _dead_end_classes()
    if dead_ends:
        # A FINDABLE SUBJECT THAT LEADS NOWHERE. The resolver reports success, the router
        # sets the subject, and the question dies a hop later with nothing to blame. Raised
        # beside the forward check so the two directions fail the same way.
        raise RuntimeError(
            "engine-fin resolves classes that no verb routes on, and they are not declared: "
            + ", ".join(dead_ends)
            + " — register a verb on them, or add them to _NO_VERB_BY_DESIGN with the reason"
        )

    unroutable = _unroutable_classes()
    if unroutable:
        # AN INPUT CLASS NOBODY CAN ENUMERATE IS A VERB NOBODY CAN BE ASKED FOR. The verb
        # registers, /health is green, and the only symptom is an elicitation offering free
        # text where it should have offered a menu — because this provider answered
        # `unsupported`, which reads to the ask as a considered refusal. Caught at boot,
        # where it is one line, rather than at a demo, where it is a shrug.
        raise RuntimeError(
            "engine-fin registers verbs on classes it can neither resolve nor enumerate: "
            + ", ".join(unroutable)
            + " — add them to _RESOLVABLE, or to _NOT_ENUMERABLE with a stated reason"
        )

    # FLAT FIRST. In the image, /app IS this directory, so `utils` is a sibling top-level
    # module and `agent_fleet` does not exist at all. The packaged path is the repo form.
    # Engine P got this backwards once and paid a full roll: the import failed, the helper
    # became None, and twelve registrations were skipped while the engine reported healthy.
    register_engine_to_mesh = None
    engine_mint = None
    try:
        from utils.mesh_registration import engine_mint, register_engine_to_mesh
    except ImportError:
        try:
            from agent_fleet.utils.mesh_registration import engine_mint, register_engine_to_mesh
        except ImportError:  # pragma: no cover — local runs without the fleet extra
            register_engine_to_mesh = None

    if register_engine_to_mesh is None:
        # SAY SO. A registration that silently does not happen leaves an engine that passes
        # every probe and answers nothing — the failure mode with no symptom.
        print("[engine-fin] mesh registration helper unavailable — NO verbs registered")
        yield
        return

    # The SERVICE is iagent-engine-fin. The IMAGE is finance-agent. The two differ, exactly
    # as they do for Engine P, and that difference is why its URL was wrong three times.
    base = os.getenv("ENGINE_FIN_PUBLIC_URL", "http://iagent-engine-fin:8096").rstrip("/")

    # ONE STATEMENT OF THIS ENGINE'S IDENTITY, used by every registration below.
    #
    # IDENTITY IS AN ARGUMENT, NEVER DERIVED FROM THE COMPONENT NAME. Both the client id and
    # the env var holding its secret are named HERE, at this call site. Engine P's provider
    # registration was first written with the DEPLOYMENT name copied from a neighbour, and
    # minting failed 401 while the verb registrations beside it succeeded — a half-registered
    # engine whose verbs route and whose resolver does not, and the 401 was silent. The same
    # general-name-over-specific-behaviour is how `mint_service_token()` once made the
    # supervisor dispatch as the review starter.
    #
    # The client id is `iagent-finance-agent` — after the IMAGE, matching the convention the
    # planning engine's `iagent-planning-agent` follows, while the env var is named after the
    # SERVICE. Both names are written down in §6 of the runbook precisely because grepping
    # either one finds only half the wiring.
    _mint = engine_mint(client_id="iagent-finance-agent",
                        secret_env="ENGINE_FIN_CLIENT_SECRET")

    # ── ONE EDGE PER (VERB, SUBJECT), AND THE NAME IS WHAT MAKES THAT POSSIBLE ──────────
    #
    # ⛔ REGISTERING ONE VERB TWICE UNDER ONE NAME DELETES THE FIRST EDGE. The registrar's
    # compensate-on-rescope sweep removes rows matching (tool_urn, verb_iri) whose input_uri
    # differs from the one being written -- which is what makes a re-registration an UPSERT
    # rather than a duplicate. The registration NAME is the tool_urn, so a second subject
    # needs a second name or it silently replaces the first.
    #
    # Measured before building this: 0 of 46 engine verb rows hold two subjects under one
    # (tool_urn, verb_iri). The precedent for doing it correctly is Engine A's `findSchema`,
    # which carries BOTH idp:Column and idp:Dataset under `engine_a_find_schema_column` and
    # `engine_a_find_schema`. This follows that idiom rather than inventing one.
    for _call in _registration_calls():
        try:
            register_engine_to_mesh(
                mint=_mint,
                owner_persona=OWNER_PERSONA,
                cost_class="fast",
                name=_call["name"],
                description=_call["description"],
                verb=_call["verb"],
                capability=_call["capability"],
                capability_reason=_call.get("capability_reason"),
                input_uri=_call["input_uri"],
                output_uri=_call["output_uri"],
                verb_synonyms=_call["verb_synonyms"],
                verb_anti_synonyms=_call["verb_anti_synonyms"],
                endpoint_url=f"{base}/measure/{_call['fn']}",
                slots=_call["slots"],
                domains=_call["domains"],
                offered=_call["offered"],
            )
        except Exception as exc:  # pragma: no cover
            # Best-effort, matching the fleet's posture: a failed registration means this
            # verb is not routable yet, NOT that the engine is down.
            print(f"[engine-fin] registration failed for {_call['verb']}: {exc}")

    # THE RESOLVER PROVIDER — without it, four of six verbs cannot be filled from a phrase.
    #
    # Every spoken-mandatory slot in this engine is instance-kind (`program_id`), and a
    # speaker says "Meridian", not "NP-MERIDIAN". Engine P measured what happens without a
    # provider: the filler emitted the NAME into an id slot at 0.92 confidence and the engine
    # answered `422 unknown site 'Aurora'` — an honest refusal to a perfectly answerable
    # question, and the largest single failure class in its corpus.
    try:
        register_engine_to_mesh(
            mint=_mint,
            name="engine_fin_finance_resolve_instance",
            description=(
                "Resolves a spoken finance name — a program, control account, work package, "
                "WBS element or organizational element — to its identifier in the program "
                "financial model, by exact match then contained phrase then token overlap. "
                "Returns candidates with class URI, label and score, highest first. An empty "
                "list is a first-class answer: the provider abstains below its floor rather "
                "than offering a least-bad match, because a least-bad id is how a "
                "confidently wrong answer reaches a verb."
            ),
            verb="mesh:resolveInstance",
            capability="entity-resolution",
            input_uri=MESH + "InstanceIdentifier",
            output_uri=MESH + "InstanceResolution",
            verb_synonyms=["which program", "which control account", "which work package",
                           "resolve name", "look up by name"],
            endpoint_url=f"{base}/resolve_instance",
            owner_persona=OWNER_PERSONA,
            domains=DOMAINS,
            cost_class="fast",
            provider="engine_fin_finance",
            timeout_s=5.0,
        )
    except Exception as exc:  # pragma: no cover
        print(f"[engine-fin] resolveInstance provider registration failed: {exc}")

    # THE ENUMERATE PROVIDER — the option source, not the resolver.
    #
    # `resolveInstance` scores candidates against something the SPEAKER said. A slot the
    # phrase never filled has no such string, so no number of resolve providers builds a menu
    # for it — and the ask that would offer one is blocked until something can enumerate.
    #
    # CONTRACT D: mesh:InstanceClass and mesh:InstanceEnumeration must ALREADY EXIST as
    # :OntologyClass nodes or this registration is a PERMANENT 422 (no retry — the ontology
    # has to be fixed first). Both are declared in setup/ontologies/mesh_system.ttl by Lane
    # 1, and Engine F's seed queues BEHIND them in the same prime window. Checked before
    # writing this, because a neighbouring registration failing silently leaves a
    # half-registered engine that looks healthy from outside.
    try:
        register_engine_to_mesh(
            mint=_mint,
            name="engine_fin_finance_enumerate_instances",
            description=(
                "Lists the members of a finance class — programs, control accounts, work "
                "packages, WBS elements, organizational elements, funding lines — so an "
                "elicitation can offer a menu for a slot the speaker never filled. Answers "
                "with one of three outcomes: members (the list, and a menu is legitimate), "
                "too_many (the class is real and larger than a menu, with its count), or "
                "unsupported (this provider does not hold that class). The refusal is a "
                "first-class answer: free text is permitted where a provider REPORTS "
                "unboundedness, never where nobody attempted enumeration."
            ),
            verb="mesh:enumerateInstances",
            capability="entity-resolution",
            input_uri=MESH + "InstanceClass",
            output_uri=MESH + "InstanceEnumeration",
            verb_synonyms=["which programs", "list control accounts", "what work packages",
                           "show me the options", "enumerate"],
            endpoint_url=f"{base}/enumerate_instances",
            owner_persona=OWNER_PERSONA,
            domains=DOMAINS,
            cost_class="fast",
            provider="engine_fin_finance",
            timeout_s=5.0,
        )
    except Exception as exc:  # pragma: no cover
        print(f"[engine-fin] enumerateInstances provider registration failed: {exc}")

    yield


# TRANSPORT AUTH (OBSERVE) — the birth rule. An engine born without it is an unauthenticated
# inbound surface that looks finished, which is exactly the class `unminted-caller-enumeration`
# found across five repos. One implementation, from the mesh membership package: validate
# whatever arrives, log the caller posture per request, REFUSE NOTHING until
# REQUIRE_TRANSPORT_AUTH flips. The announcement is the pre-positioned string the fresh-deploy
# gauge reads — an engine that takes the dependency but loses the announcement has a real
# posture nothing can observe.
from iagent_mesh.transport_auth import announce as _announce_transport_auth  # noqa: E402
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs  # noqa: E402
from iagent_mesh.transport_auth import current_caller as _current_caller  # noqa: E402
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth  # noqa: E402

_announce_transport_auth(component="engine-fin")

app = FastAPI(
    title="Engine F — Program Finance",
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("engine-fin")), Depends(asset_inputs.capture_bearer)],
    lifespan=lifespan,
)

# Readiness waits for registration, with a deadline and a loud failure (see utils.mesh_registration).
try:  # pragma: no cover - import path differs by runtime
    from utils.mesh_registration import mount_readiness as _mount_readiness
except ImportError:  # pragma: no cover
    from agent_fleet.utils.mesh_registration import mount_readiness as _mount_readiness
_mount_readiness(app)

# ── /version ────────────────────────────────────────────────────────────────────────
# ONE IMPLEMENTATION, MOUNTED PER SERVICE. The import dance matches the other utils:
# engine images flatten `agent_fleet/utils` -> `/app/utils`, the bff image keeps the
# package path. Reports the sha BAKED INTO THE IMAGE, never one a chart injected.
try:  # pragma: no cover - import path differs by runtime
    from utils.version_endpoint import mount_version as _mount_version
except ImportError:  # pragma: no cover
    from agent_fleet.utils.version_endpoint import mount_version as _mount_version
_mount_version(app, "engine-fin")



class MeasureRequest(BaseModel):
    """The envelope. `params` carries the slots; there is no state ref.

    NO `state_ref`, AND THE ABSENCE IS THE POINT. Engine P's envelope carries one because a
    planning question can be asked of a scenario that does not yet exist. A finance question
    is asked of what was reported; there is no forkable state, so there is nothing to name.
    """
    params: dict[str, Any] = Field(default_factory=dict)
    # Defaulted so an old-shape caller does not 422 at the roll; an empty `user_email` sees
    # nothing, so the default fails closed.
    user_email: str = ""


# Telemetry census: /health reports spans the leaf lost. telemetry.py sits at /app in the
# fleet image; guarded so a missing shim never breaks startup (None = nothing emitted).
try:
    from telemetry import emit_misses
except Exception:  # pragma: no cover -- telemetry never load-bearing
    def emit_misses():  # type: ignore[misc]
        return None


@app.get("/health")
def health() -> dict[str, Any]:
    """Liveness plus what this process believes about itself — AND NOTHING MORE.

    ⛔ `verbs` HERE IS NOT EVIDENCE OF REGISTRATION, and the field carries the warning
    because the number is otherwise irresistible. It counts this engine's OWN IN-PROCESS
    TABLE, built from the hardcoded catalogue above at import time. It reads 6:

      * when the mesh holds bare endpoints instead of FQDNs
      * when the engine never re-registered at all
      * when the reregister hook never ran

    It measures the engine's opinion of itself, not the mesh's record of it, and it would
    green-light exactly the failure it looks like it detects. Engine P's `verbs: 14` was
    written into a prep doc as "the signature that matters most" and was later struck out for
    precisely this. VERIFY IN THE GRAPH — see §9 of docs/runbooks/adding-an-engine.md.
    """
    return {
        "status": "ok",
        "engine": "engine-fin",
        "verbs": len(VERBS),
        "verbs_are_not_proof_of_registration": (
            "in-process table only; verify verb edges in Neo4j by name — runbook §9"
        ),
        "data": notional_banner(),
        "reported_periods": sorted({f.period for f in STATE.facts}),
        "telemetry_misses": emit_misses(),
    }


@app.get("/verbs")
def list_verbs() -> dict[str, Any]:
    """The catalogue as this process holds it, with each verb's declared slots.

    Useful for spot-checking a declaration against a signature WITHOUT a cluster — which is
    the one thing this endpoint is good for. It is not a registration check either.
    """
    return {"verbs": [
        {
            "verb": v["verb"],
            "fn": v["fn"],
            "input_uri": v["input_uri"],
            "output_uri": measures.OUTPUT_URI[v["fn"]],
            "slots": with_live_vocabularies(slots_for(v["fn"]), calendar=_vocab_calendar()),
        }
        for v in VERBS
    ] + [
        {
            "verb": "mesh:" + r.verb,
            "fn": r.measure_id,
            "input_uri": _declared_input_uri(),
            "output_uri": measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS,
            "slots": with_live_vocabularies(_declared_slots(r), phrases=False),
        }
        for r in DECLARED.values() if not r.is_cell
    ] + ([{
        "verb": COMPARE_VERB, "fn": COMPARE_FN, "input_uri": _declared_input_uri(),
        "output_uri": measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS, "slots": _compare_slots(),
    }] if _cell_rows() else [])}


def _answer_sources(urn: Optional[str], receipt: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    """The `sources` of an answer: the one dataset it was computed over, with its as-of (ruled
    2026-11-23). Empty when the answer read no asset (the seed). Built from the receipt the answer's
    `data_provenance` cites, never from a second read. The label is the name part of a
    `urn:li:dataset:(<platform>,<name>,<env>)` URN, else the whole URN."""
    if not urn or receipt is None:
        return []
    label = urn
    if urn.startswith("urn:li:dataset:(") and urn.endswith(")"):
        parts = urn[len("urn:li:dataset:("):-1].split(",")
        if len(parts) == 3 and parts[1]:
            label = parts[1]
    as_of = export_dates.data_as_of(receipt)
    return [{
        "type": "catalog_asset",
        "label": label,
        "uri": urn,
        "snippet": f"Data as of: {as_of}. {asset_inputs.ticket_clause(receipt)}",
        "data_as_of": as_of,
    }]


def _source_sources(source: Optional[dict[str, str]], receipts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`_answer_sources` for the state builders, whose `source` is None, a seed or an asset."""
    if source and source["kind"] == "asset":
        return _answer_sources(source["urn"], _the_receipt(receipts, source["urn"]))
    return []


#: THE BUILT-INS THAT TAKE A `window`, derived from the signatures (never typed): each states in its answer which
#: periods it used and whether they were asked or defaulted (`window`, `window_source`, `window_asked`,
#: `window_note`).
WINDOW_VERBS: frozenset[str] = frozenset(
    fn for fn in measures.OUTPUT_URI
    if callable(getattr(measures, fn, None)) and "window" in inspect.signature(getattr(measures, fn)).parameters)


def _vocab_calendar() -> Any:
    """The calendar whose quarter, half and fiscal-year labels the `window` slot offers: the dataset contract's, else
    the one declared; None when neither can be read (the slot then offers the period labels and the phrases)."""
    cals = measure_verbs._fiscal_calendar
    try:
        if asset_inputs.dataset_urn() is not None:
            return cals.calendar_for(asset_inputs.dataset_contract().calendar)
    except (asset_inputs.AssetUnavailable, cals.FiscalCalendarError):
        return None
    cal = cals.default_calendar()
    return cal if cal.periods else None


def _window_calendar(source: Optional[dict[str, str]]) -> Any:
    """The fiscal calendar a window is read in: the dataset contract's over an asset, else the one declared.
    With none declared (a test that installs bare labels), the labels alone: a period is named, and no quarter,
    half or fiscal year is."""
    cals = measure_verbs._fiscal_calendar
    if source is not None and source["kind"] == "asset":
        return cals.calendar_for(asset_inputs.dataset_contract().calendar)
    cal = cals.default_calendar()
    return cal if cal.periods else period_phrases.labels_only_calendar(fiscal_periods())


def _periods_holding_data(states: list[Any], program_id: Any, order: dict[str, int]) -> set[str]:
    """The calendar periods in which the program has a fact with a BCWP or an ACWP, over every state given."""
    held: set[str] = set()
    for state in states:
        accounts = {c.ca_id for c in state.accounts_of(program_id)}
        wp_ids = {w.wp_id for w in state.work_packages if w.ca_id in accounts}
        held |= {f.period for f in state.facts_for(wp_ids)
                 if f.period in order and (f.bcwp is not None or f.acwp is not None)}
    return held


def _periods_read(states: list[Any], source: Optional[dict[str, str]], program_id: Any,
                  calendar: Any) -> tuple[list[str], set[str]]:
    """`(periods, reporting periods)` of the read the verb computes over, never a second one.

    `periods`: the calendar's, from the first in which the program has a fact with a BCWP or an ACWP through the
    last. These are the periods a verb called with no window sums. The second is what the data names as its own
    reporting period: over an asset whose contract declares a status column and whose frame carries it, that
    column's values; otherwise empty. Grouped, every group's state is read together."""
    order = calendar.order
    facts_in = _periods_holding_data(states, program_id, order)
    status_values: set[str] = set()
    for state in states:
        frame = getattr(state, "frame", None)
        if source is not None and source["kind"] == "asset" and frame is not None:
            column = asset_inputs.dataset_contract().status_column
            if column and column in frame.columns:
                status_values |= set(frame[column].drop_nulls().to_list())
    if not facts_in:
        return [], status_values
    first, last = min(facts_in, key=order.__getitem__), max(facts_in, key=order.__getitem__)
    return [p for p in calendar.labels if order[first] <= order[p] <= order[last]], status_values


def _through_cutoff(periods: list[str], status_values: set[str], calendar: Any) -> list[str]:
    """The reported periods a PHRASE is read against: the first reported period through the cut-off, which is
    the reporting period the data names, else the last of `periods`. More than one named, or one the calendar
    does not hold, is refused (`window_cutoff_ambiguous`), never picked."""
    order = calendar.order
    if len(status_values) > 1:
        raise period_phrases.WindowRefused(
            "window_cutoff_ambiguous",
            f"the data names more than one reporting period ({', '.join(sorted(status_values))}); "
            "none is picked for you")
    cutoff = next(iter(status_values), periods[-1])
    if cutoff not in order:
        raise period_phrases.WindowRefused(
            "window_cutoff_ambiguous", f"the data's reporting period {cutoff!r} is not in the fiscal calendar")
    return [p for p in calendar.labels if order[periods[0]] <= order[p] <= order[cutoff]]


def _resolve_window(window: Any, states: list[Any], source: Optional[dict[str, str]],
                    program_id: Any) -> Optional[period_phrases.Resolution]:
    """`window` (what was asked, or None) as the periods the verb is called with, and the words that say so.
    None when the program has no reported period at all: the verb then answers (or refuses) as it always did."""
    try:
        with (_asset_read_errors(source["urn"]) if source is not None and source["kind"] == "asset"
              else nullcontext()):
            calendar = _window_calendar(source)
            periods, named = _periods_read(states, source, program_id, calendar)
            held = _periods_holding_data(states, program_id, calendar.order)
        if not periods:
            return None
        if window is None:
            # THE DEFAULT STATES WHAT WAS SUMMED: the verb is called with no window, so a period after the data's
            # reporting period is in the figure, and the answer says so. A status column decides no figure here,
            # so one that cannot be read refuses nothing.
            # A MONTH INSIDE THE SPAN WITH NO FACT is summed (as nothing) but not stated as read: named empty.
            return period_phrases.name_empty(
                period_phrases.default(periods, calendar=calendar, settings=period_phrases.settings(),
                                       reporting=next(iter(named)) if len(named) == 1 else None),
                held, calendar.order)
        return period_phrases.name_empty(
            period_phrases.resolve(window, calendar=calendar, settings=period_phrases.settings(),
                                   reported=_through_cutoff(periods, named, calendar)),
            held, calendar.order)
    except period_phrases.WindowRefused as exc:
        asked = None if window is None else ([window] if isinstance(window, str) else list(window))
        detail: dict[str, Any] = {"window_refused": exc.code, "asked": asked, "message": exc.message}
        if asked is not None:
            # ADDITIVE: where the period check this window always met would have refused it, its own key and
            # its own words stay, so a reader of the old refusal still finds it.
            try:
                periods_in(asked)
            except NotInModel as old:
                detail = {"not_in_model": str(old), **detail}
        raise HTTPException(status_code=422, detail=detail) from exc


def _precheck_window(asked: Any) -> None:
    """A window that names nothing the engine reads is refused before the read, as master refused it."""
    try:
        cals = measure_verbs._fiscal_calendar
        cal = None
        try:
            cal = cals.calendar_for(asset_inputs.dataset_contract().calendar) \
                if asset_inputs.dataset_urn() is not None else cals.default_calendar()
        except (asset_inputs.AssetUnavailable, cals.FiscalCalendarError):
            cal = None
        if cal is None or not cal.periods:
            cal = period_phrases.labels_only_calendar(fiscal_periods())
        period_phrases.check_named(asked, calendar=cal, settings=period_phrases.settings())
    except period_phrases.WindowRefused as exc:
        names = [asked] if isinstance(asked, str) else list(asked)
        detail: dict[str, Any] = {"window_refused": exc.code, "asked": names, "message": exc.message}
        try:
            periods_in(names)
        except NotInModel as old:
            detail = {"not_in_model": str(old), **detail}
        raise HTTPException(status_code=422, detail=detail) from exc


def _to_date_from(fn: str, resolution: Optional[period_phrases.Resolution], states: list[Any],
                  source: Optional[dict[str, str]], program_id: Any) -> Optional[str]:
    """Where "to date" starts in an answer that holds such a figure: the first period the program has a fact
    in, over the very states the figures were computed from. None for a measure with no such figure."""
    if resolution is None or not _reads_to_date(fn):
        return None
    with (_asset_read_errors(source["urn"]) if source is not None and source["kind"] == "asset" else nullcontext()):
        periods, _ = _periods_read(states, source, program_id, _window_calendar(source))
    return periods[0] if periods else None


def _window_statement(asked: Any, exact_window: Optional[list[str]], states: list[Any],
                      source: Optional[dict[str, str]], program_id: Any) -> Optional[period_phrases.Resolution]:
    """What the answer says about its window. Exact period labels: those periods, as asked. No window: every
    period summed, said so. A phrase: the periods it resolves to (or a refusal). A phrase over a program
    with no reported period is the period check's own refusal, as before this existed."""
    if exact_window is not None:
        with (_asset_read_errors(source["urn"]) if source is not None and source["kind"] == "asset"
              else nullcontext()):
            calendar = _window_calendar(source)
            reported, _ = _periods_read(states, source, program_id, calendar)
            held = _periods_holding_data(states, program_id, calendar.order)
        order = calendar.order
        # A period in which the program has no fact (before the first, after the last, or between) holds no
        # data: it is named as such, and is not among the periods used.
        missing = [p for p in exact_window if p in order and p not in held] if reported else []
        return period_phrases.exact(exact_window, asked, missing=missing)
    resolution = _resolve_window(asked, states, source, program_id)
    if resolution is None and asked is not None:
        periods_in(asked)  # raises NotInModel: a phrase was never a period
    return resolution


def _in_the_resolved_periods(states: list[tuple[Any, Any]], source: Optional[dict[str, str]],
                             periods: list[str], program_id: Any, *, to_date: bool) -> list[tuple[Any, Any]]:
    """`[(group, state)]` read over every period, as the read of those period labels would have given them: a
    phrase's rows, groups, row counts and drills are the labels' own. A group with no row in them is dropped,
    and none left is the labels' refusal. The seed is not read by period, so it passes.
    `to_date`: the states keep the periods before the resolved ones too, as the labels' read does."""
    if not source or source["kind"] != "asset":
        return states
    contract = asset_inputs.dataset_contract()
    kept = periods_through(periods) if to_date else periods
    held = [(group, asset_inputs.state_in_periods(one, contract, kept, shown=periods)) for group, one in states]
    held = [(group, one) for group, one in held if one is not None]
    if not held:
        raise NotInModel(f"the asset holds no rows for program {program_id!r} in this window")
    return held


def _refuse_a_window_with_nothing_read(resolution: Any, source: Optional[dict[str, str]], program_id: Any) -> None:
    """Raise `NotInModel` when a window asked for holds no period with data: before, after or between the reported
    periods alike. An answer names only the periods it read, and one that read none is no answer. The asset refuses
    this at its read, in these words; the seed is not read by period, so the same refusal is made here, from the
    same statement. None: nothing was resolved."""
    if resolution is None or [p for p in resolution.periods if p not in resolution.empty]:
        return
    where = "asset" if source and source.get("kind") == "asset" else "seed"
    raise NotInModel(f"the {where} holds no rows for program {program_id!r} in this window")


def _refuse_pathlike_id(fn: str, refusal: Callable[[], Exception]) -> None:
    """Raise `refusal()` when an id taken from a request holds a dot, a slash or a backslash. Called BEFORE the
    id is looked up in `DECLARED`, with the refusal the route gives an unknown id, so a dotted or
    path-like id never reaches a lookup (proposal #666, 8.4). Measure ids are `fin_[a-z0-9_]+`."""
    if any(c in fn for c in "./\\"):
        raise refusal()


def _unknown_measure(fn: str) -> Callable[[], Exception]:
    return lambda: HTTPException(status_code=404, detail=f"unknown measure {fn!r}")


def _served_choice(slot: dict[str, Any], served: list[str]) -> dict[str, Any]:
    """`slot` narrowed to the values that are served, in the slot's own order, with its labels and
    phrases narrowed to match."""
    values = [v for v in slot["values"] if v in served]
    out = {**slot, "values": values, "value_labels": {v: slot["value_labels"][v] for v in values}}
    if "value_phrases" in slot:
        out["value_phrases"] = {v: p for v, p in slot["value_phrases"].items() if v in values}
    return out


def _compare_envelope(params: dict[str, Any], *, caller: str, route: bool) -> dict[str, Any]:
    """Serve the compare action: find the cell row for the asked `(figures, aspect)` and answer AS THAT
    ROW, through `_measure_envelope`, so the cell check, the visibility rules and the row's own asks
    (its versions) run unchanged and the answer is the one `/measure/<measure_id>` gives.

    Every ask is a 422 `needs_slots` naming the choices, never a 403/409. An ask for `figures` offers
    only the figures some cell serves (ruled 2026-12-19, Q4), whether they are missing, unknown, or
    have no cell. A missing `aspect` is `all`:
    served, it is answered with `compare_note` naming the other aspects served for those figures;
    unserved, it is asked."""
    slots = {s["name"]: s for s in _compare_slots()}
    cells = {(r.figures, r.aspect): r for r in _cell_rows()}
    figures_served = [f for f in slots["figures"]["values"] if any(f == c[0] for c in cells)]

    def ask(name: str, served: list[str]) -> HTTPException:
        return HTTPException(status_code=422, detail={
            "needs_slots": [name], "question": refusal_for(COMPARE_FN, [_served_choice(slots[name], served)]),
            "slots": [_served_choice(slots[name], served)]})

    missing = [_served_choice(s, figures_served) if s["name"] == "figures" else s
               for s in slots.values() if s["kind"] == "spoken-mandatory" and params.get(s["name"]) is None]
    if missing:
        raise HTTPException(status_code=422, detail={
            "needs_slots": [m["name"] for m in missing],
            "question": refusal_for(COMPARE_FN, missing), "slots": missing})
    figures = params["figures"]
    if figures not in slots["figures"]["values"]:
        raise ask("figures", figures_served)
    aspects_served = [a for a in slots["aspect"]["values"] if (figures, a) in cells]
    if not aspects_served:
        raise ask("figures", figures_served)
    asked = params.get("aspect")
    aspect = asked if asked is not None else slots["aspect"]["default"]
    if (figures, aspect) not in cells:
        raise ask("aspect", aspects_served)
    rest = {k: v for k, v in params.items() if k not in ("figures", "aspect")}
    envelope = _measure_envelope(cells[(figures, aspect)].measure_id, rest, caller=caller, route=route)
    others = [a for a in aspects_served if a != aspect]
    if asked is None and others:
        envelope = {**envelope, "compare_note": "Also served for these figures, by aspect: " + ", ".join(others) + "."}
    return envelope


def _measure_envelope(fn: str, params: dict[str, Any], *, caller: str, route: bool = False) -> dict[str, Any]:
    """Execute one verb and build the envelope `/measure/{fn}` serves.

    `caller` IS REQUIRED, AND HAS NO DEFAULT, so that no route can reach a declared measure
    without saying who is asking: the first thing this does is `_require_cell`, which refuses a
    caller holding none of the row's cells. The routes also check it themselves, earlier
    (`/package_export` and `/cdrl_export` before ANY panel or source is measured), which is
    deliberate redundancy: the early check makes a refusal happen before anything is measured,
    and this one is what no future route can skip.

    THE ONE PLACE A VERB IS RUN AND SHAPED. Item 3's rule — "seeding and packageExport read
    the same thing" — has a counterpart on this engine's own side: `package_export` below
    calls this function once per panel, so the envelopes a package carries (including their
    `artifact_id`s) are byte-for-byte the ones an ordinary `/measure/{fn}` caller would have
    received for the same params. Two implementations that happened to agree is exactly what
    this split exists to foreclose.

    The response carries `output_uri` and rows and NOTHING about presentation. What archetype
    draws this is `select_presentation`'s decision, made from the payload against the caller's
    registered menu (ADR-0042 §2). An engine that named a view here would re-open
    `archetype-chosen-before-data` from the other end.
    """
    _refuse_pathlike_id(fn, _unknown_measure(fn))
    if fn == drill.DRILL_FN:
        if not route:  # a drill is a follow-up on one answer, never a panel of a package
            raise HTTPException(status_code=404, detail=f"unknown measure {fn!r}")
        return _drill_page(params, caller)  # names no program: the value does, and the page checks the caller against it
    if fn == COMPARE_FN and _cell_rows():
        return _compare_envelope(params, caller=caller, route=route)
    _require_cell(fn, caller)
    if fn in DECLARED:
        return _declared_envelope(DECLARED[fn], params)
    if fn not in measures.OUTPUT_URI:
        raise HTTPException(status_code=404, detail=f"unknown measure {fn!r}")
    func = getattr(measures, fn, None)
    if func is None:  # pragma: no cover — OUTPUT_URI and the module agree by construction
        raise HTTPException(status_code=500, detail=f"measure {fn!r} declared but not implemented")

    # ── THE DECLARED REFUSAL, FIRED FROM THE DECLARATION ─────────────────────────────────
    #
    # A missing spoken-mandatory slot is refused BEFORE the call, with a message built from
    # `slots_for` — so the three EAC method names in the refusal come out of the `Literal`
    # rather than out of a string someone typed, and a fourth formula appears in the refusal
    # on the same edit that adds it.
    #
    # 422 WITH A NAMED CHOICE, not 400 "bad params". This is ADR-0045's designed behaviour:
    # a bare "what's the EAC" is REFUSED, and the refusal names the choice, because the cost
    # of guessing here is an unrequested ASSERTION — a number somebody repeats in a meeting.
    missing = missing_mandatory(fn, params)
    if missing:
        raise HTTPException(status_code=422, detail={
            "needs_slots": [m["name"] for m in missing],
            "question": refusal_for(fn, missing),
            "slots": missing,
        })

    if fn in lookups.LOOKUP_FNS:
        return _lookup_envelope(fn, params)

    # THE VERSION, after the cell and visibility checks and before any read: over a dataset that declares
    # versions a built-in reads exactly one, spoken or the row's default; nothing is read without it.
    version = how = None
    if _reads_a_version(fn):
        with _asset_read_errors(asset_inputs.dataset_urn()):
            contract = asset_inputs.dataset_contract()
        version, how = _builtin_version(fn, params, contract)
    asked = params if version is None else {**params, "version": version}  # what the answer is addressed by
    fparams = params if version is None else {k: v for k, v in params.items() if k != "version"}

    # A BUILT-IN WHOSE ROW OPTS IN to `group_by` / `filter` (design note 3.2). A request naming neither
    # control is answered as it always was (this built-in has shipped answers, and the export profiles read
    # it: it is NOT held to additivity), and the envelope only says the controls are offered.
    opt = _builtin_row(fn)
    opted = opt is not None and bool(opt.controls)
    named = opted and any(k in params for k in grouping.CONTROL_PARAMS)
    group_by: list[str] = []
    filters: list[dict[str, Any]] = []
    contract = None
    if opted:
        urn = asset_inputs.dataset_urn()
        if urn is not None:  # never a seed row: the loader refuses a seed row with controls
            with _asset_read_errors(urn):
                contract = asset_inputs.dataset_contract()
    if named:
        fparams = {k: v for k, v in fparams.items() if k not in grouping.CONTROL_PARAMS}
        try:
            group_by, filters = grouping.parse(
                params, max_group_by=opt.group_by_max, group_by_declared=bool(opt.group_by_max),
                filter_declared=opt.filterable)
            grouping.check_dimensions(group_by, filters, () if contract is None else grouping.declared_dimensions(
                contract, row_params=("program_id", "ca_id", "window", "version"),  # it reads one version
                exclude=(contract.scope, contract.period_column)))
        except grouping.Refused as exc:
            raise HTTPException(status_code=422, detail=exc.detail) from exc

    # THE WINDOW IS RESOLVED AFTER THE READ, never before it: the cut-off and the first reported period come
    # from the same read the verb computes over. So the read is made over every period of the program (a
    # phrase is not a period, and `_asset_state` would refuse it), and the verb is called with the periods the
    # phrase resolved to (`period_phrases.resolve`). Only a verb with a `window` parameter takes this path.
    #
    # THE READ IS MASTER'S READ, except where the window is a phrase (which master refused): no window asked
    # reads every period; exact period labels read as `periods_in` always did, and the verb and the drill
    # take them as before. The DEFAULT computation is unchanged (the verb is called with no window); it is
    # only STATED, as the periods it sums.
    takes_window = fn in WINDOW_VERBS
    asked_window = params.get("window") or None
    exact_window: Optional[list[str]] = None
    if takes_window and asked_window is not None:
        try:
            exact_window = periods_in(asked_window)
        except NotInModel:
            exact_window = None
    phrased = takes_window and asked_window is not None and exact_window is None
    if phrased:
        _precheck_window(asked_window)
    source_params = {k: v for k, v in fparams.items() if k != "window"} if phrased else fparams
    resolution: Optional[period_phrases.Resolution] = None
    try:
        # THE SAME SELECTION `_declared_envelope` makes: with the flag set a built-in computes over
        # the asset as the caller (ruled 2026-11-08), unless its row declares `source: seed`.
        receipts: list[dict[str, Any]] = []
        if named and contract is not None:
            states, source = _measure_source(
                fn, source_params, receipts, version,
                controls={"group_by": group_by, "filters": filters, "reads_budget": None})
            if takes_window:
                resolution = _window_statement(asked_window, exact_window, [one for _, one in states], source,
                                               params.get("program_id"))
                # NO `_refuse_a_window_with_nothing_read` HERE: a grouped read is of the asset only, which refuses
                # an empty window itself, at the read or in `_in_the_resolved_periods`, in the same words.
                if phrased:
                    fparams = {**fparams, "window": resolution.periods}
                    states = _in_the_resolved_periods(states, source, resolution.periods, params.get("program_id"),
                                                      to_date=_reads_to_date(fn))
            parts = []
            for group, one in states:
                part = func(one, **_state_params(fparams, source))
                if group:
                    part = [{"period": r["period"], "group": dict(group),
                             **{k: v for k, v in r.items() if k != "period"}} for r in part]
                parts.append(part)
            rows = [r for part in parts for r in part]
            state, read = None, [one for _, one in states]
        else:
            state, source = _measure_source(fn, source_params, receipts, version)
            if takes_window:
                resolution = _window_statement(asked_window, exact_window, [state], source,
                                               params.get("program_id"))
                _refuse_a_window_with_nothing_read(resolution, source, params.get("program_id"))
                if phrased:
                    fparams = {**fparams, "window": resolution.periods}
                    [(_, state)] = _in_the_resolved_periods(
                        [({}, state)], source, resolution.periods, params.get("program_id"),
                        to_date=_reads_to_date(fn))
            rows = func(state, **_state_params(fparams, source))
            parts, read = [rows], [state]
        to_date_from = _to_date_from(fn, resolution, read, source, params.get("program_id"))
    except MethodRequired as exc:
        # THE SECOND GATE. Unreachable through this route (the declaration check above fires
        # first) and kept anyway, because ADR-0045 requires the refusal to live in the VERB
        # rather than in the caller's discipline — a caller reaching the function directly
        # must get the same answer this route gives.
        raise HTTPException(status_code=422, detail={
            "needs_slots": ["method"], "question": str(exc),
        }) from exc
    except NotInModel as exc:
        # 422, not 404, and never an empty result. "The model does not capture X" is an
        # ANSWER the refusal path renders; an empty row set renders as "none found", which is
        # a false statement about something that does not exist.
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    except TypeError as exc:
        raise HTTPException(status_code=400, detail=f"bad params for {fn}: {exc}") from exc

    unit = _answer_unit(fn, rows, source)  # the rows' own unit, never the table's, once rows exist
    controls_said = {"group_by": group_by, "filter": filters}  # a name, so the wire census sees one key, `controls`
    opens = fn in drill.BUILTIN_OPENS and source is not None and source["kind"] == "asset" and state is not None
    if opens:
        # Each ranked row opens to the dataset rows its amount was computed from: counted from the
        # frame the state's facts came from (one read), never a second one.
        as_of = _the_receipt(receipts, source["urn"]).get("as_of")
        as_of = as_of if isinstance(as_of, str) and as_of else None
        window = fparams.get("window")  # the resolved periods, never the words that were asked
        drill.annotate_builtin(
            fn, rows, state.frame, asset_inputs.dataset_contract(), as_of=as_of, params=params,
            window=None if window is None else periods_in(window), version=version)
        if as_of is None:
            log.info("fin.drill_unavailable measure=%s reason=as_of_unavailable", fn)

    return {
        "measure": fn,
        "output_uri": measures.OUTPUT_URI[fn],
        # THE KEY THE BRIEF CITES (`fin_program_brief.py` reads `artifact_id`). Absent, every
        # finding carried `artifact: null`. Content-addressed — see `_artifact_id`.
        "artifact_id": _artifact_id(fn, asked, rows),
        # DECLARED, NEVER INFERRED. The verb's measure ROW declares the unit; a verb whose row declares
        # none emits no such key and the renderer keeps showing a bare number rather than guessing a
        # currency this payload never sent — which is why `fin_performance_indices`'s row declares none:
        # CPI is a ratio, and a dollar sign on 0.85 is a lie the producer told.
        **({"value_unit": unit} if measure_verbs.row_unit(SOURCES.get(fn)) else {}),
        **({"value_label": measures.VALUE_LABEL[fn]} if fn in measures.VALUE_LABEL else {}),
        # MULTI_SERIES only. Same absent-means-silent rule: a verb that declares no series
        # sends no `series` key, and the archetype refuses rather than guessing which of its
        # numeric columns to plot.
        **({"series": _series_in(measures.SERIES[fn], unit)} if fn in measures.SERIES else {}),
        # The dashed reference line. Static per verb; the card draws it and says nothing
        # about which side of it is good, because that differs by measure.
        **({"reference": measures.REFERENCE[fn]} if fn in measures.REFERENCE else {}),
        # THE DISCLOSURE RIDES ON THE PAYLOAD, not only in a docstring. A finance figure that
        # leaves this engine without saying it is notional is a figure somebody can paste
        # into a deck, and a docstring is not visible from a screenshot.
        "data_provenance": _source_provenance(source, receipts, version),
        **({} if source is None else {"data_source": source}),
        **({"sources": _src} if (_src := _source_sources(source, receipts)) else {}),
        # THE ONE VERSION a built-in read over a dataset that declares versions, and whether the caller
        # spoke it or the row's default filled it; absent over a dataset that declares none.
        # Two literal keys, each its own conditional spread, for the wire census.
        **({"version": version} if version is not None else {}),
        **({"version_source": how} if version is not None else {}),
        # WHICH PERIODS THIS ANSWER USED, and whether they were asked or defaulted: a verb with a `window`
        # parameter states it, so a silent default is not an answer. Four literal keys, each its own
        # conditional spread, for the wire census (as `version` above). Absent for a verb with no window.
        **({"window": [p for p in resolution.periods if p not in resolution.empty]} if resolution is not None else {}),
        **({"window_source": resolution.source} if resolution is not None else {}),
        **({"window_asked": resolution.asked} if resolution is not None and resolution.source == "asked" else {}),
        **({"window_note": resolution.note} if resolution is not None else {}),
        # WHERE "TO DATE" STARTS, beside the periods shown: only for an answer that holds such a figure.
        **({"to_date_from": to_date_from} if to_date_from is not None else {}),
        # Only when the phrase file is missing or broken and no window arrived: a phrase may have been said and lost.
        **({"window_phrases_unread": resolution.phrases_unread}
           if resolution is not None and resolution.phrases_unread else {}),
        # COMPUTED FROM THE ROWS, so it is emitted here rather than declared in a table — and
        # ABSENT WHEN THERE IS NOTHING TO SAY. A verdict key holding None would make the card
        # render an empty caption slot; omission is the honest-absence rule this envelope
        # already follows for `value_unit`.
        # More than one group: a verdict (and the summary and restatements below) would describe one group only.
        **(
            {"verdict": _v}
            if len(parts) <= 1 and fn in measures.VERDICT and (_v := measures.VERDICT[fn](rows)) is not None
            else {}
        ),
        # ENVELOPE FACTS DERIVED FROM THE ROWS. Merged rather than copied onto each row: a
        # per-row copy of an envelope fact is a fact that can disagree with itself.
        **(
            measures.SUMMARY[fn](rows) or {}
            if len(parts) <= 1 and fn in measures.SUMMARY else {}
        ),
        **({"limits": {"max_rows": asset_inputs.drill_max_rows()}} if opens else {}),
        # A BUILT-IN ROW'S RESTATEMENTS (Q6), filled from the rows above and ABSENT WHEN THE ROW
        # DECLARES NONE: same absent-means-silent rule. A sentence the rows cannot fill is named
        # under `explanations_withheld`, never served partly filled.
        # Two literal keys, each its own conditional spread, so the wire census reads both names
        # (an opaque `**helper()` is a key source it cannot see).
        **({"explanations": _ex} if len(parts) <= 1 and (_ex := (_exw := _explanations_of(fn, rows))[0]) else {}),
        **({"explanations_withheld": _wh} if len(parts) <= 1 and (_wh := _exw[1]) else {}),
        # An opted-in built-in says the controls are offered, and over the asset its grain.
        **({"grain": _grain(contract, group_by)} if opted and contract is not None else {}),
        **({"controls": controls_said} if opted else {}),
        "rows": rows,
    }


def _lookup_envelope(fn: str, params: dict[str, Any]) -> dict[str, Any]:
    """The envelope of a built-in LOOKUP (`lookups.LOOKUP_FNS`): a governed read of the deployment's
    declared dataset as the caller, shaped as INSTANCES_BY_PROPERTY with the answer's own keys beside
    it. No amount, unit or verdict. Asset only: with no dataset configured the verb refuses (422
    `no_dataset`) and never answers from the seed. A refusal is a 422 with its own `error` code."""
    unknown = sorted(set(params) - set(lookups.LOOKUP_PARAMS[fn]))
    if unknown:
        raise HTTPException(status_code=400, detail=f"bad params for {fn}: {unknown}")
    try:
        depth = lookups.check_depth(1 if params.get("depth") is None else params["depth"]) if fn == "fin_hierarchy_children" else None
        urn = asset_inputs.dataset_urn()
        if urn is None:
            raise lookups.LookupRefused(
                "no_dataset", "this lookup reads the deployment's declared dataset; none is configured")
        program_id = params["program_id"]
        receipts: list[dict[str, Any]] = []
        with _asset_read_errors(urn):
            contract = asset_inputs.dataset_contract()
            read = _ticketed_reader(receipts)
            if fn == "fin_calendar_periods":
                got = asset_inputs.read_calendar_status(read, urn, program_id=program_id, contract=contract)
                answer = lookups.calendar_answer(got.calendar, got.status, got.status_column)
            else:
                levels = asset_inputs.hierarchy_levels(contract)
                if not levels:
                    raise lookups.LookupRefused(
                        "hierarchy_not_declared",
                        "the dataset contract declares no hierarchy; the lookup needs its level columns")
                rows = asset_inputs.read_hierarchy_rows(read, urn, program_id=program_id, contract=contract)
                answer = lookups.hierarchy_answer(
                    program_id, params["element"], depth, contract.scope,
                    [(contract.scope, asset_inputs.ROLE_SCOPE), *levels], rows)
    except lookups.LookupRefused as exc:
        raise HTTPException(status_code=422, detail={"error": exc.code, "message": exc.message}) from exc
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    receipt = _the_receipt(receipts, urn)
    envelope = {  # not `return {`: the wire seals select the built-in builder by that anchor
        "measure": fn,
        "output_uri": measures.OUTPUT_URI[fn],
        "artifact_id": _artifact_id(fn, params, answer["rows"]),
        "data_provenance": asset_inputs.provenance(urn, receipt),
        "data_source": {"kind": "asset", "urn": urn},
        "sources": _answer_sources(urn, receipt),
        **answer,
    }
    return envelope


def _explanations_of(fn: str, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """`(explanations, withheld)` of a built-in's row over its served rows; `([], [])` when the row
    declares none. The envelope spreads each only when it is non-empty."""
    row = SOURCES.get(fn)
    if row is None or not row.explanations:
        return [], []
    return measures.explanations_for(fn, row.explanations, rows)


def _declared_envelope(row: "measure_verbs.MeasureVerbRow", params: dict[str, Any]) -> dict[str, Any]:
    """The envelope of a DECLARED measure: the MULTI_SERIES shape `fin_performance_indices`
    answers in (cortex's MULTI_SERIES contract: `rows` by `period`, declared `series`, optional
    `reference`), with `series` and `reference` from the row and the method beside the figure.
    `render` is a copy of the row's render block: it names the archetype the row declares, so
    presentation can select it without the output class being on any menu.

    `verdict` is the mechanical restatement `measure_verbs.declared_verdict` builds from the row's
    own reference (absent when there are no rows), so the brief never falls back to "reported
    (see artifact)". `method` carries the module's bytes' hash, so the
    figure names the exact code that computed it (ADR-0053 section 5).
    """
    unknown = sorted(set(params) - set(row.params) - set(row.controls))
    if unknown:
        raise HTTPException(status_code=400, detail=f"bad params for {row.measure_id}: {unknown}")
    missing = [n for n in row.params if _declared_param_required(row, n) and params.get(n) is None]
    if missing:
        raise HTTPException(status_code=422, detail={
            "needs_slots": missing, "question": refusal_for(
                "fin_performance_indices", [s for s in _declared_slots(row)
                                            if s["name"] in missing]),
        })
    if row.kind == measure_verbs.KIND_DATASET:
        if row.archetype == "MULTI_SERIES":
            return _dataset_series_envelope(row, params)
        if row.archetype == "INSTANCES_BY_PROPERTY":
            return _variance_envelope(row, params)
        return _dataset_envelope(row, params)
    # THE VERSION of a state row that lists one, after the cell and param checks and before any read:
    # the one resolver a built-in uses (`_builtin_version`), so an unknown version is refused here and
    # nothing is read. It is popped: the measure function takes none.
    version = how = None
    if _state_row_reads_a_version(row.measure_id):
        with _asset_read_errors(asset_inputs.dataset_urn()):
            contract = asset_inputs.dataset_contract()
        version, how = _builtin_version(row.measure_id, params, contract)
    fparams = {k: v for k, v in params.items() if k not in ("version", *grouping.CONTROL_PARAMS)}
    opted = bool(row.controls)
    group_by: list[str] = []
    filters: list[dict[str, Any]] = []
    contract = None
    if opted:
        # As `_dataset_series_envelope`: shapes, then the dimensions (declarations: nothing is read to
        # check them), then the read. The seed has no contract and so offers no dimension.
        urn = asset_inputs.dataset_urn()
        if urn is not None:
            with _asset_read_errors(urn):
                contract = asset_inputs.dataset_contract()
        try:
            group_by, filters = grouping.parse(
                params, max_group_by=row.group_by_max, group_by_declared=bool(row.group_by_max),
                filter_declared=row.filterable)
            grouping.check_dimensions(group_by, filters, () if contract is None else grouping.declared_dimensions(
                contract, row_params=row.params, exclude=(contract.scope, contract.period_column)))
        except grouping.Refused as exc:
            raise HTTPException(status_code=422, detail=exc.detail) from exc
    # An opted-in row over an asset ALWAYS takes the grouped path, a request naming neither control
    # included (one group, `{}`), as `_dataset_series_envelope` does: it is held to additivity too.
    grouped = opted and contract is not None
    # The window is stated as a built-in states it. A declared row reads period labels only (a phrase is
    # refused by `periods_in`, before the read, as an unknown period is).
    asked_window = fparams.get("window") or None
    try:
        exact_window = None if asked_window is None else periods_in(asked_window)
        # THE ONE SELECTION OF THE STATE (`_measure_source`): unset, the seed; set, the asset as
        # the caller, or the seed where the row declares `source: seed`.
        receipts: list[dict[str, Any]] = []
        if grouped:
            reads_budget = next((kw for kw, name in row.state.items() if name == "program.bac"), None)
            states, source = _measure_source(
                row.measure_id, fparams, receipts, version,
                controls={"group_by": group_by, "filters": filters, "reads_budget": reads_budget})
            parts = []
            for group, one in states:
                part = measure_verbs.run_declared(one, row, **fparams)
                if group:
                    part = [{"period": r["period"], "group": dict(group),
                             **{k: v for k, v in r.items() if k != "period"}} for r in part]
                parts.append(part)
            rows, read = [r for part in parts for r in part], [one for _, one in states]
        else:
            state, source = _measure_source(row.measure_id, fparams, receipts, version)
            rows = measure_verbs.run_declared(state, row, **fparams)
            parts, read = [rows], [state]
        resolution = _window_statement(asked_window, exact_window, read, source, fparams.get("program_id"))
        _refuse_a_window_with_nothing_read(resolution, source, fparams.get("program_id"))
        to_date_from = _to_date_from(row.measure_id, resolution, read, source, fparams.get("program_id"))
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    fn = row.measure_id
    envelope = {  # not `return {`: the wire seals select the built-in builder by that anchor
        "measure": fn,
        "output_uri": measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS,
        "artifact_id": _artifact_id(fn, params, rows),
        "value_label": row.series[0].get("label", row.name),
        "series": [dict(s) for s in row.series],
        "render": copy.deepcopy(row.render),
        **({"reference": dict(row.reference)} if row.reference else {}),
        "data_provenance": _source_provenance(source, receipts, version),
        **({} if source is None else {"data_source": source}),
        **({"sources": _src} if (_src := _source_sources(source, receipts)) else {}),
        # THE ONE VERSION a state row read over a dataset that declares versions, as a built-in's
        # answer says it (two literal keys, each its own spread, for the wire census).
        **({"version": version} if version is not None else {}),
        **({"version_source": how} if version is not None else {}),
        # WHICH PERIODS, and where "to date" starts: as a built-in's answer says it, key by key.
        **({"window": [p for p in resolution.periods if p not in resolution.empty]} if resolution is not None else {}),
        **({"window_source": resolution.source} if resolution is not None else {}),
        **({"window_asked": resolution.asked} if resolution is not None and resolution.source == "asked" else {}),
        **({"window_note": resolution.note} if resolution is not None else {}),
        **({"to_date_from": to_date_from} if to_date_from is not None else {}),
        "method": {"measure_id": row.measure_id, "name": row.name, "version": row.version,
                   "module_sha256": row.module_sha256},
        # More than one group: a verdict would describe one group only.
        **({"verdict": _v} if len(parts) <= 1
           and (_v := measure_verbs.declared_verdict(row, rows)) is not None else {}),
        **({"grain": _grain(contract, group_by)} if opted and contract is not None else {}),
        **({"controls": {"group_by": group_by, "filter": filters}} if opted else {}),
        "rows": rows,
    }
    return envelope


def _ticketed_reader(receipts: list[dict[str, Any]]) -> Callable[[str], Any]:
    """`mesh_ticketed_read` as the `asset_inputs` readers take it: a function returning the frame.
    The read's receipt is appended to `receipts`, the list of the ONE answer being built, so a
    receipt can only be cited by the answer whose read took it."""
    def read(urn: str) -> Any:
        frame, receipt = mesh_ticketed_read(urn)
        receipts.append(receipt)
        return frame
    return read


def _the_receipt(receipts: list[dict[str, Any]], urn: str) -> dict[str, Any]:
    """The receipt of the one read an answer computed over. None, several, or one for another URN
    is a defect, raised and never guessed: provenance that cites the wrong ticket is a false
    statement about where a figure came from."""
    if len(receipts) != 1 or receipts[0].get("urn") != urn:
        raise RuntimeError(f"an answer over {urn} holds {len(receipts)} ticket receipt(s), not "
                           "exactly the one its read took")
    return receipts[0]


def _asset_state(urn: str, params: dict[str, Any], receipts: list[dict[str, Any]],
                 version: Optional[str] = None, *, group_by: Optional[list[str]] = None,
                 filters: Optional[list[dict[str, Any]]] = None, reads_budget: Optional[str] = None,
                 to_date: bool = False) -> Any:
    """The `FinanceState` of one program (and window) read from the catalogued asset, as the
    caller. Every outcome the spec tabulates leaves here as its own status; none degrades to the
    seed. `NotInModel` (an unknown period, no rows) is left to the caller's 422. The read's
    ticket receipt is appended to `receipts` (`_ticketed_reader`). A `ca_id` that is a member's path
    (what the resolver binds for an asset's control account) narrows the state to that account.
    `version` is the ONE version read when the contract declares versions (`_builtin_version`); a
    reader that has none (a declared state-kind measure) is refused 422, never given every version's rows.

    With `group_by` (a list, `[]` allowed: an opted-in declared state row's request) the read also selects the
    dimensions they name and the return is `[(group, state)]` (`asset_inputs.state_groups`); a
    `grouping.Refused` is the 422 of its `detail`. Without them the return is the one state, as ever.

    `to_date`: the measure holds a figure to date, so the read starts at the data's first period and stops
    at the window's last. The window still decides what there is to show: no row in it is the same refusal."""
    grouped = group_by is not None
    group_by, filters = group_by or [], filters or []
    program_id = params.get("program_id")
    if not isinstance(program_id, str) or not program_id:
        raise NotInModel(f"unknown program {program_id!r}")
    window = params.get("window")
    shown = periods_in(window) if window is not None else None  # an unknown period: no read
    periods = periods_through(window) if to_date and window is not None else shown
    with _asset_read_errors(urn):
        contract = asset_inputs.dataset_contract()
        if contract.versions and version is None:
            raise HTTPException(status_code=422, detail={
                "error": "version_required",
                "message": f"contract {contract.contract_id!r} declares versions; this measure names none, "
                           "and a read is of one version"})
        named = tuple(dict.fromkeys([*group_by, *(f["dimension"] for f in filters)]))
        df = asset_inputs.read_rows(_ticketed_reader(receipts), urn, program_id, periods, contract, version,
                                    named=named)
        if grouped:
            try:
                return asset_inputs.state_groups(df, program_id, contract,
                                                 account=asset_inputs.member_path(params.get("ca_id")),
                                                 periods=periods, shown=shown, group_by=group_by, filters=filters,
                                                 reads_budget=reads_budget)
            except grouping.Refused as exc:
                raise HTTPException(status_code=422, detail=exc.detail) from exc
        return asset_inputs.state_from_rows(df, program_id, contract,
                                            account=asset_inputs.member_path(params.get("ca_id")),
                                            periods=periods, shown=shown)


@contextmanager
def _asset_read_errors(urn: str):
    """The outcomes of a governed read, each as its own typed status; none degrades to the seed.
    Shared by the state kind (`_asset_state`) and the dataset kind (`_dataset_envelope`), so the
    two cannot drift. `NotInModel` is left to the caller's 422."""
    try:
        yield
    except asset_inputs.AssetDenied as exc:
        raise HTTPException(
            status_code=403,
            detail={
                "status": "access_denied",
                "denied_assets": [urn],
                "subject": _current_caller().authz_id,
                "message": f"You are not authorized to read this dataset ({urn}). You can request access.",
                "refusal": {
                    "policy_id": "asset_grants",
                    "missing_binding": f"reader({urn})",
                    "candidates": [],
                },
            },
        ) from exc
    except asset_inputs.AssetUnavailable as exc:
        raise HTTPException(status_code=503, detail={
            "error": "asset_unavailable",
            "message": "The dataset could not be read just now; no figure was computed.",
        }) from exc
    except asset_inputs.AssetTooLarge as exc:
        raise HTTPException(status_code=422, detail={
            "error": "asset_too_large", "max_rows": exc.max_rows,
            "message": "The dataset holds more rows for this request than this engine will load; narrow the window.",
        }) from exc
    except asset_inputs.ContractViolation as exc:
        raise HTTPException(status_code=502, detail={
            "error": "asset_contract_violation", "rule": exc.rule, "message": exc.message,
        }) from exc


def _walk(start_label: str, start: Decimal, end_label: str, end: Decimal) -> dict[str, Any]:
    """The walk's two ends: the float is cent-quantized as `_emit_money` makes it, and
    `value_exact` is the exact plain decimal (never exponent form, never quantized)."""
    def end_of(label: str, total: Decimal) -> dict[str, Any]:
        return {"label": label, "value": float(measures._money(total)), "value_exact": format(total, "f")}
    return {"start": end_of(start_label, start), "end": end_of(end_label, end)}


def _dataset_envelope(row: "measure_verbs.MeasureVerbRow", params: dict[str, Any]) -> dict[str, Any]:
    """The envelope of a DATASET-kind measure: a governed read of the ROW'S URN as the caller
    (never `FIN_DATASET_URN`, never the seed), the module run once, and the edge table as `rows`.
    Same keys as `_declared_envelope` minus `series`/`reference`, which a flow has no use for."""
    urn, program_id = row.dataset_urn, params["program_id"]
    receipts: list[dict[str, Any]] = []
    reads_period = "period" in row.params
    scope = (params["period"], params["basis"]) if reads_period else None
    try:
        with _asset_read_errors(urn):
            # The row's calendar no longer declared (the env changed after load) is `_row_frame`'s refusal.
            frame = _row_frame(row, params, receipts)
            read = asset_inputs.reduce_dataset_frame(
                frame, row.levels, row.value_columns, row.value_op, row.per_path, program_id,
                version_a=params.get("version_a") if "version_a" in row.params else None,
                version_b=params.get("version_b") if "version_b" in row.params else None,
                version_column=row.contract.version_column)
            compare = walk = None
            if isinstance(read, asset_inputs.CompareRead):
                paths = read.paths
                walk = _walk(params["version_b"], read.total_b, params["version_a"], read.total_a)
                difference = read.total_a - read.total_b
                compare = {"version_a": params["version_a"], "version_b": params["version_b"],
                           "total_a_exact": format(read.total_a, "f"), "total_b_exact": format(read.total_b, "f"),
                           "difference_exact": format(difference, "f"),
                           # A FRACTION (0.25 is 25%), over abs(b) so its sign is the difference's;
                           # None where b's total is zero, never 0 or 1 (measures._ratio's rule).
                           # format "f", never str(): a cent on a billion is "1E-11" under str().
                           "difference_percent_of_b": (
                               format(difference / abs(read.total_b), "f")
                               if read.total_b != 0 else None),
                           "paths_only_in_a": read.only_in_a, "paths_only_in_b": read.only_in_b}
            elif isinstance(read, asset_inputs.MinusRead):
                paths = read.paths
                labels = row.render.get("walk_labels") or {}
                walk = _walk(labels.get("start", row.value_columns[1]), read.total_b,
                             labels.get("end", row.value_columns[0]), read.total_a)
            else:
                paths = read
            try:
                rows = measure_verbs.run_dataset(paths, row, program_id=program_id)
            except ValueError as exc:
                # A module refuses rows it cannot draw (a level value that is the sink's own
                # label). Its message can name row values, so only the type is logged.
                log.warning("dataset measure %s refused the rows: %s", row.measure_id,
                            type(exc).__name__)
                raise asset_inputs.ContractViolation(
                    "refused_by_module", "the measure's module refused the asset's rows") from None
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    fn = row.measure_id
    receipt = _the_receipt(receipts, urn)
    as_of = receipt.get("as_of")
    as_of = as_of if isinstance(as_of, str) and as_of else None
    value_params = {"program_id": program_id, **{n: str(v) for n, v in _row_read_params(row, params).items()}}
    drill.annotate(rows, frame, row.levels, as_of=as_of, measure=fn, module_sha256=row.module_sha256,
                   params=value_params)
    if walk is not None:
        drill.annotate_walk(
            walk, frame, as_of=as_of, measure=fn, module_sha256=row.module_sha256, params=value_params,
            version_column=row.contract.version_column,
            versions={"start": params["version_b"], "end": params["version_a"]} if compare is not None else None)
    if as_of is None:
        log.info("fin.drill_unavailable measure=%s reason=as_of_unavailable", fn)
    envelope = {
        "measure": fn,
        "output_uri": measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS,
        "artifact_id": _artifact_id(fn, params, rows),
        "value_label": row.render.get("value_label", row.name),
        "render": {**copy.deepcopy(row.render),
                   "other_label": row.module_attr("OTHER_LABEL")},
        "data_provenance": asset_inputs.dataset_provenance(row.banner, urn, _the_receipt(receipts, urn),
                                                           period=scope),
        "data_source": {"kind": "asset", "urn": urn},
        "sources": _answer_sources(urn, _the_receipt(receipts, urn)),
        "method": {"measure_id": row.measure_id, "name": row.name, "version": row.version,
                   "module_sha256": row.module_sha256},
        **({"verdict": _v} if (_v := measure_verbs.dataset_verdict(row, rows, compare=compare, period=scope))
           is not None else {}),
        **({"version": params["version"]} if "version" in row.params else {}),
        **({"period": params["period"], "basis": params["basis"]} if reads_period else {}),
        **({"compare": compare} if compare is not None else {}),
        **({"walk": walk} if walk is not None else {}),
        "limits": {"max_rows": asset_inputs.drill_max_rows()},
        **({"drill_unavailable": "as_of_unavailable"} if as_of is None else {}),
        "rows": rows,
    }
    return envelope


def _variance_refused(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"error": code, "message": message})


def _variance_verdict(sel: "variance_selection.VarianceSelection", out: dict[str, Any], *, n: int,
                      level_words: str, not_declared: list[str]) -> str:
    """A MECHANICAL statement of what was ranked and under which declaration. It never says a row
    was chosen, and never says why a variance happened: choosing is for the people responsible."""
    if sel.form == "standard":
        decl = f"the standard's {variance_selection.STANDARD_COUNT} in total at {variance_selection.STANDARD_LEVEL_WORDS}"
    elif sel.form == "count":
        decl = f"the program declares {sel.count} in total at {level_words}"
    elif sel.form == "named":
        decl = f"the program names {len(sel.elements)} element(s) at {level_words}"
    else:
        decl = f"the program declares thresholds at {level_words}"
    text = (f"{n} candidate(s) are ranked by size, none dropped, under the declaration: {decl}. "
            f"Choosing among them is left to the people responsible for the program.")
    if "meets_count" in out:
        text += (f" {out['meets_count']} meet the declaration and {out['unknown_count']} are unknown "
                 f"(a percent with a zero base).")
    if out["at_zero"]:
        text += f" {out['at_zero']} figure(s) are exactly zero and are not listed."
    if out["not_carried"]:
        text += (f" Not carried by the dataset: {', '.join(out['not_carried'])} "
                 f"(it names no budget and estimate columns).")
    if not_declared:
        text += f" Not declared by the program: {', '.join(not_declared)}."
    if out.get("named_absent"):
        text += (f" {len(out['named_absent'])} named element(s) are absent from the read: "
                 + "; ".join(" / ".join(p) for p in out["named_absent"]) + ".")
    return text


def _variance_envelope(row: "measure_verbs.MeasureVerbRow", params: dict[str, Any]) -> dict[str, Any]:
    """The envelope of a variance-candidates row (INSTANCES_BY_PROPERTY): the declared selection
    looked up AFTER program visibility and the cell check (the caller of this function), then the
    calendar label, then the level, all before the read; a governed read of the ROW'S URN as the
    caller; the module run once; every candidate ranked and listed, none truncated."""
    urn, program_id, period = row.dataset_urn, params["program_id"], params["period"]
    sel = variance_selection.selection_for(program_id)
    if sel is None:
        raise _variance_refused("selection_not_declared", variance_selection.not_declared_message(program_id))
    labels = _row_calendar_labels(row)
    if labels is None or period not in labels:
        raise HTTPException(status_code=422, detail={
            "not_in_model": "period is not a period of the row's calendar"})
    # THE ONE VERSION, resolved as a built-in's is (`_builtin_version`) and before any read: an unspoken one
    # with no default, or one the contract does not declare, is refused 422 here.
    version, how = _builtin_version(row.measure_id, params, row.contract)
    hierarchy = [c for c, _ in asset_inputs.hierarchy_levels(row.contract)]
    ca = row.control_account_column
    level = sel.level or ca
    below = list(row.levels[1:])
    if _variance_depth(row, sel) is None:
        raise _variance_refused(
            "selection_level_not_held",
            f"the program's declared level {level!r} is not one of the row's levels at or above the "
            f"control account ({[c for c in below if c in hierarchy[:hierarchy.index(ca) + 1]]})")
    depth = _variance_depth(row, sel)
    bad = [list(p) for p in sel.elements if len(p) != depth]
    if bad:
        raise _variance_refused(
            "selection_elements_not_paths",
            f"{len(bad)} named element(s) are not paths of {depth} name(s), the depth of level "
            f"{level!r} below the scope; first: {bad[0]}")
    receipts: list[dict[str, Any]] = []
    try:
        with _asset_read_errors(urn):
            frame = _variance_frame(row, program_id, period, labels, receipts, version)
            elements = asset_inputs.reduce_variance_frame(
                frame, row.levels, level, row.work_package_column, row.period_column, row.variances,
                period=period, calendar_labels=labels)
            try:
                out = measure_verbs.run_variances(elements, row, sel)
            except ValueError as exc:
                log.warning("variance measure %s refused the rows: %s", row.measure_id, type(exc).__name__)
                raise asset_inputs.ContractViolation(
                    "refused_by_module", "the measure's module refused the asset's rows") from None
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    cats = {c.id: c for c in variance_selection.CATEGORIES}
    rows: list[dict[str, Any]] = []
    for r in out["rows"]:
        path = r["path"]
        pct = r["percent"]
        item: dict[str, Any] = {"identity": json.dumps([*path, r["category_id"]], ensure_ascii=False),
                                "rank": r["rank"], "element": path[-1]}
        if len(path) > 1:
            item["under"] = " / ".join(path[:-1])
        item.update({"category": cats[r["category_id"]].label, "category_id": r["category_id"],
                     "amount": r["amount"],
                     # a percent is a ratio: the exact Decimal is what was compared, the float shown is
                     # rounded to two places; None (never 0) where the base is zero
                     "percent": None if pct is None else float(pct.quantize(Decimal("0.01"))),
                     "percent_exact": None if pct is None else format(Context(prec=28).create_decimal(pct), "f"),
                     "favourable": r["amount"] > 0})
        if "meets" in r:
            item["meets"] = r["meets"]
        rows.append(item)
    measures._emit_money(rows, money_fields=("amount",))
    receipt = _the_receipt(receipts, urn)
    as_of = receipt.get("as_of")
    as_of = as_of if isinstance(as_of, str) and as_of else None
    ranges = {c.id: c.range for c in sel.categories}
    drill.annotate_variances(
        rows, [r["path"] for r in out["rows"]],
        {r: _variance_range_rows(row, frame, r, period, labels) for r in set(ranges.values())},
        row.levels[:depth + 1], ranges=ranges, as_of=as_of, measure=row.measure_id,
        module_sha256=row.module_sha256,
        # a candidate of one version opens that version's rows
        params={"program_id": program_id, "period": period, **({"version": version} if version is not None else {})})
    if as_of is None:
        log.info("fin.drill_unavailable measure=%s reason=as_of_unavailable", row.measure_id)
    chosen = {c.id for c in sel.categories}
    not_declared = [c.id for c in variance_selection.CATEGORIES if c.id not in chosen]
    at_ca = level == ca
    level_words = variance_selection.STANDARD_LEVEL_WORDS if at_ca else level
    columns = [{"key": "rank", "label": "Rank"}, {"key": "element", "label": level}]
    if depth > 1:
        columns.append({"key": "under", "label": "Under"})
    columns += [{"key": "category", "label": "Category"}, {"key": "amount", "label": "Amount"},
                {"key": "percent", "label": "Percent"}]
    if sel.form in ("threshold", "named"):
        columns.append({"key": "meets", "label": "Meets the declaration"})
    declared: dict[str, Any] = {"form": sel.form, "level": level, "at_control_account": at_ca}
    if sel.form == "standard":
        declared["standard"] = {"count": variance_selection.STANDARD_COUNT,
                                "level": variance_selection.STANDARD_LEVEL_WORDS}
    if sel.form == "count":
        declared["count"] = sel.count
    if sel.form == "named":
        declared["elements"] = [list(p) for p in sel.elements]
    bounds = dict(sel.thresholds)
    declared["categories"] = [
        {"id": c.id, "label": c.label,
         **({k: (format(v, "f") if k != "rule" else v) for k, v in
             (("amount", bounds[c.id].amount), ("percent", bounds[c.id].percent), ("rule", bounds[c.id].rule))
             if v is not None} if sel.form == "threshold" else {})}
        for c in sel.categories]
    declared.update({"period": period, "candidates": len(rows), "at_zero": out["at_zero"],
                     "not_carried": out["not_carried"], "not_declared": not_declared,
                     **{k: out[k] for k in ("named_absent", "meets_count", "unknown_count") if k in out}})
    fn = row.measure_id
    envelope = {
        "measure": fn,
        "output_uri": measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS,
        # the RESOLVED version is in the address, so a defaulted version and the same one spoken are one id,
        # and two versions whose rows happen to be identical are two
        "artifact_id": _artifact_id(fn, {**params, **({"version": version} if version is not None else {})}, rows),
        "value_label": row.render.get("value_label", row.name),
        "render": copy.deepcopy(row.render),
        "data_provenance": asset_inputs.dataset_provenance(row.banner, urn, receipt, period=(period, "cumulative"),
                                                            version=version),
        "data_source": {"kind": "asset", "urn": urn},
        "sources": _answer_sources(urn, receipt),
        # THE ONE VERSION the candidates read, as a built-in's answer says it
        **({"version": version} if version is not None else {}),
        **({"version_source": how} if version is not None else {}),
        "method": {"measure_id": row.measure_id, "name": row.name, "version": row.version,
                   "module_sha256": row.module_sha256},
        "verdict": _variance_verdict(sel, out, n=len(rows), level_words=level_words, not_declared=not_declared),
        "title": variance_selection.title(sel, period, level, at_ca, len(rows)),
        "target": {"domain": lookups.DOMAIN},
        "columns": columns,
        "row_identity": {"key": "identity"},
        # a null `meets` is a null percent the declaration compares (threshold only)
        "absent_reason": {"percent": "the base is zero",
                          **({"meets": "the base is zero"} if sel.form == "threshold" else {})},
        "selection": declared,
        "limits": {"max_rows": asset_inputs.drill_max_rows()},
        **({"drill_unavailable": "as_of_unavailable"} if as_of is None else {}),
        "rows": rows,
    }
    return envelope


def _variance_depth(row: "measure_verbs.MeasureVerbRow", sel: "variance_selection.VarianceSelection") -> Optional[int]:
    """How many names an element's path has at the declared level, or None where the row does not hold
    that level at or above the control account. The answer's and the drill's one reading of it."""
    below = list(row.levels[1:])
    hierarchy = [c for c, _ in asset_inputs.hierarchy_levels(row.contract)]
    level = sel.level or row.control_account_column
    if level not in below or hierarchy.index(level) > hierarchy.index(row.control_account_column):
        return None
    return below.index(level) + 1


def _variance_frame(row: "measure_verbs.MeasureVerbRow", program_id: str, period: str, labels: tuple[str, ...],
                    receipts: list[dict[str, Any]], version: Optional[str]) -> Any:
    """The selected frame of a variance-candidates row (`asset_inputs.variance_frame`), read as the
    caller; to be called inside `_asset_read_errors`. The answer's and the drill's one read."""
    return asset_inputs.variance_frame(
        _ticketed_reader(receipts), row.dataset_urn, row.levels, row.work_package_column, row.period_column,
        row.variances, program_id, row.contract, period=period, calendar_labels=labels, version=version)


def _variance_range_rows(row: "measure_verbs.MeasureVerbRow", frame: Any, range_: str, period: str,
                         labels: tuple[str, ...]) -> Any:
    return asset_inputs.variance_range_rows(
        frame, range_, work_package=row.work_package_column, period_column=row.period_column,
        period=period, calendar_labels=labels)


def _row_read_params(row: "measure_verbs.MeasureVerbRow", params: dict[str, Any]) -> dict[str, Any]:
    """The version/period arguments of the row's read: exactly the ones the row takes. The drill
    value carries these and the drill read passes them, so the two cannot disagree."""
    return {n: params.get(n) for n in (*measure_verbs._VERSION_PARAMS, *measure_verbs._PERIOD_PARAMS)
            if n in row.params}


def _row_calendar_labels(row: "measure_verbs.MeasureVerbRow") -> Optional[tuple[str, ...]]:
    """The labels of the calendar the row's contract resolved to at load, in the CURRENT
    composition; None when that id is no longer declared (the env changed after load)."""
    cal = measure_verbs._fiscal_calendar.declared_calendars().get(row.calendar_id)
    return cal.labels if cal is not None else None


def _dataset_series_envelope(row: "measure_verbs.MeasureVerbRow", params: dict[str, Any]) -> dict[str, Any]:
    """The envelope of a dataset row drawn as MULTI_SERIES: a governed read of the ROW'S URN as
    the caller, the module run once over the program's periods, one row per period. Same keys as
    `_declared_envelope`, plus `status_period` when the row names a status column: the period the
    ASSET says the program is reported through, served from data and never from the row."""
    urn, program_id = row.dataset_urn, params["program_id"]
    receipts: list[dict[str, Any]] = []
    calendar = _row_calendar_labels(row)
    opted = bool(row.controls)
    group_by: list[str] = []
    filters: list[dict[str, Any]] = []
    named: tuple[str, ...] = ()
    if opted:
        # Shapes, then the dimensions (declarations: nothing is read to check them), then the read.
        try:
            group_by, filters = grouping.parse(
                params, max_group_by=row.group_by_max, group_by_declared=bool(row.group_by_max),
                filter_declared=row.filterable)
            grouping.check_dimensions(group_by, filters, _offered_dimensions(row))
        except grouping.Refused as exc:
            raise HTTPException(status_code=422, detail=exc.detail) from exc
        named = tuple(dict.fromkeys([*group_by, *(f["dimension"] for f in filters)]))
    try:
        with _asset_read_errors(urn):
            frame = _series_frame(row, program_id, receipts, named)
            if opted:
                try:
                    grouping.check_values(frame, filters)
                    frame = grouping.apply_filter(frame, filters)
                    grouping.check_additive(row.contract, group_by, row.period_column, row.per_period,
                                            row.scope_column)
                    grouping.check_cap(grouping.count_groups(frame, group_by))   # before any split
                    parts = grouping.groups(frame, group_by)
                except grouping.Refused as exc:
                    raise HTTPException(status_code=422, detail=exc.detail) from exc
                if not parts:
                    raise NotInModel("the filter leaves no rows of the program")
            else:
                parts = [({}, frame)]
            reads = [asset_inputs.reduce_series_frame(
                sub, period=row.period_column, status=row.status_column,
                per_period=tuple(row.per_period.values()), per_program=tuple(row.per_program.values()),
                calendar=calendar) for _group, sub in parts]
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    read = reads[0]
    fn = row.measure_id
    # A point opens to rows only where its series declares `evidence`; the counts come from the frame
    # the points were reduced from, per group over the filtered frame. An answer that declares none
    # carries none of it.
    evidence = {s["key"]: s["evidence"] for s in row.series if "evidence" in s}
    as_of = None
    if evidence:
        as_of = _the_receipt(receipts, urn).get("as_of")
        as_of = as_of if isinstance(as_of, str) and as_of else None
        if as_of is None:
            log.info("fin.drill_unavailable measure=%s reason=as_of_unavailable", fn)
    rows: list[dict[str, Any]] = []
    for (group, sub), one in zip(parts, reads):
        part = measure_verbs.run_dataset_series(one, row)
        if group:
            part = [{"period": r["period"], "group": dict(group), **{k: v for k, v in r.items() if k != "period"}}
                    for r in part]
        if evidence:
            drill.annotate_series(part, sub, period_column=row.period_column, calendar=calendar or (),
                                  evidence=evidence, as_of=as_of, measure=fn, module_sha256=row.module_sha256,
                                  program_id=program_id, extra_params=grouping.token_params(group, filters))
        rows.extend(part)
    envelope = {
        "measure": fn,
        "output_uri": measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS,
        "artifact_id": _artifact_id(fn, params, rows),
        "value_label": row.render.get("value_label", row.name),
        "series": _series_states(row.series),
        "render": copy.deepcopy(row.render),
        **({"reference": dict(row.reference)} if row.reference else {}),
        **({"status_period": read.status} if row.status_column else {}),
        "data_provenance": asset_inputs.dataset_provenance(row.banner, urn, _the_receipt(receipts, urn)),
        "data_source": {"kind": "asset", "urn": urn},
        "sources": _answer_sources(urn, _the_receipt(receipts, urn)),
        "method": {"measure_id": row.measure_id, "name": row.name, "version": row.version,
                   "module_sha256": row.module_sha256},
        # More than one group: a last-period line would describe one group only.
        **({"verdict": _v} if len(parts) <= 1
           and (_v := measure_verbs.dataset_series_verdict(row, rows, read.status)) is not None else {}),
        **({"limits": {"max_rows": asset_inputs.drill_max_rows()}} if evidence else {}),
        **({"drill_unavailable": "as_of_unavailable"} if evidence and as_of is None else {}),
        "grain": _grain(row.contract, group_by),
        **({"calendar_id": row.calendar_id} if row.calendar_id else {}),
        **({"controls": {"group_by": group_by, "filter": filters}} if opted else {}),
        "rows": rows,
    }
    return envelope


def _refers_to_wire(refers_to: Optional[tuple[str, str]]) -> Any:
    """A contract's `refers_to` as it was written: `{"class": URI}` for a class, `"attribute"`, or None."""
    if refers_to is None:
        return None
    return {"class": refers_to[1]} if refers_to[0] == "class" else "attribute"


def _grain(contract: Any, group_by: list[str]) -> list[dict[str, Any]]:
    """The grain an answer ran with, copied from the contract: the period, then each `group_by` column in
    the order the request named them. A label the contract does not declare (the old form) is null, never
    made up; an old-form dimension refers to its own CURIE's class and nothing else is stated."""
    if contract.form == "new":
        decls = {c: (label, refers_to) for c, label, refers_to in contract.dimension_decls}
        period = (contract.period_label, contract.period_refers_to)
    else:
        decls = {c: (None, ("class", asset_inputs.expand_class(curie))) for c, curie in contract.dimensions}
        period = (None, None)
    entries = [("period", *period), *((c, *decls.get(c, (None, None))) for c in group_by)]
    return [{"dimension": d, "label": label, "refers_to": _refers_to_wire(ref)} for d, label, ref in entries]


def _series_states(series: Any) -> list[dict[str, Any]]:
    """Each series of the row as the answer states it: its `label`, `unit` and `additive_over` as the row
    declares them. An absent unit stays absent (dimensionless); an absent `additive_over` is `[]`."""
    return [{**s, "additive_over": list(s.get("additive_over") or ())} for s in series]


def _offered_dimensions(row: "measure_verbs.MeasureVerbRow") -> tuple[str, ...]:
    """The columns an opted-in series row may group or filter by: declared in its contract."""
    return grouping.declared_dimensions(row.contract, row_params=row.params,
                                        exclude=(row.scope_column, row.period_column))


def _series_frame(row: "measure_verbs.MeasureVerbRow", program_id: str, receipts: list[dict[str, Any]],
                  named: tuple[str, ...] = ()) -> Any:
    """The selected frame of a dataset series row (`asset_inputs.series_frame`), read as the caller;
    to be called inside `_asset_read_errors`. The answer's and the drill's one read. `named` are the
    dimensions a request groups or filters by: the read requires each, and selects nothing the
    contract does not declare."""
    return asset_inputs.series_frame(
        _ticketed_reader(receipts), row.dataset_urn, scope=row.scope_column, period=row.period_column,
        status=row.status_column, per_period=tuple(row.per_period.values()),
        per_program=tuple(row.per_program.values()), program_id=program_id,
        contract=row.contract, calendar=_row_calendar_labels(row), named=named)


def _asset_reads(fns: Iterable[str]) -> dict[str, str]:
    """`{fn: urn}` for every source among `fns` that computes over a governed asset: a
    dataset-kind row always reads its own row's URN; a state-kind declared row reads
    `FIN_DATASET_URN` when it is set, and so does a built-in (ruled 2026-11-08), unless its row
    declares `source: seed` (ruled 2026-11-09), which reads nothing and asks no grant. THE one
    statement of which export source holds asset figures, for both exports' grant checks and
    `/artifact`'s."""
    urn = asset_inputs.dataset_urn()
    reads: dict[str, str] = {}
    for fn in fns:
        row = DECLARED.get(fn)
        if row is not None and row.kind == measure_verbs.KIND_DATASET:
            reads[fn] = row.dataset_urn
        elif urn is not None and (row is not None or fn in measures.OUTPUT_URI) and _seed_row(fn) is None:
            reads[fn] = urn
    return reads


def _require_asset_grants(urns: Iterable[str]) -> None:
    """The caller's grant on each asset, by the ticket a read takes first and nothing scanned;
    a refusal is `_asset_read_errors`' status (403 `access_denied` naming the grant), exactly as
    `/measure` answers it."""
    for urn in sorted(set(urns)):
        with _asset_read_errors(urn):
            asset_inputs.require_grant(mesh_ticketed_read, urn)


def _export_program_state(reads: dict[str, str], program_id: str, fns: Iterable[str],
                          receipts: list[dict[str, Any]],
                          version: Optional[str] = None) -> tuple[Any, Optional[dict[str, Any]]]:
    """`(state, source)`: where an export's program facts are read. The seed and no source when no
    source reads `FIN_DATASET_URN` (a dataset-kind row reads its own asset, which holds no
    program's facts; a `source: seed` row reads the seed); otherwise the asset, as the caller, and
    `{kind, urn}` saying so. A program the asset does not hold is a 422, never the seed's copy of it.

    A MIXED EXPORT -- asset sources beside a `source: seed` one among `fns` (program_finance's
    funding panel) -- gets the asset state with the collections the asset does not carry filled
    from the seed's copy of the program, and `source["seeded"]` naming each seed-sourced measure
    with its row's reason. A package's page recomputes every panel from that ONE state, and its
    builder refuses when any panel does not reproduce, so a seeded collection a panel did not read
    from the seed cannot pass unnoticed."""
    if not any(fn not in DECLARED or DECLARED[fn].kind != measure_verbs.KIND_DATASET for fn in reads):
        return STATE, None
    urn = asset_inputs.dataset_urn()
    seeded = {fn: row.source_reason for fn in sorted(set(fns)) if (row := _seed_row(fn)) is not None}
    try:
        state = _asset_state(urn, {"program_id": program_id}, receipts, version)
        if seeded:
            state = asset_inputs.with_uncarried_from(state, state_codec.narrow(STATE, program_id))
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    return state, {"kind": "asset", "urn": urn, **({"seeded": seeded} if seeded else {})}


def _package_provenance(program_source: Optional[dict[str, Any]],
                        receipts: list[dict[str, Any]]) -> Optional[str]:
    """The page's provenance line: the asset's, citing the ticket of the program-state read
    (`receipts`, from `_export_program_state`), and each seed-sourced panel named with its reason,
    so a seed figure in an asset package says it is notional."""
    if not program_source:
        return None
    seeded = program_source.get("seeded") or {}
    urn = program_source["urn"]
    return " ".join([asset_inputs.provenance(urn, _the_receipt(receipts, urn))] + [
        f"{fn} reads the notional seed ({reason}): {notional_banner()}" for fn, reason in seeded.items()])


def _declared_param_required(row: "measure_verbs.MeasureVerbRow", name: str) -> bool:
    """Whether a read must name the param: the ROW declares it required
    (`inputs.params.<name>.required: true`), or it is a version or a period the row lists.
    A read that named no version would sum every version together, and one that named no period
    would sum every period, so a listed one is required whatever the row's declaration says."""
    if name == "version" and row.default_version:  # a variance-candidates row's declared default
        return False
    return (name in row.required_params or name in measure_verbs._VERSION_PARAMS
            or name in measure_verbs._PERIOD_PARAMS)


@app.post("/measure/{fn}")
def run_measure(fn: str, req: MeasureRequest) -> dict[str, Any]:
    """The ordinary route. A THIN WRAPPER — `_measure_envelope` is the one place a verb is
    run and shaped; this route, `package_export` and `cdrl_export` below are its callers.

    ORDER: an unknown measure is 404; the caller cannot view the program is 403
    `program_not_visible`; a declared measure whose cells the caller holds none of is 403
    `measure_not_in_cell`. Visibility first, so a caller outside the program learns nothing about
    the measure's cells."""
    _refuse_pathlike_id(fn, _unknown_measure(fn))
    if fn not in measures.OUTPUT_URI and fn not in DECLARED and not (fn == COMPARE_FN and _cell_rows()):  # a verb name is not a program secret: 404 stays first
        raise HTTPException(status_code=404, detail=f"unknown measure {fn!r}")
    caller = _verb_caller(req.user_email)
    if fn != drill.DRILL_FN:
        _require_visible(req.params.get("program_id"), caller)
    return _measure_envelope(fn, dict(req.params), caller=caller, route=True)


# ─────────────────────────────────────────────────────────────────────────────
# fin_drill_rows and POST /drill_rows/download -- the rows an amount was computed from
# ─────────────────────────────────────────────────────────────────────────────
#
# PHASE 1: the edges and sink members of a dataset FLOW answer. The value is a claim about what an
# answer served (`drill.py`); every rule here is that claim's check on the way back. The read cannot
# be pinned to an as-of (`mesh_ticketed_read` takes only the URN), so it is made now and REFUSED when
# its receipt's as-of is not the value's, byte for byte. Never logged: a row, a path or a member value.

def _drill_invalid() -> HTTPException:
    log.warning("fin.drill_refused reason=drill_invalid")
    return HTTPException(status_code=400, detail={
        "error": "drill_invalid", "message": "The drill value is not one this engine served."})


def _drill_stale() -> HTTPException:
    log.warning("fin.drill_refused reason=drill_stale")
    return HTTPException(status_code=409, detail={
        "error": "drill_stale",
        "message": "The measure changed after this answer. Ask again for current figures."})


#: The shapes whose edges are served a drill value. A value naming a row of any other is refused
#: before a read: no amount of that answer was computed from the rows the value's path would name.
_DRILLED_SHAPES = frozenset({"FLOW_DECOMPOSITION", "WATERFALL"})


class DrillRead(NamedTuple):
    """What a drill value's read gives the page and the download, whichever kind of answer it names."""
    doc: dict[str, Any]       # the value's document
    measure: str              # the measure it names
    urn: str                  # the asset read
    contract: Any             # the contract the rows were read under
    rows: Any                 # the selected frame, in one stable order; its count is `rows.height`
    provenance: str           # the banner the answer it opens carried
    receipt: dict[str, Any]   # the read's receipt


def _drill_read(value: Any, caller: str) -> DrillRead:
    """The rows `value` names, read as `caller` and checked against the answer's as-of (steps 1 to 5
    of the drill's contract, the page's and the download's both). A flow answer's value and a
    built-in's differ only in how the rows are read; neither route knows which it holds."""
    try:
        doc = drill.decode(value)
    except drill.DrillInvalid:
        raise _drill_invalid() from None
    if doc["measure"] in drill.BUILTIN_OPENS:
        return _drill_read_builtin(doc, caller)
    _refuse_pathlike_id(doc["measure"], _drill_stale)
    row = DECLARED.get(doc["measure"])
    if row is not None and row.kind == measure_verbs.KIND_DATASET and row.archetype == "MULTI_SERIES":
        return _drill_read_series(doc, row, caller)
    if row is not None and row.kind == measure_verbs.KIND_DATASET and row.variances:
        return _drill_read_variance(doc, row, caller)
    if (row is None or row.kind != measure_verbs.KIND_DATASET or not row.levels
            or row.archetype not in _DRILLED_SHAPES or row.module_sha256 != doc["module_sha256"]):
        raise _drill_stale()
    wanted = {"program_id", *(n for n in (*measure_verbs._VERSION_PARAMS, *measure_verbs._PERIOD_PARAMS)
                              if n in row.params)}
    # `walk_end` names one end of a comparison's walk: a row that takes both versions has it, no other.
    if {"version_a", "version_b"} <= set(row.params) and "walk_end" in doc["params"]:
        wanted.add("walk_end")
    if set(doc["params"]) != wanted:
        raise _drill_stale()
    try:
        drill.check_depth(doc, row.levels)
        if "walk_end" in doc["params"] and (doc["params"]["walk_end"] not in drill.WALK_ENDS
                                            or doc["path"] or doc["members"] is not None):
            raise drill.DrillInvalid
    except drill.DrillInvalid:
        raise _drill_invalid() from None
    program_id = doc["params"]["program_id"]
    _require_visible(program_id, caller)
    _require_cell(row.measure_id, caller)
    urn = row.dataset_urn
    receipts: list[dict[str, Any]] = []
    try:
        with _asset_read_errors(urn):
            frame = _row_frame(row, doc["params"], receipts)
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    receipt = _the_receipt(receipts, urn)
    _require_as_of(doc, receipt)
    if "walk_end" in doc["params"]:
        picked = drill.walk_end_rows(frame, row.contract.version_column, doc["params"])
    else:
        picked = drill.select(frame, row.levels, doc["path"], doc["members"])
    return DrillRead(doc, row.measure_id, urn, row.contract, drill.ordered(picked, row.contract),
                     asset_inputs.dataset_provenance(row.banner, urn, receipt, period=_drill_scope(row, doc)),
                     receipt)


def _drill_read_series(doc: dict[str, Any], row: "measure_verbs.MeasureVerbRow", caller: str) -> DrillRead:
    """`_drill_read` for a series point: the rows the row's declaration says the point was computed
    from (`period`, `through` or `program`), read once through `series_frame`. Everything the value
    claims is checked before any read: the module, the param set, and that the series is still
    declared with the word the value was served with."""
    params = doc["params"]
    base = {"program_id", "period", "series", "evidence"}
    if (row.module_sha256 != doc["module_sha256"]
            or not base <= set(params) <= base | set(("group", "filter") if row.controls else ())):
        raise _drill_stale()
    declared = {s["key"]: s.get("evidence") for s in row.series}
    if declared.get(params["series"]) is None or declared[params["series"]] != params["evidence"]:
        raise _drill_stale()
    if doc["path"] or doc["members"] is not None:
        raise _drill_invalid()
    group, filters = {}, []
    if "group" in params or "filter" in params:
        # What a grouped or filtered point was computed from: the filtered frame, then the group's rows.
        served = grouping.from_token(params, _offered_dimensions(row), row.group_by_max)
        # A group on a row with no group_by is refused by from_token (its max is 0).
        if served is None or (served[1] and not row.filterable):
            raise _drill_invalid()
        group, filters = served
    calendar = _row_calendar_labels(row) or ()
    if params["period"] not in calendar:
        raise HTTPException(status_code=422, detail={
            "not_in_model": "period is not a period of the row's calendar"})
    program_id = params["program_id"]
    _require_visible(program_id, caller)
    _require_cell(row.measure_id, caller)
    urn = row.dataset_urn
    receipts: list[dict[str, Any]] = []
    try:
        with _asset_read_errors(urn):
            frame = _series_frame(row, program_id, receipts, tuple(dict.fromkeys(
                [*group, *(f["dimension"] for f in filters)])))
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    receipt = _the_receipt(receipts, urn)
    _require_as_of(doc, receipt)
    if group or filters:
        frame = grouping.match_group(grouping.apply_filter(frame, filters), group)
    picked = drill.series_rows(frame, row.period_column, calendar, params["evidence"], params["period"])
    if picked.height == 0:
        raise HTTPException(status_code=422, detail={"not_in_model": (
            f"the asset holds no rows for program {program_id!r} in the point's period")})
    scope = drill.series_scope(params["evidence"], params["period"])
    return DrillRead(doc, row.measure_id, urn, row.contract, drill.ordered(picked, row.contract),
                     asset_inputs.dataset_provenance(row.banner, urn, receipt, period=scope), receipt)


def _drill_read_variance(doc: dict[str, Any], row: "measure_verbs.MeasureVerbRow", caller: str) -> DrillRead:
    """`_drill_read` for a variance candidate: the rows its amount was computed from, under its element,
    in its category's range. Everything the value claims is checked before any read: the module, the
    param set, the category, the period, and, once the caller may see the program, that the selection
    the program declares NOW still ranks that category at that depth. The selection is the program's,
    so it is not read for a caller who may not see it."""
    params = doc["params"]
    named = {"program_id", "period", "category", *(("version",) if row.contract.versions else ())}
    if row.module_sha256 != doc["module_sha256"] or set(params) != named:
        raise _drill_stale()
    version = params.get("version")
    if version is not None and version not in row.contract.versions:
        raise _drill_stale()  # minted when the contract declared it; its module's own sha does not move with that
    category = next((c for c in variance_selection.CATEGORIES if c.id == params["category"]), None)
    if category is None or not doc["path"] or doc["members"] is not None:
        raise _drill_invalid()
    if category.range == asset_inputs.RANGE_COMPLETION and "budget" not in row.variances:
        raise _drill_stale()
    labels = _row_calendar_labels(row) or ()
    period, program_id = params["period"], params["program_id"]
    if period not in labels:
        raise HTTPException(status_code=422, detail={
            "not_in_model": "period is not a period of the row's calendar"})
    _require_visible(program_id, caller)
    _require_cell(row.measure_id, caller)
    sel = variance_selection.selection_for(program_id)
    if sel is None or category not in sel.categories or len(doc["path"]) != _variance_depth(row, sel):
        raise _drill_stale()
    urn = row.dataset_urn
    receipts: list[dict[str, Any]] = []
    try:
        with _asset_read_errors(urn):
            frame = _variance_frame(row, program_id, period, labels, receipts, version)
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    receipt = _the_receipt(receipts, urn)
    _require_as_of(doc, receipt)
    picked = drill.select(_variance_range_rows(row, frame, category.range, period, labels),
                          row.levels, doc["path"], None)
    if picked.height == 0:
        raise HTTPException(status_code=422, detail={"not_in_model": (
            f"the asset holds no rows for that element of program {program_id!r} in the category's periods")})
    scope = (period, "period" if category.range == asset_inputs.RANGE_CURRENT else "cumulative")
    return DrillRead(doc, row.measure_id, urn, row.contract, drill.ordered(picked, row.contract),
                     asset_inputs.dataset_provenance(row.banner, urn, receipt, period=scope, version=version), receipt)


def _require_as_of(doc: dict[str, Any], receipt: dict[str, Any]) -> None:
    """The read was made now and cannot be pinned: it is refused when its as-of is not the value's."""
    if receipt.get("as_of") != doc["as_of"]:
        log.warning("fin.drill_refused reason=as_of_moved")
        got = receipt.get("as_of")
        raise HTTPException(status_code=409, detail={
            "error": "as_of_moved", "answer_as_of": doc["as_of"],
            "data_as_of": got if isinstance(got, str) and got else None,
            "message": "The data was reloaded after this answer. Ask again for current figures."})


def _drill_read_builtin(doc: dict[str, Any], caller: str) -> DrillRead:
    """`_drill_read` for a built-in's ranked row (`drill.BUILTIN_OPENS`): the rows of the asset whose
    level column is the row's entity, in the answer's window. Everything the value claims is checked
    before any read; a value is a claim about what was served, never a predicate."""
    fn = doc["measure"]
    params = doc["params"]
    if (doc["module_sha256"] != drill.BUILTIN_MODULE_SHA256[fn]
            or not {"program_id", "level", "mapping"} <= set(params)
            or set(params) - {"program_id", "level", "mapping", "window", "version"}):
        raise _drill_stale()
    levels = drill.BUILTIN_LEVELS[fn]
    try:
        # EXACTLY TWO FORMS: a ranked row (one-element path, no members) and the remainder row
        # (empty path, a non-empty list of DISTINCT one-element member paths).
        members = doc["members"]
        ranked_row = len(doc["path"]) == 1 and members is None
        other_row = (doc["path"] == [] and isinstance(members, list) and len(members) > 0
                     and all(len(m) == 1 for m in members)
                     and len({tuple(m) for m in members}) == len(members))
        if params["level"] not in levels or not (ranked_row or other_row):
            raise drill.DrillInvalid
        window = drill.window_periods(params["window"]) if "window" in params else None
    except drill.DrillInvalid:
        raise _drill_invalid() from None
    program_id = params["program_id"]
    _require_visible(program_id, caller)
    _require_cell(fn, caller)
    urn = asset_inputs.dataset_urn()
    if urn is None or _seed_row(fn) is not None:
        raise _drill_stale()
    receipts: list[dict[str, Any]] = []
    try:
        periods = None
        if window is not None:
            periods = periods_in(window)
            if drill.window_text(periods) != params["window"]:
                raise _drill_invalid()
        with _asset_read_errors(urn):
            contract = asset_inputs.dataset_contract()
            # What the value claims it was read under: another mapping is another contract.
            if params["mapping"] != asset_inputs.mapping_fingerprint(contract):
                raise _drill_stale()
            # The version the ranked row was read under: a value that names one for a contract that
            # declares none, names none for one that does, or names one it does not declare, claims a
            # read that contract cannot make (the mapping above already agrees, so it is malformed).
            version = params.get("version")
            if (version is not None) != bool(contract.versions) or (
                    version is not None and version not in contract.versions):
                raise _drill_invalid()
            df = asset_inputs.read_rows(_ticketed_reader(receipts), urn, program_id, periods, contract, version)
            asset_inputs.check_state_rows(df, program_id, contract)
            if asset_inputs.budget_form(contract) == "work_package":
                # that form read every period (the budget needs them); the window is applied here
                df = asset_inputs.window_rows(df, contract, periods)
                if df.height == 0:
                    raise NotInModel(f"the asset holds no rows for program {program_id!r} in this window")
    except NotInModel as exc:
        raise HTTPException(status_code=422, detail={"not_in_model": str(exc)}) from exc
    receipt = _the_receipt(receipts, urn)
    _require_as_of(doc, receipt)
    picked = drill.select(df, [asset_inputs.column_map(contract).program,
                               asset_inputs.level_column(contract, params["level"])], doc["path"], doc["members"])
    return DrillRead(doc, fn, urn, contract, drill.ordered(picked, contract),
                     asset_inputs.provenance(urn, receipt, version), receipt)


def _row_frame(row: "measure_verbs.MeasureVerbRow", params: dict[str, Any], receipts: list[dict[str, Any]]) -> Any:
    """The selected frame of a dataset flow row (`asset_inputs.dataset_frame`) for `params`, read as
    the caller; to be called inside `_asset_read_errors`."""
    reads_period = "period" in row.params
    calendar_labels = _row_calendar_labels(row)
    if reads_period and calendar_labels is None:
        raise asset_inputs.ContractViolation("period_outside_calendar", "a period outside the fiscal calendar")
    return asset_inputs.dataset_frame(
        _ticketed_reader(receipts), row.dataset_urn, row.levels, row.value_columns, params["program_id"],
        row.contract, **_row_read_params(row, params),
        version_column=row.contract.version_column, versions=row.contract.versions,
        period_column=row.contract.period_column, calendar_labels=(calendar_labels or ()))


def _drill_int(params: dict[str, Any], name: str, default: int, low: int, high: Optional[int]) -> int:
    v = params.get(name, default)
    if isinstance(v, bool) or not isinstance(v, int) or v < low or (high is not None and v > high):
        raise HTTPException(status_code=400, detail={
            "error": "bad_page", "message": f"{name} must be an integer from {low}"
            + (f" to {high}" if high is not None else "")})
    return v


def _drill_page(params: dict[str, Any], caller: str) -> dict[str, Any]:
    """`fin_drill_rows`: one page of the rows under the edge a drill value names."""
    unknown = sorted(set(params) - set(drill.PAGE_PARAMS))
    if unknown:
        raise HTTPException(status_code=400, detail=f"bad params for {drill.DRILL_FN}: {unknown}")
    if "drill" not in params:
        raise HTTPException(status_code=422, detail={
            "needs_slots": ["drill"],
            "question": "Which amount's rows? Open the amount to get its drill value."})
    offset = _drill_int(params, "offset", 0, 0, None)
    limit = _drill_int(params, "limit", 50, 1, drill.DRILL_PAGE_MAX)
    read = _drill_read(params["drill"], caller)
    urn, picked = read.urn, read.rows
    page = picked.slice(offset, limit) if offset < picked.height else picked.clear()
    rows = drill.rows_of(page, read.contract)
    envelope = {
        "measure": drill.DRILL_FN,
        "output_uri": measures.OUTPUT_URI[drill.DRILL_FN],
        "artifact_id": _artifact_id(drill.DRILL_FN, {"offset": offset, "limit": limit, "drill": params["drill"]}, rows),
        "data_provenance": read.provenance,
        "data_source": {"kind": "asset", "urn": urn},
        "sources": _answer_sources(urn, read.receipt),
        "columns": drill.columns_of(page, read.contract),
        "rows": rows,
        "total_count": picked.height,
        "offset": offset,
        "limit": limit,
        "limits": {"max_rows": asset_inputs.drill_max_rows()},
        "downloads": [dict(d) for d in drill.DOWNLOADS],
    }
    return envelope


def _drill_scope(row: "measure_verbs.MeasureVerbRow", doc: dict[str, Any]) -> Optional[tuple[str, str]]:
    """`(period, basis)` as `_dataset_envelope` passes it to `dataset_provenance`, from the value."""
    return (doc["params"]["period"], doc["params"]["basis"]) if "period" in row.params else None


class DrillDownloadRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)
    user_email: str = ""


@app.post("/drill_rows/download")
def drill_rows_download(req: DrillDownloadRequest) -> Response:
    """The rows a drill value names, as a file. NOT A MESH VERB: the answer path cannot carry file
    bytes (ruled), so this is the one route that does. Same caller and steps as the page, all rows."""
    unknown = sorted(set(req.params) - set(drill.DOWNLOAD_PARAMS))
    if unknown:
        raise HTTPException(status_code=400, detail=f"bad params for drill download: {unknown}")
    if "drill" not in req.params:
        raise HTTPException(status_code=422, detail={
            "needs_slots": ["drill"],
            "question": "Which amount's rows? Open the amount to get its drill value."})
    fmt = req.params.get("format", "csv")
    if not isinstance(fmt, str) or fmt not in drill.FORMATS:
        raise HTTPException(status_code=400, detail={
            "error": "format_not_declared",
            "message": f"the formats this download declares are {sorted(drill.FORMATS)}"})
    caller = _verb_caller(req.user_email)
    read = _drill_read(req.params["drill"], caller)
    picked = read.rows
    cap = asset_inputs.drill_max_rows()
    if picked.height > cap:
        raise HTTPException(status_code=422, detail={
            "error": "download_too_large", "row_count": picked.height, "max_rows": cap,
            "message": f"These rows number {picked.height}; a download holds at most {cap}."})
    name = drill.filename(read.measure, read.doc["params"]["program_id"])
    return Response(content=drill.csv_bytes(picked, read.contract), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ─────────────────────────────────────────────────────────────────────────────
# POST /package_export (item 3) — mirrors engine-cost's /measure/package_export
# ─────────────────────────────────────────────────────────────────────────────
#
# NOT A MESH VERB. A finance disclosure is built from a RATIFIED TEMPLATE's panels, handed
# in explicitly by the caller (gateway.py's `/export/package`), never routed to by a phrase —
# the same posture cost's packageExport takes for its own six-panel disclosure.

#: verb -> fn, DERIVED from VERBS so a verb added above is immediately packageable and this
#: map cannot itself name a verb the catalogue does not hold.
VERB_TO_FN: dict[str, str] = {v["verb"]: v["fn"] for v in VERBS}
VERB_TO_FN.update({"mesh:" + r.verb: r.measure_id for r in DECLARED.values() if not r.is_cell})
if _cell_rows():
    VERB_TO_FN[COMPARE_VERB] = COMPARE_FN


class PackagePanel(BaseModel):
    """One panel of a disclosure — SAME SHAPE `canvas_template.panel_dispatch` produces:
    `verb` is the mesh verb (not the python fn), and `params` carries its slots."""
    panel: int
    verb: str
    params: dict[str, Any] = Field(default_factory=dict)


class PackageCanvas(BaseModel):
    template_id: str
    template_hash: str
    panels: list[PackagePanel] = Field(default_factory=list)


def _request_date() -> str:
    """TODAY (UTC), AS THE DATE A REQUEST CLAIMS. One place, so a test can pin it."""
    return datetime.now(timezone.utc).date().isoformat()


_AS_OF_REFUSED = ("as_of is not accepted: an export's generated date is stamped by the server "
                  "clock (ruling 2026-11-21); omit the field")


class PackageExportRequest(BaseModel):
    recipient_scope: str
    canvas: PackageCanvas
    as_of: Optional[str] = None
    # Defaulted so an old-shape caller does not 422 at the roll; an empty `user_email` sees
    # nothing, so the default fails closed.
    user_email: str = ""

    @field_validator("as_of")
    @classmethod
    def _as_of_is_refused(cls, v: Optional[str]) -> Optional[str]:
        # Kept as a field so a caller's `as_of` is refused (422), not silently ignored.
        if v is not None:
            raise ValueError(_AS_OF_REFUSED)
        return v


@app.post("/package_export")
def package_export(body: PackageExportRequest) -> dict[str, Any]:
    """Build one recipient's self-contained validation package.

    SIX ORDERED REFUSALS, each before the next is even asked:
      1. an unknown recipient scope — 403, never 404 (ADR-0049 Ruling 4: "no such recipient"
         and "this recipient has nothing" must not look alike, and this is the former).
      2. the caller cannot view the scope's program — 403 with the refusal envelope. Every
         panel equals the scope's program (refusal 5), so one check covers the package.
      3. an empty panel list — 422, nothing to disclose.
      4. a panel naming a verb this engine does not serve — 422, named by verb.
      5. a panel whose own `program_id` disagrees with the recipient's program — 403, because
         a program embedded in a package another program's recipient can open is exactly the
         cross-program leak the scope exists to prevent.
      6. a panel naming a DECLARED measure whose cells the caller holds none of — 403
         `measure_not_in_cell`, the whole request refused, BEFORE any panel is measured (a package
         with a panel silently missing is worse than a refusal).
      7. the caller lacks the grant on an asset a panel computes over: 403 `access_denied`, as
         `/cdrl_export` answers it. The export runs as the caller; `recipient_readers` says who
         may receive the file (`/artifact`), not who may read the asset.

    Only once all seven pass does this call `_measure_envelope` — THE SAME FUNCTION
    `/measure/{fn}` calls — once per panel, then hand the served envelopes to
    `scripts.build_fin_package.build` to write the artifact. Nothing here recomputes a row a
    second way.
    """
    # `generated_on` is the server's clock (a caller's date is refused at the model); the data's
    # as-of comes from the source's receipt.
    generated_on = _request_date()  # RESOLVED ONCE; the manifest and page share it
    try:
        program_id = export.program_for_recipient(body.recipient_scope)
    except Unentitled as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    caller = _verb_caller(body.user_email)
    _require_visible(program_id, caller)

    if not body.canvas.panels:
        raise HTTPException(status_code=422, detail="a package needs at least one panel")

    resolved: list[tuple[Any, str]] = []
    for p in body.canvas.panels:
        fn = VERB_TO_FN.get(p.verb)
        if fn is None:
            raise HTTPException(
                status_code=422,
                detail=f"panel {p.panel} names {p.verb!r}, which engine-fin does not serve; "
                       f"known verbs are {sorted(VERB_TO_FN)}",
            )
        if p.params.get("program_id") != program_id:
            raise HTTPException(
                status_code=403,
                detail=f"panel {p.panel} ({p.verb}) is scoped to program "
                       f"{p.params.get('program_id')!r}, not {program_id!r} — "
                       f"{body.recipient_scope!r} may only disclose its own program",
            )
        resolved.append((p, fn))
    for _p, fn in resolved:  # refusal 6: every panel's cells, before ANY panel is measured
        _require_cell(fn, caller)
    reads = _asset_reads([fn for _p, fn in resolved])
    _require_asset_grants(reads.values())  # refusal 7, before ANY panel is measured
    program_receipts: list[dict[str, Any]] = []
    # One state is read and every panel is re-run over it, so a package reads ONE version.
    versions = _export_version((fn, dict(p.params)) for p, fn in resolved)
    if len(versions) > 1:
        raise HTTPException(status_code=422, detail={
            "error": "one_version_per_package",
            "message": f"a package reads one version of the dataset; its panels name {versions}"})
    package_state, program_source = _export_program_state(
        reads, program_id, [fn for _p, fn in resolved], program_receipts, versions[0] if versions else None)
    data_as_of = export_dates.data_as_of(
        _the_receipt(program_receipts, program_source["urn"]) if program_source else None)

    panels: list[dict[str, Any]] = []
    for p, fn in resolved:
        envelope = _measure_envelope(fn, dict(p.params), caller=caller)
        panels.append({
            "panel": p.panel, "verb": p.verb, "fn": fn,
            # the page re-runs each measure over the one-version state: the version is that state's
            "params": {k: v for k, v in p.params.items()
                       if not (k == "version" and versions and (_reads_a_version(fn) or _state_row_reads_a_version(fn)))},
            "artifact_id": envelope["artifact_id"], "rows": envelope["rows"],
        })

    root = _repo_root()
    if root is None:
        raise HTTPException(
            status_code=503,
            detail="this deployment cannot build a package — the builder and the pinned "
                   "Pyodide runtime are both absent from this image",
        )

    if _in_a_checkout(root):
        try:
            sys_path_added = str(root / "scripts") not in _sys.path
            if sys_path_added:
                _sys.path.insert(0, str(root / "scripts"))
            from build_cost_package import algorithm_sha as _algorithm_sha
            sha = _algorithm_sha()
        except SystemExit as exc:
            raise HTTPException(status_code=503, detail=f"cannot attest the algorithm: {exc}") from exc
    else:
        sha = _baked_algorithm_sha()
        if sha is None:
            raise HTTPException(
                status_code=503,
                detail="this deployment can neither read git nor find a baked commit sha — "
                       "a package cannot be attested",
            )

    html_name, duckdb_name = export.artifact_filenames(body.recipient_scope)
    dist = _dist_dir(root)
    try:
        if str(root / "scripts") not in _sys.path:
            _sys.path.insert(0, str(root / "scripts"))
        import build_fin_package as _builder
        result = _builder.build(
            recipient_scope=body.recipient_scope, program_id=program_id, state=package_state,
            template_id=body.canvas.template_id, template_hash=body.canvas.template_hash,
            panels=panels, runtime_dir=root / _RUNTIME_DIR, sha=sha,
            html_path=dist / html_name, duckdb_path=dist / duckdb_name,
            data_as_of=data_as_of, generated_on=generated_on, program_source=program_source,
            data_provenance=_package_provenance(program_source, program_receipts),
        )
    except SourceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ImportError as exc:
        # `build_fin_package` imports duckdb lazily, so an image without it fails HERE, and
        # unnamed that is a bare 500 indistinguishable from a bug.
        raise HTTPException(
            status_code=503,
            detail=f"this deployment cannot build a package — the builder's dependency "
                   f"{exc.name or exc!s} is not installed",
        ) from exc
    except SystemExit as exc:
        # cost's `embedded_runtime` (read by `build_html`) refuses a missing or unpinned
        # Pyodide runtime with SystemExit, which is a script's exit and not a server's answer.
        raise HTTPException(
            status_code=503, detail=f"the package builder refused: {exc}",
        ) from exc

    manifest = result["manifest"]
    audit = export.audit_line(manifest, disclosed_by="engine-fin")
    print(f"[engine-fin] packageExport disclosed: {json.dumps(audit)}")

    return {
        "artifact_filename": html_name,
        "artifact_sha256": result["html_sha256"],
        "artifact_bytes": result["html_bytes"],
        "artifact_uri": _artifact_uri(html_name),
        "duckdb_filename": duckdb_name,
        "duckdb_sha256": result["duckdb_sha256"],
        "duckdb_uri": _artifact_uri(duckdb_name),
        "algorithm_sha": sha,
        "recipient_scope": body.recipient_scope,
        "program_id": program_id,
        "template_id": body.canvas.template_id,
        "panels": [p["panel"] for p in panels],
    }


# ─────────────────────────────────────────────────────────────────────────────
# GET /cdrl_profiles, POST /cdrl_export -- a CDRL is an export profile
# ─────────────────────────────────────────────────────────────────────────────
#
# Proposal docs/proposals/a-measure-is-an-overlay-row-and-a-cdrl-is-an-export-profile.md, Part 2.
# Like `package_export` this is NOT a mesh verb: a deliverable is asked for by name from the BFF's
# export route, never routed to by a phrase.

@app.get("/cdrl_profiles")
def cdrl_profiles(user_email: str = "") -> list[dict[str, str]]:
    """The composed profiles THE CALLER MAY EXPORT, by name: each one's shared header (`name,
    format, scope, label`) and NOTHING else: no template path, no hash, no sources. A catalogue
    of what can be asked for, not of how.

    "May export" is the review export's listing rule (the BFF's `/ingest/export/profiles`): the
    `can_export:<profile>` rail asked per profile, through `_cdrl_may_export`, the predicate
    `/cdrl_export` refuses on, so the list offers exactly what the export would build. A profile
    the caller is not granted is not listed. A service caller, or no caller at all, sees none,
    without a lookup. A rail that cannot be asked is a 503, never an empty list. The caller is
    `_verb_caller`'s, as `/cdrl_export` reads it: the bearer first, then `user_email`.
    """
    caller = _verb_caller(user_email).strip()
    if not caller or caller.startswith("svc:"):
        return []
    return [p.header() for p in sorted(PROFILES.values(), key=lambda p: p.name)
            if _cdrl_may_export(p.name, caller)]


class CdrlExportRequest(BaseModel):
    profile: str
    program_id: str
    as_of: Optional[str] = None
    # Defaulted so an old-shape caller does not 422 at the roll; an empty `user_email` sees
    # nothing, so the default fails closed.
    user_email: str = ""

    @field_validator("as_of")
    @classmethod
    def _as_of_is_refused(cls, v: Optional[str]) -> Optional[str]:
        # Kept as a field so a caller's `as_of` is refused (422), not silently ignored.
        if v is not None:
            raise ValueError(_AS_OF_REFUSED)
        return v


def _cdrl_source(fn: str, params: dict[str, Any], *, caller: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """One source of a CDRL: `_measure_envelope` (THE function `/measure/{fn}` serves) and the
    method identity beside it. A declared measure's envelope carries `method`; a built-in's does
    not, so its identity is its verb's name at version `builtin`."""
    envelope = _measure_envelope(fn, params, caller=caller)
    if fn in DECLARED:
        return envelope, dict(envelope["method"])
    return envelope, {"fn": fn, "name": BY_FN[fn]["verb"].split(":", 1)[-1], "version": "builtin"}


def _cdrl_may_export(profile_name: str, caller: str) -> bool:
    """Whether the `can_export` rail grants `caller` this profile; 503 `can_export_unavailable`
    when the rail cannot be asked. The ONE predicate `/cdrl_profiles` lists by and `/cdrl_export`
    refuses on."""
    try:
        return bool(caller) and bool(can_export(profile_name, caller))
    except Exception as exc:  # noqa: BLE001 -- transport/HTTP failure of the check itself
        log.warning("can_export check failed: %s", exc)
        raise HTTPException(status_code=503, detail={"reason": "can_export_unavailable"}) from exc


def _cdrl_can_export_or_refuse(profile_name: str, caller: str) -> None:
    """403 `not_entitled_to_export` unless the `can_export` rail grants `caller` this profile; 503
    `can_export_unavailable` when the rail cannot be asked (`_cdrl_may_export`).

    The rail is engine-cost's (`capability_grants`, `can_export:<profile name>`, relation
    `can_invoke`; `utils.export_capability`), and so is this envelope: one rail, one refusal.
    DENY BY DEFAULT: a profile with no row is exportable by nobody, and so is an empty caller or a
    deployment with no directory configured. A failure of the check itself is a 503, never a deny,
    so an outage cannot read as "not entitled". The row is policy's (`policy/capability_grants.yaml`).
    The rail gates PRODUCTION: the download (`/artifact/...`) stays gated on the program and the
    cells, as engine-cost's stays reader-only.
    """
    if not _cdrl_may_export(profile_name, caller):
        raise HTTPException(status_code=403, detail={
            "error": "not_entitled_to_export",
            "refusal": {
                "policy_id": f"capability_grants:can_export:{profile_name}",
                "missing_binding": f"can_invoke can_export:{profile_name}",
                "candidates": [],
            },
            "message": f"You are not entitled to export {profile_name}.",
        })


@app.post("/cdrl_export")
def cdrl_export(body: CdrlExportRequest) -> dict[str, Any]:
    """Build one program's CDRL from a profile and its template.

    ORDERED REFUSALS, each before the next is even asked: an unknown profile is 404
    `unknown_profile` (a profile name is not a program secret, as an unknown verb is not); the
    caller cannot view the program is 403 with `package_export`'s envelope (`_require_visible`),
    BEFORE anything is measured and before a byte is written; a caller the `can_export` rail does
    not grant this profile is 403 `not_entitled_to_export`, or 503 `can_export_unavailable` when
    the rail cannot be asked (`_cdrl_can_export_or_refuse`), also before anything is measured; a
    profile sourcing a DECLARED
    measure whose cells the caller holds none of is 403 `measure_not_in_cell` for the whole
    request (a deliverable with a column silently missing is worse than a refusal), also before
    anything is measured; a source that computes over a governed asset the caller holds no grant
    on is 403 `access_denied` (`_require_asset_grants`), also before anything is measured; a
    deployment that cannot write an artifact here is 503. Only then does `build_cdrl` run each
    source through `_cdrl_source`.

    AN ASSET-BACKED SOURCE IS READ, NOT REFUSED: `_cdrl_source` is `_measure_envelope`, so a
    declared measure with `FIN_DATASET_URN` set computes over the asset as the caller, as the
    canvas does, and each source's provenance travels in the envelope. When one does, the
    program's facts (`program.name`, `program.id`) are read from that asset too, never the seed
    beside the asset's figures.
    """
    profile = PROFILES.get(body.profile)
    if profile is None:
        raise HTTPException(status_code=404, detail={
            "error": "unknown_profile",
            "message": f"no export profile {body.profile!r}",
            "profiles": sorted(PROFILES),
        })
    caller = _verb_caller(body.user_email)
    _require_visible(body.program_id, caller)
    _cdrl_can_export_or_refuse(profile.name, caller)
    for fn in profile.sources:  # the early check; `_measure_envelope` holds the one no route skips
        _require_cell(fn, caller)
    reads = _asset_reads(profile.sources)
    _require_asset_grants(reads.values())
    # The program facts' read; each source cites its own read's ticket in its own envelope.
    program_receipts: list[dict[str, Any]] = []
    versions = _export_version((fn, {"program_id": body.program_id}) for fn in profile.sources)
    program_state, program_source = _export_program_state(
        reads, body.program_id, profile.sources, program_receipts, versions[0] if versions else None)
    # `generated_on` is the server's clock; a caller's `as_of` is refused at the model.
    generated_on = _request_date()
    data_as_of = export_dates.data_as_of(
        _the_receipt(program_receipts, program_source["urn"]) if program_source else None)

    out_dir = _cdrl_out_dir()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path, envelope = cdrl.build_cdrl(
            program_state, profile, program_id=body.program_id,
            data_as_of=data_as_of, generated_on=generated_on,
            out_dir=out_dir, run_source=lambda fn, params: _cdrl_source(fn, params, caller=caller),
            program_source=program_source,
        )
        if body.program_id not in {p.program_id for p in STATE.programs}:
            _record_cdrl_origin(out_dir, path.name, profile.name, body.program_id)
    except OSError as e:
        # THE ONLY 503: the artifact directory cannot be created or written.
        raise HTTPException(
            status_code=503,
            detail="this deployment cannot write an artifact — the CDRL artifact directory "
                   f"cannot be created or written ({type(e).__name__})",
        ) from e
    data = path.read_bytes()
    print(f"[engine-fin] cdrlExport: {json.dumps({'profile': profile.name, 'program_id': body.program_id, 'cells_sha256': envelope['cells_sha256']})}")
    return {
        "artifact_filename": path.name,
        "artifact_sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
        "artifact_bytes": len(data),
        "artifact_uri": _artifact_uri(path.name),
        "profile": profile.name,
        "program_id": body.program_id,
        "data_as_of": data_as_of,
        "generated_on": generated_on,
        "envelope": envelope,
    }


def _cdrl_artifact_program(filename: str) -> Optional[str]:
    """The program a CDRL artifact name belongs to, or None if it is no CDRL this engine produces.
    DERIVED from the composed profiles crossed with the seed's programs through
    `cdrl.artifact_filename`, never parsed out of the string (the closed-set rule `/artifact` keeps
    for packages)."""
    origin = _cdrl_artifact_origin(filename)
    return origin[1] if origin else None


def _cdrl_artifact_origin(filename: str) -> Optional[tuple[Any, str]]:
    """`(profile, program_id)` a CDRL artifact name belongs to, or None. The profile matters: the
    file holds the figures of every measure that profile sources, so fetching it is gated on
    those measures' cells as well as on the program."""
    for profile in PROFILES.values():
        for program in STATE.programs:
            if filename == cdrl.artifact_filename(profile.name, program.program_id, profile.format):
                return profile, program.program_id
    return None


def _record_cdrl_origin(out_dir: pathlib.Path, filename: str, profile: str, program_id: str) -> None:
    """Record that `filename` was written for a program the seed does not hold. The closed set
    `_cdrl_artifact_origin` derives cannot name it; this record is how the fetch can."""
    record = out_dir / _CDRL_ORIGINS
    with _CDRL_ORIGINS_LOCK:
        origins = _read_cdrl_origins(out_dir)
        origins[filename] = {"profile": profile, "program_id": program_id}
        tmp = record.with_name(record.name + ".tmp")
        tmp.write_text(json.dumps(origins, sort_keys=True), encoding="utf-8")
        os.replace(tmp, record)


def _read_cdrl_origins(out_dir: pathlib.Path) -> dict[str, Any]:
    try:
        origins = json.loads((out_dir / _CDRL_ORIGINS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return origins if isinstance(origins, dict) else {}


def _recorded_cdrl_origin(filename: str) -> Optional[tuple[Any, str]]:
    """`(profile, program_id)` for a CDRL `/cdrl_export` recorded writing, or None. The record names
    a file; it does not widen the set: the entry holds only if its profile is composed and
    `cdrl.artifact_filename` gives back exactly this name for it."""
    entry = _read_cdrl_origins(_cdrl_out_dir()).get(filename)
    if not isinstance(entry, dict):
        return None
    profile = PROFILES.get(entry.get("profile")) if isinstance(entry.get("profile"), str) else None
    program_id = entry.get("program_id")
    if profile is None or not isinstance(program_id, str) or not program_id:
        return None
    if filename != cdrl.artifact_filename(profile.name, program_id, profile.format):
        return None
    return profile, program_id


@app.get("/artifact/{filename}")
def get_artifact(filename: str) -> FileResponse:
    """Serve a produced package file — CLOSED SET, then ENTITLEMENT, mirroring
    `agent_fleet/cost_agent/main.py`'s own `/artifact/{filename}` route exactly, because the
    two engines' packages are indistinguishable risks to whoever fetches them.
    """
    scope = export.scope_of_artifact(filename)
    cdrl_origin = _cdrl_artifact_origin(filename) if scope is None else None
    # A program only the asset holds is outside the derived set; `/cdrl_export` recorded its file.
    recorded_only = scope is None and cdrl_origin is None
    if recorded_only:
        cdrl_origin = _recorded_cdrl_origin(filename)
    cdrl_program = cdrl_origin[1] if cdrl_origin else None
    if scope is None and cdrl_program is None:
        # A NAME NOT IN THE CLOSED SET IS A 404, BEFORE ANY ENTITLEMENT CHECK. Answering an
        # unrecognised name with 403 would confirm that SOME package exists under it.
        raise HTTPException(status_code=404, detail="no such artifact")

    if cdrl_program is not None:
        # A CDRL is one program's deliverable: who may fetch it is who may view the program
        # (the check `/cdrl_export` made), not a recipient reader list.
        # AND the cells of every declared measure the profile sources: the file holds those figures,
        # and a caller outside a cell must not read them out of another caller's export.
        caller = _verb_caller("")
        if recorded_only:
            # The seed's program ids are deployment data; an asset-only one is not. A 403 here would
            # tell a non-member the program exists and was exported, so it answers as never written.
            try:
                visible = _can_view(cdrl_program, caller)
            except httpx.HTTPError as e:
                raise HTTPException(503, f"program membership check failed: {e}") from e
            if not visible:
                raise HTTPException(status_code=404, detail="no such artifact")
        _require_visible(cdrl_program, caller)
        for fn in cdrl_origin[0].sources:
            _require_cell(fn, caller)
        # AND the grant on every asset those measures compute over: the file holds figures read
        # under its producer's grant, and a fetcher without one must not read them out of it.
        _require_asset_grants(_asset_reads(cdrl_origin[0].sources).values())
    else:
        caller = _current_caller()
        authz_id = getattr(caller, "authz_id", None) if caller else None
        try:
            permitted = bool(authz_id) and bool(can_read_recipient(_FIN_OWNER, scope, authz_id))
        except Exception as exc:  # noqa: BLE001 -- transport/HTTP failure of the check itself
            # An outage is not "no readers": a 503 at the door, never a 403 (the plan path's posture).
            log.warning("recipient_readers check failed: %s", exc)
            raise HTTPException(status_code=503, detail={"reason": "recipient_readers_unavailable"}) from exc
        if not permitted:
            # NAMES THE PACKAGE, NEVER ITS READERS — the same asymmetry cost's route keeps.
            raise HTTPException(status_code=403, detail=f"not entitled to {scope!r}'s package")

    if cdrl_program is not None:
        directory: Optional[pathlib.Path] = _cdrl_out_dir()
    else:
        root = _repo_root()
        directory = _dist_dir(root) if root is not None else None
    if directory is None:
        raise HTTPException(status_code=404, detail="no such artifact")
    path = directory / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="no such artifact")

    media = ("text/html" if filename.endswith(".html")
             else cdrl.MEDIA_TYPES.get(filename.rpartition(".")[2], "application/octet-stream"))
    # NO STARLETTE FALLBACK: `FileResponse` comes from `fastapi.responses` (imported at the
    # top of this module), never from `starlette.responses` directly — the same dependency
    # seal cost's route holds, because the two classes are not guaranteed interchangeable
    # across a FastAPI/Starlette version pair this fleet has not pinned together.
    return FileResponse(path, media_type=media, filename=filename)


# ---------------------------------------------------------------------------
# POST /resolve_instance — the mesh:resolveInstance provider for PROGRAM_FINANCE
# ---------------------------------------------------------------------------

class ResolveRequest(BaseModel):
    """The mesh's resolveInstance request. THE FIELD IS `identifier`, NOT `text`.

    ⛔ THIS WAS WRONG AND IT MADE THE PROVIDER UNCALLABLE. Engine F registered as a
    `mesh:resolveInstance` provider and could not be called by one: Engine O's fan-out sends
    `{"identifier": ..., "query": ...}` (`ontology_service/main.py` `_call_resolver`) and this
    model required `text`, so every real call was a **422** while the graph said the provider
    was registered, by name, at the right endpoint.

    REGISTERED IS NOT PARTICIPATING. The registration set read 8-by-name and non-null — the
    check I wrote and ran — and the provider still could not answer, because a registration
    describes an edge and says nothing about the payload the consumer actually sends.

    NO `text` ALIAS. Accepting both spellings would leave two correct answers in the fleet and
    guarantee the next engine copies the wrong one; the contract is set by the four providers
    that already work, and `query` is carried because the fan-out sends it.
    """
    identifier: str = ""
    query: str = ""
    class_uri: Optional[str] = None
    # Defaulted so an old-shape caller does not 422 at the roll; an empty `user_email` sees
    # nothing, so the default fails closed.
    user_email: str = ""
    entitled_domains: list[str] = Field(default_factory=list)

    # ⚠ A CALLER SENDING THE OLD `{"text": ...}` GETS 200 WITH AN EMPTY LIST, NOT A REFUSAL.
    # `identifier` has a default, pydantic drops the unknown field, and an empty needle scores
    # nothing — so a mis-implemented caller reads "no match" rather than "wrong field". That is
    # the same silent shape the rename fixed, surviving one layer down.
    #
    # LEFT AS-IS DELIBERATELY: engine-p's ResolveInstanceRequest defaults `identifier` the same
    # way, and diverging would make Engine F the odd provider in a contract whose whole value
    # is that the four existing ones agree. The exposure is bounded — engine-o's fan-out always
    # sends `identifier` — and an empty list IS a first-class answer in this contract. Recorded
    # rather than fixed, because the reason it is safe is not obvious from the code.


#: The classes this provider holds, and the collection + id/label fields for each. ONE MAP,
#: so the resolver and the enumerator below cannot disagree about what this engine offers —
#: two lists of the same thing is the second-registry shape this codebase keeps paying for.
#:
#: ── fin:FundingLine WAS MISSING FROM THIS MAP, AND IT IS THE ONE THAT MATTERED ─────────
#: Found by running the engine, not by reading it: `enumerate_instances` answered
#: `unsupported` for fin:FundingLine — WHICH IS THE `input_uri` OF `fin_funding_status`.
#: So the one class a registered verb routes on was the one class this provider refused to
#: build a menu for, and the refusal is a legitimate-looking answer: an ask reading
#: `unsupported` falls back to free text believing a provider considered the question.
#:
#: THE CHECK THAT CATCHES THIS is not "did I list the obvious classes" but "is every
#: `input_uri` in VERBS present here" — the enumerable set is DERIVED FROM WHAT THE ENGINE
#: ROUTES ON, not from what looked worth listing. `_unroutable_classes()` below asserts it
#: at boot, so a seventh verb on a new class fails at start rather than at an elicitation.
_RESOLVABLE: dict[str, Optional[tuple[str, str, str]]] = {
    FIN + "Program":        ("programs", "program_id", "name"),
    FIN + "ControlAccount": ("control_accounts", "ca_id", "name"),
    FIN + "WorkPackage":    ("work_packages", "wp_id", "name"),
    FIN + "WBSElement":     ("wbs", "wbs_id", "name"),
    FIN + "OBSElement":     ("obs", "obs_id", "name"),
    # PERIOD-SCOPED ROWS, DEDUPED BY IDENTITY. The funding collection holds one row per line
    # PER PERIOD, so a naive listing offers the same three appropriations six times each.
    # `_members_of` dedupes on the id field, which is why both the resolver and the
    # enumerator go through it rather than iterating the collections themselves.
    FIN + "FundingLine":    ("funding", "line_id", "name"),
    # NO SEED COLLECTION (`None`): a version and a period are NEVER searched in the data. Their
    # members are the contract's declared version list and its declared calendar's labels
    # (`asset_inputs.dimension_members`), one per program the caller can read.
    FIN + "Version":        None,
    FIN + "FiscalPeriod":   None,
}
if asset_inputs._resolvable != frozenset(_RESOLVABLE):  # a raise, not an assert: it holds under python -O too
    raise RuntimeError(
        "asset_inputs holds a different set of resolvable classes than _RESOLVABLE; keep them one set")
asset_inputs.register_resolvable(_RESOLVABLE)

#: fin:PerformanceMeasurementBaseline is the `input_uri` of two verbs and is DELIBERATELY
#: absent above: it names a series, not a set of addressable things, so there is no menu to
#: offer and no name to resolve. Listing it as enumerable would be worse than omitting it —
#: an ask would request a menu, get an empty one, and read that as "there are none".
_NOT_ENUMERABLE = {FIN + "PerformanceMeasurementBaseline"}


def _load_instances() -> tuple["instance_overlays.InstanceRow", ...]:
    """The instances a deployment DECLARED as overlay rows (`FIN_INSTANCE_OVERLAY_DIRS`).

    None declared is the default and the empty tuple. A malformed set RAISES. The seed's ids and
    labels are passed in so a row cannot collide with them.
    """
    names = [getattr(i, f) for attr, idf, lf in (s for s in _RESOLVABLE.values() if s is not None)
             for i in getattr(STATE, attr) for f in (idf, lf)]
    return instance_overlays.load_instances({u[len(FIN):]: u for u in _RESOLVABLE}, names)


#: Declared instances. Loaded ONCE, here (it needs `_RESOLVABLE` and `STATE`, so it sits beside the
#: map, not beside `DECLARED`). The routes read this name at call time, so a test that replaces it
#: replaces what the engine serves. NEVER added to STATE or to any figure: a name, nothing more.
INSTANCES: tuple["instance_overlays.InstanceRow", ...] = _load_instances()


def _members_of(class_uri: str, declared: Optional[dict[str, list[dict[str, Any]]]] = None
                ) -> list[dict[str, Any]]:
    """The distinct members of one class, deduped by identity, in a stable order.

    ONE IMPLEMENTATION FOR BOTH PROVIDERS. The resolver scores against these and the
    enumerator lists them; two separate walks of the same collections is how one of them
    ends up holding a stale idea of what this engine offers.

    Plus the instances a deployment declared of this class (`INSTANCES`); the seed wins an id.
    Then `declared.get(class_uri)`: the members one request read from the asset and the contract's
    declarations (`_declared_members`), each carrying its own `program`. A seed id wins an asset
    member of the same id; two asset members of one id under two programs stay two members here, each
    carrying its `program` (`_visible_to` filters, then folds them into one entry naming every program
    the caller may view it in).
    """
    if class_uri not in _RESOLVABLE:
        return []
    spec = _RESOLVABLE[class_uri]
    seen: dict[str, dict[str, Any]] = {}
    attr, id_field, label_field = spec if spec is not None else ("", "", "")
    for item in (getattr(STATE, attr) if spec is not None else ()):
        ident = getattr(item, id_field)
        if ident not in seen:
            seen[ident] = {
                # `instance_id` — and THIS is the half that failed SILENTLY. The disposition
                # builds options from `m.get("instance_id")` and FILTERS OUT any member
                # lacking it (`slot_disposition.py`), so engine-fin answered "here are 5
                # members" and the consumer built ZERO options with no error anywhere. An ask
                # on a finance instance slot fell to free text while a good five-item menu sat
                # one field name away.
                "instance_id": ident,
                "label": getattr(item, label_field),
                "class_uri": class_uri,
            }
    for row in INSTANCES:
        if row.class_uri == class_uri and row.instance_id not in seen:
            seen[row.instance_id] = {
                "instance_id": row.instance_id, "label": row.label, "class_uri": class_uri,
                # A declared instance that names its program carries it (and where it came from).
                **({"program": row.program, "provenance": {"declaration": "instance_overlay"}}
                   if row.program is not None else {}),
            }
    return [seen[k] for k in sorted(seen)] + [
        m for m in (declared or {}).get(class_uri, []) if m["instance_id"] not in seen]


#: Classes this engine RESOLVES but no verb ROUTES ON, declared as deliberate.
#:
#: FOUND 2026-08-30 by measuring the resolver across the whole finance name surface, not by
#: reading the code. `OBSElement`, `WBSElement` and `WorkPackage` are resolvable and
#: enumerable — 19 members between them — and **no verb takes any of them as `input_uri`**.
#: A spoken name landing on one of them sets a routing subject that nothing serves.
#:
#: THAT IS INTENTIONAL HERE, and the reason is the variance tree: a work package is a
#: DRILL-DOWN REFERENT inside `fin_variance_analysis`'s decomposition, addressable in an
#: answer without being a top-level question. "What is WP-3101" is a follow-up, not an
#: opening. Same for the two axes: they organise the effort, they are not asked about alone.
#:
#: DECLARED RATHER THAN LEFT UNNOTICED, which is the whole point. `_unroutable_classes()`
#: below seals the FORWARD direction — a verb whose input class nothing can enumerate. This
#: is the REVERSE direction, and it was unsealed: a class that resolves and goes nowhere is
#: invisible to that check, and would have stayed invisible. Absence-by-decision and
#: absence-by-oversight look identical unless one of them is written down.
_NO_VERB_BY_DESIGN = {
    FIN + "OBSElement",
    FIN + "WBSElement",
    FIN + "WorkPackage",
    # A version and a period are FILTERS a question names ("through P7", "on the PMB baseline"),
    # not subjects a verb is asked about.
    FIN + "Version",
    FIN + "FiscalPeriod",
}

#: A REAL SUBJECT NOBODY SERVES YET. Kept apart from `_NO_VERB_BY_DESIGN` deliberately, and
#: the distinction is the point: that set says "this class is a drill-down referent and a
#: question will never target it." This one says "a question WILL target it and we have no
#: answer." Collapsing them would let a gap hide inside a design statement, which is the
#: plausible-negative defect — an omission wearing the clothes of a decision.
#:
#: `fin:EarnedValueTechnique` is groundable in PROGRAM_FINANCE and its own definition says
#: questions target it — *how is progress being claimed, is it measurable or merely accrued*.
#: None of the six verbs answers that. MEASURED: it won a `/resolve` draw for "show me SPI over
#: time" (see [[the-winner-is-a-sample-the-set-is-the-answer]]), so this is a reachable class
#: with no answer behind it, not a theoretical one.
#:
#: ⛔ AND IT WAS INVISIBLE TO THIS ENGINE'S OWN BOOT GUARD, which is the finding that produced
#: this constant. The guard's findable set is `_RESOLVABLE` — what the ENGINE can resolve. The
#: router's findable set is the DOMAIN POOL — every class the prime seeds under this domain.
#: A class in the pool and absent from `_RESOLVABLE` is invisible to the guard and reachable by
#: the router, which is precisely the shape the guard exists to prevent. Sealed at the pool
#: level in tests/finance/test_every_groundable_class_is_served.py, because that is where the
#: seeded TTLs can be read.
_UNSERVED_KNOWN_GAP = {
    FIN + "EarnedValueTechnique",
}


def _all_subjects() -> set[str]:
    """Every class this engine registers a verb ON — primary and also-askable alike.

    THE BOOT CHECKS BELOW MUST USE THIS, NOT `input_uri`. Both of them reason about the set
    of classes that route somewhere, and after `also_askable_of` the primary subject is no
    longer that set. Reading `input_uri` alone would make `_unroutable_classes()` blind to a
    secondary subject that cannot be resolved — exactly the silent gap it exists to catch.
    """
    return ({v["input_uri"] for v in VERBS}
            | {s for v in VERBS for s in v.get("also_askable_of", ())})

def _dead_end_classes() -> list[str]:
    """Classes that resolve to a subject no verb serves, and were not declared as such.

    THE REVERSE OF `_unroutable_classes()`. That one asks "can every verb's subject be
    found?"; this asks "does every findable subject lead somewhere?" Both failures are
    silent, and neither is visible from the other direction.

    A name resolving to an undeclared dead end is worse than an unresolvable one: the
    resolver reports success, the router sets a subject, and the question dies one hop later
    with nothing to blame.
    """
    # DELEGATED 2026-09-04 to utils/subject_coverage.py, so the next engine gets this in one
    # line — two shipped without it, and one of those predates this engine. Equivalence is
    # STRUCTURAL rather than asserted: there is one implementation now, not two that agree.
    return _dead_end(resolvable=_RESOLVABLE, verb_subjects=_all_subjects(),
                     no_verb_by_design=_NO_VERB_BY_DESIGN)


def _unroutable_classes() -> list[str]:
    """Input classes this engine registers verbs on but can neither resolve nor enumerate.

    DERIVED FROM `VERBS`, never from a second list. The failure it prevents has no symptom
    at the engine: the verb registers, `/health` is green, and the gap appears only when a
    speaker omits the slot and the elicitation offers free text because a provider said
    `unsupported`. Checked at boot, beside the seed check, for the same reason.
    """
    return _unroutable(verb_subjects=_all_subjects(), resolvable=_RESOLVABLE,
                       not_enumerable=_NOT_ENUMERABLE)


#: The classes `_program_of` can place in a program. The seal in
#: `tests/finance/test_fin_enumeration_honours_program_members.py` requires it to equal
#: `_RESOLVABLE`'s keys, so a class added to the map cannot arrive unfiltered.
_PROGRAM_OF_CLASSES = frozenset({
    FIN + "Program", FIN + "OBSElement", FIN + "WBSElement", FIN + "ControlAccount",
    FIN + "FundingLine", FIN + "WorkPackage", FIN + "Version", FIN + "FiscalPeriod",
})


def _program_of(class_uri: str, instance_id: str) -> str | None:
    """The program one member belongs to, or None when it cannot be decided (withheld)."""
    if class_uri not in _RESOLVABLE or class_uri not in _PROGRAM_OF_CLASSES:
        return None
    spec = _RESOLVABLE[class_uri]
    attr, id_field, _label = spec if spec is not None else ("", "", "")
    item = None if spec is None else next(
        (i for i in getattr(STATE, attr) if getattr(i, id_field) == instance_id), None)
    if item is None:
        # A DECLARED Program is its own program: its id IS the `program_members` key, so the
        # membership check decides it like the seed program's. Any other declared instance has
        # the program its row names, and with none it stays withheld (deny by default).
        row = next((r for r in INSTANCES
                    if r.class_uri == class_uri and r.instance_id == instance_id), None)
        if row is None:
            return None
        # The non-Program branch below is unreachable by reach: `_members_of` always attaches `program`
        # to a declared member that names one, and `_visible_to`, this function's only caller, reads
        # `m["program"]` before it asks. Kept as the fail-closed answer for a caller that is not it.
        return instance_id if class_uri == FIN + "Program" else row.program
    if class_uri == FIN + "Program":
        return item.program_id or None
    if class_uri == FIN + "WorkPackage":
        ca = next((c for c in STATE.control_accounts if c.ca_id == item.ca_id), None)
        return (ca.program_id or None) if ca is not None else None
    return getattr(item, "program_id", None) or None


def _can_view(program: Any, caller: str) -> bool:
    """THE ONE PREDICATE every route uses: may `caller` view `program`? Deny by default.

    A service sees nothing (ADR-0047 5.1: a service is never a program member), and is refused
    here without a lookup. A program that is not a non-empty string is no program. An empty
    caller sees nothing because `can_view_program` answers False for one without a lookup; a
    check of our own here was measured redundant (its removal mutant stayed green), so there
    is none. `httpx.HTTPError` propagates.
    """
    caller = (caller or "").strip()
    if caller.startswith("svc:"):
        return False
    if not isinstance(program, str) or not program:
        return False
    return can_view_program(program, caller)


def _verb_caller(body_user_email: str) -> str:
    """The subject `/measure/{fn}` and `/package_export` decide program visibility for.

    ORDER: the BEARER FIRST. A user bearer IS the caller (graph_host's identity ruling; the
    same read `/artifact` makes), and a body `user_email` NEVER overrides it, even a different
    one. The body is only a SERVICE's delegation: when there is no bearer, or the bearer is a
    `svc:` principal (the supervisor), the body names who the service acts for. `_can_view`
    still refuses a `svc:` result. Under OBSERVE the bearer's claim is unverified, the same
    trust as the body field; it is verified once REQUIRE flips.
    """
    c = _current_caller()
    if c is not None and c.authz_id and not c.authz_id.startswith("svc:"):
        return c.authz_id
    return body_user_email or ""


def _listing_session_expired(c: Any) -> bool:
    """True when the caller's bearer is expired: the SDK names an expired signature, or the
    claims carry an `exp` at or before now (no leeway). Mirrors engine-o's check."""
    if "ExpiredSignatureError" in str(getattr(c, "reason", "") or ""):
        return True
    raw = getattr(c, "raw", None)
    if isinstance(raw, dict) and raw.get("exp") is not None:
        try:
            return float(raw["exp"]) <= datetime.now(timezone.utc).timestamp()
        except (TypeError, ValueError):
            return False
    return False


def _log_listing_refused(route: str, code: str) -> None:
    """One WARNING line per listing refusal. The route and the code only: no email, no authz
    id, no token or reason text."""
    _reason_log.warning("fin.listing_refused route=%s reason=%s", route, code)


_LISTING_NOT_VERIFIED = ("a finance listing reads the caller from a verified bearer; "
                         "this one is not verified")


def _listing_caller(body_user_email: str, route: str = "") -> str:
    """The person a listing (`/resolve_instance`, `/enumerate_instances`) decides for: the
    VERIFIED BEARER's subject (ruled 2026-11-25). A body email alone names nobody.

      * no bearer (`c` is None, or reason `absent`)  -> "" (body never used; `_visible_to`
        then withholds everything as `no_identity`);
      * a bearer present but not verified            -> 401 `session_expired` |
        `bearer_not_verified`, before any lookup;
      * verified `svc:` subject                      -> the id unchanged (`_can_view` refuses
        it, tallied `service_caller`); never the body;
      * verified person, body empty or the same after strip+casefold -> the subject;
      * verified person, body names someone else     -> 403 `caller_mismatch`.

    "Present but unverified" is `c is not None and not c.verified and c.reason != "absent"`:
    the SDK reports `absent` only when no token came in, and an unverified decoded token may
    still carry an `authz_id`, which is neither a person nor absence.
    """
    c = _current_caller()
    if c is None or str(getattr(c, "reason", "") or "") == "absent":
        return ""
    if not getattr(c, "verified", False):
        if _listing_session_expired(c):
            _log_listing_refused(route, "session_expired")
            raise HTTPException(401, {"error": "session_expired",
                                      "message": _LISTING_NOT_VERIFIED})
        _log_listing_refused(route, "bearer_not_verified")
        raise HTTPException(401, {"error": "bearer_not_verified",
                                  "message": _LISTING_NOT_VERIFIED})
    subject = (getattr(c, "authz_id", None) or "").strip()
    if not subject:
        return ""
    if subject.startswith("svc:"):
        return subject
    body = (body_user_email or "").strip().casefold()
    if body and body != subject.casefold():
        _log_listing_refused(route, "caller_mismatch")
        raise HTTPException(403, {
            "error": "caller_mismatch",
            "message": "the request body names a different person than the verified bearer"})
    return subject


def _require_visible(program_id: Any, caller: str) -> None:
    """403 with the refusal envelope unless the caller may view the program; 503 on an outage.

    The detail is a CONSTANT: no program id, so a program that does not exist and one that
    exists but is not granted answer byte-identically (that is what object-scoped means).
    No `grantable_by`: the engine holds no grantor map and cannot speak for the deployment;
    the BFF completes the envelope with `relay_refusal` (iagent.authz.refusal).
    """
    try:
        ok = _can_view(program_id, caller)
    except httpx.HTTPError as e:
        raise HTTPException(503, f"program membership check failed: {e}") from e
    if not ok:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "program_not_visible",
                "refusal": {
                    "policy_id": "program_members",
                    "missing_binding": "can_view_program(program)",
                    "candidates": [],
                },
                "message": "You are not a member of the program this request names.",
            },
        )


class _GrantCache:
    """A small TTL cache of a caller's held domains, keyed by the stripped caller string.

    Every filled pick walks the caller's grants in the directory (one call for the groups plus one
    per group); a withdrawn grant takes effect here within `ttl_s`, the bound engine O keeps too
    (`ENGINE_O_GRANT_TTL_S`). A lookup that raises is NOT cached; an empty holding is. A ttl of
    zero or less turns the cache off.
    """

    def __init__(self, ttl_s: float | None = None, clock=time.monotonic):
        if ttl_s is None:
            try:
                ttl_s = float(os.getenv("ENGINE_F_GRANT_TTL_S", "30"))
            except ValueError:
                ttl_s = 30.0
        self.ttl_s = ttl_s
        self._clock = clock
        self._rows: dict[str, tuple[float, frozenset[str]]] = {}

    def get(self, caller: str, walk) -> frozenset[str]:
        """The caller's domains; raises whatever `walk` raises and stores nothing."""
        now = self._clock()
        if self.ttl_s > 0:
            hit = self._rows.get(caller)
            if hit is not None and now - hit[0] < self.ttl_s:
                return hit[1]
        held = frozenset(str(d).upper() for d in walk(caller))
        if self.ttl_s > 0:
            self._rows[caller] = (now, held)
        return held

    def clear(self) -> None:
        self._rows.clear()


_GRANT_CACHE = _GrantCache()


def _held_domains(caller: str) -> frozenset[str]:
    """The domains `caller` holds, from the directory (cached for `ENGINE_F_GRANT_TTL_S`, 30 s). A
    service holds none (it is never a program member either) and an empty caller holds none, both
    without a lookup. `httpx.HTTPError` propagates and is not cached."""
    caller = (caller or "").strip()
    if not caller or caller.startswith("svc:"):
        return frozenset()
    return _GRANT_CACHE.get(caller, lambda c: entitled_domains(c))


def _require_cell(fn: str, caller: str) -> None:
    """403 `measure_not_in_cell` unless the caller holds a domain in a DECLARED measure's `cells`;
    503 on a directory outage. A built-in returns at once, with no directory call.

    The detail names the measure and the cells it is declared for, never who else holds them.
    No `grantable_by`: the engine holds no grantor map; the BFF completes the envelope with
    `relay_refusal` (iagent.authz.refusal), as it does `program_not_visible`.
    """
    row = DECLARED.get(fn)
    if row is None:
        return
    cells = sorted({str(c).strip().upper() for c in row.cells})
    try:
        held = _held_domains(caller)
    except httpx.HTTPError as e:
        raise HTTPException(503, f"entitlement check failed: {e}") from e
    if held & set(cells):
        return
    raise HTTPException(
        status_code=403,
        detail={
            "error": "measure_not_in_cell",
            "measure": fn,
            "refusal": {
                "policy_id": "groups",
                "missing_binding": ", ".join(f"a_group_granting(<persona>, {d})" for d in cells),
                "candidates": [],
            },
            "missing_domains": cells,
            "message": (f"{fn} is declared for the access cells {cells}, and you hold none of "
                        "them."),
        },
    )


def _why_refused(caller: str) -> str:
    """Why `_can_view` said no, named AFTER it said so. Never decides anything."""
    who = (caller or "").strip()
    if not who:
        return "no_identity"
    if who.startswith("svc:"):
        return "service_caller"
    if not directory_configured():
        return "directory_unconfigured"
    return "not_a_member"


def _visible_to(caller: str, members: list[dict[str, Any]],
                why: Optional[collections.Counter] = None) -> list[dict[str, Any]]:
    """The members whose program the caller may view, one entry per (class, id). Withheld is unknown:
    no marker is added. An asset or declared member that carries a `program` comes back with
    `programs`, the sorted list of every program the caller may view it in, and no `program`.

    One check per distinct program, through `_can_view` (which holds the svc/empty rules).
    `httpx.HTTPError` propagates. `why`, when given, counts one reason per WITHHELD member; it
    is filled only after the predicate has answered, and changes no decision.
    """
    verdict: dict[str, bool] = {}
    refusal: dict[str, str] = {}
    out: list[dict[str, Any]] = []
    for m in members:
        # An asset or declared member carries its own program; any other is decided as before.
        prog = m["program"] if m.get("program") else _program_of(m["class_uri"], m["instance_id"])
        if prog is None:
            if why is not None:
                why["program_undecidable"] += 1
            continue
        if prog not in verdict:
            verdict[prog] = _can_view(prog, caller)
            if not verdict[prog] and why is not None:
                refusal[prog] = _why_refused(caller)
        if verdict[prog]:
            out.append(m)
        elif why is not None:
            why[refusal[prog]] += 1
    # One entry per (class, id). A member that carries a program is offered ONCE, naming every program
    # the caller may view it in (`programs`, sorted, and no `program`): Engine O reads only
    # `instance_id/class_uri/label/score/matched_on`, so one entry per program would reach the router
    # as identical candidates. Its provenance is the first member's, in program order. A member whose
    # program `_program_of` decides (the seed) is unchanged.
    first: dict[tuple[str, str], dict[str, Any]] = {}
    programs: dict[tuple[str, str], set[str]] = {}
    for m in out:
        key = (m["class_uri"], m["instance_id"])
        first.setdefault(key, m)
        if m.get("program"):
            programs.setdefault(key, set()).add(m["program"])
    return [{**{k: v for k, v in m.items() if k != "program"}, "programs": sorted(programs[key])}
            if key in programs else m for key, m in first.items()]


def _candidates(text: str, class_uri: Optional[str],
                members_by_class: Optional[dict[str, list[dict[str, Any]]]] = None
                ) -> list[dict[str, Any]]:
    """Exact, then case-insensitive, then contained phrase, then token overlap.

    DETERMINISTIC, NO MODEL, and each tier carries a DISTINCT score so the caller's gate can
    tell them apart. A single blended score would make "exact match" and "shared one common
    word" indistinguishable at the threshold, which is where a least-bad id gets promoted
    into a confident answer.
    """
    needle = text.strip().lower()
    if not needle:
        return []

    # A BARE NUMBER IS NOT A NAME UNLESS SOMETHING ELSE ESTABLISHED THE CLASS.
    # Unscoped `"4"` hit the EXACT tier (`needle == hay_id`) and returned 1.0 -- the
    # maximum-authority answer in the system, from a token carrying no evidence of WHICH
    # collection it indexes. Every domain's instances are numbered; a digit alone cannot
    # choose between them, and answering 1.0 is how a phone-book hit outranks a 0.92
    # classifier match. WITH `class_uri` the same needle is a legitimate 1.0, because the
    # caller supplied the class and the digit is then a genuine index into it.
    if class_uri is None and needle.isdigit():
        return []

    out: list[dict[str, Any]] = []
    for uri in _RESOLVABLE:
        if class_uri and class_uri != uri:
            continue
        for member in (members_by_class[uri] if members_by_class is not None
                       else _members_of(uri)):
            # `_members_of` now emits `instance_id`; this is its INTERNAL consumer and it
            # broke with the rename. The law that caught it is the same one that produced the
            # rename: read the consumer of what you fixed — including the ones inside your
            # own module, which a contract test against the HTTP surface would still miss.
            ident, label = member["instance_id"], member["label"]
            hay_id, hay_label = ident.lower(), label.lower()
            if needle in (hay_id, hay_label):
                score = 1.0
            elif needle == hay_id.replace("-", " ") or needle == hay_label:
                score = 0.95
            elif needle in hay_label or needle in hay_id:
                score = 0.75
            else:
                # WORDS ESTABLISH, DIGITS CORROBORATE. Measured 2026-09-11 by
                # invincible-agent-81: the previous line was
                #     tokens_h = set(hay_label.split()) | {hay_id}
                # which put the BARE INSTANCE ID into the token set, so a needle sharing
                # nothing but a digit scored 0.4 + 0.2*(1/2) = EXACTLY 0.500 -- the floor,
                # and the gate is `>=`. Measured, not reasoned:
                #     'lot 4'    -> Program Support (instance_id 4)  0.500
                #     'banana 4' -> Program Support                  0.500   <- fabricated
                #     'xyzzy 4'  -> Program Support                  0.500   <- fabricated
                #     'lot four' -> nothing
                # `banana 4` resolved and `lot four` did not. THE BLAST RADIUS WAS NOT
                # FINANCE: any query in any domain containing a bare integer N was eligible
                # to be preempted onto WBS element N, because Recipe v2 lets a phone-book
                # class override `resolved_uri` -- so 0.500 on nonsense outranked 0.92 from
                # the classifier. See docs/measurements/lot-4-resolves-to-program-support-2026-09-11.md
                tokens_n = set(needle.split())
                words_n = {t for t in tokens_n if not t.isdigit()}
                digits_n = tokens_n - words_n
                words_h = {t for t in hay_label.split() if not t.isdigit()}

                # (1) A CONTRADICTED DIGIT DISQUALIFIES. `lot 9` against Lot 4 shares the
                #     word `lot` and would otherwise score 0.6 -- a confident WRONG lot,
                #     which is worse than abstaining.
                if digits_n and hay_id.isdigit() and hay_id not in digits_n:
                    continue

                # (2) A BARE DIGIT IS NOT AN IDENTIFIER. The id joins the haystack only
                #     once a WORD has already matched; something other than the digit has
                #     to establish the class. This is the line `banana 4` dies on.
                word_overlap = words_n & words_h
                if not word_overlap:
                    continue
                tokens_h = words_h | ({hay_id} if hay_id.isdigit() else set())
                overlap = tokens_n & tokens_h
                score = 0.4 + 0.2 * (len(overlap) / max(len(tokens_n), 1))

                # (3) A HIT AT THE FLOOR IS NOT AUTHORITY. The overlap tier is the
                #     least-confident tier and must not be able to LAND ON the gate: a
                #     boundary-value hit that ties the threshold is indistinguishable from
                #     a deliberate pass, and `>=` resolves that tie in favour of the
                #     weakest evidence in the system.
                if score <= _RESOLVE_FLOOR:
                    continue
            out.append({
                # `instance_id`, NEVER `identity`. Engine O parses
                # `c.get("instance_id")` and coerces a miss to "" — so the wrong key
                # produced candidates that resolved "successfully" with no usable id.
                "instance_id": ident, "label": label,
                "class_uri": uri, "score": round(score, 3),
                # An asset or declared member says which program it is of and where it came from.
                **{k: member[k] for k in ("program", "provenance") if k in member},
            })
    out.sort(key=lambda c: (-c["score"], c["instance_id"]))
    return out


#: Below this, the provider abstains. AN EMPTY LIST IS A FIRST-CLASS ANSWER — offering a
#: least-bad match is how a confidently wrong id reaches a verb and comes back as a number.
_RESOLVE_FLOOR = 0.5


def _local_name(uri: Optional[str]) -> str:
    """The class's local name, for the log. The URI is the CALLER'S text, so anything outside a
    name's characters becomes `?`: a newline or a space in it must not forge a line or a field."""
    name = (uri.rsplit("#", 1)[-1].rsplit("/", 1)[-1] or "-") if uri else "-"
    return "".join(ch if ch.isascii() and (ch.isalnum() or ch in "_.-") else "?" for ch in name[:64])


def _empty_reason(*, identifier: Optional[str], class_uri: Optional[str], seen: int,
                  withheld: "collections.Counter",
                  declared: Optional[dict[str, list[dict[str, Any]]]] = None) -> str:
    """The first cause, in pipeline order, that explains an empty answer."""
    if identifier is not None:
        needle = identifier.strip()
        if not needle:
            return "empty_identifier"
        if class_uri is None and needle.isdigit():
            return "bare_number_unscoped"
    if class_uri is not None:
        if class_uri not in _RESOLVABLE:
            return "class_not_held"
        if not _members_of(class_uri, declared):
            return "class_has_no_members"
    if seen == 0:
        return "no_match"
    if len(withheld) == 1:
        return next(iter(withheld))
    return "withheld_mixed" if withheld else "no_match"


# The architect's ruling, 2026-11-25: a name that is not finance's, or a member not visible to
# this person, is the NORMAL case (INFO); WARNING is for faults: no identity on a call that needs
# one, and the directory unset or unreachable. `service_caller` is "no person identity on a call
# that needs one": the body names a service and no person.
_EMPTY_FAULTS = frozenset({"no_identity", "service_caller", "directory_unconfigured",
                           "directory_unreachable", "asset_unread"})


def _log_empty(event: str, *, identifier: Optional[str], class_uri: Optional[str], seen: int,
               withheld: "collections.Counter", user_email: str,
               reason: Optional[str] = None,
               declared: Optional[dict[str, list[dict[str, Any]]]] = None,
               code: Optional[str] = None) -> None:
    """One line saying why an answer came back empty (an empty answer says why, in the
    log; the architect, 2026-11-24).

    The engine's empty answer looks the same for every cause, and a verified person whose body
    `user_email` arrives empty is told the same thing as a person with no grant. The line names
    the cause and the bearer next to the body. It carries no identifier, query text, email,
    authz id, program id, instance id or dataset URN.

    The level follows the reason: WARNING when the reason is in `_EMPTY_FAULTS` (for
    `withheld_mixed`, when any withheld code is), INFO otherwise. `reason`, when given (a
    directory outage), is used instead of the derived one.
    """
    if reason is None:
        reason = _empty_reason(identifier=identifier, class_uri=class_uri, seen=seen,
                               withheld=withheld, declared=declared)
    fault = reason in _EMPTY_FAULTS or (
        reason == "withheld_mixed" and any(k in _EMPTY_FAULTS for k in withheld))
    level = logging.WARNING if fault else logging.INFO
    caller = _current_caller()
    bearer_id = ((getattr(caller, "authz_id", None) or "") if caller is not None else "").strip()
    if not bearer_id:
        bearer, verified = "none", "-"
    else:
        bearer = "svc" if bearer_id.startswith("svc:") else "user"
        verified = "true" if getattr(caller, "verified", False) else "false"
    body = (user_email or "").strip().casefold()
    if not body:
        body_caller = "empty"
    elif not bearer_id:
        body_caller = "no_bearer"
    else:
        body_caller = "matches_bearer" if body == bearer_id.casefold() else "differs_from_bearer"
    classes = [class_uri] if class_uri in _RESOLVABLE else ([] if class_uri else list(_RESOLVABLE))
    declared_n = sum(1 for r in INSTANCES if r.class_uri in classes)
    tally = ",".join(f"{k}:{withheld[k]}" for k in sorted(withheld)) or "-"
    count_name = "matched" if event == "fin.resolve_empty" else "members"
    _reason_log.log(
        level,
        "%s reason=%s class=%s %s=%d withheld=%s bearer=%s verified=%s body_caller=%s "
        "dataset_urn_set=%s declared_instances=%d%s",
        event, reason, _local_name(class_uri), count_name, seen, tally, bearer, verified,
        body_caller, "true" if asset_inputs.dataset_urn() else "false", declared_n,
        f" code={_local_name(code)}" if code else "",
    )


def _declared_versions() -> tuple[tuple[str, tuple[str, ...]], ...]:
    """(contract_id, labels) for every declared dataset row whose contract declares a version
    dimension, one per contract, by contract_id. `DECLARED` is read at call time."""
    found = {r.contract.contract_id: tuple(r.contract.versions) for r in DECLARED.values()
             if r.contract is not None and r.contract.versions}
    return tuple(sorted(found.items()))


def _declared_members(read: Callable[[str], Any], urn: str, contract: Any,
                      receipts: Optional[list[dict[str, Any]]] = None
                      ) -> dict[str, list[dict[str, Any]]]:
    """The members the contract's declarations and the asset give, by class: ONE governed read as
    the caller (`asset_inputs.read_dimension_rows`), then the pure `dimension_members`. A read that
    refuses or fails gives NO declared members and one `asset_unread` line naming the refusal's
    code (never a row value); it is never a 500."""
    try:
        with _asset_read_errors(urn):
            df = asset_inputs.read_dimension_rows(read, urn, contract=contract)
    except HTTPException as exc:
        d = exc.detail
        code = (d.get("status") or d.get("error")) if isinstance(d, dict) else None
        _log_empty("fin.asset_unread", identifier=None, class_uri=None, seen=0,
                   withheld=collections.Counter(), user_email="", reason="asset_unread",
                   code=str(code or f"http_{exc.status_code}"))
        return {}
    except Exception as exc:  # a reader fault is not a request fault
        _log_empty("fin.asset_unread", identifier=None, class_uri=None, seen=0,
                   withheld=collections.Counter(), user_email="", reason="asset_unread",
                   code=type(exc).__name__)
        return {}
    as_of = (receipts[-1].get("as_of") if receipts else None)
    return asset_inputs.dimension_members(df, urn, contract, as_of, versions=_declared_versions())


def _declared_for(caller: str) -> dict[str, list[dict[str, Any]]]:
    """`_declared_members` for one listing request: nothing when no dataset is configured (and no
    read), and an `asset_unread` line, no read, when there is no caller to read as."""
    urn = asset_inputs.dataset_urn()
    if not urn:
        return {}
    if not caller:
        _log_empty("fin.asset_unread", identifier=None, class_uri=None, seen=0,
                   withheld=collections.Counter(), user_email="", reason="asset_unread",
                   code="no_bearer")
        return {}
    receipts: list[dict[str, Any]] = []
    try:
        contract = asset_inputs.dataset_contract()
    except Exception as exc:
        _log_empty("fin.asset_unread", identifier=None, class_uri=None, seen=0,
                   withheld=collections.Counter(), user_email="", reason="asset_unread",
                   code=type(exc).__name__)
        return {}
    return _declared_members(_ticketed_reader(receipts), urn, contract, receipts)


@app.post("/resolve_instance")
def resolve_instance(req: ResolveRequest) -> dict[str, Any]:
    """Resolve a spoken finance name to an identifier in this model."""
    caller = _listing_caller(req.user_email, "resolve")
    declared = _declared_for(caller)
    members_by_class = {uri: _members_of(uri, declared) for uri in _RESOLVABLE}
    cands = [c for c in _candidates(req.identifier, req.class_uri, members_by_class)
             if c["score"] >= _RESOLVE_FLOOR]
    seen = len(cands)
    withheld: collections.Counter = collections.Counter()
    try:
        cands = _visible_to(caller, cands, withheld)
    except httpx.HTTPError as e:
        _log_empty("fin.resolve_empty", identifier=req.identifier, class_uri=req.class_uri,
                   seen=seen, withheld=withheld, user_email=req.user_email,
                   reason="directory_unreachable")
        raise HTTPException(503, f"program membership check failed: {e}") from e
    if not cands:
        _log_empty("fin.resolve_empty", identifier=req.identifier, class_uri=req.class_uri,
                   seen=seen, withheld=withheld, user_email=req.user_email, declared=declared)
    return {
        "output_uri": MESH + "InstanceResolution",
        "query": req.identifier,
        "candidates": cands,
        "provider": "engine_fin_finance",
    }


# ---------------------------------------------------------------------------
# POST /enumerate_instances — the mesh:enumerateInstances provider
# ---------------------------------------------------------------------------

class EnumerateRequest(BaseModel):
    class_uri: str
    limit: int = 8
    # Defaulted so an old-shape caller does not 422 at the roll; an empty `user_email` sees
    # nothing, so the default fails closed.
    user_email: str = ""
    entitled_domains: list[str] = Field(default_factory=list)


@app.post("/enumerate_instances")
def enumerate_instances(req: EnumerateRequest) -> dict[str, Any]:
    """List the members of a finance class, or refuse in one of two named ways.

    THREE OUTCOMES, AND TWO OF THEM ARE REFUSALS THAT MEAN DIFFERENT THINGS:

      * `members`     — here they are, and a menu is legitimate.
      * `too_many`    — the class is real and larger than a menu, WITH ITS COUNT. An ask may
                        fall back to free text on the strength of this, because a provider
                        REPORTED unboundedness.
      * `unsupported` — this provider does not hold that class. Free text here would be
                        falling back because nobody attempted enumeration, which is the case
                        the distinction exists to refuse.
    """
    caller = _listing_caller(req.user_email, "enumerate")
    if req.class_uri not in _RESOLVABLE:
        _log_empty("fin.enumerate_empty", identifier=None, class_uri=req.class_uri, seen=0,
                   withheld=collections.Counter(), user_email=req.user_email)
        return {
            "output_uri": MESH + "InstanceEnumeration",
            "class_uri": req.class_uri,
            "outcome": "unsupported",
            "reason": (
                "engine-fin holds no addressable members of this class. Classes it does "
                "enumerate: " + ", ".join(sorted(_RESOLVABLE))
            ),
            # CARRIED EMPTY, matching engine-p. A consumer doing `.get("members") or []`
            # should not have to special-case which outcome it is reading.
            "members": [],
            "provider": "engine_fin_finance",
        }
    held: list[dict[str, Any]] = []
    withheld: collections.Counter = collections.Counter()
    declared = _declared_for(caller)
    try:
        held = _members_of(req.class_uri, declared)
        members = _visible_to(caller, held, withheld)
    except httpx.HTTPError as e:
        _log_empty("fin.enumerate_empty", identifier=None, class_uri=req.class_uri,
                   seen=len(held), withheld=withheld, user_email=req.user_email,
                   reason="directory_unreachable")
        raise HTTPException(503, f"program membership check failed: {e}") from e
    if not members:
        _log_empty("fin.enumerate_empty", identifier=None, class_uri=req.class_uri,
                   seen=len(held), withheld=withheld, user_email=req.user_email,
                   declared=declared)
    if len(members) > req.limit:
        return {
            "output_uri": MESH + "InstanceEnumeration",
            "class_uri": req.class_uri,
            "outcome": "too_many",
            # THE COUNT IS THE POINT. "too many" without a number is indistinguishable from
            # "I did not look", and the ask downstream has to decide whether free text is
            # legitimate on exactly that difference. (The disposition reads `count` and
            # renders "N to choose from".)
            "count": len(members),
            # `bound`, matching engine-p's spelling rather than inventing `limit`. Nothing
            # reads it today; a second spelling for one concept is how the next reader picks
            # the wrong one.
            "bound": req.limit,
            "members": [],
            "provider": "engine_fin_finance",
        }
    return {
        "output_uri": MESH + "InstanceEnumeration",
        "class_uri": req.class_uri,
        "outcome": "members",
        "members": members,
        "count": len(members),
        "provider": "engine_fin_finance",
    }


# ---------------------------------------------------------------------------
# Mesh reads — ADR-0044's per-user path, exercised by a second consumer
# ---------------------------------------------------------------------------
#
# ENGINE F IS ADR-0044'S FIRST CONSUMER PROOF ON THE PER-USER PATH (ADR-0045 Decision 5). It
# holds NO standing credential and NO connection string of its own: when a governed dataset
# backs the model, the ticket is obtained PER REQUEST, carrying the CALLER'S identity, and
# it is the broker that mints it.
#
# THE IDENTITY IS READ OFF THE REQUEST, NEVER OFF THE PROCESS. This is the same law as
# `engine_mint`'s "identity is an argument", one plane over: a ticket minted from ambient
# process credentials would narrow rows for whoever the ENGINE is, not for whoever ASKED —
# which is the on_behalf_of laundering shape at the data plane, and it is invisible in every
# test where the two happen to be the same person.
#
# THE SEED IS THE DEFAULT AND THE ASSET IS OPT-IN. `FIN_DATASET_URN` unset means the in-process
# seed answers every measure and the engine says so on every response via `data_provenance`.
# Set, a DECLARED measure computes over rows this function reads (`_asset_state`, from
# `_declared_envelope`; docs/plans/fin-inputs-resolver.md); built-in verbs, resolve and
# enumerate stay on the seed. Either way the credential posture is the same — there is nowhere
# in this file a standing secret could be read from, so the degraded mode cannot silently
# become the privileged one.


def mesh_ticketed_read(urn: str):
    """`(LazyFrame, receipt)` of `urn`, read as THIS request's caller: the frame, and the receipt
    of the broker ticket that authorized it (`ticket_id`, `as_of`; the client builds it by
    allowlist, so it carries no credential). The answer cites it in `data_provenance` (ADR-0065:133).

    Raises rather than degrading if the caller's identity is absent: a read that cannot say
    who it is for must not be performed, because the narrowing that makes it safe is keyed on
    exactly that. `LLM_BASE_URL` degraded silently for 67 days on this fleet and cost a
    measured zero only by luck; a data read that degrades to "unscoped" costs more than an
    LLM that degrades to "unused".

    The caller is the SDK's, from the request's bearer (never the body: a `svc:` principal
    naming a user is refused, as a service holds no grant to lend). The client is built with
    the bearer and that caller and NOTHING else: no client id, no secret, so there is no rung to
    fall to but a refusal. Read through `_ticketed_reader` by `_asset_state` (only when
    `FIN_DATASET_URN` is set) and by the dataset envelopes (always: a dataset-kind row names its
    own asset); `_require_asset_grants` reads it for the refusal alone.
    """
    caller = _current_caller()
    bearer = asset_inputs.current_bearer()
    authz_id = None
    if caller is not None and bearer:
        try:
            authz_id = caller.require_authz_id()
        except PermissionError:
            authz_id = None
    if not authz_id or authz_id.startswith("svc:"):
        raise HTTPException(status_code=401, detail=(
            "a governed finance read requires the caller's identity: a user bearer token the "
            "SDK resolves to a person (not a service, and not a name in the request body); "
            "engine-fin holds no standing credential to fall back on, by design (ADR-0044, "
            "ADR-0045 Decision 5)"
        ))
    client_cls, _not_entitled, _unavailable = asset_inputs._load_client()
    client = client_cls(
        broker_url=os.environ["CENTRAL_GATEWAY_URL"],
        originator_email=authz_id,
        jwt_token=bearer,
    )
    return client.get_dataframe_with_ticket(urn)
