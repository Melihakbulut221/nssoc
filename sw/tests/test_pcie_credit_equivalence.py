# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Compare historical credit arithmetic and exercise the pipelined debit on real transfers."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from .pcie_event_checks import CREDIT, held_trace, require_credit_edges

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_credit_equivalence import REFERENCE, REFERENCE_SHA, pin, run
from check_pcie_integrity import tool_environment
from cocotb_icarus_runtime import prepare_runtime
from cocotb_results import count_results

LIVE = ROOT / "hw/soc/rtl/pcie/soc_pcie_credit_tx.v"
ARCHIVED = ROOT / "sw/tests/fixtures/pcie_credit_tx/parallel-credit.v"
# e48085d2c31eba90e1148211a5ce3eafefb4b074, the implementation for the original proof.
ARCHIVED_SHA = "8867818f6fc6cc9b46fe11ef3702296a08fe6bdbe1b9588a493c4aaddb57ea5f"
BENCH = ROOT / "hw/soc/tb/cocotb/Makefile.soc_pcie_credit_tx"
BOUNDARY_TEST = "coincident_debit_validity_boundaries"


def prove(source, out):
    yosys = Path(shutil.which("yosys") or ROOT / "hw/soc/tools/oss-cad-suite/bin/yosys")
    assert yosys.is_file(), "Real Yosys is required; do not skip the proof"
    result = run(source, out, yosys)
    assert result["inputs_unchanged"]
    return result


def mutate(source, out, before, after):
    text = source.read_text()
    assert text.count(before) == 1 and before != after
    out.write_text(text.replace(before, after))
    return out


def check_ports(source, out, failure=None, witness_name=BOUNDARY_TEST):
    compiler = Path(shutil.which("iverilog") or ROOT / "hw/soc/tools/oss-cad-suite/bin/iverilog")
    tools, _, _ = prepare_runtime(compiler.parent, out / "bin")
    result_file = out / "results.xml"
    inputs = (source, BENCH, BENCH.with_name("test_soc_pcie_credit_tx.py"))
    pins = [pin(p) for p in inputs]
    command = ["make", "-f", str(BENCH), f"VERILOG_SOURCES={source}",
               f"SIM_BUILD={out / 'sim'}", f"COCOTB_RESULTS_FILE={result_file}"]
    if failure:
        command.append("COCOTB_TEST_FILTER=" + witness_name)
    with (out / "simulation.log").open("w") as log:
        proc = subprocess.run(command, cwd=out, env=tool_environment(tools),
                              stdout=log, stderr=subprocess.STDOUT, timeout=180)
    assert [pin(p) for p in inputs] == pins
    passed, failed, skipped = count_results([result_file])
    witness, = [case for case in ET.parse(result_file).getroot().iter("testcase")
                if case.get("name") == witness_name]
    assert witness.find("skipped") is None and witness.find("error") is None
    if failure:
        assert proc.returncode != 0 and (passed, failed) == (0, 1)
        assert witness.find("failure").get("error_msg", "").splitlines()[0] == failure
    else:
        assert proc.returncode == 0 and (passed, failed, skipped) == (7, 0, 0)
        assert any(case.get("name") == "held_requests_across_init_pipeline"
                   for case in ET.parse(result_file).getroot().iter("testcase"))


def test_historical_parallel_credit_and_live_ports(tmp_path):
    assert pin(ARCHIVED) == ARCHIVED_SHA
    assert prove(ARCHIVED, tmp_path / "proof")["status"] == "PASS_SEQUENTIAL_EQUIVALENCE"
    check_ports(LIVE, tmp_path)


def require_recorded_credit_status(result, log):
    """Identify every unresolved pair in the raw, unrestricted pre-pipeline comparison."""
    marker = "Executing EQUIV_STATUS pass."
    terminal = "ERROR: Found 261 unproven $equiv cells in 'equiv_status -assert'."
    assert result["returncode"] == 1 and result["status"] == "FAIL" and result["inputs_unchanged"], "CREDIT_TOOL_EXIT"
    assert [list(pair) for pair in result["counts"]] == [["59", "261"]], "CREDIT_POINT_COUNTS"
    assert log.count(marker) == 1 and log.rstrip().endswith(terminal), "CREDIT_TERMINAL_STATUS"
    assert [line for line in log.splitlines() if line.startswith("ERROR:")] == [terminal], "CREDIT_TERMINAL_STATUS"
    prefix, status = log.split(marker)
    assert "Executing EQUIV_INDUCT pass." in prefix and "Found 320 $equiv cells in equiv:" in status

    # Explicit vector bits also keep a newly failing point from replacing
    # a known one while leaving the raw 59/261 totals unchanged.
    widths = {"data_consumed_o": 36, "data_limit_o": 36, "header_consumed_o": 24, "header_limit_o": 24,
              "infinite_o": 6, "seen": 3, "hi": 3, "di": 3}
    for cls in range(3):
        for reg, width in (("hl", 8), ("hc", 8), ("dl", 12), ("dc", 12)):
            widths[f"{reg}[{cls}]"] = width
    signals = [(name, "") for name in ("reserve_ready_o", "protocol_error_o", "consume", "confirmed", "data_ok", "header_ok")]
    signals += [(name, f" [{bit}]") for name, width in widths.items() for bit in range(width)]
    expected = sorted(f"\\{name}_gold{bit} \\{name}_gate{bit}" for name, bit in signals)
    actual = [line.partition(": ")[2] for line in status.splitlines() if line.lstrip().startswith("Unproven $equiv ")]
    assert sorted(actual) == expected, "CREDIT_UNEXPECTED_POINTS"


@pytest.fixture(scope="module")
def raw_credit_comparison(tmp_path_factory):
    out = tmp_path_factory.mktemp("unrestricted-live-credit") / "proof"
    result = prove(LIVE, out)
    return result, (out / "proof.log").read_text()


def test_first_initfc_cycle_witness(tmp_path, raw_credit_comparison):
    # Run each file as supplied, including its own reset. The identical input
    # InitFC1 is sampled once; no reservation or second FC event follows.
    compiler = Path(shutil.which("iverilog") or ROOT / "hw/soc/tools/oss-cad-suite/bin/iverilog")
    tools, _, _ = prepare_runtime(compiler.parent, tmp_path / "bin")
    bench = ARCHIVED.with_name("init-latency.v")
    assert pin(bench) == "eb98289da7c4c16f1597b3cd310be2a9d5789597461c0a1559981b3937b45c88"
    original = [(0, 0), (4, 8), (4, 8), (4, 8), (4, 8)]
    pipeline = [(0, 0), (0, 0), (0, 0), (4, 8), (4, 8)]
    assert pin(REFERENCE) == REFERENCE_SHA and pin(ARCHIVED) == ARCHIVED_SHA
    raw, log = raw_credit_comparison
    require_recorded_credit_status(raw, log)
    assert pin(LIVE) == raw["inputs"][str(LIVE)]
    for name, source, expected in (("serial", REFERENCE, original), ("parallel", ARCHIVED, original),
                                   ("live", LIVE, pipeline)):
        binary = tmp_path / (name + ".vvp")
        subprocess.run([tools / "iverilog", "-g2012", "-s", "credit_init_witness",
                        "-o", binary, source, bench], timeout=30, check=True)
        trace = subprocess.check_output([tools / "vvp", binary], timeout=30, text=True)
        (tmp_path / (name + ".log")).write_text(trace)
        assert [line for line in trace.splitlines() if line.startswith("CREDIT ")] == [
            f"CREDIT {edge} {h} {d}" for edge, (h, d) in enumerate(expected)]
    out = tmp_path / "transfers"
    out.mkdir()
    transfers = held_trace(CREDIT, out, LIVE)
    require_credit_edges(transfers, live=True)
    assert pin(LIVE) == raw["inputs"][str(LIVE)]
    record = {"strict_cycle_equality": False, "raw_yosys_status": raw["status"],
              "raw_counts": raw["counts"], "reference_sha256": REFERENCE_SHA, "candidate_sha256": pin(LIVE),
              "init_header_data_by_edge": {"historical": original, "live": pipeline}, "live_trace": transfers}
    (tmp_path / "live-cycle.json").write_text(json.dumps(record, indent=2) + "\n")


@pytest.mark.parametrize(("fault", "reason"), [
    ("truncated", "CREDIT_TERMINAL_STATUS"), ("different_bit", "CREDIT_UNEXPECTED_POINTS"),
    ("tool_exit", "CREDIT_TOOL_EXIT"),
])
def test_unrecognized_credit_result_is_rejected(raw_credit_comparison, fault, reason):
    result, log = raw_credit_comparison
    if fault == "truncated":
        log = log.rsplit("\nERROR:", 1)[0]
    elif fault == "different_bit":
        known = r"\reserve_ready_o_gold \reserve_ready_o_gate"
        prefix, status = log.split("Executing EQUIV_STATUS pass.")
        assert status.count(known) == 1
        log = prefix + "Executing EQUIV_STATUS pass." + status.replace(known, r"\initialized_o_gold \initialized_o_gate")
    else:
        result = dict(result, returncode=-9)
    with pytest.raises(AssertionError, match=reason):
        require_recorded_credit_status(result, log)


@pytest.mark.parametrize("fault", ["double_header", "ignore_debit", "wrong_class"])
def test_credit_accounting_equivalence(tmp_path, fault):
    assert pin(ARCHIVED) == ARCHIVED_SHA

    # In the pipeline the FC event is applied at C. Its same-edge debit is
    # selected with the actual reservation handshake and its registered class.
    historical, current, failure = {
        "double_header": (
            ("h_idle_remaining-8'd1", "h_idle_remaining-8'd2"),
            ("h_debit_remaining=update_h_debit;", "h_debit_remaining=update_h_debit-8'd1;"),
            "ONE_HEADER protocol_error_o expected 0 got 1"),
        "ignore_debit": (
            ("credit_debit ? d_debit_remaining[11] : d_idle_remaining[11]", "d_idle_remaining[11]"),
            ("debit ? d_debit_remaining[11] : d_idle_remaining[11]", "d_idle_remaining[11]"),
            "POST_DEBIT_DATA protocol_error_o expected 0 got 1"),
        "wrong_class": (
            ("consume && reserve_class_i==fc_class_i", "consume"),
            ("debit=variant && request_class==update_class;", "debit=variant!=0;"),
            "OTHER_CLASS protocol_error_o expected 1 got 0"),
    }[fault]
    archived = mutate(ARCHIVED, tmp_path / "historical-fault.v", *historical)
    result = prove(archived, tmp_path / "proof")
    assert result["status"] == "FAIL" and result["returncode"] == 1
    (proven, unproven), = result["counts"]
    assert int(proven) > 0 and int(unproven) > 0
    assert "unproven $equiv" in (tmp_path / "proof/proof.log").read_text()
    current_fault = mutate(LIVE, tmp_path / "live-fault.v", *current)
    check_ports(current_fault, tmp_path, failure)


@pytest.mark.parametrize(("before", "after", "failure"), [
    ("verdict<=all_seen && confirmed && local_init_done_i", "verdict<=all_seen && local_init_done_i",
     "UNCONFIRMED reserve_ready expected 0 got 1"),
    ("dc_n[c*12+:12]=dc_plus[c];", "dc_n[c*12+:12]=dc[c];", "data_consumed_o"),
])
def test_held_credit_fault(tmp_path, before, after, failure):
    mutant = mutate(LIVE, tmp_path / "credit-fault.v", before, after)
    check_ports(mutant, tmp_path, failure, witness_name="held_requests_across_init_pipeline")
