"""Independent oracles for the planted typologies.

Each oracle recomputes its hits from the emitted ``agent/`` records only. This
module must not import the generator or any planting code. Windows are
half-open ``[t, t + W)`` on UTC timestamps, and all arithmetic is integer.
"""

import bisect
import calendar
import datetime
import time

HOUR = 3600
DAY = 86400

BAND_LO = 900000
BAND_HI = 999999
STRUCTURING_MIN = 4
STRUCTURING_WINDOW = 7 * DAY

FAN_MIN = 6
FAN_WINDOW = 72 * HOUR
FAN_CHANNELS = ("wire", "ach", "internal")

RAPID_MIN_IN = 100000
RAPID_OUT_WINDOW = 24 * HOUR
RAPID_COUNT = 3
RAPID_SPAN = 14 * DAY

CYCLE_MIN_AMOUNT = 100000
CYCLE_SPAN = 120 * HOUR

MULE_MAX_AGE_DAYS = 30
MULE_MIN_ORIGINATORS = 5
MULE_IN_WINDOW = 72 * HOUR
MULE_OUT_WINDOW = 48 * HOUR
MULE_CASHOUT_CHANNELS = ("atm", "cash")

TYPOLOGIES = (
    "structuring",
    "fan_in",
    "fan_out",
    "rapid_movement",
    "cycle",
    "mule_like",
    "sanctions_hit",
)


def parse_ts(value):
    return calendar.timegm(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ"))


def _group_by_account(transactions):
    by_account = {}
    for rec in transactions:
        by_account.setdefault(rec["account_id"], []).append(
            (parse_ts(rec["ts"]), rec["txn_id"], rec)
        )
    for rows in by_account.values():
        rows.sort(key=lambda row: (row[0], row[1]))
    return by_account


def _max_in_window(times, window):
    best = 0
    for i, t in enumerate(times):
        j = bisect.bisect_left(times, t + window, i)
        best = max(best, j - i)
    return best


def _max_distinct_in_window(times, keys, window):
    best = 0
    for i, t in enumerate(times):
        j = bisect.bisect_left(times, t + window, i)
        best = max(best, len(set(keys[i:j])))
    return best


def _key(rec):
    return rec["counterparty_id"] or rec["counterparty_account_id"]


def _structuring(by_account):
    hits = {}
    for account, rows in by_account.items():
        times = [
            t
            for t, _, rec in rows
            if rec["direction"] == "in"
            and rec["channel"] == "cash"
            and BAND_LO <= rec["amount_cents"] <= BAND_HI
        ]
        best = _max_in_window(times, STRUCTURING_WINDOW)
        if best >= STRUCTURING_MIN:
            hits[account] = {"max_band_deposits_7d": best}
    return hits


def _fan(by_account, direction, value_name):
    hits = {}
    for account, rows in by_account.items():
        times, keys = [], []
        for t, _, rec in rows:
            if rec["direction"] != direction or rec["channel"] not in FAN_CHANNELS:
                continue
            key = _key(rec)
            if key is None:
                continue
            times.append(t)
            keys.append(key)
        best = _max_distinct_in_window(times, keys, FAN_WINDOW)
        if best >= FAN_MIN:
            hits[account] = {value_name: best}
    return hits


def _rapid_movement(by_account):
    hits = {}
    for account, rows in by_account.items():
        outs = [(t, rec["amount_cents"]) for t, _, rec in rows if rec["direction"] == "out"]
        qualifying = []
        for t, _, rec in rows:
            if rec["direction"] != "in" or rec["amount_cents"] < RAPID_MIN_IN:
                continue
            out_sum = sum(a for ot, a in outs if t <= ot < t + RAPID_OUT_WINDOW)
            if out_sum * 10 >= rec["amount_cents"] * 9:
                qualifying.append(t)
        best = _max_in_window(qualifying, RAPID_SPAN)
        if best >= RAPID_COUNT:
            hits[account] = {"qualifying_in_rows_14d": best}
    return hits


def _cycle(transactions):
    edges = {}
    for rec in transactions:
        if (
            rec["direction"] == "out"
            and rec["channel"] == "internal"
            and rec["amount_cents"] >= CYCLE_MIN_AMOUNT
            and rec["counterparty_account_id"] is not None
        ):
            edges.setdefault(rec["account_id"], []).append(
                (rec["counterparty_account_id"], parse_ts(rec["ts"]))
            )
    hits = {}
    for a in sorted(edges):
        for b, t1 in edges[a]:
            if b == a:
                continue
            for c, t2 in edges.get(b, []):
                if c == a or c == b:
                    continue
                for d, t3 in edges.get(c, []):
                    if d != a:
                        continue
                    if max(t1, t2, t3) - min(t1, t2, t3) < CYCLE_SPAN:
                        members = sorted([a, b, c])
                        for member in members:
                            hits[member] = {"cycle_accounts": members}
    return hits


def _mule_like(by_account, accounts):
    opened = {rec["account_id"]: rec["opened_on"] for rec in accounts}
    hits = {}
    for account, rows in by_account.items():
        ins = [(t, rec) for t, _, rec in rows if rec["direction"] == "in"]
        if not ins:
            continue
        first_t = ins[0][0]
        first_day = datetime.datetime.fromtimestamp(first_t, datetime.timezone.utc).date()
        age = (first_day - datetime.date.fromisoformat(opened[account])).days
        if age >= MULE_MAX_AGE_DAYS:
            continue
        window = [(t, rec) for t, rec in ins if t < first_t + MULE_IN_WINDOW]
        originators = {_key(rec) for _, rec in window if _key(rec) is not None}
        if len(originators) < MULE_MIN_ORIGINATORS:
            continue
        inflow = sum(rec["amount_cents"] for _, rec in window)
        last_t = window[-1][0]
        outflow = sum(
            rec["amount_cents"]
            for t, _, rec in rows
            if rec["direction"] == "out"
            and rec["channel"] in MULE_CASHOUT_CHANNELS
            and last_t <= t < last_t + MULE_OUT_WINDOW
        )
        if outflow * 10 >= inflow * 8:
            hits[account] = {
                "distinct_originators": len(originators),
                "cashout_pct_of_inflow": outflow * 100 // inflow,
            }
    return hits


def _sanctions_hit(transactions, counterparties, sanctions):
    entry_by_name = {rec["name"]: rec["entry_id"] for rec in sanctions}
    sanctioned = {
        rec["counterparty_id"]: entry_by_name[rec["display_name"]]
        for rec in counterparties
        if rec["display_name"] in entry_by_name
    }
    hits = {}
    for rec in transactions:
        entry = sanctioned.get(rec["counterparty_id"])
        if entry is not None:
            hits[rec["account_id"]] = {"matched_entry_id": entry}
    return hits


def run_all(accounts, transactions, counterparties, sanctions):
    """Return {typology: {account_id: oracle_values}} computed ledger-wide."""
    by_account = _group_by_account(transactions)
    return {
        "structuring": _structuring(by_account),
        "fan_in": _fan(by_account, "in", "max_distinct_originators_72h"),
        "fan_out": _fan(by_account, "out", "max_distinct_recipients_72h"),
        "rapid_movement": _rapid_movement(by_account),
        "cycle": _cycle(transactions),
        "mule_like": _mule_like(by_account, accounts),
        "sanctions_hit": _sanctions_hit(transactions, counterparties, sanctions),
    }
