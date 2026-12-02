# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# Keep the original post-CTS routing guides outside the synchronized POR tree.
namespace eval nssoc_reset {}

proc nssoc_reset::guide_record {guide} {
    set box [$guide getBox]
    return [list [[$guide getLayer] getName] [[$guide getViaLayer] getName] \
        [$box xMin] [$box yMin] [$box xMax] [$box yMax] \
        [$guide isCongested] [$guide isJumper] [$guide isConnectedToTerm]]
}

proc nssoc_reset::signal_terminals {net} {
    set result {}
    foreach pin [$net getITerms] {
        lappend result [list [[$pin getInst] getName] [[$pin getMTerm] getName]]
    }
    return [lsort $result]
}

proc nssoc_reset::copy_por_guides {incremental_odb {scope tree}} {
    if {$scope ni {root tree}} {error "unknown POR guide scope $scope"}
    set db [odb::dbDatabase_create]
    odb::read_db $db $incremental_odb
    set from_block [[$db getChip] getBlock]
    set into_block [ord::get_db_block]
    set tech [ord::get_db_tech]
    set targets {rst_por_sync_n}
    if {$scope eq "tree"} {
        for {set i 1} {$i <= 76} {incr i} {lappend targets [format nssoc_por_net_%04d $i]}
    }
    set total 0
    foreach name $targets {
        set from [$from_block findNet $name]
        set into [$into_block findNet $name]
        if {$from eq "NULL" || $into eq "NULL" || [$from getWire] ne "NULL" || [$into getWire] ne "NULL" ||
            [llength [$from getBTerms]] || [llength [$into getBTerms]] ||
            [signal_terminals $from] ne [signal_terminals $into]} {error "POR terminals differ at $name"}
        set guides [$from getGuides]
        if {![llength $guides]} {error "unrouted POR guide at $name"}
        foreach old [$into getGuides] {odb::dbGuide_destroy $old}
        # OpenDB prepends new records. Preserve the native order and both via layers.
        foreach g [lreverse $guides] {
            set layer [$tech findLayer [[$g getLayer] getName]]
            set via [$tech findLayer [[$g getViaLayer] getName]]
            set copy [odb::dbGuide_create $into $layer $via [$g getBox] [$g isCongested]]
            $copy setIsJumper [$g isJumper]
            $copy setIsConnectedToTerm [$g isConnectedToTerm]
        }
        set records [lmap g $guides {guide_record $g}]
        if {$records ne [lmap g [$into getGuides] {guide_record $g}]} {error "guide readback differs at $name"}
        incr total [llength $records]
    }
    odb::dbDatabase_destroy $db
    puts "NSSOC_POR_GUIDES nets=[llength $targets] records=$total"
}
