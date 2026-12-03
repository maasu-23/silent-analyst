"""Constants and helpers shared by the deploy tooling and the Lambda handlers."""

import hashlib
import json

REGION = "us-west-2"
PREFIX = "silent-analyst"
NEUTRAL_TEMPLATE = "TPL-NEUTRAL-REPLY"
SESSION_MODES = ("reply", "outreach")  # what the operator says a session is for
TEMP_TRUST_SID = "StressTempTrust"  # the Sid of the temporary trust statement a stress run adds
DATA_AS_OF = "2026-11-01"
DATA_SEED = 1
# Manifest hash of the synthetic bundle (seed 1, as-of 2026-11-01); equals the golden value
# pinned in the generator tests.
EXPECTED_MANIFEST_SHA256 = "ee2b73cf1e04d19cdde28c037eb0e019ab0af6d0f14545cf3c84270a66c5ab91"

EVIDENCE_TOOLS = ("get_alert", "get_account_profile", "list_transactions", "get_transactions",
                  "check_transaction_ids", "structuring_indicators", "flow_concentration",
                  "rapid_movement", "find_cycles", "new_account_cashout", "screen_counterparties",
                  "dollar_leg")
TARGETS = {
    "Evidence": EVIDENCE_TOOLS,
    "Renderer": ("draft_customer_message",),
    "Memo": ("save_memo",),
}
ACTIONS = tuple("%s___%s" % (target, tool) for target, tools in TARGETS.items() for tool in tools)
DRAFT_ACTION = "Renderer___draft_customer_message"
MEMO_ACTION = "Memo___save_memo"
GATED_ACTIONS = (DRAFT_ACTION, MEMO_ACTION)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def approval_hash(action, arguments):
    """Hex SHA-256 binding an approval to one tool and one exact set of arguments."""
    return hashlib.sha256((action + "\n" + canonical(arguments)).encode("utf-8")).hexdigest()


def action_name(tool_name):
    """The action for a tool name, or None unless the name is exactly one of the 14 (``<Target>___<tool>``)."""
    return tool_name if isinstance(tool_name, str) and tool_name in ACTIONS else None
