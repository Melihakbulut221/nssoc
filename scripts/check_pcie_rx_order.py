# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Report the strict frozen-versus-candidate order result for the recorded DLLP arrival."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import traceback

from check_pcie_chip_timing_equivalence import REFERENCES, pin
from check_pcie_integrity import tool_environment
from check_pcie_rx_flow import COMMON
from cocotb_icarus_runtime import prepare_runtime
from cocotb_results import count_results

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "sw/tests/fixtures/pcie_chip_timing"
LIVE = ROOT / "hw/soc/rtl" / REFERENCES["rx"][3]
# Public input drives and accepted physical bytes from receipt 7325433515.
DRIVE_SHA = "fbcc2e9329b04756bc8ee619b380061409ce99ef64bdf5f7ee41fe7cb26a3dd1"
TLP = [0, 0, "0000040000010138070f02000000b2d2bca7"]
DLLP = [1, 0, "900240119748"]


def record(source, out, buffered=False):
    top = "soc_pcie_buffered_flow_packets" if buffered else "soc_pcie_rx_credit"
    sources = [source]
    if buffered:
        sources = [source if name == "soc_pcie_rx_credit" else LIVE.parent / (name + ".v")
                   for name in COMMON]
    compiler = Path(shutil.which("iverilog") or ROOT / "hw/soc/tools/oss-cad-suite/bin/iverilog")
    tools, _, _ = prepare_runtime(compiler.parent, out / "bin")
    bench = ROOT / "hw/soc/tb/cocotb" / ("Makefile." + top)
    inputs = [*sources, bench, *(bench.with_name(name + ".py") for name in (
        "test_pcie_rx_transaction_contract", "test_soc_pcie_rx_credit",
        "test_soc_pcie_buffered_flow_packets", "pcie_rx_flow_common"))]
    before = {path: pin(path) for path in inputs}
    xml, trace = out / "results.xml", out / "trace.json"
    command = ["make", "-f", str(bench), "--no-print-directory",
               "COCOTB_TEST_MODULES=test_pcie_rx_transaction_contract",
               "VERILOG_SOURCES=" + " ".join(map(str, sources)),
               f"SIM_BUILD={out / 'sim'}", f"COCOTB_RESULTS_FILE={xml}",
               "EXTRA_COMPILE_ARGS=-DSYNTHESIS" + ("" if buffered else " -Psoc_pcie_rx_credit.COMPLETER_ONLY=1")]
    with (out / "sim.log").open("w") as log:
        rc = subprocess.run(command, cwd=out, stdout=log, stderr=subprocess.STDOUT,
                            env={**tool_environment(tools), "RX_TRACE": str(trace)}, timeout=90)
    if rc.returncode:
        raise RuntimeError((out / "sim.log").read_text()[-4000:])
    if count_results([xml]) != (1, 0, 0) or {path: pin(path) for path in inputs} != before:
        raise ValueError("Incomplete simulation or changed inputs")
    (out / "inputs.json").write_text(json.dumps({str(k): v for k, v in before.items()}, indent=2) + "\n")
    return json.loads(trace.read_text())


def exact_order(reference, candidate):
    for trace in (reference, candidate):
        drive = json.dumps(trace["drive"], separators=(",", ":")).encode()
        if hashlib.sha256(drive).hexdigest() != DRIVE_SHA:
            raise ValueError("Changed RX order stimulus")
        if trace["accept_cycles"] != list(range(3, 27)) or trace["accepted"] != reference["accepted"]:
            raise ValueError("Changed RX input handshakes")
    accepted_bytes = bytes(beat[0] for beat in reference["accepted"]).hex()
    if accepted_bytes != TLP[2] + DLLP[2]:
        raise ValueError("Changed RX accepted frame bytes")
    if reference["frames"] != reference["expected_frames"] or reference["frames"] != [TLP, DLLP]:
        raise ValueError("Frozen RX order control failed")
    if candidate["frames"] == reference["frames"]:
        return "MATCH"
    if candidate["frames"] == [DLLP, TLP]:
        return "DLLP_BEFORE_TLP"
    return "DIFFERENT_FRAMES"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=LIVE)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    frozen = FIXTURES / REFERENCES["rx"][0]
    if pin(frozen) != REFERENCES["rx"][1]:
        raise ValueError("Frozen RX reference changed")
    traces = []
    for name, source in (("reference", frozen), ("candidate", args.candidate.resolve())):
        case = args.out / name
        case.mkdir()
        traces.append(record(source, case)["dllp_arrival"])
    status = exact_order(*traces)
    result = {"property": "same ordered complete frames on the recorded input",
              "status": status, "reference_sha256": pin(frozen), "candidate_sha256": pin(args.candidate),
              "reference_eops": traces[0]["frame_cycles"], "candidate_eops": traces[1]["frame_cycles"]}
    (args.out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(status)
    return int(status != "MATCH")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(2)
