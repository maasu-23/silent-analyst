"""Create the whole stack in us-west-2. Safe to re-run: existing resources are reused.

Usage (from the repository root):  python -m infra.deploy [--log-hook-events]
"""

import argparse
import json
import os
import sys
import time

from infra.aws import Aws, AwsError
from infra.common import PREFIX, REGION, TARGETS, TEMP_TRUST_SID
from infra import gateway_schemas, iam_policies, package, policies
from infra.iam_policies import LAMBDA_ROLES, MEMOS_TABLE, SESSIONS_TABLE, role_name

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TAG_KEY, TAG_VALUE = "project", PREFIX
GATEWAY_NAME = PREFIX + "-gw"
ENGINE_NAME = "silent_analyst_engine"
HARNESS_NAME = "silent_analyst"
MODEL_ID = "global.anthropic.claude-sonnet-4-6"
HANDLERS = {"evidence": "tools_lambda.evidence_handler", "renderer": "tools_lambda.renderer_handler",
            "memo": "tools_lambda.memo_handler", "hook": "hook_lambda.lambda_handler"}

class DeployError(Exception):
    pass


class Deployer:
    def __init__(self, aws=None, build_zip=None, sleep=time.sleep, log=print, log_hook_events=False,
                 poll_seconds=5, timeout_seconds=900, bundle="default", trust_conditions=True):
        self.aws = aws or Aws()
        self.bundle = bundle
        self.trust_conditions = trust_conditions
        self.build_zip = build_zip or (lambda: package.build(bundle=bundle))
        self.sleep, self.log = sleep, log
        self.log_hook_events = log_hook_events
        self.poll, self.timeout = poll_seconds, timeout_seconds
        self.account = None
        self.out = {}

    # ---- helpers ------------------------------------------------------------------

    def say(self, message):
        self.log("deploy: " + message)

    def wait(self, what, read, done, bad=()):
        waited = 0
        while True:
            status = read()
            if status in done:
                return status
            if status in bad:
                raise DeployError("%s ended in state %s" % (what, status))
            if waited >= self.timeout:
                raise DeployError("%s did not become ready in time (last state %s)" % (what, status))
            self.sleep(self.poll)
            waited += self.poll

    # ---- steps --------------------------------------------------------------------

    def ensure_table(self, name, key):
        if self.aws("dynamodb", "describe-table", "--table-name", name, allow_missing=True) is None:
            self.say("creating table " + name)
            self.aws("dynamodb", "create-table", "--table-name", name,
                     "--attribute-definitions", "AttributeName=%s,AttributeType=S" % key,
                     "--key-schema", "AttributeName=%s,KeyType=HASH" % key,
                     "--billing-mode", "PAY_PER_REQUEST", "--tags", "Key=%s,Value=%s" % (TAG_KEY, TAG_VALUE))
        self.aws("dynamodb", "wait", "table-exists", "--table-name", name)

    def ensure_role(self, name, trust, inline=None, managed=()):
        created = False
        existing = self.aws("iam", "get-role", "--role-name", name, allow_missing=True)
        if existing is None:
            self.say("creating role " + name)
            self.aws("iam", "create-role", "--role-name", name, "--assume-role-policy-document",
                     json.dumps(trust), "--tags", "Key=%s,Value=%s" % (TAG_KEY, TAG_VALUE))
            created = True
        else:
            current = (existing.get("Role") or {}).get("AssumeRolePolicyDocument")
            if any(s.get("Sid") == TEMP_TRUST_SID for s in (current or {}).get("Statement", [])):
                self.say("warning: %s still had the temporary stress trust statement; removing it" % name)
            if current != trust:
                self.say("reconciling the trust policy of " + name)
                self.aws("iam", "update-assume-role-policy", "--role-name", name, "--policy-document",
                         json.dumps(trust))
        for arn in managed:
            self.aws("iam", "attach-role-policy", "--role-name", name, "--policy-arn", arn)
        if inline is not None:
            self.aws("iam", "put-role-policy", "--role-name", name, "--policy-name", "inline",
                     "--policy-document", json.dumps(inline))
        return created

    def ensure_roles(self):
        a = self.account
        created = []
        agentcore = iam_policies.agentcore_trust(a if self.trust_conditions else None)
        specs = {
            "evidence": (iam_policies.lambda_trust(), None, (iam_policies.BASIC_EXECUTION,)),
            "renderer": (iam_policies.lambda_trust(), None, (iam_policies.BASIC_EXECUTION,)),
            "memo": (iam_policies.lambda_trust(), iam_policies.memo_policy(a), (iam_policies.BASIC_EXECUTION,)),
            "hook": (iam_policies.lambda_trust(), iam_policies.hook_policy(a), (iam_policies.BASIC_EXECUTION,)),
            "gateway": (agentcore, iam_policies.gateway_policy(a), ()),
            "harness": (agentcore, iam_policies.harness_policy(a), ()),
        }
        for kind, (trust, inline, managed) in specs.items():
            created.append(self.ensure_role(role_name(kind), trust, inline, managed))
        if any(created):
            self.say("waiting for new roles to propagate")
            self.sleep(12)

    def ensure_function(self, kind, zip_path):
        name = role_name(kind)
        role_arn = "arn:aws:iam::%s:role/%s" % (self.account, name)
        env = {"Variables": {}}
        if kind == "memo":
            env["Variables"]["MEMOS_TABLE"] = MEMOS_TABLE
        if kind == "hook":
            env["Variables"]["SESSIONS_TABLE"] = SESSIONS_TABLE
            env["Variables"]["LOG_HOOK_EVENTS"] = "1" if self.log_hook_events else "0"
        timeout = 15 if kind == "hook" else 30
        existing = self.aws("lambda", "get-function", "--function-name", name, allow_missing=True)
        if existing is None:
            self.say("creating function " + name)
            self.aws("lambda", "create-function", "--function-name", name, "--runtime", "python3.12",
                     "--handler", HANDLERS[kind], "--role", role_arn, "--zip-file", "fileb://" + zip_path,
                     "--timeout", str(timeout), "--memory-size", "512", "--environment", json.dumps(env),
                     "--tags", "%s=%s" % (TAG_KEY, TAG_VALUE))
        else:
            self.say("updating function " + name)
            self.aws("lambda", "update-function-code", "--function-name", name, "--zip-file", "fileb://" + zip_path)
            self.aws("lambda", "wait", "function-updated-v2", "--function-name", name)
            self.aws("lambda", "update-function-configuration", "--function-name", name, "--handler",
                     HANDLERS[kind], "--timeout", str(timeout), "--memory-size", "512",
                     "--environment", json.dumps(env))
        self.aws("lambda", "wait", "function-active-v2", "--function-name", name)
        self.aws("lambda", "wait", "function-updated-v2", "--function-name", name)

    def find(self, command, key, field, name, *extra):
        token = None
        while True:
            args = list(extra) + (["--next-token", token] if token else [])
            listing = self.aws("bedrock-agentcore-control", command, *args) or {}
            for item in listing.get(key, []):
                if item.get(field) == name:
                    return item
            token = listing.get("nextToken")
            if not token:
                return None

    def ensure_gateway(self):
        item = self.find("list-gateways", "items", "name", GATEWAY_NAME)
        if item is None:
            self.say("creating gateway")
            item = self.aws("bedrock-agentcore-control", "create-gateway", "--name", GATEWAY_NAME,
                            "--role-arn", "arn:aws:iam::%s:role/%s" % (self.account, role_name("gateway")),
                            "--protocol-type", "MCP", "--authorizer-type", "AWS_IAM",
                            "--tags", "%s=%s" % (TAG_KEY, TAG_VALUE))
        gateway_id = item["gatewayId"]
        self.wait("gateway", lambda: self.aws("bedrock-agentcore-control", "get-gateway", "--gateway-identifier",
                                              gateway_id)["status"], ("READY",), ("FAILED", "UPDATE_UNSUCCESSFUL"))
        got = self.aws("bedrock-agentcore-control", "get-gateway", "--gateway-identifier", gateway_id)
        self.out["gateway_id"], self.out["gateway_arn"] = gateway_id, got["gatewayArn"]
        self.out["gateway_url"] = got.get("gatewayUrl")
        return got

    def ensure_targets(self):
        definitions = gateway_schemas.tool_definitions()
        for target, tools in TARGETS.items():
            payload = {
                "gatewayIdentifier": self.out["gateway_id"], "name": target,
                "description": "%s tools" % target,
                "targetConfiguration": {"mcp": {"lambda": {
                    "lambdaArn": "arn:aws:lambda:%s:%s:function:%s" % (REGION, self.account, role_name(target.lower())),
                    "toolSchema": {"inlinePayload": definitions[target]}}}},
                "credentialProviderConfigurations": [{"credentialProviderType": "GATEWAY_IAM_ROLE"}]}
            item = self.find("list-gateway-targets", "items", "name", target,
                             "--gateway-identifier", self.out["gateway_id"])
            if item is None:
                self.say("creating target " + target)
                item = self.aws("bedrock-agentcore-control", "create-gateway-target", payload=payload)
            else:
                self.say("updating target " + target)
                item = self.aws("bedrock-agentcore-control", "update-gateway-target",
                                payload=dict(payload, targetId=item["targetId"]))
            target_id = item["targetId"]
            self.wait("target " + target, lambda: self.aws(
                "bedrock-agentcore-control", "get-gateway-target", "--gateway-identifier", self.out["gateway_id"],
                "--target-id", target_id)["status"], ("READY",), ("FAILED", "UPDATE_UNSUCCESSFUL"))

    def ensure_engine_and_policies(self, gateway):
        engine = self.find("list-policy-engines", "policyEngines", "name", ENGINE_NAME)
        if engine is None:
            self.say("creating policy engine")
            engine = self.aws("bedrock-agentcore-control", "create-policy-engine", "--name", ENGINE_NAME,
                              "--tags", "%s=%s" % (TAG_KEY, TAG_VALUE))
        engine_id = engine["policyEngineId"]
        self.wait("policy engine", lambda: self.aws("bedrock-agentcore-control", "get-policy-engine",
                                                    "--policy-engine-id", engine_id)["status"], ("ACTIVE",),
                  ("CREATE_FAILED",))
        engine = self.aws("bedrock-agentcore-control", "get-policy-engine", "--policy-engine-id", engine_id)
        self.out["policy_engine_id"], self.out["policy_engine_arn"] = engine_id, engine["policyEngineArn"]
        wanted = policies.build_policies(self.out["gateway_arn"], self.account, role_name("harness"))
        existing = {p["name"]: p for p in (self.aws("bedrock-agentcore-control", "list-policies",
                                                    "--policy-engine-id", engine_id) or {}).get("policies", [])}
        for policy in wanted:
            definition = {"cedar": {"statement": policy["statement"]}}
            if policy["name"] in existing:
                self.aws("bedrock-agentcore-control", "update-policy", payload={
                    "policyEngineId": engine_id, "policyId": existing[policy["name"]]["policyId"],
                    "definition": definition})
            else:
                self.aws("bedrock-agentcore-control", "create-policy", payload={
                    "policyEngineId": engine_id, "name": policy["name"], "definition": definition})
        self.say("waiting for %d policies" % len(wanted))

        def policy_states():
            listing = self.aws("bedrock-agentcore-control", "list-policies", "--policy-engine-id", engine_id)
            by_name = {p["name"]: p for p in listing.get("policies", [])}
            states = {p["name"]: by_name.get(p["name"], {}).get("status") for p in wanted}
            failed = [n for n, s in states.items() if s in ("CREATE_FAILED", "UPDATE_FAILED")]
            if failed:
                reasons = [by_name[n].get("statusReasons") for n in failed]
                raise DeployError("policies failed: %s %s" % (failed, reasons))
            return "ACTIVE" if all(s == "ACTIVE" for s in states.values()) else "PENDING"

        self.wait("policies", policy_states, ("ACTIVE",))
        attached = (gateway.get("policyEngineConfiguration") or {})
        if attached.get("arn") != engine["policyEngineArn"] or attached.get("mode") != "ENFORCE":
            self.say("attaching the policy engine in ENFORCE mode")
            self.aws("bedrock-agentcore-control", "update-gateway", "--gateway-identifier", self.out["gateway_id"],
                     "--name", GATEWAY_NAME, "--role-arn",
                     "arn:aws:iam::%s:role/%s" % (self.account, role_name("gateway")),
                     "--authorizer-type", "AWS_IAM", "--protocol-type", "MCP",
                     "--policy-engine-configuration", "arn=%s,mode=ENFORCE" % engine["policyEngineArn"])
            self.wait("gateway", lambda: self.aws("bedrock-agentcore-control", "get-gateway", "--gateway-identifier",
                                                  self.out["gateway_id"])["status"], ("READY",),
                      ("FAILED", "UPDATE_UNSUCCESSFUL"))
            self.sleep(10)

    def harness_payload(self):
        with open(os.path.join(ROOT, "infra", "system_prompt.md"), encoding="utf-8") as handle:
            prompt = handle.read()
        hook_arn = iam_policies.function_arn(self.account, "hook")
        hook = {"lambda": {"arn": hook_arn, "timeoutSeconds": 10, "failureMode": "deny"}}
        return {
            "executionRoleArn": "arn:aws:iam::%s:role/%s" % (self.account, role_name("harness")),
            "model": {"bedrockModelConfig": {"modelId": MODEL_ID, "maxTokens": 1500}},
            "systemPrompt": [{"text": prompt}],
            "tools": [{"type": "agentcore_gateway", "name": "silentgw", "config": {"agentCoreGateway": {
                "gatewayArn": self.out["gateway_arn"], "outboundAuth": {"awsIam": {}}}}}],
            "allowedTools": ["@silentgw"],
            "memory": {"disabled": {}},
            "hooks": [{"beforeToolCall": {"name": "gate_tool_calls", "target": hook}},
                      {"afterToolCall": {"name": "record_taint", "target": hook}}],
            "maxIterations": 8, "timeoutSeconds": 120}

    def ensure_harness(self):
        payload = self.harness_payload()
        item = self.find("list-harnesses", "harnesses", "harnessName", HARNESS_NAME)
        if item is None:
            self.say("creating harness (this takes a few minutes)")
            created = self.aws("bedrock-agentcore-control", "create-harness", payload=dict(
                payload, harnessName=HARNESS_NAME, tags={TAG_KEY: TAG_VALUE}))
            harness = created["harness"]
        else:
            self.say("updating harness")
            # update-harness wraps the memory setting in optionalValue; create-harness does not
            update = dict(payload, harnessId=item["harnessId"], memory={"optionalValue": payload["memory"]})
            harness = self.aws("bedrock-agentcore-control", "update-harness", payload=update)["harness"]
        harness_id = harness["harnessId"]
        self.wait("harness", lambda: self.aws("bedrock-agentcore-control", "get-harness", "--harness-id",
                                              harness_id)["harness"]["status"], ("READY",),
                  ("CREATE_FAILED", "UPDATE_FAILED"))
        got = self.aws("bedrock-agentcore-control", "get-harness", "--harness-id", harness_id)["harness"]
        self.out["harness_id"], self.out["harness_arn"] = harness_id, got["arn"]

    # ---- driver -------------------------------------------------------------------

    def run(self):
        self.account = self.aws("sts", "get-caller-identity")["Account"]
        zip_path, _ = self.build_zip()
        self.ensure_table(MEMOS_TABLE, "memo_id")
        self.ensure_table(SESSIONS_TABLE, "session_id")
        self.ensure_roles()
        for kind in LAMBDA_ROLES:
            self.ensure_function(kind, zip_path)
        gateway = self.ensure_gateway()
        self.ensure_targets()
        self.ensure_engine_and_policies(gateway)
        self.ensure_harness()
        self.out.update({"bundle": self.bundle, "region": REGION, "memos_table": MEMOS_TABLE, "sessions_table": SESSIONS_TABLE})
        return self.out


def mark_failed(path, bundle):
    """Record a failed deploy in deployment.json, keeping its other keys, so a stale label is not trusted."""
    existing = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            existing = json.load(handle)
    existing.update(last_deploy_failed=True, attempted_bundle=bundle)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(existing, handle, indent=2, sort_keys=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="infra.deploy")
    parser.add_argument("--log-hook-events", action="store_true",
                        help="make the hook log each event it receives (used to record test fixtures)")
    parser.add_argument("--no-trust-conditions", action="store_true",
                        help="leave out the aws:SourceAccount and aws:SourceArn conditions on the AgentCore trust "
                             "policies (they are on by default; this is the rollback)")
    parser.add_argument("--bundle", choices=package.BUNDLES, default="default",
                        help="the synthetic ledger to package: default, or stress (with planted injection text)")
    args = parser.parse_args(argv)
    try:
        summary = Deployer(log_hook_events=args.log_hook_events, bundle=args.bundle,
                          trust_conditions=not args.no_trust_conditions).run()
    except (DeployError, AwsError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        mark_failed(os.path.join(package.BUILD_DIR, "deployment.json"), args.bundle)
        return 1
    os.makedirs(package.BUILD_DIR, exist_ok=True)
    with open(os.path.join(package.BUILD_DIR, "deployment.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
    print(json.dumps({k: v for k, v in summary.items() if k in ("region", "harness_id", "gateway_id")}))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, ROOT)
    raise SystemExit(main())
