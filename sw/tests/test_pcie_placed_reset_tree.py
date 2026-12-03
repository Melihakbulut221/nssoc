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


@pytest.mark.parametrize("mutation", ["none", "prior_tree", "substitute_gate_input"])
def test_downstream_reset_preserves_prior_tree_and_gate_inputs(mutation):
    from check_reset_tree import PCIE_DRIVER, PCIE_ROOT

    before, after = designs()
    old = "nssoc_reset"
    new = "nssoc_pcie_reset"
    for cells, nets, _ in (before, after):
        cells[PCIE_DRIVER[0]] = cells.pop(DRIVER[0])
        nets[PCIE_ROOT] = nets.pop(ROOT).replace(DRIVER[0] + " Q", PCIE_DRIVER[0] + " X")
        for name in list(cells):
            if name.startswith(old):
                cells[name.replace(old, new)] = cells.pop(name)
        for name, row in list(nets.items()):
            nets.pop(name)
            nets[name.replace(old, new)] = row.replace(old, new).replace("first RESET_B", "first B")
        nets["nssoc_reset_net_0001"] = "( oldbuf X ) ( oldflop RESET_B ) + USE SIGNAL "
    if mutation == "prior_tree":
        after[1]["nssoc_reset_net_0001"] = after[1]["nssoc_reset_net_0001"].replace("oldflop", "first")
    if mutation == "substitute_gate_input":
        key = new + "_net_0001"
        after[1][key] = after[1][key].replace("first B", "first A")
    args = dict(expected_loads=2, expected_buffers=1, root=PCIE_ROOT, driver=PCIE_DRIVER, prefix=new)
    if mutation == "none":
        assert verify(before, after, **args)["original_sinks"] == 2
    else:
        with pytest.raises(ValueError, match="unrelated net|sinks or buffer branches"):
            verify(before, after, **args)


def test_native_endpoint_crossings_preserve_identities_and_constraints(tmp_path):
    from second_reset_experiment import read_census, transitions

    path = tmp_path / "pins.tsv"
    header = "endpoint\tmin_seconds\tmax_seconds\n"
    path.write_text(header + "aa/D\t-1e-9\t1e-9\nbb/D\t2e-9\tUNCONSTRAINED\n")
    first = read_census(path)
    path.write_text(header + "bb/D\t-2e-9\tUNCONSTRAINED\naa/D\t1e-9\t1e-9\n")
    second = read_census(path)
    assert transitions(first, second, "min") == {"newly_failing_ns": {"bb/D": [2., -2.]},
                                                 "newly_passing_ns": {"aa/D": [-1., 1.]}}
    assert transitions(first, second, "max") == {"newly_failing_ns": {}, "newly_passing_ns": {}}
    with pytest.raises(ValueError, match="identity changed"):
        transitions(first, {"other/D": second["aa/D"], "bb/D": second["bb/D"]}, "min")
    second["aa/D"]["max"] = None
    with pytest.raises(ValueError, match="constraint coverage"):
        transitions(first, second, "max")
    for invalid in ("aa/D\t0\t1e-9\naa/D\t0\t1e-9\n", "aa/D\tnan\t0\n"):
        path.write_text(header + invalid)
        with pytest.raises(ValueError):
            read_census(path)


@pytest.mark.parametrize("mutation", ["none", "orphan", "invert", "swap_root", "dummy_output"])
def test_cts_restores_all_real_clock_terminals(mutation):
    from check_reset_tree import verify_clock_tree

    cells = {"regA": "sg13g2_dfrbpq_1 + PLACED", "regB": "sg13g2_dfrbpq_1 + PLACED"}
    nets = {"clkA": "( PIN clkA ) ( regA CLK )", "clkB": "( PIN clkB ) ( regB CLK )",
            "signal": "( regA Q ) ( regB D )"}
    placed = {**cells, "clkbuf_A": "sg13g2_buf_8 + PLACED", "clkbuf_B": "sg13g2_buf_16 + PLACED",
              "clkload0": "sg13g2_inv_2 + PLACED"}
    wired = {**nets, "clkA": "( PIN clkA ) ( clkbuf_A A )", "clkB": "( PIN clkB ) ( clkbuf_B A )",
             "leafA": "( clkbuf_A X ) ( regA CLK ) ( clkload0 A )", "leafB": "( clkbuf_B X ) ( regB CLK )"}
    if mutation == "orphan":
        wired["leafA"] = wired["leafA"].replace("( regA CLK )", "")
    if mutation == "invert":
        placed["clkbuf_A"] = "sg13g2_inv_8 + PLACED"
    if mutation == "swap_root":
        wired["clkA"], wired["clkB"] = wired["clkA"].replace("clkbuf_A", "clkbuf_B"), wired["clkB"].replace("clkbuf_B", "clkbuf_A")
    if mutation == "dummy_output":
        wired["signal"] += " ( clkload0 Y )"
    if mutation == "none":
        result = verify_clock_tree((cells, nets, ""), (placed, wired, ""), {"clkA", "clkB"})
        assert (result["subnets"], result["input_only_loads"]) == (2, 1)
    else:
        with pytest.raises(ValueError, match="original pin connection|unexpected clock master"):
            verify_clock_tree((cells, nets, ""), (placed, wired, ""), {"clkA", "clkB"})


def test_every_raw_negative_remains_in_native_census():
    import struct
    from second_reset_experiment import reconcile_negative_endpoints

    boundary = struct.unpack("f", struct.pack("f", 1e-15))[0] * 1e9
    rows = {pin: {"min": value} for pin, value in (
        ("near/D", -4.440892098500626e-7), ("boundary/D", -boundary),
        ("negative/D", -0.25), ("zero/D", 0.0), ("unconstrained", None))}
    witness = "ENDPOINT_NATIVE_ZERO\tmin\tnear/D\n"
    assert reconcile_negative_endpoints(rows, witness, "min", 3, ["2"]) == (3, ["near/D"])
    for text, raw, native in (("", 3, ["2"]), (witness * 2, 3, ["2"]),
                              (witness.replace("near/D", "negative/D"), 3, ["2"]),
                              (witness, 2, ["2"]), (witness, 3, ["3"])):
        with pytest.raises(ValueError, match="negative endpoint"):
            reconcile_negative_endpoints(rows, text, "min", raw, native)


def test_guide_comparison_preserves_shape_multiplicity(tmp_path):
    from second_reset_experiment import net_signatures

    guide = tmp_path / "router.guide"
    def signatures(shapes):
        guide.write_text("reset\n(\n" + "".join(shape + "\n" for shape in shapes) + ")\n")
        return net_signatures(guide, guides=True)
    a, b = "0 0 10 15 Metal2", "1 3 11 18 Metal3"
    assert signatures([a, b, a]) == signatures([b, a, a])
    assert signatures([a, b, a]) != signatures([a, b])
    with pytest.raises(ValueError, match="invalid guide rectangle"):
        signatures(["1 1 0 2 Metal2"])
    guide.write_text("*D_NET rst .1\n*CAP\n")
    with pytest.raises(ValueError, match="unfinished SPEF"):
        net_signatures(guide, guides=False)
