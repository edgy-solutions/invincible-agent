"""Which answer is the newest in a fold of re-runs, for the person who owns the fold.

saf's ruling of 2026-12-24: a re-run the person does not own counts as missing, its id never reaches
them, and the walk stops at the first answer they may not read, even if they own a later one.

Run: uv run pytest tests/routing/test_the_newest_in_a_fold_is_the_owners.py -q
"""
from __future__ import annotations

import ast
import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from iagent_mesh import Initiator

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO / "src"), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import iagent.answer_fold as fold  # noqa: E402
import iagent.gateway as gw  # noqa: E402
from iagent.artifact_reads import ARTIFACT_BY_ID_CYPHER  # noqa: E402
from tests.figure_store import MODULE, FigureStore, node  # noqa: E402
from tests.test_mesh_route_reads_conforms import _Store  # noqa: E402

ME, OTHER = "u1", "someone-else"
VERB, SUBJECT = "urn:verb:spend", "urn:subj"


class _Rows(list):
    def single(self):
        return self[0] if self else None


class _Answers(_Store):
    """The answers as `{id: (owner, properties)}`. It answers the adapter's `find` and the gateway's
    read of one answer. `down_after` is how many ownership reads work before they start failing."""

    def __init__(self, answers, *, down_after=None, **kw):
        super().__init__(nodes={i: (["AnswerArtifact"], {"id": i, **props})
                                for i, (_, props) in answers.items()}, edges=[], **kw)
        self.answers, self.down_after, self.asked = answers, down_after, []

    def run(self, cypher, **params):
        if cypher != ARTIFACT_BY_ID_CYPHER:
            return super().run(cypher, **params)
        if self.down_after is not None and len(self.asked) >= self.down_after:
            raise ConnectionError("the ownership read is down")
        self.asked.append((params["user_id"], params["artifact_id"]))
        if params["artifact_id"] not in self.answers:
            return _Rows()
        owner, props = self.answers[params["artifact_id"]]
        return _Rows([{"id": params["artifact_id"], "is_owner": owner == params["user_id"], **props}])


def _rerun(owner, of, at, **more):
    return owner, {"rerun_of": of, "accepted_at": at, **more}


FIRST = {"a": (ME, {})}
MINE = {**FIRST, "b": _rerun(ME, "a", 1)}
FOREIGN = {**FIRST, "x": _rerun(OTHER, "a", 1)}
BEHIND_A_FOREIGN_ONE = {**FOREIGN, "c": _rerun(ME, "x", 2)}
FORKED = {**MINE, "x": _rerun(OTHER, "a", 9), "c": _rerun(ME, "b", 2), "x2": _rerun(OTHER, "c", 9)}

FOLDS = {
    "no re-run": (FIRST, None, "a"),
    "a re-run of their own": (MINE, "b", "b"),
    "a re-run of someone else's": (FOREIGN, None, "a"),
    "their own behind someone else's": (BEHIND_A_FOREIGN_ONE, None, "a"),
    "their own beside later ones of someone else's": (FORKED, "b", "c"),
    "two of their own": ({**MINE, "c": _rerun(ME, "a", 2)}, "c", "c"),
    "two of their own, stored the other way round": (
        {**FIRST, "b": _rerun(ME, "a", 2), "c": _rerun(ME, "a", 1)}, "b", "b"),
    "one with no time beside one with a time": ({**MINE, "c": (ME, {"rerun_of": "a"})}, "b", "b"),
    "a re-run on a canvas": ({**FIRST, "b": _rerun(ME, "a", 1, canvas_id="k")}, None, "a"),
    "a re-run that a delegate's workflow seeded for someone else": (
        {**FIRST, "x": _rerun(OTHER, "a", 1, seeded_by=ME)}, None, "a"),
}


@pytest.mark.parametrize("name", FOLDS)
def test_the_newest_is_the_last_one_their_own_chain_reaches(name):
    answers, next_one, last = FOLDS[name]
    assert fold.newest_rerun(_Answers(answers), ME, "a") == next_one
    assert fold.newest_in_fold(_Answers(answers), ME, "a") == last


def test_nothing_behind_a_foreign_answer_is_read():
    store = _Answers(BEHIND_A_FOREIGN_ONE)
    assert fold.newest_in_fold(store, ME, "a") == "a"
    assert "c" not in {asked for _, asked in store.asked}


def test_a_circle_of_reruns_ends():
    circle = {"a": _rerun(ME, "b", 2), "b": _rerun(ME, "a", 1)}
    assert fold.newest_in_fold(_Answers(circle), ME, "a") in circle


def test_a_person_who_does_not_own_the_first_answer_reads_no_rerun_of_it():
    """Even one they own themselves. The store is not searched."""
    store = _Answers({"a": (OTHER, {}), "b": _rerun(ME, "a", 1)})
    assert fold.newest_rerun(store, ME, "a") is None
    assert store.runs == []


@pytest.mark.parametrize("broken", [
    {"open_raises": ConnectionError("down")}, {"run_raises": RuntimeError("down")},
    {"down_after": 0}, {"down_after": 1},
])
def test_an_outage_is_not_read_as_no_rerun(broken):
    for read in (fold.newest_rerun, fold.newest_in_fold):
        with pytest.raises(RuntimeError) as e:
            read(_Answers(MINE, **broken), ME, "a")
        assert "b" not in str(e.value).split() and "'a'" not in str(e.value)


def test_the_audit_line_counts_what_was_withheld_and_names_no_answer(caplog):
    with caplog.at_level(logging.INFO, logger=fold.logger.name):
        fold.newest_rerun(_Answers({**FIRST, "foreign-rerun": _rerun(OTHER, "a", 1)}), ME, "a")
    assert [r.getMessage() for r in caplog.records] == [
        f"redaction operation=graph.route.find subject={ME} withheld=1"]


# ── the two routes, over the same store ──────────────────────────────────────────────────────

class _Cell:
    persona, domain = "P1", "D1"


class _User:
    class entitlements:
        cells = [_Cell()]
    id, authz_id, email, entitlement_source, azp = ME, "a@example.invalid", "a@example.invalid", "none", None


class _Request:
    headers = {"authorization": "Bearer t"}


@pytest.fixture
def route(monkeypatch):
    import iagent.verb_lookup as vl
    monkeypatch.setenv("IAGENT_RERUN_ENABLED", "true")
    monkeypatch.setattr(gw, "_delegate_principals", dict)
    monkeypatch.setattr(gw, "_rerun_cell", lambda *a: (True, None))
    monkeypatch.setattr(vl, "find_compatible_verbs",
                        lambda *a, **k: ([{"verb_iri": VERB, "slots": []}], None))
    intent = json.dumps({"verb_iri": VERB, "subject_uri": SUBJECT, "settings": {}})

    def use(answers, **kw):
        answers = {i: (owner, {"resolved_intent": intent, **props})
                   for i, (owner, props) in answers.items()}
        monkeypatch.setattr(gw, "neo4j_driver", _Answers(answers, **kw))
    return use


async def _controls(answer_id):
    return "controls" in await gw.get_answer_body(answer_id, _User(), _Request())


async def _refusal(answer_id):
    """What the re-run route says before it looks at the measure, as `(status, detail)`."""
    with pytest.raises(HTTPException) as e:
        await gw._rerun_prestream(
            gw.InterviewRequest(message="", session_id="s", rerun={"of": answer_id}), _User())
    return e.value.status_code, e.value.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("answers", [FOREIGN, BEHIND_A_FOREIGN_ONE])
async def test_a_foreign_rerun_leaves_the_controls_and_never_reaches_the_reply(route, answers):
    route(answers)
    assert await _controls("a")
    status, detail = await _refusal("a")
    route(FIRST)
    assert (status, detail) == await _refusal("a"), "a foreign re-run changed the reply"
    assert detail["cause"] != "rerun_not_newest"


@pytest.mark.asyncio
async def test_their_own_rerun_withdraws_the_controls_and_the_409_names_it(route):
    route(FORKED)
    assert not await _controls("a") and await _controls("c")
    status, detail = await _refusal("a")
    assert (status, detail["cause"], detail["newest"]) == (409, "rerun_not_newest", "c")


@pytest.mark.asyncio
async def test_the_owner_is_the_id_the_answer_was_stamped_with(route, monkeypatch):
    """PRODUCED_FOR holds the token's `sub`. Asked with the authorization identity instead, every
    re-run would read as someone else's."""
    route(MINE)
    await _refusal("a")
    assert {who for who, _ in gw.neo4j_driver.asked} == {ME}


@pytest.mark.asyncio
async def test_an_outage_omits_the_controls_and_stops_the_rerun(route):
    route(MINE, down_after=1)  # the answer itself is read, then the ownership reads fail
    assert not await _controls("a")
    route(MINE, down_after=1)
    with pytest.raises(RuntimeError):
        await gw._rerun_prestream(
            gw.InterviewRequest(message="", session_id="s", rerun={"of": "a"}), _User())


# ── the seal: every caller's gates ask the authority ─────────────────────────────────────────

ADAPTERS = {"Neo4jRouteReads": "agent_fleet/utils/mesh_route_reads.py",
            "Neo4jExplore": "agent_fleet/utils/mesh_explore.py"}


def _uses(source: str) -> tuple[int, list[int]]:
    """How many times an adapter is constructed in `source`, and the lines that name one in any other
    way: under another name, as a value, or as a string."""
    tree = ast.parse(source)
    built = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    count, odd = 0, []
    for n in ast.walk(tree):
        name = (n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute)
                else n.value if isinstance(n, ast.Constant) else None)
        if isinstance(n, ast.alias) and n.name in ADAPTERS and n.asname not in (None, n.name):
            odd.append(n.lineno)
        elif isinstance(name, str) and name in ADAPTERS:
            if id(n) in built:
                count += 1
            else:
                odd.append(n.lineno)
    return count, odd


def _gates_of_the_fold(monkeypatch, store):
    """The gates `answer_fold` passes, asked about the answer "a": `gate(who) -> bool`."""
    passed = {}
    monkeypatch.setattr(fold, "Neo4jRouteReads", lambda **kw: passed.update(kw))

    fold._reads(store, "a")
    [(label, entity)] = passed["entities"].items()
    return {
        "label_gate": lambda who: bool(passed["label_gate"](who, [label])),
        "gates": lambda who: bool(entity.may_read(who, ["a"])),
    }


class _Documents(FigureStore):
    """The data module "a", whose one source is its own uri. Only its owner may read that document."""

    def __init__(self, *, down_after=None):
        super().__init__({"a": node("a", MODULE)}, [])
        self.down_after, self.asked = down_after, []

    def can_read(self, subject, source):
        if self.down_after is not None and len(self.asked) >= self.down_after:
            raise ConnectionError("the directory is down")
        self.asked.append((subject, source))
        return subject == ME


def _gates_of_the_figures(monkeypatch, store):
    """The gates the gateway's figure reads pass, asked about the data module "a"."""
    passed = {}
    monkeypatch.setattr(sys.modules[gw.FigureReads.__module__], "Neo4jRouteReads",
                        lambda **kw: passed.update(kw))
    monkeypatch.setattr(gw, "neo4j_driver", store)
    monkeypatch.setattr(gw, "_can_read_graph_source", store.can_read)

    def ask(who, gate):
        reads = gw._figure_reads(who.subject)
        assert reads.starts(["a"]) == ["a"]
        reads._reads()
        return gate(who)

    def every_label(who):
        answers = {tuple(e.may_read(who, ["a"])) for e in passed["entities"].values()}
        assert len(answers) == 1, "two labels of one node are gated differently"
        return bool(answers.pop())
    return {
        "label_gate": lambda who: ask(who, lambda w: bool(passed["label_gate"](w, list(passed["entities"])))),
        "gates": lambda who: ask(who, every_label),
    }


#: Every module that constructs an adapter: the number of constructions, its gates, and a store in
#: which `ME` passes for "a" and `OTHER` does not.
SITES = {
    "src/iagent/answer_fold.py": (1, _gates_of_the_fold, lambda **kw: _Answers(MINE, **kw)),
    "src/iagent/figure_reads.py": (1, _gates_of_the_figures, _Documents),
}


def _faults(gate, make_store) -> list[str]:
    """What is wrong with a gate. `gate(store)` answers for one that the owner should pass."""
    who = {s: Initiator(subject=s, kind="person") for s in (ME, OTHER)}
    out = []
    if not gate(make_store())(who[ME]):
        out.append("refuses the owner")
    if gate(make_store())(who[OTHER]):
        out.append("admits someone else")
    store = make_store()
    gate(store)(who[OTHER])
    if (OTHER, "a") not in store.asked:
        out.append("does not ask about this person and this node")
    try:
        gate(make_store(down_after=0))(who[ME])
        out.append("answers while the authority is down")
    except ConnectionError:
        pass
    return out


def test_every_construction_of_an_adapter_is_a_known_site():
    """The adapters' own files count too: a factory there would hand out one with its own gates, and
    its caller would never name the adapter."""
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "src", "agent_fleet"],
                           cwd=_REPO, capture_output=True, text=True, check=True).stdout.split("\n")
    found, odd = {}, {}
    for f in files:
        if not f.endswith(".py") or not (_REPO / f).is_file():
            continue
        source = (_REPO / f).read_text(encoding="utf-8")
        if any(a in source for a in ADAPTERS):
            count, lines = _uses(source)
            found.update({f: count} if count else {})
            odd.update({f: lines} if lines else {})
    assert found == {f: n for f, (n, *_) in SITES.items()}, "give a new site its gates in SITES"
    assert odd == {}, "construct the adapter by its own name, where this test can see it"


@pytest.mark.parametrize("source, expected", [
    ("Neo4jRouteReads(a=1)", (1, [])),
    ("m.Neo4jExplore(a=1)", (1, [])),
    ("from m import Neo4jRouteReads as N\nN(a=1)", (0, [1])),
    ("f = partial(Neo4jRouteReads, a=1)", (0, [1])),
    ("getattr(m, 'Neo4jExplore')(a=1)", (0, [1])),
    ("from m import Neo4jRouteReads", (0, [])),
    ("class Neo4jRouteReads: pass", (0, [])),
    ("class Neo4jRouteReads:\n    @classmethod\n    def open(cls): return Neo4jRouteReads(a=1)", (1, [])),
])
def test_the_census_sees_each_way_to_construct_one(source, expected):
    assert _uses(source) == expected


@pytest.mark.parametrize("which", ["label_gate", "gates"])
@pytest.mark.parametrize("site", SITES)
def test_the_gates_of_every_site_ask_the_authority(site, which, monkeypatch):
    _, gates, make_store = SITES[site]
    assert _faults(lambda store: gates(monkeypatch, store)[which], make_store) == []


@pytest.mark.parametrize("planted, says", [
    (lambda store: lambda who: True, "admits someone else"),
    (lambda store: lambda who: False, "refuses the owner"),
    (lambda store: lambda who: who.subject == ME, "answers while the authority is down"),
])
def test_a_gate_that_answers_by_itself_is_red(planted, says):
    assert says in _faults(planted, lambda **kw: _Answers(MINE, **kw))
