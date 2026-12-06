# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Real reset-cone induction and asynchronous/latency fault counterexamples."""

import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_packet_reset import REFERENCE_SHA, base_case_mismatches, run
from cocotb_icarus_runtime import prepare_runtime


@pytest.fixture
def yosys():
    yosys = Path(shutil.which("yosys") or ROOT / "hw/soc/tools/oss-cad-suite/bin/yosys")
    assert yosys.is_file(), "Actual Yosys required; no skipped proof"
    return yosys


COMMON_FAULTS = [None, "synchronous_assertion", "early_release", "wrong_reset_state", "clock_gated_output"]


@pytest.mark.parametrize("historical,fault",
                         [(True, fault) for fault in COMMON_FAULTS] +
                         [(False, fault) for fault in COMMON_FAULTS +
                          ["early_leaf", "wrong_packet_clock", "bypass_packet_leaf"]])
def test_packet_reset_after_por(tmp_path, yosys, historical, fault):
    top = ROOT / "hw/soc/rtl/soc_top.v"
    if historical:
        # Verbatim async/sync branches plus original license from 97a2f48.
        # The October reset-proof.json pins the full soc_top file.
        top = ROOT / "sw/tests/fixtures/pcie_chip_timing/packet-reset-branches-97a2f48.vh"
        assert hashlib.sha256(top.read_bytes()).hexdigest() == "13ce0b215d4c90738c321524fd52543bb4e3deee284c0abdd1f34a48ccf9ff5e"
    out = tmp_path / "proof"
    result = run(top, out, yosys, fault, historical=historical)
    assert result["inputs_unchanged"] and result["returncode"] == 0
    assert result["comparison"] == ("historical_system_reset" if historical else "live_raw_reset_two_clocks")
    assert result["status"] == ("FAIL" if fault else "PASS_AFTER_POR")
    assert result["counterexample"] is (fault is not None)
    if fault:
        assert (out / "trace.vcd").stat().st_size > 0
        observable = {
            "synchronous_assertion": "release_state",
            "wrong_packet_clock": "release_state",
            "bypass_packet_leaf": "release_state",
            "early_leaf": "packet_leaf_n",
        }.get(fault, "packet_rst_n")
        assert observable in result["different_observables"]
    if fault == "bypass_packet_leaf":
        assert set(result["different_observables"]) <= {"packet_rst_n", "release_state"}
        log = (out / "proof.log").read_text()
        prefix, marker, _ = log.rpartition("model found for base case: FAIL!")
        assert marker and not base_case_mismatches(prefix, "rst_raw_n")
    if not historical and fault is None:
        check_stopped_clock_release(out)


def check_stopped_clock_release(out):
    fixtures = ROOT / "sw/tests/fixtures/pcie_chip_timing"
    old = (fixtures / "raw-packet-reset.v").read_bytes()
    assert hashlib.sha256(old).hexdigest() == REFERENCE_SHA
    legacy = out / "legacy.v"
    legacy.write_bytes(old.replace(b"module soc_pcie_packet_reset", b"module legacy", 1))
    compiler = Path(shutil.which("iverilog") or ROOT / "hw/soc/tools/oss-cad-suite/bin/iverilog")
    tools, _, _ = prepare_runtime(compiler.parent, out / "bin")
    binary = out / "reset.vvp"
    subprocess.run([tools / "iverilog", "-g2012", "-s", "edge_test", "-o", binary,
                    fixtures / "packet-reset-clock-trace.v", out / "gate.v", out / "gold.v", legacy],
                   check=True, timeout=20)
    sim = subprocess.run([tools / "vvp", binary], capture_output=True, text=True, check=True, timeout=20)
    (out / "reset-edges.log").write_text(sim.stdout)
    assert sim.stdout.splitlines().count("RESET_DIRECTED_PASS") == 1


@pytest.mark.parametrize("declared", [False, True])
def test_missing_reset_driver_is_a_tool_error(tmp_path, yosys, declared):
    source = (ROOT / "hw/soc/rtl/soc_top.v").read_text()
    anchor = "pcie_sys_rst_n <= rst_sys_n;"
    assert source.count(anchor) == 1
    top = tmp_path / "missing-driver.v"
    source = source.replace(anchor, "pcie_sys_rst_n <= missing_reset_driver;")
    if declared:
        marker = "reg [1:0] rst_sync;"
        assert source.count(marker) == 1
        source = source.replace(marker, marker + "\n  wire missing_reset_driver;")
    top.write_text(source)
    out = tmp_path / "proof"
    result = run(top, out, yosys)
    assert result["inputs_unchanged"] and result["returncode"] != 0
    assert result["status"] == "FAIL" and not result["counterexample"]
    log = (out / "proof.log").read_text()
    assert "missing_reset_driver" in log and ("has no driver" if declared else "implicitly declared") in log
    assert not (out / "trace.vcd").exists()


def test_disconnected_packet_instance_is_rejected(tmp_path, yosys):
    source = (ROOT / "hw/soc/rtl/soc_top.v").read_text()
    ports = ".clk_i(packet_clk),.rst_ni(packet_rst_n)"
    assert source.count(ports) == 1
    top = tmp_path / "wrong-reset-port.v"
    top.write_text(source.replace(ports, ".clk_i(packet_clk),.rst_ni(rst_sys_n)"))
    with pytest.raises(ValueError, match="instance clock/reset binding changed"):
        run(top, tmp_path / "proof", yosys)
