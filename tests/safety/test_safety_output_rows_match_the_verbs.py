"""Every output class a safety verb names has an output row, and no safety row is orphaned.

The loader checks a row's own shape and that its file is named for its class. It cannot know which
classes the safety verbs output, so deleting a safety row file, or misspelling its `output:` and
its file name together, passes the loader. This seal derives the population from `VERBS`, never
from a typed list, and mirrors `tests/finance/test_output_rows.py` for the finance rows.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent_fleet.safety_agent import main as safety_main
from agent_fleet.utils import output_rows as orows

SHIPPED = Path(__file__).resolve().parents[2] / "policy" / "outputs"


def _verb_outputs() -> set[str]:
    return {v["output_uri"] for v in safety_main.VERBS if v["output_uri"].startswith(safety_main.SAFETY)}


def _safety_rows(directory: Path) -> set[str]:
    return {uri for uri in orows.load_output_rows(directory) if uri.startswith(safety_main.SAFETY)}


def test_the_safety_rows_are_exactly_the_classes_the_safety_verbs_output():
    assert _verb_outputs(), "no safety verb names an output class; the seal would pass vacuously"
    assert _safety_rows(SHIPPED) == _verb_outputs()


@pytest.mark.parametrize("uri", sorted(_verb_outputs()))
def test_removing_a_safety_row_file_leaves_exactly_that_class_without_a_row(uri, tmp_path):
    copy = tmp_path / "outputs"
    shutil.copytree(SHIPPED, copy)
    (copy / f"{uri.split('#')[1]}.yaml").unlink()
    assert _verb_outputs() - _safety_rows(copy) == {uri}
