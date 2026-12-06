#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Check the resistor network of every distributed net in a pinned OpenRCX SPEF.

Capacitance between two nodes does not give them a conductive path. An optional
pinned OpenROAD DEF supplies the independent net-to-terminal inventory. Layout
shorts, parasitic accuracy and STA still require their own evidence.
"""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re


NAME = re.compile(r"((?:\\.|[^:\\])+)(?::((?:\\.|[^:\\])+))?")
SECTION_ORDER = {None: 0, "*CONN": 1, "*CAP": 2, "*RES": 3}
DEF_PIN = re.compile(r"\(\s+(\S+)\s+(\S+)\s+\)")
DEF_WIRE = re.compile(r"(?:^|\s)\+\s+(?:ROUTED|FIXED|COVER)\b")


def unescape(part):
    return re.sub(r"\\(.)", r"\1", part) if "\\" in part else part


def identifier(token, names):
    if token.startswith("*"):
        key, colon, suffix = token.partition(":")
        if key not in names:
            raise ValueError(f"Invalid mapped SPEF identifier {token}")
        if not colon:
            return (names[key],)
        if suffix and ":" not in suffix and "\\" not in suffix:
            return (names[key], suffix)
        match = NAME.fullmatch(suffix)
        if not match or match[2] is not None:
            raise ValueError(f"Invalid SPEF node suffix {suffix!r}")
        return (names[key], unescape(suffix))
    if token and ":" not in token and "\\" not in token:
        return (token,)
    match = NAME.fullmatch(token)
    if not match:
        raise ValueError(f"Invalid SPEF identifier {token}")
    return tuple(unescape(part) for part in match.groups() if part is not None)


def display(node):
    # A literal colon in a port name is distinct from an instance/pin separator.
    return ":".join(part.replace("\\", "\\\\").replace(":", "\\:") for part in node)


def routed_def_terminals(path, top, expected_sha256):
    """Read the NETS section of an OpenROAD write_def, excluding unrouted stubs."""
    sha = hashlib.sha256()
    count = None
    in_nets = saw_top = ended = False
    seen, routed = set(), {}
    net = None
    with Path(path).open("rb") as stream:
        for raw in stream:
            sha.update(raw)
            line = raw.decode().strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("DESIGN "):
                if saw_top or line.split() != ["DESIGN", top, ";"]:
                    raise ValueError("Missing or mismatched DEF top")
                saw_top = True
            if line.startswith("NETS "):
                header = re.fullmatch(r"NETS\s+(\d+)\s*;", line)
                if not saw_top or count is not None or not header:
                    raise ValueError("Invalid DEF NETS header")
                count = int(header[1])
                in_nets = True
                continue
            if line == "END NETS":
                if not in_nets or net is not None or len(seen) != count:
                    raise ValueError("Truncated or malformed DEF NETS section")
                in_nets, ended = False, True
                continue
            if not in_nets:
                continue
            if line.startswith("- "):
                if net is not None:
                    raise ValueError("Unterminated DEF net")
                _, name, line = line.split(maxsplit=2)
                net = unescape(name)
                if net in seen:
                    raise ValueError(f"Duplicate DEF net {net}")
                seen.add(net)
                pins, has_wire, attributes = set(), False, False
            if net is None:
                raise ValueError("Unexpected DEF NETS record")
            if not has_wire:
                wire = DEF_WIRE.search(line)
                prefix = line[:wire.start()] if wire else line
                has_wire = wire is not None
                # In write_def the terminal list precedes the first + attribute.
                # Coordinates after a ROUTED/FIXED/COVER keyword are wire vertices.
                fields = re.split(r"(?:^|\s)\+\s+", prefix, maxsplit=1)
                names = fields[0].rstrip().removesuffix(";").strip()
                if (attributes and names) or DEF_PIN.sub("", names).strip():
                    raise ValueError(f"Unsupported DEF terminal declaration on {net}")
                if len(fields) > 1 and any(c in fields[1] for c in "()"):
                    raise ValueError(f"Unexpected DEF terminal after net attribute on {net}")
                for instance, terminal in DEF_PIN.findall(names):
                    pin = (unescape(terminal),) if instance == "PIN" else (unescape(instance), unescape(terminal))
                    if pin in pins:
                        raise ValueError(f"Duplicate DEF terminal on {net}")
                    pins.add(pin)
                attributes |= len(fields) > 1
            if line.endswith(";"):
                if has_wire and pins:
                    routed[net] = pins
                elif has_wire or len(pins) > 1:
                    raise ValueError(f"Missing terminals or route on DEF net {net}")
                net = None
    if not ended or sha.hexdigest() != expected_sha256:
        raise ValueError("Incomplete DEF NETS section or DEF source digest mismatch")
    return routed, {"sha256": sha.hexdigest(), "nets": len(seen), "routed_nets": len(routed),
                    "routed_terminals": sum(map(len, routed.values()))}


def disconnected(net, terminals, graph, local_nodes):
    if not terminals:
        raise ValueError(f"{net} has no declared terminals")
    remaining = terminals.union(graph, local_nodes)
    groups = []
    while remaining:
        start = remaining.pop()
        stack = [start]
        pins = []
        nodes = 0
        while stack:
            node = stack.pop()
            nodes += 1
            if node in terminals:
                pins.append(display(node))
            for other in graph.get(node, ()):
                if other in remaining:
                    remaining.remove(other)
                    stack.append(other)
        groups.append({"nodes": nodes, "terminals": sorted(pins)})
    if len(groups) > 1:
        return sorted(groups, key=lambda g: (-g["nodes"], g["terminals"]))
    return None


def audit(path, *, top, expected_nets, expected_sha256, def_path=None, def_sha256=None):
    if expected_nets < 1 or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("Expected a positive net count and a lower-case SHA-256")
    if (def_path is None) != (def_sha256 is None):
        raise ValueError("DEF path and expected DEF SHA-256 must be supplied together")
    physical = None
    pin_mismatches = {}
    if def_path is not None:
        physical, def_summary = routed_def_terminals(def_path, top, def_sha256)
        if len(physical) != expected_nets:
            raise ValueError("Routed DEF net count differs from expected SPEF count")
    sha = hashlib.sha256()
    names, failures = {}, {}
    seen = set()
    net = section = None
    named = saw_top = False
    total_pins = single_pin_nets = 0
    with Path(path).open("rb") as source:
        for raw in source:
            sha.update(raw)
            fields = raw.decode().split()
            if not fields or fields[0].startswith("//"):
                continue
            kind = fields[0]
            if net is not None and kind in ("*DESIGN", "*NAME_MAP", "*PORTS"):
                raise ValueError(f"Header inside {net}")
            if kind == "*DESIGN":
                if saw_top or fields[1:] != [f'"{top}"']:
                    raise ValueError("Missing or mismatched SPEF top")
                saw_top = True
            elif kind == "*NAME_MAP":
                named = True
            elif kind == "*DELIMITER" and fields[1:] != [":"]:
                raise ValueError("Unsupported SPEF terminal delimiter")
            elif named and re.fullmatch(r"\*\d+", kind):
                if len(fields) != 2 or kind in names:
                    raise ValueError("Invalid SPEF name map")
                name, = identifier(fields[1], {})
                names[kind] = name
            elif kind == "*PORTS":
                named = False
            elif kind == "*D_NET":
                if len(fields) != 3 or net is not None or not saw_top:
                    raise ValueError("Invalid distributed net header")
                capacitance = float(fields[2])
                if not math.isfinite(capacitance) or capacitance < 0:
                    raise ValueError("Invalid distributed net capacitance")
                named = False
                net, = identifier(fields[1], names)
                if net in seen:
                    raise ValueError(f"Duplicate distributed net {net}")
                seen.add(net)
                terminals, graph = set(), defaultdict(set)
                local_nodes = set()
                section = None
            elif kind in ("*R_NET", "*R_PNET", "*D_PNET"):
                raise ValueError(f"Unsupported SPEF network {kind}")
            elif kind == "*END":
                if net is None or len(fields) != 1:
                    raise ValueError("Unexpected net end")
                islands = disconnected(net, terminals, graph, local_nodes)
                if islands:
                    failures[net] = islands
                if physical is not None:
                    expected = physical.get(net, set())
                    if expected != terminals:
                        pin_mismatches[net] = {"missing": sorted(map(display, expected - terminals)),
                                               "unexpected": sorted(map(display, terminals - expected))}
                total_pins += len(terminals)
                single_pin_nets += len(terminals) == 1
                net = None
            elif net is not None:
                if kind in ("*CONN", "*CAP", "*RES"):
                    if SECTION_ORDER[kind] <= SECTION_ORDER[section] or (section is None and kind != "*CONN"):
                        raise ValueError(f"Unexpected {kind} section on {net}")
                    section = kind
                elif section == "*CONN" and kind in ("*I", "*P"):
                    if len(fields) < 3 or fields[2] not in ("I", "O", "B"):
                        raise ValueError(f"Malformed terminal on {net}")
                    pin = identifier(fields[1], names)
                    if len(pin) != (1 if kind == "*P" else 2):
                        raise ValueError(f"Terminal identifier disagrees with {kind} on {net}")
                    if pin in terminals:
                        raise ValueError(f"Duplicate terminal on {net}")
                    terminals.add(pin)
                elif section == "*CONN" and kind == "*N":
                    if len(fields) != 5 or fields[2] != "*C" or not all(
                            math.isfinite(float(v)) for v in fields[3:]):
                        raise ValueError(f"Malformed internal-node coordinates on {net}")
                    # Different model nodes can occupy the same layout coordinate.
                    # Only an explicit resistor establishes conduction between them.
                    local_nodes.add(identifier(fields[1], names))
                elif section == "*RES" and kind.isdigit() and len(fields) == 4:
                    a, b = (identifier(f, names) for f in fields[1:3])
                    ohms = float(fields[3])
                    if not math.isfinite(ohms) or ohms < 0:
                        raise ValueError(f"Invalid resistance on {net}")
                    graph[a].add(b)
                    graph[b].add(a)
                elif section == "*CAP" and kind.isdigit() and len(fields) in (3, 4):
                    if not math.isfinite(float(fields[-1])):
                        raise ValueError(f"Invalid capacitance on {net}")
                    for token in fields[1:-1]:
                        node = identifier(token, names)
                        # A grounded capacitor is local. A coupling capacitor may refer
                        # to a neighbouring net; only this net's numbered nodes belong here.
                        if len(fields) == 3 or (len(node) == 2 and node[0] == net and node[1].isdecimal()):
                            local_nodes.add(node)
                else:
                    raise ValueError(f"Unexpected {section} record on {net}")
    if net is not None or len(seen) != expected_nets or sha.hexdigest() != expected_sha256:
        raise ValueError("Truncated SPEF, net count mismatch or source digest mismatch")
    result = {"sha256": sha.hexdigest(), "top": top, "distributed_nets": len(seen),
              "declared_terminals": total_pins, "single_terminal_nets": single_pin_nets,
              "disconnected_nets": failures}
    if physical is not None:
        for net in physical.keys() - seen:
            pin_mismatches[net] = {"missing": sorted(map(display, physical[net])), "unexpected": []}
        result.update(physical_def=def_summary, terminal_mismatches=pin_mismatches)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spef", type=Path)
    parser.add_argument("--top", required=True)
    parser.add_argument("--expect-nets", required=True, type=int)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--def-file", type=Path, help="compare terminals with this OpenROAD routed DEF")
    parser.add_argument("--def-sha256", help="expected SHA-256 of the independent routed DEF")
    args = parser.parse_args()
    try:
        result = audit(args.spef, top=args.top, expected_nets=args.expect_nets,
                       expected_sha256=args.sha256, def_path=args.def_file, def_sha256=args.def_sha256)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")
    print(json.dumps(result, indent=2))
    return 1 if result["disconnected_nets"] or result.get("terminal_mismatches") else 0


if __name__ == "__main__":
    raise SystemExit(main())
