# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
set block [ord::get_db_block]
set macros {}
foreach inst [$block getInsts] {
    if {![[$inst getMaster] isBlock]} {continue}
    set inventory {}
    foreach pin [$inst getITerms] {
        set sig [[$pin getMTerm] getSigType]
        if {$sig ni {POWER GROUND}} {continue}
        set net [$pin getNet]
        if {$net eq "NULL" || [$net getSigType] ne $sig} {error "missing or incorrect macro supply"}
        lappend inventory [list [[$pin getMTerm] getName] [$net getName]]
    }
    if {[lsort $inventory] ne [lsort {{VDD! VPWR} {VDDARRAY! VPWR} {VSS! VGND}}]} {error "macro power terminal set differs: $inventory"}
    lappend macros [$inst getName]
}
if {[llength $macros] != 20} {error "missing macros"}
puts "NSSOC_MACRO_POWER 20 macros, 60 formal supply terminals"
