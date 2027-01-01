# Playbook conflict fixtures (vendored from doc-tools)

These twelve files are byte-for-byte copies of doc-tools'
`tests/fixtures/playbook_structure/conflicts/<case>/case.json`, taken at doc-tools `main` commit
`3739827`. Only the `case.json` files are copied. The markdown sources they were built from stay
in doc-tools.

They are the "conflict fixtures" of page B §5 step 4
(`docs/architecture/manuals-and-playbooks-read-side.md`). Precedence
(`agent_fleet/utils/precedence.py`) is tested against each case's `expected.read`.

Do not edit them here. If doc-tools changes a case, copy the new file and update its blob id
below. `tests/docs/test_precedence.py` checks every file against this table.

| case | git blob (first 12) |
| --- | --- |
| c1_authority | dac6d5ea8dfb |
| c2_review_status | 4157fdfd9ea3 |
| c3_specificity | fd3caf04793c |
| c4_recency | 3485b27280c1 |
| c5_unresolved | d62160d05930 |
| c6_warning_kept | 25a2e0efd73a |
| c7_same_file_new_commit | d3b32f0fc8bb |
| c8_unaligned | 78015e807153 |
| c9_aligned_agreeing | 06b13bdaf508 |
| c10_one_source_two_values | 323dc152cb70 |
| c11_structural_vs_unreviewed | ef382b61c9cf |
| c12_structural_ties_approved | 1d0b3b21b2e1 |
