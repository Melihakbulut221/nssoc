# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Compare the synchronized POR tree from one clocked, powered PCIe-enabled SoC checkpoint."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess

from check_por_guides import BRANCHES, BUFFERED, CONTROL, ROOT
from check_reset_tree import pins, read_def, verify
from placed_reset_experiment import (
    HERE, NETLIST_SHA, SDC_SHA, canonical_netlist, digest, require_hash, run_native, tcl, timing_commands,
)
from second_reset_experiment import (
    OPENROAD, OPENSTA, executable, libraries, net_signatures, physical_environment, read_report, transitions,
)


PVT = {"slow": "nom_slow_1p08V_125C", "typical": "nom_typ_1p20V_25C", "fast": "nom_fast_1p32V_m40C"}
DRIVER = "$auto$ff.cc:337:slice$1183684"
RAM = "u_ram.g_ram_2048x64_ecc.u_b2/A_DIN[7]"
DIODES = {f"nssoc_por_protection_{n:04d}/A" for n in (73, 74)}


def native(args, directory, odb, stem, body, *, routing_rc=False):
    directory.mkdir(parents=True, exist_ok=False)
    config = directory / "env.tcl"
    adjustment = json.loads((args.first / "prepared/config.json").read_text())["GRT_ADJUSTMENT"]
    if float(adjustment) != 0.2:
        raise ValueError("packet mapping global routing adjustment differs")
    config.write_text("\n".join([
        f"source {tcl(HERE / 'reset_cts_env.tcl')}",
        "set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 0",
        "set ::env(GRT_MACRO_EXTENSION) 0",
        f"set ::env(GRT_ADJUSTMENT) {float(adjustment)}",
        "set ::env(GRT_LAYER_ADJUSTMENTS) [split $::env(GRT_LAYER_ADJUSTMENTS) ,]",
    ]) + "\n")
    setup = physical_environment(args, odb, directory, stem)
    setup += [f"set ::env(_TCL_ENV_IN) {tcl(config)}",
              "source $::env(SCRIPTS_DIR)/openroad/common/io.tcl", "read_current_odb"]
    if routing_rc:
        setup += ["set_propagated_clock [all_clocks]",
                  "source $::env(SCRIPTS_DIR)/openroad/common/set_routing_layers.tcl",
                  "source $::env(SCRIPTS_DIR)/openroad/common/set_layer_adjustments.tcl",
                  "set_macro_extension $::env(GRT_MACRO_EXTENSION)",
                  "source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl"]
    return run_native(directory, stem, [args.openroad, "-no_init", "-threads", "2", "-exit"],
                      setup + body, 1200, OPENROAD)


def guides(args):
    inc, fixed = args.out / "incremental", args.out / "fixed"
    place = [f"source {tcl(HERE / 'reset_tree.tcl')}", "nssoc_reset::place_tree por", "global_connect"]
    export = ["check_placement -verbose", f"source {tcl(HERE / 'reset_macro_supplies.tcl')}",
              "write_db routed.odb", "write_def routed.def", "write_guides routed.guide"]
    # Materialize the original routes before starting the native incremental transaction.
    report = native(args, inc, args.control, "global", [
        "estimate_parasitics -global_routing", "write_def control.def", "global_route -start_incremental",
        *place, "global_route -end_incremental -congestion_iterations 50 -verbose", *export],
        routing_rc=True)
    if "[INFO GRT-0009] rerouting 77 nets." not in report:
        raise ValueError("incremental route did not select exactly the POR tree")
    native(args, fixed, args.control, "scope", [*place, f"source {tcl(HERE / 'por_route_guides.tcl')}",
           f"nssoc_reset::copy_por_guides {tcl(inc / 'routed.odb')}", *export])
    scope = verify(read_def(inc / "control.def"), read_def(fixed / "routed.def"), 690, 76,
                   root=ROOT, driver=(DRIVER, "Q"), prefix="nssoc_por")
    (fixed / "scope.json").write_text(json.dumps(scope, indent=2) + "\n")
    audit(args)


def audit(args):
    audit_guides(args, args.control, args.out, "tree")


def audit_guides(args, source, directory, scope):
    paths = {"CONTROL": source, "INCREMENTAL": directory / "incremental/routed.odb",
             "CANDIDATE": directory / "fixed/routed.odb", "REPORT": directory / "native-guides.json"}
    env = dict(os.environ, NSSOC_POR_SCOPE=scope, **{"NSSOC_POR_" + k: str(v) for k, v in paths.items()})
    with (directory / "native-guides.log").open("x") as log:
        subprocess.run([args.openroad, "-no_init", "-python", "-exit", str(HERE / "check_por_guides.py")],
                       env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=360)
    if json.loads(paths["REPORT"].read_text())["odb_sha256"] != {
            k.lower(): digest(v) for k, v in paths.items() if k != "REPORT"}:
        raise ValueError("guide comparison did not authenticate the measured ODBs")


def check_diode_def(before, after, added):
    cells, nets, other = before
    placed, final, remainder = after
    if (other != remainder or nets.keys() != final.keys() or placed.keys() != cells.keys() | added
            or any(placed[name] != record for name, record in cells.items())
            or any(final[name] != record for name, record in nets.items() if name != ROOT)):
        raise ValueError("non-target placement, connectivity, or DEF sections changed")
    if any(placed[n].split()[0] != "sg13g2_antennanp" or "+ PLACED " not in placed[n] for n in added):
        raise ValueError("unexpected diode master or location")
    expected = Counter(pins(nets[ROOT])) + Counter((name, "A") for name in added)
    if Counter(pins(final[ROOT])) != expected:
        raise ValueError("missing or incorrect root or diode terminal")
    return {"unchanged_cells": len(cells), "unchanged_other_nets": len(nets) - 1, "placed_diodes": sorted(added)}


def diode_capacitance(model):
    body = model.read_text()
    cells = re.findall(r"^\s*cell\s*\(sg13g2_antennanp\)\s*\{(.*?)(?=^\s*cell\s*\(|\Z)", body, re.M | re.S)
    if len(cells) != 1 or not re.search(r"capacitive_load_unit\s*\(\s*1\s*,\s*pf\s*\)", body, re.I):
        raise ValueError("expected one pinned antenna diode model with pF units")
    cell = cells[0]
    caps = re.findall(r"^\s*capacitance\s*:\s*([\d.]+)\s*;", cell, re.M)
    if (re.findall(r"^\s*pin\s*\(([^)]+)\)", cell, re.M) != ["A"] or
            re.findall(r'^\s*direction\s*:\s*"?(\w+)"?\s*;', cell, re.M) != ["input"] or
            re.search(r"\b(?:timing|ff|latch)\s*\(", cell) or len(caps) != 1 or float(caps[0]) <= 0):
        raise ValueError("unexpected signal pin, timing arc or electrical load on the antenna diode")
    return float(caps[0])


def root_antenna_result(report, log):
    gates = [f"nssoc_por_buf_{n:04d}/A" for n in range(70, 77)]
    if (re.findall(r"^Net: (\S+)$", report, re.M) != [ROOT]
            or sorted(re.findall(r"^  Pin:\s+(\S+) \((\S+)\)$", report, re.M)) != [(p, "sg13g2_buf_4") for p in gates]):
        raise ValueError("antenna report does not cover the seven original gate inputs")
    metal2 = {}
    bad = []
    for block in report.split("  Pin:")[1:]:
        pin = block.split()[0]
        sections = re.findall(r"^    Layer: Metal2\n(.*?)(?=^    Layer:|\Z)", block, re.M | re.S)
        ratio = (r"^      Cumulative area ratio:\s+([\d.]+)\n"
                 r"      Required ratio:\s+([\d.]+) \(Cumulative area\)( \(VIOLATED\))? *$")
        entries = re.findall(ratio, sections[0], re.M) if len(sections) == 1 else []
        if pin not in gates or len(entries) != 1:
            raise ValueError(f"missing Metal2 cumulative area measurement on {pin}")
        value, limit, marked = entries[0]
        value, limit = float(value), float(limit)
        # The native report rounds both numbers. When they print equal the native flag is decisive.
        if limit <= 0 or (value != limit and (value > limit) != bool(marked)):
            raise ValueError(f"inconsistent Metal2 antenna measurement on {pin}")
        metal2[pin] = {"ratio": value, "limit": limit, "violated": bool(marked)}
        if "(VIOLATED)" in block:
            bad.append(pin)
    for match, expected in [(r"^\[INFO ANT-0002\] Found (\d+) net violations\.$", int(bool(bad))),
                            (r"^\[INFO ANT-0001\] Found (\d+) pin violations\.$", len(bad)),
                            (r"^NSSOC_POR_BAD_ROOT (\d+)$", int(bool(bad)))]:
        if re.findall(match, log, re.M) != [str(expected)]:
            raise ValueError("native antenna counts differ from the complete pin report")
    return {"metal2_by_pin": metal2, "violating_root_gate_pins": bad}


def antenna(args):
    source = args.out / "fixed/routed.odb"
    require_hash(source, BUFFERED)
    out = args.out / ("antenna-" + args.diode_pins.replace(",", "-"))
    branches = args.diode_pins.split(",")
    place = [f"source {tcl(HERE / 'por_antenna_diodes.tcl')}",
             f"nssoc_reset::place_root_diodes {tcl(' '.join(branches))}"]
    inc = out / "incremental"
    log = native(args, inc, source, "route", ["estimate_parasitics -global_routing",
        "global_route -start_incremental", *place, "global_route -end_incremental -congestion_iterations 50 -verbose",
        "write_db routed.odb"], routing_rc=True)
    if "[INFO GRT-0009] rerouting 1 nets." not in log:
        raise ValueError("incremental antenna probe did not route exactly one net")
    fixed = out / "fixed"
    native(args, fixed, source, "scope", [*place, f"source {tcl(HERE / 'por_route_guides.tcl')}",
        f"nssoc_reset::copy_por_guides {tcl(inc / 'routed.odb')} root", "write_db routed.odb", "write_def routed.def"])
    verify_antenna(args)


def verify_antenna(args):
    source = args.out / "fixed/routed.odb"
    require_hash(source, BUFFERED)
    out = args.out / ("antenna-" + args.diode_pins.replace(",", "-"))
    fixed = out / "fixed"
    added = {f"nssoc_por_protection_{int(n):04d}" for n in args.diode_pins.split(",")}
    scope = check_diode_def(read_def(args.out / "fixed/routed.def"), read_def(fixed / "routed.def"), added)
    audit_guides(args, source, out, "root")
    check = out / "check"
    log = native(args, check, fixed / "routed.odb", "antenna", [
        "check_placement -verbose", "write_def readback.def",
        "set count [check_antennas -net rst_por_sync_n -verbose -report_file root.rpt]",
        'puts "NSSOC_POR_BAD_ROOT $count"'], routing_rc=True)
    if digest(check / "readback.def") != digest(fixed / "routed.def"):
        raise ValueError("antenna-check ODB differs from the DEF used for placement and terminal comparison")
    report = (check / "root.rpt").read_text()
    result = root_antenna_result(report, log)
    scope.update(source_odb=BUFFERED, candidate_odb=digest(fixed / "routed.odb"), antenna_report=digest(check / "root.rpt"),
                 **result)
    (out / "diode-result.json").write_text(json.dumps(scope, indent=2) + "\n")
    if result["violating_root_gate_pins"]:
        raise SystemExit("Root antenna remains open on " + ", ".join(result["violating_root_gate_pins"]))


def screen(args):
    arm = args.arm
    odb = args.control if arm == "control" else args.out / "fixed/routed.odb"
    out = args.out / (arm + "-screen")
    export = []
    if arm == "protected":
        arm_dir, odb = protected_layout(args)
        export = ["check_placement -verbose", "write_def readback.def"]
    archived = args.archive / "map01/soc_top.netlist.v"
    require_hash(archived, NETLIST_SHA)
    native(args, out, odb, "estimate", ["estimate_parasitics -global_routing -spef_file guide.spef",
           "write_global_route_segments route.segs", "write_verilog physical.v", *export], routing_rc=True)
    if arm == "protected" and digest(out / "readback.def") != digest(arm_dir / "fixed/routed.def"):
        raise ValueError("screened ODB does not reproduce the placement and connection audit")
    netlist = out / "soc_top.sta.v"
    canonical_netlist(out / "physical.v", netlist, archived)
    sdc = args.first / "prepared/physical.sdc"
    require_hash(sdc, SDC_SHA)
    inputs = {"odb": digest(odb), "netlist": digest(netlist), "source_sdc": SDC_SHA,
              "route_segments": digest(out / "route.segs")}
    for corner, models in libraries(args).items():
        caps = {}
        if arm == "protected":
            stdcell, = [lib for lib in models if "stdcell" in lib.name]
            caps["diode_input_capacitance_pf"] = diode_capacitance(stdcell)
        spef = out / ("guide_" + PVT[corner] + ".spef")
        cmds = timing_commands([f"read_liberty {tcl(p)}" for p in models], corner, netlist,
                               spef, sdc, propagated=True, endpoint_file=corner + ".tsv")
        cmds += ["puts POR_WITNESS", f"set launch [get_pins -quiet {tcl(DRIVER + '/CLK')}]",
                 f"set endpoint [get_pins -quiet {tcl(RAM)}]",
                 'if {[llength $launch]!=1 || [llength $endpoint]!=1} {error "unbound POR witness"}',
                 "report_checks -from $launch -to $endpoint -path_delay max -format full_clock_expanded"
                 " -fields {fanout cap slew input_pin net} -digits 8 -no_line_splits", "puts POR_WITNESS_END"]
        run_native(out, corner, [args.sta, "-no_init", "-exit"], cmds, 360, OPENSTA)
        _, _, applied, _ = read_report(out, corner, True, passive_inputs=DIODES if arm == "protected" else ())
        inputs[corner] = {"spef": digest(spef), "census": digest(out / (corner + ".tsv")), "applied_sdc": applied, **caps}
    (out / "inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")


def protected_layout(args):
    directory = args.out / "antenna-73-74"
    odb = directory / "fixed/routed.odb"
    receipt = json.loads((directory / "diode-result.json").read_text())
    audited = json.loads((directory / "native-guides.json").read_text())["odb_sha256"]
    check = directory / "check"
    require_hash(check / "root.rpt", receipt["antenna_report"])
    result = root_antenna_result((check / "root.rpt").read_text(), (check / "antenna.log").read_text())
    if (audited["control"] != BUFFERED or receipt["source_odb"] != BUFFERED or
            receipt["candidate_odb"] != audited["candidate"] or result["violating_root_gate_pins"] or
            receipt["violating_root_gate_pins"] != result["violating_root_gate_pins"] or
            {n + "/A" for n in receipt["placed_diodes"]} != DIODES or
            receipt["metal2_by_pin"] != result["metal2_by_pin"]):
        raise ValueError("protected layout lacks a matching, clean seven-pin antenna receipt")
    require_hash(odb, audited["candidate"])
    return directory, odb


def align_passive_inputs(original, actual, passive):
    if actual.keys() - original.keys() != set(passive) or original.keys() - actual.keys():
        raise ValueError("functional endpoint inventory changed")
    empty = {"min": None, "max": None}
    if any(actual[pin] != empty for pin in passive):
        raise ValueError("antenna diode acquired a timing check")
    return {**original, **{pin: empty for pin in passive}}


def compare_screens(directories, audited, added, destination, *, passive_inputs=frozenset()):
    inputs = {}
    for arm, directory in directories.items():
        inputs[arm] = json.loads((directory / "inputs.json").read_text())
        if inputs[arm]["odb"] != audited[arm] or inputs[arm]["source_sdc"] != SDC_SHA:
            raise ValueError(f"{arm} timing inputs differ from the audited physical comparison")
        require_hash(directory / "soc_top.sta.v", inputs[arm]["netlist"])
    result = {}
    checked = set()
    for corner in PVT:
        paths = [directories[arm] / ("guide_" + PVT[corner] + ".spef") for arm in ("control", "candidate")]
        expected = tuple(inputs[arm][corner]["spef"] for arm in ("control", "candidate"))
        for path, sha in zip(paths, expected):
            require_hash(path, sha)
        if expected not in checked:
            original, repaired = (net_signatures(path, guides=False) for path in paths)
            if (repaired.keys() != original.keys() | added or ROOT not in original
                    or {n for n in original if repaired[n] != original[n]} != {ROOT}):
                raise ValueError(f"unrelated or missing guide parasitics in {corner}")
            checked.add(expected)
        for arm, spef in zip(("control", "candidate"), paths):
            directory = directories[arm]
            require_hash(directory / (corner + ".tsv"), inputs[arm][corner]["census"])
            script = (directory / (corner + ".tcl")).read_text().splitlines()
            for command, path in (("read_spef", spef), ("read_verilog", directory / "soc_top.sta.v")):
                if [line for line in script if line.startswith(command + " ")] != [f"{command} {tcl(path)}"]:
                    raise ValueError(f"{arm} {corner} measured an unexpected input for {command}")
        a = read_report(directories["control"], corner, True)
        b = read_report(directories["candidate"], corner, True, passive_inputs=passive_inputs)
        if a[2:] != b[2:]:
            raise ValueError(f"applied SDC or parasitic annotation coverage differs in {corner}")
        original = align_passive_inputs(a[0], b[0], passive_inputs)
        result[corner] = {mode: {"control": a[1][mode], "candidate": b[1][mode],
                                 **transitions(original, b[0], mode)} for mode in ("min", "max")}
    data = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if destination.exists() and destination.read_text() != data:
        raise ValueError("existing timing comparison differs from the current inputs")
    destination.write_text(data)


def compare(args):
    audits = json.loads((args.out / "native-guides.json").read_text())["odb_sha256"]
    screens = {arm: args.out / (arm + "-screen") for arm in ("control", "candidate")}
    if args.action == "compare":
        compare_screens(screens, audits, BRANCHES, args.out / "guide-timing.json")
        return
    directory, odb = protected_layout(args)
    for arm, additions in (("control", BRANCHES), ("candidate", set())):
        compare_screens({"control": screens[arm], "candidate": args.out / "protected-screen"},
                        {"control": audits[arm], "candidate": digest(odb)}, additions,
                        directory / ("timing-vs-" + arm + ".json"), passive_inputs=DIODES)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("guides", "audit", "screen", "compare", "antenna", "verify-antenna",
                                           "compare-protection"))
    parser.add_argument("--control", type=Path, required=True, help="Frozen second-repair post-CTS, post-PDN global ODB")
    parser.add_argument("--first", type=Path, required=True, help="First repair archive containing prepared/physical.sdc")
    parser.add_argument("--archive", type=Path, required=True, help="Unpacked October packet mapping capsule")
    parser.add_argument("--lib-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--openroad", type=executable, default="openroad")
    parser.add_argument("--sta", type=executable, default="sta")
    parser.add_argument("--arm", choices=("control", "candidate", "protected"))
    parser.add_argument("--diode-pins", choices=("74", "73,74"), help="root antenna probe target buffer numbers")
    args = parser.parse_args()
    for key in ("control", "first", "archive", "lib_dir", "out"):
        setattr(args, key, getattr(args, key).resolve())
    if bool(args.arm) != (args.action == "screen"):
        parser.error("screen requires --arm, which applies only to screen")
    if bool(args.diode_pins) != (args.action in {"antenna", "verify-antenna"}):
        parser.error("antenna and verify-antenna require --diode-pins")
    require_hash(args.control, CONTROL)
    {"guides": guides, "audit": audit, "screen": screen, "compare": compare, "compare-protection": compare,
     "antenna": antenna, "verify-antenna": verify_antenna}[args.action](args)
