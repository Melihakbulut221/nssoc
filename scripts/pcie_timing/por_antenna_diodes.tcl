# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
namespace eval nssoc_reset {}

proc nssoc_reset::place_root_diodes {branches} {
    if {$branches ni {{74} {73 74}}} {error "unexpected POR diode experiment"}
    set block [ord::get_db_block]
    set root [$block findNet rst_por_sync_n]
    set master [[ord::get_db] findMaster sg13g2_antennanp]
    if {$root eq "NULL" || $master eq "NULL" || [llength [$root getITerms]] != 8 ||
        [$root getWire] ne "NULL"} {error "unexpected buffered POR root or diode master"}
    set movable {}
    foreach inst [$block getInsts] {
        set status [$inst getPlacementStatus]
        if {$status eq "PLACED"} {
            lappend movable $inst
            $inst setPlacementStatus FIRM
        } elseif {$status ni {FIRM LOCKED COVER}} {error "unplaced original [$inst getName]"}
    }
    set added {}
    foreach n $branches {
        set target [$block findInst [format nssoc_por_buf_%04d $n]]
        set name [format nssoc_por_protection_%04d $n]
        if {$target eq "NULL" || [[$target findITerm A] getNet] ne $root ||
            [$block findInst $name] ne "NULL"} {error "missing target or duplicate protection for $name"}
        set diode [odb::dbInst_create $block $master $name]
        [$diode findITerm A] connect $root
        $diode setLocation {*}[$target getLocation]
        $diode setPlacementStatus PLACED
        lappend added $diode
    }
    detailed_placement
    foreach inst $movable {$inst setPlacementStatus PLACED}
    global_connect
    check_placement -verbose
    foreach diode $added {
        foreach {pin expected} {A rst_por_sync_n VDD VPWR VSS VGND} {
            set net [[$diode findITerm $pin] getNet]
            if {$net eq "NULL" || [$net getName] ne $expected} {error "unconnected [$diode getName]/$pin"}
        }
        puts "NSSOC_POR_DIODE [$diode getName] [$diode getLocation] [$diode getOrient]"
    }
}
