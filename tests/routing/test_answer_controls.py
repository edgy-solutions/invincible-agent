"""Step 2, slice 2: the `controls` block on the answer body, behind the off setting."""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "src"))

_VAR = "IAGENT_RERUN_ENABLED"
_TOKEN = "tok-the-requests-own"
_VERB = "urn:verb:spend"


class _Cell:
    def __init__(self, persona, domain):
        self.persona, self.domain = persona, domain


class _Ent:
    def __init__(self, cells):
        self.cells = cells


class _User:
    entitlements = _Ent([_Cell("P1", "D1")])
    id = "u1"
    authz_id = "authz-u1"
    email = "someone@example.com"


class _Req:
    headers = {"authorization": f"Bearer {_TOKEN}"}


def _decl(name, kind="spoken-optional", **kw):
    return {"name": name, "kind": kind, "type": "string", **kw}


def _intent(settings=None):
    return {"verb_iri": _VERB, "subject_uri": "urn:subj", "settings": settings or {}}


class _Env:
    """The doubles: the newest read and the ontology helper, recording their arguments."""

    def __init__(self, monkeypatch, *, newest=True, verbs=None, err=None, forbid=False, offered_if=None):
        import iagent.gateway as gw
        import iagent.verb_lookup as vl
        self.gw, self.calls, self.newest_calls, self.violations = gw, [], [], []
        self.verbs = [{"verb_iri": _VERB, "slots": []}] if verbs is None else verbs
        self.err, self.newest = err, newest

        def _find(subject_uri, domains, **kw):
            if forbid:
                self.violations.append("ontology")
                raise AssertionError("ontology read made")
            self.calls.append({"subject_uri": subject_uri, "domains": domains, **kw})
            if offered_if is not None and offered_if not in domains:
                return [], None
            return (None, self.err) if self.err is not None else (self.verbs, None)

        def _is_newest(_id):
            if forbid:
                self.violations.append("newest")
                raise AssertionError("newest read made")
            self.newest_calls.append(_id)
            return self.newest

        monkeypatch.setattr(vl, "find_compatible_verbs", _find)
        monkeypatch.setattr(gw, "_answer_is_newest", _is_newest)

    async def body(self, *, owner=True, intent=None, request=_Req(), raw_intent=None, user=None):
        rec = {"id": "a2", "rendered_output": None, "routing_inline": None,
               "resolved_intent": raw_intent if raw_intent is not None else json.dumps(intent or _intent()),
               "is_owner": owner}

        async def _rec(_id, _user):
            return rec
        self.gw._entitled_artifact_rec = _rec
        out = await self.gw.get_answer_body("a2", user or _User(), request)
        # The route may swallow a raise from a read, so the record is what is asserted.
        assert not self.violations, self.violations
        return out


@pytest.fixture(autouse=True)
def _restore_rec():
    import iagent.gateway as gw
    keep = gw._entitled_artifact_rec
    yield
    gw._entitled_artifact_rec = keep


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(_VAR, "true")


@pytest.mark.asyncio
async def test_setting_off_serves_nothing_and_reads_nothing(monkeypatch):
    monkeypatch.delenv(_VAR, raising=False)
    env = _Env(monkeypatch, forbid=True)
    assert "controls" not in await env.body()


@pytest.mark.asyncio
async def test_setting_on_owner_newest_is_served(monkeypatch, on):
    env = _Env(monkeypatch)
    assert (await env.body())["controls"]["rerun"] == "allowed"


@pytest.mark.asyncio
async def test_non_owner_is_byte_equal_to_setting_off_and_reads_nothing(monkeypatch):
    monkeypatch.delenv(_VAR, raising=False)
    off = await _Env(monkeypatch, forbid=True).body(owner=False)
    monkeypatch.setenv(_VAR, "true")
    env = _Env(monkeypatch, forbid=True)
    non_owner = await env.body(owner=False)
    assert json.dumps(non_owner, sort_keys=True) == json.dumps(off, sort_keys=True)
    owner = await _Env(monkeypatch).body(owner=True)
    assert owner != off and "controls" in owner


@pytest.mark.asyncio
async def test_a_newer_rerun_withdraws_controls(monkeypatch, on):
    assert "controls" not in await _Env(monkeypatch, newest=False).body()


@pytest.mark.asyncio
async def test_newest_check_is_keyed_on_the_answer_id():
    import iagent.gateway as gw
    assert gw._NEWEST_IN_FOLD_CYPHER.count("canvas_id IS NULL") == 1
    assert "rerun_of: $id" in gw._NEWEST_IN_FOLD_CYPHER


# build_controls ------------------------------------------------------------------------------

def _bc(decls, settings=None, found=True):
    from iagent_pure.answer_controls import build_controls
    return build_controls("a2", _intent(settings), decls, found)


@pytest.mark.parametrize("extra", [{"referent": "x"}, {"referent_by": "x"}, {"binds": "x"}])
def test_declared_list_guard(extra):
    p = _bc([_decl("g", values=["a", "b"], **extra)])["params"][0]
    assert "options" not in p


def test_values_alone_serve_options():
    assert "options" in _bc([_decl("g", values=["a"])])["params"][0]


def test_options_are_the_declaration_and_build_makes_no_read(monkeypatch):
    # Scope: build_controls + the declaration path. The newest check is itself a read, so it
    # is outside this guard.
    import iagent.gateway as gw

    def _boom(*a, **k):
        raise AssertionError("a data read")
    monkeypatch.setattr(gw, "neo4j_driver", type("D", (), {"session": _boom})())
    monkeypatch.setattr(gw, "_entitled_artifact_rec", _boom)
    monkeypatch.setattr(gw, "_answer_is_newest", _boom)
    values = ["z", "a", 3, "m"]
    got = _bc([_decl("g", values=values)], settings={"g": {"value": "a", "source": "asked"}})
    assert [o["value"] for o in got["params"][0]["options"]] == values


def test_label_is_a_string_and_value_as_declared():
    opts = _bc([_decl("g", values=["a", 3, True], value_labels={"a": "Alpha"})])["params"][0]["options"]
    assert opts[0] == {"value": "a", "label": "Alpha"}
    assert opts[1] == {"value": 3, "label": "3"} and isinstance(opts[1]["value"], int)
    assert opts[2]["value"] is True and isinstance(opts[2]["label"], str)


def test_options_are_not_built_from_settings():
    p = _bc([_decl("g", values=["a", "b"])], settings={"g": {"value": "zzz", "source": "asked"}})["params"][0]
    assert [o["value"] for o in p["options"]] == ["a", "b"]
    assert p["value"] == "zzz"


def test_no_search():
    c = _bc([_decl("g", values=["a"]), _decl("h", referent="x"), _decl("i")])
    assert all("search" not in p for p in c["params"])


def test_handle_and_ceremony_are_not_params():
    c = _bc([_decl("h", "handle"), _decl("c", "ceremony"), _decl("o"), _decl("m", "spoken-mandatory", required=True)])
    assert [p["name"] for p in c["params"]] == ["o", "m"]
    assert c["params"][1]["required"] is True and c["params"][0]["kind"] == "one"


def test_value_from_settings_else_default():
    c = _bc([_decl("a", default="d1"), _decl("b", default="d2"), _decl("n")],
            settings={"a": {"value": "v", "source": "asked", "value_label": "V"}})
    a, b, n = c["params"]
    assert (a["value"], a["source"], a["value_label"]) == ("v", "asked", "V")
    assert (b["value"], b["source"]) == ("d2", "default") and "value_label" not in b
    assert n["value"] is None and n["source"] == "default"
    assert c["of"] == "a2" and c["measure"] == _VERB and c["measure_version"] is None


# the read ---------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_failed_read_omits_controls_and_success_serves(monkeypatch, on):
    assert "controls" not in await _Env(monkeypatch, err="boom").body()
    assert "controls" in await _Env(monkeypatch).body()


@pytest.mark.asyncio
async def test_the_read_is_the_owners_own(monkeypatch, on):
    env = _Env(monkeypatch)
    await env.body()
    (call,) = env.calls
    assert call["headers"] == {"Authorization": f"Bearer {_TOKEN}"}
    assert call["on_behalf_of"] == _User.authz_id
    assert call["timeout"] == 5.0
    assert call["subject_uri"] == "urn:subj" and call["domains"] == ["D1"]


@pytest.mark.asyncio
async def test_the_log_names_no_detail(monkeypatch, on, caplog):
    sentinel = "http://SENTINEL-ontology.internal/x"
    with caplog.at_level(logging.WARNING):
        await _Env(monkeypatch, err=sentinel).body()
    text = caplog.text
    assert sentinel not in text
    assert "the declaration read failed for a2; controls omitted" in text


@pytest.mark.asyncio
async def test_verb_gone(monkeypatch, on):
    c = (await _Env(monkeypatch, verbs=[{"verb_iri": "other", "slots": []}]).body())["controls"]
    assert c["rerun"] != "allowed" and c["params"] == []
    assert (await _Env(monkeypatch).body())["controls"]["rerun"] == "allowed"


@pytest.mark.asyncio
async def test_declarations_are_decoded_from_the_verb(monkeypatch, on):
    slots = json.dumps([_decl("g", values=["a", "b"])])
    c = (await _Env(monkeypatch, verbs=[{"verb_iri": _VERB, "slots": slots}]).body())["controls"]
    assert [p["name"] for p in c["params"]] == ["g"]


@pytest.mark.asyncio
async def test_a_failure_in_building_never_breaks_the_body(monkeypatch, on):
    monkeypatch.delenv(_VAR, raising=False)
    off = await _Env(monkeypatch).body()
    monkeypatch.setenv(_VAR, "true")
    env = _Env(monkeypatch)

    class _BadEnt:
        @property
        def cells(self):
            raise RuntimeError("SENTINEL-detail")

    class _BadUser(_User):
        entitlements = _BadEnt()

    got = await env.body(user=_BadUser())
    assert json.dumps(got, sort_keys=True) == json.dumps(off, sort_keys=True)


@pytest.mark.asyncio
async def test_no_request_serves_the_body_without_controls(monkeypatch, on):
    monkeypatch.delenv(_VAR, raising=False)
    off = await _Env(monkeypatch).body()
    monkeypatch.setenv(_VAR, "true")
    env = _Env(monkeypatch)
    got = await env.body(request=None)
    assert json.dumps(got, sort_keys=True) == json.dumps(off, sort_keys=True)
    assert env.calls == []


class _ReqWith:
    def __init__(self, headers):
        self.headers = headers


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"authorization": "Bearer "}],
                         ids=["no-authorization-header", "bearer-alone"])
async def test_a_request_with_no_bearer_serves_the_body_without_controls(monkeypatch, on, headers):
    # A request is present, so _user_bearer returns "" rather than raising: only the token
    # guard stands between it and the newest check and the declaration read.
    monkeypatch.delenv(_VAR, raising=False)
    off = await _Env(monkeypatch).body()
    monkeypatch.setenv(_VAR, "true")
    env = _Env(monkeypatch)
    got = await env.body(request=_ReqWith(headers))
    assert json.dumps(got, sort_keys=True) == json.dumps(off, sort_keys=True)
    assert env.calls == [] and env.newest_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kw", [
    {"raw_intent": ""},
    {"intent": {"subject_uri": "urn:subj"}},
    {"intent": {"verb_iri": _VERB}},
])
async def test_an_answer_with_no_recorded_measure_has_no_controls(monkeypatch, on, kw):
    env = _Env(monkeypatch)
    got = await env.body(**kw)
    assert "controls" not in got and env.calls == []


class _TwoCells(_User):
    entitlements = _Ent([_Cell("P1", "D1"), _Cell("P2", "D2"), _Cell("P2", "D1")])


@pytest.mark.asyncio
async def test_the_read_spans_every_cell_the_caller_holds(monkeypatch, on):
    env = _Env(monkeypatch, offered_if="D2",
               verbs=[{"verb_iri": _VERB, "slots": json.dumps([_decl("g")])}])
    c = (await env.body(user=_TwoCells()))["controls"]
    assert c["rerun"] == "allowed" and [p["name"] for p in c["params"]] == ["g"]
    assert env.calls[0]["domains"] == ["D1", "D2"]


@pytest.mark.asyncio
async def test_a_caller_with_no_cells_gets_no_controls_and_no_read(monkeypatch, on):
    class _None(_User):
        entitlements = _Ent([])
    env = _Env(monkeypatch)
    assert "controls" not in await env.body(user=_None())
    assert env.calls == []
