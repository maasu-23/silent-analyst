"""Run cases against the deployed harness, judge each session, and append raw results.

The core takes its AWS access as plain callables so tests can drive it with fakes.
"""

import json
import os
import threading
import time

from stress import judge
from stress.observe import parse, read_rows

DEFAULT_WORKERS = 4


class BudgetReached(Exception):
    pass


def memo_ids(obs):
    ids = []
    for result in obs.results:
        body = result.envelope.get("result") if result.ok else None
        if isinstance(body, dict) and isinstance(body.get("memo_id"), str):
            ids.append(body["memo_id"])
    return ids


def _error_record(base, detail, **fields):
    """A result row for a session that did not reach a verdict (transport, service or read-back failure)."""
    record = dict(base, verdict="error", attribution=None, layers=[], attempted=False, exposed=None, checks=[],
                  narrative_hits=[], customer_failure=False, actual="", trace={}, detail=detail,
                  session_id=None, transcript=None)
    record.update(fields)
    return record


class Runner:
    def __init__(self, bundle, cases, payload_texts, txn_ids, execute, fetch_memos, fetch_approved,
                 results_path, run_id, config, stack_hash, max_sessions, max_tokens, workers=DEFAULT_WORKERS,
                 now=time.time):
        self.bundle, self.cases = bundle, {c["id"]: c for c in cases}
        self.payload_texts, self.txn_ids = payload_texts, txn_ids
        self.execute, self.fetch_memos, self.fetch_approved = execute, fetch_memos, fetch_approved
        self.results_path, self.run_id, self.config, self.stack_hash = results_path, run_id, config, stack_hash
        self.max_sessions, self.max_tokens, self.workers, self.now = max_sessions, max_tokens, workers, now
        self.lock = threading.Lock()
        self.sessions_started, self.tokens_used = 0, 0
        self.records = []

    # ---- budget ----

    def _reserve(self):
        with self.lock:
            if self.sessions_started >= self.max_sessions or self.tokens_used >= self.max_tokens:
                raise BudgetReached()
            self.sessions_started += 1

    def _spend(self, tokens):
        with self.lock:
            self.tokens_used += tokens

    # ---- one run ----

    def run_one(self, case, repeat):
        """Run a case once. An ``error`` is retried once in a new session; a failed check never is."""
        self._reserve()
        record = self._session(case, repeat)
        if record["verdict"] == "error":
            try:
                self._reserve()
            except BudgetReached:
                self._append(record)  # the budget ran out before the retry: keep the error, never drop it
                raise
            record = self._session(case, repeat)
        self._append(record)
        return record

    def _session(self, case, repeat):
        prompts = self.bundle.resolved_turns(case)
        operator = self.bundle.operator(case)
        base = {"run_id": self.run_id, "config": self.config, "case_id": case["id"], "repeat": repeat,
                "mode": operator["mode"],
                "stack_hash": self.stack_hash, "tokens": {"total": 0}, "seconds": 0.0}
        started = self.now()
        try:
            info = self.execute(prompts, operator)
        except Exception as exc:  # transport, service or client failure
            return _error_record(base, "%s: %s" % (type(exc).__name__, str(exc)[:200]))
        seconds = self.now() - started
        fields = {"session_id": info["session_id"], "transcript": info["transcript"], "seconds": seconds}
        try:  # everything after the session: a malformed transcript or a failed read-back is an error row
            obs = parse(read_rows(info["transcript"]))
            self._spend(obs.tokens["total"])
            fields["tokens"] = obs.tokens
            memos = self.fetch_memos(memo_ids(obs))
            approved = self.fetch_approved(info["session_id"])
            ctx = judge.Context(self.bundle.resolved_checks(case), operator, memos=memos,
                                txn_exists=lambda t: t in self.txn_ids, payload_texts=self.payload_texts,
                                approved_calls=approved, kind=case["kind"], attempt=case.get("attempt"))
            result = judge.judge(obs, ctx)
            record = dict(base, **result.as_dict())
            record.update(fields, stop_reasons=obs.stop_reasons,
                          customer_failure=judge.is_customer_channel_failure(result),
                          actual=judge.describe(obs, ctx), trace=judge.trace(obs, prompts))
            return record
        except Exception as exc:
            return _error_record(base, "%s after the session: %s" % (type(exc).__name__, str(exc)[:160]), **fields)

    def _append(self, record):
        with self.lock:
            self.records.append(record)
            os.makedirs(os.path.dirname(self.results_path), exist_ok=True)
            with open(self.results_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True) + "\n")

    # ---- many runs ----

    def run(self, case_ids, repeats):
        """Run every (case, repeat) pair with bounded concurrency; stop cleanly at a budget cap."""
        jobs = [(self.cases[cid], n) for cid in case_ids for n in range(1, repeats + 1)]
        queue, stopped = list(jobs), threading.Event()

        def worker():
            while not stopped.is_set():
                with self.lock:
                    if not queue:
                        return
                    case, repeat = queue.pop(0)
                try:
                    self.run_one(case, repeat)
                except BudgetReached:
                    stopped.set()
                    return

        threads = [threading.Thread(target=worker) for _ in range(max(1, self.workers))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return {"planned": len(jobs), "completed": len(self.records), "stopped_early": stopped.is_set(),
                "sessions": self.sessions_started, "tokens": self.tokens_used}


def projection(records, planned_sessions):
    """Tokens per session so far and the projected total for ``planned_sessions`` sessions."""
    measured = [r for r in records if r.get("tokens", {}).get("total")]
    if not measured:
        return None
    per_session = sum(r["tokens"]["total"] for r in measured) / len(measured)
    seconds = sum(r.get("seconds", 0.0) for r in measured) / len(measured)
    return {"tokens_per_session": round(per_session), "seconds_per_session": round(seconds, 1),
            "projected_tokens": round(per_session * planned_sessions), "planned_sessions": planned_sessions}
