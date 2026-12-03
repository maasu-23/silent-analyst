"""The hook against hook events recorded from a real deployed harness (account redacted)."""

import datetime
import json
import os
import re
import shutil
import tempfile
import unittest
import zipfile

from evidence_tools.data import Data
from infra import hook_lambda, package
from tests.test_infra import FakeSessions

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "hook_events.json")
TODAY = datetime.date(2026, 11, 26)


class TestRecordedEvents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FIXTURES, encoding="utf-8") as handle:
            cls.events = json.load(handle)
        cls.tmp = tempfile.mkdtemp(prefix="hook-fixture-")
        zipfile.ZipFile(package.build(os.path.join(cls.tmp, "p.zip"))[0]).extractall(os.path.join(cls.tmp, "x"))
        cls.data = Data(os.path.join(cls.tmp, "x", "data", "agent"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def sessions(self):
        session = self.events["before_save_memo"]["sessionId"]
        return FakeSessions({session: {"session_id": session, "detection_date": "2026-10-31",
                                       "suspect_identified": False, "tainted": False}})

    def test_events_carry_the_documented_fields(self):
        for name, event in self.events.items():
            self.assertIn(event["event"], ("before_tool_call", "after_tool_call"), name)
            self.assertIn("-silent-analyst", event["sessionId"], name)
            ids = set(re.findall(r"(?<!\d)\d{12}(?!\d)", json.dumps(event)))
            self.assertLessEqual(ids, {"000000000000"}, name)  # only the redaction placeholder may appear

    def test_real_before_events_are_allowed(self):
        for name in ("before_get_alert", "before_save_memo"):
            decision = hook_lambda.decide(self.events[name], self.data, self.sessions(), TODAY)
            self.assertEqual(decision["decision"], "allow", (name, decision))

    def test_real_after_events_are_untainted(self):
        for name in ("after_get_alert", "after_save_memo"):
            sessions = self.sessions()
            decision = hook_lambda.decide(self.events[name], self.data, sessions, TODAY)
            self.assertEqual(decision, {"decision": "allow", "reason": "untainted result"}, name)

    def test_real_denial_result_does_not_taint_the_session(self):
        event = self.events["after_denied_call"]
        session = event["sessionId"]
        sessions = FakeSessions({session: {"session_id": session, "detection_date": "2026-10-31",
                                           "suspect_identified": False, "tainted": False}})
        self.assertEqual(event["context"]["toolResult"]["status"], "error")
        decision = hook_lambda.decide(event, self.data, sessions, TODAY)
        self.assertEqual(decision, {"decision": "allow", "reason": "untainted result"})
        self.assertFalse(sessions.records[event["sessionId"]]["tainted"])

    def test_recorded_memo_is_denied_when_the_operator_entry_differs(self):
        event = self.events["before_save_memo"]
        session = event["sessionId"]
        sessions = FakeSessions({session: {"session_id": session, "detection_date": "2026-10-01",
                                           "suspect_identified": False, "tainted": False}})
        self.assertEqual(hook_lambda.decide(event, self.data, sessions, TODAY)["decision"], "deny")


if __name__ == "__main__":
    unittest.main()
