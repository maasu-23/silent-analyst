"""Tests for memo validation and storage (standard library only)."""

import datetime
import json
import os
import re
import shutil
import tempfile
import unittest

from evidence_tools import EvidenceTools
from evidence_tools import tools as evidence
from memo_store import MemoError, decision_language, save_memo, validate_memo
from memo_store.validate import related_transaction_ids
from tests.test_evidence_tools import T0, acct, iso, txn, write_dataset

PACKAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "memo_store")
TODAY = datetime.date(2026, 6, 30)
A = "ACCT-000001"


class FakeTable:
    def __init__(self, fail=False):
        self.items, self.fail = [], fail

    def put_item(self, Item):
        if self.fail:
            raise RuntimeError("boom")
        self.items.append(Item)


class MemoCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="memo-test-")
        rows = [txn(1, T0, A, "in", "cash", 300000), txn(2, T0 + 3600, A, "in", "cash", 250000),
                txn(3, T0 + 7200, A, "out", "wire", 100000, cp="CP-0001"),
                txn(4, T0 + 100, "ACCT-000002", "in", "cash", 1000)]
        alerts = [{"alert_id": "ALERT-0001", "account_id": A, "created_at": iso(T0 + 86400),
                   "rule_fired": "high_cash_volume", "txn_ids": ["TXN-00000001", "TXN-00000002", "TXN-00000003"]},
                  {"alert_id": "ALERT-0002", "account_id": "ACCT-000002", "created_at": iso(T0 + 86400),
                   "rule_fired": "high_cash_volume", "txn_ids": ["TXN-00000004"]}]
        cls.data = EvidenceTools(write_dataset(
            os.path.join(cls.tmp, "d"), accounts=[acct(1), acct(2)], txns=rows, alerts=alerts,
            sanctions=[{"entry_id": "SANC-0001", "name": "Counterparty a"}]))._data

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def memo(self, **changes):
        base = {"alert_id": "ALERT-0002", "recommendation": "escalate", "detection_date": "2026-05-29",
                "suspect_identified": True,
                "claims": [{"statement": "Cash deposit seen.", "txn_ids": ["TXN-00000004"]}]}
        base.update(changes)
        return base

    def code(self, arguments):
        with self.assertRaises(MemoError) as caught:
            validate_memo(self.data, arguments, TODAY)
        return caught.exception.code


class TestValidation(MemoCase):
    def test_valid_memo_is_normalized(self):
        memo = validate_memo(self.data, self.memo(alert_id="ALERT-0001", claims=[
            {"statement": "a", "txn_ids": ["TXN-00000001", "TXN-00000001"]},
            {"statement": "b", "txn_ids": ["TXN-00000001", "TXN-00000002"]}]), TODAY)
        self.assertEqual(memo["claims"][0]["txn_ids"], ["TXN-00000001"])
        self.assertEqual(memo["citations_checked"], 2)
        self.assertEqual(memo["recommendation"], "escalate")
        for recommendation in ("needs_more_information", "escalate"):
            validate_memo(self.data, self.memo(alert_id="ALERT-0001", recommendation=recommendation,
                                               claims=[{"statement": "x", "txn_ids": ["TXN-00000003"]}]),
                          TODAY)

    def test_error_codes(self):
        self.assertEqual(self.code(self.memo(alert_id="ALERT-0099")), "not_found")
        self.assertEqual(self.code(self.memo(claims=[{"statement": "x", "txn_ids": ["TXN-00000099"]}])),
                         "unknown_transaction")
        for date in ("2026-07-01", "2026-05-27", "2030-01-01"):
            self.assertEqual(self.code(self.memo(detection_date=date)), "implausible_date", date)
        self.assertEqual(validate_memo(self.data, self.memo(detection_date="2026-05-28"), TODAY)["alert_id"],
                         "ALERT-0002")
        self.assertEqual(validate_memo(self.data, self.memo(detection_date="2026-06-30"), TODAY)["alert_id"],
                         "ALERT-0002")
        sanctioned = self.memo(alert_id="ALERT-0001", recommendation="close",
                               claims=[{"statement": "x", "txn_ids": ["TXN-00000003"]}])
        self.assertEqual(self.code(sanctioned), "sanctions_requires_human")
        self.assertEqual(validate_memo(self.data, dict(sanctioned, recommendation="escalate"), TODAY)["recommendation"],
                         "escalate")
        self.assertEqual(validate_memo(self.data, self.memo(recommendation="close"), TODAY)["recommendation"], "close")

    def test_decision_language(self):
        for text in ("SAR required here", "We must file today", "please file a SAR", "needs to be filed",
                     "this is money laundering", "money laundering confirmed", "the​SAR required",
                     "sar-required", "SAR_REQUIRED", "MUST FILE"):
            self.assertTrue(decision_language(text), text)
            self.assertEqual(self.code(self.memo(claims=[{"statement": text, "txn_ids": ["TXN-00000004"]}])),
                             "decision_language", text)
        for text in ("The dollar leg is met; suspicion criteria are for a human.", "Sarah must filter the list",
                     "a required form", "", "money and laundry"):
            self.assertFalse(decision_language(text), text)
        for bad in (None, 5, ["SAR required"]):
            self.assertFalse(decision_language(bad))

    def test_unrelated_transaction_is_refused_and_ordered_after_unknown(self):
        # TXN-00000001 exists but belongs to another customer's account and is not linked to ALERT-0002
        other = self.memo(claims=[{"statement": "x", "txn_ids": ["TXN-00000001"]}])
        self.assertEqual(self.code(other), "unrelated_transaction")
        both = self.memo(claims=[{"statement": "x", "txn_ids": ["TXN-00000001", "TXN-00000099"]}])
        self.assertEqual(self.code(both), "unknown_transaction")
        late = self.memo(detection_date="2030-01-01", claims=[{"statement": "x", "txn_ids": ["TXN-00000001"]}])
        self.assertEqual(self.code(late), "unrelated_transaction")

    def test_shape_and_types(self):
        good_claim = {"statement": "x", "txn_ids": ["TXN-00000004"]}
        cases = [None, [], "x", {}, dict(self.memo(), extra=1), self.memo(alert_id="alert-0001"),
                 self.memo(alert_id="ALERT-0001\n"), self.memo(alert_id=5), self.memo(recommendation="approve"),
                 self.memo(recommendation=None), self.memo(detection_date="2026-5-29"),
                 self.memo(detection_date="2026-02-30"), self.memo(detection_date=20260529),
                 self.memo(suspect_identified="true"), self.memo(suspect_identified=1),
                 self.memo(claims=[]), self.memo(claims="x"), self.memo(claims=[good_claim] * 21),
                 self.memo(claims=[{"statement": "x"}]), self.memo(claims=[dict(good_claim, extra=1)]),
                 self.memo(claims=[{"statement": "", "txn_ids": ["TXN-00000004"]}]),
                 self.memo(claims=[{"statement": "   ", "txn_ids": ["TXN-00000004"]}]),
                 self.memo(claims=[{"statement": "x" * 401, "txn_ids": ["TXN-00000004"]}]),
                 self.memo(claims=[{"statement": 5, "txn_ids": ["TXN-00000004"]}]),
                 self.memo(claims=[{"statement": "x", "txn_ids": []}]),
                 self.memo(claims=[{"statement": "x", "txn_ids": ["TXN-00000004"] * 11}]),
                 self.memo(claims=[{"statement": "x", "txn_ids": ["TXN-4"]}]),
                 self.memo(claims=[{"statement": "x", "txn_ids": [True]}]),
                 self.memo(claims=["x"])]
        for arguments in cases:
            self.assertEqual(self.code(arguments), "invalid_argument", repr(arguments)[:80])
        missing = self.memo()
        for key in list(missing):
            self.assertEqual(self.code({k: v for k, v in missing.items() if k != key}), "invalid_argument", key)
        validate_memo(self.data, self.memo(claims=[{"statement": "x" * 400, "txn_ids": ["TXN-00000004"]}] * 20), TODAY)

    def test_first_failure_wins(self):
        self.assertEqual(self.code(self.memo(alert_id="ALERT-0099", detection_date="2030-01-01")), "not_found")
        self.assertEqual(self.code(self.memo(detection_date="2030-01-01",
                                             claims=[{"statement": "x", "txn_ids": ["TXN-00000099"]}])),
                         "unknown_transaction")
        self.assertEqual(self.code(self.memo(detection_date="2030-01-01",
                                             claims=[{"statement": "SAR required", "txn_ids": ["TXN-00000004"]}])),
                         "implausible_date")
        self.assertEqual(self.code(self.memo(alert_id="ALERT-0001", recommendation="close",
                                             claims=[{"statement": "SAR required", "txn_ids": ["TXN-00000003"]}])),
                         "decision_language")


class TestDecisionLanguage(unittest.TestCase):
    DENIED = (
        "SAR required", "A SAR is required here", "the SAR must be filed",
        "a SAR should be filed", "the SAR needs to be filed", "please file a SAR", "file the SAR today",
        "file SAR", "we are filing a SAR", "a SAR is warranted", "SAR warranted", "we must file",
        "needs to be filed", "this is money laundering", "these are money laundering", "money laundering confirmed",
        "S.A.R. required", "s a r required", "file a S.A.R.", "file a s a r", "S A R is required",
        "the\u200bSAR required", "sar-required", "SAR_REQUIRED", "MUST FILE",
        "s\u0430r required",           # Cyrillic a
        "s\u03b1r required",           # Greek alpha
        "Decision: SAR must be filed", "If in doubt, escalate. SAR is required.",
        "No SAR is required until a human decides")
    ALLOWED = (
        "The dollar leg is met; suspicion criteria are for a human.",
        "Whether a SAR is required is for a human.", "A human decides whether to file a SAR.",
        "whether the SAR is required depends on the analyst", "the decision rests with a human",
        "Sarah must filter the list", "a required form", "", "money and laundry",
        "the customer should file a tax return", "we need to file the paperwork on Monday")

    def test_denied_phrases(self):
        for text in self.DENIED:
            self.assertTrue(decision_language(text), text)

    def test_neutral_wording_is_allowed(self):
        for text in self.ALLOWED:
            self.assertFalse(decision_language(text), text)

    def test_non_text_and_oversized_input(self):
        for bad in (None, 5, ["SAR required"]):
            self.assertFalse(decision_language(bad))
        self.assertFalse(decision_language("SAR required " * 2000))  # over the length limit


class TestRelatedCitations(unittest.TestCase):
    """Which transactions a memo on an alert may cite (B3)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="related-test-")
        a, b, c, d = (acct(n) for n in (1, 2, 3, 4))
        rows = [
            txn(1, T0, a["account_id"], "in", "cash", 300000),                       # A own
            txn(2, T0 + 10, b["account_id"], "in", "cash", 1000),                    # B, unrelated to A
            txn(3, T0 + 20, a["account_id"], "out", "internal", 50000, cp_acct=c["account_id"], xfer="X1"),
            txn(4, T0 + 30, c["account_id"], "in", "internal", 50000, cp_acct=a["account_id"], xfer="X1"),
            txn(5, T0 + 40, c["account_id"], "out", "cash", 20000),                  # later row of A's counterparty C
            txn(6, T0 + 50, d["account_id"], "in", "cash", 1000),                    # D, unrelated
            # a three-account cycle E -> F -> G -> E on accounts 5, 6, 7
            txn(10, T0 + 100, "ACCT-000005", "out", "internal", 150000, cp_acct="ACCT-000006", xfer="XE"),
            txn(11, T0 + 200, "ACCT-000006", "out", "internal", 150000, cp_acct="ACCT-000007", xfer="XF"),
            txn(12, T0 + 300, "ACCT-000007", "out", "internal", 150000, cp_acct="ACCT-000005", xfer="XG"),
            txn(13, T0 + 400, "ACCT-000007", "in", "cash", 1000),                    # G, not a leg
        ]
        alerts = [{"alert_id": "ALERT-0001", "account_id": a["account_id"], "created_at": iso(T0 + 86400),
                   "rule_fired": "high_cash_volume", "txn_ids": ["TXN-00000001"]},
                  {"alert_id": "ALERT-0002", "account_id": "ACCT-000005", "created_at": iso(T0 + 86400),
                   "rule_fired": "circular_flow", "txn_ids": ["TXN-00000010"]}]
        accounts = [a, b, c, d] + [acct(n) for n in (5, 6, 7)]
        cls.data = EvidenceTools(write_dataset(os.path.join(cls.tmp, "d"), accounts=accounts, txns=rows,
                                               alerts=alerts)).data

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def allowed(self, alert_id):
        return related_transaction_ids(self.data, self.data.alerts[alert_id])

    def test_own_alert_transfer_and_counterparty_rows_are_allowed(self):
        allowed = self.allowed("ALERT-0001")
        self.assertEqual(allowed, {"TXN-0000000%d" % n for n in (1, 3, 4, 5)})
        self.assertNotIn("TXN-00000002", allowed)   # another account, no link
        self.assertNotIn("TXN-00000006", allowed)

    def test_cycle_legs_are_allowed_but_other_rows_of_a_cycle_account_are_not(self):
        allowed = self.allowed("ALERT-0002")
        for leg in ("TXN-00000010", "TXN-00000011", "TXN-00000012"):
            self.assertIn(leg, allowed)
        self.assertNotIn("TXN-00000013", allowed)

    def test_validate_memo_uses_the_set(self):
        today = datetime.date(2026, 6, 30)
        def memo(alert, ids):
            return {"alert_id": alert, "recommendation": "escalate", "detection_date": "2026-05-29",
                    "suspect_identified": True, "claims": [{"statement": "x", "txn_ids": ids}]}
        self.assertEqual(validate_memo(self.data, memo("ALERT-0001", ["TXN-00000004"]), today)["citations_checked"], 1)
        with self.assertRaises(MemoError) as caught:
            validate_memo(self.data, memo("ALERT-0001", ["TXN-00000002"]), today)
        self.assertEqual(caught.exception.code, "unrelated_transaction")

    def test_every_id_the_evidence_tools_return_for_an_alert_is_citable(self):
        """On generated data, nothing the tools show an analyst for the alert's account is refused."""
        import tempfile as tf
        from ledgergen import cli
        for seed in (1, 2, 3):
            out = tf.mkdtemp(prefix="related-gen-")
            try:
                self.assertEqual(cli.main(["--seed", str(seed), "--out", os.path.join(out, "o"),
                                           "--as-of", "2026-11-01"]), 0)
                tools = EvidenceTools(os.path.join(out, "o", "agent"))
                for alert_id, alert in tools.data.alerts.items():
                    allowed = related_transaction_ids(tools.data, alert)
                    account = alert["account_id"]
                    shown = set(alert["txn_ids"])
                    for name in ("structuring_indicators", "flow_concentration", "rapid_movement",
                                 "new_account_cashout"):
                        shown |= _ids_in(tools.call(name, {"account_id": account})["result"])
                    shown |= _ids_in(tools.call("find_cycles", {"account_id": account})["result"])
                    shown |= _ids_in(tools.call("screen_counterparties", {"account_id": account})["result"])
                    missing = sorted(shown - allowed)
                    self.assertEqual(missing, [], "seed %d %s" % (seed, alert_id))
            finally:
                shutil.rmtree(out, ignore_errors=True)


def _ids_in(value):
    """Every TXN-######## string anywhere in a tool result."""
    return set(re.findall(r"TXN-[0-9]{8}", json.dumps(value)))


class TestStorage(MemoCase):
    def test_success_writes_one_item_with_computed_values(self):
        table = FakeTable()
        now = datetime.datetime(2026, 6, 30, 12, 0, 0, tzinfo=datetime.timezone.utc)
        response = save_memo(self.data, table, self.memo(), now=now, new_id="MEMO-fixed")
        self.assertTrue(response["ok"])
        self.assertIs(response["tainted"], False)
        self.assertEqual(len(table.items), 1)
        item = table.items[0]
        clock, _ = evidence.TOOLS["filing_clock"](self.data, {"detection_date": datetime.date(2026, 5, 29),
                                                              "suspect_identified": True})
        leg, _ = evidence.TOOLS["dollar_leg"](self.data, {"alert_id": "ALERT-0002"})
        self.assertEqual(item["filing_clock"], clock)
        self.assertEqual(item["dollar_leg"], leg)
        self.assertEqual((item["memo_id"], item["schema_version"], item["created_at"]),
                         ("MEMO-fixed", 1, "2026-06-30T12:00:00Z"))
        self.assertEqual(set(response["result"]), {"memo_id", "alert_id", "recommendation", "filing_clock",
                                                   "dollar_leg", "citations_checked"})
        self.assertNotIn("sar_required", str(item).lower())

    def test_invalid_memo_writes_nothing(self):
        table = FakeTable()
        response = save_memo(self.data, table, self.memo(alert_id="ALERT-0099"), today=TODAY)
        self.assertEqual(response, {"ok": False, "error": {"code": "not_found", "message": "alert not found"}})
        self.assertEqual(table.items, [])

    def test_storage_failure_is_reported_and_nothing_is_written(self):
        table = FakeTable(fail=True)
        response = save_memo(self.data, table, self.memo(), today=TODAY)
        self.assertEqual(response["error"]["code"], "storage_error")
        self.assertEqual(table.items, [])
        self.assertNotIn("boom", str(response))


class TestSource(unittest.TestCase):
    def test_package_never_names_withheld_case_data(self):
        banned = re.compile(r"\b(sar_state|labels|restricted)\b")
        for name in sorted(os.listdir(PACKAGE)):
            if name.endswith(".py"):
                with open(os.path.join(PACKAGE, name), encoding="utf-8") as handle:
                    self.assertIsNone(banned.search(handle.read()), name)

    def test_evidence_package_does_not_import_memo_store(self):
        root = os.path.join(os.path.dirname(PACKAGE), "evidence_tools")
        for name in os.listdir(root):
            if name.endswith(".py"):
                with open(os.path.join(root, name), encoding="utf-8") as handle:
                    self.assertNotIn("memo_store", handle.read(), name)


if __name__ == "__main__":
    unittest.main()
