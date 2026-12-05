# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# Standalone OpenROAD experiment on the PCIe-enabled October 9 routed checkpoint.
# NSSOC_ROUTED_INPUT is the unmodified source ODB. NSSOC_ROUTED_OUTPUT must be new.
set source_db $::env(NSSOC_ROUTED_INPUT)
set output_db $::env(NSSOC_ROUTED_OUTPUT)
if {[file exists $output_db]} {error "Refusing to overwrite the checkpoint"}
set expected 066c95c2757e53ee154a528e67c770b9c4de5b0bfb93cd5d58c68cc78299ea24
if {[lindex [exec sha256sum -- $source_db] 0] ne $expected} {error "Wrong source ODB digest"}

proc terminal_map {instance} {
    set result {}
    foreach pin [$instance getITerms] {
        set net [$pin getNet]
        if {$net eq "NULL"} {error "Open terminal on [$instance getName]"}
        lappend result [list [[$pin getMTerm] getName] [$net getName] [$pin isSpecial]]
    }
    return [lsort $result]
}

# Operate on a detached database. The loaded STA network has no Liberty
# timing models for physical-only filler masters.
set db [odb::dbDatabase_create]
odb::read_db $db $source_db
set block [[$db getChip] getBlock]
foreach {name old new x new_x y orient} {
    {$abc$1676511$auto$blifparse.cc:397:parse_blif$1677552} sg13g2_nor2_1 sg13g2_nor2_2 2565120 2564640 1379700 MX
    FILLER_353_5223 sg13g2_decap_8 sg13g2_decap_4 2567040 2567520 1379700 MX
    FILLER_353_5218 sg13g2_fill_1 sg13g2_fill_2 2564640 2569440 1379700 MX
    {$abc$1676511$auto$blifparse.cc:397:parse_blif$1679263} sg13g2_inv_1 sg13g2_inv_2 2649600 2649120 1735020 R180
    FILLER_447_5388 sg13g2_decap_8 sg13g2_decap_4 2646240 2646240 1735020 MX
} {
    set inst [$block findInst $name]
    if {$inst eq "NULL"} {error "Missing source instance $name"}
    set bounds [$inst getBBox]
    if {[[$inst getMaster] getName] ne $old || [$bounds xMin] != $x ||
        [$bounds yMin] != $y || [$inst getOrient] ne $orient} {
        error "Unexpected source master or placement for $name"
    }
    set old_pins [terminal_map $inst]
    if {![$inst swapMaster [$db findMaster $new]]} {error "Master exchange failed for $name"}
    $inst setLocation $new_x $y
    set bounds [$inst getBBox]
    if {[$bounds xMin] != $new_x || [$bounds yMin] != $y ||
        [$inst getOrient] ne $orient || [terminal_map $inst] ne $old_pins} {
        error "Placement or terminal discrepancy after moving $name"
    }
}
set filler [odb::dbInst_create $block [$db findMaster sg13g2_fill_2] NSSOC_FILL_INV_ECO]
$filler setSourceType DIST
$filler setOrient MX
$filler setLocation 2648160 1735020
$filler setPlacementStatus PLACED
foreach {name rail} {VDD VPWR VSS VGND} {
    set pin [$filler findITerm $name]
    $pin connect [$block findNet $rail]
    $pin setSpecial
}
if {[terminal_map $filler] ne {{VDD VPWR 1} {VSS VGND 1}}} {error "Unexpected added power terminals"}
odb::write_db $db $output_db
puts "Wrote the two-driver candidate to $output_db"
