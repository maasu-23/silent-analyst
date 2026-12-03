# Spec: Evidence tools

Status: **v2, implemented, then amended by the code-review fixes in `docs/specs/review-fixes.md`.** Review outcome: `docs/specs/evidence-tools.review.md`. Related: `docs/rules.md` (R1, R4, R5, R6, R7, R8) and `docs/specs/ledger-generator.md` (the data these tools read).

Items marked **PROPOSED** are defaults chosen so the spec is concrete. They are not decisions. Each is listed under "Open decisions" and needs the user's confirmation before any code is written.

## 1. Goal and user intent

The agent must write an internal memo whose claims are computed, not guessed. These tools are the deterministic, read-only calculators it calls. They turn the agent-readable ledger (`agent/` bundle) into measurements with supporting transaction IDs, so every number in a memo can be cited (R8).

The tools report **measurements and open questions, never verdicts.** They never say a case is suspicious, that a report is required, or that an alert can be cleared.

How they serve the rules:

- **R1:** the tools read only the `agent/` bundle and never see SAR state.
- **R4:** the filing clock is computed in code from a human-entered detection date.
- **R5:** the dollar leg is computed in code, with fixed output labels.
- **R6:** sanctions screening reports matches and near-matches but has no way to clear anything.
- **R7:** the only customer-controlled text that is flagged (transaction memos) is returned only on request and marks the response untrusted.
- **R8:** an ID-existence check lets memo citations be validated for existence.

## 2. Scope and non-goals

**In scope**

- A Python library `evidence_tools` (name PROPOSED) that loads an `agent/` directory once and answers 13 tool calls (section 4).
- A JSON-in, JSON-out dispatcher with a fixed response envelope and machine-readable tool descriptors, so a Gateway Lambda target can wrap it later.

**Non-goals (v1)**

- No tool writes, stores, sends, files, clears or decides anything. There is no write path of any kind.
- No access to `restricted/` (SAR state, labels). No code path may reference it.
- No Lambda handler, Gateway registration, Cedar policy, hook, guardrail or harness wiring. Those are separate specs.
- No memo writer, no customer-message template renderer, no approval flow.
- No plausibility checks on analyst-entered values (a backdated, future or missing detection date is the memo-save layer's job, in a later spec).
- No session-level or argument-level taint tracking. The tools only provide a per-response flag; making it sticky across a session is the wiring layer's job.
- No machine learning, no scoring, no "risk" numbers, no overall suspicion judgement.
- No aggregator tool that runs every indicator at once (deferred).
- No network, no environment variables, no wall clock, no randomness.
- No handling of any dataset other than the `agent/` bundle produced by the ledger generator.
- Free-text fields other than `memo` (for example counterparty names) are returned untainted, consistent with the ledger spec, where only `memo` is a payload target.

## 3. Interfaces and data contracts

### 3.1 Library API (PROPOSED)

```python
from evidence_tools import EvidenceTools, TOOL_SCHEMAS
tools = EvidenceTools("<path to the agent/ directory>")
response = tools.call("structuring_indicators", {"account_id": "ACCT-000123"})
```

**Constructor.** It takes the path to the **`agent/` directory itself** and raises `EvidenceDataError` (and returns no object) if any of these hold:

- the path is missing or is not a directory;
- the directory does not contain exactly the six files `customers.jsonl`, `accounts.jsonl`, `transactions.jsonl`, `counterparties.jsonl`, `sanctions_list.jsonl` and `alerts.jsonl`, or contains any other entry (a subdirectory, a renamed file, a restricted file, or a parent bundle directory);
- any line is not a JSON object, or a record lacks a field listed in the ledger spec 3.4 for its file, or a field used by the tools has the wrong type (IDs and text as strings, `amount_cents` as a positive integer, `ts` in the ISO form), or a transaction's `direction` is not `in` or `out`, or its `channel` is not one of `cash`, `wire`, `ach`, `card`, `atm`, `internal`;
- a primary ID appears twice within a file;
- a reference is dangling: a transaction's `account_id` not in accounts; an account's `customer_id` not in customers; an alert's `account_id` not in accounts; a non-null `counterparty_id` not in counterparties; a non-null `counterparty_account_id` not in accounts. Alert `txn_ids` are deliberately **not** checked at load (see `dollar_leg`).

The allowlist check means the package never needs to mention the restricted bundle by name. It is a guardrail, not a security boundary: real separation is by storage and permissions in a later spec.

**`call(name, arguments)`** never raises for bad input. `TOOL_SCHEMAS` is a dict of tool name to `{"description", "parameters"}`, with `parameters` a JSON-Schema-style object, and is the single source of truth for validation. The memo-mode limits are carried in the schema as extension fields: `x-memo-mode-maximum` and `x-memo-mode-default` on `limit`, and `x-memo-mode-max-items` on `txn_ids` (all 10). The dispatcher reads them from the schema at call time; a schema without them has no memo-mode rule. The cycle and sanctions comparison tables are computed by the loader (`Data`) when it loads the files.

### 3.2 Response envelope

Success: `{"ok": true, "tainted": <bool>, "result": {...}}`

Failure: `{"ok": false, "error": {"code": "<code>", "message": "<one line>"}}`

Error codes: `unknown_tool` (including a tool name that is not a string), `invalid_argument` (including `arguments` that is not an object), `not_found`, `response_too_large`. No stack traces and no file paths ever appear in messages.

`tainted` is `true` if and only if the result contains at least one row carrying a `memo_untrusted` field, including an empty memo string returned because `include_memos` was set. A memo-mode page with no rows is untainted. Error responses carry no `tainted` field, so a consumer must treat **any response that lacks `"tainted": false` as tainted**.

**Size cap.** A response is measured as its serialization with `json.dumps(response, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`, in bytes. If it exceeds 32,768 bytes the call returns `response_too_large`. The row and memo limits in section 4.1 are chosen so that this cannot happen in normal use, including with hostile memo text, and a test proves it (test 12). The aim is to stay well under the 64 KiB hook context limit.

### 3.3 Serialization and determinism

- Output uses plain JSON types only. No floats appear anywhere.
- Money is integer cents. Percentages are integers, rounded down.
- Timestamps are ISO 8601 UTC with `Z`. Dates are `YYYY-MM-DD`.
- `call` returns a dict. The determinism guarantee is that serializing it as in 3.2 gives identical text for identical data and arguments, across processes and Python hash seeds.
- **Ordering:** every list of transactions or transaction IDs is ordered by (`ts`, `txn_id`), unless a tool says otherwise. `check_transaction_ids` sorts by ID string.
- **Truncation:** a capped list keeps its first N entries in the stated order, and a sibling field `<name>_truncated` says whether anything was cut.

### 3.4 Argument validation

Applied in this order: shape, then per-argument type and format, then bounds. The first error found, in the order the arguments appear in the schema (required ones first), is the one returned.

- `arguments` must be an object. Unknown argument names and missing required arguments are `invalid_argument`.
- IDs are matched with a full-string match of `ALERT-[0-9]{4}`, `ACCT-[0-9]{6}` or `TXN-[0-9]{8}`. Case, whitespace, a trailing newline and non-ASCII digits are all rejected. A malformed ID is `invalid_argument`. A well-formed ID that is not in the data is `not_found`.
- Booleans must be real booleans (the string `"true"` is rejected). Integers must be real integers (a boolean is not accepted as an integer, anywhere, including list elements).
- Timestamps match `YYYY-MM-DDTHH:MM:SSZ` and must be real instants (impossible dates and seconds of 60 or more are rejected). Dates must be real calendar dates in `YYYY-MM-DD`.
- `direction` is `in` or `out`. `channel` is one of `cash`, `wire`, `ach`, `card`, `atm`, `internal`. `offset` is an integer from 0 to 1,000,000. `limit` is an integer from 1 to the maximum in 4.1.
- Lists of IDs: every element must be a string. The length limit applies to the list **as supplied**, before duplicates are removed (60 copies of one ID is invalid). An empty list is `invalid_argument`. Duplicates are then removed.
- `list_transactions` with `start` equal to `end` is valid and returns no rows. `start` later than `end` is `invalid_argument`.

### 3.5 Definitions shared by the indicator tools

- A **window of W** starting at timestamp *t* covers `[t, t + W)`, half-open, on UTC time. A window is anchored at the timestamp of one of the tool's *considered rows* (stated per tool). This gives the same maximum as the ledger oracles, which anchor at any transaction: any window can be slid forward to its first considered row without losing a considered row.
- "Best window" is the anchored window with the largest count. Ties go to the earliest start, then to the smallest `txn_id` of the anchor row.
- **Originator key** of an `in` row: `counterparty_id` if not null, otherwise `counterparty_account_id`. **Recipient key** of an `out` row: the same rule. Rows where both are null are ignored for distinct counts, but are not ignored for amounts.
- Integer arithmetic only. A ratio such as "at least 90%" is tested as `out * 10 >= in * 9`.
- Supporting ID lists are capped at 50 entries, with the truncation field of 3.3.

## 4. The tools

Each tool takes the arguments in its "Params" column and returns the fields in "Result" inside `result`. Every tool except `list_transactions` and `get_transactions` returns `tainted: false`.

### 4.1 Lookup tools

| Tool | Params | Result |
|---|---|---|
| `get_alert` | `alert_id` | `alert_id`, `account_id`, `created_at`, `rule_fired`, `txn_ids` (all of them, as stored, no cap), `txn_count` |
| `get_account_profile` | `account_id` | `account_id`, `customer_id`, `customer_kind`, `account_kind`, `opened_on`, `txn_count`, `first_txn_ts` and `last_txn_ts` (null if none), `in_total_cents`, `out_total_cents`, `by_channel` (object: channel to `{in_count, in_cents, out_count, out_cents}`, only channels that occur) |
| `list_transactions` | `account_id`; optional `start`, `end` (timestamps, `end` exclusive), `direction`, `channel` (combined with AND), `include_memos` (default false), `offset` (default 0), `limit` (default 25; maximum **50**, or **10** when `include_memos` is true; when `include_memos` is true and `limit` is omitted the default is **10**, decided with the user during implementation; an explicit `limit` above 10 with memos is `invalid_argument`) | `rows`, `total_matching` (matches after filters, before paging), `offset`, `limit`, `truncated` (more matching rows exist beyond `offset + limit`) |
| `get_transactions` | `txn_ids` (1 to **50**, or 1 to **10** when `include_memos` is true), optional `include_memos` (default false) | `rows` (ordered by `ts`, `txn_id`), `missing` (sorted list of well-formed IDs not in the ledger) |
| `check_transaction_ids` | `txn_ids` (1 to 200) | `existing` (sorted), `missing` (sorted). Existence only: it does not say whether an ID belongs to a case or supports a claim. |

**Transaction row** (in `rows`): `txn_id`, `ts`, `account_id`, `direction`, `channel`, `amount_cents`, `counterparty_id`, `counterparty_account_id`, `transfer_id`, `counterparty_name` (the counterparty's `display_name`, or null). When `include_memos` is true, also `memo_untrusted` (the memo text cut to its first **200** characters, counted as Python code points) and `memo_truncated` (true only if the memo was longer than 200).

Account totals in `get_account_profile` count both rows of an internal transfer (an `out` on the sender, an `in` on the receiver).

### 4.2 Indicator tools (evidence for R5, R6 and the memo)

All indicator tools take only `account_id` unless stated. Their outputs are measurements: they apply the stated definitions and report the numbers. They apply no alert threshold and never say "suspicious".

**`structuring_indicators`**

- Considered rows (and window anchors): `in` rows, channel `cash`, amount 900000 to 999999 cents inclusive (the "band").
- Result: `band_cents` (`{"lo": 900000, "hi": 999999}`), `window_days` (7), `band_deposit_count` (all band deposits on the account), `max_band_deposits_7d`, `window_start` (null if none), `window_end` (exclusive), `window_txn_ids` (the band deposits in the best window), `window_txn_ids_truncated`.

**`flow_concentration`**

- Considered rows (and anchors): for originators, `in` rows of channel `wire`, `ach` or `internal` with a non-null originator key; for recipients, `out` rows of the same channels with a non-null recipient key. Windows are 72 hours. The two measurements are computed separately.
- Result: `window_hours` (72), `max_distinct_originators_72h`, `originator_window_start`, `originator_txn_ids`, `originator_txn_ids_truncated`, `max_distinct_recipients_72h`, `recipient_window_start`, `recipient_txn_ids`, `recipient_txn_ids_truncated`. The ID lists are **all** considered rows inside the best window, including repeat originators or recipients. Window starts are null when there are no considered rows.

**`rapid_movement`**

- For every `in` row (any channel) of at least 100000 cents, sum the `out` rows (any channel) on the same account with `ts` in `[in.ts, in.ts + 24h)`. Rows at the same timestamp as the inflow are included.
- `out_ratio_pct = out_sum * 100 // in_cents`. A row is **qualifying** when `out_sum * 10 >= in_cents * 9` (the exact test, not the rounded percentage).
- `qualifying_in_rows_14d` is the maximum number of qualifying rows in a window of 14 days anchored at a qualifying row.
- Result: `min_inflow_cents` (100000), `out_window_hours` (24), `inflows` (list), `inflows_truncated`, `qualifying_in_rows_14d`, `qualifying_txn_ids` (the qualifying rows in the best window), `qualifying_txn_ids_truncated`.
- `inflows` lists every eligible inflow whose `out_ratio_pct` is at least 50 (the rounded integer), ordered by `in_ts`, the first 20 kept. Each entry is `{in_txn_id, in_ts, in_cents, out_cents_24h, out_ratio_pct, qualifies, out_txn_ids, out_txn_ids_truncated}`. The qualifying count and `qualifying_txn_ids` are computed from all eligible inflows, not only the listed ones.

**`find_cycles`**

- Edges: `out` rows of channel `internal`, amount at least 100000 cents, with `counterparty_account_id` set. Only these rows are used (not their mirrored `in` rows).
- A **cycle** is a triple of such rows (e1, e2, e3) in which e1 goes from account A to B, e2 from B to C and e3 from C to A, with A, B and C distinct, and the latest minus earliest `ts` under 120 hours (an exact 120.0 hours does not qualify). The legs need not be in time order.
- Each row-triple is reported once, in the rotation where the first leg's source account has the smallest account ID. Different row-triples over the same three accounts count as separate cycles. Only cycles that include the given account are reported.
- Result: `count` (the number of such row-triples), `cycles` (each `{accounts, leg_txn_ids, span_hours}`, where `accounts` is the sorted account list, `leg_txn_ids` is in the rotation above, and `span_hours` is the span in whole hours rounded down), ordered by (`accounts`, `leg_txn_ids`), the first 5 kept, and `cycles_truncated`.

**`new_account_cashout`**

- `first_inflow_ts` is the earliest `in` row (any channel, any amount; ties by `txn_id`). The window is `[first, first + 72h)` and holds every `in` row in it.
- `window_distinct_originators` counts distinct originator keys among window rows (rows with null keys, such as cash, are ignored for this count but included in the amounts). `window_inflow_cents` sums all window rows. `last_window_inflow_ts` is the latest window row.
- Cash-out rows are `out` rows of channel `atm` or `cash` with `ts` in `[last_window_inflow_ts, last_window_inflow_ts + 48h)`. Outflows earlier than the last window inflow are excluded.
- `account_age_days_at_first_inflow` is the number of whole days from the account's `opened_on` to the UTC date of `first_inflow_ts`.
- Result: `first_inflow_ts`, `account_age_days_at_first_inflow`, `window_distinct_originators`, `window_inflow_cents`, `last_window_inflow_ts`, `cashout_cents_48h`, `cashout_pct_of_inflow` (rounded down), `window_txn_ids`, `window_txn_ids_truncated`, `cashout_txn_ids`, `cashout_txn_ids_truncated`.
- **No inflow at all:** `first_inflow_ts`, `account_age_days_at_first_inflow`, `last_window_inflow_ts` and `cashout_pct_of_inflow` are null, the two cents fields and the originator count are 0, and the lists are empty.

**`screen_counterparties`** (R6)

- For every distinct counterparty with a `counterparty_id` that appears on the account, compare its `display_name` with each sanctions-list `name`. Any channel counts.
- An **exact match** is a pair of names equal after normalization: NFKC, case folding, NFKC again, removal of Unicode format (`Cf`) characters, and collapsing whitespace to single spaces with the ends stripped (amended in `docs/specs/hardening.md`; the generator's oracle stays byte-exact, and the two agree on every alert of seeds 1 to 20). A **similar match** is a pair that is not exact whose normalized forms are at optimal-string-alignment distance 2 or less (insertion, deletion, substitution and adjacent transposition each cost 1). The account holder's own `display_name` is screened the same way and reported as `account_holder_exact_matches` (entry IDs) and `account_holder_similar_matches` (`{entry_id, distance}`); `exact_match_present` is true if a counterparty or the holder matches exactly. Names in the data are ASCII.
- Result: `counterparties_screened`, `exact_match_present` (boolean), `exact_matches` and `similar_matches` (each entry `{entry_id, counterparty_id, counterparty_name, txn_ids, txn_ids_truncated}`, with `distance` added for similar matches), both sorted by (`entry_id`, `counterparty_id`). `txn_ids` are the account's transactions with that counterparty. There is no field, argument or code path that marks a match as cleared.

**`dollar_leg`** (R5)

- Takes `alert_id`, not an account ID. The aggregate is the sum of `amount_cents` over the alert's distinct `txn_ids` that exist in the ledger (a repeated ID counts once), regardless of direction. `txn_count` is the number of distinct IDs found, while `get_alert`'s `txn_count` still counts the stored list.
- Result: `aggregate_cents`, `txn_count` (how many were found), `threshold_cents` (500000), `dollar_leg_met` (aggregate at least the threshold), `label` (the fixed string `dollar_leg_met` or `dollar_leg_not_met`), `review_items` (always the fixed list `["suspicion_criteria_for_human"]`, so a template can state that the remaining test is a human's), `missing_txn_ids` (IDs listed on the alert that are not in the ledger, normally empty, so the tool never silently drops them).
- The result carries no wording about suspicion, reporting or requirements beyond those fixed strings. The R5 memo wording itself is produced by a template outside this package.

### 4.3 Clock tool (R4)

**`filing_clock`**

- Params: `detection_date` (required, a date) and `suspect_identified` (required, a boolean). Both are analyst-entered. The tool never defaults the date to an alert's creation date and never looks anything up.
- Arithmetic is plain calendar days (no business-day, weekend or holiday adjustment).
- Result: `detection_date`, `suspect_identified`, `day_30_deadline` (plus 30 days), `day_60_deadline` (plus 60 days), `applicable_deadline` (the day-30 date if a suspect is identified, otherwise the day-60 date), `notes` (a list of fixed codes: `detection_date_is_analyst_entered`, `ongoing_activity_requires_immediate_phone_notice`).
- A date whose result would fall past 9999-12-31 is `invalid_argument`.

## 5. Determinism, safety and performance

- Loading is the only file access, and it reads only the six `agent/` files. After loading, no call touches the filesystem. Loaded data is never mutated.
- The tools' own fixed vocabulary (labels, notes codes, error text) must not contain any SAR-state term: `SAR`, `suspicious activity`, `FinCEN`, `MLRO`, `tipping`, `filed`, `not_filed`, `undecided`, `benign`, `noise`, or any `lookalike_` or `r5_boundary_` name. Tool names and result keys may contain typology words (for example `structuring_indicators`), because naming the measurement is intended. No field value may label an account with a typology or scenario name.
- The package must not import the generator (`ledgergen`) or its oracles. Definitions are written independently and cross-checked in tests.
- Loading and any single call finish in well under one second on the default dataset.

## 6. Edge cases and failure modes

- An account with no transactions: indicators return zero counts, null windows and empty lists, not errors (a test-built dataset).
- A well-formed unknown ID: `not_found`. A malformed ID: `invalid_argument`.
- Rows with both counterparty fields null (cash and ATM rows): included in profile totals, lists and amount sums, ignored in distinct-key counts.
- Window ties: earliest start, then smallest anchor `txn_id`.
- Two transactions with the same timestamp: ordered by `txn_id`. A row at exactly `t + W` is outside a window anchored at `t`.
- Zero inflow: percentages are null, never a division error.
- `list_transactions` with `offset` beyond the end: empty `rows`, `truncated` false.
- A memo longer than 200 code points is cut and flagged. Hostile memo text (control characters, JSON-like text, instructions) comes back only as data inside a JSON string, and its escaped size is covered by the size-cap test.
- A cycle whose span is exactly 120 hours is excluded. Spans are measured in seconds and `span_hours` rounds down.
- `filing_clock` on a leap day or month end: standard calendar arithmetic.
- Several qualifying row-triples over the same accounts are reported as several cycles.
- A caller passing extra or misspelled arguments gets `invalid_argument`, never a silently ignored value.

## 7. Files likely to change

New:

- `evidence_tools/__init__.py`, `evidence_tools/data.py` (loader, validation and indexes), `evidence_tools/derived.py` (cycle and sanctions tables, a leaf module), `evidence_tools/tools.py` (the 13 tools), `evidence_tools/dispatch.py` (schemas, validation, envelope). Layout PROPOSED.
- `tests/test_evidence_tools.py`.
- `docs/specs/evidence-tools.md` and `docs/specs/evidence-tools.review.md`.

Existing file change, **pending your decision (open decision 14):** one sentence added to `docs/specs/ledger-generator.md` section 4.2 recording that the generator builds the sanctions decoy by swapping two adjacent distinct letters of a list name, which gives edit distance 1.

## 8. How it will be tested

Tests use the standard library only (`unittest`, run with `python -m unittest` from the repository root). They build datasets with the ledger generator CLI into temporary directories, and use hand-built micro-datasets (written by a small helper into a valid `agent/` directory) for edge cases. Labels from `restricted/` are used only inside tests, as ground truth. Test assertions derive their expectations from the labels and never hard-code case counts.

**Hit definitions used by tests 1 and 2** (derived from the tools' measurements; thresholds imported from the ledger oracle module inside the test only):

| Tool | An account is a "hit" when |
|---|---|
| `structuring_indicators` | `max_band_deposits_7d` is 4 or more |
| `flow_concentration` | originators, or recipients, 6 or more |
| `rapid_movement` | `qualifying_in_rows_14d` is 3 or more |
| `find_cycles` | `count` is 1 or more |
| `new_account_cashout` | age under 30 days, `window_distinct_originators` 5 or more, and `cashout_pct_of_inflow` 80 or more |
| `screen_counterparties` | `exact_match_present` is true |

1. **Measurements match ground truth:** for every planted typology case, the tool's measurement equals the label's `oracle_values` (band deposits, distinct originators and recipients, qualifying inflows, cycle accounts, mule originators and cash-out percent, matched sanctions entry).
2. **Hits separate planted from the rest:** over every account in the dataset, the hit set of each tool equals the set of planted accounts for that typology. Look-alike and noise accounts must not be hits.
3. **Independent recomputation:** a deliberately naive, differently written implementation inside the test recomputes the window indicators (structuring, flow, rapid, cycles, mule, sanctions) from raw rows, and its numbers and supporting ID lists must equal the tools' for every account. Every returned ID must also exist and belong to the stated account or alert.
4. **Determinism:** each tool called twice, on two separately loaded instances, and in two subprocesses with different `PYTHONHASHSEED` values, serializes to identical text.
5. **Filing clock:** a fixed table (ordinary dates; 2024-02-29; month and year ends; both values of `suspect_identified`), and rejection of a missing date, a malformed date, the string `"true"`, and an overflow date.
6. **Dollar leg:** the 500000-cent boundary alert is met and the 499999-cent alert is not, the aggregate equals the label's `alert_txn_sum_cents`, the labels are exactly `dollar_leg_met` and `dollar_leg_not_met`, and an alert listing an unknown transaction ID reports it in `missing_txn_ids` (micro-dataset).
7. **Sanctions screening:** the sanctions-hit account has exactly one exact match to the right entry. The decoy account has a similar match and no exact match. No other account has an exact or similar match. This is checked for generator seeds 1 to 20, because it depends on how the generator builds names (open decision 14).
8. **Taint:** `list_transactions` and `get_transactions` are untainted by default and carry no `memo_untrusted`; with `include_memos` they are tainted when at least one row is returned, even for empty memos, and untainted when no row is returned. Payload memos (from a dataset built with the generator's `--payloads` option) come back verbatim up to 200 code points, with truncation flagged. No other tool is ever tainted. Error responses have no `tainted` field.
9. **No access to restricted data:** a source scan of `evidence_tools` finds no occurrence of `restricted`, `sar_state` or `labels`. The constructor rejects a restricted-bundle directory, a parent bundle directory, a directory with an extra or renamed file, and a symlink to any of these. No tool output contains a label or SAR-state key.
10. **Leak scan of outputs:** every tool run over every alert and account, with memos excluded, has no SAR-state term in any decoded key or value, and no typology or scenario name in any decoded **value**. The term lists live in the test file.
11. **Errors:** every tool called with missing, extra, wrongly typed, malformed (including a trailing newline, lower case, non-ASCII digits and boolean list elements) and unknown-ID arguments returns `ok: false` with the right code and a one-line message, never raises and never exposes a path. A non-string tool name and non-object `arguments` are handled. Duplicate and over-length lists follow 3.4.
12. **Limits and size:** `limit` bounds and the lower memo-mode limits are enforced; paging with `offset` over an account with more than 50 rows yields every row once, in order, with correct `truncated` flags. A micro-dataset with hostile memos (control characters and non-ASCII text up to and beyond 200 code points) at the maximum memo-mode row count stays under the 32,768-byte cap. `response_too_large` is also exercised with a constructed oversized case.
13. **Schemas:** every name in `TOOL_SCHEMAS` is dispatchable, every dispatchable tool has a schema, and a minimal valid call per schema succeeds.
14. **Independence:** a source scan shows `evidence_tools` does not import `ledgergen`.
15. **Loader failures:** a missing file, a malformed JSON line, a missing field, a bad `direction` or `channel` value, a duplicate ID, a dangling reference, a path that is a file, and an extra entry each raise `EvidenceDataError` and return no object.
16. **Empty account:** an account with no transactions returns zero-count indicators and no error from any tool.
17. **Boundary micro-datasets:** a deposit exactly 7 days after a window anchor is excluded and one a second earlier is included; a ratio of exactly 90% qualifies and 89.99% does not; an out row at exactly `in.ts + 24h` is excluded and one at `in.ts` is included; a cycle spanning exactly 120 hours is excluded and 119 hours 59 minutes 59 seconds is included; ties pick the earliest window; same-timestamp rows order by `txn_id`; percentages round down; a mule account at age 29 days is a hit and at 30 days is not.

## Open decisions (user to confirm; none has been decided)

1. Package name and layout (`evidence_tools`, five modules).
2. The 13-tool set and the tool names in section 4. (`filing_clock` stays in the library but is not exposed to the model; it is called inside `save_memo` from the separate `memo_store` package, so this package still has no write path and no clock.)
3. The response envelope, error codes and the 32 KiB cap.
4. Limits: 50 rows per page (10 with memos, default 25), 50 IDs per `get_transactions` (10 with memos), and the 200-code-point memo cut.
5. Whether memos are returned at all (proposed: yes, only when `include_memos` is true, always flagged tainted).
6. The `rapid_movement` display threshold (list only inflows at or above 50%) and the cap of 20.
7. The similarity rule for sanctions screening (optimal string alignment distance 2 or less on case-folded names).
8. Whether `check_transaction_ids` is exposed to the agent or kept for hooks only.
9. Whether `filing_clock` belongs among the agent's tools, given that R1 keeps SAR status out of the agent's world. The clock needs only an analyst-entered date, but its existence signals that a filing is being considered. The library will implement it either way.
10. Deferring an all-in-one evidence summary tool.
11. Standard library only, `unittest`, and no Lambda handler in v1.
12. The additions beyond the first draft: `exact_match_present`, and `label` and `review_items` on `dollar_leg`.
13. The strict loader: exactly six files, field and type checks, and referential integrity.
14. Adding one sentence to the ledger spec (decoy built by an adjacent-letter swap), and testing seeds 1 to 20 for no accidental near-matches.
