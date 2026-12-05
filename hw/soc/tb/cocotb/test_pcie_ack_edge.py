# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Align the first decoded ACK for an original with the original's external EOP."""
import cocotb
from cocotb.utils import get_sim_time
from pcie_rx_flow_common import CID, expected_dllp, request
from test_pcie_ack_service import ReplayBench, completion


@cocotb.test()
async def ack_at_delivery_frontier(dut):
    for lag in (0, 1):
        b = ReplayBench(dut)
        start_ns = int(get_sim_time(unit="ns"))
        await b.reset()
        await b.initialize()
        await b.tlp(request(4, CID << 16, tag=0), 0)
        await b.until(lambda: len(b.partial) == len(completion(0)) - 1 and not b.kind)
        await b.idle(1, tx_ready_i=0)
        assert b.held is not None and b.held[2:] == (1, 0, 0)
        await b.wire(expected_dllp(0, 0), dllp=1)

        # Releasing the TLP at the decoder's input EOP puts ACK valid one
        # edge later. Releasing it at decoded valid makes the two coincide.
        rx = dut.flow.packets.receiver
        for _ in range(60):
            final_input = (int(rx.rx_valid_i.value) and int(rx.rx_ready_o.value)
                           and int(rx.rx_eop_i.value))
            if (lag == 1 and final_input) or (lag == 0 and int(rx.ack_valid_o.value)):
                break
            await b.idle(1, tx_ready_i=0)
        else:
            raise AssertionError("ACK_ALIGNMENT_TIMEOUT")
        assert not b.acks and not b.ends and b.offered is None
        await b.idle(6, tx_ready_i=1)
        (eop, replay), = b.ends
        (first, nak, seq, taken), = b.acks
        assert not replay and (nak, seq, first - eop, taken - first) == (0, 0, lag, 1)
        assert b.completions() == [completion(0)] and len(b.grants) == 1
        state = (b.v("acknowledged_sequence_o"), b.v("buffered_o"), b.v("outstanding_o"), b.errors)
        dut._log.info("ACK frontier lag=%d EOP/offer/accept (ns)=%s state=%s", lag,
                      [start_ns + edge * 10 - 5 for edge in (eop, first, taken)], state)
        if lag == 0:
            assert state == (0xfff, 1, 1, 1), "ACK_SAME_EDGE_FUTURE"
            await b.ack(0)
            await b.idle(4)
            assert len(b.acks) == 2 and b.errors == 1
        else:
            assert state == (0, 0, 0, 0), "ACK_NEXT_EDGE_RETIRES"
        assert (b.v("acknowledged_sequence_o"), b.v("buffered_o"), b.v("outstanding_o")) == (0, 0, 0)
        assert b.timeouts == 0 and b.completions() == [completion(0)]
