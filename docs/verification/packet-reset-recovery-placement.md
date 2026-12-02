<!-- SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut -->
<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# PCIe packet SoC reset recovery after placement and global routing

The October 8 PCIe-enabled, asynchronous packet build contains 77,787 mapped cells, including 20 SRAM macros. A three-level reset tree improved worst slow-corner maximum-delay slack from −333.713 to −70.140 ns with placement-based RC. With RC estimated from global guides, the two design variants measured −329.198 and −70.517 ns. Both experiments use ideal clocks and signal routing before power-grid construction and CTS. The product RTL and the PCIe-disabled M4 checkpoint are separate from this archived experiment. [Mapping capsule and digest](../../hw/soc/pcie-evidence/20261008-mainchip-packet-mapping/delivery.json)

## Recovery path

In the original unplaced map, the 20 ns `clk_i` edge launches `rst_sync[1]` at `$auto$ff.cc:337:slice$1183688/Q`. Reset release reaches `$auto$ff.cc:337:slice$1149778/RESET_B`, the flop for bit zero of `u_pcie.flow.packets.endpoint.endpoint.transaction_stream.tx_header`. Its rising recovery check uses the 4 ns `pcie_clk_i` edge. The 0.25 ns uncertainty and 7.080107 ns recovery requirement give a required time of −3.330107 ns. The native arrival is 139.626923 ns, giving −142.957031 ns slack. Of that arrival, the launch flop contributes 92.646339 ns driving 4,364 loads, and the last buffer contributes 28.648046 ns driving 1,344 loads. Every net increment in this particular unplaced report is zero. The cell increments include Liberty load and input-slew effects.

The following split uses that same launch and capture pin in every slow-corner report. Separate input and output pin rows identify every cell arc and interconnect increment. Their sum must reproduce the reported arrival within 0.0001 ns.

| Interconnect model | Design | Cell increments, ns | Wire increments, ns | Arrival, ns | Recovery slack, ns |
|---|---|---:|---:|---:|---:|
| Unplaced | Original mapping | 139.626922 | 0.000000 | 139.626923 | −142.957031 |
| Estimated from placement | Control | 318.100072 | 8.449689 | 326.549774 | −333.645081 |
| Estimated from placement | Reset tree | 59.017119 | 3.959625 | 62.976742 | −70.072067 |
| Estimated from global guides | Control | 304.336630 | 17.025571 | 321.362213 | −328.569824 |
| Estimated from global guides | Reset tree | 56.993967 | 5.691720 | 62.685688 | −69.888680 |

## Matched experiment

The prepared packet profile supplies the die, core, macro coordinates, orientations and SDC. OpenROAD legally placed the standard cells at the configured 40% target density. In a copy, 486 non-inverting `sg13g2_buf_4` cells partition the original reset fanout by sink position. The source now drives five loads and each branch drives at most ten. Readback of the two DEFs found identical records for all original cells, 78,619 unaffected nets, and the surrounding floorplan and pin sections. Expanding the new tree recovered all 4,364 original sinks exactly once, each through three buffers. Of the 78,495 original placement SPEF net blocks, only `rst_sys_n` changed. Its estimated wire capacitance fell from 11.351800 to 0.514401 pF. The downstream 1,344-load driver still contributes 43.345547 ns at slow on the placed candidate.

Each table entry below gives the worst slack across the enabled digital interface and the count of violating endpoints in parentheses. Maximum-delay checks include recovery. Minimum-delay checks include removal. All six comparisons use the same SDC, fixed path exceptions, 0.95/1.05 derating, and the same three sets of standard-cell and SRAM Liberty files.

| RC estimate | PVT | Max control, ns | Max tree, ns | Min control, ns | Min tree, ns |
|---|---|---:|---:|---:|---:|
| Placement | Fast | −118.323 (13,312) | −28.455 (7,987) | −0.392 (7,043) | −0.392 (7,043) |
| Placement | Typical | −203.187 (16,035) | −44.428 (10,722) | −0.244 (113) | −0.244 (113) |
| Placement | Slow | −333.713 (17,984) | −70.140 (12,935) | +0.031 (0) | +0.031 (0) |
| Global guides | Fast | −114.954 (13,660) | −29.431 (8,428) | −0.449 (6,551) | −0.449 (6,551) |
| Global guides | Typical | −198.371 (16,066) | −45.174 (10,752) | −0.320 (110) | −0.320 (110) |
| Global guides | Slow | −329.198 (18,099) | −70.517 (13,038) | −0.084 (7) | −0.084 (5) |

The global router produced guides for 78,502 control nets and 78,988 candidate nets, with zero final horizontal and vertical overflow in both. A per-net comparison preserving rectangle multiplicity found changed guides for 4,793 pre-existing nets outside the original reset net, including all four primary clock nets. The guide comparison measures the joint buffering and routing change. Clock skew after CTS, detailed routing, extracted parasitics, antenna, full DRC and LVS remain open on this build.

The placement STA reported 122 unannotated and two partly annotated drivers. The two partial drivers are ties with missing loads at `can_tx_o` and `spw_so_o`. The guide STA reported 115 unannotated and zero partly annotated drivers. The names in each stage matched across the two variants. The original unconstrained endpoint `$auto$ff.cc:337:slice$1183685/D` remains visible. All 486 new reset nets and the two original reset nets checked have positive SPEF wire capacitance.

## Reproduction

Use the unpacked mapping capsule, its four LEF and nine Liberty files at IHP commit `c4b8b4e5e7a05f375cca3815d51b3a37721fbf5c`, OpenROAD `dcf36133a369abc8f3c5e5738cd4d82e4903c0e0` from LibreLane 3.0.5, and OpenSTA `857316ff00` with the documented per-load slew correction. The runner checks the archived hashes and recalibrates against all three unplaced timing reports. It invokes the repository's packet PnR preparation entry point and leaves native reports, Tcl, ODB, DEF, Verilog, SPEF and comparison JSON in a new directory. [IHP PDK](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/c4b8b4e5e7a05f375cca3815d51b3a37721fbf5c) · [OpenSTA calibration record](../evidence/sta-load-threshold-repair-20260923.json)

```sh
python scripts/pcie_timing/placed_reset_experiment.py \
  --archive "$MAPPING_CAPSULE" --lib-dir "$LIBERTY_DIR" --lef-dir "$LEF_DIR" \
  --openroad "$OPENROAD" --sta "$NSSOC_STA" --out "$OUT"
make test PYTEST_ARGS='sw/tests/test_pcie_placed_reset_tree.py sw/tests/test_pcie_soc_constraints.py'
```

For the guide comparison, point `SCRIPTS_DIR` to LibreLane 3.0.5's installed `librelane/scripts` directory and `PDK_ROOT` to the parent of the pinned `ihp-sg13g2` installation. Export those variables and the path to the corrected `NSSOC_STA`. Run each variant once in the completed placement directory. The same native guide flow uses the pinned capacity settings and disallows congestion. Its standalone timing replay changes the SPEF input and the output report path.

```sh
GRT_SCRIPT="$(pwd)/scripts/pcie_timing/reset_global_guides.tcl"
export SCRIPTS_DIR PDK_ROOT NSSOC_STA
export PDK=ihp-sg13g2
(cd "$OUT" && NSSOC_RESET_LAYOUT=control "$OPENROAD" -no_init -threads 3 -exit "$GRT_SCRIPT")
(cd "$OUT" && NSSOC_RESET_LAYOUT=tree "$OPENROAD" -no_init -threads 3 -exit "$GRT_SCRIPT")
```

| SHA-256 identity | Control | Reset tree |
|---|---|---|
| Placed ODB | `836b907917d23e51965cc80d2f54ec183d87a06fd7875ee4295d94b8a7208f4d` | `6f44b0eaae8a35ce1373b0544ced2c113e2693730b18746ed7d16b4cef4026d5` |
| Placed DEF | `839f64d17cb806dd05a3ddd840fb9ff8ac572247036d1d91e516fe31e1a63169` | `0166ef08e71338f32930143e0751aa05c6c95aa39289da50e037aa5c2d1b5575` |
| STA netlist | `a5bad6dff3c7c9ed6b97e9ccbce4ac944f90f55ded32398a14ccd47cf30c2f47` | `8f2bd48b0c8ce0ec014e94ea4d7369acd646a985d3bfcf9b772dec8a0ad803df` |
| Estimated placement SPEF | `1330a8c93e22651a00a131f8049051e82f887bcdd3c1889fede3d96963e6c2cc` | `402fbf837b6c45a9db60b281f4b9d2873d521f79b2cebe3bb24bc534b61af7b7` |
| Estimated global-guide SPEF | `f48e6ccf6d594c1dacd2e3cd576802b74f86721d9aef07614e10db064a8c3f93` | `af5ca6cc27232ccc44ae538a86198ed3b37003c3298e22fd44fc997584291d13` |

The original netlist SHA-256 is `61a6a533683609e5d090d559cdc4f0e85ea54f3df0e491c42c2232f5fa6df764`. The physical SDC SHA-256 is `c8a87f538c19e248519bd07ae4821b4a23b0b3a5039c5ecee5c414554b8e0dfb`. The native applied SDC body SHA-256 is `c507a8aa346277ff16b0f32a841dfe19c818395cafe21a4e5816a78e611b38dd` on both variants. Reversible identifier decoding and restoration of the original port order bind the physical export to standalone STA. Replaying the placement SPEF with the archived Verilog gave identical worst slack, violating endpoint counts and fixed-witness increments in all three corners.

The normal test entry point passed 29 targeted cases. On the actual DEF pair, deleting a reset sink, changing a clock connection, or substituting an inverting master each triggered its specific checker failure. Independently, the pinned IHP cell model in Icarus checked every new buffer output at logic 0, 1 and X, and for a high-impedance stimulus at the source driver input. An inverted first branch failed on the low stimulus. These are zero-delay checks of reset distribution.

The follow-up experiment buffered the downstream 1,344-load branch and synthesized the clock trees on both arms. It records the new SRAM-data critical path and every endpoint that changed pass/fail status. [Second reset repair and clock-tree measurements](packet-second-reset-and-clocks.md)
