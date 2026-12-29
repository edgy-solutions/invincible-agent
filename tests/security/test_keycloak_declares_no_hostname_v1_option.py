"""The chart declares no Keycloak hostname v1 option.

WHY. Keycloak 26 uses hostname v2. It does not read the v1 options. When one is set it logs
"Hostname v1 options [...] are still in use" and carries on, so a v1 entry looks like
configuration and does nothing. Back-channel behaviour is `KC_HOSTNAME_BACKCHANNEL_DYNAMIC` (v2).

WHAT THIS SEALS. No committed values file sets a v1 option under `keycloak.env`, and no
template names one as an env entry. The checked set is the WHOLE v1 set, not only the one
that was found:
  * MUTANTS: one per v1 key, each injected into the real sandbox values. The checker must refuse
    every one, so no key in the set is a name the checker cannot see.
  * CONTROL: the real values pass, they do declare a `keycloak.env` (so the seal has something to
    read), and the v2 keys in it are not refused.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest
import yaml

_CHART = Path(__file__).resolve().parents[2] / "helm" / "invincible-agent"

# Keycloak's hostname v1 options, as environment variables. v2 kept `hostname`, `hostname-admin`,
# `hostname-strict`, `hostname-backchannel-dynamic` and `hostname-debug`; these six it dropped.
HOSTNAME_V1 = (
    "KC_HOSTNAME_URL",
    "KC_HOSTNAME_ADMIN_URL",
    "KC_HOSTNAME_PATH",
    "KC_HOSTNAME_PORT",
    "KC_HOSTNAME_STRICT_BACKCHANNEL",
    "KC_HOSTNAME_STRICT_HTTPS",
)
_V2_SEEN_LIVE = ("KC_HOSTNAME", "KC_HOSTNAME_STRICT", "KC_HOSTNAME_BACKCHANNEL_DYNAMIC")


def _values_files() -> list[Path]:
    # Committed values files only. Secret and local overlays are gitignored and never read here.
    return sorted(
        p for p in _CHART.glob("values*.yaml")
        if not p.name.endswith((".secret.yaml", ".local.yaml"))
    )


def _keycloak_env(values: dict) -> dict:
    return ((values or {}).get("keycloak") or {}).get("env") or {}


def v1_keys_in(values: dict) -> list[str]:
    return sorted(k for k in _keycloak_env(values) if k in HOSTNAME_V1)


def _load(p: Path) -> dict:
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def test_the_seal_reads_real_files():
    names = [p.name for p in _values_files()]
    assert "values.yaml" in names and "values-sandbox.yaml" in names, names


@pytest.mark.parametrize("path", _values_files(), ids=lambda p: p.name)
def test_no_values_file_sets_a_hostname_v1_option(path):
    assert v1_keys_in(_load(path)) == [], (
        f"{path.name} sets hostname v1 option(s) under keycloak.env; Keycloak 26 ignores them. "
        f"Use the v2 option (back-channel: KC_HOSTNAME_BACKCHANNEL_DYNAMIC) or drop the entry."
    )


def test_no_template_names_a_hostname_v1_option():
    hits = []
    for t in sorted((_CHART / "templates").glob("*.yaml")):
        for n, line in enumerate(t.read_text(encoding="utf-8").splitlines(), 1):
            m = re.match(r"\s*-\s*name:\s*\"?([A-Z0-9_]+)\"?\s*$", line)
            if m and m.group(1) in HOSTNAME_V1:
                hits.append(f"{t.name}:{n} {m.group(1)}")
    assert hits == []


@pytest.mark.parametrize("key", HOSTNAME_V1)
def test_mutant_each_v1_key_is_refused(key):
    values = copy.deepcopy(_load(_CHART / "values-sandbox.yaml"))
    values["keycloak"]["env"][key] = "false"
    assert v1_keys_in(values) == [key]


def test_control_the_real_sandbox_env_is_read_and_its_v2_keys_pass():
    env = _keycloak_env(_load(_CHART / "values-sandbox.yaml"))
    assert env, "values-sandbox.yaml declares no keycloak.env; this seal reads nothing"
    for k in _V2_SEEN_LIVE:
        assert k not in HOSTNAME_V1
    assert set(_V2_SEEN_LIVE) <= set(env), sorted(env)
