"""Engine O's `/declared_query` checks WHO asks and, with the fleet flag on, WHAT the answer reads.

THE ORDER (architect, via Chris, 12-01, to lane/74 with gov): "the per-person and per-document check
on the declared-query route". The design and gov's three questions are in lane/74's placed packet of
12-02; the defaults below are the ones in code.

WHO ASKS. The caller is the VERIFIED caller (`_bound`). An absent, forged or unsigned token is
anonymous: 401, and nothing is asked of the directory or the store. The case runner calls with its
own credential and states the person (`on_behalf_of`); the `door: engine-o` row for
`svc:case-runner` on `declared_query` makes engine O check that PERSON and none of the runner. With
no row, the runner is checked as itself, and it holds no verb.

PER PERSON, ALWAYS. `can_invoke` on the verb's declared capability, for the bound subject, before
any select runs, with the fleet flag off as well as on. No -> 403 with a compliant refusal.

PER DOCUMENT, BEHIND ENABLE_AGENTIC_AUTH. Each select names the variables whose value is a module
(`documents`). Engine O projects them, asks `can_read` once for each distinct module, and cuts the
rows back, so with every module readable the answer is the flag-off answer exactly. One unreadable
module refuses the WHOLE answer, and the refusal does not name it.

WHAT IS REAL: the SDK's RS256 token path (the helpers are IMPORTED from
test_engine_o_binds_the_verified_caller), the bind, the delegate file loader, the verb registry, the
selects, `execute_sparql`'s scope wrap, and `_directory_check` down to `httpx.post`. WHAT IS A
DOUBLE: the JWKS, the held-domains directory, the Jena transport (answers from the committed
fixture `tests/fixtures/s1000d_mrad/mrad.ttl`) and Topaz (`httpx.post`, answering with real
`httpx.Response` objects through the real `check_answer`).

Run: uv run pytest tests/routing/test_the_declared_query_route_checks_the_person_and_each_module.py
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import rdflib
import yaml
from pydantic import ValidationError
from rdflib import URIRef

from agent_fleet.ontology_service import caller_binding as cb
from agent_fleet.ontology_service import main as eo
from agent_fleet.utils.declared_query import (
    Select, build_selects, load_query_verbs, policy_root, to_projection, verb_dirs,
)
from tests.routing.test_engine_o_binds_the_verified_caller import (  # noqa: F401 -- fixtures
    ALICE, BOB, _bearer, _forged, _unsigned, client, mesh,
)
from tests.test_the_fault_walk_reads_through_the_domain_scope import (
    FAULT_ISOLATION, INSTANCES, PARAMS, VERB, _dataset, _Jena,
)

REPO = Path(__file__).resolve().parents[2]
RUNNER = "svc:case-runner"
TOPAZ = "http://topaz.invalid"
DELEGATES = REPO / "policy" / "gateway_delegates.yaml"
CHART_DELEGATES = REPO / "helm" / "invincible-agent" / "files" / "policy" / "gateway_delegates.yaml"
VERB_FILE = REPO / "policy" / "overlays" / "openddil-lab" / "verbs" / "s1000d_fault_walk.yaml"
MIL = "http://edgy-solutions.com/ontology/mil#"

#: The modules the walk for PARAMS reads, read off the fixture by hand: the fault isolation module,
#: the two procedures it refers to, the parts list one of them refers to, and the module that
#: carries the planning interval. Pinned, so a mutant that stops asking about one is red.
MODULES = sorted(MIL + "dmc-ODMRAD-A-34-10-01-00A-" + s for s in (
    "421A-A", "520A-A", "720A-A", "941A-A", "320A-A"))


def _capability() -> str:
    return load_query_verbs(verb_dirs(policy_root()))[VERB].capability


class _Topaz:
    """`httpx.post` for `/api/v3/directory/check`: records each question, answers from `allow`
    ({(object_type, object_id, subject)}) with a real Response. `down` names the object types
    whose question raises a transport error; `malformed` those answered with a non-boolean;
    `notfound` those answered 404; `defect` those whose asking raises something that is not a
    transport error (a defect inside the check)."""

    def __init__(self, allow=(), down=(), malformed=(), notfound=(), defect=()):
        self.allow, self.down, self.malformed = set(allow), set(down), set(malformed)
        self.notfound, self.defect = set(notfound), set(defect)
        self.asked: list[tuple[str, str, str, str]] = []

    def __call__(self, url, json=None, **kw):
        assert url == f"{TOPAZ}/api/v3/directory/check", url
        assert json["subject_type"] == "user", json
        q = (json["object_type"], json["object_id"], json["relation"], json["subject_id"])
        self.asked.append(q)
        req = httpx.Request("POST", url)
        if q[0] in self.down:
            raise httpx.ConnectError("refused", request=req)
        if q[0] in self.malformed:
            return httpx.Response(200, json={"check": "yes"}, request=req)
        if q[0] in self.notfound:
            return httpx.Response(404, json={}, request=req)
        if q[0] in self.defect:
            raise RuntimeError("a defect inside the check")
        return httpx.Response(200, json={"check": (q[0], q[1], q[3]) in self.allow}, request=req)

    def subjects(self) -> set[str]:
        return {q[3] for q in self.asked}

    def of(self, object_type: str) -> list[tuple[str, str, str, str]]:
        return [q for q in self.asked if q[0] == object_type]


@pytest.fixture()
def jena(monkeypatch):
    j = _Jena(_dataset(INSTANCES))
    monkeypatch.setattr(eo, "_JENA_ENDPOINT", "http://jena/ds/query")
    monkeypatch.setattr(eo, "_jena_client", lambda: j)
    monkeypatch.delenv("WORKFLOW_DEFINITIONS_DIR", raising=False)
    return j


def _topaz(monkeypatch, *, flag=False, **kw) -> _Topaz:
    t = _Topaz(**kw)
    monkeypatch.setattr(eo, "TOPAZ_DIRECTORY_URL", TOPAZ)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", flag)
    monkeypatch.setattr(eo.httpx, "post", t)
    return t


def _may_walk(who=ALICE) -> set:
    return {("capability", _capability(), who)}


def _may_read(modules=MODULES, who=ALICE) -> set:
    return {("document", m, who) for m in modules}


def _ask(client, headers=None, **body):
    return client.post("/declared_query", json={"verb": VERB, "params": PARAMS, **body},
                       headers=headers or {})


@pytest.fixture()
def delegates(monkeypatch):
    """The SHIPPED delegates file, unless an arm writes its own."""
    monkeypatch.setenv("ENGINE_O_DELEGATES_FILE", str(DELEGATES))


# -- who asks --------------------------------------------------------------------------------------

@pytest.mark.parametrize("headers", [
    pytest.param(dict, id="no-token"),
    pytest.param(_forged, id="forged"),
    pytest.param(_unsigned, id="unsigned"),
])
def test_a_caller_who_is_not_verified_is_401_and_nothing_is_asked_or_read(
        client, jena, monkeypatch, headers):
    topaz = _topaz(monkeypatch, allow=_may_walk() | _may_read())
    r = _ask(client, headers())
    assert r.status_code == 401, r.text
    assert r.json()["detail"]["error"] == "unauthenticated", r.text
    assert (topaz.asked, jena.posted) == ([], []), (topaz.asked, jena.posted)


def test_a_person_without_the_capability_is_403_before_any_select_runs(client, jena, monkeypatch):
    topaz = _topaz(monkeypatch, allow=_may_walk(BOB))
    r = _ask(client, _bearer(ALICE))
    assert r.status_code == 403, r.text
    cap = _capability()
    assert r.json()["detail"]["refusal"] == {
        "policy_id": f"capability_grants:{cap}", "missing_binding": f"can_invoke {cap}",
        "candidates": []}, r.text
    assert topaz.asked == [("capability", cap, "can_invoke", ALICE)], topaz.asked
    assert jena.posted == [], jena.posted


def test_a_person_with_the_capability_walks_and_the_flag_off_asks_no_document(
        client, jena, monkeypatch):
    """The positive control for the two arms above, and the flag-off half of the document check."""
    topaz = _topaz(monkeypatch, allow=_may_walk())
    r = _ask(client, _bearer(ALICE))
    assert r.status_code == 200, r.text
    assert r.json()["selects"]["fault_isolation"] == FAULT_ISOLATION, r.text
    assert topaz.asked == [("capability", _capability(), "can_invoke", ALICE)], topaz.asked


def test_the_capability_is_asked_with_the_fleet_flag_on_too(client, jena, monkeypatch):
    topaz = _topaz(monkeypatch, flag=True, allow=_may_read())  # every module, not the verb
    r = _ask(client, _bearer(ALICE))
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["refusal"]["policy_id"].startswith("capability_grants:"), r.text
    assert jena.posted == [], jena.posted


def test_the_case_runner_stating_a_person_is_checked_as_that_person(
        client, jena, monkeypatch, delegates):
    topaz = _topaz(monkeypatch, flag=True, allow=_may_walk() | _may_read())
    r = _ask(client, _bearer(RUNNER), on_behalf_of=ALICE)
    assert r.status_code == 200, r.text
    assert topaz.subjects() == {ALICE}, topaz.asked


def test_without_the_row_the_case_runner_is_checked_as_itself_and_refused(
        client, jena, monkeypatch, tmp_path):
    """Differs from the arm above ONLY in the delegates file."""
    p = tmp_path / "delegates.yaml"
    p.write_text("gateway_delegates: []\n", encoding="utf-8")
    monkeypatch.setenv("ENGINE_O_DELEGATES_FILE", str(p))
    topaz = _topaz(monkeypatch, flag=True, allow=_may_walk() | _may_read())
    r = _ask(client, _bearer(RUNNER), on_behalf_of=ALICE)
    assert r.status_code == 403, r.text
    assert topaz.asked == [("capability", _capability(), "can_invoke", RUNNER)], topaz.asked
    assert jena.posted == [], jena.posted


def test_a_person_stating_someone_else_is_checked_as_themselves(
        client, jena, monkeypatch, delegates):
    topaz = _topaz(monkeypatch, allow=_may_walk())  # alice may walk, bob may not
    r = _ask(client, _bearer(BOB), on_behalf_of=ALICE)
    assert r.status_code == 403, r.text
    assert topaz.subjects() == {BOB}, topaz.asked


@pytest.mark.parametrize("path", [DELEGATES, CHART_DELEGATES], ids=["policy", "chart"])
def test_the_shipped_delegates_name_the_case_runner_for_declared_query_only(path):
    assert cb.load_delegates(str(path)).get(RUNNER) == frozenset({"declared_query"})


# -- what the answer reads ---------------------------------------------------------------------------

def test_with_every_module_readable_the_answer_is_the_flag_off_answer_and_each_is_asked_once(
        client, jena, monkeypatch):
    _topaz(monkeypatch, allow=_may_walk())
    off = _ask(client, _bearer(ALICE))
    topaz = _topaz(monkeypatch, flag=True, allow=_may_walk() | _may_read())
    on = _ask(client, _bearer(ALICE))
    assert (off.status_code, on.status_code) == (200, 200), (off.text, on.text)
    assert on.json() == off.json()
    asked = [q[1] for q in topaz.of("document")]
    assert asked == MODULES, asked  # each once, sorted, and exactly the walk's modules
    assert {q[2:] for q in topaz.of("document")} == {("can_read", ALICE)}, topaz.asked


@pytest.mark.parametrize("hidden", MODULES, ids=[m.rsplit("-", 2)[-2] for m in MODULES])
def test_one_unreadable_module_refuses_the_whole_answer_and_is_not_named(
        client, jena, monkeypatch, hidden):
    topaz = _topaz(monkeypatch, flag=True,
                   allow=_may_walk() | _may_read([m for m in MODULES if m != hidden]))
    r = _ask(client, _bearer(ALICE))
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["refusal"] == {
        "policy_id": "asset_grants", "missing_binding": "reader(document)", "candidates": []}, r.text
    assert "dmc-" not in r.text and MIL not in r.text, r.text
    assert ("document", hidden, "can_read", ALICE) in topaz.asked, topaz.asked


class _Unbinding(_Jena):
    """The store answers, but leaves `?fi` unbound in every row: a row that names no module."""

    async def post(self, url, data=None, headers=None, **kw):
        r = await super().post(url, data=data, headers=headers, **kw)
        body = r.json()
        for b in body["results"]["bindings"]:
            b.pop("fi", None)
        return SimpleNamespace(status_code=200, json=lambda: body)


def test_a_row_that_names_no_module_refuses_the_answer(client, jena, monkeypatch):
    """With every module readable (the control is the all-readable arm above), a row whose
    declared module is unbound cannot be checked, so it is refused, not served unchecked."""
    unbinding = _Unbinding(jena.ds)
    monkeypatch.setattr(eo, "_jena_client", lambda: unbinding)
    topaz = _topaz(monkeypatch, flag=True, allow=_may_walk() | _may_read())
    r = _ask(client, _bearer(ALICE))
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["refusal"]["policy_id"] == "asset_grants", r.text
    assert topaz.of("document") == [], topaz.asked


@pytest.mark.parametrize("flag,kind,how", [
    (False, "capability", "down"), (False, "capability", "malformed"),
    (True, "document", "down"), (True, "document", "malformed"),
], ids=["capability-down", "capability-malformed", "document-down", "document-malformed"])
def test_a_directory_that_cannot_answer_is_503_never_a_yes(client, jena, monkeypatch, flag, kind, how):
    _topaz(monkeypatch, flag=flag, allow=_may_walk() | _may_read(), **{how: {kind}})
    r = _ask(client, _bearer(ALICE))
    assert r.status_code == 503, r.text
    assert r.json()["detail"]["error"] == "authorization_unavailable", r.text


@pytest.mark.parametrize("flag,kind,how,policy", [
    (False, "capability", "unwired", "capability_grants:"),
    (False, "capability", "notfound", "capability_grants:"),
    (False, "capability", "defect", "capability_grants:"),
    (True, "document", "notfound", "asset_grants"),
    (True, "document", "defect", "asset_grants"),
], ids=["capability-unwired", "capability-404", "capability-defect", "document-404",
        "document-defect"])
def test_a_directory_that_is_unwired_does_not_know_or_breaks_is_a_no(
        client, jena, monkeypatch, flag, kind, how, policy):
    """Fail closed, on this route's own seal (gov on #627: E11-E13 were killed only by older
    seals of the shared check). A 403, never an answer; the 503 arm above is the outage class."""
    topaz = _topaz(monkeypatch, flag=flag, allow=_may_walk() | _may_read(),
                   **({} if how == "unwired" else {how: {kind}}))
    if how == "unwired":
        monkeypatch.setattr(eo, "TOPAZ_DIRECTORY_URL", "")
    r = _ask(client, _bearer(ALICE))
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["refusal"]["policy_id"].startswith(policy), r.text
    assert topaz.of(kind) or how == "unwired", topaz.asked


# -- the declaration ----------------------------------------------------------------------------------

_BODY = "SELECT ?dmc WHERE { ?fi <urn:p> ?dmc . }"


@pytest.mark.parametrize("documents,why", [
    (None, "documents"), (["nope"], "not variables"), (["fi", "fi"], "twice"),
], ids=["absent", "not-in-body", "twice"])
def test_a_select_that_does_not_declare_its_modules_properly_does_not_load(documents, why):
    doc = {"sparql": _BODY, "cardinality": "one"}
    if documents is not None:
        doc["documents"] = documents
    with pytest.raises(ValidationError, match=why):
        Select(**doc)
    # control: the same select with a proper declaration loads
    assert Select(sparql=_BODY, cardinality="one", documents=["fi"]).documents == ["fi"]


_SELECTED = "SELECT DISTINCT ?a WHERE { ?d <urn:x:has> ?a . } "
_COUNTED = _SELECTED + "ORDER BY ?a "
_GROUPED = _SELECTED + "GROUP BY ?a "


@pytest.mark.parametrize("tail", [
    "ORDER BY ?a LIMIT 2", "ORDER BY ?a OFFSET 1", "ORDER BY ?a limit 2 offset 1",
    "GROUP BY ?a ORDER BY ?a", "group\n  by ?a order by ?a", "HAVING (COUNT(?d) > 1) ORDER BY ?a",
    "GROUP BY ?a HAVING (COUNT(?d) > 1) ORDER BY ?a",
], ids=["limit", "offset", "both-lowercase", "group-by", "group-by-lowercase-across-lines",
        "having", "group-by-having"])
def test_a_select_that_names_documents_takes_no_modifier_that_counts_or_groups(tail):
    """gov on #627 and #632: a modifier that counts or groups rows acts on the checked build's
    rows, not the declared ones. The control differs only in `documents`: reading none, the select
    loads."""
    with pytest.raises(ValidationError, match="LIMIT|OFFSET|GROUP BY|HAVING"):
        Select(sparql=_SELECTED + tail, cardinality="many", documents=["d"])
    assert Select(sparql=_SELECTED + tail, cardinality="many", documents=[]).documents == []


def _rows(sparql: str, documents: list[str], *, checked: bool):
    """The real build (checked or not) of `sparql` over gov's three triples, and the rows the
    store returns for it. The select is constructed without validation, so the build of one the
    loader now refuses can still be measured."""
    g = rdflib.Graph()
    for d, a in (("d1", "a1"), ("d2", "a1"), ("d3", "a2")):
        g.add((URIRef("urn:x:" + d), URIRef("urn:x:has"), URIRef("urn:x:" + a)))
    s = Select.model_construct(sparql=sparql, cardinality="many", documents=documents,
                               integers=[], added_later=False)
    text = build_selects(SimpleNamespace(verb="m", params={}, selects={"s": s}), {},
                         documents=checked)["s"]
    return s, [{k: str(v) for k, v in r.asdict().items()} for r in g.query(text)]


def _answer(documents: list[str], tail: str, *, checked: bool) -> list[str]:
    """`_COUNTED + tail`, cut back by the real `to_projection`."""
    s, rows = _rows(_COUNTED + tail, documents, checked=checked)
    return [r["a"].removeprefix("urn:x:") for r in to_projection(s, rows)]


@pytest.mark.parametrize("tail,unchecked,checked", [
    ("LIMIT 2", ["a1", "a2"], ["a1"]), ("OFFSET 1", ["a2"], ["a1", "a2"]),
], ids=["limit", "offset"])
def test_why_a_counted_select_naming_documents_would_answer_differently_when_checked(
        tail, unchecked, checked):
    """gov's measurement, kept as the reason for the refusal above. The control row: with
    `documents: []` the checked build IS the unchecked one, which is why that select may keep them."""
    assert _answer(["d"], tail, checked=False) == unchecked
    assert _answer(["d"], tail, checked=True) == checked
    assert _answer([], tail, checked=True) == _answer([], tail, checked=False) == unchecked
    assert _answer(["d"], "", checked=True) == _answer(["d"], "", checked=False) == ["a1", "a2"]


@pytest.mark.parametrize("tail,answer,rests_on", [
    ("ORDER BY ?a", ["a1", "a2"], {"d1", "d2", "d3"}),
    ("HAVING (COUNT(?d) > 1) ORDER BY ?a", ["a1"], {"d1", "d2"}),
], ids=["group-by", "having"])
def test_why_a_grouped_select_naming_documents_would_check_too_few_documents(
        tail, answer, rests_on):
    """gov's measurement on #632, kept as the reason for the refusal above. The checked build adds
    the document variable to the projection but not to the group, so the store keeps one document
    per group: the answer is the unchecked one, but the documents handed to the check are fewer
    than the answer rests on. Under the HAVING, `a1` is answered BECAUSE two documents hold it, so
    a person refused one of them would learn that it exists."""
    s, unchecked = _rows(_GROUPED + tail, ["d"], checked=False)
    assert [r["a"].removeprefix("urn:x:") for r in to_projection(s, unchecked)] == answer
    s, checked = _rows(_GROUPED + tail, ["d"], checked=True)
    assert [r["a"].removeprefix("urn:x:") for r in to_projection(s, checked)] == answer
    handed = {r["d"].removeprefix("urn:x:") for r in checked}
    assert len(handed) == len(answer) and handed < rests_on, handed
    # control: the same select without the group hands the check every document it reads
    s, rows = _rows(_COUNTED, ["d"], checked=True)
    assert {r["d"].removeprefix("urn:x:") for r in rows} == {"d1", "d2", "d3"}


_TYPED = re.compile(r"\?(\w+)\s+a\s+mil:\w*DataModule\b")
# Either end of `refersToDataModule`; `refersToDataModule?` (a zero-or-one path, as `warnings`
# uses) is the same edge. Two patterns, because one match would consume the subject's edge.
_REFERS_FROM = re.compile(r"\?(\w+)\s+mil:refersToDataModule[?*+]?\s")
_REFERS_TO = re.compile(r"mil:refersToDataModule[?*+]?\s+\?(\w+)")


def test_every_module_variable_of_the_shipped_walk_is_declared():
    """Read off the YAML text, not the loader: a variable typed as a data module, or on either end
    of `refersToDataModule`, is a module the row is drawn through, and must be declared."""
    selects = yaml.safe_load(VERB_FILE.read_text(encoding="utf-8"))["selects"]
    assert len(selects) >= 9, list(selects)
    for name, s in selects.items():
        found = set(_TYPED.findall(s["sparql"]))
        found |= set(_REFERS_FROM.findall(s["sparql"])) | set(_REFERS_TO.findall(s["sparql"]))
        assert found, name
        assert set(s["documents"]) == found, (name, s["documents"], found)


# -- the runner says whom it asks for, over its own credential only -------------------------------------

@pytest.fixture()
def runner_wire(monkeypatch):
    from tests.test_a_declared_query_walks_the_manual import ex
    sent = []

    def _post(url, json, headers, timeout):
        sent.append({"json": json, "headers": dict(headers)})
        return SimpleNamespace(status_code=200, text="", raise_for_status=lambda: None,
                               json=lambda: {"selects": {}})
    monkeypatch.setattr(ex, "check_can_invoke", lambda cap, who, **kw: True)
    monkeypatch.setattr(ex, "mint_case_runner_token", lambda **kw: "case-runner-token")
    monkeypatch.setattr(ex.requests, "post", _post)
    return ex, sent


@pytest.mark.parametrize("identity,stated,bearer", [
    ({"authz_id": ALICE}, ALICE, "case-runner-token"),
    ({"authz_id": ALICE, "user_jwt": "alices-token"}, None, "alices-token"),
], ids=["runner-credential", "persons-token"])
def test_the_runner_states_the_person_only_over_its_own_credential(runner_wire, identity, stated, bearer):
    ex, sent = runner_wire
    decl = load_query_verbs(verb_dirs(policy_root()))[VERB]
    ex.execute_declared_query(decl, dict(PARAMS), identity)
    [post] = sent
    assert post["json"].get("on_behalf_of") == stated, post["json"]
    assert post["headers"]["Authorization"] == f"Bearer {bearer}", post["headers"]
