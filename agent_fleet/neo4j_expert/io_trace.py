"""Engine E model-call I/O trace: masked, in-pod JSON-lines file, default OFF.

Nothing here goes to Langfuse, OTel or any network sink (perf ruling 2026-11-15).
Enable with ENGINE_E_IO_TRACE=1; the file path is ENGINE_E_IO_TRACE_PATH.
"""
from __future__ import annotations

import functools
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timezone

log = logging.getLogger(__name__)

_LOCK = threading.Lock()
_MAX_BYTES = 20 * 1024 * 1024
misses = 0
_LABEL_SINK = None
_PERSONAS = frozenset()
_LABEL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")

_KEYS = "api[-_]?key|x-api-key|authorization|password|passwd|secret|token|client[-_]?secret"
_RULES = [
    (re.compile(r"(?:pk|sk)-lf-[\w-]+"), "<key>"),
    (re.compile(r"Bearer\s+\S+", re.I), "Bearer <key>"),
    (re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]*"), "<key>"),
    (re.compile(r"sk-[A-Za-z0-9_-]{16,}"), "<key>"),
    # key=value / key: value, also JSON form ("api_key": "abc"); value ends at whitespace, quote or comma
    (re.compile(r"""((?:%s)["']?\s*[:=]\s*["']?)[^\s"',]+""" % _KEYS, re.I), r"\1<key>"),
    (re.compile(r"""[a-zA-Z][a-zA-Z0-9+.-]*://[^\s"'<>]+"""), "<url>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<addr>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d{1,5})?\b"), "<ip>"),
    (re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])"), "<ip>"),
]


def enabled() -> bool:
    return os.environ.get("ENGINE_E_IO_TRACE") == "1"


def trace_path() -> str:
    return os.environ.get("ENGINE_E_IO_TRACE_PATH") or "/tmp/engine-e-io/trace.jsonl"


def mask(text) -> str:
    out = text if isinstance(text, str) else str(text)
    for pat, rep in _RULES:
        out = pat.sub(rep, out)
    return out


def _mask_meta(value):
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {k: _mask_meta(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask_meta(v) for v in value]
    return value


def set_label_sink(fn, *, personas) -> None:
    global _LABEL_SINK, _PERSONAS
    _LABEL_SINK = fn
    _PERSONAS = frozenset(personas)


def labels(*, line_id, call, persona, m_in, m_out, step=None) -> dict:
    out = {
        "io_trace_line": line_id,
        "io_trace_call": call if isinstance(call, str) and _LABEL_RE.match(call) else "OTHER",
        "io_trace_persona": persona if isinstance(persona, str) and persona in _PERSONAS else "OTHER",
        "io_trace_input_chars": len(m_in),
        "io_trace_output_chars": len(m_out),
    }
    if isinstance(step, int) and not isinstance(step, bool):
        out["io_trace_step"] = step
    return out


def record(call, *, persona, model_input, model_output, meta=None) -> None:
    global misses
    if not enabled():
        return
    try:
        m_in = mask(model_input)
        m_out = mask(model_output)
        line_id = uuid.uuid4().hex[:12]
        line = json.dumps({
            "line": line_id,
            "ts": datetime.now(timezone.utc).isoformat(),
            "engine": "E",
            "call": call,
            "persona": persona,
            "input": m_in,
            "output": m_out,
            "input_chars": len(m_in),
            "output_chars": len(m_out),
            "meta": _mask_meta(meta or {}),
        }, default=str)
        path = trace_path()
        with _LOCK:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            try:
                if os.path.getsize(path) > _MAX_BYTES:
                    os.replace(path, path + ".1")
            except FileNotFoundError:
                pass
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception as exc:  # noqa: BLE001
        misses += 1
        try:
            log.warning("engine E io trace failed: %s", type(exc).__name__)
        except Exception:  # noqa: BLE001
            pass
        return
    sink = _LABEL_SINK
    if sink is None:
        return
    try:
        step = (meta or {}).get("step") if isinstance(meta, dict) else None
        sink(labels(line_id=line_id, call=call, persona=persona, m_in=m_in, m_out=m_out, step=step))
    except Exception as exc:  # noqa: BLE001
        misses += 1
        try:
            log.warning("engine E io trace failed: %s", type(exc).__name__)
        except Exception:  # noqa: BLE001
            pass


def _render_messages(messages) -> str:
    parts = []
    try:
        for msg in messages or []:
            if isinstance(msg, dict):
                role, content = msg.get("role"), msg.get("content")
            else:
                role, content = getattr(msg, "role", None), getattr(msg, "content", None)
            role = getattr(role, "value", role)
            if isinstance(content, list):
                content = "".join(
                    str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in content
                )
            parts.append(f"{role}: {'' if content is None else content}")
    except Exception:  # noqa: BLE001
        return ""
    return "\n".join(parts)


def _content(res) -> str:
    c = getattr(res, "content", None)
    return "" if c is None else str(c)


def wrap_model(model, *, persona):
    if not enabled():
        return model
    state = {"n": 0}

    def _messages(a, k):
        return a[0] if a else k.get("messages")

    def _wrap(orig, stream):
        if getattr(orig, "_ia_io_traced", False):
            return orig

        if not stream:
            @functools.wraps(orig)
            def wrapper(*a, **k):
                res = orig(*a, **k)
                state["n"] += 1
                record("execution", persona=persona,
                       model_input=_render_messages(_messages(a, k)),
                       model_output=_content(res), meta={"step": state["n"]})
                return res
        else:
            @functools.wraps(orig)
            def wrapper(*a, **k):
                chunks = []
                try:
                    for item in orig(*a, **k):
                        chunks.append(_content(item))
                        yield item
                finally:
                    state["n"] += 1
                    record("execution", persona=persona,
                           model_input=_render_messages(_messages(a, k)),
                           model_output="".join(chunks), meta={"step": state["n"]})
        wrapper._ia_io_traced = True
        return wrapper

    try:
        if callable(getattr(model, "generate", None)):
            model.generate = _wrap(model.generate, False)
        if callable(getattr(model, "generate_stream", None)):
            model.generate_stream = _wrap(model.generate_stream, True)
    except Exception as exc:  # noqa: BLE001
        global misses
        misses += 1
        log.warning("engine E io trace wrap failed: %s", type(exc).__name__)
    return model
