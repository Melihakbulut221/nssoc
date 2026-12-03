#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the upper-metal fill experiment on the fourth PCIe-on antenna repair."""
import argparse
import json
import os
from pathlib import Path
import tempfile

from check_ihp_drc import digest
from project_pcie_control_vias import copy_records

CONTROL = "2883dcefa2b90e2ca797394633e5c45e68568ab7d946f0b06e1ba594ef49e684"
PATTERN = "2f33f8de4563522d2b7d1298ad0fc7fc4069ec281766b2bfac9fafb5ba25eec4"
FILLED = "1d694bdf3ced640db920cddf0c7a5a0f21164cfa644f7e62798889f207ce9251"
# GDS mask, spacing from drawn metal, spacing from TRANS, adjacent via masks,
# and the polygon counts in the authenticated pattern and qualified output.
# Lengths are in nanometres. The via guard is deliberately conservative.
LAYERS = (
    (67, 420, 1000, (66, 125), 281566, 269700),
    (126, 3000, 4900, (125, 133), 29742, 28787),
    (134, 3000, 4900, (133,), 32614, 32540),
)


def reproduce(control, pattern, output):
    if digest(control) != CONTROL or digest(pattern) != PATTERN:
        raise ValueError("Expected the fourth antenna control and the recorded proposal source")
    if output.exists():
        raise FileExistsError(output)
    import klayout.db as db

    def read_layout(path):
        layout = db.Layout()
        layout.read(str(path))
        tops = layout.top_cells()
        if len(tops) != 1 or tops[0].name != "soc_top" or layout.dbu != 0.001:
            raise ValueError(f"Unexpected hierarchy or database units in {path}")
        return layout, tops[0]

    def region(layout, top, mask, datatype):
        layer = layout.find_layer(mask, datatype)
        return db.Region() if layer is None else db.Region(top.begin_shapes_rec(layer))

    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        template = Path(scratch) / "proposals.gds"
        with pattern.open("rb") as src, template.open("xb") as dst:
            if copy_records(src, dst, {(m[0], 22) for m in LAYERS}) != PATTERN:
                raise ValueError("Proposal source changed during the read")
        proposals, proposal_top = read_layout(template)
        layout, top = read_layout(control)
        extent = top.bbox()
        if extent != db.Box(0, 0, 3326400, 2475900):
            raise ValueError("Unexpected control extent")
        for mask, spacing, trans_spacing, via_masks, offered_count, retained_count in LAYERS:
            if not region(layout, top, mask, 22).is_empty():
                raise ValueError(f"Control already has fill on {mask}/22")
            offered = region(proposals, proposal_top, mask, 22).merged()
            drawn = region(layout, top, mask, 0).merged()
            excluded = (region(layout, top, mask, 23) | region(layout, top, mask, 24)
                        | region(layout, top, 160, 0) | region(layout, top, 26, 0).sized(trans_spacing))
            cuts = db.Region()
            for via_mask in via_masks:
                cuts += region(layout, top, via_mask, 0)
            # Only whole original proposals are eligible. Preserve their global coordinates.
            retained = offered.not_interacting(drawn.sized(spacing)).not_interacting(excluded)
            retained = retained.not_interacting(cuts.merged().sized(420))
            if (offered.count() != offered_count or retained.count() != retained_count
                    or not (retained - db.Region(extent)).is_empty()
                    or not retained.separation_check(drawn, spacing).is_empty()
                    or not retained.space_check(spacing).is_empty()
                    or not retained.interacting(cuts).is_empty()):
                raise ValueError(f"Qualified fill geometry differs on {mask}/22")
            child = layout.create_cell(f"NSSOC_R4_FILL_{mask}")
            child.shapes(layout.layer(mask, 22)).insert(retained)
            top.insert(db.CellInstArray(child.cell_index(), db.Trans()))
        candidate = Path(scratch) / "candidate.gds"
        options = db.SaveLayoutOptions()
        options.gds2_write_timestamps = False
        layout.write(str(candidate), options)
        if digest(candidate) != FILLED or digest(control) != CONTROL:
            raise ValueError("Output or input changed from the verified GDS identities")
        os.link(candidate, output)
    return {"source": CONTROL, "proposal_source": PATTERN, "filled": FILLED,
            "added_polygons": sum(row[-1] for row in LAYERS)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("pattern", type=Path)
    parser.add_argument("output", type=Path, help="New GDS path, verified with KLayout 0.30.7")
    args = parser.parse_args()
    print(json.dumps(reproduce(args.control, args.pattern, args.output), indent=2))
