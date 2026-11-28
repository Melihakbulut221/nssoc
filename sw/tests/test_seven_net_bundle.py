import hashlib
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = ROOT / "hw/soc/pcie-evidence/20261128-interface-seven-net/measurement.json"


@pytest.mark.parametrize("fault", [None, "missing_def", "missing_odb", "missing_gds",
                                   "missing_routes", "wrong_digest", "wrong_routes", "missing_pin"])
def test_bundle_entry(tmp_path, fault):
    receipt = json.loads(RECEIPT.read_text())
    routes = "".join(f"- {n} ( x A ) + ROUTED Metal1 ( 0 0 ) ( 100 0 ) ;\n"
                     for n in receipt["changed_signal_routes"])
    design = "DESIGN soc_top ;\nNETS 7 ;\n" + routes + "END NETS\nEND DESIGN\n"
    for key, name, text in [
        ("def", "soc_top.def", design), ("odb", "soc_top.odb", "mock ODB"),
        ("gds", "soc_top.gds", "mock GDS"), ("route_records", "routes.def", routes),
    ]:
        if fault == "wrong_routes" and key == "route_records":
            text = text.replace("( x A )", "( x B )", 1)
        payload = text.encode()
        receipt[key + "_sha256"] = hashlib.sha256(payload).hexdigest()
        if fault != "missing_" + ("routes" if key == "route_records" else key):
            (tmp_path / name).write_bytes(payload)
    if fault == "wrong_digest":
        receipt["odb_sha256"] = "0" * 64
    if fault == "missing_pin":
        del receipt["gds_sha256"]
    (tmp_path / "measurement.json").write_text(json.dumps(receipt))
    check = subprocess.run(["make", "check-seven-net-bundle", f"BUNDLE={tmp_path}"],
                           cwd=ROOT, capture_output=True, text=True)
    assert (check.returncode == 0) == (fault is None), check.stderr
    assert ("Verified seven-net bundle" in check.stdout) == (fault is None)
