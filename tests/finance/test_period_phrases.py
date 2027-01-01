"""Relative period phrases, and the answer that says which periods it used (fin, 2026-12-11).

The model only PICKS a phrase from the fixed list in `policy/fin_period_phrases.yaml`; turning it into periods
is code (`period_phrases.resolve`), from the declared calendar and the reporting cut-off. A phrase not on the
list, a date phrase, and a phrase wholly after the cut-off are refused, never guessed. Every built-in that takes
a `window` states the periods it used and whether they were asked or defaulted.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_period_phrases.py
"""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from agent_fleet.finance_agent import measures, period_phrases as pp
from agent_fleet.finance_agent.fiscal_calendar import _parse
from agent_fleet.finance_agent.seed import PROGRAM_ID

REPO = Path(__file__).resolve().parents[2]
CAL = _parse(REPO / "policy" / "overlays" / "sample" / "fin_calendar" / "us_federal_fy26.yaml")
REPORTED = list(CAL.labels[:6])
SETTINGS = pp.load_settings(REPO / "policy" / "fin_period_phrases.yaml")
SEVEN = {"fin_burn_rate", "fin_eac_calculation", "fin_eac_comparison", "fin_funding_status",
         "fin_performance_indices", "fin_variance_analysis", "fin_variance_drivers"}


def _res(window, *, reported=REPORTED, settings=SETTINGS):
    return pp.resolve(window, calendar=CAL, reported=reported, settings=settings)


def _settings(tmp_path, **over):
    import dataclasses
    return dataclasses.replace(SETTINGS, **over)


def _refused(window, code, *, reported=REPORTED, settings=SETTINGS):
    with pytest.raises(pp.WindowRefused) as ei:
        _res(window, reported=reported, settings=settings)
    assert ei.value.code == code, ei.value.message
    return ei.value.message


def test_1_last_quarter_is_the_most_recent_complete_quarter_or_the_one_before_the_current(tmp_path):
    r = _res(["last quarter"])
    assert (r.periods, r.source, r.asked) == (list(CAL.labels[3:6]), "asked", ["last quarter"])
    assert "FY26-Q2" in r.note
    before = _settings(tmp_path, last_means="before_current")
    assert _res(["last quarter"], settings=before).periods == list(CAL.labels[0:3])


def test_2_this_quarter_over_a_part_reported_quarter_says_so_far():
    r = _res(["this quarter"], reported=list(CAL.labels[:7]))
    assert r.periods == ["FY26-07"]
    assert "so far" in r.note and "FY26-Q3" in r.note


def test_3_last_four_quarters_reaching_before_the_first_reported_period(tmp_path):
    r = _res(["last 4 quarters"])
    assert r.periods == REPORTED
    assert "2 of the 4 quarters asked" in r.note and "nothing is reported before FY26-01" in r.note
    strict = _settings(tmp_path, before_first_reported="refuse")
    msg = _refused(["last 4 quarters"], "window_before_first_reported", settings=strict)
    assert "2 of the 4 quarters asked" in msg


def test_4_what_is_refused():
    assert "reported only through FY26-06" in _refused(["FY26-Q3"], "window_after_cutoff")
    assert "dates are not read" in _refused(["since March"], "window_date_phrase")
    _refused(["in 2025"], "window_date_phrase")
    msg = _refused(["last fortnight"], "window_phrase_unknown")
    assert "last fortnight" in msg and "calendar" in msg


def test_5_no_window_is_every_reported_period_and_says_it_was_defaulted():
    r = _res(None)
    assert (r.periods, r.source, r.asked) == (REPORTED, "default", None)
    assert "no period was asked" in r.note


def test_6_year_to_date_half_and_a_mixture():
    assert _res(["year to date"]).periods == REPORTED
    assert _res(["FY26-H1"]).periods == REPORTED
    assert _res(["fy26-h1"]).periods == REPORTED, "labels are read without regard to case"
    assert _res(["FY26-01", "last quarter"]).periods == ["FY26-01", "FY26-04", "FY26-05", "FY26-06"]
    assert _res(["  Last   QUARTER "]).periods == ["FY26-04", "FY26-05", "FY26-06"]


def test_7_a_bad_declaration_raises_at_load(tmp_path):
    good = (REPO / "policy" / "fin_period_phrases.yaml").read_text(encoding="utf-8")

    def load(text):
        f = tmp_path / "p.yaml"
        f.write_text(text, encoding="utf-8")
        return pp.load_settings(f)

    assert load(good).last_means == "most_recent_complete"
    for bad in (good.replace("most_recent_complete", "latest"),
                good.replace("before_first_reported: partial", "before_first_reported: guess"),
                good.replace("unit: quarter, which: this", "unit: fortnight, which: this", 1),
                good.replace("which: this}", "which: next}", 1),
                good.replace('"last month":        {unit: month,   which: last, n: 1}',
                             '"last month":        {unit: month,   which: last}')):
        assert bad != good
        with pytest.raises(pp.PhrasesError):
            load(bad)


def test_the_phrase_file_path_is_read_from_the_environment(tmp_path, monkeypatch):
    f = tmp_path / "mine.yaml"
    f.write_text((REPO / "policy" / "fin_period_phrases.yaml").read_text(encoding="utf-8")
                 .replace("most_recent_complete", "before_current"), encoding="utf-8")
    monkeypatch.setenv(pp.ENV, str(f))
    assert pp.settings().last_means == "before_current"


def test_9_the_window_taking_built_ins_are_exactly_the_seven():
    from agent_fleet.finance_agent import main as engine
    derived = {fn for fn in measures.OUTPUT_URI
               if callable(getattr(measures, fn, None)) and "window" in inspect.signature(getattr(measures, fn)).parameters}
    assert derived == SEVEN == set(engine.WINDOW_VERBS)


def test_10_the_window_slot_offers_the_phrases_and_the_calendars_labels():
    from agent_fleet.finance_agent.slots import slots_for, with_live_vocabularies
    slots = with_live_vocabularies(slots_for("fin_variance_drivers"), periods=REPORTED, calendar=CAL)
    (w,) = [s for s in slots if s["name"] == "window"]
    assert "last quarter" in w["values"] and "FY26-Q2" in w["values"] and "FY26-H1" in w["values"] and "FY26" in w["values"]
    assert w["values"][:6] == REPORTED and len(w["values"]) == len(set(w["values"]))
    assert w["values"].index("FY26-Q2") < w["values"].index("last quarter")
    assert all(v in w["value_labels"] for v in w["values"])
    assert "last quarter" in w["value_labels"]["last quarter"]


# -- 8 the envelope, through the route ----------------------------------------------------------------

@pytest.fixture
def post(monkeypatch):
    from fastapi.testclient import TestClient
    from agent_fleet.finance_agent import main as fmain
    monkeypatch.setattr(fmain, "can_view_program", lambda program, caller_id, **kw: True)

    def go(params):
        with TestClient(fmain.app) as client:
            return client.post("/measure/fin_variance_drivers",
                               json={"params": {"program_id": PROGRAM_ID, **params}, "user_email": "alice@example.com"})
    return go


def test_8_no_window_is_stated_as_defaulted(post):
    r = post({})
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert body["window"] == REPORTED and body["window_source"] == "default"
    assert "window_asked" not in body and "no period was asked" in body["window_note"]


def test_8_a_phrase_is_stated_as_asked(post):
    body = post({"window": ["last quarter"]}).json()
    assert body["window"] == ["FY26-04", "FY26-05", "FY26-06"]
    assert (body["window_source"], body["window_asked"]) == ("asked", ["last quarter"])
    assert "FY26-Q2" in body["window_note"]
    assert body["rows"], "the verb was called with the resolved periods and answered"


def test_8_a_window_after_the_cutoff_is_a_422_that_names_the_refusal(post):
    r = post({"window": ["FY26-Q4"]})
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["window_refused"] == "window_after_cutoff" and d["asked"] == ["FY26-Q4"] and d["message"]


def test_8_a_verb_with_no_window_says_nothing_of_one():
    from fastapi.testclient import TestClient
    from agent_fleet.finance_agent import main as fmain
    with TestClient(fmain.app) as client:
        r = client.post("/measure/fin_calendar_periods", json={"params": {"program_id": PROGRAM_ID},
                                                              "user_email": "alice@example.com"})
    assert not any(k.startswith("window") for k in (r.json() if r.status_code == 200 else {}))


# -- the default is stated, not changed; the refusals are additive; the file is not a boot dependency ------------

def test_c_last_unit_with_no_complete_unit_yet_is_window_not_yet_complete():
    _refused(["last quarter"], "window_not_yet_complete", reported=list(CAL.labels[:2]))
    with pytest.raises(pp.WindowRefused) as ei:
        _res(["last quarter"], reported=list(CAL.labels[:2]))
    assert ei.value.message == "no quarter is complete yet: reported FY26-01 to FY26-02"


def test_c_a_complete_first_quarter_is_not_called_incomplete_when_last_means_the_one_before(tmp_path):
    """`before_current` in the calendar's first quarter: there is no earlier quarter, whether or not this one is
    complete, and the refusal says that."""
    said = _refused(["last quarter"], "window_not_yet_complete", reported=list(CAL.labels[:3]),
                    settings=_settings(tmp_path, last_means="before_current"))
    assert said == "no quarter before FY26-Q1 is in the fiscal calendar: reported FY26-01 to FY26-03"


# The phrase file is missing or broken (RULED 2026-12-12): an error at start, and the answer says a phrase was not
# applied. Never a silent fallback, never a 500, never a boot failure.

_BROKEN = "last_means: nonsense\nbefore_first_reported: partial\nphrases: {x: {unit: all, which: this}}\n"


@pytest.fixture(params=["missing_default", "missing_named", "broken_value", "broken_yaml", "broken_bytes", "empty"])
def unread(request, tmp_path, monkeypatch):
    """The engine's phrase file, missing or broken in each way; yields the path it looks at."""
    f = tmp_path / "policy" / pp.FILE_NAME
    f.parent.mkdir()
    body = {"broken_value": _BROKEN.encode(), "broken_yaml": b"phrases: [", "broken_bytes": b"\xff\xfe\x00bad",
            "empty": b""}.get(request.param)
    if body is not None:
        f.write_bytes(body)
    if request.param == "missing_default":
        monkeypatch.delenv(pp.ENV, raising=False)
        monkeypatch.setattr(pp, "_default_path", lambda: f)
    else:
        monkeypatch.setenv(pp.ENV, str(f))
    monkeypatch.setattr(pp, "_cache", {})
    return f


def _account_text(response, refused_slots=()):
    """The sentence the supervisor puts on the answer for this engine reply, through the code it runs."""
    from iagent_pure.answer_account import account_entry, account_from_results, render_account
    body = response.json()
    res = {"sub_query": "q", "expert_response": body["detail"] if response.status_code == 422 else body}
    return render_account(account_from_results([{**res, "account": account_entry(res, list(refused_slots))}]))


def test_e_without_a_readable_phrase_file_only_exact_labels_and_the_default_read(unread):
    got = pp.settings()
    assert got.declared is False and str(unread) in got.problem
    for asked in (["last quarter"], ["FY26-Q1"], ["since March"]):
        with pytest.raises(pp.WindowRefused) as ei:
            _res(asked, settings=got)
        assert (ei.value.code, ei.value.message) == ("window_phrase_unknown", pp.PHRASES_UNREAD)
    assert _res(["FY26-02"], settings=got).periods == ["FY26-02"]
    from agent_fleet.finance_agent.slots import with_live_vocabularies
    slot = [r for r in with_live_vocabularies([{"name": "window", "kind": "spoken-optional"}],
                                              periods=list(CAL.labels), calendar=CAL)][0]
    assert slot["values"] == list(CAL.labels)


def test_e_an_unreadable_phrase_file_is_an_error_at_start_and_the_engine_still_starts(unread, caplog):
    from fastapi.testclient import TestClient
    from agent_fleet.finance_agent import main as fmain
    with caplog.at_level("INFO"), TestClient(fmain.app) as client:
        assert client.get("/health").status_code == 200
    said = [r for r in caplog.records if "fin.period_phrases_unread" in r.getMessage()]
    assert [r.levelname for r in said] == ["ERROR"] and str(unread) in said[0].getMessage()


def test_e_a_readable_phrase_file_logs_no_error_at_start(caplog, monkeypatch):
    from fastapi.testclient import TestClient
    from agent_fleet.finance_agent import main as fmain
    monkeypatch.setattr(pp, "_cache", {})
    with caplog.at_level("INFO"), TestClient(fmain.app):
        pass
    assert not [r for r in caplog.records if "fin.period_phrases_unread" in r.getMessage()]


def test_e_a_phrase_that_reaches_the_engine_unread_is_said_not_applied(unread, post):
    r = post({"window": ["last quarter"]})
    assert r.status_code == 422, r.text[:300]
    assert r.json()["detail"]["message"] == pp.PHRASES_UNREAD
    assert _account_text(r) == f'"last quarter" was not applied: {pp.PHRASES_UNREAD}.'
    assert str(unread) not in r.text, "the file's path is the log's, never the answer's"


def test_e_a_phrase_lost_before_the_engine_is_still_said_not_applied(unread, post):
    """The slot offers no phrase now, so the model may drop "last quarter" and the dropped-phrase check, which reads
    the slot's own list, cannot see it. The engine gets no window: the answer must not read as if none was asked."""
    r = post({})
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert (body["window"], body["window_source"]) == (REPORTED, "default")
    assert body["window_phrases_unread"] == pp.PHRASES_UNREAD_DEFAULT
    assert "no period was asked" not in body["window_note"] and pp.PHRASES_UNREAD_DEFAULT in body["window_note"]
    assert _account_text(r) == f"This covers FY26-01 to FY26-06. {pp.PHRASES_UNREAD_DEFAULT}."
    assert str(unread) not in r.text
    # the phrase WAS caught upstream: it is named once, and the general sentence is not added to it
    fell = {"name": "window", "reason": "not_on_list", "spoken": "last quarter", "stage": "extraction"}
    assert _account_text(r, [fell]) == 'This covers FY26-01 to FY26-06; "last quarter" was not applied.'


def test_e_only_the_unread_phrases_code_gets_the_new_sentence():
    """Another window condition with no spoken words, span and detail included, still reads as it did."""
    from iagent_pure.answer_account import make_condition, render_account
    other = make_condition("window", None, "not_applied", "refused", periods=["FY26-01", "FY26-02"],
                           detail="Words.", code="window_after_cutoff")
    assert render_account({"asks": [], "shown": None, "conditions": [other]}) == (
        "This covers FY26-01 to FY26-02; the window was not applied.")


def test_e_an_exact_period_answers_as_before_while_phrases_are_unread(unread, post):
    r = post({"window": ["FY26-02"]})
    assert r.status_code == 200, r.text[:300]
    assert (r.json()["window"], r.json()["window_source"]) == (["FY26-02"], "asked")
    assert "window_phrases_unread" not in r.json() and _account_text(r) == "Periods asked: FY26-02."


def test_e_with_a_readable_file_the_default_says_nothing_of_unread_phrases(post):
    r = post({})
    assert "window_phrases_unread" not in r.json()
    assert _account_text(r) == "No period was asked: every reported period, FY26-01 to FY26-06."


def test_e_the_start_error_is_printed_with_no_logging_configured(tmp_path):
    """engine-fin configures no logging, so this runs a bare process: a line only caplog sees is no log."""
    import os, subprocess, sys
    bad = tmp_path / "bad.yaml"
    bad.write_text(_BROKEN)
    env = {k: v for k, v in os.environ.items() if k != "MESH_REGISTER_ON_STARTUP"}
    code = ("from fastapi.testclient import TestClient\nfrom agent_fleet.finance_agent.main import app\n"
            "with TestClient(app):\n    pass\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO, env={**env, pp.ENV: str(bad)},
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-400:]
    assert "fin.period_phrases_unread" in done.stderr and "last_means is 'nonsense'" in done.stderr


def test_e_the_image_carries_the_phrase_file_where_the_loader_looks():
    lines = [ln.strip() for ln in (REPO / ".github" / "docker" / "Dockerfile.agent").read_text(
        encoding="utf-8").splitlines()]
    assert "COPY policy/fin_period_phrases.yaml /app/policy/fin_period_phrases.yaml" in lines


def test_e_the_flattened_loader_finds_the_file_at_app(tmp_path, monkeypatch):
    import importlib.util, sys
    app = tmp_path / "app"
    (app / "policy").mkdir(parents=True)
    (app / "policy" / pp.FILE_NAME).write_bytes((REPO / "policy" / pp.FILE_NAME).read_bytes())
    src = Path(pp.__file__)
    (app / src.name).write_bytes(src.read_bytes())
    unique = "_flat_image_period_phrases"
    spec = importlib.util.spec_from_file_location(unique, app / src.name)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, unique, module)
    spec.loader.exec_module(module)
    assert module._default_path() == (app / "policy" / pp.FILE_NAME).resolve()


def test_a_the_default_calls_the_verb_as_before_and_an_exact_label_reads_as_before(post):
    base = post({"window": ["FY26-01", "FY26-02"]})
    assert base.status_code == 200, base.text[:300]
    b = base.json()
    assert (b["window"], b["window_source"], b["window_asked"]) == (["FY26-01", "FY26-02"], "asked",
                                                                    ["FY26-01", "FY26-02"])
    assert {r["period"] for r in b["rows"] if "period" in r} <= {"FY26-01", "FY26-02"}


def test_b_an_unknown_exact_label_keeps_the_old_key_and_adds_the_new_ones(post):
    r = post({"window": ["NO-SUCH-PERIOD"]})
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["not_in_model"] == "unknown fiscal period(s): 'NO-SUCH-PERIOD'"
    assert d["window_refused"] == "window_phrase_unknown" and d["asked"] == ["NO-SUCH-PERIOD"] and d["message"]


# -- a month inside the span with no data (fin, 2026-12-14) ------------------------------------------------

def test_f_name_empty_names_a_gap_month_and_keeps_the_periods_it_was_computed_over():
    held = set(REPORTED) - {"FY26-03"}
    r = pp.name_empty(_res(["last 6 periods"]), held, CAL.order)
    assert r.periods == REPORTED and r.empty == ("FY26-03",)
    assert r.note == "last 6 periods = FY26-01 to FY26-06; nothing is reported for FY26-03"
    two = pp.name_empty(_res(["last 6 periods"]), set(REPORTED) - {"FY26-02", "FY26-03", "FY26-05"}, CAL.order)
    assert two.note.endswith("; nothing is reported for FY26-02 to FY26-03, FY26-05")


def test_f_name_empty_is_the_same_object_when_no_month_is_empty():
    r = _res(["last 6 periods"])
    assert pp.name_empty(r, set(REPORTED), CAL.order) is r
    assert r.empty == ()


def test_f_name_empty_keeps_the_unread_phrases_sentence_last():
    import dataclasses
    unread = dataclasses.replace(SETTINGS, declared=False)
    d = pp.default(REPORTED, calendar=CAL, settings=unread)
    r = pp.name_empty(d, set(REPORTED) - {"FY26-03"}, CAL.order)
    assert r.note == ("every reported period, FY26-01 to FY26-06; nothing is reported for FY26-03. "
                      + pp.PHRASES_UNREAD_DEFAULT)
    assert r.phrases_unread == pp.PHRASES_UNREAD_DEFAULT and r.empty == ("FY26-03",)


def test_f_an_exact_window_names_a_gap_month_among_the_missing():
    r = pp.exact(["FY26-02", "FY26-03", "FY26-04"], ["FY26-02", "FY26-03", "FY26-04"], missing=["FY26-03"])
    assert r.periods == ["FY26-02", "FY26-04"] and r.note.endswith("; nothing is reported for FY26-03")
