# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Bounded public-port RX transaction comparison, independent of same-cycle equivalence."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_pcie_chip_timing_equivalence import REFERENCES, pin
from check_pcie_rx_order import DLLP, FIXTURES, LIVE, TLP, exact_order, record
from check_pcie_rx_read_cut import historical_banked_rx

H, D = 0x0202, 0x004004  # Two posted/nonposted slots, completer-only, eight DW.


@pytest.fixture(scope="module")
def frozen(tmp_path_factory):
    source = FIXTURES / REFERENCES["rx"][0]
    assert pin(source) == REFERENCES["rx"][1]
    return record(source, tmp_path_factory.mktemp("frozen-rx"))


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    return record(LIVE, tmp_path_factory.mktemp("live-rx"))


def check_ownership(reference, actual):
    assert actual["accepted"] == reference["accepted"] and len(actual["accepted"]) == 181
    assert actual["frames"] == reference["frames"] == reference["expected_frames"], "RX_FRAME_DATA_ORDER"
    assert actual["interrupted_output"] == reference["expected_frames"][1][2][:6], "RX_RESET_PREFIX"
    assert actual["releases"] == reference["releases"] == [[0, 2], [1, 0], [1, 0]], "RX_RELEASE"
    assert actual["flags"] == reference["flags"] == [[0, 0], [1, 1], [0, 0]], "RX_RECOVERY"
    assert actual["credit_changes"] == reference["credit_changes"] == [
        [H, D], [H+1, D+2], [H+0x101, D+2], [H, D], [H+0x100, D]], "RX_CREDIT_LIMIT"
    # Public state at transaction boundaries: queue, per-class occupancy,
    # header and data limits, protocol error, recovery request, number of drops.
    expected = {
        "reset": [0, 0, H, D, 0, 0, 0],
        "queued": [3, 0x102, H, D, 0, 0, 0],
        "accepted": [2, 0x101, H+1, D+2, 0, 0, 0],
        "duplicate": [1, 1, H+1, D+2, 0, 0, 0],
        "rejected": [0, 0, H+1, D+2, 0, 0, 0],
        "nonposted": [0, 0, H+0x101, D+2, 0, 0, 0],
        "short_drop": [0, 0, H+0x101, D+2, 1, 1, 1],
        "recovery": [0, 0, H+0x101, D+2, 1, 1, 2],
        "link_down": [0, 0, H, D, 0, 0, 2],
        "interrupted": [1, 1, H, D, 0, 0, 2],
        "restart": [0, 0, H, D, 0, 0, 2],
        "sentinel": [0, 0, H+0x100, D, 0, 0, 2],
    }
    assert actual["checkpoints"] == reference["checkpoints"] == expected
    assert actual["input_stalls"] > 0 and actual["output_stalls"] > 0


def test_matched_transaction_ownership(frozen, live):
    check_ownership(frozen["ownership"], frozen["ownership"])
    check_ownership(frozen["ownership"], live["ownership"])


def test_dllp_arrival_contents_and_accounting(frozen, live):
    ref, candidate = frozen["dllp_arrival"], live["dllp_arrival"]
    assert ref["drive"] == candidate["drive"] and ref["accept_cycles"] == candidate["accept_cycles"]
    assert ref["accepted"] == candidate["accepted"] and len(ref["accepted"]) == 24
    for trace in (ref, candidate):
        assert sorted(trace["frames"]) == sorted(ref["expected_frames"])
        assert trace["checkpoints"] == {"drained": [0, 0, H+0x100, D, 0, 0, 0]}
        assert trace["releases"] == [[1, 0]] and trace["flags"] == [[0, 0]]
        assert trace["credit_changes"] == [[H, D], [H+0x100, D]]


def test_historical_banked_preserves_exact_order(tmp_path, frozen):
    source = tmp_path / "banked.v"
    source.write_text(historical_banked_rx())
    archived = record(source, tmp_path)["dllp_arrival"]
    ref = frozen["dllp_arrival"]
    assert exact_order(ref, archived) == "MATCH"
    assert archived == ref and ref["frame_cycles"] == [45, 51]


def test_pipelined_dllp_arrival_witness(frozen, live):
    ref, actual = frozen["dllp_arrival"], live["dllp_arrival"]
    assert exact_order(ref, actual) == "DLLP_BEFORE_TLP"
    assert ref["frames"] == [TLP, DLLP] and ref["frame_cycles"] == [45, 51]
    assert actual["frames"] == [DLLP, TLP] and actual["frame_cycles"] == [34, 52]
    assert not actual["drops"] and (ref["output_stalls"], actual["output_stalls"]) == (6, 2)


@pytest.fixture(scope="module")
def wired_receivers(tmp_path_factory):
    source = FIXTURES / REFERENCES["rx"][0]
    assert pin(source) == REFERENCES["rx"][1]
    ref = record(source, tmp_path_factory.mktemp("wired-frozen"), buffered=True)
    gate = record(LIVE, tmp_path_factory.mktemp("wired-live"), buffered=True)
    assert gate["initial_tx"] == ref["initial_tx"] and ref["initial_tx"]
    assert gate["drive"] == ref["drive"]
    assert gate["accepted"] == ref["accepted"] and len(ref["accepted"]) == 24
    return ref, gate


def test_same_packets_with_wired_consumer(wired_receivers):
    ref, gate = wired_receivers
    expected = []
    for kind, data in enumerate(ref["expected"]):
        data = bytes.fromhex(data)
        expected.extend([kind, int(i == 0), int(i == len(data)-1), v] for i, v in enumerate(data))
    for trace in (ref, gate):
        assert [beat[1:] for beat in trace["queue"]] == expected, "WIRED_RX_ORDER"
    # ACK/NAK and all outbound TLPs, including replay markers and complete bytes.
    def packet_responses(trace):
        return [f for f in trace["tx"] if f[0] == 0 or int(f[2][:2], 16) in (0x00, 0x10)]
    assert packet_responses(gate) == packet_responses(ref) and len(packet_responses(ref)) == 2


def test_wired_transmit_including_refresh_order(wired_receivers):
    ref, gate = wired_receivers
    assert gate["tx"] == ref["tx"], "WIRED_TX_ORDER"


@pytest.mark.parametrize("old,new,reason", [
    (": tlp_byte;", ": (tlp_byte ^ 8'h01);", "RX_FRAME_DATA_ORDER"),
    ("if(packet_accepted_i) begin", "if(packet_accepted_i || packet_duplicate_i) begin", "RX_RELEASE"),
    ("recovery_request_o<=1;", "recovery_request_o<=0;", "RX_RECOVERY"),
])
def test_transaction_fault_controls(tmp_path, frozen, old, new, reason):
    source = LIVE.read_text()
    assert source.count(old) == 1
    mutant = tmp_path / "mutant.v"
    mutant.write_text(source.replace(old, new))
    trace = record(mutant, tmp_path)
    with pytest.raises(AssertionError, match=reason):
        check_ownership(frozen["ownership"], trace["ownership"])
