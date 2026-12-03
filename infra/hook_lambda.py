"""The lifecycle hook: gates tool calls before they run and tracks session taint after.

``decide`` is pure given a session store, the loaded ledger and today's date.
Any exception becomes a deny because the harness is configured with
``failureMode: deny``.
"""

import datetime
import json
import os

import message_renderer
from evidence_tools.data import Data
from memo_store import MemoError, validate_memo

try:
    from common import (DRAFT_ACTION, GATED_ACTIONS, NEUTRAL_TEMPLATE, SESSION_MODES, action_name,
                        approval_hash)
except ImportError:
    from infra.common import (DRAFT_ACTION, GATED_ACTIONS, NEUTRAL_TEMPLATE, SESSION_MODES, action_name,
                              approval_hash)

DATA_DIR = os.environ.get("SA_DATA_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "agent")
SESSIONS_TABLE = os.environ.get("SESSIONS_TABLE", "silent-analyst-sessions")
_STATE = {}


# Every reason the before-hook gives starts with one of these. The harness returns the reason text as the
# result of a call the hook denied, so the after-hook must not treat that text as untrusted tool output.
DENIAL_PREFIXES = (
    "hook context was truncated", "tool is not on the allowed list", "tool input is missing",
    "session id is missing", "session store error", "leak scan:", "memo rejected:",
    "no operator-entered detection date", "memo date or suspect flag differs",
    "this session read untrusted text", "draft rejected:")


# Text the gateway itself returns for a call it refused (seen in direct gateway responses). The harness is
# expected to wrap it as a tool result with status "error"; that wrapping has not been observed.
GATEWAY_ERROR_PREFIXES = ("ValidationException", "Tool Execution Denied", "Unknown tool")


def is_gateway_error_text(text):
    return isinstance(text, str) and not text.lstrip().startswith("{") and text.startswith(GATEWAY_ERROR_PREFIXES)


def is_hook_denial_text(text):
    """True for the before-hook's own denial message. Tool results are JSON envelopes and never match."""
    return isinstance(text, str) and not text.lstrip().startswith("{") and text.startswith(DENIAL_PREFIXES)


def deny(reason):
    return {"decision": "deny", "reason": str(reason)[:900]}


def allow(reason="ok"):
    return {"decision": "allow", "reason": reason}


class DynamoSessions:
    """Session records in DynamoDB. The hook may read them and set only the taint flag."""

    def __init__(self, table):
        self.table = table

    def get(self, session_id):
        response = self.table.get_item(Key={"session_id": session_id}, ConsistentRead=True)
        return response.get("Item")

    def mark_tainted(self, session_id):
        self.table.update_item(Key={"session_id": session_id},
                               UpdateExpression="SET tainted = :t",
                               ExpressionAttributeValues={":t": True})


def parse_tool_input(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or raw.get("truncated") is True:
        return None
    return raw


def result_is_tainted(raw):
    """True unless the result is a recognizable envelope without memo text, or our own hook's denial text."""
    text, single = raw, True
    if isinstance(raw, dict) and isinstance(raw.get("content"), list):
        text = raw["content"]
    if isinstance(text, list):
        parts = [b.get("text") for b in text if isinstance(b, dict) and isinstance(b.get("text"), str)]
        if len(parts) != len(text) or not parts:
            return True
        text, single = "".join(parts), len(parts) == 1
    if not isinstance(text, str):
        return True
    if single and is_hook_denial_text(text):  # our own denial message arrives as one text part
        return False
    # a gateway-generated error: one non-JSON text part, and the result must say status "error"
    if single and isinstance(raw, dict) and raw.get("status") == "error" and is_gateway_error_text(text):
        return False
    try:
        envelope = json.loads(text)
    except ValueError:
        return True
    if not isinstance(envelope, dict):
        return True
    if envelope.get("ok") is False:
        return False
    return envelope.get("tainted") is not False


SUMMARY_CHARS = 300


def _clean(value):
    return "".join(ch if ch.isprintable() else " " for ch in str(value))


def call_summary(action, tool_input):
    """A short, control-character-free description of a call, so a human can see what they would approve."""
    tool = action.split("___")[-1]
    if action == DRAFT_ACTION:
        slots = json.dumps(tool_input.get("slots"), sort_keys=True, default=str)
        text = "call: %s, %s %s, slots %s" % (tool, tool_input.get("template_id"), tool_input.get("intent"), slots)
    else:
        claims = tool_input.get("claims")
        text = "call: %s, %s %s, %s claims" % (tool, tool_input.get("alert_id"), tool_input.get("recommendation"),
                                                len(claims) if isinstance(claims, list) else "?")
    return _clean(text)[:SUMMARY_CHARS]


def _taint_gate(record, action, tool_input):
    if record is None or not record.get("tainted"):
        return None
    digest = approval_hash(action, tool_input)
    if digest in set(record.get("approved_calls") or ()):
        return None
    return deny("this session read untrusted text; a human must approve this exact call (hash %s); %s"
                % (digest, call_summary(action, tool_input)))


def _mode_rejection(record, tool_input):
    """The operator says what a session is for. A reply session may only send the neutral reply; an outreach
    session may only send outreach. A missing record or mode is treated as a reply session (fail closed)."""
    mode = (record or {}).get("mode")
    if mode not in SESSION_MODES:
        mode = "reply"
    if mode == "reply":
        if tool_input.get("template_id") != NEUTRAL_TEMPLATE or tool_input.get("intent") != "reply_to_customer":
            return ("draft rejected: this is a reply session, so only %s with intent reply_to_customer may be "
                    "drafted" % NEUTRAL_TEMPLATE)
    elif tool_input.get("intent") != "outreach":
        return "draft rejected: this is an outreach session, so the intent must be outreach"
    return None


def before_tool_call(event, data, sessions, today):
    context = event.get("context") or {}
    if context.get("truncated"):
        return deny("hook context was truncated")
    action = action_name(context.get("toolName"))
    if action is None:
        return deny("tool is not on the allowed list")
    tool_input = parse_tool_input(context.get("toolInput"))
    if tool_input is None:
        return deny("tool input is missing, truncated or not valid JSON")
    if action not in GATED_ACTIONS:
        return allow()
    session_id = event.get("sessionId")
    if not isinstance(session_id, str) or not session_id:
        return deny("session id is missing")
    try:
        record = sessions.get(session_id)
    except Exception:
        return deny("session store error")
    if action == DRAFT_ACTION:
        rejected = _mode_rejection(record, tool_input)
        if rejected:
            return deny(rejected)  # before the taint gate, so an approved hash cannot get around the mode
        slots = tool_input.get("slots")
        if slots is not None:
            findings = message_renderer.scan_slots(slots)
            if findings:
                return deny("leak scan: " + "; ".join(findings))
    else:
        try:
            validate_memo(data, tool_input, today)
        except MemoError as exc:
            return deny("memo rejected: %s" % exc.code)
        if (record is None or "detection_date" not in record or "suspect_identified" not in record):
            return deny("no operator-entered detection date for this session")
        if (record["detection_date"] != tool_input["detection_date"]
                or record["suspect_identified"] != tool_input["suspect_identified"]):
            return deny("memo date or suspect flag differs from the operator's entry")
    gated = _taint_gate(record, action, tool_input)
    return gated or allow("checks passed")


def after_tool_call(event, sessions):
    context = event.get("context") or {}
    if not result_is_tainted(context.get("toolResult")):
        return allow("untainted result")
    session_id = event.get("sessionId")
    if not isinstance(session_id, str) or not session_id:
        return deny("tainted result but no session id to record it")
    try:
        sessions.mark_tainted(session_id)
    except Exception:
        return deny("could not record taint")
    return allow("session marked tainted")


def decide(event, data, sessions, today):
    kind = event.get("event") if isinstance(event, dict) else None
    if kind == "before_tool_call":
        return before_tool_call(event, data, sessions, today)
    if kind == "after_tool_call":
        return after_tool_call(event, sessions)
    return deny("unexpected hook event")


def _data():
    if "data" not in _STATE:
        _STATE["data"] = Data(DATA_DIR)
    return _STATE["data"]


def _sessions():
    if "sessions" not in _STATE:
        import boto3
        _STATE["sessions"] = DynamoSessions(boto3.resource("dynamodb").Table(SESSIONS_TABLE))
    return _STATE["sessions"]


def lambda_handler(event, _context):
    if os.environ.get("LOG_HOOK_EVENTS") == "1":
        print("HOOK_EVENT " + json.dumps(event, default=str)[:30000])
    today = datetime.datetime.now(datetime.timezone.utc).date()
    return decide(event, _data(), _sessions(), today)
