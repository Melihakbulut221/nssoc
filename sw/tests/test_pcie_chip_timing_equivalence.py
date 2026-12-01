# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Real sequential proofs at the integration and boundary configurations."""

import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_chip_timing_equivalence import REFERENCES, pin, run
from check_pcie_rx_cycle import rx_drop_counterexample, rx_drop_witness
from check_pcie_rx_read_cut import historical_banked_rx, run as check_read_cut


def require_pipelined_witness(out):
    # The sixth edge exposes the historical drop one clock before the live one.
    # A missing pulse produces the same 12-step mismatch but fails the tail.
    expected = {"clk_i": "01" * 8, "rst_ni": "0000111111111111", "beat": "0000000011000000",
                "gold_drop": "0000000000011000", "gate_drop": "0000000000000110"}
    prefix = json.loads((out / "witness.json").read_text())
    assert prefix == {name: bits[:12] for name, bits in expected.items()}, "RX_DROP_PREFIX"
    tail = json.loads((out / "recovery.json").read_text())
    assert tail["edges_proven"] == [True, True] and tail["samples"] == expected, "RX_DROP_PULSE"


@pytest.mark.parametrize("kind,parameters", [
    ("replay", {}),
    ("replay", {"DEPTH": 3, "MAX_BYTES": 22, "TIMEOUT_CYCLES": 2}),
    ("cdc", {}),
    pytest.param("rx", {"COMPLETER_ONLY": 1}, id="historical-banked-rx-completer"),
    pytest.param("rx", {"MAX_TLP_DWORDS": 3, "SLOTS_PER_CLASS": 1}, id="historical-banked-rx-small"),
    ("mbist", {"WIDTH": 16, "DEPTH": 2048}),
    ("mbist", {"WIDTH": 64, "DEPTH": 8192}),
    ("mbist", {"WIDTH": 1, "DEPTH": 1}),
    ("mbist", {"WIDTH": 5, "DEPTH": 7, "READ_LATENCY": 3}),
])
def test_actual_sequential_equivalence(tmp_path, kind, parameters):
    yosys = Path(shutil.which("yosys") or ROOT / "hw/soc/tools/oss-cad-suite/bin/yosys")
    assert yosys.is_file(), "Actual Yosys required; no skipped proof"
    candidate = None
    if kind == "rx":
        # Nonidentical implementations. The unrestricted four-step -undef proof
        # and arbitrary-memory read check still have to pass at both geometries.
        candidate = tmp_path / "historical-banked.v"
        candidate.write_text(historical_banked_rx())
    result = run(kind, candidate, tmp_path / "proof", yosys, parameters)
    assert result["status"] == "PASS"
    assert result["inputs_unchanged"]


@pytest.mark.parametrize("parameters", [{"COMPLETER_ONLY": 1}, {"MAX_TLP_DWORDS": 3, "SLOTS_PER_CLASS": 1}])
def test_live_rx_exact_drop_witness_and_read_cut(tmp_path, parameters):
    candidate = ROOT / "hw/soc/rtl" / REFERENCES["rx"][3]
    yosys = Path(shutil.which("yosys") or ROOT / "hw/soc/tools/oss-cad-suite/bin/yosys")
    prefix = tmp_path / "prefix"
    assert rx_drop_counterexample(candidate, prefix, yosys, parameters, recovery=True)
    require_pipelined_witness(prefix)
    cut = check_read_cut(candidate, tmp_path / "read-cut", yosys, parameters)
    assert cut["status"] == "PASS" and cut["inputs_unchanged"]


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
                                  {"COMPLETER_ONLY": 1}, recovery=suppress_drop) is suppress_drop
    if suppress_drop:
        prefix = tmp_path / "prefix"
        wave = json.loads((prefix / "witness.json").read_text())
        assert wave["gold_drop"][-1] == "1" and wave["gate_drop"][-1] == "0"
        with pytest.raises(AssertionError, match="RX_DROP_PULSE"):
            require_pipelined_witness(prefix)
        model = (prefix / "prefix.log").read_text().split("SAT solving finished - model found:")[1].split("\nRX_EDGE_14\n")[0]
        missing_output = "\n".join(line for line in model.splitlines() if "\\gold_drop" not in line)
        with pytest.raises(ValueError, match="Incomplete public SAT waveform"):
            rx_drop_witness(missing_output)
