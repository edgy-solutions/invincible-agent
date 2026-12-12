"""A DELIVERED CONTRACT DIRECTORY REPLACES THE IMAGE'S; ONLY AN UNSET VARIABLE READS THE IMAGE'S.

WHY THIS EXISTS. Lane 1's answer of 2026-12-02 (replace, no fallback): `DATASET_CONTRACT_DIR` unset reads
the image's `contracts/`; set and naming a directory with contracts reads that one; set and naming a
missing directory, or one holding no `*.yaml`, REFUSES. Otherwise a deployment that declared its
contracts but whose repo lacks the folder would serve the sample contract without a word.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir . -o addopts="" -q tests/test_a_delivered_contract_dir_replaces_the_images.py
"""
from __future__ import annotations

import logging

import pytest

from agent_fleet.utils import dataset_contracts as dc


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("DATASET_CONTRACT_DIR", raising=False)


def test_unset_reads_the_images_dir():
    assert dc.contract_dir() == dc._default_dir()
    assert list(dc._default_dir().glob("*.yaml")), "positive control: the image's directory holds contracts"


def test_set_and_full_reads_it(monkeypatch, tmp_path, caplog):
    (tmp_path / "ev_fixture.yaml").write_text(
        (dc._default_dir() / "ev_fixture.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path))
    with caplog.at_level(logging.DEBUG, logger=dc.__name__):
        assert dc.contract_dir() == tmp_path
        assert dc.load_contract("ev_fixture").contract_id == "ev_fixture"
    assert caplog.records == [], "no log line: there is no fallback to announce"


def test_set_and_missing_refuses_and_names_it(monkeypatch, tmp_path):
    gone = tmp_path / "contracts"
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(gone))
    with pytest.raises(ValueError, match="no fallback") as e:
        dc.contract_dir()
    assert "DATASET_CONTRACT_DIR" in str(e.value) and str(gone) in str(e.value)
    with pytest.raises(ValueError, match="no fallback"):
        dc.load_contract("ev_fixture")


def test_set_and_empty_refuses_and_names_it(monkeypatch, tmp_path):
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(tmp_path))
    (tmp_path / "notes.txt").write_text("not a contract", encoding="utf-8")
    assert not list(tmp_path.glob("*.yaml")), "positive control: no *.yaml"
    with pytest.raises(ValueError, match="no fallback") as e:
        dc.contract_dir()
    assert "DATASET_CONTRACT_DIR" in str(e.value) and str(tmp_path) in str(e.value)
    assert list(dc._default_dir().glob("*.yaml")), "the image's directory holds contracts: a fallback would find one"
