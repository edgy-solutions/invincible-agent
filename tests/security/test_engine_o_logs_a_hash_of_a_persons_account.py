"""ENGINE O'S ORDINARY LOG LINES NAME A PERSON BY A HASH, AND A MACHINE BY ITS NAME (saf, 2026-12-24).

One hash joins the lines about one person, and an operator who has the account can compute it. A
service's or a pipeline's identity is not a person's and says which part of the fleet asked, so it stays readable.

THE ONE EXCEPTION is the delegation audit line, on its own logger (`engine-o.audit.delegation`):
putting both identities on the record is what it is for.

The seal reads every log call in engine O; the tests below it drive each line that names a caller.
No reply changes: a refusal still names the caller to the caller.

KNOWN LIMITS. The seal knows an account by the names engine O gives it (`ACCOUNT`, `HOLDS_ONE`), so
one copied into a variable of another name is not seen.
"""
from __future__ import annotations

import ast
import asyncio
import types
from pathlib import Path

import pytest
from fastapi import HTTPException

from agent_fleet.ontology_service import main as eo
from agent_fleet.ontology_service.caller_binding import NON_PERSON_PREFIXES
from agent_fleet.utils import failure_text
from agent_fleet.utils.failure_text import account, sha8
from tests.routing.test_engine_o_binds_the_verified_caller import (  # noqa: F401 -- fixtures
    _bearer,
    client,
    mesh,
)
from tests.routing.test_the_declared_query_route_checks_the_person_and_each_module import (  # noqa: F401
    ALICE,
    BOB,
    MODULES,
    RUNNER,
    _ask,
    _may_read,
    _may_walk,
    _topaz,
    delegates,
    jena,
)
from tests.security.test_engine_o_logs_a_hash_of_what_the_caller_typed import _is_log

ENGINE = Path(__file__).resolve().parents[2] / "agent_fleet" / "ontology_service"
#: Variables and fields that hold an account.
ACCOUNT = {"user_email", "authz_id", "subject_id", "who", "on_behalf_of", "email", "current_user"}
#: Things that hold one in `subject` or `via`, or print it when they are printed whole.
HOLDS_ONE = {"request", "binding", "caller", "initiator"}
HIDES = {"_logged", "account", "sha8", "len", "bool", "type"}
AUDIT = "_delegation_audit_logger"


def _names_one(node: ast.AST) -> bool:
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in HIDES:
        return False
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "getattr":
        return any(getattr(a, "value", None) in ACCOUNT | {"subject", "via"} for a in node.args)
    if isinstance(node, ast.Attribute):
        if node.attr in ACCOUNT:
            return True
        if isinstance(node.value, ast.Name) and node.value.id in HOLDS_ONE:
            return node.attr in {"subject", "via"}
    if isinstance(node, ast.Subscript) and getattr(node.slice, "value", None) in ACCOUNT:
        return True
    if isinstance(node, ast.IfExp):
        return _names_one(node.body) or _names_one(node.orelse)
    if isinstance(node, ast.Name):
        return node.id in ACCOUNT | HOLDS_ONE
    return any(_names_one(child) for child in ast.iter_child_nodes(node))


def naming_lines(source: str) -> list[str]:
    """The logger of each log call that prints an account."""
    return [ast.unparse(n.func) for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Call) and _is_log(n)
            and any(_names_one(a) for a in [*n.args, *(k.value for k in n.keywords)])]


@pytest.mark.parametrize("module", sorted(p.name for p in ENGINE.glob("*.py")))
def test_no_ordinary_line_names_a_person(module):
    audit = [f"{AUDIT}.info"] if module == "main.py" else []
    assert naming_lines((ENGINE / module).read_text(encoding="utf-8")) == audit


@pytest.mark.parametrize("line", [
    'print(f"for {request.user_email!r}")', 'logging.info("%s", who or "none")',
    'logging.warning("%s", binding.subject)', 'logging.warning("%s", binding.via or "-")',
    'logging.info("%s", subject_id)', 'print(request)', 'logging.info("%s", binding)',
    'print(getattr(caller, "authz_id", None))', 'print(getattr(binding, "subject"))',
    'print(row["user_email"])', 'print(account(who), who)', 'logging.info("%s", initiator.subject)',
])
def test_control_a_line_that_names_one_is_seen(line):
    assert len(naming_lines(line)) == 1


@pytest.mark.parametrize("line", [
    'print(f"for {_logged(request.user_email)}")', 'logging.info("%s", _logged(who, "none"))',
    'logging.info("%s %d", binding.kind, len(binding.grants))', 'print(request.subject_uri)',
    'print("a" if who else "b")', 'logging.info("%s", account(binding.subject))',
])
def test_control_a_line_that_does_not_is_not(line):
    assert naming_lines(line) == []


# ── what is printed ─────────────────────────────────────────────────────────

ZQ = "zqana.zqperson@x.example"
#: The root logger, the module's own, and the named ones it makes.
OWN_LOGGERS = {"root", "engine-o", "iagent", eo.__name__.split(".")[0]}


@pytest.fixture
def log(caplog, capsys):
    """All engine O has said, by print or by logger, checked for the planted accounts."""
    caplog.set_level("DEBUG")

    def _said() -> str:
        ours = [r.getMessage() for r in caplog.records if r.name.split(".")[0] in OWN_LOGGERS]
        text = capsys.readouterr().out + "\n".join(ours)
        for person in (ZQ, ALICE, BOB):
            assert person not in text and person.split("@")[0] not in text, text
        return text
    return _said


@pytest.mark.parametrize("who, says", [
    (ZQ, f"sha8={sha8(ZQ)}"), ("svc:case-runner", "'svc:case-runner'"),
    ("svc:x ana@x.example", f"sha8={sha8('svc:x ana@x.example')}"),
    ("svc:ana@x.example", f"sha8={sha8('svc:ana@x.example')}"),
    ("svc:a\nana", f"sha8={sha8('svc:a' + chr(10) + 'ana')}"), ("svc:a\n", f"sha8={sha8('svc:a' + chr(10))}"),
    ("pipeline:nightly", "'pipeline:nightly'"),
    ("pipeline:x ana@x.example", f"sha8={sha8('pipeline:x ana@x.example')}"),
    ("Pipeline:x", f"sha8={sha8('Pipeline:x')}"),
])
def test_a_person_is_a_hash_and_a_service_or_a_pipeline_is_named(who, says):
    assert account(who) == eo._logged(who) == says


def test_the_hash_is_the_one_an_operator_can_compute():
    assert sha8(ZQ) == "1128486b"  # printf %s "$ZQ" | sha256sum | cut -c1-8


def test_the_helper_names_exactly_the_principals_engine_o_says_are_not_a_person():
    assert set(failure_text._NOT_A_PERSON) == set(NON_PERSON_PREFIXES)
    for prefix in NON_PERSON_PREFIXES:
        assert account(f"{prefix}a-name_1.b") == repr(f"{prefix}a-name_1.b")


@pytest.mark.parametrize("who", [None, 7, ["ana@x.example"]])
def test_an_account_that_is_not_a_string_is_hashed_and_raises_nothing(who):
    assert account(who) == f"sha8={sha8(str(who))}"


def test_nobody_is_not_a_hash():
    assert (eo._logged(""), eo._logged(None, "none")) == ("anonymous", "none")


@pytest.mark.parametrize("who, says", [(ZQ, f"sha8={sha8(ZQ)}"), (RUNNER, repr(RUNNER)), ("", "none")])
@pytest.mark.parametrize("may", [True, False])
def test_an_effect_write(monkeypatch, log, who, says, may):
    asked = []
    monkeypatch.setattr(eo, "_can_invoke_capability", lambda w, _c: asked.append(w) or may)
    caller = types.SimpleNamespace(authz_id=who)
    if may:
        assert eo._require_capability(caller, "mesh:x", "a write") == (who or "none")
    else:
        with pytest.raises(HTTPException) as refused:
            eo._require_capability(caller, "mesh:x", "a write")
        assert repr(who or "none") in refused.value.detail, "the reply is unchanged"
    assert asked == [who]
    assert f"effect write {'allowed' if may else 'REFUSED'}: a write caller={says} capability=mesh:x" in log()


def test_a_check_that_breaks(monkeypatch, log):
    topaz = _topaz(monkeypatch, defect=("capability",))
    assert eo._directory_check("capability", "mesh:x", "can_invoke", ZQ) is False
    assert topaz.subjects() == {ZQ}, "the directory is still asked about the account itself"
    assert f"can_invoke check failed capability=mesh:x caller=sha8={sha8(ZQ)} (fail-closed deny)" in log()


@pytest.fixture
def withheld(monkeypatch):
    """Every class withheld from every caller, whoever the request says it is."""
    asked = []

    async def as_stated(request, **_):
        return request, None
    monkeypatch.setattr(eo, "_bound", as_stated)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(eo, "_can_view_class", lambda who, _uri: bool(asked.append(who)))
    return asked


@pytest.mark.parametrize("who, says", [(ZQ, f"sha8={sha8(ZQ)}"), ("", "anonymous")])
def test_a_docs_page_class_withheld(monkeypatch, withheld, log, who, says):
    async def page(_query):
        return {"page": "p", "score": 0.9}
    monkeypatch.setattr(eo, "_acts_in_docs", lambda _domains: True)
    monkeypatch.setattr(eo, "_match_docs_subject", page)
    asked = eo.ResolveRequest(query="q", domains=["DOCS"], user_email=who)
    assert asyncio.run(eo._resolve_docs_subject(asked)) is None
    assert withheld == [who]
    assert f"DOCS subject pool: caller {says} may not see" in log()


def test_a_pool_with_every_class_withheld(monkeypatch, withheld, log):
    async def pool(**_):
        return [{"uri": "urn:x#A", "label": "A", "description": ""}], "hybrid"
    monkeypatch.setattr(eo, "class_pool_with_mode", pool)
    monkeypatch.setattr(eo, "_acts_in_docs", lambda _domains: False)
    asyncio.run(eo.resolve(eo.ResolveRequest(query="q", domains=["SUSTAINMENT"], user_email=ZQ)))
    assert ZQ in withheld
    assert f"BEFORE classification (caller=sha8={sha8(ZQ)})" in log()


def test_a_menu_with_a_class_withheld(monkeypatch, withheld, log):
    async def rows(*_, **__):
        return [{"cls": "urn:x#A", "label": "A"}]
    monkeypatch.setattr(eo, "execute_sparql", rows)
    out = asyncio.run(eo.classes(eo.ResolveRequest(query="q", domain="SUSTAINMENT", user_email=ZQ)))
    assert out["classes"] == [] and withheld == [ZQ]
    assert f"/classes: 1 class(es) hidden from sha8={sha8(ZQ)} by can_view" in log()


def test_a_subject_withheld(monkeypatch, withheld, log):
    class Session:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def run(self, *_, **__): return [{"uri": "urn:x#A", "label": "A"}]
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", types.SimpleNamespace(session=Session))
    out = asyncio.run(eo.operable_subjects(eo.OperableSubjectsRequest(domain="SUSTAINMENT", user_email=ZQ)))
    assert out.subjects == [] and withheld == [ZQ]
    assert f"1 verb-bearing subject(s) hidden from sha8={sha8(ZQ)} by can_view" in log()


def test_a_person_refused_a_declared_query(client, jena, monkeypatch, log):  # noqa: F811
    topaz = _topaz(monkeypatch)
    assert _ask(client, _bearer(ALICE)).status_code == 403
    assert topaz.subjects() == {ALICE}
    assert f"subject=sha8={sha8(ALICE)} via=-" in log()


def test_a_service_refused_a_declared_query(client, jena, monkeypatch, tmp_path, log):  # noqa: F811
    nobody = tmp_path / "delegates.yaml"
    nobody.write_text("gateway_delegates: []\n", encoding="utf-8")
    monkeypatch.setenv("ENGINE_O_DELEGATES_FILE", str(nobody))
    _topaz(monkeypatch)
    assert _ask(client, _bearer(RUNNER)).status_code == 403
    assert f"subject={RUNNER!r} via=-" in log()


def test_a_service_refused_for_a_person(client, jena, monkeypatch, delegates, log):  # noqa: F811
    audit = []
    monkeypatch.setattr(eo._delegation_audit_logger, "info", lambda line, *a: audit.append(line % a))
    _topaz(monkeypatch)
    assert _ask(client, _bearer(RUNNER), on_behalf_of=ALICE).status_code == 403
    assert f"subject=sha8={sha8(ALICE)} via={RUNNER!r}" in log()
    assert len(audit) == 1 and ALICE in audit[0] and RUNNER in audit[0], "the audit line names both"


def test_a_document_withheld_from_a_declared_query(client, jena, monkeypatch, log):  # noqa: F811
    _topaz(monkeypatch, flag=True, allow=_may_walk() | _may_read(MODULES[1:]))
    assert _ask(client, _bearer(ALICE)).status_code == 403
    assert f"subject=sha8={sha8(ALICE)} may not read" in log()
