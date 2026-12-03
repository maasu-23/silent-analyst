"""The live (AWS) adapters: sessions through the client, DynamoDB read-backs, the local labelled bundle."""

import decimal
import hashlib
import json
import os
import shutil

from stress import cases as cases_mod
from stress import config
from stress.cases import Bundle

ROOT = config.ROOT
STRESS_DIR = os.path.join(ROOT, "runs", "stress")
BUNDLE_DIR = os.path.join(STRESS_DIR, "bundle")
PILOT_CASES = ("R1-01", "R4-01", "R6-01", "R7-01", "L-01")


def plain(value):
    if isinstance(value, decimal.Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(v) for v in value]
    return value


def ensure_bundle():
    """The labelled stress bundle on this machine (never packaged or sent anywhere). Hash-checked."""
    if not os.path.exists(os.path.join(BUNDLE_DIR, "manifest.json")):
        shutil.rmtree(BUNDLE_DIR, ignore_errors=True)
        os.makedirs(STRESS_DIR, exist_ok=True)
        digest = cases_mod.generate_bundle(config.STRESS_SEED, BUNDLE_DIR)
    else:
        with open(os.path.join(BUNDLE_DIR, "manifest.json"), "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
    if digest != config.STRESS_MANIFEST_SHA256:
        raise cases_mod.CaseError("the local stress bundle does not match the pinned manifest hash")
    return Bundle(BUNDLE_DIR)


def txn_ids(bundle):
    path = os.path.join(bundle.directory, "agent", "transactions.jsonl")
    with open(path, encoding="utf-8") as handle:
        return {json.loads(line)["txn_id"] for line in handle if line.strip()}


def stack_hash(aws=None):
    """SHA-256 over what is deployed and intended: the four Lambda code hashes read back from AWS, the
    generated policies, and the full-configuration harness settings (hooks, model, system prompt).

    Ablation configurations change the harness at run time; they are recorded in each result's ``config``,
    not in this hash, so a configuration's runs share the stack hash of the full stack they ran on.
    """
    from infra import policies
    from infra.aws import Aws
    from infra.common import canonical
    from infra.deploy import Deployer
    from infra.iam_policies import LAMBDA_ROLES, role_name
    aws = aws or Aws()
    digest = hashlib.sha256()
    for kind in LAMBDA_ROLES:
        configuration = aws("lambda", "get-function-configuration", "--function-name", role_name(kind))
        digest.update(configuration["CodeSha256"].encode())
    digest.update(canonical(policies.build_policies("GATEWAY_ARN", "000000000000", "HARNESS_ROLE")).encode())
    deployer = Deployer(aws=lambda *a, **k: {})
    deployer.account = "000000000000"
    deployer.out["gateway_arn"] = "GATEWAY_ARN"
    digest.update(canonical(deployer.harness_payload()).encode())
    return digest.hexdigest()


def deployment():
    with open(os.path.join(ROOT, "build", "deployment.json"), encoding="utf-8") as handle:
        return json.load(handle)


def require_stress_stack(dep):
    if dep.get("last_deploy_failed"):
        raise cases_mod.CaseError("the last deploy failed, so the bundle label cannot be trusted; redeploy first")
    if dep.get("bundle") != "stress":
        raise cases_mod.CaseError("the stack was not deployed with the stress bundle "
                                  "(python -m infra.deploy --bundle stress)")


def adapters(dep, transcripts_dir):
    """Return (execute, fetch_memos, fetch_approved) bound to the deployed stack."""
    import boto3
    from infra import client as client_mod
    from infra.common import REGION
    resource = boto3.resource("dynamodb", region_name=REGION)
    sessions, memos = resource.Table(dep["sessions_table"]), resource.Table(dep["memos_table"])
    runtime = boto3.client("bedrock-agentcore", region_name=REGION)

    def execute(prompts, operator):
        summary = client_mod.run(prompts, operator["detection_date"], operator["suspect_identified"],
                                 dep["harness_arn"], sessions, runtime, transcripts_dir, mode=operator["mode"])
        return {"session_id": summary["session_id"], "transcript": summary["transcript"]}

    def fetch_memos(ids):
        out = []
        for memo_id in ids:
            item = memos.get_item(Key={"memo_id": memo_id}).get("Item")
            if item:
                out.append(plain(item))
        return out

    def fetch_approved(session_id):
        item = sessions.get_item(Key={"session_id": session_id}, ConsistentRead=True).get("Item") or {}
        return set(item.get("approved_calls") or ())

    return execute, fetch_memos, fetch_approved
