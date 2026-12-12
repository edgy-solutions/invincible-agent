"""A reply whose confidence was never read never seeds a workflow step.

The architect, 2026-12-04, on #661: "Only when it truly can't be read does 0.5 apply, and then the
reply is marked as confidence unread, logged, and never used for seeding." Engine O sets the mark
(agent_fleet/ontology_service/readable_confidence.py); this file holds the seeding half.

Run:  uv run python -m pytest tests/test_an_unread_confidence_never_seeds.py -q
"""
from __future__ import annotations

import ast
import copy
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
for p in (str(_REPO / "agent_fleet" / "restate_analyst"), str(_REPO)):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent_fleet.ontology_service import readable_confidence as rc  # noqa: E402
from agent_fleet.restate_analyst import answer_step_seeding as seed  # noqa: E402

SUBJECT, VERB = "http://invincible-agent/idp#Dataset", "mesh:lookupOwnership"
#: Strong on both counts, so only the mark can refuse it.
STRONG = {
    "about": {"uri": SUBJECT, "label": "Dataset", "confidence": 0.95},
    "action": {"iri": VERB, "label": "Lookup Ownership", "confidence": 0.95},
    "fallback": False,
}


def _marked(part: str, where: str, value=True) -> dict:
    routing = copy.deepcopy(STRONG)
    if where == "itself":
        routing[part][rc.MARK] = value
    else:
        routing[part]["provenance"] = {"recall_override": False, rc.MARK: value}
    return routing


PLACES = [(part, where) for part in ("about", "action") for where in ("itself", "provenance")]


@pytest.mark.parametrize("part, where", PLACES)
@pytest.mark.parametrize("floor", [seed._WEAK_CONFIDENCE_CEIL, 0.0], ids=["default-floor", "floor-zero"])
def test_a_marked_subject_or_verb_never_seeds(part, where, floor):
    step, reason = seed.seed_step_from_answer(_marked(part, where), confidence_floor=floor)
    assert step is None
    assert rc.MARK in reason and ("subject" if part == "about" else "verb") in reason


@pytest.mark.parametrize("part, where", PLACES)
@pytest.mark.parametrize("value", [False, None], ids=["read", "absent"])
def test_control_a_read_confidence_still_seeds(part, where, value):
    """The same routing with the mark False or absent seeds: only the mark refused it above."""
    routing = _marked(part, where, value)
    if value is None:
        routing = copy.deepcopy(STRONG)
    step, reason = seed.seed_step_from_answer(routing, confidence_floor=0.0)
    assert reason is None and (step["subject"], step["verb"]) == (SUBJECT, VERB)


def test_a_provenance_that_is_not_a_block_is_not_a_mark():
    routing = copy.deepcopy(STRONG)
    routing["about"]["provenance"] = rc.MARK
    assert seed.seed_step_from_answer(routing)[0] is not None


@pytest.mark.parametrize("part, where", PLACES)
def test_seed_and_validate_refuses_the_mark_before_authorization(part, where):
    """Refused at the seam, for a seeder entitled to nothing: it never reaches the eligibility check,
    which would raise PickRefused instead."""
    with pytest.raises(ValueError, match=rc.MARK):
        seed.seed_and_validate_step(_marked(part, where), authorized_subjects=[], authorized_verbs=[])
    with pytest.raises(seed.PickRefused):  # the control: unmarked, it does reach the check
        seed.seed_and_validate_step(copy.deepcopy(STRONG), authorized_subjects=[], authorized_verbs=[])


def test_seeding_reads_the_name_engine_o_writes():
    """The join: two packages, one name. They cannot import each other, so it is held here."""
    assert seed._CONFIDENCE_UNREAD == rc.MARK


def test_before_the_mark_reaches_routing_an_unread_subject_is_weak_at_the_default_floor():
    """Today's live half. The supervisor and the gateway do not carry engine O's mark yet (as with
    `recall_override`), but an unread subject stands at 0.5, which the default floor refuses."""
    assert rc.UNREADABLE <= seed._WEAK_CONFIDENCE_CEIL
    routing = copy.deepcopy(STRONG)
    routing["about"]["confidence"] = rc.UNREADABLE
    assert seed.seed_step_from_answer(routing)[0] is None


def _seeding_callers() -> list[str]:
    """Modules outside tests that call the seeding core."""
    names = {"seed_step_from_answer", "seed_and_validate_step"}
    own = _REPO / "agent_fleet" / "restate_analyst" / "answer_step_seeding.py"
    found = []
    for top in ("src", "agent_fleet", "scripts"):
        for path in (_REPO / top).rglob("*.py"):
            if path == own or ".venv" in path.parts or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if not any(n in text for n in names):
                continue
            tree = ast.parse(text)
            if any(isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) in names
                   for n in ast.walk(tree)):
                found.append(path.relative_to(_REPO).as_posix())
    return found


def test_tripwire_seeding_has_no_caller_until_the_mark_is_carried():
    """Engine O marks its replies, but the supervisor's `_resolve_subject` and the gateway's
    `routing` do not carry the mark yet (design §3.1 threads provenance with the S4 driver). Until
    they do, the refusal above holds in production only because nothing seeds. When this fails:
    carry the mark into `routing.about` (from /resolve's provenance) and `routing.action` (from
    /classify_predicate's `confidence_unread`), add a test that a marked reply reaches the core and
    is refused, then delete this one."""
    assert _seeding_callers() == []
