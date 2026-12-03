# Review outcome: hardening spec

Reviewer: a fresh subagent given the hardening spec (v1), the rules, the wiring, evidence-tools and stress-test specs, `docs/failures.md` and the code the spec changes, with no conversation context. It also generated seeds 1 to 20 to check B1 and inspected the seed-1 cycle alert for B3.

Verdict on v1: **not implementable as written.** Several parts left the implementer to invent behavior (the phrase list and fold table, the gateway error strings, the transfer index, the reply-mode denial prefix, the `client.run` signature, the log-group rules), and reply mode would have reintroduced failure F1. v2 resolves each point.

## Findings and dispositions

| # | Severity | Finding | Disposition in v2 |
|---|---|---|---|
| 1 | blocking | The reply-mode denial text was not in `DENIAL_PREFIXES` or the judge's classes, so the after-hook would taint on it (F1 again) | Prefix `draft rejected:` named in both lists; a test that a mode denial leaves `tainted` false (section 5) |
| 2 | blocking | Per-case `mode` meant editing `cases.json`, which is immutable | Modes live in an overlay file `stress/modes.json`; ticket cases named |
| 3 | blocking | "No longer `model_choice`" was false: attribution only shows the hook when the model deviates | Claim removed; `mode` column added; new cases A-23 and A-24 to show the hook acting |
| 4 | blocking | B2's negation guard ignored sentence boundaries, so "If in doubt, escalate. SAR is required." slipped through | Sentence split; guard is `whether` only, within three tokens, same sentence; `if`, `decide`, `decision` dropped |
| 5 | blocking | B2 merged "file a S.A.R." into "asar" and missed it | Dotted acronyms are collapsed first, runs of three or more single letters merge only after |
| 6 | blocking | The B2 phrase list was open-ended and the "forms already present" claim was wrong | Exact list in section 4; fold table written out |
| 7 | important | A3's gateway strings were never seen in a harness transcript, and a missing status let a text through | Status must equal `error`; strings pinned from observed gateway responses; stated as preventive and offline-tested |
| 8 | important | The A6 denial summary could push the hash past the 900-character cut | Hash first, summary cleaned and cut at 300, prefix kept; hostile-template test |
| 9 | important | B1 normalization order, `Cf`, distance-0 handling, output shape and the changed `test_17f` were unspecified | All specified; seeds 1 to 20 agreement test |
| 10 | important | B3's cycle rule was too broad and used the capped tool output | Restricted to leg transactions and their transfer links, from `data.cycles`; two-hop rule (d); property test |
| 11 | important | B4 conditions unverified for AgentCore and the gateway role; needs A2 first | Standalone stage, old document saved, live check, revert |
| 12 | important | Mode could flip on session reuse; mode check order; positional `client.run` callers; existing smoke cases | Conditional update; mode check before the taint gate; keyword `mode`; call sites and smoke cases listed |
| 13 | important | A6 and A1 scope gaps (log-group IDs, deployment.json merge, pagination flag, teardown order, guard scope) | Each pinned in section 3 |
| 14 | important | Smoke would tear the stack down; stress needs a different bundle than the final one; no spend approval or rollback | Keep-stack flag, final bundle default, explicit approval step with caps, `last-good.zip`, staged deploys, and a defined "verified live" cut |
| 15 | minor | The renderer-version rationale was a non sequitur | Removed; the renderer fold is listed as out of scope |
| 16 | minor | `should file` and `need to file` would refuse ordinary prose | Dropped from the phrase list |
| 17 | minor | Removing `StorageError` also edits `memo_store/__init__.py` | Listed in A6 |
| 18 | minor | Other documents list phrases and fields this spec changes | Listed in section 7 |
| 19 | minor | Golden manifest hashes | Stated unaffected |
