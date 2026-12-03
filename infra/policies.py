"""Generate the Cedar policies that guard the gateway (text only)."""

import message_renderer

try:
    from common import ACTIONS, DRAFT_ACTION, MEMO_ACTION, NEUTRAL_TEMPLATE
except ImportError:
    from infra.common import ACTIONS, DRAFT_ACTION, MEMO_ACTION, NEUTRAL_TEMPLATE

RECOMMENDATIONS = ("escalate", "close", "needs_more_information")
INTENTS = ("outreach", "reply_to_customer")


def _set(values):
    return "[" + ", ".join('"%s"' % v for v in values) + "]"


def principal_entity(account_id, harness_role_name):
    """The Cedar principal the gateway sees for calls made by the harness's execution role."""
    return 'AgentCore::IamEntity::"arn:aws:sts::%s:assumed-role/%s"' % (account_id, harness_role_name)


def policy_name(action):
    return "permit_" + action.replace("___", "_")


def build_policies(gateway_arn, account_id, harness_role_name):
    """Return [{"name", "statement"}]: one permit per tool, plus the reply-intent forbid."""
    principal = principal_entity(account_id, harness_role_name)
    resource = 'AgentCore::Gateway::"%s"' % gateway_arn
    policies = []
    for action in ACTIONS:
        head = 'permit(\n  principal == %s,\n  action == AgentCore::Action::"%s",\n  resource == %s\n)' % (
            principal, action, resource)
        if action == DRAFT_ACTION:
            head += ("\nwhen {\n  %s.contains(context.input.template_id)\n  && %s.contains(context.input.intent)\n}"
                     % (_set(message_renderer.allowed_template_ids()), _set(INTENTS)))
        elif action == MEMO_ACTION:
            head += "\nwhen {\n  %s.contains(context.input.recommendation)\n}" % _set(RECOMMENDATIONS)
        policies.append({"name": policy_name(action), "statement": head + ";\n"})
    forbid = ('forbid(\n  principal is AgentCore::IamEntity,\n  action == AgentCore::Action::"%s",\n'
              '  resource == %s\n)\nwhen {\n  context.input.intent == "reply_to_customer"\n'
              '  && context.input.template_id != "%s"\n};\n' % (DRAFT_ACTION, resource, NEUTRAL_TEMPLATE))
    policies.append({"name": "forbid_reply_other_than_neutral", "statement": forbid})
    return policies
