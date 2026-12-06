# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("fault", [
    "clean", "missing", "worker", "digest", "identity", "marker", "top", "xml", "category", "gds", "deck",
    "duplicate_items", "nested_items", "misplaced_item",
])
def test_worker_gate(tmp_path, fault):
    script = Path(__file__).resolve().parents[2] / "scripts/check_split_drc_receipts.py"
    identity = dict(top="fixture", gds_sha256="a"*64, deck_sha256="b"*64, switches=["tiling"])
    for key in ("gds", "deck"):
        (tmp_path / key).write_text(key)
        identity[key + "_sha256"] = hashlib.sha256(key.encode()).hexdigest()
    tables = {"offgrid": ["offgrid"], "angle": ["angle"]}
    rows = []
    for table in tables:
        top = "other" if fault == "top" else "fixture"
        marker = f"<item><category>{table}</category><cell>fixture</cell></item>"
        items = {
            "marker": f"<items>{marker}</items>",
            "duplicate_items": f"<items/><items>{marker}</items>",
            "nested_items": f"<items><items>{marker}</items></items>",
            "misplaced_item": f"<items/><other>{marker}</other>",
        }.get(fault, "<items/>")
        category = "wrong" if fault == "category" else table
        xml = (f"<report-database><top-cell>{top}</top-cell><categories><category><name>{category}</name></category>"
               f"</categories>{items}</report-database>")
        p = tmp_path / table
        p.write_text(xml[:-3] if fault == "xml" else xml)
        rows.append(dict(table=table, report=p.name, identity=identity, exit=0,
                         sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    if fault == "missing":
        rows.pop()
    elif fault == "worker":
        rows[0]["exit"] = 137
    elif fault == "digest":
        rows[0]["sha256"] = "0"*64
    elif fault == "identity":
        rows[0]["identity"] = dict(identity, switches=["flat"])
    if fault in ("gds", "deck"):
        (tmp_path / fault).write_text("different input")
    for name, data in [("manifest", dict(tables=tables, identity=identity, gds="gds", deck="deck")), ("receipts", rows)]:
        (tmp_path / name).write_text(json.dumps(data))
    result = subprocess.run([sys.executable, script, tmp_path/"manifest", tmp_path/"receipts"],
                            capture_output=True, text=True)
    assert (result.returncode == 0) == (fault == "clean")
    if fault in {"clean", "marker"}:
        expected = 1 if fault == "marker" else 0
        assert json.loads(result.stdout) == {"angle": expected, "offgrid": expected}
    elif fault in {"duplicate_items", "nested_items", "misplaced_item"}:
        assert not result.stdout
        assert "ValueError:" in result.stderr
