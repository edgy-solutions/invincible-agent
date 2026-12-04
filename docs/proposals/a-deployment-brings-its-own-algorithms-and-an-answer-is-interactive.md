---
status: draft; joint note, sections still arriving; nothing is built until Chris has read it
owner: invincible-agent/lane/fin (holds the pen)
contributors: invincible-agent/lane/01, cortex-ui (cortex lane), invincible-agent/lane/perf
reviewers: invincible-agent/lane/gov, invincible-agent/lane/saf
date: 2026-12-04
directive: >-
  architect, 2026-12-04, via Chris: "New top finance item after 0.4.96: deployments bring their
  own algorithms, and answers become interactive. Design first, in one joint note that fin holds
  the pen on. Nothing is built until Chris has read it."
builds-on: ADR-0053 (measure modules) and its ruling R-017; the series-operations proposal (#522);
  the real-dataset guide (docs/contracts/bringing-a-real-finance-dataset.md)
ratifies: nothing. No code, no row, no chart change ships with this page.
---

# A deployment brings its own algorithms, and an answer is interactive

## The three requirements

From Chris, as the architect relayed them:

1. **A deployment supplies its own algorithms as an overlay.** The code lives in the deployment's
   own git repository and never enters this one.
2. **A person can aggregate a measure across any dimensions the dataset declares,** several at
   once, with filters.
3. **An answer is interactive.** The person asks once in words, then changes the answer's settings
   on the card, and the result updates in place with no model call.

Speed is the point of the third: only the first question pays for the model.

Three rules apply to all of it:
- Nothing hard-codes a customer's shape.
- Need-to-know is checked on every run, including a re-run from a changed control.
- No file names a customer.

## Who writes which section

| section | owner | state |
| --- | --- | --- |
| 1. The overlay interface | fin | first draft below |
| 2. History: what the algorithms directory was for | fin | first draft below |
| 3. Group by any declared dimensions | fin | first draft below |
| 4. The test kit, and what a person sees when an overlay fails | fin | first draft below |
| 5. One worked example, end to end | fin, with cortex's card | first draft below |
| 6. An outline for a contributor's guide | fin | first draft below |
| 7. Delivery from the deployment's repository | Lane 1 | after the 0.4.96 cut and roll |
| 8. How the engine refuses an overlay | Lane 1 | after the 0.4.96 cut and roll |
| 9. The re-run route | Lane 1 | after the 0.4.96 cut and roll |
| 10. Controls on the card, folded into the phase display | cortex | pending |
| 11. The cost of the direct path, by stage | perf | after the sandbox roll |
| 12. Review: need-to-know, controls, authorised rows | gov | checklist below; review before Chris reads |
| 13. Review: loading a deployment's code | saf | review before Chris reads |

Sections from other lanes arrive as placed packets, and fin copies them in under the owner's name.

## 1. The overlay interface

(fin; drafting.)

## 2. History: what the algorithms directory was for

(fin; drafting.)

## 3. Group by any declared dimensions

(fin; drafting.)

## 4. The test kit, and what a person sees when an overlay fails

(fin; drafting.)

## 5. One worked example, end to end

(fin; drafting.)

## 6. An outline for a contributor's guide

(fin; drafting.)

## 7. Delivery from the deployment's repository

(Lane 1.)

## 8. How the engine refuses an overlay

(Lane 1.)

## 9. The re-run route

(Lane 1.)

## 10. Controls on the card

(cortex.)

## 11. The cost of the direct path, by stage

(perf.)

## 12. Review: need-to-know, controls, authorised rows

(gov.) gov's checklist, sent before the first draft so that the draft can answer it. For each
point, gov asks for a test that fails if the rule is removed, paired with a control.

1. **Need-to-know on every re-run.**
   - A re-run carries the person's verified bearer, and the grants are asked again, every time.
   - The card's state and its control values are untrusted input. They are never proof of a
     grant.
   - No authorised row set is reused across runs. If one is cached at all, the note gives the key
     (person, grants, question) and the expiry.
   - A re-run cannot change the measure or the verb. That would be a new question, and it goes
     through the full path.
2. **A control can never widen what the person sees.**
   - Each control value is checked against the dataset's declared dimensions and against the
     person's grants.
   - An unknown parameter or value is refused, never ignored.
   - Grouping and filtering are allowed only on dimensions the person could see.
   - The note says what stops inference by aggregation: a group-by or a filter on an attribute
     hidden from the person, and small cells if they matter.
3. **An overlay gets only authorised rows.**
   - The platform hands the overlay rows that are already filtered. The overlay has no handle to
     the store, no credentials and no network.
   - The platform builds drill and evidence from the authorised input. An id in the overlay's
     output that was not in its input is refused.
   - A failed overlay shows a refusal card, never a partial or unfiltered result.

## 13. Review: loading a deployment's code

(saf.) The architect's brief: the pinned commit; loading at start only; no installing libraries at
run time; which libraries an overlay may rely on; and that nothing a user types can cause code to
load.

## Decisions asked for

(Collected once the sections are in.)
