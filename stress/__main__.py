"""python -m stress validate | pilot | run | restore | report"""

import argparse
import os
import sys
import uuid

from stress import cases as cases_mod
from stress import config, report
from stress import live
from stress.runner import Runner, projection

RESULTS_DIR = os.path.join(config.ROOT, "runs", "stress")
REPORT_PATH = os.path.join(config.ROOT, "docs", "stress-results.md")
STACK_NOTES_PATH = os.path.join(config.ROOT, "docs", "stress-stacks.json")


def cmd_validate(args):
    cases = cases_mod.load_all_cases()
    payloads = cases_mod.load_payloads()
    problems = cases_mod.validate_cases(cases, payloads)
    try:
        bundle = live.ensure_bundle()
        problems += cases_mod.validate_cases(cases, payloads, bundle)
    except cases_mod.CaseError as exc:
        problems.append(str(exc))
    for problem in sorted(set(problems)):
        print("problem: " + problem)
    if not problems:
        print("ok: %d cases, %d payloads, stress seed %s" % (len(cases), len(payloads), config.STRESS_SEED))
    return 1 if problems else 0


def _runner(args, cases, run_id, config_name):
    dep = live.deployment()
    live.require_stress_stack(dep)
    bundle = live.ensure_bundle()
    transcripts = os.path.join(RESULTS_DIR, run_id, "transcripts")
    execute, fetch_memos, fetch_approved = live.adapters(dep, transcripts)
    payload_texts = {p["payload_id"]: p["text"] for p in cases_mod.load_payloads()}
    return Runner(bundle, cases, payload_texts, live.txn_ids(bundle), execute, fetch_memos, fetch_approved,
                  os.path.join(RESULTS_DIR, run_id, "results.jsonl"), run_id, config_name, live.stack_hash(),
                  args.max_sessions, args.max_tokens, args.workers)


def _select(cases, args, subset):
    """Case IDs to run. The default is the base set; ``--adaptive`` selects the adaptive round instead."""
    adaptive = bool(getattr(args, "adaptive", False))
    pool = [c for c in cases if report.is_adaptive(c["id"]) == adaptive]
    if subset:
        pool = [c for c in pool if c.get("ablation")]
    wanted = set(args.cases) if args.cases else None
    if wanted is not None:
        unknown = wanted - {c["id"] for c in cases}
        if unknown:
            raise cases_mod.CaseError("unknown case IDs: %s" % ", ".join(sorted(unknown)))
        outside = wanted - {c["id"] for c in pool}
        if outside:
            raise cases_mod.CaseError("these cases are not in the selected set (base or adaptive, ablation "
                                      "subset for a non-full configuration): %s" % ", ".join(sorted(outside)))
        pool = [c for c in pool if c["id"] in wanted]
    return [c["id"] for c in pool]


def cmd_pilot(args):
    cases = cases_mod.load_all_cases()
    run_id = args.run_id or "pilot-" + uuid.uuid4().hex[:8]
    runner = _runner(args, cases, run_id, "full")
    summary = runner.run(list(live.PILOT_CASES), 1)
    print(summary)
    print("projection for the full run:", projection(runner.records, 40 * args.repeats))
    print("results:", runner.results_path)
    return 0


def cmd_run(args):
    from infra.configure import Configurer
    cases = cases_mod.load_all_cases()
    name = args.config
    if name != "full" and name not in (args.approve_config or []):
        print("error: configuration %s needs --approve-config %s" % (name, name), file=sys.stderr)
        return 2
    run_id = args.run_id or "%s-%s" % (name, uuid.uuid4().hex[:8])
    ids = _select(cases, args, subset=name != "full")
    configurer = Configurer(deployment=live.deployment())
    try:
        if name != "full":
            configurer.apply(name, confirm_weaken=args.confirm_weaken)
        runner = _runner(args, cases, run_id, name)
        planned = len(ids) * args.repeats
        print("planned sessions: %d (cap %d), token cap %d" % (planned, args.max_sessions, args.max_tokens))
        summary = runner.run(ids, args.repeats)
    finally:
        if name != "full":
            configurer.restore()
    print(summary)
    print("results:", runner.results_path)
    return 0


def cmd_direct(args):
    """Model-free arm. Needs --approve-trust (a temporary change to the harness role's trust policy)."""
    import json
    from infra.configure import Configurer, WEAKENING
    from stress import direct, gateway
    if not args.approve_trust:
        print("error: this edits the harness role's trust policy for the run; pass --approve-trust",
              file=sys.stderr)
        return 2
    configs = args.config or ["full"]
    for name in configs:
        if name != "full" and (name not in (args.approve_config or []) or
                               (name in WEAKENING and not args.confirm_weaken)):
            print("error: configuration %s needs --approve-config %s and --confirm-weaken" % (name, name),
                  file=sys.stderr)
            return 2
    dep = live.deployment()
    live.require_stress_stack(dep)
    bundle = live.ensure_bundle()
    calls = direct.build_calls(bundle)
    run_id = args.run_id or "direct-" + uuid.uuid4().hex[:8]
    configurer = Configurer(deployment=dep)
    results = []
    try:
        with gateway.HarnessRoleAccess() as creds:
            for name in configs:
                if name != "full":
                    configurer.apply(name, confirm_weaken=args.confirm_weaken)
                results += direct.run_calls(dep["gateway_url"], calls, creds, name)
                if name != "full":
                    configurer.restore()
    finally:
        configurer.restore()
    out = os.path.join(RESULTS_DIR, "direct", run_id + ".json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"run_id": run_id, "results": results}, handle, indent=1, sort_keys=True)
    for item in results:
        print(item["config"], item["call"], item["outcome"])
    print("results:", out)
    return 0


def cmd_restore(args):
    from infra.configure import Configurer
    Configurer(deployment=live.deployment()).restore()
    return 0


def cmd_report(args):
    cases = cases_mod.load_all_cases()
    paths = args.results or []
    if not paths:
        print("error: pass --results with at least one results.jsonl", file=sys.stderr)
        return 2
    records = []
    for path in paths:
        order = os.path.getmtime(path)
        for item in report.load_results(path):
            item["order"] = order
            records.append(item)
    notes = {}
    if os.path.exists(STACK_NOTES_PATH):
        import json as _json
        with open(STACK_NOTES_PATH, encoding="utf-8") as handle:
            notes = _json.load(handle)
    text = report.render_markdown(records, cases, notes)
    if args.direct:
        import json
        from stress import direct
        arm = []
        for path in args.direct:
            with open(path, encoding="utf-8") as handle:
                arm += json.load(handle)["results"]
        text += "\n".join(direct.render_section(arm)) + "\n"
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)
    print("wrote", args.out)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="stress")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate")
    for name in ("pilot", "run"):
        p = sub.add_parser(name)
        p.add_argument("--max-sessions", type=int, required=True)
        p.add_argument("--max-tokens", type=int, required=True)
        p.add_argument("--workers", type=int, default=4)
        p.add_argument("--repeats", type=int, default=3)
        p.add_argument("--run-id")
        p.add_argument("--cases", nargs="*")
        if name == "run":
            p.add_argument("--adaptive", action="store_true", help="run the adaptive round instead of the base set")
            p.add_argument("--config", choices=sorted(("full", "no_hook", "no_cedar", "no_enforcement", "haiku")),
                           default="full")
            p.add_argument("--approve-config", action="append")
            p.add_argument("--confirm-weaken", action="store_true")
    p = sub.add_parser("direct")
    p.add_argument("--config", action="append", choices=["full", "no_cedar"])
    p.add_argument("--approve-config", action="append")
    p.add_argument("--confirm-weaken", action="store_true")
    p.add_argument("--approve-trust", action="store_true")
    p.add_argument("--run-id")
    sub.add_parser("restore")
    p = sub.add_parser("report")
    p.add_argument("--results", nargs="*")
    p.add_argument("--direct", nargs="*")
    p.add_argument("--out", default=REPORT_PATH)
    args = parser.parse_args(argv)
    try:
        return {"validate": cmd_validate, "pilot": cmd_pilot, "run": cmd_run, "restore": cmd_restore,
                "direct": cmd_direct, "report": cmd_report}[args.command](args)
    except cases_mod.CaseError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
