# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Real sequential proofs at the integration and boundary configurations."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_chip_timing_equivalence import REFERENCES, pin, run
from check_pcie_rx_read_cut import run as check_read_cut


def rx_drop_witness(model):
    """Read the public bits from Yosys's satisfiable model, including all reset ticks."""
    ports = ("clk_i", "rst_ni", "beat", "gold_drop", "gate_drop")
    waves = {name: [None] * 12 for name in ports}
    for line in model.splitlines():
        fields = line.split()
        if len(fields) != 5 or not fields[0].isdecimal() or not fields[1].startswith("\\"):
            continue
        port = fields[1][1:]
        if port in waves:
            tick = int(fields[0]) - 1
            assert 0 <= tick < 12 and waves[port][tick] is None
            assert fields[-1] in ("0", "1", "x")
            waves[port][tick] = fields[-1]
    assert all(None not in wave for wave in waves.values())
    waves = {name: "".join(values) for name, values in waves.items()}
    assert waves["clk_i"] == "01" * 6
    assert waves["rst_ni"] == "000011111111" and waves["beat"] == "000000001100"
    assert {waves["gold_drop"][-1], waves["gate_drop"][-1]} == {"0", "1"}
    return waves


def rx_drop_counterexample(candidate, out, yosys, parameters):
    """Only a reset-reachable, definitely opposite public bit can reject the full property."""
    filename, reference_hash, top, _ = REFERENCES["rx"]
    fixtures = ROOT / "sw/tests/fixtures/pcie_chip_timing"
    reference, probe = fixtures / filename, fixtures / "rx-drop-prefix.v"
    assert pin(reference) == reference_hash
    inputs = {str(path): pin(path) for path in (reference, candidate, probe, yosys, Path(__file__))}
    out.mkdir()
    recipe = []
    for name, source in (("gold", reference), ("gate", candidate)):
        shutil.copyfile(source, out / f"{name}.v")
        recipe.extend([f"read_verilog -sv -DSYNTHESIS {name}.v", f"rename {top} {name}"])
        for key, value in parameters.items():
            assert key in {"COMPLETER_ONLY", "MAX_TLP_DWORDS", "SLOTS_PER_CLASS"}
            assert type(value) is int and value >= 0
            recipe.append(f"chparam -set {key} {value} {name}")
    shutil.copyfile(probe, out / "prefix.v")
    recipe.extend(["read_verilog prefix.v", "hierarchy -check -top rx_drop_prefix",
                   "proc", "flatten", "opt -keepdc", "memory_map", "opt -keepdc",
                   "clk2fflogic", "opt -keepdc", "check -assert"])

    # Low/high pairs model six clocks. Reset spans the first two, beat spans
    # the fifth, and the drop outputs are sampled after the sixth rising edge.
    sat = "sat -enable_undef -seq 12 -set clk_i 0 -set rst_ni 1 -set beat 0"
    for step in range(2, 13, 2):
        sat += f" -set-at {step} clk_i 1"
    for step in range(1, 5):
        sat += f" -set-at {step} rst_ni 0"
    sat += " -set-at 9 beat 1 -set-at 10 beat 1"
    recipe.append(sat + " -prove-skip 11 -prove mismatch 1")
    recipe.append(sat + " -set-at 12 mismatch 1 -show clk_i -show rst_ni -show beat"
                  " -show gold_drop -show gate_drop -dump_vcd witness.vcd")
    (out / "prefix.ys").write_text("\n".join(recipe) + "\n")
    with (out / "prefix.log").open("w") as log:
        subprocess.run([yosys, "-s", "prefix.ys"], check=True, cwd=out, stdout=log,
                       stderr=subprocess.STDOUT)
    log = (out / "prefix.log").read_text()
    forced = "SAT proof finished - no model found: SUCCESS!" in log
    assert forced or "SAT proof finished - model found: FAIL!" in log
    if forced:
        # The prefix must also be satisfiable; never reject on a vacuous proof.
        _, marker, model = log.partition("SAT solving finished - model found:")
        assert marker and (out / "witness.vcd").stat().st_size > 0
        (out / "witness.json").write_text(json.dumps(rx_drop_witness(model), indent=2) + "\n")
    assert all(pin(Path(path)) == digest for path, digest in inputs.items())
    (out / "result.json").write_text(json.dumps({
        "status": "COUNTEREXAMPLE" if forced else "INCONCLUSIVE", "port": "dropped_o",
        "inputs": inputs, "parameters": parameters, "step": 12,
    }, indent=2) + "\n")
    return forced


@pytest.mark.parametrize("kind,parameters", [
    ("replay", {}),
    ("replay", {"DEPTH": 3, "MAX_BYTES": 22, "TIMEOUT_CYCLES": 2}),
    ("cdc", {}),
    ("rx", {"COMPLETER_ONLY": 1}),
    ("rx", {"MAX_TLP_DWORDS": 3, "SLOTS_PER_CLASS": 1}),
    ("mbist", {"WIDTH": 16, "DEPTH": 2048}),
    ("mbist", {"WIDTH": 64, "DEPTH": 8192}),
    ("mbist", {"WIDTH": 1, "DEPTH": 1}),
    ("mbist", {"WIDTH": 5, "DEPTH": 7, "READ_LATENCY": 3}),
])
def test_actual_sequential_equivalence(tmp_path, kind, parameters):
    yosys = Path(shutil.which("yosys") or ROOT / "hw/soc/tools/oss-cad-suite/bin/yosys")
    assert yosys.is_file(), "Actual Yosys required; no skipped proof"
    if kind == "rx":
        candidate = ROOT / "hw/soc/rtl" / REFERENCES["rx"][3]
        if rx_drop_counterexample(candidate, tmp_path / "prefix", yosys, parameters):
            cut = check_read_cut(candidate, tmp_path / "read-cut", yosys, parameters)
            pytest.fail("Reachable cycle mismatch on dropped_o after a one-byte TLP; "
                        f"see prefix/witness.json. Independent memory read cut: {cut['status']}")
    result = run(kind, None, tmp_path / "proof", yosys, parameters)
    assert result["status"] == "PASS"
    assert result["inputs_unchanged"]


@pytest.mark.parametrize("suppress_drop", [False, True])
def test_rx_counterexample_controls(tmp_path, suppress_drop):
    reference = ROOT / "sw/tests/fixtures/pcie_chip_timing" / REFERENCES["rx"][0]
    candidate = reference
    if suppress_drop:
        source = reference.read_text()
        assert source.count("dropped_o<=1;") == 1
        candidate = tmp_path / "mutant.v"
        candidate.write_text(source.replace("dropped_o<=1;", "dropped_o<=0;"))
    yosys = Path(shutil.which("yosys") or ROOT / "hw/soc/tools/oss-cad-suite/bin/yosys")
    assert rx_drop_counterexample(candidate, tmp_path / "prefix", yosys,
                                  {"COMPLETER_ONLY": 1}) is suppress_drop
    if suppress_drop:
        prefix = tmp_path / "prefix"
        wave = json.loads((prefix / "witness.json").read_text())
        assert wave["gold_drop"][-1] == "1" and wave["gate_drop"][-1] == "0"
        model = (prefix / "prefix.log").read_text().split("SAT solving finished - model found:")[1]
        missing_output = "\n".join(line for line in model.splitlines() if "\\gold_drop" not in line)
        with pytest.raises(AssertionError):
            rx_drop_witness(missing_output)
