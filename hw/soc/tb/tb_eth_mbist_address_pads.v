// SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
// SPDX-License-Identifier: CERN-OHL-W-2.0
`timescale 1ns/1ps
module tb_eth_address_pads;
    reg clk=0, eth=0, por=0, tclk=0, req=0;
    always #10 clk=~clk;
    always #4 eth=~eth;
    always #7 tclk=~tclk;
    wire clk_pin=clk, eth_pin=eth, rst_pin=por, tc=tclk, rq=req;
    supply1 hi;
    supply0 lo;
    wire ready, data;
    reg [191:0] frame;
    integer i;
`ifndef NEGATIVE_PINS
    reg clean_failed=0;
    always @(negedge clk) if (por && chip.u_core.mbist_failed_o === 1'b1) clean_failed=1;
`endif
    nssoc_chip chip(.VDD(hi),.VSS(lo),.IOVDD(hi),.IOVSS(lo),
        .pad_clk_i(clk_pin),.pad_rst_ni(rst_pin),
        .pad_eth_tx_clk_i(eth_pin),.pad_eth_rx_clk_i(eth_pin),
        .pad_test_clk(tc),.pad_test_req(rq),.pad_test_ready(ready),.pad_test_data(data),
        .pad_wdog_dis_i(hi),.pad_uart_rx_i(hi),.pad_eth_rx_dv_i(lo),.pad_eth_rx_er_i(lo));
`ifdef RX_PINS
`define TARGET_FIFO chip.u_core.u_eth.u_mac.rx_fifo.fifo_inst.u_sram
    localparam integer FIFO_INDEX=1;
`else
`define TARGET_FIFO chip.u_core.u_eth.u_mac.tx_fifo.fifo_inst.u_sram
    localparam integer FIFO_INDEX=0;
`endif
    defparam chip.u_core.MEM_RDREG=1, chip.u_core.REQ_REG=1, chip.u_core.WAKE_GNT=1;
`ifdef NEGATIVE_PINS
    defparam `TARGET_FIFO.PIN_TARGET=1;
`endif
    initial begin
        #1; por=1; #1; por=0; #91; por=1;
`ifdef NEGATIVE_PINS
        wait (chip.u_core.eth_mbist_failed_o === (2'b01 << FIFO_INDEX));
        if (chip.u_core.mbist_pass !== 1'b0 ||
            `TARGET_FIFO.a_functional !== 1'b0 ||
            `TARGET_FIFO.b_functional !== 1'b0)
            $fatal(1,"Fault released functional ownership");
`else
        wait (chip.u_core.mbist_done_o === 1'b1);
        $display("MBIST done changed t_ns=%.0f done=%b failed=%b pass=%b",
                 $realtime,chip.u_core.mbist_done_o,chip.u_core.mbist_failed_o,chip.u_core.mbist_pass);
        @(negedge clk);
        if (clean_failed || chip.u_core.mbist_done_o !== 1'b1 || chip.u_core.mbist_failed_o !== 1'b0 ||
            chip.u_core.mbist_pass !== 1'b1)
            $fatal(1,"Clean MBIST failed done=%b pass=%b main_fail=%b eth_fail=%b",
                   chip.u_core.mbist_done_o,chip.u_core.mbist_pass,
                   chip.u_core.ram_mbist_failed,chip.u_core.eth_mbist_failed_o);
`endif
        @(negedge tclk); req=1;
        wait (ready === 1'b0); wait (ready === 1'b1);
        for (i=0; i<192; i=i+1) begin @(negedge tclk); frame[i]=data; end
        if (frame[191:160] !== 32'h4d420001) $fatal(1,"Bad status frame tag %h",frame);
`ifdef NEGATIVE_PINS
        if (frame[6:5] !== (2'b01 << FIFO_INDEX) || frame[2] !== 1'b1 || frame[3+FIFO_INDEX] !== 1'b1)
            $fatal(1,"Address failure not visible at serial test pads %h",frame);
        if (FIFO_INDEX==0) $display("PASS pad TX address fault t_ns=%.0f frame=%048h",$realtime,frame);
        else $display("PASS pad RX address fault t_ns=%.0f frame=%048h",$realtime,frame);
`else
        if (frame[6:1] !== 6'b001101) $fatal(1,"Bad clean MBIST status %h",frame);
        $display("PASS pad clean t_ns=%.0f frame=%048h",$realtime,frame);
`endif
        $finish;
    end
    initial begin #90000000; $fatal(1,"Timeout waiting for external production status"); end
endmodule
`undef TARGET_FIFO
