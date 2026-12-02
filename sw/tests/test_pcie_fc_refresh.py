# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Check public packet, ACK and credit handshakes with the repository simulator."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_integrity import tool_environment
from check_pcie_chip_timing_equivalence import REFERENCES, pin
from check_pcie_credit_equivalence import REFERENCE as SERIAL_CREDIT, REFERENCE_SHA as SERIAL_CREDIT_SHA
from check_pcie_rx_flow import COMMON
from cocotb_icarus_runtime import prepare_runtime
from cocotb_results import count_results

RTL = ROOT / "hw/soc/rtl/pcie"
FC = "soc_pcie_fc_tx"
BUFFERED = "soc_pcie_buffered_flow_packets"
RX = "soc_pcie_rx_credit"
CREDIT = "soc_pcie_credit_tx"
REPLAY = "soc_pcie_replay_tx"


def simulate(top, out, candidate=None, failure=None, module="test_pcie_fc_refresh", case_name="credit_service",
             parameters=None):
    compiler = Path(shutil.which("iverilog") or ROOT / "hw/soc/tools/oss-cad-suite/bin/iverilog")
    tools, _, _ = prepare_runtime(compiler.parent, out / "bin")
    names = {BUFFERED: COMMON, FC: ("soc_pcie_crc16_byte", FC), RX: (RX,),
             CREDIT: (CREDIT,), REPLAY: ("soc_pcie_crc32_byte", REPLAY)}[top]
    if candidate is not None:
        assert names.count(candidate.stem) == 1, f"Source is outside the selected top: {candidate.name}"
    sources = [candidate if candidate is not None and name == candidate.stem else RTL / (name + ".v") for name in names]
    xml = out / "results.xml"
    cmd = ["make", "-f", str(ROOT / "hw/soc/tb/cocotb" / ("Makefile." + top)), "--no-print-directory",
           "COCOTB_TEST_MODULES=" + module, "VERILOG_SOURCES=" + " ".join(map(str, sources)),
           "SIM_BUILD=" + str(out / "sim"), "COCOTB_RESULTS_FILE=" + str(xml)]
    if top == RX:
        parameters = {"COMPLETER_ONLY": 1}
    if parameters:
        cmd.append("EXTRA_COMPILE_ARGS=" + " ".join(f"-P{top}.{key}={value}" for key, value in parameters.items()))
    with (out / "sim.log").open("w") as log:
        result = subprocess.run(cmd, env=tool_environment(tools), cwd=out, stdout=log,
                                stderr=subprocess.STDOUT, timeout=90)
    diagnostic = (out / "sim.log").read_text()[-4500:]
    counts = count_results([xml])
    case, = ET.parse(xml).getroot().iter("testcase")
    assert (case.get("classname"), case.get("name")) == (module, case_name)
    if failure is None:
        assert result.returncode == 0 and counts == (1, 0, 0), diagnostic
    else:
        assert result.returncode != 0 and counts == (0, 1, 0), diagnostic
        error = case.find("failure")
        assert error is not None and error.get("error_type") == "AssertionError", diagnostic
        assert error.get("error_msg", "").split(maxsplit=1)[:1] == [failure], diagnostic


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


def held_trace(top, out, candidate=None, failure=None, parameters=None):
    simulate(top, out, candidate=candidate, failure=failure, parameters=parameters,
             module="test_pcie_held_events", case_name="held_transactions")
    if failure is None:
        payload, = [s.split("PCIE_ACCEPTED_TRACE ", 1)[1] for s in (out / "sim.log").read_text().splitlines()
                    if "PCIE_ACCEPTED_TRACE " in s]
        return json.loads(payload)


def archived_copy(source, expected_digest, destination):
    assert pin(source) == expected_digest
    shutil.copyfile(source, destination)
    assert pin(destination) == expected_digest
    return destination


def require_replay_edges(trace, live):
    if live:
        expected = [[0, 0, 35, 45], [0, 0, 455, 465], [4095, 1, 485, 495]]
    else:
        expected = [[0, 0, 35, 35], [0, 0, 435, 435], [4095, 1, 455, 455]]
    assert trace == expected, "ACK_ACCEPTANCE_TIMESTAMPS"


@pytest.mark.parametrize("parameters", [{}, {"DEPTH": 3, "MAX_BYTES": 22, "TIMEOUT_CYCLES": 2}])
def test_held_replay_acceptance(tmp_path, parameters):
    filename, sha, _, _ = REFERENCES["replay"]
    directory = ROOT / "sw/tests/fixtures/pcie_chip_timing"
    for name, source, digest in [
        ("serial", directory / filename, sha),
        ("stored", directory / "pre-residue-replay-20261017.v", "a745b57c0eec0e03d687d034f847e25233fc85ccbb242eca51b754656dff78dc"),
        ("live", None, None),
    ]:
        out = tmp_path / name
        out.mkdir()
        candidate = archived_copy(source, digest, out / (REPLAY + ".v")) if source else None
        trace = held_trace(REPLAY, out, candidate, parameters=parameters)
        require_replay_edges(trace, live=name == "live")


def test_tardy_ack_with_identical_transfers(tmp_path):
    source = (RTL / (REPLAY + ".v")).read_text()
    anchor = "assign ack_ready_o=rst_ni && link_up_i && ack_observed"
    assert source.count(anchor) == 1
    candidate = tmp_path / (REPLAY + ".v")
    candidate.write_text(source.replace(anchor, "reg observed_q; always @(posedge clk_i or negedge rst_ni) "
                                        "if (!rst_ni) observed_q<=0; else observed_q<=link_up_i && ack_observed;\n    "
                                        + anchor + " && observed_q"))
    trace = held_trace(REPLAY, tmp_path, candidate)
    assert [(seq, nak, taken-offered) for seq, nak, offered, taken in trace] == [(0, 0, 20), (0, 0, 20), (4095, 1, 20)]
    with pytest.raises(AssertionError, match="ACK_ACCEPTANCE_TIMESTAMPS"):
        require_replay_edges(trace, live=True)


def test_held_credit_acceptance(tmp_path):
    for name, source, digest in [
        ("serial", SERIAL_CREDIT, SERIAL_CREDIT_SHA),
        ("parallel", SERIAL_CREDIT.with_name("parallel-credit.v"), "8867818f6fc6cc9b46fe11ef3702296a08fe6bdbe1b9588a493c4aaddb57ea5f"),
        ("live", None, None),
    ]:
        out = tmp_path / name
        out.mkdir()
        candidate = archived_copy(source, digest, out / (CREDIT + ".v")) if source else None
        trace = held_trace(CREDIT, out, candidate)
        live = name == "live"
        application_delay = 20 if live else 0
        limits = [[25, [1, 0, 0], [2, 0, 0]], [35, [1, 1, 0], [2, 1, 0]], [45, [1, 1, 1], [2, 1, 3]],
                  [215, [1, 2, 1], [2, 2, 3]], [265, [2, 2, 1], [5, 2, 3]]]
        expected = [[ns + application_delay, h, d] for ns, h, d in limits]
        # A reset on the next edge flushes the last in-flight live update.
        if not live:
            expected.append([675, [3, 2, 1], [7, 2, 3]])
        expected.append([685, [0, 0, 0], [0, 0, 0]])
        new_epoch = [[725, [0, 0, 1], [0, 0, 2]], [735, [0, 2, 1], [0, 2, 2]], [745, [3, 2, 1], [1, 2, 2]]]
        assert trace["limits"] == expected + [[ns + application_delay, h, d] for ns, h, d in new_epoch]
        assert trace["init"] == [[85 + application_delay, 1], [685, 0], [775 + application_delay, 1]]
        granted = [125, 305, 415, 515, 615, 815] if live else [95, 275, 395, 495, 595, 785]
        requests = [(2, 0, 5, 0), (18, 0, 5, 0), (40, 2, 9, 0),
                    (50, 1, 4, 0), (60, 0, 5, 1), (70, 1, 4, 0)]
        assert trace["transfers"] == [[offer, ns, cls, dw, replay]
                                      for (offer, cls, dw, replay), ns in zip(requests, granted)]


@pytest.mark.parametrize(("top", "anchor", "wrong", "reason"), [
    (REPLAY, "if(ack_allowed) begin", "if(ack_allowed || ack_delta_q==12'd1) begin", "STARTUP_FUTURE_ACK"),
    (CREDIT, "32'(request_class)==c", "32'(request_class)==(c+1)%3", "CREDIT_HEADER_DEBIT"),
    (CREDIT, "verdict<=all_seen && confirmed && local_init_done_i",
     "verdict<=all_seen && local_init_done_i", "CREDIT_EARLY_GRANT"),
])
def test_held_transaction_fault(tmp_path, top, anchor, wrong, reason):
    text = (RTL / (top + ".v")).read_text()
    assert text.count(anchor) == 1 and wrong != anchor
    candidate = tmp_path / (top + ".v")
    candidate.write_text(text.replace(anchor, wrong))
    held_trace(top, tmp_path, candidate, failure=reason)


@pytest.mark.parametrize("wrong_pool", [False, True])
def test_buffered_held_reservation(tmp_path, wrong_pool):
    if wrong_pool:
        source = (RTL / (CREDIT + ".v")).read_text()
        anchor = "reserve_replay_i || (header_ok && data_ok)"
        assert source.count(anchor) == 1
        candidate = tmp_path / (CREDIT + ".v")
        candidate.write_text(source.replace(anchor, "reserve_replay_i || (class_header_ok[0] && class_data_ok[0])"))
        held_trace(BUFFERED, tmp_path, candidate, failure="INTEGRATED_CREDIT_OVERDRAW")
    else:
        trace = held_trace(BUFFERED, tmp_path)
        posted, cpl = trace["updates"]
        assert posted[1:] == [0, 2, 3] and cpl[1:] == [2, 2, 2]
        first, second = trace["reservations"]
        assert first[1] < second[0] < posted[0] < cpl[0]
        assert [limits for _, limits in trace["limits"]] == [[0, 0], [1, 1], [2, 2]]
        # The monitor samples limits before each rising edge. The new
        # registered value is first sampled one clock after application.
        assert trace["limits"][-1][0] == cpl[0] + 30
        assert second[1] == cpl[0] + 40


@pytest.mark.parametrize(("replacement", "reason"), [
    (None, None),
    ("coincident_eop", "ACK_SAME_EDGE_FUTURE"),
    ("delayed_eop", "ACK_NEXT_EDGE_RETIRES"),
])
def test_ack_delivery_frontier(tmp_path, replacement, reason):
    candidate = None
    if replacement:
        original = RTL / "soc_pcie_replay_tx.v"
        anchor = "wire current_ack_allowed=ack_delta==0 || (ack_delta<=12'(sent_count) && ack_delta!=0);"
        source = original.read_text()
        assert source.count(anchor) == 1
        candidate = tmp_path / original.name
        if replacement == "coincident_eop":
            changed = anchor.replace("12'(sent_count)", "(12'(sent_count) + 12'(original_eop_i))")
        else:
            changed = ("reg late_eop; always @(posedge clk_i or negedge rst_ni) "
                       "if (!rst_ni) late_eop<=0; else late_eop<=link_up_i && original_eop_i;\n    "
                       + anchor.replace("ack_delta!=0", "ack_delta!=0 && !(late_eop && ack_delta==12'(sent_count))"))
        candidate.write_text(source.replace(anchor, changed))
    simulate(BUFFERED, tmp_path, candidate=candidate, failure=reason,
             module="test_pcie_ack_edge", case_name="ack_at_delivery_frontier")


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
