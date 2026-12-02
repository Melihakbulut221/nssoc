# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# Single-net experiment on the October packet-async archival map.
# The caller loads a placed, unrouted ODB. All other instance locations stay fixed.
namespace eval nssoc_reset {}

proc nssoc_reset::groups {nodes count} {
    if {$count == 1} {return [list $nodes]}
    set x_order [lsort -integer -index 0 $nodes]
    set y_order [lsort -integer -index 1 $nodes]
    set width [expr {[lindex $x_order end 0] - [lindex $x_order 0 0]}]
    set height [expr {[lindex $y_order end 1] - [lindex $y_order 0 1]}]
    set ordered [expr {$width >= $height ? $x_order : $y_order}]
    set left [expr {$count / 2}]
    set split [expr {[llength $ordered] * $left / $count}]
    return [concat [groups [lrange $ordered 0 [expr {$split-1}]] $left] \
                   [groups [lrange $ordered $split end] [expr {$count-$left}]]]
}

proc nssoc_reset::place_tree {{branch system}} {
    switch -exact -- $branch {
        system {
            set spec [list rst_sys_n [list {$auto$ff.cc:337:slice$1183688} Q] 4364 nssoc_reset 486 5]
        }
        pcie {
            set spec [list u_pcie.advertiser.rst_ni [list {$abc$1639699$auto$blifparse.cc:397:parse_blif$1653364} X] 1344 nssoc_pcie_reset 151 2]
        }
        por {
            set spec [list rst_por_sync_n [list {$auto$ff.cc:337:slice$1183684} Q] 690 nssoc_por 76 7]
        }
        default {error "unknown reset branch: $branch"}
    }
    lassign $spec root_name expected_driver expected_loads prefix expected_buffers expected_fanout
    set block [ord::get_db_block]
    set root [$block findNet $root_name]
    set master [[ord::get_db] findMaster sg13g2_buf_4]
    if {$root eq "NULL" || $master eq "NULL" || [$root getWire] ne "NULL" ||
        [llength [$root getBTerms]] != 0} {error "expected unrouted internal reset and buffer master"}
    set nodes {}
    set drivers {}
    foreach pin [$root getITerms] {
        set inst [$pin getInst]
        set name [list [$inst getName] [[$pin getMTerm] getName]]
        if {[$pin getIoType] eq "OUTPUT"} {
            lappend drivers $name
        } elseif {[$pin getIoType] eq "INPUT"} {
            lappend nodes [list {*}[$inst getLocation] $name $pin]
        } else {error "unexpected reset terminal $name"}
    }
    if {$drivers ne [list $expected_driver] || [llength $nodes] != $expected_loads} {
        error "original reset driver or sink inventory differs for $root_name"
    }
    set nodes [lsort -index 2 $nodes]
    set fixed {}
    foreach inst [$block getInsts] {
        set status [$inst getPlacementStatus]
        if {$status eq "PLACED"} {
            $inst setPlacementStatus FIRM
            lappend fixed $inst
        } elseif {$status ni {FIRM LOCKED COVER}} {error "placement incomplete: [$inst getName] $status"}
    }
    set number 0
    while {[llength $nodes] > 10} {
        set next {}
        foreach cluster [groups $nodes [expr {([llength $nodes]+9)/10}]] {
            set count [llength $cluster]
            if {$count < 2 || $count > 10} {error "unexpected branch fanout $count"}
            set name [format %s_buf_%04d $prefix [incr number]]
            set wire [format %s_net_%04d $prefix $number]
            if {[$block findInst $name] ne "NULL" || [$block findNet $wire] ne "NULL"} {error "name collision $name"}
            set inst [odb::dbInst_create $block $master $name]
            set net [odb::dbNet_create $block $wire]
            set input [$inst findITerm A]
            $input connect $root
            [$inst findITerm X] connect $net
            set x 0
            set y 0
            foreach node $cluster {
                lassign $node nx ny identity pin
                if {[$pin getNet] ne $root} {error "wrong previous net at $identity"}
                $pin disconnect
                $pin connect $net
                incr x $nx
                incr y $ny
            }
            set x [expr {$x/$count}]
            set y [expr {$y/$count}]
            $inst setLocation $x $y
            $inst setPlacementStatus PLACED
            lappend next [list $x $y [list $name A] $input]
        }
        set nodes $next
    }
    if {$number != $expected_buffers || [llength $nodes] != $expected_fanout} {error "tree size changed"}
    detailed_placement
    foreach inst $fixed {$inst setPlacementStatus PLACED}
    check_placement -verbose
    puts "NSSOC_RESET_TREE placed=$number root_fanout=[llength $nodes] fixed=[llength $fixed]"
}
