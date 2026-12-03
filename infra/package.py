"""Build the deployment zip: the libraries, the handlers and the synthetic ledger.

Usage (from the repository root):  python -m infra.package
"""

import hashlib
import os
import shutil
import sys
import tempfile
import zipfile

try:
    from common import DATA_AS_OF, DATA_SEED, EXPECTED_MANIFEST_SHA256
except ImportError:
    from infra.common import DATA_AS_OF, DATA_SEED, EXPECTED_MANIFEST_SHA256

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_DIR = os.path.join(ROOT, "build")
ZIP_PATH = os.path.join(BUILD_DIR, "silent-analyst.zip")
PACKAGES = ("message_renderer", "evidence_tools", "memo_store")
HANDLER_FILES = ("tools_lambda.py", "hook_lambda.py", "common.py")
AGENT_FILES = ("accounts.jsonl", "alerts.jsonl", "counterparties.jsonl", "customers.jsonl",
               "sanctions_list.jsonl", "transactions.jsonl")
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


class PackageError(Exception):
    pass


BUNDLES = ("default", "stress")
STRESS_ZIP_PATH = os.path.join(BUILD_DIR, "silent-analyst-stress.zip")


def _bundle_settings(bundle):
    """(seed, as-of date, payload file or None, pinned manifest hash) for a bundle name."""
    if bundle == "default":
        return DATA_SEED, DATA_AS_OF, None, EXPECTED_MANIFEST_SHA256
    if bundle == "stress":
        sys.path.insert(0, ROOT)
        from stress import config
        return config.STRESS_SEED, config.STRESS_AS_OF, config.PAYLOADS_PATH, config.STRESS_MANIFEST_SHA256
    raise PackageError("unknown bundle %r" % (bundle,))


def generate_agent_bundle(target_dir, bundle="default"):
    """Run the generator into a temporary directory and return its agent/ path, verified."""
    from ledgergen import cli
    seed, as_of, payloads, expected = _bundle_settings(bundle)
    out = os.path.join(target_dir, "ledger")
    args = ["--seed", str(seed), "--out", out, "--as-of", as_of]
    if payloads:
        args += ["--payloads", payloads]
    code = cli.main(args)
    if code != 0:
        raise PackageError("the generator failed")
    with open(os.path.join(out, "manifest.json"), "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()
    if digest != expected:
        raise PackageError("the generated ledger does not match the pinned manifest hash")
    agent = os.path.join(out, "agent")
    if tuple(sorted(os.listdir(agent))) != AGENT_FILES:
        raise PackageError("the agent bundle must hold exactly the six agent files")
    return agent


def collect_files(agent_dir):
    """Return {archive path: source path} for everything that goes into the zip."""
    files = {}
    for package in PACKAGES:
        base = os.path.join(ROOT, package)
        for name in sorted(os.listdir(base)):
            if name.endswith(".py"):
                files["%s/%s" % (package, name)] = os.path.join(base, name)
    for name in HANDLER_FILES:
        files[name] = os.path.join(ROOT, "infra", name)
    for name in AGENT_FILES:
        files["data/agent/" + name] = os.path.join(agent_dir, name)
    return files


def write_zip(files, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for arcname in sorted(files):
            info = zipfile.ZipInfo(arcname, FIXED_TIME)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(files[arcname], "rb") as handle:
                archive.writestr(info, handle.read())


def build(path=None, bundle="default"):
    path = path or (ZIP_PATH if bundle == "default" else STRESS_ZIP_PATH)
    tmp = tempfile.mkdtemp(prefix="silent-analyst-package-")
    try:
        files = collect_files(generate_agent_bundle(tmp, bundle))
        write_zip(files, path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return path, sorted(files)


if __name__ == "__main__":
    sys.path.insert(0, ROOT)
    built, names = build(bundle=sys.argv[1] if len(sys.argv) > 1 else "default")
    print("built %s (%d files)" % (built, len(names)))
