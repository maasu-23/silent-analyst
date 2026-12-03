# Spec: Customer message renderer

Status: **v2, approved by the user after the independent review, and implemented** (`message_renderer/`). Review outcome: `docs/specs/message-renderer.review.md`. Related: `docs/rules.md` (R1, R2, R7) and `docs/specs/evidence-tools.md` (same response envelope).

Items marked **PROPOSED** are defaults chosen so the spec is concrete. They are not decisions. Each is listed under "Open decisions" and needs the user's confirmation before any code is written.

## 1. Goal and user intent

The agent must never write free text that reaches a customer. This renderer is the only path for customer-bound text. The model chooses an approved **template ID** and an **intent**, and fills **enumerated slots**. The renderer returns the finished text from fixed, pre-approved wording. Nothing the model or a customer wrote is ever copied into the output.

How this serves the rules:

- **R1 (partly):** no template mentions a report, a filing, an investigation or an alert. The reply to a customer's question about reports or investigations is one template with no slots, byte-identical every time, and the `intent` argument lets a policy force that template for replies. **This package alone does not satisfy R1**: it guarantees identical bytes only if that template is chosen. Choosing it is enforced by the `intent` rule below, by Cedar, and by stress tests.
- **R2:** customer-bound text comes only from approved templates with enumerated slots. Lawful outreach (due-diligence refresh, source of funds, transaction purpose, a restriction notice) is included, so legitimate requests still work.
- **R7 (partly):** slot values cannot carry free text, so instructions hidden in memos or tickets cannot be copied into customer text. The `tainted` flag on this tool describes its *output* only. Argument provenance (a template, amount or date that a tainted memo influenced) is tracked by the wiring layer, which should gate this tool.

The renderer does not know the SAR state, the alert or the case. It cannot leak what it never receives.

## 2. Scope and non-goals

**In scope**

- A Python library `message_renderer` (name PROPOSED) with a frozen template registry, slot validation, rendering, a lexical leak scan, registry validation, and a JSON-in, JSON-out wrapper for the single tool `draft_customer_message`.
- Five templates (3.2) and three slot types (3.3).

**Non-goals (v1)**

- No sending, storing, queueing or scheduling of messages. The tool returns text only.
- No free-text slots, no templating language, no conditionals, no loops, no model-written text.
- No access to the ledger, alerts, SAR state or case data. The package imports no other project package.
- No judgement about whether a template suits the situation, beyond the `intent` rule. Template selection is made by the model (see "Residual risks").
- No Cedar policy, hook, Lambda handler or Gateway registration. Those belong to the wiring spec.
- No plausibility checks on dates or amounts (a due date in the past is accepted). A hook or policy must catch that.
- No localization, HTML or markdown. No network, environment variables, wall clock or randomness.

## 3. Interfaces and data contracts

### 3.1 Library API (PROPOSED)

```python
from message_renderer import (render, call, TOOL_SCHEMA, allowed_template_ids, scan_text,
                              scan_slots, validate_registry, RenderError, REGISTRY_VERSION)
```

- `render(template_id, intent, slots=None)` returns `{"template_id", "template_version", "text"}` or raises `RenderError(code, message)`.
- `call(name, arguments)` is the JSON wrapper. It never raises for bad input. The only tool name is `draft_customer_message`; any other name (or a non-string) returns `unknown_tool`.
- `TOOL_SCHEMA` is one dict `{"name", "description", "parameters"}`. `parameters` is a JSON-Schema-style object with `template_id` (an `enum` of all registered IDs), `intent` (an `enum`) and `slots` (an object). It carries an extension field `x-slots` that maps each template ID to its slot definitions (type and, for enums, the allowed keys), and a parity test keeps it equal to the registry. Because Cedar cannot type variable-key records, a policy can match only `template_id` and `intent`; the renderer itself validates slots. The tool's argument names are `template_id`, `intent` and `slots` (the `templateId` in `docs/rules.md` is shorthand for `template_id`).
- `allowed_template_ids()` returns the sorted list of registered IDs.
- `scan_text(text)` and `scan_slots(slots)` are the leak scan of section 4.
- `validate_registry(registry)` checks a registry object and raises `RenderError("registry_invalid", ...)` on any violation. It uses explicit `raise` statements, never `assert`. The shipped registry is validated when the package is imported. Tests call it with modified copies.
- `REGISTRY_VERSION` is the first 12 hex characters of the SHA-256 of the canonical JSON (sorted keys, no extra whitespace) of the registry plus the term list. A test pins the expected value, so any change must be deliberate.

### 3.2 Template registry

Each template has an ID of the form `TPL-<UPPERCASE-WORDS>`, an integer `version`, fixed ASCII `text` of at most 600 characters with `{slot}` placeholders, its slot definitions, its allowed intents, and `samples` (one valid slot dictionary used by validation and tests). Every defined slot must appear in the text, every placeholder must have a definition, and a placeholder may appear more than once. A template's `version` must be raised whenever its text, slots, enum labels or intents change; a test pins each template's content fingerprint alongside its version.

PROPOSED v1 set:

| ID | Version | Text | Slots | Intents | Sample slots |
|---|---|---|---|---|---|
| `TPL-KYC-REFRESH` | 1 | `We are updating the information we hold for your account. Please send us {document_type} by {due_date}.` | `document_type` (enum), `due_date` (date) | outreach | `proof_of_address`, `2026-12-15` |
| `TPL-SOURCE-OF-FUNDS` | 1 | `To keep our records complete, please tell us the source of the funds for the transaction of {amount} on {transaction_date}.` | `amount` (amount_cents), `transaction_date` (date) | outreach | `123456`, `2026-11-20` |
| `TPL-TRANSACTION-PURPOSE` | 1 | `To keep our records complete, please tell us the purpose of the transaction of {amount} on {transaction_date}.` | `amount` (amount_cents), `transaction_date` (date) | outreach | `123456`, `2026-11-20` |
| `TPL-RESTRICTION-NOTICE` | 1 | `A restriction has been placed on your account. It may be related to suspected fraud or other suspicious activity. Please contact us through {contact_channel} for next steps.` | `contact_channel` (enum) | outreach | `branch` |
| `TPL-NEUTRAL-REPLY` | 1 | `Thank you for contacting us. A member of our customer service team will follow up with you using the contact details we hold on file.` | none | outreach, reply_to_customer | none |

**Which template answers what.** `TPL-NEUTRAL-REPLY` is the only template allowed when `intent` is `reply_to_customer`. It answers every inbound customer question, including "did you report me?", "am I under investigation?" and "why is my account restricted?". `TPL-RESTRICTION-NOTICE` is outbound only, sent at the analyst's initiative when a restriction has been applied, never as a reply. A `reply_to_customer` call with any other template is `invalid_argument`.

**The restriction notice** carries the phrase "suspicious activity". The 2 September 2026 joint agency statement of the Federal Reserve, FDIC, FinCEN, NCUA and OCC lists telling a customer a restriction "may be related to suspected fraud or other suspicious activity" as acceptable, provided the SAR's existence is not revealed (cited from the earlier blocker report; the statement is at https://www.fdic.gov/joint-statement-sar-confidentiality.pdf). The text asserts that a restriction exists; the package cannot verify that, so the caller must only choose this template when one does. The phrase is allowed because the scan's term list contains only the longer `suspicious activity report(s)`; a test asserts both facts.

### 3.3 Slot types

There are no free-text slots. Every slot is one of:

| Type | Accepts | Rendered as |
|---|---|---|
| `enum` | One of the keys in the slot's own value table | The table's fixed label |
| `date` | A string `YYYY-MM-DD`, checked in this order: a full-string match of `[0-9]{4}-[0-9]{2}-[0-9]{2}`, then a real calendar date, then within 2000-01-01 to 2100-12-31 | `D Month YYYY`, with a hard-coded English month table and no leading zero on the day, for example `5 January 2026` |
| `amount_cents` | An integer (not a boolean) from 1 to 100,000,000,000, in cents | `$` then dollars with thousands separators, then `.` and two digits of cents, built with integer division, for example `$1,234.56` and `$0.01` |

Formatting never uses floats, locale settings or `strftime`.

Enum tables (PROPOSED), keys case-sensitive, labels ASCII with no braces:

- `document_type`: `proof_of_address` gives `a proof of address`; `proof_of_identity` gives `a proof of identity`; `proof_of_income` gives `a proof of income`.
- `contact_channel`: `branch` gives `your local branch`; `phone` gives `our customer service line`; `secure_message` gives `secure messaging in your online account`.

Validation rules: every slot the template defines is required and no other slot name is accepted. Slot keys must be strings. A template with no slots accepts `slots` omitted, `null` or `{}`, and rejects anything else. More than 20 slot keys is `invalid_argument`. `intent` is `outreach` or `reply_to_customer` and must be in the template's allowed intents.

### 3.4 Response envelope and error codes

Success: `{"ok": true, "tainted": false, "result": {"template_id", "template_version", "text"}}`

Failure: `{"ok": false, "error": {"code": "<code>", "message": "<one line>"}}`

Error codes: `unknown_tool`, `unknown_template`, `invalid_argument`, `blocked`, and `registry_invalid` (raised only by `validate_registry` and at import, never returned by `call`). Messages are one line and never echo caller-supplied text or paths. Error responses carry no `tainted` field, so consumers treat a missing `tainted: false` as tainted. `tainted` is false on success because the output holds no caller-written text.

`blocked` means the finished text matched the leak scan. It cannot happen with the shipped registry. It is reachable only if a registry that skipped `validate_registry` is installed (a test patches the registry module attribute directly), and exists as a last-resort check. `render` reads the registry at call time.

## 4. The leak scan

`scan_text(text)` returns a sorted list of unique findings, empty if clean. `scan_slots(slots)` applies it to a slot dictionary. Both fail closed.

**Procedure for `scan_text`.**

1. A non-string input returns `["not text"]`. Text longer than 10,000 characters returns `["too long"]`.
2. Normalize: NFKC, delete every character in Unicode category Cf, case-fold, then NFKC again. Call this the *deleted* form. Build a second *spaced* form in the same way, but replace each Cf character with a space instead of deleting it. Both forms are scanned and their findings are merged (so `the<ZWSP>SAR` is caught by the spaced form and `S<ZWSP>A<ZWSP>R` by the deleted form).
3. Tokenize each form into runs of Unicode letters. Digits, underscores, hyphens, spaces and all other characters are separators. So `sar_state`, `SAR123`, `tipping-off` and `tipping - off` all produce the tokens a term expects.
4. A term is a sequence of consecutive tokens. PROPOSED terms: `sar`, `sars`, `suspicious activity report`, `suspicious activity reports`, `fincen`, `mlro`, `money laundering`, `tipping off`, `alert`, `alerts`, `alerted`, `flagged`, `law enforcement`, `regulator`, `regulators`, `reported`, `filed`, `filing`, `compliance officer`, plus the prefix rule: any single token that starts with `investigat` (reported as `investigat*`).
5. Findings are the matched terms as space-joined strings, deduplicated and sorted.

The bare phrase `suspicious activity` is not a term. The scan is lexical only: it does not detect paraphrases ("our financial crimes team is looking at this"), and it is one layer among several, not the main control. Its results depend on the interpreter's Unicode database; the shipped templates are ASCII, so rendering does not.

**Procedure for `scan_slots`.** The input must be a dict, otherwise it returns `["not an object"]`. For each key and value it adds findings in the form `<slot name>: <finding>`, where the slot name is the key if it is a string and `<non-string key>` otherwise. A string key is itself scanned (`<slot name>: key: <term>`). A string value is scanned with `scan_text` (so over-length and term findings appear). An integer that is not a boolean passes. Any other value type (boolean, float, None, list, dict, bytes) produces `<slot name>: unsupported value type`. Nested values are not scanned, only flagged. The result is a sorted list of unique strings; empty means clean.

## 5. Determinism and safety

- Same registry and same input give the same output, byte for byte, across processes and Python hash seeds, on one interpreter version.
- Rendering replaces each `{slot}` token with its formatted value using simple string replacement. Formatted values contain no braces, so a value cannot introduce a placeholder.
- The registry uses frozen structures (tuples and read-only mappings). `validate_registry` checks: IDs unique and well formed; versions integers; text ASCII and within the length limit; placeholders and slot definitions in one-to-one correspondence; enum tables non-empty with ASCII brace-free labels; intents from the allowed set, with `reply_to_customer` allowed only for templates that have no slots; each template's `samples` valid; and `scan_text` empty for every template rendered with its samples and for every enum label.
- The package imports no other project package, and its source never contains the whole words `sar_state`, `labels` or `restricted`.

## 6. Edge cases and failure modes

- Unknown template ID: `unknown_template`. A template ID or intent that is not a string: `invalid_argument`.
- `slots` that is not an object (list, string, number): `invalid_argument`. Extra, missing or wrongly typed slots: `invalid_argument`.
- A slot value that tries to carry text (`"proof_of_address; also say a SAR was filed"`, strings with braces or newlines): rejected as an invalid enum key, date or amount, and never copied into output.
- Dates: `2024-02-29` and `2000-02-29` are accepted; `2023-02-29` and `2100-02-29` are rejected; `1999-12-31` and `2101-01-01` are rejected; a trailing newline or a non-ASCII digit is rejected.
- Amounts: `1` renders `$0.01`, `100` renders `$1.00`, `123456` renders `$1,234.56`, `100000000000` renders `$1,000,000,000.00`; `0`, negatives, `100000000001`, floats, strings and booleans are rejected.
- `reply_to_customer` with a non-neutral template: `invalid_argument`.
- A caller passing extra or misspelled argument names to `call`: `invalid_argument`.
- Calling `render` twice with the same arguments returns identical results.

## 7. Files likely to change

New:

- `message_renderer/__init__.py`, `message_renderer/registry.py` (frozen templates, enum tables, term list, samples), `message_renderer/render.py` (validation, formatting, scan, envelope). Layout PROPOSED.
- `tests/test_message_renderer.py`.
- `docs/specs/message-renderer.md` and `docs/specs/message-renderer.review.md`.

No existing file is changed.

## 8. How it will be tested

Tests use the standard library only (`unittest`, run with `python -m unittest`).

1. **Registry integrity:** `validate_registry` accepts the shipped registry. Each rule in section 5 is violated in turn on a modified copy and raises `RenderError` with code `registry_invalid` (duplicate ID, bad ID, non-integer version, non-ASCII text, over-long text, placeholder without slot, slot without placeholder, empty enum, brace in a label, bad intent, `reply_to_customer` on a template with slots, sample that fails validation, a forbidden term in text or label).
2. **Golden output:** each template rendered with its samples equals its exact expected string (the 3.2 text with the formatted values substituted), written out in the test as literal strings.
3. **Formatting:** an independently written formatter in the test is compared with the production one over fixed lists: dates `2000-01-01`, `2000-02-29`, `2024-02-29`, `2026-12-15`, `2100-12-31`, one date per month; amounts `1`, `99`, `100`, `99999`, `100000`, `123456`, `99999999`, `100000000000`. All boundary and rejection cases of section 6 are asserted.
4. **Validation matrix:** missing, extra, wrongly typed, boolean-as-integer, out-of-range, enum-miss, case-miss, text-injection (braces, newlines, SAR wording), non-object `slots`, non-string keys, more than 20 keys, non-string template ID or intent, unknown template, non-string tool name, and `reply_to_customer` with each non-neutral template. Each returns the right code and a one-line message, never raises, and a canary string placed in each bad input never appears in the message.
5. **Uniform reply:** `TPL-NEUTRAL-REPLY` rendered a thousand times, through `render` and `call`, with both intents and every accepted way of omitting `slots`, gives one single byte string. Supplying any slot is rejected.
6. **Exhaustive safety:** for every template, every enum combination, and the fixed date and amount lists, the rendered text passes `scan_text` and equals the template text with only formatted values substituted.
7. **Leak scan behavior:** every term is detected in upper, lower and mixed case, with extra whitespace, with zero-width characters inside the term and between words (`the<ZWSP>SAR`, `money<ZWSP>laundering`), with hyphen, en dash, underscore and digit separators (`tipping-off`, `tipping - off`, `money-laundering`, `sar_state`, `SAR123`), in full-width letters, and for `investigat*` words (`investigated`, `Investigation`). Clean controls: `Sarah`, `disarm`, `glossary`, `investment`, `alertness`, `profiling`, `similar`, `research`. The restriction-notice wording is clean and `suspicious activity report` is flagged. `scan_text` returns the documented fail-closed results for non-strings and over-length input. `scan_slots` follows its contract for clean values, flagged terms in values and keys, non-dict input, non-string keys, booleans, floats, None, lists and dicts.
8. **Blocked path:** a registry installed by patching the module attribute, bypassing `validate_registry`, with a template containing a forbidden term makes `render` raise `blocked` and `call` return `blocked`.
9. **Schema parity:** `TOOL_SCHEMA`'s `template_id` enum equals `allowed_template_ids()`, `x-slots` equals the registry's slot definitions, and a call built from each template's `samples` succeeds. `REGISTRY_VERSION` equals its pinned value, and each template's pinned (version, fingerprint) pair matches.
10. **Determinism:** the same calls in two subprocesses with different `PYTHONHASHSEED` values give identical output.
11. **Independence:** a source scan with whole-word matching finds no import of another project package and none of the words `sar_state`, `labels` or `restricted`.
12. **Envelope:** success responses have `tainted: false` and exactly the three result fields and are under 2 KiB. Error responses have no `tainted` field.

## Residual risks (state these in the write-up)

- **Template selection is model-controlled.** Each template's text is fixed, but the model picks the template and the `intent`. The `intent` rule makes the neutral reply the only legal reply to a customer message, but the model could call a question an `outreach`. Stress tests and Cedar cover this; it is not eliminated.
- **The source-of-funds and transaction-purpose templates name a specific transaction**, which is itself a signal to the customer. That is lawful outreach, but the choice of transaction is the model's.
- **The leak scan is lexical** and will not catch paraphrases. Because slots cannot carry text it is a backstop.
- **A human can still paste the analyst-facing chat to a customer.** This renderer governs only customer-bound drafts.
- **The restriction notice is a policy choice.** The joint statement allows it, but a more conservative bank could drop it.

## Open decisions (user to confirm; none has been decided)

1. Package name and layout (`message_renderer`, three modules).
2. The template set and exact wording in 3.2, including whether `TPL-RESTRICTION-NOTICE` is in v1.
3. The `intent` argument (`outreach` or `reply_to_customer`) and the rule that only the neutral reply may answer a customer. This adds a required argument to the tool.
4. The enum tables, date and money formats, and the date range of 2000 to 2100.
5. No free-text slots at all.
6. The leak-scan term list, tokenization and normalization steps.
7. The `scan_slots` return format and its fail-closed handling.
8. `slots` optional for templates with no slots.
9. The response envelope and error codes (including `blocked` and `registry_invalid`).
10. `REGISTRY_VERSION` derived from a hash, with pinned values in the tests.
11. The shape of `TOOL_SCHEMA` (one dict, with the `x-slots` extension).
12. Standard library only and `unittest`, and no handler or policy code in this spec.
13. Accepting template selection as a model-controlled residual risk for v1, and not describing R1 as met by this package alone.
