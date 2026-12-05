// SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
// SPDX-License-Identifier: CERN-OHL-W-2.0
// Count clock edges following raw reset independently of the RTL shift registers.
module soc_pcie_packet_reset (
  input wire clk_i, pcie_clk_i, rst_raw_n,
  output wire system_released, packet_leaf_n, packet_rst_n,
  output wire [1:0] release_state
);
  reg [1:0] system_edges;
  reg [1:0] packet_edges;

  always @(posedge clk_i or negedge rst_raw_n)
    if (!rst_raw_n) system_edges <= 0;
    else if (system_edges < 3) system_edges <= system_edges + 1'b1;

  assign system_released = system_edges[1];
  assign packet_leaf_n = &system_edges;

  always @(posedge pcie_clk_i or negedge packet_leaf_n)
    if (!packet_leaf_n) packet_edges <= 0;
    else if (packet_edges < 2) packet_edges <= packet_edges + 1'b1;

  assign release_state = {packet_edges >= 2, packet_edges != 0};
  assign packet_rst_n = packet_edges >= 2;
endmodule
