// SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
// SPDX-License-Identifier: CERN-OHL-W-2.0

// Falsification only. A one-byte TLP is accepted after reset. Both receivers
// see the same input pins; the proof places no constraints on internal state.
module rx_drop_prefix (
    input wire clk_i, rst_ni, beat,
    output wire gold_drop, gate_drop, mismatch
);
    wire link_up_i = rst_ni;
    wire initialized_i = 1'b1, training_i = 1'b0;
    wire [7:0] rx_data_i = 8'h00;
    wire rx_valid_i = beat, rx_sop_i = beat, rx_eop_i = beat;
    wire rx_error_i = 1'b0, rx_dllp_i = 1'b0, out_ready_i = 1'b1;
    wire packet_accepted_i = 1'b0, packet_rejected_i = 1'b0, packet_duplicate_i = 1'b0;

    // Unobserved outputs are open at this wrapper only. List shared inputs
    // explicitly so each implementation retains its complete feedback logic.
`define RX_INPUTS .clk_i(clk_i), .rst_ni(rst_ni), .link_up_i(link_up_i), \
    .initialized_i(initialized_i), .training_i(training_i), .rx_data_i(rx_data_i), \
    .rx_valid_i(rx_valid_i), .rx_sop_i(rx_sop_i), .rx_eop_i(rx_eop_i), \
    .rx_error_i(rx_error_i), .rx_dllp_i(rx_dllp_i), .out_ready_i(out_ready_i), \
    .packet_accepted_i(packet_accepted_i), .packet_rejected_i(packet_rejected_i), \
    .packet_duplicate_i(packet_duplicate_i)
    gold reference (`RX_INPUTS, .dropped_o(gold_drop));
    gate candidate (`RX_INPUTS, .dropped_o(gate_drop));
`undef RX_INPUTS

    assign mismatch = gold_drop ^ gate_drop;
endmodule
