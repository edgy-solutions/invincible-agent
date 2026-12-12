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
    from tests.routing.test_the_projector_reads_what_the_writer_writes import _read_artifact_props
    assert {"accepted_at", "rerun_of"} <= _read_artifact_props()


class _PgErr(Exception):
    def __init__(self, pgcode):
        super().__init__("boom")
        self.pgcode = pgcode


def _loop(rows, raises):
    """An ApplyLoop whose poll yields `rows` and whose `_apply_one` raises per `raises`."""
    from iagent.projector.apply_loop import ApplyLoop

    loop = ApplyLoop.__new__(ApplyLoop)
    log = {"applied": [], "skipped": [], "advanced": []}
    loop._resync_cursor_from_postgres = lambda: None
    loop._poll_neo4j = lambda: rows

    def _one(art):
        if art["id"] in raises:
            raise raises[art["id"]]
        log["applied"].append(art["id"])
    loop._apply_one = _one
    loop._record_skip = lambda **kw: log["skipped"].append(kw["artifact_id"])
    loop._advance_cursor = lambda wm: log["advanced"].append(wm)
    return loop, log


_ROWS = [{"id": "r1", "watermark": 1, "question_text": "SECRET-Q"},
         {"id": "r2", "watermark": 2, "question_text": "SECRET-Q2"},
         {"id": "r3", "watermark": 3}]


def test_an_undefined_column_holds_the_cursor_and_stops_the_batch(caplog):
    loop, log = _loop(_ROWS, {"r2": _PgErr("42703")})
    with caplog.at_level("WARNING"):
        n = loop.apply_once()
    assert n == 1 and log["applied"] == ["r1"]
    assert log["skipped"] == [] and log["advanced"] == []
    msgs = [r.getMessage() for r in caplog.records]
    assert len(msgs) == 1 and "r2" in msgs[0] and "2" in msgs[0] and "behind" in msgs[0]
    assert "SECRET" not in msgs[0] and "boom" not in msgs[0]


def test_an_undefined_column_wrapped_in_another_error_still_holds():
    try:
        try:
            raise _PgErr("42703")
        except _PgErr as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as wrapped:
        err = wrapped
    loop, log = _loop(_ROWS, {"r1": err})
    assert loop.apply_once() == 0
    assert log["skipped"] == [] and log["advanced"] == [] and log["applied"] == []


@pytest.mark.parametrize("err", [ValueError("x"), _PgErr("23505")])
def test_any_other_error_is_still_skipped_and_advanced(err):
    loop, log = _loop(_ROWS, {"r2": err})
    assert loop.apply_once() == 2
    assert log["applied"] == ["r1", "r3"]
    assert log["skipped"] == ["r2"] and log["advanced"] == [2]


# 4a. the hold against a modelled Postgres: aborted transactions, per-row commits -------------

class _FakePg:
    """Postgres as the loop sees it. `_apply_one` opens a FRESH connection per row and uses
    `with conn:`, which psycopg2 rolls back on an exception. A 42703 aborts the transaction:
    any later statement on a connection that was not rolled back raises 25P02, not 42703.
    `reuse`/`rollback_on_exit` exist so a mutant can break exactly that."""

    def __init__(self, column_missing=True, reuse=False, rollback_on_exit=True):
        self.column_missing = column_missing
        self.rows, self.skips, self.cursor = [], [], 0
        self.rollback_on_exit = rollback_on_exit
        self._shared = _FakeConn(self) if reuse else None

    def connect(self):
        return self._shared or _FakeConn(self)


class _FakeConn:
    def __init__(self, db):
        self.db, self.aborted, self.pending = db, False, []

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        if et is not None and self.db.rollback_on_exit:
            self.pending, self.aborted = [], False
        elif et is None:
            self.commit()
        return False

    def cursor(self):
        return _FakeCur(self)

    def commit(self):
        for kind, val in self.pending:
            if kind == "row":
                self.db.rows.append(val)
            elif kind == "skip":
                self.db.skips.append(val)
            else:
                self.db.cursor = max(self.db.cursor, val)
        self.pending = []


class _FakeCur:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        c = self.conn
        if c.aborted:
            raise _PgErr("25P02")
        if "answer_artifact_projection" in sql and c.db.column_missing:
            c.aborted = True
            raise _PgErr("42703")
        if "projector_skip_log" in sql:
            c.pending.append(("skip", params["artifact_id"]))
        elif "projector_cursor" in sql:
            c.pending.append(("cursor", params["watermark"]))
        else:
            c.pending.append(("row", params["id"]))


def _real_loop(rows, db):
    from iagent.projector.apply_loop import ApplyLoop

    loop = ApplyLoop.__new__(ApplyLoop)
    loop._pg_connect = db.connect
    loop._last_applied_watermark = 0
    loop._last_apply_at_ms = 0
    loop._apply_count = 0
    loop._resync_cursor_from_postgres = lambda: None
    loop._poll_neo4j = lambda: [r for r in rows if r["watermark"] > db.cursor]
    return loop


def _rows(*ids):
    return [_art(id=i, watermark=n) for n, i in enumerate(ids, 1)]


def test_after_a_hold_the_next_poll_applies_the_held_answer_and_advances():
    db = _FakePg(column_missing=True)
    loop = _real_loop(_rows("h1"), db)
    assert loop.apply_once() == 0
    assert db.skips == [] and db.cursor == 0 and db.rows == []
    db.column_missing = False  # db-init has run
    assert loop.apply_once() == 1
    assert db.rows == ["h1"] and db.cursor == 1 and db.skips == []


def test_a_batch_of_good_then_held_keeps_the_good_row_once_and_the_cursor_behind_the_held():
    db = _FakePg(column_missing=False)
    loop = _real_loop(_rows("g1", "h2", "g3"), db)
    real = db.connect

    def _connect():
        db.column_missing = len(db.rows) >= 1  # the column "vanishes" for the second row
        return real()
    loop._pg_connect = _connect
    assert loop.apply_once() == 1
    assert db.rows == ["g1"] and db.cursor == 1 and db.skips == []


# 4b. the read statement ---------------------------------------------------------------------

@pytest.mark.parametrize("x", ["rerun_of", "accepted_at", "outcome", "rerun_cause"])
def test_the_return_reads_the_four_fields(x):
    from iagent.artifact_reads import _RETURN
    assert re.search(rf"\ba\.{x}\s+AS\s+{x}\b", _RETURN)


def test_both_statements_carry_the_return():
    from iagent import artifact_reads as ar
    # rstrip: ARTIFACT_BY_ID appends to the stripped _RETURN, so the raw string is not in it
    r = ar._RETURN.rstrip()
    assert r in ar.ARTIFACT_BY_ID_CYPHER
    assert r in ar.ARTIFACTS_VISIBLE_CYPHER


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
