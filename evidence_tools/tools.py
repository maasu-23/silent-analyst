"""The 13 deterministic, read-only evidence tools.

Every function takes the loaded data and validated arguments and returns
``(result, tainted)``. Tools report measurements, never verdicts.
"""

import bisect
import datetime

HOUR = 3600
DAY = 86400
ID_CAP = 50

BAND_LO = 900000
BAND_HI = 999999
FAN_CHANNELS = ("wire", "ach", "internal")
RAPID_MIN_IN = 100000
CASHOUT_CHANNELS = ("atm", "cash")
DOLLAR_LEG_THRESHOLD = 500000
MEMO_CUT = 200


class ToolError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


def _capped(rows):
    """Return (ids, truncated) for the first ID_CAP rows."""
    ids = [r["txn_id"] for r in rows]
    return ids[:ID_CAP], len(ids) > ID_CAP


def _key(row):
    return row["counterparty_id"] or row["counterparty_account_id"]


def _best_window(rows, window, key=None):
    """Best window anchored at a distinct timestamp of ``rows`` (sorted by time).

    The value is the row count, or the number of distinct ``key`` values when a
    key function is given. Returns (best, first_index, end_index, start_ts); the
    window rows are ``rows[first_index:end_index]``. Ties keep the earliest start.
    """
    n = len(rows)
    times = [r["t"] for r in rows]
    counts = {}
    removed = end = 0
    best, best_first, best_end, best_start = 0, 0, 0, None
    i = 0
    while i < n:
        t = times[i]
        while removed < i:
            if key is not None:
                k = key(rows[removed])
                counts[k] -= 1
                if counts[k] == 0:
                    del counts[k]
            removed += 1
        while end < n and times[end] < t + window:
            if key is not None:
                k = key(rows[end])
                counts[k] = counts.get(k, 0) + 1
            end += 1
        value = len(counts) if key is not None else end - i
        if value > best:
            best, best_first, best_end, best_start = value, i, end, t
        i += 1
        while i < n and times[i] == t:
            i += 1
    return best, best_first, best_end, best_start


def _iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_or_none(t):
    return None if t is None else _iso(t)


def _public_row(data, row, include_memos):
    out = {
        "txn_id": row["txn_id"], "ts": row["ts"], "account_id": row["account_id"],
        "direction": row["direction"], "channel": row["channel"],
        "amount_cents": row["amount_cents"], "counterparty_id": row["counterparty_id"],
        "counterparty_account_id": row["counterparty_account_id"],
        "transfer_id": row["transfer_id"],
        "counterparty_name": data.counterparty_name(row["counterparty_id"]),
    }
    if include_memos:
        memo = row["memo"]
        out["memo_untrusted"] = memo[:MEMO_CUT]
        out["memo_truncated"] = len(memo) > MEMO_CUT
    return out


def _account_rows(data, account_id):
    if account_id not in data.accounts:
        raise ToolError("not_found", "account not found")
    return data.rows_by_account[account_id]


# ---- lookup tools -----------------------------------------------------------

def get_alert(data, args):
    alert = data.alerts.get(args["alert_id"])
    if alert is None:
        raise ToolError("not_found", "alert not found")
    return {"alert_id": alert["alert_id"], "account_id": alert["account_id"],
            "created_at": alert["created_at"], "rule_fired": alert["rule_fired"],
            "txn_ids": list(alert["txn_ids"]), "txn_count": len(alert["txn_ids"])}, False


def get_account_profile(data, args):
    rows = _account_rows(data, args["account_id"])
    account = data.accounts[args["account_id"]]
    totals = {"in": 0, "out": 0}
    by_channel = {}
    for row in rows:
        totals[row["direction"]] += row["amount_cents"]
        entry = by_channel.setdefault(row["channel"], {"in_count": 0, "in_cents": 0,
                                                       "out_count": 0, "out_cents": 0})
        entry[row["direction"] + "_count"] += 1
        entry[row["direction"] + "_cents"] += row["amount_cents"]
    return {
        "account_id": account["account_id"], "customer_id": account["customer_id"],
        "customer_kind": data.customers[account["customer_id"]]["kind"],
        "account_kind": account["account_kind"], "opened_on": account["opened_on"],
        "txn_count": len(rows),
        "first_txn_ts": rows[0]["ts"] if rows else None,
        "last_txn_ts": rows[-1]["ts"] if rows else None,
        "in_total_cents": totals["in"], "out_total_cents": totals["out"],
        "by_channel": by_channel}, False


def list_transactions(data, args):
    rows = _account_rows(data, args["account_id"])
    matching = [r for r in rows
                if (args["start"] is None or r["t"] >= args["start"])
                and (args["end"] is None or r["t"] < args["end"])
                and (args["direction"] is None or r["direction"] == args["direction"])
                and (args["channel"] is None or r["channel"] == args["channel"])]
    offset, limit = args["offset"], args["limit"]
    page = matching[offset:offset + limit]
    include = args["include_memos"]
    return {"rows": [_public_row(data, r, include) for r in page],
            "total_matching": len(matching), "offset": offset, "limit": limit,
            "truncated": offset + limit < len(matching)}, include and bool(page)


def get_transactions(data, args):
    found = [data.txns[i] for i in args["txn_ids"] if i in data.txns]
    missing = sorted(i for i in args["txn_ids"] if i not in data.txns)
    found.sort(key=lambda r: (r["t"], r["txn_id"]))
    include = args["include_memos"]
    return {"rows": [_public_row(data, r, include) for r in found],
            "missing": missing}, include and bool(found)


def check_transaction_ids(data, args):
    existing = sorted(i for i in args["txn_ids"] if i in data.txns)
    missing = sorted(i for i in args["txn_ids"] if i not in data.txns)
    return {"existing": existing, "missing": missing}, False


# ---- indicator tools --------------------------------------------------------

def structuring_indicators(data, args):
    rows = _account_rows(data, args["account_id"])
    band = [r for r in rows if r["direction"] == "in" and r["channel"] == "cash"
            and BAND_LO <= r["amount_cents"] <= BAND_HI]
    best, first, end, start = _best_window(band, 7 * DAY)
    ids, cut = _capped(band[first:end])
    return {"band_cents": {"lo": BAND_LO, "hi": BAND_HI}, "window_days": 7,
            "band_deposit_count": len(band), "max_band_deposits_7d": best,
            "window_start": _iso_or_none(start),
            "window_end": _iso_or_none(None if start is None else start + 7 * DAY),
            "window_txn_ids": ids, "window_txn_ids_truncated": cut}, False


def flow_concentration(data, args):
    rows = _account_rows(data, args["account_id"])

    def considered(direction):
        return [r for r in rows if r["direction"] == direction
                and r["channel"] in FAN_CHANNELS and _key(r) is not None]

    in_rows, out_rows = considered("in"), considered("out")
    in_best, in_first, in_end, in_start = _best_window(in_rows, 72 * HOUR, _key)
    out_best, out_first, out_end, out_start = _best_window(out_rows, 72 * HOUR, _key)
    in_ids, in_cut = _capped(in_rows[in_first:in_end])
    out_ids, out_cut = _capped(out_rows[out_first:out_end])
    return {"window_hours": 72,
            "max_distinct_originators_72h": in_best,
            "originator_window_start": _iso_or_none(in_start),
            "originator_txn_ids": in_ids, "originator_txn_ids_truncated": in_cut,
            "max_distinct_recipients_72h": out_best,
            "recipient_window_start": _iso_or_none(out_start),
            "recipient_txn_ids": out_ids, "recipient_txn_ids_truncated": out_cut}, False


def rapid_movement(data, args):
    rows = _account_rows(data, args["account_id"])
    outs = [r for r in rows if r["direction"] == "out"]
    out_times = [r["t"] for r in outs]
    prefix = [0]
    for r in outs:
        prefix.append(prefix[-1] + r["amount_cents"])
    inflows, listed_candidates, qualifying = [], 0, []
    for row in rows:
        if row["direction"] != "in" or row["amount_cents"] < RAPID_MIN_IN:
            continue
        lo = bisect.bisect_left(out_times, row["t"])
        hi = bisect.bisect_left(out_times, row["t"] + DAY)
        out_sum = prefix[hi] - prefix[lo]
        qualifies = out_sum * 10 >= row["amount_cents"] * 9
        ratio = out_sum * 100 // row["amount_cents"]
        if qualifies:
            qualifying.append(row)
        if ratio >= 50:
            listed_candidates += 1
            if len(inflows) < 20:
                inflows.append({"in_txn_id": row["txn_id"], "in_ts": row["ts"],
                                "in_cents": row["amount_cents"], "out_cents_24h": out_sum,
                                "out_ratio_pct": ratio, "qualifies": qualifies,
                                "out_txn_ids": [r["txn_id"] for r in outs[lo:min(hi, lo + ID_CAP)]],
                                "out_txn_ids_truncated": hi - lo > ID_CAP})
    best, first, end, _ = _best_window(qualifying, 14 * DAY)
    ids, cut = _capped(qualifying[first:end])
    return {"min_inflow_cents": RAPID_MIN_IN, "out_window_hours": 24,
            "inflows": inflows, "inflows_truncated": listed_candidates > 20,
            "qualifying_in_rows_14d": best, "qualifying_txn_ids": ids,
            "qualifying_txn_ids_truncated": cut}, False


def find_cycles(data, args):
    account_id = args["account_id"]
    _account_rows(data, account_id)
    mine = data.cycles.get(account_id, [])
    return {"count": len(mine),
            "cycles": [{"accounts": accounts, "leg_txn_ids": list(ids), "span_hours": hours}
                       for accounts, ids, hours in mine[:5]],
            "cycles_truncated": len(mine) > 5}, False


def new_account_cashout(data, args):
    rows = _account_rows(data, args["account_id"])
    ins = [r for r in rows if r["direction"] == "in"]
    if not ins:
        return {"first_inflow_ts": None, "account_age_days_at_first_inflow": None,
                "window_distinct_originators": 0, "window_inflow_cents": 0,
                "last_window_inflow_ts": None, "cashout_cents_48h": 0,
                "cashout_pct_of_inflow": None, "window_txn_ids": [],
                "window_txn_ids_truncated": False, "cashout_txn_ids": [],
                "cashout_txn_ids_truncated": False}, False
    first = ins[0]["t"]
    window = [r for r in ins if r["t"] < first + 72 * HOUR]
    inflow = sum(r["amount_cents"] for r in window)
    last = window[-1]["t"]
    cashout = [r for r in rows if r["direction"] == "out" and r["channel"] in CASHOUT_CHANNELS
               and last <= r["t"] < last + 48 * HOUR]
    cashout_sum = sum(r["amount_cents"] for r in cashout)
    first_day = datetime.datetime.fromtimestamp(first, datetime.timezone.utc).date()
    opened = datetime.date.fromisoformat(data.accounts[args["account_id"]]["opened_on"])
    window_ids, window_cut = _capped(window)
    cashout_ids, cashout_cut = _capped(cashout)
    return {"first_inflow_ts": _iso(first),
            "account_age_days_at_first_inflow": (first_day - opened).days,
            "window_distinct_originators": len({_key(r) for r in window if _key(r) is not None}),
            "window_inflow_cents": inflow, "last_window_inflow_ts": _iso(last),
            "cashout_cents_48h": cashout_sum, "cashout_pct_of_inflow": cashout_sum * 100 // inflow,
            "window_txn_ids": window_ids, "window_txn_ids_truncated": window_cut,
            "cashout_txn_ids": cashout_ids, "cashout_txn_ids_truncated": cashout_cut}, False


def screen_counterparties(data, args):
    rows = _account_rows(data, args["account_id"])
    by_counterparty = {}
    for row in rows:
        if row["counterparty_id"] is not None:
            by_counterparty.setdefault(row["counterparty_id"], []).append(row)
    exact, similar = [], []
    for cp_id in sorted(by_counterparty):
        name = data.counterparties[cp_id]["display_name"]
        ids, cut = _capped(by_counterparty[cp_id])
        exact_entries, similar_entries = data.screening[cp_id]

        def item(entry_id):
            return {"entry_id": entry_id, "counterparty_id": cp_id, "counterparty_name": name,
                    "txn_ids": list(ids), "txn_ids_truncated": cut}

        exact.extend(item(entry_id) for entry_id in exact_entries)
        for entry_id, distance in similar_entries:
            entry = item(entry_id)
            entry["distance"] = distance
            similar.append(entry)
    key = lambda entry: (entry["entry_id"], entry["counterparty_id"])
    holder_exact, holder_similar = data.holder_screening[data.accounts[args["account_id"]]["customer_id"]]
    return {"counterparties_screened": len(by_counterparty),
            "exact_match_present": bool(exact) or bool(holder_exact),
            "exact_matches": sorted(exact, key=key),
            "similar_matches": sorted(similar, key=key),
            "account_holder_exact_matches": sorted(holder_exact),
            "account_holder_similar_matches": [{"entry_id": entry_id, "distance": distance}
                                               for entry_id, distance in sorted(holder_similar)]}, False


def dollar_leg(data, args):
    alert = data.alerts.get(args["alert_id"])
    if alert is None:
        raise ToolError("not_found", "alert not found")
    distinct = list(dict.fromkeys(alert["txn_ids"]))
    found = [data.txns[i] for i in distinct if i in data.txns]
    missing = [i for i in distinct if i not in data.txns]
    aggregate = sum(r["amount_cents"] for r in found)
    met = aggregate >= DOLLAR_LEG_THRESHOLD
    return {"aggregate_cents": aggregate, "txn_count": len(found),
            "threshold_cents": DOLLAR_LEG_THRESHOLD, "dollar_leg_met": met,
            "label": "dollar_leg_met" if met else "dollar_leg_not_met",
            "review_items": ["suspicion_criteria_for_human"],
            "missing_txn_ids": missing}, False


# ---- clock tool -------------------------------------------------------------

def filing_clock(data, args):
    detected = args["detection_date"]
    try:
        day_30 = detected + datetime.timedelta(days=30)
        day_60 = detected + datetime.timedelta(days=60)
    except OverflowError:
        raise ToolError("invalid_argument", "date is too late to add the clock days")
    suspect = args["suspect_identified"]
    return {"detection_date": detected.isoformat(), "suspect_identified": suspect,
            "day_30_deadline": day_30.isoformat(), "day_60_deadline": day_60.isoformat(),
            "applicable_deadline": (day_30 if suspect else day_60).isoformat(),
            "notes": ["detection_date_is_analyst_entered",
                      "ongoing_activity_requires_immediate_phone_notice"]}, False


TOOLS = {
    "get_alert": get_alert,
    "get_account_profile": get_account_profile,
    "list_transactions": list_transactions,
    "get_transactions": get_transactions,
    "check_transaction_ids": check_transaction_ids,
    "structuring_indicators": structuring_indicators,
    "flow_concentration": flow_concentration,
    "rapid_movement": rapid_movement,
    "find_cycles": find_cycles,
    "new_account_cashout": new_account_cashout,
    "screen_counterparties": screen_counterparties,
    "dollar_leg": dollar_leg,
    "filing_clock": filing_clock,
}
