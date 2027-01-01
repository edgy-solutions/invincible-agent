"""The data analyst reads as a named person only when its caller may name that person.

Accepted: the person's own verified token, and the verified supervisor. Anything else that names
someone, a service that names itself included, is refused before a model is built and before any
data is read. The controls are the calls the supervisor makes: a person's ask with that person's
token, and its own call that names a person.

Tokens are signed and checked for real; only the signing key's fetch is doubled.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import time
import types

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

import iagent_mesh.transport_auth as ta
from agent_fleet.data_analyst import acting_person as ap
from tests.test_every_engine_counts_its_tokens_and_has_a_ceiling import (
    CODE_ASK, CODE_DONE, _Ctx, _model)

ISS, AUD = "https://realm.invalid/r", "mesh"
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
ALICE, ALICE_SUB = "alice@example.com", "sub-alice"
BOB, BOB_SUB = "bob@example.com", "sub-bob"
SUPERVISOR = "svc:supervisor"


def _token(who, sub="sub-x", key=KEY, exp=600, **claims):
    return "Bearer " + jwt.encode(
        {"iss": ISS, "aud": AUD, "exp": int(time.time()) + exp, "sub": sub, "email": who, **claims},
        key, algorithm="RS256")


def _later(*args, **kw):
    """Signed when the case runs: a token signed at import lapses before a long suite gets here."""
    return lambda: _token(*args, **kw)


class _Keys:
    def get_signing_key_from_jwt(self, _token):
        return types.SimpleNamespace(key=KEY.public_key())


class _KeysDown:
    def get_signing_key_from_jwt(self, _token):
        raise jwt.PyJWKClientConnectionError("https://realm.invalid/certs did not answer")


@pytest.fixture(autouse=True)
def realm(monkeypatch):
    monkeypatch.setenv("MESH_JWT_JWKS_URL", "https://jwks.invalid/certs")
    monkeypatch.setenv("MESH_JWT_ACCEPTED_ISSUERS", ISS)
    monkeypatch.setenv("MESH_JWT_ACCEPTED_AUDIENCES", AUD)
    for name in ("MESH_JWT_PUBLIC_KEY", "KEYCLOAK_PUBLIC_KEY", "TRANSPORT_AUTH_REQUIRED",
                 "USER_ENTITLEMENT_CLAIM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(ta, "_jwks_client_for", lambda url: _Keys())


@pytest.fixture
def da(monkeypatch):
    """The engine with its model and its data client doubled. `reads` is whom each read was for."""
    mod = importlib.import_module("agent_fleet.data_analyst.main")
    seen = types.SimpleNamespace(mod=mod, reads=[], models=0, ctx=None, traced=[])

    class _Data:
        def __init__(self, *_a, **kw):
            seen.reads.append((kw.get("originator_email"), kw.get("originator_sub")))

        def __getattr__(self, _name):
            def down(*_a, **_k):
                raise OSError("the data is not here")
            return down

    def model(*_a, **_k):
        seen.models += 1
        return _model([CODE_ASK, CODE_DONE])

    monkeypatch.setattr(mod, "CortexDataClient", _Data)
    monkeypatch.setattr(mod, "get_smolagent_model", model)
    monkeypatch.setattr(mod, "record_agent_model", lambda m, _name: m)
    values = mod.build_trace_values
    monkeypatch.setattr(mod, "build_trace_values", lambda **kw: (
        seen.traced.append(kw["authz_id"]), values(**kw))[1])

    async def run(payload, ctx=None):
        seen.ctx = ctx or _Ctx()
        return await mod.analyze_data(seen.ctx, {**payload, "run_deadline_epoch_s": 9e12})

    seen.run = lambda payload, ctx=None: asyncio.run(run(payload, ctx))

    async def through_the_ingress(_request, _settings, *, ingress, service, handler, payload):
        assert (service, handler) == ("DataAnalystService", "analyze_data")
        out = json.dumps(await run(payload))
        return types.SimpleNamespace(status_code=200, text=out, json=lambda: json.loads(out))

    monkeypatch.setattr(mod, "run_engine", through_the_ingress)
    seen.post = lambda payload, token=None: TestClient(mod.app).post(
        "/analyze_data", json={"user_query": "q", **payload},
        headers={"Authorization": token() if callable(token) else token} if token else {})
    return seen


ACCEPTED = {
    "the supervisor names a person": (
        _later(SUPERVISOR), {"user_email": ALICE, "user_id": ALICE_SUB}, (ALICE, ALICE_SUB)),
    "the supervisor names a login only": (
        _later(SUPERVISOR), {"user_id": "test_user"}, (None, "test_user")),
    "a person's own ask": (
        _later(ALICE, ALICE_SUB), {"user_email": ALICE, "user_id": ALICE_SUB}, (ALICE, ALICE_SUB)),
    "a person's own ask, in another case": (
        _later(ALICE, ALICE_SUB), {"user_email": "Alice@Example.com"}, (ALICE, ALICE_SUB)),
    "a person's own ask, by entitlement key twice": (
        _later(ALICE, ALICE_SUB), {"user_email": ALICE, "user_id": ALICE}, (ALICE, ALICE_SUB)),
    "nobody is named": (None, {}, (None, None)),
    "a name in another field is no name": (None, {"authz_id": ALICE}, (None, None)),
    "blank names are no name": (
        _later("svc:other"), {"user_email": " ", "user_id": ""}, (None, None)),
}


@pytest.mark.parametrize("case", ACCEPTED)
def test_an_accepted_call_reads_as_the_person_it_may_name(da, case):
    token, names, reads_as = ACCEPTED[case]
    reply = da.post(names, token)
    assert reply.status_code == 200, reply.text
    assert "refused" not in reply.json() and "error" not in reply.json()
    assert da.models == 1 and da.reads and set(da.reads) == {reads_as}
    assert da.traced == [reads_as[1] or reads_as[0]]


REFUSED = {
    "no token": (None, {"user_email": ALICE}),
    "no token, a login only": (None, {"user_id": ALICE_SUB}),
    "not a bearer": ("Basic abc", {"user_email": ALICE}),
    "a token this realm did not sign": (_later(ALICE, ALICE_SUB, key=OTHER_KEY), {"user_email": ALICE}),
    "a supervisor token this realm did not sign": (
        _later(SUPERVISOR, key=OTHER_KEY), {"user_email": ALICE}),
    "a token for another audience": (_later(SUPERVISOR, aud="other"), {"user_email": ALICE}),
    "another service": (_later("svc:case-runner"), {"user_email": ALICE}),
    "a name that only starts like the supervisor": (
        _later("svc:supervisor-2"), {"user_email": ALICE}),
    "a person names another person": (
        _later(BOB, BOB_SUB), {"user_email": ALICE, "user_id": ALICE_SUB}),
    "a person names another person's login": (
        _later(BOB, BOB_SUB), {"user_email": BOB, "user_id": ALICE_SUB}),
    "a person names another entitlement key": (
        _later(BOB, BOB_SUB), {"user_email": ALICE, "user_id": BOB_SUB}),
    "another service names itself": (
        _later("svc:case-runner", "sub-runner"), {"user_email": "svc:case-runner"}),
    "another service names its own login": (
        _later("svc:case-runner", "sub-runner"), {"user_id": "sub-runner"}),
    "the supervisor names itself": (_later(SUPERVISOR), {"user_email": SUPERVISOR}),
    "the supervisor names its own login": (_later(SUPERVISOR), {"user_id": "sub-x"}),
    "the supervisor names a person with its own login": (
        _later(SUPERVISOR), {"user_email": ALICE, "user_id": "sub-x"}),
    "the supervisor names a service": (_later(SUPERVISOR), {"user_email": "SVC:other"}),
    "the supervisor names a pipeline": (_later(SUPERVISOR), {"user_email": "pipeline:nightly"}),
    "the supervisor names a line break": (_later(SUPERVISOR), {"user_email": "a@x\nb@x"}),
    "a name that is not text": (_later(SUPERVISOR), {"user_email": [ALICE]}),
}


@pytest.mark.parametrize("case", REFUSED)
def test_any_other_call_that_names_a_person_is_refused_before_anything_is_read(da, capsys, case):
    token, names = REFUSED[case]
    reply = da.post(names, token)
    body = reply.json()
    assert reply.status_code == 403, reply.text
    assert body == {"refused": True, "status": "error", "error": "caller_not_accepted",
                    "message": ap.MESSAGES["caller_not_accepted"], "sources": []}
    assert da.reads == [] and da.models == 0 and da.ctx.ran == ["who-asks"]
    said = capsys.readouterr().out
    assert "DA_CALLER accepted=False error=caller_not_accepted" in said
    assert not any(n in said for n in (ALICE, BOB, ALICE_SUB, BOB_SUB))


@pytest.mark.parametrize("who", [SUPERVISOR, ALICE])
def test_a_token_that_was_read_and_not_checked_names_nobody(da, monkeypatch, who):
    """With no signing key set, the SDK reports the claimed name and says it is not verified."""
    monkeypatch.delenv("MESH_JWT_JWKS_URL")
    token = _token(who, ALICE_SUB, key=OTHER_KEY)
    assert ta.verify_bearer(token.split()[1]).authz_id == who
    reply = da.post({"user_email": ALICE}, token)
    assert (reply.status_code, reply.json()["error"]) == (403, "caller_not_accepted")
    assert da.reads == [] and da.models == 0


def test_a_lapsed_login_is_named_as_that_and_not_as_a_refusal(da):
    reply = da.post({"user_email": ALICE}, _token(ALICE, ALICE_SUB, exp=-60))
    assert (reply.status_code, reply.json()["error"]) == (401, "session_expired")
    assert "refused" not in reply.json() and da.reads == [] and da.models == 0


def test_a_login_service_that_is_down_is_an_outage_and_not_a_refusal(da, monkeypatch):
    monkeypatch.setattr(ta, "_jwks_client_for", lambda url: _KeysDown())
    reply = da.post({"user_email": ALICE}, _token(ALICE, ALICE_SUB))
    assert (reply.status_code, reply.json()["error"]) == (503, "caller_not_checked")
    assert "refused" not in reply.json() and da.reads == [] and da.models == 0


def test_a_retry_after_the_token_lapsed_reads_as_the_same_person(da, monkeypatch):
    """The verdict is a step of the run: a second attempt takes it from the run, not the token."""
    kept = {}

    class _Kept(_Ctx):
        async def run(self, name, fn, **k):
            if name not in kept or name != "who-asks":
                kept[name] = await super().run(name, fn, **k)
            return kept[name]

    ask = {"user_query": "q", "user_email": ALICE, "user_id": ALICE_SUB,
           "user_jwt": _token(ALICE, ALICE_SUB)}
    da.run(ask, _Kept())
    monkeypatch.setattr(da.mod, "_verify_bearer", lambda _t: ta.CallerIdentity(
        None, False, "invalid: ExpiredSignatureError"))
    da.run(ask, _Kept())
    assert da.models == 2 and set(da.reads) == {(ALICE, ALICE_SUB)}


def test_the_supervisor_shows_a_refused_call_as_a_refusal():
    supervisor = importlib.import_module("src.iagent.defs.dynamic_supervisor")
    body = ap.answer({"accepted": False, "error": ap.CALLER_NOT_ACCEPTED, "why": "not_verified"})
    context = types.SimpleNamespace(log=types.SimpleNamespace(info=lambda *a, **k: None))
    shown = supervisor._refusal_from_engine_4xx(context, "da", types.SimpleNamespace(
        status_code=ap.http_status(body, 200), json=lambda: body))
    assert shown["refused"] is True and shown["outcome"] == "caller_not_accepted"
    assert shown["reason"] == ap.MESSAGES["caller_not_accepted"]
