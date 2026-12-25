"""The ranking serves its remainder as ONE row (fin_variance_drivers, the wire agreed with cortex 2026-11-23).

When `top_n` truncates, the answer's rows are the ranked rows and then exactly one `node_kind: "other"` row,
last, carrying `members` (the contributors it stands for). No row carries `withheld_*`. Every ranked row is
`node_kind: "item"`. Every amount opens to its rows: the other row opens to the union of its members' rows.

THE ORACLE IS THE FIXTURE'S CSV, read with `csv` and `Decimal`: the served frame is written to a CSV file and
every figure here is computed from that file alone. Nothing the engine computes is imported to compute it.
The goldens (`goldens/the_ranking_remainder_<contract>.json`) are master's envelopes for the same cases,
recorded BEFORE the change (ranking module 1.0.0): the ranked rows must be those rows, minus `withheld_*`.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_the_ranking_serves_its_remainder_as_one_row.py
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from tests.finance.test_a_ranked_driver_opens_to_its_rows import (  # noqa: E402,F401
    ALICE, FN, LEVELS, ONE, _clean_env, _doc, _tamper, answer, ask, call, download, page, serve, served,
    token, walk, world,
)

GOLDENS = Path(__file__).parent / "goldens"
OTHER_LABEL = "All other"
#: sha256 of the 1.0.0 ranking module's bytes (the git blob at 74b48f66): a value minted by it is stale.
SHA_1_0_0 = "a95555440f248bc283e3a09ccd12f658d1220602c41b46907ddf1af66ba74c23"

#: The cases the goldens were recorded for: (level, kind, window?, top_n).
CASES = [
    ("control_account", "cost", False, 2), ("control_account", "schedule", False, 1000),
    ("work_package", "cost", True, 2), ("work_package", "schedule", True, 1000),
    ("work_package", "schedule", False, 3), ("control_account", "cost", True, 1),
]


def _case_key(level, kind, windowed, top_n):
    return f"{level}|{kind}|{'two' if windowed else None}|{top_n}"


def _golden(world):
    return json.loads((GOLDENS / f"the_ranking_remainder_{world.contract.contract_id}.json")
                      .read_text(encoding="utf-8"))


# -- the oracle: the CSV, `csv` and `Decimal` -------------------------------------------------------------

class Oracle:
    """The ranking computed from a CSV of the served frame: rows of one program, in a window."""

    def __init__(self, world, tmp_path, window=None):
        path = tmp_path / "fixture.csv"
        world.one.write_csv(path)
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.rows = [r for r in rows if window is None or r["period"] in window]
        assert self.rows

    def contributions(self, level, kind):
        """`[(entity, contribution)]` over every entity, in first-seen order: cost is bcwp - acwp, schedule
        bcwp - bcws, summed exactly."""
        out: dict[str, Decimal] = {}
        for r in self.rows:
            d = Decimal(r["bcwp"]) - Decimal(r["acwp" if kind == "cost" else "bcws"])
            out[r[level]] = out.get(r[level], Decimal(0)) + d
        return list(out.items())

    def ranking(self, level, kind, top_n):
        """`(total, ranked, withheld)`: nonzero contributors by absolute contribution (stable), cut at `top_n`."""
        every = self.contributions(level, kind)
        total = sum((c for _, c in every), Decimal(0))
        nonzero = sorted([(e, c) for e, c in every if c], key=lambda ec: -abs(ec[1]))   # sorted() is stable
        return total, nonzero[:top_n], nonzero[top_n:]

    def keys(self, level, entities):
        return Counter((r["control_account"], r["work_package"], r["period"]) for r in self.rows
                       if r[level] in set(entities))


def _favourable(contribution):
    return None if contribution == 0 else contribution > 0


def _window(world, windowed):
    return [world.periods[3], world.periods[1]] if windowed else None


def _ask(world, level, kind, windowed, top_n):
    return ask(world, level, kind, _window(world, windowed), top_n)


def _oracle(world, tmp_path, windowed):
    return Oracle(world, tmp_path, _window(world, windowed))


def _others(rows):
    return [r for r in rows if r.get("node_kind") == "other"]


def _walk_keys(value, world):
    rows, total = walk(world, value, 500)
    return Counter((r["control_account"], r["work_package"], r["period"]) for r in rows), total


# -- 1. the figures are master's ----------------------------------------------------------------------------

def _strip(row):
    return {k: v for k, v in row.items() if not k.startswith("withheld_") and k not in ("drill",)}


@pytest.mark.parametrize("case", CASES)
def test_1_the_ranked_rows_are_the_goldens_rows_minus_the_withheld_pair(served, case):
    golden = _golden(served)[_case_key(*case)]
    env = _ask(served, *case)
    ranked = [r for r in env["rows"] if r.get("node_kind") != "other"]
    assert len(ranked) == len(golden["rows"]) and ranked
    for got, was in zip(ranked, golden["rows"]):
        assert got["node_kind"] == "item"
        assert {k: v for k, v in _strip(got).items() if k != "node_kind"} == _strip(was)
        assert got["row_count"] == was["row_count"] and isinstance(got["drill"], str)
    # `sources` and `data_provenance` carry the read's ticket number, which counts reads in the run
    skip = ("rows", "artifact_id", "sources", "data_provenance",
            "window", "window_source", "window_asked", "window_note",  # the answer now states its window; master did not
            "method_module")  # nor named the module that computed it (ADR-0053 §5)
    assert {k: v for k, v in env.items() if k not in skip} == {k: v for k, v in golden.items() if k not in skip}
    assert env["artifact_id"] != golden["artifact_id"], "the control: the rows as served changed, so does their hash"


# -- 2. the other row -----------------------------------------------------------------------------------------

TRUNCATING = [c for c in CASES if c[3] < 1000]


@pytest.mark.parametrize("case", TRUNCATING)
def test_2_a_truncating_answer_serves_exactly_one_other_row_last(served, tmp_path, case):
    level, kind, windowed, top_n = case
    golden = _golden(served)[_case_key(*case)]
    assert any("withheld_contributors" in r for r in golden["rows"]), "the control: master truncated this case"
    env = _ask(served, *case)
    rows = env["rows"]
    (other,) = _others(rows)
    assert rows[-1] is other or rows[-1] == other, "the other row is served last"
    assert len(rows) == len(golden["rows"]) + 1
    assert not {"rank", "entity_id", "instance_id", "instance_label", "value", "property_label",
                "bcws", "bcwp", "acwp", "technique", "note", "variance_total"} & set(other)
    total, ranked, withheld = _oracle(served, tmp_path, windowed).ranking(level, kind, top_n)
    members = other["members"]
    want = sum((c for _, c in withheld), Decimal(0))
    assert other["entity_name"] == OTHER_LABEL
    assert Decimal(other["contribution_exact"]) == want == sum((Decimal(m["contribution_exact"]) for m in members), Decimal(0))
    assert other["contribution"] == float(want.quantize(Decimal("0.01")))
    assert len(members) == golden["rows"][0]["withheld_contributors"] == len(withheld)
    assert Decimal(golden["rows"][0]["withheld_contribution_exact"]) == want
    assert [m["entity_id"] for m in members] == [e for e, _ in withheld], "the ranking's own order"
    assert [Decimal(m["contribution_exact"]) for m in members] == [c for _, c in withheld]
    assert all(m["contribution"] != 0 and m["entity_name"] for m in members), "no zero contributor, every member named"
    assert set(m["entity_id"] for m in members).isdisjoint(r["entity_id"] for r in rows[:-1])
    assert Decimal(other["share_of_total_exact"]) == want / total
    assert other["favourable"] is _favourable(want)
    assert (other["variance_kind"], other["value_unit"], other["scope_label"]) == (
        kind, rows[0]["value_unit"], rows[0]["scope_label"])
    assert [r["rank"] for r in rows[:-1]] == list(range(1, len(rows)))
    assert [r["entity_id"] for r in rows[:-1]] == [e for e, _ in ranked]


@pytest.mark.parametrize("kind", ["cost", "schedule"])
@pytest.mark.parametrize("largest", [-5, 5])
def test_2_the_other_rows_favourable_follows_the_sum_not_its_largest_member(served, tmp_path, kind, largest):
    """A tmp copy of the served frame, edited so the withheld tail is `largest`, then two members of the other
    sign, each 3 (in the dataset's units): the largest member points one way and the sum, which outweighs it,
    the other. The ranked row on top is bigger than any of them, and every other contributor nets to nothing."""
    scope, level = served.contract.scope, "control_account"
    every = Oracle(served, tmp_path).contributions(level, kind)
    assert len(every) >= 4
    rest = -3 if largest > 0 else 3
    targets = dict.fromkeys((e for e, _ in every), Decimal(0))
    head, *tail = [e for e, _ in every][:4]
    targets[head] = Decimal(100)
    for entity, amount in zip(tail, (largest, rest, rest)):
        targets[entity] = Decimal(amount)
    # move the cost's `acwp` / the schedule's `bcws` on each entity's first row so its sum is its target
    moved = "acwp" if kind == "cost" else "bcws"
    delta = {e: float(c - targets[e]) for e, c in every}
    first = (pl.col(scope) == ONE) & (pl.int_range(pl.len()).over([scope, level]) == 0)
    serve(served, served.frame.with_columns(
        pl.when(first).then(pl.col(moved) + pl.col(level).replace_strict(delta, default=0.0))
        .otherwise(pl.col(moved)).alias(moved)))
    total, ranked, withheld = Oracle(served, tmp_path).ranking(level, kind, 1)
    assert [e for e, _ in ranked] == [head] and len(withheld) == 3
    biggest, summed = withheld[0][1], sum((c for _, c in withheld), Decimal(0))
    assert (biggest, summed) == (Decimal(largest), Decimal(largest + 2 * rest))
    assert _favourable(biggest) is not _favourable(summed), "the control: the sum points the other way from its largest member"
    env = answer(served, level=level, variance_kind=kind, top_n=1)
    (other,) = _others(env["rows"])
    assert Decimal(other["contribution_exact"]) == summed
    assert other["favourable"] is _favourable(summed) is not _favourable(biggest)


@pytest.mark.parametrize("case", [c for c in CASES if c[3] == 1000])
def test_3_an_answer_that_is_not_truncated_has_no_other_row(served, case):
    env = _ask(served, *case)
    assert env["rows"] and not _others(env["rows"]) and all(r["node_kind"] == "item" for r in env["rows"])
    assert not any(r.get("members") for r in env["rows"])


def test_3_top_n_at_the_count_is_not_a_truncation_and_one_below_it_is(served, tmp_path):
    n = len(Oracle(served, tmp_path).ranking("control_account", "cost", 1000)[1])
    assert n >= 3
    assert not _others(answer(served, top_n=n)["rows"]), "n of n contributors: nothing is withheld"
    (other,) = _others(answer(served, top_n=n - 1)["rows"])
    assert len(other["members"]) == 1


def test_4_no_key_anywhere_in_the_envelope_is_a_withheld_key(served):
    def walk_keys(node):
        if isinstance(node, dict):
            for k, v in node.items():
                assert not str(k).startswith("withheld_"), k
                walk_keys(v)
        elif isinstance(node, list):
            for v in node:
                walk_keys(v)
    seen = 0
    for case in CASES:
        walk_keys(_ask(served, *case))
        seen += 1
    assert seen == len(CASES)


def test_4_zero_contributors_are_not_members(served, tmp_path):
    """Two control accounts contribute exactly nothing to a cost variance (acwp set to bcwp): they are
    dropped before ranking, so they are neither ranked nor members of the other row."""
    scope, level = served.contract.scope, "control_account"
    accounts = sorted(served.one[level].unique().to_list())[:2]
    frame = served.frame.with_columns(
        pl.when(pl.col(level).is_in(accounts)).then(pl.col("bcwp")).otherwise(pl.col("acwp")).alias("acwp"))
    serve(served, frame)
    oracle = Oracle(served, tmp_path)
    every = dict(oracle.contributions(level, "cost"))
    assert all(every[a] == 0 for a in accounts), "the control: both contribute nothing"
    env = answer(served, level=level, variance_kind="cost", top_n=2)
    (other,) = _others(env["rows"])
    served_ids = {r["entity_id"] for r in env["rows"][:-1]} | {m["entity_id"] for m in other["members"]}
    assert not served_ids & set(accounts) and len(served_ids) == len([c for c in every.values() if c])


# -- 5. every amount opens to its rows ----------------------------------------------------------------------------

@pytest.mark.parametrize("case", TRUNCATING)
def test_5_the_other_row_opens_to_the_union_of_its_members_rows(served, tmp_path, case):
    level, kind, windowed, top_n = case
    env = _ask(served, *case)
    (other,) = _others(env["rows"])
    oracle = _oracle(served, tmp_path, windowed)
    _, _, withheld = oracle.ranking(level, kind, top_n)
    want = oracle.keys(level, [e for e, _ in withheld])
    got, total = _walk_keys(other["drill"], served)
    assert got == want and total == sum(want.values()) == other["row_count"]
    assert other["row_count"] == sum(m["row_count"] for m in other["members"])
    for m in other["members"]:
        mine, n = _walk_keys(m["drill"], served)
        assert mine == oracle.keys(level, [m["entity_id"]]) and n == m["row_count"] > 0
    doc = _doc(other["drill"])
    assert doc["path"] == [] and doc["members"] == [[m["entity_id"]] for m in other["members"]]
    assert all(_doc(m["drill"])["members"] is None and _doc(m["drill"])["path"] == [m["entity_id"]]
               for m in other["members"])
    for r in env["rows"][:-1]:                                                  # the control: ranked rows open as before
        assert _walk_keys(r["drill"], served)[0] == oracle.keys(level, [r["entity_id"]])
    rows, _ = walk(served, other["drill"], 500)
    amount = sum((Decimal(r["bcwp_exact"]) - Decimal(r["acwp_exact" if kind == "cost" else "bcws_exact"])
                  for r in rows), Decimal(0))
    assert amount == Decimal(other["contribution_exact"])


def test_5_the_other_rows_drill_is_the_same_download_as_its_page(served):
    env = answer(served, level="work_package", top_n=2)
    (other,) = _others(env["rows"])
    r = download(served, ALICE, other["drill"])
    assert r.status_code == 200
    assert len(r.content.decode("utf-8").splitlines()) - 1 == other["row_count"]


def _refusals(served):
    env = answer(served, level="work_package", top_n=2)
    (other,) = _others(env["rows"])
    doc = _doc(other["drill"])
    ranked = _doc(env["rows"][0]["drill"])
    one, two = doc["members"][0], doc["members"][1]
    return other, doc, {
        "an empty path with no members": _tamper(doc, members=None),
        "a member path of length 2": _tamper(doc, members=[[*one, "x"], two]),
        "a duplicate member": _tamper(doc, members=[one, one]),
        "an empty members list": _tamper(doc, members=[]),
        "a non-empty path with members": _tamper(ranked, members=[one]),
        "a member that is not a path": _tamper(doc, members=[[], two]),
    }


def test_6_a_drill_shape_that_is_neither_form_is_refused_before_any_read(served):
    other, doc, invalid = _refusals(served)
    assert page(served, other["drill"])[0] == 200                               # the control
    gate = served.gate
    for what, value in invalid.items():
        before = len(gate.asked)
        got, body = page(served, value)
        assert (got, body["detail"]["error"]) == (400, "drill_invalid"), what
        dl = download(served, ALICE, value)
        assert (dl.status_code, dl.json()["detail"]["error"]) == (400, "drill_invalid"), what
        assert len(gate.asked) == before, f"{what}: the gate was asked"


def test_6_a_value_minted_under_the_1_0_0_module_is_stale_before_any_read(served):
    other, doc, _ = _refusals(served)
    gate = served.gate
    before = len(gate.asked)
    value = _tamper(doc, module_sha256=SHA_1_0_0)
    assert _doc(other["drill"])["module_sha256"] != SHA_1_0_0, "the control: the 2.0.0 module is another file"
    got, body = page(served, value)
    assert (got, body["detail"]["error"]) == (409, "drill_stale")
    assert download(served, ALICE, value).status_code == 409
    assert len(gate.asked) == before


def test_6_a_duplicate_path_in_the_members_is_the_only_member_the_page_would_have_counted_twice(served):
    """The control for the duplicate refusal: the same members, distinct, are served."""
    other, doc, _ = _refusals(served)
    one = doc["members"][0]
    assert page(served, _tamper(doc, members=[one]))[0] == 200
    assert page(served, _tamper(doc, members=[one, one]))[0] == 400


# -- 7. the consumers of the rows -----------------------------------------------------------------------------------

def _measures():
    from agent_fleet.finance_agent import measures
    return measures


def test_7_the_verdict_names_the_top_driver_never_the_other_row(served):
    m = _measures()
    env = answer(served, top_n=2)
    assert env["rows"][-1]["node_kind"] == "other"
    assert env["verdict"] == m.VERDICT[FN](env["rows"])
    assert OTHER_LABEL not in env["verdict"] and env["rows"][0]["entity_name"] in env["verdict"]
    only_other = [env["rows"][-1]]
    assert m.VERDICT[FN](only_other) is None, "an other row is not a driver, so it is nobody's verdict"


def test_7_a_rank_placeholder_never_reads_the_other_row(served):
    """`{rank3_label}` of a two-row ranking is served nothing: it is WITHHELD, never the other row's label
    (the served order's third row is the other row)."""
    m = _measures()
    env = answer(served, top_n=2)
    assert len(env["rows"]) == 3 and env["rows"][2]["node_kind"] == "other"
    done, withheld = m.explanations_for(FN, (("t", "{rank2_label} then {rank3_label}"),), env["rows"])
    assert not done and [w["id"] for w in withheld] == ["t"] and "{rank3_label}" in withheld[0]["reason"]
    done, _ = m.explanations_for(FN, (("t", "{rank2_label}"),), env["rows"])
    assert done[0]["text"] == env["rows"][1]["entity_name"]


def test_7_the_shipped_restatement_is_the_same_with_and_without_a_remainder(served):
    full = answer(served, top_n=1000)
    cut = answer(served, top_n=2)
    assert full["explanations"] == cut["explanations"] and cut["rows"][-1]["node_kind"] == "other"


# -- 8. the label ---------------------------------------------------------------------------------------------------

def test_8_the_module_label_is_the_trees_sink_label():
    from agent_fleet.finance_agent.measure_modules import variance_decomposition, variance_driver_ranking
    assert variance_driver_ranking.OTHER_LABEL == variance_decomposition.OTHER_LABEL == OTHER_LABEL
    assert variance_driver_ranking.VERSION == "2.0.0"
