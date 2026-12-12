"""A credential with no default: each program that needs one refuses when it is unset or blank.

One test per KIND of refusal (the #611 rule): the message names the VARIABLE and says it has no
default, never a value; and each has a positive control where the variable is set and the program
goes past the check (the driver or connection constructor is replaced, so nothing connects).

Run: uv run pytest tests/security/test_a_credential_missing_from_configuration_refuses.py -q
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

_BLANKS = [None, "", "   "]


def _set(monkeypatch, name, value):
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)


def _refusal(caught, name):
    text = str(caught.value)
    assert name in text and "no default" in text
    assert "unit-test" not in text


# ---- a service refuses its start (the projector's builder, the BFF's lifespan check) ------------

@pytest.mark.parametrize("blank", _BLANKS)
def test_the_projector_refuses_without_the_graph_password(monkeypatch, blank):
    from iagent.projector import apply_loop as al
    monkeypatch.setenv("PROJECTOR_POSTGRES_DSN", "postgresql://u@h/d")
    _set(monkeypatch, "NEO4J_PASSWORD", blank)
    with pytest.raises(RuntimeError) as caught:
        al.build_loop_from_env()
    _refusal(caught, "NEO4J_PASSWORD")


def test_control_the_projector_goes_on_with_the_graph_password(monkeypatch):
    from iagent.projector import apply_loop as al
    built = []
    monkeypatch.setattr(al, "ApplyLoop", lambda **kw: built.append(kw) or object())
    monkeypatch.setenv("PROJECTOR_POSTGRES_DSN", "postgresql://u@h/d")
    monkeypatch.setenv("NEO4J_PASSWORD", "unit-test")
    al.build_loop_from_env()
    assert len(built) == 1


@pytest.mark.parametrize("blank", _BLANKS)
def test_the_bff_refuses_without_the_graph_password(blank):
    from iagent import gateway as gw
    env = {} if blank is None else {"NEO4J_PASSWORD": blank}
    with pytest.raises(RuntimeError) as caught:
        gw._require_neo4j_password(env)
    _refusal(caught, "NEO4J_PASSWORD")
    gw._require_neo4j_password({"NEO4J_PASSWORD": "unit-test"})


def test_the_bff_lifespan_calls_the_check(monkeypatch):
    from iagent import gateway as gw
    monkeypatch.setenv("MINIO_ACCESS_KEY", "unit-test")
    monkeypatch.setenv("MINIO_SECRET_KEY", "unit-test")
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)

    async def go():
        async with gw.lifespan(gw.app):
            pass
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(go())
    _refusal(caught, "NEO4J_PASSWORD")


def test_the_langgraph_support_start_refuses_without_its_dsn(monkeypatch):
    from agent_fleet.langgraph_support import main as lg

    class _Reached(Exception):
        pass

    def boom(*a, **k):
        raise _Reached()

    async def go():
        async with lg.lifespan(lg.app):
            pass
    monkeypatch.setattr(lg, "POSTGRES_URI", "")
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(go())
    _refusal(caught, "LANGGRAPH_POSTGRES_URI")
    # control: a DSN set goes past the check, to the (replaced) checkpointer
    monkeypatch.setattr(lg, "POSTGRES_URI", "postgresql://u@h/d")
    monkeypatch.setattr(lg.AsyncPostgresSaver, "from_conn_string", boom)
    with pytest.raises(_Reached):
        asyncio.run(go())


# ---- a driver or connection builder refuses (first use) ----------------------------------------

def test_the_neo4j_expert_driver_refuses_without_the_graph_password(monkeypatch):
    from agent_fleet.neo4j_expert import tools
    made = []
    monkeypatch.setattr(tools.GraphDatabase, "driver", lambda *a, **k: made.append(k) or object())
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
    with pytest.raises(RuntimeError) as caught:
        tools.get_neo4j_driver()
    _refusal(caught, "NEO4J_PASSWORD")
    assert made == []
    monkeypatch.setenv("NEO4J_PASSWORD", "unit-test")
    tools.get_neo4j_driver()
    assert len(made) == 1


def test_the_mesh_registrar_driver_refuses_without_the_graph_password(monkeypatch):
    from agent_fleet.mesh_registrar import main as mr
    made = []
    monkeypatch.setattr(mr.GraphDatabase, "driver", lambda *a, **k: made.append(k) or object())
    monkeypatch.setattr(mr, "_NEO4J_DRIVER", None)
    monkeypatch.setattr(mr, "NEO4J_PASSWORD", "")
    with pytest.raises(RuntimeError) as caught:
        mr._get_neo4j_driver()
    _refusal(caught, "NEO4J_PASSWORD")
    assert made == []
    monkeypatch.setattr(mr, "NEO4J_PASSWORD", "unit-test")
    mr._get_neo4j_driver()
    assert len(made) == 1


def test_the_workflow_database_connection_refuses_without_its_password(monkeypatch):
    from iagent.defs import dynamic_factory as df
    made = []
    monkeypatch.setattr(df.psycopg2, "connect", lambda **k: made.append(k) or object())
    monkeypatch.delenv("BPMN_POSTGRES_PASSWORD", raising=False)
    with pytest.raises(df.MissingCredential) as caught:
        df._get_connection()
    _refusal(caught, "BPMN_POSTGRES_PASSWORD")
    assert made == []
    # the code location imports this module: the caller degrades to no jobs instead of raising
    assert df.fetch_active_bpmn_models() == []
    monkeypatch.setenv("BPMN_POSTGRES_PASSWORD", "unit-test")
    df._get_connection()
    assert len(made) == 1


def test_the_answer_writer_is_not_built_without_the_graph_password_and_says_why(monkeypatch, caplog):
    from iagent import answer_artifact_writer as w
    import neo4j
    made = []
    monkeypatch.setattr(neo4j.GraphDatabase, "driver", lambda *a, **k: made.append(k) or object())
    monkeypatch.setattr(w, "_writer_singleton", None)
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
    with caplog.at_level(logging.WARNING):
        assert w.get_writer() is None
    assert made == []
    assert "NEO4J_PASSWORD" in caplog.text and "no default" in caplog.text
    monkeypatch.setenv("NEO4J_PASSWORD", "unit-test")
    assert w.get_writer() is not None
    assert len(made) == 1


# ---- a setup step exits non-zero ----------------------------------------------------------------

def test_a_setup_step_without_a_credential_exits_naming_it(monkeypatch):
    from setup import prime_databases as pd
    for n in ("NEO4J_PASSWORD", "FUSEKI_PASSWORD", "JENA_PASSWORD", "AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY"):
        monkeypatch.delenv(n, raising=False)
    with pytest.raises(SystemExit) as caught:
        pd._required_env("NEO4J_PASSWORD")
    assert "NEO4J_PASSWORD" in str(caught.value) and "no default" in str(caught.value)
    with pytest.raises(SystemExit) as caught:
        pd._required_env("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY")
    assert "AWS_ACCESS_KEY_ID" in str(caught.value) and "MINIO_ACCESS_KEY" in str(caught.value)
    monkeypatch.setenv("NEO4J_PASSWORD", "   ")
    with pytest.raises(SystemExit):
        pd._required_env("NEO4J_PASSWORD")
    # controls: the first name wins; the second serves when the first is unset
    monkeypatch.setenv("MINIO_ACCESS_KEY", "unit-test")
    assert pd._required_env("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY") == "unit-test"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "first")
    assert pd._required_env("AWS_ACCESS_KEY_ID", "MINIO_ACCESS_KEY") == "first"


def test_a_step_that_connects_refuses_before_it_connects(monkeypatch):
    from setup import prime_databases as pd
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
    with pytest.raises(SystemExit) as caught:
        pd.prime_neo4j()
    assert "NEO4J_PASSWORD" in str(caught.value)


# ---- a one-off script refuses before it connects (#628 follow-up: gov turned each guard off and
# ---- nothing went red) ---------------------------------------------------------------------------

def _script(name: str):
    """Import `scripts/<name>.py` as a module, without running its `__main__` block."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"_script_{name}", _REPO / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Reached(Exception):
    """Raised by the stand-in driver: the script got past its guard and tried to connect."""


class _Graph:
    def __init__(self):
        self.made = []

    def driver(self, uri, auth=None, **k):
        self.made.append(auth)
        raise _Reached


_SCRIPTS = [
    # (script, the module's password variable, the guarded function)
    ("merge_compact_into_canonical", "NEO4J_PASS", "run"),
    ("seed_sandbox_predicates", "NEO4J_PASSWORD", "seed_neo4j"),
]


@pytest.mark.parametrize("script,var,fn", _SCRIPTS, ids=[s[0] for s in _SCRIPTS])
@pytest.mark.parametrize("blank", ["", "   "])
def test_a_script_refuses_without_the_graph_password_before_it_connects(monkeypatch, script, var, fn, blank):
    mod = _script(script)
    graph = _Graph()
    monkeypatch.setattr(mod, "GraphDatabase", graph)
    monkeypatch.setattr(mod, var, blank)
    with pytest.raises(SystemExit) as caught:
        getattr(mod, fn)()
    _refusal(caught, "NEO4J_PASSWORD")
    assert graph.made == []


@pytest.mark.parametrize("script,var,fn", _SCRIPTS, ids=[s[0] for s in _SCRIPTS])
def test_control_a_script_with_the_graph_password_goes_on_to_connect(monkeypatch, script, var, fn):
    mod = _script(script)
    graph = _Graph()
    monkeypatch.setattr(mod, "GraphDatabase", graph)
    monkeypatch.setattr(mod, var, "unit-test")
    with pytest.raises(_Reached):
        getattr(mod, fn)()
    assert len(graph.made) == 1 and graph.made[0][1] == "unit-test"


def test_the_script_variables_are_read_from_the_environment_with_no_default(monkeypatch):
    """The guard reads a module variable; this ties that variable to the environment, unset = ""."""
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
    for script, var, _ in _SCRIPTS:
        assert getattr(_script(script), var) == "", script


# ---- the workflow catalog says which cause it degraded on (#628 follow-up, gov's nit) -------------

class _Said:
    def __init__(self):
        self.lines = []

    def warning(self, msg, *a):
        self.lines.append(msg % a if a else msg)

    def __getattr__(self, name):
        return lambda *a, **k: None


def test_the_catalog_names_a_missing_password_as_not_configured(monkeypatch):
    from iagent.defs import dynamic_factory as df
    said = _Said()
    monkeypatch.setattr(df, "get_dagster_logger", lambda: said)
    monkeypatch.delenv("BPMN_POSTGRES_PASSWORD", raising=False)
    assert df.fetch_active_bpmn_models() == []
    assert len(said.lines) == 1, said.lines
    assert "not configured" in said.lines[0] and "BPMN_POSTGRES_PASSWORD" in said.lines[0]
    assert "unreachable" not in said.lines[0]


def test_control_the_catalog_names_a_database_error_as_unreachable(monkeypatch):
    from iagent.defs import dynamic_factory as df
    said = _Said()
    monkeypatch.setattr(df, "get_dagster_logger", lambda: said)
    monkeypatch.setenv("BPMN_POSTGRES_PASSWORD", "unit-test")

    def refuse(**_k):
        raise df.psycopg2.OperationalError("connection refused")

    monkeypatch.setattr(df.psycopg2, "connect", refuse)
    assert df.fetch_active_bpmn_models() == []
    assert len(said.lines) == 1, said.lines
    assert "Postgres unreachable" in said.lines[0] and "not configured" not in said.lines[0]
