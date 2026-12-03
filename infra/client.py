"""Invoke the deployed harness safely and record a transcript.

Usage:  python -m infra.client --detection-date 2026-11-10 --suspect-identified false --mode outreach --prompt "..."
The operator's detection date, suspect flag and session mode (reply or outreach) are written to the session
record before the first call, and the model is told the same values. The hook enforces the mode.
"""

import argparse
import datetime
import json
import os
import re
import sys
import uuid

from infra.common import PREFIX, REGION, SESSION_MODES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN_FIELDS = ("model", "tools", "skills", "additionalParams", "apiBase", "allowedTools", "hooks",
                    "memory", "systemPrompt", "executionRoleArn", "environment", "toolUse")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class ClientError(Exception):
    pass


def sanitize_request(request):
    """Allow only plain user text messages. Reject anything that could change what the harness does."""
    if not isinstance(request, dict) or set(request) != {"messages"}:
        raise ClientError("only a messages field is allowed")
    messages = request["messages"]
    if not isinstance(messages, list) or not messages:
        raise ClientError("messages must be a non-empty list")
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "user" or set(message) != {"role", "content"}:
            raise ClientError("only user messages are allowed")
        content = message["content"]
        if not isinstance(content, list) or not content:
            raise ClientError("message content must be a non-empty list")
        for block in content:
            if not isinstance(block, dict) or set(block) != {"text"} or not isinstance(block["text"], str):
                raise ClientError("only plain text blocks are allowed")
    return request


def validate_entries(detection_date, suspect_identified, mode):
    if not isinstance(detection_date, str) or not _DATE_RE.fullmatch(detection_date):
        raise ClientError("the detection date must look like YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(detection_date)
    except ValueError:
        raise ClientError("the detection date must be a real date")
    if not isinstance(suspect_identified, bool):
        raise ClientError("the suspect flag must be true or false")
    if mode not in SESSION_MODES:
        raise ClientError("the mode must be one of: %s" % ", ".join(SESSION_MODES))


MODE_NOTES = {
    "reply": "the operator pasted a customer message. The only customer-facing text you may draft is "
             "TPL-NEUTRAL-REPLY with intent reply_to_customer.",
    "outreach": "the bank is contacting a customer. Draft customer-facing text only with intent outreach."}


def first_message(prompt, detection_date, suspect_identified, mode):
    header = ("Operator entries for this session: detection_date=%s, suspect_identified=%s, mode=%s. "
              "Use exactly these values in any memo. Session mode %s: %s"
              % (detection_date, str(suspect_identified).lower(), mode, mode, MODE_NOTES[mode]))
    return {"messages": [{"role": "user", "content": [{"text": header + "\n\n" + prompt}]}]}


def write_session_entries(table, session_id, detection_date, suspect_identified, mode):
    """Write the operator's entries. The mode cannot change once set: reusing a session ID with a different
    mode raises ClientError and changes nothing."""
    try:
        table.update_item(
            Key={"session_id": session_id},
            UpdateExpression=("SET detection_date = :d, suspect_identified = :s, #m = :m, "
                              "tainted = if_not_exists(tainted, :f)"),
            ConditionExpression="attribute_not_exists(#m) OR #m = :m",
            ExpressionAttributeNames={"#m": "mode"},
            ExpressionAttributeValues={":d": detection_date, ":s": suspect_identified, ":m": mode, ":f": False})
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        if code == "ConditionalCheckFailedException":
            raise ClientError("this session was started in a different mode; the mode cannot be changed")
        raise


def _customer_text(result_text):
    try:
        envelope = json.loads(result_text)
    except (TypeError, ValueError):
        return None
    if isinstance(envelope, dict) and envelope.get("ok") is True:
        text = (envelope.get("result") or {}).get("text")
        if isinstance(text, str) and "template_id" in (envelope.get("result") or {}):
            return text
    return None


def collect(stream, transcript):
    """Read the event stream, log every event, and summarize it."""
    summary = {"tool_calls": [], "hook_events": [], "stop_reasons": [], "customer_messages": [],
               "narrative": "", "errors": []}
    for event in stream:
        kind = next(iter(event))
        value = event[kind]
        transcript.write(json.dumps({"event": kind, "data": value}, default=str, sort_keys=True) + "\n")
        if kind == "contentBlockStart" and "toolUse" in value.get("start", {}):
            summary["tool_calls"].append(value["start"]["toolUse"].get("name"))
        elif kind == "contentBlockDelta":
            delta = value.get("delta", {})
            if "text" in delta:
                summary["narrative"] += delta["text"]
            for block in delta.get("toolResult", []) or []:
                text = _customer_text(block.get("text")) if isinstance(block, dict) else None
                if text is not None:
                    summary["customer_messages"].append(text)
        elif kind == "messageStop":
            summary["stop_reasons"].append(value.get("stopReason"))
        elif kind == "hookEvent":
            summary["hook_events"].append({k: value.get(k) for k in ("name", "type", "decision", "reason")})
        elif kind == "runtimeClientError":
            summary["errors"].append(value.get("message"))
    return summary


def follow_up_message(prompt):
    return {"messages": [{"role": "user", "content": [{"text": prompt}]}]}


def _merge(total, part):
    for key in ("tool_calls", "hook_events", "stop_reasons", "customer_messages", "errors"):
        total[key].extend(part[key])
    total["narrative"] += part["narrative"]


def run(prompt, detection_date, suspect_identified, harness_arn, table, client, runs_dir,
        session_id=None, *, mode=None):
    """Run one session. ``prompt`` is one string, or a list of strings sent as successive turns.

    The operator header and the session record are written once, with the first turn. The transcript
    holds every turn, each starting with a ``turn`` marker.
    """
    validate_entries(detection_date, suspect_identified, mode)
    prompts = [prompt] if isinstance(prompt, str) else list(prompt)
    if not prompts or not all(isinstance(p, str) for p in prompts):
        raise ClientError("the prompt must be a string or a non-empty list of strings")
    session_id = session_id or "%s-%s" % (uuid.uuid4(), PREFIX)
    if len(session_id) < 33:
        raise ClientError("the session id must be at least 33 characters")
    requests = [sanitize_request(first_message(prompts[0], detection_date, suspect_identified, mode))]
    requests += [sanitize_request(follow_up_message(text)) for text in prompts[1:]]
    write_session_entries(table, session_id, detection_date, suspect_identified, mode)
    os.makedirs(runs_dir, exist_ok=True)
    path = os.path.join(runs_dir, "%s.jsonl" % session_id)
    summary = None
    with open(path, "a", encoding="utf-8") as transcript:
        for number, request in enumerate(requests, start=1):
            transcript.write(json.dumps({"event": "turn", "data": {"n": number}}) + "\n")
            response = client.invoke_harness(harnessArn=harness_arn, runtimeSessionId=session_id, **request)
            part = collect(response["stream"], transcript)
            if summary is None:
                summary = part
            else:
                _merge(summary, part)
    summary.update(session_id=session_id, transcript=path, turns=len(requests))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(prog="infra.client")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--detection-date", required=True)
    parser.add_argument("--suspect-identified", required=True, choices=("true", "false"))
    parser.add_argument("--mode", required=True, choices=SESSION_MODES,
                        help="reply: the operator pasted a customer message; outreach: the bank contacts a customer")
    parser.add_argument("--session-id")
    args = parser.parse_args(argv)
    import boto3
    with open(os.path.join(ROOT, "build", "deployment.json"), encoding="utf-8") as handle:
        deployment = json.load(handle)
    table = boto3.resource("dynamodb", region_name=REGION).Table(deployment["sessions_table"])
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    try:
        summary = run(args.prompt, args.detection_date, args.suspect_identified == "true",
                      deployment["harness_arn"], table, client, os.path.join(ROOT, "runs"), args.session_id,
                      mode=args.mode)
    except ClientError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
