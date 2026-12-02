# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""ACK and replay observations at the integrated buffered packet boundary."""
import cocotb
from pcie_rx_flow_common import CID, expected_dllp, frame_bytes, request, response, tlp_bytes
from test_soc_pcie_buffered_flow_packets import Bench


class ReplayBench(Bench):
    def __init__(self, dut):
        super().__init__(dut)
        self.cycle = 0
        self.offered = None
        self.acks = []
        self.ends = []
        self.timeouts = 0
        self.errors = 0

    def sample_ports(self):
        self.cycle += 1
        if not self.v("rst_ni") or not self.v("link_up_i"):
            self.offered = None
            return
        # Sample independently at the output of the real CRC decoder and at
        # the input of the retry store, after pin settling, before the edge.
        packets = self.d.flow.packets
        producer = packets.receiver
        consumer = packets.retry
        valid = int(producer.ack_valid_o.value)
        ready = int(producer.ack_ready_i.value)
        assert (valid, ready) == (int(consumer.ack_valid_i.value),
                                  int(consumer.ack_ready_o.value)), "ACK_HANDSHAKE_CONNECTION"
        if self.offered is not None:
            assert valid, "ACK_HELD_PAYLOAD"
        if valid:
            nak, seq = int(producer.ack_nak_o.value), int(producer.ack_sequence_o.value)
            assert (nak, seq) == (int(consumer.ack_nak_i.value),
                                  int(consumer.ack_sequence_i.value)), "ACK_PAYLOAD_CONNECTION"
            if self.offered is not None:
                assert (nak, seq) == self.offered[1:], "ACK_HELD_PAYLOAD"
            if self.offered is None:
                self.offered = (self.cycle, nak, seq)
            if ready:
                self.acks.append((*self.offered, self.cycle))
                self.offered = None
        if (self.v("tx_valid_o") and self.v("tx_ready_i") and
                self.v("tx_eop_o") and not self.v("tx_dllp_o")):
            self.ends.append((self.cycle, self.v("tx_replay_o")))
        self.timeouts += self.v("timeout_o")
        self.errors += self.v("protocol_error_o")

    async def until(self, predicate, bound=300, stalls=False):
        for _ in range(bound):
            if predicate():
                return
            await self.idle(1, tx_ready_i=(self.cycle % 5 >= 2 if stalls else 1))
        assert predicate(), f"REPLAY_PROGRESS at {self.cycle}"

    async def ack(self, seq, nak=0):
        before = len(self.acks)
        await self.wire(expected_dllp(nak, seq), dllp=1)
        await self.until(lambda: len(self.acks) == before + 1, stalls=True)
        first, actual_nak, actual_seq, taken = self.acks[-1]
        assert (actual_nak, actual_seq) == (nak, seq) and taken > first, "ACK_ACCEPTED_ONCE"


def completion(seq):
    return frame_bytes(tlp_bytes(response(data=0xFFFF, tag=seq)), seq)


@cocotb.test()
async def ack_service(dut):
    b = ReplayBench(dut)
    await b.reset()
    await b.initialize()
    await b.ack(0xfff)
    # Bring an original to its final byte at the public interface, then
    # stop the receiver. All six bytes of the genuine ACK DLLP still enter.
    await b.tlp(request(4, CID << 16, tag=0), 0)
    await b.until(lambda: len(b.partial) == len(completion(0)) - 1 and not b.kind)
    await b.idle(1, tx_ready_i=0)
    assert b.held is not None and b.held[2] and not b.held[3]
    await b.wire(expected_dllp(0, 0), dllp=1)
    await b.idle(32, tx_ready_i=0)
    assert len(b.acks) == 2 and b.acks[-1][1:3] == (0, 0) and not b.ends
    dut._log.info("ACK first/offered/accepted=%s original_EOPs=%s acked=%03x buffered=%d errors=%d",
                  b.acks, b.ends, b.v("acknowledged_sequence_o"), b.v("buffered_o"), b.errors)
    assert (b.v("acknowledged_sequence_o"), b.v("buffered_o"), b.errors) == (0xfff, 1, 1), "ACK_BEFORE_WIRE_EOP"
    await b.idle(1030, tx_ready_i=0)
    assert b.timeouts == 0 and b.v("outstanding_o") == 0, "TIMER_BEFORE_WIRE_EOP"
    await b.until(lambda: len(b.ends) == 1, stalls=True)
    assert b.completions() == [completion(0)]
    assert b.v("acknowledged_sequence_o") == 0xfff
    # Fill all four replay slots. A fifth request has no reservation until
    # cumulative NAK(1) releases the first two. Only 2 and 3 may replay.
    for seq in (1, 2, 3):
        await b.tlp(request(4, CID << 16, tag=seq), seq)
        if seq == 1:
            # Hold a subsequent duplicate ACK across a busy transmitter.
            await b.until(lambda: len(b.partial) == 1 and not b.kind)
            await b.idle(1, tx_ready_i=0)
            await b.wire(expected_dllp(0, 0xfff), dllp=1)
            await b.idle(24, tx_ready_i=0)
            assert b.offered and b.offered[1:] == (0, 0xfff)
            await b.until(lambda: len(b.acks) == 3, stalls=True)
            assert b.acks[-1][3] - b.acks[-1][0] >= 24, "ACK_BOUNDED_HOLD"
        await b.until(lambda: len(b.completions()) == seq + 1, stalls=True)
    assert b.v("buffered_o") == b.v("outstanding_o") == 4
    await b.tlp(request(4, CID << 16, tag=4), 4)
    await b.idle(48)
    assert len(b.grants) == 4 and b.completions() == [completion(i) for i in range(4)]
    await b.ack(1, nak=1)
    await b.until(lambda: len(b.completions()) == 5, bound=500, stalls=True)
    def outbound():
        return [(r, f) for k, r, f in b.frames if not k]

    expected = [(0, completion(i)) for i in range(4)] + [(1, completion(2)), (1, completion(3)), (0, completion(4))]
    assert outbound() == expected, "NAK_REPLAY_ORDER_OR_BYTES"
    assert len(b.grants) == 5 and b.v("buffered_o") == 3
    await b.ack(3)
    assert b.v("acknowledged_sequence_o") == 3 and b.v("buffered_o") == 1
    await b.until(lambda: len(outbound()) == 8, bound=1250, stalls=True)
    assert b.timeouts == 1 and outbound() == expected + [(1, completion(4))], "TIMEOUT_REPLAY_ORDER_OR_BYTES"
    await b.ack(4)
    assert not b.v("buffered_o") and not b.v("outstanding_o") and len(b.grants) == 5
    assert b.errors == 1 and not b.v("retrain_request_o")
    dut._log.info("accepted ACK/NAK (offer,kind,seq,transfer)=%s TLP EOPs=%s grants=%d timeouts=%d",
                  b.acks, b.ends, len(b.grants), b.timeouts)
    await b.reset()
    assert b.v("acknowledged_sequence_o") == 0xfff and not b.v("buffered_o")
    # The helper validates the six local initialization DLLPs per epoch.
    b.frames.clear()
    await b.initialize()
    await b.tlp(request(4, CID << 16, tag=0), 0)
    await b.until(lambda: b.completions() == [completion(0)], stalls=True)
    await b.ack(0)
    assert not b.v("buffered_o") and b.v("acknowledged_sequence_o") == 0

    # On a third frame, ACK the previous complete frame on the exact edge
    # that accepts this original EOP. The delivered window loses one and gains one.
    for seq in (1, 2):
        await b.tlp(request(4, CID << 16, tag=seq), seq)
        if seq == 1:
            await b.until(lambda: len(b.completions()) == 2)
    await b.until(lambda: len(b.partial) == len(completion(2)) - 1 and not b.kind)
    await b.idle(1, tx_ready_i=0)
    await b.wire(expected_dllp(0, 1), dllp=1)
    for _ in range(60):
        if b.offered is not None:
            break
        await b.idle(1, tx_ready_i=0)
    assert b.offered and b.offered[1:] == (0, 1)
    await b.idle(1, tx_ready_i=1)
    assert b.acks[-1][3] == b.ends[-1][0] and b.v("outstanding_o") == b.v("buffered_o") == 1
    assert b.v("acknowledged_sequence_o") == 1 and b.completions()[-1] == completion(2)
    # Discard a held real ACK, an outstanding frame and a partial frame on reset.
    await b.tlp(request(4, CID << 16, tag=3), 3)
    await b.until(lambda: len(b.partial) == 1 and not b.kind)
    await b.idle(1, tx_ready_i=0)
    await b.wire(expected_dllp(0, 2), dllp=1)
    await b.idle(24, tx_ready_i=0)
    assert b.offered and b.offered[1:] == (0, 2)
    count = len(b.acks)
    await b.reset()
    b.frames.clear()
    await b.initialize()
    await b.ack(0xfff)
    assert len(b.acks) == count + 1 and b.v("acknowledged_sequence_o") == 0xfff
    assert not b.v("buffered_o") and not b.v("outstanding_o") and not b.completions()
