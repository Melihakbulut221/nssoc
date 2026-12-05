# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Check all native guide records after the PCIe-enabled packet SoC POR experiment.

Run with OpenROAD -python. NSSOC_POR_CONTROL, NSSOC_POR_INCREMENTAL and
NSSOC_POR_CANDIDATE name the three ODBs. NSSOC_POR_REPORT names a new JSON file.
"""
import hashlib
import json
import os
from pathlib import Path


ROOT = "rst_por_sync_n"
BRANCHES = {f"nssoc_por_net_{i:04d}" for i in range(1, 77)}
CONTROL = "6e7ec033329a8bd3446edf849ea57abaa0437bf8c0ab7f81b7be3c1d176de12d"
BUFFERED = "f2ec219afada0d19c84fa69af43845a89682eb7c1deb595aceec1b8172c1c1a5"


def guide_records(net):
    records = []
    for guide in net.getGuides():
        box = guide.getBox()
        records.append((guide.getLayer().getName(), guide.getViaLayer().getName(),
                        box.xMin(), box.yMin(), box.xMax(), box.yMax(),
                        guide.isCongested(), guide.isJumper(), guide.isConnectedToTerm()))
    return records


def compare(control, incremental, candidate, records=guide_records, *, root_only=False):
    expected_branches = BRANCHES if root_only else set()
    if ROOT not in control or BRANCHES & control.keys() != expected_branches:
        raise ValueError("unexpected control POR inventory")
    if incremental.keys() != control.keys() | BRANCHES or candidate.keys() != incremental.keys():
        raise ValueError("candidate or incremental net inventory differs")
    targets = {ROOT} if root_only else BRANCHES | {ROOT}
    unchanged = hashlib.sha256()
    altered_intermediate = 0
    retained_records = 0
    target_records = 0
    routed_background = 0
    for name in sorted(candidate):
        routed = records(incremental[name])
        final = records(candidate[name])
        if name in targets:
            if not final or routed != final or (name == ROOT and records(control[name]) == final):
                raise ValueError(f"missing or altered target guides on {name}")
            target_records += len(final)
        else:
            original = records(control[name])
            if original != final:
                raise ValueError(f"unrelated native guides changed on {name}")
            retained_records += len(original)
            routed_background += bool(original)
            altered_intermediate += original != routed
            unchanged.update(json.dumps([name, original], separators=(",", ":")).encode() + b"\n")
    return {"original_nets": len(control), "retained_guided_nets": routed_background,
            "retained_native_records": retained_records, "target_nets": len(targets),
            "target_native_records": target_records, "background_sha256": unchanged.hexdigest(),
            "background_changed_in_intermediate_order_or_fields": altered_intermediate}


def main():
    import odb

    paths = [Path(os.environ["NSSOC_POR_" + key]) for key in ("CONTROL", "INCREMENTAL", "CANDIDATE")]
    hashes = []
    for path in paths:
        with path.open("rb") as source:
            hashes.append(hashlib.file_digest(source, "sha256").hexdigest())
    scope = os.environ.get("NSSOC_POR_SCOPE", "tree")
    if scope not in {"tree", "root"} or hashes[0] != (BUFFERED if scope == "root" else CONTROL) or len(set(hashes)) != 3:
        raise ValueError("expected the frozen control and two distinct candidate ODBs")
    databases = []
    nets = []
    for path in paths:
        db = odb.dbDatabase.create()
        databases.append(db)
        odb.read_db(db, str(path))
        nets.append({n.getName(): n for n in db.getChip().getBlock().getNets()})
    report = compare(*nets, root_only=scope == "root")
    report["odb_sha256"] = dict(zip(("control", "incremental", "candidate"), hashes))
    with Path(os.environ["NSSOC_POR_REPORT"]).open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print("NSSOC_POR_GUIDE_CHECK_COMPLETE")


if __name__ == "__main__":
    main()
