"""THE FINANCE ACTIONS ARE NARROWED IN CODE BEFORE THE MODEL PICKS ONE - OFF BY DEFAULT.

`agent_fleet/ontology_service/action_narrowing.py` shortens the finance part of the
ClassifyPredicate enum from what the actions declare (their synonyms and "OWNS the phrasings"),
then adds every linked neighbour, both ways. The architect accepted the page on 2026-12-28 with
rev-d's six corrections; rev-d's seal is what this file holds:

  * REWORDINGS THAT USE NO DECLARED PHRASE keep the right action offered. Each case first asserts
    that it hits no declared phrase, so the case cannot quietly become a phrase case.
  * AN EMPTY OR OVERSIZED RESULT GIVES THE FULL LIST (and so does one lone survivor without a link).
  * NARROWING NEVER DISPATCHES: the module imports nothing that can, it returns a subset of the
    very rows it was given, and the endpoint still asks the model exactly once.

Plus the corrections that have a fact to pin: "VAC" belongs to finVarianceAtCompletion alone (4),
every finance action has a neighbour (5), and the ask (2).

The real-registration cases read the finance engine's `_registration_calls()` in a CHILD process
(the overlay env `sandbox_environment` sets must not leak into this one), as the sandbox offers
them. No model call, no network.

Run: .venv/Scripts/python.exe -m pytest tests/routing/test_finance_actions_are_narrowed_before_the_model.py -q
"""
from __future__ import annotations

import ast
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agent_fleet.ontology_service import action_narrowing as n  # noqa: E402

MODULE = _REPO / "agent_fleet" / "ontology_service" / "action_narrowing.py"

#: Writes the offered finance rows, as the Predicate store holds them, to argv[2].
_ROWS_CHILD = r'''
import json, sys
from pathlib import Path
repo = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(repo), str(repo / "scripts")]
from offered_palette import sandbox_environment
sandbox_environment(repo)
import yaml
from agent_fleet.finance_agent import main as e
rows, seen = [], set()
for c in e._registration_calls():
    if not c.get("offered", True) or c["verb"] in seen:
        continue
    seen.add(c["verb"])
    rows.append(dict(verb_iri=c["verb"], description=c["description"] or "",
                     verb_synonyms=list(c.get("verb_synonyms") or []),
                     domains=list(c["domains"]), input_uri=c["input_uri"]))
g = yaml.safe_load((repo / "policy/graphs/fin_program_brief.yaml").read_text(encoding="utf-8"))
rows.append(dict(verb_iri=g["verb"], description=g.get("description") or "",
                 verb_synonyms=list(g.get("synonyms") or g.get("verb_synonyms") or []),
                 domains=list(g.get("domains") or []), input_uri=g.get("input_uri") or ""))
Path(sys.argv[2]).write_text(json.dumps(rows), encoding="utf-8")
'''

#: Two rows from outside the finance domain, always offered whatever the narrowing keeps.
OTHER = [dict(verb_iri="mesh:seedCanvas", domains=["PLANNING"], description="", verb_synonyms=[]),
         dict(verb_iri="mesh:explain", domains=[], description="", verb_synonyms=[])]


@pytest.fixture(autouse=True)
def _default_env(monkeypatch):
    monkeypatch.delenv(n.FLAG_ENV, raising=False)
    monkeypatch.delenv(n.FILE_ENV, raising=False)


@pytest.fixture(scope="module")
def finance(tmp_path_factory):
    out = tmp_path_factory.mktemp("rows") / "rows.json"
    r = subprocess.run([sys.executable, "-I", "-c", _ROWS_CHILD, str(_REPO), str(out)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    rows = json.loads(out.read_text(encoding="utf-8"))
    assert len(rows) >= 20, f"the finance palette shrank to {len(rows)}: re-read the counts below"
    return rows


def _names(rows):
    return {n.local_name(r["verb_iri"]) for r in rows}


def _hits(query, rows):
    q = n.norm(query)
    return sorted((n.local_name(r["verb_iri"]), p) for r in rows for p in n.phrases(r) if f" {p} " in q)


# ---------------------------------------------------------------------------------------------
# Off by default
# ---------------------------------------------------------------------------------------------
def test_narrowing_is_off_unless_the_flag_is_set(monkeypatch):
    assert n.enabled() is False
    for off in ("", "0", "false", "off", "no"):
        monkeypatch.setenv(n.FLAG_ENV, off)
        assert n.enabled() is False, off
    for on in ("1", "true", "ON", "yes"):
        monkeypatch.setenv(n.FLAG_ENV, on)
        assert n.enabled() is True, on


# ---------------------------------------------------------------------------------------------
# The four lists are read from policy/predicate_narrowing.yaml (the architect, 2027-01-01)
# ---------------------------------------------------------------------------------------------
SHIPPED = _REPO / "policy" / n.FILE_NAME


def _config_file(tmp_path, monkeypatch, edit):
    """A copy of the shipped file with `edit` applied to its mapping, named by FILE_ENV."""
    raw = yaml.safe_load(SHIPPED.read_text(encoding="utf-8"))
    edit(raw)
    path = tmp_path / n.FILE_NAME
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    monkeypatch.setenv(n.FILE_ENV, str(path))
    return path


def test_the_shipped_file_is_the_one_read_and_narrows_only_program_finance():
    assert n._default_path() == SHIPPED.resolve()
    cfg = n.load_config()
    assert cfg.domains == frozenset({"PROGRAM_FINANCE"})
    assert cfg.never_narrows_alone == frozenset({"finCalendarPeriods"})
    assert len(cfg.neighbours) == 5 and {"on", "the", "which"} <= cfg.stop_words


def test_the_image_carries_the_file_where_the_module_looks_for_it():
    """In the image the module is /app/action_narrowing.py, so the walk up ends at /app/policy/."""
    dockerfile = (_REPO / ".github" / "docker" / "Dockerfile.agent").read_text(encoding="utf-8")
    assert f"COPY policy/{n.FILE_NAME} /app/policy/{n.FILE_NAME}" in dockerfile.splitlines()


_PLAIN = "what is the burn rate"


def test_a_missing_file_narrows_nothing_and_says_so_once(finance, monkeypatch, tmp_path, caplog):
    assert n.narrow(_PLAIN, finance + OTHER, subject_resolved=True).reason == "phrase"  # control
    monkeypatch.setenv(n.FILE_ENV, str(tmp_path / "absent.yaml"))
    with caplog.at_level(logging.WARNING, logger=n.__name__):
        got = n.narrow(_PLAIN, finance + OTHER, subject_resolved=True)
    assert (got.reason, got.kept, got.offered) == ("no_config", (), finance + OTHER)
    lines = [r.getMessage() for r in caplog.records if r.name == n.__name__]
    assert len(lines) == 1 and "absent.yaml" in lines[0], lines
    assert "cannot be read" not in lines[0], lines  # the error's own text stays out of the line


@pytest.mark.parametrize("edit, says", [
    (lambda r: r.update(extra=1), "expected"),
    (lambda r: r.pop("neighbours"), "expected"),
    (lambda r: r.update(domains=[]), "at least one domain"),
    (lambda r: r.update(stop_words=["a", "on"]), "one string"),
    (lambda r: r.update(stop_words="a On"), "lowercase"),
    (lambda r: r["neighbours"][0].update(pair=["finEacCalculation"]), "pair of two"),
    (lambda r: r["neighbours"][0].update(pair=["finEacCalculation", "finEacCalculation"]), "pair of two"),
    (lambda r: r["neighbours"][0].pop("why"), "pair of two"),
    (lambda r: r["never_narrows_alone"][0].pop("why"), "an action and a why"),
    (lambda r: r.update(never_narrows_alone=["finCalendarPeriods"]), "an action and a why"),
], ids=["unknown-key", "missing-key", "no-domain", "stop-list", "stop-case", "pair-of-one",
        "pair-twice", "pair-no-why", "alone-no-why", "alone-bare"])
def test_an_invalid_file_is_refused_by_name_and_narrows_nothing(finance, monkeypatch, tmp_path, edit, says):
    path = _config_file(tmp_path, monkeypatch, edit)
    with pytest.raises(n.ConfigError, match=says) as exc:
        n.load_config()
    assert str(path) in str(exc.value)
    assert n.narrow(_PLAIN, finance + OTHER, subject_resolved=True).reason == "no_config"


_GOOD_ALONE = "never_narrows_alone:\n  - action: finCalendarPeriods\n    why: said in passing\n"


@pytest.mark.parametrize("text", [
    "domains: [PROGRAM_FINANCE\n",
    "",
    _GOOD_ALONE.replace("why: said in passing", "why: 2026-02-30"),
], ids=["broken-yaml", "empty", "impossible-date"])
def test_a_file_that_is_not_a_readable_mapping_is_refused_by_name_and_narrows_nothing(
        finance, monkeypatch, tmp_path, text):
    """rev-d (2027-01-01): the ten files above are all well-formed mappings. PyYAML raises a plain
    ValueError on an impossible date, which must give the full list, not fail the question."""
    path = tmp_path / n.FILE_NAME
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv(n.FILE_ENV, str(path))
    with pytest.raises(n.ConfigError) as exc:
        n.load_config()
    assert str(path) in str(exc.value)
    assert n.narrow(_PLAIN, finance + OTHER, subject_resolved=True).reason == "no_config"


def test_the_files_domains_decide_which_actions_are_narrowed(finance, monkeypatch, tmp_path):
    """Another domain in the file leaves the finance actions alone: nothing to narrow, all offered."""
    _config_file(tmp_path, monkeypatch, lambda r: None)
    assert n.narrow(_PLAIN, finance + OTHER, subject_resolved=True).reason == "phrase"  # control
    _config_file(tmp_path, monkeypatch, lambda r: r.update(domains=["SOME_OTHER_DOMAIN"]))
    got = n.narrow(_PLAIN, finance + OTHER, subject_resolved=True)
    assert (got.reason, got.kept, got.offered) == ("nothing_to_narrow", (), finance + OTHER)


def test_an_edit_to_the_file_is_read_without_a_restart(monkeypatch, tmp_path):
    path = _config_file(tmp_path, monkeypatch, lambda r: None)
    assert n.load_config().never_narrows_alone == frozenset({"finCalendarPeriods"})
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["never_narrows_alone"] = []
    before = path.stat().st_mtime_ns
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    os.utime(path, ns=(before + 10**9, before + 10**9))  # a later mtime, whatever the clock's grain
    assert n.load_config().never_narrows_alone == frozenset()


def test_CONTROL_an_unedited_copy_of_the_file_is_accepted(finance, monkeypatch, tmp_path):
    _config_file(tmp_path, monkeypatch, lambda r: None)
    assert n.load_config() == n.load_config(SHIPPED)
    assert n.narrow(_PLAIN, finance + OTHER, subject_resolved=True).reason == "phrase"


# ---------------------------------------------------------------------------------------------
# The corrections that are facts about the registrations
# ---------------------------------------------------------------------------------------------
def test_VAC_belongs_to_finVarianceAtCompletion_alone(finance):
    """(4) Both "vac" and "variance at completion" left finEacCalculation's synonyms."""
    for phrase in ("vac", "variance at completion"):
        owners = sorted(n.local_name(r["verb_iri"]) for r in finance if phrase in n.phrases(r))
        assert owners == ["finVarianceAtCompletion"], (phrase, owners)


def test_every_finance_action_has_a_neighbour(finance):
    """(5) and (1): with links read both ways plus the declared pairs, none stands alone."""
    linked = n.links(finance, n.load_config().neighbours)
    assert sorted(v for v, s in linked.items() if not s) == []


def test_every_declared_pair_names_two_registered_actions(finance):
    names = _names(finance)
    for pair in n.load_config().neighbours:
        assert pair <= names, f"a declared neighbour is no longer registered: {sorted(pair - names)}"


def test_CONTROL_the_four_declared_actions_had_no_link_of_their_own(finance):
    """Without the declared pairs exactly these four are unlinked: the declaration links them."""
    unlinked = {v for v, s in n.links(finance).items() if not s}
    assert unlinked == {"finEacTrend", "finEarnedValueCumulative", "finFlowEacVariance",
                        "finVarianceCandidates"}


# ---------------------------------------------------------------------------------------------
# perf's questions on the real registrations: what is kept
# ---------------------------------------------------------------------------------------------
KEPT = {
    "show me CPI and SPI for NP-MERIDIAN":
        {"finBurnRate", "finEarnedValueCumulative", "finPerformanceIndices",
         "finToCompletePerformanceIndex"},
    "what is the funding status on NP-MERIDIAN":
        {"finBurnRate", "finEacCalculation", "finFundingStatus", "finProgramBrief"},
    "show the to-complete performance index for NP-MERIDIAN":
        {"finEacCalculation", "finPerformanceIndices", "finToCompletePerformanceIndex"},
    "show the EAC trend for NP-MERIDIAN": {"finEacCalculation", "finEacTrend"},
    "what is the VAC on NP-MERIDIAN":
        {"finEacCalculation", "finFlowEacVariance", "finVarianceAnalysis", "finVarianceAtCompletion"},
}


@pytest.mark.parametrize("query", sorted(KEPT))
def test_a_declared_phrase_keeps_its_owner_and_the_owners_neighbours(finance, query):
    got = n.narrow(query, finance + OTHER, subject_resolved=True)
    assert got.reason == "phrase"
    assert set(got.kept) == KEPT[query]
    # The rows outside the domain are always offered, and nothing else is.
    assert _names(got.offered) == KEPT[query] | {"seedCanvas", "explain"}


# ---------------------------------------------------------------------------------------------
# rev-d's seal (i): rewordings that use NO declared phrase keep the right action offered
# ---------------------------------------------------------------------------------------------
REWORDINGS = {
    "finBurnRate": "how quickly is NP-MERIDIAN using up its money",
    "finFundingStatus": "is there enough authorized money left for NP-MERIDIAN",
    "finPerformanceIndices": "how efficient has NP-MERIDIAN been with its budget",
    "finEacCalculation": "what will NP-MERIDIAN end up costing in total",
    "finProgramBrief": "give me a quick overview of NP-MERIDIAN",
    "finVarianceCandidates": "which of the NP-MERIDIAN variances are largest",
    "finVarianceDrivers": "which accounts explain the overrun on NP-MERIDIAN",
    "finEacTrend": "has the reported finish estimate for NP-MERIDIAN moved month to month",
}


@pytest.mark.parametrize("action", sorted(REWORDINGS))
def test_a_rewording_with_no_declared_phrase_keeps_the_right_action(finance, action):
    query = REWORDINGS[action]
    assert action in _names(finance)
    assert _hits(query, finance) == [], "precondition: this case must use no declared phrase"
    got = n.narrow(query, finance + OTHER, subject_resolved=True)
    assert action in _names(got.offered)
    # No phrase, no cut: the whole list goes to the model, as it does with the flag off.
    assert got.reason == "nothing_found" and got.offered == finance + OTHER


# ---------------------------------------------------------------------------------------------
# rev-d's seal (ii): an empty or oversized result gives the full list
# ---------------------------------------------------------------------------------------------
def _fin(verb, *, syn=(), desc="", input_uri="fin:Program"):
    return dict(verb_iri=f"mesh:{verb}", domains=["PROGRAM_FINANCE"], verb_synonyms=list(syn),
                description=desc, input_uri=input_uri)


def test_an_empty_result_gives_the_full_list():
    rows = [_fin("finA", syn=["burn rate"], desc="see finB"), _fin("finB")] + OTHER
    got = n.narrow("what is the weather", rows, subject_resolved=True)
    assert (got.reason, got.kept, got.offered) == ("nothing_found", (), rows)


def test_an_oversized_result_gives_the_full_list():
    rows = [_fin(f"finV{i}", syn=["variance"]) for i in range(n.MAX_KEPT + 1)] + OTHER
    got = n.narrow("show me the variance", rows, subject_resolved=True)
    assert (got.reason, got.kept, got.offered) == ("too_many", (), rows)


def test_CONTROL_at_the_bound_the_list_is_narrowed():
    rows = [_fin(f"finV{i}", syn=["variance"]) for i in range(n.MAX_KEPT)] + [_fin("finOther")] + OTHER
    got = n.narrow("show me the variance", rows, subject_resolved=True)
    assert got.reason == "phrase" and len(got.kept) == n.MAX_KEPT
    assert "finOther" not in _names(got.offered)


def test_one_lone_survivor_with_no_link_gives_the_full_list():
    """(3) One kept and linked to nothing counts as nothing found."""
    rows = [_fin("finA", syn=["burn rate"]), _fin("finB")] + OTHER
    got = n.narrow("what is the burn rate", rows, subject_resolved=True)
    assert (got.reason, got.kept, got.offered) == ("lone_without_link", (), rows)


def test_CONTROL_one_survivor_WITH_a_link_in_either_direction_is_narrowed():
    for rows in ([_fin("finA", syn=["burn rate"], desc="NOT runway - that is finB"), _fin("finB"), _fin("finC")],
                 [_fin("finA", syn=["burn rate"]), _fin("finB", desc="NOT spend rate - that is finA"), _fin("finC")]):
        got = n.narrow("what is the burn rate", rows, subject_resolved=True)
        assert got.reason == "phrase" and set(got.kept) == {"finA", "finB"}, rows


def test_a_calendar_phrase_alone_gives_the_full_list():
    """rev-d: a calendar phrase is said in passing and is no part's match, so alone it decides nothing."""
    rows = [_fin("finCalendarPeriods", syn=["which period"], desc="see finB"), _fin("finB"),
            _fin("finBurn", syn=["burn rate"], desc="see finB")] + OTHER
    got = n.narrow("which period had the most", rows, subject_resolved=True)
    assert (got.reason, got.kept, got.offered) == ("unmatched_part", (), rows)
    # A second part that names only a calendar phrase counts as unmatched too.
    got = n.narrow("what is the burn rate and which period had the most", rows, subject_resolved=True)
    assert (got.reason, got.kept, got.offered) == ("unmatched_part", (), rows)
    # Control: beside another action's phrase, the calendar phrase narrows as any phrase does.
    got = n.narrow("which period had the highest burn rate", rows, subject_resolved=True)
    assert got.reason == "phrase" and "finBurn" in got.kept


def test_no_other_actions_phrase_sits_inside_a_calendar_phrase(finance):
    """What lets the part check stand in for a whole-question calendar check: were another action's
    phrase inside a calendar phrase, longest match would keep the calendar action alone while the
    part still counted as matched."""
    never = n.load_config().never_narrows_alone
    alone = {p for r in finance if n.local_name(r["verb_iri"]) in never for p in n.phrases(r)}
    assert alone, "never_narrows_alone names no registered action"
    inside = sorted((n.local_name(r["verb_iri"]), p, c) for r in finance
                    if n.local_name(r["verb_iri"]) not in never
                    for p in n.phrases(r) for c in alone if f" {p} " in f" {c} ")
    assert inside == [], inside


def test_CONTROL_a_phrase_inside_a_calendar_phrase_would_let_the_calendar_action_narrow_alone():
    rows = [_fin("finCalendarPeriods", syn=["status period"], desc="see finB"), _fin("finB"),
            _fin("finFunding", syn=["status"], desc="see finB")] + OTHER
    got = n.narrow("what is the status period", rows, subject_resolved=True)
    assert got.reason == "phrase" and "finCalendarPeriods" in got.kept and "finFunding" not in got.kept


def test_a_part_that_matches_no_phrase_gives_the_full_list():
    """rev-d: a part with words outside STOP_WORDS and no matched phrase asks for something unnamed."""
    rows = [_fin("finA", syn=["burn rate"], desc="see finB"), _fin("finB"),
            _fin("finC", syn=["funding status"], desc="see finB")] + OTHER
    for q in ("what is the burn rate and the runway", "what is the burn rate, the runway",
              "what is the burn rate; the runway", "what is the burn rate? the runway"):
        got = n.narrow(q, rows, subject_resolved=True)
        assert (got.reason, got.kept, got.offered) == ("unmatched_part", (), rows), q
    # Controls: every part matched, or the other part is only stop words, and it narrows.
    for q in ("what is the burn rate and the funding status", "what is the burn rate, please",
              "what is the burn rate for the program and for us"):
        assert n.narrow(q, rows, subject_resolved=True).reason == "phrase", q


def test_the_bare_variance_question_gives_the_full_list(finance):
    """"show me the variance" names no declared phrase of the real palette: full list, no ask."""
    got = n.narrow("show me the variance", finance + OTHER, subject_resolved=False)
    assert got.reason == "nothing_found" and got.offered == finance + OTHER
    assert got.ask_subject is False


def test_the_longest_match_wins():
    """"eac" sits inside "eac trend": only the longer phrase's owner (and its neighbour) is kept."""
    rows = [_fin("finEac", syn=["eac"], desc="see finC"), _fin("finTrend", syn=["eac trend"], desc="see finX"),
            _fin("finX"), _fin("finC")]
    assert set(n.narrow("show the eac trend", rows, subject_resolved=True).kept) == {"finTrend", "finX"}
    # Control: the short phrase alone keeps its own owner.
    assert set(n.narrow("show the eac", rows, subject_resolved=True).kept) == {"finEac", "finC"}


# ---------------------------------------------------------------------------------------------
# (2) The ask
# ---------------------------------------------------------------------------------------------
def test_the_ask_needs_an_unresolved_subject_a_kept_action_and_every_kept_action_needing_one():
    rows = [_fin("finA", syn=["burn rate"], desc="see finB"), _fin("finB"), _fin("finC")]
    assert n.narrow("what is the burn rate", rows, subject_resolved=False).ask_subject is True
    assert n.narrow("what is the burn rate", rows, subject_resolved=True).ask_subject is False
    # One kept action takes no subject class: no ask.
    rows2 = [_fin("finA", syn=["burn rate"], desc="see finB"), _fin("finB", input_uri=""), _fin("finC")]
    assert n.narrow("what is the burn rate", rows2, subject_resolved=False).ask_subject is False
    # Nothing kept: no ask.
    assert n.narrow("what is the weather", rows, subject_resolved=False).ask_subject is False


# ---------------------------------------------------------------------------------------------
# rev-d's seal (iii): narrowing never dispatches
# ---------------------------------------------------------------------------------------------
def test_the_module_imports_nothing_that_could_dispatch():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add((node.module or "").split(".")[0])
    # yaml reads policy/predicate_narrowing.yaml; logging says once when it cannot, and
    # failure_text (agent_fleet.utils, or utils in the flat image) gives that line the error's
    # type and hash; it imports hashlib, re, socket and typing only (saf, 01-01, point 4).
    assert mods == {"__future__", "os", "re", "dataclasses", "logging", "pathlib", "yaml",
                    "agent_fleet", "utils"}, mods


def test_narrowing_returns_a_subset_of_the_same_row_objects_in_order():
    rows = [_fin("finA", syn=["burn rate"], desc="see finB"), _fin("finB"), _fin("finC")] + OTHER
    snapshot = json.dumps(rows, sort_keys=True)
    got = n.narrow("what is the burn rate", rows, subject_resolved=True)
    ids = [id(r) for r in rows]
    assert all(id(r) in ids for r in got.offered)
    assert [ids.index(id(r)) for r in got.offered] == sorted(ids.index(id(r)) for r in got.offered)
    assert json.dumps(rows, sort_keys=True) == snapshot, "the rows were mutated"


# The endpoint: the model is still asked exactly once, over the narrowed enum.
from test_predicate_hybrid_search import ontology_main  # noqa: E402,F401
from tests.routing import test_a_compatible_verb_is_not_crowded_out_of_recall as _crowd  # noqa: E402

PROGRAM = "http://invincible-agent/finance#Program"
EXPLAIN = "mesh:explain"


def _obj(verb, domains, score, *, syn=(), desc="", input_uri=PROGRAM):
    return _crowd._FakeObject(properties={
        "verb_iri": verb, "verb_local": verb.rsplit(":", 1)[-1],
        "input_uri": input_uri, "output_uri": "", "endpoint_url": "http://x",
        "owner_persona": "", "domains": domains, "cost_class": "fast",
        "requires_human_approval": False, "description": desc or f"{verb} on {input_uri}",
        "verb_synonyms": list(syn),
    }, score=score)


@pytest.fixture(scope="module", autouse=True)
def _no_flat_utils_left_by_another_test():
    with pytest.MonkeyPatch.context() as mp:
        for name in [m for m in sys.modules if m == "utils" or m.startswith("utils.")]:
            mp.delitem(sys.modules, name)
        yield


@pytest.fixture
def endpoint(ontology_main, monkeypatch):
    objs = [_obj("mesh:finA", ["PROGRAM_FINANCE"], 0.9, syn=["burn rate"],
                 desc="Spend per period. NOT the runway - that is finB"),
            _obj("mesh:finB", ["PROGRAM_FINANCE"], 0.8),
            _obj("mesh:finC", ["PROGRAM_FINANCE"], 0.7, syn=["funding status"]),
            _obj(EXPLAIN, [], 0.6, input_uri=_crowd.DOC_PAGE)]
    monkeypatch.setattr(ontology_main, "_WEAVIATE_CLIENT", _crowd._Client(objs))
    monkeypatch.setattr(ontology_main, "embed_query", lambda text, *a, **k: [0.0])
    seen = SimpleNamespace(enums=[], calls=0)

    class _Recorder(_crowd._Enum):
        def __init__(self):
            super().__init__()
            seen.enums.append(self.values)

    class _B:
        async def ClassifyPredicate(self, **kw):
            seen.calls += 1
            return SimpleNamespace(resolved_verb_iri="mesh:finA", confidence_score=0.9, reasoning="stub")
    monkeypatch.setattr(ontology_main, "b", _B())
    monkeypatch.setattr(ontology_main, "TypeBuilder", _Recorder)

    async def _chain(subject_uri, max_hops=5):
        return ontology_main.MeshResult.answered([{"uri": PROGRAM, "label": "Program", "hops": 0}])
    monkeypatch.setattr(ontology_main, "_get_subject_ancestor_chain", _chain)

    # The request's own domains stand, as in test_an_action_can_be_registered_and_not_offered.py:
    # an unbound caller holds no grant and would see no finance row at all.
    async def _bound(request, **kw):
        return request, None
    monkeypatch.setattr(ontology_main, "_bound", _bound)
    monkeypatch.setattr(ontology_main, "ENABLE_AGENTIC_AUTH", False)
    return seen


async def _ask(mod, subject_uri=PROGRAM):
    verbs = ["mesh:finA", "mesh:finB", "mesh:finC", EXPLAIN]
    await mod.classify_predicate(mod.ClassifyPredicateRequest(
        query="what is the burn rate on NP-MERIDIAN", subject_uri=subject_uri,
        entitled_domains=["PROGRAM_FINANCE"], domain="PROGRAM_FINANCE",
        compatible_verb_iris=verbs,
        verb_compatibility={v: ("universal" if v == EXPLAIN else "subject") for v in verbs}))


@pytest.mark.asyncio
async def test_CONTROL_with_the_flag_off_the_model_sees_every_action(ontology_main, endpoint):
    await _ask(ontology_main)
    assert endpoint.calls == 1
    assert set(endpoint.enums[-1]) - {"UNKNOWN"} == {"mesh:finA", "mesh:finB", "mesh:finC", EXPLAIN}


@pytest.mark.asyncio
async def test_with_the_flag_on_the_model_is_still_asked_once_over_the_narrowed_list(
        ontology_main, endpoint, monkeypatch):
    monkeypatch.setenv(n.FLAG_ENV, "1")
    await _ask(ontology_main)
    assert endpoint.calls == 1, "narrowing never answers in the model's place"
    assert set(endpoint.enums[-1]) - {"UNKNOWN"} == {"mesh:finA", "mesh:finB", EXPLAIN}
    assert "UNKNOWN" in endpoint.enums[-1]


def _narrowing_lines(caplog):
    return [r.getMessage() for r in caplog.records if "classify_predicate: narrowing" in r.getMessage()]


@pytest.mark.asyncio
async def test_an_UNKNOWN_subject_is_unresolved_and_the_log_line_says_ask_subject(
        ontology_main, endpoint, monkeypatch, caplog):
    """rev-d: "UNKNOWN" is no subject. Both kept actions need a Program, so the line reads True."""
    monkeypatch.setenv(n.FLAG_ENV, "1")
    caplog.set_level(logging.INFO, logger=ontology_main.__name__)
    await _ask(ontology_main, subject_uri="UNKNOWN")
    lines = _narrowing_lines(caplog)
    assert len(lines) == 1 and lines[0].startswith("classify_predicate: narrowing phrase,"), lines
    assert lines[0].endswith("ask_subject=True"), lines
    # Control: a resolved subject, the same question, and the line reads False.
    caplog.clear()
    await _ask(ontology_main, subject_uri=PROGRAM)
    lines = _narrowing_lines(caplog)
    assert len(lines) == 1 and lines[0].endswith("ask_subject=False"), lines


# ---------------------------------------------------------------------------------------------
# rev-d's change (2026-12-31, via the architect): no question in the repo's own finance tests may
# lose its right action with the switch on. The fixtures are read here, not copied, so a question
# added to them later is checked too.
# ---------------------------------------------------------------------------------------------
import yaml  # noqa: E402

QUESTION_FILES = ("tests/routing/fixtures/the_28_routes.yaml",
                  "tests/eval/question_sets/baseline-563.yaml",
                  "tests/eval/question_sets/multi_part.yaml",
                  "tests/eval/question_sets/examples.yaml")
#: Questions in .py tests, with the action each expects. test_classify_route.py's four finance
#: cases, and the which-program test's bare question.
PY_QUESTIONS = (
    ("test_classify_route", "why are we over budget on this program", {"finVarianceAnalysis"}),
    ("test_classify_route", "how fast are we spending", {"finBurnRate"}),
    ("test_classify_route", "how much funding is obligated", {"finFundingStatus"}),
    ("test_classify_route", "give me a brief on how this program is doing", {"finProgramBrief"}),
    ("test_a_question_that_names_no_program_asks_which_one", "what is the EAC", {"finEacCalculation"}),
)


def _repo_questions(names):
    out = []
    for f in QUESTION_FILES:
        doc = yaml.safe_load((_REPO / f).read_text(encoding="utf-8")) or []
        for item in (doc["rows"] if isinstance(doc, dict) else doc):
            if not isinstance(item, dict) or "question" not in item:
                continue
            e = item.get("expect") or {}
            verbs = [e.get("verb_iri"), (item.get("recorded") or {}).get("verb_iri"),
                     item.get("control_verb")] + [a.get("verb_iri") for a in e.get("actions") or []]
            want = {n.local_name(v) for v in verbs if v} & names
            if want:
                out.append((f"{Path(f).name}:{item.get('id')}", item["question"], want))
    return out + list(PY_QUESTIONS)


#: rev-d's short wordings (2026-12-31), each with the action the longer repo question expects.
#: The first two are the baseline question without its program; the next two are parts of mp-F2
#: and mp-F4; the next five ask two things, one of which no phrase names. At 9f370d7: four whose
#: second part names only a calendar phrase, and one where "eac" sits inside "each", which holds
#: the whole-word match inside a part.
EAC, PI, FS = "finEacCalculation", "finPerformanceIndices", "finFundingStatus"
SHORT_WORDINGS = (
    ("rev-d:eac-1", "EAC minus BAC split down the hierarchy", {"finFlowEacVariance"}),
    ("rev-d:eac-2", "EAC minus BAC by control account", {"finFlowEacVariance"}),
    ("rev-d:cal-1", "how much is unobligated in the current status period", {FS}),
    ("rev-d:cal-2", "which period had the highest spend", {"finBurnRate"}),
    ("rev-d:two-1", "what will it cost at completion and what is the cost performance index", {EAC, PI}),
    ("rev-d:two-2", "show the cost at completion and the performance index", {EAC, PI}),
    ("rev-d:two-3", "what is the cost at completion and the performance index", {EAC, PI}),
    ("rev-d:two-4", "list unobligated money and the cpi", {FS, PI}),
    ("rev-d:two-5", "how much is unobligated and what is the cpi", {FS, PI}),
    ("rev-d:cal-3", "what is the VAC and which period had the highest spend", {"finBurnRate"}),
    ("rev-d:cal-4", "show the EAC trend and which period had the highest spend", {"finBurnRate"}),
    ("rev-d:cal-5", "what is the tcpi, and how much is unobligated in the current status period", {FS}),
    ("rev-d:cal-6", "what is the EAC trend and how much is unobligated in the current status period", {FS}),
    ("rev-d:each", "what is the cpi and what does each project cost", {EAC}),
)
#: A program's name with the word before it ("for NP-MERIDIAN"). The module cannot know a name, so
#: whether one is in the question must not decide whether the right action is offered.
_PROGRAM_NAME = re.compile(r"\s*\b(?:for|on|of|in)?\s*\b[A-Z][A-Z0-9]*-[A-Z0-9-]+\b")


def _all_cases(names):
    written = _repo_questions(names)
    unnamed = [(f"{w} (no name)", _PROGRAM_NAME.sub("", q).strip(), want)
               for w, q, want in written if _PROGRAM_NAME.search(q)]
    # A floor, so a changed fixture cannot leave this with nothing to strip.
    assert len(unnamed) >= 40, len(unnamed)
    return written + unnamed + [c for c in SHORT_WORDINGS if c[2] <= names]


def _lost(finance):
    out = set()
    for where, q, want in _all_cases(_names(finance)):
        if want - _names(n.narrow(q, finance + OTHER, subject_resolved=True).offered):
            out.add(where)
    return out


def test_no_repo_finance_question_loses_its_right_action_with_the_switch_on(finance):
    cases = _all_cases(_names(finance))
    # 114 rows from the fixtures on 2026-12-31, plus the five above. A floor, so a renamed key
    # cannot make this read nothing and pass.
    assert len(_repo_questions(_names(finance))) >= 110
    assert len([c for c in cases if c[0].startswith("rev-d:")]) == len(SHORT_WORDINGS)
    lost = []
    for where, q, want in cases:
        got = n.narrow(q, finance + OTHER, subject_resolved=True)
        missing = want - _names(got.offered)
        if missing:
            lost.append((where, q, sorted(missing), got.reason, got.kept))
    assert lost == [], "\n".join(map(repr, lost))


def test_CONTROL_without_the_unmatched_part_rule_two_part_questions_lose_an_action(finance, monkeypatch):
    monkeypatch.setattr(n, "_PARTS", re.compile(r"(?!)"))
    lost = _lost(finance)
    assert {f"rev-d:two-{i}" for i in range(1, 6)} | {"multi_part.yaml:mp-F3"} <= lost, sorted(lost)


def test_CONTROL_without_the_calendar_rule_a_calendar_phrase_cuts_the_right_action(
        finance, monkeypatch, tmp_path):
    _config_file(tmp_path, monkeypatch, lambda r: r.update(never_narrows_alone=[]))
    lost = _lost(finance)
    assert {f"rev-d:cal-{i}" for i in range(1, 7)} <= lost, sorted(lost)


def test_CONTROL_without_the_eac_pair_EAC_minus_BAC_loses_finFlowEacVariance(
        finance, monkeypatch, tmp_path):
    eac = {"finEacCalculation", "finFlowEacVariance"}
    _config_file(tmp_path, monkeypatch,
                 lambda r: r.update(neighbours=[x for x in r["neighbours"] if set(x["pair"]) != eac]))
    lost = _lost(finance)
    assert {"rev-d:eac-1", "rev-d:eac-2"} <= lost, sorted(lost)
    assert any("finFlowEacVariance" in w and "(no name)" in w for w in lost), sorted(lost)
