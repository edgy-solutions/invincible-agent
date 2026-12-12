"""Pure name-matching for mesh:resolveInstance — dep-free, unit-testable.

Extracted from main.py (which drags httpx / fastapi / acryl-datahub) so the
matching logic that decides whether a user's descriptor-laden identifier
("customer 360 superset dashboard") resolves to a cataloged asset ("Customer
360") can be pinned by tests. Same split as lineage_filter.py.

Two coupled behaviors fix the descriptor case:
  * _strip_descriptor_tokens builds a REDUCED fallback search query (the core
    name) when the full descriptor string returns nothing from DataHub.
  * name_score awards a strong hit (0.9) when one name's tokens are a
    contiguous multi-word run inside the other — so the core name still clears
    the resolve floor when scored against the ORIGINAL identifier — while a
    lone descriptor word ("dashboard", "table") never earns that boost.
"""
from __future__ import annotations

import difflib
import re

# Entity-type + BI-platform nouns (and articles) users append when naming an
# asset in prose. This is a CLOSED grammatical class — the words English
# speakers append to a BI asset name — not data knowledge, which is why a frozen
# set (not an LLM) is the honest home for it (ADR-0031). Admission rule:
# entity-type nouns + BI-tool names + articles; NEVER data-platform names
# (snowflake/postgres/dbt) — those are more likely genuine parts of an asset
# name. MAINTENANCE: when a new BI tool enters the stack (e.g. grafana), add it.
#
# GENERAL PRINCIPLE (this set is BI-DOMAIN-SPECIFIC — do NOT reuse it, or add
# other domains' words to it). A descriptor is a word a user APPENDS to name a
# thing ("dashboard"); an identifier-FRAGMENT is a word that is part of the
# genuine name and must never be stripped. Data-platform names are one class of
# identifier-fragment; a type PREFIX that lives INSIDE the id is another — e.g.
# the pcn/pdn domain: "notice"/"part" are descriptors, but "PCN"/"PDN" look like
# entity-type nouns yet are usually part of the real identifier ("PCN 23_0120").
# Each resolveInstance provider owns its OWN descriptor set with this same
# admission test applied to its OWN vocabulary — see docs/reference/pcn-pdn-bulk-resolve.md.
_DESCRIPTOR_TOKENS = frozenset({
    "the", "a", "an",
    "dashboard", "dashboards", "table", "tables", "dataset", "datasets",
    "column", "columns", "chart", "charts", "report", "reports", "view",
    "views", "workbook", "workbooks", "pipeline", "pipelines", "job", "jobs",
    "superset", "tableau", "looker", "powerbi", "metabase", "redash",
})


def strip_descriptor_tokens(identifier: str) -> str:
    """"customer 360 superset dashboard" -> "customer 360". Only ever used to
    build an ADDITIONAL fallback query; the full identifier is tried first and
    candidates are scored against the ORIGINAL, so this never lowers precision.
    """
    toks = [t for t in (identifier or "").strip().split() if t.lower() not in _DESCRIPTOR_TOKENS]
    return " ".join(toks)


def _contiguous_sublist(sub: list[str], full: list[str]) -> bool:
    """True when ``sub`` appears as a contiguous run of tokens inside ``full``."""
    n = len(sub)
    if not n or n > len(full):
        return False
    return any(full[i:i + n] == sub for i in range(len(full) - n + 1))


_SEPARATORS = re.compile(r"[\s_\-]+")  # mirrors instance_resolution._IDENTIFIER_SEPARATORS


def _trim_ends(s: str) -> str:
    a, b = 0, len(s)
    while a < b and not s[a].isalnum():
        a += 1
    while b > a and not s[b - 1].isalnum():
        b -= 1
    return s[a:b]


def _word_form(raw: str) -> str:
    """Mirrors instance_resolution._word_form: casefold, trim non-alphanumeric ends, drop a
    trailing possessive ('s or the curly form), trim again, normalise separators."""
    w = (raw or "").strip().casefold()
    b = len(w)
    while b > 0 and not w[b - 1].isalnum():
        b -= 1
    w = w[:b]
    for suf in ("'s", "’s"):
        if w.endswith(suf):
            w = w[: -len(suf)]
            break
    return _SEPARATORS.sub("-", _trim_ends(w))


def carries_whole_word(identifier: str, name: str) -> bool:
    """True when the one-word ``identifier`` is a whole word of the label ``name``.

    Why it exists: ``name_score`` gives 0.9 only to a suffix or a multi-word run, so a label
    with the word FIRST or in the MIDDLE ("Revenue Forecast" for "revenue") scores under the
    floor and is dropped. The caller uses this to tell a floor drop of a carrier of the word
    from a drop of an unrelated hit, and reports the list cut only for the former.

    Whitespace only splits a label, so a hyphenated word ("sales-pipeline") is ONE word. A
    multi-word or empty identifier is False, and a one-word label has no words.

    This MIRRORS ontology_service.instance_resolution `_label_words` / `normalise_identifier`
    (the catalog container is flattened and cannot import it), so the regex and logic are
    copied; an agreement test seals the two. The rule's kind-word and digit exclusions are
    deliberately NOT copied: flagging more only makes the rule ask more, flagging less would
    let a carrier go unseen.
    """
    raw = (identifier or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    ident = _word_form(raw)
    if not ident:
        return False
    words = [w for w in (_word_form(w) for w in (name or "").split()) if w]
    return len(words) > 1 and ident in words


def name_score(identifier: str, candidate_name: str) -> float:
    """Provider relevance for a candidate name against the lookup token.

    1.0  exact match (case-insensitive).
    0.9  one name is a suffix of the other, OR one's word-tokens are a
         contiguous multi-word run inside the other ("customer 360" inside
         "customer 360 superset dashboard") — EXCEPT when the shorter side is a
         lone descriptor word ("dashboard"), which must not win by being a
         substring of a descriptor phrase.
    else difflib.SequenceMatcher ratio — fuzzy / typo tolerant.

    Honest scores only; the routing decision table treats anything below
    RESOLVE_INSTANCE_MIN_SCORE as absent.
    """
    a = (identifier or "").strip().lower()
    b = (candidate_name or "").strip().lower()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    shorter = a if len(a) <= len(b) else b
    # A lone descriptor word gets no strong boost — it would tie the real hit
    # and force an abstain. It falls through to the fuzzy ratio (low).
    if shorter not in _DESCRIPTOR_TOKENS:
        if a.endswith(b) or b.endswith(a):
            return 0.9
        at, bt = a.split(), b.split()
        if (len(bt) >= 2 and _contiguous_sublist(bt, at)) or (len(at) >= 2 and _contiguous_sublist(at, bt)):
            return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()
