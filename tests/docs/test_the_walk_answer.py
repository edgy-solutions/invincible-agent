"""The answer to a fixed walk is written from its rows by code: every word, citation and warning.

The first half goes through engine E's real route over the two store doubles. The second half gives
the writer rows no store holds yet. Rendering is checked with a real Markdown parser, because
"escaped" is a claim about what a reader sees.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/docs/test_the_walk_answer.py -q
"""
from __future__ import annotations

import ast
import importlib
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from markdown_it import MarkdownIt

from agent_fleet.utils import walk_answer as wa
from agent_fleet.utils.fixed_walks import PartialNotice, Piece, StepView, WalkResult
from tests.docs.test_the_data_module_reader import (  # noqa: F401  (two are fixtures)
    ASPECTS, INSTALL, ISOLATE, REMOVE, engine, manual, of, step_of)
from tests.test_engine_e_manual_walks import DOC, PROC, SEC, STEP, TERM, THEIRS, WARN, Store

ROOT = Path(__file__).resolve().parents[2]


def shown(markdown):
    """The words a reader sees, on one line."""
    out = []
    for token in MarkdownIt().parse(markdown):
        for t in token.children or ():
            assert t.type not in ("image", "link_open", "html_inline"), t
            out.append(t.content if t.type in ("text", "code_inline", "text_special") else " ")
        out.append(" ")
    return " ".join("".join(out).split())


def answer(reply):
    assert reply.status_code == 200
    return reply.json()["answer"]


# ── through the route ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("module", [REMOVE, INSTALL])
def test_every_step_is_there_whole_in_order_and_cited(manual, module):  # noqa: F811
    r = manual.ask("steps", module)
    words, at = shown(answer(r)["summary"]), -1
    for view in r.json()["steps"]:
        text = manual.store.nodes[view["id"]]["hasStepText"]
        found = words.index(f"{text} [1]")
        assert found > at
        at = found
    assert words.index("Warning: Disconnect power before removal. [1]") < words.index("Step 1.1:")
    assert words.count("Disconnect power before removal.") == 1


@pytest.mark.parametrize("aspect", ASPECTS)
def test_a_warning_the_walk_served_is_in_every_answer(manual, aspect):  # noqa: F811
    assert "Warning: Disconnect power before removal. [1]" in shown(answer(manual.ask(aspect, REMOVE))["summary"])


def test_the_tools_are_named_with_their_part_numbers(manual):  # noqa: F811
    assert "(ODM-SE-0001) [1]" in shown(answer(manual.ask("tools", REMOVE))["summary"])


def test_the_citations_are_the_pieces_own_documents(manual, engine):  # noqa: F811
    one = answer(manual.ask("contents", REMOVE))
    assert [(s["type"], s["uri"], s["open_url"]) for s in one["sources"]] == [("document", REMOVE, None)]
    engine.store, engine.topaz.may = Store(), {DOC, "example-manual"}
    two = answer(engine.ask("difference", TERM, THEIRS))
    assert [s["uri"] for s in two["sources"]] == [DOC, "example-manual"]
    words = shown(two["summary"])
    assert "Warm copy: the replica [1]" in words and "Warm copy: another [2]" in words
    assert "[1] and [2] are marked as disagreeing. Neither has been chosen." in words


def test_the_notes_are_in_the_answer(manual):  # noqa: F811
    for aspect in ASPECTS:
        r = manual.ask(aspect, ISOLATE)
        assert all(n in shown(answer(r)["summary"]) for n in r.json()["notes"])
        assert "About this answer" in shown(answer(r)["summary"])
    assert "There are no steps to show." in shown(answer(manual.ask("steps", ISOLATE))["summary"])


def test_the_contents_say_which_is_the_section_and_which_the_procedure(engine):  # noqa: F811
    words = shown(answer(engine.ask("contents", SEC))["summary"])
    assert "Section: Procedure [1]" in words and "Procedure: Procedure [1]" in words


def test_what_was_withheld_is_told_to_the_reader_and_not_in_the_summary(engine):  # noqa: F811
    """The summary is the same whether the warning is withheld or not there at all."""
    engine.store = Store(change={WARN: {"found_by": "model"}})
    withheld = answer(engine.ask("steps", PROC))
    assert "safety warning exists" in withheld["notice"][0] and "1 document was withheld" in withheld["notice"][1]
    engine.store = Store(edges=[e for e in Store().edges if e[0] != WARN])
    absent = answer(engine.ask("steps", PROC))
    assert absent["notice"] == [] and withheld["summary"] == absent["summary"]


def test_a_step_that_is_missing_never_moves_another_ones_number(manual, engine):  # noqa: F811
    manual.store.nodes[step_of(REMOVE, 2)]["found_by"] = "model"
    words = shown(answer(manual.ask("steps", REMOVE))["summary"])
    assert "Step 1.1:" in words and "Step 1.3:" in words and "Step 1.2:" not in words
    engine.store, engine.topaz.may = Store(change={STEP: {"doc_id": None}}), {DOC}
    assert not re.search(r"step \d+:", shown(answer(engine.ask("steps", PROC))["summary"]), re.I)


@pytest.fixture
def presentation():
    """The real module; its generated client is stubbed for the import only, and restored."""
    main = "agent_fleet.presentation_agent.main"
    with pytest.MonkeyPatch.context() as mp:
        for name in ("baml_client", "baml_client.types", "baml_client.type_builder"):
            mp.setitem(sys.modules, name, MagicMock())
        mp.delitem(sys.modules, main, raising=False)
        module = importlib.import_module(main)
        mp.setitem(sys.modules, main, module)
        yield module


def test_the_presentation_engine_shows_it_as_it_is(manual, presentation):  # noqa: F811
    """It takes `summary` whole, in code, and fences nothing."""
    a = answer(manual.ask("steps", REMOVE))
    page = presentation._render_document_deterministic({"expert_response": a}, "MECHANIC", None)
    assert page["components"][0]["markdown_content"] == a["summary"]


# ── rows no store holds yet ────────────────────────────────────────────────────────────────────

def result(aspect, pieces, steps=(), marks=None, notice=None, conflicts=()):
    return WalkResult(aspect, (), tuple(pieces), tuple(steps), tuple(conflicts), marks or {},
                      notice or PartialNotice())


def step(n, text, title=""):
    return Piece(id=f"s{n}", kind="step", source="d", text=text, title=title, position=n)


def warn(n, text="Hot.", kind="warning"):
    return Piece(id=f"w{n}", kind="warning", source="d", text=text, warning_type=kind)


@pytest.mark.parametrize("text", [
    "Torque to 5 * 3 * 2 Nm.", "Set A_1 and B_1.", "Keep it < 40 & > 10.", "# not a heading",
    "- not a list", "3. not a list", "3) nor this", "+ nor this", "`code` | a pipe | ~~kept~~", "a \\ b",
    "![x](http://a.test/x.png)", "[here](http://a.test)", "<b>bold</b> <img src=x>", "$x$ and !", "&lt;",
    "two\n\nparagraphs\n    and code",
])
def test_the_text_is_seen_as_it_is_written(text):
    line = " ".join(text.split())
    assert shown(wa.plain(text)) == line and shown(f"- {wa.plain(text)}") == line
    said = wa.written(result("steps", [step(1, text)], [StepView(step(1, text), ())]))
    assert f"Step: {line} [1]" in shown(said["summary"])


def test_a_warning_comes_before_the_step_it_governs():
    all_, one = warn(1, "Every step."), warn(2, "Only two.", "caution")
    a, b = step(1, "First.", "step 1.1"), step(2, "Second.", "step 1.2")
    words = shown(wa.written(result("steps", [a, all_, b, one],
                                    [StepView(a, (all_,)), StepView(b, (all_, one))]))["summary"])
    order = ["Warning: Every step.", "Step 1.1: First.", "Caution: Only two.", "Step 1.2: Second."]
    assert [words.index(o) for o in order] == sorted(words.index(o) for o in order)
    assert words.count("Every step.") == 1


@pytest.mark.parametrize("kind, marks, name", [
    ("warning", (), "Warning:"), ("untyped", (), "Warning:"), (None, (), "Warning:"),
    ("caution", (), "Caution:"), ("note", (), "Note:"),
    ("proposed", ("proposed", "unreviewed"), "Proposed warning:"),
])
def test_a_warning_is_called_what_it_is(kind, marks, name):
    w = warn(1, kind=kind)
    words = shown(wa.written(result("warnings", [w], marks={"w1": marks}))["summary"])
    assert f"{name} Hot. {'(not reviewed) ' if marks else ''}[1]" in words


def test_the_contents_with_no_step_to_show_still_say_the_warning():
    assert "Warning: Hot. [1]" in shown(wa.written(result("contents", [warn(1)]))["summary"])


def test_a_warning_on_the_first_step_only_is_not_said_for_every_step():
    a, b, w = step(1, "First.", "step 1.1"), step(2, "Second.", "step 1.2"), warn(1)
    words = shown(wa.written(result("steps", [a, w, b], [StepView(a, (w,)), StepView(b, ())]))["summary"])
    assert "for every step" not in words
    assert words.index("Warning: Hot.") < words.index("Step 1.1:")


def test_a_step_nobody_reviewed_says_so():
    a, b = step(1, "First."), step(2, "Second.")
    words = shown(wa.written(result("steps", [a, b], [StepView(a, ()), StepView(b, ())],
                                    marks={"s1": ("unreviewed",)}))["summary"])
    assert "First. (not reviewed) [1]" in words and "Second. [1]" in words


def test_a_step_with_no_text_says_so():
    s = step(1, " ")
    assert "has no text in the source" in shown(wa.written(result("steps", [s], [StepView(s, ())]))["summary"])


def test_two_definitions_in_one_document_that_disagree():
    a, b = (Piece(id=i, kind="term_mention", source="d", text=i) for i in "ab")
    words = shown(wa.written(result("meaning", [a, b], conflicts=[("a", "b")]))["summary"])
    assert "Two definitions in [1] are marked as disagreeing." in words


@pytest.mark.parametrize("aspect", wa._HEADINGS)
def test_nothing_to_show_is_one_sentence_whatever_the_reason(aspect):
    empty = wa.written(result(aspect, []))
    held = wa.written(result(aspect, [], notice=PartialNotice(2, True, True)))
    assert empty["summary"] == held["summary"] and wa._NOTHING[aspect] in empty["summary"]
    assert empty["notice"] == [] and len(held["notice"]) == 3 and empty["sources"] == []


def test_a_piece_with_no_document_is_not_cited():
    with pytest.raises(ValueError):
        wa.written(result("warnings", [Piece(id="w", kind="warning", source=None, text="x")]))


def test_no_model_is_within_reach():
    """Neither the writer nor the walk's route imports anything that could call one."""
    for name in ("utils/walk_answer.py", "neo4j_expert/manual_walks.py", "utils/module_graph.py"):
        tree = ast.parse((ROOT / "agent_fleet" / name).read_text(encoding="utf-8"))
        used = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        used |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not [m for m in used if re.search(r"baml|smolagents|openai|litellm|llm|memory", m)], name


# ── a section's text ───────────────────────────────────────────────────────────────────────────

def section(text, title="Setup", marks=None):
    piece = Piece(id="s", kind="section", source="d", title=title, text=text)
    return wa.written(result("contents", [piece], marks=marks))["summary"]


def test_a_sections_lines_indents_and_code_are_kept():
    text = ("## Setup\n\n1. Run it:\n   1. first\n\n```yaml\na:\n  - b: *x\n\n  - c\n```\nThen `stop`.\n\n"
            "~~~\n```\n![i](u)\n~~~")
    tokens = MarkdownIt().parse(section(text))
    assert [t.content for t in tokens if t.type == "fence"] == ["a:\n  - b: *x\n\n  - c\n", "```\n![i](u)\n"]
    assert {t.info for t in tokens if t.type == "fence"} == {""}
    said = ["".join(c.content if c.type in ("text", "text_special") else "|" for c in t.children)
            for t in tokens if t.type == "inline"]
    assert "1. Run it:|\u00a0\u00a0\u00a01. first" in said and "Then `stop`." in said
    assert shown(section(text)).count("Setup") == 2  # in the list, and over its own text


@pytest.mark.parametrize("text", [
    "```\n````\n![i](u) <b>x</b>\n", "```mermaid\ngraph TD\n```\n![i](u)", "~~~\n![i](u)\n```\n[a](b)",
    "    ![i](u)", "> ```\n> ![i](u)\n> ```", "```\n```\n[a](b)", "a\n===\n[a](b)", "| a |\n|---|\n| ![i](u) |"])
def test_nothing_in_a_sections_text_becomes_a_picture_a_link_or_markup(text):
    """`shown` refuses a picture, a link and markup. What follows the text is still the answer's own."""
    tokens = MarkdownIt("gfm-like", {"linkify": False}).parse(section(text))
    kinds = {c.type for t in tokens for c in t.children or ()} | {t.type for t in tokens}
    assert not kinds & {"image", "link_open", "html_inline", "html_block", "table_open", "hr"}
    assert shown(section(text)).endswith("Sources [1] d") and "mermaid" not in {t.info for t in tokens}


def test_a_section_with_only_its_heading_is_named_once_and_one_with_no_title_is_still_shown():
    assert "####" not in section("## Setup")
    assert shown(section("Before the first heading.", title="")).count("Before the first heading.") == 2


def test_a_first_line_that_is_not_the_title_is_kept():
    assert "Setup [1] Intro line." in shown(section("Intro line.\n\nThen more."))


def test_a_section_nobody_reviewed_says_so_over_its_text_too():
    words = section("## Setup\n\nRun it.", marks={"s": ("unreviewed",)})
    assert shown(words).count("(not reviewed)") == 2  # in the list, and over its own text
    over = next(line for line in words.splitlines() if line.startswith("####"))
    assert "(not reviewed)" in shown(over)


# ── contents longer than the limit ─────────────────────────────────────────────────────────────

def part(n, text, title, kind="section"):
    return Piece(id=f"d_{n}", kind=kind, source="d", title=title, text=text)


PARTS = [part("a", "## Setup\n\nFirst this.", "Setup"), part("p", "Run it.", "Setup", kind="procedure"),
         part("b", "## Check\n\nThen that.", "Check"), part("c", "## Empty", "Empty"),
         part("d", "## Check\n\nAnd again.", "Check")]


def cut(pieces=PARTS, limit=1, aspect="contents", **kw):
    r = result(aspect, pieces, **kw)
    gone = wa.left_out(r, wa.written(r), limit)
    return [p.id for p in gone], wa.written(r, cut=gone)["summary"]


def test_a_cut_answer_says_so_first_and_keeps_every_heading_and_the_first_sections_text():
    gone, summary = cut()
    words = shown(summary)
    assert gone == ["d_b", "d_d"]  # not the one that has only its heading
    assert words.startswith("Contents This answer was cut, because all of its text together is too long to show at once. "
                            "The section headings are listed here, with the text of “Setup” only. "
                            "The text of the other sections is left out, and it may hold a warning. "
                            "To read one of them, ask for the contents of that section.")
    for heading in ("Section: Setup", "Procedure: Setup", "Section: Check (d_b)", "Section: Empty", "Section: Check (d_d)"):
        assert heading in words
    assert "First this." in words and "Then that." not in words and "And again." not in words
    assert summary.count("####") == 1


def test_the_limit_is_the_longest_answer_that_is_not_cut():
    full = wa.written(result("contents", PARTS))["summary"]
    assert cut(limit=len(full)) == ([], full) and "was cut" not in full
    assert cut(limit=len(full) - 1)[0] == ["d_b", "d_d"]


def test_a_first_section_with_no_text_is_not_said_to_be_shown():
    words = shown(cut([part("a", "## Setup", "Setup"), *PARTS[2:]])[1])
    assert "The section headings are listed here. The text of the other" in words and "“" not in words


@pytest.mark.parametrize("pieces", [[PARTS[0]], [PARTS[0], PARTS[1]], [PARTS[0], PARTS[3]]])
def test_one_sections_own_text_is_never_cut(pieces):
    gone, summary = cut(pieces)
    assert gone == [] and "First this." in summary and "was cut" not in summary


@pytest.mark.parametrize("aspect", sorted(set(wa.ASKS) - {"contents"}))
def test_nothing_but_contents_is_cut(aspect):
    assert cut(aspect=aspect)[0] == []


@pytest.mark.parametrize("long, short", [("````", "```"), ("~~~~", "~~~")])
def test_a_shorter_fence_inside_a_longer_one_does_not_end_it(long, short):
    inside = f"{short}\nrun it\n{short}\nstill code\n"
    tokens = MarkdownIt().parse(section(f"{long}\n{inside}{long}\nProse."))
    assert [t.content for t in tokens if t.type == "fence"] == [inside]
