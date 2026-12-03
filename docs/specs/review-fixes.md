# Spec: Fixes from the code review

Status: **v1, implemented** (the user asked for all code-review findings to be fixed). Covers the 11 findings from the code review of `ledgergen`, `evidence_tools` and `tests`. Related: `docs/specs/ledger-generator.md` and `docs/specs/evidence-tools.md`.

## 1. Goal and user intent

Fix every finding from the review, without changing any output that is not itself the bug. The ledger generator's output must stay byte-identical (the golden manifest hash for seed 1 must not change), and the evidence tools' output for the seed 1 dataset must stay identical, except where a finding below says otherwise.

## 2. Scope and non-goals

In scope: the 11 fixes in section 3, the tests that prove them, and the two spec edits in section 6.

Non-goals: no new tools or features, no change to the oracles (they must stay independent of the planting code), no change to the generator's data model, no change to tool names or response shapes beyond section 3, no commit.

## 3. The fixes

| # | Finding | Fix (behavior) |
|---|---|---|
| F1 | The loader accepts any string for `direction` and `channel`, so a bad value crashes `get_account_profile` with a `KeyError` | The loader raises `EvidenceDataError` unless `direction` is `in` or `out` and `channel` is one of `cash`, `wire`, `ach`, `card`, `atm`, `internal`. No tool code changes. |
| F2 | OS-level errors (unwritable parent, full disk, a race on `--out`) escape the CLI as a traceback | `ledgergen.cli.main` also catches `OSError` and prints one line: `error: cannot write the output directory (<system message>)`, exit code 1. The system message is the error's `strerror` text only, with no file path. The temporary directory is removed on any failure (already true once created). |
| F3 | `dollar_leg` counts a duplicated ID on an alert twice | Each distinct ID on the alert counts once, in first-seen order. `txn_count` is the number of distinct IDs found, and `missing_txn_ids` lists each distinct missing ID once, in first-seen order. The loader still accepts alerts with repeated IDs. |
| F4 | An empty memo-mode page is flagged `tainted` although no memo text came back | `tainted` is true if and only if the result contains at least one row with a `memo_untrusted` field (an empty memo string counts). `list_transactions` or `get_transactions` with `include_memos` true and zero rows returns `tainted: false`. |
| F5 | `TOOL_SCHEMAS` hides the memo-mode limits that `_cross_checks` enforces | The schema carries the rule: `limit` gets `memo_mode_maximum` (10) and `memo_mode_default` (10), and `get_transactions.txn_ids` gets `memo_mode_max_items` (10). `_cross_checks` reads these values from the schema instead of hard-coding 10. Tool descriptions state the memo-mode limits. Behavior is unchanged. |
| F6 | `cycles` and `screening` are attached to `Data` from outside, so the tools break on a bare `Data` object | A new module `evidence_tools/derived.py` holds the cycle search, the sanctions comparison, the edit-distance function and their constants. `Data.__init__` computes both and stores them as `cycles` and `screening`. `EvidenceTools.__init__` no longer touches them. `tools.py` imports the shared constants from `derived.py`. |
| F7 | Indicator cost is quadratic in the transactions on one account | Window indicators use a two-pointer sliding window (with a counter for distinct counts). `rapid_movement` uses prefix sums over outflows and builds per-inflow detail only for the 20 entries it will return, while still counting every inflow that passes the 50% filter so `inflows_truncated` stays correct. Results are identical to the current ones. |
| F8 | `Builder.finalize` does too many jobs | Split into `assign_ids`, `build_records`, `validate_against_oracles` and `build_labels`, plus the existing payload and SAR-state helpers. The order of random draws (transaction IDs, then alert shuffle and IDs, then accounts, customers and counterparties) is unchanged, so output is byte-identical. |
| F9 | Unused `time` import in `evidence_tools/data.py` | Removed. |
| F10 | Dead `_counter` and a redundant loop in the tests | `_counter` removed. In `test_11_errors` the per-required-parameter loop becomes a single call per tool. |
| F11 | No tests for OS-level failure or for more seeds | New tests listed in section 5. |

## 4. Edge cases and failure modes

- F1: a transaction with a correct vocabulary value but wrong case (`IN`, `Cash`) is rejected. An alert or account record is unaffected.
- F2: if removing the temporary directory also fails, the original error is still the one reported. A failure while reading the payload file keeps its current message.
- F3: an alert whose IDs are all duplicates of one real transaction reports that transaction once. An alert with an ID that is both duplicated and missing lists it once in `missing_txn_ids`.
- F4: `get_transactions` where every requested ID is missing and `include_memos` is true returns no rows and `tainted: false`.
- F5: an explicit `limit` above 10 with memos is still `invalid_argument`. Omitting `limit` with memos uses 10. With memos off, the default stays 25 and the maximum 50. A schema property that lacks the memo-mode fields behaves as before.
- F6: the loader's cost grows by the one-time cycle and sanctions comparison, the same work as today.
- F7: ties between windows still go to the earliest start. A window anchored at a timestamp shared by several rows includes all of them. Counts stay exact for accounts with hundreds of thousands of rows.
- F8: no change to any record, ID, label or the manifest.

## 5. How it will be tested

All tests use `unittest` and run with `python -m unittest`.

1. **Output preservation (done by a one-off check, not a committed test):** before any change, save the serialized output of every tool for every account and alert of the seed 1 dataset. After the changes, the outputs must be identical. The existing golden manifest test covers the generator.
2. **F1:** loader tests for a bad `direction` and a bad `channel` (including wrong case) raise `EvidenceDataError`.
3. **F2:** `tempfile.mkdtemp` patched to raise `PermissionError`, and `os.replace` patched to raise `OSError`, each give exit code 1, a single-line message with no path, and no leftover `.ledgergen-*` directory. A real read-only parent is tested too when the test runs as a non-root user.
4. **F3:** a micro-dataset with an alert listing one transaction twice reports the aggregate and `txn_count` once, and a repeated missing ID once.
5. **F4:** memo-mode pages with no rows (offset past the end, and all IDs missing) are untainted. A page with one row is tainted.
6. **F5:** the schema contains the three memo-mode fields, the dispatcher honors the schema values (a schema edited in a test changes the limit), and the tool descriptions mention the limit.
7. **F6:** a bare `Data` object has `cycles` and `screening`, and `tools.TOOLS["find_cycles"]` and `tools.TOOLS["screen_counterparties"]` run on it without an `EvidenceTools` wrapper.
8. **F7:** the existing independent brute-force recomputation (test 3) and the boundary micro-datasets still pass. A new test builds one account with 30,000 transactions and checks that every indicator tool returns correct values (compared with a simple reference computed in the test) well within 5 seconds.
9. **F8:** the golden manifest test for seed 1 still passes, and seeds 1 to 20 still satisfy the oracle checks.
10. **F11:** a new test generates seeds 21 to 60 (in memory, using `build`) and requires that none raises.

## 6. Spec edits

- `docs/specs/evidence-tools.md`: update 3.1 (loader checks direction and channel values), 3.2 and 4.1 (`tainted` is true only when a row carries `memo_untrusted`), and the `dollar_leg` entry (distinct IDs counted once).
- `docs/specs/ledger-generator.md`: no change (3.1 already requires a one-line message on any failure).

## 7. Files likely to change

`evidence_tools/data.py`, `evidence_tools/derived.py` (new), `evidence_tools/tools.py`, `evidence_tools/dispatch.py`, `ledgergen/cli.py`, `ledgergen/generator.py`, `tests/test_evidence_tools.py`, `tests/test_ledgergen.py`, and the two spec files above.

## 8. Revisions after the independent review (v2)

The fresh-subagent review found no blocking issue. These clarifications are part of the spec:

- **F7 algorithm.** Windows are evaluated only at the first row of each distinct timestamp. The pointers move forward only: rows of earlier timestamps leave the window before the next anchor is evaluated. The best value updates only on a strictly larger value, so ties keep the earliest start. The code records the row indices of the best window and slices once at the end. Distinct counts use a counter that deletes a key when it reaches zero, and the key function is the existing originator/recipient key. `rapid_movement` keeps its bisect lookups and replaces the per-inflow `sum` over a slice with prefix sums over outflow amounts. It keeps a running count of every inflow with `out_ratio_pct` of 50 or more (so `inflows_truncated` is exact), builds detail for only the first 20, and takes per-inflow `out_txn_ids` as the first 50 outflows in the window with `out_txn_ids_truncated` true when the window holds more than 50. Qualifying rows always come from all eligible inflows.
- **F7 tests.** A randomized differential test compares the new code with a verbatim copy of the old algorithms (kept inside the test file) on small datasets with heavy timestamp collisions. The performance test uses closed-form dense data: one account with 30,000 cash deposits in the structuring band all inside one 7-day window, with 30,000 distinct counterparties for the flow indicator, and no internal transfers (so cycle search stays trivial). Known answers are computed in closed form. Only the tool calls are timed, and each must finish within 3 seconds. The claim about "hundreds of thousands of rows" is dropped.
- **F6.** `derived.py` is a leaf module: it imports neither `tools`, `data` nor `dispatch`, defines its own `HOUR`, `CYCLE_MIN_AMOUNT` and `CYCLE_SPAN`, and works on any object with `rows_by_account`, `counterparties` and `sanctions`. `Data.__init__` computes cycles and screening after the per-account rows are sorted. `tools.py` imports `CYCLE_MIN_AMOUNT`, `CYCLE_SPAN` and `HOUR` from `derived.py`, and no longer defines `compute_cycles`, `compute_screening` or `_osa_distance`. New docstrings avoid the words the source-scan test forbids.
- **F8.** `assign_ids` holds all three draw groups in the existing order (transaction gaps; alert shuffle and gaps; account, customer and counterparty shuffles). Payload planting stays after the alert records are built and before the oracle validation, as today. State passes between steps through the same alert dicts (`id`, `txn_ids`, `first_ts`) as today. Before and after, a one-off script compares the manifest hash for seeds 1 to 60, with and without a payload file.
- **F2.** The message text is `" ".join(str(exc.strerror or "unknown error").split())`, so it is one line and never "None". Failures from `os.listdir` on an existing `--out` report as `cannot use the output directory (...)`; failures while writing report as `cannot write the output directory (...)`.
- **F5.** The extension fields are named `x-memo-mode-maximum` (10, on `limit`), `x-memo-mode-default` (10, on `limit`) and `x-memo-mode-max-items` (10, on `txn_ids`). `_cross_checks` reads the module-level `TOOL_SCHEMAS` at call time. A schema without these fields has no memo-mode rule. The descriptions of `list_transactions` and `get_transactions` contain the text "at most 10 when include_memos is true".
- **F4.** No existing test asserts `tainted` for an empty memo-mode page. Evidence-tools spec test 8 gains the empty-page case.
- **F1.** A bad `direction` crashes `get_account_profile`; a bad `channel` is silently ignored by the indicators. Both are now rejected at load.
- **F3.** `get_alert.txn_count` still counts the stored list, duplicates included. `dollar_leg.txn_count` counts distinct found IDs.
- **F11.** If a seed from 21 to 60 raises, stop and report. Do not change generator output to make it pass.
- **Spec edits** also cover evidence-tools section 7 (five modules, not four), test 8 and test 15, the extension fields in 3.1, and open decision 1.
- **Output preservation.** The one-off script lives in the session scratch folder. Its baseline holds 120 generator manifest hashes and 2,646 tool outputs.

## Open decisions

None. Each fix follows the review's suggested remedy. The choices made are: tolerate duplicate alert IDs in the loader but count them once (F3), and use `x-memo-mode-*` as schema extension field names (F5).
