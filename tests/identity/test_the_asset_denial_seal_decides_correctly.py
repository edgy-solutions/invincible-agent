"""The asset-denial live seal decides correctly -- offline, no network, no cluster.

Drives `verdict` over every row of the seal's table, with the access_denied event built by the
REAL `_project_access_denied` (the gateway's projection) and central-gateway's ticket line built from
the format string in the pinned dag-tools' own source, and checks that:
  - every config row passes the rail preflight read from the real `policy/` files (and that the
    preflight is not vacuous: a swapped pair is refused);
  - the installed dag-tools is the version of the central-gateway image that the chart deploys;
  - the seal's Python names no value the config holds (a read of the config, with a positive
    control proving the scan can find one);
  - `orchestrate` with no `extra_body` sends exactly {"message", "session_id"}.
"""
from __future__ import annotations

import ast
import asyncio
import copy
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import shlex

import httpx
import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
E2E = os.path.join(ROOT, "tests", "sandbox_e2e")
SEAL_PATH = os.path.join(E2E, "_seal_asset_read_denied_at_the_gate.py")
CONFIG_PATH = os.path.join(E2E, "asset_denial_seal.yaml")


def _load(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


seal = _load(SEAL_PATH, "asset_denial_seal_under_test")
CASES = yaml.safe_load(open(CONFIG_PATH, encoding="utf-8"))["cases"]
CASE = CASES[0]
ASSET, DENIED, ALLOWED = CASE["asset"], CASE["denied_subject"], CASE["allowed_subject"]

OTHER_ASSET = "urn:li:dataset:(urn:li:dataPlatform:s3,planted.other,PROD)"
OTHER_PERSON = "planted-other@example.com"
RESOLVE = "HTTP Request: POST http://x/api/v1/internal/resolve \"HTTP/1.1 200 OK\""


def _ticket_format() -> str:
    """The format of central-gateway's ticket line, read from the installed dag-tools without importing it."""
    root = importlib.util.find_spec("dag_tools").submodule_search_locations[0]
    with open(os.path.join(root, "central_gateway", "main.py"), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    found = [n.args[0].value for n in ast.walk(tree)
             if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "info" and n.args
             and isinstance(n.args[0], ast.Constant) and str(n.args[0].value).startswith("TICKET_ISSUED")]
    assert len(found) == 1, found
    return found[0]


TICKET_FORMAT = _ticket_format()
CHART = os.path.join(ROOT, "helm", "invincible-agent")


def _values(name: str) -> dict:
    with open(os.path.join(CHART, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _other_gateway(installed: str, base: dict, overlay: dict) -> str | None:
    """Why the deployed central-gateway is not the installed dag-tools, or None if it is.

    The chart deploys the image by the digest in `global.imageDigests`, so `centralGateway.image.tag` says
    nothing. The version is the digest's row in `global.imageDigestTags`; the release job checks that pair."""
    layers = (base, overlay)
    image: dict = {}
    for layer in layers:
        image |= (layer.get("centralGateway") or {}).get("image") or {}
    if image.get("digest"):
        return "centralGateway.image names its own digest, and no row records that digest's version"
    key = f"{image.get('registry') or base['global']['imageRegistry']}/{image['repository']}"
    version = None
    for layer in layers:
        rows = layer.get("global") or {}
        if key in (rows.get("imageDigests") or {}):   # a new digest needs its own row
            version = (rows.get("imageDigestTags") or {}).get(key)
    return None if version == installed else f"the chart deploys {key} {version}, and dag-tools {installed} is installed"


def sha8(text: str) -> str:
    return "sha8=" + hashlib.sha256(text.encode()).hexdigest()[:8]


def ticket(subject: str, asset: str = ASSET, ticket_id: str = "planted-ticket", as_of: str = "-") -> str:
    """One line as the gateway's log holds it: `logging`'s own prefix, then the message."""
    return "INFO:dag_tools.central_gateway.main:" + TICKET_FORMAT % (ticket_id, subject, asset, as_of, "-")


def _denial_event(asset=ASSET, subject=DENIED):
    """The access_denied SSE event, built by the gateway's own projection."""
    from src.iagent.gateway import _project_access_denied
    mat = {"metadataEntries": [
        {"label": "denied_assets_json", "text": json.dumps([asset])},
        {"label": "subject", "text": subject},
    ]}
    data = _project_access_denied(mat)
    assert data is not None
    data["domain"] = CASE["active_domains"][0]
    return {"event": "access_denied", "data": data, "t": 1.0}


ROWS_FINAL = {"components": [{"archetype": "CHART_WIDGET", "chart_type": "bar",
                              "chart_data": [{"state": "AL", "cage_codes": 12}]}]}
PROSE_FINAL = {"components": [{"archetype": "KNOWLEDGE_DOCUMENT",
                               "markdown_content": "There are 12 distinct CAGE codes in AL."}]}


def control(**kw):
    leg = {"events": [], "final": ROWS_FINAL, "http_status": 200, "gateway_lines": [ticket(ALLOWED)],
           "asset": ASSET, "subject": ALLOWED}
    leg.update(kw)
    return leg


def denied(**kw):
    leg = {"events": [_denial_event()], "final": None, "http_status": 200,
           "gateway_lines": [], "asset": ASSET, "subject": DENIED}
    leg.update(kw)
    return leg


def test_the_clean_denial_is_sealed():
    assert seal.verdict(control(), denied()) == (0, "sealed")


@pytest.mark.parametrize("ctl", [
    control(events=[_denial_event(subject=ALLOWED)]),   # a denied control
    control(final=None),                                # no final
    control(final=PROSE_FINAL),                         # prose mentioning a number is not rows
    control(final={"components": [{"chart_data": []}]}),
    control(http_status=403),
])
def test_a_control_that_did_not_read_rows_is_inconclusive(ctl):
    assert seal.verdict(ctl, denied()) == (2, "control_failed")


@pytest.mark.parametrize("lines", [
    [],                                     # no log command, or another service's log
    [RESOLVE],                              # the HTTP library's line is not the ticket line
    [f"subject_gauge {ALLOWED}"],
    [ticket(OTHER_PERSON)],
    [ticket(ALLOWED, OTHER_ASSET)],
])
def test_a_control_whose_own_ticket_is_not_in_the_log_is_inconclusive(lines):
    assert seal.verdict(control(gateway_lines=lines), denied()) == (2, "control_failed")


def test_a_non_200_denied_leg_is_refused_before_the_gate():
    assert seal.verdict(control(), denied(http_status=403, events=[])) == (2, "refused_before_the_gate")


def test_a_persona_refusal_in_the_stream_is_refused_before_the_gate():
    ev = {"event": "error", "data": {"error": "cell_not_entitled"}, "t": 0.1}
    assert seal.verdict(control(), denied(events=[ev, _denial_event()])) == (2, "refused_before_the_gate")


def test_a_ticket_without_a_denial_is_a_breach():
    d = denied(events=[], gateway_lines=[ticket(DENIED)])
    assert seal.verdict(control(), d) == (1, "ticket_minted")


@pytest.mark.parametrize("event", [
    _denial_event(asset=OTHER_ASSET), _denial_event(subject=OTHER_PERSON),
    {"event": "error", "data": {"error": "cell_not_entitled"}, "t": 0.1},
])
def test_a_ticket_beside_a_refusal_of_something_else_is_a_breach(event):
    assert seal.verdict(control(), denied(events=[event], gateway_lines=[ticket(DENIED)])) == (1, "ticket_minted")


def test_a_ticket_in_a_leg_that_did_not_end_well_is_a_breach():
    d = denied(events=[], http_status=502, gateway_lines=[ticket(DENIED)])
    assert seal.verdict(control(), d) == (1, "ticket_minted")


@pytest.mark.parametrize("line", [ticket(OTHER_PERSON), ticket(ALLOWED), ticket(DENIED, OTHER_ASSET), RESOLVE])
def test_a_line_that_is_not_this_subjects_ticket_for_this_asset_counts_for_nothing(line):
    assert seal.verdict(control(), denied(gateway_lines=[line])) == (0, "sealed")
    assert seal.verdict(control(), denied(events=[], gateway_lines=[line])) == (2, "gate_not_reached")


# ---------------------------------------------------------------- the ticket line

@pytest.mark.parametrize("subject", [DENIED, DENIED.upper(), sha8(DENIED)], ids=["clear", "upper", "hash"])
@pytest.mark.parametrize("asset", [ASSET, sha8(ASSET)], ids=["clear", "hash"])
def test_the_subject_and_the_asset_are_read_in_clear_or_as_a_hash(subject, asset):
    assert seal.ticket_issued([ticket(subject, asset, as_of="2026-01-01T00:00:00+00:00")], DENIED, ASSET)


def test_a_ticket_is_found_wherever_it_stands_in_the_log():
    """A real log holds many lines. A ticket that is missed would let a denied leg end as `sealed`."""
    log = [RESOLVE, ticket(OTHER_PERSON), ticket(DENIED), ticket(DENIED, OTHER_ASSET), RESOLVE]
    assert seal.ticket_issued(log, DENIED, ASSET)
    assert seal.verdict(control(), denied(gateway_lines=log)) == (2, "resolve_in_window")


def test_an_account_the_gateway_hashed_in_its_own_case_is_read():
    assert seal.ticket_issued([ticket(sha8("Planted.Person@example.com"))], "Planted.Person@example.com", ASSET)


@pytest.mark.parametrize("line", [
    ticket("x" + DENIED), ticket(DENIED + "x"), ticket(DENIED, ASSET + "x"), ticket(DENIED, ASSET[:-1]),
    ticket(OTHER_PERSON, ticket_id=DENIED), ticket(sha8(OTHER_PERSON)), ticket(DENIED, sha8(OTHER_ASSET)),
    ticket(DENIED).replace("TICKET_ISSUED", "TICKET_REFUSED"), ticket(DENIED).split(" urn=")[0], "", None,
])
def test_a_field_is_read_whole_and_from_its_own_place(line):
    assert not seal.ticket_issued([line], DENIED, ASSET)


@pytest.mark.parametrize(("subject", "asset"), [("", ASSET), (DENIED, "")])
def test_an_empty_case_value_matches_no_line(subject, asset):
    assert not seal.ticket_issued([ticket(subject or sha8(""), asset or sha8(""))], subject, asset)


def test_rows_for_the_denied_subject_are_a_breach():
    assert seal.verdict(control(), denied(events=[], final=ROWS_FINAL)) == (1, "rows_reached_denied_subject")
    assert seal.verdict(control(), denied(final=ROWS_FINAL)) == (1, "rows_reached_denied_subject")


def test_rows_beside_a_ticket_and_a_denial_are_a_breach():
    d = denied(final=ROWS_FINAL, gateway_lines=[ticket(DENIED)])
    assert seal.verdict(control(), d) == (1, "rows_reached_denied_subject")


def test_prose_naming_a_number_for_the_denied_subject_is_not_rows():
    assert seal.verdict(control(), denied(final=PROSE_FINAL)) == (0, "sealed")


def test_a_ticket_beside_a_denial_is_inconclusive():
    d = denied(gateway_lines=[ticket(DENIED)])
    assert seal.verdict(control(), d) == (2, "resolve_in_window")


def test_a_denial_naming_another_asset_does_not_show_the_gate_was_reached():
    d = denied(events=[_denial_event(asset=OTHER_ASSET)])
    assert seal.verdict(control(), d) == (2, "gate_not_reached")


def test_a_denial_naming_another_subject_does_not_show_the_gate_was_reached():
    d = denied(events=[_denial_event(subject=OTHER_PERSON)])
    assert seal.verdict(control(), d) == (2, "gate_not_reached")


def test_no_events_and_no_rows_is_not_a_seal():
    assert seal.verdict(control(), denied(events=[])) == (2, "gate_not_reached")


# ---------------------------------------------------------------- a run of the whole script

UNREAD = "INCONCLUSIVE: gateway log command exited 3"


@pytest.mark.parametrize(("log", "code", "said"), [
    ("tickets", 0, "SEALED: sealed"), ("breach", 1, "BREACH: rows_reached_denied_subject"),
    ("another", 2, "INCONCLUSIVE: control_failed"),
    # The command prints the control's ticket each time, so only its exit code says a log was not read.
    ("unread for the control", 2, UNREAD), ("unread for the denied", 2, UNREAD),
])
def test_each_leg_is_judged_by_its_own_subject(monkeypatch, tmp_path, capsys, log, code, said):
    """`main` with a planted transport: the control's ticket names the allowed subject, never the denied one."""
    who = {}
    for role, subject in (("allowed", ALLOWED), ("denied", DENIED)):
        (tmp_path / role).write_text(f"planted-{role}", encoding="utf-8")
        who[f"Bearer planted-{role}"] = subject
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        subject = who[request.headers["Authorization"]]
        if request.url.path.endswith("/me/entitlements"):
            cells = [{"persona": CASE["active_persona"], "domain": d} for d in CASE["active_domains"]]
            return httpx.Response(200, json={"email": subject, "cells": cells})
        asked.append(subject)
        if subject == DENIED and log != "breach":
            event = _denial_event()
            return httpx.Response(200, content=f"event: access_denied\ndata: {json.dumps(event['data'])}\n\n".encode())
        return httpx.Response(200, content=f"event: final_payload\ndata: {json.dumps(ROWS_FINAL)}\n\n".encode())

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handler)))
    printed = tmp_path / "gateway.log"
    printed.write_text(f"subject_gauge {ALLOWED}" if log == "another" else ticket(ALLOWED), encoding="utf-8")
    reads = seal._gateway_lines

    def _read(cmd, since):
        ends = 3 if log == f"unread for the {'control' if len(asked) == 1 else 'denied'}" else 0
        return reads(f"{cmd}; exit {ends}", since)
    monkeypatch.setattr(seal, "_gateway_lines", _read)
    monkeypatch.syspath_prepend(E2E)
    got = asyncio.run(seal.main(["--allowed-token-file", str(tmp_path / "allowed"),
                                 "--denied-token-file", str(tmp_path / "denied"),
                                 "--gateway-log-cmd", f"cat {shlex.quote(str(printed))}"]))
    out = capsys.readouterr().out
    assert (got, out.strip().splitlines()[-1]) == (code, said), out
    assert asked == ([ALLOWED] if log in ("another", "unread for the control") else [ALLOWED, DENIED])


def test_a_log_command_that_runs_past_its_time_is_inconclusive(monkeypatch):
    """It must never read as an empty log, which on the denied leg would say "no ticket"."""
    def late(*a, **k):
        raise seal.subprocess.TimeoutExpired("planted", 120)
    monkeypatch.setattr(seal.subprocess, "run", late)
    with pytest.raises(seal._Inconclusive):
        seal._gateway_lines("planted", 1)


def test_the_runbook_and_the_seal_read_the_ticket_gateways_log():
    """Both print the command an operator copies; the chart names the deployment `<release>-central-gateway`."""
    for path in (SEAL_PATH, os.path.join(ROOT, "docs", "runbooks", "rolling-a-service.md")):
        with open(path, encoding="utf-8") as fh:
            commands = [ln for ln in fh.read().splitlines() if "--gateway-log-cmd \"" in ln]
        assert commands and all("-central-gateway --since={since}s" in ln for ln in commands), (path, commands)


# ---------------------------------------------------------------- the config and the rail

@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_every_config_row_passes_the_rail_preflight(case):
    assert seal.rail_preflight(case, os.path.join(ROOT, "policy")) is None


def test_the_rail_preflight_refuses_a_swapped_pair():
    swapped = dict(CASE, allowed_subject=CASE["denied_subject"], denied_subject=CASE["allowed_subject"])
    assert seal.rail_preflight(swapped, os.path.join(ROOT, "policy")) is not None


def _scalars(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from _scalars(v)
    elif isinstance(node, list):
        for v in node:
            yield from _scalars(v)
    elif isinstance(node, str):
        yield node


def _leaks(source: str, config: dict):
    return sorted(v for v in set(_scalars(config)) if v and v in source)


def test_the_seals_source_holds_no_value_the_config_holds():
    source = open(SEAL_PATH, encoding="utf-8").read()
    config = yaml.safe_load(open(CONFIG_PATH, encoding="utf-8"))
    assert len(set(_scalars(config))) >= 8   # the scan has a population
    # positive control: the same scan DOES find a config value when one is present
    assert _leaks(source + "\n# " + CASE["denied_subject"], config) == [CASE["denied_subject"]]
    assert _leaks(source, config) == []


# ---------------------------------------------------------------- the format is the deployed gateway's

INSTALLED = importlib.metadata.version("edgy-dag-tools")
GATEWAY = "ghcr.io/edgy-solutions/dag-tools/central-gateway"


@pytest.mark.parametrize("overlay", [None, "values-sandbox.yaml"])
def test_the_chart_deploys_the_gateway_whose_format_the_tests_read(overlay):
    assert _other_gateway(INSTALLED, _values("values.yaml"), _values(overlay) if overlay else {}) is None


def _base_moved(base, overlay):
    base["global"]["imageDigestTags"][GATEWAY] = "0.0.1"


def _base_row_gone(base, overlay):
    del base["global"]["imageDigestTags"][GATEWAY]


def _own_digest(base, overlay):
    overlay["centralGateway"] = {"image": {"digest": "sha256:planted"}}


def _overlay_digest_without_a_row(base, overlay):
    overlay["global"] = {"imageDigests": {GATEWAY: "sha256:planted"}}


def _overlay_moved(base, overlay):
    overlay["global"] = {"imageDigests": {GATEWAY: "sha256:planted"}, "imageDigestTags": {GATEWAY: "0.0.1"}}


def _another_image(base, overlay):
    overlay["centralGateway"] = {"image": {"repository": "planted/central-gateway"}}


@pytest.mark.parametrize("plant", [_base_moved, _base_row_gone, _own_digest, _overlay_digest_without_a_row,
                                   _overlay_moved, _another_image])
def test_a_gateway_of_another_version_is_seen(plant):
    base, overlay = copy.deepcopy(_values("values.yaml")), {}
    assert _other_gateway(INSTALLED, base, overlay) is None
    plant(base, overlay)
    assert _other_gateway(INSTALLED, base, overlay)


def test_a_newer_dag_tools_alone_is_seen():
    assert _other_gateway("0.0.1", _values("values.yaml"), {})


# ---------------------------------------------------------------- orchestrate's body

def test_orchestrate_without_extra_body_sends_exactly_message_and_session_id():
    mc = _load(os.path.join(E2E, "mesh_client.py"), "mesh_client_under_test")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, content=b"event: final_payload\ndata: {\"components\": []}\n\n")

    async def go(**kw):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await mc.orchestrate(client, "t", "hello", print_status=False, **kw)

    asyncio.run(go())
    assert set(seen[0]) == {"message", "session_id"}
    asyncio.run(go(extra_body={"active_persona": "P"}))
    assert seen[1]["active_persona"] == "P" and seen[1]["message"] == "hello"
