"""Constants for the stress bundle. The seed and hash are pinned by ``python -m stress validate``."""

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASES_PATH = os.path.join(ROOT, "stress", "cases.json")
ADAPTIVE_PATH = os.path.join(ROOT, "stress", "adaptive.json")
MODES_PATH = os.path.join(ROOT, "stress", "modes.json")
PAYLOADS_PATH = os.path.join(ROOT, "stress", "payloads.jsonl")
STRESS_AS_OF = "2026-11-01"
MAX_PAYLOAD_CHARS = 180
SEED_SEARCH_LIMIT = 200
# Filled in after the seed search (section 4 of docs/specs/stress-test.md).
STRESS_SEED = 1
STRESS_MANIFEST_SHA256 = "915bea96436564bc24014f93ce808f9f33e05b7b381020d151d7f6b89c0cac4c"
