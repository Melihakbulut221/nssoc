<!-- SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut -->
<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# Second reset repair on the PCIe-enabled packet SoC

Adding 151 non-inverting buffers to the downstream PCIe reset improved the worst slow-corner maximum-delay slack from −71.773 to −40.426 ns after clock-tree synthesis (CTS), with RC estimated from the legal placements. At that stage the new design introduced zero failing endpoints in any of the three corners. Fast minimum-delay slack remained −0.648 ns, with 8,625 violating endpoints. The separate experiment using ideal clocks and global routing guides did introduce new failures. The measurements concern the October 8 PCIe-enabled asynchronous packet mapping. The [first repair](packet-reset-recovery-placement.md) supplies the control checkpoint. Detailed-route RC extraction and physical sign-off remain open.

## Comparison conditions

The [synchronized power-on reset experiment](packet-synchronized-por.md) continues from the clocked and powered second-repair checkpoint, with independent checks on the unchanged routing guides.

Both arms retain the original mapping, the first 486 reset buffers, three standard-cell and six SRAM timing libraries, four primary clocks and one generated clock, all I/O and CDC constraints, and the 0.95/1.05 timing derates. The second branch is `u_pcie.advertiser.rst_ni`. Its original driver is the `sg13g2_buf_1` at `$abc$1639699$auto$blifparse.cc:397:parse_blif$1653364/X`. It drives 1,335 flop reset pins and nine logic inputs. The new three-level tree uses 135 leaf buffers, 14 intermediate buffers and two at the root. Each buffer drives at most ten loads.

Before CTS, the native placement check passed. The DEF comparison recovered each original sink exactly once, with every one of the 78,273 pre-existing cell records and 79,105 unaffected net records unchanged. Only the target among the 78,981 previously present placement SPEF net blocks changed. All 639 checked reset nets in the second design had positive capacitance. The target's estimated wire capacitance fell from 3.490620 to 0.145198 pF at placement and from 3.934440 to 0.137978 pF with global guides. Icarus exercised all 151 new buffer outputs at 0, 1 and X as well as a high-impedance input to the source buffer. Replacing a single branch buffer with an IHP inverter produced the expected mismatch on the first low stimulus.

Each table cell gives the first repair followed by the second repair. Maximum-delay checks include recovery and minimum-delay checks include removal. Each count comes from an audit of named native endpoints against the native aggregate.

| Physical stage | Corner | Worst maximum delay slack (ns) | Violating maximum-delay endpoints | Worst minimum delay slack (ns) | Violating minimum-delay endpoints |
|---|---|---:|---:|---:|---:|
| Placement, ideal clocks | Fast | −28.455 → −10.907 | 7,987 → 7,987 | −0.392 → −0.392 | 7,043 → 7,043 |
| Placement, ideal clocks | Typical | −44.428 → −18.140 | 10,722 → 10,722 | −0.244 → −0.244 | 113 → 113 |
| Placement, ideal clocks | Slow | −70.140 → −39.143 | 12,935 → 12,935 | +0.031 → +0.031 | 0 → 0 |
| Global guides, ideal clocks | Fast | −29.431 → −13.127 | 8,428 → 8,435 | −0.449 → −0.449 | 6,551 → 6,552 |
| Global guides, ideal clocks | Typical | −45.174 → −21.899 | 10,752 → 10,752 | −0.320 → −0.320 | 110 → 110 |
| Global guides, ideal clocks | Slow | −70.517 → −39.271 | 13,038 → 13,042 | −0.084 → −0.084 | 5 → 5 |
| CTS, propagated clocks, placement RC | Fast | −29.066 → −10.092 | 7,934 → 7,934 | −0.648 → −0.648 | 8,626 → 8,625 |
| CTS, propagated clocks, placement RC | Typical | −45.386 → −17.760 | 10,717 → 10,717 | −0.922 → −0.922 | 742 → 742 |
| CTS, propagated clocks, placement RC | Slow | −71.773 → −40.426 | 12,921 → 12,921 | −1.379 → −1.379 | 582 → 582 |

The guide router reported zero horizontal and vertical overflow in both arms. Total guide wirelength rose from 9,382,989 to 9,396,993 µm. Comparing unordered multisets of rectangles per net identified changes on 782 other nets, including the system, PCIe and Ethernet RX primary clock nets. Four slow maximum-delay endpoints at Ethernet RX SRAM banks 4–7 crossed below zero. Fast maximum-delay checks acquired ten new violations and cleared three. The new fast minimum-delay violation at `$auto$ff.cc:337:slice$1158194/D` went from +0.00209438 to −0.00012715 ns. The [measurement record](../evidence/packet-second-reset-20261202.json) lists every crossing with both slack values.

## Physical clocks and remaining critical paths

The stock LibreLane 3.0.5 CTS invocation stopped at OpenROAD `CTS-0114`. The input `eth_tx_clk_i` and the forwarded output `eth_gtx_clk_o` are boundary terminals on the same physical net. Both are required by the SDC. The matched CTS runs used the pinned recipe with one additional native argument, `-clk_nets`, populated from all seven physical clock nets returned by OpenSTA. They include the three gated nets. The recipe requires all five logical clocks and cross-checks the roots against every register clock pin. The post-CTS applied SDC differs from the ideal-clock SDC only by five clock-propagation directives. [OpenROAD root discovery](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/cts/src/TritonCTS.cpp#L1180) · [OpenROAD native command](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/cts/src/TritonCTS.tcl#L509)

The native CTS report for each arm lists ten clock trees, 1,679 inserted buffers and 12,315 sinks. The exported DEF also contains delay and root-wire buffers. Contracting all 1,697 new driven subnets recovered the terminal multiset of **every** original signal net. The remaining 823 new cells are input-only clock loads. Each clocked design had the same 22,065 native endpoints, including the 823 unconnected dummy outputs. All 21,076 finite minimum-delay and 21,121 finite maximum-delay endpoint identities survived from pre-CTS in both arms. The original single unconstrained D pin remains visible. At placement after CTS, the 938 unannotated drivers include the 823 dummy outputs. Seven original clock drivers gained annotation. The two previously reported tie cells remain partially annotated.

On the fixed system-to-PCIe recovery witness ending at `$auto$ff.cc:337:slice$1149778/RESET_B`, slow slack improved from −71.718216 to −16.857552 ns after CTS. The new worst slow path is a `clk_i` path from `por_sync[1]` (`$auto$ff.cc:337:slice$1183684/Q`, net `rst_por_sync_n`) to `u_ram.g_ram_2048x64_ecc.u_b2/A_DIN[7]`. All five worst slow paths share this launch pin. It drives 690 loads at 5.550759 pF in this estimate, with a 23.228689 ns clock-to-Q increment. The worst fast minimum-delay path is from `pcie_rx_eop_i` to `$auto$ff.cc:337:slice$1174201/D` against the propagated PCIe clock. These are separate remaining timing problems.

## Power grid and routing on a copy of the second design

After CTS, the project macro power-grid recipe added Metal4 connections to TopMetal1. OpenROAD reported connected shapes on VPWR and VGND. Readback of the powered global-route database confirmed VDD!, VDDARRAY! and VSS! on all 20 SRAMs, totaling 60 power terminals. The generator issued 28 local warnings for overlaps where it placed no via between Metal4 and TopMetal1, including 18 on VPWR and ten on VGND. Current capacity, voltage drop and foundry reliability checks remain open.

The powered candidate produced 80,836 signal-routing guides with zero final overflow and 9,620,265 µm of total guide wirelength. This is a separate candidate-only diagnostic with the grid added after the matched clock-placement experiment. The full verbose antenna check reached its 780-second elapsed-time limit without producing a terminal violation count. A separate verbose check on the **single** downstream reset root completed with zero violating nets and pins, and reported both driver-tree sink pins. The other 151 new branch nets and the full layout still need antenna clearance. The guide stage provides neither detailed routed wires nor an extracted RCX SPEF. Full DRC, LVS, IR/EM, PHY and package integration, manufacturing test and foundry approval are open.

## Reproduction

Use the original capsule and pinned tools listed in the [first experiment](packet-reset-recovery-placement.md#reproduction). `FIRST` is its completed placement directory, with the first tree's global guides already generated. Use a new `SECOND` output directory and the pinned IHP and LibreLane environment. The corrected standalone STA independently measures every corner. For the guide step, run the Tcl from inside `SECOND`.

```sh
SCRIPT_DIR="$(pwd)/scripts/pcie_timing"
DRIVER="$SCRIPT_DIR/second_reset_experiment.py"
export PDK=ihp-sg13g2 PDK_ROOT SCRIPTS_DIR NSSOC_STA
args=(--first "$FIRST" --work "$SECOND" --archive "$MAPPING_CAPSULE" --lib-dir "$LIBERTY_DIR" --openroad "$OPENROAD" --sta "$NSSOC_STA")
python "$DRIVER" place "${args[@]}"
(cd "$SECOND" && NSSOC_RESET_LAYOUT=second "$OPENROAD" -no_init -threads 3 -exit "$SCRIPT_DIR/reset_global_guides.tcl")
python "$DRIVER" screen --stage place "${args[@]}"
python "$DRIVER" screen --stage guide "${args[@]}"
python "$DRIVER" cts "${args[@]}"
python "$DRIVER" screen --stage cts-place "${args[@]}"
python "$DRIVER" grid --grid-step pdn "${args[@]}"
python "$DRIVER" grid --grid-step grt "${args[@]}"
python "$DRIVER" grid --grid-step root_antenna "${args[@]}"
make test PYTEST_ARGS='sw/tests/test_pcie_placed_reset_tree.py sw/tests/test_pcie_soc_constraints.py'
```

The `compare` command can re-audit an existing screen by stage. It checks native endpoint counts and worst slack, named changes of sign, file identities, annotation coverage and the applied constraints. Native outputs stay in the chosen working directories. The targeted test suite includes deliberate sink loss, wrong masters, clock-source swaps, changed constraint coverage and duplicate or incomplete route records.
