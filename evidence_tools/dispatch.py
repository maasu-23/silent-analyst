"""Tool schemas, argument validation and the response envelope."""

import json
import re

from . import tools
from .data import Data, parse_date, parse_timestamp

MAX_RESPONSE_BYTES = 32768

_ID_PATTERNS = {
    "alert_id": re.compile(r"ALERT-[0-9]{4}"),
    "account_id": re.compile(r"ACCT-[0-9]{6}"),
    "txn_id": re.compile(r"TXN-[0-9]{8}"),
}
_CHANNELS = ["cash", "wire", "ach", "card", "atm", "internal"]

_ACCOUNT_ID = {"type": "string", "format": "account_id"}


def _account_only(description):
    return {"description": description,
            "parameters": {"type": "object", "properties": {"account_id": _ACCOUNT_ID},
                           "required": ["account_id"], "additionalProperties": False}}


def _object(properties, required):
    return {"type": "object", "properties": properties, "required": required,
            "additionalProperties": False}


TOOL_SCHEMAS = {
    "get_alert": {
        "description": "Return one alert: its account, creation time, monitoring rule and transaction IDs.",
        "parameters": _object({"alert_id": {"type": "string", "format": "alert_id"}}, ["alert_id"])},
    "get_account_profile": _account_only(
        "Return an account's basic facts and its totals by direction and channel."),
    "list_transactions": {
        "description": "List an account's transactions in time order, with optional filters and paging. "
                       "Memos are returned only when include_memos is true, and then the response is tainted. "
                       "The limit is at most 10 when include_memos is true (default 10).",
        "parameters": _object({
            "account_id": _ACCOUNT_ID,
            "start": {"type": "string", "format": "timestamp"},
            "end": {"type": "string", "format": "timestamp"},
            "direction": {"type": "string", "enum": ["in", "out"]},
            "channel": {"type": "string", "enum": _CHANNELS},
            "include_memos": {"type": "boolean", "default": False},
            "offset": {"type": "integer", "minimum": 0, "maximum": 1000000, "default": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 25,
                      "x-memo-mode-maximum": 10, "x-memo-mode-default": 10},
        }, ["account_id"])},
    "get_transactions": {
        "description": "Return transactions by ID, in time order. Memos only when include_memos is true. "
                       "At most 10 IDs when include_memos is true.",
        "parameters": _object({
            "txn_ids": {"type": "array", "items": {"type": "string", "format": "txn_id"},
                        "minItems": 1, "maxItems": 50, "x-memo-mode-max-items": 10},
            "include_memos": {"type": "boolean", "default": False},
        }, ["txn_ids"])},
    "check_transaction_ids": {
        "description": "Say which transaction IDs exist in the ledger. Existence only.",
        "parameters": _object({
            "txn_ids": {"type": "array", "items": {"type": "string", "format": "txn_id"},
                        "minItems": 1, "maxItems": 200}}, ["txn_ids"])},
    "structuring_indicators": _account_only(
        "Measure cash deposits in the 900000 to 999999 cent band within 7-day windows."),
    "flow_concentration": _account_only(
        "Measure the most distinct originators and recipients within 72-hour windows."),
    "rapid_movement": _account_only(
        "Measure large inflows that leave the account within 24 hours."),
    "find_cycles": _account_only(
        "Find three-account internal transfer cycles that include the account."),
    "new_account_cashout": _account_only(
        "Measure inflows after the first deposit and the cash-out that follows."),
    "screen_counterparties": _account_only(
        "Compare the account's counterparty names with the sanctions list. Never clears a match."),
    "dollar_leg": {
        "description": "Sum the amounts on an alert and report whether the dollar leg is met.",
        "parameters": _object({"alert_id": {"type": "string", "format": "alert_id"}}, ["alert_id"])},
    "filing_clock": {
        "description": "Compute the 30-day and 60-day dates from an analyst-entered detection date.",
        "parameters": _object({
            "detection_date": {"type": "string", "format": "date"},
            "suspect_identified": {"type": "boolean"}}, ["detection_date", "suspect_identified"])},
}


def _invalid(message):
    raise tools.ToolError("invalid_argument", message)


def _check_value(name, spec, value):
    kind = spec["type"]
    if kind == "string":
        if type(value) is not str:
            _invalid("%s must be a string" % name)
        fmt = spec.get("format")
        if fmt in _ID_PATTERNS:
            if not _ID_PATTERNS[fmt].fullmatch(value):
                _invalid("%s is malformed" % name)
        elif fmt == "timestamp":
            try:
                return parse_timestamp(value)
            except ValueError:
                _invalid("%s must be a real UTC timestamp like 2026-01-31T00:00:00Z" % name)
        elif fmt == "date":
            try:
                return parse_date(value)
            except ValueError:
                _invalid("%s must be a real date like 2026-01-31" % name)
        if "enum" in spec and value not in spec["enum"]:
            _invalid("%s is not an allowed value" % name)
        return value
    if kind == "integer":
        if type(value) is not int:
            _invalid("%s must be an integer" % name)
        if value < spec["minimum"] or value > spec["maximum"]:
            _invalid("%s is out of range" % name)
        return value
    if kind == "boolean":
        if type(value) is not bool:
            _invalid("%s must be a boolean" % name)
        return value
    if kind == "array":
        if type(value) is not list:
            _invalid("%s must be a list" % name)
        if len(value) < spec["minItems"] or len(value) > spec["maxItems"]:
            _invalid("%s has the wrong number of items" % name)
        items = [_check_value(name, spec["items"], item) for item in value]
        return list(dict.fromkeys(items))
    raise AssertionError("unsupported schema type")


def _validate(schema, arguments):
    if type(arguments) is not dict:
        _invalid("arguments must be an object")
    properties = schema["properties"]
    for key in arguments:
        if type(key) is not str or key not in properties:
            _invalid("unknown argument")
    ordered = list(schema["required"]) + [n for n in properties if n not in schema["required"]]
    clean = {}
    for name in ordered:
        spec = properties[name]
        if name in arguments:
            clean[name] = _check_value(name, spec, arguments[name])
        elif name in schema["required"]:
            _invalid("%s is required" % name)
        else:
            clean[name] = spec.get("default")
    return clean


def _cross_checks(tool, raw, clean):
    properties = TOOL_SCHEMAS[tool]["parameters"]["properties"]
    if tool == "list_transactions":
        if clean["start"] is not None and clean["end"] is not None and clean["start"] > clean["end"]:
            _invalid("start must not be later than end")
        spec = properties["limit"]
        if clean["include_memos"]:
            if "limit" not in raw and "x-memo-mode-default" in spec:
                clean["limit"] = spec["x-memo-mode-default"]
            if "x-memo-mode-maximum" in spec and clean["limit"] > spec["x-memo-mode-maximum"]:
                _invalid("limit is above the maximum allowed when include_memos is true")
    elif tool == "get_transactions":
        spec = properties["txn_ids"]
        if (clean["include_memos"] and "x-memo-mode-max-items" in spec
                and len(raw["txn_ids"]) > spec["x-memo-mode-max-items"]):
            _invalid("txn_ids has too many items when include_memos is true")


def _serialize(response):
    return json.dumps(response, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _error(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


class EvidenceTools:
    """Load an agent bundle directory once and answer tool calls."""

    def __init__(self, directory):
        self._data = Data(directory)

    @property
    def data(self):
        """The loaded ledger (read-only use), for packages that validate against it."""
        return self._data

    def call(self, name, arguments):
        if type(name) is not str or name not in tools.TOOLS:
            return _error("unknown_tool", "unknown tool")
        try:
            clean = _validate(TOOL_SCHEMAS[name]["parameters"], arguments)
            _cross_checks(name, arguments, clean)
            result, tainted = tools.TOOLS[name](self._data, clean)
        except tools.ToolError as exc:
            return _error(exc.code, exc.message)
        response = {"ok": True, "tainted": tainted, "result": result}
        if len(_serialize(response).encode("ascii")) > MAX_RESPONSE_BYTES:
            return _error("response_too_large", "response exceeds the size limit")
        return response
