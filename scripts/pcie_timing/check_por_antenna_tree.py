# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Run the native guide antenna checker on the complete packet SoC reset tree in one process."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re

import openroad


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    source = Path(os.environ["NSSOC_POR_ODB"])
    root_report = Path(os.environ["NSSOC_POR_ROOT_REPORT"])
    out = Path(os.environ["NSSOC_POR_ANT_OUT"])
    reference = Path(__file__).resolve().parents[2] / "docs/evidence/packet-por-guide-20261202.json"
    expected = json.loads(reference.read_text())["target_guide_antenna"]["per_net_report_sha256"]
    if digest(source) != os.environ["NSSOC_POR_SHA256"]:
        raise ValueError("POR ODB digest differs")
    root = "rst_por_sync_n"
    names = [root, *(f"nssoc_por_net_{index:04d}" for index in range(1, 77))]
    if set(expected) != set(names):
        raise ValueError("incomplete reference antenna inventory")
    expected[root] = digest(root_report)
    out.mkdir(parents=True, exist_ok=False)
    tech = openroad.Tech()  # The Design retains a reference to the native Tech.
    design = openroad.Design(tech)
    design.readDb(str(source))
    block = design.getBlock()
    nets = [block.findNet(name) for name in names]
    if any(not net or net.isSpecial() or net.getWire() for net in nets):
        raise ValueError("expected all 77 guide-stage signal nets without detailed wires")
    checker = design.getAntennaChecker()
    checker.makeNetWiresFromGuides(nets)
    if not all(net.getWire() for net in nets):
        raise ValueError("a target guide did not produce a native temporary wire")
    result = {}
    for name, net in zip(names, nets):
        report = out / (name + ".rpt")
        checker.setReportFileName(str(report))
        count = checker.checkAntennas(net, 1, True)
        text = report.read_text()
        actual = Counter(re.findall(r"^  Pin:\s+(\S+) \(\S+\)$", text, re.M))
        gate_pins = Counter(f"{pin.getInst().getName()}/{pin.getMTerm().getName()}" for pin in net.getITerms()
                            if pin.getMTerm().getIoType() == "INPUT" and pin.getInst().getMaster().getName() != "sg13g2_antennanp")
        bad = [part.split()[0] for part in text.split("  Pin:")[1:] if "(VIOLATED)" in part]
        if (re.findall(r"^Net: (\S+)$", text, re.M) != [name] or actual != gate_pins or not actual
                or int(bool(bad)) != count or digest(report) != expected[name] or not net.getWire()):
            raise ValueError(f"native antenna data differs on {name}")
        result[name] = {"report_sha256": expected[name], "gate_count": sum(actual.values()), "violating_pins": bad}
    pins = sum(record["gate_count"] for record in result.values())
    if pins != 766:
        raise ValueError("POR gate inventory differs")
    bad_pins = sum(len(record["violating_pins"]) for record in result.values())
    summary = {"odb_sha256": digest(source), "nets": len(result), "gate_inputs": pins,
               "violating_nets": sum(bool(record["violating_pins"]) for record in result.values()),
               "violating_pins": bad_pins, "reports": result}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if bad_pins:
        raise SystemExit(f"native guide antenna check found {bad_pins} violating POR pins")


if __name__ == "__main__":
    main()
