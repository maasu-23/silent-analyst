"""Tables computed once when the data is loaded: cycles and sanctions comparisons.

This module is a leaf: it imports nothing from the rest of the package and
works on any object with ``rows_by_account``, ``counterparties``, ``customers`` and
``sanctions``, where each account's rows are already sorted.
"""

import unicodedata

HOUR = 3600
CYCLE_MIN_AMOUNT = 100000
CYCLE_SPAN = 120 * HOUR


def normalize_name(text):
    """The form two names are compared in: NFKC, case folded, NFKC again, format characters removed,
    runs of whitespace collapsed to one space and the ends stripped."""
    step = unicodedata.normalize("NFKC", text)
    step = unicodedata.normalize("NFKC", step.casefold())
    step = "".join(ch for ch in step if unicodedata.category(ch) != "Cf")
    return " ".join(step.split())


def osa_distance(a, b):
    """Optimal string alignment distance (adjacent transposition costs 1)."""
    la, lb = len(a), len(b)
    d = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        d[i][0] = i
    for j in range(lb + 1):
        d[0][j] = j
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[la][lb]


def compute_cycles(data):
    """All three-account internal-transfer cycles, grouped by member account."""
    edges = []
    for rows in data.rows_by_account.values():
        for r in rows:
            if (r["direction"] == "out" and r["channel"] == "internal"
                    and r["amount_cents"] >= CYCLE_MIN_AMOUNT
                    and r["counterparty_account_id"] is not None):
                edges.append(r)
    by_source = {}
    for r in edges:
        by_source.setdefault(r["account_id"], []).append(r)
    found = {}
    for e1 in edges:
        a, b = e1["account_id"], e1["counterparty_account_id"]
        if a == b:
            continue
        for e2 in by_source.get(b, []):
            c = e2["counterparty_account_id"]
            if c == a or c == b:
                continue
            for e3 in by_source.get(c, []):
                if e3["counterparty_account_id"] != a:
                    continue
                legs = [e1, e2, e3]
                span = max(x["t"] for x in legs) - min(x["t"] for x in legs)
                if span >= CYCLE_SPAN:
                    continue
                start = min(range(3), key=lambda k: legs[k]["account_id"])
                legs = legs[start:] + legs[:start]
                ids = tuple(x["txn_id"] for x in legs)
                found[ids] = (sorted([a, b, c]), span // HOUR)
    by_member = {}
    for ids, (accounts, hours) in found.items():
        for member in accounts:
            by_member.setdefault(member, []).append((accounts, ids, hours))
    for items in by_member.values():
        items.sort(key=lambda item: (item[0], item[1]))
    return by_member


def _screen_name(name, sanctions_normalized):
    """(exact entry IDs, [(entry ID, distance)]) for one name. Exact means equal after normalization."""
    folded = normalize_name(name)
    exact, similar = [], []
    for entry_id, entry_folded in sanctions_normalized:
        if folded == entry_folded:
            exact.append(entry_id)
        elif abs(len(folded) - len(entry_folded)) <= 2:
            distance = osa_distance(folded, entry_folded)
            if distance <= 2:
                similar.append((entry_id, distance))
    return exact, similar


def _normalized_sanctions(data):
    return [(entry["entry_id"], normalize_name(entry["name"])) for entry in data.sanctions]


def compute_screening(data):
    """Compare every counterparty name with every sanctions entry once."""
    entries = _normalized_sanctions(data)
    return {cp_id: _screen_name(record["display_name"], entries)
            for cp_id, record in data.counterparties.items()}


def compute_holder_screening(data):
    """The same comparison for every account holder's own name, by customer ID."""
    entries = _normalized_sanctions(data)
    return {customer_id: _screen_name(record["display_name"], entries)
            for customer_id, record in data.customers.items()}
