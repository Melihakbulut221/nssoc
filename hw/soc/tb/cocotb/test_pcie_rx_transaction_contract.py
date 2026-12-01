# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Record handshakes of one real receiver. The host compares the two executions."""
import json
import os
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, Timer
from pcie_rx_flow_common import CID, decode_fc, expected_dllp, fc_frame, frame_bytes, request, response, tlp_bytes
from test_soc_pcie_buffered_flow_packets import Bench as BufferedBench
from test_soc_pcie_rx_credit import Bench


class TransactionBench(Bench):
    # clk_i is driven by Bench.tick, low then high identically in both runs.
    inputs = ("rst_ni", "link_up_i", "initialized_i", "training_i",
              "rx_valid_i", "rx_data_i", "rx_sop_i", "rx_eop_i", "rx_dllp_i", "rx_error_i",
              "out_ready_i", "packet_accepted_i", "packet_duplicate_i", "packet_rejected_i")

    def __init__(self, dut):
        super().__init__(dut)
        self.drive, self.offered, self.accepted, self.accept_cycles = [], [], [], []
        self.frame_cycles, self.drops, self.flags, self.checkpoints = [], [], [], {}
        self.credit_changes = []
        self.input_stalls = self.output_stalls = 0

    async def tick(self, **signals):
        frame_count = len(self.frames)
        accepted = await super().tick(**signals)
        # Input pins are held until the next call. The base class sampled both
        # handshakes before the rising edge and release strobes after it.
        pins = [self.v(name) for name in self.inputs]
        self.drive.append(pins)
        cycle = len(self.drive)
        if accepted:
            self.accepted.append(pins[5:10])
            self.accept_cycles.append(cycle)
        elif self.v("rx_valid_i"):
            self.input_stalls += 1
        if self.held is not None:
            self.output_stalls += 1
        if len(self.frames) > frame_count:
            self.frame_cycles.append(cycle)
        if self.v("dropped_o"):
            self.drops.append(cycle)
        flags = [self.v("protocol_error_o"), self.v("recovery_request_o")]
        if not self.flags or self.flags[-1] != flags:
            self.flags.append(flags)
        limits = [self.v("header_limit_o"), self.v("data_limit_o")]
        if not self.credit_changes or self.credit_changes[-1] != limits:
            self.credit_changes.append(limits)
        return accepted

    async def offer(self, data, sop, eop, dllp=0, error=0, ready=0):
        self.offered.append([data, int(sop), int(eop), dllp, error])
        for _ in range(32):
            if await self.tick(rx_valid_i=1, rx_data_i=data, rx_sop_i=sop, rx_eop_i=eop,
                               rx_dllp_i=dllp, rx_error_i=error, out_ready_i=ready):
                return
        raise AssertionError("Offered byte was not accepted in 32 clocks")

    async def packet(self, data, dllp=0, error_at=None):
        for pos, byte in enumerate(data):
            await self.offer(byte, pos == 0, pos == len(data)-1, dllp, int(pos == error_at))

    async def drain_frame(self):
        n = len(self.frames)
        for step in range(160):
            await self.tick(rx_valid_i=0, out_ready_i=int(step % 4 in (0, 3)))
            if len(self.frames) > n:
                return
        raise AssertionError("Output frame did not finish within the bounded ready pattern")

    async def verdict(self, name):
        port = "packet_" + name + "_i"
        await self.tick(rx_valid_i=0, out_ready_i=0, **{port: 1})
        await self.idle(4, **{port: 0})

    def mark(self, label):
        self.checkpoints[label] = [self.v(p) for p in (
            "queued_o", "occupied_o", "header_limit_o", "data_limit_o",
            "protocol_error_o", "recovery_request_o")] + [len(self.drops)]

    def trace(self, expected_frames):
        assert self.offered == self.accepted and self.accepted, "Incomplete input handshakes"
        assert not self.current, "Partial output frame at end of scenario"
        return {
            "drive": self.drive, "accepted": self.accepted, "accept_cycles": self.accept_cycles,
            "frames": [[kind, error, data.hex()] for kind, error, data in self.frames],
            "expected_frames": [[k, e, data.hex()] for k, e, data in expected_frames],
            "frame_cycles": self.frame_cycles, "drops": self.drops, "flags": self.flags,
            "credit_changes": self.credit_changes, "releases": self.releases,
            "checkpoints": self.checkpoints, "input_stalls": self.input_stalls,
            "output_stalls": self.output_stalls,
        }


def tlp(kind, seq, payload=()):
    words = request(kind, tag=seq, payload=payload, length=len(payload) or 1)
    return frame_bytes(tlp_bytes(words), sequence=seq)


def arbitration_frames():
    config = frame_bytes(tlp_bytes(request(0x04, CID << 16, tag=7)), sequence=0)
    return config, fc_frame(2, 1, 9, 17)


async def ownership(dut):
    b = TransactionBench(dut)
    await b.reset()
    b.mark("reset")
    posted = tlp(0x40, 1, (1, 2, 3, 4, 0xAABBCCDD))
    config = tlp(0x04, 2)
    flagged = tlp(0x40, 3, (0xCAFE55AA,))
    control = fc_frame(2, 1, 7, 9)
    # Three back-to-back TLPs, then a DLLP bypass with the TLP sink stalled.
    await b.packet(posted)
    await b.packet(config)
    await b.packet(flagged, error_at=7)
    await b.packet(control, dllp=1)
    b.mark("queued")
    await b.drain_frame()  # DLLP has no TLP verdict.
    for name in ("accepted", "duplicate", "rejected"):
        await b.drain_frame()
        await b.verdict(name)
        b.mark(name)
    fresh = tlp(0x04, 4)
    await b.packet(fresh)
    await b.drain_frame()
    await b.verdict("accepted")
    b.mark("nonposted")

    # Two independent drops, including an unsolicited completion in completer-only mode.
    for label, frame in (("short_drop", b"\0"), ("recovery", tlp(0x0A, 5))):
        await b.packet(frame)
        await b.idle(8, out_ready_i=1)
        b.mark(label)
    await b.tick(link_up_i=0, out_ready_i=0)
    b.mark("link_down")
    await b.tick(link_up_i=1)

    # Reset with an occupied slot, an already-started output and partial new input.
    await b.packet(posted)
    await b.idle(6, out_ready_i=0)
    await b.idle(3, out_ready_i=1)
    assert len(b.current) == 3
    partial = bytes(b.current).hex()
    for pos, byte in enumerate(config[:4]):
        await b.offer(byte, pos == 0, False)
    b.mark("interrupted")
    await b.reset()
    await b.idle(8, out_ready_i=1)
    b.mark("restart")
    sentinel = tlp(0x04, 6)
    await b.packet(sentinel)
    await b.drain_frame()
    await b.verdict("accepted")
    b.mark("sentinel")
    result = b.trace([(1, 0, control), (0, 0, posted), (0, 0, config),
                      (0, 1, flagged), (0, 0, fresh), (0, 0, sentinel)])
    result["interrupted_output"] = partial
    return result


async def dllp_arrival(dut):
    b = TransactionBench(dut)
    await b.reset()
    config, control = arbitration_frames()
    await b.packet(config)
    # Brief service opportunity two edges after the TLP EOP. A valid six-byte
    # DLLP arrives concurrently. Then drain both streams on a fixed schedule.
    for pos, byte in enumerate(control):
        await b.offer(byte, pos == 0, pos == 5, dllp=1, ready=int(pos == 1))
    await b.idle(2, out_ready_i=0)
    await b.idle(32, out_ready_i=1)
    await b.verdict("accepted")
    b.mark("drained")
    return b.trace([(0, 0, config), (1, 0, control)])


async def buffered_transactions(dut):
    b = BufferedBench(dut)
    await b.reset()
    await b.initialize()
    config, control = arbitration_frames()
    queue, ready, accepted, drive = [], [], [], []
    tx_ends, releases, adverts = [], [], []

    async def watch_queue():
        previous = None
        a = dut.advertiser
        while True:
            await FallingEdge(dut.clk_i)
            await Timer(1, unit="ns")  # Bench.tick holds inputs stable 5 ns before the rising edge.
            ready.append(b.v("q_ready"))
            cycle = len(ready)
            drive.append([b.v(p) for p in ("rst_ni", "link_up_i", "training_i", "retrain_done_i",
                         "function_id_i", "rx_valid_i", "rx_sop_i", "rx_eop_i", "rx_dllp_i",
                         "rx_error_i", "rx_data_i", "tx_ready_i", "pready_i", "prdata_i", "pslverr_i")])
            if ready[-1] and b.v("q_valid"):
                queue.append([cycle, b.v("q_dllp"), b.v("q_sop"), b.v("q_eop"), b.v("q_data")])
            if b.v("tx_ready_i") and b.v("tx_valid_o") and b.v("tx_eop_o"):
                tx_ends.append(cycle)
            if b.v("rx_released_o"):
                releases.append([cycle, b.v("rx_released_class_o"), b.v("rx_released_data_o")])
            state = [int(getattr(a, p).value) for p in ("active", "class_index", "refresh", "dirty")]
            if previous is not None and not previous[0] and state[0]:
                adverts.append([cycle-1, *previous[1:]])
            previous = state

    start = len(b.frames)
    offer_clocks = 0
    monitor = cocotb.start_soon(watch_queue())
    try:
        for kind, frame in enumerate((config, control)):
            for pos, byte in enumerate(frame):
                for _ in range(32):
                    offer_clocks += 1
                    if await b.tick(rx_valid_i=1, rx_data_i=byte, rx_sop_i=pos == 0,
                                    rx_eop_i=pos == len(frame)-1, rx_dllp_i=kind, rx_error_i=0,
                                    tx_ready_i=int(kind == 1 and pos == 1)):
                        accepted.append([len(ready), kind, byte])
                        break
                else:
                    raise AssertionError("Buffered ingress never took offered byte")
        await b.idle(2, tx_ready_i=0)
        await b.idle(512, tx_ready_i=1)  # Observe several full 128-clock refresh intervals.
    finally:
        monitor.cancel()
    assert len(ready) == offer_clocks + 2 + 512, "Incomplete wired observation window"
    assert b.completions() == [frame_bytes(tlp_bytes(response(data=0xFFFF, tag=7)), 0)]
    assert (1, 0, expected_dllp(0, 0)) in b.frames[start:]
    assert (1, 0, fc_frame(2, 1, 3, 4)) in b.frames[start:]
    assert (b.accepted, b.duplicates, b.rejected, b.dropped) == (1, 0, 0, 0)
    assert b.releases == [(1, 0)] and not b.bus
    assert (b.v("rx_header_limit_o"), b.v("rx_data_limit_o")) == (0x0302, 0x004004)
    assert (b.v("fc_sent_header_o"), b.v("fc_sent_data_o")) == (0x0302, 0x004004)
    updates = [decode_fc(f) for k, _, f in b.frames[start:] if k and f[0] & 0xC0 == 0x80]
    for phase, cls, header, data in updates:
        assert phase == 2 and header in ((2,), (2, 3), (0,))[cls] and data == (4, 4, 0)[cls]
    np_headers = [h for _, cls, h, _ in updates if cls == 1]
    assert np_headers and np_headers == sorted(np_headers) and np_headers[-1] == 3
    assert len(tx_ends) == len(b.frames) - start
    return {"accepted": accepted, "queue": queue, "ready": ready, "drive": drive,
            "expected": [config.hex(), control.hex()], "release_cycles": releases,
            "fc_starts": adverts, "tx_ends": tx_ends,
            "initial_tx": [[k, r, f.hex()] for k, r, f in b.frames[:start]],
            "tx": [[k, r, f.hex()] for k, r, f in b.frames[start:]]}


@cocotb.test()
async def record_transactions(dut):
    if dut._name == "soc_pcie_buffered_flow_packets":
        trace = await buffered_transactions(dut)
    else:
        assert dut._name == "soc_pcie_rx_credit"
        trace = {"ownership": await ownership(dut), "dllp_arrival": await dllp_arrival(dut)}
    Path(os.environ["RX_TRACE"]).write_text(json.dumps(trace, indent=2) + "\n")
