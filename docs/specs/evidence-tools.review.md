# Review outcome: evidence tools spec

Reviewer: a fresh subagent given only `docs/specs/evidence-tools.md` (v1), `docs/rules.md` and `docs/specs/ledger-generator.md`, with no conversation context.

Verdict on v1: **no, an engineer could not implement it without guessing.** v2 addresses the findings below. v2 has not been re-reviewed.

## Reviewer's restatement (summary)

A standard-library Python library loads the six `agent/` files and exposes 13 read-only tools through `EvidenceTools(path).call(name, args)`, returning either a success envelope with a `tainted` flag or an error envelope. Five are lookups, seven are measurement tools, and one is a date calculator. It reports numbers and supporting IDs, never verdicts, with 50-entry list caps and a 32 KiB response cap, and is verified by 16 tests against generator-built data. The restatement matched the intent.

## Findings and how v2 handles them

| # | Finding | Disposition in v2 |
|---|---|---|
| 1 | Window anchor rows unstated per tool | Anchors stated per tool, plus the equivalence argument with oracle windows (3.5, 4.2) |
| 2 | `flow_concentration` anchoring, channel filters and which IDs are listed | Considered rows defined for originators and recipients; ID lists are all considered rows in the best window (4.2) |
| 3 | `rapid_movement` rounding, display filter basis, ties and caps inconsistent | `out_ratio_pct` rounded down; exact test by cross-multiplication; filter on the rounded value; ties and caps defined; counts computed from all inflows (4.2) |
| 4 | Same-timestamp rows and out-row windows | `[in.ts, in.ts + 24h)` includes the same timestamp; (`ts`, `txn_id`) ordering (3.3, 4.2) |
| 5 | Cycle identity, counting, rotation and order | Cycle is a row triple with a canonical rotation, count of row triples, strict 120 hours, defined sort (4.2) |
| 6 | Mule window, inflow channels, null keys, no-inflow values | All channels and amounts count; null-key rows excluded from originator count only; no-inflow values stated (4.2) |
| 7 | Sanctions decoy distance not guaranteed by the ledger spec; case folding unspecified | `casefold()`; test across seeds 1 to 20; open decision 14 proposes recording the generator's decoy construction in the ledger spec (4.2, test 7) |
| 8 | R5 label wording not provided by the tool | Fixed `label` and `review_items` added; template stays outside the package (4.2) |
| 9 | Tool names and keys contain typology words, which clash with the generator's leak list | Typology words allowed in names and keys, forbidden as values; SAR-state terms forbidden everywhere (section 5, test 10) |
| 9b | `filing_clock` may imply a filing is under consideration (R1) | Kept as an explicit open decision (9); library implements it either way |
| 10 | Size cap reachable with hostile memos; serialization unstated; error responses lack `tainted` | Serialization fixed; memo cut to 200; lower row limits in memo mode; test builds the worst case; consumers treat missing `tainted:false` as tainted (3.2, 4.1, test 12) |
| 11 | `tainted` is per response, not per argument | Stated as a non-goal and a wiring-layer responsibility (section 2) |
| 12 | Validation gaps: element types, dedup order, ID regex strictness, non-dict arguments, timestamp validity, vocabularies | Validation order and rules fully specified (3.4) |
| 13 | `list_transactions` details and ordering | `total_matching`, filter combination and ordering stated; `get_transactions` ordered by (`ts`, `txn_id`) (4.1) |
| 14 | Determinism: unsorted lists, byte-for-byte claim about a dict | Guarantee restated as serialized text; every ID list has a stated order (3.3) |
| 15 | Truncation direction and which lists are capped | First N kept; `get_alert` uncapped; flags for every capped list (3.3, 4.1, 4.2) |
| 16 | Loader integrity (duplicates, dangling references, types) | Strict loader with referential checks; alert `txn_ids` deliberately unchecked (3.1) |
| 17 | Restricted-path check bypassable; source scan conflicts with the constructor's own strings | Allowlist of exactly six files replaces name checks, so the package never names the restricted bundle; stated as a guardrail, not a boundary (3.1, test 9) |
| 18 | R4, R6, R7, R8 coverage limits | Plausibility checks, session taint and "belongs to case" checks declared out of scope; `exact_match_present` added for later policy wiring (section 2, 4.2) |
| 19 | Tests 1 and 2 had no hit definition; tests 3, 4, 8, 12 weak or untestable; boundary cases untested | Hit table added; independent recomputation (test 3); subprocess hash-seed test; worst-case size test; boundary micro-datasets (test 17) |

## Open decisions the reviewer rated

- **Blocking in v1:** the tool set and names (names clashed with the leak list), the envelope and 32 KiB cap, the row and memo limits, and the sanctions similarity rule. v2 defines each, but the numbers and the clash resolution are still the user's call.
- **Non-blocking:** package layout, memo return default, the `rapid_movement` display threshold, `check_transaction_ids` exposure, `filing_clock` exposure, the deferred aggregator, and the standard-library and `unittest` choices.

## Not addressed

- v2 was not independently re-reviewed.
- The `filing_clock` and R1 tension is a design question for the user, not something the spec can settle.
- Tests 1 to 3 assume the generator's data keeps its current construction (for example, how sanctions names are made). If the generator changes, those tests may need updating.
