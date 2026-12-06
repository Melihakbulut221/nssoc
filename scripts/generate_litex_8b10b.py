#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Emit legal PCIe Gen1/2 symbols from the pinned LiteX encoder to stdout."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import sys


ENCODER_SHA256 = "33f9bb83b727b4cae61c7857f40d433409b9d24912a700c106504f4822dbde2f"
FIELDS = ("k", "byte", "rd_in", "abcdeifghj", "rd_out")


CSV_PATH = Path("sw/tests/data/litex_8b10b/symbols.csv")
CSV_SHA256 = "cab344ca67ce23b559e82fed227a142e87d8db8c3fae7e6fa4c361d7c31ba5b6"
ARCHIVE = Path("hw/soc/pcie-evidence/20261025-gen12-record-qualified-source")
HISTORICAL_TABLE = "sw/tests/data/pcie_gen12_ieee8023z_codes.json"


def read_samples(path):
    """Read only the authenticated, independently generated encoder observations."""
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CSV_SHA256:
        raise ValueError(f"LiteX sample digest mismatch for {path}")
    reader = csv.DictReader(io.StringIO(raw.decode("ascii")))
    if tuple(reader.fieldnames) != FIELDS:
        raise ValueError("Unexpected LiteX sample columns")
    return [(int(r["k"]), int(r["byte"]), int(r["rd_in"]), r["abcdeifghj"], int(r["rd_out"]))
            for r in reader]


def load_table(root):
    return legacy_table(read_samples(root / CSV_PATH))


def historical_codec_digest(root, relative):
    """Verify historical receipt inputs separately from the current method's source pins."""
    if relative == HISTORICAL_TABLE:
        # No tracked copy or fetch. The historical checker hashed this serialization.
        raw = (json.dumps(load_table(root), indent=2) + "\n").encode()
    elif relative in ("scripts/check_pcie_gen12_codec.py", ".github/workflows/pcie-gen12-codec-cloud.yml"):
        # Original, unmodified controller and workflow captured alongside the receipt.
        raw = (root / ARCHIVE / relative).read_bytes()
    else:
        raw = (root / relative).read_bytes()
    return hashlib.sha256(raw).hexdigest()


def simulate():
    import litex.soc.cores.code_8b10b as codec
    from migen.sim import run_simulation

    digest = hashlib.sha256(Path(codec.__file__).read_bytes()).hexdigest()
    if digest != ENCODER_SHA256:
        raise ValueError(f"Unexpected LiteX encoder source {digest}")
    encoder = codec.SingleEncoder(lsb_first=False)
    samples = []

    def drive():
        yield encoder.ce.eq(1)
        for k in (0, 1):
            for byte in range(256):
                x, y = byte & 31, byte >> 5
                if k and not (x == 28 or (y == 7 and x in (23, 27, 29, 30))):
                    continue
                yield encoder.k.eq(k)
                yield encoder.d.eq(byte)
                for rd in (0, 1):
                    yield encoder.disp_in.eq(rd)
                    # Allow the model's registered 5b/6b and 3b/4b outputs to settle.
                    yield
                    yield
                    code = yield encoder.output
                    final_rd = yield encoder.disp_out
                    samples.append((k, byte, rd, f"{code:010b}", final_rd))

    run_simulation(encoder, drive())
    return samples


def legacy_table(samples):
    """Project independently generated words into the sealed checker input format."""
    rows = {}
    for k, byte, rd, word, _ in samples:
        row = rows.setdefault((k, byte), {"k": k, "data": byte})
        column = ("minus", "plus")[rd]
        if column in row:
            raise ValueError(f"Duplicate input {(k, byte, rd)}")
        row[column] = word

    # 'source' is the published cross-check that the original primary() fetches.
    # These fixed citation fields and the schema are required by its byte pin.
    return {
        "source": {
            "url": "https://www.ieee802.org/3/z/public/presentations/sep1996/RT8b10b_codes.pdf",
            "bytes": 18141,
            "sha256": "8db7e64132d931c25a579a9582404af3fb505f97079e21c08d373d9563b3e749",
            "title": "IEEE802.3z Rich Taborek/Amdahl 1996-09-09 numeric code tables1 and2",
        },
        "wire_bit_order": "abcdei fghj, leftmost a transmitted first; RTLbit0=a",
        "rows": [rows[key] for key in sorted(rows)],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--format", choices=("csv", "legacy-json"), default="csv")
    parser.add_argument("--from-csv", type=Path, metavar="PATH",
                        help="use the pinned independent samples for offline replay")
    args = parser.parse_args()
    samples = read_samples(args.from_csv) if args.from_csv is not None else simulate()
    if args.format == "legacy-json":
        print(json.dumps(legacy_table(samples), indent=2))
    else:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(FIELDS)
        writer.writerows(samples)


if __name__ == "__main__":
    main()
