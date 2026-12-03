"""Serialization, manifest and atomic writing."""

import hashlib
import json
import os
import shutil
import tempfile

from .generator import GENERATOR_VERSION, GenerationError

BUNDLES = {
    "agent": ("customers", "accounts", "transactions", "counterparties", "sanctions_list",
              "alerts"),
    "restricted": ("sar_state", "labels"),
}


def dump_line(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def render(data, seed, as_of, payloads_sha256):
    """Return {relative path: text} for every output file, manifest last."""
    files = {}
    for bundle, names in BUNDLES.items():
        for name in names:
            records = data[bundle][name]
            files["%s/%s.jsonl" % (bundle, name)] = "".join(dump_line(r) + "\n" for r in records)
    manifest = {
        "as_of": as_of,
        "counts": {path: text.count("\n") for path, text in sorted(files.items())},
        "generator_version": GENERATOR_VERSION,
        "payloads_sha256": payloads_sha256,
        "seed": seed,
        "sha256": {path: hashlib.sha256(text.encode("utf-8")).hexdigest()
                   for path, text in sorted(files.items())},
    }
    files["manifest.json"] = json.dumps(manifest, sort_keys=True, indent=2,
                                        ensure_ascii=True) + "\n"
    return files


def check_out_dir(out):
    parent = os.path.dirname(os.path.abspath(out))
    if not os.path.isdir(parent):
        raise GenerationError("parent directory of --out does not exist")
    if os.path.exists(out):
        if not os.path.isdir(out):
            raise GenerationError("--out exists and is not a directory")
        if os.listdir(out):
            raise GenerationError("--out exists and is not empty")


def write_atomic(files, out):
    """Write into a temporary sibling directory, then move it into place."""
    check_out_dir(out)
    parent = os.path.dirname(os.path.abspath(out))
    tmp = tempfile.mkdtemp(prefix=".ledgergen-", dir=parent)
    try:
        for rel, text in files.items():
            path = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        os.chmod(tmp, 0o755)
        for sub in BUNDLES:
            os.chmod(os.path.join(tmp, sub), 0o755)
        os.replace(tmp, out)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
