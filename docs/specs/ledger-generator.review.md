# Review outcome: ledger generator spec

Reviewer: a fresh subagent given only `docs/specs/ledger-generator.md` (v1) and `docs/rules.md`, with no conversation context.

Verdict on v1: **no, an engineer could not implement it without guessing.** v2 of the spec addresses the findings below. v2 has not been re-reviewed.

## Reviewer's restatement (summary)

A Python standard-library CLI generates a seeded synthetic AML dataset in two separate bundles (`agent/` and `restricted/`) plus a manifest. It plants typologies and benign look-alikes, checks each with an oracle that recomputes the label, and verifies the result with 11 tests. The restatement matched the intent.

## Findings and how v2 handles them

| # | Finding | Disposition in v2 |
|---|---|---|
| 1 | Structuring planted at 5+, oracle at 4+; benign allows 2; gap between 3 and 4; noise could fire it | Planted exactly 6, oracle at 4, noise capped at 2 per window, and the hit set must equal the planted set (4.2, 4.5) |
| 2 | Window semantics and originator identity undefined | Half-open `[t, t+W)` windows and originator/recipient keys defined (4.1) |
| 3 | `rapid_movement` repetition, matching and minimum amount undefined | Single stated algorithm: per-inflow judgement, minimum 100000 cents, no exclusive matching (4.2) |
| 4 | Internal transfer representation undefined, so `cycle` not recomputable | Two mirrored rows with `transfer_id`; cycle defined over `out` rows (3.4, 4.2) |
| 5 | `mule_like` start point and cash-out channels undefined | Start at first inflow; cash-out channels are `atm` and `cash` (4.2) |
| 6 | Sanctions match trivial; normalization and transaction link missing | ASCII only, byte-exact, case-sensitive; decoy differs after case folding; wire transaction in `txn_ids` (4.2) |
| 7 | Benign scope undefined (case, account or ledger) | Oracles run ledger-wide and hit sets must equal planted sets (4.5) |
| 8 | R5 aggregate undefined; `oracle_values` schema missing | Aggregate defined as the sum over the alert's `txn_ids`; schema added (4.2, 4.4) |
| 9 | Oracles said to use `agent/` only but case mapping lives in `restricted/` | Oracles take `agent/` only and return account sets; the validator does the mapping (4.5) |
| 10 | ID widths (`CASE-001`, `CP-0001`) tight | `CASE-0001`; overflow fails; counterparty scale stated (3.4, 5) |
| 11 | Alert ID order could leak planted status | Alert IDs assigned after a deterministic shuffle; test 9 |
| 12 | Structural leakage of planted status | Documented as accepted; R1 concerns SAR state only (section 6) |
| 13 | Leak scan ill-defined; payload memo not locatable | Fixed term list, word-boundary matching, decoded values, `payloads` with `txn_id` in labels (3.4, test 8) |
| 14 | Tests 7 and 11 inconsistent about label tokens | Merged into one scan including `rule_fired` (test 8) |
| 15 | Determinism details: integer derivation, tie order, JSON flags, `--out` in manifest, manifest self-hash | All specified (3.3, 5, 3.4 manifest); golden manifest test added (test 14) |
| 16 | "Same labels and counts across seeds" impossible with variable counts | Exact planted counts pinned (4.2, section 6) |
| 17 | Payload semantics under-specified | Eligible transactions, multiple payloads per case and error conditions defined (3.5, section 6) |
| 18 | `sar_state` distribution undefined; R1 test needs each state within a typology | 3 structuring cases, one per state; round-robin otherwise (4.3) |
| 19 | R4 had no reference for first suspicious activity or suspect status | `first_suspicious_ts`, `suspect_identified` labels and a 24-hour gap to `created_at` (3.4, test 7) |
| 20 | R7 covers more free-text surfaces than memo | Stated as a v1 non-goal (section 2) |
| 21 | R8 invented IDs indistinguishable from real ones | Non-contiguous ID allocation; test 10 |
| 22 | Atomicity contradicted `--force` and pre-existing directories | `--force` removed; same-parent temp directory; behavior on failure defined (3.1) |
| 23 | Start of period unstated; no leap-day test | Period defined; test 13 with `--as-of 2028-03-01` |
| 24 | Synthetic-only regex too loose | Luhn check, email rule and a fixed institution list (test 11; open decision 11) |
| 25 | Test 2 could not fail; look-alikes unidentifiable | Mutation test (test 3); `scenario` field in labels |
| 26 | Noise alerts unlabelled | Every alert has a label; noise is `benign`/`noise` (3.4, 4.2) |

## Open decisions the reviewer rated

- **Blocking in v1:** typology thresholds (item 5) and payload planting (item 9). v2 now defines both, but the numbers and the v1 scope are still the user's call.
- **Non-blocking:** language, layout, output format, scale, placeholder names, gitignore choice, test framework and default as-of date.

## Changes made during implementation (user-approved)

- `mule_like` planted at exactly 5 distinct originators instead of 7. Seven would also satisfy the `fan_in` oracle (6 or more) and break the hit-set invariant. The review missed this conflict.
- A missing parent directory of `--out` is a hard failure; the tool never creates parents.

## Not addressed

- v2 was not independently re-reviewed.
- Test 9 (alert ID interleaving) is a statistical check over seeds 1 to 20 and may need adjusting after the first implementation.
