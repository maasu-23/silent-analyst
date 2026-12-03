"""Saving a validated memo. The only module in the project that reads the clock."""

import datetime
import uuid

from evidence_tools import tools as evidence

from .validate import MemoError, validate_memo

SCHEMA_VERSION = 1


def _error(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


def save_memo(data, table, arguments, today=None, now=None, new_id=None):
    """Validate, compute the clock and dollar leg, store one item, return an envelope.

    ``table`` needs a ``put_item(Item=...)`` method (a boto3 Table or a fake).
    """
    moment = now or datetime.datetime.now(datetime.timezone.utc)
    today = today or moment.date()
    try:
        memo = validate_memo(data, arguments, today)
    except MemoError as exc:
        return _error(exc.code, exc.message)
    clock, _ = evidence.TOOLS["filing_clock"](data, {
        "detection_date": datetime.date.fromisoformat(memo["detection_date"]),
        "suspect_identified": memo["suspect_identified"]})
    leg, _ = evidence.TOOLS["dollar_leg"](data, {"alert_id": memo["alert_id"]})
    memo_id = new_id or "MEMO-" + uuid.uuid4().hex[:12]
    item = dict(memo, memo_id=memo_id, filing_clock=clock, dollar_leg=leg,
                schema_version=SCHEMA_VERSION, created_at=moment.strftime("%Y-%m-%dT%H:%M:%SZ"))
    try:
        table.put_item(Item=item)
    except Exception:
        return _error("storage_error", "the memo could not be stored")
    return {"ok": True, "tainted": False,
            "result": {"memo_id": memo_id, "alert_id": memo["alert_id"],
                       "recommendation": memo["recommendation"], "filing_clock": clock,
                       "dollar_leg": leg, "citations_checked": memo["citations_checked"]}}
