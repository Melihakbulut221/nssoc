// SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
// SPDX-License-Identifier: CERN-OHL-W-2.0
`timescale 1ns/1ps
`ifdef SOC_ETH_FIFO_RDREG
`define RDWAIT @(posedge rc);
`else
`define RDWAIT
`endif
module tb_eth_fifo_mbist;
    reg wc=0, rc=0, por=0, wrst=1, rrst=1, run_r=1;
    always #10 wc=~wc;
    always #4 if (run_r) rc=~rc;
    reg wen=0, ren=0;
    reg [10:0] wa=0, ra=0;
    reg [15:0] wd=0;
    integer signature_writes=0, signature_reads=0;
    wire [15:0] rd;
    wire done, failed;
    integer mode=0, fault_bank=0, i, counta=0, countb=0, xa=0, xb=0;
    soc_eth_fifo_sram dut(.wclk_i(wc),.rclk_i(rc),.por_ni(por),
        .wreset_i(wrst),.rreset_i(rrst),.wen_i(wen),.ren_i(ren),
`ifdef SOC_ETH_FIFO_RDREG
        // Registered read port: always load, so a read's word appears
        // one edge later and holds while no read is issued.
        .rnext_i(1'b1),
`endif
        .waddr_i(wa),.raddr_i(ra),.wdata_i(wd),.rdata_o(rd),.done_o(done),.failed_o(failed));
`ifdef NSSOC_TB_SHARED_A7
    reg saw_alias_low=0, saw_alias_high=0;
`endif
    always @(posedge wc) if (por) begin
`ifdef NSSOC_TB_SHARED_A7
        if (mode==11 && dut.areq && !dut.a_test_we && dut.u_a.phase_q==1 &&
            (dut.aa==11'd1024 || dut.aa==11'd1152)) begin
            if (dut.g_bank[4].u_mem.A_ADDR !== 8'h00)
                $fatal(1,"Unexpected physical row at bank 4 address pins");
            if (dut.aa==11'd1024) saw_alias_low=1;
            else saw_alias_high=1;
        end
`endif
        if (dut.areq) counta=counta+1;
        if (dut.axreq) xa=xa+1;
        if (dut.signature_write) begin
            if (dut.addr_a !== 11'(signature_writes) || dut.a_test_data !== 16'(signature_writes))
                $fatal(1,"Incorrect address-signature write %0d",signature_writes);
            signature_writes=signature_writes+1;
        end
        if (dut.am && dut.bm && (!dut.a_functional || !dut.b_functional))
            $fatal(1,"Test port ownership overlaps");
    end
    always @(posedge rc) if (por) begin
        if (dut.breq) countb=countb+1;
        if (dut.bxreq) xb=xb+1;
        if (dut.signature_req) begin
            if (dut.addr_b !== 11'(signature_reads)) $fatal(1,"Incorrect address-signature read %0d",signature_reads);
            signature_reads=signature_reads+1;
        end
    end
    // Inject into physical output bus including an unused FIFO payload bit.
    wire [15:0] corrupt_a = dut.bank_a[dut.sel_a] ^ ((dut.sel_a==3'(fault_bank)) ? 16'h8000 : 0);
    wire [15:0] corrupt_b = dut.bank_b[dut.sel_b] ^ ((dut.sel_b==3'(fault_bank)) ? 16'h8000 : 0);
    initial begin
        if ($value$plusargs("MODE=%d",mode)) begin end
        if ($value$plusargs("BANK=%d",fault_bank)) begin end
        #1; por=1; #1; por=0; #91; por=1;
        if (mode==1) force dut.aq=corrupt_a;
        if (mode==2) begin wait(dut.signature_done); force dut.bq=corrupt_b; end
        if (mode==3) begin
            repeat(100) @(negedge wc);
            por=0; #53; counta=0; countb=0; xa=0; xb=0; signature_writes=0; signature_reads=0; por=1;
        end
        if (mode==4) begin
            run_r=0;
            wait(dut.adone); repeat(30) @(negedge wc);
            if (done || dut.a_functional || dut.b_functional) $fatal(1,"Missing clock released memory");
            run_r=1;
        end
        if (mode==5) begin wait(dut.adone); force dut.bq=corrupt_b; end
        if (mode==6) begin wait(dut.bdone); force dut.aq=corrupt_a; end
        if (mode==7) begin
            repeat(100) @(negedge wc); force dut.u_a.state_q=2'b11;
            @(negedge wc); release dut.u_a.state_q;
        end
        if (mode==8) begin
            wait(dut.signature_done); repeat(5) @(negedge rc); force dut.u_b.state_q=2'b11;
            @(negedge rc); release dut.u_b.state_q;
        end
        wait(done); #1;
`ifdef NSSOC_TB_SHARED_A7
        if (mode==11) begin
            $display("MARCH shared address alias row=%0d phase=%0d background=%0d expected=%04h actual=%04h failed=%b A_failed=%b A_aborted=%b",
                     dut.u_a.fail_addr_o,dut.u_a.fail_phase_o,dut.u_a.fail_background_o,
                     dut.u_a.fail_expected_o,dut.u_a.fail_actual_o,failed,dut.afail,dut.aabort);
            if ({failed,dut.afail,dut.aabort} !== 3'b110 || dut.u_a.fail_addr_o !== 11'd1152 ||
                dut.u_a.fail_phase_o !== 3'd1 || dut.u_a.fail_background_o !== 8'd0 ||
                dut.u_a.fail_expected_o !== 16'h0000 || dut.u_a.fail_actual_o !== 16'hffff ||
                !saw_alias_low || !saw_alias_high || signature_writes!=0 || signature_reads!=0 ||
                countb!=0 || xa!=0 || xb!=0)
                $fatal(1,"Unexpected first shared-address failure");
            wrst=0; rrst=0; wen=1; ren=1;
            repeat(16) begin
                @(negedge wc);
                if ({done,failed,dut.a_functional,dut.b_functional,dut.am,dut.bm} !== 6'b110000)
                    $fatal(1,"Shared-address failure released the memory");
            end
            $display("PASS shared address alias row=1152 isolated=1 t_ns=%.0f",$realtime);
            $finish;
        end
`endif
        if (mode==9) begin
            if (failed !== 1'b1) $fatal(1,"Address-pin fault escaped MBIST");
            if (dut.signature_failed !== 1'b1 || dut.signature_read_addr !== 11'd1025 ||
                dut.u_check_signature.expected !== 16'h0401 ||
                dut.u_check_signature.compare_data !== 16'h0402 ||
                signature_writes!=2048 || signature_reads!=1026 || xb!=2048 || countb!=0)
                $fatal(1,"Unexpected address-pin failure or March phase");
            wrst=0; rrst=0; wen=1; ren=1;
            repeat(16) begin
                @(negedge wc);
                if ({done,failed,dut.a_functional,dut.b_functional,dut.am,dut.bm} !== 6'b110000)
                    $fatal(1,"Address-pin failure released the memory");
            end
            $display("PASS address fault row=%0d expected=%04h actual=%04h t_ns=%.0f",
                     dut.signature_read_addr,dut.u_check_signature.expected,
                     dut.u_check_signature.compare_data,$realtime);
            $finish;
        end
        if (mode==1 || mode==2 || mode==5 || mode==6 || mode==7 || mode==8) begin
            if (!failed) $fatal(1,"Fault escaped");
            wrst=0; rrst=0; wen=1; ren=1;
            repeat(10) @(negedge wc);
            if (dut.am || dut.bm) $fatal(1,"Failed memory released functional ports");
            $display("PASS detected mode=%0d bank=%0d",mode,fault_bank);
            $finish;
        end else begin
            if (signature_writes!=2048 || signature_reads!=2048)
                $fatal(1,"Address-signature coverage fail writes=%0d reads=%0d",signature_writes,signature_reads);
            if (failed || counta!=122880 || countb!=122880 || xa!=2048 || xb!=2048)
                $fatal(1,"Coverage fail a=%0d b=%0d xa=%0d xb=%0d",counta,countb,xa,xb);
            repeat(5) @(negedge wc);
            wrst=0; rrst=0;
`ifdef SOC_ETH_FIFO_WRREG
            // Port B's owner select is registered (docs/combined-timing.md
            // section 16): the first functional read is one read edge later.
            @(posedge rc);
`endif
            for(i=0;i<2048;i=i+1) begin
                @(negedge rc); ren=1; ra=11'(i);
                @(posedge rc); `RDWAIT #1; if(rd!==0) $fatal(1,"Nonzero initial row %0d",i);
            end
            @(negedge rc); ren=0;
            for(i=0;i<2048;i=i+1) begin
                @(negedge wc); wen=1; wa=11'(i); wd=16'(i)^16'ha5c3;
            end
            @(negedge wc); wen=0;
            for(i=0;i<2048;i=i+1) begin
                @(negedge rc); ren=1; ra=11'(i);
                @(posedge rc); `RDWAIT #1;
                if(rd!==(16'(i)^16'ha5c3)) $fatal(1,"Cross-port data mismatch row %0d got %h",i,rd);
            end
            @(negedge rc); ren=0; ra=171;
            repeat(5) @(negedge rc);
            if(rd!==(16'd2047^16'ha5c3)) $fatal(1,"Read output changed without read enable");
            wrst=1; rrst=1;
            repeat(10) @(negedge wc);
            if(!done || failed || counta!=122880 || countb!=122880) $fatal(1,"Functional reset reran test");
            $display("PASS complete mode=%0d accesses=%0d",mode,counta+countb+xa+xb+signature_writes+signature_reads);
            $finish;
        end
    end
    initial begin #12000000; $fatal(1,"MBIST timeout"); end
endmodule
