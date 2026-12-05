<!-- SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut -->
<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# Synchronized power-on reset on the PCIe-enabled packet SoC

The slow-corner worst setup slack improved by 1.104336 ns, from −40.089878 to −38.985542 ns, on the October 8 PCIe-enabled packet mapping using propagated clocks and global-route RC estimates. The change recovered 873 slow setup endpoints. No endpoint became newly negative in any of the six setup and hold comparisons. The remaining negative slacks keep timing closure open. The [machine-readable measurements](../evidence/packet-por-guide-20261202.json) bind the three ODBs, the nominal parasitics, the six endpoint censuses and the applied SDC.

## Reset and physical scope

In the mapped netlist, `$auto$ff.cc:337:slice$1183684` is the second flip-flop in the power-on reset synchronizer. Its clock is `clk_i`, D is `por_sync[0]`, Q is `rst_por_sync_n` and the asynchronous reset pin connects to `rst_ni`. Its 690 receivers comprise 685 asynchronous `RESET_B` pins and five combinational A inputs. The original five worst slow placement-estimated paths launch from this Q and enter data pins on the single-port SRAM banks b2 and b3, also clocked by `clk_i`.

Both arms begin at the same [second-repair post-CTS and post-PDN checkpoint](packet-second-reset-and-clocks.md). The candidate inserts 76 non-inverting `sg13g2_buf_4` cells over two levels. The source now drives seven inputs, with at most ten sinks per branch. Native detailed placement passed. DEF comparison preserved all 80,944 original cell records, 80,953 other signal or clock net records, the original terminals, supplies, rows and die. The 20 SRAM instances retained their 60 supply terminals. A four-state simulation using the pinned IHP buffer model checked every branch. Inverting one real leaf buffer compiled and produced the expected mismatch.

Native incremental routing selected 77 nets. Its global segments on 80,835 background nets remained identical, but it regenerated guide rectangles on 11,593 of those nets. To preserve the inputs to detailed routing, the candidate uses the original checkpoint and copies only the 2,620 target guide records. Reopening the three ODBs verified all 754,973 background guide records, including order, geometry, layer, via layer and all three native flags. Deliberately flipping one clock-guide terminal-connection flag produced an error naming `clk_i`. Every background network in the guide SPEF remained byte-identical. A second construction reproduced both candidate ODBs and all six endpoint censuses.

## Full-interface timing at the guide stage

Slacks are in ns. Counts cover violating endpoints. All four primary clocks, the generated Ethernet clock, I/O constraints, recovery/removal checks, exceptions and 0.95/1.05 derates were retained. The 22,065 endpoint identities include 21,121 with finite maximum-delay slack and 21,076 with finite minimum-delay slack. Both arms have the same 938 unannotated driver names, zero partially annotated drivers and the same pre-existing unconstrained synchronizer D endpoint. The PDK supplies the same nominal guide interconnect model to the three PVT library sets.

| PVT | Worst setup, control → candidate | Setup violations | Worst hold, control → candidate | Hold violations | Newly failing setup / hold |
|---|---:|---:|---:|---:|---:|
| Slow | −40.089878 → −38.985542 | 13,124 → 12,251 | −1.734688 → −1.734688 | 738 → 738 | 0 / 0 |
| Typical | −23.526184 → −23.526184 | 10,776 → 9,964 | −1.276866 → −1.276866 | 1,108 → 1,108 | 0 / 0 |
| Fast | −14.572515 → −14.572515 | 8,273 → 7,858 | −1.003491 → −1.003491 | 8,449 → 8,449 | 0 / 0 |

For the fixed slow path to `u_ram.g_ram_2048x64_ecc.u_b2/A_DIN[7]`, the launch load fell from 5.512838 to 0.398033 pF and the clock-to-Q increment fell from 17.299751 to 1.879100 ns. Its slack improved from −36.184498 to −0.795374 ns. The slow maximum-delay bottleneck moved to `u_eth.u_mac.tx_fifo.fifo_inst.u_sram.g_bank[3].u_mem/A_REN`. The fast hold bottleneck remains `$auto$ff.cc:337:slice$1174201/D`.

The two arms produced byte-identical full reports for the remaining slow path. The input is `pcie_link_up_i`, referenced to the 16 ns edge of `pcie_clk_i` with 0.8 ns external delay. The path passes through `u_pcie_cdc.destination_reset_n` and ends at the Ethernet SRAM enable against the 20 ns edge of `clk_i`. Data arrives at 52.149895 ns and is required by 13.164355 ns, including an 8.789379 ns slow SRAM setup check. The clock crossing remains timed.

## Antenna on the reset network

The control passed the native guide antenna check on all 690 inputs of the original net. In the candidate, all 77 POR nets and 766 input pins were matched to individual native reports. One new Metal2 violation remains on `rst_por_sync_n` at `nssoc_por_buf_0074/A`: the cumulative area ratio is 275.44 against the limit of 200.00. The other 76 nets had no reported violations. The first bounded process completed 32 nets, and a second process checked just the remaining 45. The timing improvement therefore has an open physical regression at this stage.

### Local protection on the buffered reset root

Two separate copies of the buffered checkpoint used the IHP `sg13g2_antennanp` cell. The one-diode control cleared buffer 74 but produced a violation at buffer 73. Placing a second diode near buffer 73 cleared the seven root gate inputs. The native legalizer preserved all 81,020 existing cells. Only the root gained signal terminals. All 81,029 other DEF net records and all 757,558 ordered native guide records on the other guided nets were preserved. The [antenna and timing receipt](../evidence/packet-por-antenna-20261202.json) records the input and output identities, per-pin ratios and separate endpoint comparisons.

| Root Metal2 cumulative ratio / native limit | Buffer 73 input | Buffer 74 input | Root gates in violation |
|---|---:|---:|---:|
| One diode near buffer 74 | 363.43 / 200.00 | 1.98 / 200.00 | 1 of 7 |
| Two diodes near buffers 73 and 74 | 363.50 / 40,308.00 | 1.98 / 200.00 | 0 of 7 |

The higher limit at buffer 73 follows the original SG13G2 Metal2 rule. Its diffusion-dependent curve evaluates to 40,308 for the 2.0154 µm² diffusion area of the attached diode. At buffer 74 OpenROAD still applied 200. The technology LEF, standard-cell LEF and PVT libraries were identical in both experiments.

The protected layout also underwent a fresh native antenna check of the complete POR tree. The checker constructed temporary wires from the actual guides once and checked each of the 77 nets individually. All 766 gate inputs passed. On the unprotected buffered control, this method reproduced all 77 earlier individual reports byte for byte and rejected buffer 74. In the two-diode copy, the other 76 reports were byte-identical and the root report matched its independent single-net run. These temporary wires are the antenna checker's guide approximation. [Pinned native wire construction](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/ant/src/WireBuilder.cc#L35) · [Native checker](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/ant/src/AntennaChecker.cc#L1185)

With fresh guide parasitics, the two-diode design retained the same worst setup and hold slacks as the buffered design at all three corners. In the slow corner, SRAM bank b3 `A_DIN[63]` moved from −0.030253 to +0.008229 ns. Against the unbuffered control, 874 slow, 812 typical and 415 fast setup endpoints recovered. No new setup or hold endpoint became negative. The comparison accounted for every one of the 22,065 original endpoint identities and both new diode pins. Each pinned diode model has one capacitive input and zero timing arcs. OpenSTA listed both inputs with no finite setup or hold and retained its original single unconstrained functional-endpoint warning. The parasitics on the other 80,911 buffered-design nets remained byte-identical.

The remaining slow maximum path in the matched unbuffered and buffered reports includes 31.658545 ns of cell increments, 3.509889 ns of net increments and 0.181460 ns at the input port after the external delay. The final O21AI and inverter in the Ethernet SRAM enable path contributed 7.016816 and 8.066913 ns at loads of 0.625657 and 0.585351 pF, respectively.

## Native detailed-routing preflight

The stock detailed router completed pin access and track assignment on the control. Optimization iteration 0 took 44 minutes 18 seconds and reported 55,383 markers, including 29,105 shorts. It proceeded to iteration 1. The matched candidate is queued behind this control using the same four threads, seed 42, 64-iteration limit and eight configured antenna-repair iterations. An intermediate router marker count does not certify final connectivity or layout-deck DRC.

Iteration 1 reported 26,691 markers in the native summary. Its text report contains only 18,565 individual records. The summary counts 18,127 shorts across metal and cut layers, while the file contains 10,000 `Short` records and one `Cut Short`. The file names the original POR root in 16 shorts and seven spacing markers, all on Metal2. These are lower bounds on visible markers. The pinned writer groups markers by category, and OpenDB stops creating marker records after the category limit of 10,000. [Router writer](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/drt/src/TritonRoute.cpp#L1401) · [Default category limit](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/odb/src/db/dbMarkerCategory.cpp#L70) · [Enforcement](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/odb/src/db/dbMarker.cpp#L815)

A separate read of all 4,800 connected signal pins on the 20 real SRAMs found 1,044 pins whose metal shapes intersect neither the horizontal nor the vertical routing tracks. They comprise 728 dual-port and 316 single-port pins. All 1,000 pin names printed by the native DRT-0418 warning matched this inventory. OpenROAD then reached its warning print limit.

This measures macro pin access on the frozen layout. Connectivity, detailed RC and layout-deck results require their respective completed artifacts. No SRAM view or macro placement was changed.

To reproduce the count in OpenDB, iterate block-master instances and their connected, non-special signal terminals. For each shape returned by `iterm.getGeometries()`, use its already-transformed rectangle and that layer's `block.findTrackGrid(layer).getGridX()` and `getGridY()`. Count a terminal once if every shape misses both inclusive coordinate intervals. The control uses 1,000 database units per µm. The rule for emitting DRT-0418 appears in the pinned [TritonRoute input parser](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/drt/src/io/io_parser_helper.cpp#L889-L925).

## Reproduction

Use the archived packet synthesis capsule, the second-repair global ODB with SHA-256 `6e7ec033329a8bd3446edf849ea57abaa0437bf8c0ab7f81b7be3c1d176de12d`, the pinned PDK and LibreLane 3.0.5 scripts, OpenROAD `dcf36133` with its Python bindings, and the calibrated OpenSTA build identified in the receipt. The first repair directory supplies the original preparation and SDC. Keep the output tree separate from the source checkpoints.

```bash
export PDK=ihp-sg13g2 PDK_ROOT SCRIPTS_DIR
script=scripts/pcie_timing/por_reset_experiment.py
args=(--control "$SECOND/grid-route-second/global.odb" --first "$FIRST"
      --archive "$MAPPING_CAPSULE" --lib-dir "$LIBERTY_DIR"
      --out "$POR_OUT" --openroad "$OPENROAD" --sta "$NSSOC_STA")
python "$script" guides "${args[@]}"
python "$script" screen "${args[@]}" --arm control
python "$script" screen "${args[@]}" --arm candidate
python "$script" compare "${args[@]}"
make test PYTEST_ARGS='sw/tests/test_pcie_por_guides.py sw/tests/test_pcie_placed_reset_tree.py sw/tests/test_pcie_soc_constraints.py'
```

The single-diode negative control uses `antenna --diode-pins 74` with the same arguments. It writes the measured root report and exits unsuccessfully on buffer 73. Run the two-diode branch and its timing comparison with the commands below.

```bash
python "$script" antenna --diode-pins 73,74 "${args[@]}"
python "$script" screen --arm protected "${args[@]}"
python "$script" compare-protection "${args[@]}"
```

To recheck all 77 guide reports on the protected checkpoint, set the four variables below and use the pinned OpenROAD binary with its Python bindings.

```bash
export NSSOC_POR_ODB="$POR_OUT/antenna-73-74/fixed/routed.odb"
export NSSOC_POR_SHA256=14ab54b9e70f7f9a243f5c2f9c060a77b3ad510738f43707331c05f84a0968d0
export NSSOC_POR_ROOT_REPORT="$POR_OUT/antenna-73-74/check/root.rpt"
export NSSOC_POR_ANT_OUT="$POR_OUT/protected-tree-antenna"
"$OPENROAD" -no_init -python -exit scripts/pcie_timing/check_por_antenna_tree.py
```

The comparison writes every newly failing and newly passing endpoint with both slacks into `guide-timing.json`. It checks the native counts, applied constraints, all non-target SPEF blocks and unchanged annotation coverage. The guide measurements do not establish detailed-route timing, antenna closure, DRC, LVS, physical PCIe operation or foundry acceptance.
