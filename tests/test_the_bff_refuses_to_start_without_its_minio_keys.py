"""The BFF takes its document store's key pair from configuration, and refuses to start without it.

Architect, 2026-11-28: "Remove the retired MinIO pair from `src/iagent/gateway.py` ... A credential
literal in source is the same defect saf is removing from the chart. Take the value from
configuration and refuse to start without it."

Run: uv run pytest tests/test_the_bff_refuses_to_start_without_its_minio_keys.py -q
"""
from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

from iagent import gateway as gw

_NAMES = ("MINIO_ACCESS_KEY", "MINIO_SECRET_KEY")
_SRC = Path(gw.__file__).read_text(encoding="utf-8")


class _PastTheCheck(Exception):
    pass


def _start(monkeypatch, values):
    async def boom():
        raise _PastTheCheck()

    monkeypatch.setattr(gw, "init_db", boom)
    for name, value in zip(_NAMES, values):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    async def go():
        async with gw.lifespan(gw.app):
            pass

    asyncio.run(go())


@pytest.mark.parametrize("values,missing", [
    ((None, None), "MINIO_ACCESS_KEY and MINIO_SECRET_KEY"),
    (("", ""), "MINIO_ACCESS_KEY and MINIO_SECRET_KEY"),
    (("set-access", None), "MINIO_SECRET_KEY"), (("set-access", "  "), "MINIO_SECRET_KEY"),
    ((None, "set-secret"), "MINIO_ACCESS_KEY"), (("", "set-secret"), "MINIO_ACCESS_KEY")])
def test_a_start_without_both_is_refused_by_name(monkeypatch, values, missing):
    with pytest.raises(RuntimeError) as caught:
        _start(monkeypatch, values)
    text = str(caught.value)
    assert text.startswith(f"{missing} must be set")
    assert "set-access" not in text and "set-secret" not in text


def test_control_a_start_with_both_goes_on(monkeypatch):
    with pytest.raises(_PastTheCheck):
        _start(monkeypatch, ("set-access", "set-secret"))


@pytest.mark.parametrize("name", _NAMES)
def test_the_gateway_holds_no_default_for_either_key(name):
    reads = [n for n in ast.walk(ast.parse(_SRC))
             if isinstance(n, ast.Call) and ast.unparse(n.func) == "os.getenv"
             and ast.unparse(n.args[0]) == repr(name)]
    assert [ast.literal_eval(n.args[1]) for n in reads] == [""]
