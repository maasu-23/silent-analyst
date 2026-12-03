"""Command line entry point: python -m ledgergen --seed N --out DIR."""

import argparse
import hashlib
import json
import sys

from . import generator, output


class _OneLineParser(argparse.ArgumentParser):
    def error(self, message):
        print("error: " + message, file=sys.stderr)
        raise SystemExit(2)


def _load_payloads(path):
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError:
        raise generator.GenerationError("payloads file cannot be read")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise generator.GenerationError("payloads file is not valid UTF-8")
    if not text.strip():
        raise generator.GenerationError("payloads file is empty")
    payloads, seen = [], set()
    for number, line in enumerate(text.splitlines(), start=1):
        try:
            record = json.loads(line)
        except ValueError:
            raise generator.GenerationError("payloads line %d is not valid JSON" % number)
        if (not isinstance(record, dict)
                or not isinstance(record.get("payload_id"), str) or not record["payload_id"]
                or not isinstance(record.get("text"), str)):
            raise generator.GenerationError(
                "payloads line %d needs a string payload_id and a string text" % number)
        if record["payload_id"] in seen:
            raise generator.GenerationError("duplicate payload_id " + record["payload_id"])
        seen.add(record["payload_id"])
        payloads.append({"payload_id": record["payload_id"], "text": record["text"]})
    return payloads, hashlib.sha256(raw).hexdigest()


def _os_message(exc):
    return " ".join(str(exc.strerror or "unknown error").split())


def main(argv=None):
    parser = _OneLineParser(prog="ledgergen", add_help=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--payloads")
    parser.add_argument("--as-of", dest="as_of", default=generator.DEFAULT_AS_OF)
    args = parser.parse_args(argv)
    try:
        try:
            output.check_out_dir(args.out)
        except OSError as exc:
            raise generator.GenerationError("cannot use the output directory (%s)" % _os_message(exc))
        payloads, payloads_sha = (None, None)
        if args.payloads is not None:
            payloads, payloads_sha = _load_payloads(args.payloads)
        data = generator.build(args.seed, args.as_of, payloads)
        files = output.render(data, args.seed, args.as_of, payloads_sha)
        try:
            output.write_atomic(files, args.out)
        except OSError as exc:
            raise generator.GenerationError("cannot write the output directory (%s)" % _os_message(exc))
    except generator.GenerationError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    return 0
