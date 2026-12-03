"""Strict loader and indexes for the agent-readable ledger.

The loader accepts a directory holding exactly the six agent files and nothing
else, so a directory with any other content is refused outright.
"""

import calendar
import datetime
import json
import os
import re

from . import derived

FILES = ("customers", "accounts", "transactions", "counterparties", "sanctions_list", "alerts")

PRIMARY = {
    "customers": "customer_id",
    "accounts": "account_id",
    "transactions": "txn_id",
    "counterparties": "counterparty_id",
    "sanctions_list": "entry_id",
    "alerts": "alert_id",
}

_STR = (str,)
_NULLABLE_STR = (str, type(None))
FIELDS = {
    "customers": {"customer_id": _STR, "display_name": _STR, "kind": _STR, "opened_on": _STR},
    "accounts": {"account_id": _STR, "customer_id": _STR, "opened_on": _STR,
                 "account_kind": _STR},
    "transactions": {"txn_id": _STR, "ts": _STR, "account_id": _STR, "direction": _STR,
                     "channel": _STR, "amount_cents": (int,),
                     "counterparty_id": _NULLABLE_STR, "counterparty_account_id": _NULLABLE_STR,
                     "transfer_id": _NULLABLE_STR, "memo": _STR},
    "counterparties": {"counterparty_id": _STR, "display_name": _STR, "kind": _STR},
    "sanctions_list": {"entry_id": _STR, "name": _STR},
    "alerts": {"alert_id": _STR, "account_id": _STR, "created_at": _STR, "rule_fired": _STR,
               "txn_ids": (list,)},
}

DIRECTIONS = ("in", "out")
CHANNELS = ("cash", "wire", "ach", "card", "atm", "internal")

TS_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class EvidenceDataError(Exception):
    pass


def parse_timestamp(value):
    """Epoch seconds for YYYY-MM-DDTHH:MM:SSZ, or ValueError."""
    if not TS_RE.fullmatch(value):
        raise ValueError("bad timestamp")
    stamp = datetime.datetime(int(value[0:4]), int(value[5:7]), int(value[8:10]),
                              int(value[11:13]), int(value[14:16]), int(value[17:19]))
    return calendar.timegm(stamp.timetuple())


def parse_date(value):
    """datetime.date for YYYY-MM-DD, or ValueError."""
    if not DATE_RE.fullmatch(value):
        raise ValueError("bad date")
    return datetime.date(int(value[0:4]), int(value[5:7]), int(value[8:10]))


def _read_records(directory, name):
    path = os.path.join(directory, name + ".jsonl")
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        raise EvidenceDataError("cannot read %s.jsonl" % name)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    records = []
    fields = FIELDS[name]
    for number, line in enumerate(lines, start=1):
        try:
            record = json.loads(line)
        except ValueError:
            raise EvidenceDataError("%s.jsonl line %d is not valid JSON" % (name, number))
        if not isinstance(record, dict):
            raise EvidenceDataError("%s.jsonl line %d is not an object" % (name, number))
        for field, kinds in fields.items():
            if field not in record:
                raise EvidenceDataError("%s.jsonl line %d lacks a field" % (name, number))
            value = record[field]
            if type(value) not in kinds:
                raise EvidenceDataError("%s.jsonl line %d has a wrongly typed field" % (name, number))
        records.append(record)
    return records


def _check_records(name, records):
    primary = PRIMARY[name]
    seen = set()
    for record in records:
        if record[primary] in seen:
            raise EvidenceDataError("%s.jsonl has a duplicate identifier" % name)
        seen.add(record[primary])
    try:
        if name == "customers" or name == "accounts":
            for record in records:
                parse_date(record["opened_on"])
        elif name == "transactions":
            for record in records:
                if record["amount_cents"] <= 0:
                    raise ValueError("amount")
                if record["direction"] not in DIRECTIONS or record["channel"] not in CHANNELS:
                    raise ValueError("vocabulary")
                parse_timestamp(record["ts"])
        elif name == "alerts":
            for record in records:
                parse_timestamp(record["created_at"])
                if any(type(i) is not str for i in record["txn_ids"]):
                    raise ValueError("txn_ids")
    except ValueError:
        raise EvidenceDataError("%s.jsonl holds an invalid value" % name)


class Data:
    def __init__(self, directory):
        if not isinstance(directory, (str, os.PathLike)):
            raise EvidenceDataError("path must be a string or path")
        directory = os.fspath(directory)
        if not os.path.isdir(directory):
            raise EvidenceDataError("path is not a directory")
        expected = {name + ".jsonl" for name in FILES}
        if set(os.listdir(directory)) != expected:
            raise EvidenceDataError("directory must hold exactly the six agent files")
        loaded = {}
        for name in FILES:
            records = _read_records(directory, name)
            _check_records(name, records)
            loaded[name] = records

        self.customers = {r["customer_id"]: r for r in loaded["customers"]}
        self.accounts = {r["account_id"]: r for r in loaded["accounts"]}
        self.counterparties = {r["counterparty_id"]: r for r in loaded["counterparties"]}
        self.alerts = {r["alert_id"]: r for r in loaded["alerts"]}
        self.sanctions = sorted(loaded["sanctions_list"], key=lambda r: r["entry_id"])

        for account in self.accounts.values():
            if account["customer_id"] not in self.customers:
                raise EvidenceDataError("an account references an unknown customer")
        for alert in self.alerts.values():
            if alert["account_id"] not in self.accounts:
                raise EvidenceDataError("an alert references an unknown account")

        self.txns = {}
        self.transfer_rows = {}
        self.rows_by_account = {account_id: [] for account_id in self.accounts}
        for record in loaded["transactions"]:
            if record["account_id"] not in self.accounts:
                raise EvidenceDataError("a transaction references an unknown account")
            cp = record["counterparty_id"]
            if cp is not None and cp not in self.counterparties:
                raise EvidenceDataError("a transaction references an unknown counterparty")
            cp_acct = record["counterparty_account_id"]
            if cp_acct is not None and cp_acct not in self.accounts:
                raise EvidenceDataError("a transaction references an unknown account")
            row = dict(record)
            row["t"] = parse_timestamp(record["ts"])
            self.txns[row["txn_id"]] = row
            self.rows_by_account[row["account_id"]].append(row)
            if row["transfer_id"] is not None:
                self.transfer_rows.setdefault(row["transfer_id"], []).append(row)
        for rows in self.rows_by_account.values():
            rows.sort(key=lambda r: (r["t"], r["txn_id"]))
        self.cycles = derived.compute_cycles(self)
        self.screening = derived.compute_screening(self)
        self.holder_screening = derived.compute_holder_screening(self)

    def counterparty_name(self, counterparty_id):
        if counterparty_id is None:
            return None
        return self.counterparties[counterparty_id]["display_name"]
