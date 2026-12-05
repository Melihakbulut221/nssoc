# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Run port-only PCIe simulations and check their sampled transaction times."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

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


def held_trace(top, out, candidate=None, failure=None, parameters=None):
    simulate(top, out, candidate=candidate, failure=failure, parameters=parameters,
             module="test_pcie_held_events", case_name="held_transactions")
    if failure is None:
        payload, = [s.split("PCIE_ACCEPTED_TRACE ", 1)[1] for s in (out / "sim.log").read_text().splitlines()
                    if "PCIE_ACCEPTED_TRACE " in s]
        return json.loads(payload)


def require_replay_edges(trace, live):
    if live:
        expected = [[0, 0, 35, 45], [0, 0, 455, 465], [4095, 1, 485, 495]]
    else:
        expected = [[0, 0, 35, 35], [0, 0, 435, 435], [4095, 1, 455, 455]]
    assert trace == expected, "ACK_ACCEPTANCE_TIMESTAMPS"


def require_credit_edges(trace, live):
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
