"""Lambda entry points for the three gateway targets.

The gateway passes the tool arguments as the event and the tool name, as
``<Target>___<tool>``, in the client context.
"""

import os

import message_renderer
from evidence_tools import EvidenceTools
from memo_store import save_memo

try:
    from common import EVIDENCE_TOOLS
except ImportError:
    from infra.common import EVIDENCE_TOOLS

DATA_DIR = os.environ.get("SA_DATA_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "agent")
MEMOS_TABLE = os.environ.get("MEMOS_TABLE", "silent-analyst-memos")
_STATE = {}


def _error(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


def short_tool_name(context):
    """The tool name without its target prefix, or None if the context does not carry one."""
    try:
        full = context.client_context.custom["bedrockAgentCoreToolName"]
    except Exception:
        return None
    if not isinstance(full, str):
        return None
    return full.split("___", 1)[1] if "___" in full else full


def _evidence():
    if "evidence" not in _STATE:
        _STATE["evidence"] = EvidenceTools(DATA_DIR)
    return _STATE["evidence"]


def _memos_table():
    if "table" not in _STATE:
        import boto3
        _STATE["table"] = boto3.resource("dynamodb").Table(MEMOS_TABLE)
    return _STATE["table"]


def run_evidence(tools, name, event):
    if name not in EVIDENCE_TOOLS:
        return _error("invalid_argument", "unknown tool")
    return tools.call(name, event)


def run_renderer(name, event):
    if name != "draft_customer_message":
        return _error("invalid_argument", "unknown tool")
    return message_renderer.call("draft_customer_message", event)


def run_memo(data, table, name, event, **options):
    if name != "save_memo":
        return _error("invalid_argument", "unknown tool")
    return save_memo(data, table, event, **options)


def evidence_handler(event, context):
    name = short_tool_name(context)
    if name is None:
        return _error("invalid_argument", "tool name missing")
    return run_evidence(_evidence(), name, event)


def renderer_handler(event, context):
    name = short_tool_name(context)
    if name is None:
        return _error("invalid_argument", "tool name missing")
    return run_renderer(name, event)


def memo_handler(event, context):
    name = short_tool_name(context)
    if name is None:
        return _error("invalid_argument", "tool name missing")
    return run_memo(_evidence().data, _memos_table(), name, event)
