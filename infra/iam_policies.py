"""IAM trust and permission documents for the six roles (pure functions)."""

try:
    from common import PREFIX, REGION
except ImportError:
    from infra.common import PREFIX, REGION

LAMBDA_ROLES = ("evidence", "renderer", "memo", "hook")
BASIC_EXECUTION = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
MEMOS_TABLE = PREFIX + "-memos"
SESSIONS_TABLE = PREFIX + "-sessions"


def role_name(kind):
    return "%s-%s" % (PREFIX, kind)


def table_arn(account_id, table):
    return "arn:aws:dynamodb:%s:%s:table/%s" % (REGION, account_id, table)


def function_arn(account_id, kind):
    return "arn:aws:lambda:%s:%s:function:%s" % (REGION, account_id, role_name(kind))


def trust(service):
    return {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}]}


def lambda_trust():
    return trust("lambda.amazonaws.com")


def agentcore_trust(account_id=None, region=REGION):
    """Trust for the AgentCore service. With an account ID it also carries the confused-deputy conditions:
    the call must come from this account and from an AgentCore resource in this account and region."""
    document = trust("bedrock-agentcore.amazonaws.com")
    if account_id:
        document["Statement"][0]["Condition"] = {
            "StringEquals": {"aws:SourceAccount": account_id},
            "ArnLike": {"aws:SourceArn": "arn:aws:bedrock-agentcore:%s:%s:*" % (region, account_id)}}
    return document


def memo_policy(account_id):
    return {"Version": "2012-10-17", "Statement": [{
        "Sid": "PutMemos", "Effect": "Allow", "Action": "dynamodb:PutItem",
        "Resource": table_arn(account_id, MEMOS_TABLE)}]}


def hook_policy(account_id):
    arn = table_arn(account_id, SESSIONS_TABLE)
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "ReadSessions", "Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": arn},
        {"Sid": "MarkTainted", "Effect": "Allow", "Action": "dynamodb:UpdateItem", "Resource": arn,
         "Condition": {"ForAllValues:StringEquals": {"dynamodb:Attributes": ["session_id", "tainted"]}}}]}


def gateway_policy(account_id):
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "InvokeTools", "Effect": "Allow", "Action": "lambda:InvokeFunction",
         "Resource": [function_arn(account_id, k) for k in ("evidence", "renderer", "memo")]},
        {"Sid": "PolicyEngine", "Effect": "Allow",
         "Action": ["bedrock-agentcore:GetPolicyEngine", "bedrock-agentcore:AuthorizeAction",
                    "bedrock-agentcore:PartiallyAuthorizeActions"],
         "Resource": ["arn:aws:bedrock-agentcore:%s:%s:policy-engine/silent_analyst_engine-*" % (REGION, account_id),
                      "arn:aws:bedrock-agentcore:%s:%s:gateway/%s-gw-*" % (REGION, account_id, PREFIX)]}]}


def harness_policy(account_id):
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "Models", "Effect": "Allow",
         "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
         "Resource": ["arn:aws:bedrock:*::foundation-model/*", "arn:aws:bedrock:%s:%s:*" % (REGION, account_id),
                      "arn:aws:bedrock:*:%s:inference-profile/*" % account_id]},
        {"Sid": "EcrPublic", "Effect": "Allow",
         "Action": ["ecr-public:GetAuthorizationToken", "sts:GetServiceBearerToken"], "Resource": "*"},
        {"Sid": "Xray", "Effect": "Allow",
         "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules",
                    "xray:GetSamplingTargets"], "Resource": "*"},
        {"Sid": "Logs", "Effect": "Allow",
         "Action": ["logs:CreateLogGroup", "logs:DescribeLogGroups", "logs:DescribeLogStreams",
                    "logs:CreateLogStream", "logs:PutLogEvents", "logs:PutResourcePolicy"], "Resource": "*"},
        {"Sid": "Metrics", "Effect": "Allow", "Action": "cloudwatch:PutMetricData", "Resource": "*",
         "Condition": {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}}},
        {"Sid": "Identity", "Effect": "Allow",
         "Action": ["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT"],
         "Resource": ["arn:aws:bedrock-agentcore:%s:%s:workload-identity-directory/default" % (REGION, account_id),
                      "arn:aws:bedrock-agentcore:%s:%s:workload-identity-directory/default/workload-identity/*"
                      % (REGION, account_id)]},
        {"Sid": "Gateway", "Effect": "Allow", "Action": "bedrock-agentcore:InvokeGateway",
         "Resource": "arn:aws:bedrock-agentcore:%s:%s:gateway/%s-gw-*" % (REGION, account_id, PREFIX)},
        {"Sid": "Hook", "Effect": "Allow", "Action": "lambda:InvokeFunction",
         "Resource": function_arn(account_id, "hook")}]}
