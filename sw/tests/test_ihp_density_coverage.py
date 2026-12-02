# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""A failed density report adds categories; missing execution must still fail."""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hw/soc/flow"))
import check_ihp_density_coverage as density


@pytest.fixture
def sample(tmp_path):
    report, log = tmp_path / "drc.lyrdb", tmp_path / "run.log"
    root = ET.Element("report-database")
    ET.SubElement(root, "top-cell").text = "chip"
    cats = ET.SubElement(root, "categories")
    for name in density.SLITS:
        cat = ET.SubElement(cats, "category")
        ET.SubElement(cat, "name").text = name
    cells = ET.SubElement(root, "cells")
    ET.SubElement(ET.SubElement(cells, "cell"), "name").text = "chip"
    ET.SubElement(root, "items")
    log.write_text("\n".join("Executing rule " + name for name in density.RULES)
                   + "\nKLayout DRC run for density table completed in 1.0 seconds\n")
    ET.ElementTree(root).write(report)
    return report, log, root


def check(sample, code=0):
    report, log, root = sample
    ET.ElementTree(root).write(report)
    return density.validate_density_coverage(report, log, "chip", code)


def test_clean_report_has_seven_categories_but_37_executed_rules(sample):
    result = check(sample)
    assert (result["status"], result["category_count"], result["executed_rule_count"]) == ("PASS", 7, 37)


@pytest.mark.parametrize("name", ["AFil.g2", "M2.j", "M5Fil.h", "TM2.c", "DEN.BND.1"])
def test_conditional_violation_is_fail_not_controller_error(sample, name):
    root = sample[2]
    cat = ET.SubElement(root.find("categories"), "category")
    ET.SubElement(cat, "name").text = name
    item = ET.SubElement(root.find("items"), "item")
    ET.SubElement(item, "category").text = "'" + name + "'"
    ET.SubElement(item, "cell").text = "chip"
    ET.SubElement(item, "visited").text = "true"
    result = check(sample)
    assert (result["status"], result["markers"], result["category_count"]) == ("FAIL", 1, 8)


@pytest.mark.parametrize("defect", ["missing", "duplicate", "reorder", "completion", "early_completion", "error", "boundary"])
def test_incomplete_or_invalid_execution_is_rejected(sample, defect):
    log = sample[1]
    text = log.read_text()
    if defect == "missing": text = text.replace("Executing rule M2Fil.h\n", "")
    elif defect == "duplicate": text = "Executing rule AFil.g\n" + text
    elif defect == "reorder": text = text.replace("Executing rule AFil.g\nExecuting rule AFil.g1", "Executing rule AFil.g1\nExecuting rule AFil.g")
    elif defect == "completion": text = text[:text.index("KLayout DRC")]
    elif defect == "early_completion": text = text.splitlines()[-1] + "\n" + "\n".join(text.splitlines()[:-1])
    elif defect == "error": text += "ERROR: worker failed\n"
    elif defect == "boundary": text += "Shapes exist outside boundary.\n"
    log.write_text(text)
    with pytest.raises(ValueError): check(sample)


@pytest.mark.parametrize("code", [1, 124, -9])
def test_nonzero_exit_cannot_pass(sample, code):
    with pytest.raises(ValueError): check(sample, code)


@pytest.mark.parametrize("defect", ["missing_slit", "unknown", "empty_conditional", "unknown_marker"])
def test_invalid_report_is_rejected(sample, defect):
    root = sample[2]
    cats = root.find("categories")
    if defect == "missing_slit": cats.remove(cats[0])
    elif defect in ("unknown", "empty_conditional"):
        ET.SubElement(ET.SubElement(cats, "category"), "name").text = "bogus" if defect == "unknown" else "M2.j"
    else:
        item = ET.SubElement(root.find("items"), "item")
        ET.SubElement(item, "category").text = "'bogus'"
        ET.SubElement(item, "cell").text = "chip"
    with pytest.raises(ValueError): check(sample)


def packet_report(sample, *, omit=None):
    report, _, root = sample
    for name in sorted(density.WINDOWS - {omit}):
        ET.SubElement(ET.SubElement(root.find("categories"), "category"), "name").text = name
    ET.ElementTree(root).write(report)


def test_packet_deck_has_nineteen_mandatory_categories_in_a_clean_report(sample):
    packet_report(sample)
    report, log, root = sample
    result = density.validate_density_coverage(report, log, "chip", 0, deck_sha256=density.PACKET_DECK_SHA256)
    assert (result["status"], result["category_count"], result["executed_rule_count"]) == ("PASS", 19, 37)
    with pytest.raises(ValueError, match="Empty conditional"):
        density.validate_density_coverage(report, log, "chip", 0)
    item = ET.SubElement(root.find("items"), "item")
    ET.SubElement(item, "category").text = "'M5Fil.h'"
    ET.SubElement(item, "cell").text = "chip"
    ET.ElementTree(root).write(report)
    result = density.validate_density_coverage(report, log, "chip", 0, deck_sha256=density.PACKET_DECK_SHA256)
    assert (result["status"], result["markers"]) == ("FAIL", 1)


@pytest.mark.parametrize("name", sorted(density.WINDOWS))
def test_packet_report_rejects_each_missing_window_even_if_the_log_announces_it(sample, name):
    packet_report(sample, omit=name)
    report, log, _ = sample
    with pytest.raises(ValueError, match="Missing required"):
        density.validate_density_coverage(report, log, "chip", 0, deck_sha256=density.PACKET_DECK_SHA256)


@pytest.mark.parametrize(("name", "message"), [("M5.j", "Empty conditional"), ("DEN.BND.1", "unknown")])
def test_packet_report_rejects_empty_globals_and_unsupported_boundary_categories(sample, name, message):
    packet_report(sample)
    report, log, root = sample
    ET.SubElement(ET.SubElement(root.find("categories"), "category"), "name").text = name
    ET.ElementTree(root).write(report)
    with pytest.raises(ValueError, match=message):
        density.validate_density_coverage(report, log, "chip", 0, deck_sha256=density.PACKET_DECK_SHA256)


def test_unrecognized_density_deck_cannot_select_a_report_contract(sample):
    report, log, _ = sample
    with pytest.raises(ValueError, match="Unknown density deck"):
        density.validate_density_coverage(report, log, "chip", 0, deck_sha256="0" * 64)
