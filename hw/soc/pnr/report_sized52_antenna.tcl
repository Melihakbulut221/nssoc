# SPDX-License-Identifier: Apache-2.0
set odb [file normalize $::env(NSSOC_ANTENNA_ODB)]
set report [file normalize $::env(NSSOC_ANTENNA_REPORT)]
set expected b5f1f412709772d99c03b4c9afd55ce37c15e1dbec333a1f909e2e02c3b3f2e6
if {![file isfile $odb] || [lindex [exec sha256sum -- $odb] 0] ne $expected} {
    error "Expected the routed ODB from the sized52 second antenna repair"
}
if {[file exists $report]} {error "Use a fresh report path"}
read_db $odb
set count [check_antennas -verbose -report_file $report]
if {![file isfile $report] || [file size $report] == 0} {error "Missing native antenna report"}
puts "ODB_SHA256 $expected REPORT_SHA256 [lindex [exec sha256sum -- $report] 0] VIOLATING_NETS $count"
if {$count != 0} {error "Native antenna violations remain; detailed report preserved"}
