# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Check cumulative UpdateFC service from accepted frames at the public ports."""

import cocotb
from pcie_rx_flow_common import (
    BAR, CID, decode_fc, expected_dllp, fc_frame, frame_bytes, request, response, tlp_bytes,
)
from test_soc_pcie_buffered_flow_packets import Bench as PacketBench
from test_soc_pcie_fc_tx import Bench as AdvertiserBench
from test_soc_pcie_rx_credit import Bench as ReceiveBench


def pack(values, width):
    return sum(value << (width * cls) for cls, value in enumerate(values))


# Project default of 128 clocks, with room for an in-flight frame and all
# three six-byte FC frames. The ready patterns below stall at most two ticks.
SERVICE_WINDOW = 128 + 4 * (6 * 3 + 2)


async def init_advertiser(b, headers, data):
    await b.tick(rst_ni=0, link_up_i=0, training_i=0, peer_init1_done_i=0,
                 peer_init2_seen_i=0, header_limit_i=pack(headers, 8),
                 data_limit_i=pack(data, 12), tx_ready_i=1)
    assert not b.v("sent_valid_o") and not b.v("tx_valid_o") and not b.v("local_init_done_o")
    assert not b.v("sent_header_o") and not b.v("sent_data_o")
    b.frames.clear()
    b.commits.clear()
    await b.idle(96, rst_ni=1, link_up_i=1, peer_init1_done_i=1, peer_init2_seen_i=1)
    assert b.v("local_init_done_o")
    assert b.frames[:6] == [(p, c, headers[c], data[c]) for p in (0, 1) for c in range(3)]
    assert b.commits == [(p, c) for p, c, _, _ in b.frames]


async def accepted_update(b, headers, data, ready):
    before = len(b.frames)
    sent_h, sent_d = b.v("sent_header_o"), b.v("sent_data_o")
    await b.tick(header_limit_i=pack(headers, 8), data_limit_i=pack(data, 12), tx_ready_i=ready)
    ended = len(b.frames) != before
    assert bool(b.v("sent_valid_o")) == ended, "FC_EOP_COMMIT"
    if ended:
        phase, cls, h, d = b.frames[-1]  # Independent CRC and byte order in decode_fc.
        assert phase == 2 and b.commits[-1] == (phase, cls)
        sent_h = (sent_h & ~(255 << (8 * cls))) | (h << (8 * cls))
        sent_d = (sent_d & ~(4095 << (12 * cls))) | (d << (12 * cls))
    assert (b.v("sent_header_o"), b.v("sent_data_o")) == (sent_h, sent_d), "FC_SNAPSHOT"
    return b.frames[-1] if ended else None


async def interval_after_cpl_eop(b, hold):
    h, d = [3, 5, 7], [13, 15, 19]
    await init_advertiser(b, h, d)
    for _ in range(SERVICE_WINDOW):
        if len(b.current) == 5 and b.current[0] == 0xA0:
            break
        await accepted_update(b, h, d, 1)
    assert len(b.current) == 5 and b.current[0] == 0xA0, "FC_CPL_EOP_MISSING"
    for _ in range(hold):
        assert await accepted_update(b, h, d, 0) is None
        assert b.held is not None and b.held[2], "FC_CPL_EOP_NOT_HELD"
    assert await accepted_update(b, h, d, 1) == (2, 2, h[2], d[2])
    for elapsed in range(1, SERVICE_WINDOW + 1):
        frame = await accepted_update(b, h, d, 1)
        if frame:
            assert frame == (2, 0, h[0], d[0]), "FC_TIMER_FIRST_CLASS"
            return elapsed
    raise AssertionError("FC_TIMER_NO_NEXT_ROUND")


async def check_refresh(dut):
    b = AdvertiserBench(dut)
    h, data = [11, 17, 23], [29, 31, 37]
    await init_advertiser(b, h, data)
    # The peer misses the first new advertisement of each finite class.
    # It must learn the cumulative value again even with no further release.
    for c in range(3):
        h[c] += c + 1
        data[c] += c + 2
    seen = [0, 0, 0]
    for tick in range(2 * SERVICE_WINDOW):
        event = await accepted_update(b, h, data, 1)
        if event:
            _, c, hdr, dat = event
            if (hdr, dat) == (h[c], data[c]):
                seen[c] += 1
    assert min(seen) >= 2, f"FC_REFRESH_DEADLINE missed cumulative updates {seen}"
    dut._log.info("Stable finite-class EOP counts (P,NP,Cpl) = %s", seen)

    # Keep completion credits changing while P and NP remain quiet. Dirty
    # snapshots may coalesce. No class may regress or starve on this ready pattern.
    last_cpl = (h[2], data[2])
    base_h, base_data = last_cpl
    progresses = 0
    for window in range(3):
        served = [0, 0, 0]
        for tick in range(SERVICE_WINDOW):
            if tick % 17 == 0:
                h[2] += 1
                data[2] += 2
            event = await accepted_update(b, h, data, tick % 5 >= 2)
            if event:
                _, c, hdr, dat = event
                served[c] += 1
                if c == 2:
                    assert last_cpl[0] <= hdr <= h[c] and dat == base_data + 2 * (hdr - base_h)
                    progresses += int(hdr > last_cpl[0])
                    last_cpl = (hdr, dat)
                else:
                    assert (hdr, dat) == (h[c], data[c])
        assert min(served), f"FC_REFRESH_DEADLINE window={window} EOPs={served}"
        dut._log.info("Bounded-stall window %d EOP counts = %s", window, served)
    assert progresses >= 20
    for _ in range(SERVICE_WINDOW):
        await accepted_update(b, h, data, 1)
    assert (b.v("sent_header_o"), b.v("sent_data_o")) == (pack(h, 8), pack(data, 12))

    # Interrupt a started frame, then require both real init triplets in a fresh epoch.
    for _ in range(SERVICE_WINDOW):
        await accepted_update(b, h, data, 1)
        if len(b.current) == 2:
            break
    assert len(b.current) == 2
    await init_advertiser(b, [3, 5, 7], [13, 15, 19])

    # All other inputs and all other handshakes match across these two epochs.
    # A timer restarted at the *offered* EOP shortens only the stalled interval.
    ready_gap = await interval_after_cpl_eop(b, 0)
    stalled_gap = await interval_after_cpl_eop(b, 19)
    assert 128 <= ready_gap == stalled_gap, f"FC_TIMER_ACCEPTED_EOP {ready_gap=} {stalled_gap=}"
    dut._log.info("Accepted Cpl EOP to next P EOP, 0/19 stalled clocks: %d/%d",
                  ready_gap, stalled_gap)


class PressureBench(PacketBench):
    def __init__(self, dut):
        super().__init__(dut)
        self.cycle = 0
        self.pressure = False
        self.tx_stalls = 0
        self.apb_stalls = 0
        self.overlap = 0

    async def tick(self, **signals):
        self.cycle += 1
        if self.pressure:
            signals["tx_ready_i"] = self.cycle % 5 >= 2
            signals["pready_i"] = self.cycle % 4 >= 2
        completed = len(self.frames)
        accepted = await super().tick(**signals)
        if self.pressure and len(self.frames) != completed:
            kind, _, frame = self.frames[-1]
            if kind and frame[0] & 0xC0 == 0x80:
                _, cls, hdr, dat = decode_fc(frame)
                # Enumerate the cumulative snapshots justified by real releases
                # at this EOP. Coalescing may pick an earlier snapshot.
                h, d = (2, 4) if cls < 2 else (0, 0)
                allowed = {(h, d)}
                for released_class, units in self.releases:
                    if released_class == cls:
                        h += 1
                        d += units
                        allowed.add((h, d))
                assert (hdr, dat) in allowed, "PACKET_CREDIT_BEFORE_RELEASE"
        if self.pressure:
            self.tx_stalls += int(self.held is not None)
            self.apb_stalls += int(self.v("psel_o") and self.v("penable_o") and not self.v("pready_i"))
            self.overlap += int(bool(accepted) and self.held is not None)
        return accepted


async def check_packets(dut):
    b = PressureBench(dut)
    await b.reset()
    await b.initialize()
    await b.enable()
    b.pressure = True
    start = b.cycle
    frames = len(b.frames)
    writes = []
    reads = [frame_bytes(tlp_bytes(response()), s) for s in (0, 1)]
    releases = [(1, 1), (1, 1)]
    assert b.completions() == reads and b.releases == releases
    sequence = 2
    for group in range(4):
        for i in range(2):
            payload = 0xA0B00000 + sequence
            address = 4 * sequence
            body = frame_bytes(tlp_bytes(request(0x40, BAR + address, [payload])), sequence)
            if group == 1 and i == 0:
                await b.wire(body[:-1] + bytes([body[-1] ^ 1]))
            await b.wire(body)
            writes.append((address, 1, 15, payload))
            releases.append((0, 1))
            if group == 2 and i == 0:
                await b.wire(body)  # Same physical frame, no second write or credit.
            sequence += 1
            await b.tlp(request(4, CID << 16, tag=sequence), sequence)
            reads.append(frame_bytes(tlp_bytes(response(data=0xFFFF, tag=sequence)), len(reads)))
            releases.append((1, 0))
            sequence += 1
        for _ in range(240):
            await b.idle(1)
            if b.bus == writes and b.completions() == reads and b.releases == releases:
                break
        assert b.bus == writes and b.completions() == reads, "PACKET_ORDER_DATA_PROGRESS"
        assert b.releases == releases, "PACKET_CREDIT_OWNERSHIP"
        await b.ack_all()
    assert (b.accepted, b.duplicates, b.rejected, b.dropped) == (sequence, 1, 1, 0)
    assert b.tx_stalls and b.apb_stalls and b.overlap
    headers = (2 + len(writes), 2 + len(reads), 0)
    data = (4 + len(writes), 4 + 2, 0)  # The two BAR configuration writes carried one DW each.
    assert (b.v("rx_header_limit_o"), b.v("rx_data_limit_o")) == (pack(headers, 8), pack(data, 12))
    # Allow aggregation, but require per-class progression and real re-advertisement
    # of every final value during a bounded drain with backpressure still active.
    await b.idle(2 * SERVICE_WINDOW)
    updates = [decode_fc(f) for k, _, f in b.frames[frames:] if k and f[0] & 0xC0 == 0x80]
    for c in range(3):
        values = [(h, d) for _, cls, h, d in updates if cls == c]
        assert values and all(h1 <= h2 and d1 <= d2 for (h1, d1), (h2, d2) in zip(values, values[1:]))
        if c < 2:
            assert len(set(values)) >= 3, "PACKET_CREDIT_PROGRESSION"
        assert values.count((headers[c], data[c])) >= 2, f"PACKET_REFRESH class={c} {values}"
    assert (b.v("fc_sent_header_o"), b.v("fc_sent_data_o")) == (pack(headers, 8), pack(data, 12))
    assert b.v("rx_expected_sequence_o") == sequence and not b.v("rx_recovery_o")
    dut._log.info("Traffic clocks=%d writes=%d tagged reads=%d duplicates=%d rejected=%d "
                  "stalled TX/APB=%d/%d simultaneous ingress and TX stall=%d",
                  b.cycle-start, len(writes), len(reads)-2, b.duplicates, b.rejected,
                  b.tx_stalls, b.apb_stalls, b.overlap)

    # Induce real completer-only recovery and start a clean link epoch.
    await b.tlp(response(data=0x98765432), sequence)
    await b.idle(50)
    assert b.dropped == 1 and b.v("rx_recovery_o") and b.bus == writes and b.releases == releases
    b.pressure = False
    await b.tick(retrain_done_i=1)
    assert not b.v("initialized_o") and not b.v("rx_recovery_o") and not b.v("tx_valid_o")
    b.frames.clear()
    await b.tick(retrain_done_i=0)
    await b.initialize()
    await b.tlp(request(4, CID << 16, tag=91), 0)
    await b.idle(140)
    assert b.completions() == [frame_bytes(tlp_bytes(response(data=0xFFFF, tag=91)), 0)]
    assert (1, 0, expected_dllp(0, 0)) in b.frames
    assert b.releases == releases + [(1, 0)] and b.v("rx_expected_sequence_o") == 1
    assert (b.v("rx_header_limit_o"), b.v("rx_data_limit_o")) == (0x0302, 0x004004)


async def check_bypass(dut):
    b = ReceiveBench(dut)
    await b.reset()
    packets = [frame_bytes(tlp_bytes(request(4, CID << 16, tag=s)), s) for s in (0, 1)]
    controls = [fc_frame(2, 1, n, 4) for n in (17, 18)]
    for packet in packets:
        await b.send(packet)
    await b.send(controls[0], dllp=1)
    assert not b.frames and not b.current and b.v("queued_o") == 2

    async def finish(expected):
        count = len(b.frames)
        for cycle in range(100):
            await b.tick(rx_valid_i=0, out_ready_i=cycle % 5 >= 2)
            if len(b.frames) > count:
                assert b.frames[-1] == expected, "RX_ARB_FRAME_ORDER"
                return
        raise AssertionError("RX_ARB_NO_PROGRESS")

    await finish((1, 0, controls[0]))  # No TLP had a first-byte handshake.
    for _ in range(10):
        await b.tick(rx_valid_i=0, out_ready_i=1)
        if b.current:
            break
    assert bytes(b.current) == packets[0][:1]
    await b.tick(out_ready_i=0)
    await b.send(controls[1], dllp=1)  # Arrives after the TLP SOP and before its EOP.
    assert bytes(b.current) == packets[0][:1]
    await finish((0, 0, packets[0]))
    await b.tick(out_ready_i=0, packet_accepted_i=1)
    await b.tick(packet_accepted_i=0)
    await finish((1, 0, controls[1]))
    await finish((0, 0, packets[1]))
    await b.tick(out_ready_i=0, packet_accepted_i=1)
    await b.tick(packet_accepted_i=0)
    assert b.releases == [(1, 0), (1, 0)] and b.v("queued_o") == 0


@cocotb.test()
async def credit_service(dut):
    if dut._name == "soc_pcie_fc_tx":
        await check_refresh(dut)
    elif dut._name == "soc_pcie_rx_credit":
        await check_bypass(dut)
    else:
        assert dut._name == "soc_pcie_buffered_flow_packets"
        await check_packets(dut)
