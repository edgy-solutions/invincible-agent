"""Every output class a safety verb names has an output row, and no safety row is orphaned.

The loader checks a row's own shape and that its file is named for its class. It cannot know which
classes the safety verbs output, so deleting a safety row file, or misspelling its `output:` and
its file name together, passes the loader. This seal derives the population from `VERBS`, never
from a typed list, and mirrors `tests/finance/test_output_rows.py` for the finance rows.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from agent_fleet.safety_agent import main as safety_main
from agent_fleet.utils import output_rows as orows

SHIPPED = Path(__file__).resolve().parents[2] / "policy" / "outputs"


def _verb_outputs() -> set[str]:
    return {v["output_uri"] for v in safety_main.VERBS if v["output_uri"].startswith(safety_main.SAFETY)}


def _safety_rows(directory: Path) -> set[str]:
    return {uri for uri in orows.load_output_rows(directory) if uri.startswith(safety_main.SAFETY)}


def test_the_safety_rows_are_exactly_the_classes_the_safety_verbs_output():
    assert _verb_outputs(), "no safety verb names an output class; the seal would pass vacuously"
    assert _safety_rows(SHIPPED) == _verb_outputs()


@pytest.mark.parametrize("uri", sorted(_verb_outputs()))
def test_removing_a_safety_row_file_leaves_exactly_that_class_without_a_row(uri, tmp_path):
    copy = tmp_path / "outputs"
    shutil.copytree(SHIPPED, copy)
    (copy / f"{uri.split('#')[1]}.yaml").unlink()
    assert _verb_outputs() - _safety_rows(copy) == {uri}


# ── Section 2: the rows say what the verbs EMIT ─────────────────────────────────────────────
# Section 1 holds the rows to the classes the verbs name. A row can still name the right class and
# describe the wrong record: a measure key the verb never emits, a grain name that is not a field of
# its records, a unit the verb states differently, a calendar its periods do not follow. Each test
# below calls the verb on the seed and reads the row against what came back.
from decimal import Decimal  # noqa: E402

from agent_fleet.safety_agent import entities, measures  # noqa: E402

from . import _program_filter as pf  # noqa: E402


@pytest.fixture(autouse=True)
def _caller(monkeypatch):
    # The failure verbs filter by program and refuse with no resolved caller.
    pf.install(monkeypatch, caller=pf.ALICE, members=pf.ALL_PROGRAMS)


def _numeric(v) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


# What each verb is asked of on the seed: the keyword and the seed ids to try, all read from the
# seed. The first id the verb answers with records is the one used.
_ASKED = {
    "find_orphaned_hazards": (None, [None]),
    "assess_deferral_risk": ("work_order_id", [w.work_order_id for w in entities.WORK_ORDERS]),
    "draft_risk_assessment": ("hazard_id", [h.hazard_id for h in entities.HAZARDS]),
    "what_failed_on_this_part": ("part_number", [s.part_number for s in entities.SAFETY_ITEMS]),
    "failure_trend_for_this_platform_by_month": ("platform_id", list(entities.PLATFORM_IDS)),
}


def _records(result) -> list:
    """The records a verb emitted: its `rows`, or the one flat dict a one-record verb returns."""
    if "rows" in result:
        return list(result["rows"])
    return [] if result.get("refused") else [result]


def _emitted(fn: str):
    kw, ids = _ASKED[fn]
    for i in ids:
        result = getattr(measures, fn)(**({} if kw is None else {kw: i}))
        if _records(result):
            return result
    raise AssertionError(f"{fn} emitted no record for any seed id; the seal would pass vacuously")


def _verbs_by_output():
    """(output_uri, fn) for every safety verb, from VERBS; `_ASKED` must cover every fn."""
    pairs = sorted({(v["output_uri"], v["fn"]) for v in safety_main.VERBS
                    if v["output_uri"].startswith(safety_main.SAFETY)})
    assert {fn for _, fn in pairs} == set(_ASKED), "a safety verb is not asked of the seed"
    return pairs


_PAIRS = _verbs_by_output()


def _row(uri):
    return orows.load_output_rows(SHIPPED)[uri]


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_every_measure_key_is_a_number_in_every_record_the_verb_emits(uri, fn):
    records = _records(_emitted(fn))
    assert records, fn
    measures_ = _row(uri).measures
    if not measures_:
        # A one-record output with no measures: the minimum is that the verb answered with a record
        # and did not refuse; there is no measure key to find in it.
        assert len(records) == 1 and not records[0].get("refused")
        return
    for key in measures_:
        bad = [r for r in records if not _numeric(r.get(key))]
        assert not bad, f"{fn} emits records where `{key}` is not a number: {bad[:1]}"


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_every_grain_name_is_a_field_of_every_record_the_verb_emits(uri, fn):
    records = _records(_emitted(fn))
    assert records, fn
    grain = _row(uri).grain
    if not grain:
        # One record, no grain name to find: it is exactly one record, not a list of them.
        assert len(records) == 1 and "rows" not in _emitted(fn)
        return
    for name in grain:
        bad = [r for r in records if name not in r]
        assert not bad, f"{fn} emits records without the grain field `{name}`: {sorted(bad[0])}"


def _stated_unit(fn: str, result: dict, key: str):
    if "series" in result:
        return {s["key"]: s["unit"] for s in result["series"]}.get(key)
    return result.get("value_unit")


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_every_measure_unit_is_the_unit_the_verb_states(uri, fn):
    result = _emitted(fn)
    assert _records(result), fn
    for key, spec in _row(uri).measures.items():
        stated = _stated_unit(fn, result, key)
        assert stated is not None, f"{fn} states no unit for `{key}`"
        assert spec.unit == stated, f"{uri} `{key}`: row says {spec.get('unit')!r}, verb says {stated!r}"


@pytest.mark.parametrize("uri,fn", _PAIRS)
def test_a_monthly_row_gets_year_month_periods(uri, fn):
    period = _row(uri).period
    if period is None:
        return  # an undated output has no period to format
    assert period.calendar == "gregorian_month", "a new calendar needs its own format check"
    records = _records(_emitted(fn))
    assert records, fn
    bad = [r["period"] for r in records if not re.fullmatch(r"\d{4}-\d{2}", str(r.get("period")))]
    assert not bad, f"{fn} emits periods that are not YYYY-MM: {bad}"
