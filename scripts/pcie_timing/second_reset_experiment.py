# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Continue the October PCIe-enabled legal placement on its second reset branch."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import struct

from check_reset_tree import PCIE_ROOT, PCIE_DRIVER, read_def, verify, verify_clock_tree
from placed_reset_experiment import (
    CORNERS, HERE, NETLIST_SHA, SDC_SHA, TECH_MANIFEST_SHA, canonical_netlist, digest,
    require_hash, reset_wire_caps, run_native, tcl, timing_commands,
)

FIRST_ODB = "6f44b0eaae8a35ce1373b0544ced2c113e2693730b18746ed7d16b4cef4026d5"
SECOND_ODB = "bde0d98c89440fd79f22f4019442df5d0bfcc5960397a868e02ddc3b822386a1"
PRE_CTS_SDC = "c507a8aa346277ff16b0f32a841dfe19c818395cafe21a4e5816a78e611b38dd"
OPENROAD = "OpenROAD dcf36133a369abc8f3c5e5738cd4d82e4903c0e0"
OPENSTA = "OpenSTA 2.7.0 857316ff00"
PCIE_BRANCH = dict(expected_loads=1344, expected_buffers=151, root=PCIE_ROOT,
                   driver=PCIE_DRIVER, prefix="nssoc_pcie_reset")
CLOCK_ROOTS = ("clk_i", "pcie_clk_i", "eth_rx_clk_i", "eth_tx_clk_i")
UNCONSTRAINED_PIN = "$auto$ff.cc:337:slice$1183685/D"


def executable(name):
    return str(Path(name).resolve()) if "/" in name else name


def libraries(args):
    manifest_path = args.archive / "preplacement01/result.json"
    require_hash(manifest_path, TECH_MANIFEST_SHA)
    manifest = json.loads(manifest_path.read_text())["inputs"]
    result = {}
    for corner, kind in CORNERS.items():
        models = []
        for name, checksum in manifest.items():
            path = args.lib_dir / Path(name).name
            if path.suffix == ".lib" and f"_{kind}_" in path.name:
                require_hash(path, checksum)
                models.append(path)
        if len(models) != 3:
            raise ValueError(f"incomplete cell/SRAM libraries for {corner}")
        result[corner] = sorted(models, key=lambda p: ("stdcell" not in p.name, p.name))
    return result


def place(args):
    first, out = args.first, args.work
    for name, sha in {
        "tree.odb": FIRST_ODB,
        "tree.def": "0166ef08e71338f32930143e0751aa05c6c95aa39289da50e037aa5c2d1b5575",
        "rc.tcl": "8c9edb8235e26f0717231f83748ca925dadc52a33dbc6747b100c74aed5c0a82",
        "prepared/physical.sdc": SDC_SHA,
    }.items():
        require_hash(first / name, sha)
    archived = args.archive / "map01/soc_top.netlist.v"
    require_hash(archived, NETLIST_SHA)
    models = libraries(args)
    out.mkdir(parents=True, exist_ok=False)
    for name in ("prepared", "rc.tcl"):
        (out / name).symlink_to(first / name)
    liberty = {c: [f"read_liberty {tcl(p)}" for p in paths] for c, paths in models.items()}
    (out / "typical-libs.tcl").write_text("\n".join(liberty["typical"]) + "\n")
    cmd = [args.openroad, "-no_init", "-threads", "3", "-exit"]
    run_native(out, "place-second", cmd, ["source typical-libs.tcl", f"read_db {tcl(first / 'tree.odb')}",
               "set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 1", "source prepared/physical.sdc", "source rc.tcl",
               f"source {tcl(HERE / 'reset_tree.tcl')}", "nssoc_reset::place_tree pcie",
               "write_db second.odb", "write_def second.def", "write_verilog second.v",
               "estimate_parasitics -placement -spef_file second.spef"], 600, OPENROAD)
    require_hash(out / "second.odb", SECOND_ODB)
    structure = verify(read_def(first / "tree.def"), read_def(out / "second.def"), **PCIE_BRANCH)
    canonical_netlist(out / "second.v", out / "second.sta.v", archived)
    (out / "placement-scope.json").write_text(json.dumps(structure, indent=2) + "\n")
    for corner, reads in liberty.items():
        tag = "second-" + corner
        cmds = timing_commands(reads, tag, "second.sta.v", "second.spef")
        # Same script format as the first repair, consumed by reset_global_guides.tcl.
        (out / (tag + ".tcl")).write_text("if {[catch {\n" + "\n".join(cmds) +
            '\n} why]} {puts stderr "NSSOC_ERROR $why"; exit 1}\nputs NSSOC_COMPLETE\nexit\n')


def physical_environment(args, odb, out, stem):
    models = libraries(args)
    config = json.loads((args.first / "prepared/config.json").read_text())
    sdc = args.first / "prepared/physical.sdc"
    require_hash(sdc, SDC_SHA)
    if tuple(config["CLOCK_NET"]) != CLOCK_ROOTS or len(config["PDN_MACRO_CONNECTIONS"]) != 4:
        raise ValueError("packet-SoC clock or macro power configuration changed")
    env = {"_TCL_ENV_IN": HERE / "reset_cts_env.tcl", "_SDC_IN": sdc,
           "CURRENT_ODB": odb, "STEP_DIR": out, "CLOCK_NET": " ".join(CLOCK_ROOTS),
           "SAVE_ODB": out / (stem + ".odb"), "SAVE_NL": out / (stem + ".v"), "SAVE_DEF": out / (stem + ".def")}
    cmds = [f"set ::env({key}) {tcl(value)}" for key, value in env.items()]
    cmds.append("set ::env(PDN_MACRO_CONNECTIONS) [list " +
                " ".join(tcl(s) for s in config["PDN_MACRO_CONNECTIONS"]) + "]")
    corners = (("fast", "nom_fast_1p32V_m40C"), ("slow", "nom_slow_1p08V_125C"),
               ("typical", "nom_typ_1p20V_25C"))
    for i, (pvt, name) in enumerate(corners):
        cmds.append(f"set ::env(_LIB_CORNER_{i}) [list {name} " +
                    " ".join(tcl(p) for p in models[pvt]) + "]")
    return cmds


def clock_trees(args):
    """Run the ordinary LibreLane CTS recipe with the unique physical clock roots."""
    models = libraries(args)
    original = args.archive / "map01/soc_top.netlist.v"
    require_hash(original, NETLIST_SHA)
    sdc = args.first / "prepared/physical.sdc"
    for layout, odb, expected in (("first", args.first / "tree.odb", FIRST_ODB),
                                  ("second", args.work / "second.odb", SECOND_ODB)):
        if args.arm and layout != args.arm:
            continue
        require_hash(odb, expected)
        out = args.work / ("clocked-" + layout)
        out.mkdir(exist_ok=False)
        cmds = physical_environment(args, odb, out, "post")
        cmds.append(f"source {tcl(HERE / 'reset_physical_clocks.tcl')}")
        cmd = [args.openroad, "-no_init", "-threads", "3", "-exit"]
        log = run_native(out, "cts", cmd, cmds, 900, OPENROAD)
        if "TritonCTS found 10 clock nets." not in log or "%OL_END_REPORT" not in log:
            raise ValueError("incomplete native CTS")
        scope = verify_clock_tree(read_def(odb.with_suffix(".def")), read_def(out / "post.def"))
        (out / "clock-scope.json").write_text(json.dumps(scope, indent=2) + "\n")
        canonical_netlist(out / "post.v", out / "post.sta.v", original)
        estimate = [f"read_liberty {tcl(p)}" for p in models["typical"]]
        estimate += ["read_db post.odb", "set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 0", f"source {tcl(sdc)}",
                     f"source {tcl(args.first / 'rc.tcl')}", "check_placement -verbose",
                     "estimate_parasitics -placement -spef_file post.spef"]
        run_native(out, "estimate", cmd, estimate, 300, OPENROAD)


def candidate_grid(args):
    """Generate the grid on a separate clocked candidate, then route guides and measure antenna."""
    checkpoints = {
        "pdn": ("clocked-second/post.odb", "f9d71d41985f08839c9a5e22ffabbd85094c5dcec1cc35d229ab63115a6b81fb"),
        "grt": ("pdn-second/power.odb", "4666ce70d6b01a1ed44ff34674b6319303b6e273479cfced8b8deec3a74b38cb"),
        "antenna_check": ("grid-route-second/global.odb", "6e7ec033329a8bd3446edf849ea57abaa0437bf8c0ab7f81b7be3c1d176de12d"),
    }
    checkpoints["root_antenna"] = checkpoints["antenna_check"]
    cfg = json.loads((args.first / "prepared/config.json").read_text())
    require_hash(Path(cfg["PDN_CFG"]), "e0f830f35c686ae5860e62c9a23f2a5e60644402430edca026ce624d4aaade3a")
    pdn = {"PDN_CFG": cfg["PDN_CFG"], "PDN_SKIPTRIM": 0, "PDN_MULTILAYER": 1, "PDN_ENABLE_RAILS": 1,
           "PDN_ENABLE_PINS": 1, "PDN_EXTEND_TO": "core_ring", "PDN_CORE_RING": 0,
           "PDN_CORE_RING_ALLOW_OUT_OF_DIE": 1, "PDN_CORE_RING_CONNECT_TO_PADS": 0,
           "PDN_HORIZONTAL_HALO": 10, "PDN_VERTICAL_HALO": 10}
    grt = {"GRT_MACRO_EXTENSION": 0, "GRT_ADJUSTMENT": cfg["GRT_ADJUSTMENT"],
           "GRT_OVERFLOW_ITERS": 50, "GRT_ALLOW_CONGESTION": 0}
    for subdir, stem, script, options in (("pdn-second", "power", "pdn", pdn),
            ("grid-route-second", "global", "grt", grt),
            ("grid-antenna-second", "antenna", "antenna_check", {"_ANTENNA_REPORT": "antenna.rpt"}),
            ("antenna-reset-root", "root", "root_antenna", {})):
        if script != args.grid_step:
            continue
        source, sha = checkpoints[script]
        current = args.work / source
        require_hash(current, sha)
        out = args.work / subdir
        out.mkdir(exist_ok=False)
        results = {"input_odb_sha256": sha, "native_stage": script}
        cmds = physical_environment(args, current, out, stem)
        # io.tcl sources _TCL_ENV_IN again during PDN definition. Keep all
        # stage settings in that file, including the chosen propagation state.
        extra = [f"source {tcl(HERE / 'reset_cts_env.tcl')}", "set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 0"]
        extra += [f"set ::env({key}) {tcl(value)}" for key, value in options.items()]
        if script == "grt":
            extra.append("set ::env(GRT_LAYER_ADJUSTMENTS) [split $::env(GRT_LAYER_ADJUSTMENTS) ,]")
        (out / "config.tcl").write_text("\n".join(extra) + "\n")
        cmds.append(f"set ::env(_TCL_ENV_IN) {tcl(out / 'config.tcl')}")
        if script == "root_antenna":
            cmds += ["source $::env(SCRIPTS_DIR)/openroad/common/io.tcl", "read_current_odb",
                     f"check_antennas -net {tcl(PCIE_ROOT)} -verbose -report_file one-net.rpt"]
        else:
            cmds.append(f"source $::env(SCRIPTS_DIR)/openroad/{script}.tcl")
        if script == "grt":
            cmds.append(f"source {tcl(HERE / 'reset_macro_supplies.tcl')}")
        cmd = [args.openroad, "-no_init", "-threads", "3", "-exit"]
        log = run_native(out, stem, cmd, cmds, 900, OPENROAD)
        if script == "pdn":
            for net in ("VPWR", "VGND"):
                if (f"All shapes on net {net} are connected." not in log or
                    (out / (net + "-grid-errors.rpt")).read_text().strip()):
                    raise ValueError(f"power grid connectivity failed on {net}")
            results["pdn_warnings_0110"] = log.count("[WARNING PDN-0110]")
        elif script == "grt":
            if not re.search(r"^Total\s+.*?\s0 /\s+0 /\s+0$", log, re.M) or "NSSOC_MACRO_POWER 20" not in log:
                raise ValueError("global guide overflow or incomplete macro supply checks")
        else:
            for obj in ("net", "pin"):
                found = re.findall(rf"\[INFO ANT-\d+\] Found (\d+) {obj} violations", log)
                if len(found) != 1:
                    raise ValueError("missing native global-guide antenna measurement")
                results["antenna_" + obj + "_violations"] = int(found[0])
            if script == "root_antenna":
                report = (out / "one-net.rpt").read_text()
                pins = re.findall(r"^  Pin:\s+(\S+) \(sg13g2_buf_4\)", report, re.M)
                if (re.findall(r"^Net: (.+)$", report, re.M) != [PCIE_ROOT] or
                        sorted(pins) != ["nssoc_pcie_reset_buf_0150/A", "nssoc_pcie_reset_buf_0151/A"]):
                    raise ValueError("incomplete antenna root report")
                results["scope"] = PCIE_ROOT
                results["report_sha256"] = digest(out / "one-net.rpt")
        if script in ("pdn", "grt"):
            current = out / (stem + ".odb")
            results[stem + "_odb_sha256"] = digest(current)
        (out / "measurement.json").write_text(json.dumps(results, indent=2) + "\n")
        if script in ("root_antenna", "antenna_check") and (results["antenna_net_violations"] or results["antenna_pin_violations"]):
            raise ValueError("native global-guide antenna violations remain; see measurement.json")


def timing_inputs(args, layout):
    first = layout == "first"
    directory = args.first if first else args.work
    stem = "tree" if first else "second"
    if args.stage == "cts-place":
        directory = args.work / ("clocked-" + layout)
        return directory / "post.sta.v", directory / "post.spef"
    spef = directory / (stem + ".spef")
    if args.stage == "guide":
        spef = directory / ("guides-" + stem) / "global.spef"
    return directory / (stem + ".sta.v"), spef


def screen(args):
    sdc = args.first / "prepared/physical.sdc"
    require_hash(sdc, SDC_SHA)
    models = libraries(args)
    for layout in ((args.arm,) if args.arm else ("first", "second")):
        directory = args.work / f"{layout}-{args.stage}"
        directory.mkdir(exist_ok=False)
        netlist, spef = timing_inputs(args, layout)
        for corner, group in models.items():
            tag = f"{layout}-{corner}"
            cmds = timing_commands([f"read_liberty {tcl(p)}" for p in group], tag, netlist, spef,
                                   sdc, propagated=args.stage == "cts-place", endpoint_file=tag + ".tsv")
            run_native(directory, tag, [args.sta, "-no_init", "-exit"], cmds, 240, OPENSTA)
    if not args.arm:
        compare(args)


def read_census(path):
    rows = {}
    with path.open() as stream:
        reader = csv.reader(stream, delimiter="\t")
        if next(reader, None) != ["endpoint", "min_seconds", "max_seconds"]:
            raise ValueError("incorrect endpoint census header or units")
        for pin, early, late in reader:
            if not pin or pin in rows:
                raise ValueError(f"empty or duplicate endpoint: {pin}")
            values = [None if v == "UNCONSTRAINED" else float(v) * 1e9 for v in (early, late)]
            if any(v is not None and not math.isfinite(v) for v in values):
                raise ValueError(f"nonfinite reported slack: {pin}")
            rows[pin] = dict(zip(("min", "max"), values))
    return rows


def transitions(first, second, delay):
    if first.keys() != second.keys():
        raise ValueError("endpoint identity changed")
    finite = {n for n in first if first[n][delay] is not None}
    if finite != {n for n in second if second[n][delay] is not None}:
        raise ValueError("endpoint constraint coverage changed")
    old, new = ({n for n in finite if data[n][delay] < 0} for data in (first, second))
    def changes(names):
        return {n: [round(first[n][delay], 8), round(second[n][delay], 8)] for n in sorted(names)}
    return {"newly_failing_ns": changes(new - old), "newly_passing_ns": changes(old - new)}


def reconcile_negative_endpoints(rows, log, delay, raw_count, native_counts):
    negative = {pin: value[delay] for pin, value in rows.items()
                if value[delay] is not None and value[delay] < 0}
    # OpenSTA 857316ff Fuzzy.cc compares binary32 SI seconds to 1E-15F at zero.
    zero_limit_ns = struct.unpack("f", struct.pack("f", 1e-15))[0] * 1e9
    native_zero = {pin for pin, slack in negative.items() if abs(slack) < zero_limit_ns}
    reported = re.findall(rf"^ENDPOINT_NATIVE_ZERO\t{delay}\t([^\t\r\n]+)$", log, re.M)
    if (sorted(reported) != sorted(native_zero) or raw_count != len(negative)
            or native_counts != [str(len(negative) - len(native_zero))]):
        raise ValueError(f"negative endpoint counts or native-zero witnesses disagree for {delay}")
    return len(negative), sorted(native_zero)


def read_report(directory, tag, propagated, *, passive_inputs=frozenset()):
    log = (directory / (tag + ".log")).read_text()
    rx = re.compile(r"^(?:Error:|\[ERROR|Warning:)", re.M)
    if (OPENSTA not in log or log.splitlines().count("NSSOC_COMPLETE") != 1 or
        len(rx.findall(log)) != 1 or "Warning: There is 1 unconstrained endpoint.\n  " + UNCONSTRAINED_PIN + "\n" not in log):
        raise ValueError(f"STA completion/warnings changed in {tag}")
    rows = read_census(directory / (tag + ".tsv"))
    count = re.findall(r"^ENDPOINT_CENSUS (\d+) min (\d+) max (\d+)$", log, re.M)
    baseline_count = 22065 if propagated else 21242
    if (len(count) != 1 or int(count[0][0]) != len(rows) or len(rows) != baseline_count + len(passive_inputs)
            or any(rows.get(pin) != {"min": None, "max": None} for pin in passive_inputs)):
        raise ValueError(f"incomplete endpoint inventory in {tag}")
    metrics = {}
    for i, delay in enumerate(("min", "max"), 1):
        finite = [(v[delay], n) for n, v in rows.items() if v[delay] is not None]
        wns, pin = min(finite)
        raw_wns = re.findall(rf"^worst slack {delay} ([-.\d]+)$", log, re.M)
        raw_count = re.findall(rf"^VIOLATIONS {delay} (\d+)$", log, re.M)
        total, native_zero = reconcile_negative_endpoints(rows, log, delay, int(count[0][i]), raw_count)
        if len(raw_wns) != 1 or abs(wns - float(raw_wns[0])) > 1e-4:
            raise ValueError(f"census disagrees with native {delay} for {tag}")
        metrics[delay] = {"worst_ns": float(raw_wns[0]), "endpoint": pin, "violations": total}
        if native_zero:
            metrics[delay].update(native_violations=int(raw_count[0]), native_zero_negative_endpoints=native_zero)
    sdc = (directory / (tag + ".sdc")).read_text().partition("current_design ")
    if not sdc[1]:
        raise ValueError("missing applied constraints")
    body = sdc[1] + sdc[2]
    propagation = [line for line in body.splitlines() if line.startswith("set_propagated_clock ")]
    expected = [f"set_propagated_clock [get_clocks {{{clock}}}]" for clock in (*CLOCK_ROOTS, "eth_gtx")]
    if propagation != (expected if propagated else []):
        raise ValueError(f"clock propagation differs from the physical stage in {tag}")
    ideal_body = "".join(line for line in body.splitlines(keepends=True) if not line.startswith("set_propagated_clock "))
    if hashlib.sha256(ideal_body.encode()).hexdigest() != PRE_CTS_SDC:
        raise ValueError(f"SDC constraints changed in {tag}")
    sha = hashlib.sha256(body.encode()).hexdigest()
    start = re.search(r"^Found \d+ unannotated drivers\.", log, re.M)
    end = re.search(r"^Clock\s+Period", log, re.M)
    if not start or not end or end.start() <= start.start():
        raise ValueError("missing native parasitic coverage")
    return rows, metrics, sha, log[start.start():end.start()]


def net_signatures(path, guides):
    """Hash complete per-net SPEF blocks or sorted multisets of guide rectangles."""
    signatures = {}
    with path.open("rb") as stream:
        for line in stream:
            if guides:
                name = line.strip().decode()
                if not name:
                    continue
                if next(stream, b"").strip() != b"(":
                    raise ValueError(f"missing guide opening at {name}")
                shapes = []
                for record in stream:
                    if record.strip() == b")":
                        break
                    left, bottom, right, top, layer = record.split()
                    if int(left) >= int(right) or int(bottom) >= int(top):
                        raise ValueError(f"invalid guide rectangle at {name}")
                    shapes.append(b" ".join((left, bottom, right, top, layer)))
                else:
                    raise ValueError(f"unfinished guide at {name}")
                if not shapes:
                    raise ValueError(f"missing geometry at {name}")
                h = hashlib.sha256(b"\n".join(sorted(shapes)))
            else:
                if not line.startswith(b"*D_NET "):
                    continue
                name = line.split()[1].decode()
                h = hashlib.sha256(line)
                for record in stream:
                    h.update(record)
                    if record.strip() == b"*END":
                        break
                else:
                    raise ValueError(f"unfinished SPEF at {name}")
            if name in signatures:
                raise ValueError(f"duplicate net record at {name}")
            signatures[name] = h.digest()
    return signatures


def interconnect_delta(first, second, guides):
    old, new = (net_signatures(path, guides) for path in (first, second))
    added = {f"nssoc_pcie_reset_net_{i:04d}" for i in range(1, 152)}
    if not old.keys() <= new.keys() or new.keys() - old.keys() != added:
        raise ValueError("interconnect net inventory changed")
    changed = {n for n in old if old[n] != new[n]}
    if PCIE_ROOT not in changed:
        raise ValueError("target reset net was absent or unchanged")
    return {"original": len(old), "candidate": len(new), "other_changed": len(changed - {PCIE_ROOT}),
            "changed_primary_clocks": [clk for clk in CLOCK_ROOTS if clk in changed]}


def compare(args):
    summary = {}
    applied = None
    propagated = args.stage == "cts-place"
    for corner in CORNERS:
        first, second = [read_report(args.work / f"{arm}-{args.stage}", f"{arm}-{corner}", propagated)
                         for arm in ("first", "second")]
        if args.stage != "cts-place":
            prior = (args.first / ("guides-tree" if args.stage == "guide" else "") / ("tree-" + corner + ".log")).read_text()
            if OPENSTA not in prior or "NSSOC_COMPLETE" not in prior:
                raise ValueError("missing calibrated first-repair report")
            for delay, metric in first[1].items():
                native = re.findall(rf"^worst slack {delay} ([-.\d]+)$", prior, re.M)
                counts = re.findall(rf"^VIOLATIONS {delay} (\d+)$", prior, re.M)
                if (len(native) != 1 or abs(float(native[0]) - metric["worst_ns"]) > 1e-5 or
                        counts != [str(metric.get("native_violations", metric["violations"]))]):
                    raise ValueError("first-repair timing no longer reproduces the calibrated baseline")
        if first[2] != second[2] or (applied and applied != first[2]):
            raise ValueError("applied constraints differ")
        applied = first[2]
        if propagated:
            for arm, data in (("first", first), ("second", second)):
                original = read_census(args.work / (arm + "-place") / (arm + "-" + corner + ".tsv"))
                extra = data[0].keys() - original.keys()
                if (not original.keys() <= data[0].keys() or len(extra) != 823 or
                    any(not re.fullmatch(r"clkload[0-9]+/[XY]", pin) or any(v is not None for v in data[0][pin].values())
                        for pin in extra)):
                    raise ValueError("unexpected endpoint inventory after CTS")
                for mode in ("min", "max"):
                    if {p for p, v in original.items() if v[mode] is not None} != {
                            p for p, v in data[0].items() if v[mode] is not None}:
                        raise ValueError("clock propagation changed constrained endpoint identities")
        if first[3] != second[3]:
            raise ValueError("parasitic annotation coverage changed")
        summary[corner] = {mode: {"first": first[1][mode], "second": second[1][mode],
                           **transitions(first[0], second[0], mode)} for mode in ("min", "max")}
    inputs = {}
    for arm in ("first", "second"):
        directory = args.work / (arm + "-" + args.stage)
        netlist, spef = timing_inputs(args, arm)
        inputs[arm] = {p.name: digest(p) for p in (netlist, spef)}
        for corner in CORNERS:
            tag = arm + "-" + corner
            script = (directory / (tag + ".tcl")).read_text().splitlines()
            for command, expected in (("read_spef", spef), ("read_verilog", netlist)):
                values = [line.split(" ", 1)[1] for line in script if line.startswith(command + " ")]
                if len(values) != 1 or (directory / values[0].removeprefix("{").removesuffix("}")).resolve() != expected.resolve():
                    raise ValueError(f"{tag}: unexpected {command} input")
            inputs[arm][tag + ".tsv"] = digest(directory / (tag + ".tsv"))
    caps = {arm: reset_wire_caps(timing_inputs(args, arm)[1], 486, 0 if arm == "first" else 151)
            for arm in ("first", "second")}
    scope = {}
    if not propagated:
        scope["spef"] = interconnect_delta(*(timing_inputs(args, arm)[1] for arm in ("first", "second")), guides=False)
        if args.stage == "place" and scope["spef"]["other_changed"]:
            raise ValueError("unrelated placement SPEF changed")
    if args.stage == "guide":
        scope["guides"] = interconnect_delta(args.first / "guides-tree/after_grt.guide",
                                              args.work / "guides-second/after_grt.guide", guides=True)
    result = {"stage": args.stage, "reset_wire_capacitance": caps, "interconnect_delta": scope, "endpoints": len(first[0]), "applied_sdc_sha256": applied, "inputs": inputs,
              "corners": summary}
    target = args.work / ("endpoint-comparison-" + args.stage + ".json")
    target.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("place", "cts", "grid", "screen", "compare"))
    for key in ("first", "work", "archive", "lib-dir"):
        parser.add_argument("--" + key, type=lambda p: Path(p).resolve(), required=key in ("first", "work"))
    parser.add_argument("--stage", choices=("place", "guide", "cts-place"), default="place")
    parser.add_argument("--arm", choices=("first", "second"), help="run one CTS or timing arm in a fresh output directory")
    parser.add_argument("--grid-step", choices=("pdn", "grt", "root_antenna", "antenna_check"), help="run one stage on its exact input ODB")
    parser.add_argument("--openroad", type=executable, default="openroad")
    parser.add_argument("--sta", type=executable, default="sta")
    args = parser.parse_args()
    if (args.arm and args.action not in ("cts", "screen")) or (args.grid_step and args.action != "grid"):
        parser.error("--arm applies to cts/screen and --grid-step applies to grid")
    if args.action == "grid" and not args.grid_step:
        parser.error("choose a --grid-step to run on its verified checkpoint")
    if args.action in ("place", "cts", "grid", "screen") and (not args.archive or not args.lib_dir):
        parser.error("--archive and --lib-dir are required to run native tools")
    {"place": place, "cts": clock_trees, "grid": candidate_grid, "screen": screen, "compare": compare}[args.action](args)
