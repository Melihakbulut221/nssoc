# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Prove the exact top-level packet reset cone after power-on reset.

The live design includes the CPU synchronizer, its packet reset leaf and the
packet-clock synchronizer. The archived comparison starts at system reset.
After the first reset event, clocks and subsequent reset transitions are free.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_SHA = "92b87d6aed56c07b803149f9b547b5ec899107c63d15f94bbcea0351f0dbc453"
EDGE_REFERENCE_SHA = "3d94862e714a51521283a9336dfc35f79ee68407d2850b9d975a997f9ad33ba5"
HISTORICAL_TOP_SHA = "b782a7fbe7b9ad5abb0db67bd132907d71e1ef43c9451b9befa2f356b77d4847"


def extract(top):
    marker = '  (* ASYNC_REG="TRUE" *) reg [1:0] packet_reset_release;'
    if top.count(marker) != 1 or top.count("  wire packet_rst_n=") != 2:
        raise ValueError("Unexpected async/synchronous packet reset source")
    start = top.index(marker)
    end = top.index(";", top.index("  wire packet_rst_n=", start)) + 1
    return (
        "module soc_pcie_packet_reset(pcie_clk_i, rst_sys_n, packet_rst_n, release_state);\n"
        "input wire pcie_clk_i, rst_sys_n;\noutput packet_rst_n;\n"
        "output wire [1:0] release_state;\n"
        + top[start:end]
        + "\nassign release_state=packet_reset_release;\nendmodule\n"
    )


def extract_live(top):
    def through_wire(text, declaration, wire):
        start = text.split(declaration)
        if len(start) != 2:
            raise ValueError(f"Missing or repeated reset declaration: {declaration}")
        matches = list(re.finditer(rf"(?m)^\s*wire\s+{wire}\s*=[^;]+;", start[1]))
        if len(matches) != 1:
            raise ValueError(f"Missing or repeated reset assignment: {wire}")
        return declaration + start[1][:matches[0].end()]

    packet_parts = re.split(r"(?m)^`ifdef SOC_PCIE_ASYNC\n\s*wire packet_clk\s*=\s*pcie_clk_i;", top)
    if len(packet_parts) != 2 or "`else" not in packet_parts[1]:
        raise ValueError("Missing or repeated asynchronous packet clock branch")
    instance_reset = (
        r"(?m)^\s*soc_pcie_buffered_flow_packets\b[^;]*?\bu_pcie\s*\(\s*"
        r"\.clk_i\(packet_clk\)\s*,\s*\.rst_ni\(packet_rst_n\)"
    )
    if len(re.findall(instance_reset, packet_parts[1])) != 1:
        raise ValueError("Packet instance clock/reset binding changed")
    system = through_wire(packet_parts[0], "reg [1:0] rst_sync;", "rst_sys_n")
    packet = through_wire(packet_parts[1].split("`else", 1)[0], "reg pcie_sys_rst_n;", "packet_rst_n")
    return "\n".join((
        "module soc_pcie_packet_reset(clk_i, pcie_clk_i, rst_raw_n, system_released, "
        "packet_leaf_n, packet_rst_n, release_state);",
        "input wire clk_i, pcie_clk_i, rst_raw_n;",
        "output wire system_released, packet_leaf_n;",
        "output packet_rst_n;",
        "output wire [1:0] release_state;",
        system, packet,
        "assign system_released = rst_sys_n;",
        "assign packet_leaf_n = pcie_sys_rst_n;",
        "assign release_state = packet_reset_release;",
        "endmodule", "",
    ))


def base_case_mismatches(log, initial_reset):
    # An induction step can fail from an unreachable state on the way to
    # a successful proof. Only the reset-constrained base case is a witness.
    _, marker, trace = log.rpartition("model found for base case: FAIL!")
    if not marker:
        return []
    samples = {}
    for line in trace.splitlines():
        fields = line.split()
        if len(fields) == 5 and fields[0].isdigit() and fields[1].startswith("\\"):
            samples.setdefault(int(fields[0]), {})[fields[1][1:]] = fields[-1]
    if samples.get(1, {}).get("in_" + initial_reset) != "0":
        return []
    return sorted({
        name.removeprefix("cmp_")
        for sample in samples.values() if sample.get("trigger") == "1"
        for name, value in sample.items() if name.startswith("cmp_") and value == "0"
    })


def run(top, out, yosys, fault=None, *, historical=False):
    top_bytes = top.read_bytes()
    top_sha = hashlib.sha256(top_bytes).hexdigest()
    historical = historical or top_sha == HISTORICAL_TOP_SHA
    fixtures = ROOT / "sw/tests/fixtures/pcie_chip_timing"
    reference = fixtures / ("raw-packet-reset.v" if historical else "packet-reset-clock-edges.v")
    expected_sha = REFERENCE_SHA if historical else EDGE_REFERENCE_SHA
    reference_bytes = reference.read_bytes()
    if hashlib.sha256(reference_bytes).hexdigest() != expected_sha:
        raise ValueError("Frozen packet reset reference changed")
    gate = (extract if historical else extract_live)(top_bytes.decode())
    packet_async_reset = "rst_sys_n" if historical else "pcie_sys_rst_n"
    initial_reset = "rst_sys_n" if historical else "rst_raw_n"
    if fault:
        before, after = {
            "synchronous_assertion": (f" or negedge {packet_async_reset}", ""),
            "early_release": (
                "wire packet_rst_n=packet_reset_release[1]",
                "wire packet_rst_n=packet_reset_release[0]",
            ),
            "wrong_reset_state": (
                "packet_reset_release<=0",
                "packet_reset_release<=2'b10",
            ),
            "clock_gated_output": (
                "wire packet_rst_n=packet_reset_release[1]",
                "wire packet_rst_n=packet_reset_release[1] && pcie_clk_i",
            ),
            "early_leaf": ("pcie_sys_rst_n <= rst_sys_n;", "pcie_sys_rst_n <= rst_sync[0];"),
            "wrong_packet_clock": (
                "posedge pcie_clk_i or negedge pcie_sys_rst_n",
                "posedge clk_i or negedge pcie_sys_rst_n",
            ),
            "bypass_packet_leaf": (
                "posedge pcie_clk_i or negedge pcie_sys_rst_n)\n    if(!pcie_sys_rst_n)",
                "posedge pcie_clk_i or negedge rst_sys_n)\n    if(!rst_sys_n)",
            ),
        }[fault]
        if gate.count(before) != 1:
            raise ValueError("Fault anchor drift")
        gate = gate.replace(before, after)
    out.mkdir(parents=True, exist_ok=False)
    for name, text in (("gold", reference_bytes.decode()), ("gate", gate)):
        (out / (name + ".v")).write_text(
            text.replace("module soc_pcie_packet_reset", "module " + name)
        )
    script = "\n".join(
        [
            "read_verilog -sv -noautowire gold.v gate.v",
            "proc",
            "opt",
            "check -assert",
            "clk2fflogic",
            "opt",
            "miter -equiv -make_outcmp -flatten gold gate miter",
            "hierarchy -check -top miter",
            "opt",
            "check -assert",
            f"sat -seq 4 -tempinduct -maxsteps 20 -set-at 1 in_{initial_reset} 0 -prove trigger 0 "
            "-show-inputs -show-outputs -show-regs -dump_vcd trace.vcd",
            "",
        ]
    )
    (out / "proof.ys").write_text(script)
    pins = {
        str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (Path(__file__), yosys)
    }
    pins[str(top.resolve())] = top_sha
    pins[str(reference.resolve())] = expected_sha
    with (out / "proof.log").open("w") as log:
        p = subprocess.run(
            [str(yosys.resolve()), "-s", "proof.ys"],
            cwd=out,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    text = (out / "proof.log").read_text()
    unchanged = all(
        hashlib.sha256(Path(p).read_bytes()).hexdigest() == h for p, h in pins.items()
    )
    passed = (
        p.returncode == 0 and unchanged and "Induction step proven: SUCCESS!" in text
        and "model found for base case: FAIL!" not in text
    )
    mismatches = []
    if p.returncode == 0 and unchanged and (out / "trace.vcd").is_file():
        mismatches = base_case_mismatches(text, initial_reset)
    result = dict(
        status="PASS_AFTER_POR" if passed else "FAIL",
        counterexample=bool(mismatches),
        different_observables=mismatches,
        comparison="historical_system_reset" if historical else "live_raw_reset_two_clocks",
        fault=fault,
        returncode=p.returncode,
        inputs=pins,
        inputs_unchanged=unchanged,
        initial_condition=f"{initial_reset} asserted at first event; no subsequent input/clock constraints",
        observables=([] if historical else ["system_released", "packet_leaf_n"]) + ["packet_rst_n", "release_state[1:0]"],
        scope="Digital reset cone after POR. Four-state startup, analog recovery and PHY behavior are outside this proof.",
    )
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--top", type=Path, default=ROOT / "hw/soc/rtl/soc_top.v")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--yosys", type=Path, required=True)
    p.add_argument("--historical", action="store_true", help="Compare a pre-leaf reset cone at rst_sys_n")
    a = p.parse_args()
    r = run(a.top, a.out, a.yosys, historical=a.historical)
    print(r["status"])
    return int(r["status"] != "PASS_AFTER_POR")


if __name__ == "__main__":
    raise SystemExit(main())
