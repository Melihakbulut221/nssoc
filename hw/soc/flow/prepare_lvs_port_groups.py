#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Encode proven Verilog port aliases for the IHP SPICE reader and retain every external port.

The stock extractor uses a sorted comma-separated label for a conductor bearing
several different port texts. Generate that spelling solely from the structural
source. Keep the original CDL and an independently recheckable named interface.
This reader accepts one flattened OpenROAD top with X instances or four-terminal MOS.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import tempfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def structural_interface(text, top):
    ident = r'[a-zA-Z_][\w$]*'
    if re.search(r'//|/\*|`', text):
        raise ValueError("Expected expanded structural Verilog without comments or directives")
    header = re.match(r'\s*module\s+(' + ident + r')\s*\(([^();]+)\)\s*;', text)
    if not header or header[1] != top or len(re.findall(r'\bmodule\b', text)) != 1 or not re.search(r'\bendmodule\s*\Z', text):
        raise ValueError("Expected a single named structural top")
    declared = {}
    for statement in re.findall(r'\b(?:input|output|inout)\b[^;]*;', text):
        pin = re.fullmatch(r'(?:input|output|inout)\s+(?:\[(\d+):(\d+)\]\s+)?(' + ident + r')\s*;', statement)
        if not pin or pin[3] in declared:
            raise ValueError("Unsupported or duplicate formal port declaration")
        if pin[1] is None:
            declared[pin[3]] = [pin[3]]
        else:
            lo, hi = sorted((int(pin[1]), int(pin[2])))
            declared[pin[3]] = [f'{pin[3]}[{bit}]' for bit in range(lo, hi + 1)]
    if Counter(p.strip() for p in header[2].split(',')) != Counter(declared.keys()):
        raise ValueError("Verilog header and port declaration inventory differ")
    formals = {pin for pins in declared.values() for pin in pins}
    assigns = {}
    rhs = r'(?:\\[^\s;]+|' + ident + ')'
    # Only scalar, explicit port-to-wire continuous assignments are supported.
    internal = {w.removeprefix('\\') for w in re.findall(r'^\s*wire\s+(' + rhs + r')\s*;', text, re.M)}
    for statement in re.findall(r'\bassign\b[^;]*;', text):
        link = re.fullmatch(r'assign\s+(' + ident + r')\s*=\s*(' + rhs + r')\s*;', statement)
        if not link or link[1] not in formals or link[1] in assigns:
            raise ValueError("Unsupported or multiply driven port assignment")
        source = link[2].removeprefix('\\')
        if source not in internal and source not in formals:
            raise ValueError("Port alias has no declared source")
        assigns[link[1]] = source
    return formals, assigns


def statements(text):
    pending = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(('*.', '*|', '*$')) and line != '*.BUSDELIMITER [':
            raise ValueError("Unsupported CDL annotation")
        if line.startswith('+'):
            if not pending:
                raise ValueError("Unattached CDL continuation")
            pending.extend(line[1:].split())
        else:
            if pending:
                yield pending
            pending = []
            if line and not line.startswith('*'):
                pending = line.split()
    if pending:
        yield pending


def wrapped(tokens):
    lines = []
    line = tokens[0]
    for token in tokens[1:]:
        if len(line) + len(token) > 105:
            lines.append(line)
            line = '+ ' + token
        else:
            line += ' ' + token
    return '\n'.join([*lines, line])


def prepare(hdl, cdl, top, supplies):
    formals, aliases = structural_interface(hdl.decode('ascii'), top)
    source = iter(statements(cdl.decode('ascii')))
    header = next(source, [])
    if len(header) < 3 or header[:2] != ['.SUBCKT', top]:
        raise ValueError("Expected the named top-level CDL subcircuit")
    ports = header[2:]
    if len(set(supplies)) != len(supplies) or formals.intersection(supplies) or set(ports) != formals.union(supplies):
        raise ValueError("Golden Verilog, explicit supply list and original CDL port inventories differ")
    if len({p.casefold() for p in ports}) != len(ports) or any(not re.fullmatch(r'[A-Za-z_][\w$]*(?:\[\d+\])?', p) for p in ports):
        raise ValueError("Ambiguous original port spelling")
    by_source = {}
    for pin in ports:
        root = pin
        seen = set()
        while root in aliases:
            if root in seen:
                raise ValueError("Cyclic port aliases")
            seen.add(root)
            root = aliases[root]
        by_source.setdefault(root, []).append(pin)
    names = {}
    classes = []
    multi = {}
    for root, members in by_source.items():
        members = sorted(members)
        combined = ','.join(members)
        classes.append(members)
        if len(members) > 1:
            for alias in {*members, root}:
                names[alias] = combined
            multi[combined] = set()
    folded = {name.casefold(): name for name in [*ports, *names]}
    if len(folded) != len(set(ports) | names.keys()):
        raise ValueError("Case-insensitive source node collision")
    output = []
    if '*.BUSDELIMITER [' in cdl.decode('ascii').splitlines():
        output.append('*.BUSDELIMITER [')
    output.append(wrapped(['.SUBCKT', top, *[','.join(group) for group in classes]]))
    seen_instances = set()
    node_count = 0
    for tokens in source:
        if tokens[0].upper() == '.ENDS':
            if tokens not in (['.ENDS'], ['.ENDS', top]) or next(source, None) is not None:
                raise ValueError("Unexpected top boundary or additional CDL definition")
            output.append(' '.join(tokens))
            break
        kind = tokens[0][0].upper()
        if kind == 'X' and len(tokens) >= 3 and all('=' not in t for t in tokens):
            end = len(tokens) - 1
        elif kind == 'M' and len(tokens) >= 6 and all('=' in t for t in tokens[6:]):
            end = 5
        else:
            raise ValueError("Unsupported original CDL statement or instance")
        instance = tokens[0].casefold()
        if instance in seen_instances:
            raise ValueError("Duplicate CDL instance")
        seen_instances.add(instance)
        for pos in range(1, end):
            old = tokens[pos]
            if ',' in old or old == '$':
                raise ValueError("Ambiguous original CDL node spelling")
            if old.casefold() in folded and old != folded[old.casefold()]:
                raise ValueError("Case-insensitive CDL node collision")
            if old in names:
                combined = names[old]
                multi[combined].add(old)
                tokens[pos] = combined
        node_count += end - 1
        output.append(wrapped(tokens))
    else:
        raise ValueError("Missing top-level .ENDS")
    if not seen_instances or any(len(active) != 1 for active in multi.values()):
        raise ValueError("Each source alias class needs exactly one used original CDL node")
    encoded = ('\n'.join(output) + '\n').encode('ascii')
    contract = dict(top=top, original_ports=ports, groups=classes, explicit_supplies=list(supplies),
                    original_cdl_sha256=digest(cdl), verilog_sha256=digest(hdl),
                    comparison_cdl_sha256=digest(encoded), instances=len(seen_instances),
                    instance_terminals=node_count)
    return encoded, (json.dumps(contract, indent=2) + '\n').encode()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('verilog', 'original-cdl', 'comparison-cdl', 'port-map'):
        p.add_argument('--' + arg, required=True, type=Path)
    p.add_argument('--top', required=True)
    p.add_argument('--supply', action='append', default=[])
    p.add_argument('--check', action='store_true', help='Recompute and verify both previously written files')
    a = p.parse_args()
    files = [a.verilog, a.original_cdl, a.comparison_cdl, a.port_map]
    if len({f.resolve() for f in files}) != len(files):
        p.error('Source and output paths must be distinct')
    enc, port_map = prepare(a.verilog.read_bytes(), a.original_cdl.read_bytes(), a.top, a.supply)
    for target, contents in ((a.comparison_cdl, enc), (a.port_map, port_map)):
        if a.check:
            if target.read_bytes() != contents:
                raise ValueError('Source-bound file differs: ' + str(target))
        else:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                tmp.write(contents)
            Path(tmp.name).replace(target)


if __name__ == '__main__':
    main()
