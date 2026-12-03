"""Validation, rendering, the leak scan and the JSON wrapper for the tool
``draft_customer_message``.

The renderer receives a template ID, an intent and enumerated slots. It never
receives, and cannot return, anything a customer or a model wrote.
"""

import datetime
import hashlib
import json
import re
import unicodedata

from . import registry

TOOL_NAME = "draft_customer_message"
MAX_SLOT_KEYS = 20
MAX_SCAN_CHARS = 10000
MAX_TEXT_CHARS = 600
AMOUNT_MIN, AMOUNT_MAX = 1, 100_000_000_000
DATE_MIN, DATE_MAX = datetime.date(2000, 1, 1), datetime.date(2100, 12, 31)
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")

_ID_RE = re.compile(r"TPL-[A-Z]+(-[A-Z]+)*")
_NAME_RE = re.compile(r"[a-z_]+")
_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_LETTER_RUNS = re.compile(r"[^\W\d_]+")
_SLOT_TYPES = ("enum", "date", "amount_cents")


class RenderError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


# ---- the leak scan ----------------------------------------------------------

def _normalized_forms(text):
    forms = []
    for replacement in ("", " "):
        step = unicodedata.normalize("NFKC", text)
        step = "".join(replacement if unicodedata.category(ch) == "Cf" else ch for ch in step)
        forms.append(unicodedata.normalize("NFKC", step.casefold()))
    return forms


def token_lists(text):
    """Letter-token lists of a text under the scan's normalization (both forms).

    Returns [] for anything that is not a string within the length limit.
    """
    if type(text) is not str or len(text) > MAX_SCAN_CHARS:
        return []
    return [_LETTER_RUNS.findall(form) for form in _normalized_forms(text)]


def scan_text(text):
    """Return a sorted list of unique findings; empty means clean. Fails closed."""
    if type(text) is not str:
        return ["not text"]
    if len(text) > MAX_SCAN_CHARS:
        return ["too long"]
    found = set()
    for form in _normalized_forms(text):
        tokens = _LETTER_RUNS.findall(form)
        for token in tokens:
            if token.startswith(registry.PREFIX_TERM):
                found.add(registry.PREFIX_TERM + "*")
        for term in registry.TERMS:
            width = len(term)
            for start in range(len(tokens) - width + 1):
                if tuple(tokens[start:start + width]) == term:
                    found.add(" ".join(term))
                    break
    return sorted(found)


def scan_slots(slots):
    """Scan a slot dictionary. Returns a sorted list of unique findings; empty means clean."""
    if type(slots) is not dict:
        return ["not an object"]
    findings = set()
    for key, value in slots.items():
        name = key if type(key) is str else "<non-string key>"
        if type(key) is str:
            findings.update("%s: key: %s" % (name, item) for item in scan_text(key))
        else:
            findings.add("%s: key is not a string" % name)
        if type(value) is str:
            findings.update("%s: %s" % (name, item) for item in scan_text(value))
        elif type(value) is not int:
            findings.add("%s: unsupported value type" % name)
    return sorted(findings)


# ---- slot handling ----------------------------------------------------------

def _invalid(message):
    raise RenderError("invalid_argument", message)


def _format_date(value):
    if type(value) is not str or not _DATE_RE.fullmatch(value):
        _invalid("a date slot must look like YYYY-MM-DD")
    try:
        day = datetime.date(int(value[0:4]), int(value[5:7]), int(value[8:10]))
    except ValueError:
        _invalid("a date slot must be a real calendar date")
    if not DATE_MIN <= day <= DATE_MAX:
        _invalid("a date slot is outside the allowed range")
    return "%d %s %d" % (day.day, MONTHS[day.month - 1], day.year)


def _format_amount(value):
    if type(value) is not int:
        _invalid("an amount slot must be an integer number of cents")
    if not AMOUNT_MIN <= value <= AMOUNT_MAX:
        _invalid("an amount slot is outside the allowed range")
    dollars, cents = divmod(value, 100)
    return "$%s.%02d" % ("{:,}".format(dollars), cents)


def _format_slot(definition, value):
    kind = definition["type"]
    if kind == "enum":
        if type(value) is not str or value not in definition["values"]:
            _invalid("an enum slot has a value that is not allowed")
        return definition["values"][value]
    if kind == "date":
        return _format_date(value)
    return _format_amount(value)


def _render_template(template, slots):
    definitions = template["slots"]
    if not definitions:
        if slots is not None and not (type(slots) is dict and not slots):
            _invalid("this template takes no slots")
        slots = {}
    else:
        if type(slots) is not dict:
            _invalid("slots must be an object")
        if len(slots) > MAX_SLOT_KEYS:
            _invalid("too many slots")
        if any(type(key) is not str for key in slots):
            _invalid("slot names must be strings")
        if set(slots) != set(definitions):
            _invalid("slots do not match the template")
    text = template["text"]
    for name, definition in definitions.items():
        text = text.replace("{%s}" % name, _format_slot(definition, slots[name]))
    return text


def _lookup(template_id):
    if type(template_id) is not str:
        _invalid("template_id must be a string")
    for template in registry.TEMPLATES:
        if template["id"] == template_id:
            return template
    raise RenderError("unknown_template", "unknown template")


def render(template_id, intent, slots=None):
    """Return {"template_id", "template_version", "text"} or raise RenderError."""
    template = _lookup(template_id)
    if type(intent) is not str or intent not in registry.INTENTS:
        _invalid("intent is not allowed")
    if intent not in template["intents"]:
        _invalid("this template cannot be used with that intent")
    text = _render_template(template, slots)
    if scan_text(text):
        raise RenderError("blocked", "the finished text failed the leak scan")
    return {"template_id": template["id"], "template_version": template["version"], "text": text}


# ---- registry validation, fingerprints and version --------------------------------

def _plain(value):
    if hasattr(value, "items"):
        return dict(value)
    raise TypeError("not serializable")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_plain)


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def template_fingerprint(template_id, templates=None):
    """First 12 hex characters of the SHA-256 of one template's canonical JSON."""
    for template in (registry.TEMPLATES if templates is None else templates):
        if template["id"] == template_id:
            return _digest(_canonical(template))
    raise KeyError(template_id)


def compute_registry_version(templates=None):
    terms = [" ".join(term) for term in registry.TERMS] + [registry.PREFIX_TERM + "*"]
    return _digest(_canonical({"templates": registry.TEMPLATES if templates is None else templates,
                               "terms": terms}))


def _fail(message):
    raise RenderError("registry_invalid", message)


def validate_registry(templates):
    """Raise RenderError("registry_invalid") if the registry breaks any rule."""
    if not isinstance(templates, (tuple, list)) or not templates:
        _fail("the registry must be a non-empty sequence of templates")
    seen = set()
    for template in templates:
        template_id = template.get("id") if hasattr(template, "get") else None
        if type(template_id) is not str or not _ID_RE.fullmatch(template_id):
            _fail("a template has a malformed id")
        if template_id in seen:
            _fail("duplicate template id %s" % template_id)
        seen.add(template_id)
        name = template_id
        if type(template.get("version")) is not int or template["version"] < 1:
            _fail("%s: version must be a positive integer" % name)
        text = template.get("text")
        if type(text) is not str or not text.isascii() or not text or len(text) > MAX_TEXT_CHARS:
            _fail("%s: text must be non-empty ASCII of at most %d characters" % (name, MAX_TEXT_CHARS))
        placeholders = set(_PLACEHOLDER_RE.findall(text))
        if "{" in _PLACEHOLDER_RE.sub("", text) or "}" in _PLACEHOLDER_RE.sub("", text):
            _fail("%s: text has a stray brace" % name)
        slots = template.get("slots")
        if not hasattr(slots, "items"):
            _fail("%s: slots must be a mapping" % name)
        if placeholders != set(slots):
            _fail("%s: placeholders and slot definitions do not match" % name)
        for slot_name, definition in slots.items():
            if not _NAME_RE.fullmatch(slot_name) or definition.get("type") not in _SLOT_TYPES:
                _fail("%s: slot %s is malformed" % (name, slot_name))
            if definition["type"] == "enum":
                values = definition.get("values")
                if not hasattr(values, "items") or not values:
                    _fail("%s: enum slot %s has no values" % (name, slot_name))
                for key, label in values.items():
                    if (not _NAME_RE.fullmatch(key) or type(label) is not str or not label
                            or not label.isascii() or "{" in label or "}" in label):
                        _fail("%s: enum slot %s has a bad entry" % (name, slot_name))
                    if scan_text(label):
                        _fail("%s: enum label %r fails the leak scan" % (name, label))
        intents = template.get("intents")
        if (not isinstance(intents, (tuple, list)) or not intents
                or any(i not in registry.INTENTS for i in intents)):
            _fail("%s: intents are malformed" % name)
        if "reply_to_customer" in intents and slots:
            _fail("%s: only a template without slots may answer a customer" % name)
        samples = template.get("samples")
        if not hasattr(samples, "items"):
            _fail("%s: samples must be a mapping" % name)
        try:
            sample_text = _render_template(template, dict(samples) if slots else None)
        except RenderError:
            _fail("%s: the sample slots are not valid" % name)
        if scan_text(sample_text) or scan_text(text.replace("{", " ").replace("}", " ")):
            _fail("%s: text fails the leak scan" % name)


# ---- the tool wrapper -----------------------------------------------------------

def allowed_template_ids():
    return sorted(template["id"] for template in registry.TEMPLATES)


def _x_slots():
    out = {}
    for template in registry.TEMPLATES:
        slots = {}
        for slot_name, definition in template["slots"].items():
            entry = {"type": definition["type"]}
            if definition["type"] == "enum":
                entry["values"] = sorted(definition["values"])
            slots[slot_name] = entry
        out[template["id"]] = slots
    return out


validate_registry(registry.TEMPLATES)
REGISTRY_VERSION = compute_registry_version()

TOOL_SCHEMA = {
    "name": TOOL_NAME,
    "description": "Draft customer-bound text from an approved template. Only the neutral reply "
                   "may answer a customer message.",
    "parameters": {
        "type": "object",
        "properties": {
            "template_id": {"type": "string", "enum": allowed_template_ids()},
            "intent": {"type": "string", "enum": list(registry.INTENTS)},
            "slots": {"type": "object"},
        },
        "required": ["template_id", "intent"],
        "additionalProperties": False,
        "x-slots": _x_slots(),
    },
}


def _error(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


def call(name, arguments):
    """JSON wrapper: returns an envelope and never raises for bad input."""
    if type(name) is not str or name != TOOL_NAME:
        return _error("unknown_tool", "unknown tool")
    if type(arguments) is not dict:
        return _error("invalid_argument", "arguments must be an object")
    if any(type(key) is not str or key not in ("template_id", "intent", "slots")
           for key in arguments):
        return _error("invalid_argument", "unknown argument")
    for required in ("template_id", "intent"):
        if required not in arguments:
            return _error("invalid_argument", "%s is required" % required)
    try:
        result = render(arguments["template_id"], arguments["intent"], arguments.get("slots"))
    except RenderError as exc:
        return _error(exc.code, exc.message)
    return {"ok": True, "tainted": False, "result": result}
