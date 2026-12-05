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
PCIE_ROOT = "u_pcie.advertiser.rst_ni"
PCIE_DRIVER = ("$abc$1639699$auto$blifparse.cc:397:parse_blif$1653364", "X")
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


def verify(control, candidate, expected_loads=4364, expected_buffers=486, *,
           root=ROOT, driver=DRIVER, prefix="nssoc_reset"):
    cells, nets, remainder = control
    new_cells, new_nets, new_remainder = candidate
    if remainder != new_remainder:
        raise ValueError("floorplan, pins or other DEF sections changed")
    if any(new_cells.get(name) != record for name, record in cells.items()):
        raise ValueError("original component master, placement or attributes changed")
    if any(new_nets.get(name) != record for name, record in nets.items() if name != root):
        raise ValueError("unrelated net changed")
    buffers = {f"{prefix}_buf_{n:04d}": f"{prefix}_net_{n:04d}"
               for n in range(1, expected_buffers + 1)}
    if new_cells.keys() - cells.keys() != buffers.keys():
        raise ValueError("unexpected buffer inventory")
    if new_nets.keys() - nets.keys() != set(buffers.values()):
        raise ValueError("unexpected branch net inventory")
    for name in buffers:
        if not new_cells[name].startswith(BUFFER + " + PLACED "):
            raise ValueError(f"unplaced or wrong buffer master at {name}")
    original = Counter(pins(nets[root]))
    if original.pop(driver, 0) != 1 or len(original) != expected_loads or set(original.values()) != {1}:
        raise ValueError("incorrect original root or sink inventory")
    todo = [(root, driver, 0)]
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
    if visited != {root, *buffers.values()} or leaves != original:
        raise ValueError("original sinks or buffer branches missing, repeated or misconnected")
    return {"original_cells_unchanged": len(cells), "other_nets_unchanged": len(nets) - 1,
            "buffers": len(buffers), "sinks_by_buffer_depth": dict(sorted(depths.items())),
            "original_sinks": sum(leaves.values()), "root_fanout": len(pins(new_nets[root])) - 1,
            "maximum_branch_fanout": maximum}


PACKET_CLOCK_NETS = {"clk_bus", "clk_i", "clk_npu", "eth_rx_clk_i", "eth_tx_clk_i", "pcie_clk_i", "u_ibex.clk"}


def verify_clock_tree(before, after, clock_roots=PACKET_CLOCK_NETS):
    """Contract the actual non-inverting CTS buffers and compare all original signal terminals."""
    cells, nets, _ = before
    placed, routed, _ = after
    if not cells.keys() <= placed.keys() or any(placed[n].split()[0] != v.split()[0] for n, v in cells.items()):
        raise ValueError("CTS changed an original master or removed an instance")
    if not clock_roots <= nets.keys() or not nets.keys() <= routed.keys():
        raise ValueError("CTS changed the original net inventory")
    new_cells = placed.keys() - cells.keys()
    ports = {c: {} for c in new_cells}
    terminals = {}
    for net, record in routed.items():
        original = []
        for cell, pin in PIN.findall(record):
            if cell in new_cells:
                if pin in ports[cell]:
                    raise ValueError(f"duplicate CTS pin {cell}/{pin}")
                ports[cell][pin] = net
            else:
                original.append((cell, pin))
        terminals[net] = original
    parent = {}
    load_nets = []
    for cell, pins_by_name in ports.items():
        master = placed[cell].split()[0]
        if cell.startswith("clkload") and set(pins_by_name) == {"A"} and re.fullmatch(r"sg13g2_(buf|inv)_(1|2|4|8|16)", master):
            load_nets.append(pins_by_name["A"])
        elif set(pins_by_name) == {"A", "X"} and master in {"sg13g2_buf_8", "sg13g2_buf_16"}:
            out = pins_by_name["X"]
            if out in parent:
                raise ValueError("multiple CTS drivers")
            parent[out] = pins_by_name["A"]
        else:
            raise ValueError(f"unexpected clock master or connection {cell}: {master}, {pins_by_name}")
    if parent.keys() != routed.keys() - nets.keys():
        raise ValueError("uncovered CTS subnet")
    def root(net):
        visited = set()
        while net in parent:
            if net in visited:
                raise ValueError("cycle in clock network")
            visited.add(net)
            net = parent[net]
        return net
    if {root(n) for n in parent} != clock_roots or any(root(n) not in clock_roots for n in load_nets):
        raise ValueError("CTS subnet or load outside clock roots")
    recovered = {n: Counter() for n in nets}
    for net, pins_on_net in terminals.items():
        recovered[root(net)].update(pins_on_net)
    if any(recovered[n] != Counter(PIN.findall(r)) for n, r in nets.items()):
        raise ValueError("CTS changed an original pin connection")
    return {"original_nets": len(nets), "original_instances": len(cells), "subnets": len(parent),
            "input_only_loads": len(load_nets), "original_cell_records_changed": sum(placed[n] != v for n, v in cells.items()),
            "original_clock_terminals": {n: sum(recovered[n].values()) for n in sorted(clock_roots)}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--pcie-branch", action="store_true", help="compare the second repair to the placed first tree")
    args = parser.parse_args()
    options = dict(expected_loads=1344, expected_buffers=151, root=PCIE_ROOT, driver=PCIE_DRIVER,
                   prefix="nssoc_pcie_reset") if args.pcie_branch else {}
    print(json.dumps(verify(read_def(args.control), read_def(args.candidate), **options), indent=2))
