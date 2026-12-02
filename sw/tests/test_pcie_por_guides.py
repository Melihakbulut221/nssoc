# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/pcie_timing"))
from check_por_guides import BRANCHES, ROOT, compare
from por_reset_experiment import DIODES, align_passive_inputs, check_diode_def, diode_capacitance, root_antenna_result


def guides():
    wire = ("Metal2", "Metal2", 0, 0, 7200, 14400, False, False, False)
    via = ("Metal2", "Metal3", 0, 0, 7200, 7200, False, False, True)
    original = {ROOT: [wire], "clk_i": [wire, via], "float": []}
    incremental = {**original, ROOT: [via], "clk_i": [via, wire], **{n: [wire] for n in BRANCHES}}
    return original, incremental, {**incremental, "clk_i": original["clk_i"][:]}


def test_restore_order_and_keep_target_and_unrouted_inventory():
    summary = compare(*guides(), records=lambda n: n)
    assert summary["background_changed_in_intermediate_order_or_fields"] == 1
    assert summary["retained_guided_nets"] == 1
    assert summary["retained_native_records"] == 2
    assert summary["target_native_records"] == 77


@pytest.mark.parametrize(("index", "wrong"), [(0, "Metal1"), (1, "Metal4"), (2, 1),
                                              (6, True), (7, True), (8, False)])
def test_background_geometry_and_native_flags_are_compared(index, wrong):
    a, b, c = guides()
    rec = list(c["clk_i"][1])
    assert rec[index] != wrong
    rec[index] = wrong
    c["clk_i"][1] = tuple(rec)
    with pytest.raises(ValueError, match="unrelated native guides changed on clk_i"):
        compare(a, b, c, records=lambda n: n)


@pytest.mark.parametrize("fault", ["lost_net", "empty_target", "wrong_target", "extra_via", "clock_order"])
def test_incomplete_or_altered_routes_fail(fault):
    a, b, c = guides()
    if fault == "lost_net":
        del c["float"]
    elif fault == "empty_target":
        c[min(BRANCHES)] = []
    elif fault == "wrong_target":
        c[ROOT] = a[ROOT]
    elif fault == "extra_via":
        c["clk_i"].append(c["clk_i"][-1])
    else:
        c["clk_i"].reverse()
    with pytest.raises(ValueError, match="inventory differs|altered target|unrelated native"):
        compare(a, b, c, records=lambda n: n)


def test_root_probe_preserves_every_existing_branch_guide():
    _, _, baseline = guides()
    root_guide = list(reversed(baseline["clk_i"]))
    candidate = {**baseline, ROOT: root_guide}
    summary = compare(baseline, candidate, candidate, records=lambda n: n, root_only=True)
    assert summary["target_nets"] == 1
    bad = {**candidate, min(BRANCHES): root_guide}
    with pytest.raises(ValueError, match="unrelated native guides changed"):
        compare(baseline, candidate, bad, records=lambda n: n, root_only=True)


def test_diode_terminal_is_required_without_moving_or_replacing_a_functional_cell():
    cells = {"u": "sg13g2_buf_4 + PLACED ( 100 200 ) N "}
    nets = {ROOT: "( ff Q ) ( u A ) + USE SIGNAL ", "clk_i": "( ff CLK ) + USE SIGNAL "}
    added = {"protection"}
    placed = {**cells, "protection": "sg13g2_antennanp + PLACED ( 120 200 ) N "}
    final = {**nets, ROOT: "( ff Q ) ( u A ) ( protection A ) + USE SIGNAL "}
    before = cells, nets, "floorplan and supplies"
    after = placed, final, before[2]
    assert check_diode_def(before, after, added)["unchanged_other_nets"] == 1
    with pytest.raises(ValueError, match="root or diode terminal"):
        check_diode_def(before, (placed, nets, before[2]), added)
    with pytest.raises(ValueError, match="placement, connectivity"):
        check_diode_def(before, ({**placed, "u": placed["protection"]}, final, before[2]), added)


def test_both_native_summaries_and_every_measured_gate_control_the_antenna_verdict():
    header = f"Net: {ROOT}\n"
    sections = []
    for n in range(70, 77):
        sections.append(f"  Pin:   nssoc_por_buf_{n:04d}/A (sg13g2_buf_4)\n    Layer: Metal2\n"
                        "      Cumulative area ratio:   60.00\n      Required ratio:  200.00 (Cumulative area)\n")
    clean = header + "".join(sections)
    log = "[INFO ANT-0002] Found 0 net violations.\n[INFO ANT-0001] Found 0 pin violations.\nNSSOC_POR_BAD_ROOT 0\n"
    assert not root_antenna_result(clean, log)["violating_root_gate_pins"]
    violated = clean.replace("60.00", "275.44", 1).replace("(Cumulative area)", "(Cumulative area) (VIOLATED)", 1)
    assert root_antenna_result(violated, log.replace(" 0", " 1"))["violating_root_gate_pins"] == ["nssoc_por_buf_0070/A"]
    with pytest.raises(ValueError, match="native antenna counts"):
        root_antenna_result(violated, log)
    with pytest.raises(ValueError, match="inconsistent Metal2"):
        root_antenna_result(violated.replace(" (VIOLATED)", ""), log)
    with pytest.raises(ValueError, match="seven original"):
        root_antenna_result(header + "".join(sections[:-1]), log)
    with pytest.raises(ValueError, match="missing Metal2"):
        root_antenna_result(clean.replace("Layer: Metal2", "Layer: Metal3", 1), log)


def test_passive_diode_additions_cannot_hide_lost_endpoints_or_finite_delays():
    original = {"sram/D": {"min": 1.5, "max": -0.3}}
    additions = {pin: {"min": None, "max": None} for pin in DIODES}
    new = {**original, **additions}
    assert align_passive_inputs(original, new, DIODES) == new
    with pytest.raises(ValueError, match="endpoint inventory"):
        align_passive_inputs(original, {**additions, "wrong/D": original["sram/D"]}, DIODES)
    with pytest.raises(ValueError, match="acquired a timing check"):
        align_passive_inputs(original, {**new, min(DIODES): {"min": -0.1, "max": None}}, DIODES)


def test_antenna_load_must_be_a_single_input_without_timing_arcs(tmp_path):
    path = tmp_path / "cell.lib"
    model = (
        'capacitive_load_unit (1, pf);\ncell (sg13g2_antennanp) {\n  pin (A) {\n'
        '    direction : "input";\n    capacitance : 0.001;\n  }\n}\n'
    )
    path.write_text(model)
    assert diode_capacitance(path) == 0.001
    for wrong in [model.replace("input", "output"), model.replace("  }", "    timing () { }\n  }"),
                  model.replace("1, pf", "1, ff"), model.replace("0.001", "0")]:
        path.write_text(wrong)
        with pytest.raises(ValueError):
            diode_capacitance(path)
