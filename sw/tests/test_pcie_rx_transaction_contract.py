# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Bounded public-port RX transaction comparison, independent of same-cycle equivalence."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_chip_timing_equivalence import REFERENCES, pin
from check_pcie_integrity import tool_environment
from check_pcie_rx_flow import COMMON
from cocotb_icarus_runtime import prepare_runtime
from cocotb_results import count_results

FIXTURES = ROOT / "sw/tests/fixtures/pcie_chip_timing"
LIVE = ROOT / "hw/soc/rtl" / REFERENCES["rx"][3]
H, D = 0x0202, 0x004004  # Two posted/nonposted slots, completer-only, eight DW.


def record(source, out, buffered=False):
    top = "soc_pcie_buffered_flow_packets" if buffered else "soc_pcie_rx_credit"
    sources = [source]
    if buffered:
        sources = [source if name == "soc_pcie_rx_credit" else LIVE.parent / (name + ".v")
                   for name in COMMON]
    before = {path: pin(path) for path in sources}
    compiler = Path(shutil.which("iverilog") or ROOT / "hw/soc/tools/oss-cad-suite/bin/iverilog")
    tools, _, _ = prepare_runtime(compiler.parent, out / "bin")
    bench = ROOT / "hw/soc/tb/cocotb" / ("Makefile." + top)
    xml, trace = out / "results.xml", out / "trace.json"
    command = ["make", "-f", str(bench), "--no-print-directory",
               "COCOTB_TEST_MODULES=test_pcie_rx_transaction_contract",
               "VERILOG_SOURCES=" + " ".join(map(str, sources)),
               f"SIM_BUILD={out / 'sim'}", f"COCOTB_RESULTS_FILE={xml}",
               "EXTRA_COMPILE_ARGS=-DSYNTHESIS" + ("" if buffered else " -Psoc_pcie_rx_credit.COMPLETER_ONLY=1")]
    with (out / "sim.log").open("w") as log:
        rc = subprocess.run(command, cwd=out, stdout=log, stderr=subprocess.STDOUT,
                            env={**tool_environment(tools), "RX_TRACE": str(trace)}, timeout=90)
    assert rc.returncode == 0, (out / "sim.log").read_text()[-4000:]
    assert count_results([xml]) == (1, 0, 0) and {path: pin(path) for path in sources} == before
    (out / "inputs.json").write_text(json.dumps({str(k): v for k, v in before.items()}, indent=2) + "\n")
    return json.loads(trace.read_text())


@pytest.fixture(scope="module")
def frozen(tmp_path_factory):
    source = FIXTURES / REFERENCES["rx"][0]
    assert pin(source) == REFERENCES["rx"][1]
    return record(source, tmp_path_factory.mktemp("frozen-rx"))


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    return record(LIVE, tmp_path_factory.mktemp("live-rx"))


def check_ownership(reference, actual):
    assert actual["accepted"] == reference["accepted"] and len(actual["accepted"]) == 181
    assert actual["frames"] == reference["frames"] == reference["expected_frames"], "RX_FRAME_DATA_ORDER"
    assert actual["interrupted_output"] == reference["expected_frames"][1][2][:6], "RX_RESET_PREFIX"
    assert actual["releases"] == reference["releases"] == [[0, 2], [1, 0], [1, 0]], "RX_RELEASE"
    assert actual["flags"] == reference["flags"] == [[0, 0], [1, 1], [0, 0]], "RX_RECOVERY"
    assert actual["credit_changes"] == reference["credit_changes"] == [
        [H, D], [H+1, D+2], [H+0x101, D+2], [H, D], [H+0x100, D]], "RX_CREDIT_LIMIT"
    # Public state at transaction boundaries: queue, per-class occupancy,
    # header and data limits, protocol error, recovery request, number of drops.
    expected = {
        "reset": [0, 0, H, D, 0, 0, 0],
        "queued": [3, 0x102, H, D, 0, 0, 0],
        "accepted": [2, 0x101, H+1, D+2, 0, 0, 0],
        "duplicate": [1, 1, H+1, D+2, 0, 0, 0],
        "rejected": [0, 0, H+1, D+2, 0, 0, 0],
        "nonposted": [0, 0, H+0x101, D+2, 0, 0, 0],
        "short_drop": [0, 0, H+0x101, D+2, 1, 1, 1],
        "recovery": [0, 0, H+0x101, D+2, 1, 1, 2],
        "link_down": [0, 0, H, D, 0, 0, 2],
        "interrupted": [1, 1, H, D, 0, 0, 2],
        "restart": [0, 0, H, D, 0, 0, 2],
        "sentinel": [0, 0, H+0x100, D, 0, 0, 2],
    }
    assert actual["checkpoints"] == reference["checkpoints"] == expected
    assert actual["input_stalls"] > 0 and actual["output_stalls"] > 0


def test_matched_transaction_ownership(frozen, live):
    check_ownership(frozen["ownership"], frozen["ownership"])
    check_ownership(frozen["ownership"], live["ownership"])


def test_dllp_arrival_contents_and_accounting(frozen, live):
    ref, candidate = frozen["dllp_arrival"], live["dllp_arrival"]
    assert ref["drive"] == candidate["drive"] and ref["accept_cycles"] == candidate["accept_cycles"]
    assert ref["accepted"] == candidate["accepted"] and len(ref["accepted"]) == 24
    for trace in (ref, candidate):
        assert sorted(trace["frames"]) == sorted(ref["expected_frames"])
        assert trace["checkpoints"] == {"drained": [0, 0, H+0x100, D, 0, 0, 0]}
        assert trace["releases"] == [[1, 0]] and trace["flags"] == [[0, 0]]
        assert trace["credit_changes"] == [[H, D], [H+0x100, D]]


def test_dllp_arrival_preserves_combined_frame_order(frozen, live):
    ref, candidate = frozen["dllp_arrival"], live["dllp_arrival"]
    assert ref["drive"] == candidate["drive"] and ref["accept_cycles"] == candidate["accept_cycles"]
    assert ref["frames"] == ref["expected_frames"]
    assert candidate["frames"] == ref["frames"], "RX_TLP_DLLP_ORDER"


@pytest.fixture(scope="module")
def wired_receivers(tmp_path_factory):
    source = FIXTURES / REFERENCES["rx"][0]
    assert pin(source) == REFERENCES["rx"][1]
    ref = record(source, tmp_path_factory.mktemp("wired-frozen"), buffered=True)
    gate = record(LIVE, tmp_path_factory.mktemp("wired-live"), buffered=True)
    assert gate["initial_tx"] == ref["initial_tx"] and ref["initial_tx"]
    assert gate["drive"] == ref["drive"]
    assert gate["accepted"] == ref["accepted"] and len(ref["accepted"]) == 24
    return ref, gate


def test_same_packets_with_wired_consumer(wired_receivers):
    ref, gate = wired_receivers
    expected = []
    for kind, data in enumerate(ref["expected"]):
        data = bytes.fromhex(data)
        expected.extend([kind, int(i == 0), int(i == len(data)-1), v] for i, v in enumerate(data))
    for trace in (ref, gate):
        assert [beat[1:] for beat in trace["queue"]] == expected, "WIRED_RX_ORDER"
    # ACK/NAK and all outbound TLPs, including replay markers and complete bytes.
    def packet_responses(trace):
        return [f for f in trace["tx"] if f[0] == 0 or int(f[2][:2], 16) in (0x00, 0x10)]
    assert packet_responses(gate) == packet_responses(ref) and len(packet_responses(ref)) == 2


def test_wired_transmit_including_refresh_order(wired_receivers):
    ref, gate = wired_receivers
    assert gate["tx"] == ref["tx"], "WIRED_TX_ORDER"


@pytest.mark.parametrize("old,new,reason", [
    (": tlp_byte;", ": (tlp_byte ^ 8'h01);", "RX_FRAME_DATA_ORDER"),
    ("if(packet_accepted_i) begin", "if(packet_accepted_i || packet_duplicate_i) begin", "RX_RELEASE"),
    ("recovery_request_o<=1;", "recovery_request_o<=0;", "RX_RECOVERY"),
])
def test_transaction_fault_controls(tmp_path, frozen, old, new, reason):
    source = LIVE.read_text()
    assert source.count(old) == 1
    mutant = tmp_path / "mutant.v"
    mutant.write_text(source.replace(old, new))
    trace = record(mutant, tmp_path)
    with pytest.raises(AssertionError, match=reason):
        check_ownership(frozen["ownership"], trace["ownership"])
