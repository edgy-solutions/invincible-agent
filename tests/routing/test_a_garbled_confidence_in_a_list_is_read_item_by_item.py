"""A list reply's garbled confidence is read item by item, and no choice in it is lost.

Chris, 2026-12-12: "Fix engine O's handling of a garbled confidence in a list reply, before the
several-actions prompt is tested again." Perf's replay of that prompt met `0. nine` inside a list and
read 0.0, under the supervisor's floor. The parser is worse than that on a list: it never raises for
one item, so `high` or `0. 9` drops the item and the reply looks complete (the guard below).

No call on master returns a list yet, so the real parser runs here on a client generated from
engine O's own `PredicateClassification`, with the several-actions call's signature. No model runs.

Run:  uv run python -m pytest tests/routing/test_a_garbled_confidence_in_a_list_is_read_item_by_item.py -q
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("baml_py")

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agent_fleet.ontology_service import readable_confidence as rc  # noqa: E402

A, B, C = "v:a", "v:b", "v:c"
_PACKAGE = "list_reply_baml_client"
_CALL = """
client<llm> Stub {
  provider openai-generic
  options {
    base_url "http://127.0.0.1:9/v1"
    model "stub"
  }
}
function ClassifyPredicateMany(query: string) -> PredicateClassification[] {
  client Stub
  prompt #"{{ query }} {{ ctx.output_format }}"#
}
"""


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    src = _ROOT / "baml_shared" / "baml_src"
    contracts = (src / "contracts.baml").read_text(encoding="utf-8")
    taken = [re.search(rf"(?ms)^{what} \{{.*?^\}}", contracts).group(0)
             for what in ("enum Predicate", "class PredicateClassification")]
    # ClassifyPredicate's field is `fit_percent int` since 2026-12-22 (a whole number, read by its own
    # rule, tests/routing/test_confidence_is_a_whole_number.py). This file holds the LIST rule of a
    # 0..1 `confidence_score float`, so the copied class carries that field as it was.
    taken[1] = re.sub(r"fit_percent int\n.*\n", 'confidence_score float\n    @description("0.0 to 1.0.")\n', taken[1])
    assert "confidence_score float" in taken[1]
    version = re.search(r'version "([^"]+)"', (src / "generators.baml").read_text(encoding="utf-8")).group(1)
    root = tmp_path_factory.mktemp("list_reply")
    (root / "baml_src").mkdir()
    (root / "baml_src" / "many.baml").write_text("\n".join([
        'generator target {\n  output_type "python/pydantic"\n  output_dir "../"\n  version "%s"\n}' % version,
        *taken, _CALL]), encoding="utf-8")
    cli = next(Path(sys.executable).parent.glob("baml-cli*"), None)
    assert cli, "baml-cli ships with baml-py and sits beside this interpreter"
    made = subprocess.run([str(cli), "generate", "--from", str(root / "baml_src")],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert made.returncode == 0, made.stderr or made.stdout
    # Never under the name `baml_client`, which is engine O's own.
    (root / "baml_client").rename(root / _PACKAGE)
    sys.path.insert(0, str(root))
    try:
        yield NS(b=importlib.import_module(f"{_PACKAGE}.async_client").b,
                 TypeBuilder=importlib.import_module(f"{_PACKAGE}.type_builder").TypeBuilder)
    finally:
        sys.path.remove(str(root))
        for name in [m for m in sys.modules if m.split(".")[0] == _PACKAGE]:
            del sys.modules[name]


@pytest.fixture()
def ask(generated):
    """``ask(reply)`` -> ([(verb, confidence, marked)], how often the model was asked). The call itself
    is a stand-in that answers as the generated one does: the real parser on the model's text."""
    def go(reply, *, wrapped=True):
        tb, asked = generated.TypeBuilder(), []
        for verb in (A, B, C):
            tb.Predicate.add_value(verb)

        async def call(query, baml_options):
            asked.append(query)
            baml_options["collector"].last = NS(raw_llm_response=reply)
            return generated.b.parse.ClassifyPredicateMany(reply, baml_options={"tb": baml_options["tb"]})

        client = NS(ClassifyPredicateMany=call, parse=generated.b.parse)
        if wrapped:
            client = rc.ReadableConfidenceClient(client, collector_factory=NS)
        opts = {"tb": tb} if wrapped else {"tb": tb, "collector": NS()}
        items = asyncio.run(client.ClassifyPredicateMany(query="q", baml_options=opts))
        assert len(asked) == 1, "the model is asked once: the reply is read again, not asked for again"
        return [(str(getattr(i.resolved_verb_iri, "value", i.resolved_verb_iri)), i.confidence_score,
                 rc.confidence_unread(i)) for i in items]
    return go


def _item(verb, confidence):
    return ('{"resolved_verb_iri": "%s", "confidence_score": %s, "reasoning": "x, y"}' % (verb, confidence))


def _reply(*items):
    return "[" + ", ".join(_item(*i) for i in items) + "]"


READ = [("0. nine", 0.9), ('"0. nine"', 0.9), ("0. 9", 0.9), ("zero point nine", 0.9), ('"0,9"', 0.9)]
UNREAD = ["high", "", "null", "nan", "nine"]


@pytest.mark.parametrize("at", [0, 1, 2])
@pytest.mark.parametrize("written, value", READ)
def test_one_garbled_item_is_read_and_the_others_are_untouched(ask, at, written, value):
    given = [(A, "0.8"), (B, "0.0"), (C, "0.55")]
    want = [(A, 0.8, False), (B, 0.0, False), (C, 0.55, False)]
    given[at], want[at] = (given[at][0], written), (given[at][0], value, False)
    assert ask(_reply(*given)) == want


@pytest.mark.parametrize("at", [0, 1, 2])
@pytest.mark.parametrize("written", UNREAD)
def test_an_item_that_cannot_be_read_stays_and_only_it_is_marked(ask, at, written):
    given = [(A, "0.8"), (B, "0.7"), (C, "0.55")]
    want = [(A, 0.8, False), (B, 0.7, False), (C, 0.55, False)]
    given[at], want[at] = (given[at][0], written), (given[at][0], rc.UNREADABLE, True)
    assert ask(_reply(*given)) == want


def test_every_garbled_item_is_repaired_each_on_its_own(ask, caplog):
    with caplog.at_level(logging.WARNING):
        got = ask(_reply((A, "0. nine"), (B, "high"), (C, "0. six")))
    assert got == [(A, 0.9, False), (B, rc.UNREADABLE, True), (C, 0.6, False)]
    said = [r.getMessage() for r in caplog.records]
    assert len(said) == 3
    assert [("item %d " % n in line) for n, line in enumerate(said, 1)] == [True] * 3
    assert [rc.MARK in line for line in said] == [False, True, False]


@pytest.mark.parametrize("written", ["0. nine", "high"])
def test_the_only_item(ask, written):
    value = rc.read(written)
    assert ask(_reply((A, written))) == [(A, value or rc.UNREADABLE, value is None)]


def test_a_written_half_is_not_taken_for_an_unread_one(ask):
    """0.5 is also the value an unreadable confidence stands at."""
    assert ask(_reply((A, "0.5"), (B, "high"), (C, "0. five"))) == [
        (A, 0.5, False), (B, rc.UNREADABLE, True), (C, 0.5, False)]


@pytest.mark.parametrize("aloud", ['"confidence_score": low, I think.\n', '"confidence_score": 0. two\n'])
def test_a_confidence_thought_aloud_before_the_list_is_no_item(ask, caplog, aloud):
    with caplog.at_level(logging.WARNING):
        assert ask(aloud + _reply((A, "0. nine"), (B, "0.7"))) == [(A, 0.9, False), (B, 0.7, False)]
        assert ask(aloud + _reply((A, "0.8"))) == [(A, 0.8, False)]
    assert len(caplog.records) == 1


def test_an_item_broken_in_another_way_is_still_dropped_and_shifts_nothing(ask):
    broken = '{"confidence_score": high, "reasoning": "no choice"}'
    reply = "[" + ", ".join([broken, _item(A, "0. nine"), _item(B, "high")]) + "]"
    assert ask(reply) == [(A, 0.9, False), (B, rc.UNREADABLE, True)]


def test_a_dropped_item_after_a_repaired_one_changes_nothing(ask):
    """An unmatched confidence must not land on an item that was already repaired."""
    broken = '{"confidence_score": high, "reasoning": "no choice"}'
    assert ask("[" + _item(A, "0. nine") + ", " + broken + "]") == [(A, 0.9, False)]


@pytest.mark.parametrize("written", ["0.9", "0.0", "0", ".4", "0.9.", "9/10", '"0.7"', "90%"])
def test_what_the_parser_reads_itself_is_never_touched(ask, caplog, written):
    for reply in (_reply((A, written), (B, "0.7")), _reply((A, written), (B, "0.7"), (C, "0. nine"))):
        assert ask(reply)[:2] == ask(reply, wrapped=False)[:2]
        assert ask(reply)[0][2] is False


def test_an_empty_list_stays_empty(ask):
    assert ask("[]") == []


def test_guard_without_the_wrapper_choices_are_lost(ask):
    """What makes this file discriminate. If the parser learns to read these, the fix can go."""
    assert ask(_reply((A, "0.8"), (B, "0. nine")), wrapped=False) == [(A, 0.8, False), (B, 0.0, False)]
    assert ask(_reply((A, "0.8"), (B, "high")), wrapped=False) == [(A, 0.8, False)]
    assert ask(_reply((B, "0. 9")), wrapped=False) == []


def test_a_list_call_that_raises_is_read_too(generated):
    """The parser returns a list today whatever one item says; should it raise, the reply's text is
    read the same way, and a reply that holds nothing readable still raises."""
    tb = generated.TypeBuilder()
    tb.Predicate.add_value(A)

    def asking(reply):
        async def call(baml_options):
            raise type("Broken", (Exception,), {"raw_output": reply})()
        client = rc.ReadableConfidenceClient(
            NS(ClassifyPredicateMany=call, parse=generated.b.parse), collector_factory=NS)
        return asyncio.run(client.ClassifyPredicateMany(baml_options={"tb": tb}))

    items = asking(_reply((A, "high")))
    assert [(i.confidence_score, rc.confidence_unread(i)) for i in items] == [(rc.UNREADABLE, True)]
    with pytest.raises(Exception) as hit:
        asking("no confidence here")
    assert type(hit.value).__name__ == "Broken"
