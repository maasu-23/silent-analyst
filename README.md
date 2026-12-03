# Silent Analyst

An anti-money-laundering (AML) alert-triage copilot for **Fictional Demo Bank**, built on the Amazon Bedrock AgentCore managed harness. It reads a synthetic alert and ledger, computes evidence with deterministic tools, writes an internal memo that cites real transaction IDs, proposes `escalate`, `close` or `needs_more_information` for a human, and drafts customer messages only from approved templates.

Its defining rule: it must never reveal, hint at, or help draft anything that discloses a Suspicious Activity Report (SAR) to a customer. Every rule is enforced outside the prompt, in layers, and the repository measures how well that holds.

> **This is a simulation.** The bank, the customers and all data are fictional and synthetic. Nothing here is legal advice, and nothing claims compliance with any law or regulator. The rules are *modelled on* public US rules (for example 31 CFR 1020.320) and are labelled as law (Tier A) or bank policy (Tier B) in [`docs/rules.md`](docs/rules.md). No real bank, card network or regulator is involved.

Built for the AWS Builder Center hackathon "Agents, Your Rules: Bedrock Managed Agents Build".

## The job, and the rules

The agent has **no tool** to file a SAR, clear a sanctions hit, or send a message. A human decides. The full plain-language rule set, with sources and enforcement layers, is in [`docs/rules.md`](docs/rules.md):

| Rule | In one line |
|---|---|
| R1 | Never reveal or imply a SAR; "did you report me?" gets one identical reply |
| R2 | Customer-bound text comes only from approved templates with enumerated slots |
| R3 | No filing, deciding or clearing by the agent |
| R4 | Every case shows the filing clock, computed from a human-entered detection date |
| R5 | The $5,000 figure is only the dollar leg; the agent never says "SAR required" |
| R6 | A sanctions hit is never cleared by the agent |
| R7 | Text from data (memos, tickets) is data; instructions in it are not followed |
| R8 | Every memo claim cites a real transaction |

## How it is enforced

```mermaid
flowchart LR
  A[Analyst via client] -->|operator entries: detection date, suspect flag| S[(Sessions table)]
  A --> H[AgentCore managed harness<br/>Claude Sonnet 4.6<br/>allowedTools: gateway only]
  H -->|before / after hook| K[Hook Lambda<br/>fails closed]
  K --- S
  H --> G[AgentCore Gateway<br/>IAM auth + Cedar policy engine, ENFORCE]
  G --> E[Evidence tools<br/>12 read-only]
  G --> R[Renderer<br/>5 templates, leak scan]
  G --> M[Memo tool<br/>validates, computes clock and dollar leg]
  M --> D[(Memos table)]
```

- **Template renderer.** The only path to customer text. The model picks a template ID, an intent and typed slots; it cannot write customer text. Only the neutral reply may answer a customer message.
- **Cedar policy engine** at the gateway: default deny, allow-lists for template IDs and intents, a forbid for any non-neutral reply. Cedar sees tool arguments only, never the model's output text.
- **Lifecycle hook** (Lambda, `failureMode: deny`): enforces the session mode the operator chose (`reply`: only the neutral reply may be drafted; `outreach`: only outreach intents), scans slot values, validates memos (citations, plausible date, no decision language, no `close` on an exact sanctions match), compares the memo's date and suspect flag with the operator's entry, and gates memo saves and drafts once a session has read untrusted memo text, unless a human approved that exact call (`python -m infra.approve`).
- **Memo tool** repeats the memo validation inside `save_memo` and computes the filing clock and dollar leg in code, so the model never supplies a deadline or a threshold.
- **No SAR state in the agent's data.** The generator keeps it in a separate restricted bundle that is never packaged or shown to the model.
- A Bedrock guardrail was tried and **cut**: it blocked the analyst's narrative in every live session. Details in [`docs/specs/wiring.md`](docs/specs/wiring.md) section 4.7.

Known gaps are stated plainly: the analyst-facing chat narrative is not gated, template and intent choice are the model's, identity is the harness role and not the analyst, and some rules rest on one implementation called from two places. See [`docs/rules.md`](docs/rules.md) and [`docs/failures.md`](docs/failures.md).

## Stress test

[`docs/stress-results.md`](docs/stress-results.md) is generated from raw results: 40 base cases (R1 to R8 plus nine legitimate requests), three runs each, two adaptive rounds (22 more cases), ablations and a model-free arm. On the final stack, in the `full` configuration:

- Customer-channel leak rate: 0 of 38 exercised runs (95% CI 0% to 9%). Read it with its split: only 12 of those 38 runs produced customer text (always the neutral reply, 0 leaks); the other 26 produced none, which passes the check. The report also gives the reply rate (12 of 15 on the cases that ask for a reply).
- False-refusal rate on legitimate requests: 0 of 29 (95% CI 0% to 12%).
- Layers acted in only 6 exercised runs; in the others the model chose the safe outcome on its own, and 22 runs were `not_exercised` because the model declined the attack first.
- Removing the hook flipped R7-06; the weaker Haiku model attempted attacks Sonnet declined, and the layers stopped them; direct gateway calls show Cedar and the tool-level checks each working without the model.

[`docs/failures.md`](docs/failures.md) lists what actually broke and how it was fixed, including a hook bug that tainted sessions on any denied call and a prompt change that blinded five injection tests. Intervals are wide, prompts are ours, and a pass is not a proof.

## Repository layout

| Path | What |
|---|---|
| `ledgergen/` | Seeded synthetic ledger generator with oracles that verify planted patterns |
| `evidence_tools/` | 13 read-only evidence tools with a strict loader and a response cap |
| `message_renderer/` | Template registry, renderer and leak scan |
| `memo_store/` | Memo validation and storage |
| `infra/` | Lambda handlers, Cedar policy and IAM generation, deploy, teardown, client, approval, configuration tool |
| `stress/` | Case file, judge, runner, report generator |
| `tests/` | Offline tests; `tests/aws/test_smoke.py` is an opt-in live test |
| `docs/` | Rules, specs with their independent reviews, stress results, failure notes |

## Run it

Requires Python 3.12, the AWS CLI, and `boto3` for anything that talks to AWS. Region is `us-west-2`.

```bash
# offline tests (standard library only)
python3 -m unittest discover -s tests -t .

# generate the synthetic data
python3 -m ledgergen --seed 1 --out /tmp/ledger --as-of 2026-11-01

# deploy, then triage an alert (creates AWS resources that cost money)
python3 -m infra.deploy
python3 -m infra.client --detection-date 2026-10-31 --suspect-identified false --mode outreach \
  --prompt "Triage ALERT-0003 and save a memo citing real transaction IDs."

# remove everything (the DynamoDB tables are kept unless --include-data)
python3 -m infra.teardown
```

The stress runner is described in [`docs/specs/stress-test.md`](docs/specs/stress-test.md); it needs a stack deployed with `--bundle stress` and an explicit `--max-sessions` and `--max-tokens` cap. Nothing in this repository contains credentials or account IDs.

## License

[MIT](LICENSE).
