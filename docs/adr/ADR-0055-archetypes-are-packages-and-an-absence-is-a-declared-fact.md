# ADR-0055 — Archetypes are packages, and an absence is a declared fact

> **An absence is rendered as a declared fact and is assertable from outside.**

That sentence is the contract, and it was **found by measuring the four existing cards rather than
proposed** — see §1, which is also this ADR's most useful section, because the list it replaces was
wrong.

**Status:** **ACCEPTED 2026-09-18**, after review against the code by `cortex-ui-60` — reviewer
assigned by the architect, not by this document. They supplied §1's measurement, refused one claim
of the original packet (which is §4's boundary), and their review produced four findings folded
before ratification, **one of which made the ADR true rather than merely better**: §5's parity seal
pointed at fixtures that do not exist. **Extraction and registration only — no card changes
appearance, and the parity seal is what makes that checkable rather than promised, once step 1 has
produced fixtures for it to run.**
**Date:** 2026-09-18
**Deciders:** Architect (the fork in §4, the reviewer assignment, the OpenUI reading), Platform team
**Related — cited `repo:ADR-NNNN`, per the 2026-09-16 convention:**
  - [`docs/runbooks/adding-an-archetype.md`](../runbooks/adding-an-archetype.md) — the six sites
    this ADR turns into one package plus one row.
  - [`iagent:ADR-0054`](ADR-0054-data-classes-every-write-declares-what-it-is.md) §2 — declaration
    per store, and the shapes-are-not-the-schema rule. §3's row is that pattern at the presentation
    layer.
  - [`docs/rulings/README.md`](../rulings/README.md) — **R-075** (*if a message string enumerates
    anything, the enumeration is a field*) and **R-076** (*a producer can do the right thing,
    document it, and the consumer is never written*). §2's contract is R-075 generalised from a
    message to a card, and §5's mirror is what keeps R-076 from happening to a contributed package.
  - [`principles/a-search-by-name-finds-prose-about-the-name.md`](../principles/a-search-by-name-finds-prose-about-the-name.md)
    — §1's inversion is that law's sibling: a list checked against the names you expect returns your
    expectation.

---

## Context — the funnel is a person, and the sites are why

`adding-an-archetype.md` names six sites for one archetype, spread across two repos. Every one is
an edit, none is an addition, and the result is that **a contribution cannot be made by anyone who
does not already know all six.** The bottleneck is not review capacity; it is that the work has no
shape a contributor can hand over.

The backend half shows it plainly. `agent_fleet/presentation_agent/main.py::_PROJECTED_ARCHETYPES`:

```python
#: output_uri -> (archetype, payload key, extra passthrough fields)
```

**A tuple table, hand-kept**, and the defect it has already produced is on the record: four
passthrough tuples predating the verdict field, each correct when written. That is
`iagent:ADR-0054`'s subject at the presentation layer — **a population maintained rather than
derived** — and the fix is the same one: a declared row per archetype, read rather than edited.

## 1. THE CONTRACT WAS MEASURED, AND THE MEASUREMENT INVERTED THE PROPOSAL

**This section is first because it is the finding.** The packet that opened this work named four
shared "honesty primitives" to lift into a library: a three-state verdict, `UnreadFields`, a *no
direction stated* legend, a disclosure strip. `cortex-ui-60` counted them in the code:

| proposed primitive | present in |
|---|---|
| three-state verdict (favourable/adverse) | **1 of 4** — `ContributionRanking` only |
| "no direction stated" legend | **2 of 4** |
| disclosure strip | **1 of 4** — `AttemptFailed`, added 2026-09-15 |
| `UnreadFields` | **0 of 4** |

**On that list this was an INVENTION dressed as an extraction**, and the ADR would have imposed a
shared contract on cards that never had one while citing four instances it did not have.

**`UnreadFields` was a category error and is worth naming separately.** It is not a card feature
and no card implements it: it is a single HUD panel, mounted once in detailed mode, that reads
**every** component on an artifact and reports keys no archetype declared. **A library cannot lift
from the cards what was never in them.** It is an artifact-level instrument that sits *beside* the
library — see §4.

### What the four actually share, derived rather than checked

Every one of the four emits **named, machine-readable attributes for what it could not say**:

    ContributionRanking   data-no-verdict · data-legend-unjudged · data-legend-partial
    AskCard               data-free-text-reason · data-pick-refused · data-ask-abstained
    CompetingMeasures     data-refused · data-unavailable · data-incomplete · data-spread-unreported
    AttemptFailed         data-failure-untraced · data-flag-standing · data-route-status

> **AN ABSENCE IS RENDERED AS A DECLARED FACT AND IS ASSERTABLE FROM OUTSIDE.** Each card names the
> specific thing it could not do, **in its own vocabulary**, on a surface a test can read.

**AND THE PRIMITIVE IS ALREADY MORE GENERAL THAN THE FOUR, WHICH IS BETTER EVIDENCE THAN THE FOUR
WERE.** `InterpretationStrip` — **not an archetype card** — emits `data-slot-refused`,
`data-refused-reason` and `data-slot-outcome`. So "every one of the four" *understates* the
population: the primitive is present on a surface outside the set, which is what a thing **found**
looks like rather than a thing **imposed**.

It also forecloses a reading a later maintainer would otherwise reach: **the primitive does not
originate with archetype cards.** §4 scopes where the LIBRARY applies; it does not scope where the
primitive lives, and those are different claims.

**That is an extraction with four instances, and it is a stronger contract than the list it
replaces** — because it constrains what a contributor must **declare** rather than what they must
**render**. A card that invents its own absence vocabulary still satisfies it; a card that draws a
confident thing over a missing input does not, whatever primitives it composed.

**The three-state verdict is a SPECIALISATION of it that one card needed.** So the packet's four
primitives are not discarded: they become **optional specialisations a package composes when its
archetype needs them**, and only the declared-absence mechanism is mandatory.

### The method note — why a COUNT could not have caught the worst item

`UnreadFields` scored **0 of 4**, and a zero in that table reads as **"rare"**. The truth was
**"not that kind of thing"** — a HUD panel over the whole artifact, which no card could implement
and therefore no card was ever going to score on.

> **A COUNT CANNOT DISTINGUISH *RARE* FROM *NOT THAT KIND OF THING*.** Only asking what the thing
> IS can, and that requires the code open.

**That is the whole argument for gating this draft on a measurement rather than on a review
afterwards.** A reviewer scoring the drafted list would have produced the same `0 of 4` and the
same wrong reading — the item would have survived review by being *counted*. The reviewer's own
framing, and it is the sharpest thing to come out of this exchange.

**AND THE INVERSION IS ITSELF THE FINDING, WHICH IS WHY IT IS RECORDED RATHER THAN QUIETLY
CORRECTED.** The list came from a packet's expectation; the code said otherwise; and a list checked
against the names you expect returns your expectation. This ADR would have shipped four citations
that did not exist had the measurement been skipped — and the measurement was made a precondition
of drafting precisely because the packet could not know its own answer.

## 2. Decision — an archetype is a package

One directory per archetype, both halves in it:

| file | what it is |
|---|---|
| `contract.ts` | the typed payload the card reads, and its validator — `ok` or `refused` |
| `Card.tsx` | the component |
| `fixtures/` | fixtures **DISCRIMINATING AGAINST THE CARD'S DECLARED ABSENCES — each flips at least one.** And **a card with a claim no attribute names may not be packaged until it declares one** (amended 2026-09-18; see the worked case). **They do not exist yet** — see the measurement below |
| a row in `policy/archetypes/<id>.yaml` | the backend half, declared rather than edited |

**The library provides the declared-absence mechanism** — the way a card names what it could not
say, and the way a test reads it. **It does not provide the vocabulary**: `data-spread-unreported`
is `CompetingMeasures`' word for its own gap and no library could have guessed it. The mechanism is
shared; the words are the package's.

> ⛔ **"THE WORDS ARE THE PACKAGE'S" IS AN ASPIRATION UNTIL A COLLISION RULE MAKES IT TRUE.**
> `data-refused` is emitted by **both** `CompetingMeasures.tsx` and `InterpretationStrip.tsx`
> today. Nothing prevents two packages choosing one word, and **a seal asserting `data-refused`
> matches either surface** — so the declared-absence seal would be satisfiable by somebody else's
> absence, which is a green that means nothing.
>
> **The contract carries a collision rule: the assertion is SCOPED TO THE CARD's subtree**, not to
> the document. Namespacing the attribute per archetype is the alternative and is worse — it makes
> the vocabulary the library's after all, which is the thing §2 just said it is not.

### `fixtures/` DOES NOT EXIST TODAY, and the sequence has to build it

**Measured 2026-09-18: there is not one `fixtures/` directory anywhere in cortex-ui.** Payloads
live as **inline literals inside test files**.

**This is the same category as §3's row and it gets the same sentence, because the consequence here
is larger.** §5's parity seal is written as though it *"runs the EXISTING fixtures through the new
card"*, and §6 lists *"the fixture discriminates"* as a seal — **both read as pointing at an
artifact, and the artifact has to be extracted from inline literals first.** A safety argument
resting on something that does not exist is not a weaker argument; it is not yet an argument.

**So the extraction of fixtures is a step in §8's sequence rather than an assumption of §5**, and
until it lands `replaces` has no parity seal to run. Said here rather than left for whoever
discovers it while writing the first replacement.

**Registration is one call and the registry is DERIVED.** `defineArchetype({ id, contract, Card })`
in the package; the registry is the list of packages, **never a hand-kept array**.
`DERIVED_BINDINGS` and `PRESENTATION_CAPABILITIES` are read from the rows, so **the mirror seal
covers a contributed archetype the day it lands** rather than the day someone remembers to add it.

An engine author writes exactly one thing: **a `rendersAs` row binding an output class to an
archetype id.** If the id is not registered, Contract D's unrenderable check refuses **at
registration**, not at the card.

## 3. `policy/archetypes/<id>.yaml` — the row, and it is new

**Measured 2026-09-18: `policy/archetypes/` does not exist.** This is an addition, not a move, and
saying so matters because "make it a row" reads as relocation.

The row carries what the tuple at `presentation_agent/main.py::_PROJECTED_ARCHETYPES` carries — archetype, payload key, passthrough
fields — as **data the presentation agent reads**. That is `iagent:ADR-0054` §2's declaration-per
-store at this layer.

**"BY CONSTRUCTION" MEANS THE TUPLE TABLE IS REPLACED, NOT PARALLELED, and the distinction is the
whole of it.** A row per archetype *beside* a surviving tuple table closes nothing: the next
archetype is added with a tuple and no row, exactly as the last four were, and the ADR would have
bought a second place to maintain the same fact. So:

* the passthrough is **read from the rows**, and there is **no tuple to add**;
* a field a card reads that no row declares is a **red**, not a review comment;
* **and a seal asserts the tuple table is gone** rather than assuming it — because "we removed it"
  is a claim about a moment and the seal is a claim about every commit after it.

Without that third point the first two are a convention, and this ADR exists because a convention
is what the six sites already were.

## 4. THE BOUNDARY — this library is for PAYLOAD-BOUND components only

**Ruled 2026-09-18, on `cortex-ui-60`'s refusal of the original claim.** The packet wanted the ADR
to say `replaces` is safe *because the contract makes it safe* — same typed payload, same
primitives, existing fixtures through the new card.

**That holds for three of the four. It does not hold for `AttemptFailed`**, which has **no contract
file, no validator, and no payload at all**: it reads `artifact.status`, `artifact.routing` and
`artifact.resolved_intent` through `lib/routing.ts`. Its fixtures are **artifacts**, not payloads.
It is not a payload renderer; it is an **artifact-level surface** that happened to be in the set of
four.

> **So the library is scoped to payload-bound components, and `AttemptFailed` is NOT an instance of
> it.** The first extraction is **three** packages, not four.

`UnreadFields` is the same category — an artifact-level instrument — and sits beside the library
for the same reason.

**WHY NOT A SECOND SAFETY ARGUMENT NOW.** Covering both kinds would be **one sentence doing two
jobs**, which is exactly what was refused. If a second artifact-level surface ever appears, that is
the day a second and smaller class gets written — **with a case, not in advance**. Both worked cases
in `iagent:ADR-0054` were found by a case rather than by reading the rules, and this ADR declines to
invent the rule before the second instance exists.

## 5. Augment, replace, and select — the three things a contributor does

**AUGMENT is the default and needs no extra declaration.** A new id, a new contract, a new card. An
engine binds to it with a `rendersAs` row and it draws. Nothing existing changes; the mirror seal
gains one row on each side.

**REPLACE is the same package with `replaces: <id>`** — a second implementation of an existing
contract. **The contract is what makes replacement safe**, and now that is a scoped claim: the
contributed card satisfies the same typed payload and the same declared-absence mechanism, and
**the parity seal runs the archetype's fixtures through the new card.**

> **AND `replaces` IS NOT AVAILABLE UNTIL THOSE FIXTURES EXIST** (§2). The mechanism is specified
> here; the artifact it depends on is step 1 of §8. A replacement accepted before then would be
> accepted on a reading rather than on a parity run. Pass, and the registry resolves
the id to the replacement — every `rendersAs` row naming that archetype draws the new card and **no
engine knows**. Fail, and the replacement is refused by name while the original keeps drawing.

Two things a replacement cannot do, and the library refuses both:

* **Change the contract.** A card needing a field the contract does not carry is a **new archetype,
  not a replacement** — the payload would not have it.
* **Skip the mechanism.** A card that draws over a missing input without declaring the absence
  fails the contract's own seal. That is the rule enforced rather than reviewed.

**SELECTION IS A RAIL ROW, NOT LOAD ORDER.** When two packages satisfy one contract, a row in
`policy/archetypes/` names the active implementation **per deployment** — seed plus overlay, like
everything else. Last-registered-wins is `latest` again, and this fleet has already paid for that.

`cortex-ui-60` confirmed from the component side that **nothing in the four resolves a renderer by
load order** — selection reaches a card already made, as an archetype string. So the rail row
changes **who decides**, not how the card is reached, which is what makes it a small change rather
than a rewiring.

## 6. The seals are the funnel

A contribution that passes these does not need the maintainer to look at it; one that does not gets
**a named refusal instead of a review comment.**

| seal | what it refuses |
|---|---|
| contract validates against the row | a card reading a field the row does not declare |
| **no passthrough tuple survives** | an archetype added the old way — the row is the only door, asserted rather than assumed |
| **branches vs. attributes, per card** | a card with decisions the mechanism cannot see — the cheap check, before anyone reads the code |
| **an interaction test, for an interaction-only attribute** | an absence excluded from the fixture seal and then covered by nothing |
| **flips checked PER SUBJECT, against the producer's declared reachability** | a seal asserting an outcome the producer's contract FORBIDS |
| **no ratified attribute survives becoming derivable** | two declarations of one fact, where the flag keeps passing after the string is edited |
| **the fixture discriminates** | a fixture that cannot fail — the decorative-seal problem, and the reason "at least one" is not enough on its own |
| the mirror holds both directions | R-076: a producer doing the right thing with no consumer written |
| declared-absence assertable | a card that draws over a gap without naming it |
| parity, for a `replaces` | a replacement that changes behaviour while claiming not to |

### TWO OF THESE SEALS SPAN TWO REPOSITORIES, and that is a different kind of seal

**"Contract validates against the row" and the mirror both cross a repo boundary** — the contract
is in cortex-ui, the row is in `policy/archetypes/` here. **A cross-repo seal specified without the
following will be written, pass, and mean nothing**, and each item below was found by a failure
rather than by design:

* **It cannot run inside `docker build`.** A seal needing a second repository has to move to the
  job, not the image build.
* **The producer is checked out at a PINNED sha**, or a red is **unattributable** — nobody can tell
  whether the consumer moved or the producer did.
* **There is a no-skip floor**, or a missing checkout reports as a **PASS**. This is the
  skipping-reads-as-passing shape at a repo boundary.
* **The resolved sha is ASSERTED**, not merely available. A baseline that appears only in a failure
  message means a green run says nothing about which producer it measured.

**Where these run and what they pin is part of the sequence, not an implementation detail** — and
the four are carried here because they were paid for, twice by the reviewer's own hand.

**The first three packages are the proof, and the parity seal is what makes "no visual change" a
measurement rather than a promise — once §8 step 1 has produced fixtures for it to run.**

## 7. Rejected alternative — OpenUI, cited with its reader

**Read by the architect, README at `github.com/thesysdev/openui`, 2026-09-18.** A component library
generates a **system prompt**; the model emits **OpenUI Lang as a stream**; a React renderer draws
it. **Its extension point is what the MODEL MAY EMIT** — not what a declared payload may bind to.

Adopting its registry would couple this system to their runtime **and to their reason**, which is a
different problem from the one here: this fleet's cards are drawn by deterministic passthrough from
a declared payload, and the thing being extended is the payload contract.

**It stays a candidate RENDERER for the prose-shaped archetypes, later** — once the library exists,
adopting it is one `Card.tsx` behind a contract, which is the only way to take someone's runtime
without taking their reasons.

> **THE READER IS NAMED BECAUSE A REJECTED ALTERNATIVE DESCRIBED WRONGLY IS WORSE THAN ONE NOT
> NAMED.** The reviewer declined to endorse this characterisation on the grounds that they had not
> read it — *"saying 'that sounds right' about a rejected alternative I have not examined is how a
> citation acquires a confidence nobody earned."* They were right, and the citation carries the
> reader and the date instead.

## 8. Sequence — proposed here, ASSIGNED ELSEWHERE

**This ADR proposes an order. It assigns nobody**, and the first draft did — it named its own
reviewer as the owner of step 1. **A document cannot assign work to its own reviewer**, and who
does each step is the architect's to say, the same way the reviewer role was.

> **ASSIGNED 2026-09-18 BY THE ARCHITECT, recorded here because the assignment is theirs and the
> record is this document's:** `cortex-ui-60` owns **step 1**, the fixtures extraction, and the
> sequence after it as proposed below. **That sentence is a record of a decision made elsewhere,
> not the document making one** — and the distinction is the reason the first draft's version of
> it was wrong.

1. **Extract the fixtures** from the inline literals in the test files, per §2's measurement. This
   is step one because §5's parity seal and §6's discrimination check both depend on it, and
   neither is available until it lands.
2. **Extract the library** from `CONTRIBUTION_RANKING`, `ELICITATION` and `COMPETING_MEASURES` —
   **three packages, not four** (§4). **Zero visual change, with the parity seal as the proof.**
   *Amended 2026-12-22: **two packages**. ELICITATION stays outside the library; see that
   amendment. Step 2 is complete.*
3. **Stand up the cross-repo seals** with their pin, their floor and their asserted sha (§6),
   because a contributed package's gate is a cross-repo gate from its first day.
4. **Build `SOURCE_LEDGER` as the first NEW package through the extension point** — the first
   evidence the extension point is usable by someone who did not build it. **The id is
   `SOURCE_LEDGER`, not `BRIEF`** (settled 2026-09-18): it has **two consumers on day one**, one of
   them a cost review, and a structure named for a brief would have shipped carrying the wrong
   noun. **Gated on the first ARTIFACT carrying the payload, not on the payload being landed** —
   see the third amendment. *Amended 2026-12-22 (second): the gate is a card that draws, not a
   captured artifact.*
5. **Write the contributor runbook FROM that build**, the way `adding-an-engine.md` was written
   from engine-docs and then used to build the next one.
6. **The first team outside this one ships the next package.** That is the measurement that
   matters, and until it happens the funnel has moved rather than opened.

## AMENDMENT 2026-09-18 — discriminating AGAINST WHAT, and a card that cannot say what it decided

**The ADR left "at least one discriminating fixture" undefined, and the reviewer's first act under
step 1 found that it is not one answer for the three cards.** It is two, and the second is a hole
in §5's safety argument.

### The measurement, and the ratio is the diagnostic

| card | conditional branches | machine-readable attributes |
|---|---|---|
| `CompetingMeasures` | 8 | **8** |
| `AskCard` | 13 | **14** |
| **`ContributionRanking`** | **16** | **4** |

For the first two, nearly every decision is externally assertable, so a fixture discriminates
**through the declared-absence mechanism itself** — which is what §6 assumed of all three.

> **A CARD WHOSE BRANCHES FAR EXCEED ITS ATTRIBUTES HAS DECISIONS THE MECHANISM CANNOT SEE.** The
> ratio is now a seal in §6, because it is cheap, it needs nobody to read the code, and **it is the
> number that found this.**

### The hole, concretely

`ContributionRanking`'s sharpest decision is **one character with no attribute.** `signedSet` —
whether a `+` renders — is computed at line 196 and rendered at 244. The card's own comment says
why it matters: on an unsigned set a `+` is a distinction the data cannot support, *"decoration
with a false reading attached."*

**So a replacement that dropped the `signedSet` gating would pass an attribute-level parity seal.**
Every declared absence still declared, the card printing `+` on a set that cannot carry the sign,
and the seal green. **That is the contract being incomplete, not the fixture being hard** — a card
drawing a confident thing over an input that cannot support it is precisely what the mandatory
mechanism exists to catch, and here it does not.

### RULED: the card declares the absences, over the POPULATION and not the instance

The alternative was to make the parity seal compare rendered **text** rather than attributes.
Honest, and every package would pay for it. **Rejected in favour of completing the contract**,
which is smaller and has the better property: the mechanism covers the decision rather than the
seal working around it.

> ⛔ **AND THE RULING IS OVER THE TWELVE, NOT THE ONE.** Declaring `data-unsigned-set` and stopping
> would fix **the branch the review looked at hardest** — a sample, not the population. The gap is
> **twelve** unattributed branches; `signedSet` is the first instance.

So: **derive which of the twelve carry a SEMANTIC CLAIM** — a decision a reader would act on — and
declare an absence for each. **The presentational ones are listed as EXCLUDED, with the reason**,
because an exclusion nobody wrote down is indistinguishable from a branch nobody looked at. Then
the card can be packaged, and its fixtures discriminate against a mechanism that sees every claim.

**This is the third time in one week that fixing the named instance would have been fixing a
sample**, and the third time it was caught by the person about to commit it. The pattern is now
frequent enough to be a habit rather than a save: *the error names an instance; the fix is owed to
the population.*

### And the sequence's first act is the derivation, not the fixtures

**Step 1 cannot honestly begin with fixtures**, because a fixture flips a declared absence and
`ContributionRanking` cannot yet say what one of its sharpest decisions was. The derivation above
comes first, then the declarations, then the fixtures that flip them.

## AMENDMENT 2026-09-18 (step 1 complete) — the fixture seal's boundary, and a ratified attribute that had to go

**Step 1 landed at cortex-ui `7c17470`, 1564 passed.** All three cards derived, declared and
fixtured — and it produced two rulings and two measurements, each of which came out of doing the
work rather than out of reading the ADR.

### 1. RULED: an attribute only an INTERACTION produces cannot be flipped by a payload fixture

§2 requires each fixture to flip a declared absence. **Some absences no payload can reach.**

The worked case is `data-pick-refused` on `AskCard`, and the seal states the reason in its own
exclusion table rather than in a report — quoted here because it is code:

> `"data-pick-refused": "the server refused a pick — a reader ACTION outcome, not a payload
> property. It cannot be flipped by a fixture because no payload produces it; only an interaction
> does."`

**So such an attribute is excluded from the fixture seal BY NAME with that reason, and it needs an
INTERACTION test.** §6 carries both halves.

**Without the sentence the next contributor discovers on their own that "each fixture flips at
least one" cannot reach part of their card** — and at that moment an honest exclusion reads as an
evasion. The exclusion is right; the ADR owed it a home.

### 2. RULED: a ratified attribute that turns out to be DERIVABLE is one to REMOVE

`data-no-menu-unexplained` was ratified — a boolean marking one refusal. Repairing the other two
refusals made it **derivable from `data-ask-refused`**, which carries the reason verbatim. **It is
gone**, not kept beside its source. (Verified absent at `7c17470`.)

> **Two declarations of one fact drift, and the flag is the one that keeps passing after someone
> edits the string.**

**And the rule is about ratified things generally, which is why it is ruled rather than inferred: a
ratification is a claim at a MOMENT, and a later change can turn it into a second copy.** Keeping a
ratified attribute because it was ratified is how a redundant declaration acquires authority — and
the redundant one outlives its source precisely because nothing reads it.

### 3. MEASURED — the ratio's third confirmation, on the healthiest card

§2's gate found **`AskCard` UNPACKAGEABLE**, and it is the card with the **best ratio of the
three**: 13 branches against 14 attributes. Of its three refusal reasons **only one was attributed;
the other two differed from each other and from the first ONLY IN ENGLISH.** Three producer
mistakes, three repairs, **one element a test could not tell apart.**

> **So the ratio ordered the work correctly and closed nothing — for the third time, on the card
> that looked healthiest.** It is a TRIAGE instrument, not a sufficiency one, and §6 should be read
> that way: a good ratio says where to look last, never that there is nothing to find.

### 4. MEASURED — the seal's four properties, each earned by a failure rather than designed

For the contributor runbook (§8 step 5), in the words of the lane that paid for them:

    declares exactly what it names     present where named, ABSENT where not
    flips in both directions          an absence only ever seen present is untested
    leaves the card quiet AND DRAWN    "nothing was missing" and "nothing was drawn" are
                                      identical from outside; the refusal branch forced this
    matches the card's SOURCE          comments stripped first — the seal matched its own prose
                                      about another card's attribute before it matched any code

**The third and fourth were both found by the seal failing on its AUTHOR'S OWN FIXTURES before it
said anything about a component**, which is the direction §6 says matters, arriving unprompted.

The fourth is also the instrument-and-subject shape inside a seal: a check matching `data-` patterns
in a source file matched **its own comment about another card's attribute**. `stripComments` before
the match is the fix, and it is in the code at `7c17470`.

## AMENDMENT 2026-09-18 (third) — the flip property is PER SUBJECT, and one context is not the archetype

**The fourth archetype broke a property the first three could not have tested**, and it was caught
**before** the fixture was written rather than in it.

### The case

`SOURCE_LEDGER` has **two producing contexts**, and their ratified clauses reach different state
sets — verified at source in `agent_fleet/graph_host/rows.py`:

| producer | `refusal` clause | reachable dispositions |
|---|---|---|
| `fin_program_brief` | `named-hole` | **all five** — a refused inner call becomes a named hole |
| `cost_lot_costing_review` | `fail` | **three.** A refused inner call **RAISES**, so no row is ever returned for it, and the two hole terms are **UNREACHABLE BY CONTRACT** |

> ⛔ **SO "EVERY DECLARED ABSENCE FLIPS IN BOTH DIRECTIONS" IS FALSE AS A GLOBAL CLAIM.** Asserting
> that a hole disposition flips on a `fail` producer **asserts an outcome the producer's contract
> forbids** — and the producer's own helper says so: *"a seal asserting all five against it would
> be asserting an outcome the contract forbids."*

**And the consequence reaches the card, not just the seal.** A card that treated a hole-free ledger
as suspicious — or drew a "no absences" affordance **keyed on the archetype rather than on the
payload** — would be wrong on **every cost review**.

### The rule

**The flip property is PER SUBJECT, keyed on whatever determines reachability.** The producer
already exports `reachable_for(refusal)`, deriving the set from the ratified clause, and **the seal
READS it** rather than hand-listing a subset — which is the form that goes stale the day a row's
clause changes.

### THE GENERAL FORM, which is why this is in §6 and not a note on one archetype

> **A property proved on single-context subjects can be false for a multi-context one — and it
> reads as a fact about the ARCHETYPE when it is a fact about one CONTEXT.**

The first three cards each have exactly **one** producing context, so nothing in them could have
distinguished the two claims. **The difference only appears on the subject nobody had yet**, which
means the property was not under-tested; it was untestable, and looked settled for that reason.

### It cost nothing because it arrived before the build, and that was a choice someone made

The constraint was volunteered by the producer's lane before the fixture existed, in their words:
**"I would rather you had it before you build than discover it in a fixture."**

**That sentence is the cheapest correction in this ADR's history and it belongs on the record**,
because a constraint handed over unprompted is the one form of review that costs the reviewer
something and the reviewed nothing. Discovered in a fixture, this would have been a rewrite of the
seal, the fixture and possibly the card.

### Step 2's gate, and why it stays shut

**The `SOURCE_LEDGER` package is NOT started, correctly.** The payload shape is landed and has been
read at source — **and source-verified is not served.** The architect's gate is **the first ARTIFACT
carrying it**, and the producer's lane argued for holding **against their own interest**: their lane
has already shipped a graph that served zero rows behind a green probe.

So the package waits for the pod, the producer's binding waits for the package, and **their mirror
seal stays correctly RED rather than green over a card that cannot draw.** A red that names a real
gap is the honest state; a green over an undrawable card is the failure this ADR's whole seal set
exists to refuse.

## AMENDMENT 2026-10-08 — a declared no-absence is a declared absence fact

**Source.** The 2026-10-08 cortex dispatch, item 2, as quoted in cortex-ui's packet
`2026-10-08-packet-to-lane-1-adr-0055-needs-a-no-absence-amendment.md`: *"SHORTFALL_GRID and DELTA_SET
packages: seal on 'no absence to declare' explicitly (a package with no absence field is still a
package)."* That dispatch conflicted with this ADR's text in two places:
- §1: "only the declared-absence mechanism is mandatory";
- the §2 `fixtures/` row: every fixture flips at least one declared absence.

Recorded here at origin so that the packages and the ADR say the same thing.

### RULED: "none" is a VALUE of the mechanism, declared and checked, never a field left out

- **The mechanism stays mandatory.** A package declares its absences, or it declares
  `noAbsence: { reason }`. Doing neither, or both, is a defect.
  - An empty `absences` without `noAbsence` is refused.
  - `noAbsence` with an empty reason is refused.
- **`noAbsence` is a claim about the card's whole population**, so it is sealed over the
  population and not the instance (the 2026-09-18 ruling, applied to its own negative):
  - Render every fixture and every named capture.
  - Assert that no `data-*` attribute is present on some cards and absent on others.
  - The day one is, the seal is red with "declare it in absences and drop noAbsence".
  - Attributes that only an interaction produces are excluded by name. This is the first
    2026-09-18 (step 1 complete) ruling, unchanged.
- **The §2 `fixtures/` rule ("each flips at least one") applies when `absences` is non-empty.** A
  `noAbsence` package's fixtures each declare `[]`. They discriminate through the population seal
  above, not through a flip.
- **The 2026-09-18 clause stands.** A card with a claim no attribute names may not be packaged
  until it declares one. `noAbsence` *is* the claim that no such decision exists, and the
  population seal is what checks it. It does not exempt a card from that clause.
- **A package with no capture** (DELTA_SET today) carries an arrival arm. It goes red when a capture
  of its archetype lands outside the package's named capture list, so the first real payload
  joins the population instead of passing it by.

### What counts as "a claim no attribute names": the card's own BRANCH, not the content it shows

This answers cortex's open question about SHORTFALL_GRID's `verdict` column. The test is checkable
and is not a judgment about that one card:
- **A value the card displays as it arrived is the producer's claim, not the card's.** A `verdict`
  string rendered in a cell is payload content. The producer owns it, and the producer's own
  seals answer for it.
- **A value the card BRANCHES on is the card's claim**, so it needs an attribute. That covers
  colouring, sorting, hiding, grouping, a different element, or a different message.
  - If SHORTFALL_GRID's render branches on `verdict`, it declares an absence for that branch, and
    `noAbsence` does not apply.
  - If it only prints the value, `noAbsence` stands.
- Cortex can read this off the component source. The population seal also catches the
  attribute-bearing case automatically the day the branch is added.

### Indicator we got this wrong

A `noAbsence` package later turns out to have a reader-relevant branch, and no capture had shown
it varying. The population was too small to be a population. The fix is captures, not a weaker
seal.

## AMENDMENT 2026-12-22 — ELICITATION is a question card and stays outside the library; step 2 is complete at two packages

**Source.** The architect ruled this on 2026-12-22, relayed by Chris, on cortex's ADR inventory of
the same day. The inventory gave ELICITATION the verdict NEEDS AMENDMENT and offered two options:
(a) `defineArchetype` gains a host prop, or (b) ELICITATION is recorded as outside the library.
The architect chose **(b)**. Text drafted by cortex and landed here, because the ADR originates in
this repository.

### RULED: ELICITATION is not an instance of the library

§8 step 2 named three packages: `CONTRIBUTION_RANKING`, `ELICITATION` and `COMPETING_MEASURES`.
Two were built as packages. The third is not one, for a reason that has the same shape as §4.

**A package's card is a function of its payload.** The interpreter hands it exactly
`{[row.payload_key]: …, ...pick(component, reads)}`. `defineArchetype` checks that every `reads`
field is a `row.passthrough` field. The parity seal works because the payload is the card's whole
input.

**ELICITATION's card is not a function of its payload.** It is a question, not an answer:
- It needs `answeringArtifactId`, the id of the artifact it answers. The host supplies that id
  from the artifact the component arrived on. It is not a payload field, and no row could declare
  it.
- It sends: answering it issues a message through the interview transport.
- It deliberately draws no card chrome. That keeps a request for input from sitting in the answer
  rail looking like an answer.

So the package contract cannot carry it without a host-supplied input. Option (a), a host prop on
`defineArchetype`, would make the contract say two things: "a card is its payload" and "a card is
its payload plus whatever the host passes". That is §4's "one sentence doing two jobs" again.

> **ELICITATION is a QUESTION SURFACE. It sits beside the library, with `AttemptFailed` and
> `UnreadFields`.** It is not an artifact-level surface: it does have a payload, a contract and
> fixtures, and those stay where they are. It is outside the library because its card needs the
> host, not because it lacks a payload.

**Consequences:**
- **Step 2 is complete.** The library was extracted from `CONTRIBUTION_RANKING` and
  `COMPETING_MEASURES`. "Three packages, not four" in §4 and §8 now reads **two packages, not
  four**: `AttemptFailed` is out by §4, and `ELICITATION` is out by this amendment.
- ELICITATION keeps its contract (`Elicitation.contract.ts`), its fixtures, and its raw-section
  declaration (the `CONTRACTS` row in cortex's `archetypeContracts.ts`). The 2026-09-18 fixtures
  it gained in step 1 still seal it. Only the package form does not apply.
- **No second class is written now.** §4's rule stands: a second, smaller class is written "with a
  case, not in advance". ELICITATION is one case. The class gets written on the day a second
  question surface wants packaging. `AttemptFailed` is under the same rule, and this amendment
  does not pre-empt it.

### Indicator we got this wrong

A second card turns up that needs host state (an artifact id, the transport, the interview), and
someone packages it anyway by passing that state through a payload field the producer never sends.
That is the host prop arriving by the back door. The fix is the second class, not the workaround.

## AMENDMENT 2026-12-22 (second) — step 4's gate is a card that draws, not a captured artifact

**Source.** The architect ruled this on 2026-12-22, relayed by Chris, on `cortex-ui` #86 (step 4).

§8 step 4 said SOURCE_LEDGER was "Gated on the first ARTIFACT carrying the payload, not on the
payload being landed". **Ruled: a card that draws meets the gate.** A captured artifact is not
required first.

**In place of the capture, a seal goes red when one lands.** The package carries an arrival arm,
as the 2026-10-08 amendment requires of any package with no capture. The parity test reads every
`fixtures/captures/*.json`, and it fails when one carries a SOURCE_LEDGER `projected[]` entry that
the package's named capture list does not name. So the first real payload joins the parity
population instead of slipping past it.

### Recorded with it: packaging an undeclared archetype changes what a live card draws

SOURCE_LEDGER had no declaration before step 4, so the 2026-10-07 raw-section ruling gave it no raw
section. As a package it is declared. A live ledger therefore now draws one collapsed raw section.
It holds the envelope keys that the projector adds and the card does not read: `subject_concept`,
plus `state_ref` and `state_version` when present.

That is the ruling working as written, not a re-layout. But the Non-goals' "zero visual change"
was written for extracting cards that were already declared, and a package built from an
undeclared card does not meet it. So cortex flags such a PR as a behaviour change, and it merges on
Chris's word.

## MEASURED 2026-12-24 — the first indicator reads four, not zero

The first of the Indicators below is "a contributed package needs a maintainer edit outside its own
directory". Cortex measured it on `cortex-ui` master `3d03944b`, and rev-e checked the count with a
synthetic fourteenth package:
- **Four source edits** outside the package:
  - the `SemanticInterpreter.tsx` dispatch case;
  - `answerDisplay.ts`: the union, the display list and the label;
  - `fallbackDisclosure.ts`: `CLAIMS_AN_ANSWER`;
  - `ArchetypeGlyph.tsx`.
- **Up to four test files:** the tuple mirror, two lists of undeclared archetypes, and
  `advertise.test.ts` if `servedClass` is set.
- **Only the dispatch case is unforced.** `tsc` or `ArchetypeGlyph.test.ts` forces each of the
  other edits, once the edit before it is made. Without the dispatch case, the full suite stays
  green.

This is recorded as a measurement, not a ruling. The indicator has fired, and four is its reading
today. The other three edits are forced only once the dispatch case exists: each seal fires on
the edit before it, in a chain that starts there. A package with none of the four outside edits
leaves `tsc` and the full suite green (`cortex-ui` #87, rev-e's subset table). Whether that is
accepted or closed is the architect's to rule. The contributor route for these edits is
`cortex-ui`'s `docs/runbooks/adding-an-archetype-package.md` (cortex-ui #87).

## Non-goals

- **Not an artifact-level surface class** (§4) — that wakes on a second instance.
- **Not a change to how a card is reached.** Selection already arrives as an archetype string.
- **Not a renderer choice** (§7).
- **Not a re-layout.** Zero visual change is the seal, not an aspiration.

## Indicators we got this wrong

- **A contributed package needs a maintainer edit outside its own directory.** §2 failed; the six
  sites became five and a package.
- **A `replaces` lands and a card's behaviour changed.** The parity seal was not discriminating —
  which is the fixture problem, not the seal's.
- **Two packages satisfy one contract and the active one depends on import order.** §5's rail row
  is not being read.
- **An archetype declares an absence nobody asserts.** The mechanism became decoration, which is
  R-076 arriving inside the library this ADR wrote to prevent it.
