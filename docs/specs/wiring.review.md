# Review outcome: wiring spec

Reviewer: a fresh subagent given the wiring spec (v1), `docs/rules.md`, `docs/specs/evidence-tools.md` and `docs/specs/message-renderer.md`, with no conversation context.

Verdict on v1: **not implementable without guessing.** Several blocking items were unverified platform facts, rule coverage was overstated, and the taint and approval design had holes. v2 resolves what can be decided on paper, turns the rest into a day-1 verification gate with fallbacks, and states plainly which rules rest on one implementation.

## Findings and dispositions

| # | Finding | Disposition in v2 |
|---|---|---|
| 1 | R8 "two layers" are one function called twice | Table now says one implementation, two call sites; `docs/rules.md` already accepts single-layer R8 |
| 2 | R3 and R6 wording in `rules.md` no longer matches (no Cedar forbid, no IAM deny, no `ClearAlert`) | Rules table rewritten; `rules.md` edits listed in section 2 |
| 3 | R4 detection date is model-supplied; "analyst-entered" unenforceable; no plausibility check | Operator enters date and flag via the client into the session record; the hook compares; plausibility rule added (not after today, not before the alert's first transaction) |
| 4 | R5 "output check" layer lost; nothing stops "SAR required" in narrative | Lexical decision-language check on memo statements added |
| 5 | R1 layers overstated; several are probabilistic | Table split into deterministic and probabilistic columns |
| 6 | R7 semantics and fail-closed side effects under-specified | Taint semantics stated (only memo reads taint); deny-only fallback if approval is cut; parse failure marks tainted |
| 7 | Contradictions with the evidence-tools spec (no writes, no clock, 13 tools) | Edit to the evidence spec listed; `memo_store` is a separate package; source-scan rule added |
| 8 | Session ID availability unverified; approvals permanent and unbound | Gate check V1 with a fallback; approval bound to tool plus argument hash |
| 9 | After-hook always-allow makes a failed taint write silent | After-hook returns deny when it cannot record taint |
| 10 | Cedar claims array; principal string; caller versus harness role | Spike verified the principal form and the harness-role-only behavior; V3 covers the nested schema with a `claims_json` fallback; Cedar sees only the harness role |
| 11 | Guardrail output-only blocks narrative, undefined client behavior | Client records intervention, shows "blocked", no retry; V6; guardrail is first to cut if false blocks are high |
| 12 | IAM not least-privilege (one Lambda role, table access, resource policies) | Four functions and six roles; attribute-level DynamoDB condition; spike showed no resource policy needed |
| 13 | Packaging: default as-of date, bundle reproducibility | As-of pinned to `2026-11-01`; manifest hash checked against the golden value |
| 14 | One Lambda for three targets is an unverified routing risk | Four functions, one per target plus the hook, as the default; V5 |
| 15 | Hook tests built on guessed event shapes; smoke test not reproducible | V2 records real events as fixtures; smoke cases S1 to S12 with fixed expectations and a model-call cap |
| 16 | Teardown ordering, log groups, tables | Explicit order; log groups; tables kept unless `--include-data` |
| 17 | Other unverified items | V1 to V7 |
| 18 | Six-day feasibility; cutting `approve.py` leaves an unopenable gate | Day-1 gate first; cut order now keeps a deny-only gate when approval is cut |

## Not addressed

- v2 was not re-reviewed.
- Real hook event shapes, session ID availability, nested schema acceptance and event ordering remain unverified until V1 to V7 run.
