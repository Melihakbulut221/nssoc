# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Compare the synchronized POR tree from one clocked, powered PCIe-enabled SoC checkpoint."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from check_por_guides import BRANCHES, CONTROL, ROOT
from check_reset_tree import read_def, verify
from placed_reset_experiment import (
    HERE, NETLIST_SHA, SDC_SHA, canonical_netlist, digest, require_hash, run_native, tcl, timing_commands,
)
from second_reset_experiment import (
    OPENROAD, OPENSTA, executable, libraries, net_signatures, physical_environment, read_report, transitions,
)


PVT = {"slow": "nom_slow_1p08V_125C", "typical": "nom_typ_1p20V_25C", "fast": "nom_fast_1p32V_m40C"}
DRIVER = "$auto$ff.cc:337:slice$1183684"
RAM = "u_ram.g_ram_2048x64_ecc.u_b2/A_DIN[7]"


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
    paths = {"CONTROL": args.control, "INCREMENTAL": args.out / "incremental/routed.odb",
             "CANDIDATE": args.out / "fixed/routed.odb", "REPORT": args.out / "native-guides.json"}
    env = dict(os.environ, **{"NSSOC_POR_" + k: str(v) for k, v in paths.items()})
    with (args.out / "native-guides.log").open("x") as log:
        subprocess.run([args.openroad, "-no_init", "-python", "-exit", str(HERE / "check_por_guides.py")],
                       env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=360)
    if json.loads(paths["REPORT"].read_text())["odb_sha256"] != {
            k.lower(): digest(v) for k, v in paths.items() if k != "REPORT"}:
        raise ValueError("guide comparison did not authenticate the measured ODBs")


def screen(args):
    arm = args.arm
    odb = args.control if arm == "control" else args.out / "fixed/routed.odb"
    out = args.out / (arm + "-screen")
    archived = args.archive / "map01/soc_top.netlist.v"
    require_hash(archived, NETLIST_SHA)
    native(args, out, odb, "estimate", ["estimate_parasitics -global_routing -spef_file guide.spef",
           "write_global_route_segments route.segs", "write_verilog physical.v"], routing_rc=True)
    netlist = out / "soc_top.sta.v"
    canonical_netlist(out / "physical.v", netlist, archived)
    sdc = args.first / "prepared/physical.sdc"
    require_hash(sdc, SDC_SHA)
    inputs = {"odb": digest(odb), "netlist": digest(netlist), "source_sdc": SDC_SHA,
              "route_segments": digest(out / "route.segs")}
    for corner, models in libraries(args).items():
        spef = out / ("guide_" + PVT[corner] + ".spef")
        cmds = timing_commands([f"read_liberty {tcl(p)}" for p in models], corner, netlist,
                               spef, sdc, propagated=True, endpoint_file=corner + ".tsv")
        cmds += ["puts POR_WITNESS", f"set launch [get_pins -quiet {tcl(DRIVER + '/CLK')}]",
                 f"set endpoint [get_pins -quiet {tcl(RAM)}]",
                 'if {[llength $launch]!=1 || [llength $endpoint]!=1} {error "unbound POR witness"}',
                 "report_checks -from $launch -to $endpoint -path_delay max -format full_clock_expanded"
                 " -fields {fanout cap slew input_pin net} -digits 8 -no_line_splits", "puts POR_WITNESS_END"]
        run_native(out, corner, [args.sta, "-no_init", "-exit"], cmds, 360, OPENSTA)
        _, _, applied, _ = read_report(out, corner, True)
        inputs[corner] = {"spef": digest(spef), "census": digest(out / (corner + ".tsv")), "applied_sdc": applied}
    (out / "inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")


def compare(args):
    audited = json.loads((args.out / "native-guides.json").read_text())["odb_sha256"]
    inputs = {}
    for arm in ("control", "candidate"):
        directory = args.out / (arm + "-screen")
        inputs[arm] = json.loads((directory / "inputs.json").read_text())
        if inputs[arm]["odb"] != audited[arm] or inputs[arm]["source_sdc"] != SDC_SHA:
            raise ValueError(f"{arm} timing inputs differ from the audited physical comparison")
        require_hash(directory / "soc_top.sta.v", inputs[arm]["netlist"])
    result = {}
    checked = set()
    for corner in PVT:
        paths = [args.out / (arm + "-screen") / ("guide_" + PVT[corner] + ".spef")
                 for arm in ("control", "candidate")]
        expected = tuple(inputs[arm][corner]["spef"] for arm in ("control", "candidate"))
        for path, sha in zip(paths, expected):
            require_hash(path, sha)
        if expected not in checked:
            original, repaired = (net_signatures(path, guides=False) for path in paths)
            if (repaired.keys() != original.keys() | BRANCHES or ROOT not in original
                    or {n for n in original if repaired[n] != original[n]} != {ROOT}):
                raise ValueError(f"unrelated or missing guide parasitics in {corner}")
            checked.add(expected)
        for arm, spef in zip(("control", "candidate"), paths):
            directory = args.out / (arm + "-screen")
            require_hash(directory / (corner + ".tsv"), inputs[arm][corner]["census"])
            script = (directory / (corner + ".tcl")).read_text().splitlines()
            for command, path in (("read_spef", spef), ("read_verilog", directory / "soc_top.sta.v")):
                if [line for line in script if line.startswith(command + " ")] != [f"{command} {tcl(path)}"]:
                    raise ValueError(f"{arm} {corner} measured an unexpected input for {command}")
        a, b = [read_report(args.out / (arm + "-screen"), corner, True) for arm in ("control", "candidate")]
        if a[2:] != b[2:]:
            raise ValueError(f"applied SDC or parasitic annotation coverage differs in {corner}")
        result[corner] = {mode: {"control": a[1][mode], "candidate": b[1][mode],
                                 **transitions(a[0], b[0], mode)} for mode in ("min", "max")}
    path = args.out / "guide-timing.json"
    data = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if path.exists() and path.read_text() != data:
        raise ValueError("existing timing comparison differs from the current inputs")
    path.write_text(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("guides", "audit", "screen", "compare"))
    parser.add_argument("--control", type=Path, required=True, help="Frozen second-repair post-CTS, post-PDN global ODB")
    parser.add_argument("--first", type=Path, required=True, help="First repair archive containing prepared/physical.sdc")
    parser.add_argument("--archive", type=Path, required=True, help="Unpacked October packet mapping capsule")
    parser.add_argument("--lib-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--openroad", type=executable, default="openroad")
    parser.add_argument("--sta", type=executable, default="sta")
    parser.add_argument("--arm", choices=("control", "candidate"))
    args = parser.parse_args()
    for key in ("control", "first", "archive", "lib_dir", "out"):
        setattr(args, key, getattr(args, key).resolve())
    if bool(args.arm) != (args.action == "screen"):
        parser.error("screen requires --arm, which applies only to screen")
    require_hash(args.control, CONTROL)
    {"guides": guides, "audit": audit, "screen": screen, "compare": compare}[args.action](args)
