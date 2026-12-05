---
title: Access-check time against group count
feature: cross-cutting
lane: 
repo: invincible-agent
status: open
priority: later
blocked_on: []
pr: []
ruling_ref: architect 2026-12-05 (via Chris): about 2 s accepted for a filled pick for now; no optimisation on the pick path; record the two measurements and put this on the list for later
updated: 2026-12-05
---

The access checks on a filled pick grow with the number of groups a person belongs to (G):
- **Calls:** 3 + G Topaz calls with the caches warm, and up to 5 + 3G with the BFF's and engine O's caches cold. All run one after another.
- **Why they grow:** cells are granted to groups only, so a person's cells are found by listing their groups and then reading each group's cells, one request per group. engine-fin caches none of these answers.
- **Today:** the sandbox fixture user is in 17 groups (counted from the policy rail at the 0.4.96 tag). That is 20 calls warm and up to 56 cold. A filled pick takes 1.82 s end to end (median of five, alone).

**Where a pick would pass 3 s:** each added group costs at most about 10 ms a read. That bound comes from engine-fin's logs: its 0.20 s median from request in to read start holds all 19 of its uncached calls. At that cost a pick passes 3 s at about **130 groups** with the caches warm (1 read a group), and at about **55 groups** with them cold (3 reads a group). These are linear estimates from an upper bound, and they assume the BFF's and engine O's reads cost what engine-fin's do, which is not measured.

**Parked until** a real person's group count nears 50, or the 2 s acceptance for a filled pick changes. Then: measure the read cost per group at the BFF and engine O, and decide whether the walk should change. Any change to how grants are read changes how soon a withdrawn grant takes effect, so that decision is gov's.
