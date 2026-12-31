"""What the DataHub wrapper asks DataHub, and how it reads the answer. Dep-free, unit-testable.

Moved out of `main.py` unchanged, so the wrapper's own routes and `DataHubCatalogue`
(`agent_fleet/utils/mesh_catalogue.py`) use one copy of each query and each reading. Nothing here
calls DataHub, logs or decides who may see an answer. Same split as `lineage_filter.py`."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote

try:  # pragma: no cover - import path differs by runtime
    from instance_match import carries_whole_word, name_score, strip_descriptor_tokens  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.datahub_wrapper.instance_match import (
        carries_whole_word,
        name_score,
        strip_descriptor_tokens,
    )

# ---------------------------------------------------------------------------
# Generic GraphQL query — search ACROSS entity types.
#
# DataHub's `search` field requires a non-null `type` parameter and
# returns a Validation error otherwise — which the previous query
# silently masked by raising for_status() that never fired because
# the HTTP 200 carried `errors[]` in the body, not a 4xx. Switch to
# `searchAcrossEntities`, which has no type requirement and returns
# every kind in one round-trip (DATASETs, DASHBOARDs, CHARTs,
# DATA_FLOWs, DATA_JOBs). This is the only sensible default for the
# "tell me about <name>" shape of query; per-type narrowing stays
# available via the original SearchInput for callers that need it.
# ---------------------------------------------------------------------------
GENERIC_SEARCH_QUERY = """
query SearchDataHub($input: SearchAcrossEntitiesInput!) {
  searchAcrossEntities(input: $input) {
    searchResults {
      entity {
        urn
        type
        ... on Dataset {
          properties { name description }
          ownership { owners { owner { ... on CorpUser { username properties { displayName email } } } } }
          tags { tags { tag { urn } } }
          schemaMetadata { fields { fieldPath nativeDataType description } }
          upstream: relationships(input: {types: ["DownstreamOf"], direction: OUTGOING, count: 25, start: 0}) {
            relationships { entity { urn type ... on Dataset { properties { name } } } }
          }
          downstream: relationships(input: {types: ["DownstreamOf","Consumes"], direction: INCOMING, count: 25, start: 0}) {
            relationships { entity { urn type
              ... on Dataset { properties { name } }
              ... on Dashboard { info { name } }
              ... on Chart { info { name } }
            } }
          }
          operations(limit: 1) { timestampMillis operationType }
        }
        ... on Dashboard {
          info { name description }
          ownership { owners { owner { ... on CorpUser { username } } } }
          tags { tags { tag { urn } } }
          # BOTH edge kinds, deliberately: BI-tool connectors (Superset
          # et al.) link dashboard→chart via Contains; Consumes covers
          # direct dashboard→dataset edges. With Consumes alone a
          # dashboard rendered lineage-less even though each contained
          # chart knew its upstream datasets — the agent couldn't walk
          # dashboard→charts→datasets and answered honest-but-empty
          # (UNAVAILABLE_IN_CATALOG) to lineage questions.
          upstream: relationships(input: {types: ["Consumes", "Contains"], direction: OUTGOING, count: 25, start: 0}) {
            relationships { entity { urn type
              ... on Dataset { properties { name } }
              ... on Chart { info { name } }
            } }
          }
        }
        ... on Chart {
          info { name description }
          ownership { owners { owner { ... on CorpUser { username } } } }
          tags { tags { tag { urn } } }
          upstream: relationships(input: {types: ["Consumes"], direction: OUTGOING, count: 25, start: 0}) {
            relationships { entity { urn type ... on Dataset { properties { name } } } }
          }
        }
      }
    }
  }
}
"""

# ---------------------------------------------------------------------------
# DataHub schema introspection — version-skew tolerance for `customProperties`.
#
# DataHub moved `customProperties` between major versions. The two shapes
# this wrapper has to support concurrently:
#
#   Legacy / v1.1.0 shape (and most pre-1.0 builds):
#     customProperties is nested INSIDE the `properties` block of Dataset
#       ... on Dataset {
#         properties {
#           customProperties { key value }   <- here
#         }
#       }
#
#   Newer shape (the previous code targeted this):
#     customProperties is a TOP-LEVEL field of Dataset
#       ... on Dataset {
#         customProperties { key value }   <- here
#       }
#
# Querying the wrong shape returns
# `FieldUndefined@[searchAcrossEntities/searchResults/entity/customProperties]`
# from the deployed GMS and Engine D logs an error + returns an empty
# tool list (which broke JIT tool discovery on the sandbox cluster that
# was running DataHub 1.1.0).
#
# The clean fix is GraphQL introspection: ask the GMS what fields its
# Dataset type actually exposes, once, at first use, then build the
# query and parse the response based on whichever shape that GMS
# supports. Cached for the process lifetime.
#
# The user-facing contract is "version-skew tolerant" — newer DataHub
# installations still get full customProperties; older 1.1.0 installations
# stop tripping the FieldUndefined error. No code change needed when
# bumping DataHub versions in either direction; the next process start
# re-introspects.
INTROSPECTION_QUERY = """
query ProbeDataHubSchema {
  dataset: __type(name: "Dataset") { fields { name } }
  datasetProperties: __type(name: "DatasetProperties") { fields { name } }
}
"""

SchemaFeatures = Dict[str, bool]
#: What is assumed of a DataHub that will not say: the nested shape works on more versions.
LEGACY_SCHEMA: SchemaFeatures = {
    "dataset_has_top_level_customProperties": False,
    "dataset_properties_has_customProperties": True,
}


def schema_features(payload: Dict[str, Any]) -> SchemaFeatures:
    """The two booleans `build_find_tools_query` needs, from the answer to `INTROSPECTION_QUERY`."""
    data = payload.get("data") or {}
    dataset = data.get("dataset") or {}
    dataset_properties = data.get("datasetProperties") or {}
    dataset_field_names = {
        f.get("name") for f in (dataset.get("fields") or []) if f
    }
    dataset_props_field_names = {
        f.get("name") for f in (dataset_properties.get("fields") or []) if f
    }
    return {
        "dataset_has_top_level_customProperties":
            "customProperties" in dataset_field_names,
        "dataset_properties_has_customProperties":
            "customProperties" in dataset_props_field_names,
    }


def build_find_tools_query(features: SchemaFeatures) -> str:
    """Build the find-tools GraphQL query string based on the deployed
    DataHub's schema features. See `main._discover_schema_features` for the
    two shapes this handles.
    """
    has_top_level = features.get("dataset_has_top_level_customProperties", False)
    has_nested = features.get("dataset_properties_has_customProperties", False)

    # Build the properties block. When customProperties is nested in
    # DatasetProperties, include it here.
    if has_nested:
        properties_block = (
            "          properties {\n"
            "            name\n"
            "            description\n"
            "            customProperties { key value }\n"
            "          }\n"
        )
    else:
        properties_block = (
            "          properties {\n"
            "            name\n"
            "            description\n"
            "          }\n"
        )

    # Build the top-level customProperties block. When the field exists at
    # the Dataset top level, include it too (newer DataHub builds carry
    # the same data here; some installations populate both).
    if has_top_level:
        top_level_cp_block = (
            "          customProperties { key value }\n"
        )
    else:
        top_level_cp_block = ""

    return (
        "query SearchDataHub($input: SearchAcrossEntitiesInput!) {\n"
        "  searchAcrossEntities(input: $input) {\n"
        "    searchResults {\n"
        "      entity {\n"
        "        urn\n"
        "        type\n"
        "        ... on Dataset {\n"
        f"{properties_block}"
        f"{top_level_cp_block}"
        "        }\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    )


def extract_custom_properties(entity: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Pull the `customProperties` list out of a Dataset search result,
    looking in BOTH locations the two DataHub shapes use. Prefers the
    top-level location when both are present and non-empty (newer
    DataHub builds carry the authoritative data there); falls back to
    the nested `properties.customProperties` location used by
    DataHub 1.1.0.

    Returns an empty list when neither location yields data, which
    callers should treat as "no metadata bag" rather than an error.
    """
    top_level = entity.get("customProperties")
    if top_level:
        return top_level
    nested = (entity.get("properties") or {}).get("customProperties")
    return nested or []


def search_results(body: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The hits of a search. Tolerates both shapes, `searchAcrossEntities` (new) and `search`
    (legacy), in case the GraphQL schema is rolled back during ops."""
    data = body.get("data") or {}
    found = data.get("searchAcrossEntities") or data.get("search") or {}
    return found.get("searchResults") or []


def find_tools_variables(ontology_uri: str) -> Dict[str, Any]:
    """The search for tools across likely entity types."""
    return {
        "input": {
            "query": "*",
            "start": 0,
            "count": 50,
            "filters": [
                {
                    "field": "customProperties.ontology_uri",
                    "values": [ontology_uri]
                }
            ]
        }
    }


def tools_found(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The registered tools among the hits of a find-tools search."""
    tools = []

    for result in results:
        entity = result.get("entity", {})
        if not entity:
            continue

        props = entity.get("properties") or {}
        # Look in both shapes the two DataHub versions use; see
        # `extract_custom_properties` for the lookup rules.
        cp_list = extract_custom_properties(entity)
        custom_props = {cp.get("key"): cp.get("value") for cp in cp_list if cp and "key" in cp}
        
        # Tools can be 'AITool' (standard OpenAPI) or 'MCPServer' (SSE protocol)
        # We handle both via the custom_props metadata
        tools.append({
            "name": props.get("name") or entity.get("urn"),
            "description": props.get("description") or "Dynamic tool discovered from DataHub.",
            "type": custom_props.get("type", "AITool"),
            "openapi_schema": custom_props.get("openapi_schema", ""),
            "endpoint_url": custom_props.get("endpoint_url", ""),
            "urn": entity.get("urn")
        })
    return tools


#: How many results each /resolve_instance search asks for. A search that returns this many may
#: have more, so the list is reported `truncated` (ruled 2026-12-03). ONE constant for the ask
#: and the test.
RESOLVE_INSTANCE_SEARCH_COUNT = 10


# DataHub entity_type → canonical idp:* class. The mapping is intentionally
# narrow: only entity types whose canonical class already lives in
# idp_extension.ttl and has verbs typed against it (or against an ancestor
# reachable via subClassOf). Anything else is dropped — abstaining is the
# contract.
#
# Values MUST be the FULL IRI form. The idp_extension.ttl canonical ingest
# expands ``idp:Table`` → ``http://invincible-agent/idp#Table`` when it
# writes :OntologyClass nodes. Returning the compact form would set a
# subject the compat-walk Cypher cannot find — the matrix went silently
# RED on 2026-06-12 because of this; before the Contract B fix shipped
# (dcf9e22) the LLM was masking it by picking verbs from the unconstrained
# Weaviate pool. The fix is to return the canonical URI form here so
# Engine O's subClassOf walk can actually reach the typed verbs.
DATAHUB_TO_IDP: Dict[str, str] = {
    "DATASET":   "http://invincible-agent/idp#Table",      # warehouse three-part names land here
    "DASHBOARD": "http://invincible-agent/idp#Dashboard",
    "CHART":     "http://invincible-agent/idp#Dashboard",  # charts hang off dashboards in our model
    "DATA_FLOW": "http://invincible-agent/idp#Pipeline",
    "DATA_JOB":  "http://invincible-agent/idp#Job",
}


def column_match(identifier: str, entity: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """If the identifier looks like <dataset>.<field> and the trailing
    segment matches a schemaMetadata.fields[*].fieldPath on the returned
    DATASET, classify it as idp:Column rather than idp:Table.

    This is NOT a dot-counting heuristic at the router layer — Engine D
    uses its own catalog-domain knowledge (schemas, fields) to decide.
    The router consumes whatever class Engine D returns.
    """
    if entity.get("type") != "DATASET":
        return None
    if "." not in (identifier or ""):
        return None
    dataset_name = (entity.get("properties") or {}).get("name") or ""
    if not dataset_name:
        return None
    prefix = dataset_name + "."
    ident_norm = identifier.strip()
    if not ident_norm.startswith(prefix):
        return None
    field_path = ident_norm[len(prefix):]
    schema = entity.get("schemaMetadata") or {}
    fields = schema.get("fields") or []
    for f in fields:
        fp = (f or {}).get("fieldPath", "")
        if fp == field_path:
            return {
                "instance_id": f"{entity.get('urn', '')}.{fp}",
                "class_uri": "http://invincible-agent/idp#Column",
                "label": f"{dataset_name}.{fp}",
                "score": 0.95,  # exact field match
            }
    # Identifier names a dataset-prefixed segment but no matching field
    # was returned. Treat as Column with lower confidence so the router
    # still classifies as Column (the user's intent) even if the schema
    # cache is stale.
    return {
        "instance_id": f"{entity.get('urn', '')}.{field_path}",
        "class_uri": "http://invincible-agent/idp#Column",
        "label": f"{dataset_name}.{field_path}",
        "score": 0.75,
    }


def resolve_queries(identifier: str) -> tuple[List[str], str]:
    """The searches for one identifier, and its descriptor-stripped form."""
    # Try the full identifier first; if it looks like <dataset>.<field>,
    # also query the dataset prefix so DataHub returns schema metadata
    # for the column-detection pass.
    search_queries = [identifier]
    if "." in identifier:
        prefix = identifier.rsplit(".", 1)[0]
        if prefix and prefix not in search_queries:
            search_queries.append(prefix)
    # Descriptor-strip fallback: users append entity-type / BI-platform nouns
    # ("customer 360 superset dashboard"); DataHub's search on the full
    # descriptor string can return ZERO hits while the core name resolves
    # exactly. Add a reduced query with those tokens removed. The full query is
    # tried first and EVERY candidate is scored against the ORIGINAL identifier
    # (via name_score, whose multi-word-containment rule lets the core name
    # still clear the floor), so this only ADDS a candidate source — it cannot
    # make a worse match win.
    reduced = strip_descriptor_tokens(identifier)
    if reduced and reduced.lower() != identifier.strip().lower() and reduced not in search_queries:
        search_queries.append(reduced)
    return search_queries, reduced


def instance_candidates(
    identifier: str, results: List[Dict[str, Any]], min_score: float
) -> tuple[List[Dict[str, Any]], bool]:
    """The candidates at or above `min_score`, best first, and whether the floor dropped a name
    that carries the identifier's word."""
    truncated = False
    candidates: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for result in results:
        entity = (result or {}).get("entity") or {}
        urn = entity.get("urn", "")
        entity_type = entity.get("type", "")
        if not urn:
            continue

        # Column path takes priority for DATASETs whose schema fields
        # match the identifier's trailing segment.
        col = column_match(identifier, entity)
        if col:
            cid = col["instance_id"]
            if cid not in seen_ids:
                seen_ids.add(cid)
                candidates.append(col)
            continue
        # column_match also needs the canonical full-IRI form to land
        # downstream — patched at the call site for the same reason
        # DATAHUB_TO_IDP was patched: Neo4j stores idp:* as full IRIs.

        class_uri = DATAHUB_TO_IDP.get(entity_type)
        if not class_uri:
            continue

        if entity_type == "DATASET":
            name = (entity.get("properties") or {}).get("name") or urn
        elif entity_type in ("DASHBOARD", "CHART"):
            name = (entity.get("info") or {}).get("name") or urn
        else:
            name = urn

        score = name_score(identifier, name)
        if score < min_score:
            # Ruled 2026-12-03: where a list was cut short, a one-word match is not unique.
            # A label the floor dropped that carries the word is a carrier the person can see
            # but the list does not hold, so the list is reported cut and the rule asks.
            # Scores are unchanged.
            if carries_whole_word(identifier, name):
                truncated = True
            continue
        if urn in seen_ids:
            continue
        seen_ids.add(urn)
        candidates.append(
            {
                "instance_id": urn,
                "class_uri": class_uri,
                "label": name,
                "score": round(score, 3),
            }
        )

    candidates.sort(key=lambda c: c["score"], reverse=True)
    return candidates, truncated


def owners(entity_dict: Dict[str, Any]) -> List[str]:
    own = entity_dict.get("ownership") or {}
    out: List[str] = []
    for o in own.get("owners") or []:
        owner = (o or {}).get("owner") or {}
        uname = owner.get("username")
        if uname:
            out.append(uname)
    return out


def tags(entity_dict: Dict[str, Any]) -> List[str]:
    tags = (entity_dict.get("tags") or {}).get("tags") or []
    out: List[str] = []
    for t in tags:
        tag = (t or {}).get("tag") or {}
        urn = tag.get("urn") or ""
        if urn.startswith("urn:li:tag:"):
            out.append(urn[len("urn:li:tag:"):])
    return out


def platform_from_urn(urn: str) -> str:
    """Best-effort platform label from an entity URN — datasets embed
    `urn:li:dataPlatform:<p>`; chart/dashboard URNs open with `(<p>,`.
    Returns '' when unparseable. WHY THE PLATFORM MUST BE VISIBLE:
    without it, a BI-tool's virtual dataset and the physical
    warehouse table behind it render identically (`DATASET:<name>`),
    so the agent can neither tell an intermediate hop from a
    terminal one nor honestly answer "which <platform> tables…"
    questions — observed live: an agent reported a dashboard's
    immediate (BI-layer) datasets AS the warehouse tables the user
    asked about, asserting a platform the tool never returned."""
    m = re.search(r"urn:li:dataPlatform:([^,)]+)", urn)
    if m:
        return m.group(1)
    m = re.match(r"urn:li:(?:chart|dashboard):\(([^,)]+),", urn)
    return m.group(1) if m else ""


def lineage_names(entity_dict: Dict[str, Any], key: str) -> List[str]:
    rels = ((entity_dict.get(key) or {}).get("relationships")) or []
    out: List[str] = []
    for r in rels:
        ent = (r or {}).get("entity") or {}
        etype = ent.get("type", "")
        props = ent.get("properties") or ent.get("info") or {}
        name = props.get("name") or ent.get("urn", "")
        plat = platform_from_urn(ent.get("urn", ""))
        if name:
            out.append(f"{etype}({plat}):{name}" if plat else f"{etype}:{name}")
    return out


def last_updated(entity_dict: Dict[str, Any]) -> Optional[str]:
    ops = entity_dict.get("operations") or []
    if not ops:
        return None
    ts = (ops[0] or {}).get("timestampMillis")
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(int(ts) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return str(ts)


def name_and_description(entity: Dict[str, Any]) -> tuple[str, str]:
    """An asset's friendly name (its URN when it has none) and its description."""
    urn = entity.get("urn", "")
    entity_type = entity.get("type", "UNKNOWN")
    name = urn
    desc = ""
    if entity_type == "DATASET":
        props = entity.get("properties") or {}
        name = props.get("name") or urn
        desc = (props.get("description") or "").strip()
    elif entity_type in ["DASHBOARD", "CHART"]:
        info = entity.get("info") or {}
        name = info.get("name") or urn
        desc = (info.get("description") or "").strip()
    return name, desc


def columns(entity: Dict[str, Any]) -> Optional[str]:
    """A dataset's first 12 columns, kept bounded so a prompt doesn't balloon under wide tables."""
    if entity.get("type", "UNKNOWN") != "DATASET":
        return None
    schema = entity.get("schemaMetadata") or {}
    fields = (schema.get("fields") or [])[:12]
    if not fields:
        return None
    return ", ".join(
        f"{(f or {}).get('fieldPath','?')}:{(f or {}).get('nativeDataType','?')}"
        for f in fields
    )


def open_url(frontend_url: str, urn: str, entity_type: str) -> Optional[str]:
    """The asset's page in DataHub's UI; None when no frontend is configured."""
    if not (frontend_url and urn):
        return None
    # DataHub UI URLs follow /<entity_type_lc>/<URN>/ — Schema
    # tab for datasets, root for charts/dashboards. Quoting
    # handles the parenthesized URN body.
    ui_segment = (
        "dataset" if entity_type == "DATASET"
        else "dashboard" if entity_type == "DASHBOARD"
        else "chart" if entity_type == "CHART"
        else entity_type.lower()
    )
    suffix = "/Schema" if entity_type == "DATASET" else ""
    return f"{frontend_url}/{ui_segment}/{quote(urn, safe='')}{suffix}"
