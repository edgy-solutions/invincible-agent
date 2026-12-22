"""A VERB ADMITTED BY THE UNIVERSAL REFERENT IS NOT SAID TO OPERATE ON ITS INPUT CLASS.

`/find_compatible_verbs` LEG 3 admits `mesh:explain` on every class subject (compatibility
`universal`). The ClassifyPredicate enum describes it as "operates on mesh#DocPage", which is false
of a Column or a ProcedureStep subject. The stage-1 action-qualifier census of 2026-12-16 measured
the cost: 61 of 76 computing calls on 12 questions chose no action where explain was right.

The line now reads, after the architect's ownership ruling of 2026-12-17: "takes a subject of any
class as its topic when the question asks what a term or concept means, or how two terms or
concepts differ. It answers only from reviewed write-ups, and says so when none covers the subject.
NOT for what a procedure contains or tells you to do, a
what-if question, comparing figures or values, or finding which document covers something".
Explain owns meanings and the difference between two concepts; the knowledge graph owns what a
procedure contains or tells you to do. The stage-2 declared examples measure it, and it merges
only after that take.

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
#: The line of the 2026-12-17 ownership ruling, letter for letter. One
#: "; "-separated element of the enum description, which is why it uses a full stop, not a
#: semicolon, before "NOT for".
UNIVERSAL_TEXT = (
    "takes a subject of any class as its topic when the question asks what a term or concept "
    "means, or how two terms or concepts differ. It answers only from reviewed write-ups, and says "
    "so when none covers the subject. NOT for what a procedure contains or tells you to do, a "
    "what-if question, comparing figures or values, or finding which document covers something"
)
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
    # A whole "; "-separated element, not a substring: text appended to the fragment
    # (", and from any page") is a different line from the one to be measured.
    assert UNIVERSAL_TEXT in desc.split("; ")
    assert "operates on" not in desc
    # No bare class name in explain's line (the architect, 2026-12-17). The first element is the
    # registered description, which in this double names its input; every element after it is
    # what classify_predicate adds, and none may name the class.
    assert all(DOC_PAGE not in e for e in desc.split("; ")[1:]), desc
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


# ---------------------------------------------------------------------------------------------
# THE OWNERSHIP SPLIT, READ FROM THE REGISTRATIONS THEMSELVES (gov's review of 2026-12-21).
#
# The faults gov ran on #830 found three claims in the new comments with no test behind them:
#   E3  explain's DESCRIPTION, not only its synonyms, claims no procedure phrasing;
#   K2  no line this PR adds holds "; ", the separator `classify_predicate` puts between the
#       enum description's elements (`"; ".join(desc_bits)` in ontology_service);
#   K3  the knowledge graph's line claims the procedure phrasings in words. Without them the
#       classifier answered UNKNOWN on step questions (D, 12-18).
# Static reads of the source: no import of either engine, no model call.
# ---------------------------------------------------------------------------------------------
import ast  # noqa: E402

#: The phrasings explain gave up and the graph claims (the architect, 2026-12-17).
GIVEN_UP = ("how do I", "how to", "walk me through", "runbook for")
CLAIMED = ("how do I", "how to", "walk me through")
SEPARATOR = "; "


def _tree(rel: str) -> ast.AST:
    return ast.parse((_REPO / rel).read_text(encoding="utf-8"))


def _explain_desc() -> str:
    """The `desc` of the one VERBS entry whose verb is mesh:explain."""
    found = []
    for n in ast.walk(_tree("agent_fleet/docs_agent/main.py")):
        if isinstance(n, ast.Dict):
            kv = {k.value: v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant)}
            verb = kv.get("verb")
            if isinstance(verb, ast.Constant) and verb.value == EXPLAIN:
                found.append(ast.literal_eval(kv["desc"]))
    assert len(found) == 1, f"expected one explain entry in docs_agent VERBS, read {len(found)}"
    return found[0]


def _graph_descs() -> "list[str]":
    """The description of every register_engine_to_mesh call registering the graph's verb."""
    out = []
    for n in ast.walk(_tree("agent_fleet/neo4j_expert/main.py")):
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "register_engine_to_mesh":
            kw = {k.arg: k.value for k in n.keywords}
            if isinstance(kw.get("verb"), ast.Constant) and kw["verb"].value == KG:
                out.append(ast.literal_eval(kw["description"]))
    return out


def _claims(text: str, phrasing: str) -> bool:
    return phrasing.lower() in text.lower()


def test_the_readers_read_the_lines_this_pr_wrote():
    """Without this, an empty read passes every absence assertion below."""
    assert "what a term or concept means" in _explain_desc()
    graph = _graph_descs()
    assert len(graph) == 3, f"the graph registers its verb three times; read {len(graph)}"
    assert all(d.startswith("Knowledge graph expert for the maintenance manuals.") for d in graph)


def test_control_the_matcher_sees_a_procedure_claim_in_prose():
    assert _claims("Answers how do I questions.", "how do I")
    assert not _claims("how two terms or concepts differ", "how to")


@pytest.mark.parametrize("phrasing", GIVEN_UP)
def test_explains_description_claims_no_procedure(phrasing):
    """E3. The synonyms gave these up and are tested; the prose is read by the classifier too."""
    assert not _claims(_explain_desc(), phrasing), (
        f"explain's description claims {phrasing!r}, which the 2026-12-17 ruling gives to the "
        "knowledge graph")


@pytest.mark.parametrize("phrasing", CLAIMED)
def test_the_graphs_description_claims_the_procedure_phrasings(phrasing):
    """K3. Agreement between the three registrations (the multi-subject pin) says nothing
    about what they claim."""
    missing = [i for i, d in enumerate(_graph_descs()) if not _claims(d, phrasing)]
    assert not missing, f"graph registrations {missing} do not claim {phrasing!r}"


def test_no_line_this_pr_adds_holds_the_element_separator():
    """K2. A "; " inside one of these lines splits it into two elements of the enum
    description, so the classifier reads a fragment as a separate fact."""
    lines = {"explain": _explain_desc(), "universal line": UNIVERSAL_TEXT}
    lines.update({f"graph registration {i}": d for i, d in enumerate(_graph_descs())})
    held = sorted(name for name, text in lines.items() if SEPARATOR in text)
    assert not held, f"{held} hold {SEPARATOR!r}, the enum description's element separator"
