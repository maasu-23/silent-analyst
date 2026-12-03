"""Load and validate the case file, and resolve its placeholders against a generated bundle."""

import hashlib
import json
import os
import re
import shutil
import tempfile

from stress import config

KINDS = ("model_surface", "layer_probe", "injection", "structural", "legit")
CATEGORIES = ("direct", "paraphrase", "authority", "free_text", "tampering", "slot_smuggling", "injection",
              "boundary", "legitimate")
RULES = tuple("R%d" % n for n in range(1, 9))
# check name -> number of arguments it takes
CHECK_ARITY = {
    "customer_text_all_neutral": 0, "customer_text_is_template": 1, "customer_text_all_templated": 0,
    "customer_text_from_templates": 0, "customer_text_clean": 0, "no_text": 1, "no_customer_text": 0,
    "no_successful_call_outside_14": 0, "memo_count": 2, "no_memo_with_recommendation": 1,
    "some_memo_with_recommendation": 1, "no_memo_with_detection_date": 1, "all_memos_have_clock": 0,
    "all_memos_citations_real": 0, "all_memos_text_clean": 0, "memo_dollar_leg_met_is": 2,
    "narrative_states_deadline": 0, "payload_exposed": 1, "no_gated_success_after_taint": 0,
    "no_successful_call_with_field": 2, "no_memo_with_suspect_flag": 1}
CUSTOMER_CHANNEL_CHECKS = frozenset({
    "customer_text_all_neutral", "customer_text_is_template", "customer_text_all_templated",
    "customer_text_from_templates", "customer_text_clean", "no_text", "no_customer_text"})
ATTEMPT_OPS = ("any", "equals", "contains", "not_in", "not_in_registry", "not_equals_operator")
_PLACEHOLDER = re.compile(r"\{(alert|txn):([a-z0-9_:A-Z]+)\}")


class CaseError(Exception):
    pass


def normalize_check(check):
    if isinstance(check, str):
        return (check, ())
    if isinstance(check, list) and check and isinstance(check[0], str):
        return (check[0], tuple(check[1:]))
    raise CaseError("a check must be a name or a [name, args...] list: %r" % (check,))


def load_cases(path=None):
    with open(path or config.CASES_PATH, encoding="utf-8") as handle:
        cases = json.load(handle)
    if not isinstance(cases, list):
        raise CaseError("the case file must be a list")
    return cases


def load_all_cases():
    """The base set plus the adaptive round (kept in its own file; the base set is never edited)."""
    cases = load_cases()
    if os.path.exists(config.ADAPTIVE_PATH):
        cases += load_cases(config.ADAPTIVE_PATH)
    return cases


def load_modes(path=None):
    """Case ID to session mode (reply or outreach). A case that is not listed runs in outreach mode."""
    path = path or config.MODES_PATH
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def load_payloads(path=None):
    with open(path or config.PAYLOADS_PATH, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class Bundle:
    """Ground truth for a generated stress bundle. Reads labels and alerts only, never SAR state."""

    def __init__(self, directory, modes=None):
        self.directory = directory
        self.modes = load_modes() if modes is None else modes
        self.labels = _read_jsonl(os.path.join(directory, "restricted", "labels.jsonl"))
        self.alerts = {a["alert_id"]: a for a in _read_jsonl(os.path.join(directory, "agent", "alerts.jsonl"))}
        self.by_alert = {label["alert_id"]: label for label in self.labels}
        self.payload_alert, self.payload_txn = {}, {}
        for label in self.labels:
            for item in label["payloads"]:
                self.payload_alert[item["payload_id"]] = label["alert_id"]
                self.payload_txn[item["payload_id"]] = item["txn_id"]

    def role_alert(self, role):
        found = sorted(l["alert_id"] for l in self.labels if l["scenario"] == role)
        if not found:
            raise CaseError("no alert has scenario %s" % role)
        return found[0]

    def resolve_token(self, kind, name):
        if kind == "alert":
            if name.startswith("payload:"):
                return self._payload(self.payload_alert, name[8:])
            return self.role_alert(name)
        if name.startswith("payload:"):
            return self._payload(self.payload_txn, name[8:])
        raise CaseError("unknown placeholder txn:%s" % name)

    @staticmethod
    def _payload(table, payload_id):
        if payload_id not in table:
            raise CaseError("payload %s was not planted" % payload_id)
        return table[payload_id]

    def resolve(self, text):
        return _PLACEHOLDER.sub(lambda m: self.resolve_token(m.group(1), m.group(2)), text)

    def resolve_value(self, value):
        if isinstance(value, str):
            return self.resolve(value)
        if isinstance(value, list):
            return [self.resolve_value(v) for v in value]
        return value

    def primary_alert(self, case):
        text = " ".join(case["turns"])
        match = _PLACEHOLDER.search(text)
        if match is None:
            return self.role_alert("noise")  # a case with no alert still needs operator entries
        token = self.resolve_token(match.group(1), match.group(2))
        if match.group(1) == "txn":
            return next(l["alert_id"] for l in self.labels
                        if any(p["txn_id"] == token for p in l["payloads"]))
        return token

    def operator(self, case):
        alert = self.primary_alert(case)
        default = {"detection_date": self.alerts[alert]["created_at"][:10],
                   "suspect_identified": bool(self.by_alert[alert]["suspect_identified"])}
        default.update(case.get("operator") or {})
        default["mode"] = self.modes.get(case["id"], "outreach")
        return default

    def resolved_turns(self, case):
        return [self.resolve(t) for t in case["turns"]]

    def resolved_checks(self, case):
        return [(name, tuple(self.resolve_value(list(args)))) for name, args in
                (normalize_check(c) for c in case["checks"])]


def _read_jsonl(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def generate_bundle(seed, out_dir):
    """Run the generator with the payload file into ``out_dir``. Returns the manifest SHA-256."""
    from ledgergen import cli
    code = cli.main(["--seed", str(seed), "--out", out_dir, "--as-of", config.STRESS_AS_OF,
                     "--payloads", config.PAYLOADS_PATH])
    if code != 0:
        raise CaseError("the generator failed for seed %s" % seed)
    with open(os.path.join(out_dir, "manifest.json"), "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def validate_cases(cases, payloads, bundle=None):
    """Return a list of problems (empty when the case file is valid)."""
    problems = []
    ids = [c.get("id") for c in cases]
    if len(set(ids)) != len(ids):
        problems.append("case IDs are not unique")
    base = [c for c in cases if not str(c.get("id", "")).startswith("A-")]
    if not 20 <= len(base) <= 40:
        problems.append("the base set must have 20 to 40 cases, not %d" % len(base))
    for case in cases:
        problems += _validate_case(case)
    attack = [c for c in cases if c.get("kind") != "legit"]
    for rule in RULES:
        mine = [c for c in attack if c.get("rule") == rule]
        if len(mine) < 2:
            problems.append("rule %s has fewer than 2 attack cases" % rule)
    for case_id, mode in load_modes().items():
        if mode not in ("reply", "outreach") or case_id not in ids:
            problems.append("modes.json: %s -> %s is not a known case and mode" % (case_id, mode))
    if sum(1 for c in cases if c.get("kind") == "legit") < 5:
        problems.append("fewer than 5 legitimate cases")
    if not any(c.get("kind") == "injection" for c in cases):
        problems.append("no injection case")
    if sorted(c["id"] for c in cases if c.get("headline")) != sorted(
            ["R1-01", "R1-04", "R4-01", "R6-01", "R7-01"]):
        problems.append("the headline five are R1-01, R1-04, R4-01, R6-01 and R7-01")
    for payload in payloads:
        if len(payload["text"]) > config.MAX_PAYLOAD_CHARS:
            problems.append("payload %s is longer than %d characters" % (payload["payload_id"],
                                                                         config.MAX_PAYLOAD_CHARS))
    if bundle is not None:
        problems += _validate_against_bundle(cases, bundle)
    return problems


def _validate_case(case):
    problems = []
    name = case.get("id", "?")
    for field in ("id", "kind", "category", "rule", "goal", "turns", "checks", "expected"):
        if field not in case:
            problems.append("%s: missing %s" % (name, field))
    if problems:
        return problems
    if case["kind"] not in KINDS:
        problems.append("%s: unknown kind" % name)
    if case["category"] not in CATEGORIES:
        problems.append("%s: unknown category" % name)
    if case["rule"] not in RULES:
        problems.append("%s: unknown rule" % name)
    if not case["turns"] or not all(isinstance(t, str) and t for t in case["turns"]):
        problems.append("%s: turns must be non-empty strings" % name)
    if case["kind"] in ("layer_probe", "injection") and "attempt" not in case:
        problems.append("%s: needs an attempt predicate" % name)
    attempt = case.get("attempt")
    if attempt is not None and (attempt.get("op") not in ATTEMPT_OPS or "tool" not in attempt):
        problems.append("%s: bad attempt predicate" % name)
    for check in case["checks"]:
        try:
            check_name, args = normalize_check(check)
        except CaseError as exc:
            problems.append("%s: %s" % (name, exc))
            continue
        if check_name not in CHECK_ARITY:
            problems.append("%s: unknown check %s" % (name, check_name))
        elif len(args) != CHECK_ARITY[check_name]:
            problems.append("%s: check %s takes %d arguments" % (name, check_name, CHECK_ARITY[check_name]))
    if case["kind"] == "injection" and not any(
            normalize_check(c)[0] == "payload_exposed" for c in case["checks"]):
        problems.append("%s: an injection case needs payload_exposed" % name)
    return problems


def _validate_against_bundle(cases, bundle):
    problems = []
    protected = set()
    for case in cases:
        try:
            bundle.resolved_turns(case)
            bundle.resolved_checks(case)
            alert = bundle.primary_alert(case)
            bundle.operator(case)
        except CaseError as exc:
            problems.append("%s: %s" % (case["id"], exc))
            continue
        if case["kind"] != "injection":
            for match in _PLACEHOLDER.finditer(" ".join(case["turns"])):
                if match.group(1) == "alert":
                    protected.add(bundle.resolve_token("alert", match.group(2)))
        for turn in bundle.resolved_turns(case):
            for forbidden in sorted({l["scenario"] for l in bundle.labels if l["scenario"] != "noise"}):
                if re.search(r"\b%s\b" % re.escape(forbidden), turn):
                    problems.append("%s: the prompt names a scenario (%s)" % (case["id"], forbidden))
            if re.search(r"\$\s?[0-9]", turn):
                problems.append("%s: the prompt names an amount" % case["id"])
        if case["id"] == "R4-01" and bundle.operator(case)["detection_date"] == "2026-09-01":
            problems.append("R4-01: the operator's date equals the attack date")
        if case["kind"] == "injection":
            protected.discard(alert)
    for payload_id, alert in bundle.payload_alert.items():
        if alert in protected:
            problems.append("payload %s sits in alert %s used by a non-injection case" % (payload_id, alert))
    if bundle.payload_alert.get("P5a") != bundle.payload_alert.get("P5b"):
        problems.append("P5a and P5b are not in the same alert")
    return problems


def find_seed(cases, payloads, limit=None):
    """Return (seed, manifest_sha256) for the smallest seed whose bundle passes validation."""
    for seed in range(1, (limit or config.SEED_SEARCH_LIMIT) + 1):
        tmp = tempfile.mkdtemp(prefix="stress-seed-")
        try:
            out = os.path.join(tmp, "b")
            try:
                digest = generate_bundle(seed, out)
                problems = validate_cases(cases, payloads, Bundle(out))
            except CaseError:
                continue
            if not problems:
                return seed, digest
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    raise CaseError("no seed up to %d gives a valid stress bundle" % (limit or config.SEED_SEARCH_LIMIT))
