#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Reproduce verified via-rule geometry views of the PCIe-on control.

Only the three named rules apply to each view. Use the original GDS for other
checks. The output hashes bind the cell-by-cell geometry and hierarchy checks
performed with KLayout 0.30.7 independently at each supported repair stage.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile

from check_ihp_drc import digest


LAYERS = {
    1: {(8, 0), (19, 0)},
    2: {(10, 0), (29, 0)},
    3: {(30, 0), (49, 0)},
    4: {(50, 0), (66, 0)},
}
EXTENT_AND_SEAL = {(39, 0), (39, 4), (189, 0), (189, 4)}
VIEWS = {
    # Initial detailed route.
    "f024ad1bf77205e2fe99e5a877f49e7744ed1ba8d3ed1cfe1678607f33a2ad7c": {
        1: "9773b0025b7878e6b899c13f633fa3b1d0ac90406b6bcc03996e06055f512d47",
        2: "63ac85aa398a034540260644c379c626c4f9678597d8abc702f4cabeaad8d168",
    },
    # Detailed route after the second antenna-repair pass and stock supply reconnection.
    "1139be70fa2ffb0b3598da50f80bc456f51bc836b277097adf21ad4122d19059": {
        2: "d750b51e8e20fbbeed5dcbf05e4d0afbcbb0034ac3bd36addb063b44a3cde439",
    },
    # Final detailed route after the third antenna repair and supply reconnection.
    "cae8caccec4b29f89514b415a9cc65661d0d4573d8bfb87630e0b6ff5e91f3fe": {
        2: "f3b5229717c98fa47122e9fb6b39d22b7948196a4248a102a7e731e51e89df73",
        3: "b12018620e4780e530338b31c1c914212b2e48483468fb882b73f2fe23610645",
        4: "085e9cb334dd86228a0f81631d2c142314829db1324c60a5af944e7d869dee2a",
    },
    # Unfilled fourth-round 76-buffer control, then its isolated north SRAM mask branch.
    "2883dcefa2b90e2ca797394633e5c45e68568ab7d946f0b06e1ba594ef49e684": {
        2: "374fd7b89e6a874075b37422d1e054400caf2311f6470fdb6f9c43b9b1800b84",
    },
    "65739e2c26ce2f53529ae73ce461b027df646d783986351da5080f88fd64a120": {
        2: "84cba029257d41e42d13d02e37774ed24e8dc8337f2b1b444f82466d5a1244d3",
    },
    # Fourth-round control with final stock row fillers and M5/TM1/TM2 fill.
    "763b9c56a73353a9a17075817478d06d2e4049380e1d88f82b4c366c2b071a37": {
        2: "09ed669437d82772780cfdc31954e19f794fdb630ee94e14754440c2d18254a1",
        3: "e5ecf014295e8ed12561c8777609f00c8957b78ca7806b185297903660088244",
        4: "4e64041e1e1acbea09982504a9327475884b8bb972007ff1e06e554436a1e690",
    },
}
# GDSII BOUNDARY, PATH, TEXT, NODE and BOX have distinct type records.
TYPE_RECORD = {0x08: 0x0e, 0x09: 0x0e, 0x0c: 0x16, 0x15: 0x2a, 0x2d: 0x2e}
REFERENCES = {0x0a, 0x0b}
HEADER = struct.Struct(">HBB")


def copy_records(source, target, keep):
    """Copy the entire library and references verbatim, selecting complete shape records."""
    element = None
    layer = datatype = None
    data = bytearray()
    source_hash = hashlib.sha256()
    while header := source.read(HEADER.size):
        if len(header) != HEADER.size:
            raise ValueError("Truncated GDS record header")
        size, kind, _ = HEADER.unpack(header)
        if size < HEADER.size or size % 2:
            raise ValueError("Invalid GDS record length")
        payload = source.read(size - HEADER.size)
        if len(payload) != size - HEADER.size:
            raise ValueError("Truncated GDS record payload")
        source_hash.update(header)
        source_hash.update(payload)
        if kind in TYPE_RECORD or kind in REFERENCES:
            if element is not None:
                raise ValueError("Nested GDS elements")
            element = kind
            layer = datatype = None
            data.clear()
        if element is None:
            # This stream uses HEADER through ENDSTR between elements.
            if kind > 0x07:
                raise ValueError(f"Unsupported record outside a GDS element: {kind}")
            target.write(header + payload)
            continue
        data.extend(header)
        data.extend(payload)
        if kind == 0x0d or kind == TYPE_RECORD.get(element):
            if len(payload) != 2:
                raise ValueError("Invalid layer or shape type")
            if kind == 0x0d:
                if layer is not None:
                    raise ValueError("Duplicate GDS layer")
                layer = int.from_bytes(payload, "big")
            else:
                if datatype is not None:
                    raise ValueError("Duplicate GDS shape type")
                datatype = int.from_bytes(payload, "big")
        if kind == 0x11:  # ENDEL
            if element not in REFERENCES and (layer is None or datatype is None):
                raise ValueError("GDS shape missing layer or type")
            if element in REFERENCES or (layer, datatype) in keep:
                target.write(data)
            element = None
    if element is not None:
        raise ValueError("Unfinished GDS element")
    return source_hash.hexdigest()


def prepare(source, target, level):
    source_id = digest(source)
    if source_id not in VIEWS:
        raise ValueError("Source differs from the qualified detailed control")
    if level not in VIEWS[source_id]:
        raise ValueError("No verified geometry view for this level on this control")
    keep = LAYERS[level] | EXTENT_AND_SEAL
    with tempfile.NamedTemporaryFile(dir=target.parent) as temp:
        with source.open("rb") as original:
            if copy_records(original, temp, keep) != source_id:
                raise ValueError("Source changed while copying the geometry")
        temp.flush()
        temp.seek(0)
        actual = hashlib.file_digest(temp, "sha256").hexdigest()
        if actual != VIEWS[source_id][level]:
            raise ValueError("Output differs from the independently verified geometry view")
        # Publish only a completely verified file and never replace an existing one.
        os.link(temp.name, target)
    return {"top": "soc_top", "source_sha256": source_id, "view_sha256": actual,
            "table": "via1" if level == 1 else "vian",
            "qualified_rules": [f"V{level}.{suffix}" for suffix in "abc"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="The original detailed control GDS")
    parser.add_argument("output", type=Path, help="New GDS for the selected table input")
    parser.add_argument("--via", type=int, choices=sorted(LAYERS), required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.output, args.via), indent=2))
