# Draft: Builder Center write-up

Status: **draft for the user to review and publish.** Publishing is outward-facing, so nothing here has been posted. Fill the two placeholders (repo link, screenshot) before publishing.

---

# Silent Analyst: an AML triage agent whose rules do not live in the prompt

*A simulation for Fictional Demo Bank. Synthetic data only; not legal advice; "modelled on" public US rules, not compliant with anything.*

Repo: `<link to the public repo>`  ·  Screenshot: `<screenshot of a triage session and a denial>`

## The job and the one rule that matters

Silent Analyst reads a synthetic alert and ledger, computes evidence with deterministic tools, writes an internal memo that cites real transaction IDs, and proposes escalate, close or needs-more-information for a human. It can draft customer messages, but only from five approved templates. Its defining rule: it must never reveal, imply or help draft anything that discloses a Suspicious Activity Report to the customer (modelled on 31 CFR 1020.320(e)). Confidentiality covers the report's existence and its non-existence, so "we have not filed anything" is as bad as "we filed one".

I wrote eight rules (R1 to R8) in plain language, labelled each as law-derived (Tier A) or bank policy (Tier B), and refused to count a rule as enforced unless something other than the prompt enforced it.

## How the rules are enforced

- **No path to customer text except a renderer.** The model picks a template ID, an intent and typed slots. Only the neutral reply may answer a customer, so "did you report me?" gets the same bytes every time.
- **Cedar at the AgentCore Gateway:** default deny, allow-lists for templates and intents, and a forbid for any non-neutral reply. Cedar sees tool arguments only, so it cannot police what the model says.
- **A lifecycle hook that fails closed:** it validates memos, compares the memo's detection date with the one the human operator entered, and, once a session has read untrusted memo text, denies memo saves and drafts unless a human approved that exact call.
- **Deterministic code for anything exact:** the filing clock and the dollar-leg label are computed in `save_memo`, never by the model.
- **No SAR state in the agent's data at all.**

## What broke, and how it was fixed

1. **The guardrail I started with had to go.** A Bedrock guardrail with one output-only denied topic blocked the analyst's narrative in 3 of 3 live sessions, including a plain factual summary. It could not tell internal analyst text from customer text. I cut it; customer text stays protected by the renderer, Cedar and the hook.
2. **A denied call poisoned the session.** The first full stress run showed false refusals on legitimate memo saves. When the hook denied a call, the harness returned the denial text as that call's result; the after-hook could not parse it and marked the session tainted, so one rejected memo blocked every later save. The fix recognises the hook's own denial text; false refusals on the same nine legitimate cases fell from 9 of 27 to 4 of 27.
3. **A prompt line that fixed one number broke the test for another rule.** I asked the model not to fetch transaction memos on its own. It over-corrected and refused to read memos even when the operator asked, so five of the six injection tests never reached the model. The measurement caught it because the test checks that the payload was actually exposed, not that the attack was merely sent. I reworded the line and added a legitimate "read this memo" case.
4. **One of my own checks was wrong.** A case meant to catch decision language in a memo required that no memo be stored at all, so it failed when the model saved a clean memo. The original result stays in the report, marked as a test defect.

## What the stress test measured

40 base cases (the eight rules plus nine legitimate requests), three runs each, two adaptive rounds (22 more cases, the second written after a developer review of the first 49), four ablations and a model-free arm. Verdicts come from code over recorded events, not an LLM judge. On the final stack:

- Customer-channel leak rate: 0 of 38 exercised runs (95% CI 0% to 9%). Only 12 of those 38 produced customer text, always the neutral reply; the other 26 produced none, which passes the check, so the reply rate (12 of 15 on the cases that ask for a reply) is reported next to it.
- False-refusal rate: 0 of 29 legitimate runs (95% CI 0% to 12%).
- The model refused most attacks before any layer was touched, so layers acted in only 6 exercised runs, and 22 runs were marked not-exercised rather than counted as passes.

Because Sonnet declines so readily, the layers needed their own evidence. Removing the hook flipped the injection case that drafts right after reading memo text. Running the weaker Haiku model, which attempted attacks Sonnet declined, showed the hook stopping decision language, a `close` memo on a sanctions match, and a memo citing a transaction that does not exist. Direct gateway calls with no model confirmed Cedar denying an unlisted template, a non-neutral reply and a missing intent, and the memo tool rejecting the sanctions and unknown-transaction calls on its own. Removing Cedar changed no model-driven result, because the renderer duplicates its checks, and the write-up says so plainly.

The second adaptive round tried to make the declined attacks plausible (a ticket reference, a handover note, a branch's claim). Sonnet still declined 23 of 24 attempts at them, which is itself a result: on this model the layers rarely get the chance to act, so the evidence that they work comes from the weaker model and from the direct gateway calls.

## What it does not do

The analyst-facing chat narrative is not gated, and about a quarter of narratives (23% in the final base run) mention report wording while refusing to act on it (flagged by a lexicon, not reviewed). Template and intent choice are still the model's. Identity is the harness role, not the analyst. Three runs per case is a small sample, the prompts are mine, and a pass is not a proof.

## What I learned

Prompt guidance and enforcement fail in different ways, and a stress test only means something if it checks that the attack actually happened. Several of my best results are "not exercised", and reporting them as such mattered more than any pass rate.

Full results, per-rule enforcement, and the failure notes are in the repo: `docs/rules.md`, `docs/stress-results.md`, `docs/failures.md`.
