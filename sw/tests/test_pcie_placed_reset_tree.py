# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Connectivity controls for the October packet-SoC placement experiment."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "pcie_timing"))
from check_reset_tree import DRIVER, ROOT, verify


def designs():
    driver = f"( {DRIVER[0]} {DRIVER[1]} )"
    cell = "sg13g2_dfrbpq_1 + PLACED ( 1000 2000 ) N "
    cells = {DRIVER[0]: cell, "first": cell, "second": cell}
    nets = {ROOT: driver + " ( first RESET_B ) ( second RESET_B ) + USE SIGNAL ",
            "clk_i": "( PIN clk_i ) ( first CLK ) ( second CLK ) + USE CLOCK "}
    buf = "nssoc_reset_buf_0001"
    branch = "nssoc_reset_net_0001"
    candidate_cells = {**cells, buf: "sg13g2_buf_4 + PLACED ( 4000 2000 ) N "}
    candidate_nets = {**nets, ROOT: driver + f" ( {buf} A ) + USE SIGNAL ",
                      branch: f"( {buf} X ) ( first RESET_B ) ( second RESET_B ) + USE SIGNAL "}
    return (cells, nets, "same die"), (candidate_cells, candidate_nets, "same die")


def test_transparent_branch():
    result = verify(*designs(), expected_loads=2, expected_buffers=1)
    assert result["sinks_by_buffer_depth"] == {1: 2}
    assert (result["root_fanout"], result["maximum_branch_fanout"]) == (1, 2)


@pytest.mark.parametrize(("record", "old", "new", "failure"), [
    ("nssoc_reset_net_0001", "( first RESET_B )", "", "sinks or buffer branches"),
    ("nssoc_reset_net_0001", "second RESET_B", "first RESET_B", "sinks or buffer branches"),
    ("nssoc_reset_net_0001", "first RESET_B", "first D", "sinks or buffer branches"),
    ("nssoc_reset_net_0001", "0001 X", "0001 A", "wrong branch driver"),
    ("rst_sys_n", "0001 A", "0001 X", "wrong buffer input"),
    ("clk_i", "first CLK", "first D", "unrelated net"),
    ("nssoc_reset_buf_0001", "sg13g2_buf_4", "sg13g2_inv_4", "wrong buffer master"),
    ("second", "1000", "1480", "original component"),
])
def test_reject_wrong_connection_or_placement(record, old, new, failure):
    control, candidate = designs()
    table = candidate[0] if record in candidate[0] else candidate[1]
    assert table[record].count(old) == 1
    table[record] = table[record].replace(old, new)
    with pytest.raises(ValueError, match=failure):
        verify(control, candidate, expected_loads=2, expected_buffers=1)


def test_physical_export_keeps_positional_interface_and_exact_names(tmp_path):
    from placed_reset_experiment import canonical_netlist

    original, written, normalized = [tmp_path / name for name in ("ref.v", "written.v", "sta.v")]
    original.write_text("module soc_top(rx, tx);\n  input [1:0] rx;\n  output tx;\nendmodule\n")
    written.write_text("module soc_top (tx, rx);\n output tx;\n input [1:0] rx;\n" +
                       r" wire \path\\suffix ;" + "\nendmodule\n")
    canonical_netlist(written, normalized, original)
    assert normalized.read_text() == ("module soc_top(rx, tx);\n input [1:0] rx;\n output tx;\n" +
                                      r" wire \path\suffix ;" + "\nendmodule\n")
    written.write_text(written.read_text().replace("input [1:0] rx", "output [1:0] rx"))
    with pytest.raises(ValueError, match="port declaration"):
        canonical_netlist(written, normalized, original)
    written.write_text(written.read_text().replace(r"path\\suffix", r"path\suffix"))
    with pytest.raises(ValueError, match="non-invertible"):
        canonical_netlist(written, normalized, original)


def test_path_split_reconciles_native_arrival():
    from placed_reset_experiment import path_increments

    report = """Endpoint: cap (recovery check against rising-edge clock pcie_clk_i)
      0.000 0.000 ^ launch/CLK (flop)
      2.125 2.125 ^ launch/Q (flop)
      0.375 2.500 ^ cap/RESET_B (flop)
      2.500 data arrival time
      -1.250 slack (VIOLATED)
"""
    assert path_increments(report) == {"arrival_ns": 2.5, "cell_ns": 2.125, "wire_ns": 0.375, "slack_ns": -1.25}
    with pytest.raises(ValueError, match="do not reproduce"):
        path_increments(report.replace("0.375 2.500", "0.000 2.500"))


def test_estimated_spef_requires_original_units_and_each_added_net(tmp_path):
    from placed_reset_experiment import reset_wire_caps

    spef = tmp_path / "estimated.spef"
    original = ("*C_UNIT 1 PF\n*D_NET rst_sys_n .5\n*D_NET nssoc_reset_net_0001 .015\n"
                "*D_NET u_pcie.advertiser.rst_ni 3.5\n")
    spef.write_text(original)
    assert reset_wire_caps(spef, 1) == {"covered_nets": 3, "root_pf": .5, "downstream_pf": 3.5}
    for broken in (original.replace("PF", "FF"), original.replace("0001", "0002"),
                   original + "*D_NET rst_sys_n .5\n", original.replace(".015", "nan")):
        spef.write_text(broken)
        with pytest.raises(ValueError):
            reset_wire_caps(spef, 1)
