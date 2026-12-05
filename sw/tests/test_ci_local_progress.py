# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""The normal CI driver must identify an in-flight command before it returns."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import pytest


DRIVER = Path(__file__).resolve().parents[2] / "scripts/ci_local.sh"


@pytest.mark.parametrize("outcome,exit_code", [("pass", 0), ("intentional fault", 1)])
def test_running_suite_receipt_and_terminal_verdict(tmp_path, outcome, exit_code):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy2(DRIVER, scripts)
    tests = tmp_path / "sw/tests"
    tests.mkdir(parents=True)
    (tests / "test_witness.py").write_text(
        "from pathlib import Path\n\n"
        "def test_witness():\n"
        "    Path('entered').touch()\n"
        "    with Path('release').open() as gate:\n"
        "        assert gate.readline().strip() == 'pass', 'intentional witness failure'\n"
    )
    fifo = tmp_path / "release"
    os.mkfifo(fifo)
    log = tmp_path / "driver.log"
    env = dict(os.environ, PY=sys.executable, PYTEST_ADDOPTS="", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    with open(os.open(fifo, os.O_RDWR), "wb", buffering=0) as release, log.open("w") as output:
        proc = subprocess.Popen(["bash", "scripts/ci_local.sh", "suite"], cwd=tmp_path,
                                env=env, stdout=output, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 25
            while not (tmp_path / "entered").exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            assert (tmp_path / "entered").exists() and proc.poll() is None, log.read_text()
            before = log.read_text()
            match = re.search(r"^  start the whole pytest suite \(scripts/ci_local\.sh:(\d+)\)\n", before, re.M)
            assert match, before
            call = DRIVER.read_text().splitlines()[int(match[1]) - 1]
            assert 'run "the whole pytest suite" "$PY" -m pytest sw/tests -q -rs' in call
            assert " passed," not in before and "FAIL" not in before
        finally:
            release.write((outcome + "\n").encode())
            proc.wait(timeout=25)
    assert proc.returncode == exit_code
    verdict = log.read_text()
    if exit_code:
        assert "FAIL (exit 1)" in verdict and "intentional witness failure" in verdict
        assert "0 passed, 1 failed, 0 skipped" in verdict
    else:
        assert "1 passed, 0 failed, 0 skipped" in verdict
