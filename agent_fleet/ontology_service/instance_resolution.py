"""Recipe v2 — instance-resolution decision table.

When ``/resolve``'s LLM extracts a ``instance_identifier`` from the query,
the router fans that token out to every engine registered as a
``mesh:resolveInstance`` provider (discovered through the predicate
graph, NOT by backend name). Each provider returns a (possibly empty)
list of candidate instances with their canonical idp:* class.

This module is the PURE decision function that consumes those
candidates and decides whether the phone-book answer overrides the
LLM's class-resolution guess. No HTTP, no Neo4j, no LLM, no globals —
everything is parameters in, decision out. That isolation is the
point: the design lives or dies on a small set of decision rules and
they need to be exhaustively testable without spinning up a cluster.

The rules (per Recipe v2 §2):

  exact match (score >= ``exact_threshold``)
      → class from that candidate OVERRIDES, confidence 1.0,
        provenance ``instance_match=exact``.

  fuzzy + ALL candidates same class
      → that class overrides, confidence high (top score),
        provenance ``instance_match=fuzzy``, ``instance_n=<count>``.

  fuzzy + MIXED classes
      → abstain (return ``None``). The LLM's guess stands.
        v2 will upgrade this to an ADR-0015 disambiguation
        question; v1 just defers to the existing resolver.

  empty (or all below ``min_score``)
      → abstain. Phone book genuinely doesn't know this token.

The provenance dict is what makes the trace ``"LLM guessed Column,
DataHub said Table, Table won"`` come for free downstream. Always
populated, even on abstain (so the log says WHY we abstained).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence


#: THE `instance_match` VOCABULARY, enumerated here because consumers match on it.
#:
#:     exact | fuzzy | mixed | not_specific | empty | no_providers | timeout | ambiguous_in_class
#:     | unique_word
#:
#: `unique_word` (ruled 2026-12-03): the identifier is one whole word of a phrase label and exactly
#: one visible thing carries it. Resolved, but NOT `exact`: one word is weaker evidence.
#: On a list a provider cut short, one carrier is not "exactly one visible thing": it is an
#: `ambiguous_in_class` ask (one candidate) and every one-word ask carries
#: `instance_list_truncated: True` (ruled 2026-12-03).
#:
#: ONE VALUE IS PRODUCED OUTSIDE THIS MODULE. `/fill_slots` adds `wrong_class` when a name
#: resolves cleanly and the winner's class disagrees with the slot's declared `referent` —
#: "the ERP Modernization project" resolves to an Initiative against a slot declaring
#: Project. It is an ADDITION rather than a reuse because none of the values above mean it:
#: `mixed` is candidates of DIFFERENT classes, `not_specific` is a vague identifier, and that
#: case was one candidate, specific, real, and of the wrong class. Reusing either would make
#: this vocabulary lie to keep its size.
#:
#: A SECOND VALUE IS ALSO PRODUCED OUTSIDE THIS MODULE: `session_expired` (ruled 2026-11-19, Q2),
#: by the fan-out when the person's own token has expired or a provider refused it. It is never
#: `empty` and never resolvable: `/resolve` answers UNKNOWN, `/fill_slots` refuses with 401.
#:
#: Recorded HERE so an exhaustive match written against this list does not silently fall
#: through on a value it has never seen. This module does not produce `wrong_class` and does
#: not need to handle it; a consumer of `/fill_slots` does.


@dataclass(frozen=True)
class InstanceCandidate:
    """One candidate returned by a ``mesh:resolveInstance`` provider."""

    instance_id: str
    class_uri: str
    label: str
    score: float
    provider: str = ""
    #: The string the provider actually matched on, when it is not the id or the label
    #: (a CSI found by its part number). Optional; the specificity gate also reads it.
    matched_on: str = ""


@dataclass(frozen=True)
class InstanceResolutionDecision:
    """The decision table's output.

    ``subject_uri`` is None when the router should NOT override the LLM
    guess. ``provenance`` is always populated for downstream
    observability.
    """

    subject_uri: Optional[str]
    confidence: float
    provenance: dict


# Defaults — overridable per call. The provider already abstained below
# its own relevance floor, so ``min_score`` here is a belt-and-
# suspenders check.
DEFAULT_EXACT_THRESHOLD = 0.95
DEFAULT_MIN_SCORE = 0.7


# ---------------------------------------------------------------------------
# SEGMENT SPECIFICITY — the discriminator the phone book never had (2026-08-17)
# ---------------------------------------------------------------------------
# THE CONTRACT THIS REPAIRS. `contracts.baml` tells the extractor to be
# RECALL-BIASED — "a miss costs more than a spurious extraction, THE ROUTER CAN
# VERIFY WITH THE PHONE BOOK." That is sound engineering and the phone book never
# held up its end: a fuzzy match let `cage`, lifted from the words "cage values",
# resolve to `publog/p_cage`. Completing the model's guess is not verifying it.
#
# Measured 2026-08-15/17: the same nonexistent asset (`p_caeg`) alternated between
# honest abstention and a confident answer about a REAL, DIFFERENT dataset as one
# candidate's similarity score moved by 0.006 with no redeploy.
#
# SO THIS GATE IS STRUCTURAL, NOT A THRESHOLD, AND THAT IS THE WHOLE POINT.
# Raising a score cutoff would only move a row from 0.006-away-from-wrong to
# 0.012-away-from-wrong — a wider margin on the same knife edge. A substring is a
# substring at every score, so substrate drift cannot flip this decision.
_SEGMENT_SPLIT = re.compile(r"[^A-Za-z0-9_-]+")

#: WHITESPACE IS THE DISCRIMINATOR, and it is the only one that survives contact with a real
#: URN. The first draft of this rule listed the structural separators explicitly
#: (`[./\\:]`) and a DataHub URN promptly refused it: its env qualifier is COMMA-separated —
#: `...publog/p_cage,PROD)` — so `prod` was not stripped and `candidate_asset_name` returned
#: `prod` instead of `p_cage`, breaking six of the gate's own seal cases.
#:
#: Enumerating the structural separators is the losing side of that bet: there is one
#: whitespace class and an open-ended set of punctuation, so the rule is written the way the
#: set is bounded. **A separator run containing whitespace joins WORDS OF A PHRASE; a run of
#: pure punctuation joins COMPONENTS OF AN IDENTIFIER.**
_WHITESPACE = re.compile(r"\s")


def _segments(text: str) -> list[str]:
    """Lowercased name segments of an identifier or a catalog id.

    Splits on `.`/`/`/`,`/`:`/whitespace and KEEPS `_` and `-`, because those are
    inside real asset names (`p_cage`, `iagent-minio`) rather than between them.
    """
    return [seg for seg in _SEGMENT_SPLIT.split((text or "").lower()) if seg]


def _kinded_segments(text: str) -> list[tuple[str, bool]]:
    """`_segments`, but each segment carries HOW IT WAS SEPARATED from the one before.

    THE INFORMATION `_segments` DISCARDS, AND THE ROOT OF THE SELF-MATCH DEFECT. An env
    suffix on a catalog id arrives as a PATH COMPONENT (`publog.p_cage.prod`); the same
    word in a human label arrives as a WORD OF A PHRASE (`Integration and Test`). Splitting
    on both and keeping neither made the two indistinguishable afterwards, so a rule written
    for the first silently applied to the second and stripped a content word.

    Returns `(segment, joined_structurally)` — True when the separator run before it was pure
    punctuation (an identifier's components), False when it contained whitespace (a phrase's
    words). The first segment is always False; nothing precedes it.
    """
    lowered = (text or "").lower()
    out: list[tuple[str, bool]] = []
    current = ""
    structural_before = False
    pending_punct = False
    pending_space = False
    for ch in lowered:
        if _SEGMENT_SPLIT.match(ch):
            if current:
                out.append((current, structural_before))
                current = ""
                structural_before = False
            if _WHITESPACE.match(ch):
                pending_space = True
            else:
                pending_punct = True
        else:
            if not current:
                # Structural only if SOMETHING separated it and none of it was whitespace.
                structural_before = pending_punct and not pending_space
                pending_punct = pending_space = False
            current += ch
    if current:
        out.append((current, structural_before))
    return out


def _strip_env_suffixes(kinded: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    """Drop trailing env qualifiers — but ONLY where they arrived as a path component.

    RULED 2026-08-30 (`[[the-specificity-gate-strips-content-words]]`). Two conditions, and
    both are load-bearing:

      * `[1]` the segment was joined STRUCTURALLY (pure punctuation, no whitespace). A
        spoken word is never an environment:
        *"Integration and Test"* names a control account, and stripping `test` there took a
        content word out of a human label.
      * `len(...) > 1` — never strip the only segment left. An identifier that IS an env
        word (`"Test"`) must still name itself; emptying it makes the gate refuse an
        identity, which is the defect one layer over.
    """
    out = list(kinded)
    while len(out) > 1 and out[-1][0] in _ENV_SUFFIXES and out[-1][1]:
        out.pop()
    return out


def identifier_name_and_qualifiers(identifier: str) -> tuple[str, list[str]]:
    """Split an extracted identifier into its NAME and its QUALIFIERS.

    `publog.p_cage`, `publog p_cage` and `publog's p_cage` all mean the same asset
    and all failed before: the matcher could not see past the qualifier. The name
    is the LAST segment; everything before it corroborates.
    """
    kinded = _strip_env_suffixes(_kinded_segments(identifier))
    if not kinded:
        return "", []
    return kinded[-1][0], [seg for seg, _ in kinded[:-1]]


def passes_segment_specificity(identifier: str, candidate_text: str) -> bool:
    """True iff `identifier` names a WHOLE segment of `candidate_text`.

    This is the missing half of the extractor's contract. `cage` is a substring of
    the segment `p_cage`, never a segment itself, so it is refused however high the
    similarity score climbs — which is exactly what makes a recall-biased extractor
    safe: the phone book can finally say "that token does not identify an asset."

    Qualifiers are corroboration, not obstruction: `publog.p_cage` passes on its
    name segment, and its `publog` qualifier appearing in the candidate is a bonus,
    never a requirement (a catalog id need not spell the qualifier the same way).
    """
    name, _quals = identifier_name_and_qualifiers(identifier)
    if not name:
        return False
    asset = candidate_asset_name(candidate_text)
    if asset:
        return name == asset
    # No derivable terminal name (a URN shape this rule was not written for —
    # procedure codes, DMCs, tail numbers). Fall back to segment membership and
    # SAY SO, rather than silently applying a rule to a shape it does not fit.
    return name in set(_segments(candidate_text))


# Env qualifiers trail a catalog id and are not part of the asset's name. A short,
# explicit list beats a clever heuristic: anything not listed stays part of the name,
# so an unknown suffix makes the gate STRICTER (reject), never looser.
#
# ── RULED 2026-08-30: BOTH readings, because NEITHER ALONE WORKS ─────────────────────────
# `[[the-specificity-gate-strips-content-words]]` laid out three readings as alternatives.
# Measured through the FULL gate (fallback branch included) they are not alternatives:
#
#   self-match             current   symmetry   path-scoped   BOTH
#   Integration and Test     FAIL       OK          OK         OK
#   publog.p_cage.prod       FAIL       OK        FAIL         OK
#   Test                       OK     FAIL          OK         OK    <- symmetry REGRESSES it
#
#   * SYMMETRY ALONE IS A REGRESSION. Stripping the identifier side too empties `"Test"`
#     to nothing, and a nameless identifier is refused — so the reading called "safest"
#     breaks a case that works today.
#   * PATH-SCOPING ALONE IS INCOMPLETE. `publog.p_cage.prod` still yields `prod` on the
#     identifier side against `p_cage` on the candidate side.
#   * TOGETHER: every case self-matches, and the terminal name stays a CONTENT word
#     (`test`, not the stopword `and` that symmetry alone produces).
#
# The third reading — whether "the last word is the name" suits English phrases at all —
# is RULED (architect, 2026-11-21): "Defect 2, the name check: build the fix as a draft PR for
# the release after 0.4.91. A name is the whole phrase the person gave, not its last word.
# Include tests where the name ends in its own kind word. The merge step: record the rejected
# match and why. Build that in the same PR."
#
# MEASURED: `Revenue by Region dashboard` has the last-word name `dashboard`; the one real
# claimant is labelled `Revenue by Region` (terminal word `region`) with id
# `...revenue_by_region`. Every comparison failed and the classifier's kind won the merge. The
# rule was also too LOOSE: `Fleet Readiness` passed `Crew Readiness` (both end `readiness`).
#
# `passes_candidate_specificity` therefore reads, for each of the candidate's id, label and
# matched_on:
#   a. WHOLE: the normalised identifier equals the candidate's NAME -- the whole text when it
#      is a phrase (whitespace-joined words), the terminal component when it is a catalog id.
#   b. OWN KIND WORD DROPPED: a trailing word equal to the candidate's OWN kind word (the local
#      name of its class_uri, camelCase split -- the provider's word, never a list here) may be
#      dropped from the identifier, from the candidate text, or from both, leaving a non-empty
#      rest that satisfies (a). `Revenue by Region dashboard` -> `Revenue by Region`.
#      On the IDENTIFIER side only, the kind word (all of its words) may also be dropped when it
#      LEADS: `production lot 9` -> `9`, which names the lot whose id is `9`. MEASURED
#      2026-12-02: that question routed on 0.4.93 and fell back on 0.4.94, as did `control
#      account 1.1` and `work package WP-1101`; English puts the kind word first.
#   c. QUALIFIED (the rule above, unchanged): `passes_segment_specificity`, but ONLY against a
#      single-segment candidate text, so `publog p_cage` still names `p_cage` and a multi-word
#      label is never matched on its last word.
# RULED (architect, 2026-11-26), the two questions this PR asked:
#   1. "PN 9001 matches the label pn_9001: yes. Compare with case folded and spaces, underscores
#      and hyphens treated as the same separator, on both sides." So a and b apply to the label,
#      the id and matched_on, for ANY identifier, single token or phrase. Label `pn 9001` now
#      names `PN_9001`; until this ruling it was refused. Collapsed, never dropped: `PN9001`
#      is still not `pn_9001`.
#   2. "Fleet Readiness does not match a candidate named Readiness. One word of a longer name is
#      not the named thing. ... The lookup may return it as a lower-scored suggestion, never as
#      the subject." So in c, a WORD of a phrase before the name (`Fleet` in `Fleet Readiness`,
#      `publog` in `publog p_cage`) must be spelled by the candidate: every segment of it must
#      be a segment of its label, id or matched_on, compared by the same separator rule, so
#      `publog_lake p_cage` matches where `publog-lake p_cage` does. `publog p_cage` still
#      names the table whose id is `.../publog/p_cage`; `Fleet Readiness` does not name
#      `Readiness` (`urn:x:readiness`).
#      A PATH qualifier (`lake.p_cage`, no whitespace) is unchanged: it says where the name is,
#      and stays corroboration, never a requirement. The refused candidate is kept, with its
#      score and why, in `instance_rejected_top` and the note, never as the subject.
#
# REGRESSION-GUARDED, not assumed: the three defects the gate was built for
# (`cage`->`p_cage`, `publog`->a table inside it, `p_caeg`->`p_cage`) are still refused, and
# the env case the stripping exists for (`p_cage`->`publog.p_cage.prod`) still passes.
_ENV_SUFFIXES = frozenset({"prod", "dev", "test", "stage", "staging", "qa", "uat"})


def candidate_asset_name(candidate_text: str) -> str:
    """The candidate's OWN name — its terminal segment, ignoring env suffixes.

    Why terminal rather than any-segment: `publog` is a real segment of
    `publog-lake/publog/p_cage`, so plain membership let a SCHEMA name resolve to a
    TABLE inside it (measured: `bare-join-01`, where the extractor emitted `publog`
    for a question about `p_cage`). A container is not the thing it contains.
    """
    kinded = _strip_env_suffixes(_kinded_segments(candidate_text))
    return kinded[-1][0] if kinded else ""


def candidate_name(text: str) -> str:
    """A candidate's NAME: the WHOLE text when it is a phrase (a human label with
    whitespace-joined words), else its terminal component (`candidate_asset_name`)."""
    stripped = (text or "").strip()
    if stripped and _WHITESPACE.search(stripped):
        return stripped
    return candidate_asset_name(stripped)


def _own_kind_word(class_uri: str) -> str:
    """The candidate's own kind word: the local name of its class, camelCase split and
    normalised (`...#ControlAccount` -> `control-account`). The provider's word."""
    local = re.split(r"[#/]", class_uri or "")[-1]
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", local)
    return normalise_identifier(words)


def _drop_trailing_kind(normalised: str, kind: str) -> str:
    """`normalised` without a trailing whole-word `kind`, or "" when nothing would be left."""
    if kind and normalised.endswith("-" + kind):
        return normalised[: -(len(kind) + 1)]
    return ""


def _drop_leading_kind(normalised: str, kind: str) -> str:
    """`normalised` without a leading whole-word `kind`, or "" when nothing would be left."""
    if kind and normalised.startswith(kind + "-"):
        return normalised[len(kind) + 1:]
    return ""


def _name_match(identifier: str, text: str, kind: str) -> str:
    """"" when the identifier names the candidate text by rule a or b, else a short
    machine-readable account of what was compared."""
    ident = normalise_identifier(identifier)
    name = normalise_identifier(candidate_name(text))
    whole = normalise_identifier(text)
    ident_forms = {ident, _drop_trailing_kind(ident, kind), _drop_leading_kind(ident, kind)}
    cand_forms = {name, whole}
    for base in (name, whole):
        cand_forms.add(_drop_trailing_kind(base, kind))
    cand_forms.discard("")
    ident_forms.discard("")
    if ident_forms & cand_forms:
        return ""
    return (f"name {ident.replace('-', ' ')!r} != candidate name "
            f"{name.replace('-', ' ')!r}")


#: Confidence of a `unique_word` match. Under an exact's 1.0 on purpose: the person gave less than
#: the label, so the match is a reading of what they meant, not the thing's whole name.
UNIQUE_WORD_CONFIDENCE = 0.8


def _label_words(label: str) -> list[str]:
    """The whole words of a PHRASE label (whitespace only splits); a one-word label has none,
    because it is its own name and the specificity gate already decides on it."""
    words = [w for w in (_word_form(w) for w in (label or "").split()) if w]
    return words if len(words) > 1 else []


def _trim_ends(s: str) -> str:
    a, b = 0, len(s)
    while a < b and not s[a].isalnum():
        a += 1
    while b > a and not s[b - 1].isalnum():
        b -= 1
    return s[a:b]


def _word_form(raw: str) -> str:
    """One word as the one-word step compares it: casefolded, punctuation trimmed from both
    ends, a trailing possessive ('s or ’s) removed, then separators normalised. Inner
    punctuation stays ("sales-pipeline", "q3.1"). Empty when nothing alphanumeric is left.
    The catalog's `carries_whole_word` mirrors this; an agreement test seals the two."""
    w = (raw or "").strip().casefold()
    b = len(w)
    while b > 0 and not w[b - 1].isalnum():
        b -= 1
    w = w[:b]
    for suf in ("'s", "’s"):
        if w.endswith(suf):
            w = w[: -len(suf)]
            break
    return _IDENTIFIER_SEPARATORS.sub("-", _trim_ends(w))


def _carries_word(identifier: str, c: InstanceCandidate) -> bool:
    """True when the one-word `identifier` is a whole word of the phrase label of `c`. A
    multi-word identifier never takes this path, and the candidate's own kind word is not a
    name (`lot` says what kind of thing, not which one). The identifier is trimmed and
    normalised like a label word first; one that trims to nothing never matches."""
    ident = _word_form(identifier)
    if not ident or _WHITESPACE.search((identifier or "").strip()):
        return False
    if ident in _own_kind_word(c.class_uri).split("-"):
        return False
    # A label can cite another thing's number ("Seal kit for PN-8802"), so a number names a thing
    # only through the per-candidate gate (id, label, matched_on), never as one word of a label.
    # Lane 1's reading, put to the architect 2026-12-03.
    if any(ch.isdigit() for ch in ident):
        return False
    return ident in _label_words(c.label)


def _one_word_decision(
    identifier: str, candidates: list[InstanceCandidate], list_truncated: bool = False
) -> Optional[InstanceResolutionDecision]:
    """RULED 2026-12-03: a whole word of a label names that thing when it picks out exactly one
    of the things the person can see; two or more, the person is asked which.

    Uniqueness is a property of the SET, so this sees EVERY candidate the providers returned for
    this person (not only those above the score floor: a thing that scored low is still a thing
    they can see), deduped by (class, instance). Reached only when the per-candidate gate refused
    every candidate, so a whole name still wins and no existing refusal flips. An abbreviation of
    a kind word is not matched: a kind's declaration may list it as an alias; nothing ships
    knowing one. A word with a digit in it is never matched here: a label can cite another
    thing's number ("Seal kit for PN-8802"), so a number names a thing only through the
    per-candidate gate (Lane 1's reading, put to the architect 2026-12-03). Returns None when
    no candidate carries the word.

    `list_truncated` (ruled 2026-12-03): a provider cut its list short, so the one carrier seen
    may not be the only one. One hit then asks (`ambiguous_in_class`, the one candidate
    offered) rather than binds, and every ask carries `instance_list_truncated: True`."""
    best: dict[tuple[str, str], InstanceCandidate] = {}
    for c in candidates:
        if _carries_word(identifier, c):
            k = (c.class_uri, c.instance_id)
            if k not in best or c.score > best[k].score:
                best[k] = c
    hits = sorted(best.values(), key=lambda c: c.instance_id)
    if not hits:
        return None
    if len(hits) == 1 and not list_truncated:
        c = hits[0]
        return InstanceResolutionDecision(
            subject_uri=c.class_uri,
            confidence=UNIQUE_WORD_CONFIDENCE,
            provenance={
                "instance_resolved": True,
                "instance_match": "unique_word",
                "instance_provider": c.provider,
                "instance_n": 1,
                "instance_id": c.instance_id,
                "instance_label": c.label,
                "instance_score": c.score,
                **({"instance_matched_on": c.matched_on} if c.matched_on else {}),
            },
        )
    offered = [
        {
            "instance_id": c.instance_id,
            "class_uri": c.class_uri,
            "label": c.label,
            "score": c.score,
            **_matched_on_of(c),
        }
        for c in hits
    ]
    classes = sorted({c.class_uri for c in hits})
    _cut = {"instance_list_truncated": True} if list_truncated else {}
    if len(classes) == 1:
        return InstanceResolutionDecision(
            subject_uri=classes[0],
            confidence=0.0,
            provenance={
                "instance_resolved": False,
                "instance_match": "ambiguous_in_class",
                "instance_n": len(hits),
                "instance_class_uri": classes[0],
                "instance_score": max(c.score for c in hits),
                "instance_top_candidates": offered,
                **_cut,
            },
        )
    return InstanceResolutionDecision(
        subject_uri=None,
        confidence=0.0,
        provenance={
            "instance_resolved": False,
            "instance_match": "mixed",
            "instance_n": len(hits),
            "instance_distinct_classes": classes,
            "instance_top_candidates": offered,
            **_cut,
        },
    )


def decide(
    candidates: list[InstanceCandidate],
    *,
    exact_threshold: float = DEFAULT_EXACT_THRESHOLD,
    min_score: float = DEFAULT_MIN_SCORE,
    identifier: str = "",
    class_chains: Optional[Mapping[str, Sequence[str]]] = None,
    list_truncated: bool = False,
) -> InstanceResolutionDecision:
    """Apply the decision table to a candidate list. `list_truncated` (a provider cut its list
    short) reaches only the one-word rule: whole-name matches bind exactly as before."""
    above_floor = [c for c in candidates if c.score >= min_score]

    # SPECIFICITY GATE. A candidate only survives if the extracted identifier names
    # a whole segment of it. Applied BEFORE ranking on purpose: this is not a
    # tie-break between plausible candidates, it is a statement that a token which
    # merely appears inside a name does not identify anything. Skipped when no
    # identifier reached us, so existing callers that do not pass one are unchanged.
    # ORDER MATTERS: the empty check runs FIRST. Placing the gate above it made an
    # EMPTY PROVIDER RESULT report `not_specific` — a rejection's name on a result where
    # nothing was rejected (n=0, rejected_n=0), which is precisely what hid the fan-out
    # starvation bug: the vocabulary said "the token is not a name" when the truth was
    # "the phone book was never asked a question it could answer."
    if not above_floor:
        return InstanceResolutionDecision(
            subject_uri=None,
            confidence=0.0,
            provenance={
                "instance_resolved": False,
                "instance_match": "empty",
                "instance_n": len(candidates),
            },
        )

    if identifier:
        # RULED 2026-10-16: the gate also sees the name that actually matched. The 2026-08-30
        # rule is unchanged (a WHOLE segment, never a substring); only the set of strings it
        # is applied to grows. `matched_on` is trusted exactly as `label` is: both are the
        # provider's word. The case: CSI-5002 matched by part number "PN-8802" while its label
        # ends "seal kit." -- the label's terminal name is "kit", so the gate refused a
        # candidate the identifier named exactly.
        specific = [c for c in above_floor if passes_candidate_specificity(identifier, c)]
        if not specific:
            # RULED 2026-12-03: one word of a phrase label names a lone visible thing. Reached
            # only when the gate above refused every candidate, and over ALL candidates.
            _word = _one_word_decision(identifier, candidates, list_truncated)
            if _word is not None:
                return _word
            return InstanceResolutionDecision(
                subject_uri=None,
                confidence=0.0,
                provenance={
                    "instance_resolved": False,
                    # A DISTINCT reason, not folded into `empty`: the phone book DID
                    # know things, and refused them because the token is not a name.
                    # Folding it into "empty" would hide the gate's every action.
                    "instance_match": "not_specific",
                    "instance_n": len(candidates),
                    "instance_rejected_n": len(above_floor),
                    "instance_identifier": identifier,
                    # RULED 2026-11-21: the merge records WHICH match was refused and why.
                    "instance_rejected_top": [
                        {
                            "instance_id": c.instance_id,
                            "label": c.label,
                            "class_uri": c.class_uri,
                            "score": c.score,
                            "why": specificity_refusal(identifier, c),
                        }
                        for c in sorted(above_floor, key=lambda c: c.score, reverse=True)[:3]
                    ],
                },
            )
        above_floor = specific

    if not above_floor:
        return InstanceResolutionDecision(
            subject_uri=None,
            confidence=0.0,
            provenance={
                "instance_resolved": False,
                "instance_match": "empty",
                "instance_n": len(candidates),
            },
        )

    # RULED 2026-10-15 (Chris): CROSS-CLASS ON ONE rdfs:subClassOf CHAIN -> THE MOST SPECIFIC
    # CLASS WINS. PN-8802 is safety#SafetyCriticalItem (CSI-5002) AND pcn#Component, and
    # SafetyCriticalItem rdfs:subClassOf pcn:Component: the same part, seen twice. The
    # ruling's "when both carry the verb asked" needs no verb parameter: the subclass
    # inherits every verb of its ancestor through subClassOf* (find_compatible_verbs walks
    # upward), so the narrower class always carries what the broader one does. Classes NOT
    # on one chain (or whose chain could not be read: `class_chains` empty) are untouched
    # and fall through to today's `mixed` / `ambiguous_in_domain`.
    axis = None
    if class_chains:
        above_floor, axis = narrow_to_most_specific(above_floor, class_chains, identifier)

    decision = _rank_and_decide(above_floor, exact_threshold)
    if axis is not None:
        decision.provenance["instance_class_axis"] = axis
    return decision


def most_specific_class(
    classes,
    chains: Mapping[str, Sequence[str]],
) -> Optional[str]:
    """The ONE class C such that every OTHER class in `classes` is in `chains[C]`.

    `chains` maps a class to itself plus its ancestors. None when there are fewer than two
    distinct classes, when any class lacks a chain, when none qualifies, or when more than
    one does (a cycle). `""` never qualifies and is never in a chain, so a classless
    candidate blocks narrowing: the conservative direction.
    """
    distinct = set(classes)
    if len(distinct) < 2:
        return None
    if any((not c) or c not in chains for c in distinct):
        return None
    winners = [
        c for c in distinct
        if all(o == c or o in chains[c] for o in distinct)
    ]
    return winners[0] if len(winners) == 1 else None


# RULED 2026-10-16 (Chris): `PN_9001`, `PN-9001` and `pn 9001` are ONE identifier -- case-fold,
# collapse runs of `-`, `_` and whitespace -- "same as saf's provider already does, so the two layers
# agree" (`_PN_SEPARATORS` in safety_agent/instances.py, the same class). Before it, the provider
# offered the normalised hit and this gate refused it: `PN_9001` is ONE segment, so it named no whole
# segment of `PN-9001`. APPLIED TO `matched_on` ONLY, the field that says what the provider matched;
# ids and labels keep the 2026-08-30 segment rule unchanged.
_IDENTIFIER_SEPARATORS = re.compile(r"[\s_\-]+")


def normalise_identifier(text: str) -> str:
    return _IDENTIFIER_SEPARATORS.sub("-", (text or "").strip().casefold())


def passes_candidate_specificity(identifier: str, c: InstanceCandidate) -> bool:
    """The specificity gate for ONE candidate: the identifier names a whole segment of its id,
    its label, or the string its provider says it matched on -- or equals that string once both
    are normalised (`normalise_identifier`)."""
    return not specificity_refusal(identifier, c)


#: An English possessive on a phrase word (`publog's p_cage`): grammar, not part of the word.
_POSSESSIVE = re.compile(r"['\u2019]s(?=\s)", re.IGNORECASE)


def _unspelled_phrase_word(identifier: str, c: InstanceCandidate) -> str:
    """The first WORD of the identifier's phrase, before its last word, that the candidate does
    not spell (some segment of it is in none of the candidate's label, id or matched_on), or ""
    when every such word is spelled or the identifier is not a phrase. Ruled 2026-11-26: one
    word of a longer name is not the named thing."""
    words = _POSSESSIVE.sub("", (identifier or "").strip()).split()
    # The separator rule (ruling 1) on both sides here too: `publog_lake` is `publog-lake`.
    spelled: set[str] = set()
    for text in (c.label, c.instance_id, c.matched_on):
        spelled.update(normalise_identifier(seg) for seg in _segments(text))
    for word in words[:-1]:
        if not {normalise_identifier(seg) for seg in _segments(word)} <= spelled:
            return word
    return ""


def specificity_refusal(identifier: str, c: InstanceCandidate) -> str:
    """"" when the gate passes the candidate (rules a, b, c above); otherwise why it did not."""
    kind = _own_kind_word(c.class_uri)
    unspelled = _unspelled_phrase_word(identifier, c)
    why = ""
    for text in (c.label, c.instance_id, c.matched_on):
        if not text:
            continue
        # a and b: the normalised identifier against the normalised text, both sides (2026-11-26).
        miss = _name_match(identifier, text, kind)
        if not miss:
            return ""
        # c. QUALIFIED: only against a single-segment text, never a phrase's last word, and
        # only when the candidate spells every word of the phrase before the name.
        if not _WHITESPACE.search(text.strip()) and passes_segment_specificity(identifier, text):
            if not unspelled:
                return ""
            miss = (f"{miss}; {unspelled.casefold()!r} of the phrase is not in the candidate, and "
                    f"one word of a longer name is not the named thing")
        why = why or miss
    if c.matched_on and normalise_identifier(identifier) == normalise_identifier(c.matched_on):
        return ""
    return why or "no candidate text to compare"


def rejected_match_note(provenance: Mapping) -> str:
    """One sentence naming the top refused claimant and why; "" unless the lookup was
    `not_specific` and recorded a rejected claimant."""
    if (provenance or {}).get("instance_match") != "not_specific":
        return ""
    top = provenance.get("instance_rejected_top") or []
    if not top:
        return ""
    t = top[0]
    kind = re.split(r"[#/]", t.get("class_uri") or "")[-1]
    return (f"The instance lookup found '{t.get('label') or t.get('instance_id')}' "
            f"({kind}) and refused it: {t.get('why')}.")


def narrow_to_most_specific(
    candidates: list[InstanceCandidate],
    chains: Mapping[str, Sequence[str]],
    identifier: str = "",
) -> tuple[list[InstanceCandidate], Optional[dict]]:
    """Keep only the most specific class's candidates when the classes share one chain."""
    classes = {c.class_uri for c in candidates}
    if len(classes) < 2:
        return candidates, None
    kept = most_specific_class(classes, chains)
    if kept is None:
        return candidates, None
    # THE AXIS NEVER NARROWS TO A CLASS THE GATE WILL EMPTY. Measured 2026-10-16: with the
    # narrowing first, a SafetyCriticalItem whose names the identifier does not segment-match
    # displaced the Component that does, and the gate then refused the survivor (`not_specific`
    # where the base answered `ambiguous_in_domain`). The subclass wins only when it has a
    # candidate the gate keeps; otherwise nothing narrows and the base answer stands.
    if identifier and not any(
            c.class_uri == kept and passes_candidate_specificity(identifier, c) for c in candidates):
        return candidates, None
    narrowed = [c for c in candidates if c.class_uri == kept]
    return narrowed, {
        "kept_class": kept,
        "dropped_classes": sorted(classes - {kept}),
        "dropped_n": len(candidates) - len(narrowed),
    }


def _matched_on_of(c: InstanceCandidate) -> dict:
    """`matched_on` rides on a menu candidate only when the provider set it, so a candidate from
    a provider that never sets it keeps the exact dict it had before a slot could bind on it."""
    return {"matched_on": c.matched_on} if c.matched_on else {}


def _rank_and_decide(
    above_floor: list[InstanceCandidate], exact_threshold: float
) -> InstanceResolutionDecision:
    # The fan-out asks two terms, so one instance can arrive twice: dedupe by
    # (class, instance) keeping the best score. That is not a tie.
    best: dict[tuple[str, str], InstanceCandidate] = {}
    for c in above_floor:
        k = (c.class_uri, c.instance_id)
        if k not in best or c.score > best[k].score:
            best[k] = c
    above_floor = list(best.values())
    above_floor = sorted(above_floor, key=lambda c: c.score, reverse=True)
    top = above_floor[0]

    # RULED 2026-10-15 (Chris): A SAME-CLASS TIE ASKS. Two or more DISTINCT instance_ids of
    # ONE class sharing the top score used to take the first silently (exact and single-class
    # fuzzy branches). Checked BEFORE the exact branch. `subject_uri` is the CLASS on
    # purpose: the class is decided and /resolve routes on it; only the instance is not.
    # /fill_slots binds only when `instance_resolved` is true and builds its menu from
    # `instance_top_candidates`. Cross-class ties of UNRELATED classes are unchanged
    # (`mixed` / `ambiguous_in_domain`).
    tied = [c for c in above_floor if abs(c.score - top.score) <= 1e-9]
    if len({c.instance_id for c in tied}) > 1 and len({c.class_uri for c in tied}) == 1:
        return InstanceResolutionDecision(
            subject_uri=top.class_uri,
            confidence=0.0,
            provenance={
                "instance_resolved": False,
                "instance_match": "ambiguous_in_class",
                "instance_n": len(above_floor),
                "instance_class_uri": top.class_uri,
                "instance_score": top.score,
                "instance_top_candidates": [
                    {
                        "instance_id": c.instance_id,
                        "class_uri": c.class_uri,
                        "label": c.label,
                        "score": c.score,
                        **_matched_on_of(c),
                    }
                    for c in sorted(tied, key=lambda c: c.instance_id)
                ],
            },
        )

    if top.score >= exact_threshold:
        return InstanceResolutionDecision(
            subject_uri=top.class_uri,
            confidence=1.0,
            provenance={
                "instance_resolved": True,
                "instance_match": "exact",
                "instance_provider": top.provider,
                "instance_n": 1,
                "instance_id": top.instance_id,
                "instance_label": top.label,
                "instance_score": top.score,
                **({"instance_matched_on": top.matched_on} if top.matched_on else {}),
            },
        )

    distinct_classes = {c.class_uri for c in above_floor}
    if len(distinct_classes) == 1:
        return InstanceResolutionDecision(
            subject_uri=top.class_uri,
            confidence=min(0.9, top.score + 0.05),
            provenance={
                "instance_resolved": True,
                "instance_match": "fuzzy",
                "instance_provider": top.provider,
                "instance_n": len(above_floor),
                "instance_id": top.instance_id,
                "instance_label": top.label,
                "instance_score": top.score,
                **({"instance_matched_on": top.matched_on} if top.matched_on else {}),
            },
        )

    return InstanceResolutionDecision(
        subject_uri=None,
        confidence=0.0,
        provenance={
            "instance_resolved": False,
            "instance_match": "mixed",
            "instance_n": len(above_floor),
            "instance_distinct_classes": sorted(distinct_classes),
            "instance_top_candidates": [
                {
                    "instance_id": c.instance_id,
                    "class_uri": c.class_uri,
                    "label": c.label,
                    "score": c.score,
                    **_matched_on_of(c),
                }
                for c in above_floor[:3]
            ],
        },
    )


# ---------------------------------------------------------------------------
# Structural abstention gate (ADR-0026 abstention-gate arc, 2026-07-03)
# ---------------------------------------------------------------------------
# THE PROBLEM this closes: when the LLM extracts an `instance_identifier`
# but the phone-book fan-out finds nothing, the resolver used to fall back
# to the LLM's CLASS guess unconditionally. So whether a query naming a
# non-existent specific individual (e.g. "foo.bar.zzz_nope") ABSTAINS or
# gets a confident-but-wrong class answer rode entirely on the LLM's
# sampling — the no-margin, LLM-mediated gate.
#
# THE RULING (see [[project_abstention_gate_llm_mediated]]): the
# discriminator between "you named a real-looking individual that doesn't
# exist" (abstain, actionably) and "you used a generic term the extractor
# over-eagerly flagged as an identifier" (class-fallback is correct) is
# STRUCTURAL — never another LLM judgment (that would rebuild the no-margin
# gate one layer up). It is policy over two DETERMINISTIC signals:
#   1. Identifier FORM  — does the token look like a specific named
#      individual (namespace-qualified / dotted / coded), or a plain
#      generic word?  (`is_instance_shaped`)
#   2. Recorded RESOLUTION FACT — did the providers get asked and cleanly
#      return nothing (`instance_match == "empty"`), as opposed to an
#      infra non-answer (timeout / error / no_providers)?
#
# Both signals are facts already on the table (the form of the extracted
# identifier; the provenance the decision table above recorded). The gate
# is a pure function over them — no cluster, no model, exhaustively
# testable. This is ALSO the shared form-discrimination primitive Hole 2
# ([[resolve-instance-provider-gap]], the identifier-form-mismatch /
# token-subset matching) will consume — built once here, on purpose, so
# the form check is not written twice.

# `instance_match` values that mean "providers answered cleanly and the
# registry genuinely does not know this token." Distinct from the infra
# non-answers (timeout / error / no_providers) where we did NOT get a
# trustworthy "no" — those must NOT be reported to the user as not-found.
_GENUINE_NOT_FOUND_MATCHES = frozenset({"empty"})

# Structural markers of a specific named individual (vs a generic class
# term). Namespace colons (urn:li:dataset:…) and dotted qualification
# (foo.bar.baz) are the unambiguous ones; a coded single token bearing
# digits or an ALLCAPS/hyphenated segment (NSN-123, DMC-XYZ_A) is the
# next tier. A plain natural-language word or phrase ("mechanics",
# "customer records") is deliberately NOT instance-shaped.
_DOTTED_QUALIFIED = re.compile(r"\w\.\w")
_CODED_SEGMENT = re.compile(r"[A-Z0-9]{2,}[-_/]")


def is_instance_shaped(identifier: str) -> bool:
    """Deterministic FORM discriminator (signal #1 of the abstention gate).

    True when ``identifier`` carries the STRUCTURE of a specific named
    individual — a namespace-qualified URN, a dotted qualified name, or a
    coded token (embedded digits / ALLCAPS-hyphen segment). False for a
    plain natural-language word or phrase, which is what a generic class
    term looks like when an over-eager extractor mislabels it as an
    identifier.

    Conservative by design: the safe failure direction is a FALSE
    (generic-looking → class-fallback → current LLM-mediated behavior).
    A false-positive here would wrongly abstain on a real class query, so
    we only return True on unambiguous structure. Multi-word phrases are
    treated as generic (they degrade to class-fallback), which is the
    intended conservative posture — this gate exists to catch the
    clearly-coded ``foo.bar.zzz_nope`` shape, not to abstain broadly.
    """
    s = (identifier or "").strip()
    if not s:
        return False
    # A namespace colon is unambiguous and can't contain whitespace.
    if ":" in s and " " not in s:
        return True
    # Remaining structural signals only apply to a single (whitespace-
    # free) token; a phrase with spaces reads as natural language.
    if " " in s:
        return False
    if _DOTTED_QUALIFIED.search(s):
        return True
    if any(ch.isdigit() for ch in s):
        return True
    if _CODED_SEGMENT.search(s):
        return True
    return False


#: The reason a name abstains with when a provider OUTSIDE the asked domains resolves it.
#: Existing wire vocabulary (the supervisor's and the gateway's fallback reasons), not a new code.
OUT_OF_DOMAIN_REASON = "domain_scope_excluded"


def decide_instance_abstention(
    identifier: Optional[str],
    instance_subject: Optional[str],
    instance_match: str,
    *,
    resolves_out_of_domain: bool = False,
) -> Optional[str]:
    """The structural abstention gate — policy over the two recorded facts.

    Returns ``"instance_not_found"`` when the query named a specific
    individual (form: ``is_instance_shaped``) that the phone book was
    asked about and genuinely does not know (fact:
    ``instance_match == "empty"``). In that case the caller must ABSTAIN
    with an actionable message rather than fall back to the LLM's class
    guess.

    Returns ``None`` — keep the LLM class guess (current behavior) — in
    every other case:
      * the instance actually resolved (not an abstention at all),
      * an INFRA non-answer (timeout / error / no_providers): we did not
        get a trustworthy "no", so we must not tell the user "no provider
        knows it",
      * the identifier is NOT instance-shaped: a generic term the
        extractor over-eagerly flagged — class-fallback is the correct
        answer, and abstaining would wrongly refuse a valid class query.

    NO LLM. NO network. A pure decision over (form, recorded-fact).
    """
    if instance_subject is not None:
        return None  # resolved upstream — nothing to abstain about
    if instance_match not in _GENUINE_NOT_FOUND_MATCHES:
        return None  # infra non-answer, not a clean not-found
    if not is_instance_shaped(identifier or ""):
        return None  # generic term mislabeled as identifier → class-fallback
    # KNOWN, BUT NOT HERE. MEASURED 2026-11-16: a notice id asked with three active domains
    # drew "instance not found" while the one provider that knew it exactly (score 1.0) sat in
    # a fourth domain the caller holds but had not made active. Its claim was demoted (correctly:
    # an out-of-domain hit is a candidate, not an authority), and this gate then said nobody
    # knows the name, which is false and sends the caller to check their spelling. The name is
    # still NOT resolved here; only the reason changes, and every gate above still comes first.
    if resolves_out_of_domain:
        return OUT_OF_DOMAIN_REASON
    return "instance_not_found"


def instance_not_found_message(identifier: str) -> str:
    """The ACTIONABLE abstention text (honest-empty is only honest if it
    tells the user what to do). Names the exact token and the next step —
    a bare "UNKNOWN" would leave the user with nowhere to go."""
    return (
        f"No provider in the mesh recognizes '{identifier}'. It has the "
        f"form of a specific named item, but the instance registry "
        f"returned no match. Check that the identifier is exact, or ask "
        f"about its general category instead of the specific instance."
    )


def instance_out_of_domain_message(identifier: str, domains: Optional[list] = None) -> str:
    """The actionable text when the name resolves only outside the asked domains. Says the name
    is known, names where (the resolving provider's declared domains; none named when that is
    empty), and the next step. Not "no provider recognizes it": that would be false."""
    names = sorted({d for d in (domains or []) if d})
    if not names:
        tail = " Ask again with the domain it belongs to active."
    elif len(names) == 1:
        tail = f" It resolves in {names[0]}. Ask again with that domain active."
    else:
        tail = f" It resolves in {', '.join(names)}. Ask again with one of those domains active."
    return (
        f"'{identifier}' is a known item, but not in the domains this question was "
        f"asked in, so it was not used to answer.{tail}"
    )


# ── ONE IDENTIFIER NAMESPACE, ONE CLAIMANT. RULED 2026-10-12 (architect, lane/saf's Q3). ──
#
# "An identifier namespace (a prefix pattern) is claimed by exactly one engine, declared in that
# engine's registration. A resolver refuses a fuzzy match across namespaces."
#
# MEASURED on sandbox, rev e977c32b, engine-o's own `/resolve_instance` (the pcn provider):
#
#     'HAZ-1004' -> HX3120004Q    0.556   matching blocks 'h', '1', '004'
#                   AZV5001RA4-7  0.5     matching blocks 'az', '00', '4'
#     'HAZ-1003' -> (nothing)             0.444 and 0.4: the trailing '3' matches neither
#
# Two part numbers sharing three characters with a hazard id cleared the pcn floor on a difflib
# ratio, put `pcn#Component` beside `safety#Hazard` in SUSTAINMENT, and `ambiguous_in_domain`
# refused a hazard that Engine S resolves exactly. HAZ-1003 bound and HAZ-1004 did not because of
# ONE DIGIT. Neither scorer is wrong about its own vocabulary, and no floor inside engine-o's
# scorer separates 0.556 from its genuine fuzzy hits -- so, as with domain scoping, the rule
# lives here, where every provider's claim is seen at once.
#
# THE OWNER'S DECLARATION IS THE ONLY SOURCE. Nothing here names a prefix or an engine: the
# namespaces come from the `id_namespaces` each provider declared at registration. A provider
# that declares none claims no namespace and loses nothing.
#
# FUZZY IS REFUSED, EXACT IS NOT. A non-owner's candidate whose name IS the term (label or IRI
# local name, case-insensitive) is kept: that is a real second claim on the same string, and the
# ask that follows is the right answer. What is refused is a near-miss in someone else's namespace.

_NS_TOKEN_SPLIT = re.compile(r"[\s,;:()\[\]{}<>'\"?!]+")


def declared_id_namespaces(value) -> list[str]:
    """A provider's declared namespaces, read off its registry row.

    Only a LIST of strings is a declaration. A bare string is refused rather than iterated:
    ``list("HAZ-")`` is ``['H', 'A', 'Z', '-']``, four one-character prefixes that would claim
    every identifier beginning with H or A -- the container-traded-for-elements defect. Blank and
    whitespace-bearing entries are dropped: an empty prefix would claim every identifier.
    """
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for p in value:
        if isinstance(p, str):
            p = p.strip()
            if p and not any(ch.isspace() for ch in p):
                out.append(p)
    return out


def claimed_namespaces(terms, resolvers) -> dict[str, frozenset[str]]:
    """``{prefix: providers that declared it}`` for each declared prefix that some token of some
    lookup term begins with (case-insensitive). More than one provider under one prefix is a
    CONTESTED namespace; every declarer is treated as an owner, and the caller names it."""
    owners: dict[str, set[str]] = {}
    for r in resolvers or []:
        for p in declared_id_namespaces(r.get("id_namespaces")):
            owners.setdefault(p.upper(), set()).add(r.get("provider") or "unknown")
    if not owners:
        return {}
    tokens = {tok.upper() for t in terms or [] for tok in _NS_TOKEN_SPLIT.split(str(t or "")) if tok}
    return {p: frozenset(o) for p, o in owners.items() if any(tok.startswith(p) for tok in tokens)}


def _name_is_term(c: "InstanceCandidate", names: set[str]) -> bool:
    local = str(c.instance_id or "").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
    return str(c.label or "").strip().lower() in names or local.strip().lower() in names


def refuse_cross_namespace(candidates, *, terms, resolvers):
    """Drop every candidate a NON-OWNER offered fuzzily for a term in a declared namespace.

    Returns ``(kept, refused, claimed)``. ``claimed`` is :func:`claimed_namespaces`'s answer, so
    the caller can log what decided it; when it is empty nothing is refused."""
    claimed = claimed_namespaces(terms, resolvers)
    if not claimed:
        return list(candidates), [], {}
    owners = set().union(*claimed.values())
    names = {str(t).strip().lower() for t in terms or [] if str(t or "").strip()}
    kept, refused = [], []
    for c in candidates:
        (kept if c.provider in owners or _name_is_term(c, names) else refused).append(c)
    return kept, refused, claimed
