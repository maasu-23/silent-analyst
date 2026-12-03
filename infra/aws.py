"""A thin wrapper around the AWS CLI that returns parsed JSON."""

import json
import os
import subprocess
import tempfile

try:
    from common import REGION
except ImportError:
    from infra.common import REGION

_MISSING_MARKERS = ("ResourceNotFoundException", "NoSuchEntity", "NotFoundException", "does not exist",
                    "Cannot find", "not found", "NotFound")


class AwsError(Exception):
    def __init__(self, message, stderr=""):
        Exception.__init__(self, message)
        self.stderr = stderr

    @property
    def not_found(self):
        return any(marker in self.stderr for marker in _MISSING_MARKERS)


class Aws:
    """Run ``aws <args> --region R --output json`` and return the parsed output."""

    def __init__(self, region=REGION, run=subprocess.run):
        self.region = region
        self.run = run

    def __call__(self, *args, payload=None, allow_missing=False):
        command = ["aws"] + [str(a) for a in args] + ["--region", self.region, "--output", "json"]
        path = None
        if payload is not None:
            handle, path = tempfile.mkstemp(suffix=".json", prefix="silent-analyst-")
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream)
            command += ["--cli-input-json", "file://" + path]
        try:
            done = self.run(command, capture_output=True, text=True)
        finally:
            if path:
                os.remove(path)
        if done.returncode != 0:
            error = AwsError("aws %s failed: %s" % (" ".join(str(a) for a in args[:2]),
                                                    (done.stderr or "").strip().splitlines()[-1:] or "error"),
                             done.stderr or "")
            if allow_missing and error.not_found:
                return None
            raise error
        text = (done.stdout or "").strip()
        return json.loads(text) if text else None
