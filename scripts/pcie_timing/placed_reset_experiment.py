# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the pre-CTS reset-tree A/B on the archived 2026-10-08 packet SoC.

Supply the unpacked packet-mapping capsule, its pinned Liberty/LEF files, OpenROAD
dcf36133, and the per-load-slew corrected OpenSTA. All outputs go in a new directory.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from check_reset_tree import read_def, verify


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CORNERS = {"slow": "slow", "typical": "typ", "fast": "fast"}
MAP_SHA = "d6b37135d502912c8b6179cba004bccec15831f63f53b7a7d56971c84ad40703"
NETLIST_SHA = "61a6a533683609e5d090d559cdc4f0e85ea54f3df0e491c42c2232f5fa6df764"
TECH_MANIFEST_SHA = "119d27452c72e2e12f0bcb454cdebd36973e630a2a0d0a622346b11f4fe0ef37"
SDC_SHA = "c8a87f538c19e248519bd07ae4821b4a23b0b3a5039c5ecee5c414554b8e0dfb"


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            sha.update(chunk)
    return sha.hexdigest()


def require_hash(path, expected):
    if digest(path) != expected:
        raise ValueError(f"input bytes differ: {path.name}")


def tcl(value):
    value = str(value)
    if any(char in value for char in "{}\n\r") or value.endswith("\\"):
        raise ValueError(f"unsupported Tcl argument: {value!r}")
    return "{" + value + "}"


def run_native(directory, name, cmd, lines, limit, version):
    script = directory / (name + ".tcl")
    script.write_text("if {[catch {\n" + "\n".join(lines) +
                      '\n} reason]} {puts stderr "NSSOC_ERROR $reason"; exit 1}\nputs NSSOC_COMPLETE\nexit\n')
    with (directory / (name + ".log")).open("w") as log:
        subprocess.run([*cmd, script.name], cwd=directory, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=limit)
    report = (directory / (name + ".log")).read_text()
    if (version not in report or report.splitlines().count("NSSOC_COMPLETE") != 1 or
            re.search(r"^(Error:|\[ERROR)", report, re.M)):
        raise ValueError(f"incomplete native stage: {name}")
    return report


def canonical_netlist(source, target, archived):
    # In this flat OpenDB export a literal interior backslash is doubled by write_verilog.
    # Only rewrite escaped identifiers. Reject collisions and require byte-for-byte inversion.
    text = source.read_text()
    if '"' in text or "/*" in text or "//" in text:
        raise ValueError("expected the pinned structural Verilog writer")
    origins = {}

    def identifier(match):
        raw = match[0]
        name = raw[:1] + raw[1:].replace("\\\\", "\\")
        if name[:1] + name[1:].replace("\\", "\\\\") != raw or origins.setdefault(name, raw) != raw:
            raise ValueError(f"non-invertible identifier {raw}")
        return name

    text = re.sub(r"\\\S+", identifier, text)
    # OpenROAD also enumerates boundary terminals in its internal order. Restore
    # the archived positional interface and declaration order before standalone STA.
    header = re.compile(r"\bmodule soc_top\s*\(\s*([^;)]+)\s*\)\s*;")
    original_text = archived.read_text()
    original = header.search(original_text)
    written = header.search(text)
    if not original or not written:
        raise ValueError("missing top module header")
    names = [part.strip() for part in original[1].split(",")]
    exported = [part.strip() for part in written[1].split(",")]
    if len(set(names)) != len(names) or sorted(names) != sorted(exported):
        raise ValueError("top boundary port inventory changed")
    decl = re.compile(r"^ *(?:input|output|inout) (?:\[\d+:\d+\] )?(\w+);$", re.M)
    matches = list(decl.finditer(text))
    rows = {m[1]: m[0] for m in matches}
    original_declarations = {m[1]: m[0].strip() for m in decl.finditer(original_text)}
    if (set(rows) != set(names) or len(matches) != len(names) or
            {name: row.strip() for name, row in rows.items()} != original_declarations or
            text[matches[0].start():matches[-1].end()].splitlines() != [m[0] for m in matches]):
        raise ValueError("unexpected exported port declaration block")
    text = text[:matches[0].start()] + "\n".join(rows[n] for n in names) + text[matches[-1].end():]
    target.write_text(text[:written.start()] + original[0] + text[written.end():])


def floorplan(config, preparation, netlist, lefs):
    lines = [f"read_lef {tcl(p)}" for p in lefs]
    lines += ["source typical-libs.tcl", f"read_verilog {tcl(netlist)}", "link_design soc_top",
              "set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 1", "source prepared/physical.sdc",
              "initialize_floorplan -die_area " + tcl(" ".join(map(str, config["DIE_AREA"]))) +
              " -core_area " + tcl(" ".join(map(str, config["CORE_AREA"]))) + " -site CoreSite", "make_tracks"]
    for master, config_view in config["MACROS"].items():
        for name, location in config_view["instances"].items():
            macro = tcl(preparation["odb_macro_names"][name])
            coords = tcl(" ".join(map(str, location["location"])))
            orient = {"N": "R0", "FS": "MX"}[location["orientation"]]
            lines += [f"set inst [[ord::get_db_block] findInst {macro}]",
                      f'if {{$inst eq "NULL" || [[$inst getMaster] getName] ne "{master}"}} {{error "unbound macro"}}',
                      f"place_macro -macro_name {macro} -location {coords} -orientation {orient} -exact"]
    lines += ["cut_rows -halo_width_x 10 -halo_width_y 10", "place_pins -hor_layers Metal3 -ver_layers Metal2",
              "source rc.tcl", f'global_placement -density {config["PL_TARGET_DENSITY_PCT"] / 100}',
              "detailed_placement", "check_placement -verbose"]
    return lines


def reset_wire_caps(spef, branches, pcie_branches=0):
    expected = {"rst_sys_n", "u_pcie.advertiser.rst_ni"}
    expected.update(f"nssoc_reset_net_{i:04d}" for i in range(1, branches + 1))
    expected.update(f"nssoc_pcie_reset_net_{i:04d}" for i in range(1, pcie_branches + 1))
    found = {}
    units = []
    with spef.open() as stream:
        for line in stream:
            if line.startswith("*C_UNIT "):
                units.append(line.split()[1:])
            elif line.startswith("*D_NET "):
                _, name, cap = line.split()
                if name in expected:
                    pf = float(cap)
                    if name in found or not math.isfinite(pf) or pf <= 0:
                        raise ValueError(f"duplicate or empty reset SPEF net {name}")
                    found[name] = pf
    if units != [["1", "PF"]] or found.keys() != expected:
        raise ValueError("reset SPEF coverage differs from DEF")
    return {"covered_nets": len(found), "root_pf": found["rst_sys_n"],
            "downstream_pf": found["u_pcie.advertiser.rst_ni"]}


def timing_commands(setup, tag, verilog, parasitics, sdc="prepared/physical.sdc", *,
                    propagated=False, endpoint_file=None):
    commands = setup + [f"read_verilog {tcl(verilog)}", "link_design soc_top",
                        f"set ::env(OPENLANE_SDC_IDEAL_CLOCKS) {int(not propagated)}", f"source {tcl(sdc)}"]
    if parasitics:
        commands += [f"read_spef {tcl(parasitics)}", "report_parasitic_annotation -report_unannotated"]
    commands += ["report_clock_properties [all_clocks]", f"write_sdc {tag}.sdc", "check_setup -verbose",
                 "report_worst_slack -max -digits 8", "report_worst_slack -min -digits 8",
                 'foreach delay {max min} {puts "VIOLATIONS $delay [sta::endpoint_violation_count $delay]"}',
                 "report_checks -sort_by_slack -path_delay max -group_path_count 1 -format end -digits 8",
                 "report_checks -sort_by_slack -path_delay min -group_path_count 1 -format end -digits 8",
                 "set start [get_pins -quiet {$auto$ff.cc:337:slice$1183688/CLK}]",
                 "set end [get_pins -quiet {$auto$ff.cc:337:slice$1149778/RESET_B}]",
                 'if {[llength $start]!=1 || [llength $end]!=1} {error "unbound recovery witness"}']
    if endpoint_file is not None:
        commands += [f"source {tcl(HERE / 'reset_endpoint_slacks.tcl')}",
                     f"nssoc_reset_endpoint_slacks {tcl(endpoint_file)}"]
    commands += ["puts FIXED_WITNESS", "report_checks -from $start -to $end -path_delay max -format full_clock_expanded"
                 " -fields {fanout cap slew input_pin net} -digits 8 -no_line_splits"]
    return commands


def measure(args):
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    archive = args.archive.resolve()
    mapped, netlist = (archive / "map01" / f for f in ("soc_top.mapped.json", "soc_top.netlist.v"))
    manifest = archive / "preplacement01" / "result.json"
    for path, expected in ((mapped, MAP_SHA), (netlist, NETLIST_SHA), (manifest, TECH_MANIFEST_SHA)):
        require_hash(path, expected)
    tech = {Path(k).name: v for k, v in json.loads(manifest.read_text())["inputs"].items()}
    libraries = {}
    for corner, kind in CORNERS.items():
        group = [args.lib_dir.resolve() / n for n in tech if f"_{kind}_" in n and n.endswith(".lib")]
        libraries[corner] = sorted(group, key=lambda p: ("stdcell" not in p.name, p.name))
        if len(group) != 3:
            raise ValueError("missing standard cell or SRAM timing model")
        for path in group:
            require_hash(path, tech[path.name])
    lefs = [args.lef_dir.resolve() / name for name in tech if name.endswith(".lef")]
    if len(lefs) != 4 or lefs[0].name != "sg13g2_tech.lef":
        raise ValueError("unexpected technology inventory")
    for path in lefs:
        require_hash(path, tech[path.name])
    subprocess.run([sys.executable, REPO / "scripts/prepare_pcie_mainchip_pnr.py",
                    "--mapped-json", mapped, "--netlist", netlist, "--out", out / "prepared"], check=True)
    require_hash(out / "prepared/physical.sdc", SDC_SHA)
    prepare = json.loads((out / "prepared/preparation.json").read_text())
    config = json.loads((out / "prepared/config.json").read_text())
    (out / "typical-libs.tcl").write_text("\n".join(f"read_liberty {tcl(p)}" for p in libraries["typical"]))
    original_rc = (HERE / "run.sh").read_text()
    rc = original_rc[original_rc.index("foreach {l r c} {Metal2 "):original_rc.index(
        "global_placement", original_rc.index("foreach {l r c} {Metal2 "))]
    (out / "rc.tcl").write_text(rc.replace(r"\$", "$"))
    require_hash(out / "rc.tcl", "8c9edb8235e26f0717231f83748ca925dadc52a33dbc6747b100c74aed5c0a82")
    route = [args.openroad, "-no_init", "-threads", "3", "-exit"]
    control = floorplan(config, prepare, netlist, lefs)
    trial = ["source typical-libs.tcl", "read_db control.odb", "set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 1",
             "source prepared/physical.sdc", "source rc.tcl", f"source {tcl(HERE / 'reset_tree.tcl')}",
             "nssoc_reset::place_tree"]
    for layout, commands in (("control", control), ("tree", trial)):
        commands += [f"write_db {layout}.odb", f"write_def {layout}.def", f"write_verilog {layout}.v",
                     f"estimate_parasitics -placement -spef_file {layout}.spef"]
        run_native(out, layout, route, commands, 1200, "OpenROAD dcf36133a369abc8f3c5e5738cd4d82e4903c0e0")
        canonical_netlist(out / (layout + ".v"), out / (layout + ".sta.v"), netlist)
    structure = verify(read_def(out / "control.def"), read_def(out / "tree.def"))
    reset_rc = {"control": reset_wire_caps(out / "control.spef", 0),
                "tree": reset_wire_caps(out / "tree.spef", structure["buffers"])}
    slacks = {}
    baseline_missing = None
    normalized_sdc = None
    historical = json.loads((REPO / "hw/soc/pcie-evidence/20261008-mainchip-packet-mapping/unbuffered-slacks.json").read_text())
    for corner, models in libraries.items():
        setup = [f"read_liberty {tcl(p)}" for p in models]
        for layout, verilog, parasitics in [
                ("unplaced", netlist, None), ("original", netlist, "control.spef"),
                ("control", "control.sta.v", "control.spef"), ("tree", "tree.sta.v", "tree.spef")]:
            tag = f"{layout}-{corner}"
            commands = timing_commands(setup, tag, verilog, parasitics)
            log = run_native(out, tag, [args.sta, "-no_init", "-exit"], commands, 240, "OpenSTA 2.7.0 857316ff00")
            warnings = re.findall(r"^Warning: .*", log, re.M)
            if warnings != ["Warning: There is 1 unconstrained endpoint."] or (
                    warnings[0] + "\n  $auto$ff.cc:337:slice$1183685/D\n") not in log:
                raise ValueError(f"new timing or annotation warning in {tag}")
            applied = (out / (tag + ".sdc")).read_text().partition("current_design ")[2]
            if not applied or (normalized_sdc is not None and applied != normalized_sdc):
                raise ValueError(f"applied constraints changed in {tag}")
            normalized_sdc = applied
            if parasitics:
                missing = re.search(r"^Found (\d+) unannotated drivers\.\n(.*?)^Clock\s+Period", log, re.M | re.S)
                if not missing or "partially unannotated drivers." not in missing[2]:
                    raise ValueError(f"missing annotation census in {tag}")
                if baseline_missing is not None and baseline_missing != missing[0]:
                    raise ValueError(f"annotation coverage changed in {tag}")
                baseline_missing = missing[0]
            wns = {k: float(n) for k, n in re.findall(r"^worst slack (min|max) ([-.\d]+)$", log, re.M)}
            count = {k: int(n) for k, n in re.findall(r"^VIOLATIONS (min|max) (\d+)$", log, re.M)}
            if wns.keys() != {"min", "max"} or count.keys() != wns.keys():
                raise ValueError(f"incomplete endpoint sweep in {tag}")
            if layout == "unplaced":
                ref = historical["corners"][corner]
                if any(abs(wns[k] - ref[b]) > 1e-5 for k, b in (("max", "setup_ns"), ("min", "hold_ns"))):
                    raise ValueError(f"archive STA calibration failed in {tag}")
            witness = log.partition("FIXED_WITNESS\n")[2]
            split = path_increments(witness)
            slacks[tag] = {"worst_ns": wns, "negative_endpoints": count, "witness": split}
            if layout == "control" and slacks[tag] != slacks[f"original-{corner}"]:
                raise ValueError("native Verilog export differs from archived-netlist timing")
    layout_hashes = {p.name: digest(p) for stem in ("control", "tree") for p in
                     (out / (stem + ext) for ext in (".odb", ".def", ".v", ".sta.v", ".spef"))}
    result = {"stage": "legal placement, estimated interconnect, ideal clocks", "structure": structure,
              "reset_wire_capacitance": reset_rc,
              "layout_inputs": layout_hashes, "applied_sdc_body_sha256": hashlib.sha256(
                  ("current_design " + normalized_sdc).encode()).hexdigest(), "timing": slacks}
    (out / "comparison.json").write_text(json.dumps(result, indent=2) + "\n")


def path_increments(witness):
    fields = re.search(r"^\s*([-.\d]+)\s+data arrival time$", witness, re.M)
    slack = re.search(r"^\s*([-.\d]+)\s+slack \(", witness, re.M)
    if not fields or not slack or "recovery check against rising-edge clock pcie_clk_i" not in witness:
        raise ValueError("missing rising PCIe reset recovery path")
    rows = re.findall(r"([-.\d]+)\s+[-.\d]+\s+[\^v] (\S+)/(\S+) \((\w+)\)",
                      witness[:fields.start()])
    if not rows or rows[0][2] != "CLK" or rows[-1][2] != "RESET_B":
        raise ValueError("incomplete clock-to-reset timing increments")
    increments = Counter()
    for previous, this in zip(rows, rows[1:]):
        increments["cell" if previous[1] == this[1] else "wire"] += float(this[0])
    arrival = float(fields[1])
    if abs(sum(increments.values()) - arrival) > 0.0001:
        raise ValueError("cell and interconnect increments do not reproduce native arrival")
    return {"arrival_ns": arrival, "cell_ns": round(increments["cell"], 8),
            "wire_ns": round(increments["wire"], 8), "slack_ns": float(slack[1])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("archive", "lib-dir", "lef-dir", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--openroad", default="openroad")
    parser.add_argument("--sta", default="sta")
    measure(parser.parse_args())
