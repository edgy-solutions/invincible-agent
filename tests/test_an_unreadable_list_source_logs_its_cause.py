"""A list source that can't be read serves the exception's TYPE and logs its TEXT and its CAUSE.

The type alone once named an export-profile error for what was a package missing from the image, and
nothing in the log said which. All five places that turn an exception into "unreadable" are driven here.
"""
from __future__ import annotations

import logging

import pytest

from src.iagent import menu_blocks

_TEXT = "the words only the log may carry"
_CAUSE = "No module named 'a_missing_package'"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    for k in (menu_blocks._OVERLAY_ENV, menu_blocks._MEASURE_OVERLAY_ENV, menu_blocks._MEASURE_SEED_ENV):
        monkeypatch.delenv(k, raising=False)
    menu_blocks.clear_cache()
    yield
    menu_blocks.clear_cache()


def _boom(*a, **k):
    try:
        raise ModuleNotFoundError(_CAUSE)
    except ModuleNotFoundError as exc:
        raise RuntimeError(_TEXT) from exc


def _errors(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == menu_blocks.__name__ and r.levelno == logging.ERROR]


def _assert_logged(caplog, source: str) -> None:
    mine = [r for r in _errors(caplog) if r.getMessage().startswith(f"{source} could not be read")]
    assert len(mine) == 1, [r.getMessage() for r in _errors(caplog)]
    assert "RuntimeError" in mine[0].getMessage() and _TEXT in mine[0].getMessage()
    assert mine[0].exc_info and _CAUSE in str(mine[0].exc_info[1].__cause__)


def test_the_askable_list_logs_both_of_its_sources(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(menu_blocks._MEASURE_OVERLAY_ENV, str(tmp_path))
    monkeypatch.setattr(menu_blocks, "_measure_rows", _boom)
    monkeypatch.setattr(menu_blocks, "_builtin_measures", _boom)
    got = menu_blocks.askable()
    assert got.invalid == [{"source": s, "reason": "unreadable: RuntimeError"}
                           for s in ("measure_verbs", "measure_builtins")]
    _assert_logged(caplog, "measure_verbs")
    _assert_logged(caplog, "measure_builtins")


def test_the_menu_logs_its_measure_source(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(menu_blocks._MEASURE_OVERLAY_ENV, str(tmp_path))
    monkeypatch.setattr(menu_blocks, "_measure_blocks", _boom)
    got = menu_blocks.compose()
    assert got.invalid == [{"source": "measure_verbs", "reason": "unreadable: RuntimeError"}]
    _assert_logged(caplog, "measure_verbs")


def test_a_menu_dir_that_is_missing_is_named_in_the_log(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(menu_blocks._OVERLAY_ENV, str(tmp_path / "nope"))
    assert menu_blocks.compose().composed is False
    (rec,) = _errors(caplog)
    assert "is not a directory" in rec.getMessage() and "nope" in rec.getMessage()


def test_a_menu_file_that_does_not_parse_is_named_in_the_log(monkeypatch, tmp_path, caplog):
    (tmp_path / "bad.yaml").write_text("declared_by: [unterminated\n", encoding="utf-8")
    monkeypatch.setenv(menu_blocks._OVERLAY_ENV, str(tmp_path))
    (bad,) = menu_blocks.compose().invalid
    assert bad["source"] == "bad" and bad["reason"].startswith("unreadable: ")
    assert "\n" not in bad["reason"] and "line" not in bad["reason"]
    (rec,) = _errors(caplog)
    assert "bad.yaml" in rec.getMessage() and "line" in rec.getMessage()


def test_a_readable_list_logs_no_error(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(menu_blocks._OVERLAY_ENV, str(tmp_path))
    assert menu_blocks.compose().composed is True
    assert menu_blocks.askable().composed is True
    assert _errors(caplog) == []
