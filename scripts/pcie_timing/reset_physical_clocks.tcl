# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# The PCIe packet top forwards its TX clock directly to an output port.
# Keep both SDC clocks and tell TritonCTS which physical nets to synthesize.
proc nssoc_packet_clock_nets {} {
    set block [ord::get_db_block]
    set tx [$block findNet eth_tx_clk_i]
    foreach port {eth_tx_clk_i eth_gtx_clk_o} {
        set term [$block findBTerm $port]
        if {$term eq "NULL" || [$term getNet] ne $tx} {error "forwarded clock net changed: $port"}
    }
    set clocks {}
    foreach clock [all_clocks] {lappend clocks [get_property $clock name]}
    if {[lsort $clocks] ne {clk_i eth_gtx eth_rx_clk_i eth_tx_clk_i pcie_clk_i}} {error "clock inventory changed"}
    set roots {}
    foreach net [sta::find_all_clk_nets] {lappend roots [$net getName]}
    set roots [lsort $roots]
    if {$roots ne {clk_bus clk_i clk_npu eth_rx_clk_i eth_tx_clk_i pcie_clk_i u_ibex.clk}} {
        error "incomplete or unexpected physical clock nets: $roots"
    }
    set pin_counts {}
    foreach pin [all_registers -clock_pins] {
        set net [get_nets -of_objects $pin]
        if {[llength $net] != 1} {error "unbound register clock pin: [get_full_name $pin]"}
        dict incr pin_counts [get_full_name $net]
    }
    if {[lsort [dict keys $pin_counts]] ne $roots} {error "register clock roots changed"}
    puts "NSSOC_PHYSICAL_CLOCKS $roots"
    puts "NSSOC_INPUT_CLOCK_PINS $pin_counts"
    return $roots
}

set source_path $::env(SCRIPTS_DIR)/openroad/cts.tcl
if {[lindex [exec sha256sum -- $source_path] 0] ne "436f4f89f290f14cc2c982907af79a8a79f9f56b64e9bfe83ff63636ce6608d5"} {
    error "unrecognized LibreLane 3.0.5 CTS recipe"
}
set stream [open $source_path r]
set recipe [read $stream]
close $stream
set invocation {log_cmd clock_tree_synthesis {*}$arg_list}
set start [string first $invocation $recipe]
if {$start < 0 || $start != [string last $invocation $recipe]} {error "ambiguous CTS invocation"}
set recipe [string replace $recipe $start [expr {$start+[string length $invocation]-1}] \
                {log_cmd clock_tree_synthesis {*}$arg_list -clk_nets [nssoc_packet_clock_nets]}]
eval $recipe
