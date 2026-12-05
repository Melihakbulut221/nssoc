# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Exercise process-family discovery on Linux procfs trees without children files."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import timing_process_guard as guard


def stat_line(pid, parent):
    fields = ["S", str(parent)] + ["0"] * 48
    return f"{pid} (name with ) extra) " + " ".join(fields)


def mount_fixture(proc, options="rw"):
    (proc / "self").mkdir()
    (proc / "self/mountinfo").write_text(f"80 60 0:3 / /proc ro - proc proc {options}\n")
    (proc / "self/stat").write_text(stat_line(os.getpid(), 0))
    for pid, parent in ((101, 20), (102, 20), (999, 92)):
        directory = proc / str(pid)
        directory.mkdir()
        (directory / "stat").write_text(stat_line(pid, parent))
    return proc


def test_operation_uses_real_worker_and_grandchild():
    # The subprocess must be born on a non-main thread. Both descendants stay
    # alive on their input pipes until the assertions and cleanup have finished.
    program = """
import subprocess
import sys

with subprocess.Popen(
    [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
    stdin=subprocess.PIPE,
) as child:
    print(child.pid, flush=True)
    sys.stdin.buffer.read()
    child.stdin.close()
    child.wait(timeout=10)
"""
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker = executor.submit(
            subprocess.Popen, [sys.executable, "-c", program],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ).result(timeout=5)
    with worker:
        try:
            grandchild = int(worker.stdout.readline())
            direct = {p["pid"] for p in guard.children(os.getpid())}
            descendants = {p["pid"] for p in guard.descendants(guard.snapshot(worker.pid))}
            assert worker.pid in direct and grandchild not in direct
            assert descendants == {grandchild}
            assert grandchild in {p["pid"] for p in guard.descendants(guard.snapshot(os.getpid()))}
        finally:
            worker.stdin.close()
            assert worker.wait(timeout=12) == 0


@pytest.mark.parametrize("option", ["rw", "rw,hidepid=0", "rw,hidepid=off"])
def test_unrelated_pids_are_never_counted(tmp_path, option):
    assert guard._children_by_parent(20, mount_fixture(tmp_path, option)) == {101, 102}


@pytest.mark.parametrize("option", ["rw,hidepid=1", "rw,hidepid=2", "rw,hidepid=4", "rw,hidepid=invisible"])
def test_hidden_proc_rejected(tmp_path, option):
    with pytest.raises(guard.ProcessGuardError, match="restricted procfs"):
        guard._children_by_parent(20, mount_fixture(tmp_path, option))


def test_wrong_namespace_rejected(tmp_path):
    mount_fixture(tmp_path)
    (tmp_path / "self/stat").write_text(stat_line(os.getpid() + 1000, 1))
    with pytest.raises(guard.ProcessGuardError, match="different PID namespace"):
        guard._children_by_parent(20, tmp_path)


def test_unrelated_overmounted_pid_rejected(tmp_path):
    mount_fixture(tmp_path)
    with (tmp_path / "self/mountinfo").open("a") as stream:
        stream.write("81 80 0:4 /empty /proc/101 ro - tmpfs none rw\n")
    with pytest.raises(guard.ProcessGuardError, match="masked process entries"):
        guard._children_by_parent(20, tmp_path)


def test_stat_pid_inconsistent_rejected(tmp_path):
    mount_fixture(tmp_path)
    (tmp_path / "101/stat").write_text(stat_line(88, 20))
    with pytest.raises(guard.ProcessGuardError, match="Unexpected PID"):
        guard._children_by_parent(20, tmp_path)


def test_disappeared_pid_is_ignored_but_malformed_data_is_not(tmp_path):
    mount_fixture(tmp_path)
    (tmp_path / "104").mkdir()
    assert guard._children_by_parent(20, tmp_path) == {101, 102}
    (tmp_path / "104/stat").write_text("not valid")
    with pytest.raises(guard.ProcessGuardError, match="Malformed"):
        guard._children_by_parent(20, tmp_path)


def unreadable_fallback(monkeypatch, error):
    read_text = Path.read_text

    def read(path, *args, **kwargs):
        if path.name == "children":
            raise FileNotFoundError(str(path))
        if path.name == "mountinfo":
            raise error(str(path))
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    with pytest.raises(guard.ProcessGuardError, match="Cannot inspect process table"):
        guard.children(os.getpid())


def test_missing_mount_record_cannot_be_a_successful_empty_family(monkeypatch):
    unreadable_fallback(monkeypatch, FileNotFoundError)


def test_denied_process_table_fails_closed(monkeypatch):
    unreadable_fallback(monkeypatch, PermissionError)
