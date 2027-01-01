"""`src/iagent/figure_reads.py`: which figures of a data module a person sees.

saf's conditions of 2026-12-24:
  - a node passes on its data module's sources only once it is known to be a figure, by its labels
    and its own links, read each time. Any other node at the end of the link must pass by its own;
  - no figure is looked up by itself;
  - `gateway._readable_figures` stays the decider, and an outage is never read as a no.

Run: uv run pytest tests/security/test_figures_are_read_through_their_data_module.py -q
"""
from __future__ import annotations

import ast
import hashlib
import logging
import re
from pathlib import Path

import pytest
from iagent_mesh import Initiator
from iagent_mesh.interfaces import MeshGraphRouteReads

from src.iagent import figure_reads, gateway
from src.iagent.figure_reads import FigureReads, FiguresNotRead
from tests.figure_store import FIGURE, MODULE, FigureStore, node

REPO = Path(__file__).resolve().parents[2]
READER = "reader@example.test"
WHO = Initiator(subject=READER, kind="person")
DM, DM2, SRC, OWN, FIG, ODD = "dm:1", "dm:2", "doc:dm", "doc:own", "fig:1", "odd:1"


@pytest.fixture
def grants(monkeypatch):
    """The documents this person may read. `down` in it means the directory cannot answer."""
    held: set[str] = set()

    def can_read(subject, source):
        assert subject == READER
        if "down" in held:
            raise gateway.GraphSourceUnavailable("authorization_unavailable")
        return source in held
    monkeypatch.setattr(gateway, "_can_read_graph_source", can_read)
    return held


def _reads(store, decide=None):
    return FigureReads(store, WHO, decide or gateway._readable_figures)


def _seen(store, uri=DM, **kw):
    """The uris the route's read returns. The enrichment's read must say the same."""
    found = [f["uri"] for f in _reads(store, **kw).figures_of(uri)]
    assert _reads(store, **kw).which_have_figures([uri]) == {uri: bool(found)}
    return found


# ── what is a figure ─────────────────────────────────────────────────────────────────────────

NOT_FIGURES = {
    "not labelled Figure": (("Resource",), False),
    **{f"also labelled {label}": ((*FIGURE, label), False) for label in figure_reads.MODULE_LABELS},
    "links a figure itself": (FIGURE, True),
}


def _with_odd(name):
    labels, links = NOT_FIGURES[name]
    nodes = {DM: node(DM, MODULE, source_url=SRC), FIG: node(FIG), "odd": node(ODD, labels),
             "far": node("fig:far")}
    return FigureStore(nodes, [(DM, FIG), (DM, "odd")] + ([("odd", "far")] if links else []))


@pytest.mark.parametrize("name", NOT_FIGURES)
def test_a_node_that_is_not_known_to_be_a_figure_must_pass_by_its_own_sources(grants, name):
    grants.add(SRC)
    assert _seen(_with_odd(name)) == [FIG]
    grants.add(ODD)  # its own uri, which is the source of a node that names none
    assert _seen(_with_odd(name)) == [FIG, ODD]


def test_the_data_module_labels_are_the_ontologys():
    import rdflib
    mil = rdflib.Namespace("http://edgy-solutions.com/ontology/mil#")
    graph = rdflib.Graph().parse(REPO / "setup/ontologies/mil_extension.ttl")
    found = set(graph.transitive_subjects(rdflib.RDFS.subClassOf, mil.DataModule))
    assert {str(c).rpartition("#")[2] for c in found} == set(figure_reads.MODULE_LABELS)


KINDS = [("DataModule",), *(("DataModule", kind) for kind in figure_reads.MODULE_LABELS[1:]),
         *((parent,) for parent in figure_reads.OTHER_PARENTS)]


@pytest.mark.parametrize("figure", [FIGURE, FIGURE[:-1]], ids=["marked", "unmarked"])
@pytest.mark.parametrize("domain", [("MAINTENANCE",), ()], ids=["marked", "unmarked"])
@pytest.mark.parametrize("kind", KINDS, ids="-".join)
def test_a_figure_is_shown_for_every_kind_of_parent_with_and_without_the_domain_label(
        grants, kind, domain, figure):
    """doc-tools adds `MAINTENANCE` after the import, to data modules and figures alike, and only
    logs when that fails."""
    assert FIGURE[-1] == "MAINTENANCE"
    grants.add(SRC)
    nodes = {DM: node(DM, ("Resource", *kind, *domain), source_url=SRC), FIG: node(FIG, figure)}
    assert _seen(FigureStore(nodes, [(DM, FIG)])) == [FIG]


def test_a_node_with_an_undeclared_label_is_hidden_and_the_log_names_the_label(grants, caplog):
    grants.update({SRC, DM})
    nodes = {DM: node(DM, (*MODULE, "Surprise"), source_url=SRC), FIG: node(FIG)}
    with caplog.at_level(logging.WARNING, logger=figure_reads.logger.name):
        assert _seen(FigureStore(nodes, [(DM, FIG)])) == []
    assert "Surprise" in caplog.text and DM not in caplog.text


# ── the decider ──────────────────────────────────────────────────────────────────────────────

FIGURES = [{}, {"source_url": OWN}, {"doc_id": OWN}, {"source_url": SRC, "doc_id": OWN},
           {"source_url": "Unknown Document"}]
MODULES = [{}, {"source_url": SRC}, {"source_url": SRC, "doc_id": "doc:dm-2"}]
GRANTS = [set(), {SRC}, {DM}, {OWN}, {SRC, OWN}, {DM, OWN}, {SRC, "doc:dm-2"},
          {SRC, "doc:dm-2", OWN}, {FIG}]


def _table(grants, decide):
    """The rows where the read, asked through `decide`, differs from `_readable_figures`."""
    wrong = []
    figures = [{"uri": f"fig:{n}", **own} for n, own in enumerate(FIGURES)]
    for module in MODULES:
        dm = {"uri": DM, **module}
        nodes = {DM: node(**dm, labels=MODULE), **{f["uri"]: node(**f) for f in figures}}
        store = FigureStore(nodes, [(DM, f["uri"]) for f in figures])
        for held in GRANTS:
            grants.clear()
            grants.update(held)
            keep = gateway._readable_figures(READER, dm, figures, {}) or [False] * len(figures)
            if _seen(store, decide=decide) != [f["uri"] for f, ok in zip(figures, keep) if ok]:
                wrong.append((module, held))
    return wrong


def _forgets_the_figures_own_source(subject, module, figures, asked):
    return gateway._readable_figures(subject, module, [{} for _ in figures], asked)


def _forgets_the_data_module(subject, module, figures, asked):
    if not figures:
        return gateway._readable_figures(subject, module, [], asked) or []
    return [True for _ in figures]


def test_a_person_sees_exactly_what_the_decider_allows(grants):
    assert _table(grants, gateway._readable_figures) == []


@pytest.mark.parametrize("mutant", [_forgets_the_figures_own_source, _forgets_the_data_module])
def test_the_table_sees_a_decider_that_is_wrong(grants, mutant):
    assert _table(grants, mutant)


def test_a_figure_of_a_hidden_data_module_is_not_shown_beside_a_readable_one(grants):
    grants.update({SRC})
    nodes = {DM: node(DM, MODULE, source_url=SRC), DM2: node(DM2, MODULE, source_url=OWN),
             FIG: node(FIG), "f2": node("fig:2")}
    store = FigureStore(nodes, [(DM, FIG), (DM2, FIG), (DM2, "f2")])
    assert _reads(store).which_have_figures([DM, DM2]) == {DM: True, DM2: False}
    assert _seen(store, DM2) == []


# ── two nodes with one uri, and more than one page ───────────────────────────────────────────

def test_two_nodes_with_one_uri_count_once(grants):
    grants.add(SRC)
    nodes = {DM: node(DM, MODULE, source_url=SRC), "a": node(FIG), "b": node(FIG)}
    assert _seen(FigureStore(nodes, [(DM, "a"), (DM, "b")])) == [FIG]


@pytest.mark.parametrize("own", ["a", "b"])
def test_two_nodes_with_one_uri_must_both_pass(grants, own):
    grants.add(SRC)
    nodes = {DM: node(DM, MODULE, source_url=SRC), "a": node(FIG), "b": node(FIG)}
    nodes[own] = node(FIG, source_url=OWN)
    store = FigureStore(nodes, [(DM, "a"), (DM, "b")])
    assert _seen(store) == []
    grants.add(OWN)
    assert _seen(store) == [FIG]


def test_every_page_is_read(grants, monkeypatch):
    monkeypatch.setattr(figure_reads, "_PAGE", 2)
    grants.add(SRC)
    dms = [f"dm:{n}" for n in range(5)]
    figs = [f"fig:{n}" for n in range(5)]
    store = FigureStore({**{d: node(d, MODULE, source_url=SRC) for d in dms},
                         **{f: node(f) for f in figs}},
                        [(dms[0], f) for f in figs] + [(dms[4], figs[0])])
    assert [f["uri"] for f in _reads(store).figures_of(dms[0])] == figs
    assert _reads(store).which_have_figures(dms) == {d: d in (dms[0], dms[4]) for d in dms}


def test_the_fields_of_a_figure(grants):
    grants.add(SRC)
    nodes = {DM: node(DM, MODULE, source_url=SRC), "a": node("fig:a"),
             "b": node("fig:b", label="", hasURL="s3://b", renderingOrigin="pipeline")}
    assert _reads(FigureStore(nodes, [(DM, "a"), (DM, "b")])).figures_of(DM) == [
        {"uri": "fig:a", "label": "fig:a", "url": None, "rendering_origin": ""},
        {"uri": "fig:b", "label": "", "url": "s3://b", "rendering_origin": "pipeline"}]


# ── an outage is never a no ──────────────────────────────────────────────────────────────────

def _one():
    return FigureStore({DM: node(DM, MODULE, source_url=SRC), FIG: node(FIG)}, [(DM, FIG)])


BOTH = {"route": lambda r, uri: r.figures_of(uri), "enrichment": lambda r, uri: r.which_have_figures([uri])}


@pytest.mark.parametrize("read", BOTH)
@pytest.mark.parametrize("uri", [DM, FIG, "dm:absent"])
def test_an_outage_of_the_directory_is_raised_whatever_was_asked_for(grants, read, uri):
    grants.add("down")
    with pytest.raises(gateway.GraphSourceUnavailable):
        BOTH[read](_reads(_one()), uri)


@pytest.mark.parametrize("read", BOTH)
def test_an_outage_at_a_figures_own_source_is_raised(monkeypatch, read):
    def can_read(subject, source):
        if source == OWN:
            raise gateway.GraphSourceUnavailable("authorization_unavailable")
        return True
    monkeypatch.setattr(gateway, "_can_read_graph_source", can_read)
    store = FigureStore({DM: node(DM, MODULE), FIG: node(FIG, source_url=OWN)}, [(DM, FIG)])
    with pytest.raises(gateway.GraphSourceUnavailable):
        BOTH[read](_reads(store), DM)


@pytest.mark.parametrize("read", BOTH)
@pytest.mark.parametrize("broken", ["open_raises", "run_raises"])
def test_an_outage_of_the_store_is_raised_without_its_text(grants, read, broken):
    grants.add(SRC)
    store = _one()
    setattr(store, broken, ConnectionError("the-stores-own-words"))
    with pytest.raises(FiguresNotRead) as e:
        BOTH[read](_reads(store), DM)
    assert "the-stores-own-words" not in str(e.value) and DM not in str(e.value)


def test_the_store_is_only_read_and_the_audit_line_names_no_node_and_no_account(grants, caplog):
    grants.add(SRC)
    store = _with_odd("not labelled Figure")
    with caplog.at_level(logging.INFO, logger=figure_reads.logger.name):
        _reads(store).figures_of(DM)
    short = hashlib.sha256(READER.encode()).hexdigest()[:8]
    assert [r.getMessage() for r in caplog.records] == [
        f"redaction operation=graph.route.neighbours subject=sha8={short} withheld=1"]
    assert READER not in caplog.text
    assert store.read_only() and all(store.read_only())


# ── no figure is looked up by itself ─────────────────────────────────────────────────────────

OPERATIONS = {n for n in dir(MeshGraphRouteReads) if callable(getattr(MeshGraphRouteReads, n))
              and not n.startswith("_")}
WALKS = {"has_neighbours": "from_identities", "neighbours": "of_identity"}


def _direct_lookups(monkeypatch, cls=FigureReads) -> list:
    """Every way `cls` reaches a figure other than from its data module. Each read the instance
    declares is recorded, and each public method is run on a data module and on a figure."""
    found, real = [], figure_reads.Neo4jRouteReads

    class Recorded:
        def __init__(self, **kw):
            self._real = real(**kw)
            found.extend(k for k in ("match_properties", "order_properties", "closure_depths") if kw[k])

        def __getattr__(self, name):
            def call(who, **kw):
                starts = kw.get(WALKS.get(name))
                starts = [starts] if isinstance(starts, str) else starts
                if starts is None or FIG in starts:
                    found.append(name)
                return getattr(self._real, name)(who, **kw)
            return call
    monkeypatch.setattr(figure_reads, "Neo4jRouteReads", Recorded)
    public = {n for n in vars(cls) if not n.startswith("_")} | {"figures_of", "which_have_figures", "starts"}
    assert public == {"figures_of", "which_have_figures", "starts"}, "run the new method here too"
    for uri in (DM, FIG):
        for read in BOTH.values():
            read(cls(_one(), WHO, gateway._readable_figures), uri)
        read(cls(_one(), WHO, gateway._readable_figures), uri)
    return found


def _operations_named(source: str) -> set[str]:
    return {n.attr for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Attribute)} & OPERATIONS


def test_no_figure_is_looked_up_by_itself(grants, monkeypatch):
    grants.update({SRC, FIG})
    source = Path(figure_reads.__file__).read_text(encoding="utf-8")
    assert _operations_named(source) == set(WALKS)
    assert _direct_lookups(monkeypatch) == []


def test_the_seal_sees_a_planted_lookup(grants, monkeypatch):
    grants.update({SRC, FIG})

    class Planted(FigureReads):
        def starts(self, uris):
            super().starts(uris)
            self._from = list(uris)
            return self._from
    assert set(_direct_lookups(monkeypatch, Planted)) == set(WALKS)
    assert _operations_named("self._reads().find(who, label='Figure')") == {"find"}


def test_a_figure_asked_for_by_uri_answers_as_a_missing_one(grants):
    grants.update({SRC, FIG})
    assert _seen(_one(), FIG) == _seen(_one(), "dm:absent") == []


def test_the_gateway_has_no_other_read_of_figures():
    source = Path(gateway.__file__).read_text(encoding="utf-8")
    assert not re.findall(r"\[:?\w*:hasFigure", source)
