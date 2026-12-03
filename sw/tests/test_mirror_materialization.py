# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Check the public mirror's byte, mode, digest and generator failure contracts."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import gen_public_mirror as mirror


def test_file_backed_copy_matches_materialized_bytes_and_detects_damage(tmp_path, monkeypatch):
    source = tmp_path / "input"
    source.write_bytes(bytes(range(256)) + b"\x00\xff")
    rendered = b"replacement\n"
    sources = {"z/bin": source, "a.txt": rendered}
    monkeypatch.setattr(mirror, "executable_paths", lambda: {"z/bin"})
    destination = tmp_path / "copy"
    digest = hashlib.sha256()
    assert mirror.write(destination, sources, digest=digest) == 2
    assert digest.digest() == hashlib.sha256(
        b"a.txt" + rendered + b"z/bin" + source.read_bytes()
    ).digest()
    assert mirror.check(destination, sources) == []

    binary = destination / "z/bin"
    data = binary.read_bytes()
    binary.write_bytes(data[:-1] + b"\x01")
    binary.chmod(0o644)
    (destination / "a.txt").unlink()
    (destination / "extra").write_bytes(b"")
    assert set(mirror.check(destination, sources)) == {
        "missing: a.txt", "differs: z/bin", "not executable: z/bin",
        "not generated: extra",
    }


def test_ci_rejects_writer_failure_even_if_a_later_check_would_succeed(tmp_path):
    interpreter = tmp_path / "interpreter"
    calls = tmp_path / "calls"
    interpreter.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$MIRROR_TEST_CALLS"\n'
        'for arg do [ "$arg" = "--check" ] && exit 0; done\n'
        'exit 23\n'
    )
    interpreter.chmod(0o755)
    result = subprocess.run(
        ["bash", "scripts/ci_local.sh", "mirror"], cwd=ROOT,
        env={**os.environ, "PY": str(interpreter), "MIRROR_TEST_CALLS": str(calls)},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "mirror: writing files" in result.stdout
    assert "mirror: checking file contents" not in result.stdout
    assert "FAIL (exit 23)" in result.stdout
    assert len(calls.read_text().splitlines()) == 1
    assert "--check" not in calls.read_text()
