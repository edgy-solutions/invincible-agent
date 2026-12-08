"""The embedding model is pinned to a named version, never `latest` (ordered 2026-12-07).

An untagged Ollama name resolves to `:latest` on the server, which can move under us. This guard
fails if DEFAULT_EMBED_MODEL, or any tracked helm values file's LLM_EMBED_MODEL, names an embedding
model with no tag or with the tag `latest`.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from agent_fleet.utils.embed import DEFAULT_EMBED_MODEL

ROOT = Path(__file__).resolve().parents[1]
VALUES_GLOB = "helm/invincible-agent/values*.yaml"
# The rehearsal file is a frozen record of a past rehearsal and was not changed by the pin order;
# it still names the untagged model. Exempt by name, so a NEW values file is scanned by default.
EXEMPT = {"helm/invincible-agent/values-sandbox-litellm-rehearsal.yaml"}
_LINE = re.compile(r"^\s*LLM_EMBED_MODEL:\s*[\"']?([^\"'\s#]+)[\"']?\s*(?:#.*)?$")


def pin_problem(name: str) -> str | None:
    """Why `name` is not a pinned model name, or None if it is."""
    # A tag is the part after the last ':' of the last path segment (a registry host may hold ':').
    last = name.rsplit("/", 1)[-1]
    if ":" not in last:
        return f"{name!r} has no tag"
    tag = last.rsplit(":", 1)[1]
    if not tag or tag.lower() == "latest":
        return f"{name!r} has the tag {tag!r}"
    return None


def _tracked_values_files() -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--", VALUES_GLOB],
        capture_output=True, text=True, check=True,
    ).stdout.split()
    return [f for f in out if not f.endswith(".secret.yaml") and f not in EXEMPT]


def test_default_embed_model_is_pinned():
    assert pin_problem(DEFAULT_EMBED_MODEL) is None, pin_problem(DEFAULT_EMBED_MODEL)


def test_tracked_values_files_exist_to_scan():
    assert "helm/invincible-agent/values.yaml" in _tracked_values_files()


def test_every_tracked_values_llm_embed_model_is_pinned():
    seen, bad = 0, []
    for rel in _tracked_values_files():
        for lineno, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
            m = _LINE.match(line)
            if m:
                seen += 1
                problem = pin_problem(m.group(1))
                if problem:
                    bad.append(f"{rel}:{lineno}: {problem}")
    assert seen >= 1, "no LLM_EMBED_MODEL line found in any tracked values file: the scan is blind"
    assert not bad, "unpinned embedding model:\n" + "\n".join(bad)


def _model_lists(node):
    """Every `model_list` sequence anywhere under `node` (the chart's LiteLLM config). The chart
    carries that config as a YAML block STRING (`litellm.config: |`), so a string that holds a
    `model_list:` key is parsed and walked too."""
    if isinstance(node, str) and "model_list:" in node:
        import yaml

        yield from _model_lists(yaml.safe_load(node))
    elif isinstance(node, dict):
        for k, v in node.items():
            if k == "model_list" and isinstance(v, list):
                yield v
            else:
                yield from _model_lists(v)
    elif isinstance(node, list):
        for v in node:
            yield from _model_lists(v)


def _chart_embed_entries() -> list[dict]:
    yaml = pytest.importorskip("yaml")
    values = yaml.safe_load((ROOT / "helm/invincible-agent/values.yaml").read_text(encoding="utf-8"))
    return [e for ml in _model_lists(values) for e in ml
            if isinstance(e, dict) and "nomic-embed" in str((e.get("litellm_params") or {}).get("model", ""))]


def test_the_chart_litellm_serves_the_default_name_from_a_pinned_backend():
    """With the chart's LiteLLM on, a request for DEFAULT_EMBED_MODEL must match a model_list alias
    (gov's #717 finding 1), and every embed backend the chart routes to is pinned (finding 2)."""
    entries = _chart_embed_entries()
    assert entries, "no embedding entry in the chart's LiteLLM model_list: the check is blind"
    names = [e.get("model_name") for e in entries]
    assert DEFAULT_EMBED_MODEL in names, (
        f"LiteLLM has no alias {DEFAULT_EMBED_MODEL!r} (has {names}): every embed would fail")
    bad = [p for p in (pin_problem(e["litellm_params"]["model"]) for e in entries) if p]
    assert not bad, "unpinned LiteLLM embed backend:\n" + "\n".join(bad)


@pytest.mark.parametrize("name", ["nomic-embed-text", "nomic-embed-text:latest", "x/y:LATEST", "m:"])
def test_the_checker_refuses_unpinned_names(name):
    assert pin_problem(name) is not None


@pytest.mark.parametrize("name", ["nomic-embed-text:v1.5", "reg:5000/ns/m:v2"])
def test_the_checker_accepts_pinned_names(name):
    assert pin_problem(name) is None
