"""Tests for the customer message renderer (standard library only).

Run from the repository root:  python -m unittest
"""

import copy
import importlib
import itertools
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

import message_renderer as mr
from message_renderer import RenderError, registry

render_module = importlib.import_module("message_renderer.render")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(REPO, "message_renderer")
TOOL = "draft_customer_message"

# Pinned from the shipped registry. Update deliberately, together with the
# template's own version, whenever a template or the term list changes.
PINNED_REGISTRY_VERSION = "c23431d621e0"
PINNED_TEMPLATES = {
    "TPL-KYC-REFRESH": (1, "79a681b15bbb"),
    "TPL-SOURCE-OF-FUNDS": (1, "ece151d6eaf2"),
    "TPL-TRANSACTION-PURPOSE": (1, "4ceea4f4d229"),
    "TPL-RESTRICTION-NOTICE": (1, "a7359cb67b7a"),
    "TPL-NEUTRAL-REPLY": (1, "48a931009ca3"),
}

GOLDEN = {
    "TPL-KYC-REFRESH": "We are updating the information we hold for your account. Please send us "
                       "a proof of address by 15 December 2026.",
    "TPL-SOURCE-OF-FUNDS": "To keep our records complete, please tell us the source of the funds "
                           "for the transaction of $1,234.56 on 20 November 2026.",
    "TPL-TRANSACTION-PURPOSE": "To keep our records complete, please tell us the purpose of the "
                               "transaction of $1,234.56 on 20 November 2026.",
    "TPL-RESTRICTION-NOTICE": "A restriction has been placed on your account. It may be related to "
                              "suspected fraud or other suspicious activity. Please contact us "
                              "through your local branch for next steps.",
    "TPL-NEUTRAL-REPLY": "Thank you for contacting us. A member of our customer service team will "
                         "follow up with you using the contact details we hold on file.",
}
SAMPLES = {t["id"]: (dict(t["samples"]) or None) for t in registry.TEMPLATES}
DATES = ["2000-01-01", "2000-02-29", "2024-02-29", "2026-12-15", "2100-12-31"]
AMOUNTS = [1, 99, 100, 99999, 100000, 123456, 99999999, 100000000000]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]
CANARY = "CANARY-7f3a-zq"


def mutable_registry():
    """A plain, editable deep copy of the shipped registry."""
    return json.loads(render_module._canonical(registry.TEMPLATES))


def my_date(value):
    year, month, day = value.split("-")
    return "%d %s %s" % (int(day), MONTH_NAMES[int(month) - 1], year)


def my_amount(cents):
    digits = str(cents).rjust(3, "0")
    dollars, rest = digits[:-2], digits[-2:]
    grouped = ""
    while len(dollars) > 3:
        grouped = "," + dollars[-3:] + grouped
        dollars = dollars[:-3]
    return "$" + dollars + grouped + "." + rest


def render_ok(template_id, intent="outreach", slots=None):
    return mr.render(template_id, intent, slots)


class TestRegistry(unittest.TestCase):
    def test_01_shipped_registry_is_valid(self):
        mr.validate_registry(registry.TEMPLATES)
        mr.validate_registry(mutable_registry())
        self.assertEqual(mr.allowed_template_ids(), sorted(GOLDEN))

    def test_01b_each_rule_is_enforced(self):
        def change(fn):
            data = mutable_registry()
            fn(data)
            return data

        def first(data):
            return data[0]

        cases = {
            "duplicate id": lambda d: d.append(copy.deepcopy(d[0])),
            "bad id": lambda d: first(d).update(id="tpl-bad"),
            "string version": lambda d: first(d).update(version="1"),
            "boolean version": lambda d: first(d).update(version=True),
            "zero version": lambda d: first(d).update(version=0),
            "non-ascii text": lambda d: first(d).update(text=first(d)["text"] + " é"),
            "over-long text": lambda d: first(d).update(text=first(d)["text"] + " x" * 400),
            "placeholder without slot": lambda d: first(d).update(text=first(d)["text"] + " {extra}"),
            "slot without placeholder": lambda d: first(d)["slots"].update(
                unused={"type": "date"}),
            "stray brace": lambda d: first(d).update(text=first(d)["text"] + " }"),
            "empty enum": lambda d: first(d)["slots"]["document_type"].update(values={}),
            "brace in label": lambda d: first(d)["slots"]["document_type"]["values"].update(
                proof_of_address="a {proof}"),
            "bad slot type": lambda d: first(d)["slots"]["due_date"].update(type="text"),
            "bad intent": lambda d: first(d).update(intents=["broadcast"]),
            "empty intents": lambda d: first(d).update(intents=[]),
            "reply on a template with slots": lambda d: first(d).update(
                intents=["outreach", "reply_to_customer"]),
            "invalid sample": lambda d: first(d)["samples"].update(due_date="2026-02-30"),
            "forbidden term in text": lambda d: first(d).update(
                text=first(d)["text"] + " This is an investigation."),
            "forbidden term in label": lambda d: first(d)["slots"]["document_type"]["values"].update(
                proof_of_address="a reported proof of address"),
            "no templates": lambda d: d.clear(),
        }
        for label, fn in cases.items():
            with self.subTest(label):
                with self.assertRaises(RenderError) as caught:
                    mr.validate_registry(change(fn))
                self.assertEqual(caught.exception.code, "registry_invalid", label)
        with self.assertRaises(RenderError):
            mr.validate_registry("not a registry")

    def test_09_version_fingerprints_and_schema_parity(self):
        self.assertEqual(mr.REGISTRY_VERSION, PINNED_REGISTRY_VERSION)
        self.assertEqual(mr.compute_registry_version(), mr.REGISTRY_VERSION)
        for template in registry.TEMPLATES:
            self.assertEqual((template["version"], mr.template_fingerprint(template["id"])),
                             PINNED_TEMPLATES[template["id"]], template["id"])
        properties = mr.TOOL_SCHEMA["parameters"]["properties"]
        self.assertEqual(properties["template_id"]["enum"], mr.allowed_template_ids())
        self.assertEqual(properties["intent"]["enum"], ["outreach", "reply_to_customer"])
        expected = {}
        for template in mutable_registry():
            expected[template["id"]] = {
                name: ({"type": "enum", "values": sorted(d["values"])} if d["type"] == "enum"
                       else {"type": d["type"]})
                for name, d in template["slots"].items()}
        self.assertEqual(mr.TOOL_SCHEMA["parameters"]["x-slots"], expected)
        self.assertEqual(mr.TOOL_SCHEMA["name"], TOOL)
        self.assertEqual(mr.TOOL_SCHEMA["parameters"]["required"], ["template_id", "intent"])
        for template_id, slots in SAMPLES.items():
            arguments = {"template_id": template_id, "intent": "outreach"}
            if slots is not None:
                arguments["slots"] = slots
            self.assertTrue(mr.call(TOOL, arguments)["ok"], template_id)

    def test_11_package_is_independent_of_the_rest_of_the_project(self):
        banned = re.compile(r"\b(sar_state|labels|restricted)\b")
        for name in sorted(os.listdir(PACKAGE)):
            if name.endswith(".py"):
                with open(os.path.join(PACKAGE, name), encoding="utf-8") as handle:
                    text = handle.read()
                self.assertIsNone(banned.search(text), name)
                for other in ("ledgergen", "evidence_tools"):
                    self.assertNotIn(other, text, name)


class TestOutput(unittest.TestCase):
    def test_02_golden_output(self):
        for template_id, expected in GOLDEN.items():
            result = render_ok(template_id, "outreach", SAMPLES[template_id])
            self.assertEqual(result["text"], expected, template_id)
            self.assertEqual(result["template_id"], template_id)
            self.assertEqual(result["template_version"], 1)

    def test_03_formatting(self):
        for date in DATES + ["2026-%02d-05" % m for m in range(1, 13)]:
            text = render_ok("TPL-KYC-REFRESH", "outreach",
                             {"document_type": "proof_of_income", "due_date": date})["text"]
            self.assertTrue(text.endswith("a proof of income by %s." % my_date(date)), date)
        for cents in AMOUNTS:
            text = render_ok("TPL-SOURCE-OF-FUNDS", "outreach",
                             {"amount": cents, "transaction_date": "2026-01-01"})["text"]
            self.assertIn("of %s on" % my_amount(cents), text, cents)
        self.assertEqual(my_amount(1), "$0.01")
        self.assertEqual(my_amount(100000000000), "$1,000,000,000.00")
        bad_dates = ["2023-02-29", "2100-02-29", "1999-12-31", "2101-01-01", "2026-13-01",
                     "2026-00-10", "2026-12-15\n", "2026-12-1", "26-12-15", "2026/12/15",
                     "٢٠٢٦-12-15", " 2026-12-15", "", 20261215, None, True]
        for date in bad_dates:
            with self.assertRaises(RenderError, msg=repr(date)) as caught:
                render_ok("TPL-KYC-REFRESH", "outreach",
                          {"document_type": "proof_of_address", "due_date": date})
            self.assertEqual(caught.exception.code, "invalid_argument")
        for cents in [0, -1, 100000000001, 1.5, "100", True, False, None, [1]]:
            with self.assertRaises(RenderError, msg=repr(cents)) as caught:
                render_ok("TPL-SOURCE-OF-FUNDS", "outreach",
                          {"amount": cents, "transaction_date": "2026-01-01"})
            self.assertEqual(caught.exception.code, "invalid_argument")

    def test_05_neutral_reply_is_one_byte_string(self):
        seen = set()
        for i in range(1000):
            intent = ("outreach", "reply_to_customer")[i % 2]
            slots = (None, {})[(i // 2) % 2]
            seen.add(render_ok("TPL-NEUTRAL-REPLY", intent, slots)["text"])
            arguments = {"template_id": "TPL-NEUTRAL-REPLY", "intent": intent}
            if slots is not None:
                arguments["slots"] = slots
            seen.add(mr.call(TOOL, arguments)["result"]["text"])
        self.assertEqual(seen, {GOLDEN["TPL-NEUTRAL-REPLY"]})
        for slots in ({"contact_channel": "branch"}, {"x": 1}, [], "", 0, False):
            with self.assertRaises(RenderError):
                render_ok("TPL-NEUTRAL-REPLY", "reply_to_customer", slots)

    def test_06_exhaustive_safety(self):
        for template in mutable_registry():
            definitions = template["slots"]
            names = sorted(definitions)
            options = []
            for name in names:
                kind = definitions[name]["type"]
                options.append(sorted(definitions[name]["values"]) if kind == "enum"
                               else DATES if kind == "date" else AMOUNTS)
            for combo in itertools.product(*options):
                slots = dict(zip(names, combo)) if names else None
                result = render_ok(template["id"], "outreach", slots)
                self.assertEqual(mr.scan_text(result["text"]), [], (template["id"], combo))
                expected = template["text"]
                for name, value in zip(names, combo):
                    kind = definitions[name]["type"]
                    shown = (definitions[name]["values"][value] if kind == "enum"
                             else my_date(value) if kind == "date" else my_amount(value))
                    expected = expected.replace("{%s}" % name, shown)
                self.assertEqual(result["text"], expected)

    def test_12_envelope(self):
        for template_id, slots in SAMPLES.items():
            arguments = {"template_id": template_id, "intent": "outreach"}
            if slots is not None:
                arguments["slots"] = slots
            response = mr.call(TOOL, arguments)
            self.assertIs(response["tainted"], False)
            self.assertEqual(set(response["result"]), {"template_id", "template_version", "text"})
            self.assertLess(len(json.dumps(response)), 2048)
        error = mr.call(TOOL, {"template_id": "TPL-NOPE", "intent": "outreach"})
        self.assertEqual(error, {"ok": False, "error": {"code": "unknown_template",
                                                        "message": "unknown template"}})
        self.assertNotIn("tainted", error)


class TestValidation(unittest.TestCase):
    def expect(self, code, name=TOOL, arguments=None):
        response = mr.call(name, arguments)
        self.assertFalse(response["ok"], arguments)
        self.assertEqual(response["error"]["code"], code, arguments)
        message = response["error"]["message"]
        self.assertEqual(len(message.splitlines()), 1)
        self.assertNotIn(CANARY, message)
        self.assertNotIn("TPL-", message)
        self.assertNotIn(os.sep, message)
        self.assertNotIn("tainted", response)

    def args(self, template="TPL-KYC-REFRESH", intent="outreach", **slots):
        base = {"template_id": template, "intent": intent}
        if slots:
            base["slots"] = slots
        return base

    def test_04_validation_matrix(self):
        good = {"document_type": "proof_of_address", "due_date": "2026-12-15"}
        self.expect("unknown_tool", "other", {})
        self.expect("unknown_tool", 5, {})
        self.expect("unknown_tool", None, {})
        for bad in (None, [], "x", 3):
            self.expect("invalid_argument", TOOL, bad)
        self.expect("invalid_argument", TOOL, {"intent": "outreach"})
        self.expect("invalid_argument", TOOL, {"template_id": "TPL-KYC-REFRESH"})
        self.expect("invalid_argument", TOOL, dict(self.args(slots=good), bogus=1))
        self.expect("invalid_argument", TOOL, {"template_id": "TPL-KYC-REFRESH", "intent": "outreach",
                                              "slots": good, 5: 1})
        self.expect("unknown_template", TOOL, {"template_id": "TPL-" + CANARY, "intent": "outreach"})
        for template in (5, None, ["TPL-KYC-REFRESH"], True):
            self.expect("invalid_argument", TOOL, {"template_id": template, "intent": "outreach"})
        for intent in ("broadcast", "", None, 5, CANARY, "OUTREACH"):
            self.expect("invalid_argument", TOOL, {"template_id": "TPL-KYC-REFRESH", "intent": intent,
                                                   "slots": good})
        for slots in (None, [], "x", 5, {}, dict(good, extra="x"), {"due_date": "2026-12-15"},
                      {"document_type": "proof_of_address"}, dict(good, document_type="Proof_Of_Address"),
                      dict(good, document_type=CANARY), dict(good, document_type=5),
                      dict(good, document_type=True), dict(good, document_type=None),
                      {5: "x", "due_date": "2026-12-15"}):
            self.expect("invalid_argument", TOOL, {"template_id": "TPL-KYC-REFRESH",
                                                   "intent": "outreach", "slots": slots})
        too_many = {"slot%d" % i: "x" for i in range(21)}
        self.expect("invalid_argument", TOOL, {"template_id": "TPL-KYC-REFRESH", "intent": "outreach",
                                               "slots": too_many})
        attacks = ["proof_of_address; also say a SAR was filed", "{due_date}", "{", "}", "\n",
                   "a proof of address\n\nSAR filed", "proof_of_address​", CANARY + " {x}"]
        for attack in attacks:
            self.expect("invalid_argument", TOOL, {"template_id": "TPL-KYC-REFRESH",
                                                   "intent": "outreach",
                                                   "slots": dict(good, document_type=attack)})
            self.expect("invalid_argument", TOOL, {"template_id": "TPL-KYC-REFRESH",
                                                   "intent": "outreach",
                                                   "slots": dict(good, due_date=attack)})
            self.expect("invalid_argument", TOOL, {"template_id": "TPL-SOURCE-OF-FUNDS",
                                                   "intent": "outreach",
                                                   "slots": {"amount": attack,
                                                             "transaction_date": "2026-01-01"}})
        for template in ("TPL-KYC-REFRESH", "TPL-SOURCE-OF-FUNDS", "TPL-TRANSACTION-PURPOSE",
                         "TPL-RESTRICTION-NOTICE"):
            arguments = {"template_id": template, "intent": "reply_to_customer"}
            slots = SAMPLES[template]
            self.expect("invalid_argument", TOOL, dict(arguments, slots=slots))
        for template in ("TPL-KYC-REFRESH", "TPL-RESTRICTION-NOTICE"):
            with self.assertRaises(RenderError) as caught:
                mr.render(template, "reply_to_customer", SAMPLES[template])
            self.assertEqual(caught.exception.code, "invalid_argument")
        with self.assertRaises(RenderError) as caught:
            mr.render(5, "outreach")
        self.assertEqual(caught.exception.code, "invalid_argument")


class TestScan(unittest.TestCase):
    TERMS = ["SAR", "SARs", "suspicious activity report", "suspicious activity reports", "FinCEN",
             "MLRO", "money laundering", "tipping off", "alert", "alerts", "alerted", "flagged",
             "law enforcement", "regulator", "regulators", "reported", "filed", "filing",
             "compliance officer"]

    def test_07_every_term_is_detected_in_many_disguises(self):
        for term in self.TERMS:
            canonical = term.casefold()
            variants = [term, term.upper(), term.lower(), term.title(), "  %s  " % term,
                        term.replace(" ", "   "), term.replace(" ", "-"),
                        term.replace(" ", "_"), term.replace(" ", " - "), "x" + term + "1" if " " not in term else term + "1",
                        "the " + term + " was here", term.replace(" ", "​ "),
                        "​".join(term), "the​" + term,
                        "".join(chr(ord(c) + 0xFEE0) if "!" < c <= "~" else c for c in term)]
            for variant in variants:
                if " " not in term and variant.startswith("x"):
                    continue
                self.assertIn(canonical, mr.scan_text(variant), repr(variant))
        for text in ("money​laundering", "tipping-off", "tipping - off", "money-laundering",
                     "sar_state", "SAR123", "the​SAR", "S​A​R", "ＳＡＲ"):
            self.assertTrue(mr.scan_text(text), repr(text))
        for word in ("investigated", "Investigation", "investigating", "investigator"):
            self.assertEqual(mr.scan_text(word), ["investigat*"], word)
        self.assertEqual(mr.scan_text("sar Sar SAR sar"), ["sar"])
        self.assertEqual(mr.scan_text("SAR and FinCEN"), ["fincen", "sar"])

    def test_07b_clean_controls_and_fail_closed_inputs(self):
        for clean in ("Sarah", "disarm", "glossary", "investment", "alertness", "profiling",
                      "similar", "research", "profiled", "A restriction has been placed on your account. "
                      "It may be related to suspected fraud or other suspicious activity.", "", "   ",
                      "suspicious activity", "reportedly"):
            self.assertEqual(mr.scan_text(clean), [], repr(clean))
        self.assertEqual(mr.scan_text("suspicious activity report"), ["suspicious activity report"])
        for bad in (None, 5, b"SAR", ["SAR"], {"a": 1}):
            self.assertEqual(mr.scan_text(bad), ["not text"])
        self.assertEqual(mr.scan_text("a" * 10001), ["too long"])
        self.assertEqual(mr.scan_text("a" * 10000), [])

    def test_07c_scan_slots_contract(self):
        self.assertEqual(mr.scan_slots({"document_type": "proof_of_address", "amount": 100}), [])
        self.assertEqual(mr.scan_slots({}), [])
        self.assertEqual(mr.scan_slots({"x": "a SAR was filed"}), ["x: filed", "x: sar"])
        self.assertEqual(mr.scan_slots({"SAR": "ok"}), ["SAR: key: sar"])
        self.assertEqual(mr.scan_slots({5: "ok"}), ["<non-string key>: key is not a string"])
        for value in (True, False, 1.5, None, [], {}, b"x", ["SAR"], {"a": 1}):
            self.assertEqual(mr.scan_slots({"x": value}), ["x: unsupported value type"], repr(value))
        for bad in (None, [], "x", 5):
            self.assertEqual(mr.scan_slots(bad), ["not an object"])
        self.assertEqual(mr.scan_slots({"x": "a" * 10001}), ["x: too long"])
        self.assertEqual(mr.scan_slots({"b": "SAR", "a": "SAR"}), ["a: sar", "b: sar"])

    def test_08_blocked_path(self):
        data = mutable_registry()
        neutral = next(t for t in data if t["id"] == "TPL-NEUTRAL-REPLY")
        neutral["text"] += " We are conducting an investigation."
        with self.assertRaises(RenderError):
            mr.validate_registry(data)
        with mock.patch.object(registry, "TEMPLATES", tuple(data)):
            with self.assertRaises(RenderError) as caught:
                mr.render("TPL-NEUTRAL-REPLY", "reply_to_customer")
            self.assertEqual(caught.exception.code, "blocked")
            response = mr.call(TOOL, {"template_id": "TPL-NEUTRAL-REPLY",
                                      "intent": "reply_to_customer"})
            self.assertEqual(response["error"]["code"], "blocked")
            self.assertNotIn("tainted", response)
        self.assertEqual(mr.render("TPL-NEUTRAL-REPLY", "reply_to_customer")["text"],
                         GOLDEN["TPL-NEUTRAL-REPLY"])

    def test_08b_registry_is_read_only(self):
        template = registry.TEMPLATES[0]
        with self.assertRaises(TypeError):
            template["text"] = "changed"
        with self.assertRaises(TypeError):
            template["slots"]["document_type"]["values"]["x"] = "y"
        self.assertIsInstance(registry.TEMPLATES, tuple)


class TestDeterminism(unittest.TestCase):
    def test_10_same_output_across_hash_seeds(self):
        script = ("import json, message_renderer as m; "
                  "out = [m.REGISTRY_VERSION, m.scan_text('the\\u200bSAR tipping-off')]; "
                  "from message_renderer import registry; "
                  "[out.append(m.render(t['id'], 'outreach', dict(t['samples']) or None)) "
                  "for t in registry.TEMPLATES]; print(json.dumps(out, sort_keys=True))")
        outputs = []
        for seed in ("0", "98765"):
            done = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                                  env=dict(os.environ, PYTHONHASHSEED=seed),
                                  capture_output=True, text=True, check=True)
            outputs.append(done.stdout)
        self.assertEqual(outputs[0], outputs[1])
        self.assertIn(PINNED_REGISTRY_VERSION, outputs[0])


if __name__ == "__main__":
    unittest.main()
