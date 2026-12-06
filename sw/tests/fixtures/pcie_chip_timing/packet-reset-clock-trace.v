// SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
// SPDX-License-Identifier: CERN-OHL-W-2.0
`timescale 1ns/1ps
module edge_test;
  reg cpu = 0, packet = 0, raw = 1;
  wire sys, leaf, released, ref_sys, ref_leaf, ref_released, legacy_released;
  wire [1:0] stages, ref_stages, old_stages;
  gate actual(cpu, packet, raw, sys, leaf, released, stages);
  gold counter(cpu, packet, raw, ref_sys, ref_leaf, ref_released, ref_stages);
  legacy old(packet, sys, legacy_released, old_stages);
  task tick_cpu;
    begin #1 cpu=1; #1 cpu=0; #1; end
  endtask
  task tick_packet;
    begin #1 packet=1; #1 packet=0; #1; end
  endtask
  task expect_pins(input expected_sys, expected_leaf, input [1:0] expected_stages, input expected_old);
    begin
      if ({sys,leaf,released,stages} !== {expected_sys,expected_leaf,expected_stages[1],expected_stages})
        $fatal(1, "live output at %t", $time);
      if ({ref_sys,ref_leaf,ref_released,ref_stages} !== {sys,leaf,released,stages})
        $fatal(1, "counter spec at %t", $time);
      if (legacy_released !== expected_old)
        $fatal(1, "archived output at %t", $time);
      $display("RESET_PINS ns=%0d sys=%b leaf=%b stages=%b packet_rst_n=%b legacy=%b",$time,sys,leaf,stages,released,legacy_released);
    end
  endtask
  initial begin
    #1 raw=0; #1; expect_pins(0,0,0,0);
    #1 raw=1; #1; expect_pins(0,0,0,0);
    tick_cpu; expect_pins(0,0,0,0);
    tick_cpu; expect_pins(1,0,0,0);
    tick_packet; expect_pins(1,0,0,0);
    tick_packet; expect_pins(1,0,0,1);
    tick_cpu; expect_pins(1,1,0,1);
    tick_packet; expect_pins(1,1,1,1);
    tick_packet; expect_pins(1,1,3,1);
    #2 raw=0; #1; expect_pins(0,0,0,0);
    $display("RESET_DIRECTED_PASS"); $finish;
  end
endmodule
