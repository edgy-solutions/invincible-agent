"""The contributor's guide is loaded as written (2026-12-05).

`docs/contracts/the-contributors-guide.md` carries four examples in fenced blocks whose first line is
`# loads-as: <kind>`, quotes every refusal beside an HTML comment naming its `path::Name`, and states two numbers
(the group cap and the largest `group_by`). This file takes the blocks, the quotes and the numbers out of the guide
text at test time (nothing is copied here) and checks each against the code:

- every tagged kind is present exactly once;
- the contract loads through the real reader with no problems, in the new form, with the dimensions the prose names;
- the calendar loads, and the contract names it;
- the measure row loads through the engine's own loader with `group_by_max` and `filterable` as declared, asks a
  grouped question, and (control) refuses `not_additive` once `bcwp`'s `additive_over` is cut;
- the selection file loads through the real loader;
- every quoted refusal's fragments are inside a definition the comment beside it names (a function, a class, a
  module constant or a template `define`), no cite names a line number, in a comment or in prose, every
  prose `path::Name` names one definition, and a prose cite in any other form (no backticks) is refused;
- the two numbers equal `grouping.MAX_GROUPS` and `grouping.MAX_GROUP_BY`.
"""

from __future__ import annotations

import ast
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

# -- the guide ----------------------------------------------------------------------------------------------

_FENCE = re.compile(r"```(yaml|csv)\n(.*?)```", re.S)
_TAG = re.compile(r"\A# loads-as: (\w+)\n")
_COMMENT = re.compile(r"<!-- (\S+?)::([\w.\-]+(?:,[\w.\-]+)*) -->")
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
#
# A quote is anchored to a NAME, never to a line number: lines move whenever a PR adds code above them, and a cite
# by line went red on PRs that had touched nothing the guide says. The comment beside a quote is
# `<!-- path::Name[,Name] -->`; a Name is the dotted qualname of a def / async def / class, the target of a
# module-level assignment (a constant), or, in a `.tpl`, the name in a `define "<name>"` action.

def _children(node: ast.AST):
    """The statements directly under `node`, looking through anything that is not a statement (an `except`
    clause, a `match` case) so a definition inside a module-level `if` or `try` is found."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.stmt):
            yield child
        else:
            yield from _children(child)


def definitions(path: str, source: str) -> dict[str, list[tuple[int, int]]]:
    """`{name: [(first line, last line), ...]}` (1-based, inclusive) of every nameable definition in `source`, read as
    the file `path` would be. A name defined twice has two spans: the caller decides that is a red."""
    out: dict[str, list[tuple[int, int]]] = {}
    suffix = Path(path).suffix
    if suffix == ".py":
        def visit(parent: ast.AST, prefix: str, module_level: bool) -> None:
            for node in _children(parent):
                span = (node.lineno, node.end_lineno)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    qual = prefix + node.name
                    out.setdefault(qual, []).append(span)
                    visit(node, qual + ".", False)
                    continue
                if module_level and isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            out.setdefault(target.id, []).append(span)
                elif module_level and isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    out.setdefault(node.target.id, []).append(span)
                visit(node, prefix, module_level)
        visit(ast.parse(source), "", True)
    elif suffix == ".tpl":
        lines = source.splitlines()
        starts = [(i, m.group(1)) for i, text in enumerate(lines, 1) if (m := re.search(r'define "([^"]+)"', text))]
        for k, (i, name) in enumerate(starts):
            last = starts[k + 1][0] - 1 if k + 1 < len(starts) else len(lines)
            out.setdefault(name, []).append((i, last))
    else:
        raise ValueError(f"cannot resolve names in {suffix}")
    return out


def _repo_file(path: str) -> str:
    return (REPO / path).read_text(encoding="utf-8")


def quotes(text: str) -> tuple[list[tuple[int, list[str], str, list[str]]], int]:
    """`(guide line, fragments, path, names)` of each quote beside a `<!-- path::Name -->`; and the number of
    comments that sit beside no quote (skipped)."""
    out, unquoted = [], 0
    for n, line in enumerate(text.splitlines(), 1):
        m = _COMMENT.search(line)
        if m is None:
            continue
        head = line[:m.start()]
        spans = _DOUBLE.findall(head) or _SINGLE.findall(head.split("|", 1)[-1])
        fragments = [f.strip() for span in spans for f in span.split("...") if f.strip()]
        if not fragments:
            unquoted += 1
            continue
        out.append((n, fragments, m.group(1), m.group(2).split(",")))
    return out, unquoted


def cite_problems(text: str, read=_repo_file) -> list[str]:
    """Every quote whose fragment is not on a line inside a definition its comment names. A name that is not
    defined, or is defined more than once, is a problem of its own: an ambiguous name is never 'take the first'."""
    bad = []
    for n, fragments, path, names in quotes(text)[0]:
        try:
            source = read(path)
        except OSError:
            bad.append(f"guide line {n}: {path} does not exist")
            continue
        try:
            defs = definitions(path, source)
        except (ValueError, SyntaxError) as e:
            bad.append(f"guide line {n}: {e}")
            continue
        spans, resolved = [], True
        for name in names:
            got = defs.get(name, [])
            if not got:
                bad.append(f"guide line {n}: {name} is not defined in {path}")
                resolved = False
            elif len(got) > 1:
                bad.append(f"guide line {n}: {name} is defined {len(got)} times in {path}")
                resolved = False
            else:
                spans.append(got[0])
        if not resolved:
            continue
        lines = source.splitlines()
        for frag in fragments:
            spellings = (frag, frag.replace("{", "{{").replace("}", "}}"))   # an f-string writes a brace twice
            where = [i for i, t in enumerate(lines, 1) if any(s in t for s in spellings)]
            if any(a <= w <= b for w in where for a, b in spans):
                continue
            here = f"it is at line(s) {where}" if where else "it is not in the file at all"
            bad.append(f"guide line {n}: {frag!r} is not inside {','.join(names)} in {path} ({here})")
    return bad


_LOOKS_LIKE_A_CITE = re.compile(r"<!-- \S+?\.(?:py|tpl):")
_LINE_CITE = re.compile(r"<!-- \S+?\.(?:py|tpl):\d")
# prose that places code by line drifts the same way: "`.../measure_verbs.py`, around line 1210" was 110 lines off
# and so does `grouping.py:127` written in prose (four of those survived the first pass, all four then accurate)
_PROSE_LINE = re.compile(r"\.(?:py|tpl)(?::\d|`?[,:]? (?:around |near |at |on )?lines? \d)")
# a prose cite by name, `path::Name`: the name must resolve exactly as a comment's does
_PROSE_NAME = re.compile(r"`(\S+?\.(?:py|tpl))::([\w.\-]+)`")


def prose_name_problems(text: str, read=_repo_file) -> list[str]:
    """Every prose `path::Name` whose path does not exist or whose name is not defined exactly once there."""
    bad = []
    for n, line in enumerate(text.splitlines(), 1):
        for path, name in _PROSE_NAME.findall(line):
            try:
                got = definitions(path, read(path)).get(name, [])
            except OSError:
                bad.append(f"guide line {n}: {path} does not exist")
                continue
            if len(got) != 1:
                bad.append(f"guide line {n}: {name} is defined {len(got)} times in {path}")
    return bad


# Marks or spaces between the path and the `::` do not hide a cite.
_NAMES_CODE = re.compile(r"\.(?:py|tpl)[`*\s]*::")


def unread_prose_cites(text: str) -> list[int]:
    """Guide lines holding a `path::Name` that neither resolver reads: it is not a comment cite, and not alone
    in backticks. Refused, not resolved: without the backticks nothing marks where the name ends."""
    return [n for n, line in enumerate(text.splitlines(), 1)
            if _NAMES_CODE.search(_PROSE_NAME.sub("", _COMMENT.sub("", line)))]


def line_cites(text: str) -> list[int]:
    """Guide lines holding a cite by line number (the old form), or prose that places a file's code by line."""
    return [n for n, line in enumerate(text.splitlines(), 1) if _LINE_CITE.search(line) or _PROSE_LINE.search(line)]


def parse_problems(text: str) -> list[str]:
    """What would make the parser skip a cite in silence: a comment that looks like a cite and does not match
    `_COMMENT`, a comment beside no quote, and fewer quotes than comments."""
    lines = text.splitlines()
    bad = [f"guide line {n}: a comment that looks like a cite does not parse: {line.strip()[-80:]}"
           for n, line in enumerate(lines, 1) if _LOOKS_LIKE_A_CITE.search(line) and not _COMMENT.search(line)]
    found, unquoted = quotes(text)
    comments = sum(1 for line in lines if _COMMENT.search(line))
    if (len(found), unquoted) != (comments, 0):
        bad.append(f"{len(found)} quotes, {unquoted} unquoted, {comments} comments")
    return bad


def test_the_parser_finds_the_quotes():
    found, _unquoted = quotes(guide_text())
    # every cite-looking comment parses and is beside a quote the parser read, so none is skipped in silence
    assert parse_problems(guide_text()) == []
    assert len(found) >= 20, f"only {len(found)} quotes were found: a regex that matches nothing is a red"


def test_every_quoted_refusal_is_inside_a_definition_its_comment_names():
    assert len(quotes(guide_text())[0]) >= 20
    assert cite_problems(guide_text()) == []


def test_no_cite_names_a_line_number():
    assert line_cites(guide_text()) == []


def test_every_prose_cite_names_one_definition():
    text = guide_text()
    assert len(_PROSE_NAME.findall(text)) >= 4, "the prose cites by name were not found: a regex that matches nothing"
    assert prose_name_problems(text) == []
    assert unread_prose_cites(text) == [], "write a prose cite as `path::Name`, alone in backticks, so it is resolved"


def test_a_prose_cite_by_line_or_by_a_missing_name_is_refused():
    text = guide_text()
    prose = "`agent_fleet/finance_agent/grouping.py::check_additive`"
    assert text.count(prose) == 1
    at = text[:text.index(prose)].count("\n") + 1
    # the `file:NNN` form in prose, as four cites were written before
    assert line_cites(text.replace(prose, "`grouping.py:127`")) == [at]
    assert line_cites(text.replace(prose, "`agent_fleet/finance_agent/grouping.py:127`")) == [at]
    # a name that is gone
    assert prose_name_problems(text.replace(prose, "`agent_fleet/finance_agent/grouping.py::no_such_name`")) == [
        f"guide line {at}: no_such_name is defined 0 times in agent_fleet/finance_agent/grouping.py"]


@pytest.mark.parametrize("name", ["check_additive", "no_such_name"])
def test_a_prose_cite_outside_backticks_is_refused_whether_or_not_its_name_exists(name):
    text = guide_text()
    path = "agent_fleet/finance_agent/grouping.py"
    prose = f"`{path}::check_additive`"
    assert text.count(prose) == 1
    at = text[:text.index(prose)].count("\n") + 1
    comment = f"<!-- {path}::check_additive -->"
    for unread in (f"{path}::{name}", f"({path}::{name}).", f"`see {path}::{name}`", f"`{path}::{name}()`",
                   f"`{path}`::`{name}`", f"`{path}`::{name}", f"**{path}**::{name}", f"{path} :: {name}",
                   f"`{path} ::{name}`", f"helm/x/_helpers.tpl::{name}", f"<!-- see {path}::{name} -->",
                   # a good cite or a comment on the line does not exempt the rest of it
                   f"{prose} and {path}::{name}", f"{comment} {path}::{name} {comment}"):
        planted = text.replace(prose, unread)
        assert prose_name_problems(planted) == [], "the resolver reads this form now: it need not be refused"
        assert unread_prose_cites(planted) == [at], unread
    # the backticked form is the resolver's alone, so one cite is never reported by both
    backticked = text.replace(prose, f"`{path}::{name}`")
    assert unread_prose_cites(backticked) == []
    assert len(prose_name_problems(backticked)) == (name == "no_such_name")


def test_a_comment_cite_is_left_to_its_own_resolver():
    n, _fragments, path, _names = real_quote("grouping.py", "check_values")
    renamed = with_comment(guide_text(), n, f"{path}::no_such_name")
    assert unread_prose_cites(renamed) == []
    assert cite_problems(renamed) != []


# controls: each edits the REAL guide text (or feeds the real checker synthetic source) and must be refused by name

def with_comment(text: str, n: int, inner: str) -> str:
    """The guide with the comment on guide line `n` rewritten to `<!-- inner -->`."""
    lines = text.splitlines(keepends=True)
    assert lines[n - 1].count("<!-- ") == 1, n
    lines[n - 1] = re.sub(r"<!-- .*? -->", lambda _m: f"<!-- {inner} -->", lines[n - 1])
    return "".join(lines)


def real_quote(path_end: str, name: str):
    return next(q for q in quotes(guide_text())[0] if q[2].endswith(path_end) and q[3] == [name])


def test_a_fragment_outside_its_named_definition_is_refused():
    n, fragments, path, names = real_quote("grouping.py", "check_values")
    defs = definitions(path, _repo_file(path))
    lines = _repo_file(path).splitlines()
    other = next(k for k, v in defs.items()
                 if len(v) == 1 and k not in names and not any(f in "\n".join(lines[v[0][0] - 1:v[0][1]]) for f in fragments))
    assert cite_problems(guide_text()) == []
    problems = cite_problems(with_comment(guide_text(), n, f"{path}::{other}"))
    assert any(f"guide line {n}:" in p and "is not inside " + other in p for p in problems), problems


def test_a_name_that_is_not_defined_is_refused():
    n, _fragments, path, _names = real_quote("grouping.py", "check_values")
    problems = cite_problems(with_comment(guide_text(), n, f"{path}::no_such_name"))
    assert f"guide line {n}: no_such_name is not defined in {path}" in problems, problems


def _quote_of(path: str, names: str, frag: str) -> str:
    return f"| `{frag}` <!-- {path}::{names} -->\n"


def test_an_ambiguous_name_is_refused_never_the_first():
    both_branches = 'if SWITCH:\n    def f():\n        return "marker"\nelse:\n    def f():\n        return "other"\n'
    wrapped = 'def f():\n    return "marker"\n\nf = wrap(f)\n'
    for source in (both_branches, wrapped):
        assert len(definitions("m.py", source)["f"]) == 2
        problems = cite_problems(_quote_of("m.py", "f", "marker"), read=lambda p, s=source: s)
        assert problems == ["guide line 1: f is defined 2 times in m.py"], problems


def test_a_cite_by_line_number_is_found_and_does_not_parse():
    n = real_quote("grouping.py", "check_values")[0]
    mutated = with_comment(guide_text(), n, "agent_fleet/finance_agent/grouping.py:136")
    assert line_cites(mutated) == [n]
    assert any(f"guide line {n}:" in p for p in parse_problems(mutated)), parse_problems(mutated)
    typo = with_comment(guide_text(), n, "agent_fleet/finance_agent/grouping.py::check values")
    assert any(f"guide line {n}:" in p for p in parse_problems(typo)), parse_problems(typo)
    # prose that places code by line is found too (section 5.1 once said "around line 1210")
    text = guide_text()
    prose = "(`agent_fleet/finance_agent/measure_verbs.py`, in `_build`)"
    assert text.count(prose) == 1
    at = text[:text.index(prose)].count("\n") + 1
    assert line_cites(text.replace(prose, "(`agent_fleet/finance_agent/measure_verbs.py`, around line 1210)")) == [at]


_SYNTHETIC = '''def top():
    return "in-top"


class Box:
    def method(self):
        def inner():
            return "in-inner"
        return "in-method"


LIMIT = 3
CAP: int = 5
'''


def _check(source: str, path: str, names: str, frag: str) -> list[str]:
    return cite_problems(_quote_of(path, names, frag), read=lambda p: source)


def test_each_kind_of_name_resolves_to_its_span_and_holds_only_its_lines():
    defs = definitions("m.py", _SYNTHETIC)
    assert defs == {"top": [(1, 2)], "Box": [(5, 9)], "Box.method": [(6, 9)], "Box.method.inner": [(7, 8)],
                    "LIMIT": [(12, 12)], "CAP": [(13, 13)]}, defs
    for names, inside, outside in (("top", "in-top", "in-method"),
                                   ("Box.method", "in-method", "in-top"),
                                   ("Box.method.inner", "in-inner", "in-method"),
                                   ("LIMIT", "LIMIT = 3", "CAP: int"),
                                   ("CAP", "CAP: int = 5", "LIMIT = 3")):
        assert _check(_SYNTHETIC, "m.py", names, inside) == [], names
        problems = _check(_SYNTHETIC, "m.py", names, outside)
        assert len(problems) == 1 and f"is not inside {names} in m.py" in problems[0], (names, problems)
    # `method` is not a name on its own: it is `Box.method`; a member is not a top-level definition
    assert _check(_SYNTHETIC, "m.py", "method", "in-method") == ["guide line 1: method is not defined in m.py"]
    assert _check(_SYNTHETIC, "m.py", "inner", "in-inner") == ["guide line 1: inner is not defined in m.py"]
    # a class-body assignment and a local one are not constants
    assert "x" not in definitions("m.py", "class C:\n    x = 1\n\ndef g():\n    y = 2\n")
    assert "y" not in definitions("m.py", "class C:\n    x = 1\n\ndef g():\n    y = 2\n")


_TEMPLATE = '{{- define "a" -}}\nA\n{{- end -}}\n{{- define "b" -}}\nB\n'


def test_a_template_define_spans_to_the_next_define_or_the_end():
    assert definitions("x.tpl", _TEMPLATE) == {"a": [(1, 3)], "b": [(4, 5)]}
    assert _check(_TEMPLATE, "x.tpl", "b", "B") == []
    assert _check(_TEMPLATE, "x.tpl", "a", "A") == []
    problems = _check(_TEMPLATE, "x.tpl", "a", "B")
    assert len(problems) == 1 and "is not inside a in x.tpl" in problems[0], problems
    assert definitions("x.tpl", '{{ define "k-1.v" }}\nz\n') == {"k-1.v": [(1, 2)]}
    with pytest.raises(ValueError, match="cannot resolve names in .yaml"):
        definitions("x.yaml", "a: 1\n")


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
    for n, fragments, _path, _names in quotes(guide_text())[0]:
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
