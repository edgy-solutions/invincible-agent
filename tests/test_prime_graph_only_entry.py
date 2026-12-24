"""Seal: exactly one manifest entry is graph only, and the flag reaches both writers.

IOF Core is loaded twice from one upstream file (MAINTENANCE and SUSTAINMENT). The MAINTENANCE
copy is marked `"vectorize": False`: it still goes into its Jena graph, but doc-tools skips its
vector-store and Neo4j writes. doc-tools reads the flag as `vectorize` == "false" from the S3
object metadata and from the ingest run config.
"""
from __future__ import annotations

import importlib.util as _ilu
from pathlib import Path

_spec = _ilu.spec_from_file_location(
    "_prime_databases_graph_only",
    Path(__file__).resolve().parents[1] / "setup" / "prime_databases.py",
)
_pd = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_pd)


def flagged_entries(manifest):
    """The one predicate the seal and its control share."""
    return [e for e in manifest if _pd.graph_only(e)]


def seal_holds(manifest) -> bool:
    flagged = flagged_entries(manifest)
    return (
        [e["name"] for e in flagged] == ["IOF_Core"]
        and flagged[0]["domain"] == "MAINTENANCE"
    )


def test_exactly_one_entry_is_graph_only_and_it_is_the_maintenance_core():
    flagged = flagged_entries(_pd.CANONICAL_TTL_MANIFEST)
    assert [e["name"] for e in flagged] == ["IOF_Core"]
    assert flagged[0]["domain"] == "MAINTENANCE"
    assert seal_holds(_pd.CANONICAL_TTL_MANIFEST)


def test_the_graph_only_entry_has_a_vectorized_twin():
    # Without the twin, flagging would drop the vector and Neo4j rows altogether.
    flagged = flagged_entries(_pd.CANONICAL_TTL_MANIFEST)
    assert flagged, "no graph-only entry: nothing to check"
    for e in flagged:
        twins = [
            t for t in _pd.CANONICAL_TTL_MANIFEST
            if t.get("url") == e["url"] and t["domain"] != e["domain"] and not _pd.graph_only(t)
        ]
        assert [t["domain"] for t in twins] == ["SUSTAINMENT"]


def test_control_the_seal_fails_when_the_flag_is_removed_or_doubled():
    manifest = [dict(e) for e in _pd.CANONICAL_TTL_MANIFEST]
    assert seal_holds(manifest)
    unflagged = [{k: v for k, v in e.items() if k != "vectorize"} for e in manifest]
    assert not seal_holds(unflagged)
    doubled = [dict(e) for e in manifest]
    other = next(e for e in doubled if e["name"] == "IOF_MRO")
    other["vectorize"] = False
    assert not seal_holds(doubled)


class _FakeS3:
    def __init__(self):
        self.puts = []

    def head_bucket(self, **kw):
        return {}

    def put_object(self, **kw):
        self.puts.append(kw)


class _Resp:
    status_code = 200
    content = b"<rdf/>"
    text = ""

    def raise_for_status(self):
        pass

    def json(self):
        return {"data": {}}


def _split(items, flagged_keys):
    """items: {s3_key: carried-dict}. Flagged carry vectorize == 'false'; others no key."""
    for key, carried in items.items():
        if key in flagged_keys:
            assert carried.get("vectorize") == "false", key
        else:
            assert "vectorize" not in carried, key


def test_upload_stamps_vectorize_false_only_on_the_flagged_object(monkeypatch):
    fake = _FakeS3()
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret")
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://s3.invalid")
    monkeypatch.setattr(_pd, "boto3", type("B", (), {"client": staticmethod(lambda *a, **k: fake)}))
    monkeypatch.setattr(_pd, "_minio_compat_config", lambda: None)
    monkeypatch.setattr(_pd.requests, "get", lambda *a, **k: _Resp())

    _pd.upload_canonical_ttls()

    assert fake.puts, "nothing uploaded"
    flagged_keys = {e["s3_key"] for e in flagged_entries(_pd.CANONICAL_TTL_MANIFEST)}
    items = {p["Key"]: p["Metadata"] for p in fake.puts}
    assert flagged_keys, "no graph-only entry: the split below would be vacuous"
    assert flagged_keys <= set(items)
    _split(items, flagged_keys)


def test_ingest_config_carries_vectorize_false_only_for_the_flagged_object(monkeypatch):
    posts = []

    def fake_post(url, json=None, timeout=None):
        posts.append(json)
        return _Resp()

    monkeypatch.setenv("DAGSTER_URL", "http://dagster.invalid")
    monkeypatch.setattr(_pd.requests, "post", fake_post)
    monkeypatch.setattr(_pd, "_read_loader_identity", lambda g: "loader")
    monkeypatch.setattr(_pd, "_read_object_etags", lambda m: {e["s3_key"]: "e" for e in m})
    monkeypatch.setattr(_pd, "_read_load_records", lambda: {})
    monkeypatch.setattr(_pd, "_jena_triple_count", lambda d: 0)
    monkeypatch.setattr(_pd, "_neo4j_class_count", lambda d: 0)
    monkeypatch.setattr(
        _pd, "decide_reloads",
        lambda domains, *a, **k: {d: "test" for d in domains},
    )
    monkeypatch.setattr(_pd, "_delete_load_records", lambda s: None)
    monkeypatch.setattr(_pd, "clear_ontology_graphs", lambda domains=None: None)

    _pd.trigger_ingest_jobs(wait=False, force=True)

    launches = [
        p["variables"]["executionParams"]["runConfigData"]["ops"]
        for p in posts if p and "executionParams" in p.get("variables", {})
    ]
    assert len(launches) == len(_pd.CANONICAL_TTL_MANIFEST)
    flagged_urls = {_pd._ontology_file_url(e) for e in flagged_entries(_pd.CANONICAL_TTL_MANIFEST)}
    assert flagged_urls, "no graph-only entry: the split below would be vacuous"
    for ops in launches:
        for op in ("ingest_ontology_to_jena", "sync_jena_ontologies_to_neo4j"):
            cfg = ops[op]["config"]
            _split({cfg["file_url"]: cfg["extra_metadata"]}, flagged_urls)
            assert "domain" in cfg["extra_metadata"]
    assert {o["ingest_ontology_to_jena"]["config"]["file_url"] for o in launches} >= flagged_urls
