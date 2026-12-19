"""BFF GET /instances_by_property sends engine O the CALLER'S OWN bearer (engine O gates on it).

  1. FORWARDED  the Authorization engine O receives equals the caller's, by equality.
  2. NO BEARER  without one, none is sent (engine O reads that as anonymous and keeps no part);
                nothing is minted in its place.
"""
from __future__ import annotations

from tests.security import test_rows_1_and_12_read_only_through_sources as base
from tests.security.test_rows_1_and_12_read_only_through_sources import client, gateway  # noqa: F401


def _spy(monkeypatch):
    seen = []

    class _E(base._EngineO):
        parts, error = [], None

        async def post(self, url, json=None, **kw):
            seen.append(dict(kw.get("headers") or {}))
            return await super().post(url, json=json, **kw)

    monkeypatch.setattr(gateway.httpx, "AsyncClient", _E)
    return seen


def test_1_the_callers_own_bearer_is_forwarded(client, monkeypatch):  # noqa: F811
    seen = _spy(monkeypatch)
    r = client.get("/instances_by_property", params={"state": "archive"},
                   headers={"Authorization": "Bearer caller-token-abc"})
    assert r.status_code == 200
    assert seen == [{"Authorization": "Bearer caller-token-abc"}]


def test_2_no_bearer_sends_none_and_mints_none(client, monkeypatch):  # noqa: F811
    seen = _spy(monkeypatch)
    r = client.get("/instances_by_property", params={"state": "archive"})
    assert r.status_code == 200
    assert seen == [{}]
