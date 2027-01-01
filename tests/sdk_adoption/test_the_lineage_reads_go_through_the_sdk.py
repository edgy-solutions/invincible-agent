"""The two lineage routes of the DataHub wrapper read through `DataHubCatalogue`, the SDK's
`MeshCatalogue`.

The first half holds the adapter to the SDK's own contract for all five reads, over a DataHub that
answers from memory. The second half calls the routes: a read that failed says it failed, one
failed fetch fails the whole read (ruled 2026-12-31), and every other reply is what it was.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from iagent_mesh import conformance
from iagent_mesh.interfaces import Initiator

from agent_fleet.datahub_wrapper import lineage_filter, main as wrapper
from agent_fleet.ontology_service import caller_binding
from agent_fleet.utils import failure_text, mesh_catalogue
from agent_fleet.utils.mesh_catalogue import DataHubCatalogue

PERSON = Initiator(subject="reader@example.test", kind="person")
STRANGER = Initiator(subject="stranger@example.test", kind="person")
SERVICE = Initiator(subject="svc:zq", kind="service")
DELEGATE = Initiator(subject="svc:zq", kind="delegate", on_behalf_of="reader@example.test")
SECRET_WORDS = "zq-words-of-datahub"


def ds(name: str, platform: str = "hive") -> str:
    return f"urn:li:dataset:(urn:li:dataPlatform:{platform},{name},PROD)"


A, B, C, UNASKED = ds("a"), ds("b"), ds("c"), ds("unasked")
CHART = "urn:li:chart:(superset,7)"
TOOL_CLASS = "http://example.test/Served"


def asset(name: str) -> dict:
    return {"entity": {
        "urn": ds(name), "type": "DATASET",
        "properties": {"name": name, "description": f"about {name}"},
        "ownership": {"owners": [{"owner": {"username": "owner-1"}}]},
        "tags": {"tags": [{"tag": {"urn": "urn:li:tag:gold"}}]},
        "schemaMetadata": {"fields": [{"fieldPath": "id", "nativeDataType": "int"}]},
        "operations": [{"timestampMillis": 0}],
        "upstream": {"relationships": [{"entity": {
            "urn": A, "type": "DATASET", "properties": {"name": "a"}}}]},
    }}


def tool(n: int) -> dict:
    return {"entity": {"urn": f"urn:li:dataset:tool-{n}", "properties": {
        "name": f"tool-{n}", "description": "",
        "customProperties": [{"key": "endpoint_url", "value": "http://tool.example.test"}]}}}


class Hub:
    """A DataHub that answers from memory. `faults` maps a dataset, or a kind of question, to what
    happens instead of an answer: an exception to raise, or `(status, body)`."""

    def __init__(self) -> None:
        self.upstreams = {B: [A, UNASKED], A: [], C: [B]}
        self.walk = [[(A, 1), (ds("w", "trino"), 2)]]
        self.assets = {"orders": [asset("orders")]}
        self.tools = {TOOL_CLASS: [tool(1)]}
        self.faults: dict = {}
        self.asked: list[tuple[str, dict]] = []
        self._lock = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sent = json.loads(request.content)
        query, given = sent["query"], sent.get("variables") or {}
        kind = next(k for k, word in {
            "upstream": "query Up(", "walk": "ScrollLineage", "schema": "ProbeDataHubSchema",
            "search": "searchAcrossEntities"}.items() if word in query)
        with self._lock:
            self.asked.append((kind, given))
        fault = self.faults.get(given.get("urn")) or self.faults.get(kind)
        if isinstance(fault, Exception):
            raise fault
        if fault:
            return httpx.Response(fault[0], json=fault[1])
        return httpx.Response(200, json={"data": getattr(self, f"_{kind}")(given)})

    def _upstream(self, given: dict) -> dict:
        if given["urn"] not in self.upstreams:
            return {"dataset": None}
        return {"dataset": {"upstream": {"relationships": [
            {"entity": {"urn": u} if u else None}
            for u in self.upstreams[given["urn"]][:given["count"]]]}}}

    def _walk(self, given: dict) -> dict:
        at = int(given["input"].get("scrollId") or 0)
        return {"scrollAcrossLineage": {
            "nextScrollId": str(at + 1) if at + 1 < len(self.walk) else None,
            "searchResults": [{"degree": d, "entity": {"urn": u}} for u, d in self.walk[at]]}}

    def _schema(self, given: dict) -> dict:
        return {"dataset": {"fields": []}, "datasetProperties": {"fields": [{"name": "customProperties"}]}}

    def _search(self, given: dict) -> dict:
        given = given["input"]
        found = (self.tools.get(given["filters"][0]["values"][0], []) if given.get("filters")
                 else self.assets.get(given["query"], []))
        for clause in given.get("orFilters") or []:
            (only,) = clause["and"]
            assert only["field"] == "platform"
            found = [f for f in found if any(p in f["entity"]["urn"] for p in only["values"])]
        if given.get("types"):
            found = [f for f in found if f["entity"]["type"] in given["types"]]
        return {"searchAcrossEntities": {"searchResults": found[:given["count"]]}}


@pytest.fixture
def hub() -> Hub:
    return Hub()


def catalogue(hub: Hub, may_view=lambda who: who.subject == PERSON.subject) -> DataHubCatalogue:
    return DataHubCatalogue(
        address="http://datahub.example.test/graphql", token="", may_view=may_view, min_score=0.7,
        client=httpx.Client(transport=httpx.MockTransport(hub)), frontend_url="http://ui.example.test/")


#: Each read: how it is called for something the hub holds, and for something it does not.
READS = {
    "resolve_instance": (lambda c, who: c.resolve_instance(who, "orders"),
                         lambda c, who: c.resolve_instance(who, "zq-absent")),
    "lineage_edges": (lambda c, who: c.lineage_edges(who, [A, B]),
                      lambda c, who: c.lineage_edges(who, [ds("x"), ds("y")])),
    "lineage_by_platform": (lambda c, who: c.lineage_by_platform(who, B),
                            None),
    "search": (lambda c, who: c.search(who, "orders"), lambda c, who: c.search(who, "zq-absent")),
    "tools_for": (lambda c, who: c.tools_for(who, TOOL_CLASS),
                  lambda c, who: c.tools_for(who, "http://example.test/Other")),
}
KIND = {"resolve_instance": "search", "lineage_edges": "upstream", "lineage_by_platform": "walk",
        "search": "search", "tools_for": "search"}
each_read = pytest.mark.parametrize("op", READS)


# -- the SDK's contract ---------------------------------------------------------------------------

@each_read
def test_who_may_not_see_it_gets_what_nobody_there_gets(hub, op):
    held, absent = READS[op]
    if absent is None:
        bare = Hub()
        bare.walk = [[]]
        call_absent = lambda: held(catalogue(bare), PERSON)  # noqa: E731
    else:
        call_absent = lambda: absent(catalogue(hub), PERSON)  # noqa: E731
    conformance.check_mesh_catalogue_entitlement_contract(
        op=op, call_entitled=lambda: held(catalogue(hub), PERSON),
        call_unentitled=lambda: held(catalogue(hub), STRANGER), call_absent=call_absent)


@each_read
def test_a_service_and_a_delegate_are_refused(hub, op):
    held = READS[op][0]
    allowed = catalogue(hub, may_view=lambda who: True)
    conformance.check_mesh_catalogue_identity_contract(
        op=op, call_as_service=lambda: held(allowed, SERVICE),
        call_as_delegate=lambda: held(allowed, DELEGATE))
    assert hub.asked == []


def test_no_edge_names_a_dataset_that_was_not_asked_about(hub):
    conformance.check_mesh_catalogue_lineage_edges_contract(
        call=lambda: catalogue(hub).lineage_edges(PERSON, [A, B]), asked_urns=[A, B],
        unasked_urn=UNASKED)


@pytest.mark.parametrize("op", ["resolve_instance", "lineage_edges", "lineage_by_platform",
                                "search", "tools_for"])
def test_a_cut_answer_says_so(op, monkeypatch):
    monkeypatch.setattr(lineage_filter, "LINEAGE_SCROLL_MAX_ENTITIES", 3)
    over, under = Hub(), Hub()
    over.assets["orders"] = [asset("orders")] * 11
    over.upstreams[B] = [A, *(ds(f"u{n}") for n in range(60))]
    over.walk = [[(ds(f"w{n}"), 1) for n in range(5)]]
    over.tools[TOOL_CLASS] = [tool(n) for n in range(60)]
    held = READS[op][0]
    conformance.check_mesh_catalogue_truncation_contract(
        op=op, call_over=lambda: held(catalogue(over), PERSON),
        call_under=lambda: held(catalogue(under), PERSON))


def test_a_search_is_filtered_by_platform_and_by_type(hub):
    on_trino, chart = asset("t"), asset("c")
    on_trino["entity"]["urn"] = ds("t", "trino")
    chart["entity"].update(urn=CHART, type="CHART")
    hub.assets["orders"] += [on_trino, chart]
    unknown = Hub()
    unknown.faults["search"] = (200, {"errors": [{"message": SECRET_WORDS}], "data": None})

    def search(on=hub, **filters):
        return lambda: catalogue(on).search(PERSON, "orders", **filters)
    conformance.check_mesh_catalogue_search_filters_contract(
        call_all=search(), call_on_platforms=search(platforms=("trino",)),
        on_platforms_urns={ds("t", "trino")}, call_of_types=search(types=("chart",)),
        of_types_urns={CHART}, types=("chart",), call_unknown_type=search(unknown, types=("zq",)))
    assert SECRET_WORDS not in search(unknown, types=("zq",))().detail
    whole = "urn:li:dataPlatform:trino"
    assert search(platforms=(whole,))().rows == search(platforms=("trino",))().rows


def test_a_search_with_no_filter_sends_none(hub):
    catalogue(hub).search(PERSON, "orders", limit=4)
    assert hub.asked == [("search", {"input": {"query": "orders", "start": 0, "count": 5}})]


@pytest.mark.parametrize("argument", ["platforms", "types"])
@pytest.mark.parametrize("bad", ["trino", ("trino", " "), (None,), ("trino", "trino")])
def test_a_malformed_search_filter_never_reaches_datahub(hub, argument, bad):
    with pytest.raises(ValueError, match=argument):
        catalogue(hub).search(PERSON, "orders", **{argument: bad})
    assert hub.asked == []


# -- a read that could not be completed is never `empty` ------------------------------------------

@each_read
def test_a_check_that_is_refused_or_cannot_be_answered_asks_datahub_nothing(hub, op):
    def broken(who):
        raise RuntimeError(SECRET_WORDS)
    held = READS[op][0]
    assert held(catalogue(hub, may_view=broken), PERSON).outcome == "failed"
    assert held(catalogue(hub, may_view=lambda who: "yes"), PERSON).outcome == "empty"
    assert held(catalogue(hub), STRANGER).outcome == "empty"
    assert hub.asked == []


@each_read
@pytest.mark.parametrize(("fault", "outcome", "kind"), [
    (httpx.ConnectError(SECRET_WORDS), "unreachable", "ConnectError"),
    (httpx.ReadTimeout(SECRET_WORDS), "unreachable", "ReadTimeout"),
    ((503, {}), "unreachable", "HTTPStatusError"),
    ((500, {"message": SECRET_WORDS}), "failed", "HTTPStatusError"),
    ((302, {}), "failed", "HTTPStatusError"),
    ((200, {"errors": [{"message": SECRET_WORDS}], "data": None}), "failed", "GraphQLError"),
    ((200, {"errors": SECRET_WORDS}), "failed", "GraphQLError"),
    ((200, {"data": None}), "failed", "UnreadableAnswer"),
    ((200, {"data": {}}), "failed", "UnreadableAnswer"),
    ((200, [SECRET_WORDS]), "failed", "UnreadableAnswer"),
], ids=["refused", "timeout", "503", "500", "302", "errors", "errors-not-a-list", "null-data",
        "nothing-in-data", "a-list"])
def test_a_failure_is_not_an_empty_answer(hub, op, fault, outcome, kind):
    hub.faults[KIND[op]] = fault
    result = READS[op][0](catalogue(hub), PERSON)
    assert result.outcome == outcome
    assert result.detail.startswith(f"{op}: {kind}: ")
    assert SECRET_WORDS not in result.detail


@pytest.mark.parametrize("dataset", [
    {}, {"upstream": []}, {"upstream": {}}, {"upstream": {"relationships": {}}},
    {"upstream": {"relationships": [{}]}}, [],
])
def test_an_upstream_answer_without_its_parts_is_a_failure(hub, dataset):
    hub.faults[B] = (200, {"data": {"dataset": dataset}})
    assert catalogue(hub).lineage_edges(PERSON, [A, B]).outcome == "failed"


@pytest.mark.parametrize("degree", [None, 0, -1, "2", True])
def test_a_walk_row_with_no_distance_is_a_failure(hub, degree):
    hub.walk = [[(A, 1), (C, degree)]]
    assert catalogue(hub).lineage_by_platform(PERSON, B).outcome == "failed"


def test_one_failed_fetch_fails_the_whole_read(hub):
    assert catalogue(hub).lineage_edges(PERSON, [A, B, C]).outcome == "answered"
    hub.faults[C] = (500, {})
    assert catalogue(hub).lineage_edges(PERSON, [A, B, C]).outcome == "failed"


def test_the_first_failure_stops_the_fetches_that_have_not_started(hub, monkeypatch):
    monkeypatch.setattr(mesh_catalogue, "_AT_ONCE", 1)
    many = [ds(f"m{n}") for n in range(200)]
    hub.faults[many[0]] = (500, {})
    assert catalogue(hub).lineage_edges(PERSON, many).outcome == "failed"
    assert len(hub.asked) < 100


# -- what the reads return ------------------------------------------------------------------------

def test_the_edges_are_in_the_order_that_was_asked(hub):
    hub.upstreams[C] = [B, None, A, C]
    rows = catalogue(hub).lineage_edges(PERSON, [C, A, B, A, ""]).rows
    assert [(e.upstream, e.downstream) for e in rows] == [(A, C), (B, C), (A, B)]
    assert sorted(given["urn"] for _, given in hub.asked) == [A, B, C]


def test_only_datasets_are_asked_for_their_upstreams(hub):
    hub.faults[CHART] = (500, {})
    assert len(catalogue(hub).lineage_edges(PERSON, [CHART, A, B]).rows) == 1
    assert CHART not in [given["urn"] for _, given in hub.asked]


def test_a_column_is_not_asked_for_upstreams_and_costs_no_edge(hub):
    columns = [f"{A}.id", f"{A}.price(usd)"]
    for column in columns:
        hub.faults[column] = (500, {})
    result = catalogue(hub).lineage_edges(PERSON, [*columns, A, B])
    assert [(e.upstream, e.downstream) for e in result.rows] == [(A, B)]
    assert sorted(given["urn"] for _, given in hub.asked) == [A, B]


def test_the_walk_is_paged_filtered_and_bounded(hub, monkeypatch):
    monkeypatch.setattr(lineage_filter, "LINEAGE_MAX_HOP_DEPTH", 3)
    hub.walk = [[(A, 1)], [(CHART, 2), (C, 4)], [(ds("t", "Trino"), 3)]]
    result = catalogue(hub).lineage_by_platform(PERSON, B, platforms=["hive", " ", "urn:li:dataPlatform:trino"])
    assert [(n.urn, n.degree, n.platform) for n in result.rows] == [
        (A, 1, "hive"), (CHART, 2, None), (ds("t", "Trino"), 3, "trino")]
    assert result.mode == "truncated"
    asks = [given["input"] for _, given in hub.asked]
    assert [a.get("scrollId") for a in asks] == [None, "1", "2"]
    assert all(a["orFilters"] == [{"and": [{"field": "platform", "values": [
        "urn:li:dataPlatform:hive", "urn:li:dataPlatform:trino"]}]}] for a in asks)
    assert all((a["urn"], a["direction"]) == (B, "UPSTREAM") for a in asks)

    hub.walk = [[(C, 4)]]
    assert catalogue(hub).lineage_by_platform(PERSON, B).outcome == "failed"


def test_a_walk_that_never_ends_is_stopped(hub, monkeypatch):
    monkeypatch.setattr(lineage_filter, "LINEAGE_SCROLL_MAX_ENTITIES", 1000)
    hub.walk = [[(A, 1)]] * 1000
    result = catalogue(hub).lineage_by_platform(PERSON, B)
    assert (result.mode, len(hub.asked)) == ("truncated", 1000 // lineage_filter.LINEAGE_SCROLL_PAGE_SIZE + 2)


def test_a_search_hit_has_the_fields_the_metadata_route_gives(hub, monkeypatch):
    row = catalogue(hub).search(PERSON, "orders").rows[0]
    monkeypatch.setattr(wrapper.httpx, "AsyncClient", _over(httpx.AsyncClient, hub))
    monkeypatch.setattr(wrapper, "ENABLE_AGENTIC_AUTH", False)
    monkeypatch.setenv("DATAHUB_FRONTEND_URL", "http://ui.example.test")
    reply = TestClient(wrapper.app).post("/query_metadata", json={
        "user_query": "orders", "persona": "DATA_STEWARD", "caller_email": PERSON.subject,
        "entitled_domains": [wrapper._ENGINE_D_SERVED_DOMAIN]}).json()
    assert json.loads(row.model_dump_json()) == reply["matched_assets"][0]


@pytest.mark.parametrize("limit", [0, 101])
def test_a_search_limit_outside_its_range_is_refused(hub, limit):
    with pytest.raises(ValueError):
        catalogue(hub).search(PERSON, "orders", limit=limit)


def test_a_datahub_that_will_not_describe_itself_gets_the_older_question(hub):
    hub.faults["schema"] = (200, {"errors": [{"message": SECRET_WORDS}]})
    assert catalogue(hub).tools_for(PERSON, TOOL_CLASS).rows[0].endpoint_url == "http://tool.example.test"
    hub.faults["schema"] = httpx.ConnectError(SECRET_WORDS)
    assert catalogue(hub).tools_for(PERSON, TOOL_CLASS).outcome == "unreachable"


# -- the routes -----------------------------------------------------------------------------------

def _over(client_class, hub):
    return lambda **kw: client_class(transport=httpx.MockTransport(hub), **kw)


@pytest.fixture
def post(hub, monkeypatch):
    monkeypatch.setattr(wrapper.httpx, "Client", _over(httpx.Client, hub))
    monkeypatch.setattr(wrapper, "ENABLE_AGENTIC_AUTH", False)
    http = TestClient(wrapper.app)

    def send(path: str, **body):
        return http.post(path, json={"caller_email": PERSON.subject,
                                     "entitled_domains": [wrapper._ENGINE_D_SERVED_DOMAIN], **body})
    return send


SUBJECTS = [{"answer_id": "1", "urn": A}, {"answer_id": "2", "urn": B}, {"answer_id": "3", "urn": B},
            {"answer_id": "4", "urn": ""}]
NOT_A_PERSON = ["", "  ", "svc:engine", "pipeline:nightly", "SVC:engine", " svc:engine"]


def test_lineage_edges_answers_as_before(hub, post):
    assert post("/lineage_edges", subjects=SUBJECTS).json() == {"edges": [
        {"from": "1", "to": "2", "kind": "lineage", "directed": True},
        {"from": "1", "to": "3", "kind": "lineage", "directed": True}]}
    assert post("/lineage_edges", subjects=SUBJECTS[:1]).json() == {"edges": []}
    assert post("/lineage_edges", subjects=[{"answer_id": "1", "urn": A},
                                            {"answer_id": "2", "urn": ds("x")}]).json() == {"edges": []}


def test_lineage_edges_says_when_one_fetch_failed(hub, post):
    hub.faults[A] = (500, {})
    reply = post("/lineage_edges", subjects=SUBJECTS)
    assert (reply.status_code, reply.json()) == (200, {"edges": [], "error": "lineage_unavailable"})


def test_lineage_by_platform_answers_as_before(hub, post):
    assert post("/lineage_by_platform", subject_urn=B, platforms=["Trino"]).json() == {
        **lineage_filter.build_lineage_result(
            [{"urn": A, "degree": 1}, {"urn": ds("w", "trino"), "degree": 2}],
            platforms=["Trino"], truncated=False),
        "access_denied": False}


def test_lineage_by_platform_says_when_the_walk_was_cut(hub, post, monkeypatch):
    monkeypatch.setattr(lineage_filter, "LINEAGE_SCROLL_MAX_ENTITIES", 1)
    reply = post("/lineage_by_platform", subject_urn=B).json()
    assert (reply["truncated"], [m["urn"] for m in reply["matches"]]) == (True, [A])


def test_lineage_by_platform_says_when_the_walk_failed(hub, post):
    hub.faults["walk"] = httpx.ConnectError(SECRET_WORDS)
    reply = post("/lineage_by_platform", subject_urn=B).json()
    assert (reply["error"], reply["match_count"]) == ("lineage_unavailable", 0)
    assert "access_denied" not in reply


@pytest.mark.parametrize("more", [{"entitled_domains": []}, {"entitled_domains": ["OTHER"]},
                                  *({"caller_email": who} for who in NOT_A_PERSON)], ids=str)
def test_a_denied_caller_and_one_who_is_not_a_person_reach_no_store(hub, post, more):
    assert post("/lineage_edges", subjects=SUBJECTS, **more).json() == {"edges": []}
    reply = post("/lineage_by_platform", subject_urn=B, **more).json()
    assert reply["access_denied"] is True
    assert reply["gate_basis"] == (
        "no_person_in_request" if "caller_email" in more else "in_code_entitled_domains")
    assert hub.asked == []


@pytest.mark.parametrize(("path", "more"), [
    ("/lineage_edges", {"subjects": SUBJECTS}), ("/lineage_by_platform", {"subject_urn": B})])
def test_the_gate_is_asked_again_and_a_no_is_the_routes_own_denial(
        hub, post, monkeypatch, caplog, path, more):
    said: list = []
    asks: list = []

    async def gate(who, domains):
        asks.append((who, domains))
        answer = said.pop(0)
        if answer is None:
            raise HTTPException(status_code=503, detail="zq")
        return answer, "zq-basis"
    monkeypatch.setattr(wrapper, "_domain_view_gate", gate)

    said[:] = [True, None]
    assert post(path, **more).status_code == 503
    replies, lines = [], []
    for said[:] in ([False], [True, False]):
        caplog.clear()
        with caplog.at_level(logging.INFO):
            replies.append(post(path, **more).json())
        lines.append([r.getMessage() for r in caplog.records if "LINEAGE" in r.getMessage()])
    assert said == [] and hub.asked == []
    assert asks == [(PERSON.subject, [wrapper._ENGINE_D_SERVED_DOMAIN])] * 5
    assert replies[0] == replies[1] and lines[0] == lines[1]
    assert len(lines[0]) == 1 and "DENIED" in lines[0][0] and PERSON.subject not in lines[0][0]
    if path == "/lineage_by_platform":
        assert (replies[1]["access_denied"], replies[1]["gate_basis"]) == (True, "zq-basis")


def test_one_rule_says_who_a_request_may_name_as_a_person():
    assert failure_text._NOT_A_PERSON == caller_binding.NON_PERSON_PREFIXES
    names = [PERSON.subject, "Reader", "svc-7", "service-account-zq", *NOT_A_PERSON,
             *(p + "x" for p in caller_binding.NON_PERSON_PREFIXES),
             *(p.upper() + "x" for p in caller_binding.NON_PERSON_PREFIXES),
             " svc:x", "a b", "a\n", "a\u200b", "\u00a0a", "x-svc:y"]
    for name in names:
        assert (wrapper._person(name) is not None) == caller_binding._is_stated_person(name), repr(name)


def test_the_gateway_passes_on_a_failure_and_reports_its_own(monkeypatch, caplog):
    gateway = pytest.importorskip("src.iagent.gateway")
    monkeypatch.setattr(gateway, "_DATAHUB_WRAPPER_URL", "http://wrapper.example.test/query_metadata")
    user = SimpleNamespace(authz_id=PERSON.subject, entitlements=SimpleNamespace(cells=[]))
    failed = {"edges": [], "error": "lineage_unavailable"}

    def ask(answer):
        def wrapper_says(request):
            if isinstance(answer, Exception):
                raise answer
            return answer
        with monkeypatch.context() as patch:
            patch.setattr(httpx, "AsyncClient", _over(httpx.AsyncClient, wrapper_says))
            return asyncio.run(gateway.canvas_lineage_edges(
                gateway.LineageEdgesProxyBody(subjects=[]), current_user=user))

    assert ask(httpx.Response(200, json={"edges": []})) == {"edges": []}
    assert ask(httpx.Response(200, json=failed)) == failed
    with caplog.at_level(logging.WARNING):
        assert ask(httpx.Response(500)) == failed
        assert ask(httpx.ConnectError(SECRET_WORDS)) == failed
    assert SECRET_WORDS not in caplog.text and "type=ConnectError" in caplog.text
