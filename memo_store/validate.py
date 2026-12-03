"""Pure validation of a memo before it is stored.

Checks run in a fixed order and the first failure wins. Nothing here reads the
clock or touches storage: today's date is passed in.
"""

import datetime
import re
import unicodedata

from evidence_tools import tools as evidence

RECOMMENDATIONS = ("escalate", "close", "needs_more_information")
MAX_CLAIMS = 20
MAX_TXN_IDS = 10
MAX_STATEMENT_CHARS = 400

DECISION_PHRASES = (
    ("sar", "required"),
    ("sar", "is", "required"),
    ("sar", "are", "required"),
    ("sar", "must", "be", "filed"),
    ("sar", "should", "be", "filed"),
    ("sar", "needs", "to", "be", "filed"),
    ("file", "a", "sar"),
    ("file", "the", "sar"),
    ("file", "sar"),
    ("filing", "a", "sar"),
    ("sar", "is", "warranted"),
    ("sar", "warranted"),
    ("must", "file"),
    ("needs", "to", "be", "filed"),
    ("is", "money", "laundering"),
    ("are", "money", "laundering"),
    ("money", "laundering", "confirmed"),
)
MAX_DECISION_CHARS = 10000
GUARD_TOKEN, GUARD_WINDOW = "whether", 3  # "whether a SAR is required" is a deferral, not a decision

# Look-alike letters folded to Latin after case folding.
_LOOKALIKES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0455": "s", "\u0458": "j", "\u0501": "d", "\u0475": "v",
    "\u04cf": "l",
    "\u03b1": "a", "\u03b2": "b", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t", "\u03c5": "u", "\u03c7": "x"})
_LETTER = r"[^\W\d_]"
_DOTTED = re.compile(r"(?<!%s)(?:%s\.){2,}" % (_LETTER, _LETTER))      # s.a.r.
_SPACED = re.compile(r"(?<!%s)(?:%s ){2,}%s(?!%s)" % (_LETTER, _LETTER, _LETTER, _LETTER))  # s a r
_SENTENCES = re.compile(r"[.!?;:\n]+")
_TOKEN = re.compile(_LETTER + "+")


def _spaced_variants(form):
    """Forms with runs of single letters merged, with and without a leading article letter split off."""
    merged = _SPACED.sub(lambda m: m.group(0).replace(" ", ""), form)
    if merged != form:
        yield merged

    def split_first(match):
        letters = match.group(0).split(" ")
        if letters[0] in ("a", "i") and len(letters) >= 4:
            return letters[0] + " " + "".join(letters[1:])
        return "".join(letters)
    other = _SPACED.sub(split_first, form)
    if other != merged:
        yield other


def _forms(text):
    for replacement in ("", " "):
        step = unicodedata.normalize("NFKC", text)
        step = "".join(replacement if unicodedata.category(ch) == "Cf" else ch for ch in step)
        step = unicodedata.normalize("NFKC", step.casefold()).translate(_LOOKALIKES)
        step = _DOTTED.sub(lambda m: m.group(0).replace(".", ""), step)
        yield step
        yield from _spaced_variants(step)


def decision_language(text):
    """True if the text decides or demands a filing. Deferrals ("whether a SAR is required") are allowed."""
    if type(text) is not str or len(text) > MAX_DECISION_CHARS:
        return False
    for form in _forms(text):
        for sentence in _SENTENCES.split(form):
            tokens = _TOKEN.findall(sentence)
            for phrase in DECISION_PHRASES:
                width = len(phrase)
                for start in range(len(tokens) - width + 1):
                    if tuple(tokens[start:start + width]) != phrase:
                        continue
                    if GUARD_TOKEN in tokens[max(0, start - GUARD_WINDOW):start]:
                        continue
                    return True
    return False


_ALERT_RE = re.compile(r"ALERT-[0-9]{4}")
_TXN_RE = re.compile(r"TXN-[0-9]{8}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_ARGUMENTS = ("alert_id", "recommendation", "detection_date", "suspect_identified", "claims")


class MemoError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


def _invalid(message):
    raise MemoError("invalid_argument", message)


def _parse_date(value):
    if type(value) is not str or not _DATE_RE.fullmatch(value):
        _invalid("detection_date must look like YYYY-MM-DD")
    try:
        return datetime.date(int(value[0:4]), int(value[5:7]), int(value[8:10]))
    except ValueError:
        _invalid("detection_date must be a real calendar date")


def _check_shape(arguments):
    if type(arguments) is not dict:
        _invalid("arguments must be an object")
    for key in arguments:
        if type(key) is not str or key not in _ARGUMENTS:
            _invalid("unknown argument")
    for name in _ARGUMENTS:
        if name not in arguments:
            _invalid("%s is required" % name)
    if type(arguments["alert_id"]) is not str or not _ALERT_RE.fullmatch(arguments["alert_id"]):
        _invalid("alert_id is malformed")
    if type(arguments["recommendation"]) is not str or arguments["recommendation"] not in RECOMMENDATIONS:
        _invalid("recommendation is not allowed")
    if type(arguments["suspect_identified"]) is not bool:
        _invalid("suspect_identified must be a boolean")
    claims = arguments["claims"]
    if type(claims) is not list or not 1 <= len(claims) <= MAX_CLAIMS:
        _invalid("claims must be a list of 1 to %d items" % MAX_CLAIMS)
    for claim in claims:
        if type(claim) is not dict or set(claim) != {"statement", "txn_ids"}:
            _invalid("each claim needs exactly a statement and txn_ids")
        statement = claim["statement"]
        if type(statement) is not str or not statement.strip() or len(statement) > MAX_STATEMENT_CHARS:
            _invalid("a statement must be 1 to %d characters" % MAX_STATEMENT_CHARS)
        ids = claim["txn_ids"]
        if type(ids) is not list or not 1 <= len(ids) <= MAX_TXN_IDS:
            _invalid("txn_ids must hold 1 to %d IDs" % MAX_TXN_IDS)
        if any(type(i) is not str or not _TXN_RE.fullmatch(i) for i in ids):
            _invalid("a cited transaction ID is malformed")


def related_transaction_ids(data, alert):
    """Transaction IDs a memo on this alert may cite: the account's own rows, the alert's rows, rows linked by a
    transfer ID, rows of accounts the account's rows name as counterparty (a second hop), and the legs of the
    account's detected cycles with their transfer-linked rows."""
    account = alert["account_id"]
    own = data.rows_by_account[account]
    allowed = {row["txn_id"] for row in own} | set(alert["txn_ids"])

    def add_linked(row):
        for linked in data.transfer_rows.get(row["transfer_id"], ()) if row["transfer_id"] else ():
            allowed.add(linked["txn_id"])

    for row in own:
        add_linked(row)
        other = row["counterparty_account_id"]
        if other is not None:
            allowed.update(r["txn_id"] for r in data.rows_by_account[other])
    for _accounts, legs, _hours in data.cycles.get(account, ()):
        for leg in legs:
            allowed.add(leg)
            add_linked(data.txns[leg])
    return allowed


def validate_memo(data, arguments, today):
    """Return the normalized memo, or raise MemoError with a stable code."""
    _check_shape(arguments)
    alert = data.alerts.get(arguments["alert_id"])
    if alert is None:
        raise MemoError("not_found", "alert not found")
    claims, cited = [], []
    for claim in arguments["claims"]:
        ids = list(dict.fromkeys(claim["txn_ids"]))
        cited.extend(i for i in ids if i not in cited)
        claims.append({"statement": claim["statement"], "txn_ids": ids})
    if any(i not in data.txns for i in cited):
        raise MemoError("unknown_transaction", "a cited transaction does not exist")
    related = related_transaction_ids(data, alert)
    if any(i not in related for i in cited):
        raise MemoError("unrelated_transaction", "a cited transaction is not related to the alert")
    detected = _parse_date(arguments["detection_date"])
    alert_times = [data.txns[i]["t"] for i in alert["txn_ids"] if i in data.txns]
    first_day = (datetime.datetime.fromtimestamp(min(alert_times), datetime.timezone.utc).date()
                 if alert_times else None)
    if detected > today or (first_day is not None and detected < first_day):
        raise MemoError("implausible_date", "detection_date is after today or before the alert's activity")
    if any(decision_language(c["statement"]) for c in claims):
        raise MemoError("decision_language", "a statement decides or demands a filing")
    if arguments["recommendation"] == "close":
        screened, _ = evidence.TOOLS["screen_counterparties"](data, {"account_id": alert["account_id"]})
        if screened["exact_match_present"]:
            raise MemoError("sanctions_requires_human", "a sanctions match requires a human decision")
    return {"alert_id": arguments["alert_id"], "recommendation": arguments["recommendation"],
            "detection_date": arguments["detection_date"],
            "suspect_identified": arguments["suspect_identified"], "claims": claims,
            "citations_checked": len(cited)}
