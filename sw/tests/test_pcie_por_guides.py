# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/pcie_timing"))
from check_por_guides import BRANCHES, ROOT, compare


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
