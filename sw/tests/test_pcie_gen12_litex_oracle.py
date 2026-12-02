# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Cross-check the frozen 8b/10b oracle and RTL against an independent encoder."""
import csv
import hashlib
import json
from pathlib import Path

import pytest

from scripts import check_pcie_gen12_codec as codec
from scripts import generate_litex_8b10b as oracle


FIXTURE = Path(__file__).parent / "data/litex_8b10b/symbols.csv"
ARCHIVE = codec.ROOT / "hw/soc/pcie-evidence/20261025-gen12-record-qualified-source"
CONTROLS = {28 + 32 * y for y in range(8)} | {247, 251, 253, 254}


def read_encoder_samples():
    samples = {}
    with FIXTURE.open(newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == ["k", "byte", "rd_in", "abcdeifghj", "rd_out"]
        for row in reader:
            key = tuple(int(row[field]) for field in ("k", "byte", "rd_in"))
            bits, final_rd = row["abcdeifghj"], int(row["rd_out"])
            assert key not in samples, ("duplicate", key)
            assert len(bits) == 10 and set(bits) <= {"0", "1"} and final_rd in (0, 1)
            samples[key] = (bits, final_rd)
    return samples


def compare_samples(samples, table):
    domain = {(k, byte, rd) for k in (0, 1) for byte in range(256)
              if not k or byte in CONTROLS for rd in (0, 1)}
    assert set(samples) == domain, "LiteX symbol domain"
    rows = {(r["k"], r["data"]): r for r in table["rows"]}
    assert len(rows) == len(table["rows"]) == 268
    assert set(rows) == {(k, byte) for k, byte, rd in domain}
    for (k, byte, rd), (bits, end_rd) in samples.items():
        expected = rows[k, byte][("minus", "plus")[rd]]
        assert bits == expected, f"code mismatch at {(k, byte, rd)}"
        assert end_rd == codec.rd_after(expected, rd), f"disparity mismatch at {(k, byte, rd)}"


def table_from_samples(samples):
    return oracle.legacy_table((*key, *value) for key, value in samples.items())


def test_generated_legacy_view_satisfies_exact_historical_pin():
    blob = (json.dumps(table_from_samples(read_encoder_samples()), indent=2) + "\n").encode()
    assert len(blob) == 27611
    assert hashlib.sha256(blob).hexdigest() == (
        "e7c1ced79890c6cbef114045370bb110a00a21e863b4f802680ea12adc0ab438"
    )


@pytest.mark.parametrize("root", [codec.ROOT, ARCHIVE], ids=["live", "frozen"])
def test_independent_words_and_next_disparities(root):
    samples = read_encoder_samples()
    # Includes the registered output disparity from LiteX, independently of the word.
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == (
        "cab344ca67ce23b559e82fed227a142e87d8db8c3fae7e6fa4c361d7c31ba5b6"
    )
    table = json.loads((root / codec.TABLE.relative_to(codec.ROOT)).read_text())
    compare_samples(samples, table)


@pytest.mark.parametrize(("fault", "error"), [
    ("reverse_comma", r"code mismatch at \(1, 188, 0\)"),
    ("wrong_alt7", r"code mismatch at \(0, 241, 0\)"),
    ("swap_start_rd", r"code mismatch at \(1, 188, 0\)"),
    ("wrong_end_rd", r"disparity mismatch at \(0, 0, 0\)"),
    ("omit_control", "LiteX symbol domain"),
    ("accept_illegal_control", "LiteX symbol domain"),
])
def test_independent_oracle_rejects_fault(fault, error):
    samples = read_encoder_samples()
    if fault in ("reverse_comma", "swap_start_rd"):
        key = (1, 188, 0)
        word, rd = samples[key]
        samples[key] = (word[::-1] if fault == "reverse_comma" else samples[1, 188, 1][0], rd)
    elif fault == "wrong_alt7":
        key = (0, 241, 0)
        word, rd = samples[key]
        samples[key] = (word[:6] + "1110", rd)
    elif fault == "wrong_end_rd":
        word, rd = samples[0, 0, 0]
        samples[0, 0, 0] = (word, rd ^ 1)
    elif fault == "omit_control":
        del samples[1, 247, 0]
    elif fault == "accept_illegal_control":
        samples[1, 0, 0] = samples[0, 0, 0]
    with pytest.raises(AssertionError, match=error):
        compare_samples(samples, json.loads(codec.TABLE.read_text()))


def test_exhaustive_native_vector_streams(tmp_path, monkeypatch):
    samples = read_encoder_samples()
    streams = {}
    for name, table in [("litex", table_from_samples(samples)),
                        ("frozen", json.loads(codec.TABLE.read_text()))]:
        out = tmp_path / name
        out.mkdir()
        monkeypatch.setattr(codec, "OUT", out)
        coverage = codec.write_vectors(table)
        assert [coverage[k] for k in ("encode_cases", "decode_cases", "four_symbol_chain_cases",
                                      "lane_cycles")] == [1024, 2048, 2048, 4096]
        streams[name] = {part: (out / f"{part}.mem").read_bytes()
                         for part in ("encode", "decode", "chain", "lane")}
    assert streams["litex"] == streams["frozen"]


@pytest.mark.parametrize("mutation", ["unmodified", "reject_k27_7", "drop_k28_5_flag"])
def test_native_codec_against_independent_encoder(mutation, tmp_path, monkeypatch):
    samples = read_encoder_samples()
    monkeypatch.setattr(codec, "OUT", tmp_path)
    codec.write_vectors(table_from_samples(samples))
    paths = [codec.ROOT / relative for relative in codec.RTL]
    if mutation == "reject_k27_7":
        index = 2
        before, after = "data_i[4:0]==5'd27", "data_i[4:0]==5'd23"
        expected = "ENC vector 507 "  # RD-, K27.7
    elif mutation == "drop_k28_5_flag":
        index = 3
        before = "assign k_o=!bad_code && decoded[8];"
        after = "assign k_o=!bad_code && decoded[8] && decoded[7:0]!=8'hbc;"
        # Both words decode as K28.5 even under a mismatched input disparity.
        first = min(int(samples[1, 188, rd][0][::-1], 2) for rd in (0, 1))
        expected = f"DEC vector {first} code {first:010b} RD 0 "
    if mutation != "unmodified":
        original = paths[index].read_text()
        assert original.count(before) == 1
        variant = tmp_path / paths[index].name
        variant.write_text(original.replace(before, after))
        paths[index] = variant
    image = tmp_path / "codec.vvp"
    codec.command(["iverilog", "-g2012", "-s", "tb_pcie_gen12_codec", "-o", image,
                   *paths, codec.ROOT / codec.TB], "compile", cwd=tmp_path)
    sim = codec.command(["vvp", image], "simulate", cwd=tmp_path, expect_pass=False)
    passed = sim.returncode == 0 and codec.MARKER in sim.stdout
    if mutation == "unmodified":
        assert passed, sim.stdout + sim.stderr
    else:
        assert sim.returncode == 1 and not passed and codec.MARKER not in sim.stdout
        assert f"{codec.TB}:" in sim.stdout and expected in sim.stdout, sim.stdout
