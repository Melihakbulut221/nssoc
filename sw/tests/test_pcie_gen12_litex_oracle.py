# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Cross-check the frozen 8b/10b oracle and RTL against an independent encoder."""
import csv
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_pcie_gen12_codec as codec
from scripts import generate_litex_8b10b as oracle
from scripts import check_pcie_gen12_raw32_rx as receiver
from scripts import check_pcie_gen12_tx_raw32 as transmitter


FIXTURE = Path(__file__).parent / "data/litex_8b10b/symbols.csv"
ARCHIVE = codec.ROOT / oracle.ARCHIVE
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


def test_independent_words_and_next_disparities():
    samples = read_encoder_samples()
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == oracle.CSV_SHA256
    table = oracle.load_table(codec.ROOT)
    compare_samples(samples, table)
    tx = transmitter.table()
    legal, allowed = receiver.table()
    for (k, byte, rd), (word, ending_rd) in samples.items():
        assert tx[rd, k, byte] == ([int(bit) for bit in word], ending_rd)
        code = int(word[::-1], 2)
        assert (rd, code) in allowed and legal[code] == (byte, k)


def test_archive_checker_replays_without_a_distributed_table(tmp_path):
    # Execute the archived controller and its original manifest, both byte-exact.
    rel = Path(oracle.HISTORICAL_TABLE)
    assert all(not (base / rel).exists() for base in (codec.ROOT, ARCHIVE))
    manifest = Path("scripts/pcie-gen12-codec-methods.json")
    protected = json.loads((ARCHIVE / manifest).read_text())["protected"]
    assert len(protected) == 14
    for name in [manifest, *map(Path, protected)]:
        dest = tmp_path / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        if name != rel:
            shutil.copyfile(ARCHIVE / name, dest)
    fixture = tmp_path / rel
    fixture.write_text(json.dumps(oracle.load_table(codec.ROOT), indent=2) + "\n")
    controller = tmp_path / "scripts/check_pcie_gen12_codec.py"
    cmd = [sys.executable, "-IB", "-c", "import runpy,sys; runpy.run_path(sys.argv[1])['check']()",
           str(controller)]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    fixture.write_bytes(fixture.read_bytes().replace(b"1001110100", b"1001110101", 1))
    failed = subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True)
    assert failed.returncode == 1
    assert failed.stderr.splitlines()[-1] == f"AssertionError: {rel}"


def test_corrupt_independent_fixture_rejected(tmp_path):
    corrupt = tmp_path / "symbols.csv"
    raw = FIXTURE.read_bytes()
    corrupt.write_bytes(raw.replace(b"1001110100", b"1001110101", 1))
    with pytest.raises(ValueError, match="LiteX sample digest mismatch"):
        oracle.read_samples(corrupt)


def test_historical_receipt_checks_real_sources_and_generated_disparity_input(tmp_path):
    live = codec.ROOT
    old = json.loads((live / "scripts/pcie-gen12-tx-raw32-prerequisite.json").read_text())["sources"]
    assert len(old) == 14
    for path, digest in old.items():
        assert oracle.historical_codec_digest(live, path) == digest

    name = "scripts/check_pcie_gen12_codec.py"
    archived = tmp_path / oracle.ARCHIVE / name
    archived.parent.mkdir(parents=True)
    archived.write_bytes((ARCHIVE / name).read_bytes() + b"# mutation\n")
    assert oracle.historical_codec_digest(tmp_path, name) != old[name]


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
        compare_samples(samples, oracle.load_table(codec.ROOT))


def test_exhaustive_native_vector_streams(tmp_path, monkeypatch):
    samples = read_encoder_samples()
    monkeypatch.setattr(codec, "OUT", tmp_path)
    coverage = codec.write_vectors(table_from_samples(samples))
    assert [coverage[k] for k in ("encode_cases", "decode_cases", "four_symbol_chain_cases",
                                  "lane_cycles")] == [1024, 2048, 2048, 4096]
    # Hashes measured on 28427bd05 with the original serialized table.
    expected = {
        "encode": "db2a0b5085cc9ea929aa77d83769a5e3fd74f8c9ace18b80ab779cf0351ffbec",
        "decode": "c7a854a5b11347022c7bd7108f38f5999357c89ce50e17160cdaaec83b96f1b0",
        "chain": "96f2bb84a531c3df1b186d3697bae86cdf87b5aa86aa4bdd4c68ad2cf6745c64",
        "lane": "7772756e78e72aac034e7eb9ba6bd77660754f9b016b5b09a62b6c35e823b831",
    }
    assert {name: hashlib.sha256((tmp_path / f"{name}.mem").read_bytes()).hexdigest()
            for name in expected} == expected


# The original nine controls must still reach their own scoreboard failure.
ORIGINAL_FAILURES = {
    "tx_bit_order": "ENC vector 0 ",
    "tx_invalid_K": "ENC vector 256 ",
    "tx_RD_constant": "ENC vector 3 ",
    "rx_code_error_hidden": "DEC vector 0 ",
    "rx_disparity_hidden": "DEC vector 75 ",
    "rx_RD_invalid_hold": "DEC vector 335 ",
    "rx_alternate7_reject": "DEC vector 945 ",
    "lane_enable_ignored": "TX lane vector 5",
    "lane_reset_positive": "Asynchronous TX reset vector 0",
}


def test_registered_fault_set_is_complete():
    names = [entry[0] for entry in codec.FAULTS]
    assert len(names) == len(ORIGINAL_FAILURES) and set(names) == set(ORIGINAL_FAILURES)


@pytest.mark.parametrize("mutation", ["unmodified", "reject_k27_7", "drop_k28_5_flag", *ORIGINAL_FAILURES])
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
    elif mutation in ORIGINAL_FAILURES:
        _, name, before, after = next(row for row in codec.FAULTS if row[0] == mutation)
        index = codec.RTL.index(name)
        expected = ORIGINAL_FAILURES[mutation]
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
        fatal = [line for line in sim.stdout.splitlines() if "FATAL:" in line]
        assert len(fatal) == 1 and f"{codec.TB}:" in fatal[0], sim.stdout
        assert re.search(re.escape(expected.rstrip()) + r"(?:\s|$)", fatal[0]), sim.stdout
