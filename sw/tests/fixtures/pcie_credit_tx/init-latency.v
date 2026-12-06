// SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
// SPDX-License-Identifier: CERN-OHL-W-2.0
`timescale 1ns/1ps
`default_nettype none
module credit_init_witness;
    reg clk = 0, rst_n = 0, link_up = 0, valid = 0;
    integer edge_num = 0;
    wire [23:0] headers;
    wire [35:0] data;

    soc_pcie_credit_tx u_credit (
        .clk_i(clk), .rst_ni(rst_n), .link_up_i(link_up),
        .local_init_done_i(1'b0), .rx_tlp_seen_i(1'b0),
        .fc_valid_i(valid), .fc_phase_i(2'd0), .fc_class_i(2'd0),
        .fc_header_i(8'd4), .fc_data_i(12'd8),
        .reserve_valid_i(1'b0), .reserve_replay_i(1'b0),
        .reserve_class_i(2'd0), .reserve_payload_dw_i(11'd0),
        .header_limit_o(headers), .data_limit_o(data)
    );

    task sample;
        begin
            #3 clk = 1;
            #1 $display("CREDIT %0d %0d %0d", edge_num, headers, data);
            #2 clk = 0;
            #3 edge_num = edge_num + 1;
        end
    endtask

    initial begin
        sample;
        rst_n = 1;
        link_up = 1;
        valid = 1;
        sample;
        valid = 0;
        repeat (3) sample;
        $finish;
    end
endmodule
`default_nettype wire
