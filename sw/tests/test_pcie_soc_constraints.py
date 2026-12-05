# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Mutate actual mapped whole-chip register connections, not a synthetic graph."""

import gzip
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from pcie_soc_constraints import bind, render
from prepare_pcie_mainchip_pnr import prepare


def fixture():
    return json.loads(gzip.decompress((ROOT / "sw/tests/fixtures/pcie_apb_cdc/soc-registers.json.gz").read_bytes()))


def test_actual_four_clock_register_inventory():
    m = fixture()
    sdc, inv = render(m, (ROOT / "hw/soc/sta/ibex.sdc.in").read_text())
    assert {k: len(v) for k, v in inv.items()} == dict(
        request=49, response=33, destination=49, source=33,
        request_sync=2, acknowledgement_sync=2)
    assert "set_clock_groups" not in sdc
    assert "set_max_delay -ignore_clock_latency 16.0 -from $packet_request_launch" in sdc
    assert "set_max_delay -ignore_clock_latency 3.2 -from $packet_response_launch" in sdc


@pytest.mark.parametrize("name,change,error", [
    ("pcie_rx_eop_i", None, "missing=.*pcie_rx_eop_i"),
    ("pcie_tx_valid_o", {"direction": "input"}, "Expected timing port pcie_tx_valid_o"),
    ("pcie_tx_data_o", {"bits": [39]}, "Expected timing port pcie_tx_data_o"),
    ("pcie_rx_data_i", {"upto": 1}, "Expected timing port pcie_rx_data_i"),
    ("pcie_function_id_i", {"offset": 1}, "Expected timing port pcie_function_id_i"),
    ("pcie_unknown_i", {"direction": "input", "bits": [999]}, "extra=.*pcie_unknown_i"),
    ("eth_gtx_clk_o", None, "Expected timing port eth_gtx_clk_o"),
    ("eth_rxd_i", {"bits": [10]}, "Expected timing port eth_rxd_i"),
])
def test_missing_or_incompatible_timing_port_rejected(name, change, error):
    module = fixture()
    if change is None:
        del module["ports"][name]
    else:
        module["ports"].setdefault(name, {}).update(change)
    with pytest.raises(ValueError, match=error):
        render(module, (ROOT / "hw/soc/sta/ibex.sdc.in").read_text())


def test_preparation_checks_actual_verilog_port_declarations(tmp_path):
    # Project only the public interface and placed macros into write_verilog
    # syntax. The register binding in the JSON comes from the real mapped top.
    module = fixture()
    ports = module["ports"]
    lines = ["module soc_top(" + ", ".join(ports) + ");"]
    for name, port in ports.items():
        width = len(port["bits"])
        vector = f" [{width - 1}:0]" if width > 1 else ""
        lines.append(f"{port['direction']}{vector} {name};")
    config = json.loads((ROOT / "hw/soc/pnr/config-interfaces-mbist-logicrom.json").read_text())
    for master, macro in config["MACROS"].items():
        for name in macro["instances"]:
            module["cells"][name] = {"type": master, "port_directions": {}, "connections": {}}
            lines.append(f"{master} \\{name} ();")
    text = "\n".join([*lines, "endmodule", ""])
    mapped = tmp_path / "mapped.json"
    mapped.write_text(json.dumps({"modules": {"soc_top": module}}))
    netlist = tmp_path / "mapped.v"
    netlist.write_text(text)
    result = prepare(mapped, netlist, tmp_path / "good")
    assert result["top_ports"].keys() == ports.keys()
    assert result["top_ports"]["pcie_rx_data_i"] == {"direction": "input", "left": 7, "right": 0}
    assert not result["physical_timing_acceptance"]

    faults = [
        ("output pcie_tx_valid_o;", "input pcie_tx_valid_o;", "differs.*pcie_tx_valid_o"),
        ("input [7:0] pcie_rx_data_i;", "input [0:7] pcie_rx_data_i;", "differs.*pcie_rx_data_i"),
        ("input pcie_rx_eop_i;", "/* input pcie_rx_eop_i; */", "Missing.*pcie_rx_eop_i"),
        ("output eth_gtx_clk_o;", "output eth_gtx_clk_o;\noutput eth_gtx_clk_o;", "Duplicate.*eth_gtx_clk_o"),
        ("gpio_oe_o,", "gpio_o,", "soc_top port list differs"),
    ]
    for original, replacement, error in faults:
        assert text.count(original) == 1
        netlist.write_text(text.replace(original, replacement))
        out = tmp_path / "invalid"
        with pytest.raises(ValueError, match=error):
            prepare(mapped, netlist, out)
        assert not out.exists()


@pytest.mark.parametrize("fault", ["clock_alias", "wrong_launch_clock", "broken_sync", "missing_driver", "aliased_payload"])
def test_actual_chip_pin_faults_are_rejected(fault):
    m = fixture()
    inv = bind(m)
    if fault == "clock_alias":
        m["ports"]["pcie_clk_i"]["bits"] = m["ports"]["clk_i"]["bits"]
    elif fault == "wrong_launch_clock":
        m["cells"][inv["request"][0]["cell"]]["connections"]["CLK"] = m["ports"]["clk_i"]["bits"]
    elif fault == "broken_sync":
        m["cells"][inv["request_sync"][1]["cell"]]["connections"]["D"] = ["0"]
    elif fault == "missing_driver":
        del m["cells"][inv["response"][0]["cell"]]
    else:
        bits = m["netnames"]["u_pcie_cdc.request_payload"]["bits"]
        bits[1] = bits[0]
    with pytest.raises(ValueError):
        bind(m)


def test_legacy_sta_rejects_packet_clock_before_loading_tools(tmp_path):
    (tmp_path / "soc_top.sta.v").write_text("module soc_top(pcie_clk_i);\n  input pcie_clk_i;\nendmodule\n")
    result = subprocess.run(["bash", str(ROOT / "hw/soc/flow/sta_soc_top.sh"), "20", str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 2
    assert "legacy single-clock STA refused" in result.stderr


def test_invalid_packet_synthesis_profile_fails_before_output_creation(tmp_path):
    import os

    env = dict(os.environ, SOC_PCIE_PROFILE="serial-phy-is-not-implemented")
    out = tmp_path / "must-not-exist"
    result = subprocess.run(["bash", str(ROOT / "hw/soc/flow/syn_soc_top.sh"), "4", str(out)], env=env, capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 2
    assert "SOC_PCIE_PROFILE must be" in result.stderr
    assert not out.exists()
