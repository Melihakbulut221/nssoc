# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# First use NSSOC_DRIVER_STEP=extract, then slow, typical and fast in fresh processes.
# Both arms use the same nominal RC deck, propagated clocks and original SDC.
proc sha {path} {return [lindex [exec sha256sum -- $path] 0]}
set db $::env(NSSOC_ROUTED_INPUT)
set sdc $::env(NSSOC_DRIVER_SDC)
set pdk $::env(NSSOC_DRIVER_PDK)
set dir $::env(NSSOC_DRIVER_REPORTS)
set step $::env(NSSOC_DRIVER_STEP)
set dbhash [sha $db]
if {$dbhash ni {
    066c95c2757e53ee154a528e67c770b9c4de5b0bfb93cd5d58c68cc78299ea24
    cacd7687346c70d8febb24f583fd064c28e7125196a7d50688bf19bc10163772
}} {error "Unknown driver-experiment checkpoint"}
if {[sha $sdc] ne "1f682d5666588e247a342ca2c3232fb5b49510bed07baab4110842107f213951"} {
    error "Original routed SDC required"
}
set rules $pdk/libs.tech/librelane/IHP_rcx_patterns.rules
if {[sha $rules] ne "ffda02d57a6ecb39b02268be9511d89ef072911f17bd2dcd095f3f3cbeb5a905"} {
    error "Original nominal IHP RC deck required"
}
set_thread_count 2
set spef $dir/extracted.spef
set receipt $dir/extracted.sha256
if {$step eq "extract"} {
    if {[file exists $dir]} {error "Choose a new output directory"}
    file mkdir $dir
    read_db $db
    check_placement
    if {![design_is_routed]} {error "Incomplete routing"}
    check_antennas -report_file $dir/antenna.rpt
    define_process_corner -ext_model_index 0 CURRENT_CORNER
    extract_parasitics -ext_model_file $rules -lef_res
    write_spef $spef
    set stream [open $receipt {WRONLY CREAT EXCL}]
    puts $stream [list $dbhash [sha $sdc] [sha $rules] [sha $spef]]
    close $stream
    puts "Finished physical extraction for $dbhash"
    exit
}

set libnames [dict create slow slow_1p08V_125C typical typ_1p20V_25C fast fast_1p32V_m40C]
set suffix [dict get $libnames $step]
set macro_suffix [string map {m40C m55C} $suffix]
set hashes [dict create \
    slow {ed1cff6e4d66d89d200e94c2213b8926a71c451218ca2df9b1157c98460e4b1d 19b234ed4c46cd0a9bde91fea2b916b8b05dae27b0a9a7ca538cb4702a5ba571 f01ed86cfbc2a173abf5dd6994b24660225fde3f626fa01296878909e05942ac} \
    typical {968b0cfdcefc49a88d9a5c48874769eaad9aba3509e1240b5e14a821bb07a3c4 9aefb0cb245b15ced86b10401e71bf2002da31c4e1356b23bf6f4c789bee254f 491d34328c5b4225277ccb72f1c254ba34e1f18eb1664ace80c890376cf83c23} \
    fast {547c5fb3ef0eabe0362de7fb361ff736f6791987996b4b1af39b70deb569a72e 32ad633416cb9f107b57136ea4305290510400fa065eb136e912f9616400f7f9 66fe1b1783f2578c8f5c4a65eaa102b8cc888c8456170503789b9e84c9b0aa01}]
set stream [open $receipt r]
set identities [string trim [read $stream]]
close $stream
if {$identities ne [list $dbhash [sha $sdc] [sha $rules] [sha $spef]]} {
    error "Checkpoint, constraints, RC deck or SPEF changed after extraction"
}
set output $dir/$step.tsv
if {[file exists $output]} {error "Refusing to overwrite an endpoint report"}
set std $pdk/libs.ref/sg13g2_stdcell/lib
set ram $pdk/libs.ref/sg13g2_sram/lib
set libs [list $std/sg13g2_stdcell_$suffix.lib \
    $ram/RM_IHPSG13_1P_2048x64_c2_bm_bist_$macro_suffix.lib \
    $ram/RM_IHPSG13_2P_256x16_c2_bm_bist_$macro_suffix.lib]
foreach lib $libs expected [dict get $hashes $step] {
    if {[sha $lib] ne $expected} {error "Unexpected Liberty file $lib"}
    read_liberty $lib
}
read_db $db
read_sdc $sdc
set_propagated_clock [all_clocks]
read_spef $spef
puts "GLOBAL_MAX [sta::worst_slack -max]"
puts "GLOBAL_MIN [sta::worst_slack -min]"
set endpins [sta::endpoints]
if {[llength $endpins] != 23546} {error "Incomplete timing endpoint set"}
set stream [open $output {WRONLY CREAT EXCL}]
foreach pin $endpins {
    puts $stream "[get_property $pin slack_min]\t[get_property $pin slack_max]\t[get_full_name $pin]"
}
close $stream
report_checks -path_delay max -group_path_count 1 -fields {slew cap fanout} -digits 6
report_checks -path_delay min -group_path_count 1 -fields {slew cap fanout} -digits 6
report_parasitic_annotation
puts "ENDPOINT_COUNT [llength $endpins]"
