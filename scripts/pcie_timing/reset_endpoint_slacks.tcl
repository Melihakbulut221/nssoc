# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# One OpenSTA process per PVT corner. Vertex slack includes setup, hold,
# recovery and removal. Preserve unconstrained entries in the census.
source [file join [file dirname [info script]] ../../hw/soc/pnr/timing_hold_reproducibility.tcl]
proc nssoc_reset_endpoint_slacks {path} {
    nssoc_hold_assert_units [sta::unit_scale time]
    set expected [sta::endpoint_path_count]
    set counts [dict create min 0 max 0]
    set native_counts [dict create min 0 max 0]
    set names {}
    set stream [open $path {WRONLY CREAT EXCL}]
    try {
        puts $stream "endpoint\tmin_seconds\tmax_seconds"
        foreach pin [sta::endpoints] {
            set name [nssoc_hold_field [get_property $pin full_name]]
            set vertices [$pin vertices]
            if {[llength $vertices] != 1 || [[lindex $vertices 0] is_bidirect_driver]} {
                error "ambiguous endpoint vertex at $name"
            }
            lappend names $name
            set fields [list $name]
            foreach delay {min max} {
                set value [nssoc_hold_slack [[lindex $vertices 0] slack $delay]]
                if {$value ne "UNCONSTRAINED" && $value < 0} {
                    dict incr counts $delay
                    # Sta::endpointViolationCount uses delayLess(slack, 0).
                    # Keep every strictly negative value in the TSV and name every difference.
                    if {[sta::fuzzy_equal $value 0.0]} {
                        puts "ENDPOINT_NATIVE_ZERO\t$delay\t$name"
                    } else {
                        dict incr native_counts $delay
                    }
                }
                lappend fields $value
            }
            puts $stream [join $fields "\t"]
        }
        foreach delay {min max} {
            nssoc_hold_assert_coverage $expected $names [dict get $native_counts $delay] [sta::endpoint_violation_count $delay]
        }
    } finally {close $stream}
    puts "ENDPOINT_CENSUS $expected $counts"
}
