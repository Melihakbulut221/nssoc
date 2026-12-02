# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Check that two OpenROAD DEFs differ only by the archived packet SoC reset tree."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re


ROOT = "rst_sys_n"
DRIVER = ("$auto$ff.cc:337:slice$1183688", "Q")
BUFFER = "sg13g2_buf_4"
PIN = re.compile(r"\(\s+(\S+)\s+(\S+)\s+\)")


def section(text, name):
    pattern = re.compile(rf"^{name} (\d+) ;\n(.*?)^END {name}$", re.M | re.S)
    match = pattern.search(text)
    if not match or pattern.search(text, match.end()):
        raise ValueError(f"expected one {name} section")
    record = re.compile(r"^\s*- (\S+)\s+([^;]+);", re.M)
    body = match[2]
    by_name = {}
    end = 0
    for row in record.finditer(body):
        if body[end:row.start()].strip() or row[1] in by_name:
            raise ValueError(f"unexpected or duplicate {name} record")
        by_name[row[1]] = row[2]
        end = row.end()
    if body[end:].strip() or len(by_name) != int(match[1]):
        raise ValueError(f"incomplete or duplicate {name} records")
    return by_name, text[:match.start()] + text[match.end():]


def read_def(path):
    cells, remaining = section(path.read_text(), "COMPONENTS")
    nets, remainder = section(remaining, "NETS")
    return cells, nets, remainder


def pins(record):
    if PIN.sub("", record).split() != ["+", "USE", "SIGNAL"]:
        raise ValueError("expected an unrouted signal net")
    return PIN.findall(record)


def verify(control, candidate, expected_loads=4364, expected_buffers=486):
    cells, nets, remainder = control
    new_cells, new_nets, new_remainder = candidate
    if remainder != new_remainder:
        raise ValueError("floorplan, pins or other DEF sections changed")
    if any(new_cells.get(name) != record for name, record in cells.items()):
        raise ValueError("original component master, placement or attributes changed")
    if any(new_nets.get(name) != record for name, record in nets.items() if name != ROOT):
        raise ValueError("unrelated net changed")
    buffers = {f"nssoc_reset_buf_{n:04d}": f"nssoc_reset_net_{n:04d}"
               for n in range(1, expected_buffers + 1)}
    if new_cells.keys() - cells.keys() != buffers.keys():
        raise ValueError("unexpected buffer inventory")
    if new_nets.keys() - nets.keys() != set(buffers.values()):
        raise ValueError("unexpected branch net inventory")
    for name in buffers:
        if not new_cells[name].startswith(BUFFER + " + PLACED "):
            raise ValueError(f"unplaced or wrong buffer master at {name}")
    original = Counter(pins(nets[ROOT]))
    if original.pop(DRIVER, 0) != 1 or len(original) != expected_loads or set(original.values()) != {1}:
        raise ValueError("incorrect original root or sink inventory")
    todo = [(ROOT, DRIVER, 0)]
    visited = set()
    leaves = Counter()
    depths = Counter()
    maximum = 0
    while todo:
        net, source, depth = todo.pop()
        if net in visited:
            raise ValueError(f"cycle or repeated input through {net}")
        visited.add(net)
        terms = pins(new_nets[net])
        if terms.count(source) != 1:
            raise ValueError(f"wrong branch driver on {net}")
        terms.remove(source)
        if not 1 <= len(terms) <= 10:
            raise ValueError(f"branch fanout out of bounds on {net}")
        maximum = max(maximum, len(terms))
        for cell, pin in terms:
            if cell in buffers:
                if pin != "A":
                    raise ValueError(f"wrong buffer input at {cell}/{pin}")
                todo.append((buffers[cell], (cell, "X"), depth + 1))
            else:
                leaves[cell, pin] += 1
                depths[depth] += 1
    if visited != {ROOT, *buffers.values()} or leaves != original:
        raise ValueError("original sinks or buffer branches missing, repeated or misconnected")
    return {"original_cells_unchanged": len(cells), "other_nets_unchanged": len(nets) - 1,
            "buffers": len(buffers), "sinks_by_buffer_depth": dict(sorted(depths.items())),
            "original_sinks": sum(leaves.values()), "root_fanout": len(pins(new_nets[ROOT])) - 1,
            "maximum_branch_fanout": maximum}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(read_def(args.control), read_def(args.candidate)), indent=2))
