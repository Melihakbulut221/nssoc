# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Run public-port UpdateFC and buffered traffic checks via the repository simulator."""

from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_integrity import tool_environment
from check_pcie_rx_flow import COMMON
from cocotb_icarus_runtime import prepare_runtime
from cocotb_results import count_results

RTL = ROOT / "hw/soc/rtl/pcie"
FC = "soc_pcie_fc_tx"
BUFFERED = "soc_pcie_buffered_flow_packets"
RX = "soc_pcie_rx_credit"


def simulate(top, out, candidate=None, failure=None, module="test_pcie_fc_refresh", case_name="credit_service"):
    compiler = Path(shutil.which("iverilog") or ROOT / "hw/soc/tools/oss-cad-suite/bin/iverilog")
    tools, _, _ = prepare_runtime(compiler.parent, out / "bin")
    names = {BUFFERED: COMMON, FC: ("soc_pcie_crc16_byte", FC), RX: (RX,)}[top]
    sources = [candidate if candidate is not None and name == candidate.stem else RTL / (name + ".v") for name in names]
    xml = out / "results.xml"
    cmd = ["make", "-f", str(ROOT / "hw/soc/tb/cocotb" / ("Makefile." + top)), "--no-print-directory",
           "COCOTB_TEST_MODULES=" + module, "VERILOG_SOURCES=" + " ".join(map(str, sources)),
           "SIM_BUILD=" + str(out / "sim"), "COCOTB_RESULTS_FILE=" + str(xml)]
    if top == RX:
        cmd.append("EXTRA_COMPILE_ARGS=-Psoc_pcie_rx_credit.COMPLETER_ONLY=1")
    with (out / "sim.log").open("w") as log:
        result = subprocess.run(cmd, env=tool_environment(tools), cwd=out, stdout=log,
                                stderr=subprocess.STDOUT, timeout=90)
    diagnostic = (out / "sim.log").read_text()[-4500:]
    counts = count_results([xml])
    case, = ET.parse(xml).getroot().iter("testcase")
    assert case.get("name") == case_name
    if failure is None:
        assert result.returncode == 0 and counts == (1, 0, 0), diagnostic
    else:
        assert result.returncode != 0 and counts == (0, 1, 0), diagnostic
        assert failure in case.find("failure").attrib.get("error_msg", ""), diagnostic


@pytest.mark.parametrize("top", [FC, BUFFERED, RX])
def test_credit_service(tmp_path, top):
    simulate(top, tmp_path)


@pytest.mark.parametrize(("top", "target", "before", "after", "reason"), [
    (FC, FC, "class_index<=0;refresh_round<=1;", "class_index<=2;refresh_round<=1;",
     "FC_REFRESH_DEADLINE"),
    (BUFFERED, FC, "class_index<=0;refresh_round<=1;", "class_index<=2;refresh_round<=1;",
     "PACKET_REFRESH"),
    (FC, FC, "if(!active) begin crc<=16'hffff;",
     "if(tx_valid_o && tx_eop_o && !tx_ready_i && frame_phase==2 && frame_class==2 && refresh_round) "
     "begin refresh<=0;refresh_round<=0;end " + "if(!active) begin crc<=16'hffff;",
     "FC_TIMER_ACCEPTED_EOP"),
    (BUFFERED, FC, "header<=current_header;",
     "header<=current_header + ((phase==2 && class_index==0) ? 8'd1 : 8'd0);",
     "PACKET_CREDIT_BEFORE_RELEASE"),
    (RX, RX, "output_active ? output_dllp : dllp_pending;",
     "output_active ? output_dllp : (dllp_pending && qcount==0);", "RX_ARB_FRAME_ORDER"),
])
def test_credit_service_faults(tmp_path, top, target, before, after, reason):
    source = (RTL / (target + ".v")).read_text()
    assert source.count(before) == 1
    mutant = tmp_path / (target + ".v")
    mutant.write_text(source.replace(before, after))
    simulate(top, tmp_path, candidate=mutant, failure=reason)


def test_integrated_ack_service(tmp_path):
    simulate(BUFFERED, tmp_path, module="test_pcie_ack_service", case_name="ack_service")


@pytest.mark.parametrize(("module", "old", "new", "reason"), [
    (BUFFERED, "tlp_eop_taken=tx_valid_o && tx_ready_i && tx_eop_o && !tx_dllp_o",
     "tlp_eop_taken=arb_valid && arb_ready && arb_eop && !arb_dllp", "ACK_BEFORE_WIRE_EOP"),
    ("soc_pcie_dllp_rx", "if(ack_valid_o && ack_ready_i) ack_valid_o<=0;",
     "if(ack_valid_o) ack_valid_o<=0;", "ACK_HELD_PAYLOAD"),
    ("soc_pcie_replay_tx", "replay_left<=sent_count;", "replay_left<=1;", "NAK_REPLAY_ORDER_OR_BYTES"),
])
def test_integrated_ack_service_fault(tmp_path, module, old, new, reason):
    text = (RTL / (module + ".v")).read_text()
    assert text.count(old) == 1 and old != new
    mutant = tmp_path / (module + ".v")
    mutant.write_text(text.replace(old, new))
    simulate(BUFFERED, tmp_path, candidate=mutant, failure=reason,
             module="test_pcie_ack_service", case_name="ack_service")
