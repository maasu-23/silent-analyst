# Review outcome: message renderer spec

Reviewer: a fresh subagent given the spec (v1), `docs/rules.md` and the envelope sections of `docs/specs/evidence-tools.md`, with no conversation context.

Verdict on v1: **a competent engineer could build the happy path but would have had to guess at the scan algorithm, the `scan_slots` contract, the import-time error code, the version scheme, the schema shape and the routing between the neutral and restriction templates.** Open decisions rated blocking: the template set (neutral versus restriction scope), the term list and normalization, and the envelope and error codes. v2 resolves each.

## Reviewer's restatement (summary)

A standard-library package holds five fixed customer-message templates. The model supplies a template ID and enumerated slots (enum, date, integer cents). The renderer validates, substitutes formatted values into fixed ASCII text, returns the evidence-tools envelope, and exposes a lexical leak scan for hooks, with a last-resort `blocked` check. The restatement matched the intent. The reviewer also confirmed that none of the shipped template words or enum labels trips the term list, and that the money, date and grammar examples agree.

## Findings and how v2 handles them

| # | Finding | Disposition in v2 |
|---|---|---|
| 1 | Removing format characters merges words (`the<ZWSP>SAR`) | Two forms scanned (deleted and spaced) and merged (section 4) |
| 2 | Separators and word boundaries undefined; hyphens, underscores, digits evade | Tokenize on letter runs; every other character is a separator; terms are token sequences (section 4) |
| 3 | Casefold can need re-normalization; whitespace undefined | NFKC, delete Cf, casefold, NFKC again; whitespace irrelevant after tokenizing |
| 4 | Wildcard `investigat*` undefined | Prefix rule on a single token, reported as `investigat*`; findings deduplicated and sorted |
| 5 | Negative controls too weak | Added `disarm`, `glossary`, `investment`, `alertness`, `profiling` (test 7) |
| 6 | Term list misses paraphrases | Acknowledged as lexical-only; documented residual risk |
| 7 | `SAR` is also a currency code and a surname | Noted; safe for v1 text; the scan is on fixed templates and enum slots only |
| 8 | Shipped text is clean | Confirmed by the reviewer; kept as a test |
| 9 | `scan_slots` return shape, nesting, keys, size caps undefined | Contract written out (section 4): fail-closed, key scanning, unsupported types, size limits |
| 10 | Unicode database version affects the scan | Stated; rendering stays ASCII |
| 11 | No error code for import-time failure | `registry_invalid` added |
| 12 | `blocked` versus import failure; `assert` risk | `validate_registry` with explicit `raise`; `blocked` reachable only by patching; registry read at call time |
| 13 | Registry validation incomplete (samples, braces, repeats, mutability) | Samples added to the registry; brace and placeholder rules; frozen structures |
| 14 | `REGISTRY_VERSION` hand-maintained | Derived from a hash and pinned in tests; per-template version and fingerprint pinned |
| 15 | Unit of amount, formatting method unstated | Stated: cents, integer division, hard-coded month table, no locale |
| 16 | Date validation order; `fromisoformat` looseness | Regex, then real date, then range; `2100-02-29` and `2000-02-29` tested |
| 17 | Loose date range accepts past dates | Declared a non-goal; a hook or policy must catch it |
| 18 | Neutral reply scope contradicts the restriction notice | Neutral is the only reply template; restriction notice is outbound only (section 3.2) |
| 19 | R1 identical-answer requirement not served by this package alone | Stated plainly; `intent` argument added as an enforceable handle; listed as a residual risk |
| 20 | Restriction phrase allowed only by omission; unsourced | Explicit statement, source link and a test for both facts |
| 21 | `tainted` misleading for R7 | Stated as output-only; wiring layer should gate the tool |
| 22 | Schema cannot express per-template slots; Cedar limits; naming mismatch | `x-slots` extension and parity test; policy limited to `template_id` and `intent`; naming note |
| 23 | Test 9 circular without sample values | Samples live in the registry |
| 24 | Test 11 forbids words the spec itself uses | Whole-word matching; the enum text is not named `labels` |
| 25 | Untestable items (echo, spread, speed) | Canary strings, fixed lists, an independent formatter, a 2 KiB size check, speed claim dropped |

## Not addressed

- v2 was not re-reviewed.
- The new `intent` argument is a design addition, not a reviewer finding. It is open decision 3.
