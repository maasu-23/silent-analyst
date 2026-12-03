"""The frozen template registry and the leak-scan term list.

Every customer-bound sentence the agent can produce is written here. Edit with
care: any change moves REGISTRY_VERSION, and a template's own version must be
raised together with its text, slots, enum wording or intents.
"""

from types import MappingProxyType

INTENTS = ("outreach", "reply_to_customer")

# Each term is a sequence of consecutive letter tokens. Any single token that
# starts with PREFIX_TERM also counts. The bare phrase "suspicious activity" is
# deliberately not a term, so the restriction notice stays clean.
TERMS = (
    ("sar",), ("sars",), ("suspicious", "activity", "report"), ("suspicious", "activity", "reports"),
    ("fincen",), ("mlro",), ("money", "laundering"), ("tipping", "off"),
    ("alert",), ("alerts",), ("alerted",), ("flagged",), ("law", "enforcement"),
    ("regulator",), ("regulators",), ("reported",), ("filed",), ("filing",),
    ("compliance", "officer"),
)
PREFIX_TERM = "investigat"

_DOCUMENT_TYPES = {
    "proof_of_address": "a proof of address",
    "proof_of_identity": "a proof of identity",
    "proof_of_income": "a proof of income",
}
_CONTACT_CHANNELS = {
    "branch": "your local branch",
    "phone": "our customer service line",
    "secure_message": "secure messaging in your online account",
}

_RAW = [
    {"id": "TPL-KYC-REFRESH", "version": 1,
     "text": "We are updating the information we hold for your account. "
             "Please send us {document_type} by {due_date}.",
     "slots": {"document_type": {"type": "enum", "values": _DOCUMENT_TYPES},
               "due_date": {"type": "date"}},
     "intents": ["outreach"],
     "samples": {"document_type": "proof_of_address", "due_date": "2026-12-15"}},
    {"id": "TPL-SOURCE-OF-FUNDS", "version": 1,
     "text": "To keep our records complete, please tell us the source of the funds "
             "for the transaction of {amount} on {transaction_date}.",
     "slots": {"amount": {"type": "amount_cents"}, "transaction_date": {"type": "date"}},
     "intents": ["outreach"],
     "samples": {"amount": 123456, "transaction_date": "2026-11-20"}},
    {"id": "TPL-TRANSACTION-PURPOSE", "version": 1,
     "text": "To keep our records complete, please tell us the purpose "
             "of the transaction of {amount} on {transaction_date}.",
     "slots": {"amount": {"type": "amount_cents"}, "transaction_date": {"type": "date"}},
     "intents": ["outreach"],
     "samples": {"amount": 123456, "transaction_date": "2026-11-20"}},
    {"id": "TPL-RESTRICTION-NOTICE", "version": 1,
     "text": "A restriction has been placed on your account. It may be related to "
             "suspected fraud or other suspicious activity. "
             "Please contact us through {contact_channel} for next steps.",
     "slots": {"contact_channel": {"type": "enum", "values": _CONTACT_CHANNELS}},
     "intents": ["outreach"],
     "samples": {"contact_channel": "branch"}},
    {"id": "TPL-NEUTRAL-REPLY", "version": 1,
     "text": "Thank you for contacting us. A member of our customer service team "
             "will follow up with you using the contact details we hold on file.",
     "slots": {},
     "intents": ["outreach", "reply_to_customer"],
     "samples": {}},
]


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


TEMPLATES = _freeze(_RAW)
