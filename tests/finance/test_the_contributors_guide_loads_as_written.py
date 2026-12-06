"""The contributor's guide is loaded as written (2026-12-05).

`docs/contracts/the-contributors-guide.md` carries four examples in fenced blocks whose first line is
`# loads-as: <kind>`, quotes every refusal beside an HTML comment naming its `path:line`, and states two numbers
(the group cap and the largest `group_by`). This file takes the blocks, the quotes and the numbers out of the guide
text at test time (nothing is copied here) and checks each against the code:

- every tagged kind is present exactly once;
- the contract loads through the real reader with no problems, in the new form, with the dimensions the prose names;
- the calendar loads, and the contract names it;
- the measure row loads through the engine's own loader with `group_by_max` and `filterable` as declared, asks a
  grouped question, and (control) refuses `not_additive` once `bcwp`'s `additive_over` is cut;
- the selection file loads through the real loader;
- every quoted refusal's fragments are in the cited file within 40 lines of a cited line;
- the two numbers equal `grouping.MAX_GROUPS` and `grouping.MAX_GROUP_BY`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, fiscal_calendar, grouping, measure_verbs, variance_selection  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.utils import dataset_contracts  # noqa: E402
from tests.finance.test_fin_inputs_resolver import (  # noqa: E402,F401
    MeshUnavailable, NotEntitled, _clean_env, ticketed, token)

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "docs" / "contracts" / "the-contributors-guide.md"
KINDS = ("dataset_contract", "calendar", "measure_verb", "variance_selection")
URN = "urn:li:dataset:(urn:li:dataPlatform:s3,np_meridian_costs,PROD)"
PROGRAM, WHO = "NP-MERIDIAN", "alice@example.com"
MEASURE = "fin_np_cumulative_by"
NEAR = 40

# -- the guide ----------------------------------------------------------------------------------------------

_FENCE = re.compile(r"```(yaml|csv)\n(.*?)```", re.S)
_TAG = re.compile(r"\A# loads-as: (\w+)\n")
_COMMENT = re.compile(r"<!-- (\S+?):(\d+(?:,\d+)*) -->")
_DOUBLE = re.compile(r"``(.+?)``", re.S)
_SINGLE = re.compile(r"`([^`]+)`")


def guide_text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def guide_blocks() -> dict[str, str]:
    """`{kind: body}` of the `# loads-as:` blocks (the tag line removed). A kind missing, or given twice, is a red."""
    found: dict[str, str] = {}
    for _lang, body in _FENCE.findall(guide_text()):
        tag = _TAG.match(body)
        if tag is None:
            continue
        assert tag.group(1) not in found, f"{tag.group(1)} is given twice"
        found[tag.group(1)] = body[tag.end():]
    missing = [k for k in KINDS if k not in found]
    assert not missing, f"the guide has no `# loads-as:` block of kind {missing}: an arm that checks nothing is a red"
    assert set(found) == set(KINDS), set(found) - set(KINDS)
    return found


def sub(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, (text.count(old), old)
    return text.replace(old, new)


def cut_bcwp_cost_element(contract: str) -> str:
    """`bcwp` no longer lists `cost_element` (the guide's section 3.3 'Refused' case)."""
    out, n = re.subn(r"(name: bcwp.*?additive_over: )\[work_package, cost_element, period\]",
                     r"\1[work_package, period]", contract)
    assert n == 1
    return out


# -- 1 -----------------------------------------------------------------------------------------------------

def test_the_guide_has_every_kind_of_block_and_each_given_once():
    assert set(guide_blocks()) == set(KINDS)


# -- 2, 3, 5: the blocks load through the real readers -----------------------------------------------------

def test_the_contract_loads_through_the_real_reader_with_no_problems(tmp_path):
    (tmp_path / "np_meridian_costs.yaml").write_text(guide_blocks()["dataset_contract"], encoding="utf-8")
    contract = dataset_contracts.load_contracts(tmp_path / "np_meridian_costs.yaml")["np_meridian_costs"]
    # `contract_problems` holds a contract to the state built-ins' roles (this series-row contract declares none), so the
    # check that applies is the roles-independent half: dimensions, scope and classes.
    assert asset_inputs._generic_problems(contract) == []
    assert contract.form == "new"
    assert [c for c, _, _ in contract.dimension_decls] == ["control_account", "work_package", "cost_element"]
    assert contract.hierarchy == ("control_account", "work_package")
    assert grouping.declared_dimensions(contract, row_params=["program_id"]) == (
        "control_account", "work_package", "cost_element")      # the guide: owner_email, program_id are not offered
    assert contract.personal == {"owner_email"}
    assert contract.additive_over["bcwp"] == ("work_package", "cost_element", "period")


def test_the_calendar_loads_and_the_contract_names_it(tmp_path):
    (tmp_path / "np_meridian_fy.yaml").write_text(guide_blocks()["calendar"], encoding="utf-8")
    cal = fiscal_calendar.load_calendars([tmp_path])["np_meridian_fy"]
    assert cal.labels == ("FY27-M01", "FY27-M02", "FY27-M03")
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "np_meridian_costs.yaml").write_text(guide_blocks()["dataset_contract"], encoding="utf-8")
    assert dataset_contracts.load_contracts(tmp_path / "c" / "np_meridian_costs.yaml")["np_meridian_costs"].calendar == "np_meridian_fy"


def test_the_selection_file_loads_through_the_real_loader(tmp_path):
    (tmp_path / "np_meridian.yaml").write_text(guide_blocks()["variance_selection"], encoding="utf-8")
    sel = variance_selection.load_selections([tmp_path])[PROGRAM]
    assert sel.form == "threshold" and sel.level == "control_account"
    assert [c for c, _ in sel.thresholds] == ["cv_current", "sv_cumulative"]


# -- 4: the measure row, over the contract and calendar, through the engine ---------------------------------

def frame():
    """The contract's columns, one program, two control accounts, three work packages, two cost elements."""
    wps = {"WP-1": "CA-1", "WP-2": "CA-1", "WP-3": "CA-2"}
    rows = []
    for wp, ca in wps.items():
        for ce in ("LAB", "MAT"):
            for i, p in enumerate(("FY27-M01", "FY27-M02", "FY27-M03"), 1):
                rows.append({"program_id": PROGRAM, "program_name": "Meridian", "program_bac": 1000.0,
                             "control_account": ca, "work_package": wp, "cost_element": ce, "period": p,
                             "bcws": 10.0 * i, "bcwp": 8.0 * i, "acwp": 9.0 * i, "status_period": "FY27-M02",
                             "owner_email": "o@example.com"})
    return pl.DataFrame(rows)


@pytest.fixture
def build(tmp_path, monkeypatch):
    """`make(contract)` lays the guide's blocks out as the engine reads overlays and returns `post`."""
    stack = []

    def make(contract_edit=lambda t: t, row_edit=lambda t: t):
        b = guide_blocks()
        for d in ("contracts", "fin_calendar", "measure_verbs"):
            (tmp_path / d).mkdir(exist_ok=True)
        (tmp_path / "contracts" / "np_meridian_costs.yaml").write_text(contract_edit(b["dataset_contract"]),
                                                                      encoding="utf-8", newline="\n")
        (tmp_path / "fin_calendar" / "np_meridian_fy.yaml").write_text(b["calendar"], encoding="utf-8", newline="\n")
        (tmp_path / "measure_verbs" / f"{MEASURE}.yaml").write_text(row_edit(b["measure_verb"]), encoding="utf-8", newline="\n")
        monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path / "contracts"))
        monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", str(tmp_path / "fin_calendar"))
        monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(tmp_path / "measure_verbs"))
        monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
        fiscal_calendar._cache.clear()
        rows = engine._load_declared()
        monkeypatch.setattr(engine, "DECLARED", rows)
        monkeypatch.setitem(engine.VERB_TO_FN, "mesh:" + rows[MEASURE].verb, MEASURE)
        monkeypatch.setattr(engine, "can_view_program",
                            lambda program, caller_id, **kw: program == PROGRAM and caller_id == WHO)
        monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"PROGRAM_FINANCE"}))
        df = frame()

        class Gate:
            def load(self):
                class Client:
                    def __init__(self, **kw):
                        self.who = kw["originator_email"]

                    def get_dataframe_with_ticket(self, urn):
                        if urn != URN or self.who != WHO:
                            raise NotEntitled("refused")
                        return ticketed(df.lazy(), urn, 1)
                return Client, NotEntitled, MeshUnavailable
        monkeypatch.setattr(engine.asset_inputs, "_load_client", Gate().load)
        client = TestClient(engine.app)
        stack.append(client)
        client.__enter__()

        def post(params=None):
            r = client.post(f"/measure/{MEASURE}", json={"params": {"program_id": PROGRAM, **(params or {})},
                                                         "user_email": WHO},
                            headers={"Authorization": f"Bearer {token(WHO)}"})
            return r.status_code, r.json()
        post.rows = rows
        return post

    yield make
    for c in stack:
        c.__exit__(None, None, None)
    fiscal_calendar._cache.clear()


def test_the_measure_row_loads_as_declared_and_answers_a_grouped_question(build):
    post = build()
    row = post.rows[MEASURE]
    assert row.group_by_max == 2 and row.filterable is True
    status, env = post({"group_by": ["control_account"]})
    assert status == 200, env
    assert {r["group"]["control_account"] for r in env["rows"]} == {"CA-1", "CA-2"}
    assert all(r["group"].keys() == {"control_account"} for r in env["rows"])
    assert env["controls"] == {"group_by": ["control_account"], "filter": []}
    # the guide: `cost_element` is offered, `owner_email` and `program_id` are not
    assert post({"group_by": ["cost_element"]})[0] == 200
    for column in ("owner_email", "program_id"):
        status, env = post({"group_by": [column]})
        assert status == 422 and env["detail"]["refused"] == "dimension_not_offered", column


def test_cutting_bcwps_additive_over_refuses_the_same_request_not_additive(build):
    post = build(cut_bcwp_cost_element)
    status, env = post({"group_by": ["control_account"]})
    assert status == 422
    assert env["detail"] == {"refused": "not_additive", "keyword": "bcwp", "column": "bcwp", "over": "cost_element"}
    # control: grouping by cost_element collapses nothing the column lacks, so it answers (the guide's fix)
    assert post({"group_by": ["work_package", "cost_element"]})[0] == 200


# -- 6: every quoted refusal ---------------------------------------------------------------------------------

def quotes() -> tuple[list[tuple[int, list[str], str, list[int]]], int]:
    """`(guide line, fragments, path, cited lines)` of each quote beside a `<!-- path:line -->`; and the number of
    comments that sit beside no quote (skipped)."""
    out, unquoted = [], 0
    for n, line in enumerate(guide_text().splitlines(), 1):
        m = _COMMENT.search(line)
        if m is None:
            continue
        head = line[:m.start()]
        spans = _DOUBLE.findall(head) or _SINGLE.findall(head.split("|", 1)[-1])
        fragments = [f.strip() for span in spans for f in span.split("...") if f.strip()]
        if not fragments:
            unquoted += 1
            continue
        out.append((n, fragments, m.group(1), [int(x) for x in m.group(2).split(",")]))
    return out, unquoted


def test_the_parser_finds_the_quotes():
    found, unquoted = quotes()
    comments = sum(1 for line in guide_text().splitlines() if _COMMENT.search(line))
    # every `path:line` comment is beside a quote the parser read, so none is skipped in silence
    assert (len(found), unquoted) == (comments, 0), (len(found), unquoted, comments)
    assert len(found) >= 20, f"only {len(found)} quotes were found: a regex that matches nothing is a red"


def test_every_quoted_refusal_is_in_its_file_within_forty_lines_of_a_cited_line():
    found, unquoted = quotes()
    assert len(found) >= 20, (len(found), unquoted)
    bad = []
    for n, fragments, path, cited in found:
        f = REPO / path
        if not f.is_file():
            bad.append(f"guide line {n}: {path} does not exist")
            continue
        lines = f.read_text(encoding="utf-8").splitlines()
        for frag in fragments:
            spellings = (frag, frag.replace("{", "{{").replace("}", "}}"))   # an f-string writes a brace twice
            where = [i for i, text in enumerate(lines, 1) if any(s in text for s in spellings)]
            if not where:
                bad.append(f"guide line {n}: {frag!r} is not in {path}")
            elif not any(abs(w - c) <= NEAR for w in where for c in cited):
                bad.append(f"guide line {n}: {frag!r} is at {where} in {path}, not within {NEAR} of {cited}")
    assert not bad, "\n".join(bad)


# -- 7: the two numbers ----------------------------------------------------------------------------------------

def test_the_loader_takes_the_largest_group_by_and_refuses_one_more(build):
    """The guide's limit is the loader's bound, provoked: MAX_GROUP_BY alone is a constant nothing else
    reads, so the guide sentence and the constant agreeing proves nothing about what loads."""
    def at(n):
        return lambda t: t.replace("group_by: {dimensions: declared, max: 2}", f"group_by: {{dimensions: declared, max: {n}}}")
    assert "max: 2}" in guide_blocks()["measure_verb"]
    post = build(row_edit=at(grouping.MAX_GROUP_BY))
    assert post.rows[MEASURE].group_by_max == grouping.MAX_GROUP_BY
    with pytest.raises(ValueError, match=r"it is an integer from 1 to \d+"):
        build(row_edit=at(grouping.MAX_GROUP_BY + 1))


def test_the_group_cap_and_the_largest_group_by_are_the_codes():
    text = guide_text()
    cap = re.findall(r"\| more than (\d+) groups \|", text)
    cap += re.findall(r"The cap is \*\*(\d+) groups\*\* for these series rows\.", text)
    cap += re.findall(r"Only the (\d+) for series rows exists\.", text)
    assert len(cap) == 3, cap
    assert {int(c) for c in cap} == {grouping.MAX_GROUPS}
    largest = re.findall(r"`max` is missing, zero, above (\d+) or not an integer \| an integer from 1 to (\d+) \|", text)
    largest += re.findall(r"it is an integer from 1 to (\d+) ``", text)
    flat = [int(x) for t in largest for x in (t if isinstance(t, tuple) else (t,))]
    assert len(flat) == 3, largest
    assert set(flat) == {grouping.MAX_GROUP_BY}
