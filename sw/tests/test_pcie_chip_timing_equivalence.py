# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Real sequential proofs at the integration and boundary configurations."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from .pcie_event_checks import REPLAY, held_trace, require_replay_edges

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_chip_timing_equivalence import REFERENCES, pin, run
from cocotb_icarus_runtime import prepare_runtime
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


def replay_startup_traces(tmp_path, parameters, candidate):
    filename, reference_sha, _, _ = REFERENCES["replay"]
    directory = ROOT / "sw/tests/fixtures/pcie_chip_timing"
    witness = directory / "startup-ack-witness.v"
    assert pin(witness) == "bb0ef92a61cf7cb8192311a2ce93588bca62b7d7633dc7d00b46d17e0d68aeaa"
    assert pin(directory / filename) == reference_sha
    compiler = Path(shutil.which("iverilog") or ROOT / "hw/soc/tools/oss-cad-suite/bin/iverilog")
    tools, _, _ = prepare_runtime(compiler.parent, tmp_path / "bin")
    params = [f"-Preplay_ack_witness.{key}={value}" for key, value in parameters.items()]
    traces = {}
    for name, replay in (("gold", directory / filename), ("live", candidate)):
        binary = tmp_path / (name + ".vvp")
        subprocess.run([tools / "iverilog", "-g2012", "-s", "replay_ack_witness", *params,
                        "-o", binary, ROOT / "hw/soc/rtl/pcie/soc_pcie_crc32_byte.v",
                        replay, witness], check=True, timeout=30)
        trace = subprocess.check_output([tools / "vvp", binary], text=True, timeout=30)
        (tmp_path / (name + ".log")).write_text(trace)
        samples = [line.split() for line in trace.splitlines() if line.startswith("ACK ")]
        assert [sample[1] for sample in samples] == ["reset", "idle", "offered", "next"]
        assert all(len(sample) == 4 and set(sample[2:]) <= {"0", "1"} for sample in samples)
        traces[name] = [tuple(map(int, sample[2:])) for sample in samples]
    return traces


@pytest.mark.parametrize("params", [{}, {"DEPTH": 3, "MAX_BYTES": 22, "TIMEOUT_CYCLES": 2}],
                         ids=["default", "depth3"])
@pytest.mark.parametrize("lose_error", [False, True], ids=["live", "lost-future-ack-error"])
def test_replay_startup_ack_witness(tmp_path, params, lose_error):
    candidate = ROOT / "hw/soc/rtl" / REFERENCES["replay"][3]
    if lose_error:
        # Preserve the ready waveform but silently discard an invalid startup ACK.
        text = candidate.read_text()
        anchor = "else if(!ack_stale) protocol_error_o<=1;"
        assert text.count(anchor) == 1
        candidate = tmp_path / candidate.name
        candidate.write_text(text.replace(anchor, "else if(!ack_stale) protocol_error_o<=0;"))
    digest = pin(candidate)
    traces = replay_startup_traces(tmp_path, params, candidate)
    assert traces == {"gold": [(0, 0), (1, 0), (1, 0), (1, 0)],
                      "live": [(0, 0), (0, 0), (0, 0), (1, 0)]}
    out = tmp_path / "transfers"
    out.mkdir()
    if lose_error:
        held_trace(REPLAY, out, candidate, parameters=params, failure="STARTUP_FUTURE_ACK")
        assert pin(candidate) == digest
    else:
        transfers = held_trace(REPLAY, out, candidate, parameters=params)
        require_replay_edges(transfers, live=True)
        assert pin(candidate) == digest
        record = {"strict_cycle_equality": False, "startup_ready_tx": traces,
                  "accepted_seq_nak_offer_ns_taken_ns": transfers, "parameters": params,
                  "reference_sha256": REFERENCES["replay"][1], "candidate_sha256": digest}
        (tmp_path / "live-cycle.json").write_text(json.dumps(record, indent=2) + "\n")


@pytest.mark.parametrize(("params", "wrong_output"), [
    ({}, False),
    ({"DEPTH": 3, "MAX_BYTES": 22, "TIMEOUT_CYCLES": 2}, False),
    ({"DEPTH": 3, "MAX_BYTES": 22, "TIMEOUT_CYCLES": 2}, True),
])
def test_historical_replay_equivalence(tmp_path, params, wrong_output):
    source = ROOT / "sw/tests/fixtures/pcie_chip_timing/pre-residue-replay-20261017.v"
    assert pin(source) == "a745b57c0eec0e03d687d034f847e25233fc85ccbb242eca51b754656dff78dc"
    if wrong_output:
        text = source.read_text()
        assert text.count("assign outstanding_o=sent_count;") == 1
        source = tmp_path / "wrong-visible-count.v"
        source.write_text(text.replace("assign outstanding_o=sent_count;",
                                       "assign outstanding_o=sent_count ^ 5'd1;"))
    yosys = Path(shutil.which("yosys") or ROOT / "hw/soc/tools/oss-cad-suite/bin/yosys")
    result = run("replay", source, tmp_path / "proof", yosys, params)
    assert result["inputs_unchanged"]
    (proven, unproven), = result["counts"]
    assert int(proven) > 0
    if wrong_output:
        assert result["returncode"] == 1 and result["status"] == "FAIL" and int(unproven) == 1
        _, separator, status = (tmp_path / "proof/proof.log").read_text().partition("Executing EQUIV_STATUS pass.")
        assert separator
        unresolved, = [line for line in status.splitlines() if "Unproven $equiv " in line]
        assert r"\outstanding_o_gold [0] \outstanding_o_gate [0]" in unresolved
    else:
        assert result["status"] == "PASS" and int(unproven) == 0
