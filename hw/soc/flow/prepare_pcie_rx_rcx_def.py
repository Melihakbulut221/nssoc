#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Prepare the geometry-equivalent RCX input for the third PCIe control antenna repair."""
import argparse
import hashlib
import os
from pathlib import Path
import tempfile


SOURCE = "16a2f9d21a27d6f0c2e863f28864c36c54b59935b8f9b0aaf451c6c4a8f234ee"
OUTPUT = "3b850f9f2cc9e1f0081cb5d49c7a9a74fe79f072c75d6f8b4a1a9c79a63aafdd"
NET_HEADER = b"- u_eth.u_mac.rx_fifo.fifo_inst.u_sram.data_a[2] "
# Express each through wire as a single segment at the four-way M2/Via1 junction.
# The original width, endpoints and via are preserved. DEF coordinates are in nm.
REPLACEMENTS = {
    b"NEW Metal2 ( 2387520 1503600 ) ( * 1514100 )": b"NEW Metal2 ( 2387520 1425480 ) ( * 1514100 )",
    b"NEW Metal2 ( 2387520 1425480 ) ( * 1503600 )": b"",
    b"NEW Metal2 ( 2387520 1503600 ) ( 2388960 * )": b"NEW Metal2 ( 2386560 1503600 ) ( 2388960 * )",
    b"NEW Metal2 ( 2386560 1503600 ) ( 2387520 * )": b"",
}


def prepare(source, target):
    seen = set()
    headers = 0
    inside = False
    before = hashlib.sha256()
    with source.open("rb") as original, tempfile.NamedTemporaryFile(dir=target.parent) as output:
        for line in original:
            before.update(line)
            if line.lstrip().startswith(NET_HEADER):
                headers += 1
                inside = True
            record = line.strip() if inside else b""
            if record in REPLACEMENTS:
                if record in seen:
                    raise ValueError("Repeated target route record")
                seen.add(record)
                replacement = REPLACEMENTS[record]
                if replacement:
                    output.write(line.replace(record, replacement, 1))
            else:
                output.write(line)
            if inside and record.endswith(b";"):
                inside = False
        if headers != 1 or inside or seen != REPLACEMENTS.keys():
            raise ValueError("Incomplete target junction")
        if before.hexdigest() != SOURCE:
            raise ValueError("Unexpected source DEF identity")
        output.flush()
        output.seek(0)
        after = hashlib.sha256()
        for block in iter(lambda: output.read(1 << 20), b""):
            after.update(block)
        if after.hexdigest() != OUTPUT:
            raise ValueError("Unexpected RCX view identity")
        os.link(output.name, target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="New extraction DEF file")
    args = parser.parse_args()
    try:
        prepare(args.source, args.output)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(OUTPUT)
