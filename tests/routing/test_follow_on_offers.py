"""FOLLOW-ONS (ADR-0011, revision 2026-12-07): the row class, the offer, the acceptance, the
for-each, the cap, the setting, and the two routes it touches. No model call, no network: shipped
rows and datasets, and doubles.

Run: .venv/Scripts/python.exe -m pytest tests/routing/test_follow_on_offers.py -q
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agent_fleet.ontology_service import notice_parts, where_used  # noqa: E402
from agent_fleet.utils import follow_ons as fo  # noqa: E402
from agent_fleet.utils.output_rows import load_output_rows  # noqa: E402

# Harness reuse: the route double and the classify doubles live in two sibling test modules.
from test_predicate_hybrid_search import ontology_main  # noqa: E402,F401
from tests.routing import test_a_compatible_verb_is_not_crowded_out_of_recall as _crowd  # noqa: E402
from tests.routing import test_find_compatible_verbs_via_mesh_graph as _route  # noqa: E402
from tests.routing.test_find_compatible_verbs_via_mesh_graph import engine_o  # noqa: E402,F401

PCN = "http://internal/sustainment/pcn#Component"
PRODUCT = "http://internal/sustainment/product#EndItem"
FIN = "http://invincible-agent/fin#"
GOLDEN = {
    "NoticePartSet": ("instance", PCN),
    "WhereUsedSet": ("instance", PRODUCT),
    "EstimateAtCompletion": ("program_id", FIN + "Program"),
    "EstimateAtCompletionComparison": ("program_id", FIN + "Program"),
    "FundingStatusGrid": ("line_id", FIN + "FundingLine"),
    "HierarchyChildren": ("element", FIN + "WBSElement"),
    "LoadThresholdGrid": ("site_id", "http://invincible-agent/idp#Site"),
    "OrphanedHazardSet": ("entity_id", "http://internal/sustainment/safety#Hazard"),
}


@pytest.fixture(scope="module", autouse=True)
def _no_flat_utils_left_by_another_test():
    """main.py imports `utils.output_rows` flat first, as in the image. A real `utils.output_rows`
    that an earlier test left in `sys.modules` reads that test's tmp rows, and the engine would
    take it over the shimmed `utils`. Drop every flat `utils.*` for this module and restore it after."""
    with pytest.MonkeyPatch.context() as mp:
        for name in [n for n in sys.modules if n == "utils" or n.startswith("utils.")]:
            mp.delitem(sys.modules, name)
        yield


@pytest.fixture(scope="module")
def rows():
    return load_output_rows()


def _by_local(rows, local):
    return next(r for uri, r in rows.items() if uri.split("#")[1] == local)


# ── 1, 2: the row class ─────────────────────────────────────────────────────────────────────


def test_row_class_over_all_shipped_rows_is_the_golden_dict(rows):
    got = {uri.split("#")[1]: fo.row_class(r) for uri, r in rows.items()}
    assert len(got) == 36
    assert got == {name: GOLDEN.get(name) for name in got}
    for none in ("MaturityMatrix", "BurnRateSeries", "DeclaredMeasureSeries",
                 "FiscalCalendarPeriods", "PerformanceIndexSeries"):
        assert got[none] is None, none


def test_the_notice_parts_row_class_is_the_class_the_answer_names(rows):
    answer = notice_parts.instances_by_property("N1", [{"uri": "http://x/a", "mpn": "M1"}])
    _key, klass = fo.row_class(_by_local(rows, "NoticePartSet"))
    assert klass.split("#")[1] == answer["target"]["class"].split(":")[1]


_FP = "http://invincible-agent/fin#FiscalPeriod"
_PERIOD_BLOCK = f'period: {{label: "Period", refers_to: {{class: "{_FP}"}}, calendar: dataset}}\n'
_PERIOD_DIM = f'period: {{label: "Period", refers_to: {{class: "{_FP}"}}}}'


@pytest.mark.parametrize("local, grain, dims, expected", [
    ("PeriodOnly", "[period]", "{" + _PERIOD_DIM + "}", None),
    ("PeriodAndPart", "[period, part]",
     "{" + _PERIOD_DIM + f', part: {{label: "Part", refers_to: {{class: "{PCN}"}}}}' + "}", ("part", PCN)),
], ids=["period-only", "period-and-part"])
def test_a_period_never_yields_a_row_class_even_when_a_dimension_shares_its_name(
        tmp_path, local, grain, dims, expected):
    """R-126: a period yields no K. The shipped rows never put a period in `dimensions`, so the
    golden list above cannot tell `row_class`'s period check from its absence. The loader does
    accept a dimension named `period` beside the period block, and these rows reach that check."""
    (tmp_path / f"{local}.yaml").write_text(
        f'output: "http://invincible-agent/test#{local}"\ngrain: {grain}\ndimensions: {dims}\n'
        + _PERIOD_BLOCK + "measures: per_row\n", encoding="utf-8")
    row = load_output_rows(tmp_path)[f"http://invincible-agent/test#{local}"]
    # Control: the row reaches the check (a class-referring grain dimension named `period`).
    assert "period" in row.grain and row.dimensions["period"].refers_to == ("class", _FP)
    assert fo.row_class(row) == expected


# ── 3: offer_follow_ons ─────────────────────────────────────────────────────────────────────


def _v(verb, output):
    return {"verb_iri": verb, "output_uri": output, "input_uri": "x"}


NOTICE_V = _v(notice_parts.VERB, notice_parts.OUTPUT_URI)
WHERE_W = {"verb_iri": where_used.VERB, "verb_local": "whereIsThisPartUsed",
           "input_uri": where_used.COMPONENT_INPUT_URI, "output_uri": where_used.OUTPUT_URI,
           "compatibility": "subject"}


class _Walk:
    def __init__(self, table):
        self.table = table
        self.calls: list[str] = []

    def __call__(self, klass):
        self.calls.append(klass)
        return [dict(w) for w in self.table.get(klass, [])]


def test_a_follow_on_is_offered_once_with_its_subject_verb_and_class(rows):
    walk = _Walk({PCN: [WHERE_W]})
    out = fo.offer_follow_ons([NOTICE_V], rows, walk)
    assert len(out) == 1
    assert out[0]["verb_iri"] == where_used.VERB
    assert (out[0]["compatibility"], out[0]["follows"], out[0]["follow_on_class"],
            out[0]["follow_on_key"]) == ("follow_on", notice_parts.VERB, PCN, "instance")
    assert walk.calls == [PCN], "one walk, for Component only; never EndItem (one hop)"


def test_a_verb_already_in_S_is_not_offered(rows):
    walk = _Walk({PCN: [WHERE_W]})
    where_v = _v(where_used.VERB, where_used.OUTPUT_URI)
    assert fo.offer_follow_ons([NOTICE_V, where_v], rows, walk) == []


def test_a_verb_reachable_from_two_verbs_is_offered_from_neither(rows):
    eac = next(u for u in rows if u.endswith("#EstimateAtCompletion"))
    walk = _Walk({PCN: [WHERE_W], FIN + "Program": [WHERE_W]})
    assert fo.offer_follow_ons([NOTICE_V, _v("mesh:eac", eac)], rows, walk) == []
    assert walk.calls == [PCN, FIN + "Program"]


def test_a_verb_with_no_row_or_no_row_class_offers_nothing(rows):
    walk = _Walk({PCN: [WHERE_W]})
    matrix = next(u for u in rows if u.endswith("#MaturityMatrix"))
    assert fo.offer_follow_ons([_v("mesh:none", "http://x#NoRow"), _v("mesh:m", matrix)], rows, walk) == []
    assert walk.calls == []


# ── 4: accept ───────────────────────────────────────────────────────────────────────────────


def test_accept_takes_a_follow_on_only_with_its_subject_verb():
    follows = {"W": "V"}
    assert fo.accept(["V", "W"], follows).accepted == ["V", "W"]
    both = fo.accept(["W"], follows)
    assert both.accepted == [] and both.refused == [("W", "follow-on chosen without V")]
    assert fo.accept(["X"], follows).accepted == ["X"]
    assert fo.accept(["W", "X", "V"], follows).accepted == ["W", "X", "V"]


# ── 5: for_each over the shipped where-used data ────────────────────────────────────────────

DS = where_used.load_dataset()
MEMBERS = [i for i in DS.identities
           if i not in DS.end_items and i != "urn:uuid:01930000-0000-7000-8000-000000000021"]
ALPHA = "SANDBOX_PROGRAM_ALPHA"


def _v_rows(members):
    return [{"instance": m} for m in members]


def _run_as(can_view=lambda program, who: True):
    async def run(member):
        return where_used.where_used(DS, member, caller_id="person", can_view_program=can_view)
    return run


def _each(members, run, cap=20, **kw):
    return asyncio.run(fo.for_each(_v_rows(members), "instance", run, cap, **kw))


def test_for_each_every_member_answers_with_nested_rows():
    res = _each(MEMBERS, _run_as())
    assert [i["status"] for i in res.items] == ["ok"] * len(MEMBERS)
    assert all(i["answer"]["where_used"] for i in res.items)
    assert (res.total, res.run, res.not_run, res.statement) == (len(MEMBERS), len(MEMBERS), 0, "")


def test_for_each_a_denied_program_refuses_that_member_only():
    res = _each(MEMBERS, _run_as(lambda program, who: program != ALPHA))
    refused = [i["member"] for i in res.items if i["status"] == "refused"]
    assert refused == ["urn:uuid:01930000-0000-7000-8000-000000000031"]  # used only under ALPHA
    assert sum(i["status"] == "ok" for i in res.items) == len(MEMBERS) - 1


def test_for_each_runs_a_duplicate_member_once():
    calls: list[str] = []
    inner = _run_as()

    async def run(member):
        calls.append(member)
        return await inner(member)
    res = _each([MEMBERS[0], MEMBERS[1], MEMBERS[0], "", None], run)
    assert calls == [MEMBERS[0], MEMBERS[1]]
    assert (res.members_before, res.members, res.total) == (3, 2, 2)


def test_for_each_stops_at_the_cap_and_says_how_many_were_not_run():
    res = _each(MEMBERS, _run_as(), cap=2)
    assert len(MEMBERS) >= 3 and res.run == 2 and len(res.items) == 2
    assert res.statement == f"2 of {len(MEMBERS)} shown; {len(MEMBERS) - 2} not run (cap 2)"


def test_for_each_a_raise_is_that_members_error_and_the_rest_answer():
    inner = _run_as()

    async def run(member):
        if member == MEMBERS[1]:
            raise RuntimeError("boom")
        return await inner(member)
    res = _each(MEMBERS, run)
    assert [i["status"] for i in res.items] == ["error" if m == MEMBERS[1] else "ok" for m in MEMBERS]
    assert res.items[1]["reason"] == "RuntimeError: boom"


def test_for_each_a_slow_member_times_out_and_is_cancelled():
    cancelled: list[str] = []

    async def run(member):
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.append(member)
            raise
        return {"status": "ok"}
    res = _each(MEMBERS[:2], run, per_row_timeout=0.01)
    assert [i["status"] for i in res.items] == ["timed_out", "timed_out"]
    assert cancelled == MEMBERS[:2]


# ── 6: the reduction ────────────────────────────────────────────────────────────────────────


def test_a_reduction_is_refused_over_the_cap_and_never_over_part_of_the_set():
    assert fo.check_reduction(20, 20) is None
    assert fo.check_reduction(21, 20) == (
        "refused: the set has 21 members, over the cap of 20; "
        "a reduction is never computed over part of the set")


# ── 7: the policy ───────────────────────────────────────────────────────────────────────────


def test_the_shipped_policy_is_the_default_cap(monkeypatch):
    monkeypatch.delenv("FOLLOW_ONS_FILE", raising=False)
    got = fo.load_follow_on_policy()
    assert got.cap == 20 == fo.DEFAULT_CAP and got.source == "follow_ons.yaml"


def test_the_image_ships_the_policy_file():
    """Without the COPY the image reads no file and silently runs on the default."""
    dockerfile = (_REPO / ".github" / "docker" / "Dockerfile.agent").read_text(encoding="utf-8")
    assert "COPY policy/follow_ons.yaml /app/policy/follow_ons.yaml" in dockerfile.splitlines()


def test_the_policy_file_env_is_read_and_a_missing_one_is_refused(monkeypatch, tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text("cap: 5\n", encoding="utf-8")
    monkeypatch.setenv("FOLLOW_ONS_FILE", str(f))
    assert fo.load_follow_on_policy().cap == 5
    monkeypatch.setenv("FOLLOW_ONS_FILE", str(tmp_path / "absent.yaml"))
    with pytest.raises(ValueError):
        fo.load_follow_on_policy()


@pytest.mark.parametrize("text", ["cap: 0\n", "cap: true\n", 'cap: "20"\n', "cap: 5\nother: 1\n", "other: 1\n", "- 5\n"])
def test_a_malformed_policy_is_refused_naming_file_and_key(tmp_path, text):
    f = tmp_path / "bad.yaml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=r"bad\.yaml.*`cap`"):
        fo.load_follow_on_policy(f)


# ── 8: the setting ──────────────────────────────────────────────────────────────────────────


def test_offers_are_off_unless_the_setting_says_so(monkeypatch):
    monkeypatch.delenv(fo.OFFERS_ENV, raising=False)
    assert fo.offers_enabled() is False
    for value, want in (("true", True), ("TRUE", True), ("1", True), ("yes", True),
                        ("false", False), ("0", False), ("on", False), ("", False)):
        monkeypatch.setenv(fo.OFFERS_ENV, value)
        assert fo.offers_enabled() is want, value


# ── 9, 10: /find_compatible_verbs ───────────────────────────────────────────────────────────

SUBJECT = _route.SUBJECT
PERSON = _route.PERSON


def _w_row(compat="subject"):
    r = dict(_route._row("fanOut", compat))
    r.update(verb_iri="mesh:fanOut", verb_local="fanOut", input_uri=PCN, output_uri="http://x#Out",
             domains=["COST"])
    return r


def _store(monkeypatch):
    """SUBJECT's verb has the notice rows as its output; Component's walk finds one other verb."""
    v = dict(_route._row("noticeParts", "subject", hops=0))
    v["output_uri"] = notice_parts.OUTPUT_URI
    empty = {"subject": [], "referent": [], "universal": []}
    monkeypatch.setitem(_route._ROWS_BY_SUBJECT, SUBJECT, {**empty, "subject": [v]})
    monkeypatch.setitem(_route._ROWS_BY_SUBJECT, PCN, {**empty, "subject": [_w_row()]})


def _calls_of(stage):
    return len(stage.graph_initiators)


def test_route_setting_off_is_todays_response_and_loads_no_rows(engine_o, monkeypatch):
    monkeypatch.delenv(fo.OFFERS_ENV, raising=False)
    _store(monkeypatch)
    loaded: list[int] = []
    monkeypatch.setattr(engine_o, "load_output_rows", lambda *a, **k: loaded.append(1) or {}, raising=False)
    s = _route._Stage(engine_o, monkeypatch, flag=True)
    out = _route._verbs(s.ask(on_behalf_of=PERSON))
    assert [v["verb_iri"] for v in out] == ["http://invincible-agent/cost#noticeParts"]
    assert all(v["follows"] is None and v["compatibility"] == "subject" for v in out)
    assert _calls_of(s) == 1, "one walk, as today"
    assert loaded == []


def test_route_setting_on_appends_the_follow_on_by_the_same_person_and_hops(engine_o, monkeypatch):
    _store(monkeypatch)
    # Each link the on-path crosses, through the ENGINE's own imports: an empty result below
    # cannot say which one broke, and a mocked or stale import fails silently (it logs nothing).
    engine_rows = engine_o.load_output_rows()
    assert notice_parts.OUTPUT_URI in engine_rows, (
        "the engine reads the shipped rows, not rows another test left behind: "
        f"{engine_o.load_output_rows!r} from {getattr(engine_o.load_output_rows, '__module__', None)}")
    k = engine_o.follow_on_row_class(engine_rows[notice_parts.OUTPUT_URI])
    assert k is not None and k[1] == PCN, f"row class {k!r} from {engine_o.follow_on_row_class!r}"
    monkeypatch.delenv(fo.OFFERS_ENV, raising=False)
    off = _route._Stage(engine_o, monkeypatch, flag=True)
    base = _route._verbs(off.ask(on_behalf_of=PERSON, max_hops=3))
    monkeypatch.setenv(fo.OFFERS_ENV, "true")
    on = _route._Stage(engine_o, monkeypatch, flag=True)
    out = _route._verbs(on.ask(on_behalf_of=PERSON, max_hops=3))
    assert out[:len(base)] == base
    assert _calls_of(on) == 2, "the walk on the row class ran (one walk = it never started)"
    extra = out[len(base):]
    assert [(v["verb_iri"], v["compatibility"], v["follows"], v["follow_on_class"], v["follow_on_key"])
            for v in extra] == [("mesh:fanOut", "follow_on", "http://invincible-agent/cost#noticeParts",
                                 PCN, "instance")]
    assert {(i.subject, i.kind) for i in on.graph_initiators} == {(PERSON, "person")}
    assert _route._hops_walked(on) == sorted(_route._hops_walked(off) * 2)


def test_route_setting_on_with_unreadable_rows_returns_the_set_alone(engine_o, monkeypatch):
    _store(monkeypatch)
    monkeypatch.delenv(fo.OFFERS_ENV, raising=False)
    base = _route._verbs(_route._Stage(engine_o, monkeypatch, flag=True).ask(on_behalf_of=PERSON))
    monkeypatch.setenv(fo.OFFERS_ENV, "true")

    def broken(*a, **k):
        raise ValueError("rows unreadable")
    monkeypatch.setattr(engine_o, "load_output_rows", broken, raising=False)
    r = _route._Stage(engine_o, monkeypatch, flag=True).ask(on_behalf_of=PERSON)
    assert r.status_code == 200 and _route._verbs(r) == base


# ── 11: /classify_predicate ─────────────────────────────────────────────────────────────────

V_IRI = "mesh:whichPartsDoesThisNoticeAffect"
W_IRI = "mesh:whereIsThisPartUsed"


@pytest.fixture
def classify(ontology_main, monkeypatch):
    rows_ = [_crowd._row(V_IRI, _crowd.DOC_PAGE, [], 0.9), _crowd._row(W_IRI, PCN, [], 0.8)]
    monkeypatch.setattr(ontology_main, "_WEAVIATE_CLIENT", _crowd._Client(rows_))
    monkeypatch.setattr(ontology_main, "embed_query", lambda text, *a, **k: [0.0])
    enums: list[dict] = []

    class _Recorder(_crowd._Enum):
        def __init__(self):
            super().__init__()
            enums.append(self.values)

    box = SimpleNamespace(pick=V_IRI, enums=enums)

    class _B:
        async def ClassifyPredicate(self, **kw):
            return SimpleNamespace(resolved_verb_iri=box.pick, confidence_score=0.9, reasoning="stub")
    monkeypatch.setattr(ontology_main, "b", _B())
    monkeypatch.setattr(ontology_main, "TypeBuilder", _Recorder)

    async def _chain(subject_uri, max_hops=5):
        return ontology_main.MeshResult.answered([{"uri": _crowd.DOC_PAGE, "label": "Doc Page", "hops": 0}])
    monkeypatch.setattr(ontology_main, "_get_subject_ancestor_chain", _chain)
    return box


def _classify(mod, **extra):
    return mod.ClassifyPredicateRequest(
        query="which parts does PCN26-184 affect and where is each used", subject_uri=_crowd.DOC_PAGE,
        entitled_domains=["DOCS"], domain="DOCS", compatible_verb_iris=[V_IRI, W_IRI], **extra)


FOLLOW = {"verb_compatibility": {W_IRI: "follow_on"}, "follow_on_of": {W_IRI: V_IRI}}


@pytest.mark.asyncio
async def test_classify_a_follow_on_is_described_as_for_each_row_of_its_subject_verb(ontology_main, classify):
    await ontology_main.classify_predicate(_classify(ontology_main, **FOLLOW))
    desc = classify.enums[-1][W_IRI]
    clause = (f"FOR EACH ROW OF {V_IRI}: runs once per member that {V_IRI} returns, with that member "
              f"as its subject. Choose it only when the question also asks {V_IRI}.")
    assert clause in desc and "operates on" not in desc
    assert desc.startswith(f"{W_IRI} on {PCN}"), "the verb's own description stays first"


@pytest.mark.asyncio
async def test_classify_a_pick_of_a_follow_on_is_unknown_with_the_reason(ontology_main, classify):
    classify.pick = W_IRI
    resp = await ontology_main.classify_predicate(_classify(ontology_main, **FOLLOW))
    assert resp.resolved_verb_iri == "UNKNOWN" and resp.predicate is None
    assert resp.reasoning == f"follow-on chosen without {V_IRI}"
    classify.pick = V_IRI
    assert (await ontology_main.classify_predicate(_classify(ontology_main, **FOLLOW))).resolved_verb_iri == V_IRI


@pytest.mark.asyncio
async def test_classify_with_no_follow_ons_is_todays_enum(ontology_main, classify):
    await ontology_main.classify_predicate(_classify(ontology_main))
    await ontology_main.classify_predicate(_classify(
        ontology_main, verb_compatibility={W_IRI: "follow_on"}, follow_on_of={}))
    today, empty = classify.enums[-2], classify.enums[-1]
    assert today == empty and "FOR EACH" not in today[W_IRI]
    classify.pick = W_IRI
    assert (await ontology_main.classify_predicate(_classify(ontology_main))).resolved_verb_iri == W_IRI


# ── 12: the supervisor ──────────────────────────────────────────────────────────────────────


def test_the_supervisor_sends_follow_on_of_beside_verb_compatibility():
    """A source seal: building the payload needs the cluster's callers, so it is not run here."""
    src = (_REPO / "src" / "iagent" / "defs" / "dynamic_supervisor.py").read_text(encoding="utf-8")
    assert '"follow_on_of": follow_on_of,' in src
    assert 'v["verb_iri"]: v["follows"] for v in compatible_verbs or [] if v.get("follows")' in src
