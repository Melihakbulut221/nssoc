# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Test strict same-cycle RX equivalence, retaining any reset-reachable witness."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import traceback

from check_pcie_chip_timing_equivalence import REFERENCES, ROOT, pin, run
from check_pcie_rx_read_cut import run as check_read_cut


def proof_passed(log):
    passed = log.count("SAT proof finished - no model found: SUCCESS!")
    failed = log.count("SAT proof finished - model found: FAIL!")
    if passed + failed != 1:
        raise ValueError("Expected exactly one terminal SAT proof result")
    return passed == 1


def split_timelines(log):
    sections = []
    for marker in ("RX_EDGE_14", "RX_EDGE_16", "RX_TAIL_MODEL"):
        token = f"\n{marker}\n"
        if log.count(token) != 1:
            raise ValueError(f"Missing or duplicate Yosys section {marker}")
        section, log = log.split(token)
        sections.append(section)
    return (*sections, log)


def sampled_ports(model, steps):
    """Read the public bits from Yosys's satisfiable model, including all reset ticks."""
    ports = ("clk_i", "rst_ni", "beat", "gold_drop", "gate_drop")
    waves = {name: [None] * steps for name in ports}
    for line in model.splitlines():
        fields = line.split()
        if len(fields) != 5 or not fields[0].isdecimal() or not fields[1].startswith("\\"):
            continue
        port = fields[1][1:]
        if port in waves:
            tick = int(fields[0]) - 1
            if not 0 <= tick < steps or waves[port][tick] is not None or fields[-1] not in ("0", "1", "x"):
                raise ValueError(f"Invalid or duplicate SAT sample for {port} at step {tick + 1}")
            waves[port][tick] = fields[-1]
    if any(None in wave for wave in waves.values()):
        raise ValueError("Incomplete public SAT waveform")
    return {name: "".join(values) for name, values in waves.items()}


def rx_drop_witness(model):
    waves = sampled_ports(model, 12)
    if (waves["clk_i"], waves["rst_ni"], waves["beat"]) != ("01" * 6, "000011111111", "000000001100"):
        raise ValueError("Changed RX reset or input waveform")
    if {waves["gold_drop"][-1], waves["gate_drop"][-1]} != {"0", "1"}:
        raise ValueError("Definite public drop mismatch required")
    return waves


def rx_drop_counterexample(candidate, out, yosys, parameters, *, recovery=False):
    """Only a reset-reachable, definitely opposite public bit can reject the full property."""
    filename, reference_hash, top, _ = REFERENCES["rx"]
    fixtures = ROOT / "sw/tests/fixtures/pcie_chip_timing"
    reference, probe = fixtures / filename, fixtures / "rx-drop-prefix.v"
    if pin(reference) != reference_hash or pin(probe) != "1c7682f884461cb6a9ecdb463a3659dc36f7c43b999154f7590f69fac0f9b27d":
        raise ValueError("Changed frozen RX reference or SAT wrapper")
    inputs = {str(path): pin(path) for path in (reference, candidate, probe, yosys, Path(__file__))}
    out.mkdir()
    recipe = []
    for name, source in (("gold", reference), ("gate", candidate)):
        shutil.copyfile(source, out / f"{name}.v")
        recipe.extend([f"read_verilog -sv -DSYNTHESIS {name}.v", f"rename {top} {name}"])
        for key, value in parameters.items():
            if key not in {"COMPLETER_ONLY", "MAX_TLP_DWORDS", "SLOTS_PER_CLASS"} or type(value) is not int or value < 0:
                raise ValueError("Unsupported RX parameter")
            recipe.append(f"chparam -set {key} {value} {name}")
    shutil.copyfile(probe, out / "prefix.v")
    recipe.extend(["read_verilog prefix.v", "hierarchy -check -top rx_drop_prefix",
                   "proc", "flatten", "opt -keepdc", "memory_map", "opt -keepdc",
                   "clk2fflogic", "opt -keepdc", "check -assert"])

    # Low/high pairs model six clocks. Reset spans the first two, beat spans
    # the fifth, and the drop outputs are sampled after the sixth rising edge.
    def clocked_sat(steps):
        sat = f"sat -enable_undef -seq {steps} -set clk_i 0 -set rst_ni 1 -set beat 0"
        for step in range(2, steps + 1, 2):
            sat += f" -set-at {step} clk_i 1"
        for step in range(1, 5):
            sat += f" -set-at {step} rst_ni 0"
        return sat + " -set-at 9 beat 1 -set-at 10 beat 1"

    sat = clocked_sat(12)
    recipe.append(sat + " -prove-skip 11 -prove mismatch 1")
    recipe.append(sat + " -set-at 12 mismatch 1 -show clk_i -show rst_ni -show beat"
                  " -show gold_drop -show gate_drop -dump_vcd witness.vcd")
    if recovery:
        # Do not constrain either drop output. Prove the two later edges against
        # all initial states, then obtain one satisfiable trace for all 16 samples.
        for step, gold, gate in ((14, 0, 1), (16, 0, 0)):
            recipe.extend([f"log RX_EDGE_{step}", clocked_sat(step)
                           + f" -prove-skip {step-1} -prove gold_drop {gold} -prove gate_drop {gate}"])
        recipe.extend(["log RX_TAIL_MODEL", clocked_sat(16)
                       + " -show clk_i -show rst_ni -show beat -show gold_drop -show gate_drop"
                         " -dump_vcd recovery.vcd"])
    (out / "prefix.ys").write_text("\n".join(recipe) + "\n")
    with (out / "prefix.log").open("w") as log:
        subprocess.run([yosys, "-s", "prefix.ys"], check=True, cwd=out, stdout=log,
                       stderr=subprocess.STDOUT)
    log = (out / "prefix.log").read_text()
    prefix_log = log
    extended = None
    if recovery:
        prefix_log, edge14, edge16, tail = split_timelines(log)
        extended = {"edges_proven": [proof_passed(edge14), proof_passed(edge16)]}
        _, marker, model = tail.partition("SAT solving finished - model found:")
        if not marker or not (out / "recovery.vcd").stat().st_size:
            raise ValueError("Missing satisfiable RX recovery trace")
        extended["samples"] = sampled_ports(model, 16)
        (out / "recovery.json").write_text(json.dumps(extended, indent=2) + "\n")
    forced = proof_passed(prefix_log)
    if forced:
        # Reject on a forced *and* satisfiable prefix, not on a tool failure.
        _, marker, model = prefix_log.partition("SAT solving finished - model found:")
        if not marker or not (out / "witness.vcd").stat().st_size:
            raise ValueError("Missing satisfiable RX counterexample")
        (out / "witness.json").write_text(json.dumps(rx_drop_witness(model), indent=2) + "\n")
    if any(pin(Path(path)) != digest for path, digest in inputs.items()):
        raise ValueError("RX proof inputs changed during the run")
    (out / "result.json").write_text(json.dumps({
        "status": "COUNTEREXAMPLE" if forced else "INCONCLUSIVE", "port": "dropped_o",
        "inputs": inputs, "parameters": parameters, "step": 12, "recovery": extended,
    }, indent=2) + "\n")
    return forced


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=ROOT / "hw/soc/rtl" / REFERENCES["rx"][3])
    parser.add_argument("--yosys", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--parameters", type=json.loads, default={})
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.yosys = args.yosys.resolve()
    args.candidate = args.candidate.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    if rx_drop_counterexample(args.candidate, args.out / "prefix", args.yosys, args.parameters,
                              recovery=True):
        cut = check_read_cut(args.candidate, args.out / "read-cut", args.yosys, args.parameters)
        result = {"status": "COUNTEREXAMPLE", "property": "strict RX cycle equivalence",
                  "public_port": "dropped_o", "inputs_unchanged": cut["inputs_unchanged"],
                  "parameters": args.parameters, "arbitrary_memory_read_cut": cut}
    else:
        result = run("rx", args.candidate, args.out / "full", args.yosys, args.parameters)
    (args.out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result["status"])
    if result["status"] == "COUNTEREXAMPLE":
        return 1
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(2)
