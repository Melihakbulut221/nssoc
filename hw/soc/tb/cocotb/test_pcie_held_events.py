# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""One reservation or ACK per offer, sampled at the public handshake."""
import json

import cocotb
from cocotb.triggers import Timer
from cocotb.utils import get_sim_time
from pcie_rx_flow_common import CID, expected_dllp, fc_frame, request
from test_pcie_ack_service import ReplayBench, completion
from test_soc_pcie_replay_tx import Bench, packet


async def replay_transfers(dut):
    b = Bench(dut)
    await b.reset()
    await b.tick(rst_ni=0)
    events = []

    async def offer(seq, nak=0):
        first = int(get_sim_time(unit="ns")) + 5
        for _ in range(8):
            _, accepted = await b.tick(rst_ni=1, ack_valid_i=1, ack_sequence_i=seq, ack_nak_i=nak)
            if accepted:
                events.append([seq, nak, first, int(get_sim_time(unit="ns")) - 5])
                break
        else:
            raise AssertionError("ACK_NOT_ACCEPTED")
        _, repeated = await b.tick(ack_valid_i=0)
        assert not repeated

    # This first offer is held starting at reset release. An empty store
    # must report exactly one future-ACK error, however long ready takes.
    await offer(0)
    assert sum(e[2] for e in b.events) == 1 and b.v("acknowledged_sequence_o") == 4095, "STARTUP_FUTURE_ACK"
    await b.send(packet(0))
    await b.until_frames(1, limit=160)
    assert b.frames == [(0, packet(0))] and b.reservations == [(1, 0, 0)]
    assert b.v("buffered_o") == b.v("outstanding_o") == 1
    # Training pauses the two-cycle boundary timer after the completed EOP;
    # it does not mask ACK/NAK reception.
    await b.idle(1, training_i=1)
    await offer(0)
    assert b.v("acknowledged_sequence_o") == 0 and b.v("buffered_o") == b.v("outstanding_o") == 0
    await offer(0xfff, nak=1)  # Late NAK for the preceding sequence cannot free or replay anything.
    await b.idle(6, training_i=0)
    assert b.frames == [(0, packet(0))] and len(b.reservations) == 1
    assert tuple(map(sum, zip(*b.events))) == (0, 0, 1)
    return events


async def credit_transfers(dut):
    # Edge -> (phase, class, header limit, data limit). The intervening NP
    # update must not grant a blocked P request. The last P update meets reset.
    fc = {3: (0, 0, 1, 2), 4: (0, 1, 1, 1), 5: (0, 2, 1, 3), 9: (1, 0, 1, 2),
          22: (2, 1, 2, 2), 27: (2, 0, 2, 5), 68: (2, 0, 3, 7),
          73: (0, 2, 1, 2), 74: (0, 1, 2, 2), 75: (0, 0, 3, 1), 78: (1, 0, 3, 1)}
    offers = {2: (0, 5, 0), 18: (0, 5, 0), 40: (2, 9, 0), 50: (1, 4, 0),
              60: (0, 5, 1), 65: (0, 5, 0), 70: (1, 4, 0)}
    pending = None
    cls, dw, replay = 0, 0, 0
    headers, data = [0] * 3, [0] * 3
    events, applications, init = [], [], []
    last_limits, initialized = ([0] * 3, [0] * 3), False

    def counters(port, width):
        packed = int(getattr(dut, port).value)
        return [(packed >> (width * c)) & ((1 << width) - 1) for c in range(3)]

    for edge in range(1, 89):
        reset = edge in (1, 69)
        if edge in offers:
            assert pending is None, "CREDIT_HELD_NO_PROGRESS"
            pending = edge
            cls, dw, replay = offers[edge]
        if edge == 69:
            assert pending == 65, "CREDIT_BEFORE_RESET"
            pending = None
        phase, fc_cls, hl, dl = fc.get(edge, (0, 0, 0, 0))
        dut.clk_i.value = 0
        for name, value in dict(rst_ni=not reset, link_up_i=1, local_init_done_i=1, rx_tlp_seen_i=0,
                                fc_valid_i=edge in fc, fc_phase_i=phase, fc_class_i=fc_cls,
                                fc_header_i=hl, fc_data_i=dl, reserve_valid_i=pending is not None,
                                reserve_class_i=cls, reserve_payload_dw_i=dw, reserve_replay_i=replay).items():
            getattr(dut, name).value = int(value)
        await Timer(5, unit="ns")
        now = int(get_sim_time(unit="ns"))
        if reset:
            headers, data = [0] * 3, [0] * 3
            assert not int(dut.reserve_ready_o.value)
        elif pending is not None and int(dut.reserve_ready_o.value):
            assert int(dut.initialized_o.value), "CREDIT_EARLY_GRANT"
            if not replay:
                units = (dw + 3) // 4
                assert (headers[cls] < counters("header_limit_o", 8)[cls] and
                        data[cls] + units <= counters("data_limit_o", 12)[cls]), "CREDIT_OVERDRAW"
                headers[cls] += 1
                data[cls] += units
            events.append([pending, now, cls, dw, replay])
            pending = None  # Deassert valid for the next sampling edge.
        dut.clk_i.value = 1
        await Timer(5, unit="ns")
        assert not int(dut.protocol_error_o.value) and not int(dut.infinite_o.value)
        assert counters("header_consumed_o", 8) == headers, "CREDIT_HEADER_DEBIT"
        assert counters("data_consumed_o", 12) == data, "CREDIT_DATA_DEBIT"
        limits = (counters("header_limit_o", 8), counters("data_limit_o", 12))
        if limits != last_limits:
            applications.append([now, *limits])
            last_limits = limits
        active = bool(int(dut.initialized_o.value))
        if active != initialized:
            init.append([now, int(active)])
            initialized = active
    assert pending is None and len(events) == 6 and (headers, data) == ([0, 1, 0], [0, 1, 0])
    return {"transfers": events, "limits": applications, "init": init}


class PacketCreditBench(ReplayBench):
    def __init__(self, dut):
        super().__init__(dut)
        self.pending = None
        self.reservations = []
        self.updates = []
        self.cpl_limit = []

    def sample_ports(self):
        super().sample_ports()
        if not self.v("rst_ni") or not self.v("link_up_i"):
            return
        now = int(get_sim_time(unit="ns"))
        retry, credit = self.d.flow.packets.retry, self.d.flow.credits
        signals = ("valid", "ready", "class", "payload_dw", "replay")
        # The idle payload can come from an unwritten slot. Compare all
        # four states across the wires and require binary payload on valid.
        top = tuple(str(getattr(self.d, "reserve_" + k + "_o").value) for k in signals)
        producer = tuple(str(getattr(retry, "reserve_" + k + ("_i" if k == "ready" else "_o")).value)
                         for k in signals)
        consumer = tuple(str(getattr(credit, "reserve_" + k + ("_o" if k == "ready" else "_i")).value)
                         for k in signals)
        assert producer == top == consumer, "RESERVATION_CONNECTION"
        valid = int(top[0], 2)
        if self.pending is not None:
            assert valid, "RESERVATION_CHANGED_WHILE_HELD"
        if valid:
            ready, cls, dw, replay = (int(bits, 2) for bits in top[1:])
            assert (cls, dw, replay) == (2, 1, 0)
            if self.pending is None:
                self.pending = (now, cls, dw, replay)
            assert self.pending[1:] == (cls, dw, replay), "RESERVATION_CHANGED_WHILE_HELD"
            if ready:
                assert self.v("initialized_o") and (
                    self.v("credit_header_consumed_o") >> 16 < self.v("credit_header_limit_o") >> 16 and
                    self.v("credit_data_consumed_o") >> 24 < self.v("credit_data_limit_o") >> 24
                ), "INTEGRATED_CREDIT_OVERDRAW"
                self.reservations.append([self.pending[0], now])
                self.pending = None
        if int(credit.fc_valid_i.value) and int(credit.fc_phase_i.value) == 2:
            self.updates.append([now, int(credit.fc_class_i.value), int(credit.fc_header_i.value),
                                 int(credit.fc_data_i.value)])
        limits = (self.v("credit_header_limit_o") >> 16, self.v("credit_data_limit_o") >> 24)
        if not self.cpl_limit or self.cpl_limit[-1][1] != limits:
            self.cpl_limit.append((now, limits))


async def packet_transfers(dut):
    b = PacketCreditBench(dut)
    await b.reset()
    # Submit the first real DLLPs before peer flow-control initialization.
    await b.wire(expected_dllp(0, 0xfff), dllp=1)
    await b.wire(expected_dllp(0, 0), dllp=1)
    await b.until(lambda: len(b.acks) == 2)
    await b.idle(4)
    assert not b.v("initialized_o") and not b.grants and b.errors == 1
    assert [(nak, seq, taken-first) for first, nak, seq, taken in b.acks] == [(0, 4095, 1), (0, 0, 1)]
    for cls in range(3):
        await b.wire(fc_frame(0, cls, 1, 1), dllp=1)
    await b.wire(fc_frame(1, 0, 1, 1), dllp=1)
    await b.until(lambda: b.v("initialized_o"))
    await b.tlp(request(4, CID << 16, tag=0), 0)
    await b.until(lambda: len(b.completions()) == 1)
    await b.ack(0)
    await b.tlp(request(4, CID << 16, tag=1), 1)
    await b.until(lambda: b.pending is not None)
    await b.wire(fc_frame(2, 0, 2, 3), dllp=1)
    await b.until(lambda: b.v("credit_header_limit_o") & 255 == 2)
    await b.idle(4)
    assert b.pending and len(b.reservations) == 1 and b.completions() == [completion(0)]
    await b.wire(fc_frame(2, 2, 2, 2), dllp=1)
    await b.until(lambda: len(b.completions()) == 2, stalls=True)
    await b.ack(1)
    await b.idle(6)
    assert b.grants == [(2, 1, 0)] * 2 and b.completions() == [completion(0), completion(1)]
    assert b.v("credit_header_consumed_o") == 2 << 16 and b.v("credit_data_consumed_o") == 2 << 24
    assert b.v("acknowledged_sequence_o") == 1 and not b.v("buffered_o") and not b.v("outstanding_o")
    assert b.errors == 1 and b.timeouts == 0 and len(b.acks) == 4 and b.pending is None
    return {"acks": b.acks, "updates": b.updates, "reservations": b.reservations, "limits": b.cpl_limit}


@cocotb.test()
async def held_transactions(dut):
    if dut._name == "soc_pcie_replay_tx":
        trace = await replay_transfers(dut)
    elif dut._name == "soc_pcie_buffered_flow_packets":
        trace = await packet_transfers(dut)
    else:
        assert dut._name == "soc_pcie_credit_tx"
        trace = await credit_transfers(dut)
    dut._log.info("PCIE_ACCEPTED_TRACE %s", json.dumps(trace))
