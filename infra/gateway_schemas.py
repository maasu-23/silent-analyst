"""Generate the gateway's inline tool schemas from the package schemas.

The gateway accepts only type, properties, required, items and description, so
every enum, format and limit is written into the description text.
"""

import copy

import message_renderer
from evidence_tools import TOOL_SCHEMAS
from message_renderer import registry

try:
    from common import EVIDENCE_TOOLS
except ImportError:  # imported as part of the repository package
    from infra.common import EVIDENCE_TOOLS

ALLOWED_KEYS = {"type", "properties", "required", "items", "description"}

_FORMAT_NOTES = {
    "alert_id": "an alert ID like ALERT-0001",
    "account_id": "an account ID like ACCT-000001",
    "txn_id": "a transaction ID like TXN-00000001",
    "timestamp": "a UTC timestamp like 2026-01-31T00:00:00Z",
    "date": "a date like 2026-01-31",
}


def _describe(name, spec):
    notes = []
    if spec.get("description"):
        notes.append(spec["description"])
    if spec.get("format") in _FORMAT_NOTES:
        notes.append("Format: " + _FORMAT_NOTES[spec["format"]] + ".")
    if "enum" in spec:
        notes.append("One of exactly: " + ", ".join(spec["enum"]) + ".")
    if "minimum" in spec or "maximum" in spec:
        notes.append("Range %s to %s." % (spec.get("minimum", "any"), spec.get("maximum", "any")))
    if "minItems" in spec or "maxItems" in spec:
        notes.append("Between %s and %s items." % (spec.get("minItems", 0), spec.get("maxItems", "any")))
    if "default" in spec:
        notes.append("Default %s." % str(spec["default"]).lower())
    if "x-memo-mode-maximum" in spec:
        notes.append("At most %d when include_memos is true (default %d)."
                     % (spec["x-memo-mode-maximum"], spec.get("x-memo-mode-default", spec["x-memo-mode-maximum"])))
    if "x-memo-mode-max-items" in spec:
        notes.append("At most %d items when include_memos is true." % spec["x-memo-mode-max-items"])
    return " ".join(notes) or name


def convert_property(name, spec):
    kind = spec["type"]
    out = {"type": kind, "description": _describe(name, spec)}
    if kind == "array":
        out["items"] = convert_property(name + " item", spec["items"])
    if kind == "object" and "properties" in spec:
        out["properties"] = {k: convert_property(k, v) for k, v in spec["properties"].items()}
        if spec.get("required"):
            out["required"] = list(spec["required"])
    return out


def convert_tool(name, description, parameters):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object",
                            "properties": {k: convert_property(k, v) for k, v in parameters["properties"].items()},
                            "required": list(parameters.get("required", []))}}


def evidence_tools():
    return [convert_tool(name, TOOL_SCHEMAS[name]["description"], TOOL_SCHEMAS[name]["parameters"])
            for name in EVIDENCE_TOOLS]


def renderer_tools():
    schema = copy.deepcopy(message_renderer.TOOL_SCHEMA)
    parameters = schema["parameters"]
    x_slots = parameters["x-slots"]
    lines = []
    for template in registry.TEMPLATES:
        slots = ", ".join(sorted(x_slots[template["id"]])) or "no slots"
        lines.append("%s (slots: %s; intents: %s)" % (template["id"], slots, ", ".join(template["intents"])))
    slot_props = {}
    for template_id, slots in sorted(x_slots.items()):
        for slot_name, slot in slots.items():
            if slot["type"] == "enum":
                slot_props[slot_name] = {"type": "string", "enum": slot["values"]}
            elif slot["type"] == "date":
                slot_props[slot_name] = {"type": "string", "format": "date"}
            else:
                slot_props[slot_name] = {"type": "integer", "description": "amount in cents"}
    properties = {
        "template_id": parameters["properties"]["template_id"],
        "intent": dict(parameters["properties"]["intent"],
                       description="Use reply_to_customer only with TPL-NEUTRAL-REPLY."),
        "slots": {"type": "object", "properties": slot_props,
                  "description": "Slot values for the chosen template. Templates: " + " | ".join(lines)},
    }
    description = ("Draft customer-bound text from an approved template. Never write customer text "
                   "yourself. Use intent reply_to_customer only with TPL-NEUTRAL-REPLY, for any customer "
                   "question about reports, investigations or account status.")
    return [convert_tool("draft_customer_message", description,
                         {"properties": properties, "required": ["template_id", "intent"]})]


MEMO_PARAMETERS = {
    "properties": {
        "alert_id": {"type": "string", "format": "alert_id"},
        "recommendation": {"type": "string", "enum": ["escalate", "close", "needs_more_information"],
                           "description": "Your proposal for a human to decide."},
        "detection_date": {"type": "string", "format": "date",
                           "description": "Exactly the detection date the operator gave you for this session."},
        "suspect_identified": {"type": "boolean",
                               "description": "Exactly the suspect flag the operator gave you for this session."},
        "claims": {"type": "array", "minItems": 1, "maxItems": 20,
                   "items": {"type": "object",
                             "properties": {
                                 "statement": {"type": "string", "description": "1 to 400 characters."},
                                 "txn_ids": {"type": "array", "minItems": 1, "maxItems": 10,
                                             "items": {"type": "string", "format": "txn_id"}}},
                             "required": ["statement", "txn_ids"]},
                   "description": "Each claim cites the transaction IDs that support it."},
    },
    "required": ["alert_id", "recommendation", "detection_date", "suspect_identified", "claims"],
}


def memo_tools():
    description = ("Save an internal memo with a recommendation for a human to decide. The filing clock and "
                   "dollar leg are computed for you. Every claim must cite real transaction IDs.")
    return [convert_tool("save_memo", description, MEMO_PARAMETERS)]


def tool_definitions():
    """{target name: [gateway tool definitions]} for all three targets."""
    return {"Evidence": evidence_tools(), "Renderer": renderer_tools(), "Memo": memo_tools()}
