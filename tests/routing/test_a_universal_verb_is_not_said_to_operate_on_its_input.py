"""A VERB ADMITTED BY THE UNIVERSAL REFERENT IS NOT SAID TO OPERATE ON ITS INPUT CLASS.

`/find_compatible_verbs` LEG 3 admits `mesh:explain` on every class subject (compatibility
`universal`). The ClassifyPredicate enum used to describe it as "operates on mesh#DocPage", which
is false of a ProcedureStep subject, and the model routed "what is a procedure step" to the
knowledge graph instead. The line now reads "takes a subject of any class as its topic, and answers
from <input>". Measured 2026-12-14 together with the knowledge-graph description change; the
architect's ruling of 2026-12-14 approved exactly this text for 0.4.101.

The control: the same verb admitted by subject coverage still reads "operates on", so the absence
assertion is worth something, and a neighbour admitted by subject is untouched.

No model call, no network: the route's doubles, as `test_follow_on_offers.py` uses them.

Run: .venv/Scripts/python.exe -m pytest tests/routing/test_a_universal_verb_is_not_said_to_operate_on_its_input.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from test_predicate_hybrid_search import ontology_main  # noqa: E402,F401
from tests.routing import test_a_compatible_verb_is_not_crowded_out_of_recall as _crowd  # noqa: E402

EXPLAIN = "mesh:explain"
KG = "mesh:queryKnowledgeGraph"
STEP = "https://spec.industrialontologies.org/ontology/maintenance/MaintenanceReferenceOntology/ProcedureStep"
DOC_PAGE = _crowd.DOC_PAGE
#: The tested bytes, letter for letter (perf's combined test, 2026-12-14).
UNIVERSAL_TEXT = f"takes a subject of any class as its topic, and answers from {DOC_PAGE}"
OLD_TEXT = f"operates on {DOC_PAGE}"


@pytest.fixture(scope="module", autouse=True)
def _no_flat_utils_left_by_another_test():
    """Same guard as `test_follow_on_offers.py`: drop every flat `utils.*` for this module."""
    with pytest.MonkeyPatch.context() as mp:
        for name in [n for n in sys.modules if n == "utils" or n.startswith("utils.")]:
            mp.delitem(sys.modules, name)
        yield


@pytest.fixture
def enums(ontology_main, monkeypatch):
    rows_ = [_crowd._row(EXPLAIN, DOC_PAGE, [], 0.9), _crowd._row(KG, STEP, [], 0.8)]
    monkeypatch.setattr(ontology_main, "_WEAVIATE_CLIENT", _crowd._Client(rows_))
    monkeypatch.setattr(ontology_main, "embed_query", lambda text, *a, **k: [0.0])
    seen: list[dict] = []

    class _Recorder(_crowd._Enum):
        def __init__(self):
            super().__init__()
            seen.append(self.values)

    class _B:
        async def ClassifyPredicate(self, **kw):
            return SimpleNamespace(resolved_verb_iri=EXPLAIN, confidence_score=0.9, reasoning="stub")
    monkeypatch.setattr(ontology_main, "b", _B())
    monkeypatch.setattr(ontology_main, "TypeBuilder", _Recorder)

    async def _chain(subject_uri, max_hops=5):
        return ontology_main.MeshResult.answered([{"uri": STEP, "label": "Procedure Step", "hops": 0}])
    monkeypatch.setattr(ontology_main, "_get_subject_ancestor_chain", _chain)
    return seen


async def _ask(mod, compat):
    await mod.classify_predicate(mod.ClassifyPredicateRequest(
        query="what is a procedure step", subject_uri=STEP, entitled_domains=["MAINTENANCE"],
        domain="MAINTENANCE", compatible_verb_iris=[EXPLAIN, KG], verb_compatibility=compat))


@pytest.mark.asyncio
async def test_a_universal_verb_takes_any_subject_as_its_topic(ontology_main, enums):
    await _ask(ontology_main, {EXPLAIN: "universal", KG: "subject"})
    desc = enums[-1][EXPLAIN]
    assert UNIVERSAL_TEXT in desc
    assert "operates on" not in desc
    assert desc.startswith(f"{EXPLAIN} on {DOC_PAGE}"), "the verb's own description stays first"


@pytest.mark.asyncio
async def test_control_the_same_verb_admitted_by_subject_still_operates_on(ontology_main, enums):
    await _ask(ontology_main, {EXPLAIN: "subject", KG: "subject"})
    desc = enums[-1][EXPLAIN]
    assert OLD_TEXT in desc and UNIVERSAL_TEXT not in desc


@pytest.mark.asyncio
async def test_a_subject_admitted_neighbour_is_untouched(ontology_main, enums):
    await _ask(ontology_main, {EXPLAIN: "universal", KG: "subject"})
    desc = enums[-1][KG]
    assert f"operates on {STEP}" in desc and "any class" not in desc
