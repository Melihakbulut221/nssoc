# Independent 8b/10b simulation vectors

<!-- SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

Each CSV row records one accepted input symbol, the starting running disparity, the transmitted ten bits in wire order, and the ending disparity sampled from LiteX. A starting or ending disparity of 0 denotes negative. The domain contains 256 data symbols and 12 control symbols for each starting disparity. The NSSoC RTL and the historical published tables are inputs to the subsequent comparison only.

The generator simulates the unmodified `SingleEncoder(lsb_first=False)` with clock enable asserted. The installed encoder must have SHA-256 `33f9bb83b727b4cae61c7857f40d433409b9d24912a700c106504f4822dbde2f`. The file in the released wheel matches the tagged source at commit `a1ea5a2f60c34656f426f8bf9961afbaeffa4fdd`. Its BSD-2-Clause notice names Sebastien Bourdeauducq and Florent Kermarrec. The packet encoder under test uses a separate Chuck Benz implementation. [LiteX encoder](https://github.com/enjoy-digital/litex/blob/a1ea5a2f60c34656f426f8bf9961afbaeffa4fdd/litex/soc/cores/code_8b10b.py) · [LiteX licence](https://github.com/enjoy-digital/litex/blob/a1ea5a2f60c34656f426f8bf9961afbaeffa4fdd/LICENSE)

The distributions used for regeneration have the following SHA-256 digests.

| Distribution | SHA-256 |
| --- | --- |
| litex-2024.12-py3-none-any.whl | f4ffd571540f19101e3fbebc4e945919f74254bb38292ecd79db71f9acd1dc7e |
| migen-0.9.2.tar.gz | 8fdb776d3556fda82aaa95e936b54196a92afc8427564e94f5ecc34a5681085d |
| colorama-0.4.6-py2.py3-none-any.whl | 4f1d9991f5acc0ca119f9d443620b77f9d6b33703e51011c16baf57afb285fc6 |

In a clean Python environment with those packages, run the following from the repository root. Use an empty temporary output directory. The generator can also run by itself outside the checkout.

```sh
out=$(mktemp -d)
python scripts/generate_litex_8b10b.py > "$out/symbols.csv"
cmp "$out/symbols.csv" sw/tests/data/litex_8b10b/symbols.csv
python scripts/generate_litex_8b10b.py --format legacy-json > "$out/legacy.json"
sha256sum "$out/symbols.csv" "$out/legacy.json"
```

The CSV has 536 measurements and SHA-256 `cab344ca67ce23b559e82fed227a142e87d8db8c3fae7e6fa4c361d7c31ba5b6`. The optional JSON export reproduces the 27,611-byte historical input identified by `e7c1ced79890c6cbef114045370bb110a00a21e863b4f802680ea12adc0ab438`. Its citation fields identify the PDF fetched and authenticated by the sealed historical checker. This repository records the independent CSV's derivation and licence separately from the original transcription.

With Icarus Verilog and VVP on PATH, the normal test entry runs the external oracle against both historical tables, the complete native codec stimulus, and deliberate data and RTL faults.

```sh
make test PYTEST_ARGS=sw/tests/test_pcie_gen12_litex_oracle.py
```
