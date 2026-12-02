"""engine-fin's /resolve_instance never returns a Program the caller cannot see, in any spoken form.

The word rule lives in engine O's gate, which only sees what providers return, so "can't see"
must hold here, at the provider. Every form, every unseen caller, at the real floor and at 0,
with the member and the allow-all double as controls. Forms are derived from STATE and
_RESOLVABLE, never typed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from agent_fleet.finance_agent import main as engine  # noqa: E402

PROGRAM = "NP-MERIDIAN"
ALICE = "alice@example.com"
CAROL = "carol@example.com"
SVC = "svc:supervisor"

PROGRAM_CLS = engine.FIN + "Program"
_PROG = next(p for p in engine.STATE.programs if p.program_id == PROGRAM)
LABEL = _PROG.name
_WORDS = LABEL.split()
WORD = _WORDS[-1]
_KIND = PROGRAM_CLS.rsplit("/", 1)[-1].rsplit("#", 1)[-1]
KIND_WORD = next((w for w in _WORDS[:-1] if w.lower() == _KIND.lower()), None)

FORMS = {"id": PROGRAM, "label": LABEL, "word": WORD, "lower": WORD.lower()}
if KIND_WORD:
    FORMS["kind_word"] = f"{KIND_WORD} {WORD}"
CLASSES = {"no_class": None, "program_class": PROGRAM_CLS}
CASES = [(f, c) for f in FORMS for c in CLASSES]
CALLERS = ["carol", "no_bearer", "service"]


class Double:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.allow_all = False

    def __call__(self, program, caller_id, **kw):
        self.calls.append((program, caller_id))
        return self.allow_all or (program, caller_id) == (PROGRAM, ALICE)


class _Who:
    def __init__(self, authz_id, verified=True):
        self.authz_id, self.verified = authz_id, verified
        self.reason, self.raw = ("verified" if verified else "invalid: X"), {}


@pytest.fixture
def double(monkeypatch):
    d = Double()
    monkeypatch.setattr(engine, "can_view_program", d)
    return d


@pytest.fixture
def client():
    with TestClient(engine.app) as c:
        yield c


def _as(monkeypatch, who):
    """Present `who` as the verified bearer (None: no bearer). Returns the body's user_email."""
    monkeypatch.setattr(engine, "_current_caller",
                        lambda: _Who(who) if who is not None else None)
    return who or ""


def _caller(monkeypatch, name):
    return _as(monkeypatch, {"carol": CAROL, "no_bearer": None, "service": SVC}[name])


def _resolve(client, form, cls, email):
    body = {"identifier": FORMS[form], "user_email": email}
    if CLASSES[cls] is not None:
        body["class_uri"] = CLASSES[cls]
    r = client.post("/resolve_instance", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _assert_unseen(j):
    assert PROGRAM not in {c["instance_id"] for c in j["candidates"]}
    text = {k: v for k, v in j.items() if k != "query"}
    blob = repr(text).lower()
    assert PROGRAM.lower() not in blob, "response names the program id"
    assert LABEL.lower() not in blob, "response names the program label"


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("form,cls", CASES)
def test_1_unseen_caller_never_gets_the_program(form, cls, caller, double, client, monkeypatch):
    email = _caller(monkeypatch, caller)
    _assert_unseen(_resolve(client, form, cls, email))


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("form,cls", CASES)
def test_2_below_the_floor_too(form, cls, caller, double, client, monkeypatch):
    monkeypatch.setattr(engine, "_RESOLVE_FLOOR", 0)
    email = _caller(monkeypatch, caller)
    _assert_unseen(_resolve(client, form, cls, email))


@pytest.mark.parametrize("form,cls", CASES)
def test_3a_control_alice_gets_it_at_floor_zero(form, cls, double, client, monkeypatch):
    monkeypatch.setattr(engine, "_RESOLVE_FLOOR", 0)
    email = _as(monkeypatch, ALICE)
    ids = {c["instance_id"] for c in _resolve(client, form, cls, email)["candidates"]}
    assert PROGRAM in ids, f"form {form!r} cannot test visibility: alice gets nothing at floor 0"


def test_3b_alice_at_the_real_floor(double, client, monkeypatch):
    email = _as(monkeypatch, ALICE)
    got = {}
    for form, cls in CASES:
        ids = {c["instance_id"] for c in _resolve(client, form, cls, email)["candidates"]}
        got[(form, cls)] = PROGRAM in ids
    print("alice at the real floor:", sorted(k for k, v in got.items() if v))
    for cls in CLASSES:
        assert got[("id", cls)], ("id", cls)
        assert got[("label", cls)], ("label", cls)


def test_4_the_filter_is_the_visibility_check(double, client, monkeypatch):
    double.allow_all = True
    email = _as(monkeypatch, CAROL)
    ids = {c["instance_id"] for c in _resolve(client, "label", "no_class", email)["candidates"]}
    assert PROGRAM in ids
