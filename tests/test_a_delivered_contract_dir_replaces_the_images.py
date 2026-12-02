"""A DELIVERED CONTRACT DIRECTORY REPLACES THE IMAGE'S; ONLY AN ABSENT ONE FALLS BACK.

WHY THIS EXISTS. The chart's optional `contracts` overlay row always sets `DATASET_CONTRACT_DIR`, delivered
or not (`policyOverlayEnv`). A repo that carried no `contracts/` would leave the variable naming a
directory that is not there, and every contract would "have no file". `contract_dir()` reads the image's
directory then, and logs ONE info line. An existing directory, empty included, is a delivery. This is the
"replace" reading, pending Lane 1's answer to "replace or beside".

Run: uv run --no-sync pytest -c pyproject.toml --rootdir . -o addopts="" -q tests/test_a_delivered_contract_dir_replaces_the_images.py
"""
from __future__ import annotations

import logging

import pytest

from agent_fleet.utils import dataset_contracts as dc


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("DATASET_CONTRACT_DIR", raising=False)
    monkeypatch.setattr(dc, "_fallback_logged", False)


def test_unset_reads_the_images_dir():
    assert dc.contract_dir() == dc._default_dir()


def test_set_and_existing_reads_it(monkeypatch, tmp_path):
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path))
    assert dc.contract_dir() == tmp_path


def test_set_and_absent_reads_the_images_and_logs_once(monkeypatch, tmp_path, caplog):
    gone = tmp_path / "contracts"
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(gone))
    with caplog.at_level(logging.DEBUG, logger=dc.__name__):
        assert dc.contract_dir() == dc._default_dir()
        assert dc.contract_dir() == dc._default_dir()
        assert dc.contract_dir() == dc._default_dir()
    assert [r.levelno for r in caplog.records] == [logging.INFO], "one info line, once per process, nothing else"
    msg = caplog.records[0].getMessage()
    assert str(gone) in msg and str(dc._default_dir()) in msg, "the line names both paths"


def test_set_and_existing_but_empty_is_a_delivery_with_no_fallback(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path))
    with caplog.at_level(logging.DEBUG, logger=dc.__name__):
        assert dc.contract_dir() == tmp_path
    assert caplog.records == []
    assert not list(tmp_path.glob("*.yaml")), "positive control: the directory really is empty"
    # the image's directory does hold contracts, so a fallback would have found one
    assert list(dc._default_dir().glob("*.yaml"))


def test_an_empty_delivered_dir_leaves_a_contract_with_no_file(monkeypatch, tmp_path):
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="has no file"):
        dc.load_contract("ev_fixture")
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path / "absent"))
    assert dc.load_contract("ev_fixture").contract_id == "ev_fixture"
