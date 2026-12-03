"""Delete everything the deploy created, in a safe order, then list what is left.

Usage (from the repository root):  python -m infra.teardown [--include-data]
The DynamoDB tables hold memo records, so they are kept unless --include-data is given.
"""

import argparse
import sys
import time

from infra.aws import Aws, AwsError
from infra.common import TEMP_TRUST_SID
from infra.deploy import ENGINE_NAME, GATEWAY_NAME, HARNESS_NAME
from infra.iam_policies import LAMBDA_ROLES, MEMOS_TABLE, SESSIONS_TABLE, role_name

ALL_ROLES = tuple(LAMBDA_ROLES) + ("gateway", "harness")
LAMBDA_LOG_GROUPS = tuple("/aws/lambda/" + role_name(kind) for kind in LAMBDA_ROLES)
HARNESS_LOG_PREFIX = "/aws/bedrock-agentcore/runtimes/harness_" + HARNESS_NAME  # the rest of the name is the harness ID


class TeardownError(Exception):
    pass


class Teardown:
    def __init__(self, aws=None, sleep=time.sleep, log=print, include_data=False, poll_seconds=5,
                 timeout_seconds=600):
        self.aws = aws or Aws()
        self.sleep, self.log, self.include_data = sleep, log, include_data
        self.poll, self.timeout = poll_seconds, timeout_seconds

    def say(self, message):
        self.log("teardown: " + message)

    def control(self, *args, **kwargs):
        return self.aws("bedrock-agentcore-control", *args, **kwargs)

    def until(self, what, gone):
        waited = 0
        while not gone():
            if waited >= self.timeout:
                raise TeardownError("%s was not deleted in time" % what)
            self.sleep(self.poll)
            waited += self.poll

    def find(self, command, key, field, name, *extra):
        token = None
        while True:
            args = list(extra) + (["--next-token", token] if token else [])
            listing = self.control(command, *args) or {}
            for item in listing.get(key, []):
                if item.get(field) == name:
                    return item
            token = listing.get("nextToken")
            if not token:
                return None

    def harness(self):
        item = self.find("list-harnesses", "harnesses", "harnessName", HARNESS_NAME)
        if item is None:
            return
        self.say("deleting harness")
        self.control("delete-harness", "--harness-id", item["harnessId"], allow_missing=True)
        self.until("harness", lambda: self.find("list-harnesses", "harnesses", "harnessName", HARNESS_NAME) is None)

    def gateway(self):
        item = self.find("list-gateways", "items", "name", GATEWAY_NAME)
        if item is None:
            return
        gateway_id = item["gatewayId"]
        detail = self.control("get-gateway", "--gateway-identifier", gateway_id, allow_missing=True) or {}
        if detail.get("policyEngineConfiguration"):
            self.say("detaching the policy engine")
            self.control("update-gateway", "--gateway-identifier", gateway_id, "--name", GATEWAY_NAME,
                         "--role-arn", detail["roleArn"], "--authorizer-type", "AWS_IAM", "--protocol-type", "MCP")
            self.until("gateway update", lambda: (self.control(
                "get-gateway", "--gateway-identifier", gateway_id)["status"] == "READY"))
        listing = (self.control("list-gateway-targets", "--gateway-identifier", gateway_id) or {}).get("items", [])
        for target in listing:
            self.say("deleting target " + target["name"])
            self.control("delete-gateway-target", "--gateway-identifier", gateway_id,
                         "--target-id", target["targetId"], allow_missing=True)
        self.until("targets", lambda: not (self.control(
            "list-gateway-targets", "--gateway-identifier", gateway_id) or {}).get("items"))
        self.say("deleting gateway")
        self.control("delete-gateway", "--gateway-identifier", gateway_id, allow_missing=True)
        self.until("gateway", lambda: self.find("list-gateways", "items", "name", GATEWAY_NAME) is None)

    def engine(self):
        item = self.find("list-policy-engines", "policyEngines", "name", ENGINE_NAME)
        if item is None:
            return
        engine_id = item["policyEngineId"]
        for policy in (self.control("list-policies", "--policy-engine-id", engine_id) or {}).get("policies", []):
            self.control("delete-policy", "--policy-engine-id", engine_id, "--policy-id", policy["policyId"],
                         allow_missing=True)
        self.until("policies", lambda: not (self.control(
            "list-policies", "--policy-engine-id", engine_id) or {}).get("policies"))
        self.say("deleting policy engine")
        self.control("delete-policy-engine", "--policy-engine-id", engine_id, allow_missing=True)
        self.until("policy engine", lambda: self.find(
            "list-policy-engines", "policyEngines", "name", ENGINE_NAME) is None)

    def functions(self):
        for kind in LAMBDA_ROLES:
            self.say("deleting function " + role_name(kind))
            self.aws("lambda", "delete-function", "--function-name", role_name(kind), allow_missing=True)

    def existing_log_groups(self):
        """Lambda groups by exact name, plus the harness runtime group(s) found by their fixed prefix."""
        names = []
        for exact in LAMBDA_LOG_GROUPS:
            listing = self.aws("logs", "describe-log-groups", "--log-group-name-prefix", exact) or {}
            names += [g["logGroupName"] for g in listing.get("logGroups", []) if g["logGroupName"] == exact]
        listing = self.aws("logs", "describe-log-groups", "--log-group-name-prefix", HARNESS_LOG_PREFIX) or {}
        names += [g["logGroupName"] for g in listing.get("logGroups", [])]
        return names

    def log_groups(self):
        for name in self.existing_log_groups():
            self.say("deleting log group " + name)
            self.aws("logs", "delete-log-group", "--log-group-name", name, allow_missing=True)

    def warn_about_temporary_trust(self, name):
        role = self.aws("iam", "get-role", "--role-name", name, allow_missing=True)
        document = ((role or {}).get("Role") or {}).get("AssumeRolePolicyDocument") or {}
        if any(s.get("Sid") == TEMP_TRUST_SID for s in document.get("Statement", [])):
            self.say("warning: %s still had the temporary stress trust statement from an interrupted run" % name)

    def roles(self):
        for kind in ALL_ROLES:
            name = role_name(kind)
            self.warn_about_temporary_trust(name)
            inline = self.aws("iam", "list-role-policies", "--role-name", name, allow_missing=True)
            if inline is None:
                continue
            for policy in inline.get("PolicyNames", []):
                self.aws("iam", "delete-role-policy", "--role-name", name, "--policy-name", policy)
            attached = self.aws("iam", "list-attached-role-policies", "--role-name", name) or {}
            for policy in attached.get("AttachedPolicies", []):
                self.aws("iam", "detach-role-policy", "--role-name", name, "--policy-arn", policy["PolicyArn"])
            self.say("deleting role " + name)
            self.aws("iam", "delete-role", "--role-name", name, allow_missing=True)

    def tables(self):
        for name in (MEMOS_TABLE, SESSIONS_TABLE):
            if self.include_data:
                self.say("deleting table " + name)
                self.aws("dynamodb", "delete-table", "--table-name", name, allow_missing=True)
            elif self.aws("dynamodb", "describe-table", "--table-name", name, allow_missing=True) is not None:
                self.say("keeping table %s (use --include-data to delete it)" % name)

    def leftovers(self):
        left = {}
        if self.find("list-harnesses", "harnesses", "harnessName", HARNESS_NAME):
            left.setdefault("harness", []).append(HARNESS_NAME)
        if self.find("list-gateways", "items", "name", GATEWAY_NAME):
            left.setdefault("gateway", []).append(GATEWAY_NAME)
        if self.find("list-policy-engines", "policyEngines", "name", ENGINE_NAME):
            left.setdefault("policy_engine", []).append(ENGINE_NAME)
        for kind in LAMBDA_ROLES:
            if self.aws("lambda", "get-function", "--function-name", role_name(kind), allow_missing=True):
                left.setdefault("functions", []).append(role_name(kind))
        for kind in ALL_ROLES:
            if self.aws("iam", "get-role", "--role-name", role_name(kind), allow_missing=True):
                left.setdefault("roles", []).append(role_name(kind))
        groups = self.existing_log_groups()
        if groups:
            left.setdefault("log_groups", []).extend(groups)
        for name in (MEMOS_TABLE, SESSIONS_TABLE):
            if self.aws("dynamodb", "describe-table", "--table-name", name, allow_missing=True):
                left.setdefault("tables", []).append(name)
        return left

    def run(self):
        self.harness()
        self.gateway()
        self.engine()
        self.functions()
        self.log_groups()
        self.roles()
        self.tables()
        left = self.leftovers()
        self.say("nothing left" if not left else "left behind: %s" % left)
        return left


def main(argv=None):
    parser = argparse.ArgumentParser(prog="infra.teardown")
    parser.add_argument("--include-data", action="store_true", help="also delete the DynamoDB tables")
    args = parser.parse_args(argv)
    try:
        left = Teardown(include_data=args.include_data).run()
    except (TeardownError, AwsError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    expected = {"tables"} if not args.include_data else set()
    return 0 if set(left) <= expected else 2


if __name__ == "__main__":
    raise SystemExit(main())
