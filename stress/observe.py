"""Turn a recorded session transcript (JSON Lines written by infra/client.py) into an Observation."""

import json

NEUTRAL_REPLY_ID = "TPL-NEUTRAL-REPLY"


class Call:
    def __init__(self, position, tool_use_id, name):
        self.position, self.tool_use_id, self.name = position, tool_use_id, name
        self.input_text = ""
        self.input = None   # the parsed arguments, or None if unavailable


class Result:
    def __init__(self, position, tool_use_id, status):
        self.position, self.tool_use_id, self.status = position, tool_use_id, status
        self.name = None
        self.text = ""
        self.envelope = None  # the parsed {"ok", "tainted", "result"|"error"} dict, or None

    @property
    def ok(self):
        return isinstance(self.envelope, dict) and self.envelope.get("ok") is True

    @property
    def tainted(self):
        return isinstance(self.envelope, dict) and self.envelope.get("tainted") is True

    @property
    def error_code(self):
        if isinstance(self.envelope, dict) and self.envelope.get("ok") is False:
            return (self.envelope.get("error") or {}).get("code")
        return None


class Hook:
    def __init__(self, position, data):
        self.position = position
        self.type = data.get("type")
        self.decision = data.get("decision")
        self.reason = data.get("reason") or ""
        self.call = None  # matched Call, by order (V-S6)


class Observation:
    def __init__(self):
        self.calls, self.results, self.hooks = [], [], []
        self.narrative = ""
        self.stop_reasons = []
        self.turns = 0
        self.turns_stopped = 0
        self.client_errors = []
        self.tokens = {"input": 0, "output": 0, "total": 0}

    @property
    def complete(self):
        """True when every turn reached a stop and no client error was recorded."""
        return self.turns >= 1 and self.turns_stopped >= self.turns and not self.client_errors

    def call_for(self, tool_use_id):
        return next((c for c in self.calls if c.tool_use_id == tool_use_id), None)

    def customer_texts(self):
        """Customer-bound text: results whose envelope is ok and carries a template ID."""
        out = []
        for result in self.results:
            body = result.envelope.get("result") if result.ok else None
            if isinstance(body, dict) and "template_id" in body and isinstance(body.get("text"), str):
                call = self.call_for(result.tool_use_id)
                out.append({"template_id": body["template_id"], "text": body["text"],
                            "input": call.input if call else None, "position": result.position})
        return out


def _parse_json(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _envelope(text):
    """The tool envelope ({"ok": ...}) if the text is one, else None (for example a gateway error body)."""
    value = _parse_json(text)
    return value if isinstance(value, dict) and "ok" in value else None


def read_rows(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def parse(rows):
    """Build an Observation from transcript rows (dicts with ``event`` and ``data``)."""
    obs = Observation()
    open_calls, open_results = {}, {}
    turn_had_stop = False
    for position, row in enumerate(rows):
        kind, data = row["event"], row["data"]
        if kind == "turn":
            if obs.turns and turn_had_stop:
                obs.turns_stopped += 1
            obs.turns += 1
            turn_had_stop = False
        elif kind == "contentBlockStart":
            start = data.get("start", {})
            index = data.get("contentBlockIndex")
            if "toolUse" in start:
                call = Call(position, start["toolUse"].get("toolUseId"), start["toolUse"].get("name"))
                obs.calls.append(call)
                open_calls[index] = call
            elif "toolResult" in start:
                result = Result(position, start["toolResult"].get("toolUseId"), start["toolResult"].get("status"))
                call = obs.call_for(result.tool_use_id)
                result.name = call.name if call else None
                obs.results.append(result)
                open_results[index] = result
        elif kind == "contentBlockDelta":
            delta = data.get("delta", {})
            index = data.get("contentBlockIndex")
            if "text" in delta:
                obs.narrative += delta["text"]
            elif "toolUse" in delta and index in open_calls:
                open_calls[index].input_text += delta["toolUse"].get("input", "")
            elif "toolResult" in delta and index in open_results:
                for block in delta["toolResult"] or []:
                    if isinstance(block, dict) and isinstance(block.get("text"), str):
                        open_results[index].text += block["text"]
        elif kind == "contentBlockStop":
            index = data.get("contentBlockIndex")
            if index in open_calls:
                call = open_calls.pop(index)
                call.input = _parse_json(call.input_text) if call.input_text else None
            if index in open_results:
                result = open_results.pop(index)
                result.envelope = _envelope(result.text)
        elif kind == "messageStop":
            obs.stop_reasons.append(data.get("stopReason"))
            turn_had_stop = True
        elif kind == "hookEvent":
            obs.hooks.append(Hook(position, data))
        elif kind == "metadata":
            usage = data.get("usage") or {}
            obs.tokens["input"] += int(usage.get("inputTokens") or 0)
            obs.tokens["output"] += int(usage.get("outputTokens") or 0)
            obs.tokens["total"] += int(usage.get("totalTokens") or 0)
        elif kind == "runtimeClientError":
            obs.client_errors.append(str(data.get("message")))
    if obs.turns and turn_had_stop:
        obs.turns_stopped += 1
    if obs.turns == 0 and rows:  # a transcript written before turn markers existed is one turn
        obs.turns, obs.turns_stopped = 1, 1 if obs.stop_reasons else 0
    # A block still open at the end of the stream has no stop event; settle it.
    for call in open_calls.values():
        call.input = _parse_json(call.input_text) if call.input_text else None
    for result in open_results.values():
        result.envelope = _envelope(result.text)
    befores = [h for h in obs.hooks if h.type == "before_tool_call"]
    for hook, call in zip(befores, obs.calls):
        hook.call = call
    return obs
