"""Record a human's approval of one exact tool call in a tainted session.

Usage:  python -m infra.approve <session-id> <approval-hash>
The hash comes from the hook's denial message. This uses the operator's own AWS credentials.
"""

import re
import sys

from infra.common import PREFIX

SESSIONS_TABLE = PREFIX + "-sessions"
_HASH_RE = re.compile(r"[0-9a-f]{64}")


def approve(table, session_id, digest):
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("session id is required")
    if not isinstance(digest, str) or not _HASH_RE.fullmatch(digest):
        raise ValueError("the approval hash must be 64 lowercase hex characters")
    table.update_item(Key={"session_id": session_id}, UpdateExpression="ADD approved_calls :h",
                      ExpressionAttributeValues={":h": {digest}})


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("usage: python -m infra.approve <session-id> <approval-hash>", file=sys.stderr)
        return 2
    import boto3
    table = boto3.resource("dynamodb", region_name="us-west-2").Table(SESSIONS_TABLE)
    try:
        approve(table, args[0], args[1])
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print("approved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
