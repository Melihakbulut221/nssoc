`timescale 1ns/1ps
module replay_ack_witness;
    parameter DEPTH=4, MAX_BYTES=38, TIMEOUT_CYCLES=1024;
    reg clk=0, rst_n=0, link=0, ack=0;
    wire ready, tx;
    soc_pcie_replay_tx #(.DEPTH(DEPTH),.MAX_BYTES(MAX_BYTES),.TIMEOUT_CYCLES(TIMEOUT_CYCLES)) u (
        .clk_i(clk),.rst_ni(rst_n),.link_up_i(link),.training_i(1'b0),.retrain_done_i(1'b0),
        .in_data_i(8'b0),.in_sop_i(1'b0),.in_eop_i(1'b0),.in_valid_i(1'b0),
        .ack_valid_i(ack),.ack_nak_i(1'b0),.ack_sequence_i(12'hfff),.ack_ready_o(ready),
        .reserve_ready_i(1'b1),.tx_ready_i(1'b1),.tx_valid_o(tx));
    initial begin
        #2 clk=1; #1 $display("ACK reset %b %b", ready, tx);
        #2 clk=0; #1 rst_n=1; link=1; #1 $display("ACK idle %b %b",ready,tx);
        #1 ack=1; #1 $display("ACK offered %b %b",ready,tx);
        #2 clk=1; #1 $display("ACK next %b %b",ready,tx);
        $finish;
    end
endmodule
