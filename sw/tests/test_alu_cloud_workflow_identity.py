# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""The four live dispatch filters must be the only changes to the frozen workflows."""
import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PUSH = b"  push:\n"
FILTER = (b"    # Cloud evidence and storage tags must not launch unrelated engineering experiments.\n"
          b"    branches: ['**']\n"
          b"    tags-ignore: ['cloud-*']\n")
WORKFLOWS = ("state-partitions", "state-refinement", "state-bit-benchmark", "state-bits-complete")


def matches_dispatch_update(raw, pin):
    header = PUSH + FILTER
    if raw.count(header) != 1:
        return False
    original = raw.replace(header, PUSH, 1)
    return len(original) == pin["bytes"] and hashlib.sha256(original).hexdigest() == pin["sha256"]


@pytest.mark.parametrize("workflow", WORKFLOWS)
def test_live_dispatch_only(workflow):
    path = f".github/workflows/timing-alu-{workflow}.yml"
    lock = json.loads((ROOT / "hw/soc/pnr/alu-hard-bits-input.lock.json").read_text())
    pin = lock["dependencies"][path]
    raw = (ROOT / path).read_bytes()
    assert matches_dispatch_update(raw, pin)
    assert not matches_dispatch_update(raw.replace(b"cloud-*", b"*"), pin)
    assert not matches_dispatch_update(raw.replace(b"jobs:", b"changed_jobs:"), pin)
