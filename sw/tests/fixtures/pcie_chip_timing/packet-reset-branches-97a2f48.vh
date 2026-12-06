// SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
// SPDX-License-Identifier: CERN-OHL-W-2.0

`ifdef SOC_PCIE_ASYNC
  wire packet_clk=pcie_clk_i;
  (* ASYNC_REG="TRUE" *) reg [1:0] packet_reset_release;
  always @(posedge pcie_clk_i or negedge rst_sys_n)
    if(!rst_sys_n) packet_reset_release<=0;
    else packet_reset_release<={packet_reset_release[0],1'b1};
  // The local release flop also clears with a stopped packet clock.
  // Avoid feeding the raw CPU reset into packet-domain data/output cones.
  wire packet_rst_n=packet_reset_release[1];
  // Link reset must invalidate both mailbox halves. CPU and Ethernet reset
  // are deliberately unaffected. A write already accepted by APB remains.
  soc_pcie_apb_cdc u_pcie_cdc (
    .source_clk_i(pcie_clk_i),.destination_clk_i(clk_i),
    .reset_ni(rst_sys_n && pcie_link_up_i && !pcie_retrain_done_i),
    .s_psel_i(packet_psel),.s_penable_i(packet_penable),.s_pwrite_i(packet_pwrite),
    .s_paddr_i(packet_paddr),.s_pwdata_i(packet_pwdata),.s_pstrb_i(packet_pstrb),
    .s_pready_o(packet_pready),.s_pslverr_o(packet_pslverr),.s_prdata_o(packet_prdata),
    .m_psel_o(ep_psel),.m_penable_o(ep_penable),.m_pwrite_o(ep_pwrite),
    .m_paddr_o(ep_paddr),.m_pwdata_o(ep_pwdata),.m_pstrb_o(ep_pstrb),
    .m_pready_i(ep_bad_strobe || ep_pready),
    .m_pslverr_i(ep_bad_strobe || ep_pslverr),.m_prdata_i(ep_prdata));
`else
  wire packet_clk=clk_i;
  wire packet_rst_n=rst_sys_n;
  assign ep_psel=packet_psel,ep_penable=packet_penable,ep_pwrite=packet_pwrite;
  assign ep_paddr=packet_paddr,ep_pwdata=packet_pwdata,ep_pstrb=packet_pstrb;
  assign packet_pready=ep_bad_strobe || ep_pready;
  assign packet_pslverr=ep_bad_strobe || ep_pslverr;
  assign packet_prdata=ep_prdata;
`endif
