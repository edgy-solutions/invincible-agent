"""`/classify_legacy_table` answers from one identity's own domains and visible classes.

The architect's order (2026-12-25) and saf's rules for it: a run started by a person's drop is held to
that person through a declared delegation. A run with nobody behind it is held to the service's row in
`service_classify_domains.yaml`. The run says which it is, and neither is ever carried over to the
other. Each candidate class is asked for that same identity before the model. A refusal carries a
reason code, and a directory, a policy file or an authorizer that cannot answer is a 503.

Both reads and the model are doubles; the binding and the class check are the real ones, with only
the directory's and the authorizer's answers replaced.
"""
from __future__ import annotations

import ast
import inspect
import logging
import re
import types
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from agent_fleet.ontology_service import main as eo
from agent_fleet.utils.failure_text import sha8
from tests._helpers import verified_caller

SERVICE, ALICE = "svc:doc-tools", "alice@example.com"
HELD = "DATA_ENGINEERING"
DROP, PIPELINE = {"run": "drop", "on_behalf_of": ALICE}, {"run": "pipeline"}
BOTH = pytest.mark.parametrize("run, who, path", [(DROP, ALICE, "delegated"), (PIPELINE, SERVICE, "pipeline")],
                               ids=["a person's drop", "nobody behind it"])
OPEN, SHUT, ALSO_OPEN = "http://x/onto#Open", "http://x/onto#Shut", "http://x/onto#AlsoOpen"


class Rig:
    def __init__(self, monkeypatch, tmp_path):
        self.monkeypatch = monkeypatch
        self.files = {"ENGINE_O_DELEGATES_FILE": tmp_path / "delegates.yaml",
                      "ENGINE_O_SERVICE_DOMAINS_FILE": tmp_path / "domains.yaml"}
        for env, path in self.files.items():
            monkeypatch.setenv(env, str(path))
        monkeypatch.setenv("TOPAZ_DIRECTORY_URL", "http://directory.invalid")
        self.delegate("classify_legacy_table")
        self.may_classify(HELD)
        self.pool, self.graph = [OPEN, SHUT, ALSO_OPEN], []
        self.searched, self.graph_read, self.offered, self.asked, self.model_calls = [], [], [], [], []
        self.answer = lambda iri: httpx.Response(200, json={"decisions": [{"decision": "allowed", "is": iri != SHUT}]})
        self.caller = verified_caller.install(monkeypatch, eo, SERVICE, {ALICE: [HELD]})
        rig = self

        async def _search(query, domain=None, domains=None, limit=10):
            rig.searched.append((domain, domains))
            return [{"uri": u, "label": "l", "description": "d"} for u in rig.pool]

        async def _graph(_query, domain="MAINTENANCE", **_k):
            rig.graph_read.append(domain)
            return [{"cls": u, "label": "l", "definition": "d"} for u in rig.graph]

        class _Builder:
            class OntologyClass:
                @staticmethod
                def add_value(uri):
                    rig.offered.append(uri)
                    return types.SimpleNamespace(description=lambda _text: None)

        async def _classify(**kw):
            rig.model_calls.append(kw["domain"])
            return types.SimpleNamespace(resolved_uri=rig.offered[0], confidence_score=0.9, reasoning="r")

        def _post(url, **kw):
            seen = kw["json"]["resource_context"]
            rig.asked.append((seen["user_id"], seen["iri"]))
            got = rig.answer(seen["iri"])
            got.request = httpx.Request("POST", url)
            return got

        monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
        monkeypatch.setattr(eo, "weaviate_hybrid_search", _search)
        monkeypatch.setattr(eo, "execute_sparql", _graph)
        monkeypatch.setattr(eo, "TypeBuilder", _Builder)
        monkeypatch.setattr(eo, "b", types.SimpleNamespace(ClassifyLegacyTable=_classify))
        monkeypatch.setattr(eo.httpx, "post", _post)
        self.client = TestClient(eo.app)

    def delegate(self, *routes):
        rows = [{"service": SERVICE, "door": "engine-o", "routes": list(routes)}] if routes else []
        self.files["ENGINE_O_DELEGATES_FILE"].write_text(yaml.safe_dump({"gateway_delegates": rows}))

    def may_classify(self, *domains, service=SERVICE):
        rows = [{"service": service, "domains": list(domains), "granted_by": "seed", "ratified_by": "owner",
                 "reason": "r"}]
        self.files["ENGINE_O_SERVICE_DOMAINS_FILE"].write_text(yaml.safe_dump({"service_classify_domains": rows}))

    def post(self, run=PIPELINE, **body):
        for seen in (self.searched, self.graph_read, self.offered, self.asked, self.model_calls):
            seen.clear()
        return self.client.post("/classify_legacy_table", json={"table_name": "T1", "domain": HELD, **run, **body})

    def nothing_was_read(self):
        return not (self.searched or self.graph_read or self.offered or self.asked or self.model_calls)


@pytest.fixture()
def rig(monkeypatch, tmp_path):
    return Rig(monkeypatch, tmp_path)


@pytest.fixture()
def bound(caplog):
    lg = logging.getLogger("engine-o.caller_binding")
    lg.addHandler(caplog.handler)                  # the logger does not propagate: attach, then detach
    caplog.set_level(logging.WARNING, logger=lg.name)
    yield lambda: [r.getMessage() for r in caplog.records if r.name == lg.name]
    lg.removeHandler(caplog.handler)


def _refused_with(reply, status, reason):
    assert reply.status_code == status, reply.text
    assert reply.json()["detail"].get("reason") == reason
    return reply.json()["detail"]


def _no_match(reply, domain):
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["resolved_uri"] is None and body["confidence_score"] == 0.0
    assert body["reasoning"].endswith(f"for domain {domain}.")


# the class check -------------------------------------------------------------------------------------------


@BOTH
def test_the_model_is_offered_only_visible_classes_in_the_order_found(rig, run, who, path):
    rig.pool = [SHUT, OPEN, ALSO_OPEN]
    r = rig.post(run)
    assert rig.offered == [OPEN, ALSO_OPEN]
    assert r.json()["resolved_uri"] == OPEN and r.json()["path"] == path


@BOTH
def test_classes_read_from_the_graph_are_held_too(rig, run, who, path):
    rig.pool, rig.graph = [], [SHUT, OPEN]
    rig.post(run)
    assert rig.graph_read == [HELD] and rig.offered == [OPEN]


@BOTH
def test_each_class_is_asked_once_for_the_one_the_run_is_held_to(rig, run, who, path):
    rig.pool = [OPEN, SHUT, OPEN]
    rig.post(run)
    assert sorted(rig.asked) == [(who, OPEN), (who, SHUT)]


@BOTH
def test_with_no_visible_class_the_model_is_not_asked(rig, run, who, path):
    rig.pool = [SHUT]
    r = rig.post(run)
    _no_match(r, HELD)
    assert r.json()["path"] == path
    assert rig.model_calls == [] and rig.graph_read == []


@pytest.mark.parametrize("agentic", [True, False], ids=["flag on", "flag off"])
def test_a_class_with_no_name_is_not_offered(rig, agentic):
    rig.monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", agentic)
    rig.pool = [None, "", OPEN]
    assert rig.post().status_code == 200
    assert rig.offered == [OPEN]


def _refused(iri):
    raise httpx.ConnectError("no route")


@pytest.mark.parametrize("answer", [
    _refused,
    lambda iri: httpx.Response(500),
    lambda iri: httpx.Response(200, json={"decisions": "no"}),
    lambda iri: httpx.Response(200, json={"decisions": [{"decision": "allowed", "is": True}]})
    if iri == OPEN else httpx.Response(503),
], ids=["unreachable", "error status", "unreadable answer", "one class unanswered"])
def test_an_authorizer_that_cannot_answer_is_a_503_and_never_a_no(rig, answer):
    rig.answer = answer
    r = rig.post()
    assert r.status_code == 503
    assert r.json()["detail"]["error"] == "authorization_unavailable"
    assert rig.model_calls == []


def test_with_the_flag_off_no_class_is_asked_and_every_class_is_offered(rig):
    rig.monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    rig.post()
    assert rig.offered == [OPEN, SHUT, ALSO_OPEN] and rig.asked == []


# the domain ------------------------------------------------------------------------------------------------

GROUPS = {"policy_id": "groups", "missing_binding": "a grant for the named domain", "candidates": []}
ROW = {"policy_id": "service_classify_domains", "missing_binding": "the named domain in this service's row",
       "candidates": []}
FLAG = pytest.mark.parametrize("agentic", [True, False], ids=["flag on", "flag off"])


@FLAG
@pytest.mark.parametrize("run, refusal", [(DROP, GROUPS), (PIPELINE, ROW)], ids=["drop", "pipeline"])
@pytest.mark.parametrize("domain", ["FINANCE", "MESH", "-", "-no-grant-"], ids=repr)
def test_a_domain_outside_the_grant_is_refused_and_reads_nothing(rig, domain, run, refusal, agentic):
    rig.monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", agentic)
    assert _refused_with(rig.post(run, domain=domain), 403, "no_grant")["refusal"] == refusal
    assert rig.nothing_was_read()


@pytest.mark.parametrize("run", [DROP, PIPELINE], ids=["drop", "pipeline"])
@pytest.mark.parametrize("domain", ["", "  ", "\t"], ids=repr)
def test_a_blank_domain_is_refused_and_reads_nothing(rig, domain, run):
    _refused_with(rig.post(run, domain=domain), 400, "blank_domain")
    assert rig.nothing_was_read()


@pytest.mark.parametrize("run", [DROP, PIPELINE], ids=["drop", "pipeline"])
def test_a_refusal_is_the_same_whether_or_not_the_domain_exists(rig, run):
    known, unknown = rig.post(run, domain="FINANCE"), rig.post(run, domain="NO_SUCH_DOMAIN")
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())


@pytest.mark.parametrize("run", [DROP, PIPELINE], ids=["drop", "pipeline"])
@pytest.mark.parametrize("domain", [HELD, " data_engineering "], ids=repr)
def test_a_held_domain_is_the_only_one_searched(rig, domain, run):
    rig.caller.held[ALICE] = (HELD, "FINANCE")
    rig.may_classify(HELD, "FINANCE")
    rig.pool = []
    rig.post(run, domain=domain)
    assert rig.searched == [(HELD, None)] and rig.graph_read == [HELD]


def test_a_request_that_names_no_domain_asks_for_the_documented_default(rig):
    r = rig.client.post("/classify_legacy_table", json={"table_name": "T1", **PIPELINE})
    assert r.status_code == 200 and rig.searched == [("DATA_ENGINEERING", None)]


# one rule at a time ----------------------------------------------------------------------------------------


def test_a_drop_is_never_held_to_the_services_file_or_grants(rig):
    rig.may_classify(HELD, "FINANCE")
    rig.caller.held[SERVICE] = ("FINANCE",)
    _refused_with(rig.post(DROP, domain="FINANCE"), 403, "no_grant")
    assert rig.nothing_was_read() and SERVICE not in rig.caller.directory_calls


def test_a_drop_does_not_read_the_services_file(rig):
    rig.files["ENGINE_O_SERVICE_DOMAINS_FILE"].unlink()
    assert rig.post(DROP).status_code == 200


def test_a_pipeline_is_held_to_its_row_and_to_no_directory_grant(rig):
    rig.caller.held[SERVICE] = ("FINANCE",)
    _refused_with(rig.post(domain="FINANCE"), 403, "no_grant")
    assert rig.nothing_was_read()


def test_a_pipeline_whose_service_has_no_row_is_refused(rig):
    rig.may_classify(HELD, service="svc:other")
    _refused_with(rig.post(), 403, "no_grant")
    assert rig.nothing_was_read()


@pytest.mark.parametrize("routes", [(), ("resolve_instance",)], ids=["no row", "a row for another route"])
@pytest.mark.parametrize("domain", [HELD, "FINANCE"])
def test_a_drop_with_no_delegation_is_refused_and_never_run_as_the_pipeline(rig, routes, domain):
    rig.delegate(*routes)
    detail = _refused_with(rig.post(DROP, domain=domain), 403, "no_delegation")
    assert detail["refusal"]["policy_id"] == "gateway_delegates" and ALICE not in str(detail)
    assert rig.nothing_was_read() and ALICE not in rig.caller.directory_calls


@pytest.mark.parametrize("named", ["svc:other", SERVICE, "pipeline:nightly", "alice example"], ids=repr)
def test_a_drop_that_names_no_person_is_refused(rig, named):
    _refused_with(rig.post({"run": "drop", "on_behalf_of": named}), 403, "no_delegation")
    assert rig.nothing_was_read()


@pytest.mark.parametrize("run, reason", [
    ({}, "run_not_stated"),
    ({"run": None}, "run_not_stated"),
    ({"run": "drop"}, "no_person_named"),
    ({"run": "drop", "on_behalf_of": "  "}, "no_person_named"),
    ({"on_behalf_of": ALICE}, "person_without_drop"),
    ({"run": "pipeline", "on_behalf_of": ALICE}, "person_without_drop"),
], ids=str)
def test_a_run_that_does_not_say_which_it_is_is_refused(rig, run, reason):
    _refused_with(rig.post(run), 400, reason)
    assert rig.nothing_was_read()


def test_a_run_of_another_kind_is_not_accepted(rig):
    assert rig.post({"run": "nightly"}).status_code == 422 and rig.nothing_was_read()


def test_a_person_on_their_own_token_is_held_to_their_own_grant(rig):
    rig.caller.as_(ALICE)
    r = rig.post({})
    assert r.status_code == 200 and r.json()["path"] == "own"
    assert {who for who, _ in rig.asked} == {ALICE}
    _refused_with(rig.post({}, domain="FINANCE"), 403, "no_grant")


@pytest.mark.parametrize("run", [DROP, PIPELINE, {"on_behalf_of": "bob@example.com"}], ids=str)
def test_a_person_cannot_state_a_run(rig, run):
    rig.caller.as_(ALICE)
    rig.may_classify("FINANCE")
    assert rig.post(run, domain="FINANCE").status_code == 400 and rig.nothing_was_read()


@FLAG
@pytest.mark.parametrize("run", [DROP, PIPELINE, {}], ids=str)
@pytest.mark.parametrize("domain", [HELD, ""], ids=repr)
def test_an_unverified_caller_is_refused_and_reads_nothing(rig, domain, run, agentic):
    rig.monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", agentic)
    rig.monkeypatch.setattr(eo, "_current_caller", lambda: None)
    r = rig.post(run, domain=domain)
    assert r.status_code == 401 and r.json()["detail"]["error"] == "unauthenticated"
    assert rig.nothing_was_read() and rig.caller.directory_calls == []


# a read that fails is not a missing grant ------------------------------------------------------------------


@pytest.mark.parametrize("failure", [httpx.ConnectError("no route"), httpx.ReadTimeout("slow"), ValueError("bad")],
                         ids=lambda e: type(e).__name__)
def test_a_directory_that_cannot_answer_is_a_503_and_not_a_missing_grant(rig, failure):
    def _down(_subject):
        raise failure

    rig.monkeypatch.setattr(eo, "_held_domains_of", _down)
    detail = _refused_with(rig.post(DROP), 503, "grant_lookup_failed")
    assert detail["error"] == "authorization_unavailable" and str(failure) not in str(detail)
    assert rig.nothing_was_read()
    assert rig.post(PIPELINE).status_code == 200            # its domains are not the directory's


@pytest.mark.parametrize("address", [None, "", "  "], ids=["unset", "empty", "blank"])
def test_a_directory_with_no_address_is_a_503_and_not_a_missing_grant(rig, bound, address):
    """`entitled_domains` answers that nobody holds anything when it has no address to ask."""
    def _set():
        if address is None:
            rig.monkeypatch.delenv("TOPAZ_DIRECTORY_URL")
        else:
            rig.monkeypatch.setenv("TOPAZ_DIRECTORY_URL", address)

    rig.monkeypatch.setattr(eo, "_held_domains_of", lambda _s: frozenset())
    _refused_with(rig.post(DROP), 403, "no_grant")          # read whole, and it grants nothing
    _set()
    detail = _refused_with(rig.post(DROP), 503, "grant_lookup_failed")
    assert detail["error"] == "authorization_unavailable" and rig.nothing_was_read()
    assert bound() == ["grant lookup not made: no address setting=TOPAZ_DIRECTORY_URL"]
    assert rig.post(PIPELINE).status_code == 200            # its domains are not the directory's
    rig.caller.as_(ALICE)
    _refused_with(rig.post({}), 503, "grant_lookup_failed")


@pytest.mark.parametrize("text", [None, ": : not yaml [", "- a list", "gateway_delegates: x",
                                  "gateway_delegates: [row]"],
                         ids=["absent", "yaml", "list", "shape", "row"])
def test_delegation_rows_that_cannot_be_read_are_a_503_and_not_a_missing_row(rig, caplog, text):
    path = rig.files["ENGINE_O_DELEGATES_FILE"]
    path.unlink() if text is None else path.write_text(text)
    detail = _refused_with(rig.post(DROP), 503, "delegates_unreadable")
    assert detail["error"] == "authorization_unavailable" and rig.nothing_was_read()
    assert "reason=" in caplog.text and "setting=ENGINE_O_DELEGATES_FILE" in caplog.text
    assert rig.post(PIPELINE).status_code == 200            # nobody to act for: the rows are not asked


ROW_OK = {"service": SERVICE, "domains": [HELD], "granted_by": "seed", "ratified_by": "owner", "reason": "r"}


@pytest.mark.parametrize("content", [
    None, "", ": : not yaml [", "- a list", "service_classify_domains: x",
    *[yaml.safe_dump({"service_classify_domains": [ROW_OK, bad]}) for bad in (
        "row", {**ROW_OK, "compartments": ["RESTRICTED_PROGRAMS"]}, {**ROW_OK, "domains": HELD},
        {**ROW_OK, "domains": [""]}, {**ROW_OK, "service": ALICE}, {"service": SERVICE, "domains": [HELD]})],
], ids=["absent", "empty", "yaml", "list", "shape", "row", "another grant", "domains", "blank domain",
        "a person", "no grantor"])
def test_a_service_file_that_cannot_be_read_whole_is_a_503_and_not_a_missing_row(rig, bound, content):
    path = rig.files["ENGINE_O_SERVICE_DOMAINS_FILE"]
    path.unlink() if content is None else path.write_text(content)
    r = rig.post()
    detail = _refused_with(r, 503, "service_domains_unreadable")
    assert detail["error"] == "authorization_unavailable" and rig.nothing_was_read()
    line = [m for m in bound() if m.startswith("service classify domains not read")]
    assert len(line) == 1 and line[0].endswith(" setting=ENGINE_O_SERVICE_DOMAINS_FILE")
    for held in (str(path), path.name, HELD, "RESTRICTED_PROGRAMS", "not yaml", "granted_by"):
        assert held not in line[0] and held not in r.text, held


def test_the_service_file_is_read_again_on_every_call(rig):
    assert rig.post().status_code == 200
    rig.may_classify("FINANCE")
    _refused_with(rig.post(), 403, "no_grant")


# the record ------------------------------------------------------------------------------------------------


@pytest.fixture()
def record(caplog):
    lg = logging.getLogger("engine-o.audit.delegation")
    lg.addHandler(caplog.handler)                  # the logger does not propagate: attach, then detach
    caplog.set_level(logging.INFO, logger=lg.name)
    yield lambda: [r.getMessage() for r in caplog.records
                   if r.name == lg.name and r.getMessage().startswith("legacy table ")]
    lg.removeHandler(caplog.handler)


def _line(path, service, person, outcome, domain=HELD):
    return (f"legacy table route=classify_legacy_table path={path} service={service} person={person!r} "
            f"outcome={outcome} domain_sha8={sha8(domain)}")


@pytest.mark.parametrize("run, caller, line", [
    (DROP, SERVICE, _line("delegated", SERVICE, ALICE, "accepted")),
    (PIPELINE, SERVICE, _line("pipeline", SERVICE, "", "accepted")),
    ({}, ALICE, _line("own", "", ALICE, "accepted")),
], ids=["drop", "pipeline", "own"])
def test_the_record_names_the_path_and_each_identity_once(rig, record, run, caller, line):
    rig.caller.as_(caller)
    rig.post(run)
    assert record() == [line]


BOB = "bob@example.com"


def _no_file(env):
    return lambda rig: rig.files[env].unlink()


@pytest.mark.parametrize("breaks, body, path, person, reason", [
    (lambda rig: rig.delegate(), DROP, "delegated", ALICE, "no_delegation"),
    (None, {**DROP, "domain": "FINANCE"}, "delegated", ALICE, "no_grant"),
    (None, {**DROP, "on_behalf_of": BOB}, "delegated", BOB, "no_grant"),
    (None, {**PIPELINE, "domain": "FINANCE"}, "pipeline", "", "no_grant"),
    (None, {**DROP, "domain": " "}, "delegated", ALICE, "blank_domain"),
    (None, {**PIPELINE, "domain": ""}, "pipeline", "", "blank_domain"),
    (_no_file("ENGINE_O_DELEGATES_FILE"), DROP, "delegated", ALICE, "delegates_unreadable"),
    (_no_file("ENGINE_O_SERVICE_DOMAINS_FILE"), PIPELINE, "pipeline", "", "service_domains_unreadable"),
    (lambda rig: rig.monkeypatch.delenv("TOPAZ_DIRECTORY_URL"), DROP, "delegated", ALICE, "grant_lookup_failed"),
    (None, {}, "", "", "run_not_stated"),
    (None, {"run": "drop"}, "delegated", "", "no_person_named"),
    (None, {**PIPELINE, "on_behalf_of": ALICE}, "pipeline", ALICE, "person_without_drop"),
], ids=lambda v: v if isinstance(v, str) else "")
def test_a_refused_run_is_recorded_with_its_reason(rig, record, breaks, body, path, person, reason):
    if breaks:
        breaks(rig)
    r = rig.post({"run": None, **body})
    assert r.status_code in (400, 403, 503) and r.json()["detail"]["reason"] == reason
    assert record() == [_line(path, SERVICE, person, reason, body.get("domain", HELD).strip())]
    assert "FINANCE" not in record()[0]


def test_a_persons_refused_call_names_no_service(rig, record):
    rig.caller.as_(ALICE)
    rig.post(PIPELINE)
    rig.post({}, domain="FINANCE")
    assert record() == [_line("own", "", ALICE, "person_calls_as_themself"),
                        _line("own", "", ALICE, "no_grant", "FINANCE")]


def test_a_stated_name_cannot_end_the_line(rig, record):
    rig.post({"run": "drop", "on_behalf_of": f"{ALICE}\nlegacy table route=forged"})
    assert len(record()) == 1 and "\n" not in record()[0]


def test_a_caller_nobody_verified_leaves_no_record(rig, record):
    rig.monkeypatch.setattr(eo, "_current_caller", lambda: None)
    assert rig.post().status_code == 401 and record() == []


# one reader ------------------------------------------------------------------------------------------------


def test_the_record_repeats_only_a_reason_on_the_list():
    """Every reason the route can give is on it, and a word from anywhere else is not repeated."""
    def said(reason):
        return eo._legacy_table_reason(eo.HTTPException(status_code=400, detail={"reason": reason}))

    assert {said(r) for r in eo._LEGACY_TABLE_REFUSALS} == eo._LEGACY_TABLE_REFUSALS
    assert [said(r) for r in ("bolt://store.invalid", None, "")] == ["unlisted"] * 3
    source = inspect.getsource(eo._legacy_table_path) + inspect.getsource(eo._legacy_table_domain)
    given = set(re.findall(r'"reason": "(\w+)"', source)) | set(
        re.findall(r'_legacy_table_refusal\(\d+, "\w+", "(\w+)"', source))
    assert given == eo._LEGACY_TABLE_REFUSALS


def test_only_this_route_reads_the_service_file():
    """Every call of `read_service_domains` in engine O, found by reading the source."""
    calls = []
    for path in sorted(Path(eo.__file__).parent.rglob("*.py")):
        if ".venv" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls += [(path.name, fn.name) for n in ast.walk(fn) if isinstance(n, ast.Call)
                          and getattr(n.func, "attr", getattr(n.func, "id", "")) == "read_service_domains"]
                calls += [(path.name, "route:" + fn.name) for n in ast.walk(fn) if isinstance(n, ast.Call)
                          and getattr(n.func, "id", "") == "_legacy_table_domain"]
    assert sorted(calls) == [("main.py", "_legacy_table_domain"), ("main.py", "route:classify_legacy_table")]
