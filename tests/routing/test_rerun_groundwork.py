"""Step 2, slice 1: the re-run setting (off), the two projection columns, the body's two keys.

Nothing writes a re-run yet; these seal the groundwork so that every answer today is a non-re-run.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "src"))

_CHART = _REPO / "helm" / "invincible-agent"
_SQL = _REPO / "sql" / "create_answer_artifact_projection.sql"
_VAR = "IAGENT_RERUN_ENABLED"
_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


# 1. the setting ---------------------------------------------------------------------------

def _bff_env(*args: str) -> list:
    r = subprocess.run(["helm", "template", "t", str(_CHART), *args],
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, f"helm template failed:\n{r.stderr[-1500:]}"
    deps = [d for d in yaml.safe_load_all(r.stdout)
            if d and d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-cortex-bff")]
    assert len(deps) == 1
    return [e.get("value") for c in deps[0]["spec"]["template"]["spec"]["containers"]
            for e in (c.get("env") or []) if e["name"] == _VAR]


@_helm
def test_the_chart_renders_rerun_off_by_default():
    assert _bff_env() == ["false"]


@_helm
def test_the_chart_renders_rerun_on_when_set():
    assert _bff_env("--set", "cortexBff.rerun.enabled=true") == ["true"]


# 2. _rerun_enabled ------------------------------------------------------------------------

@pytest.mark.parametrize("v", ["1", "true", "TRUE", " yes ", "on"])
def test_rerun_enabled_true_values(monkeypatch, v):
    import iagent.gateway as gw
    monkeypatch.setenv(_VAR, v)
    assert gw._rerun_enabled() is True


@pytest.mark.parametrize("v", ["", "0", "false", "off", "enabled"])
def test_rerun_enabled_false_values(monkeypatch, v):
    import iagent.gateway as gw
    monkeypatch.setenv(_VAR, v)
    assert gw._rerun_enabled() is False


def test_rerun_enabled_unset_and_reads_at_call_time(monkeypatch):
    import iagent.gateway as gw
    monkeypatch.delenv(_VAR, raising=False)
    assert gw._rerun_enabled() is False
    monkeypatch.setenv(_VAR, "true")
    assert gw._rerun_enabled() is True
    monkeypatch.setenv(_VAR, "false")
    assert gw._rerun_enabled() is False


# 3. the SQL -------------------------------------------------------------------------------

def test_the_sql_adds_both_columns_and_the_partial_index():
    sql = re.sub(r"\s+", " ", _SQL.read_text(encoding="utf-8"))
    assert "ADD COLUMN IF NOT EXISTS accepted_at BIGINT;" in sql
    assert "ADD COLUMN IF NOT EXISTS rerun_of TEXT;" in sql
    assert ("CREATE INDEX IF NOT EXISTS idx_aap_rerun_of ON answer_artifact_projection "
            "(rerun_of) WHERE rerun_of IS NOT NULL;") in sql
    chart = _CHART / "files" / "sql" / "create_answer_artifact_projection.sql"
    assert chart.read_bytes() == _SQL.read_bytes()


# 4. apply_loop ----------------------------------------------------------------------------

def _apply(art):
    from iagent.projector.apply_loop import ApplyLoop

    calls: list = []

    class _C:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return _Cu()

        def commit(self):
            pass

    class _Cu(_C):
        def execute(self, sql, params=None):
            calls.append((sql, params))

    loop = ApplyLoop.__new__(ApplyLoop)
    loop._pg_connect = lambda: _C()
    loop._last_applied_watermark = 0
    loop._apply_count = 0
    loop._apply_one(art)
    return calls[0]


def _art(**over):
    base = {"id": "a1", "watermark": 5, "valid_as_of": 1, "status": "complete",
            "durability_status": "durable", "message_id": "m", "question_text": "q",
            "created_at": 1, "updated_at": 2}
    base.update(over)
    return base


def test_apply_loop_carries_both_columns():
    sql, params = _apply(_art(rerun_of="a0", accepted_at=1788908472999))
    assert params["rerun_of"] == "a0" and params["accepted_at"] == 1788908472999
    head, _, tail = sql.partition("ON CONFLICT")
    cols, _, vals = head.partition("VALUES")
    for n in ("accepted_at", "rerun_of"):
        assert n in cols and f"%({n})s" in vals and f"{n} = EXCLUDED.{n}" in tail


def test_apply_loop_gives_none_without_them():
    _, params = _apply(_art())
    assert params["rerun_of"] is None and params["accepted_at"] is None


def test_apply_loop_reads_both_off_the_node():
    src = (_REPO / "src" / "iagent" / "projector" / "apply_loop.py").read_text(encoding="utf-8")
    assert ".accepted_at" in src and ".rerun_of" in src


# 5. the writer ----------------------------------------------------------------------------

class _Tx:
    def __init__(self):
        self.calls = []

    def run(self, cypher, **params):
        self.calls.append((cypher, params))

        class _O:
            def single(_s):
                return {"watermark": 1}

            def __iter__(_s):
                return iter(())
        return _O()


def _bundle(**kw):
    import iagent.answer_artifact_writer as aaw
    return aaw.AnswerArtifactBundle(
        id="A-9", question_text="q", message_id="m", valid_as_of=1, status="complete",
        produced_by={}, produced_for={}, resolved_intent={}, routing=None, **kw)


_KEYS = ("rerun_of", "accepted_at", "outcome", "rerun_cause")


def _written(tx):
    out = {}
    for c, p in tx.calls:
        for k in _KEYS:
            if f"SET a.{k} = ${k}" in c:
                out[k] = p[k]
    return out


def test_the_writer_sets_the_four_properties_when_given():
    import iagent.answer_artifact_writer as aaw
    tx = _Tx()
    aaw.AnswerArtifactWriter._tx_merge(
        tx, _bundle(rerun_of="a0", accepted_at=7, outcome="applied", rerun_cause="c"), "durable")
    assert _written(tx) == {"rerun_of": "a0", "accepted_at": 7, "outcome": "applied", "rerun_cause": "c"}


def test_the_writer_sets_none_of_the_four_when_absent():
    import iagent.answer_artifact_writer as aaw
    tx = _Tx()
    aaw.AnswerArtifactWriter._tx_merge(tx, _bundle(), "durable")
    assert _written(tx) == {}
    for c, p in tx.calls:
        assert not any(k in c for k in _KEYS)
        assert not any(k in p for k in _KEYS)


# 6. the body ------------------------------------------------------------------------------

async def _body(monkeypatch, **extra):
    import iagent.gateway as gw

    async def _rec(_id, _user):
        return {"id": "a2", "rendered_output": None, "routing_inline": None,
                "resolved_intent": None, **extra}
    monkeypatch.setattr(gw, "_entitled_artifact_rec", _rec)
    return await gw.get_answer_body("a2", object())


@pytest.mark.asyncio
async def test_the_body_serves_rerun_of_and_outcome(monkeypatch):
    b = await _body(monkeypatch, rerun_of="a1", outcome="applied")
    assert b["rerun_of"] == "a1" and b["outcome"] == "applied"


@pytest.mark.asyncio
async def test_the_body_keys_are_present_and_none_on_a_non_rerun(monkeypatch):
    b = await _body(monkeypatch)
    assert "rerun_of" in b and "outcome" in b
    assert b["rerun_of"] is None and b["outcome"] is None
    assert set(b) == {"id", "rendered_output", "routing", "resolved_intent", "rerun_of", "outcome"}
    assert b["id"] == "a2" and b["resolved_intent"] == {}
