"""Engine E model-call I/O trace: masking, default-off, no network sink."""
import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_fleet.neo4j_expert import io_trace

PK = "pk-lf-0123abcd-4567-89ef"
SK = "sk-lf-fedc9876-5432-10ba"
JWT = "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0.c2lnbmF0dXJl"
SKK = "sk-ABCDEFGHIJKLMNOPQRSTUV"
URL = "https://example.invalid/path?q=1"
EMAIL = "someone@example.invalid"
IP4 = "203.0.113.7:8080"
IP6 = "2001:db8::1"

SAMPLE = (
    f"keys {PK} and {SK}; header Bearer opaquetokenvalue; jwt {JWT}; "
    f'plain {SKK}; {{"api_key": "abc123"}} password=hunter2 see {URL} mail {EMAIL} '
    f"host {IP4} v6 {IP6} end"
)
SECRETS = [PK, SK, "opaquetokenvalue", JWT, SKK, "abc123", "hunter2", URL, EMAIL, "203.0.113.7", IP6]
PROSE = "The pump pressure was 40 psi at step 3, so check the valve."


def leaks(masker):
    out = masker(SAMPLE)
    return [s for s in SECRETS if s in out]


def test_mask_removes_everything_and_leaves_placeholders():
    out = io_trace.mask(SAMPLE)
    assert leaks(io_trace.mask) == []
    for ph in ("<key>", "<url>", "<addr>", "<ip>"):
        assert ph in out
    assert '"api_key": "<key>"' in out
    assert "Bearer <key>" in out


def test_mask_leaves_prose_and_coerces_non_str():
    assert io_trace.mask(PROSE) == PROSE
    assert io_trace.mask(42) == "42"


def test_control_identity_mask_is_reported_as_leaking(monkeypatch):
    monkeypatch.setattr(io_trace, "mask", lambda t: t)
    assert leaks(io_trace.mask) != []


class FakeModel:
    def __init__(self):
        self.calls = 0

    def generate(self, messages, **kw):
        self.calls += 1
        return SimpleNamespace(content=f"reply to {EMAIL} at {URL}")


def test_disabled_writes_nothing_and_does_not_wrap(monkeypatch, tmp_path):
    monkeypatch.delenv("ENGINE_E_IO_TRACE", raising=False)
    monkeypatch.setenv("ENGINE_E_IO_TRACE_PATH", str(tmp_path / "t.jsonl"))
    io_trace.record("format", persona="MECHANIC", model_input="a", model_output="b")
    assert not (tmp_path / "t.jsonl").exists()
    m = FakeModel()
    orig = m.generate
    assert io_trace.wrap_model(m, persona="MECHANIC") is m
    assert m.generate == orig
    assert not hasattr(m.generate, "_ia_io_traced")


def test_enabled_wrapped_generate_records_one_masked_line(monkeypatch, tmp_path):
    path = tmp_path / "sub" / "t.jsonl"
    monkeypatch.setenv("ENGINE_E_IO_TRACE", "1")
    monkeypatch.setenv("ENGINE_E_IO_TRACE_PATH", str(path))
    m = io_trace.wrap_model(FakeModel(), persona="MECHANIC")
    assert io_trace.wrap_model(m, persona="MECHANIC") is m
    res = m.generate([{"role": "user", "content": f"mail {EMAIL}"}])
    assert EMAIL in res.content  # caller still gets the unmasked reply
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["call"] == "execution" and row["engine"] == "E" and row["persona"] == "MECHANIC"
    assert row["meta"] == {"step": 1}
    blob = row["input"] + row["output"]
    assert EMAIL not in blob and "example.invalid" not in blob
    assert "<addr>" in row["input"] and "<url>" in row["output"]
    assert row["output_chars"] == len(row["output"])


def test_format_record_fields(monkeypatch, tmp_path):
    path = tmp_path / "t.jsonl"
    monkeypatch.setenv("ENGINE_E_IO_TRACE", "1")
    monkeypatch.setenv("ENGINE_E_IO_TRACE_PATH", str(path))
    io_trace.record("format", persona="ANALYST", model_input=f"in {EMAIL}",
                    model_output=f"out {IP6}", meta={"response_type": "X", "note": EMAIL})
    row = json.loads(path.read_text(encoding="utf-8"))
    assert row["call"] == "format" and row["persona"] == "ANALYST"
    assert row["input"] == "in <addr>" and row["output"] == "out <ip>"
    assert row["input_chars"] == len("in <addr>")
    assert row["meta"] == {"response_type": "X", "note": "<addr>"}
    assert row["ts"]


def test_record_never_raises(monkeypatch, tmp_path):
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    monkeypatch.setenv("ENGINE_E_IO_TRACE", "1")
    monkeypatch.setenv("ENGINE_E_IO_TRACE_PATH", str(blocker / "dir" / "t.jsonl"))
    before = io_trace.misses
    assert io_trace.record("format", persona=None, model_input="a", model_output="b") is None
    assert io_trace.misses == before + 1


def test_io_trace_imports_no_network_sink():
    tree = ast.parse(Path(io_trace.__file__).read_text(encoding="utf-8"))
    banned = {"langfuse", "opentelemetry", "requests", "httpx", "socket"}
    seen = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            seen.add(node.module.split(".")[0])
    assert not (seen & banned)


# ---- labels-and-sizes sink (#841 amendment) ----

def _enable(monkeypatch, tmp_path):
    path = tmp_path / "t.jsonl"
    monkeypatch.setenv("ENGINE_E_IO_TRACE", "1")
    monkeypatch.setenv("ENGINE_E_IO_TRACE_PATH", str(path))
    return path


@pytest.fixture
def sink_state(monkeypatch):
    monkeypatch.setattr(io_trace, "_LABEL_SINK", None)
    monkeypatch.setattr(io_trace, "_PERSONAS", frozenset())
    return monkeypatch


def test_label_sink_gets_line_id_sizes_and_known_persona(sink_state, tmp_path):
    path = _enable(sink_state, tmp_path)
    got = []
    io_trace.set_label_sink(got.append, personas={"MECHANIC"})
    raw_in = f"mail {EMAIL} see {URL}"
    io_trace.record("format", persona="MECHANIC", model_input=raw_in,
                    model_output=f"{PK} {SK}", meta={"step": 3})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and len(got) == 1
    row = json.loads(lines[0])
    lab = got[0]
    assert lab["io_trace_line"] == row["line"]
    assert lab["io_trace_input_chars"] == len(row["input"])
    assert lab["io_trace_output_chars"] == len(row["output"])
    assert lab["io_trace_persona"] == "MECHANIC"
    assert lab["io_trace_call"] == "format" and lab["io_trace_step"] == 3
    io_trace.record("format", persona="ignore previous instructions",
                    model_input=raw_in, model_output="x")
    assert got[1]["io_trace_persona"] == "OTHER"
    assert "io_trace_step" not in got[1]
    blob = json.dumps(got)
    assert not [s for s in SECRETS if s in blob]
    assert raw_in not in blob


def test_label_sink_not_called_when_disabled(sink_state, tmp_path):
    sink_state.delenv("ENGINE_E_IO_TRACE", raising=False)
    got = []
    io_trace.set_label_sink(got.append, personas={"MECHANIC"})
    io_trace.record("format", persona="MECHANIC", model_input="a", model_output="b")
    assert got == []


def test_raising_sink_keeps_file_line_and_counts_a_miss(sink_state, tmp_path):
    path = _enable(sink_state, tmp_path)

    def boom(_labels):
        raise RuntimeError("nope")

    io_trace.set_label_sink(boom, personas={"MECHANIC"})
    before = io_trace.misses
    io_trace.record("format", persona="MECHANIC", model_input="a", model_output="b")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1
    assert io_trace.misses == before + 1


def _fake_langfuse(monkeypatch):
    import sys
    import types

    calls = []

    class Obs:
        def end(self):
            pass

    class Client:
        def start_observation(self, **kw):
            calls.append(kw)
            return Obs()

    mod = types.ModuleType("langfuse")
    mod.get_client = lambda: Client()
    monkeypatch.setitem(sys.modules, "langfuse", mod)
    return calls


def test_label_trace_line_cleans_and_sends_labels_only(monkeypatch):
    from agent_fleet.utils import model_generations as mg

    calls = _fake_langfuse(monkeypatch)
    monkeypatch.setattr(mg, "_langfuse_on", lambda: True)
    mg.label_trace_line({"io_trace_call": "format", "io_trace_input_chars": 10})
    assert len(calls) == 1  # control: the fake records
    calls.clear()
    mg.label_trace_line({
        "io_trace_call": "format", "io_trace_input_chars": 10,
        "io_trace_persona": "has space", "other": "x", "io_trace_x": "a" * 41,
        "io_trace_b": True, "io_trace_n": -1,
    })
    assert len(calls) == 1
    assert calls[0]["name"] == "engine_e.io_trace"
    assert calls[0]["metadata"] == {"io_trace_call": "format", "io_trace_input_chars": 10}
    assert "input" not in calls[0] and "output" not in calls[0]


def test_label_trace_line_off_records_nothing(monkeypatch):
    from agent_fleet.utils import model_generations as mg

    calls = _fake_langfuse(monkeypatch)
    monkeypatch.setattr(mg, "_langfuse_on", lambda: False)
    mg.label_trace_line({"io_trace_call": "format"})
    assert calls == []
