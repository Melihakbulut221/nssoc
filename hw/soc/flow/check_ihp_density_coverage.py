#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Validate the rule log and KLayout report for a pinned IHP density deck.

The two supported source revisions register different empty report categories.
Callers must separately verify the GDS, native command and parameter files.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from check_ihp_drc import read_report
from check_ihp_drc_partitioned import read_categories


SLITS = tuple("Slt.i_" + metal for metal in ("M1", "M2", "M3", "M4", "M5", "TM1", "TM2"))
RULES = (
    "AFil.g", "AFil.g1", "AFil.g2", "AFil.g3", "GFil.g",
    *(f"M{metal}.{limit}" for metal in range(1, 6) for limit in ("j", "k")),
    *(f"M{metal}Fil.{limit}" for metal in range(1, 6) for limit in ("h", "k")),
    "TM1.c", "TM1.d", "TM2.c", "TM2.d", "LBE.i", *SLITS,
)
BOUNDARY = {"DEN.BND.1", "DEN.BND.2", "DEN.BND.3"}
SHARD_DECK_SHA256 = "ef143b293fbbb1722f590d59cd3d942fec5bde6ae216e8a8224d46b87010f8dd"
PACKET_DECK_SHA256 = "0b806331fd6e8ec3d79b273a8ff852612bc780139d2d4e4a7caf7038f3fbfe91"
WINDOWS = {"AFil.g2", "AFil.g3"} | {
    f"M{n}Fil.{suffix}" for n in range(1, 6) for suffix in ("h", "k")
}


def validate_density_coverage(report, log, top, returncode, *, deck_sha256=SHARD_DECK_SHA256):
    """Require all 37 rule execution records without suppressing any marker."""
    required = set(SLITS)
    allowed = set(RULES)
    if deck_sha256 == PACKET_DECK_SHA256:
        # c4b8b4e calls output on each window result, including an empty one.
        required.update(WINDOWS)
    elif deck_sha256 == SHARD_DECK_SHA256:
        allowed.update(BOUNDARY)
    else:
        raise ValueError("Unknown density deck SHA-256")
    text = Path(log).read_text()
    if returncode != 0 or re.search(
        r"\b(?:ERROR|FATAL)\b|std::bad_alloc|std::bad_array_new_length|"
        r"out of memory|cannot allocate memory|segmentation fault|"
        r"terminate called|Traceback \(most recent call last\)|"
        r"Shapes exist outside boundary\.", text, re.IGNORECASE
    ):
        raise ValueError("Density execution or boundary normalization failed")
    executed = re.findall(r"Executing rule ([A-Za-z0-9_.]+)\s*$", text, re.M)
    if executed != list(RULES):
        raise ValueError("Incomplete, duplicate or reordered density rule execution")
    completion = re.findall(
        r"KLayout DRC run for density table completed in [0-9.]+ seconds", text)
    if len(completion) != 1 or text.rfind(completion[0]) < text.rfind("Executing rule"):
        raise ValueError("Missing final density completion record")
    inventory = read_categories(report)
    if not required <= inventory.keys() or not inventory.keys() <= allowed:
        raise ValueError("Missing required or unknown density report category")
    measurement = read_report(report, top)
    counts = Counter({name.strip("'"): count for name, count in measurement["categories"].items()})
    if any(counts[name] == 0 for name in inventory.keys() - required):
        raise ValueError("Empty conditional density category")
    return dict(status="FAIL" if measurement["markers"] else "PASS",
                process_returncode=returncode, **measurement,
                executed_rules=executed, executed_rule_count=len(executed),
                category_inventory=inventory, deck_sha256=deck_sha256)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deck", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--top", required=True)
    parser.add_argument("--returncode", type=int, required=True, help="Exit code of the native DRC process")
    args = parser.parse_args()
    try:
        deck_sha256 = hashlib.sha256(args.deck.read_bytes()).hexdigest()
        result = validate_density_coverage(args.report, args.log, args.top, args.returncode,
                                           deck_sha256=deck_sha256)
    except (OSError, ValueError, ET.ParseError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result, indent=2))
    raise SystemExit(1 if result["markers"] else 0)
