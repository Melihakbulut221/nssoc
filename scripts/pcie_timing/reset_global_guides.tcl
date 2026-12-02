# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# Run in an output directory from placed_reset_experiment.py. The environment
# selects control, tree or second, the installed PDK/LibreLane scripts and corrected STA.
proc reset_guide_hash {path expected} {
    if {[lindex [exec sha256sum -- $path] 0] ne $expected} {error "unexpected input bytes: $path"}
}
if {[catch {
    set layout $::env(NSSOC_RESET_LAYOUT)
    set checkpoints [dict create control 836b907917d23e51965cc80d2f54ec183d87a06fd7875ee4295d94b8a7208f4d \
        tree 6f44b0eaae8a35ce1373b0544ced2c113e2693730b18746ed7d16b4cef4026d5 \
        second bde0d98c89440fd79f22f4019442df5d0bfcc5960397a868e02ddc3b822386a1]
    reset_guide_hash $layout.odb [dict get $checkpoints $layout]
    reset_guide_hash prepared/physical.sdc c8a87f538c19e248519bd07ae4821b4a23b0b3a5039c5ecee5c414554b8e0dfb
    set ::env(_TCL_ENV_IN) $::env(PDK_ROOT)/$::env(PDK)/libs.tech/librelane/config.tcl
    reset_guide_hash $::env(_TCL_ENV_IN) 67e9b04ace5f9ff5684fb53a13739d3752f7815341b4f74a2ad826dc2c965267
    set out guides-$layout
    if {[file exists $out]} {error "guide output already exists: $out"}
    file mkdir $out
    set ::env(STEP_DIR) [file normalize $out]
    source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
    set ::env(GRT_LAYER_ADJUSTMENTS) [split $::env(GRT_LAYER_ADJUSTMENTS) ,]
    set ::env(GRT_ADJUSTMENT) 0.2
    set ::env(GRT_MACRO_EXTENSION) 0
    set ::env(GRT_OVERFLOW_ITERS) 50
    set ::env(GRT_ALLOW_CONGESTION) 0
    source typical-libs.tcl
    read_db $layout.odb
    set ::tech [ord::get_db_tech]
    set ::env(OPENLANE_SDC_IDEAL_CLOCKS) 1
    source prepared/physical.sdc
    source $::env(SCRIPTS_DIR)/openroad/common/grt.tcl
    write_db $out/global.odb
    foreach {layer rc} [dict get $::env(LAYERS_RC) "*"] {
        set_layer_rc -layer $layer -resistance [dict get $rc res] -capacitance [dict get $rc cap]
    }
    foreach {via rc} [dict get $::env(VIAS_R) "*"] {
        set_layer_rc -via $via -resistance [dict get $rc res]
    }
    estimate_parasitics -global_routing -spef_file $out/global.spef
    foreach corner {slow typical fast} {
        set tag $layout-$corner
        set input [open $tag.tcl r]
        set script [read $input]
        close $input
        set read_placement "read_spef {$layout.spef}"
        if {[string first "$read_placement\n" $script] < 0} {set read_placement "read_spef $layout.spef"}
        foreach {old new} [list $read_placement "read_spef $out/global.spef" \
                                "write_sdc $tag.sdc" "write_sdc $out/$tag.sdc"] {
            set at [string first "$old\n" $script]
            if {$at < 0 || $at != [string last "$old\n" $script]} {error "stage command changed: $old"}
            set script [string replace $script $at [expr {$at+[string length $old]-1}] $new]
        }
        set destination [open $out/$tag.tcl {WRONLY CREAT EXCL}]
        puts -nonewline $destination $script
        close $destination
        exec $::env(NSSOC_STA) -no_init -exit $out/$tag.tcl > $out/$tag.log 2>@1
        set input [open $out/$tag.log r]
        set report [read $input]
        close $input
        if {![regexp -line {^NSSOC_COMPLETE$} $report] ||
            [regexp -line {^Error:} $report] ||
            [regexp -all -line {^Warning:} $report] != 1 ||
            [string first "Warning: There is 1 unconstrained endpoint.\n  \$auto\$ff.cc:337:slice\$1183685/D\n" $report] < 0} {
            error "incomplete standalone STA: $tag"
        }
    }
    puts NSSOC_GUIDE_MEASUREMENTS_COMPLETE
} why]} {puts stderr "NSSOC_GUIDE_ERROR $why"; exit 1}
exit
