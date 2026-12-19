"""Every flow function has a shipped sample row that answers, and a question that asks for it.

The architect's order (2026-12-01): "Make every function showable on a sample. Write the sample
overlay rows and a versioned sample dataset so that one version, by period, two versions and the
waterfall each have an example question that answers."

THE WORLD is what ships: policy/overlays/sample/measure_verbs, contracts/, the sample calendar and
nothing else. The route is the real one; the mesh client is a double holding one grant. The versions
asset is tests/fixtures/ev_versions/ev_versions.csv, the file dag-tools materializes; the other is
built from the seed. Every expected edge is summed HERE with polars, never through the module.
Nothing here ran on a cluster, and no question was routed by a model: the seals on the ASK line hold
what a router needs (a phrase of the row, a program that resolves, declared values), not its choice.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_every_flow_function_has_a_sample.py
"""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

pl = pytest.importorskip("polars", reason="the oracle sums the frames with polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.utils import dataset_contracts  # noqa: E402
from tests.finance.test_fin_inputs_resolver import (  # noqa: E402,F401
    MeshUnavailable, NotEntitled, _clean_env, frame_of, ticketed, token,
)

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
CALENDAR = REPO / "policy" / "overlays" / "sample" / "fin_calendar"
INSTANCES = REPO / "policy" / "overlays" / "sandbox" / "fin_instances"
CSV = REPO / "tests" / "fixtures" / "ev_versions" / "ev_versions.csv"
URN_EV = "urn:li:dataset:(urn:li:dataPlatform:s3,ev_fixture,PROD)"
URN_VER = "urn:li:dataset:(urn:li:dataPlatform:s3,ev_versions,PROD)"
MERIDIAN, BOREAL = "NP-MERIDIAN", "NP-BOREAL"
BY_PERIOD, WATERFALL = "fin_flow_acwp_for_period", "fin_waterfall_cost_variance"
ONE_VERSION, TWO_VERSIONS = "fin_flow_version_amount", "fin_flow_version_difference"
NEW = {BY_PERIOD: (MERIDIAN, URN_EV), WATERFALL: (MERIDIAN, URN_EV),
       ONE_VERSION: (BOREAL, URN_VER), TWO_VERSIONS: (BOREAL, URN_VER)}
VERSIONS = ["PMB", "EAC-CTR", "EAC-GOV"]
PERIODS = [f"FY26-{n:02d}" for n in range(1, 13)]
ALLOWED, DENIED = "alice@example.com", "mallory@example.com"
EV_LEVELS = ["control_account", "work_package"]
VER_LEVELS = ["wbs_2", "wbs_3", "wbs_4", "wbs_5", "control_account"]
# The contract's string columns: `1.1` infers as a float, and dag-tools declares them the same way.
CSV_TYPES = {c: pl.Utf8 for c in ["program_id", *VER_LEVELS, "version", "period"]} | {"amount": pl.Float64}


def versions_frame():
    return pl.read_csv(CSV, schema_overrides=CSV_TYPES)


class Gate:
    def __init__(self, frames):
        self.frames, self.asked = frames, []

    def load(self):
        gate = self

        class Client:
            def __init__(self, **kw):
                self.who = kw["originator_email"]

            def get_dataframe_with_ticket(self, urn):
                gate.asked.append((self.who, urn))
                if urn not in gate.frames or self.who != ALLOWED:
                    raise NotEntitled("refused")
                return ticketed(gate.frames[urn].lazy(), urn, len(gate.asked))
        return Client, NotEntitled, MeshUnavailable


@pytest.fixture
def world(monkeypatch):
    monkeypatch.delenv("DATASET_CONTRACT_DIR", raising=False)                # the shipped contracts
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(SAMPLE))
    monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", str(CALENDAR))
    rows = engine._load_declared()
    monkeypatch.setattr(engine, "DECLARED", rows)
    for fn, r in rows.items():
        monkeypatch.setitem(engine.VERB_TO_FN, "mesh:" + r.verb, fn)
    gate = Gate({URN_EV: frame_of(), URN_VER: versions_frame()})
    monkeypatch.setattr(engine.asset_inputs, "_load_client", gate.load)
    monkeypatch.setattr(engine, "can_view_program", lambda program, caller_id, **kw: program in {MERIDIAN, BOREAL})
    monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"PROGRAM_FINANCE"}))
    monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
    gate.rows = rows
    return gate


@pytest.fixture
def post(world):
    with TestClient(engine.app) as c:
        def call(fn, who=ALLOWED, **params):
            r = c.post(f"/measure/{fn}", json={"params": {"program_id": NEW[fn][0], **params}, "user_email": who},
                       headers={"Authorization": f"Bearer {token(who)}"})
            return r.status_code, r.json()
        yield call


# -- the oracle: polars sums, every node the signed sum beneath it, nothing collapsed ------------

def edges(frame, program, levels, expr):
    nets = {(): Decimal(str(frame.select(expr.sum()).item()))}
    for depth in range(1, len(levels) + 1):
        for r in frame.group_by(levels[:depth]).agg(expr.sum().alias("_v")).iter_rows():
            nets[tuple(r[:-1])] = Decimal(str(r[-1]))
    table = [(None if not k else [program, *k[:-1]], [program, *k], abs(v),
              "positive" if v > 0 else "negative" if v < 0 else "zero", len(k)) for k, v in nets.items()]
    return sorted(table, key=lambda e: (e[4], e[0] or [], -e[2], e[1]))


def served(env):
    assert {e["node_kind"] for e in env["rows"]} == {"item"}                 # no "All other" to model
    return [(e["source"], e["target"], Decimal(e["value_exact"]), e["sign"], e["level"]) for e in env["rows"]]


def of_version(version):
    return versions_frame().filter(pl.col("version") == version)


# -- each function answers -----------------------------------------------------------------------

@pytest.mark.parametrize("version", VERSIONS)
def test_one_version(post, version):
    status, env = post(ONE_VERSION, version=version)
    assert status == 200, env
    assert served(env) == edges(of_version(version), BOREAL, VER_LEVELS, pl.col("amount"))
    assert env["version"] == version and env["render"]["shape"] == "FLOW_DECOMPOSITION"
    assert served(env) != edges(versions_frame(), BOREAL, VER_LEVELS, pl.col("amount"))     # CONTROL


@pytest.mark.parametrize("a, b", [(a, b) for a in VERSIONS for b in VERSIONS if a != b])
def test_two_versions(post, a, b):
    status, env = post(TWO_VERSIONS, version_a=a, version_b=b)
    assert status == 200, env
    f = versions_frame().filter(pl.col("version").is_in([a, b])).with_columns(
        pl.when(pl.col("version") == a).then(pl.col("amount")).otherwise(-pl.col("amount")).alias("diff"))
    assert served(env) == edges(f, BOREAL, VER_LEVELS, pl.col("diff"))
    assert (env["compare"]["version_a"], env["compare"]["version_b"]) == (a, b)


def test_the_versions_show_both_signs_a_zero_and_a_path_in_one_version_only(post):
    _status, env = post(TWO_VERSIONS, version_a="EAC-GOV", version_b="PMB")
    assert {e["sign"] for e in env["rows"]} == {"positive", "negative", "zero"}
    assert (env["compare"]["paths_only_in_a"], env["compare"]["paths_only_in_b"]) == (1, 1)
    assert Decimal(env["compare"]["total_a_exact"]) - Decimal(env["compare"]["total_b_exact"]) == Decimal(780000)


@pytest.mark.parametrize("period", PERIODS[:6])
@pytest.mark.parametrize("basis", ["period", "cumulative"])
def test_by_period(post, period, basis):
    status, env = post(BY_PERIOD, period=period, basis=basis)
    assert status == 200, env
    kept = [period] if basis == "period" else PERIODS[:PERIODS.index(period) + 1]
    assert served(env) == edges(frame_of().filter(pl.col("period").is_in(kept)), MERIDIAN, EV_LEVELS, pl.col("acwp"))
    assert (env["period"], env["basis"]) == (period, basis)


def test_by_period_moves_with_the_period_and_with_the_basis(post):
    roots = {(p, b): post(BY_PERIOD, period=p, basis=b)[1]["rows"][0]["value_exact"]
             for p in ("FY26-03", "FY26-06") for b in ("period", "cumulative")}
    assert len(set(roots.values())) == 4, roots


def test_the_waterfall_walks_from_actual_cost_to_earned_value(post):
    status, env = post(WATERFALL)
    assert status == 200, env
    f = frame_of()
    total = {c: Decimal(str(f.select(pl.col(c).sum()).item())) for c in ("bcwp", "acwp")}
    assert env["render"]["shape"] == "WATERFALL"
    walk = {end: (env["walk"][end]["label"], Decimal(env["walk"][end]["value_exact"])) for end in ("start", "end")}
    assert walk == {"start": ("Actual cost", total["acwp"]), "end": ("Earned value", total["bcwp"])}
    assert served(env) == edges(f, MERIDIAN, EV_LEVELS, pl.col("bcwp") - pl.col("acwp"))
    steps = sum((Decimal(e["value_exact"]) * {"positive": 1, "negative": -1, "zero": 0}[e["sign"]]
                 for e in env["rows"] if e["level"] == 1), Decimal(0))
    assert walk["start"][1] + steps == walk["end"][1]


# -- it answers only a caller who holds the dataset ------------------------------------------------

CALLS = {BY_PERIOD: {"period": "FY26-06", "basis": "cumulative"}, WATERFALL: {},
         ONE_VERSION: {"version": "EAC-GOV"}, TWO_VERSIONS: {"version_a": "EAC-GOV", "version_b": "PMB"}}


@pytest.mark.parametrize("fn", sorted(NEW))
def test_a_caller_without_the_grant_is_refused_and_the_holder_is_not(post, world, fn):
    status, body = post(fn, who=DENIED, **CALLS[fn])
    assert status == 403 and body["detail"]["status"] == "access_denied", body
    assert body["detail"]["denied_assets"] == [NEW[fn][1]] and "rows" not in body
    assert post(fn, **CALLS[fn])[0] == 200                                   # CONTROL
    assert world.asked == [(DENIED, NEW[fn][1]), (ALLOWED, NEW[fn][1])]      # each read as its caller


# -- what the person must name is asked, with the values declared --------------------------------

@pytest.mark.parametrize("fn, slot, values", [
    (BY_PERIOD, "period", PERIODS), (BY_PERIOD, "basis", ["period", "cumulative"]),
    (ONE_VERSION, "version", VERSIONS), (TWO_VERSIONS, "version_a", VERSIONS), (TWO_VERSIONS, "version_b", VERSIONS)])
def test_a_missing_slot_is_asked_and_registers_with_its_declared_values(post, world, fn, slot, values):
    # A cell of the compare action registers nothing of its own: the action carries the cell's slot,
    # spoken-optional because the other cell takes no such slot, and the cell's row asks for it at serve time.
    cell = world.rows[fn].is_cell
    (call,) = [c for c in engine._registration_calls() if c["fn"] == (engine.COMPARE_FN if cell else fn)]
    (declared,) = [s for s in call["slots"] if s["name"] == slot]
    assert declared["values"] == values and declared["required"] is (not cell)
    status, body = post(fn, **{k: v for k, v in CALLS[fn].items() if k != slot})
    assert status == 422 and body["detail"]["needs_slots"] == [slot], body
    assert world.asked == []                                                 # asked before any read


def test_the_built_ins_still_register_the_calendars_periods(world):
    """One calendar for every sample dataset: a second one in the sample directory leaves the built-ins
    no default calendar, so their `window` would register with no values."""
    windows = [s["values"] for c in engine._registration_calls() for s in c["slots"] if s["name"] == "window"]
    assert windows and all(windows)


# -- the example question ------------------------------------------------------------------------

def ask_of(fn):
    (ask,) = re.findall(r'^# ASK: "([^"]+)"$', (SAMPLE / f"{fn}.yaml").read_text(encoding="utf-8"), re.M)
    return ask


def raw(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def phrases(row):
    """The phrases a row claims: its own synonyms or, for a cell of the compare action (a row naming its
    `figures`), the phrases that pick that `figures` value -- the cell has no phrasing of its own."""
    if "figures" in row:
        return engine.VALUE_PHRASES["figures"][row["figures"]]
    return row.get("synonyms") or []


@pytest.mark.parametrize("fn", sorted(NEW))
def test_each_row_states_a_question_that_holds_a_phrase_of_its_own_a_program_and_every_value(world, fn):
    ask, row = ask_of(fn), raw(SAMPLE / f"{fn}.yaml")
    assert any(s.lower() in ask.lower() for s in phrases(row)), ask
    assert NEW[fn][0] in ask
    for slot, value in CALLS[fn].items():
        assert value in ask, (slot, ask)
    assert set(CALLS[fn]) | {"program_id"} == set(world.rows[fn].params)


@pytest.mark.parametrize("fn", sorted(NEW))
def test_no_phrase_of_the_row_is_another_sample_rows(fn):
    mine = {s.lower() for s in phrases(raw(SAMPLE / f"{fn}.yaml"))}
    for path in sorted(SAMPLE.glob("*.yaml")):
        if path.stem != fn:
            assert not mine & {s.lower() for s in phrases(raw(path))}, path.name


@pytest.mark.parametrize("fn", sorted(NEW))
def test_a_sample_row_whose_phrase_the_question_holds_names_the_question_as_not_its_own(fn):
    """`actual cost flow for a period` holds `actual cost flow`: the row that phrase belongs to says so."""
    ask = ask_of(fn).lower()
    for path in sorted(SAMPLE.glob("*.yaml")):
        row = raw(path)
        held = [s for s in phrases(row) if s.lower() in ask]
        not_mine = [s for s in row.get("anti_synonyms") or () if s.lower() in ask]
        if path.stem == fn:
            assert held and not not_mine
        elif held:
            assert not_mine, f"{path.name} holds {held} and disowns no phrase of {ask!r}"


def test_every_sample_flow_row_over_another_dataset_is_served_here():
    """The rows over `ev_fixture` are served in `test_one_engine_build_answers_two_programs.py` and by this
    file; a row over any other dataset is served only here, so one that is not listed is in neither."""
    rows = {p.stem: raw(p) for p in SAMPLE.glob("*.yaml")}
    other = {fn: r["inputs"]["dataset"]["urn"] for fn, r in rows.items()
             if r["render"]["shape"] in ("FLOW_DECOMPOSITION", "WATERFALL")
             and r["inputs"]["dataset"]["urn"] != URN_EV}
    assert other == {fn: urn for fn, (_, urn) in NEW.items() if urn != URN_EV} and other


def test_every_function_is_held_by_a_shipped_row(world):
    """Derived from the rows themselves: which of the four forms a sample declares."""
    forms = {}
    for fn, r in world.rows.items():
        for form, held in (("one version", "version" in r.params), ("by period", "basis" in r.params),
                           ("two versions", "version_a" in r.params), ("waterfall", r.archetype == "WATERFALL")):
            if held:
                forms.setdefault(form, []).append(fn)
    assert forms == {"one version": [ONE_VERSION], "by period": [BY_PERIOD],
                     "two versions": [TWO_VERSIONS], "waterfall": [WATERFALL]}


# -- the dataset and what reaches it ---------------------------------------------------------------

def test_the_csv_is_what_the_contract_declares():
    contract, frame = dataset_contracts.load_contract("ev_versions"), versions_frame()
    doc = raw(REPO / "contracts" / "ev_versions.yaml")
    assert set(frame.columns) == {c["name"] for c in doc["columns"]}
    assert frame.n_unique(doc["grain"]) == frame.height > 0
    assert frame.null_count().sum_horizontal().item() == 0
    assert set(frame["version"]) == set(contract.versions) == set(VERSIONS)
    assert set(frame["program_id"]) == {BOREAL} and set(frame["period"]) <= set(PERIODS)
    assert CSV.read_bytes().count(b"\r") == 0
    (amount,) = [c for c in doc["columns"] if c["type"] == "numeric"]
    assert set(amount["additive_over"]) == set(doc["grain"]) - {doc["version_dimension"]["column"]}, \
        "an amount never adds across versions"


def test_the_sandbox_names_the_program_and_erin_is_never_a_reader():
    """The reader grant is not here until the dataset is in the directory: the sync refuses the whole grant
    file while one row names a dataset that is not. When it lands, alice reads and erin does not."""
    declared = [i for p in sorted(INSTANCES.glob("*.yaml")) for i in raw(p)["instances"]]
    assert [i["class"] for i in declared if i["instance_id"] == BOREAL] == ["Program"]
    members = raw(REPO / "policy" / "program_members.yaml")["programs"][BOREAL]["grant_to"]
    grants = raw(REPO / "policy" / "asset_grants.yaml")["grants"]
    readers = [g["subject"] for g in grants if g["asset"] == URN_VER]
    assert set(members) == {"alice@example.com", "erin@example.com"}
    assert set(readers) <= {"alice@example.com"}
