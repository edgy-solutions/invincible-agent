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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import asset_inputs, fiscal_calendar, grouping, measure_verbs, variance_selection  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.utils import dataset_contracts  # noqa: E402
from tests.finance.test_fin_inputs_resolver import (  # noqa: E402,F401
    MeshUnavailable, NotEntitled, _clean_env, ticketed, token)

from tests.finance.test_a_program_declares_its_variance_selection import (  # noqa: E402,F401
    FN_EV, use_selection, world)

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

def frame(wps=None):
    """The contract's columns, one program, two control accounts, three work packages, two cost elements.
    `wps` is a `{work package: control account}` of one's own (the cap's provocation needs many)."""
    wps = wps or {"WP-1": "CA-1", "WP-2": "CA-1", "WP-3": "CA-2"}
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

    def make(contract_edit=lambda t: t, row_edit=lambda t: t, wps=None):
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
        df = frame(wps)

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
    cap += re.findall(r"The cap is \*\*(\d+) groups\*\* for these rows\.", text)
    cap += re.findall(r"Only the (\d+) for series and state rows exists\.", text)
    assert len(cap) == 3, cap
    assert {int(c) for c in cap} == {grouping.MAX_GROUPS}
    largest = re.findall(r"`max` is missing, zero, above (\d+) or not an integer \| an integer from 1 to (\d+) \|", text)
    largest += re.findall(r"it is an integer from 1 to (\d+) ``", text)
    flat = [int(x) for t in largest for x in (t if isinstance(t, tuple) else (t,))]
    assert len(flat) == 3, largest
    assert set(flat) == {grouping.MAX_GROUP_BY}


# -- 8: every refusal of the two tables, provoked ---------------------------------------------------------------
#
# The sections "When it refuses" after 3.6 and after 4.3 each quote a refusal, name the cause in a column, and cite a
# line. Quoting a line that exists proves the words are in the code; it does not prove the cause the guide gives makes
# the code say them. Each row is provoked here: the guide's own tagged example, with the smallest edit that is the
# row's cause, is fed to the real loader (or asked through the engine) and the refusal must carry the quote. Each
# case also runs its control, the same input without the edit, and that must not refuse.

_TABLES = (("### 3.6", 3), ("### 4.3", 4))


def table_rows() -> dict[str, tuple[int, list[str]]]:
    """`{first fragment of the quote: (guide line, fragments)}` of every row of the two tables, read from the guide:
    the rows (a line that starts with `|` and ends its quote in a `path:line` comment) between each "### When it
    refuses" that follows `### 3.6` or `### 4.3` and the next heading or rule."""
    lines = guide_text().splitlines()
    spans, starts = [], [i for i, t in enumerate(lines) if t.startswith("### ")]
    for tag, _ in _TABLES:
        at = next(i for i in starts if lines[i].startswith(tag))
        here = next(i for i in starts if i > at)
        assert lines[here] == "### When it refuses", (tag, lines[here])
        end = next(i for i in range(here + 1, len(lines)) if lines[i].startswith("#") or lines[i] == "---")
        spans.append((here + 1, end + 1))
    out: dict[str, tuple[int, list[str]]] = {}
    for n, fragments, _path, _cited in quotes()[0]:
        if any(a <= n <= b for a, b in spans) and lines[n - 1].startswith("|"):
            assert fragments[0] not in out, f"two rows begin {fragments[0]!r}"
            out[fragments[0]] = (n, fragments)
    return out


def test_the_tables_are_read_whole():
    rows = table_rows()
    assert len(rows) >= 20, f"only {len(rows)} rows: a span that matches nothing is a red"


@dataclass(frozen=True)
class P:
    """One provocation. `kind`: contract | row | selection (a load or start refusal, raised), request (a 422 through
    the measure route), ask (a 422 of the variance route). `edit` is the cause (a function of the guide's text, or for
    `request` a dict of `contract`/`row`/`wps`); `params` the request; `control` the passing variant (a dict of the
    same keys, `edit` and `params`; its absence is the guide's example as written, asked with the same `params`)."""
    key: str
    id: str
    kind: str
    edit: Any = None
    params: Any = None
    control: Any = None


def replacing(old: str, new: str):
    return lambda text: sub(text, old, new)


def cutting_thresholds(text: str) -> str:
    assert text.count("thresholds:") == 1
    return text[:text.index("thresholds:")]


COST_ELEMENT = '  cost_element: {label: "Cost element", refers_to: attribute}\n'
BCWS = ("{name: bcws, type: numeric, unit: USD, required: true, nullable: false, "
        "additive_over: [work_package, cost_element, period]}")
SEL_AMOUNT = '  cv_current: {amount: "50000"}\n'
SEL_BOTH = '  sv_cumulative: {amount: "100000", percent: "10", rule: either}\n'


def selection_with(*pairs):
    """The guide's selection file with each `(old, new)` made once, as the one file `np_meridian.yaml`."""
    def edit(text):
        for old, new in pairs:
            text = sub(text, old, new)
        return {"np_meridian.yaml": text}
    return edit


def twice(text):
    return {"np_meridian.yaml": text, "np_meridian_again.yaml": text}


def program_of(program):
    return lambda text: sub(text, "program_id: NP-MERIDIAN\n", f"program_id: {program}\n")


def _p(key, id_, kind, edit=None, params=None, control=None):
    return P(key, id_, kind, edit, params, control)


PROVOCATIONS: dict[str, list[P]] = {}


def provoke(key, *cases):
    assert key not in PROVOCATIONS, key
    PROVOCATIONS[key] = list(cases)


GB_CA = {"group_by": ["control_account"]}

provoke("the contract mixes the old and the new form:",
        _p("", "scope is a bare column name", "contract",
           replacing('scope: {column: program_id, refers_to: {class: "http://invincible-agent/fin#Program"}}',
                     "scope: program_id")))
provoke("declares no refers_to; it never defaults to `attribute`",
        _p("", "a dimensions entry has no refers_to", "contract", replacing(COST_ELEMENT, '  cost_element: {label: "Cost element"}\n')))
provoke("declares no label",
        _p("", "a dimensions entry has no label", "contract", replacing(COST_ELEMENT, "  cost_element: {refers_to: attribute}\n")),
        _p("", "the period block has no label", "contract", replacing('  label: "Period"\n', "")))
provoke("dimensions has no entry for column(s)",
        _p("", "an extra key has no dimensions entry", "contract", replacing(COST_ELEMENT, "")))
provoke("is personal data; a dimension's values are",
        _p("", "a personal_data column is a dimension", "contract",
           replacing(COST_ELEMENT, COST_ELEMENT + '  owner_email: {label: "Owner", refers_to: attribute}\n')))
provoke("is neither `{class: <URI>}` nor `attribute`",
        _p("", "refers_to is another word", "contract", replacing(COST_ELEMENT, '  cost_element: {label: "Cost element", refers_to: entity}\n')),
        _p("", "refers_to is a CURIE", "contract", replacing(COST_ELEMENT, '  cost_element: {label: "Cost element", refers_to: "fin:CostElement"}\n')))
provoke("is additive over",
        _p("", "additive_over names an undeclared column", "contract",
           replacing(BCWS, BCWS.replace("period]}", "period, region]}"))))
provoke("row {mid!r}: group_by/filter: only a dataset series row or a state row",
        _p("", "group_by on a row that is not drawn as a series", "row", replacing("shape: MULTI_SERIES", "shape: WATERFALL")))
provoke("inputs.params.group_by.max is",
        _p("", "max is above the largest", "row", lambda t: sub(t, "max: 2}", f"max: {grouping.MAX_GROUP_BY + 1}}}")),
        _p("", "max is zero", "row", replacing("max: 2}", "max: 0}")),
        _p("", "max is not an integer", "row", replacing("max: 2}", 'max: "2"}')),
        _p("", "max is missing", "row", replacing("group_by: {dimensions: declared, max: 2}", "group_by: {dimensions: declared}")))
provoke('{"refused": "bad_control",',
        _p("", "group_by repeats a dimension", "request", {}, {"group_by": ["cost_element", "cost_element"]},
           {"params": {"group_by": ["cost_element", "work_package"]}}),
        _p("", "group_by is not a list", "request", {}, {"group_by": "cost_element"},
           {"params": {"group_by": ["cost_element"]}}),
        _p("", "a filter has an empty in", "request", {}, {"filter": [{"dimension": "cost_element", "in": []}]},
           {"params": {"filter": [{"dimension": "cost_element", "in": ["LAB"]}]}}),
        _p("", "a filter names a dimension twice", "request", {},
           {"filter": [{"dimension": "cost_element", "in": ["LAB"]}, {"dimension": "cost_element", "in": ["MAT"]}]},
           {"params": {"filter": [{"dimension": "cost_element", "in": ["LAB"]}]}}))
provoke('{"refused": "dimension_not_offered",',
        *[_p("", f"group_by names {why}", "request", {}, {"group_by": [col]}, {"params": {"group_by": ["cost_element"]}})
          for why, col in (("a personal column", "owner_email"), ("the scope", "program_id"), ("the period", "period"),
                           ("a column no dimension declares", "program_name"), ("an unknown name", "no_such_column"))],
        _p("", "a filter names a personal column", "request", {}, {"filter": [{"dimension": "owner_email", "in": ["o@example.com"]}]},
           {"params": {"filter": [{"dimension": "cost_element", "in": ["LAB"]}]}}))
provoke('{"refused": "value_not_offered",',
        _p("", "a filter value is in no readable row", "request", {}, {"filter": [{"dimension": "cost_element", "in": ["TRAVEL"]}]},
           {"params": {"filter": [{"dimension": "cost_element", "in": ["LAB"]}]}}))
provoke('{"refused": "not_additive",',
        _p("", "bcwp is not additive over cost_element", "request", {"contract": cut_bcwp_cost_element}, GB_CA))
provoke('{"refused": "overlay_input_too_large"}',
        # two cost elements to a work package: `2 * n` groups of (work_package, cost_element)
        _p("", "more than MAX_GROUPS groups", "request",
           {"wps": {f"WP-{i}": "CA-1" for i in range(grouping.MAX_GROUPS // 2 + 1)}}, {"group_by": ["work_package", "cost_element"]},
           {"edit": {"wps": {f"WP-{i}": "CA-1" for i in range(grouping.MAX_GROUPS // 2)}}}))
provoke("unknown key(s)", _p("", "a key no form uses", "selection", selection_with(("level: control_account\n", "level: control_account\nflavour: sweet\n"))))
provoke("is not allowed with form",
        _p("", "count with form: threshold", "selection", selection_with(("level: control_account\n", "level: control_account\ncount: 3\n"))))
provoke("form 'count' requires `count`",
        _p("", "form: count with no count", "selection",
           lambda t: {"np_meridian.yaml": sub(cutting_thresholds(t), "form: threshold", "form: count")}))
provoke("must be a decimal STRING (a YAML number is refused)",
        _p("", "a bound written as a number", "selection", selection_with((SEL_AMOUNT, "  cv_current: {amount: 50000}\n"))))
provoke("unknown category",
        _p("", "a threshold key is not a category", "selection", selection_with((SEL_AMOUNT, '  cv_total: {amount: "50000"}\n'))))
provoke("holds both bounds and needs `rule`",
        _p("", "amount and percent with no rule", "selection", selection_with((SEL_BOTH, '  sv_cumulative: {amount: "100000", percent: "10"}\n'))))
provoke("holds one bound, and `rule` combines two",
        _p("", "a rule with one bound", "selection", selection_with((SEL_AMOUNT, '  cv_current: {amount: "50000", rule: both}\n'))))
provoke("declare the same program_id", _p("", "two files, one program, one directory", "selection", twice))
provoke("selection_not_declared",
        _p("", "the program has no file", "ask", replacing("program_id: NP-MERIDIAN\n", "program_id: NP-OTHER\n")))
provoke("selection_level_not_held",
        _p("", "level is not a level of the row", "ask", replacing("level: control_account\n", "level: wbs_9\n")),
        _p("", "level is below the control account", "ask", replacing("level: control_account\n", "level: work_package\n")))


def test_every_row_of_the_two_tables_has_a_provocation_and_every_provocation_a_row():
    assert set(table_rows()) == set(PROVOCATIONS), (
        f"rows with no provocation: {sorted(set(table_rows()) - set(PROVOCATIONS))}; "
        f"provocations with no row: {sorted(set(PROVOCATIONS) - set(table_rows()))}")


CASES = [pytest.param(key, case, id=f"{key[:40]} | {case.id}") for key, cases in PROVOCATIONS.items() for case in cases]


def wording(fragment: str) -> str:
    return fragment.replace("{mid!r}", repr(MEASURE))


def refused_name(fragments: list[str]) -> str:
    m = re.search(r'"refused": "(\w+)"', fragments[0])
    return m.group(1) if m else fragments[0]


def edited_post(build, edit, params):
    edit = edit or {}
    post = build(contract_edit=edit.get("contract", lambda t: t), row_edit=edit.get("row", lambda t: t), wps=edit.get("wps"))
    return post(params)


@pytest.mark.parametrize("key,case", CASES)
def test_each_refusal_is_provoked_by_the_cause_its_row_names(key, case, request, tmp_path):
    fragments = table_rows()[key][1]
    if case.kind == "contract":
        d = tmp_path / "c"
        d.mkdir()
        (d / "np_meridian_costs.yaml").write_text(guide_blocks()["dataset_contract"], encoding="utf-8", newline="\n")
        assert "np_meridian_costs" in dataset_contracts.load_contracts(d / "np_meridian_costs.yaml"), "control"
        (d / "np_meridian_costs.yaml").write_text(case.edit(guide_blocks()["dataset_contract"]), encoding="utf-8", newline="\n")
        with pytest.raises(ValueError) as info:
            dataset_contracts.load_contracts(d / "np_meridian_costs.yaml")
        assert all(wording(f) in str(info.value) for f in fragments), (fragments, str(info.value))
    elif case.kind == "row":
        build = request.getfixturevalue("build")
        build()                                                    # control: the row as written loads
        with pytest.raises(ValueError) as info:
            build(row_edit=case.edit)
        assert all(wording(f) in str(info.value) for f in fragments), (fragments, str(info.value))
    elif case.kind == "selection":
        good, bad = tmp_path / "good", tmp_path / "bad"
        good.mkdir(), bad.mkdir()
        (good / "np_meridian.yaml").write_text(guide_blocks()["variance_selection"], encoding="utf-8", newline="\n")
        assert list(variance_selection.load_selections([good])) == [PROGRAM], "control"
        for name, text in case.edit(guide_blocks()["variance_selection"]).items():
            (bad / name).write_text(text, encoding="utf-8", newline="\n")
        with pytest.raises(variance_selection.VarianceSelectionError) as info:
            variance_selection.load_selections([bad])
        assert all(wording(f) in str(info.value) for f in fragments), (fragments, str(info.value))
    elif case.kind == "request":
        build = request.getfixturevalue("build")
        control = case.control or {}
        status, env = edited_post(build, control.get("edit"), control.get("params", case.params))
        assert status == 200, ("control", env)
        status, env = edited_post(build, case.edit, case.params)
        assert status == 422 and env["detail"]["refused"] == refused_name(fragments), (status, env)
    else:
        assert case.kind == "ask", case.kind
        world = request.getfixturevalue("world")
        monkeypatch = request.getfixturevalue("monkeypatch")
        # the guide's file, for the program this engine serves (the only edit of the control)
        mine = guide_blocks()["variance_selection"]
        use_selection(monkeypatch, world.tmp / "control", {"np.yaml": mine})
        status, env = world.ask(FN_EV, PROGRAM, "FY26-05")
        assert status == 200, ("control", env)
        use_selection(monkeypatch, world.tmp / "cause", {"np.yaml": case.edit(mine)})
        status, env = world.ask(FN_EV, PROGRAM, "FY26-05")
        # the variance route's body names the refusal under `error`, not `refused`
        assert status == 422 and env["detail"]["error"] == refused_name(fragments), (status, env)
