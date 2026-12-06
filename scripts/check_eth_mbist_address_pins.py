#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Inject an actual bank-4 address-pin permutation in a copy of the native FIFO RTL."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from check_soc_mbist_integration import passed_log


ROOT = Path(__file__).resolve().parents[1]
MODEL = "RM_IHPSG13_2P_256x16_c2_bm_bist"
HERE = ROOT / "hw/soc"


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected exactly one source expression: {old}")
    return text.replace(old, new)


def exchanged(row):
    return f"{{{row}[7:2], {row}[0], {row}[1]}}"


def msb_stuck_low(row):
    return f"{{1'b0, {row}[6:0]}}"


def pin_fault(text, port_a, port_b, address=exchanged):
    if port_a:
        for old, new in [
            ("addr_a[7:0]", address("addr_a")),
            ("wq_sel[bank] ? wq_row : addr_a[7:0]",
             f"wq_sel[bank] ? {address('wq_row')} : {address('addr_a')}"),
        ]:
            text = replace_once(text, f".A_ADDR({old})", f".A_ADDR(bank == 4 ? ({new}) : ({old}))")
    if port_b:
        text = replace_once(text, ".B_ADDR(addr_b[7:0])",
                            f".B_ADDR(bank == 4 ? {address('addr_b')} : addr_b[7:0])")
    return text


def shared_alias_verdict(text, returncode, missed_first):
    # Bank 4 starts at 1024. Holding its high row bit low aliases 1152 to 1024.
    # In the first ascending read/write March phase row 1024 already contains ones.
    row = 1153 if missed_first else 1152
    witness = (f"MARCH shared address alias row={row} phase=1 background=0 "
               "expected=0000 actual=ffff failed=1 A_failed=1 A_aborted=0")
    if text.splitlines().count(witness) != 1:
        return False
    if missed_first:
        fatal = [line for line in text.splitlines() if line.startswith("FATAL:")]
        return (returncode == 1 and len(fatal) == 1 and fatal[0].endswith("Unexpected first shared-address failure")
                and "PASS " not in text)
    return (returncode == 0 and passed_log(text)
            and text.count("PASS shared address alias row=1152 isolated=1 ") == 1)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdk", type=Path, required=True)
    ap.add_argument("--tools", type=Path, default=HERE / "tools/oss-cad-suite/bin")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--registered", action="store_true", help="Use registered read and write ports.")
    ap.add_argument("--include-shared-a7", action="store_true",
                    help="Also test a bank-4 row alias shared by both ports and its first-failure control.")
    args = ap.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(HERE / "out"):
        ap.error("Output must be inside hw/soc/out")
    output.mkdir(parents=True, exist_ok=False)
    models = args.pdk.resolve() / "libs.ref/sg13g2_sram/verilog"
    tools = args.tools.resolve()
    dft = HERE / "rtl/dft"
    fifo = dft / "soc_eth_fifo_sram.v"
    checker = dft / "soc_sram_zero_check.v"
    march = dft / "soc_sram_mbist.v"
    bench = HERE / "tb/tb_eth_fifo_mbist.v"
    macro = [models / (name + ".v") for name in (MODEL, "RM_IHPSG13_2P_core_behavioral_bm_bist_ideal",
                                                 "RM_IHPSG13_2P_core_behavioral_ideal")]
    pins = {str(p): sha(p) for p in (fifo, checker, march, bench, *macro,
                                      tools / "iverilog", tools / "vvp", Path(__file__))}
    receipt = {"passed": False, "registered": args.registered, "input_sha256": pins, "cases": []}
    cases = [("intact", False, False, False), ("b_only", False, True, False),
             ("a_only", True, False, False), ("both", True, True, False),
             ("comparison_removed", False, True, True)]
    if args.include_shared_a7:
        cases.extend([("shared_a7", True, True, False), ("shared_a7_missed_first", True, True, False)])
    try:
        for name, a, b, disabled in cases:
            work = output / name
            work.mkdir()
            source = work / fifo.name
            shared_alias = name in ("shared_a7", "shared_a7_missed_first")
            missed_first = name == "shared_a7_missed_first"
            source.write_text(pin_fault(fifo.read_text(), a, b, msb_stuck_low if shared_alias else exchanged))
            comparison = checker
            if disabled:
                comparison = work / checker.name
                comparison.write_text(replace_once(checker.read_text(), "if (compare_data !== expected)",
                                                    "if (!CHECK_ADDRESS && (compare_data !== expected))"))
            march_source = march
            if missed_first:
                march_source = work / march.name
                code = march.read_text()
                for expected in ("check_expected", "expected"):
                    code = replace_once(code, f"if (actual !== {expected})",
                                        f"if ((address_q != 11'd1152) && (actual !== {expected}))")
                march_source.write_text(code)
            binary = work / "sim.vvp"
            flags = ["-DSOC_ETH_FIFO_RDREG", "-DSOC_ETH_FIFO_WRREG"] if args.registered else []
            if shared_alias:
                flags.append("-DNSSOC_TB_SHARED_A7")
            compile_cmd = [str(tools / "iverilog"), "-g2012", "-DFUNCTIONAL", *flags,
                           "-s", "tb_eth_fifo_mbist", "-o", str(binary),
                           *map(str, (source, comparison, march_source, bench, *macro))]
            with (work / "compile.log").open("w") as stream:
                subprocess.run(compile_cmd, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=120)
            mode = 11 if shared_alias else (9 if a != b else 10)
            log = work / "sim.log"
            with log.open("w") as stream:
                result = subprocess.run([str(tools / "vvp"), str(binary), f"+MODE={mode}"],
                                        stdout=stream, stderr=subprocess.STDOUT, timeout=220)
            text = log.read_text()
            if shared_alias:
                matched = shared_alias_verdict(text, result.returncode, missed_first)
            elif disabled:
                matched = (result.returncode != 0 and not passed_log(text)
                           and text.count("Address-pin fault escaped MBIST") == 1)
            else:
                expected = ("PASS address fault row=1025 expected=0401 actual=0402" if a != b
                            else "PASS complete mode=10 accesses=253952")
                matched = result.returncode == 0 and passed_log(text) and text.count(expected) == 1
            receipt["cases"].append({"name": name, "passed": matched, "returncode": result.returncode,
                                     "pin_copy_sha256": sha(source), "compare_sha256": sha(comparison),
                                     "log_sha256": sha(log), "witness": text.strip().splitlines()[:3]})
            if shared_alias:
                receipt["cases"][-1]["march_sha256"] = sha(march_source)
            if not matched:
                raise RuntimeError(f"Missing expected {name} verdict. See {log}")
        receipt["sources_unchanged"] = all(sha(Path(name)) == digest for name, digest in pins.items())
        receipt["passed"] = receipt["sources_unchanged"] and len(receipt["cases"]) == len(cases)
    finally:
        (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(f"Address-pin checks: {len(receipt['cases'])}, passed={receipt['passed']}")
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
