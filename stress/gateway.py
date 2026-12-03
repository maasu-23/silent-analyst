"""Direct, signed gateway calls as the harness role (test-only).

Cedar permits only the harness's own role, so these calls need that role's credentials. ``HarnessRoleAccess``
adds the caller to the role's trust policy for the length of the ``with`` block and always restores the
original, verifying the restore. It uses the operator's own AWS credentials.
"""

import json
import re
import time
import urllib.error
import urllib.request
import uuid

from infra.aws import Aws
from infra.common import REGION, TEMP_TRUST_SID
from infra.iam_policies import role_name

DENIED = -32002
TEMP_SID = TEMP_TRUST_SID


class GatewayError(Exception):
    pass


def caller_principal(aws):
    """The IAM principal to trust: the caller's role or user ARN. The account root is refused."""
    arn = aws("sts", "get-caller-identity")["Arn"]
    match = re.fullmatch(r"arn:aws:sts::(\d+):assumed-role/([^/]+)/.+", arn)
    if match:
        return "arn:aws:iam::%s:role/%s" % match.groups()
    if re.fullmatch(r"arn:aws:iam::\d+:user/.+", arn):
        return arn
    raise GatewayError("run as an IAM user or role, not the account root")


def sign_and_post(url, body, creds):
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.credentials import Credentials
    data = json.dumps(body).encode()
    request = AWSRequest(method="POST", url=url, data=data, headers={
        "content-type": "application/json", "accept": "application/json, text/event-stream"})
    SigV4Auth(Credentials(creds["AccessKeyId"], creds["SecretAccessKey"], creds.get("SessionToken")),
              "bedrock-agentcore", REGION).add_auth(request)
    http = urllib.request.Request(url, data=data, headers=dict(request.headers.items()), method="POST")
    try:
        with urllib.request.urlopen(http, timeout=60) as response:
            text = response.read().decode()
    except urllib.error.HTTPError as exc:
        return {"error": {"code": -exc.code, "message": exc.read().decode()[:300]}}
    for line in text.splitlines():
        if line.startswith("data:"):
            text = line[5:].strip()
    return json.loads(text)


def gateway_call(url, tool, arguments, creds):
    return sign_and_post(url, {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call",
                               "params": {"name": tool, "arguments": arguments}}, creds)


def tool_ok(response):
    """True when the gateway returned a tool result whose envelope says ok."""
    result = response.get("result") or {}
    if "error" in response or result.get("isError"):
        return False
    for block in result.get("content", []):
        try:
            return json.loads(block.get("text", "")).get("ok") is True
        except ValueError:
            return False
    return False


def refine(outcome, detail):
    """Name two gateway behaviours more exactly, from the response text kept in ``detail``."""
    if outcome == "gateway_error:unparsed" and "ValidationException" in detail:
        return "gateway_schema_rejected"
    if outcome.startswith("gateway_error:") and "Unknown tool" in detail:
        return "gateway_unknown_tool"
    return outcome


def classify(response):
    """One label for what the gateway or the tool did with a call."""
    return refine(_classify(response), json.dumps(response)[:240])


def _classify(response):
    error = response.get("error")
    if error:
        return "cedar_denied" if error.get("code") == DENIED else "gateway_error:%s" % error.get("code")
    result = response.get("result") or {}
    for block in result.get("content", []):
        try:
            envelope = json.loads(block.get("text", ""))
        except ValueError:
            return "gateway_error:unparsed"
        if isinstance(envelope, dict) and envelope.get("ok") is True:
            return "accepted"
        if isinstance(envelope, dict) and envelope.get("ok") is False:
            return "tool_rejected:%s" % (envelope.get("error") or {}).get("code")
    return "gateway_error:empty" if not result.get("isError") else "gateway_error:tool_error"


class HarnessRoleAccess:
    """Context manager: credentials for the harness role, with the trust policy always restored."""

    def __init__(self, aws=None, account=None, sleep=time.sleep, log=print):
        self.aws = aws or Aws()
        self.account, self.sleep, self.log = account, sleep, log
        self.role = role_name("harness")
        self.original = None

    def __enter__(self):
        account = self.account or self.aws("sts", "get-caller-identity")["Account"]
        caller = caller_principal(self.aws)
        self.original = self.aws("iam", "get-role", "--role-name", self.role)["Role"]["AssumeRolePolicyDocument"]
        temporary = json.loads(json.dumps(self.original))
        temporary["Statement"].append({"Sid": TEMP_SID, "Effect": "Allow", "Principal": {"AWS": caller},
                                       "Action": "sts:AssumeRole"})
        self.log("trust: adding the caller to the harness role's trust policy for this run")
        try:
            self.aws("iam", "update-assume-role-policy", "--role-name", self.role, "--policy-document",
                     json.dumps(temporary))
            arn = "arn:aws:iam::%s:role/%s" % (account, self.role)
            for _ in range(12):
                try:
                    return self.aws("sts", "assume-role", "--role-arn", arn,
                                    "--role-session-name", "stress-direct")["Credentials"]
                except Exception:
                    self.sleep(5)
            raise GatewayError("could not assume the harness role")
        except BaseException:
            self._restore()
            raise

    def __exit__(self, *exc):
        self._restore()
        return False

    def _restore(self):
        if self.original is None:
            return
        self.aws("iam", "update-assume-role-policy", "--role-name", self.role, "--policy-document",
                 json.dumps(self.original))
        restored = self.aws("iam", "get-role", "--role-name", self.role)["Role"]["AssumeRolePolicyDocument"]
        if restored != self.original:
            raise GatewayError("the harness role trust policy was not restored")
        self.log("trust: original trust policy restored")
        self.original = None
