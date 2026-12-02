# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# Sourced by LibreLane's read_current_odb on the archived packet-SoC experiment.
set tech_dir [file join $::env(PDK_ROOT) $::env(PDK) libs.tech librelane]
foreach {file sha} {
    config.tcl 67e9b04ace5f9ff5684fb53a13739d3752f7815341b4f74a2ad826dc2c965267
    sg13g2_stdcell/config.tcl 2b11bf92b39ef838faa4bb322c95d137d7782bb64d27a34df58cf612fdeb066c
    sg13g2_stdcell/pnr_exclude.cells daa0ff683947cd49e0a59c832571bfb6d75759544956f4b962bf4630fab28789
} {
    if {[lindex [exec sha256sum -- [file join $tech_dir $file]] 0] ne $sha} {error "unexpected IHP input: $file"}
}
source [file join $tech_dir config.tcl]
source [file join $tech_dir sg13g2_stdcell config.tcl]
# Translate the legacy PDK pair to LibreLane 3's qualified driving-cell value.
set ::env(SYNTH_DRIVING_CELL) "$::env(SYNTH_DRIVING_CELL)/$::env(SYNTH_DRIVING_CELL_PIN)"
unset ::env(SYNTH_DRIVING_CELL_PIN)
set stream [open [file join $tech_dir sg13g2_stdcell pnr_exclude.cells] r]
set ::env(_PNR_EXCLUDED_CELLS) [regexp -all -inline {\S+} [read $stream]]
close $stream
set layer_idx 0
set via_idx 0
foreach corner $::env(STA_CORNERS) {
    foreach {layer rc} [dict get $::env(LAYERS_RC) *] {
        set ::env(_LAYER_RC_$layer_idx) [list $corner $layer [dict get $rc res] [dict get $rc cap]]
        incr layer_idx
    }
    foreach {via rc} [dict get $::env(VIAS_R) *] {
        set ::env(_VIA_R_$via_idx) [list $corner $via [dict get $rc res]]
        incr via_idx
    }
}
foreach {key value} {
    SET_RC_VERBOSE 0 OPENLANE_SDC_IDEAL_CLOCKS 1
    SIGNAL_WIRE_RC_LAYERS Metal3 CLOCK_WIRE_RC_LAYERS Metal4
    CTS_APPLY_NDR half CTS_SINK_CLUSTERING_ENABLE 1 CTS_CLK_MAX_WIRE_LENGTH 0
    CTS_DISABLE_POST_PROCESSING 0 CTS_DISTANCE_BETWEEN_BUFFERS 0
    PL_MAX_DISPLACEMENT_X 500 PL_MAX_DISPLACEMENT_Y 100 PL_OPTIMIZE_MIRRORING 1
    PDN_CONNECT_MACROS_TO_GRID 1 PDN_ENABLE_GLOBAL_CONNECTIONS 1 DESIGN_NAME soc_top
} {set ::env($key) $value}
