# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Count completed cocotb cases; missing, empty and malformed XML are errors."""

import argparse
import math
from pathlib import Path
import xml.etree.ElementTree as ET


def testcases(path):
    root = ET.parse(path).getroot()
    if root.tag not in ("testsuites", "testsuite"):
        raise ValueError(f"{path}: not a JUnit result")
    cases = list(root.iter("testcase"))
    if not cases:
        raise ValueError(f"{path}: no test cases (collection may have failed)")
    return cases


def count_results(paths):
    passed = failed = skipped = 0
    if not paths:
        raise ValueError("no result files")
    for path in paths:
        for case in testcases(path):
            if case.find("failure") is not None or case.find("error") is not None:
                failed += 1
            elif case.find("skipped") is not None:
                skipped += 1
            else:
                passed += 1
    return passed, failed, skipped


def require_modules(directory, modules):
    """Require a passing, timed simulator testcase for every declared module."""
    if not directory.is_dir():
        raise ValueError(f"{directory}: not a case directory")
    counts = dict.fromkeys(modules, 0)
    for path in directory.rglob("*.xml"):
        for case in testcases(path):
            module = case.get("classname")
            if module not in counts or any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
                continue
            elapsed = float(case.get("sim_time_ns", "0"))
            if math.isfinite(elapsed) and elapsed > 0:
                counts[module] += 1
    missing = [module for module, count in counts.items() if not count]
    if missing:
        raise ValueError("no passing simulator XML with positive sim_time_ns for " + ", ".join(missing))
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--require-modules", nargs="+", metavar="MODULE",
                        help="check module coverage in one fresh directory of simulator results")
    args = parser.parse_args()
    try:
        if args.require_modules:
            if len(args.paths) != 1:
                parser.error("--require-modules takes one case directory")
            for module, count in require_modules(args.paths[0], args.require_modules).items():
                print(f"{module}: {count} passing simulator cases")
            return
        counts = count_results(args.paths)
    except (OSError, ValueError, ET.ParseError) as exc:
        parser.exit(1, f"invalid cocotb results: {exc}\n")
    print(*counts)


if __name__ == "__main__":
    main()
