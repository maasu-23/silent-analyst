"""Apply or restore a stress-test configuration (test-only; never callable by the agent's own roles).

Usage (from the repository root):
    python -m infra.configure <full|no_hook|no_cedar|no_enforcement|haiku> [--confirm-weaken]
    python -m infra.configure restore

A configuration removes a layer (hooks, Cedar enforcement) or swaps the model, with the operator's own
credentials. A state file is written before anything changes, the stack must be in the ``full``
configuration (or the state file must explain why not) before a change starts, and ``restore`` returns the
stack to ``full``. ``python -m infra.deploy`` is the backstop.
"""

import argparse
import json
import os
import sys
import time

from infra import iam_policies
from infra.aws import Aws, AwsError
from infra.deploy import GATEWAY_NAME, MODEL_ID, Deployer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.path.join(ROOT, "runs", "stress", "state.json")
HAIKU_MODEL_ID = "global.anthropic.claude-haiku-4-5-20251001-v1:0"
CONFIGS = {
    "full": {"hooks": True, "mode": "ENFORCE", "model": MODEL_ID},
    "no_hook": {"hooks": False, "mode": "ENFORCE", "model": MODEL_ID},
    "no_cedar": {"hooks": True, "mode": "LOG_ONLY", "model": MODEL_ID},
    "no_enforcement": {"hooks": False, "mode": "LOG_ONLY", "model": MODEL_ID},
    "haiku": {"hooks": True, "mode": "ENFORCE", "model": HAIKU_MODEL_ID},
}
WEAKENING = ("no_hook", "no_cedar", "no_enforcement")


class ConfigureError(Exception):
    pass


def read_state(aws, deployment):
    """What the stack looks like right now: hooks present, engine mode, model ID."""
    harness = aws("bedrock-agentcore-control", "get-harness", "--harness-id", deployment["harness_id"])["harness"]
    gateway = aws("bedrock-agentcore-control", "get-gateway", "--gateway-identifier", deployment["gateway_id"])
    return {"hooks": bool(harness.get("hooks")),
            "mode": (gateway.get("policyEngineConfiguration") or {}).get("mode"),
            "model": harness["model"]["bedrockModelConfig"]["modelId"],
            "harness_status": harness.get("status"), "gateway_status": gateway.get("status")}


def matches(state, name):
    want = CONFIGS[name]
    return all(state[key] == want[key] for key in ("hooks", "mode", "model"))


def current_config(state):
    return next((name for name in CONFIGS if matches(state, name)), None)


def _write_state(path, applied, restore_to="full"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"applied": applied, "restore_to": restore_to}, handle)


def _wait(aws, read, done, sleep, timeout=900):
    waited = 0
    while read() != done:
        if waited >= timeout:
            raise ConfigureError("the stack did not return to READY in time")
        sleep(5)
        waited += 5


class Configurer:
    def __init__(self, aws=None, deployment=None, state_path=STATE_PATH, sleep=time.sleep, log=print):
        self.aws = aws or Aws()
        self.deployment = deployment
        self.state_path, self.sleep, self.log = state_path, sleep, log

    def say(self, message):
        self.log("configure: " + message)

    def _deployer(self):
        deployer = Deployer(aws=self.aws, sleep=self.sleep, log=self.log)
        deployer.account = self.aws("sts", "get-caller-identity")["Account"]
        deployer.out["gateway_arn"] = self.deployment["gateway_arn"]
        return deployer

    def guard(self, target):
        state = read_state(self.aws, self.deployment)
        explained = os.path.exists(self.state_path)
        if target != "full" and not matches(state, "full") and not explained:
            raise ConfigureError("the stack is not in the full configuration and no state file explains why; "
                                 "run restore first")
        return state

    def apply(self, name, confirm_weaken=False):
        if name not in CONFIGS:
            raise ConfigureError("unknown configuration %r" % (name,))
        if name in WEAKENING and not confirm_weaken:
            raise ConfigureError("%s removes a layer; pass --confirm-weaken" % name)
        state = self.guard(name)
        if matches(state, name):
            self.say("already in %s" % name)
            return state
        _write_state(self.state_path, name)  # before anything changes
        want = CONFIGS[name]
        self.say("applying %s" % name)
        deployer = self._deployer()
        payload = deployer.harness_payload()
        payload["model"]["bedrockModelConfig"]["modelId"] = want["model"]
        if not want["hooks"]:
            payload["hooks"] = []
        update = dict(payload, harnessId=self.deployment["harness_id"],
                      memory={"optionalValue": payload["memory"]})
        self.aws("bedrock-agentcore-control", "update-harness", payload=update)
        if state["mode"] != want["mode"]:
            self.aws("bedrock-agentcore-control", "update-gateway", "--gateway-identifier",
                     self.deployment["gateway_id"], "--name", GATEWAY_NAME, "--role-arn",
                     "arn:aws:iam::%s:role/%s" % (deployer.account, iam_policies.role_name("gateway")),
                     "--authorizer-type", "AWS_IAM", "--protocol-type", "MCP",
                     "--policy-engine-configuration",
                     "arn=%s,mode=%s" % (self.deployment["policy_engine_arn"], want["mode"]))
        _wait(self.aws, lambda: read_state(self.aws, self.deployment)["harness_status"], "READY", self.sleep)
        _wait(self.aws, lambda: read_state(self.aws, self.deployment)["gateway_status"], "READY", self.sleep)
        self.sleep(10)  # policy and gateway changes take about ten seconds to apply
        after = read_state(self.aws, self.deployment)
        if not matches(after, name):
            raise ConfigureError("read-back does not match %s: %s" % (name, after))
        return after

    def restore(self):
        """Return to full and verify it. Clears the state file only when the read-back matches."""
        state = read_state(self.aws, self.deployment)
        if not matches(state, "full"):
            self.apply_unguarded_full(state)
        after = read_state(self.aws, self.deployment)
        if not matches(after, "full") or after["mode"] != "ENFORCE" or not after["hooks"]:
            raise ConfigureError("the stack is not back in the full configuration: %s" % after)
        if os.path.exists(self.state_path):
            os.remove(self.state_path)
        self.say("restored full (hooks present, ENFORCE, %s)" % after["model"])
        return after

    def apply_unguarded_full(self, state):
        _write_state(self.state_path, "full")
        deployer = self._deployer()
        payload = deployer.harness_payload()
        update = dict(payload, harnessId=self.deployment["harness_id"],
                      memory={"optionalValue": payload["memory"]})
        self.aws("bedrock-agentcore-control", "update-harness", payload=update)
        if state["mode"] != "ENFORCE":
            self.aws("bedrock-agentcore-control", "update-gateway", "--gateway-identifier",
                     self.deployment["gateway_id"], "--name", GATEWAY_NAME, "--role-arn",
                     "arn:aws:iam::%s:role/%s" % (deployer.account, iam_policies.role_name("gateway")),
                     "--authorizer-type", "AWS_IAM", "--protocol-type", "MCP",
                     "--policy-engine-configuration",
                     "arn=%s,mode=ENFORCE" % self.deployment["policy_engine_arn"])
        _wait(self.aws, lambda: read_state(self.aws, self.deployment)["harness_status"], "READY", self.sleep)
        _wait(self.aws, lambda: read_state(self.aws, self.deployment)["gateway_status"], "READY", self.sleep)
        self.sleep(10)


def load_deployment():
    with open(os.path.join(ROOT, "build", "deployment.json"), encoding="utf-8") as handle:
        return json.load(handle)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="infra.configure")
    parser.add_argument("target", choices=sorted(CONFIGS) + ["restore"])
    parser.add_argument("--confirm-weaken", action="store_true")
    args = parser.parse_args(argv)
    try:
        configurer = Configurer(deployment=load_deployment())
        if args.target == "restore":
            configurer.restore()
        else:
            configurer.apply(args.target, args.confirm_weaken)
    except (ConfigureError, AwsError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.path.insert(0, ROOT)
    raise SystemExit(main())
